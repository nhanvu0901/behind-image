import json

import pytest
from fastapi.testclient import TestClient

from bti.editor.app import create_app
from bti.music import library
from bti.music.inputs import pauses


def test_pauses_are_derived_from_word_end_and_next_start():
    words = [{"w": "a", "s": 0.2, "e": 0.7}, {"w": "b", "s": 2.0, "e": 2.4},
             {"w": "c", "s": 3.0, "e": 3.2}, {"w": "d", "s": 5.0, "e": 5.2}]
    assert pauses(words) == [{"start": 0.7, "end": 2.0, "duration": 1.3}, {"start": 3.2, "end": 5.0, "duration": 1.8}]


def test_set_and_clear_music_require_validated_current_revision(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    project = root / "p"
    project.mkdir(parents=True)
    (project / "storyboard.json").write_text(json.dumps({"end": {"t": 10}, "shots": []}))
    (project / "timing.json").write_text(json.dumps({"duration": 10, "words": [{"w": "hello", "s": 0, "e": 1}], "chapters": []}))
    lib = tmp_path / "music"
    lib.mkdir()
    (lib / "library.json").write_text(json.dumps([{"id": "one", "duration": 60}]))
    monkeypatch.setattr(library, "directory", lambda: lib)
    client = TestClient(create_app(projects_root=root, engine_module=None, media_module=None))
    url = "/api/projects/p/music"
    rev = client.get(url).json()["rev"]
    doc = {"cues": [{"recording": "one", "start": {"t": 0}, "end": {"t": 5}, "offset": 0, "level": "normal",
                     "fade_in": 1, "fade_out": 1, "role": "bed", "why": "Quiet opening."}]}
    response = client.put(url, json={"base_rev": rev, "music": doc})
    assert response.status_code == 200, response.text
    assert client.get(url).json()["music"]["cues"] == doc["cues"]
    assert client.put(url, json={"base_rev": rev, "music": doc}).status_code == 409
    rev = client.get(url).json()["rev"]
    assert client.post(url + "/clear", json={"base_rev": rev}).status_code == 200
    assert client.get(url).json()["music"] is None


def test_agent_writes_valid_music_and_receives_timed_inputs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bti.music import job, store
    from bti.picks.auto import session
    from bti.draft import run as draft

    project = tmp_path / "p"
    project.mkdir()
    monkeypatch.setattr(job, "WORK_ROOT", tmp_path / "work")
    (project / "storyboard.json").write_text(json.dumps({"end": {"t": 10}, "shots": []}))
    timing = {"duration": 10, "words": [{"w": "hello", "s": 0, "e": 1}, {"w": "world", "s": 3, "e": 4}],
              "beats": [{"id": "b1", "chapter": "c1", "text": "hello world", "start": 0, "end": 4}],
              "chapters": [{"id": "c1", "name": "Opening", "start": 0, "end": 10}]}
    (project / "timing.json").write_text(json.dumps(timing))
    (project / "project.json").write_text(json.dumps({"title": "Landscape", "artist": "Painter", "year": "1850", "place": "France"}))
    lib = tmp_path / "music"
    lib.mkdir()
    library.write([{"id": "one", "duration": 60, "calm": True, "title": "Piece", "forces": "solo piano"},
                   {"id": "two", "duration": 180, "calm": True},
                   {"id": "three", "duration": 140, "calm": True},
                   {"id": "four", "duration": 120, "calm": True},
                   {"id": "orchestra", "duration": 180, "calm": False},
                   {"id": "hidden", "duration": 180, "calm": True, "hidden": True},
                   {"id": "legacy", "duration": 180}], lib)
    monkeypatch.setattr(library, "directory", lambda: lib)
    resolved = SimpleNamespace(model="mock", public=lambda: {"id": "fake", "model": "mock"})
    monkeypatch.setattr(draft, "_resolve", lambda p, role, model: resolved)
    monkeypatch.setattr(session, "check_installed", lambda model: None)
    seen = {}
    cue = {"recording": "one", "start": {"t": 0}, "end": {"t": 5}, "offset": 0, "level": "normal",
           "fade_in": 1, "fade_out": 1, "role": "bed", "why": "Quiet opening."}
    def fake_session(root, **kwargs):
        assert kwargs["wait_for_lock"] is True
        data = json.loads((root / "inputs" / "context.json").read_text(encoding="utf-8"))
        seen.update(data)
        (root / "out" / "music.json").write_text(json.dumps({"cues": [cue]}), encoding="utf-8")
        assert kwargs["check_fn"]() is None
        return SimpleNamespace(status="ok", code=None, message=None, steps=2, turns=1, repairs=0, elapsed=1)
    monkeypatch.setattr(session, "run_session", fake_session)
    class Ctx:
        job_id = "test"
        meta = {}
        def cancelled(self): return False
        def progress(self, *args): pass
    class Manager:
        def active(self, pid, kind): return None
        def start(self, **kw):
            result = kw["parts"][0].run(Ctx())
            return {"id": "test", "result": result}
    rec = job.start("p", project, manager=Manager())
    assert rec["result"]["cues"] == 1
    assert store.read(project)["cues"] == [cue]
    assert set(seen["library"]) == {"one", "two", "three", "four"}
    assert seen["library"]["one"]["character"] == "solo piano"
    assert seen["painting"]["place"] == "France"
    assert seen["narration"][0]["lines"][0]["text"] == "hello world"
    assert seen["pauses"] == [{"start": 1, "end": 3, "duration": 2}]
    # A new storyboard while the agent is working must not publish old placements.
    from bti.longjob import PartError
    def changed_session(root, **kwargs):
        result = fake_session(root, **kwargs)
        (project / "storyboard.json").write_text(json.dumps({"end": {"t": 8}, "shots": []}))
        return result
    monkeypatch.setattr(session, "run_session", changed_session)
    with pytest.raises(PartError) as exc:
        job.start("p", project, manager=Manager())
    assert exc.value.code == "stale_revision"
    assert store.read(project)["cues"] == [cue]

    # Another project may finish its music between the check and the atomic save.
    (project / "storyboard.json").write_text(json.dumps({"end": {"t": 10}, "shots": []}))
    def new_history_session(root, **kwargs):
        result = fake_session(root, **kwargs)
        monkeypatch.setattr(job.inputs, "earlier_videos", lambda *_: [{"main": "one"}])
        return result
    monkeypatch.setattr(session, "run_session", new_history_session)
    with pytest.raises(PartError) as exc:
        job.start("p", project, manager=Manager())
    assert exc.value.code == "main_repeats"
    assert store.read(project)["cues"] == [cue]

    # A rate-limited agent: the job records when the quota resets, as the other agent steps do.
    def limited_session(root, **kwargs):
        return SimpleNamespace(status="error", code="agy_rate_limit", message="limited", retry_after_seconds=3600,
                               steps=0, turns=0, repairs=0, elapsed=1)
    monkeypatch.setattr(session, "run_session", limited_session)
    Ctx.meta = {}
    with pytest.raises(PartError):
        job.start("p", project, manager=Manager())
    assert Ctx.meta["retry_after_seconds"] == 3600 and Ctx.meta["retry_at"]


def test_agent_refuses_when_another_agent_is_working(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bti.music import job
    from bti.music.document import MusicError
    from bti.draft import run as draft
    from bti.picks.auto import session
    (tmp_path / "storyboard.json").write_text(json.dumps({"end": {"t": 10}, "shots": []}))
    (tmp_path / "timing.json").write_text(json.dumps({"words": [], "chapters": []}))
    lib = tmp_path / "lib"
    lib.mkdir()
    library.write([{"id": str(i), "duration": 120, "calm": True} for i in range(3)], lib)
    monkeypatch.setattr(library, "directory", lambda: lib)
    monkeypatch.setattr(draft, "_resolve", lambda p, role, model: SimpleNamespace(model="mock", public=lambda: {}))
    monkeypatch.setattr(session, "check_installed", lambda model: None)
    class Manager:
        def active(self, pid, kind): return {"id": "running", "kind": kind} if kind == "draft" else None
    with pytest.raises(MusicError) as exc:
        job.start("p", tmp_path, manager=Manager())
    assert exc.value.code == "agent_job_running"


def test_automatic_music_requires_three_visible_calm_recordings_of_at_least_two_minutes(tmp_path, monkeypatch):
    from bti.music import inputs
    from bti.music.document import MusicError

    (tmp_path / "storyboard.json").write_text(json.dumps({"end": {"t": 10}, "shots": []}))
    (tmp_path / "timing.json").write_text(json.dumps({"words": [], "chapters": []}))
    rows = {
        "one": {"duration": 180, "calm": True},
        "two": {"duration": 120, "calm": True},
        "short": {"duration": 119.9, "calm": True},
        "hidden": {"duration": 180, "calm": True, "hidden": True},
        "orchestra": {"duration": 180, "calm": False},
    }
    monkeypatch.setattr(library, "index", lambda: rows)
    with pytest.raises(MusicError, match="at least 3 calm recordings.*120 seconds"):
        inputs.load(tmp_path)
    assert inputs.load(tmp_path, need_library=False)["library"].keys() == rows.keys()
    rows["short"]["duration"] = 120
    assert set(inputs.load(tmp_path)["library"]) == {"one", "two", "short"}


def test_music_is_a_configured_agent_step():
    from bti import agents, settings
    choices = agents.load_choices()
    assert "music" in settings.ROLES
    assert choices.step_of("music") == "music"


def test_music_auto_requires_storyboard(tmp_path):
    root = tmp_path / "projects"
    (root / "p").mkdir(parents=True)
    client = TestClient(create_app(projects_root=root, engine_module=None, media_module=None))
    response = client.post("/api/projects/p/music/auto", json={})
    assert response.status_code in (409, 422)
    assert response.json()["code"] == "music_invalid"


def test_state_lists_music_actions_only_with_storyboard_and_marks_busy(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bti.editor import state_api as state
    from bti.music import library
    monkeypatch.setattr(library, "index", lambda: {"one": {"duration": 60}})
    monkeypatch.setattr(state, "_model_needs", lambda c, role: [])
    ctx = SimpleNamespace(sb_exists=False, sb_corrupt=False, d=tmp_path, actor=lambda role: "agent:mock", agent_busy=lambda kind: False)
    assert state.b_music_auto(ctx) is None
    ctx.sb_exists = True
    assert state.b_music_auto(ctx)["advances"] is True
    ctx.agent_busy = lambda kind: True
    assert "no_running_job" in state.b_music_auto(ctx)["needs"]
    assert {"music.auto", "music.set", "music.clear"}.issubset(state.SPEC)


def test_recent_music_context_skips_damage_and_keeps_hidden_history(tmp_path, monkeypatch):
    import os
    from bti.music.inputs import load

    library_path = tmp_path / "library"
    rows = [{"id": "one", "title": "Hidden Piece", "duration": 210, "hidden": True},
            {"id": "two", "title": "Other Piece", "duration": 60},
            *({"id": str(i), "duration": 120, "calm": True} for i in range(3))]
    library.write(rows, library_path)
    monkeypatch.setattr(library, "directory", lambda: library_path)
    root = tmp_path / "projects"
    for i in range(7):
        project = root / str(i)
        project.mkdir(parents=True)
        (project / "project.json").write_text(json.dumps({"title": f"Painting {i}"}))
        (project / "storyboard.json").write_text(json.dumps({"end": {"t": 120}, "shots": []}))
        (project / "timing.json").write_text(json.dumps({"words": [{"w": "here", "s": 4}], "chapters": []}) if i != 5 else "{")
        base = {"offset": 0, "level": "normal", "fade_in": 0, "fade_out": 0, "why": "Music."}
        cues = [{**base, "recording": "two", "role": "ident", "start": {"w": 0, "text": "here"}, "end": {"t": 8}},
                {**base, "recording": "one", "role": "bed", "start": {"t": 9}, "end": {"t": 49}},
                {**base, "recording": "one", "role": "ending", "start": {"t": 100}, "end": {"end": True}}]
        path = project / "music.json"
        path.write_text(json.dumps({"cues": cues}) if i != 4 else '{"cues":"damaged"}')
        os.utime(path, (100 + i, 100 + i))
    data = load(root / "6")
    assert set(data["library"]) == {"0", "1", "2"}
    history = data["earlier_videos"]
    assert [video["project"] for video in history] == ["3", "2", "1"]
    assert history[0] == {"project": "3", "title": "Painting 3", "ident": "two", "main": "one",
                          "recordings": [{"recording": "two", "title": "Other Piece", "role": "ident", "seconds": 4.0},
                                         {"recording": "one", "title": "Hidden Piece", "role": "bed", "seconds": 40.0},
                                         {"recording": "one", "title": "Hidden Piece", "role": "ending", "seconds": 20.0}]}
    assert set(load(root / "6", need_library=False)["library"]) == {"one", "two", "0", "1", "2"}


def test_task_check_prints_variety_error_code(tmp_path):
    from bti.music.helper import run_check

    (tmp_path / "inputs").mkdir()
    (tmp_path / "out").mkdir()
    context = {"library": {"one": {"duration": 60, "calm": True}, "two": {"duration": 180, "calm": True}}, "timing": {}, "duration": 12,
               "landmarks": {}, "earlier_videos": [{"ident": "one", "main": "one"}]}
    base = {"recording": "one", "offset": 0, "level": "normal", "fade_in": 0, "fade_out": 0, "why": "Music."}
    saved = {"cues": [{**base, "start": {"t": 0}, "end": {"t": 5}, "role": "ident"},
                      {**base, "start": {"t": 5}, "end": {"t": 7}, "role": "bed"}]}
    (tmp_path / "inputs" / "context.json").write_text(json.dumps(context))
    (tmp_path / "out" / "music.json").write_text(json.dumps(saved))
    report = run_check(tmp_path)
    assert not report.ok and report.value is None
    assert report.errors == ["ident_repeats", "main_repeats", "recording_over_half"]


@pytest.mark.parametrize("rows", [{}, {"one": {"duration": 180, "calm": False}}])
def test_task_check_prints_recording_not_calm(tmp_path, rows):
    from bti.music.helper import run_check

    (tmp_path / "inputs").mkdir()
    (tmp_path / "out").mkdir()
    context = {"library": rows, "timing": {}, "duration": 12, "landmarks": {}}
    cue = {"recording": "one", "start": {"t": 0}, "end": {"t": 5}, "offset": 0, "level": "normal",
           "fade_in": 0, "fade_out": 0, "role": "bed", "why": "Music."}
    (tmp_path / "inputs" / "context.json").write_text(json.dumps(context))
    (tmp_path / "out" / "music.json").write_text(json.dumps({"cues": [cue]}))
    report = run_check(tmp_path)
    assert not report.ok and report.value is None
    assert report.errors == ["recording_not_calm"]
