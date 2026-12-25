import json
from dataclasses import replace

import pytest

from bti.export import plan, run
from bti.export.errors import ExportError
from bti.engine import registry
from bti.engine.timing import Timing
from bti.identity import end_screen

from conftest import approve, real_timeline


def specs_of(project, settings):
    starts, end = real_timeline(project)
    return plan.plan_parts(starts, end, settings.fps, settings.part_seconds)


def test_full_export_writes_every_file_and_a_manifest(patch_run, project, settings, manager, fake_tools):
    job = run.start(project, settings=settings)
    assert job["state"] == "done", job.get("error")
    specs = specs_of(project, settings)
    assert [p["key"] for p in job["parts"]] == ["prepare"] + ["render-%d" % (i + 1) for i in range(len(specs))] + ["join", "mux", "finish"]
    edir = project / "export"
    assert not list((project / "cache" / "export").glob("*.srt"))
    m = run.read_manifest(project)
    assert m["encoder"] == "x264"
    assert m["frames"] == 24625 and m["duration"] == 820.833 and m["fps"] == 30 and m["chapters"] == 8
    assert m["report_status"] == "ok", [i for i in m["report"] if i["status"] != "ok"]
    assert len(m["parts"]) == len(specs)
    assert "Subtitles available" not in (edir / "description.txt").read_text(encoding="utf-8")
    assert len(fake_tools.calls("engine")) == len(specs)
    assert run.state(project, manager)["state"] == "done"


@pytest.mark.parametrize("enabled", [True, False])
def test_export_finishes_with_end_screen_enabled_or_disabled(patch_run, project, settings, manager, fake_tools, enabled):
    path = project / "storyboard.json"
    sb = json.loads(path.read_text(encoding="utf-8"))
    timing = Timing.load(project / "timing.json")
    sb["end_screen"] = {"enabled": enabled, "duration_s": 7.0}
    if enabled:
        sb["end"] = {"t": end_screen.narration_end(timing)}
        end_screen.append(sb, registry.load_bundle(sb["style"]), timing)
        assert end_screen.shot_of(sb) is not None
    path.write_text(json.dumps(sb), encoding="utf-8")
    approve(project)

    # The source and final audio durations differ, so finish must choose the
    # correct one when building the report card.
    source_duration = 800.0
    (project / "audio" / "mix.m4a").write_text(json.dumps({"kind": "audio", "codec": "aac", "duration": source_duration}))
    job = run.start(project, settings=settings)
    assert job["state"] == "done", job.get("error")
    assert job["parts"][-1]["key"] == "finish"
    manifest = run.read_manifest(project)
    assert manifest["duration"] == pytest.approx(sb["end"]["t"], abs=0.001)
    assert all((project / "export" / name).is_file() for name in manifest["files"].values())
    audio = next(item for item in manifest["report"] if item["key"] == "audio_length")
    assert audio["value"] == pytest.approx(manifest["duration"] if enabled else source_duration, abs=0.005)
    assert audio["status"] == ("ok" if enabled else "fail")
    mux_args = next(call["argv"] for call in fake_tools.calls("ffmpeg") if "-map_chapters" in call["argv"])
    assert ("-af" in mux_args) == enabled
    assert run.state(project, manager)["state"] == "done"


def test_the_mux_command_has_no_video_filter_or_subtitle_track(patch_run, project, settings, fake_tools):
    run.start(project, settings=settings)
    cmds = [c["argv"] for c in fake_tools.calls("ffmpeg")]
    assert cmds
    for argv in cmds:
        if any("blackdetect" in a for a in argv):
            continue
        s = " ".join(argv)
        assert "-vf" not in s and "subtitles=" not in s and "-filter_complex" not in s and "ass=" not in s
    mux = next(a for a in cmds if "-map_chapters" in a)
    assert "-c:s" not in mux and not any(x.endswith(":s:0") for x in mux)
    assert mux[mux.index("-c:v") + 1] == "copy"


def test_export_record_warns_when_a_chapter_title_cannot_fit(patch_run, project, settings):
    path = project / "storyboard.json"
    sb = json.loads(path.read_text(encoding="utf-8"))
    mark = next(shot for shot in sb["shots"] if shot["technique"] == "X-CARD-01")
    mark.update(technique="ID-MARK-01", slots={"image": {"asset": "A"}}, params={"title": "W" * 120})
    path.write_text(json.dumps(sb), encoding="utf-8")
    approve(project)

    job = run.start(project, settings=settings)
    assert job["state"] == "done", job.get("error")
    assert run.read_manifest(project)["render_warnings"] == [
        {"code": "identity_text_does_not_fit", "shot": mark["id"], "technique": "ID-MARK-01", "field": "title"}
    ]


def test_resume_renders_only_the_missing_parts(patch_run, project, settings, manager, fake_tools):
    specs = specs_of(project, settings)
    assert len(specs) >= 3
    fake_tools.env["FAKE_FAIL_T0"] = "%.6f" % specs[1].t0
    job = run.start(project, settings=settings)
    assert job["state"] == "error" and job["error_code"] == "render_failed"
    assert run.read_manifest(project) is None
    assert run.state(project, manager)["state"] == "none"
    assert not list((project / "cache" / "export" / "parts").glob("*.partial*"))
    before = len(fake_tools.calls("engine"))
    del fake_tools.env["FAKE_FAIL_T0"]
    job = run.start(project, settings=settings)
    assert job["state"] == "done"
    assert len(fake_tools.calls("engine")) - before == len(specs) - 1
    assert job["parts"][1].get("skipped") is True


def test_plan_counts_parts_that_already_exist(patch_run, project, settings):
    p0 = run.plan_for(project, settings)
    assert p0["parts_done"] == 0 and p0["frames"] == 24625 and p0["estimate_seconds"] > 0
    run.start(project, settings=settings)
    p1 = run.plan_for(project, settings)
    assert p1["parts_done"] == p1["parts"] and p1["estimate_seconds"] == 0


def test_amf_failure_retries_and_replaces_earlier_amf_parts(patch_run, project, settings, fake_tools, monkeypatch):
    specs = specs_of(project, settings)
    inp = run.load_inputs(project)
    x264_keys = run.part_keys_for(project, inp, specs, settings)
    monkeypatch.setattr(run, "select_encoder", lambda s: ("amf", None))
    fake_tools.env["FAKE_AMF_FAIL_T0"] = "%.6f" % specs[1].t0

    job = run.start(project, settings=replace(settings, encoder="amf"))
    assert job["state"] == "done", job["error"]
    manifest = run.read_manifest(project)
    assert manifest["encoder"] == "x264"
    assert manifest["encoder_fallback"]["part"] == 2
    assert [p["key"] for p in manifest["parts"]] == x264_keys
    encoders = [c["argv"][c["argv"].index("--encoder") + 1] for c in fake_tools.calls("engine")]
    assert encoders == ["amf", "amf"] + ["x264"] * len(specs)
    assert len([line for line in job["log"] if "h264_amf" in line]) == 1


def test_probe_fallback_is_logged_once(patch_run, project, settings, fake_tools, monkeypatch):
    monkeypatch.setattr(run, "select_encoder", lambda s: ("x264", "ffmpeg does not list h264_amf"))
    job = run.start(project, settings=replace(settings, encoder=None), timeline=lambda d, rev: ([0.0], 5.0))
    assert job["state"] == "done", job["error"]
    manifest = run.read_manifest(project)
    assert manifest["encoder"] == "x264"
    assert len([line for line in job["log"] if "ffmpeg does not list h264_amf" in line]) == 1


def test_amf_export_uses_its_own_cache(patch_run, project, settings, fake_tools, monkeypatch):
    timeline = lambda d, rev: ([0.0], 5.0)
    run.start(project, settings=settings, timeline=timeline)
    monkeypatch.setattr(run, "select_encoder", lambda s: ("amf", None))
    amf = replace(settings, encoder="amf")
    job = run.start(project, settings=amf, timeline=timeline)
    assert job["state"] == "done", job["error"]
    assert run.read_manifest(project)["encoder"] == "amf"
    assert run.read_manifest(project)["parts_reused"] == 0

    job = run.start(project, settings=amf, timeline=timeline)
    assert job["state"] == "done", job["error"]
    assert run.read_manifest(project)["parts_reused"] == 1
    assert len(fake_tools.calls("engine")) == 2


def test_frame_count_mismatch_stops_the_job(patch_run, project, settings, fake_tools):
    fake_tools.env["FAKE_SHORT"] = "1"
    job = run.start(project, settings=settings)
    assert job["state"] == "error" and job["error_code"] == "frames_mismatch"
    assert not (project / "export").exists() or not list((project / "export").glob("*.mp4"))


def test_cancel_leaves_no_export(patch_run, project, settings, fake_tools, monkeypatch):
    from fakelongjob import FakeManager
    mgr = FakeManager(cancel_after_part=1)
    monkeypatch.setattr(run, "get_manager", lambda: mgr)
    job = run.start(project, settings=settings)
    assert job["state"] == "cancelled"
    assert fake_tools.calls("engine") == []
    assert run.read_manifest(project) is None


def test_not_approved_and_stale_approval_and_missing_inputs(patch_run, project, settings):
    sb = json.loads((project / "storyboard.json").read_text())
    sb["title"] = "Changed"
    (project / "storyboard.json").write_text(json.dumps(sb))
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "approval_stale"
    sb["approvals"] = {"storyboard": None}
    (project / "storyboard.json").write_text(json.dumps(sb))
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "not_approved"
    approve(project)
    (project / "audio" / "mix.m4a").unlink()
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "no_audio"
    (project / "audio" / "mix.m4a").write_text("{}")
    (project / "timing.json").unlink()
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "no_timing"
    (project / "storyboard.json").unlink()
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "no_storyboard"


def test_a_second_start_while_running_is_busy(patch_run, project, settings, manager):
    manager.running.add(("arnolfini", "export"))
    with pytest.raises(ExportError) as e:
        run.start(project, settings=settings)
    assert e.value.code == "busy"


def test_state_goes_stale_when_the_storyboard_or_audio_or_files_change(patch_run, project, settings, manager):
    run.start(project, settings=settings)
    assert run.state(project, manager)["state"] == "done"
    audio = project / "audio" / "mix.m4a"
    audio.write_text(json.dumps({"kind": "audio", "codec": "aac", "duration": 820.8333, "x": 1}))
    s = run.state(project, manager)
    assert s["state"] == "stale" and s["reason"] == "audio"
    run.start(project, settings=settings)
    assert run.state(project, manager)["state"] == "done"
    sb = json.loads((project / "storyboard.json").read_text())
    sb["title"] = "New title"
    (project / "storyboard.json").write_text(json.dumps(sb))
    assert run.state(project, manager)["reason"] == "storyboard"
    approve(project)
    run.start(project, settings=settings)
    assert run.state(project, manager)["state"] == "done"
    (project / "export" / "chapters.txt").unlink()
    assert run.state(project, manager)["reason"] == "files"


def test_state_running_when_the_manager_has_an_active_job(project):
    class M:
        def active(self, pid, kind=None):
            return {"id": "j1"} if kind == "export" else None
    assert run.state(project, M())["state"] == "running"


def test_a_new_export_of_a_new_revision_reuses_unchanged_parts_and_removes_stale_ones(patch_run, project, settings, fake_tools):
    specs = specs_of(project, settings)
    job1 = run.start(project, settings=settings)
    assert job1["state"] == "done"
    assert job1["result"]["parts_total"] == len(specs)
    assert job1["result"]["parts_rendered"] == len(specs)
    assert job1["result"]["parts_reused"] == 0
    parts = project / "cache" / "export" / "parts"
    old_list = sorted(parts.glob("*.mp4"))
    assert len(old_list) == len(specs)

    # Pure non-visual edit (title): every part key matches and 0 parts re-render.
    sb = json.loads((project / "storyboard.json").read_text())
    sb["title"] = "Another"
    (project / "storyboard.json").write_text(json.dumps(sb))
    approve(project)
    calls_before = len(fake_tools.calls("engine"))
    job2 = run.start(project, settings=settings)
    assert job2["state"] == "done"
    assert len(fake_tools.calls("engine")) == calls_before
    assert job2["result"]["parts_rendered"] == 0
    assert job2["result"]["parts_reused"] == len(specs)
    assert sorted(parts.glob("*.mp4")) == old_list

    # Edit a single visual parameter in shot s0005: only its part (and any overlap) re-renders; all others are reused.
    sb = json.loads((project / "storyboard.json").read_text())
    target_shot = next(s for s in sb["shots"] if s["id"] == "s0005")
    t_shot = float(target_shot["start"]["_t"] if isinstance(target_shot["start"], dict) and "_t" in target_shot["start"] else target_shot["start"].get("t", 0.0) if isinstance(target_shot["start"], dict) else 0.0)
    if "w" in target_shot["start"]:
        tm = json.loads((project / "timing.json").read_text())
        t_shot = float(tm["words"][target_shot["start"]["w"]]["s"]) + float(target_shot["start"].get("off", 0.0) or 0.0)
    target_shot["overlays"] = [{"id": "o_test", "technique": "X-ANN-01", "start": {"t": t_shot + 0.1}, "dur": 1.0, "params": {"text": "Changed annotation"}}]
    (project / "storyboard.json").write_text(json.dumps(sb))
    approve(project)

    p_plan = run.plan_for(project, settings)
    assert 1 <= p_plan["parts_to_render"] <= 2 and p_plan["parts_reused"] == len(specs) - p_plan["parts_to_render"]

    calls_before = len(fake_tools.calls("engine"))
    job3 = run.start(project, settings=settings)
    assert job3["state"] == "done"
    assert len(fake_tools.calls("engine")) - calls_before == p_plan["parts_to_render"]
    assert job3["result"]["parts_rendered"] == p_plan["parts_to_render"]
    assert job3["result"]["parts_reused"] == p_plan["parts_reused"]
    new_list = sorted(parts.glob("*.mp4"))
    assert len(new_list) == len(specs)
    kept = set(p.name for p in old_list) & set(p.name for p in new_list)
    replaced = set(p.name for p in old_list) - set(p.name for p in new_list)
    assert len(kept) == len(specs) - p_plan["parts_to_render"]
    assert len(replaced) == p_plan["parts_to_render"]


def test_global_style_change_rerenders_all_parts(patch_run, project, settings, fake_tools, monkeypatch):
    from bti.export import partkey
    specs = specs_of(project, settings)
    run.start(project, settings=settings)
    parts = project / "cache" / "export" / "parts"
    old_names = {p.name for p in parts.glob("*.mp4")}

    monkeypatch.setattr(partkey, "style_signature", lambda sid, style_root=None: "v2-" + str(sid))
    calls_before = len(fake_tools.calls("engine"))
    job = run.start(project, settings=settings)
    assert job["state"] == "done"
    assert len(fake_tools.calls("engine")) - calls_before == len(specs)
    assert job["result"]["parts_rendered"] == len(specs) and job["result"]["parts_reused"] == 0
    new_names = {p.name for p in parts.glob("*.mp4")}
    assert len(new_names) == len(specs) and not (old_names & new_names)


def test_a_project_deleted_during_the_export_is_not_brought_back(patch_run, project, settings, monkeypatch):
    import shutil
    orig = run.render.join_parts

    def join_then_delete(*a, **k):
        r = orig(*a, **k)
        shutil.rmtree(project)
        return r
    monkeypatch.setattr(run.render, "join_parts", join_then_delete)
    job = run.start(project, settings=settings)
    assert job["state"] == "error"
    assert not project.exists()


def test_the_real_engine_timeline_matches_the_storyboard(project):
    starts, end = run.engine_timeline(project, "rev-x")
    assert end == pytest.approx(820.8333) and starts[0] == 0.0 and len(starts) == 82


def test_audio_length_mismatch_fails_the_card(patch_run, project, settings):
    (project / "audio" / "mix.m4a").write_text(json.dumps({"kind": "audio", "codec": "aac", "duration": 800.0}))
    approve(project)
    run.start(project, settings=settings)
    item = {i["key"]: i for i in run.read_manifest(project)["report"]}["audio_length"]
    assert item["status"] == "fail" and item["value"] == 800.0 and item["expected"] == 820.83
