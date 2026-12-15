import json
import subprocess

import pytest

from bti.export import settings
from bti.export.settings import load_settings


def test_defaults_without_a_file(tmp_path):
    s = load_settings(tmp_path / "none.json")
    assert (s.render_threads, s.part_seconds, s.render_speed) == (4, 60.0, 2.0)


def test_platform_block_and_fallback(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"windows": {"render_threads": 8, "part_seconds": 300}, "default": {"render_threads": 2}}))
    assert load_settings(p, "windows").render_threads == 8 and load_settings(p, "windows").part_seconds == 300.0
    assert load_settings(p, "default").render_threads == 2
    assert load_settings(p, "linux").render_threads == 2


def test_bad_values_are_ignored(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"default": {"render_threads": "many", "part_seconds": -5, "ffmpeg": ""}}))
    s = load_settings(p, "default")
    assert (s.render_threads, s.part_seconds, s.ffmpeg) == (4, 60.0, "ffmpeg")
    p.write_text("not json")
    assert load_settings(p, "default").render_threads == 4


def test_the_real_server_file_is_readable():
    s = load_settings(platform="windows")
    assert s.render_threads >= 1 and s.part_seconds >= 30 and s.part_seconds == 60.0


def test_encoder_setting_is_per_platform(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"windows": {"encoder": "amf"}, "default": {"encoder": "x264"}}))
    assert load_settings(p, "windows").encoder == "amf"
    assert load_settings(p, "default").encoder == "x264"
    p.write_text(json.dumps({"default": {"encoder": "vp9"}}))
    assert load_settings(p).encoder is None


@pytest.mark.parametrize(("listing", "test_rc", "expected", "reason"), [
    (" V..... h264_amf AMD AMF H.264 Encoder", 0, "amf", None),
    (" V..... libx264 libx264 H.264 Encoder", 0, "x264", "does not list h264_amf"),
    (" V..... h264_amf AMD AMF H.264 Encoder", 1, "x264", "device missing"),
])
def test_encoder_requires_a_successful_encode_and_caches_the_result(monkeypatch, listing, test_rc, expected, reason):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "-encoders" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=listing, stderr="")
        return subprocess.CompletedProcess(cmd, test_rc, stdout="", stderr="device missing\n")

    monkeypatch.setattr(settings.subprocess, "run", fake_run)
    config = settings.Settings(ffmpeg=f"fake-ffmpeg-{listing}-{test_rc}")
    encoder, why = settings.select_encoder(config)
    assert encoder == expected
    if reason is None:
        assert why is None
    else:
        assert why is not None and reason in why
    assert settings.select_encoder(config) == (encoder, why)
    assert len(calls) == (2 if "h264_amf" in listing else 1)
    if len(calls) == 2:
        cmd = calls[1]
        assert cmd[cmd.index("-frames:v") + 1] == "1"
        assert cmd[cmd.index("-c:v") + 1] == "h264_amf"


def test_explicit_x264_skips_probe(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("explicit x264 must not probe FFmpeg")

    monkeypatch.setattr(settings.subprocess, "run", unexpected)
    assert settings.select_encoder(settings.Settings(encoder="x264")) == ("x264", None)
