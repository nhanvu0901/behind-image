"""Unit tests for native-language foreign-span extraction, shared lexicon, and audio splicing."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

from bti.voice import lexicon, speak, splice, splice_align_worker


def _write_pcm(path: Path, samples: np.ndarray, sr: int = 24000, nch: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.round(np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    if nch > 1:
        pcm = np.repeat(pcm[:, None], nch, axis=1).reshape(-1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(nch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _read_pcm(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0, sr


def _tone(dur_s: float, freq_hz: float, amp: float = 0.25, sr: int = 24000) -> np.ndarray:
    t = np.arange(int(round(dur_s * sr)), dtype=np.float32) / float(sr)
    return (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def _sil(dur_s: float, sr: int = 24000) -> np.ndarray:
    return np.zeros(int(round(dur_s * sr)), dtype=np.float32)


def _dominant_freq(seg: np.ndarray, sr: int = 24000) -> float:
    if len(seg) < 64:
        return 0.0
    spec = np.abs(np.fft.rfft(seg))
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / sr)
    return float(freqs[int(np.argmax(spec))])


# ---------------------------------------------------------------- extract_foreign_spans
def test_extract_foreign_spans_multiword_numbers_possessives_and_legacy():
    table = {
        "Georges de La Tour": "lang:fr",
        "Lunéville": "lang:fr-FR",
        "Bruges": "lang:fr",
        "Géricault": "lang:fr",
        "Luneuilla": "Lunevilla",
    }
    text = (
        "In 1434, Georges de La Tour painted at Luneuilla near Bruges, "
        "not Géricault’s studio in Lunéville."
    )
    spoken = speak.speak(text, table)
    words = spoken.split()
    spans = speak.extract_foreign_spans(text, table)

    # Legacy ASCII respelling applied, lang: directives kept verbatim, possessive kept verbatim without splicing.
    assert "Lunevilla" in spoken
    assert "lang:" not in spoken
    assert "Géricault's" in spoken
    assert "1434" not in spoken
    assert words[1:3] == ["fourteen", "thirty-four,"]

    assert spans == [
        {"text": "Georges de La Tour", "lang": "fr", "word_start": 3, "word_end": 7},
        {"text": "Bruges", "lang": "fr", "word_start": 11, "word_end": 12},
        {"text": "Lunéville", "lang": "fr", "word_start": 16, "word_end": 17},
    ]
    assert words[3:7] == ["Georges", "de", "La", "Tour"]
    assert words[11:12] == ["Bruges,"]
    assert words[16:17] == ["Lunéville."]


def test_parse_lang_directive():
    assert speak.parse_lang_directive("lang:fr") == "fr"
    assert speak.parse_lang_directive("lang:fr-FR") == "fr"
    assert speak.parse_lang_directive("  lang:IT-it  ") == "it"
    assert speak.parse_lang_directive("lang:nl") == "nl"
    assert speak.parse_lang_directive("lang:xx") is None
    assert speak.parse_lang_directive("Say-zahn") is None
    assert speak.parse_lang_directive("lang:fr-12345") is None


# ---------------------------------------------------------------- splice_chunk_wav
def test_splice_mid_sentence_replaces_at_energy_valley_and_matches_rms(tmp_path):
    sr = 24000
    # Synthetic EN: "In" (220Hz, 0.0-0.30), gap (0.30-0.40), "Bruges" (440Hz, 0.40-0.80),
    # gap (0.80-0.90), "today." (330Hz, 0.90-1.30)
    en = np.concatenate([_tone(0.30, 220, 0.25, sr), _sil(0.10, sr), _tone(0.40, 440, 0.25, sr),
                         _sil(0.10, sr), _tone(0.40, 330, 0.25, sr)])
    en_wav = tmp_path / "chunk.wav"
    _write_pcm(en_wav, en, sr)

    # Quiet foreign clip at 880Hz (amp 0.20 vs EN 0.25 -> should be boosted by 1.25x, within [0.65, 1.50]).
    sp = np.concatenate([_sil(0.08, sr), _tone(0.36, 880, 0.20, sr), _sil(0.08, sr)])
    sp_wav = tmp_path / "span0.wav"
    _write_pcm(sp_wav, sp, sr)

    spoken_words = ["In", "Bruges", "today."]
    heard = [
        {"w": "In", "s": 0.00, "e": 0.30},
        {"w": "Bruges", "s": 0.40, "e": 0.80},
        {"w": "today.", "s": 0.90, "e": 1.30},
    ]
    spans = [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}]
    ok, notes = splice.splice_chunk_wav(en_wav, [sp_wav], spoken_words, heard, spans, xf_ms=16.0)
    assert ok is True
    assert any("spliced [fr]" in n for n in notes)

    out, out_sr = _read_pcm(en_wav)
    assert out_sr == sr
    # Left word preserved (~220Hz), middle replaced (~880Hz), right word preserved (~330Hz).
    assert abs(_dominant_freq(out[int(0.05 * sr) : int(0.25 * sr)], sr) - 220.0) < 15.0
    mid = out[int(0.45 * sr) : int(0.70 * sr)]
    assert abs(_dominant_freq(mid, sr) - 880.0) < 15.0
    assert abs(_dominant_freq(out[-int(0.28 * sr) : -int(0.05 * sr)], sr) - 330.0) < 15.0

    # Loudness matched to EN RMS (~0.25 / sqrt(2) = 0.1768)
    mid_rms = float(np.sqrt(np.mean(mid * mid)))
    en_rms = 0.25 / np.sqrt(2.0)
    assert abs(mid_rms - en_rms) / en_rms < 0.08


def test_splice_rms_gain_is_clamped(tmp_path):
    sr = 24000
    en = np.concatenate([_tone(0.30, 220, 0.20, sr), _sil(0.10, sr), _tone(0.40, 440, 0.20, sr),
                         _sil(0.10, sr), _tone(0.30, 330, 0.20, sr)])
    en_wav = tmp_path / "chunk.wav"
    _write_pcm(en_wav, en, sr)

    # Very quiet foreign clip (amp 0.05 -> ideal gain 4.0, clamped to 1.50 => amp ~0.075).
    sp_wav = tmp_path / "quiet.wav"
    _write_pcm(sp_wav, _tone(0.40, 880, 0.05, sr), sr)

    ok, _ = splice.splice_chunk_wav(
        en_wav,
        [sp_wav],
        ["In", "Bruges", "today."],
        [
            {"w": "In", "s": 0.0, "e": 0.30},
            {"w": "Bruges", "s": 0.40, "e": 0.80},
            {"w": "today.", "s": 0.90, "e": 1.20},
        ],
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok is True
    out, _ = _read_pcm(en_wav)
    mid = out[int(0.45 * sr) : int(0.68 * sr)]
    mid_rms = float(np.sqrt(np.mean(mid * mid)))
    expected_rms = (0.05 * 1.50) / np.sqrt(2.0)
    assert abs(mid_rms - expected_rms) / expected_rms < 0.08


def test_splice_end_of_sentence_and_multi_span_right_to_left(tmp_path):
    sr = 24000
    # "Painted by Georges de La Tour in Lunéville."
    # Words: 0=Painted, 1=by, 2..5=Georges de La Tour (440Hz), 6=in, 7=Lunéville. (550Hz)
    en = np.concatenate([
        _tone(0.40, 220, 0.25, sr),   # 0.00-0.40 "Painted by"
        _sil(0.10, sr),               # 0.40-0.50 gap
        _tone(0.60, 440, 0.25, sr),   # 0.50-1.10 "Georges de La Tour"
        _sil(0.10, sr),               # 1.10-1.20 gap
        _tone(0.25, 330, 0.25, sr),   # 1.20-1.45 "in"
        _sil(0.10, sr),               # 1.45-1.55 gap
        _tone(0.45, 550, 0.25, sr),   # 1.55-2.00 "Lunéville."
    ])
    en_wav = tmp_path / "multi.wav"
    _write_pcm(en_wav, en, sr)

    sp0_wav = tmp_path / "span0.wav"
    _write_pcm(sp0_wav, np.concatenate([_sil(0.05, sr), _tone(0.50, 770, 0.25, sr), _sil(0.05, sr)]), sr)
    sp1_wav = tmp_path / "span1.wav"
    # End-of-sentence clip with long trailing silence -> keeps 160ms right pad.
    _write_pcm(sp1_wav, np.concatenate([_sil(0.05, sr), _tone(0.40, 990, 0.25, sr), _sil(0.35, sr)]), sr)

    spoken_words = ["Painted", "by", "Georges", "de", "La", "Tour", "in", "Lunéville."]
    heard = [
        {"w": "Painted", "s": 0.00, "e": 0.20},
        {"w": "by", "s": 0.20, "e": 0.40},
        {"w": "Georges", "s": 0.50, "e": 0.65},
        {"w": "de", "s": 0.65, "e": 0.75},
        {"w": "La", "s": 0.75, "e": 0.90},
        {"w": "Tour", "s": 0.90, "e": 1.10},
        {"w": "in", "s": 1.20, "e": 1.45},
        {"w": "Lunéville.", "s": 1.55, "e": 2.00},
    ]
    spans = [
        {"text": "Georges de La Tour", "lang": "fr", "word_start": 2, "word_end": 6},
        {"text": "Lunéville", "lang": "fr", "word_start": 7, "word_end": 8},
    ]
    ok, notes = splice.splice_chunk_wav(en_wav, [sp0_wav, sp1_wav], spoken_words, heard, spans, xf_ms=16.0)
    assert ok is True
    assert sum(1 for n in notes if ": spliced [fr]" in n) == 2

    out, _ = _read_pcm(en_wav)
    # Check both replaced segments carry their respective frequencies and original words survive.
    assert abs(_dominant_freq(out[int(0.05 * sr) : int(0.30 * sr)], sr) - 220.0) < 15.0
    assert abs(_dominant_freq(out[int(0.58 * sr) : int(0.88 * sr)], sr) - 770.0) < 15.0
    assert abs(_dominant_freq(out[-int(0.45 * sr) : -int(0.22 * sr)], sr) - 990.0) < 15.0
    # Trailing silence at end kept at ~160ms (not 350ms).
    tail_rms = float(np.sqrt(np.mean(out[-int(0.10 * sr) :] ** 2)))
    assert tail_rms < 0.005


def test_splice_skips_safely_when_anchors_unmatched_or_span_invalid(tmp_path):
    sr = 24000
    en = np.concatenate([_tone(0.30, 220, 0.25, sr), _sil(0.10, sr), _tone(0.40, 440, 0.25, sr),
                         _sil(0.10, sr), _tone(0.30, 330, 0.25, sr)])
    en_wav = tmp_path / "chunk.wav"
    _write_pcm(en_wav, en, sr)
    orig_bytes = en_wav.read_bytes()

    sp_wav = tmp_path / "span0.wav"
    _write_pcm(sp_wav, _tone(0.40, 880, 0.25, sr), sr)

    # No anchor words matched Whisper.
    ok, notes = splice.splice_chunk_wav(
        en_wav,
        [sp_wav],
        ["In", "Bruges", "today."],
        [{"w": "completely", "s": 0.0, "e": 0.3}, {"w": "wrong", "s": 0.4, "e": 0.8}],
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok is False
    assert any("left_anchor_unmatched" in n for n in notes)
    assert en_wav.read_bytes() == orig_bytes

    # Too-short span WAV (< 0.20s).
    short_wav = tmp_path / "short.wav"
    _write_pcm(short_wav, _tone(0.10, 880, 0.25, sr), sr)
    ok2, notes2 = splice.splice_chunk_wav(
        en_wav,
        [short_wav],
        ["In", "Bruges", "today."],
        [
            {"w": "In", "s": 0.0, "e": 0.30},
            {"w": "Bruges", "s": 0.40, "e": 0.80},
            {"w": "today.", "s": 0.90, "e": 1.20},
        ],
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok2 is False
    assert any("duration_out_of_range" in n for n in notes2)
    assert en_wav.read_bytes() == orig_bytes


def test_equal_power_concat_crossfade_length():
    sr = 24000
    xf = int(round(sr * 0.016))
    left = np.ones(1000, dtype=np.float32)
    right = np.ones(1000, dtype=np.float32)
    out = splice._equal_power_concat(left, right, xf)
    assert len(out) == len(left) + len(right) - xf


# ---------------------------------------------------------------- lexicon
def test_lexicon_load_match_and_merge(tmp_path):
    repo_lex = lexicon.load_lexicon()
    assert repo_lex["Bruges"] == "lang:fr"
    assert repo_lex["Georges de La Tour"] == "lang:fr"
    assert repo_lex["Luneuilla"] == "Lunevilla"

    assert lexicon.load_lexicon(tmp_path / "missing.json") == {}

    matched = lexicon.match_in_text(
        "Théodore Géricault’s canvas started near Bruges and Le Havre.",
        repo_lex,
    )
    assert matched == {
        "Bruges": "lang:fr",
        "Théodore Géricault": "lang:fr",
        "Géricault": "lang:fr",
        "Le Havre": "lang:fr",
    }

    lex_file = tmp_path / "lex.json"
    lex_file.write_text(json.dumps({"Bruges": "lang:fr", "Luneuilla": "Lunevilla"}), encoding="utf-8")
    added = lexicon.merge_into_lexicon(
        {
            "bruges": "lang:nl",          # must NOT overwrite existing entry
            "Versailles": "lang:fr-FR",   # normalized to lang:fr
            "Uffizi": "lang:it",          # added
            "FakeRespell": "Fayk",        # non-lang directive ignored
        },
        path=lex_file,
    )
    assert added == 2
    saved = lexicon.load_lexicon(lex_file)
    assert saved == {
        "Bruges": "lang:fr",
        "Luneuilla": "Lunevilla",
        "Versailles": "lang:fr",
        "Uffizi": "lang:it",
    }


def test_splice_align_worker_loads_wav_as_16k_float32(tmp_path):
    wav_path = tmp_path / "stereo_24k.wav"
    _write_pcm(wav_path, _tone(0.50, 440, 0.25, sr=24000), sr=24000, nch=2)
    arr = splice_align_worker._load_wav_16k(str(wav_path), np)
    assert arr.dtype == np.float32
    assert abs(len(arr) - 8000) <= 2
    assert float(np.max(np.abs(arr))) <= 1.0


def test_splice_tight_left_window_no_prefix_stub(tmp_path):
    """A short foreign word (0.45s) with an internal silence dip must NOT leave an EN prefix stub."""
    sr = 24000
    # "in" (220Hz, 0.00-0.25), tight gap (0.25-0.28),
    # "Bruges" (440Hz 0.28-0.46, internal stop-closure silence 0.46-0.52, 440Hz 0.52-0.73),
    # tight gap (0.73-0.76), "today." (330Hz, 0.76-1.16)
    en = np.concatenate([
        _tone(0.25, 220, 0.25, sr),
        _sil(0.03, sr),
        _tone(0.18, 440, 0.25, sr),
        _sil(0.06, sr),
        _tone(0.21, 440, 0.25, sr),
        _sil(0.03, sr),
        _tone(0.40, 330, 0.25, sr),
    ])
    en_wav = tmp_path / "bruges_internal_dip.wav"
    _write_pcm(en_wav, en, sr)

    sp_wav = tmp_path / "bruges_fr.wav"
    _write_pcm(sp_wav, _tone(0.45, 880, 0.25, sr), sr)

    spoken_words = ["in", "Bruges", "today."]
    heard = [
        {"w": "in", "s": 0.00, "e": 0.25},
        {"w": "Bruges", "s": 0.28, "e": 0.73},
        {"w": "today.", "s": 0.76, "e": 1.16},
    ]
    ok, _ = splice.splice_chunk_wav(
        en_wav, [sp_wav], spoken_words, heard,
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok is True
    out, _ = _read_pcm(en_wav)
    # Must NOT have any 440Hz English "Bruge-" stub remaining before the 880Hz French clip.
    assert abs(_dominant_freq(out[int(0.32 * sr) : int(0.44 * sr)], sr) - 880.0) < 20.0
    assert abs(_dominant_freq(out[int(0.05 * sr) : int(0.20 * sr)], sr) - 220.0) < 20.0
    assert abs(_dominant_freq(out[-int(0.30 * sr) : -int(0.05 * sr)], sr) - 330.0) < 20.0


def test_splice_tight_right_window_preserves_short_following_word(tmp_path):
    """A short word like 'in' (0.12s) right after the foreign span must NOT be eaten."""
    sr = 24000
    # "Bruges" (440Hz, 0.00-0.45), gap (0.45-0.48),
    # "in" (330Hz, 0.48-0.60), gap (0.60-0.68), "fourteen" (220Hz, 0.68-1.08)
    en = np.concatenate([
        _tone(0.45, 440, 0.25, sr),
        _sil(0.03, sr),
        _tone(0.12, 330, 0.25, sr),
        _sil(0.08, sr),
        _tone(0.40, 220, 0.25, sr),
    ])
    en_wav = tmp_path / "bruges_in.wav"
    _write_pcm(en_wav, en, sr)

    sp_wav = tmp_path / "bruges_fr.wav"
    _write_pcm(sp_wav, _tone(0.45, 880, 0.25, sr), sr)

    spoken_words = ["Bruges", "in", "fourteen"]
    heard = [
        {"w": "Bruges", "s": 0.00, "e": 0.45},
        {"w": "in", "s": 0.48, "e": 0.60},
        {"w": "fourteen", "s": 0.68, "e": 1.08},
    ]
    ok, _ = splice.splice_chunk_wav(
        en_wav, [sp_wav], spoken_words, heard,
        [{"text": "Bruges", "lang": "fr", "word_start": 0, "word_end": 1}],
    )
    assert ok is True
    out, _ = _read_pcm(en_wav)
    # The short word "in" (330Hz) must still be present right after the 880Hz clip!
    in_seg = out[int(0.50 * sr) : int(0.60 * sr)]
    assert abs(_dominant_freq(in_seg, sr) - 330.0) < 20.0
    assert abs(_dominant_freq(out[int(0.10 * sr) : int(0.35 * sr)], sr) - 880.0) < 20.0
    assert abs(_dominant_freq(out[-int(0.30 * sr) : -int(0.05 * sr)], sr) - 220.0) < 20.0


def test_splice_hyphenated_unmatched_prev_word_still_splices_when_span_matches(tmp_path):
    """If 'Fifteenth-century' splits into 2 Whisper words (unmatched), Bruges (w0) matching still splices."""
    sr = 24000
    en = np.concatenate([
        _tone(0.50, 220, 0.25, sr),  # 0.00-0.50 "Fifteenth-century"
        _sil(0.06, sr),              # 0.50-0.56 gap
        _tone(0.45, 440, 0.25, sr),  # 0.56-1.01 "Bruges"
        _sil(0.06, sr),              # 1.01-1.07 gap
        _tone(0.35, 330, 0.25, sr),  # 1.07-1.42 "was"
    ])
    en_wav = tmp_path / "hyphen_prev.wav"
    _write_pcm(en_wav, en, sr)

    sp_wav = tmp_path / "bruges_fr.wav"
    _write_pcm(sp_wav, _tone(0.45, 880, 0.25, sr), sr)

    spoken_words = ["Fifteenth-century", "Bruges", "was"]
    heard = [
        {"w": "Fifteenth", "s": 0.00, "e": 0.25},
        {"w": "century", "s": 0.25, "e": 0.50},
        {"w": "Bruges", "s": 0.56, "e": 1.01},
        {"w": "was", "s": 1.07, "e": 1.42},
    ]
    ok, notes = splice.splice_chunk_wav(
        en_wav, [sp_wav], spoken_words, heard,
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok is True, notes
    out, _ = _read_pcm(en_wav)
    assert abs(_dominant_freq(out[int(0.62 * sr) : int(0.92 * sr)], sr) - 880.0) < 20.0
    assert abs(_dominant_freq(out[int(0.10 * sr) : int(0.35 * sr)], sr) - 220.0) < 20.0
    assert abs(_dominant_freq(out[-int(0.25 * sr) : -int(0.05 * sr)], sr) - 330.0) < 20.0


def test_splice_tight_right_window_skips_internal_sibilant_dip(tmp_path):
    """An internal dip at span_end - 0.035 (before trailing '-z') must NOT be picked over span_end + 0.015."""
    sr = 24000
    # "in" (220Hz, 0.00-0.20), gap (0.20-0.24),
    # "Bruges": 0.24-0.63 (440Hz), internal dip 0.63-0.655 (silence, span_end-0.06..span_end-0.035),
    #           trailing "-z" 0.655-0.69 (660Hz, ends at span_end=0.69),
    # true gap 0.69-0.72 (center ~0.705 = span_end+0.015),
    # "and" (330Hz, 0.72-0.98)
    en = np.concatenate([
        _tone(0.20, 220, 0.25, sr),
        _sil(0.04, sr),
        _tone(0.39, 440, 0.25, sr),
        _sil(0.025, sr),
        _tone(0.035, 660, 0.25, sr),
        _sil(0.03, sr),
        _tone(0.26, 330, 0.25, sr),
    ])
    en_wav = tmp_path / "bruges_sibilant.wav"
    _write_pcm(en_wav, en, sr)

    sp_wav = tmp_path / "bruges_fr.wav"
    _write_pcm(sp_wav, _tone(0.45, 880, 0.25, sr), sr)

    spoken_words = ["in", "Bruges", "and"]
    heard = [
        {"w": "in", "s": 0.00, "e": 0.20},
        {"w": "Bruges", "s": 0.24, "e": 0.69},
        {"w": "and", "s": 0.72, "e": 0.98},
    ]
    ok, _ = splice.splice_chunk_wav(
        en_wav, [sp_wav], spoken_words, heard,
        [{"text": "Bruges", "lang": "fr", "word_start": 1, "word_end": 2}],
    )
    assert ok is True
    out, _ = _read_pcm(en_wav)
    # The trailing English "-z" (660Hz) must be completely removed (not stuck before "and").
    window_before_and = out[int(0.65 * sr) : int(0.80 * sr)]
    spec = np.abs(np.fft.rfft(window_before_and))
    freqs = np.fft.rfftfreq(len(window_before_and), d=1.0 / sr)
    z_band = spec[(freqs >= 620) & (freqs <= 700)].max()
    and_band = spec[(freqs >= 300) & (freqs <= 360)].max()
    assert z_band < and_band * 0.15
    assert abs(_dominant_freq(out[-int(0.20 * sr) : -int(0.04 * sr)], sr) - 330.0) < 20.0
