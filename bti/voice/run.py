"""The voice run as a long job (`bti.longjob`): synthesis parts (heavy), assembly (light), alignment (heavy when the real
aligner is used), then timing.json and the manifest.

Resume = start the same job again: every part decides for itself (`is_done` for heavy ones) whether its output is current."""
from __future__ import annotations

import time
from pathlib import Path

from bti.script import store

from . import align as align_mod
from . import assemble as assemble_mod
from . import files, pauses as pauses_mod, planner, pronounce
from .assemble import assemble, assemble_dry
from .config import aligner_config, load_server_config, load_voice_config, voice_worker
from .chunks import written_hash
from .errors import VoiceError
from .plan import Plan, make_plan
from .providers import resolve
from .timingfile import build_timing


class MissingChunks(RuntimeError):
    """Raised when `start_reassemble` finds missing or empty cached chunk WAVs."""

    def __init__(self, missing: list[str]):
        self.missing = list(missing)
        super().__init__(f"{len(self.missing)} cached voice chunk(s) missing")

VI = {   # what the owner reads when a part fails (the page may translate by code as well)
    "voice_chunks_failed": "Có câu máy chưa đọc được. Bấm đọc lại để thử tiếp.",
    "voice_chunks_missing": "Lời dẫn đã đổi trong lúc đọc. Hãy chạy lại để đọc phần mới.",
    "voice_worker_failed": "Máy đọc giọng bị dừng giữa chừng. Chạy lại để đọc tiếp, các câu đã đọc được giữ lại.",
    "voice_assemble_failed": "Không ghép được tệp âm thanh.",
    "voice_align_failed": "Không đo được thời điểm từng từ.",
    "voice_not_configured": "Máy này chưa cài giọng đọc.",
}


def _partfail(e: VoiceError):
    from bti.longjob import PartError
    message = VI.get(e.code, "Bước giọng đọc thất bại.")
    if e.code == "voice_assemble_failed":
        message += " " + e.message
    return PartError(e.code, message)


def _guard(fn):
    def run(ctx):
        try:
            return fn(ctx)
        except VoiceError as e:
            if e.code == "cancelled":
                return None
            raise _partfail(e)
    return run


def reseed(pdir: Path, plan: Plan, ids: list[str]) -> list[str]:
    """Give the sentences with these chunk ids another seed (kept in the manifest, keyed by the text hash). Returns the ids that
    were changed."""
    from .chunks import next_seed
    by = plan.by_id()
    ths = {by[i].th: by[i].seed for i in ids if i in by}
    if not ths:
        return []

    def go(doc):
        seeds = doc.setdefault("seeds", {})
        for th, seed in ths.items():
            seeds[th] = next_seed(seed)
    files.update_manifest(pdir, go)
    return list(ths)


def make_parts(pdir: Path, pid: str, plan: Plan, *, provider, aligner, force_ids: set[str] | None, since: float,
               cfg: dict, worker: dict | None = None, scope_all: bool = False, auto_pronounce: bool = False,
               reassemble_only: bool = False, force_assemble: bool = False) -> list:
    from bti.longjob import Part
    from bti.script.providers import ProviderError
    force_box: list[set[str] | None] = [force_ids]
    todo = [] if reassemble_only else planner.missing(pdir, plan.chunks, force_box[0], since)
    groups = [] if reassemble_only else planner.group_parts(todo, cfg)
    state = {"failed": {}, "tries": {}, "deferred": []}       # chunk id -> error ; chunk id -> attempts ; deferred ids
    by = plan.by_id()
    parts = []
    use_pauses = bool((plan.pause_cfg or {}).get("enabled", True)) and aligner.quality == "aligned"
    dry_state: dict = {}

    clock_fn = getattr(provider, "clock", None) or cfg.get("clock") or time.monotonic
    part_stop_seconds = float(cfg.get("part_stop_seconds", 28 * 60))

    def _row_of(part: Part) -> dict:
        return {
            "key": part.key,
            "title": part.title,
            "state": "queued",
            "progress": 0.0,
            "note": "",
            "started": None,
            "ended": None,
            "error": None,
            "heavy": bool(part.heavy),
            "est_seconds": part.est_seconds,
        }

    def synth_run(ids: list[str], last: bool):
        def run(ctx):
            t0 = clock_fn()
            cur_force = force_box[0]
            mine = [by[i] for i in ids if i in by]
            retry = [by[i] for i in list(state["failed"]) if i in by and i not in ids and state["tries"].get(i, 0) < 2]
            deferred = [by[i] for i in state.pop("deferred", []) if i in by and i not in ids]
            batch = [c for c in mine + retry + deferred if not planner.is_cached(pdir, c, since if (cur_force and c.id in cur_force) else None)]
            if not batch and not (last and state["failed"]):
                return None
            for c in batch:
                state["tries"][c.id] = state["tries"].get(c.id, 0) + 1
            # the last part reports what is still unspoken even when every chunk has used its two tries already
            res = provider.synth(batch, files.chunks_dir(pdir), ctx, ctx.workdir) if batch else {}
            clean_stopped = getattr(provider, "stopped_cleanly", False) or (clock_fn() - t0 >= part_stop_seconds)
            spoken = []
            unspoken = []
            for c in batch:
                r = res.get(c.id)
                if r and r.get("ok"):
                    state["failed"].pop(c.id, None)
                    spoken.append(c)
                elif clean_stopped and c.id not in res:
                    unspoken.append(c)
                elif not ctx.cancelled():
                    state["failed"][c.id] = (r or {}).get("error", "not spoken")

            if unspoken:
                unspoken_ids = [c.id for c in unspoken]
                if hasattr(ctx, "_job") and ctx._job is not None:
                    job = ctx._job
                    extra_chars = sum(len(c.spoken) for c in unspoken)
                    extra_part = Part(
                        key=f"synth-{len(job.parts) + 1}",
                        title=f"Đọc tiếp phần dở ({len(unspoken)} câu)",
                        run=synth_run(unspoken_ids, False),
                        heavy=True,
                        est_seconds=planner.estimate_seconds(extra_chars, cfg),
                        is_done=synth_done(unspoken_ids),
                    )
                    with job.lock:
                        pos = ctx._i + 1
                        job.parts.insert(pos, extra_part)
                        job.rows.insert(pos, {
                            "key": extra_part.key,
                            "title": extra_part.title,
                            "state": "queued",
                            "progress": 0.0,
                            "note": "",
                            "started": None,
                            "ended": None,
                            "error": None,
                            "heavy": bool(extra_part.heavy),
                            "est_seconds": extra_part.est_seconds,
                        })
                        job._weights.insert(pos, float(extra_part.est_seconds or 60.0))
                        job._persist(job, True)
                else:
                    state.setdefault("deferred", []).extend(unspoken_ids)

            # Record stats if real part or stats requested
            timing = getattr(provider, "timing", {}) or {}
            total_s = timing.get("total_s") or (clock_fn() - t0)
            load_s = timing.get("load_s")
            if provider.name == "chatterbox" or (timing and "load_s" in timing) or cfg.get("stats_path"):
                if load_s is None:
                    load_s = 0.0
                chars_spoken = sum(len(c.spoken) for c in spoken)
                if chars_spoken > 0:
                    synth_s = max(0.0, total_s - load_s)
                    spc = synth_s / chars_spoken
                    from .stats import record_part_stats
                    record_part_stats(load_s, spc, path=Path(cfg["stats_path"]) if cfg.get("stats_path") else None)

            if last and state["failed"] and not ctx.cancelled():
                bad = [by[i].spoken[:120] for i in state["failed"] if i in by]
                from bti.longjob import PartError
                ctx.log("failed sentences: " + "; ".join(bad))
                raise PartError("voice_chunks_failed", "Có %d câu máy chưa đọc được: %s" % (len(bad), " | ".join(bad[:3])))
            return {"spoken": len(spoken)}
        return _guard(run)

    def synth_done(ids: list[str]):
        return lambda ctx: all(
            i in by and planner.is_cached(pdir, by[i], since if (force_box[0] and i in force_box[0]) else None)
            for i in ids
        ) and not state["failed"]

    def _build_synth_parts(synth_groups: list) -> list:
        built = []
        total = len(synth_groups)
        for k, g in enumerate(synth_groups):
            ids = [c.id for c in g]
            chars = sum(len(c.spoken) for c in g)
            built.append(Part(key=f"synth-{k + 1}", title=f"Đọc phần {k + 1}/{total}", run=synth_run(ids, False), heavy=True,
                              est_seconds=planner.estimate_seconds(chars, cfg), is_done=synth_done(ids)))
        if total:
            # the last chance for sentences that failed in the last part
            built.append(Part(key="synth-retry", title="Đọc lại các câu bị lỗi", run=synth_run([], True), heavy=True,
                              est_seconds=120, is_done=lambda ctx: not state["failed"]))
        return built

    if auto_pronounce and not reassemble_only:
        pronounce_rev_key = pronounce.rev_key(plan.provider)

        def pronounce_run(ctx):
            job = getattr(ctx, "_job", None)
            cancel = getattr(job, "cancel", None)
            try:
                added = pronounce.ensure_pronounce(
                    pdir, plan.narration, cfg=cfg, cancel=cancel, log=ctx.log, provider=plan.provider,
                )
            except ProviderError as e:
                if e.kind == "cancelled":
                    return None
                raise
            if not added or ctx.cancelled():
                return {"pronounce_added": 0}
            new_plan = make_plan(pdir, cfg=cfg, provider=plan.provider, worker=worker)
            by.clear()
            by.update(new_plan.by_id())
            if scope_all:
                force_box[0] = {c.id for c in new_plan.chunks}
            new_todo = planner.missing(pdir, new_plan.chunks, force_box[0], since)
            new_synth = _build_synth_parts(planner.group_parts(new_todo, cfg))
            if job is not None:
                with job.lock:
                    start = ctx._i + 1
                    end = next((idx for idx in range(start, len(job.parts)) if job.parts[idx].key == "assemble"), start)
                    job.parts[start:end] = new_synth
                    job.rows[start:end] = [_row_of(p) for p in new_synth]
                    job._weights[start:end] = [float(p.est_seconds or 60.0) for p in new_synth]
                    job.meta["chunks"] = len(new_plan.chunks)
                    job._persist(job, True)
            return {"pronounce_added": len(added)}

        parts.append(Part(key="pronounce", title="Chuẩn bị cách đọc tên riêng", run=_guard(pronounce_run), heavy=False,
                          est_seconds=15,
                          is_done=lambda ctx: files.read_pronounce_meta(pdir).get(pronounce_rev_key) == plan.narration.rev()))

    if not reassemble_only:
        parts.extend(_build_synth_parts(groups))

    def assemble_current() -> dict | None:
        cur = make_plan(pdir, cfg=cfg, provider=plan.provider, worker=worker)
        m = files.read_manifest(pdir) or {}
        a = m.get("assembled")
        mix = files.mix_path(pdir)
        if not (a and a.get("sig") == cur.assemble_sig and mix.is_file() and files.dry_path(pdir).is_file()):
            return None
        mix_mtime = mix.stat().st_mtime
        newest_chunk = max(
            (files.chunk_path(pdir, c.id).stat().st_mtime for c in cur.chunks if files.chunk_path(pdir, c.id).is_file()),
            default=0.0,
        )
        if mix_mtime < newest_chunk:
            return None
        return a

    def timing_current() -> bool:
        cur = make_plan(pdir, cfg=cfg, provider=plan.provider, worker=worker)
        m = files.read_manifest(pdir) or {}
        t = m.get("timing")
        return bool(t and t.get("sig") == cur.assemble_sig and files.timing_path(pdir).is_file()
                    and (t.get("quality") == "aligned" or aligner.name == "even"))

    def assemble_run(ctx):
        cur = make_plan(pdir, cfg=cfg, provider=plan.provider, worker=worker)
        if use_pauses:
            if not force_assemble and assemble_current() and timing_current():
                return None
            dry = assemble_dry(pdir, cur.chunks, cur.settings, cur.cfg, ctx.workdir, ctx)
            dry_state.clear()
            dry_state.update(dry, sig=cur.assemble_sig)
            return None
        if not force_assemble and assemble_current():
            return None
        res = assemble(pdir, cur.chunks, cur.settings, cur.cfg, ctx.workdir, ctx)
        info = {"sig": cur.assemble_sig, "duration": res["duration"], "loudness": res["loudness"], "spans": res["spans"],
                "mix_bytes": res["mix_bytes"], "at": store.now_iso()}

        def go(doc):
            doc["assembled"] = info
            doc.pop("timing", None)               # the timing belongs to the old assembly
        files.update_manifest(pdir, go)
        files.timing_path(pdir).unlink() if files.timing_path(pdir).is_file() else None
        return None

    parts.append(Part(key="assemble", title="Ghép thành một tệp âm thanh", run=_guard(assemble_run), est_seconds=120,
                      is_done=lambda ctx: False if force_assemble else _safe(
                          lambda: (assemble_current() is not None and timing_current()) if use_pauses else (assemble_current() is not None)
                      )))

    def align_run(ctx):
        cur = make_plan(pdir, cfg=cfg, provider=plan.provider, worker=worker)
        if use_pauses:
            if not force_assemble and timing_current() and assemble_current():
                return None
            if not dry_state or dry_state.get("sig") != cur.assemble_sig:
                dry = assemble_dry(pdir, cur.chunks, cur.settings, cur.cfg, ctx.workdir, ctx)
                dry_state.clear()
                dry_state.update(dry, sig=cur.assemble_sig)
            dry_spans = dry_state["spans"]
            dry_path = dry_state["dry_path"]
            dry_voice = dry_state["voice"]
            sample_spans = dry_state["sample_spans"]
            heard = aligner.heard(cur.chunks, dry_spans, dry_path, ctx, ctx.workdir)
            if ctx.cancelled():
                dry_state.clear()
                return None
            words, st = align_mod.build_words(cur.chunks, dry_spans, heard)
            pr = pauses_mod.extend_pauses(
                dry_voice,
                assemble_mod.SR,
                cur,
                dry_spans,
                sample_spans,
                words,
                st["ranges"],
                st["match_kinds"],
                aligner_quality=aligner.quality,
                cfg=cur.pause_cfg,
                overrides=cur.pause_overrides,
            )
            dry_state.clear()
            mix_res = assemble_mod.finalize_mix(pdir, pr.voice, cur.settings, cur.cfg, ctx.workdir, ctx)
            timing = build_timing(cur, pr.spans, pr.words, st["ranges"], pr.duration, cur.cfg)
            files.write_timing(pdir, timing)
            rate = round(st["matched"] / st["total"], 4) if st["total"] else 0.0
            quality = aligner.quality
            shifted_heard = pauses_mod.shift_heard(heard, pr.cuts, assemble_mod.SR)
            tail_warnings = align_mod.detect_tail_warnings(cur.chunks, pr.spans, shifted_heard, files.dry_path(pdir))
            if tail_warnings:
                summary = ", ".join(
                    f"{w['id']}@{w['start']:.2f}-{w['end']:.2f}s (tail={w['trailing_sec']:.2f}s, {w['tail_rms_db']:.1f}dB)"
                    for w in tail_warnings
                )
                ctx.log(f"tail warnings ({len(tail_warnings)}): {summary}")
            ctx.log(
                f"pause extension: extended={pr.report['extended']} already_ok={pr.report['already_ok']} "
                f"skipped={pr.report['skipped']} added={pr.report['added_s']:.2f}s"
            )
            info = {
                "sig": cur.assemble_sig,
                "duration": round(pr.duration, 4),
                "loudness": mix_res["loudness"],
                "spans": pr.spans,
                "mix_bytes": mix_res["mix_bytes"],
                "pauses": pr.report,
                "at": store.now_iso(),
            }

            def go(doc):
                doc["assembled"] = info
                t_info = {
                    "sig": cur.assemble_sig,
                    "quality": quality,
                    "match_rate": rate if quality == "aligned" else None,
                    "words": len(pr.words),
                    "aligner": aligner.name,
                    "at": store.now_iso(),
                }
                if tail_warnings:
                    t_info["tail_warnings"] = tail_warnings
                doc["timing"] = t_info
                doc["timing_quality"] = quality
                doc["provider"] = cur.provider
                doc["plan"] = {
                    "assemble_sig": cur.assemble_sig,
                    "text_hash": cur.text_hash,
                    "chunk_ids": [c.id for c in cur.chunks],
                    "provider": cur.provider,
                    "settings": cur.settings,
                    "settings_sig": cur.settings_sig,
                }
                doc["narration_rev"] = cur.narration.rev()
                doc["chunks"] = [
                    {"id": c.id, "th": c.th, "wh": written_hash(c), "beat": c.beat, "chapter": c.chapter,
                     "spoken": c.spoken, "start": s["start"], "end": s["end"]}
                    for c, s in zip(cur.chunks, pr.spans)
                ]
                doc["duration"] = round(pr.duration, 4)
                doc["loudness"] = mix_res["loudness"]
                doc["finished_at"] = store.now_iso()
            files.update_manifest(pdir, go)
            floor = float(cfg["aligner"]["match_floor"])
            return {
                "timing_quality": quality,
                "match_rate": rate,
                "low_match": bool(quality == "aligned" and rate < floor),
                "tail_warnings": len(tail_warnings),
                "pauses": pr.report,
            }

        m = files.read_manifest(pdir) or {}
        a = m.get("assembled")
        if not a or a.get("sig") != cur.assemble_sig:
            raise VoiceError("voice_chunks_missing", "the mix is not current")
        spans = a["spans"]
        heard = aligner.heard(cur.chunks, spans, files.dry_path(pdir), ctx, ctx.workdir)
        if ctx.cancelled():
            return None
        words, st = align_mod.build_words(cur.chunks, spans, heard)
        timing = build_timing(cur, spans, words, st["ranges"], a["duration"], cur.cfg)
        files.write_timing(pdir, timing)
        rate = round(st["matched"] / st["total"], 4) if st["total"] else 0.0
        quality = aligner.quality
        tail_warnings = (
            align_mod.detect_tail_warnings(cur.chunks, spans, heard, files.dry_path(pdir))
            if quality == "aligned"
            else []
        )
        if tail_warnings:
            summary = ", ".join(
                f"{w['id']}@{w['start']:.2f}-{w['end']:.2f}s (tail={w['trailing_sec']:.2f}s, {w['tail_rms_db']:.1f}dB)"
                for w in tail_warnings
            )
            ctx.log(f"tail warnings ({len(tail_warnings)}): {summary}")

        def go(doc):
            t_info = {"sig": cur.assemble_sig, "quality": quality, "match_rate": rate if quality == "aligned" else None,
                      "words": len(words), "aligner": aligner.name, "at": store.now_iso()}
            if tail_warnings:
                t_info["tail_warnings"] = tail_warnings
            doc["timing"] = t_info
            doc["timing_quality"] = quality
            doc["provider"] = cur.provider
            doc["plan"] = {"assemble_sig": cur.assemble_sig, "text_hash": cur.text_hash, "chunk_ids": [c.id for c in cur.chunks],
                           "provider": cur.provider, "settings": cur.settings, "settings_sig": cur.settings_sig}
            doc["narration_rev"] = cur.narration.rev()
            doc["chunks"] = [{"id": c.id, "th": c.th, "wh": written_hash(c), "beat": c.beat, "chapter": c.chapter, "spoken": c.spoken,
                              "start": s["start"], "end": s["end"]} for c, s in zip(cur.chunks, spans)]
            doc["duration"] = a["duration"]
            doc["loudness"] = a["loudness"]
            doc["finished_at"] = store.now_iso()
        files.update_manifest(pdir, go)
        floor = float(cfg["aligner"]["match_floor"])
        return {"timing_quality": quality, "match_rate": rate, "low_match": bool(quality == "aligned" and rate < floor),
                "tail_warnings": len(tail_warnings)}

    ac = int(sum(len(c.spoken) for c in plan.chunks))
    est_align = int(planner.estimate_audio_seconds(ac, cfg) * 0.4 + 60) if aligner.name == "whisper" else 10
    parts.append(Part(key="align", title="Đo thời điểm từng từ", run=_guard(align_run), heavy=(aligner.name == "whisper"),
                      est_seconds=est_align, is_done=lambda ctx: False if force_assemble else _safe(timing_current)))
    from bti.output import hooks as output_hooks          # outfolder: the last part publishes the voice into output/<artwork key>/ (none when the app has no output folder)
    out_part = output_hooks.job_part(Part, "voice", pdir)
    if out_part is not None:
        parts.append(out_part)
    return parts


def _safe(fn) -> bool:
    try:
        return bool(fn())
    except Exception:
        return False


def missing_chunks_for_project(pdir: Path, *, cfg: dict | None = None, server: dict | None = None,
                               provider_name: str | None = None) -> list[str]:
    """Return missing/empty chunk ids for the project's current cached plan without invoking any TTS provider."""
    cfg = cfg or load_voice_config()
    server = load_server_config() if server is None else server
    manifest = files.read_manifest(pdir) or {}
    name = provider_name or manifest.get("provider") or cfg["provider"]
    worker = voice_worker(server) if name in ("chatterbox", "azure_omni_vc") else None
    plan = make_plan(pdir, cfg=cfg, provider=name, worker=worker)
    missing: list[str] = []
    for c in plan.chunks:
        cp = files.chunk_path(pdir, c.id)
        try:
            if not cp.is_file() or cp.stat().st_size <= 0:
                missing.append(c.id)
        except OSError:
            missing.append(c.id)
    return missing


def start_reassemble(pdir: Path, pid: str, *, cfg: dict | None = None, server: dict | None = None,
                     provider_name: str | None = None, aligner_force: str | None = None,
                     force: bool = True, manager=None) -> dict:
    """Reassemble, align, extend pauses, and remix strictly from cached chunk WAVs ($0 TTS)."""
    from bti.longjob import manager as real_manager
    manager = manager or real_manager
    cfg = cfg or load_voice_config()
    server = load_server_config() if server is None else server
    manifest = files.read_manifest(pdir) or {}
    name = provider_name or manifest.get("provider") or cfg["provider"]
    worker = voice_worker(server) if name in ("chatterbox", "azure_omni_vc") else None
    plan = make_plan(pdir, cfg=cfg, provider=name, worker=worker)
    missing: list[str] = []
    for c in plan.chunks:
        cp = files.chunk_path(pdir, c.id)
        try:
            if not cp.is_file() or cp.stat().st_size <= 0:
                missing.append(c.id)
        except OSError:
            missing.append(c.id)
    if missing:
        raise MissingChunks(missing)
    al = align_mod.choose(cfg, aligner_config(server), getattr(plan.narration, "language", "en"), aligner_force)
    parts = make_parts(
        pdir, pid, plan, provider=None, aligner=al, force_ids=None, since=time.time(),
        cfg=cfg, worker=worker, reassemble_only=True, force_assemble=force,
    )
    return manager.start(
        kind="voice", pid=pid, project_dir=pdir, parts=parts,
        meta={"scope": "reassemble", "provider": name, "aligner": al.name, "chunks": len(plan.chunks)},
    )


def start(pdir: Path, pid: str, *, scope="changed", reseed_ids: list[str] | None = None, cfg: dict | None = None,
          server: dict | None = None, provider_name: str | None = None, aligner_force: str | None = None,
          manager=None) -> dict:
    """Start (or resume) the voice job; returns the job record. Raises VoiceError (and longjob.Busy)."""
    from bti.longjob import manager as real_manager
    manager = manager or real_manager
    cfg = cfg or load_voice_config()
    server = load_server_config() if server is None else server
    name = provider_name or cfg["provider"]
    al_cfg = aligner_config(server)
    provider = resolve(name, server, cfg=cfg) if name == "azure_omni_vc" else resolve(name, server)
    worker = getattr(provider, "w", None)
    plan = make_plan(pdir, cfg=cfg, provider=name, worker=worker)
    if reseed_ids:
        if reseed(pdir, plan, reseed_ids):
            plan = make_plan(pdir, cfg=cfg, provider=name, worker=worker)
    force: set[str] | None = None
    if isinstance(scope, list):
        force = {str(i) for i in scope}
    elif scope == "all":
        force = {c.id for c in plan.chunks}
    since = time.time()
    al = align_mod.choose(cfg, al_cfg, getattr(plan.narration, "language", "en"), aligner_force)
    use_pronounce = pronounce.should_run(pdir, plan, cfg, scope=scope)
    parts = make_parts(pdir, pid, plan, provider=provider, aligner=al, force_ids=force, since=since, cfg=cfg, worker=worker,
                       scope_all=(scope == "all"), auto_pronounce=use_pronounce)
    return manager.start(kind="voice", pid=pid, project_dir=pdir, parts=parts,
                         meta={"scope": scope if isinstance(scope, str) else "chunks", "provider": name, "aligner": al.name,
                               "chunks": len(plan.chunks)})
