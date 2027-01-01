"""Short lifecycle, idempotent longjob orchestration, and post-export background dispatcher."""
from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from bti import auto as auto_mod
from bti.export import run as export_run
from bti.export.render import Tools
from bti.export.settings import load_settings
from bti.longjob import Busy, Part, PartError, manager as default_manager
from bti.output import fsutil, publish as output_publish
from bti.output.paths import STATE_FILE, folder_of
from bti.script import store as sstore
from bti.voice import align as voice_align, config as voice_config, files as voice_files
from bti.voice.assemble import assemble_dry, decode_chunk
from bti.voice.errors import VoiceError
from bti.voice.plan import make_plan as make_voice_plan
from bti.voice.providers import resolve as resolve_voice_provider

from . import audio as short_audio, plan as short_plan, publish as short_publish, render as short_render
from .plan import ShortError, short_dir

log = logging.getLogger("bti.shorts.job")

KIND = "short"
STATUS_SCHEMA = "bti.short.status/1"
ACTIVE_STATES = ("queued", "waiting", "running")
RECOVERY_INTERVAL_S = 60.0

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _project_lock(pdir: Path | str) -> threading.RLock:
    key = str(Path(pdir).resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def status_path(pdir: Path | str) -> Path:
    return short_dir(Path(pdir)) / "status.json"


def scratch_dir(pdir: Path | str, job_id: str) -> Path:
    return Path(pdir) / "cache" / "short" / job_id


def read_status(pdir: Path | str) -> dict[str, Any] | None:
    p = status_path(pdir)
    if not p.is_file():
        return None
    data = fsutil.read_json(p)
    return data if isinstance(data, dict) else None


def write_status(pdir: Path | str, doc: dict[str, Any]) -> Path:
    p = status_path(pdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": STATUS_SCHEMA,
        **doc,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    sstore.write_json_atomic(p, payload, levels=1)
    return p


def _mark_cancelled_unless_stale(pdir: Path) -> None:
    with _project_lock(pdir):
        cur = read_status(pdir) or {}
        if cur.get("state") != "stale":
            cur["state"] = "cancelled"
            cur["error"] = None
            write_status(pdir, cur)


def _update_status(pdir: Path, **updates: Any) -> dict[str, Any]:
    with _project_lock(pdir):
        cur = read_status(pdir) or {}
        cur.update(updates)
        write_status(pdir, cur)
        return cur


def _cleanup_scratch(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _short_part_error(exc: ShortError) -> PartError:
    return PartError(exc.code, exc.detail)


def _has_valid_saved_plan(pdir: Path) -> bool:
    p = short_dir(pdir) / "short.json"
    if not p.is_file():
        return False
    doc = fsutil.read_json(p)
    if not isinstance(doc, dict) or doc.get("schema") != short_plan.SCHEMA:
        return False
    try:
        outline = sstore.load_outline(pdir)
        short_plan.validate_plan(doc, pdir, outline, check_media=False)
        return True
    except Exception:  # noqa: BLE001
        return False


def published_export_info(pdir: Path, output_root: Path | None) -> dict[str, Any]:
    """Return export & output publication snapshot for `pdir` (never raises)."""
    pdir = Path(pdir)
    info: dict[str, Any] = {
        "export_fresh": False,
        "manifest": None,
        "source_rev": None,
        "output_root": str(output_root) if output_root is not None else None,
        "folder": None,
        "output_state": None,
        "owner_ok": False,
        "final_ok": False,
        "published": False,
    }
    m = export_run.read_manifest(pdir)
    if not isinstance(m, dict):
        return info
    info["manifest"] = m
    if export_run.stale_reason(pdir, m) is not None:
        return info
    if m.get("report_status") == "error":
        return info
    f, rev = short_publish.current_export_facts(pdir)
    info["source_rev"] = rev
    info["export_fresh"] = bool(rev)
    if output_root is None or not f.eligible or not rev:
        return info
    out_root = Path(output_root)
    if not out_root.is_dir():
        return info
    folder = folder_of(out_root, f.key)
    info["folder"] = str(folder)
    state = output_publish.read_state(folder)
    info["output_state"] = state
    if not isinstance(state, dict):
        return info
    if state.get("project") != pdir.name:
        return info
    info["owner_ok"] = True
    exp_part = (state.get("parts") or {}).get("export") or {}
    if exp_part.get("rev") != rev or exp_part.get("out_of_date"):
        return info
    info["final_ok"] = short_publish.final_matches_export(f, folder)
    info["published"] = info["export_fresh"] and info["owner_ok"] and info["final_ok"]
    return info


def is_current(pdir: Path, output_root: Path | None = None) -> bool:
    """True when `status.json` says `done` for the current `source_rev` and `short.mp4` exists."""
    pdir = Path(pdir)
    st = read_status(pdir)
    if not isinstance(st, dict) or st.get("state") != "done":
        return False
    rev = short_publish.current_source_rev(pdir)
    if not rev or st.get("source_rev") != rev:
        return False
    proj_mp4 = short_dir(pdir) / short_publish.SHORT_VIDEO
    if not proj_mp4.is_file() or proj_mp4.stat().st_size <= 0:
        return False
    if output_root is not None:
        pub = published_export_info(pdir, output_root)
        if pub["folder"] and pub["owner_ok"]:
            if not (Path(pub["folder"]) / short_publish.SHORT_VIDEO).is_file():
                return False
    return True


def public_status(pdir: Path, *, output_root: Path | None = None, manager=None) -> dict[str, Any] | None:
    """Return Short status payload for API/state/CLI, or None when no record exists and export isn't published."""
    pdir = Path(pdir)
    pid = pdir.name
    st = read_status(pdir)
    pub = published_export_info(pdir, output_root)
    mgr = manager or default_manager
    active_job = None
    try:
        active_job = mgr.active(pid, KIND)
    except Exception:  # noqa: BLE001
        active_job = None

    if st is None and active_job is None and not pub["published"]:
        return None

    source_rev = pub["source_rev"]
    state_name = "none"
    if active_job is not None:
        state_name = str(active_job.get("state") or "running")
    elif isinstance(st, dict):
        state_name = str(st.get("state") or "none")
        if state_name == "done" and source_rev and st.get("source_rev") != source_rev:
            state_name = "stale"
        elif state_name == "done" and not (short_dir(pdir) / short_publish.SHORT_VIDEO).is_file():
            state_name = "stale"

    proj_mp4 = short_dir(pdir) / short_publish.SHORT_VIDEO
    proj_txt = short_dir(pdir) / short_publish.SHORT_TEXT
    has_video = proj_mp4.is_file() and proj_mp4.stat().st_size > 0
    has_text = proj_txt.is_file()
    txt_content = None
    if has_text and state_name == "done":
        try:
            txt_content = proj_txt.read_text(encoding="utf-8")
        except OSError:
            txt_content = None

    return {
        "schema": STATUS_SCHEMA,
        "state": state_name,
        "source_rev": (st or {}).get("source_rev") or source_rev,
        "current_source_rev": source_rev,
        "current": bool(state_name == "done" and source_rev and (st or {}).get("source_rev") == source_rev and has_video),
        "job_id": (active_job or {}).get("id") or (st or {}).get("job_id"),
        "progress": (active_job or {}).get("progress") if active_job is not None else (1.0 if state_name == "done" else 0.0),
        "job": active_job,
        "provider": (st or {}).get("provider") or "chatterbox",
        "source_provider": (st or {}).get("source_provider") or short_audio.source_voice_provider(pdir),
        "duration": (st or {}).get("duration"),
        "frames": (st or {}).get("frames"),
        "error": (st or {}).get("error"),
        "warnings": list((st or {}).get("warnings") or []),
        "video": short_publish.SHORT_VIDEO if has_video else None,
        "text": short_publish.SHORT_TEXT if has_text else None,
        "text_content": txt_content,
        "video_url": f"/api/projects/{pid}/export/short/video" if has_video else None,
        "text_url": f"/api/projects/{pid}/export/short/text" if has_text else None,
        "published": bool(pub["published"]),
        "output_owner_ok": bool(pub["owner_ok"]),
        "has_plan": _has_valid_saved_plan(pdir),
    }


def _export_job_ok(pdir: Path, manifest: dict[str, Any], manager) -> bool:
    """Verify the manifest's `export_job_id` finished cleanly (never blindly trusting an interrupted export)."""
    ejid = manifest.get("export_job_id")
    if not isinstance(ejid, str) or not ejid:
        return True
    try:
        rec = manager.get(ejid)
    except Exception:  # noqa: BLE001
        return True
    if not isinstance(rec, dict):
        return True
    state = rec.get("state")
    if state == "done":
        return True
    if state == "interrupted":
        # Restart recovery: only accept when manifest is fresh and files already match.
        return export_run.stale_reason(pdir, manifest) is None
    return False


def _active_project_jobs(pid: str, pdir: Path, manager, script_jobs=None) -> list[dict[str, Any]]:
    active: list[dict[str, Any]] = []
    try:
        for j in manager.for_project(pid, pdir):
            if j.get("state") in ACTIVE_STATES:
                active.append(j)
    except Exception:  # noqa: BLE001
        pass
    if script_jobs is not None:
        try:
            for j in script_jobs.for_project(pid):
                if j.get("state") in ("queued", "running"):
                    active.append(j)
        except Exception:  # noqa: BLE001
            pass
    return active


def eligible_for_short(
    pdir: Path,
    output_root: Path | None,
    manager,
    *,
    script_jobs=None,
) -> tuple[bool, str | None, dict[str, Any]]:
    """Evaluate exact dispatcher eligibility rules from Section 1.3."""
    pdir = Path(pdir)
    if output_root is None or not Path(output_root).is_dir():
        return False, "no_output_root", {}

    m = export_run.read_manifest(pdir)
    if not isinstance(m, dict):
        return False, "no_export", {}
    if not m.get("short_requested"):
        return False, "not_requested", {}
    if export_run.stale_reason(pdir, m) is not None:
        return False, "export_stale", {}
    if m.get("report_status") == "error":
        return False, "export_error", {}
    if not _export_job_ok(pdir, m, manager):
        return False, "export_job_not_done", {}

    pub = published_export_info(pdir, output_root)
    if not pub["owner_ok"]:
        return False, "not_owner", pub
    if not pub["published"] or not pub["source_rev"]:
        return False, "not_published", pub

    rev = pub["source_rev"]
    if _active_project_jobs(pdir.name, pdir, manager, script_jobs=script_jobs):
        return False, "project_busy", pub

    st = read_status(pdir)
    if isinstance(st, dict) and st.get("source_rev") == rev:
        sstate = st.get("state")
        if sstate == "done" and (short_dir(pdir) / short_publish.SHORT_VIDEO).is_file():
            return False, "already_done", pub
        if sstate in ("queued", "running", "waiting"):
            return False, "already_running", pub
        if sstate in ("error", "cancelled", "needs_owner"):
            return False, "already_attempted", pub
        if sstate == "interrupted":
            if st.get("paid") or st.get("auto_recovery_attempted"):
                return False, "already_attempted", pub
            pub["is_recovery"] = True

    auto_doc, problem = auto_mod.read_project(pdir)
    if problem:
        return False, "auto_unreadable", pub
    if not auto_mod.spend_allowed(auto_doc, "machine_time"):
        return False, "spend_machine_denied", pub
    if not _has_valid_saved_plan(pdir) and not auto_mod.spend_allowed(auto_doc, "model"):
        return False, "spend_model_denied", pub

    return True, None, pub


def cancel_stale_short(pid: str, manager=None) -> bool:
    """Cancel any active Short job for `pid` so a new export / main run gets priority."""
    mgr = manager or default_manager
    try:
        active = mgr.active(pid, KIND)
    except Exception:  # noqa: BLE001
        return False
    if not active:
        return False
    jid = active.get("id")
    if not isinstance(jid, str) or not jid:
        return False
    pdir = None
    try:
        pdir = mgr._project_dir(pid)
        if pdir is not None:
            _update_status(pdir, state="stale", error=None)
    except Exception:  # noqa: BLE001
        pass
    return bool(mgr.cancel(jid))


def _build_parts(
    pdir: Path,
    *,
    source_rev: str,
    supplied_plan: dict[str, Any] | None,
    provider_name: str,
    source_provider: str | None,
    warnings: list[str],
    output_root: Path | None,
    paid: bool,
    provider_factory: Callable | None = None,
    aligner_factory: Callable | None = None,
    model_provider=None,
    model_spec: dict[str, Any] | None = None,
    decode_fn=None,
    tools: Tools | None = None,
    check_media: bool = True,
    enforce_duration: bool = True,
    allow_tempo_nudge: bool = True,
    min_match_ratio: float = short_audio.MIN_ALIGN_MATCH_RATIO,
    audio_fn: Callable | None = None,
    render_fn: Callable | None = None,
    mix_fn: Callable | None = None,
    verify_fn: Callable | None = None,
    publish_fn: Callable | None = None,
    music_library_rows: dict[str, dict[str, Any]] | None = None,
    music_root: Path | None = None,
    part_cls=None,
) -> list:
    PCls = part_cls or Part
    st: dict[str, Any] = {
        "plan": None,
        "resources": None,
        "vplan": None,
        "short_cfg": None,
        "aligner": None,
        "dry": None,
        "dry_dur": 0.0,
        "tempo": 1.0,
        "words": None,
        "shot_timings": None,
        "frames": 0,
        "duration": 0.0,
        "music_row": None,
        "qc": None,
        "scratch": None,
        "job_id": None,
    }

    def _init_scratch(ctx) -> Path:
        if st["scratch"] is None:
            st["job_id"] = getattr(ctx, "job_id", None) or f"short-{int(time.time() * 1000)}"
            sd = scratch_dir(pdir, st["job_id"])
            sd.mkdir(parents=True, exist_ok=True)
            st["scratch"] = sd
        return st["scratch"]

    def _check_cancel(ctx) -> None:
        if ctx.cancelled():
            raise ShortError("short_render_failed", "Short job cancelled", retry="later")

    def _guard(fn, *, error_code: str = "short_render_failed"):
        def wrapped(ctx):
            try:
                _init_scratch(ctx)
                if st["job_id"]:
                    _update_status(pdir, state="running", job_id=st["job_id"], source_rev=source_rev, error=None)
                return fn(ctx)
            except ShortError as exc:
                if ctx.cancelled():
                    _mark_cancelled_unless_stale(pdir)
                    _cleanup_scratch(st["scratch"]) if st["scratch"] else None
                    return None
                next_state = "needs_owner" if exc.code in ("spend_needs_human", "voice_not_configured", "azure_not_configured") else "error"
                _update_status(pdir, state=next_state, error=exc.to_dict())
                _cleanup_scratch(st["scratch"]) if st["scratch"] else None
                raise _short_part_error(exc) from exc
            except PartError as exc:
                if ctx.cancelled():
                    _mark_cancelled_unless_stale(pdir)
                else:
                    _update_status(pdir, state="error", error={"code": exc.code, "detail": exc.message})
                _cleanup_scratch(st["scratch"]) if st["scratch"] else None
                raise
            except BaseException as exc:
                if ctx.cancelled():
                    _mark_cancelled_unless_stale(pdir)
                else:
                    _update_status(pdir, state="error", error={"code": error_code, "detail": str(exc)[:300]})
                _cleanup_scratch(st["scratch"]) if st["scratch"] else None
                raise PartError(error_code, str(exc)[:300]) from exc
        return wrapped

    def do_plan(ctx):
        _check_cancel(ctx)
        ctx.progress(0.1, "Lập kế hoạch Short")
        outline = sstore.load_outline(pdir)
        narration = sstore.load_narration(pdir)
        if outline is None or narration is None:
            raise ShortError("short_plan_invalid", "Project outline or narration is missing")
        resources = short_plan.load_resources(pdir)
        st["resources"] = resources
        t = tools or Tools.from_settings(load_settings())
        plan_input = supplied_plan
        if plan_input is None and _has_valid_saved_plan(pdir):
            plan_input = fsutil.read_json(short_dir(pdir) / "short.json")
        norm_plan, _rep = short_plan.generate_plan(
            pdir,
            outline,
            narration,
            plan=plan_input,
            resources=resources,
            provider=model_provider,
            spec=model_spec,
            grounding_provider=model_provider if model_provider is not None else None,
            main_title=short_publish.resolve_related_title(pdir),
            check_media=check_media,
            ffprobe=t.ffprobe,
        )
        short_plan.save_plan(pdir, norm_plan)
        st["plan"] = norm_plan
        ctx.progress(1.0, "Xong kế hoạch Short")
        return {"title": norm_plan["title"]}

    def do_synth(ctx):
        _check_cancel(ctx)
        work = _init_scratch(ctx)
        ctx.progress(0.1, "Tổng hợp giọng đọc Short")
        if audio_fn is not None:
            res = audio_fn(pdir, st["plan"], work, ctx=ctx, provider_name=provider_name)
            st["audio_result"] = res
            ctx.progress(1.0, "Xong giọng đọc Short")
            return {"audio_duration": res.get("audio_duration")}

        server = voice_config.load_server_config()
        short_cfg = short_audio.make_short_voice_config(pdir)
        short_narration = short_audio.build_short_narration(st["plan"], project=pdir.name)
        worker = voice_config.voice_worker(server)
        try:
            vplan = make_voice_plan(
                pdir,
                cfg=short_cfg,
                provider=provider_name,
                worker=worker,
                narration=short_narration,
                need_approval=False,
            )
        except VoiceError as exc:
            code = "azure_not_configured" if provider_name == "azure_omni_vc" else "voice_not_configured"
            raise ShortError(code if "config" in exc.code or "not_configured" in exc.code else "short_audio_failed", exc.message) from exc

        # Resolve aligner up-front before spending synth time
        if aligner_factory is not None:
            aligner_obj = aligner_factory(short_cfg, server)
        else:
            try:
                aligner_obj = voice_align.choose(short_cfg, voice_config.aligner_config(server), language="en", force="whisper")
            except VoiceError as exc:
                raise ShortError("short_alignment_failed", exc.message) from exc
        if getattr(aligner_obj, "name", "") == "even" or getattr(aligner_obj, "quality", "") != "aligned":
            raise ShortError("short_alignment_failed", "EvenAligner fallback is disallowed for Shorts; Whisper is required")

        if provider_factory is not None:
            prov_obj = provider_factory(provider_name, server, short_cfg)
        else:
            try:
                prov_obj = resolve_voice_provider(provider_name, server, cfg=short_cfg)
            except VoiceError as exc:
                code = "azure_not_configured" if provider_name == "azure_omni_vc" else "short_audio_failed"
                raise ShortError(code, exc.message) from exc

        chunks_dir = voice_files.chunks_dir(work)
        chunks_dir.mkdir(parents=True, exist_ok=True)
        synth_res = prov_obj.synth(vplan.chunks, chunks_dir, ctx, work)
        _check_cancel(ctx)
        failed = {cid: info for cid, info in (synth_res or {}).items() if not info.get("ok")}
        if failed:
            first_err = next(iter(failed.values())).get("error", "chunk synthesis failed")
            raise ShortError("short_audio_failed", f"{len(failed)} Short voice chunk(s) failed: {first_err}")

        dec = decode_fn or decode_chunk
        try:
            dry = assemble_dry(work, vplan.chunks, vplan.settings, short_cfg, work, ctx=ctx, decode=dec)
        except VoiceError as exc:
            raise ShortError("short_audio_failed", exc.message) from exc

        dry_dur = float(dry["duration"])
        applied_tempo = float(vplan.settings["tempo"])
        if enforce_duration and allow_tempo_nudge and short_audio.HARD_DURATION_MIN <= dry_dur <= short_audio.HARD_DURATION_MAX:
            nudged = short_audio._nudge_tempo(applied_tempo, dry_dur)
            if nudged is not None:
                try:
                    dry2 = assemble_dry(work, vplan.chunks, {**vplan.settings, "tempo": nudged}, short_cfg, work, ctx=ctx, decode=dec)
                except VoiceError as exc:
                    raise ShortError("short_audio_failed", exc.message) from exc
                if short_audio.HARD_DURATION_MIN <= float(dry2["duration"]) <= short_audio.HARD_DURATION_MAX:
                    dry = dry2
                    dry_dur = float(dry["duration"])
                    applied_tempo = nudged

        if enforce_duration and not (short_audio.HARD_DURATION_MIN <= dry_dur <= short_audio.HARD_DURATION_MAX):
            raise ShortError(
                "short_duration_invalid",
                f"Short voice duration {dry_dur:.2f}s is outside allowed range [{short_audio.HARD_DURATION_MIN:.0f}, {short_audio.HARD_DURATION_MAX:.0f}]s",
                fields=["beats"],
            )

        st["vplan"] = vplan
        st["short_cfg"] = short_cfg
        st["aligner"] = aligner_obj
        st["dry"] = dry
        st["dry_dur"] = dry_dur
        st["tempo"] = applied_tempo
        ctx.progress(1.0, "Xong giọng đọc Short")
        return {"audio_duration": round(dry_dur, 4), "tempo": applied_tempo}

    def do_align(ctx):
        _check_cancel(ctx)
        work = _init_scratch(ctx)
        ctx.progress(0.1, "Căn thời gian từng từ")
        if audio_fn is not None:
            res = st["audio_result"]
            st["dry"] = {"dry_path": Path(res["dry_path"])}
            st["words"] = res["words"]
            st["shot_timings"] = res["shot_timings"]
            st["frames"] = int(res["frames"])
            st["duration"] = float(res["duration"])
            ctx.progress(1.0, "Xong căn thời gian")
            return {"frames": st["frames"], "duration": round(st["duration"], 4)}

        vplan = st["vplan"]
        dry = st["dry"]
        dry_dur = st["dry_dur"]
        aligner_obj = st["aligner"]
        try:
            heard = aligner_obj.heard(vplan.chunks, dry["spans"], dry["dry_path"], ctx, work)
        except VoiceError as exc:
            raise ShortError("short_alignment_failed", exc.message) from exc
        _check_cancel(ctx)

        words, stats = voice_align.build_words(vplan.chunks, dry["spans"], heard)
        beat_map = short_audio._word_beat_ids(vplan.chunks)
        for w, bid in zip(words, beat_map):
            w["beat"] = bid
        short_audio._validate_alignment(words, stats, st["plan"], dry_dur, min_match_ratio=min_match_ratio)
        tail_warnings = voice_align.detect_tail_warnings(vplan.chunks, dry["spans"], heard, dry["dry_path"])
        frames, duration, shot_timings = short_audio.compute_shot_timings(st["plan"], words, dry_dur, fps=short_audio.FPS)

        words_doc = {
            "schema": "bti.short.words/1",
            "duration": round(duration, 4),
            "audio_duration": round(dry_dur, 4),
            "frames": frames,
            "tempo": st["tempo"],
            "matched": stats["matched"],
            "total": stats["total"],
            "match_ratio": round(stats["matched"] / max(1, stats["total"]), 4),
            "tail_warnings": tail_warnings,
            "words": words,
            "shots": shot_timings,
        }
        sstore.write_json_atomic(work / "words.json", words_doc, levels=2)
        st["words"] = words
        st["shot_timings"] = shot_timings
        st["frames"] = frames
        st["duration"] = duration
        ctx.progress(1.0, "Xong căn thời gian")
        return {"frames": frames, "duration": round(duration, 4), "match_ratio": words_doc["match_ratio"]}

    def do_render(ctx):
        _check_cancel(ctx)
        work = _init_scratch(ctx)
        pic_mp4 = work / "picture.mp4"
        ctx.progress(0.05, "Dựng hình dọc 9:16")
        if render_fn is not None:
            res = render_fn(st["plan"], st["shot_timings"], st["words"], st["resources"], pic_mp4, ctx=ctx)
        else:
            res = short_render.render_picture(
                st["plan"],
                st["shot_timings"],
                st["words"],
                st["resources"],
                pic_mp4,
                tools=tools,
                ctx=ctx,
                progress_cb=lambda frac, msg: ctx.progress(frac, msg),
            )
        st["picture_mp4"] = pic_mp4
        if isinstance(res, dict) and res.get("head_warnings"):
            warnings.append("head_clipping_warning")
        ctx.progress(1.0, "Xong dựng hình")
        return {"frames": st["frames"]}

    def do_mix(ctx):
        _check_cancel(ctx)
        work = _init_scratch(ctx)
        mix_m4a = work / "mix.m4a"
        ctx.progress(0.1, "Trộn nhạc nền và chuẩn hóa âm lượng")
        t = tools or Tools.from_settings(load_settings())
        music_choice = short_audio.select_music_cue(
            pdir,
            st["duration"],
            st["words"],
            library_rows=music_library_rows,
            music_root=music_root,
        )
        if music_choice is not None:
            st["music_row"] = music_choice[2]
        if mix_fn is not None:
            res = mix_fn(t.ffmpeg, st["dry"]["dry_path"], mix_m4a, st["duration"], music_choice=music_choice, workdir=work)
        else:
            res = short_audio.mix_short_audio(
                t.ffmpeg,
                st["dry"]["dry_path"],
                mix_m4a,
                st["duration"],
                music_choice=music_choice,
                workdir=work,
            )
        st["mix_m4a"] = mix_m4a
        ctx.progress(1.0, "Xong âm thanh")
        return {"voice_only": bool(res.get("voice_only")) if isinstance(res, dict) else False}

    def do_verify(ctx):
        _check_cancel(ctx)
        work = _init_scratch(ctx)
        partial_mp4 = work / "short.partial.mp4"
        ctx.progress(0.2, "Ghép video và kiểm tra chất lượng")
        t = tools or Tools.from_settings(load_settings())
        short_render.mux_video_audio(st["picture_mp4"], st["mix_m4a"], partial_mp4, tools=t)
        if verify_fn is not None:
            qc = verify_fn(partial_mp4)
        else:
            qc = short_render.verify_video(partial_mp4, tools=t)
        st["partial_mp4"] = partial_mp4
        st["qc"] = qc
        ctx.progress(1.0, "Đạt kiểm tra chất lượng")
        return {"duration": qc.get("duration"), "lufs": qc.get("lufs")}

    def do_publish(ctx):
        _check_cancel(ctx)
        ctx.progress(0.2, "Phát hành Short")
        pub_fn = publish_fn or short_publish.publish_short
        res = pub_fn(
            pdir,
            output_root,
            partial_mp4=st["partial_mp4"],
            plan=st["plan"],
            source_rev=source_rev,
            qc=st["qc"],
            frames=st["frames"],
            job_id=st["job_id"],
            provider=provider_name,
            source_provider=source_provider,
            music_row=st["music_row"],
            warnings=warnings,
            write_status=True,
        )
        _cleanup_scratch(st["scratch"])
        ctx.progress(1.0, "Đã phát hành Short")
        return {
            "published": bool(res.get("published")),
            "video": short_publish.SHORT_VIDEO,
            "text": short_publish.SHORT_TEXT,
            "duration": st["qc"].get("duration"),
            "source_rev": source_rev,
        }

    return [
        PCls(key="plan", title="Lập kế hoạch Short", run=_guard(do_plan, error_code="short_plan_invalid"), heavy=False, est_seconds=60),
        PCls(key="synth", title="Tổng hợp giọng đọc", run=_guard(do_synth, error_code="short_audio_failed"), heavy=True, est_seconds=180),
        PCls(key="align", title="Căn thời gian từng từ", run=_guard(do_align, error_code="short_alignment_failed"), heavy=True, est_seconds=60),
        PCls(key="render", title="Dựng hình dọc 9:16", run=_guard(do_render, error_code="short_render_failed"), heavy=True, est_seconds=180),
        PCls(key="mix", title="Trộn âm thanh", run=_guard(do_mix, error_code="short_audio_failed"), heavy=False, est_seconds=60),
        PCls(key="verify", title="Ghép và kiểm tra QC", run=_guard(do_verify, error_code="short_qc_failed"), heavy=False, est_seconds=30),
        PCls(key="publish", title="Phát hành Short", run=_guard(do_publish, error_code="short_publish_failed"), heavy=False, est_seconds=15),
    ]


def start_short(
    pdir: Path,
    manager=None,
    *,
    actor: str = "cli:short",
    force: bool = False,
    plan: dict[str, Any] | None = None,
    paid: bool = False,
    confirm_paid: bool = False,
    output_root: Path | None = None,
    is_recovery: bool = False,
    **part_kwargs: Any,
) -> dict[str, Any]:
    """Start or reuse a Short longjob for `pdir` (idempotent per `source_rev`)."""
    pdir = Path(pdir)
    pid = pdir.name
    mgr = manager or default_manager

    if paid:
        if actor != "human":
            raise ShortError(
                "spend_needs_human",
                "Paid Azure Short voice requires the owner on the Export page.",
                retry="no",
                fix="Ask the owner to click the paid Azure button on the Export page.",
            )
        if not confirm_paid:
            raise ShortError(
                "confirm_required",
                "confirm_paid: true is required for paid Azure Short voice.",
                retry="after_fix",
                fix="Confirm paid Azure spending in the UI before calling generate-final.",
            )

    with _project_lock(pdir):
        m = export_run.read_manifest(pdir)
        if not isinstance(m, dict) or export_run.stale_reason(pdir, m) is not None or m.get("report_status") == "error":
            raise ShortError("short_not_published", "Main video export is missing, stale, or failed.")
        f, source_rev = short_publish.current_export_facts(pdir)
        if not source_rev:
            raise ShortError("short_not_published", "Main video export revision cannot be determined.")

        if output_root is not None:
            pub = published_export_info(pdir, output_root)
            if pub["output_state"] is None:
                raise ShortError("short_not_published", "Main video has not been published to output/ yet.")
            if not pub["owner_ok"]:
                raise ShortError("short_output_owner", f"Output folder belongs to another project.")
            if not pub["published"]:
                raise ShortError("short_not_published", "Published final.mp4 is missing or out of date.")

        # Idempotency check against active job + status.json
        active = mgr.active(pid, KIND)
        if active is not None:
            if (active.get("meta") or {}).get("source_rev") == source_rev:
                return {"job_id": active["id"], "job": active, "reused": True}
            # Stale running short for older revision: cancel so new revision takes over cleanly
            mgr.cancel(active["id"])

        cur_st = read_status(pdir)
        if (
            not force
            and isinstance(cur_st, dict)
            and cur_st.get("state") == "done"
            and cur_st.get("source_rev") == source_rev
            and (short_dir(pdir) / short_publish.SHORT_VIDEO).is_file()
        ):
            return {
                "state": "done",
                "reused": True,
                "video": short_publish.SHORT_VIDEO,
                "text": short_publish.SHORT_TEXT,
                "source_rev": source_rev,
            }

        req_provider = "azure_omni_vc" if paid else "chatterbox"
        provider_name, source_provider, warnings = short_audio.choose_voice_provider(
            pdir,
            requested_provider=req_provider,
            allow_paid=bool(paid and confirm_paid),
        )

        # Pre-validate supplied plan synchronously so invalid plans fail immediately without creating a job
        validated_plan = None
        if plan is not None:
            outline = sstore.load_outline(pdir)
            resources = short_plan.load_resources(pdir)
            norm = short_plan.resolve_animation_ids(plan, resources)
            short_plan.validate_plan(
                norm,
                pdir,
                outline,
                resources=resources,
                check_media=bool(part_kwargs.get("check_media", True)),
                ffprobe=(part_kwargs.get("tools") or None) and part_kwargs["tools"].ffprobe,
            )
            validated_plan = norm

        parts = _build_parts(
            pdir,
            source_rev=source_rev,
            supplied_plan=validated_plan,
            provider_name=provider_name,
            source_provider=source_provider,
            warnings=warnings,
            output_root=output_root,
            paid=paid,
            **part_kwargs,
        )
        meta = {
            "source_rev": source_rev,
            "provider": provider_name,
            "source_provider": source_provider,
            "actor": actor,
            "paid": paid,
        }
        try:
            job = mgr.start(kind=KIND, pid=pid, project_dir=pdir, parts=parts, meta=meta, parallel=1)
        except Busy as exc:
            existing = getattr(exc, "job", None)
            if isinstance(existing, dict):
                return {"job_id": existing["id"], "job": existing, "reused": True}
            raise ShortError("busy", "A Short job is already running for this project.", retry="later") from exc

        write_status(pdir, {
            "source_rev": source_rev,
            "state": "queued",
            "job_id": job["id"],
            "provider": provider_name,
            "source_provider": source_provider,
            "duration": None,
            "frames": None,
            "error": None,
            "warnings": warnings,
            "paid": paid,
            "auto_recovery_attempted": bool(is_recovery),
        })
        return {"job_id": job["id"], "job": job}


class ShortDispatcher:
    """Single lightweight daemon thread scanning eligible post-export projects."""

    def __init__(
        self,
        projects_root: Path,
        output_root: Path | None,
        manager=None,
        *,
        script_jobs=None,
        interval_s: float = RECOVERY_INTERVAL_S,
        starter: Callable[..., dict[str, Any]] | None = None,
    ):
        self.projects_root = Path(projects_root)
        self.output_root = Path(output_root) if output_root is not None else None
        self.manager = manager or default_manager
        self.script_jobs = script_jobs
        self.interval_s = float(interval_s)
        self._starter = starter or start_short
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self.output_root is None:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.set()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="bti-short-dispatcher")
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            t = self._thread
            self._stop.set()
            self._wake.set()
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        with self._lock:
            self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def scan_once(self) -> list[str]:
        """Inspect project directories once and dispatch at most one eligible Short per project."""
        if self.output_root is None or not self.output_root.is_dir() or not self.projects_root.is_dir():
            return []
        started: list[str] = []
        try:
            entries = sorted(self.projects_root.iterdir())
        except OSError:
            return []
        for pdir in entries:
            if self._stop.is_set():
                break
            if not pdir.is_dir() or pdir.is_symlink():
                continue
            try:
                ok, _why, info = eligible_for_short(pdir, self.output_root, self.manager, script_jobs=self.script_jobs)
                if not ok:
                    continue
                res = self._starter(
                    pdir,
                    self.manager,
                    actor="agent:auto",
                    force=False,
                    output_root=self.output_root,
                    is_recovery=bool(info.get("is_recovery")),
                )
                if res.get("job_id") and not res.get("reused"):
                    started.append(pdir.name)
            except Exception:  # noqa: BLE001 - isolated per project
                log.warning("short dispatcher failed for %s", pdir.name, exc_info=True)
        return started

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=self.interval_s)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self.scan_once()
            except Exception:  # noqa: BLE001
                log.warning("short dispatcher scan error", exc_info=True)
