"""Isolated Short voice synthesis, Whisper alignment, duration control, music selection, and mastering."""
from __future__ import annotations

import copy
import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from bti.music import export as music_export
from bti.music import inputs as music_inputs
from bti.music import library as music_library
from bti.music import mix as music_mix
from bti.music import store as music_store
from bti.script.store import Beat as NBeat, NChapter, Narration, write_json_atomic
from bti.voice import align, config as voice_config, files as voice_files
from bti.voice.assemble import SR, assemble_dry, decode_chunk
from bti.voice.errors import VoiceError
from bti.voice.plan import make_plan
from bti.voice.providers import resolve as resolve_voice_provider

from .plan import ShortError

FPS = 30
TARGET_DURATION_MIN = 40.0
TARGET_DURATION_MAX = 48.0
HARD_DURATION_MIN = 35.0
HARD_DURATION_MAX = 55.0
TEMPO_NUDGE_MAX = 0.05
MIN_ALIGN_MATCH_RATIO = 0.90

SHORT_SILENCE = {
    "lead": 0.05,
    "title": 0.0,
    "card": 0.0,
    "chapter": 0.0,
    "beat": 0.20,
    "sentence": 0.14,
    "tail": 0.45,
}

_ALLOWED_LICENSES = frozenset({"CC0", "Public domain"})


class _NullCtx:
    """Minimal longjob context stub when audio helpers are called outside a longjob worker."""

    def __init__(self, workdir: Path):
        self.workdir = Path(workdir)

    def cancelled(self) -> bool:
        return False

    def progress(self, frac: float, message: str = "") -> None:
        return None

    def run_process(self, cmd: list[str], cwd: str | Path | None = None, env: dict | None = None, on_line=None) -> int:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if on_line is not None:
                on_line(line)
        return proc.wait()


def build_short_narration(plan: dict[str, Any], *, project: str = "") -> Narration:
    """Build an in-memory single-chapter Narration from a validated `bti.short/1` plan."""
    beats = [
        NBeat(id=str(b["id"]), text=str(b["text"]).strip(), facts=list(b.get("facts") or []))
        for b in plan["beats"]
    ]
    chapter = NChapter(id="c01", role="cold_open", title="", card=False, beats=beats)
    return Narration(
        project=project,
        title=str(plan.get("title") or ""),
        language="en",
        chapters=[chapter],
    )


def source_voice_provider(pdir: Path) -> str | None:
    """Return the main project's voice provider from `voice/voice.json`, or None."""
    manifest = voice_files.read_manifest(pdir)
    if not isinstance(manifest, dict):
        return None
    prov = manifest.get("provider")
    return str(prov) if isinstance(prov, str) and prov.strip() else None


def choose_voice_provider(
    pdir: Path,
    *,
    requested_provider: str | None = None,
    allow_paid: bool = False,
) -> tuple[str, str | None, list[str]]:
    """Apply the Short voice policy (section 2.1).

    Automatic/default always returns `"chatterbox"` (recording `"voice_provider_fallback"`
    if the main project used `"azure_omni_vc"`). `"azure_omni_vc"` requires explicit
    `requested_provider="azure_omni_vc"` AND `allow_paid=True`.
    """
    src = source_voice_provider(pdir)
    warnings: list[str] = []
    if requested_provider is None or requested_provider == "chatterbox":
        if src == "azure_omni_vc":
            warnings.append("voice_provider_fallback")
        return "chatterbox", src, warnings
    if requested_provider == "azure_omni_vc":
        if not allow_paid:
            raise ShortError(
                "spend_needs_human",
                "azure_omni_vc requires explicit owner confirmation on the page",
                retry="no",
                fix="Use Chatterbox for automatic/CLI runs, or confirm paid Azure on the Export page.",
            )
        return "azure_omni_vc", src, warnings
    raise ShortError(
        "short_audio_failed",
        f"Unsupported Short voice provider: {requested_provider!r}",
        retry="after_fix",
    )


def make_short_voice_config(
    pdir: Path,
    *,
    base_cfg: dict | None = None,
    tempo_override: float | None = None,
) -> dict:
    """Clone voice config with project settings applied, `SHORT_SILENCE`, and `pad=False`."""
    cfg = copy.deepcopy(base_cfg if base_cfg is not None else voice_config.load_voice_config())
    saved = voice_files.read_settings(pdir)
    cfg = voice_config.silenced(cfg, saved)
    cfg["silence"] = {**cfg.get("silence", {}), **SHORT_SILENCE}
    cfg.setdefault("pad", {})["enabled"] = False
    if tempo_override is not None:
        cfg["tempo"] = float(tempo_override)
    return cfg


def _word_beat_ids(chunks) -> list[str]:
    """Map every written token produced by `align.build_words` back to its owning beat ID."""
    beat_ids: list[str] = []
    for c in chunks:
        fallback_beat = str(c.beat or "")
        for u in c.units:
            owner = str(getattr(u, "beat", "") or fallback_beat)
            for _ in u.written:
                beat_ids.append(owner)
    return beat_ids


def _validate_alignment(
    words: list[dict[str, Any]],
    stats: dict[str, Any],
    plan: dict[str, Any],
    duration: float,
    *,
    min_match_ratio: float = MIN_ALIGN_MATCH_RATIO,
) -> None:
    total = int(stats.get("total") or 0)
    matched = int(stats.get("matched") or 0)
    if total <= 0:
        raise ShortError("short_alignment_failed", "Alignment reported zero spoken words")
    ratio = matched / total
    if ratio < min_match_ratio:
        raise ShortError(
            "short_alignment_failed",
            f"Whisper word match ratio {ratio:.1%} is below required {min_match_ratio:.0%} ({matched}/{total})",
        )
    if not words:
        raise ShortError("short_alignment_failed", "Alignment produced no word timestamps")

    prev_s = -1e-4
    for i, w in enumerate(words):
        s, e = w.get("s"), w.get("e")
        if not isinstance(s, (int, float)) or not isinstance(e, (int, float)):
            raise ShortError("short_alignment_failed", f"Word {i} ({w.get('w')!r}) has non-numeric timestamps")
        if not (math.isfinite(s) and math.isfinite(e)):
            raise ShortError("short_alignment_failed", f"Word {i} ({w.get('w')!r}) has non-finite timestamps")
        if s < prev_s - 1e-4 or e < s - 1e-4:
            raise ShortError("short_alignment_failed", f"Word timestamps are not monotonic at word {i} ({w.get('w')!r})")
        if e > duration + 0.05:
            raise ShortError("short_alignment_failed", f"Word {i} end {e:.3f}s exceeds audio duration {duration:.3f}s")
        prev_s = s

    covered = {w.get("beat") for w in words if w.get("beat")}
    expected = [str(b["id"]) for b in plan["beats"]]
    missing = [bid for bid in expected if bid not in covered]
    if missing:
        raise ShortError(
            "short_alignment_failed",
            f"Alignment lost all timestamps for beat(s): {', '.join(missing)}",
        )


def compute_shot_timings(
    plan: dict[str, Any],
    words: list[dict[str, Any]],
    audio_duration: float,
    *,
    fps: int = FPS,
) -> tuple[int, float, list[dict[str, Any]]]:
    """Convert audio duration + word timestamps into integer 30fps frame spans for every shot."""
    frames = max(1, int(math.ceil(float(audio_duration) * fps)))
    duration = frames / fps

    first_word_by_beat: dict[str, float] = {}
    for w in words:
        bid = w.get("beat")
        if isinstance(bid, str) and bid and bid not in first_word_by_beat:
            first_word_by_beat[bid] = float(w["s"])

    shots = plan["shots"]
    starts: list[int] = [0]
    for idx in range(1, len(shots)):
        first_beat = shots[idx]["beats"][0]
        t_s = first_word_by_beat.get(first_beat)
        if t_s is None:
            raise ShortError("short_alignment_failed", f"No timestamp found for start beat {first_beat!r} of shot {idx}")
        f0 = int(round(t_s * fps))
        f0 = max(starts[-1] + 1, min(frames - (len(shots) - idx), f0))
        starts.append(f0)

    timings: list[dict[str, Any]] = []
    for idx, shot in enumerate(shots):
        f_start = starts[idx]
        f_end = starts[idx + 1] if idx + 1 < len(shots) else frames
        timings.append({
            "index": idx,
            "layout": shot["layout"],
            "beats": list(shot["beats"]),
            "start_frame": f_start,
            "end_frame": f_end,
            "start_s": f_start / fps,
            "end_s": f_end / fps,
            "duration_s": (f_end - f_start) / fps,
        })
    return frames, duration, timings


def _nudge_tempo(current_tempo: float, dry_duration: float) -> float | None:
    """Suggest a gentle tempo change within ±5% when duration is in [35, 40) or (48, 55]."""
    if TARGET_DURATION_MIN <= dry_duration <= TARGET_DURATION_MAX:
        return None
    target = 44.0
    ideal = current_tempo * (dry_duration / target)
    lo = current_tempo * (1.0 - TEMPO_NUDGE_MAX)
    hi = current_tempo * (1.0 + TEMPO_NUDGE_MAX)
    nudged = round(min(max(ideal, lo), hi), 3)
    if abs(nudged - current_tempo) < 0.005:
        return None
    return nudged


def synthesize_short_audio(
    pdir: Path,
    plan: dict[str, Any],
    workdir: Path,
    *,
    provider_name: str = "chatterbox",
    provider_obj=None,
    server: dict | None = None,
    base_cfg: dict | None = None,
    aligner_obj=None,
    ctx=None,
    tempo_override: float | None = None,
    decode=None,
    min_match_ratio: float = MIN_ALIGN_MATCH_RATIO,
    allow_tempo_nudge: bool = True,
    enforce_duration: bool = True,
) -> dict[str, Any]:
    """Synthesize Short voice into isolated `workdir`, align with Whisper, enforce duration, and build shot timings."""
    pdir = Path(pdir)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    ctx = ctx if ctx is not None else _NullCtx(workdir)
    server = server if server is not None else voice_config.load_server_config()

    short_cfg = make_short_voice_config(pdir, base_cfg=base_cfg, tempo_override=tempo_override)
    short_narration = build_short_narration(plan, project=pdir.name)
    worker = voice_config.voice_worker(server)

    try:
        vplan = make_plan(
            pdir,
            cfg=short_cfg,
            provider=provider_name,
            worker=worker,
            narration=short_narration,
            need_approval=False,
        )
    except VoiceError as exc:
        raise ShortError("short_audio_failed", exc.message) from exc

    if tempo_override is not None:
        vplan.settings["tempo"] = float(tempo_override)

    # Resolve aligner up-front before spending synth time (NO silent EvenAligner fallback).
    if aligner_obj is None:
        acfg = voice_config.aligner_config(server)
        try:
            aligner_obj = align.choose(short_cfg, acfg, language="en", force="whisper")
        except VoiceError as exc:
            raise ShortError("short_alignment_failed", exc.message) from exc
    if getattr(aligner_obj, "name", "") == "even" or getattr(aligner_obj, "quality", "") != "aligned":
        raise ShortError("short_alignment_failed", "EvenAligner fallback is disallowed for Shorts; Whisper is required")

    if provider_obj is None:
        try:
            provider_obj = resolve_voice_provider(provider_name, server, cfg=short_cfg)
        except VoiceError as exc:
            raise ShortError("short_audio_failed", exc.message) from exc

    chunks_dir = voice_files.chunks_dir(workdir)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    synth_res = provider_obj.synth(vplan.chunks, chunks_dir, ctx, workdir)
    if ctx.cancelled():
        raise ShortError("short_audio_failed", "Short voice synthesis cancelled", retry="later")
    failed = {cid: info for cid, info in (synth_res or {}).items() if not info.get("ok")}
    if failed:
        first_err = next(iter(failed.values())).get("error", "chunk synthesis failed")
        raise ShortError("short_audio_failed", f"{len(failed)} Short voice chunk(s) failed: {first_err}")

    decode_fn = decode if decode is not None else decode_chunk
    try:
        dry = assemble_dry(workdir, vplan.chunks, vplan.settings, short_cfg, workdir, ctx=ctx, decode=decode_fn)
    except VoiceError as exc:
        raise ShortError("short_audio_failed", exc.message) from exc

    dry_dur = float(dry["duration"])
    applied_tempo = float(vplan.settings["tempo"])

    # Optional gentle tempo nudge when duration is slightly outside [40, 48]s (within [35, 55]s)
    if enforce_duration and allow_tempo_nudge and tempo_override is None and HARD_DURATION_MIN <= dry_dur <= HARD_DURATION_MAX:
        nudged = _nudge_tempo(applied_tempo, dry_dur)
        if nudged is not None:
            new_settings = {**vplan.settings, "tempo": nudged}
            try:
                dry2 = assemble_dry(workdir, vplan.chunks, new_settings, short_cfg, workdir, ctx=ctx, decode=decode_fn)
            except VoiceError as exc:
                raise ShortError("short_audio_failed", exc.message) from exc
            if HARD_DURATION_MIN <= float(dry2["duration"]) <= HARD_DURATION_MAX:
                dry = dry2
                dry_dur = float(dry["duration"])
                applied_tempo = nudged

    if enforce_duration and not (HARD_DURATION_MIN <= dry_dur <= HARD_DURATION_MAX):
        raise ShortError(
            "short_duration_invalid",
            f"Short voice duration {dry_dur:.2f}s is outside allowed range [{HARD_DURATION_MIN:.0f}, {HARD_DURATION_MAX:.0f}]s",
            fields=["beats"],
        )

    # Final Whisper alignment on the final dry WAV
    try:
        heard = aligner_obj.heard(vplan.chunks, dry["spans"], dry["dry_path"], ctx, workdir)
    except VoiceError as exc:
        raise ShortError("short_alignment_failed", exc.message) from exc
    if ctx.cancelled():
        raise ShortError("short_alignment_failed", "Short alignment cancelled", retry="later")

    words, stats = align.build_words(vplan.chunks, dry["spans"], heard)
    beat_map = _word_beat_ids(vplan.chunks)
    for w, bid in zip(words, beat_map):
        w["beat"] = bid

    _validate_alignment(words, stats, plan, dry_dur, min_match_ratio=min_match_ratio)

    tail_warnings = align.detect_tail_warnings(vplan.chunks, dry["spans"], heard, dry["dry_path"])
    frames, duration, shot_timings = compute_shot_timings(plan, words, dry_dur, fps=FPS)

    words_doc = {
        "schema": "bti.short.words/1",
        "duration": round(duration, 4),
        "audio_duration": round(dry_dur, 4),
        "frames": frames,
        "tempo": applied_tempo,
        "matched": stats["matched"],
        "total": stats["total"],
        "match_ratio": round(stats["matched"] / max(1, stats["total"]), 4),
        "tail_warnings": tail_warnings,
        "words": words,
        "shots": shot_timings,
    }
    words_path = workdir / "words.json"
    write_json_atomic(words_path, words_doc, levels=2)

    return {
        "dry_path": dry["dry_path"],
        "words_path": words_path,
        "words": words,
        "stats": stats,
        "tail_warnings": tail_warnings,
        "audio_duration": dry_dur,
        "duration": duration,
        "frames": frames,
        "tempo": applied_tempo,
        "shot_timings": shot_timings,
    }


def _speech_ranges(words: list[dict[str, Any]], pauses: list[dict[str, Any]], duration: float) -> list[list[float]]:
    valid = [w for w in words if isinstance(w.get("s"), (int, float)) and isinstance(w.get("e"), (int, float)) and w["e"] > w["s"]]
    if not valid:
        return [[0.0, duration]]
    last_word = max(float(w["e"]) for w in valid)
    speech: list[list[float]] = []
    start = float(valid[0]["s"])
    for gap in pauses:
        if gap["start"] > start:
            speech.append([start, float(gap["start"])])
        start = float(gap["end"])
    if last_word > start:
        speech.append([start, last_word])
    return speech or [[float(valid[0]["s"]), last_word]]


def select_music_cue(
    pdir: Path,
    duration: float,
    words: list[dict[str, Any]],
    *,
    library_rows: dict[str, dict[str, Any]] | None = None,
    music_root: Path | None = None,
) -> tuple[Path, dict[str, Any], dict[str, Any]] | None:
    """Pick one valid licensed background recording from `music.json` (never modifying `music.json`).

    Priority: first cue -> first `ending` cue -> first `bed` cue -> None (voice-only).
    """
    doc = music_store.read(pdir)
    if not isinstance(doc, dict):
        return None
    raw_cues = doc.get("cues")
    if not isinstance(raw_cues, list) or not raw_cues:
        return None
    rows = library_rows if library_rows is not None else music_library.index()
    root = Path(music_root) if music_root is not None else music_library.directory()

    ordered: list[dict[str, Any]] = []
    if isinstance(raw_cues[0], dict):
        ordered.append(raw_cues[0])
    ordered.extend(c for c in raw_cues[1:] if isinstance(c, dict) and c.get("role") == "ending")
    ordered.extend(c for c in raw_cues[1:] if isinstance(c, dict) and c.get("role") == "bed")

    gaps = music_inputs.pauses(words)
    speech = _speech_ranges(words, gaps, duration)
    voice_end = max((float(w["e"]) for w in words if isinstance(w.get("e"), (int, float))), default=duration)

    for raw in ordered:
        rec_id = raw.get("recording")
        if not isinstance(rec_id, str) or rec_id not in rows:
            continue
        row = rows[rec_id]
        if row.get("license") not in _ALLOWED_LICENSES:
            continue
        try:
            rec_dur = float(row.get("duration") or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(rec_dur) or rec_dur < duration:
            continue
        try:
            path = music_export.recording_path(root, row)
        except Exception:
            continue
        orig_offset = raw.get("offset", 0.0)
        try:
            orig_offset_f = float(orig_offset)
        except (TypeError, ValueError):
            orig_offset_f = 0.0
        safe_offset = max(0.0, min(orig_offset_f, rec_dur - duration))
        cue = {
            "recording": rec_id,
            "start": 0.0,
            "end": duration,
            "offset": safe_offset,
            "role": "bed",
            "level": "soft",
            "fade_in": min(0.35, duration / 2.0),
            "fade_out": min(1.50, duration / 2.0),
            "speech": speech,
            "pauses": gaps,
            "voice_end": voice_end,
        }
        return path, cue, row
    return None


def mix_short_audio(
    ffmpeg: list[str] | str,
    dry_wav: Path,
    out_m4a: Path,
    duration: float,
    *,
    music_choice: tuple[Path, dict[str, Any], dict[str, Any]] | None = None,
    workdir: Path | None = None,
) -> dict[str, Any]:
    """Mix Short voice (+ optional music bed) and master to AAC 192k 48kHz stereo at -14 LUFS / <= -1 dBTP."""
    ff_cmd = [ffmpeg] if isinstance(ffmpeg, str) else list(ffmpeg)
    out_m4a = Path(out_m4a)
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    try:
        if music_choice is not None:
            rec_path, cue, _row = music_choice
            res = music_mix.render({
                "ffmpeg": ff_cmd,
                "voice": str(dry_wav),
                "cues": [(str(rec_path), cue)],
                "out": str(out_m4a),
                "duration": duration,
            })
            return {**res, "voice_only": False}

        # Voice-only fallback: format mono dry voice to 48kHz stereo PCM, then reuse shared master_aac helper.
        tmp_dir = Path(workdir) if workdir is not None else out_m4a.parent
        tmp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=tmp_dir, prefix="short-vo-", suffix=".wav", delete=False) as tf:
            stereo_wav = Path(tf.name)
        try:
            proc = subprocess.run(
                [
                    *ff_cmd, "-y", "-v", "error", "-nostdin", "-i", str(dry_wav),
                    "-af", f"aformat=channel_layouts=stereo,apad=whole_dur={duration:.6f},atrim=duration={duration:.6f}",
                    "-c:a", "pcm_f32le", "-ar", str(SR), str(stereo_wav),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr[-1000:])
            res = music_mix.master_aac(
                ff_cmd,
                stereo_wav,
                out_m4a,
                duration,
                target_lufs=-14.0,
                tol_lufs=0.5,
                max_tp=-1.0,
                stereo=True,
            )
            return {**res, "voice_only": True}
        finally:
            stereo_wav.unlink(missing_ok=True)
    except ShortError:
        raise
    except Exception as exc:
        raise ShortError("short_audio_failed", f"Audio mastering failed: {exc}") from exc
