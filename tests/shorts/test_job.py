"""Stage 2 tests for Short longjob lifecycle, dispatcher, failure isolation, idempotency, and re-export priority."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from bti import auto as auto_mod
from bti.longjob.manager import HeavySlot, LongJobManager
from bti.output import fsutil, hooks as output_hooks, publish as output_publish
from bti.output.paths import FINAL_VIDEO, SHORT_VIDEO, STATE_FILE, folder_of
from bti.shorts import ShortError, job as short_job, publish as short_publish


class _FakeHeavy:
    def __init__(self):
        self.held = 0

    def startup(self):
        return None

    def hold(self, what, cancelled=None, on_wait=None, expected_seconds=0):
        from contextlib import contextmanager

        @contextmanager
        def _cm():
            self.held += 1
            try:
                yield
            finally:
                self.held -= 1

        return _cm()


def _make_manager(root: Path) -> LongJobManager:
    return LongJobManager(heavy=_FakeHeavy(), projects_root=root, cancel_grace=0.5)


from conftest import setup_fresh_published_export as _setup_exported_project


def _fake_pipeline_kwargs(option_a: dict, *, block_event: threading.Event | None = None, fail_render: bool = False):
    def fake_audio(pdir, plan, workdir, ctx=None, provider_name="chatterbox"):
        dry = workdir / "dry_base.wav"
        dry.write_bytes(b"RIFF")
        words = [{"w": "hello", "s": 0.1, "e": 0.4, "beat": plan["beats"][0]["id"]}]
        timings = [{"index": i, "layout": s["layout"], "beats": s["beats"], "start_frame": i * 30, "end_frame": (i + 1) * 30, "start_s": float(i), "end_s": float(i + 1), "duration_s": 1.0} for i, s in enumerate(plan["shots"])]
        return {"dry_path": dry, "words": words, "shot_timings": timings, "frames": len(plan["shots"]) * 30, "duration": float(len(plan["shots"])), "audio_duration": float(len(plan["shots"]))}

    def fake_render(plan, shot_timings, words, resources, out_mp4, ctx=None):
        if block_event is not None:
            while not block_event.wait(0.05):
                if ctx is not None and ctx.cancelled():
                    raise ShortError("short_render_failed", "cancelled", retry="later")
        if fail_render:
            raise ShortError("short_render_failed", "boom in render")
        out_mp4.write_bytes(b"FAKE_PIC")
        return {"frames": shot_timings[-1]["end_frame"]}

    def fake_mix(ffmpeg, dry_wav, out_m4a, duration, music_choice=None, workdir=None):
        out_m4a.write_bytes(b"FAKE_AUDIO")
        return {"voice_only": True}

    def fake_verify(path):
        return {"ok": True, "width": 1080, "height": 1920, "duration": 44.0, "lufs": -14.0, "true_peak": -1.5}

    def fake_mux(pic, mix, out_mp4, tools=None):
        out_mp4.write_bytes(b"FAKE_SHORT_MP4")
        return out_mp4

    return {
        "plan": option_a,
        "check_media": False,
        "audio_fn": fake_audio,
        "render_fn": fake_render,
        "mix_fn": fake_mix,
        "verify_fn": fake_verify,
        "_mux_patch": fake_mux,
    }


def test_export_returns_before_short_can_finish(short_project: Path, tmp_path: Path, option_a: dict, monkeypatch):
    """Critical regression: export job finishes and final.mp4 is readable even while Short is blocked indefinitely."""
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    short_release = threading.Event()
    kw = _fake_pipeline_kwargs(option_a, block_event=short_release)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    # Simulate export.finish -> output hook waking dispatcher while Short stays blocked
    woken = threading.Event()
    output_hooks.register_short_wake(woken.set)
    try:
        started = short_job.start_short(short_project, mgr, actor="agent:auto", output_root=out_root, **kw)
        assert started["job_id"]
        # Export artifact is already published and readable while Short is blocked
        output_hooks.wake_short_dispatcher()
        assert woken.is_set()
        assert final_mp4.is_file() and final_mp4.stat().st_size > 0
        rec = mgr.get(started["job_id"])
        assert rec["state"] in ("queued", "waiting", "running")
        assert not (folder / SHORT_VIDEO).exists()
    finally:
        output_hooks.register_short_wake(None)
        short_release.set()

    done = mgr.wait(started["job_id"], timeout=10.0)
    assert done["state"] == "done", done.get("error")
    assert (folder / SHORT_VIDEO).is_file()
    assert final_mp4.is_file()


def test_short_failure_cannot_change_export_result(short_project: Path, tmp_path: Path, option_a: dict, monkeypatch):
    """Critical regression: any Short failure leaves final.mp4 and export manifest 100% untouched."""
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = _setup_exported_project(short_project, out_root)
    final_before = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
    manifest_before = (short_project / "export" / "export.json").read_text(encoding="utf-8")

    mgr = _make_manager(short_project.parent)
    kw = _fake_pipeline_kwargs(option_a, fail_render=True)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    started = short_job.start_short(short_project, mgr, actor="agent:auto", output_root=out_root, **kw)
    done = mgr.wait(started["job_id"], timeout=10.0)
    assert done["state"] == "error"

    st = short_job.read_status(short_project)
    assert st["state"] == "error"
    assert st["error"]["code"] == "short_render_failed"

    # Main export is completely untouched
    assert hashlib.sha256(final_mp4.read_bytes()).hexdigest() == final_before
    assert (short_project / "export" / "export.json").read_text(encoding="utf-8") == manifest_before
    assert not (folder / SHORT_VIDEO).exists()

    # Dispatcher does not loop infinitely on errored revision
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_attempted"


def test_reexport_supersedes_running_short(short_project: Path, tmp_path: Path, option_a: dict, monkeypatch):
    """Critical regression: a new export cancels any active stale Short immediately."""
    out_root = tmp_path / "output"
    _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    block = threading.Event()
    kw = _fake_pipeline_kwargs(option_a, block_event=block)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    started = short_job.start_short(short_project, mgr, actor="agent:auto", output_root=out_root, **kw)
    jid = started["job_id"]
    time.sleep(0.1)

    cancelled = short_job.cancel_stale_short(short_project.name, mgr)
    assert cancelled is True
    final_rec = mgr.wait(jid, timeout=5.0)
    assert final_rec["state"] == "cancelled"
    assert short_job.read_status(short_project)["state"] == "stale"
    block.set()


def test_idempotency_reuses_done_and_running_job(short_project: Path, tmp_path: Path, option_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    kw = _fake_pipeline_kwargs(option_a)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    r1 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    r2 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    assert r2["job_id"] == r1["job_id"] and r2["reused"] is True

    done = mgr.wait(r1["job_id"], timeout=10.0)
    assert done["state"] == "done"

    r3 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    assert r3["state"] == "done" and r3["reused"] is True and r3["video"] == SHORT_VIDEO


def test_dispatcher_eligibility_and_restart_recovery(short_project: Path, tmp_path: Path, option_a: dict):
    out_root = tmp_path / "output"
    folder, rev, _ = _setup_exported_project(short_project, out_root, short_requested=False)
    mgr = _make_manager(short_project.parent)

    # Legacy export without short_requested is skipped
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "not_requested"

    # Enable short_requested -> eligible
    m = json.loads((short_project / "export" / "export.json").read_text(encoding="utf-8"))
    m["short_requested"] = True
    (short_project / "export" / "export.json").write_text(json.dumps(m), encoding="utf-8")
    # Update state.json rev since export manifest unchanged (created unchanged)
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is True and why is None

    # Interrupted free Short allows one automatic recovery attempt
    short_job.write_status(short_project, {"source_rev": rev, "state": "interrupted", "paid": False, "auto_recovery_attempted": False})
    ok, why, info = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is True and info.get("is_recovery") is True

    # After one recovery attempt, do not loop
    short_job.write_status(short_project, {"source_rev": rev, "state": "interrupted", "paid": False, "auto_recovery_attempted": True})
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_attempted"

    # Paid interrupted Short never auto-retries
    short_job.write_status(short_project, {"source_rev": rev, "state": "interrupted", "paid": True, "auto_recovery_attempted": False})
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_attempted"
    assert (folder / FINAL_VIDEO).is_file()
