"""The export as one long job (design section 4 and 8): description and chapter metadata first, then the render parts (heavy, resumable), the join, the mux, and the checks that publish the files.

    start(project_dir)  -> the long-job record      state(project_dir) -> {"state": none|running|stale|done, "detail": ...}
    plan_for(project_dir)  what will be made and how long it should take
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace
from pathlib import Path

from bti.editor.common import compute_rev, file_signature, read_json, storyboard_approval
from bti.identity import end_screen
from bti.script import store

from . import check, describe, mux, partkey, plan, render
from .errors import ExportError, part_error
from .settings import Settings, load_settings, select_encoder
from bti.fsio import atomic_replace

KIND = "export"
SCHEMA = "bti.export/1"
FILE_NAMES = ("video", "description", "chapters")


# ---------------------------------------------------------------------------------------------------------------- paths
def export_dir(project_dir: Path) -> Path:
    return Path(project_dir) / "export"


def cache_dir(project_dir: Path) -> Path:
    return Path(project_dir) / "cache" / "export"


def manifest_path(project_dir: Path) -> Path:
    return export_dir(project_dir) / "export.json"


def file_names(pid: str) -> dict:
    return {"video": pid + ".mp4", "description": "description.txt", "chapters": "chapters.txt"}


def read_manifest(project_dir: Path) -> dict | None:
    """The manifest, or None when there is none or it cannot be read (the export is then simply "not made")."""
    try:
        d = store.read_object(manifest_path(project_dir), "export")
    except store.DocumentCorrupt:
        return None
    return d if isinstance(d, dict) and d.get("schema") == SCHEMA else None


# --------------------------------------------------------------------------------------------------------------- inputs
@dataclass
class Inputs:
    storyboard: dict
    rev: str
    timing: dict
    audio: Path
    audio_sig: str
    project_meta: dict
    music: dict | None = None


def _inside(project_dir: Path, rel) -> Path | None:
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or "\\" in rel or ".." in rel.split("/"):
        return None
    p = (Path(project_dir) / rel)
    try:
        if not p.resolve().is_relative_to(Path(project_dir).resolve()):
            return None
    except OSError:
        return None
    return p


def load_inputs(project_dir: Path, *, need_approval: bool = True) -> Inputs:
    """The approved storyboard, the mix and the timing, or an ExportError that says which one is missing."""
    project_dir = Path(project_dir)
    try:
        sb = read_json(project_dir / "storyboard.json")
    except FileNotFoundError:
        raise ExportError("no_storyboard", "there is no storyboard yet", 409)
    except (OSError, ValueError):
        raise ExportError("storyboard_unreadable", "storyboard.json cannot be read", 409)
    if not isinstance(sb, dict):
        raise ExportError("storyboard_unreadable", "storyboard.json cannot be read", 409)
    ap = storyboard_approval(sb)
    if need_approval and ap != "fresh":
        raise ExportError("not_approved" if ap == "none" else "approval_stale",
                          "the storyboard is not approved" if ap == "none" else "the storyboard changed after it was approved", 409)
    audio = _inside(project_dir, sb.get("audio") or "audio/mix.m4a")
    if audio is None or not audio.is_file():
        raise ExportError("no_audio", "the audio mix is missing", 409)
    tpath = _inside(project_dir, sb.get("timing") or "timing.json")
    try:
        timing = read_json(tpath) if tpath is not None and tpath.is_file() else None
    except (OSError, ValueError):
        timing = None
    if not isinstance(timing, dict) or not isinstance(timing.get("words"), list) or not timing["words"]:
        raise ExportError("no_timing", "timing.json is missing or has no words", 409)
    try:
        meta = store.read_object(project_dir / "project.json", "project") or {}
    except store.DocumentCorrupt:
        meta = {}
    if not any(c.get("role") == "outro" for c in (timing.get("chapters") or [])):
        from bti.visual.helpers import timing_with_chapter_roles
        try:
            role_timing = timing_with_chapter_roles(timing, project_dir)
        except store.DocumentCorrupt:
            pass
        else:
            if any(c.get("role") == "outro" for c in role_timing["chapters"]):
                timing = role_timing
    return Inputs(sb, compute_rev(sb), timing, audio, file_signature(audio), meta)


_TIMELINES: dict[tuple, tuple] = {}


def _timing_sig(project_dir: Path) -> str:
    p = Path(project_dir) / "timing.json"
    try:
        return file_signature(p) if p.is_file() else "none"
    except OSError:
        return "none"


def engine_timeline(project_dir: Path, rev: str) -> tuple[list[float], float]:
    """(shot start times, end of the video) from the engine, cached per storyboard revision and timing signature."""
    key = (str(Path(project_dir).resolve()), rev, _timing_sig(project_dir))
    if key not in _TIMELINES:
        from bti.engine.api import open_project
        r = open_project(Path(project_dir)).resolve()
        while len(_TIMELINES) >= 8:
            _TIMELINES.pop(next(iter(_TIMELINES)))
        _TIMELINES[key] = ([float(s["_t0"]) for s in r["shots"]], float(r["end"]["_t"]))
    return _TIMELINES[key]


def _part_ready(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def part_keys_for(project_dir: Path, inp: Inputs, specs, settings: Settings) -> list[str]:
    encoder = settings.encoder or select_encoder(settings)[0]
    return partkey.part_keys(project_dir, inp.storyboard, inp.timing, specs, width=settings.width,
                             encoder=encoder)


def _plan_note_vi(to_render: int, reused: int, total: int) -> str:
    if to_render == 0:
        return "Dùng lại cả %d đoạn (không cần dựng lại)" % total
    if reused == 0:
        return "Sẽ dựng mới %d/%d đoạn" % (total, total)
    return "Sẽ dựng mới %d đoạn, dùng lại %d đoạn đã có" % (to_render, reused)


def _done_summary_vi(rendered: int, reused: int) -> str:
    if rendered == 0:
        return "Xong: dùng lại cả %d đoạn (không phải dựng lại)." % reused
    if reused == 0:
        return "Xong: đã dựng mới %d đoạn (dùng lại 0 đoạn)." % rendered
    return "Xong: đã dựng mới %d đoạn, dùng lại %d đoạn." % (rendered, reused)


def get_manager():
    from bti.longjob import manager
    return manager


def _active(manager, pid: str):
    try:
        a = manager.active(pid, kind=KIND)
    except TypeError:
        a = manager.active(pid, KIND)
    if isinstance(a, (list, tuple)):
        a = a[0] if a else None
    return a or None


# ------------------------------------------------------------------------------------------------------------------ plan
def plan_for(project_dir: Path, settings: Settings | None = None, timeline=None, inputs: Inputs | None = None) -> dict:
    """What will be made: length, parts (and how many already exist), estimate in seconds, assets used, flagged assets."""
    settings = settings or load_settings()
    inp = inputs or load_inputs(project_dir)
    starts, end = (timeline or engine_timeline)(project_dir, inp.rev)
    parts = plan.plan_parts(starts, end, settings.fps, settings.part_seconds)
    encoder, _ = select_encoder(settings)
    pdir = cache_dir(project_dir) / "parts"
    keys = part_keys_for(project_dir, inp, parts, replace(settings, encoder=encoder))
    have = [p for p, k in zip(parts, keys) if _part_ready(pdir / plan.part_filename(p, k))]
    todo = sum(p.seconds for p in parts if p not in have)
    assets = inp.storyboard.get("assets") or {}
    used = describe.used_assets(inp.storyboard)
    return {"duration": round(end, 3), "frames": plan.total_frames(end, settings.fps), "parts": len(parts), "parts_done": len(have),
            "parts_reused": len(have), "parts_to_render": len(parts) - len(have),
            "part_seconds": [round(p.seconds, 1) for p in parts], "estimate_seconds": plan.estimate_seconds(todo, settings.render_speed),
            "assets_used": len(used), "flagged": [k for k in used if isinstance(assets[k].get("credit"), dict) and assets[k]["credit"].get("flag") in describe.FLAGS],
            "storyboard_rev": inp.rev}


# ----------------------------------------------------------------------------------------------------------------- state
def state(project_dir, manager=None) -> dict:
    """Cheap: reads the manifest, the storyboard and the audio's signature; no ffprobe, no engine."""
    project_dir = Path(project_dir)
    pid = project_dir.name
    try:
        mgr = manager or get_manager()
        if _active(mgr, pid):
            return {"state": "running", "detail": "Đang xuất video."}
    except Exception:   # noqa: BLE001 - the long-job runner may not exist yet; the state is then computed from the files
        pass
    m = read_manifest(project_dir)
    if m is None:
        return {"state": "none", "detail": "Chưa xuất video."}
    reason = stale_reason(project_dir, m)
    if reason:
        return {"state": "stale", "detail": {"storyboard": "Cần xuất lại: storyboard đã đổi sau lần xuất trước (chỉ dựng lại các đoạn đã đổi).",
                                             "audio": "Cần xuất lại: giọng đọc đã đổi sau lần xuất trước.",
                                             "music": "Cần xuất lại: nhạc đã thay đổi.",
                                             "files": "Cần xuất lại: tệp đã xuất không còn đủ."}[reason], "reason": reason}
    return {"state": "done", "detail": "Đã xuất video."}


def stale_reason(project_dir: Path, m: dict) -> str | None:
    """None when the manifest still describes the project: `storyboard` (another revision), `audio` (another file) or `files`."""
    project_dir = Path(project_dir)
    names = m.get("files") if isinstance(m.get("files"), dict) else {}
    if not all(isinstance(names.get(k), str) and (export_dir(project_dir) / names[k]).is_file() for k in FILE_NAMES):
        return "files"
    try:
        sb = read_json(project_dir / "storyboard.json")
    except (OSError, ValueError):
        return "storyboard"
    if not isinstance(sb, dict) or compute_rev(sb) != m.get("storyboard_rev"):
        return "storyboard"
    audio = _inside(project_dir, sb.get("audio") or "audio/mix.m4a")
    try:
        if audio is None or file_signature(audio) != m.get("audio_sig"):
            return "audio"
    except OSError:
        return "audio"
    try:
        from bti.music.export import signature as music_signature
        if music_signature(project_dir) != m.get("music_sig"):
            return "music"
    except Exception:
        return "music"
    return None


# ------------------------------------------------------------------------------------------------------------------ start
def start(project_dir: Path, *, manager=None, tools: render.Tools | None = None, settings: Settings | None = None,
          timeline=None, part_cls=None) -> dict:
    """Checks the inputs, plans the parts and starts the long job. Raises ExportError (409) when the project is not ready or
    already exporting. Starting again after a stop or a restart is the resume: parts whose content key already has a file are reused."""
    project_dir = Path(project_dir)
    pid = project_dir.name
    settings = settings or load_settings()
    tools = tools or render.Tools.from_settings(settings)
    inp = load_inputs(project_dir)
    from bti.draft import retime          # introflow: a storyboard that does not fit the voice is not exported (the action storyboard.retime fixes it)
    off = retime.project_off_voice(project_dir, inp.storyboard)
    if off:
        raise ExportError("storyboard_off_voice", retime.off_voice_message(off), 409, problems=off[:20])
    starts, end = (timeline or engine_timeline)(project_dir, inp.rev)
    try:
        from bti.music.export import prepare as prepare_music
        inp.music = prepare_music(project_dir, inp.timing, inp.storyboard, end)
    except Exception as exc:
        raise ExportError("music_invalid", "music cannot be prepared: %s" % exc, 409) from exc
    specs = plan.plan_parts(starts, end, settings.fps, settings.part_seconds)
    encoder, fallback_reason = select_encoder(settings)
    settings = replace(settings, encoder=encoder)
    keys = part_keys_for(project_dir, inp, specs, settings)
    pdir = cache_dir(project_dir) / "parts"
    reused = sum(1 for s, k in zip(specs, keys) if _part_ready(pdir / plan.part_filename(s, k)))
    mgr = manager or get_manager()
    try:
        from bti.shorts.job import cancel_stale_short
        cancel_stale_short(pid, mgr)
    except Exception:   # noqa: BLE001 - cancelling a stale Short never blocks export
        pass
    job_parts = build_parts(project_dir, inp, specs, end, tools, settings, part_cls, keys=keys, fallback_reason=fallback_reason)
    try:
        return mgr.start(kind=KIND, pid=pid, project_dir=project_dir, parts=job_parts,
                         meta={"storyboard_rev": inp.rev, "duration": end, "parts": len(specs),
                               "parts_reused": reused, "parts_to_render": len(specs) - reused})
    except Exception as e:   # noqa: BLE001
        if type(e).__name__ == "Busy":
            raise ExportError("busy", "this project is already being exported", 409)
        raise


def _part_cls(part_cls):
    if part_cls is not None:
        return part_cls
    from bti.longjob import Part
    return Part


def build_parts(project_dir: Path, inp: Inputs, specs, end: float, tools: render.Tools, settings: Settings, part_cls=None, *,
                keys: list[str] | None = None, fallback_reason: str | None = None) -> list:
    """The parts of the job. They share `st`, a dict of what the earlier parts made."""
    if settings.encoder is None:
        encoder, fallback_reason = select_encoder(settings)
        settings = replace(settings, encoder=encoder)
    Part = _part_cls(part_cls)
    pid = Path(project_dir).name
    cdir, pdir = cache_dir(project_dir), cache_dir(project_dir) / "parts"
    names = file_names(pid)
    frames = plan.total_frames(end, settings.fps)
    keys = list(keys) if keys is not None else part_keys_for(project_dir, inp, specs, settings)
    initial_reused = sum(1 for s, k in zip(specs, keys) if _part_ready(pdir / plan.part_filename(s, k)))
    initial_todo = len(specs) - initial_reused
    st: dict = {"did_render": set(), "parts_info": [], "parts_reused": initial_reused, "parts_rendered": 0, "t0": time.time()}
    n = len(specs)

    def prepare(ctx):
        ctx.progress(0.1)
        if fallback_reason:
            ctx.log(f"Dùng x264 vì {fallback_reason}")
        from bti.engine.api import open_project
        st["render_warnings"] = open_project(project_dir).identity_text_warnings(inp.storyboard)
        for warning in st["render_warnings"]:
            item = warning.get("overlay", warning["shot"])
            ctx.log("Không đủ chỗ để hiện chữ ở %s (%s, %s)." % (item, warning["technique"], warning["field"]))
        from bti.title import chosen_text                  # titlestep: the first line of the description is the video's title
        d = describe.build_description(inp.storyboard, inp.timing, inp.project_meta, duration=end, titles=describe.library_titles(), video_title=chosen_text(project_dir))
        if inp.music and inp.music["credits"]:
            d["description"] = d["description"].rstrip() + "\n\nMusic:\n" + "\n".join(inp.music["credits"]) + "\n"
        st["desc"] = d
        st["marks"] = mux.chapter_marks(inp.timing.get("chapters"), end)      # the marks inside the file stay as they are
        st["merged"] = d["merged_chapters"]
        ctx.log("%d chapters, %d credit lines; parts: %d to render, %d reused (of %d)" % (len(st["marks"]), len(d["credits"]), initial_todo, initial_reused, n))
        ctx.progress(1.0, _plan_note_vi(initial_todo, initial_reused, n))
        return {"chapters": len(st["marks"]), "parts_total": n, "parts_to_render": initial_todo, "parts_reused": initial_reused}

    def render_spec(ctx, spec, *, force=False):
        result = render.render_part(ctx, tools, settings, project_dir, spec, keys[spec.index], pdir, force=force)
        if not result.get("cancelled") and not result["skipped"]:
            st["did_render"].add(spec.index)
        return result

    def make_render(spec):
        def run(ctx):
            nonlocal settings, keys
            if ctx.cancelled():
                return None
            try:
                result = render_spec(ctx, spec)
            except ExportError as exc:
                if settings.encoder != "amf" or not (exc.extra.get("amf_failed") or exc.code == "frames_mismatch"):
                    raise
                st["encoder_fallback"] = {"from": "amf", "part": spec.index + 1, "reason": exc.message}
                ctx.log(f"h264_amf gặp lỗi ở đoạn {spec.index + 1}, chuyển sang x264 cho cả video: {exc.message}")
                settings = replace(settings, encoder="x264")
                keys = part_keys_for(project_dir, inp, specs, settings)
                st["did_render"].clear()
                result = render_spec(ctx, spec, force=True)
                # Earlier rows may have rendered or reused AMF. Fill their x264 slots while this part holds the heavy slot.
                for earlier in specs[:spec.index]:
                    if ctx.cancelled() or render_spec(ctx, earlier).get("cancelled"):
                        return None
            return None if result.get("cancelled") else result
        return run

    def join(ctx):
        if ctx.cancelled():
            return None
        files = [pdir / plan.part_filename(s, k) for s, k in zip(specs, keys)]
        for f in files:
            if not f.is_file():
                raise ExportError("part_missing", "a render part is missing: " + f.name, 500)
        parts_info = []
        for s, k in zip(specs, keys):
            reused = s.index not in st["did_render"]
            parts_info.append({"index": s.index + 1, "f0": s.f0, "f1": s.f1, "key": k, "file": plan.part_filename(s, k), "skipped": reused, "reused": reused})
        reused_n = sum(1 for p in parts_info if p["reused"])
        rendered_n = len(parts_info) - reused_n
        st["parts_info"] = parts_info
        st["parts_reused"] = reused_n
        st["parts_rendered"] = rendered_n
        ctx.progress(0.1, "Ghép %d đoạn (dựng mới %d, dùng lại %d)" % (n, rendered_n, reused_n))
        out = cdir / "video_all.mp4"
        r = render.join_parts(ctx, tools, files, out, frames, cdir)
        if r.get("cancelled"):
            return None
        keep = {f.name for f in files}
        for old in pdir.glob("part_*.mp4"):
            if old.name not in keep and ".partial" not in old.name:
                old.unlink(missing_ok=True)
        ctx.log("joined %d parts (%d rendered, %d reused)" % (n, rendered_n, reused_n))
        ctx.progress(1.0, "Đã ghép %d đoạn (dựng mới %d, dùng lại %d)" % (n, rendered_n, reused_n))
        st["video"] = out
        return r

    def do_mux(ctx):
        if ctx.cancelled():
            return None
        video = st["video"]
        store.write_text_atomic(cdir / "chapters.ffmeta", mux.ffmetadata(st["marks"], str(inp.storyboard.get("title") or "")), 2)
        try:
            ainfo = check.probe(tools.ffprobe, inp.audio)
            codec = (ainfo.get("audio") or {}).get("codec")
            st["audio_duration"] = ainfo.get("duration")
        except check.ToolError:
            codec = None
        source_audio = inp.audio
        if inp.music and inp.music["cues"]:
            from bti.music.mix import mix_command
            mixed = cdir / "music-mix.partial.m4a"
            mixed.unlink(missing_ok=True)
            lines = []
            rc = ctx.run_process(mix_command(tools.ffmpeg, inp.audio, inp.music["cues"], mixed, end), cwd=str(cdir), env=tools.env,
                                 on_line=lambda ln: lines.append(ln.strip()[:200]) if ln.strip() else None)
            if ctx.cancelled():
                mixed.unlink(missing_ok=True)
                return None
            if rc != 0:
                mixed.unlink(missing_ok=True)
                raise ExportError("mux_failed", "music mix failed: " + " | ".join(lines[-3:])[-250:], 500)
            source_audio, codec = mixed, "aac"
        tmp = cdir / "final.partial.mp4"
        tmp.unlink(missing_ok=True)
        pad = bool(end_screen.shot_of(inp.storyboard) and source_audio == inp.audio)
        cmd = mux.mux_command(tools.ffmpeg, video, source_audio, cdir / "chapters.ffmeta", tmp, end,
                              audio_copy=(codec == "aac"), language=settings.language, pad_audio=pad)
        tail: list[str] = []
        rc = ctx.run_process(cmd, cwd=str(cdir), env=tools.env, on_line=lambda ln: tail.append(ln.strip()[:200]) if ln.strip() else None)
        if ctx.cancelled():
            tmp.unlink(missing_ok=True)
            return None
        if rc != 0:
            tmp.unlink(missing_ok=True)
            raise ExportError("mux_failed", "the final mux failed: " + " | ".join(tail[-3:])[-250:], 500)
        st["final"] = tmp
        ctx.progress(1.0)
        return {"file": tmp.name}

    def finish(ctx):
        if ctx.cancelled():
            return None
        final = st["final"]
        info = check.probe(tools.ffprobe, final)
        ctx.progress(0.3, "Đo độ lớn tiếng")
        try:
            loud = check.measure_loudness(tools.ffmpeg, final)
        except check.ToolError as e:
            ctx.log("loudness not measured: %s" % e)
            loud = None
        audio_duration = st.get("audio_duration")
        if end_screen.is_enabled(inp.storyboard):
            audio_duration = (info.get("audio") or {}).get("duration")
        black_segments = check.detect_black_segments(
            final,
            ffmpeg=tools.ffmpeg,
            total_dur=info.get("duration") or end,
        )
        card = check.report_card(info, loud, expected_frames=frames, expected_duration=end, fps=settings.fps,
                                  audio_duration=audio_duration, merged_chapters=st.get("merged", 0),
                                  black_segments=black_segments)
        ctx.progress(0.7, "Lưu tệp")
        d = st["desc"]
        parts_info = st["parts_info"]
        rendered_n = st["parts_rendered"]
        reused_n = st["parts_reused"]
        manifest = {"schema": SCHEMA, "pid": pid, "slug": pid, "storyboard_rev": inp.rev, "audio_sig": inp.audio_sig,
                    "audio_file": inp.storyboard.get("audio") or "audio/mix.m4a", "duration": round(end, 3), "frames": frames, "fps": settings.fps,
                    "width": settings.width, "encoder": settings.encoder, "chapters": len(st["marks"]), "chapters_merged": st.get("merged", 0),
                    "parts": parts_info, "parts_total": len(parts_info), "parts_rendered": rendered_n, "parts_reused": reused_n,
                    "files": names, "report": card, "report_status": check.worst(card), "loudness": loud,
                    "credits": d["credits"], "notes": d["notes"], "created": store.now_iso(), "seconds": round(time.time() - st["t0"], 1),
                    "export_job_id": getattr(ctx, "job_id", None), "short_requested": True}
        if st["render_warnings"]:
            manifest["render_warnings"] = st["render_warnings"]
        if inp.music is not None:
            manifest["music_sig"] = inp.music["signature"]
        if "encoder_fallback" in st:
            manifest["encoder_fallback"] = st["encoder_fallback"]
        elif fallback_reason:
            manifest["encoder_fallback"] = {"from": "amf", "reason": fallback_reason}
        edir = export_dir(project_dir)
        with store.script_lock(project_dir):
            if not Path(project_dir).is_dir():
                raise ExportError("project_gone", "the project was removed", 404)
            store.make_parent(edir / "x", 1)
            manifest_path(project_dir).unlink(missing_ok=True)        # while the files change the export is "not made", never half
            atomic_replace(final, edir / names["video"])
            store.write_text_atomic(edir / names["description"], d["description"], 1)
            store.write_text_atomic(edir / names["chapters"], d["chapters"], 1)
            store.write_json_atomic(manifest_path(project_dir), manifest, 1)
        try:
            from bti.scorecard import make_for_project
            make_for_project(project_dir, tools=tools, loudness=loud, sheets=True)
        except Exception as exc:     # noqa: BLE001 - scorecard never fails an export
            ctx.log("scorecard skipped: %s" % exc)
        sentence = _done_summary_vi(rendered_n, reused_n)
        ctx.log(sentence)
        ctx.progress(1.0, sentence)
        return {"report_status": manifest["report_status"], "frames": frames, "duration": manifest["duration"],
                "parts_total": len(parts_info), "parts_rendered": rendered_n, "parts_reused": reused_n, "sentence": sentence}

    def guard(fn):
        def wrapped(ctx):
            try:
                return fn(ctx)
            except ExportError as e:
                raise part_error(e) from e
        return wrapped

    def render_done(spec):
        def is_done(ctx):             # asked before the heavy slot is taken: a current file means no waiting for the machine
            return _part_ready(pdir / plan.part_filename(spec, keys[spec.index]))
        return is_done

    est = lambda s: max(1, int(plan.estimate_seconds(s.seconds, settings.render_speed)))   # noqa: E731
    parts = [Part(key="prepare", title="Làm mô tả và mục lục", run=guard(prepare), heavy=False, est_seconds=5)]
    parts += [Part(key="render-%d" % (s.index + 1), title="Dựng đoạn %d/%d" % (s.index + 1, n), run=guard(make_render(s)), heavy=True, est_seconds=est(s), is_done=render_done(s)) for s in specs]
    parts += [Part(key="join", title="Ghép các đoạn", run=guard(join), heavy=False, est_seconds=30),
              Part(key="mux", title="Ghép tiếng và mục lục", run=guard(do_mux), heavy=False, est_seconds=60),
              Part(key="finish", title="Kiểm tra và lưu tệp", run=guard(finish), heavy=False, est_seconds=60)]
    from bti.output import hooks as output_hooks          # outfolder: the last part publishes the video into output/<artwork key>/ and cleans the caches (none when the app has no output folder)
    out_part = output_hooks.job_part(Part, "export", project_dir)
    if out_part is not None:
        parts.append(out_part)
    return parts
