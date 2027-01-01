"""Stage 2 tests for `bti.short/2` 5-part longjob lifecycle, dispatcher, isolation, idempotency, and force regeneration."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from conftest import setup_fresh_published_export as _setup_exported_project

from bti.longjob.manager import LongJobManager
from bti.output import hooks as output_hooks
from bti.output.paths import FINAL_VIDEO, SHORT_VIDEO
from bti.shorts import ShortError, job as short_job, plan as short_plan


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


def _fake_pipeline_kwargs(
    plan_doc: dict | None,
    *,
    block_event: threading.Event | None = None,
    fail_render: bool = False,
    music_row: dict | None = None,
    plan_calls: list | None = None,
):
    mrow = music_row or {"id": "swell01", "title": "Swelling Adagio", "composer": "W. A. Mozart"}

    def fake_music(pdir, duration_s, climax_t, out_m4a, tools=None, music_dir=None, scratch_dir=None):
        out_m4a.write_bytes(b"FAKE_MUSIC_M4A")
        return {"row": mrow, "duration": duration_s}

    def fake_render(pl, timeline, resources, out_mp4, ctx=None):
        if block_event is not None:
            while not block_event.wait(0.05):
                if ctx is not None and ctx.cancelled():
                    raise ShortError("short_render_failed", "cancelled", retry="later")
        if fail_render:
            raise ShortError("short_render_failed", "boom in render")
        out_mp4.write_bytes(b"FAKE_PIC")
        return {"frames": timeline[-1]["end_frame"]}

    def fake_verify(path):
        return {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}

    def fake_mux(pic, mix, out_mp4, tools=None):
        out_mp4.write_bytes(b"FAKE_SHORT_MP4")
        return out_mp4

    kw = {
        "plan": plan_doc,
        "music_fn": fake_music,
        "render_fn": fake_render,
        "verify_fn": fake_verify,
        "_mux_patch": fake_mux,
    }
    if plan_calls is not None:
        def fake_plan(pdir, outline, narration, *, plan=None, resources=None, main_title=""):
            plan_calls.append({"plan": plan, "main_title": main_title})
            target = plan if plan is not None else plan_doc
            norm, frames = short_plan.validate_plan(target, pdir, outline, narration, resources=resources)
            compiled, timeline = short_plan.compile_timeline(norm, frames)
            return compiled, frames, {"ok": True, "timeline": timeline}

        kw["plan_fn"] = fake_plan
    return kw


def test_five_part_job_flow_and_public_status(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    kw = _fake_pipeline_kwargs(hunters_v2_a)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    started = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    done = mgr.wait(started["job_id"], timeout=10.0)
    assert done["state"] == "done", done.get("error")
    assert [p["key"] for p in done["parts"]] == ["plan", "music", "render", "verify", "publish"]

    pub_st = short_job.public_status(short_project, output_root=out_root, manager=mgr)
    assert pub_st is not None
    assert pub_st["state"] == "done"
    assert pub_st["format"] == "silent_story"
    assert pub_st["provider"] == "silent"
    assert pub_st["title"] == hunters_v2_a["title"]
    assert pub_st["cards"] == 11
    assert pub_st["music_title"] == "Swelling Adagio"
    assert pub_st["music_composer"] == "W. A. Mozart"
    assert pub_st["current"] is True
    assert pub_st["stale"] is False
    assert pub_st["can_download"] is True
    assert pub_st["published"] is True
    assert pub_st["related_title"]
    assert pub_st["video_url"] == f"/api/projects/{short_project.name}/export/short/video"
    assert pub_st["text_url"] == f"/api/projects/{short_project.name}/export/short/text"


def test_export_returns_before_short_can_finish(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    """Export finishes and final.mp4 is readable even while Short is blocked indefinitely."""
    out_root = tmp_path / "output"
    folder, _rev, final_mp4 = _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    short_release = threading.Event()
    kw = _fake_pipeline_kwargs(hunters_v2_a, block_event=short_release)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    woken = threading.Event()
    output_hooks.register_short_wake(woken.set)
    try:
        started = short_job.start_short(short_project, mgr, actor="agent:auto", output_root=out_root, **kw)
        assert started["job_id"]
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


def test_short_failure_cannot_change_export_result(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    folder, _rev, final_mp4 = _setup_exported_project(short_project, out_root)
    final_before = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
    manifest_before = (short_project / "export" / "export.json").read_text(encoding="utf-8")

    mgr = _make_manager(short_project.parent)
    kw = _fake_pipeline_kwargs(hunters_v2_a, fail_render=True)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    started = short_job.start_short(short_project, mgr, actor="agent:auto", output_root=out_root, **kw)
    done = mgr.wait(started["job_id"], timeout=10.0)
    assert done["state"] == "error"

    st = short_job.read_status(short_project)
    assert st["state"] == "error"
    assert st["error"]["code"] == "short_render_failed"

    assert hashlib.sha256(final_mp4.read_bytes()).hexdigest() == final_before
    assert (short_project / "export" / "export.json").read_text(encoding="utf-8") == manifest_before
    assert not (folder / SHORT_VIDEO).exists()

    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_attempted"


def test_reexport_supersedes_running_short(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    block = threading.Event()
    kw = _fake_pipeline_kwargs(hunters_v2_a, block_event=block)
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


def test_idempotency_and_force_regeneration(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    _setup_exported_project(short_project, out_root)
    mgr = _make_manager(short_project.parent)

    calls: list = []
    kw = _fake_pipeline_kwargs(hunters_v2_a, plan_calls=calls)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))

    r1 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    r2 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    assert r2["job_id"] == r1["job_id"] and r2["reused"] is True

    done = mgr.wait(r1["job_id"], timeout=10.0)
    assert done["state"] == "done"

    r3 = short_job.start_short(short_project, mgr, actor="cli:short", output_root=out_root, **kw)
    assert r3["state"] == "done" and r3["reused"] is True and r3["video"] == SHORT_VIDEO

    # Force=True with no supplied plan ignores cached short.json and starts a fresh job
    kw_regen = _fake_pipeline_kwargs(None, plan_calls=[])
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw_regen.pop("_mux_patch"))
    seen_input: list = []

    def regen_plan(pdir, outline, narration, *, plan=None, resources=None, main_title=""):
        seen_input.append(plan)
        norm, frames = short_plan.validate_plan(hunters_v2_a, pdir, outline, narration, resources=resources)
        compiled, timeline = short_plan.compile_timeline(norm, frames)
        return compiled, frames, {"ok": True, "timeline": timeline}

    kw_regen["plan_fn"] = regen_plan
    r4 = short_job.start_short(short_project, mgr, actor="cli:short", force=True, output_root=out_root, **kw_regen)
    assert r4.get("job_id") and not r4.get("reused")
    done4 = mgr.wait(r4["job_id"], timeout=10.0)
    assert done4["state"] == "done"
    assert seen_input == [None]


def test_old_v1_plan_ignored_and_v1_done_skipped_by_dispatcher(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
    out_root = tmp_path / "output"
    _folder, rev, _final = _setup_exported_project(short_project, out_root, short_requested=True)
    mgr = _make_manager(short_project.parent)

    # Write old bti.short/1 plan on disk -> _has_valid_saved_plan must return False
    sdir = short_project / "short"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "short.json").write_text(json.dumps({"schema": "bti.short/1", "title": "Old v1"}), encoding="utf-8")
    assert short_job._has_valid_saved_plan(short_project) is False

    # Old v1 done status on disk -> dispatcher skips it (no unexpected auto re-render on deploy)
    (sdir / SHORT_VIDEO).write_bytes(b"OLD_V1_MP4")
    short_job.write_status(short_project, {"source_rev": rev, "state": "done", "provider": "chatterbox"})
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_done"

    # Manual start_short(force=False) sees old v1 != silent_story and upgrades to v2
    assert short_job.is_current(short_project, out_root) is False
    kw = _fake_pipeline_kwargs(hunters_v2_a)
    monkeypatch.setattr("bti.shorts.render.mux_video_audio", kw.pop("_mux_patch"))
    res = short_job.start_short(short_project, mgr, actor="cli:short", force=False, output_root=out_root, **kw)
    assert res.get("job_id") and not res.get("reused")
    done = mgr.wait(res["job_id"], timeout=10.0)
    assert done["state"] == "done"
    assert short_job.is_current(short_project, out_root) is True


def test_dispatcher_eligibility_and_restart_recovery(short_project: Path, tmp_path: Path):
    out_root = tmp_path / "output"
    folder, rev, _ = _setup_exported_project(short_project, out_root, short_requested=False)
    mgr = _make_manager(short_project.parent)

    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "not_requested"

    m = json.loads((short_project / "export" / "export.json").read_text(encoding="utf-8"))
    m["short_requested"] = True
    (short_project / "export" / "export.json").write_text(json.dumps(m), encoding="utf-8")
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is True and why is None

    short_job.write_status(short_project, {"source_rev": rev, "state": "interrupted", "paid": False, "auto_recovery_attempted": False})
    ok, why, info = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is True and info.get("is_recovery") is True

    short_job.write_status(short_project, {"source_rev": rev, "state": "interrupted", "paid": False, "auto_recovery_attempted": True})
    ok, why, _ = short_job.eligible_for_short(short_project, out_root, mgr)
    assert ok is False and why == "already_attempted"

    assert (folder / FINAL_VIDEO).is_file()
