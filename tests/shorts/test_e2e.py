"""Stage 2 end-to-end test: fake voice + alignment -> real ffmpeg render -> mix -> QC -> atomic publish."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from bti.export.render import Tools
from bti.export.settings import load_settings
from bti.longjob.manager import LongJobManager
from bti.output import fsutil
from bti.output.paths import FINAL_VIDEO, SHORT_TEXT, SHORT_VIDEO, STATE_FILE, folder_of
from bti.shorts import job as short_job, publish as short_publish


class _FakeHeavy:
    def startup(self):
        return None

    def hold(self, *a, **k):
        from contextlib import nullcontext
        return nullcontext()


def _write_tone_wav(path: Path, duration_s: float = 36.0, sr: int = 48000) -> None:
    n = int(round(duration_s * sr))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        # Audible modulated speech-like signal so ebur128 mastering cleanly hits -14 LUFS
        amp = 10000.0
        for i in range(n):
            t = i / sr
            env = 0.55 + 0.45 * math.sin(2.0 * math.pi * 2.5 * t)
            val = int(max(-32767, min(32767, amp * env * math.sin(2.0 * math.pi * 220.0 * t))))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


def _make_e2e_plan(option_a: dict) -> dict:
    # Keep total shots small for fast E2E while exercising hook + full_bleed + cta_handoff at real 1080x1920 30fps
    plan = json.loads(json.dumps(option_a))
    return plan


from conftest import setup_fresh_published_export


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg/ffprobe required")
def test_e2e_short_pipeline_publishes_valid_mp4(short_project: Path, tmp_path: Path, option_a: dict):
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = setup_fresh_published_export(short_project, out_root, short_requested=True)
    final_hash_before = hashlib.sha256(final_mp4.read_bytes()).hexdigest()

    # Fast synthetic 36s voice + Whisper-like monotonic word alignment matching Option A beats
    duration_s = 36.0
    plan = _make_e2e_plan(option_a)

    def fake_audio(pdir, pl, workdir, ctx=None, provider_name="chatterbox"):
        dry = workdir / "dry_base.wav"
        _write_tone_wav(dry, duration_s=duration_s)
        total_words = sum(len(b["text"].split()) for b in pl["beats"])
        dt = (duration_s - 0.5) / max(1, total_words)
        t = 0.05
        words = []
        for b in pl["beats"]:
            for tok in b["text"].split():
                words.append({"w": tok, "s": round(t, 4), "e": round(t + dt * 0.85, 4), "beat": b["id"]})
                t += dt
        from bti.shorts.audio import compute_shot_timings
        frames, dur, timings = compute_shot_timings(pl, words, duration_s, fps=30)
        return {
            "dry_path": dry,
            "words": words,
            "shot_timings": timings,
            "frames": frames,
            "duration": dur,
            "audio_duration": duration_s,
        }

    mgr = LongJobManager(heavy=_FakeHeavy(), projects_root=short_project.parent)
    tools = Tools.from_settings(load_settings())
    started = short_job.start_short(
        short_project,
        mgr,
        actor="cli:short",
        plan=plan,
        output_root=out_root,
        audio_fn=fake_audio,
        tools=tools,
        check_media=True,
    )
    done = mgr.wait(started["job_id"], timeout=180.0)
    assert done["state"] == "done", f"Short E2E failed: {done.get('error_code')} {done.get('error')}"

    short_mp4 = folder / SHORT_VIDEO
    short_txt = folder / SHORT_TEXT
    assert short_mp4.is_file() and short_mp4.stat().st_size > 0
    assert short_txt.is_file()
    assert hashlib.sha256(final_mp4.read_bytes()).hexdigest() == final_hash_before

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
