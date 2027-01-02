"""Silent Short classical music selection, cached RMS climax scoring, and AAC mastering."""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from bti.music import export as music_export
from bti.music import library as music_library
from bti.music import mix as music_mix
from bti.music import store as music_store
from bti.script.store import write_json_atomic

from .plan import ShortError

FPS = 30
TARGET_LUFS = -14.0
TOL_LUFS = 0.5
MAX_TP = -1.0
RMS_BIN_S = 0.5
FADE_IN_S = 0.12
FADE_OUT_S = 0.55
_EDGE_PAD_S = 3.0
_MIN_HEADROOM_S = 8.0
_PCM_SR = 8000
_ALLOWED_LICENSES = frozenset({"CC0", "Public domain"})
_POLICY_FILE = "shorts_music.json"
_CACHE_FILE = "shorts_rms_cache.json"
_FAST_TEMPO_RE = re.compile(
    r"\b(?:vivace|allegro|allegretto|presto|prestissimo|scherzo|galop|march|marcia|rondo|polka|waltz|valse|tarantella|gigue|bourr[eé]e|courante|badinerie|capriccio|toccata|finale|agitato|con fuoco|furioso|con brio)\b",
    re.I,
)
_SLOW_EMOTIONAL_RE = re.compile(
    r"\b(?:adagio|largo|larghetto|lento|grave|andante|air|sarabande|nocturne|prelude|pr[eé]lude|elegy|el[eé]gie|lament|pavane|berceuse|lacrimosa|requiem|meditation|m[eé]ditation|chaconne|chant|cantabile|sostenuto|des pas|moonlight|gymnop[eé]die|gnossienne)\b",
    re.I,
)
_MOOD_BONUS = 1.5
_DIVERSITY_SCORE_BAND = 2.0
_DIVERSITY_MIN_LIFT_DB = 1.5
_DIVERSITY_POOL_SIZE = 5


def _track_label(row: dict[str, Any]) -> str:
    parts = [
        str(row.get("composer") or "").strip(),
        str(row.get("work") or "").strip(),
        str(row.get("title") or "").strip(),
    ]
    return " ".join(p for p in parts if p)


def _ffmpeg_cmd(ffmpeg: str | list[str] | None) -> list[str]:
    if ffmpeg is None:
        from bti.export.render import Tools
        from bti.export.settings import load_settings
        return list(Tools.from_settings(load_settings()).ffmpeg)
    return [ffmpeg] if isinstance(ffmpeg, str) else list(ffmpeg)


def load_shorts_music_policy(music_dir: Path) -> dict[str, Any]:
    """Read optional `<music_dir>/shorts_music.json` (`{\"allow\": [...], \"deny\": [...]}`)."""
    path = Path(music_dir) / _POLICY_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def compute_rms_curve(
    audio_path: Path,
    *,
    ffmpeg: str | list[str],
    bin_s: float = RMS_BIN_S,
) -> list[float]:
    """Decode audio to 8 kHz mono s16le PCM and return per-bin RMS levels in dBFS."""
    ff = _ffmpeg_cmd(ffmpeg)
    cmd = [
        *ff, "-v", "error", "-nostdin",
        "-i", str(audio_path),
        "-ac", "1", "-ar", str(_PCM_SR),
        "-f", "s16le", "pipe:1",
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace")[-300:]
        raise ShortError("short_audio_failed", f"Could not analyze audio {Path(audio_path).name}: {err}")
    samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    bin_samples = max(1, int(round(_PCM_SR * bin_s)))
    n_bins = samples.size // bin_samples
    if n_bins <= 0:
        return []
    frames = samples[: n_bins * bin_samples].reshape(n_bins, bin_samples)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db = np.maximum(-90.0, 20.0 * np.log10(np.maximum(rms, 1e-5)))
    return [round(float(x), 3) for x in db]


def cached_rms_curve(
    row: dict[str, Any],
    audio_path: Path,
    cache_path: Path,
    *,
    ffmpeg: str | list[str],
    bin_s: float = RMS_BIN_S,
) -> list[float]:
    """Return cached 0.5s RMS dBFS curve keyed by recording ID, mtime, and byte size."""
    rec_id = str(row["id"])
    st = audio_path.stat()
    sig_mtime = st.st_mtime_ns
    sig_size = st.st_size

    cache: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
        except (OSError, ValueError):
            cache = {}

    entry = cache.get(rec_id)
    if (
        isinstance(entry, dict)
        and entry.get("mtime_ns") == sig_mtime
        and entry.get("size") == sig_size
        and abs(float(entry.get("bin_s") or 0.0) - bin_s) < 1e-6
        and isinstance(entry.get("rms_db"), list)
        and entry["rms_db"]
    ):
        return [float(x) for x in entry["rms_db"]]

    curve = compute_rms_curve(audio_path, ffmpeg=ffmpeg, bin_s=bin_s)
    cache[rec_id] = {
        "mtime_ns": sig_mtime,
        "size": sig_size,
        "bin_s": bin_s,
        "rms_db": curve,
    }
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(cache_path, cache, levels=2)
    except OSError:
        pass
    return curve


def score_music_window(
    rms_db: list[float],
    duration_s: float,
    climax_t: float,
    *,
    bin_s: float = RMS_BIN_S,
) -> dict[str, float] | None:
    """Slide a `duration_s` window across `rms_db` to align a musical swell peak to `climax_t`."""
    if not rms_db or duration_s <= 0.0 or bin_s <= 0.0:
        return None
    arr = np.asarray(rms_db, dtype=np.float32)
    win_bins = int(round(duration_s / bin_s))
    if win_bins < 4:
        return None

    total_s = arr.size * bin_s
    pad_s = _EDGE_PAD_S if total_s >= duration_s + 2.0 * _EDGE_PAD_S else 0.0
    min_start = int(math.ceil(pad_s / bin_s))
    max_start = int(math.floor((total_s - duration_s - pad_s) / bin_s))
    if max_start < min_start:
        if arr.size < win_bins:
            return None
        min_start, max_start = 0, arr.size - win_bins

    # 3-bin moving average smooths transient plucks while preserving phrase swells
    if arr.size >= 3:
        kernel = np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0], dtype=np.float32)
        smooth = np.convolve(np.pad(arr, 1, mode="edge"), kernel, mode="valid")
    else:
        smooth = arr

    p_lo = max(0, int(round(0.55 * win_bins)))
    p_hi = min(win_bins, max(p_lo + 1, int(round(0.88 * win_bins))))
    early_lo = max(0, int(round(0.15 * win_bins)))
    early_hi = min(win_bins, max(early_lo + 1, int(round(0.40 * win_bins))))
    mid_lo = max(0, int(round(0.60 * win_bins)))
    mid_hi = min(win_bins, max(mid_lo + 1, int(round(0.82 * win_bins))))
    open_hi = min(win_bins, max(1, int(round(0.20 * win_bins))))

    best: dict[str, float] | None = None
    for s_bin in range(min_start, max_start + 1):
        seg = smooth[s_bin : s_bin + win_bins]
        mean_db = float(np.mean(seg))
        if mean_db <= -55.0:
            continue

        peak_rel_bin = p_lo + int(np.argmax(seg[p_lo:p_hi]))
        peak_s = (peak_rel_bin + 0.5) * bin_s
        peak_db = float(seg[peak_rel_bin])

        align_err = abs(peak_s - climax_t)
        lift_db = float(np.mean(seg[mid_lo:mid_hi]) - np.mean(seg[early_lo:early_hi]))
        opening_drop = float(peak_db - np.mean(seg[:open_hi]))

        # Alignment: crisp bonus when peak lands within 1.5s of climax_t
        if align_err <= 1.5:
            align_score = 4.0 - align_err * 0.8
        else:
            align_score = 2.8 - (align_err - 1.5) * 1.4

        # Dynamic lift: reward +1.5..+6.0 dB swell; strongly penalize flat/falling windows
        if lift_db < 0.5:
            lift_score = -5.0 + (lift_db - 0.5) * 2.0
        elif lift_db <= 6.0:
            lift_score = min(lift_db, 5.0) * 1.2
        else:
            lift_score = 6.0 - (lift_db - 6.0) * 0.3

        # Calmer opening before the swell
        if opening_drop >= 1.5:
            open_score = min(opening_drop, 6.0) * 0.35
        else:
            open_score = (opening_drop - 1.5) * 0.7

        # Gentle penalty if the excerpt is globally near-silent / whisper-thin
        quiet_pen = -2.0 if mean_db < -38.0 else 0.0

        score = align_score + lift_score + open_score + quiet_pen
        if best is None or score > best["score"]:
            start_s = round(s_bin * bin_s, 3)
            best = {
                "start_s": start_s,
                "end_s": round(start_s + duration_s, 3),
                "peak_s": round(peak_s, 3),
                "lift_db": round(lift_db, 3),
                "align_err": round(align_err, 3),
                "score": round(score, 4),
            }
    return best


def _eligible_candidates(
    pdir: Path,
    duration_s: float,
    *,
    music_dir: Path,
    exclude_ids: set[str],
) -> list[tuple[dict[str, Any], Path]]:
    rows = music_library.read(music_dir)
    policy = load_shorts_music_policy(music_dir)
    allow = set(policy.get("allow") or []) if isinstance(policy.get("allow"), list) and policy.get("allow") else None
    deny = set(policy.get("deny") or []) if isinstance(policy.get("deny"), list) else set()

    def _collect(all_rows: list[dict[str, Any]], min_dur: float, *, respect_policy: bool = True) -> list[tuple[dict[str, Any], Path]]:
        found: list[tuple[dict[str, Any], Path]] = []
        for row in all_rows:
            rid = str(row.get("id") or "")
            if not rid or rid in exclude_ids or row.get("hidden"):
                continue
            if respect_policy:
                if rid in deny:
                    continue
                if allow is not None and rid not in allow:
                    continue
            if row.get("license") not in _ALLOWED_LICENSES:
                continue
            try:
                rec_dur = float(row.get("duration") or 0.0)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(rec_dur) or rec_dur < min_dur:
                continue
            try:
                path = music_export.recording_path(music_dir, row)
            except Exception:
                continue
            found.append((row, path))
        return found

    candidates = _collect(rows, duration_s + _MIN_HEADROOM_S, respect_policy=True)
    if candidates:
        return candidates

    # Fallback: inspect project's music.json cues for any existing licensed file >= duration_s + 2.0
    by_id = {str(r["id"]): r for r in rows}
    doc = music_store.read(pdir)
    if isinstance(doc, dict) and isinstance(doc.get("cues"), list):
        cue_rows = []
        seen: set[str] = set()
        for cue in doc["cues"]:
            rid = cue.get("recording") if isinstance(cue, dict) else None
            if isinstance(rid, str) and rid in by_id and rid not in seen:
                seen.add(rid)
                cue_rows.append(by_id[rid])
        candidates = _collect(cue_rows, duration_s + 2.0, respect_policy=False)
    return candidates


def select_short_music(
    pdir: Path,
    duration_s: float,
    climax_t: float,
    *,
    ffmpeg: str | list[str] | None = None,
    music_dir: Path | None = None,
    exclude_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Select the highest-scoring licensed classical recording and swell window synced to `climax_t`."""
    pdir = Path(pdir)
    mdir = Path(music_dir) if music_dir is not None else music_library.directory()
    ff = _ffmpeg_cmd(ffmpeg)
    excl = set(exclude_ids or ())

    candidates = _eligible_candidates(pdir, duration_s, music_dir=mdir, exclude_ids=excl)
    if not candidates:
        raise ShortError("short_audio_failed", "No approved music recordings found for Short.")

    # Reject fast/bouncy movements unless doing so leaves zero eligible candidates.
    calm_candidates = [(row, path) for row, path in candidates if not _FAST_TEMPO_RE.search(_track_label(row))]
    if calm_candidates:
        candidates = calm_candidates

    cache_path = mdir / _CACHE_FILE
    scored_candidates: list[dict[str, Any]] = []
    for row, path in candidates:
        curve = cached_rms_curve(row, path, cache_path, ffmpeg=ff, bin_s=RMS_BIN_S)
        scored = score_music_window(curve, duration_s, climax_t, bin_s=RMS_BIN_S)
        if scored is None:
            continue
        label = _track_label(row)
        mood_bonus = _MOOD_BONUS if (row.get("calm") is True or _SLOW_EMOTIONAL_RE.search(label)) else 0.0
        scored_candidates.append({
            "row": row,
            "path": path,
            "start_s": scored["start_s"],
            "end_s": scored["end_s"],
            "peak_s": scored["peak_s"],
            "lift_db": scored["lift_db"],
            "align_err": scored["align_err"],
            "score": round(scored["score"] + mood_bonus, 4),
        })

    if not scored_candidates:
        raise ShortError("short_audio_failed", "No approved music recordings yielded a valid climax window.")

    scored_candidates.sort(key=lambda item: (-item["score"], str(item["row"].get("id") or "")))
    best_score = scored_candidates[0]["score"]
    pool = [
        item for item in scored_candidates
        if item["score"] >= best_score - _DIVERSITY_SCORE_BAND and item["lift_db"] >= _DIVERSITY_MIN_LIFT_DB
    ][:_DIVERSITY_POOL_SIZE]
    if len(pool) > 1:
        idx = zlib.crc32(pdir.name.encode("utf-8")) % len(pool)
        return pool[idx]
    return pool[0] if pool else scored_candidates[0]


def master_short_music(
    selection: dict[str, Any],
    out_m4a: Path,
    duration_s: float,
    *,
    tools=None,
    scratch_dir: Path | None = None,
) -> dict[str, Any]:
    """Trim selected excerpt with clean fades and master to AAC 192k 48kHz stereo at -14 LUFS / <= -1 dBTP."""
    if tools is None:
        from bti.export.render import Tools
        from bti.export.settings import load_settings
        tools = Tools.from_settings(load_settings())
    ff = _ffmpeg_cmd(tools.ffmpeg)

    out_m4a = Path(out_m4a)
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(scratch_dir) if scratch_dir is not None else out_m4a.parent
    tmp_dir.mkdir(parents=True, exist_ok=True)

    start_s = float(selection["start_s"])
    fade_out_start = max(0.0, float(duration_s) - FADE_OUT_S)
    af = (
        f"aformat=channel_layouts=stereo,"
        f"afade=t=in:st=0:d={FADE_IN_S:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d={FADE_OUT_S:.3f},"
        f"apad=whole_dur={duration_s:.6f},atrim=duration={duration_s:.6f}"
    )

    with tempfile.NamedTemporaryFile(dir=tmp_dir, prefix="short-mus-", suffix=".wav", delete=False) as tf:
        tmp_wav = Path(tf.name)
    try:
        proc = subprocess.run(
            [
                *ff, "-y", "-v", "error", "-nostdin",
                "-ss", f"{start_s:.6f}",
                "-i", str(selection["path"]),
                "-t", f"{duration_s:.6f}",
                "-af", af,
                "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2",
                str(tmp_wav),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise ShortError("short_audio_failed", f"Music trim failed: {proc.stderr[-400:]}")

        try:
            mastered = music_mix.master_aac(
                ff,
                tmp_wav,
                out_m4a,
                duration_s,
                target_lufs=TARGET_LUFS,
                tol_lufs=TOL_LUFS,
                max_tp=MAX_TP,
                stereo=True,
            )
        except Exception as exc:
            raise ShortError("short_audio_failed", f"Music mastering failed: {exc}") from exc

        row = selection.get("row") or {}
        return {
            **mastered,
            "recording_id": str(row.get("id") or ""),
            "title": str(row.get("title") or row.get("work") or "").strip(),
            "composer": str(row.get("composer") or "").strip(),
            "start_s": round(start_s, 3),
            "end_s": round(start_s + float(duration_s), 3),
            "peak_s": float(selection.get("peak_s") or 0.0),
            "lift_db": float(selection.get("lift_db") or 0.0),
        }
    finally:
        tmp_wav.unlink(missing_ok=True)
