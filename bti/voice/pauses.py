"""Post-VC, pre-music-mix beat pause extension (PA1).

Scans candidate beat boundaries inside the dry assembled mono voice track, locates clean low-energy
(and low high-frequency) valleys, inserts exact integer-sample silence with short linear fades at
a safe zero-crossing inside the valley core, and shifts `words` and `spans` by the exact cumulative
sample offsets. Only `numpy` and the Python stdlib are used.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .config import DEFAULT_PAUSE_EXTENSION, PAUSE_TIERS

_QUESTION_END = re.compile(r"\?[\"”')]*$")
_SENT_START = re.compile(r'^["“‘\'(\[]*[A-Z0-9]')
_SENT_CLOSE_STRIP = "\"'”’)]"
_SENT_OPEN_STRIP = "\"“‘'(["
_ABBREVS = frozenset({
    "mr", "mrs", "ms", "dr", "st", "vs", "c", "ca", "no", "vol",
    "fig", "jr", "sr", "prof", "e.g", "i.e",
})
_ONE_SIDED_ANCHOR_MAX_S = 1.5
_ONE_SIDED_MIN_VALLEY_MS = 150
_ONE_SIDED_MAX_CORE_DB = -55.0
_STRONG_OPENERS = re.compile(
    r"^(?:"
    r"now look\b|now turn\b|now step\b|step back\b|look closer\b|look up\b|look down\b|"
    r"turn to\b|across the\b|behind |above |below |beside |"
    r"in the background\b|in the foreground\b|on the left\b|on the right\b|"
    r"at the top\b|at the bottom\b|at the center\b|at the centre\b|"
    r"without |except |instead\b|yet,|still,|even so\b|however\b|then again\b|"
    r"another |there's another\b|there is another\b|or perhaps\b|"
    r"years later\b|decades later\b|centuries later\b|long after\b|before long\b"
    r")",
    re.IGNORECASE,
)


@dataclass
class PauseResult:
    voice: np.ndarray
    spans: list[dict]
    words: list[dict]
    duration: float
    report: dict
    cuts: list[dict] = field(default_factory=list)


def _db(rms: float) -> float:
    return 20.0 * math.log10(max(rms, 1e-10))


def _protected_chapters(plan) -> set[str]:
    protected: set[str] = set()
    chapters = getattr(getattr(plan, "narration", None), "chapters", None) or []
    for ch in chapters:
        if getattr(ch, "card", False):
            protected.add(ch.id)
    if chapters:
        if getattr(chapters[0], "role", "") == "cold_open":
            for ch in chapters[1:]:
                if any(getattr(b, "text", "").strip() for b in getattr(ch, "beats", []) or []):
                    protected.add(ch.id)
                    break
        else:
            protected.add(chapters[0].id)
    for c in getattr(plan, "chunks", None) or []:
        if getattr(c, "gap_kind", "") in ("title", "card"):
            protected.add(c.chapter)
    return protected


def _beat_list(plan, ranges: list[tuple[int, int]]) -> list[dict]:
    chunks = plan.chunks
    texts = {
        b.id: b.text
        for ch in plan.narration.chapters
        for b in ch.beats
    }
    beats: list[dict] = []
    by_beat: dict[str, dict] = {}
    for c, (w0, w1) in zip(chunks, ranges):
        units = getattr(c, "units", None) or []
        if any(getattr(u, "beat", "") for u in units):
            pos = w0
            for u in units:
                bid = u.beat or c.beat
                uw = len(u.written)
                b = by_beat.get(bid)
                if b is None:
                    b = {
                        "id": bid,
                        "chapter": c.chapter,
                        "text": " ".join(texts.get(bid, "").split()),
                        "w0": pos,
                        "w1": pos + uw,
                    }
                    by_beat[bid] = b
                    beats.append(b)
                else:
                    b["w1"] = pos + uw
                pos += uw
        else:
            b = by_beat.get(c.beat)
            if b is None:
                b = {
                    "id": c.beat,
                    "chapter": c.chapter,
                    "text": " ".join(texts.get(c.beat, "").split()),
                    "w0": w0,
                    "w1": w1,
                }
                by_beat[c.beat] = b
                beats.append(b)
            b["w1"] = w1
    return beats


def _is_sentence_boundary(w_prev_text: str, w_next_text: str) -> bool:
    stripped = (w_prev_text or "").rstrip(_SENT_CLOSE_STRIP)
    if not stripped or stripped[-1] not in ".!?":
        return False
    core = stripped[:-1].lstrip(_SENT_OPEN_STRIP).lower()
    if core in _ABBREVS:
        return False
    return bool(_SENT_START.match((w_next_text or "").lstrip()))


def _beat_boundaries(
    plan,
    ranges: list[tuple[int, int]],
    cfg: dict,
    overrides: dict,
    words: list[dict] | None = None,
) -> list[dict]:
    beats = [b for b in _beat_list(plan, ranges) if b["w1"] > b["w0"]]
    protected = _protected_chapters(plan)
    candidates: list[dict] = []
    beat_prev_idxs: set[int] = set()
    for prev_b, next_b in zip(beats, beats[1:]):
        if next_b["chapter"] != prev_b["chapter"]:
            if next_b["chapter"] in protected:
                continue
            tier = "chapter"
            target_s = float(cfg["chapter_min_s"])
        else:
            bid = prev_b["id"]
            if bid in overrides:
                ov = overrides[bid]
                if ov == "none":
                    continue
                if isinstance(ov, str) and ov in PAUSE_TIERS:
                    tier = ov
                    target_s = float(cfg[f"{ov}_min_s"])
                elif isinstance(ov, (int, float)) and not isinstance(ov, bool):
                    if float(ov) <= 0.0:
                        continue
                    tier = "override"
                    target_s = float(ov)
                else:
                    continue
            elif _QUESTION_END.search(prev_b["text"].rstrip()):
                tier = "question"
                target_s = float(cfg["question_min_s"])
            elif _STRONG_OPENERS.match(next_b["text"].lstrip()):
                tier = "strong"
                target_s = float(cfg["strong_min_s"])
            else:
                tier = "beat"
                target_s = float(cfg["beat_min_s"])
        p_idx = prev_b["w1"] - 1
        beat_prev_idxs.add(p_idx)
        candidates.append({
            "prev_beat": prev_b["id"],
            "next_beat": next_b["id"],
            "prev_chapter": prev_b["chapter"],
            "next_chapter": next_b["chapter"],
            "prev_last_idx": p_idx,
            "next_first_idx": next_b["w0"],
            "tier": tier,
            "target_s": target_s,
            "is_sentence": False,
        })

    sentence_min_s = float(cfg.get("sentence_min_s", 0.0))
    if words and sentence_min_s > 0.0:
        for b in beats:
            for i in range(b["w0"], b["w1"] - 1):
                if i in beat_prev_idxs or i + 1 >= len(words):
                    continue
                if _is_sentence_boundary(words[i]["w"], words[i + 1]["w"]):
                    candidates.append({
                        "prev_beat": b["id"],
                        "next_beat": b["id"],
                        "prev_chapter": b["chapter"],
                        "next_chapter": b["chapter"],
                        "prev_last_idx": i,
                        "next_first_idx": i + 1,
                        "tier": "sentence",
                        "target_s": sentence_min_s,
                        "is_sentence": True,
                    })

    candidates.sort(key=lambda c: (c["prev_last_idx"], 0 if not c.get("is_sentence") else 1))
    deduped: list[dict] = []
    seen_prev: set[int] = set()
    for c in candidates:
        if c["prev_last_idx"] in seen_prev:
            continue
        seen_prev.add(c["prev_last_idx"])
        deduped.append(c)
    return deduped


def _nearest_zero_crossing(voice: np.ndarray, idx: int, lo: int, hi: int, radius: int) -> int:
    a = max(lo, idx - radius)
    b = min(hi, idx + radius)
    if b <= a + 1:
        return min(max(idx, lo), hi)
    seg = voice[a:b]
    # Sign changes between consecutive samples.
    prod = seg[:-1] * seg[1:]
    crossings = np.flatnonzero(prod <= 0.0)
    if crossings.size == 0:
        return int(a + int(np.argmin(np.abs(seg))))
    # Pick crossing sample closest to zero, breaking ties by distance to `idx`.
    best = idx
    best_key = (float("inf"), float("inf"))
    for c in crossings:
        cand = a + int(c) if abs(seg[c]) <= abs(seg[c + 1]) else a + int(c) + 1
        key = (abs(cand - idx), abs(float(voice[cand])))
        if key < best_key:
            best_key = key
            best = cand
    return int(min(max(best, lo), hi))


def _find_clean_valley(
    voice: np.ndarray,
    sr: int,
    w_prev: dict,
    w_next: dict,
    cfg: dict,
    *,
    anchor_side: str | None = None,
) -> tuple[dict | None, str | None]:
    total_samples = len(voice)
    total_dur = total_samples / sr if sr > 0 else 0.0
    search_start = max(0.0, float(w_prev["s"]) + 0.04)
    search_end = min(total_dur, float(w_next["e"]) - 0.04)
    if anchor_side == "prev":
        anchor_end = min(total_dur, float(w_prev["e"]) + _ONE_SIDED_ANCHOR_MAX_S)
        search_end = min(search_end, anchor_end)
    elif anchor_side == "next":
        anchor_start = max(0.0, float(w_next["s"]) - _ONE_SIDED_ANCHOR_MAX_S)
        search_start = max(search_start, anchor_start)
    if search_end - search_start < 0.02:
        search_start = max(0.0, float(w_prev["e"]) - 0.05)
        search_end = min(total_dur, float(w_next["s"]) + 0.05)
        if anchor_side == "prev":
            search_end = min(search_end, min(total_dur, float(w_prev["e"]) + _ONE_SIDED_ANCHOR_MAX_S))
        elif anchor_side == "next":
            search_start = max(search_start, max(0.0, float(w_next["s"]) - _ONE_SIDED_ANCHOR_MAX_S))
    s0 = max(0, min(total_samples, int(round(search_start * sr))))
    s1 = max(0, min(total_samples, int(round(search_end * sr))))
    win = max(1, int(round(0.010 * sr)))
    hop = max(1, int(round(0.005 * sr)))
    if s1 - s0 < win:
        return None, "skipped_no_valley"

    seg = voice[s0:s1].astype(np.float32, copy=False)
    frames = np.lib.stride_tricks.sliding_window_view(seg, win)[::hop]
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    rms_db = 20.0 * np.log10(np.maximum(rms, 1e-10))

    # High-frequency RMS (> hf_guard_hz) via Parseval's theorem on the rectangular-windowed rFFT.
    freqs = np.fft.rfftfreq(win, d=1.0 / sr)
    hf_mask = freqs > float(cfg["hf_guard_hz"])
    if np.any(hf_mask):
        weights = np.full(len(freqs), 2.0, dtype=np.float64)
        weights[0] = 1.0
        if win % 2 == 0:
            weights[-1] = 1.0
        spec = np.fft.rfft(frames, axis=1)
        hf_energy = (weights[hf_mask] * (np.abs(spec[:, hf_mask]) ** 2)).sum(axis=1) / float(win * win)
        hf_rms_db = 20.0 * np.log10(np.maximum(np.sqrt(np.maximum(hf_energy, 0.0)), 1e-10))
    else:
        hf_rms_db = np.full(len(rms_db), -200.0, dtype=np.float64)

    silence_db = float(cfg["silence_db"])
    hf_guard_db = float(cfg["hf_guard_db"])
    quiet = (rms_db < silence_db) & (hf_rms_db < hf_guard_db)
    if not np.any(quiet):
        return None, "skipped_no_valley"

    # Find longest contiguous run of quiet frames.
    best_start = best_end = 0
    cur_start = None
    for i, q in enumerate(quiet):
        if q and cur_start is None:
            cur_start = i
        elif not q and cur_start is not None:
            if i - cur_start > best_end - best_start:
                best_start, best_end = cur_start, i
            cur_start = None
    if cur_start is not None and len(quiet) - cur_start > best_end - best_start:
        best_start, best_end = cur_start, len(quiet)

    v_start = s0 + best_start * hop
    v_end = min(s1, s0 + (best_end - 1) * hop + win)
    valley_ms = (v_end - v_start) / sr * 1000.0
    if valley_ms < float(cfg["min_valley_ms"]):
        return None, "skipped_no_valley"

    guard = int(round(float(cfg["guard_ms"]) / 1000.0 * sr))
    c_start = v_start + guard
    c_end = v_end - guard
    if c_end <= c_start:
        return None, "skipped_core_loud"

    core_seg = voice[c_start:c_end]
    core_rms = float(np.sqrt(np.mean(core_seg.astype(np.float64) ** 2)))
    core_rms_db = _db(core_rms)
    if core_rms_db > float(cfg["core_db"]):
        return None, "skipped_core_loud"

    # Pick centre of the quietest frame inside the core region.
    if c_end - c_start >= win:
        core_frames = np.lib.stride_tricks.sliding_window_view(core_seg.astype(np.float32, copy=False), win)[::hop]
        core_f_rms = np.mean(core_frames.astype(np.float64) ** 2, axis=1)
        min_fi = int(np.argmin(core_f_rms))
        raw_cut = c_start + min_fi * hop + win // 2
    else:
        raw_cut = (c_start + c_end) // 2
    zc_radius = max(1, int(round(0.002 * sr)))
    cut_sample = _nearest_zero_crossing(voice, raw_cut, c_start, c_end, zc_radius)
    actual_gap_s = (v_end - v_start) / sr
    return {
        "cut_sample": cut_sample,
        "v_start": v_start,
        "v_end": v_end,
        "v_start_s": v_start / sr,
        "v_end_s": v_end / sr,
        "actual_gap_s": actual_gap_s,
        "valley_ms": round(valley_ms, 1),
        "core_db": round(core_rms_db, 1),
    }, None


def shift_heard(heard: dict | None, cuts: list[dict], sr: int) -> dict | None:
    """Shift Whisper heard-word timestamps by the accepted silence insertions."""
    if not heard or not cuts:
        return heard
    cuts_s = [
        (c["cut_sample"] / sr, c["v_start_s"], c["v_end_s"], c["add_samples"] / sr)
        for c in cuts
    ]
    out: dict = {}
    for idx, items in heard.items():
        if not isinstance(items, list):
            out[idx] = items
            continue
        shifted = []
        for hw in items:
            s0 = float(hw["s"])
            e0 = float(hw["e"])
            s_shift = 0.0
            e_shift = 0.0
            e_clamped = e0
            for cut_s, v_start_s, _v_end_s, add_s in cuts_s:
                if s0 < cut_s < e_clamped:
                    e_clamped = max(s0, min(e_clamped, v_start_s))
                else:
                    if s0 >= cut_s:
                        s_shift += add_s
                    if e_clamped >= cut_s:
                        e_shift += add_s
            s = s0 + s_shift
            e = e_clamped + e_shift
            shifted.append({**hw, "s": round(s, 4), "e": round(max(s, e), 4)})
        out[idx] = shifted
    return out


def extend_pauses(
    voice: np.ndarray,
    sr: int,
    plan,
    spans: list[dict],
    sample_spans: list[tuple[int, int]],
    words: list[dict],
    ranges: list[tuple[int, int]],
    match_kinds: list[str],
    *,
    aligner_quality: str,
    cfg: dict | None = None,
    overrides: dict | None = None,
) -> PauseResult:
    """Extend clean inter-beat silence valleys in `voice` and shift `words` and `spans` accurately."""
    eff_cfg = {**DEFAULT_PAUSE_EXTENSION, **(cfg or {})}
    eff_overrides = dict(overrides or {})
    new_spans = [dict(sp) for sp in spans]
    new_words = [dict(w) for w in words]

    if not eff_cfg.get("enabled", True):
        return PauseResult(
            voice=voice,
            spans=new_spans,
            words=new_words,
            duration=len(voice) / sr if sr > 0 else 0.0,
            report={
                "enabled": False,
                "aligner_quality": aligner_quality,
                "skipped_reason": "disabled",
                "extended": 0,
                "already_ok": 0,
                "skipped": 0,
                "added_s": 0.0,
                "boundaries": [],
            },
        )
    if aligner_quality != "aligned":
        return PauseResult(
            voice=voice,
            spans=new_spans,
            words=new_words,
            duration=len(voice) / sr if sr > 0 else 0.0,
            report={
                "enabled": True,
                "aligner_quality": aligner_quality,
                "skipped_reason": "aligner_not_aligned",
                "extended": 0,
                "already_ok": 0,
                "skipped": 0,
                "added_s": 0.0,
                "boundaries": [],
            },
        )

    candidates = _beat_boundaries(plan, ranges, eff_cfg, eff_overrides, words=words)
    max_add_s = float(eff_cfg["max_add_s"])
    boundaries_report: list[dict] = []
    accepted: list[dict] = []
    already_ok = 0
    skipped = 0

    for cand in candidates:
        p_idx = cand["prev_last_idx"]
        n_idx = cand["next_first_idx"]
        is_sentence = bool(cand.get("is_sentence"))
        entry = {
            "prev_beat": cand["prev_beat"],
            "next_beat": cand["next_beat"],
            "tier": cand["tier"],
            "target_s": round(cand["target_s"], 3),
        }
        if p_idx >= len(match_kinds) or n_idx >= len(match_kinds):
            entry["status"] = "skipped_interpolated"
            skipped += 1
            boundaries_report.append(entry)
            continue
        p_interp = match_kinds[p_idx] == "interpolated"
        n_interp = match_kinds[n_idx] == "interpolated"
        if is_sentence:
            if p_interp or n_interp:
                entry["status"] = "skipped_interpolated"
                skipped += 1
                boundaries_report.append(entry)
                continue
            valley_cfg = eff_cfg
            anchor_side = None
        elif p_interp and n_interp:
            entry["status"] = "skipped_interpolated"
            skipped += 1
            boundaries_report.append(entry)
            continue
        elif p_interp or n_interp:
            valley_cfg = {
                **eff_cfg,
                "min_valley_ms": max(_ONE_SIDED_MIN_VALLEY_MS, int(eff_cfg["min_valley_ms"])),
                "core_db": min(_ONE_SIDED_MAX_CORE_DB, float(eff_cfg["core_db"])),
            }
            anchor_side = "next" if p_interp else "prev"
            entry["one_sided_interpolated"] = True
        else:
            valley_cfg = eff_cfg
            anchor_side = None
        valley, reason = _find_clean_valley(
            voice, sr, words[p_idx], words[n_idx], valley_cfg, anchor_side=anchor_side,
        )
        if valley is None:
            entry["status"] = reason or "skipped_no_valley"
            skipped += 1
            boundaries_report.append(entry)
            continue
        actual_gap_s = valley["actual_gap_s"]
        add_s = min(max_add_s, max(0.0, cand["target_s"] - actual_gap_s))
        entry["actual_gap_s"] = round(actual_gap_s, 3)
        entry["valley_ms"] = valley["valley_ms"]
        entry["core_db"] = valley["core_db"]
        if add_s < 0.04:
            entry["status"] = "already_ok"
            entry["added_s"] = 0.0
            already_ok += 1
            boundaries_report.append(entry)
            continue
        add_samples = int(round(add_s * sr))
        if add_samples <= 0:
            entry["status"] = "already_ok"
            entry["added_s"] = 0.0
            already_ok += 1
            boundaries_report.append(entry)
            continue
        entry["status"] = "extended"
        entry["added_s"] = round(add_samples / sr, 4)
        boundaries_report.append(entry)
        accepted.append({
            **cand,
            **valley,
            "add_samples": add_samples,
        })

    # Sort accepted cuts by cut_sample ascending and deduplicate identical positions.
    accepted.sort(key=lambda c: c["cut_sample"])
    cuts: list[dict] = []
    seen_cut: set[int] = set()
    for c in accepted:
        if c["cut_sample"] in seen_cut:
            continue
        seen_cut.add(c["cut_sample"])
        cuts.append(c)

    if not cuts:
        return PauseResult(
            voice=voice,
            spans=new_spans,
            words=new_words,
            duration=len(voice) / sr if sr > 0 else 0.0,
            report={
                "enabled": True,
                "aligner_quality": aligner_quality,
                "extended": 0,
                "already_ok": already_ok,
                "skipped": skipped,
                "added_s": 0.0,
                "boundaries": boundaries_report,
            },
            cuts=[],
        )

    # Single-pass audio rebuild with linear fade-out / silence / fade-in.
    fade_n = max(1, int(round(float(eff_cfg["fade_ms"]) / 1000.0 * sr)))
    pieces: list[np.ndarray] = []
    pos = 0
    after_cut = False
    for c in cuts:
        cut = c["cut_sample"]
        seg = voice[pos:cut].astype(np.float32, copy=True)
        if len(seg) > 0:
            f = min(fade_n, len(seg) // 2 if after_cut else len(seg))
            if after_cut and f > 0:
                seg[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)
            if f > 0:
                seg[-f:] *= np.linspace(1.0, 0.0, f, dtype=np.float32)
            pieces.append(seg)
        pieces.append(np.zeros(c["add_samples"], dtype=np.float32))
        pos = cut
        after_cut = True
    tail = voice[pos:].astype(np.float32, copy=True)
    if after_cut and len(tail) > 0:
        f = min(fade_n, len(tail))
        if f > 0:
            tail[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)
    if len(tail) > 0:
        pieces.append(tail)
    new_voice = np.concatenate(pieces) if pieces else voice.astype(np.float32, copy=True)

    # Clean swallowed silence on boundary words before shifting.
    for c in cuts:
        p_idx = c["prev_last_idx"]
        n_idx = c["next_first_idx"]
        p_orig_s = float(words[p_idx]["s"])
        p_orig_e = float(words[p_idx]["e"])
        n_orig_s = float(words[n_idx]["s"])
        n_orig_e = float(words[n_idx]["e"])
        cleaned_pe = max(p_orig_s + 0.02, min(p_orig_e, c["v_start_s"]))
        new_words[p_idx]["e"] = round(min(p_orig_e, cleaned_pe), 4)
        cleaned_ns = min(n_orig_e - 0.02, max(n_orig_s, c["v_end_s"]))
        new_words[n_idx]["s"] = round(max(n_orig_s, cleaned_ns), 4)

    # Cumulative shift on every word by exact integer samples.
    prev_s = 0.0
    for idx, w in enumerate(new_words):
        shift_samples = sum(c["add_samples"] for c in cuts if c["next_first_idx"] <= idx)
        shift_s = shift_samples / sr
        ws = round(float(w["s"]) + shift_s, 4)
        we = round(float(w["e"]) + shift_s, 4)
        if ws < prev_s:
            ws = prev_s
        if we < ws:
            we = ws
        w["s"] = ws
        w["e"] = we
        prev_s = ws

    # Cumulative shift on every chunk span by exact integer samples.
    for k, (i0, i1) in enumerate(sample_spans):
        new_i0 = i0 + sum(c["add_samples"] for c in cuts if c["cut_sample"] < i0)
        new_i1 = i1 + sum(c["add_samples"] for c in cuts if c["cut_sample"] <= i1)
        new_spans[k]["start"] = round(new_i0 / sr, 4)
        new_spans[k]["end"] = round(new_i1 / sr, 4)

    total_added_samples = sum(c["add_samples"] for c in cuts)
    new_duration = len(new_voice) / sr
    return PauseResult(
        voice=new_voice,
        spans=new_spans,
        words=new_words,
        duration=new_duration,
        report={
            "enabled": True,
            "aligner_quality": aligner_quality,
            "extended": len(cuts),
            "already_ok": already_ok,
            "skipped": skipped,
            "added_s": round(total_added_samples / sr, 4),
            "boundaries": boundaries_report,
        },
        cuts=cuts,
    )
