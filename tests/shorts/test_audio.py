from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from bti.shorts import audio, plan as sp
from tests.shorts.conftest import make_music_library, resolve_test_tools


def test_zero_voice_imports():
    src = Path(audio.__file__).read_text(encoding="utf-8")
    assert "bti.voice" not in src


def test_score_music_window_prefers_swelling_aligned_peak():
    # 120 bins = 60.0s @ 0.5s bins; flat baseline -24 dB, clear swell peaking at t=36s (+9 dB)
    flat = [-20.0] * 120
    swelling = [-26.0] * 120
    for i in range(120):
        t = (i + 0.5) * 0.5
        if 20.0 <= t <= 42.0:
            dist = abs(t - 36.0)
            swelling[i] = -26.0 + max(0.0, 9.0 - dist * 0.6)

    flat_best = audio.score_music_window(flat, duration_s=32.0, climax_t=25.0)
    swell_best = audio.score_music_window(swelling, duration_s=32.0, climax_t=25.0)
    assert flat_best is not None and swell_best is not None
    assert swell_best["score"] > flat_best["score"]
    assert swell_best["lift_db"] > 1.5
    assert abs(swell_best["peak_s"] - 25.0) <= 2.0


def test_select_short_music_filters_caches_and_respects_policy(short_project: Path, tmp_path: Path):
    tools = resolve_test_tools()
    mdir = make_music_library(tmp_path / "music")

    sel = audio.select_short_music(
        short_project,
        duration_s=32.0,
        climax_t=24.5,
        ffmpeg=tools.ffmpeg,
        music_dir=mdir,
    )
    assert sel["row"]["id"] == "swell01"
    assert sel["lift_db"] > 1.5
    cache_path = mdir / "shorts_rms_cache.json"
    assert cache_path.is_file()
    cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
    assert "swell01" in cache_data and "flat01" in cache_data
    assert "ccby01" not in cache_data

    # Policy deny skips swell01 and picks flat01 (never ccby01!)
    (mdir / "shorts_music.json").write_text(json.dumps({"deny": ["swell01"]}), encoding="utf-8")
    sel2 = audio.select_short_music(
        short_project,
        duration_s=32.0,
        climax_t=24.5,
        ffmpeg=tools.ffmpeg,
        music_dir=mdir,
    )
    assert sel2["row"]["id"] == "flat01"

    # Corrupt cache is tolerated cleanly
    cache_path.write_text("{bad json", encoding="utf-8")
    sel3 = audio.select_short_music(
        short_project,
        duration_s=32.0,
        climax_t=24.5,
        ffmpeg=tools.ffmpeg,
        music_dir=mdir,
        exclude_ids={"swell01"},
    )
    assert sel3["row"]["id"] == "flat01"

    # Excluding all eligible licensed tracks raises ShortError
    with pytest.raises(sp.ShortError) as exc_info:
        audio.select_short_music(
            short_project,
            duration_s=32.0,
            climax_t=24.5,
            ffmpeg=tools.ffmpeg,
            music_dir=mdir,
            exclude_ids={"swell01", "flat01"},
        )
    assert exc_info.value.code == "short_audio_failed"


def test_master_short_music_hits_loudness_and_peak_targets(short_project: Path, tmp_path: Path):
    tools = resolve_test_tools()
    mdir = make_music_library(tmp_path / "music")
    sel = audio.select_short_music(
        short_project,
        duration_s=32.0,
        climax_t=24.5,
        ffmpeg=tools.ffmpeg,
        music_dir=mdir,
    )
    out_m4a = tmp_path / "short_mix.m4a"
    info = audio.master_short_music(sel, out_m4a, 32.0, tools=tools, scratch_dir=tmp_path)
    assert out_m4a.is_file()
    assert info["recording_id"] == "swell01"

    ebur = subprocess.run(
        [*tools.ffmpeg, "-hide_banner", "-nostdin", "-i", str(out_m4a), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    lufs = float(re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", ebur.stderr)[-1])
    tp = float(re.findall(r"\bPeak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", ebur.stderr)[-1])
    assert abs(lufs - (-14.0)) <= 0.5
    assert tp <= -1.0
