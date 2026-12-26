"""Tests for PA1 post-VC, pre-music-mix beat pause extension."""
from __future__ import annotations

import numpy as np
import pytest

from bti.voice import align as align_mod
from bti.voice import files, pauses
from bti.voice.config import load_voice_config, pause_settings
from bti.voice.plan import assemble_signature, make_plan, settings_signature
from conftest import make_narration, write_project

SR = 48000


def _tone(dur_s: float, freq: float = 220.0, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(round(dur_s * SR)), dtype=np.float32) / SR
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def _silence(dur_s: float, amp: float = 0.0002) -> np.ndarray:
    """Quiet valley around -74 dB (or exact silence when amp=0)."""
    n = int(round(dur_s * SR))
    if amp <= 0.0:
        return np.zeros(n, dtype=np.float32)
    rng = np.random.RandomState(42)
    return (amp * rng.normal(0.0, 1.0, n)).astype(np.float32)


def _make_multibeat_voice_and_words(
    tmp_path,
    beats_spec: list[tuple[str, str]],
    gap_s: float = 0.45,
    *,
    chapter_role: str = "chapter",
    card: bool = False,
    gap_kind_override: str | None = None,
    swallowed: bool = False,
    hf_in_gap: bool = False,
    interpolate_boundary: bool = False,
    extra_chapter: tuple[str, str, bool, list[tuple[str, str]]] | None = None,
):
    """Build a single-chunk multi-beat Azure-style plan, synthetic 48kHz audio, words, and match_kinds."""
    texts = {"c1": beats_spec}
    if extra_chapter:
        ec_id, _ec_role, _ec_card, ec_beats = extra_chapter
        texts[ec_id] = ec_beats
    pdir = write_project(tmp_path, "pause_proj", texts=texts)
    cfg = load_voice_config(override={"provider": "azure_omni_vc"})
    plan = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker={"reference": "ref.wav"})

    # Keep only the first chapter chunk for intra-chapter tests unless extra_chapter is set.
    c0 = plan.chunks[0]
    if gap_kind_override:
        c0.gap_kind = gap_kind_override

    pieces = [_silence(0.35, amp=0.0)]
    pos_s = 0.35
    words: list[dict] = []
    match_kinds: list[str] = []
    ranges: list[tuple[int, int]] = []
    spans: list[dict] = []
    sample_spans: list[tuple[int, int]] = []

    def _append_chunk(chunk, beat_texts: list[tuple[str, str]], start_gap_after_prev: bool = False):
        nonlocal pos_s
        if start_gap_after_prev:
            g = float(chunk.gap)
            pieces.append(_silence(g, amp=0.0))
            pos_s += g
        cs = pos_s
        ci0 = int(round(cs * SR))
        w0 = len(words)
        for bi, (bid, btxt) in enumerate(beat_texts):
            toks = btxt.split()
            for ti, tok in enumerate(toks):
                wd = 0.25
                pieces.append(_tone(wd, freq=220.0 + 30.0 * ti, amp=0.25))
                words.append({"w": tok, "s": round(pos_s, 4), "e": round(pos_s + wd, 4)})
                match_kinds.append("exact")
                pos_s += wd
                if ti < len(toks) - 1:
                    pieces.append(_silence(0.05, amp=0.0))
                    pos_s += 0.05
            if bi < len(beat_texts) - 1:
                if hf_in_gap:
                    gap_audio = _tone(gap_s, freq=4000.0, amp=0.02)  # ~ -37 dB HF tone
                else:
                    gap_audio = _silence(gap_s, amp=0.0002)
                gap_start = pos_s
                gap_end = pos_s + gap_s
                pieces.append(gap_audio)
                pos_s += gap_s
                if swallowed:
                    # Simulate Whisper swallowing the silence into prev_last["e"] and next_first["s"].
                    mid = round((gap_start + gap_end) / 2.0, 4)
                    words[-1]["e"] = mid
                if interpolate_boundary:
                    match_kinds[-1] = "interpolated"
        ce = pos_s
        ci1 = int(round(ce * SR))
        w1 = len(words)
        ranges.append((w0, w1))
        spans.append({"index": chunk.index, "id": chunk.id, "start": round(cs, 4), "end": round(ce, 4)})
        sample_spans.append((ci0, ci1))

    _append_chunk(c0, beats_spec, start_gap_after_prev=False)
    if swallowed:
        # Also pull next beat's first word start back to the midpoint.
        # Compute boundary word indices from beat word counts.
        idx = 0
        for bi, (_bid, btxt) in enumerate(beats_spec):
            n = len(btxt.split())
            if bi > 0:
                prev_e = words[idx - 1]["e"]
                words[idx]["s"] = prev_e
            idx += n
    if extra_chapter and len(plan.chunks) > 1:
        _append_chunk(plan.chunks[1], extra_chapter[3], start_gap_after_prev=True)

    pieces.append(_silence(0.5, amp=0.0))
    voice = np.concatenate(pieces).astype(np.float32)
    return pdir, cfg, plan, voice, spans, sample_spans, words, ranges, match_kinds


def test_even_aligner_skips_pause_extension(tmp_path):
    beats = [
        ("b0001", "The mirror hangs behind the couple."),
        ("b0002", "Its glass reflects two tiny figures."),
    ]
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(tmp_path, beats, gap_s=0.45)
    pr = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="even", cfg=cfg["pause_extension"],
    )
    assert pr.report["skipped_reason"] == "aligner_not_aligned"
    assert pr.report["extended"] == 0
    assert len(pr.voice) == len(voice)
    assert pr.words == words
    assert pr.spans == spans
    assert pr.duration == pytest.approx(len(voice) / SR)


def test_multibeat_tiers_and_overrides_extend_accurately(tmp_path):
    beats = [
        ("b0001", "The painter set the portrait on a wooden panel."),          # -> beat (0.85s)
        ("b0002", "A single candle burns above them. Why is it lit?"),        # -> question (1.00s)
        ("b0003", "Nobody wrote the answer down in the ledger."),             # -> strong (next starts "Without ") (1.10s)
        ("b0004", "Without a second witness, the clue fades away."),          # -> override (1.40s)
        ("b0005", "Still, the mirror keeps its quiet secret."),
    ]
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(tmp_path, beats, gap_s=0.45)
    overrides = {"b0004": 1.40}
    pr = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"], overrides=overrides,
    )
    assert pr.report["extended"] == 4
    beat_rep = [b for b in pr.report["boundaries"] if b["tier"] != "sentence"]
    sent_rep = [b for b in pr.report["boundaries"] if b["tier"] == "sentence"]
    # "them. -> Why" inside b0002 has only a 50 ms synthetic gap, so it is safely skipped.
    assert len(sent_rep) == 1 and sent_rep[0]["status"] == "skipped_no_valley"
    assert pr.report["skipped"] == 1
    assert [b["tier"] for b in beat_rep] == ["beat", "question", "strong", "override"]
    assert [b["target_s"] for b in beat_rep] == [0.85, 1.0, 1.1, 1.4]
    assert all(b["status"] == "extended" for b in beat_rep)

    # Total audio length increased by exact sum of added samples.
    total_added = sum(c["add_samples"] for c in pr.cuts)
    assert len(pr.voice) == len(voice) + total_added
    assert pr.duration == pytest.approx(len(pr.voice) / SR)

    # Word timestamps are strictly monotonic and inter-beat gaps hit their targets.
    assert all(a["s"] <= b["s"] and a["s"] <= a["e"] for a, b in zip(pr.words, pr.words[1:]))
    beat_ranges = []
    pos = 0
    for _bid, btxt in beats:
        n = len(btxt.split())
        beat_ranges.append((pos, pos + n))
        pos += n
    for (p0, p1), (n0, _n1), target in zip(beat_ranges, beat_ranges[1:], [0.85, 1.0, 1.1, 1.4]):
        gap = pr.words[n0]["s"] - pr.words[p1 - 1]["e"]
        assert gap == pytest.approx(target, abs=0.025)

    # Check no hard clicks at cut boundaries (samples around inserted zero silence are near 0).
    offset = 0
    for c in pr.cuts:
        cut_pos = c["cut_sample"] + offset
        assert abs(float(pr.voice[cut_pos - 1])) < 0.01
        assert abs(float(pr.voice[cut_pos])) < 0.001
        assert abs(float(pr.voice[cut_pos + c["add_samples"] - 1])) < 0.001
        offset += c["add_samples"]

    # Chunk span end shifted by exact total_added samples.
    assert pr.spans[0]["start"] == spans[0]["start"]
    assert pr.spans[0]["end"] == pytest.approx(spans[0]["end"] + total_added / SR, abs=1e-3)


def test_swallowed_whisper_silence_still_finds_valley_and_cleans_words(tmp_path):
    beats = [
        ("b0001", "The window opens toward the garden."),
        ("b0002", "A narrow street runs past the wall."),
    ]
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path, beats, gap_s=0.45, swallowed=True,
    )
    w0_len = len(beats[0][1].split())
    # Confirm input truly has w_next["s"] == w_prev["e"].
    assert words[w0_len]["s"] == words[w0_len - 1]["e"]

    pr = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr.report["extended"] == 1
    assert pr.report["boundaries"][0]["status"] == "extended"
    # Boundary words were cleaned and separated to ~0.85s.
    new_gap = pr.words[w0_len]["s"] - pr.words[w0_len - 1]["e"]
    assert new_gap == pytest.approx(0.85, abs=0.025)
    assert pr.words[w0_len - 1]["e"] < words[w0_len - 1]["e"]
    assert pr.words[w0_len]["s"] > words[w0_len]["s"] + 0.3


def test_noisy_hf_or_interpolated_boundary_is_safely_skipped(tmp_path):
    beats = [
        ("b0001", "The cloak hangs heavily from his shoulders."),
        ("b0002", "Gold trim catches the pale light."),
    ]
    # 1. High-frequency energy (> 2500 Hz, > -45 dB) in the gap -> skipped!
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path / "hf", beats, gap_s=0.45, hf_in_gap=True,
    )
    pr_hf = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_hf.report["extended"] == 0
    assert pr_hf.report["skipped"] == 1
    assert pr_hf.report["boundaries"][0]["status"] == "skipped_no_valley"
    assert len(pr_hf.voice) == len(voice)

    # 2. BOTH boundary words interpolated -> skipped!
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path / "interp_both", beats, gap_s=0.45, interpolate_boundary=True,
    )
    w0_len = len(beats[0][1].split())
    kinds[w0_len] = "interpolated"
    pr_both = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_both.report["extended"] == 0
    assert pr_both.report["skipped"] == 1
    assert pr_both.report["boundaries"][0]["status"] == "skipped_interpolated"
    assert len(pr_both.voice) == len(voice)

    # 3. ONE side interpolated with very clean valley (-74 dB, 450 ms >= 150 ms) -> extended safely!
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path / "interp_one_clean", beats, gap_s=0.45, interpolate_boundary=True,
    )
    pr_one_clean = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_one_clean.report["extended"] == 1
    assert pr_one_clean.report["boundaries"][0]["status"] == "extended"
    assert pr_one_clean.report["boundaries"][0]["one_sided_interpolated"] is True
    gap_after = pr_one_clean.words[w0_len]["s"] - pr_one_clean.words[w0_len - 1]["e"]
    assert gap_after == pytest.approx(0.85, abs=0.025)

    # 4. ONE side interpolated with narrow valley (135 ms: passes normal 120 ms, fails strict 150 ms) -> skipped!
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path / "interp_one_narrow", beats, gap_s=0.135, interpolate_boundary=True,
    )
    pr_one_narrow = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_one_narrow.report["extended"] == 0
    assert pr_one_narrow.report["skipped"] == 1
    assert pr_one_narrow.report["boundaries"][0]["status"] == "skipped_no_valley"
    assert len(pr_one_narrow.voice) == len(voice)

    # 5. ONE side interpolated with loud core (-53 dB: passes normal -52 dB, fails strict -55 dB) -> skipped!
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path / "interp_one_loud", beats, gap_s=0.45, interpolate_boundary=True,
    )
    # Inject low-level ~ -53 dB hum into the gap.
    g_start = int(round(words[w0_len - 1]["e"] * SR))
    g_end = int(round(words[w0_len]["s"] * SR))
    t_g = np.arange(g_end - g_start, dtype=np.float32) / SR
    voice[g_start:g_end] = (0.00316 * np.sin(2.0 * np.pi * 220.0 * t_g)).astype(np.float32)  # RMS ~ -53 dB
    pr_one_loud = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_one_loud.report["extended"] == 0
    assert pr_one_loud.report["skipped"] == 1
    assert pr_one_loud.report["boundaries"][0]["status"] == "skipped_core_loud"
    assert len(pr_one_loud.voice) == len(voice)


def test_sentence_min_s_extends_clean_sentence_and_skips_abbreviations(tmp_path):
    pdir = write_project(
        tmp_path,
        "sent_proj",
        texts={"c1": [("b0001", "Dr. Smith visited St. Paul. Nobody noticed the seal.")]},
    )
    cfg = load_voice_config(override={"provider": "azure_omni_vc"})
    assert cfg["pause_extension"]["sentence_min_s"] == 0.55
    plan = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker={"reference": "ref.wav"})
    c0 = plan.chunks[0]
    toks = c0.spoken.split()

    pieces = [_silence(0.35, amp=0.0)]
    pos_s = 0.35
    words: list[dict] = []
    kinds: list[str] = []
    # Put 0.30s quiet valley after "Dr.", "St.", and "Paul." so only "Paul. -> Nobody" should extend.
    for ti, tok in enumerate(toks):
        wd = 0.22
        pieces.append(_tone(wd, freq=220.0 + 20.0 * ti, amp=0.25))
        words.append({"w": tok, "s": round(pos_s, 4), "e": round(pos_s + wd, 4)})
        kinds.append("exact")
        pos_s += wd
        if ti < len(toks) - 1:
            g = 0.30 if tok in ("Dr.", "St.", "Paul.") else 0.05
            pieces.append(_silence(g, amp=0.0002))
            pos_s += g
    pieces.append(_silence(0.5, amp=0.0))
    voice = np.concatenate(pieces).astype(np.float32)
    spans = [{"index": 0, "id": c0.id, "start": 0.35, "end": round(words[-1]["e"], 4)}]
    sample_spans = [(int(round(0.35 * SR)), int(round(words[-1]["e"] * SR)))]
    ranges = [(0, len(words))]

    pr = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert len(pr.report["boundaries"]) == 1
    b = pr.report["boundaries"][0]
    assert b["tier"] == "sentence"
    assert b["target_s"] == 0.55
    assert b["status"] == "extended"
    assert pr.report["extended"] == 1
    paul_idx = toks.index("Paul.")
    assert (pr.words[paul_idx + 1]["s"] - pr.words[paul_idx]["e"]) == pytest.approx(0.55, abs=0.025)

    # If one side of a sentence boundary is interpolated, it must still be skipped.
    kinds_interp = list(kinds)
    kinds_interp[paul_idx] = "interpolated"
    pr_skip = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds_interp,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr_skip.report["extended"] == 0
    assert pr_skip.report["boundaries"][0]["status"] == "skipped_interpolated"


def test_chapter_card_and_title_gaps_are_never_touched(tmp_path):
    beats = [("b0001", "Look closely at the mirror on the wall.")]
    extra = ("c2", "chapter", True, [("b0002", "Two strangers stand inside the doorway.")])
    _pdir, cfg, plan, voice, spans, sample_spans, words, ranges, kinds = _make_multibeat_voice_and_words(
        tmp_path, beats, gap_s=0.45, extra_chapter=extra,
    )
    # Chapter c2 has card=True and gap_kind="title" (because c1 is cold_open).
    assert plan.chunks[1].gap_kind == "title"
    pr = pauses.extend_pauses(
        voice, SR, plan, spans, sample_spans, words, ranges, kinds,
        aligner_quality="aligned", cfg=cfg["pause_extension"],
    )
    assert pr.report["boundaries"] == []
    assert pr.report["extended"] == 0
    assert len(pr.voice) == len(voice)


def test_pause_settings_change_assemble_sig_but_never_chunk_id_or_settings_sig(tmp_path):
    pdir = write_project(tmp_path, "cache_guard")
    cfg = load_voice_config()
    worker = {"reference": "voice_ref.wav", "exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7}
    p1 = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker=worker)

    files.write_settings(pdir, {
        "pause_extension": {"beat_min_s": 0.95, "enabled": True},
        "pause_overrides": {"b0001": "strong"},
    })
    p2 = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker=worker)

    # Cache protection: settings_sig and chunk IDs are IDENTICAL.
    assert p1.settings_sig == p2.settings_sig
    assert settings_signature("azure_omni_vc", worker, cfg=cfg) == p2.settings_sig
    assert [c.id for c in p1.chunks] == [c.id for c in p2.chunks]

    # Assembly signature DOES change when pause_extension or pause_overrides change.
    assert p1.assemble_sig != p2.assemble_sig
    assert assemble_signature(p1.chunks, p1.narration, p1.settings, p1.cfg, pause_cfg=p1.pause_cfg) == p1.assemble_sig

    # Clamping helper checks.
    pe, po = pause_settings(cfg, {
        "pause_extension": {"beat_min_s": 9.9, "fade_ms": 1, "hf_guard_hz": 50000, "unknown_key": 123},
        "pause_overrides": {"b0001": "question", "b0002": 1.25, "b0003": "bogus", "b0004": 9.0},
    })
    assert pe["beat_min_s"] == 3.0
    assert pe["fade_ms"] == 2
    assert pe["hf_guard_hz"] == 12000
    assert "unknown_key" not in pe
    assert po == {"b0001": "question", "b0002": 1.25}


def test_build_words_reports_match_kinds_preserving_schema():
    cfg = load_voice_config()
    n = make_narration({"c1": [("b0001", "The mirror really hangs there.")]})
    from bti.voice.chunks import build_chunks
    cs = build_chunks(n, {}, cfg, "sig")
    spans = [{"index": 0, "start": 0.0, "end": 4.0}]
    heard = {
        0: [
            {"w": "the", "s": 0.1, "e": 0.4},
            {"w": "miror", "s": 0.5, "e": 1.0},   # 1:1 replace flanked by exact matches
            {"w": "really", "s": 1.1, "e": 1.5},  # exact
            # "hangs" missing -> interpolated
            {"w": "there", "s": 2.0, "e": 2.5},   # exact
        ],
    }
    words, st = align_mod.build_words(cs, spans, heard)
    assert len(st["match_kinds"]) == len(words)
    assert st["match_kinds"] == ["exact", "replace", "exact", "interpolated", "exact"]
    assert all(set(w.keys()) == {"w", "s", "e"} for w in words)


def test_shift_heard_keeps_original_coordinates_across_multiple_cuts():
    sr = 48000
    cuts = [
        {"cut_sample": int(1.0 * sr), "v_start_s": 0.9, "v_end_s": 1.1, "add_samples": int(0.5 * sr)},
        {"cut_sample": int(5.0 * sr), "v_start_s": 4.8, "v_end_s": 5.2, "add_samples": int(0.4 * sr)},
    ]
    heard = {0: [{"w": "word", "s": 4.5, "e": 5.4}]}
    shifted = pauses.shift_heard(heard, cuts, sr)
    # Earlier cut (+0.5s) shifts both s and clamped e (4.8); second cut clamps e to 4.8 before adding earlier shift.
    assert shifted[0][0] == {"w": "word", "s": 5.0, "e": 5.3}
