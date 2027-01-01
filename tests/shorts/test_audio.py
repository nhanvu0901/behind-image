from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from bti.shorts.audio import (
    SHORT_SILENCE,
    build_short_narration,
    choose_voice_provider,
    compute_shot_timings,
    make_short_voice_config,
    mix_short_audio,
    select_music_cue,
    synthesize_short_audio,
)
from bti.shorts.plan import ShortError
from bti.voice.providers.fake import FakeProvider

NEED_FFMPEG = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")


class _FakeAligner:
    name = "whisper"
    quality = "aligned"

    def __init__(self, drop_ratio: float = 0.0, drop_beat: str | None = None):
        self.drop_ratio = drop_ratio
        self.drop_beat = drop_beat

    def heard(self, chunks, spans, wav, ctx, workdir):
        out = {}
        for c, sp in zip(chunks, spans):
            if self.drop_beat and c.beat == self.drop_beat:
                out[c.index] = []
                continue
            words = c.spoken.split()
            keep = max(0, int(round(len(words) * (1.0 - self.drop_ratio))))
            s0, s1 = sp["start"], sp["end"]
            step = (s1 - s0) / max(1, len(words))
            out[c.index] = [
                {"w": w, "s": s0 + i * step, "e": s0 + (i + 1) * step}
                for i, w in enumerate(words[:keep])
            ]
        return out


class _EvenFakeAligner:
    name = "even"
    quality = "even"

    def heard(self, *a, **kw):
        return {}


def _write_tone_wav(path: Path, dur_s: float = 60.0, freq: float = 220.0, sr: int = 48000) -> None:
    n = int(round(dur_s * sr))
    t = np.arange(n, dtype=np.float32) / sr
    samples = (0.3 * np.sin(2 * math.pi * freq * t) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


def test_voice_provider_policy_and_fallback(short_project):
    voice_dir = short_project / "voice"
    voice_dir.mkdir(exist_ok=True)
    (voice_dir / "voice.json").write_text(json.dumps({"provider": "azure_omni_vc"}), encoding="utf-8")

    prov, src, warns = choose_voice_provider(short_project)
    assert prov == "chatterbox"
    assert src == "azure_omni_vc"
    assert warns == ["voice_provider_fallback"]

    with pytest.raises(ShortError) as ei:
        choose_voice_provider(short_project, requested_provider="azure_omni_vc", allow_paid=False)
    assert ei.value.code == "spend_needs_human"

    prov2, src2, warns2 = choose_voice_provider(short_project, requested_provider="azure_omni_vc", allow_paid=True)
    assert prov2 == "azure_omni_vc"
    assert src2 == "azure_omni_vc"
    assert warns2 == []


def test_short_voice_config_sets_silence_and_pad_off(short_project):
    cfg = make_short_voice_config(short_project)
    for k, v in SHORT_SILENCE.items():
        assert cfg["silence"][k] == v
    assert cfg["pad"]["enabled"] is False


def test_narration_builder_single_cold_open_chapter(option_a):
    narr = build_short_narration(option_a, project="hunters-v5")
    assert len(narr.chapters) == 1
    assert narr.chapters[0].role == "cold_open"
    assert narr.chapters[0].card is False
    assert len(narr.chapters[0].beats) == len(option_a["beats"])


def test_synthesize_isolated_and_alignment_rules(short_project, option_a, tmp_path):
    workdir = tmp_path / "cache" / "short" / "job1"

    def fixed_decode(path, tempo):
        # Return ~3.7s per chunk scaled inversely by tempo so total lands near 44s
        n = int(round(48000 * 3.7 / max(0.5, tempo)))
        return np.zeros(n, dtype=np.float32)

    res = synthesize_short_audio(
        short_project,
        option_a,
        workdir,
        provider_name="chatterbox",
        provider_obj=FakeProvider(),
        server={},
        aligner_obj=_FakeAligner(drop_ratio=0.0),
        decode=fixed_decode,
    )
    assert 40.0 <= res["audio_duration"] <= 48.0
    assert res["frames"] == math.ceil(res["audio_duration"] * 30)
    assert res["words_path"].is_file()
    assert res["shot_timings"][0]["start_frame"] == 0
    assert res["shot_timings"][-1]["end_frame"] == res["frames"]
    # Main project files untouched
    assert not (short_project / "voice").exists()
    assert not (short_project / "audio").exists()
    assert not (short_project / "timing.json").exists()
    assert not (short_project / "music.json").exists()

    # EvenAligner disallowed
    with pytest.raises(ShortError) as ei:
        synthesize_short_audio(
            short_project, option_a, workdir,
            provider_name="chatterbox", provider_obj=FakeProvider(), server={},
            aligner_obj=_EvenFakeAligner(), decode=fixed_decode,
        )
    assert ei.value.code == "short_alignment_failed"

    # Match ratio < 90% rejected
    with pytest.raises(ShortError) as ei:
        synthesize_short_audio(
            short_project, option_a, workdir,
            provider_name="chatterbox", provider_obj=FakeProvider(), server={},
            aligner_obj=_FakeAligner(drop_ratio=0.35), decode=fixed_decode,
        )
    assert ei.value.code == "short_alignment_failed"


def test_duration_policy_invalid_outside_35_55(short_project, option_a, tmp_path):
    workdir = tmp_path / "cache" / "short" / "job_dur"

    def too_short(path, tempo):
        return np.zeros(int(round(48000 * 1.0 / max(0.5, tempo))), dtype=np.float32)

    with pytest.raises(ShortError) as ei:
        synthesize_short_audio(
            short_project, option_a, workdir,
            provider_name="chatterbox", provider_obj=FakeProvider(), server={},
            aligner_obj=_FakeAligner(), decode=too_short,
        )
    assert ei.value.code == "short_duration_invalid"

    # Gently nudges tempo when slightly over 48s (e.g. ~51s -> nudged within ±5%)
    def slightly_long(path, tempo):
        # At base tempo 0.95, ~4.25s per chunk -> ~51s total
        return np.zeros(int(round(48000 * 4.25 * (0.95 / max(0.5, tempo)))), dtype=np.float32)

    res = synthesize_short_audio(
        short_project, option_a, workdir,
        provider_name="chatterbox", provider_obj=FakeProvider(), server={},
        aligner_obj=_FakeAligner(), decode=slightly_long,
    )
    assert res["tempo"] > 0.95
    assert res["tempo"] <= round(0.95 * 1.05, 3) + 1e-6


def test_cross_beat_word_mapping():
    from bti.shorts.audio import _word_beat_ids
    from bti.voice.chunks import Chunk
    from bti.voice.speak import Unit

    c = Chunk(
        index=0, id="c0", th="t", seed=1, spoken="hello world again",
        units=[
            Unit(written=["hello"], spoken="hello", beat="s01"),
            Unit(written=["world", "again"], spoken="world again", beat="s02"),
        ],
        beat="s01", chapter="c01", beats=["s01", "s02"],
    )
    assert _word_beat_ids([c]) == ["s01", "s02", "s02"]


def test_music_selection_priority_safe_offset_and_voice_only(short_project, tmp_path):
    lib_dir = tmp_path / "music_lib"
    _write_tone_wav(lib_dir / "short.wav", dur_s=10.0)
    _write_tone_wav(lib_dir / "ending.wav", dur_s=55.0)
    _write_tone_wav(lib_dir / "bed.wav", dur_s=80.0)
    rows = {
        "short_rec": {"id": "short_rec", "file": "short.wav", "duration": 10.0, "license": "CC0"},
        "unlicensed": {"id": "unlicensed", "file": "bed.wav", "duration": 80.0, "license": "ARR"},
        "ending_rec": {"id": "ending_rec", "file": "ending.wav", "duration": 55.0, "license": "Public domain"},
        "bed_rec": {"id": "bed_rec", "file": "bed.wav", "duration": 80.0, "license": "CC0"},
    }
    (short_project / "music.json").write_text(json.dumps({
        "schema": "bti.music/1",
        "cues": [
            {"recording": "short_rec", "role": "bed", "offset": 0},
            {"recording": "unlicensed", "role": "bed", "offset": 0},
            {"recording": "ending_rec", "role": "ending", "offset": 40.0},
            {"recording": "bed_rec", "role": "bed", "offset": 5.0},
        ],
    }), encoding="utf-8")
    words = [{"w": "hello", "s": 0.1, "e": 0.6}, {"w": "world", "s": 2.0, "e": 2.5}]
    choice = select_music_cue(short_project, 44.0, words, library_rows=rows, music_root=lib_dir)
    assert choice is not None
    path, cue, row = choice
    assert row["id"] == "ending_rec"
    assert path == (lib_dir / "ending.wav").resolve()
    assert cue["offset"] == pytest.approx(11.0)  # clamped to 55 - 44
    assert cue["role"] == "bed"
    assert cue["level"] == "soft"

    # Voice-only when no music.json exists
    (short_project / "music.json").unlink()
    assert select_music_cue(short_project, 44.0, words, library_rows=rows, music_root=lib_dir) is None


@NEED_FFMPEG
def test_mix_voice_only_and_with_music_reach_target_loudness(tmp_path):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_tone_wav(voice, dur_s=6.0, freq=600.0)
    _write_tone_wav(music, dur_s=8.0, freq=220.0)

    out_vo = tmp_path / "vo.m4a"
    res_vo = mix_short_audio(["ffmpeg"], voice, out_vo, 6.0, music_choice=None, workdir=tmp_path)
    assert res_vo["voice_only"] is True
    assert abs(res_vo["output"] + 14.0) <= 0.5
    assert res_vo["output_peak"] <= -1.0

    cue = {
        "recording": "m1", "start": 0.0, "end": 6.0, "offset": 0.0,
        "role": "bed", "level": "soft", "fade_in": 0.2, "fade_out": 0.5,
        "speech": [[0.0, 5.5]], "pauses": [], "voice_end": 5.5,
    }
    out_mix = tmp_path / "mix.m4a"
    res_mix = mix_short_audio(["ffmpeg"], voice, out_mix, 6.0, music_choice=(music, cue, {"id": "m1"}), workdir=tmp_path)
    assert res_mix["voice_only"] is False
    assert abs(res_mix["output"] + 14.0) <= 0.5
    assert res_mix["output_peak"] <= -1.0
