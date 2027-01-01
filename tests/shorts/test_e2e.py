"""Stage 2 end-to-end test: `bti.short/2` plan + classical music library -> real ffmpeg render -> QC -> atomic publish."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from conftest import make_music_library, resolve_test_tools, setup_fresh_published_export

from bti.longjob.manager import LongJobManager
from bti.output.paths import SHORT_TEXT, SHORT_VIDEO
from bti.shorts import job as short_job


class _FakeHeavy:
    def startup(self):
        return None

    def hold(self, *a, **k):
        from contextlib import nullcontext
        return nullcontext()


def test_e2e_v2_silent_story_publishes_valid_mp4(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    tools = resolve_test_tools()
    out_root = tmp_path / "output"
    music_dir = make_music_library(tmp_path / "music")
    folder, _rev, final_mp4 = setup_fresh_published_export(short_project, out_root, short_requested=True)
    final_hash_before = hashlib.sha256(final_mp4.read_bytes()).hexdigest()

    mgr = LongJobManager(heavy=_FakeHeavy(), projects_root=short_project.parent)
    started = short_job.start_short(
        short_project,
        mgr,
        actor="cli:short",
        plan=hunters_v2_a,
        output_root=out_root,
        music_dir=music_dir,
        tools=tools,
    )
    done = mgr.wait(started["job_id"], timeout=240.0)
    assert done["state"] == "done", f"Short v2 E2E failed: {done.get('error_code')} {done.get('error')}"
    assert [p["key"] for p in done["parts"]] == ["plan", "music", "render", "verify", "publish"]

    short_mp4 = folder / SHORT_VIDEO
    short_txt = folder / SHORT_TEXT
    assert short_mp4.is_file() and short_mp4.stat().st_size > 0
    assert short_txt.is_file()
    assert hashlib.sha256(final_mp4.read_bytes()).hexdigest() == final_hash_before

    txt = short_txt.read_text(encoding="utf-8")
    assert "FORMAT\nSilent Story" in txt
    assert "MUSIC\nW. A. Mozart - Swelling Adagio" in txt
    assert "RELATED VIDEO\n" in txt
    assert "COVER\n" in txt
    assert "\nCTA\n" not in txt
    assert "THE FULL STORY" not in txt

    st = short_job.read_status(short_project)
    assert st["state"] == "done"
    assert st["format"] == "silent_story"
    assert st["provider"] == "silent"
    assert st["music_id"] == "swell01"
    assert st["cards"] == 11
    assert st["lufs"] is not None and abs(st["lufs"] - (-14.0)) <= 0.5
    assert st["true_peak"] is not None and st["true_peak"] <= -1.0

    probe = subprocess.run(
        [*tools.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(short_mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(probe.stdout)
    vs = next(s for s in info["streams"] if s["codec_type"] == "video")
    aus = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert vs["width"] == 1080 and vs["height"] == 1920
    assert vs["codec_name"] == "h264" and vs["pix_fmt"] == "yuv420p"
    num, _, den = str(vs["avg_frame_rate"]).partition("/")
    assert 29.5 <= float(num) / max(float(den or 1.0), 1e-6) <= 30.5
    assert aus["codec_name"] == "aac" and int(aus["sample_rate"]) == 48000 and int(aus["channels"]) == 2
    dur = float(info["format"]["duration"])
    assert 24.0 <= dur <= 42.0
