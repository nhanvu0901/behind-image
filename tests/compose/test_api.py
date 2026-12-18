import json
from pathlib import Path
from shutil import copyfile

import pytest
from fastapi.testclient import TestClient
from bti.editor.app import create_app


@pytest.fixture(autouse=True)
def no_frame_render(monkeypatch):
    from bti.scorecard import build
    monkeypatch.setattr(build, "make_for_project", lambda *args, **kwargs: None)


def valid_opening(visual):
    visual["moments"][0].update(show={"whole": True}, about=None, say=[])
    visual["moments"][-1].update(show={"whole": True}, about=None, say=[])  # The fixture's last region is a small window.
    return visual


def test_compose_action_saves_and_retains_history(tmp_path):
    root = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    project = tmp_path / "demo"
    project.mkdir()
    (project / "media").mkdir()
    for name in ("visual.json", "timing.json", "picks.json"):
        copyfile(root / name, project / name)
    copyfile(root / "media" / "painting.png", project / "media" / "painting.png")
    vp = project / "visual.json"
    visual = valid_opening(json.loads(vp.read_text(encoding="utf-8")))
    visual["moments"][-1].update(show={"region": "VILLAGE_VIEW"}, move="pull", **{"from": "previous"})
    vp.write_text(json.dumps(visual), encoding="utf-8")
    pp = project / "picks.json"
    picks = json.loads(pp.read_text(encoding="utf-8"))
    painting = picks["assets"][picks["main_asset"]]
    painting["regions"]["VILLAGE_VIEW"] = {"x": 120, "y": 150, "rx": 85, "ry": 55, "label": "Village and fields"}
    pp.write_text(json.dumps(picks), encoding="utf-8")
    client = TestClient(create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False))
    result = client.post("/api/projects/demo/storyboard/compose", json={"base_rev": None})
    assert result.status_code == 200, result.text
    first = json.loads((project / "storyboard.json").read_text(encoding="utf-8"))
    last = first["shots"][-1]
    assert last["slots"]["image"]["region"] == "VILLAGE_VIEW"
    assert last["params"]["camera"][-1]["zoom"] > min(1920 / painting["width"], 1080 / painting["height"])
    from bti.editor.common import compute_rev
    assert result.json()["rev"] == compute_rev(first)
    assert client.post("/api/projects/demo/storyboard/compose", json={"base_rev": "stale"}).status_code == 409
    visual = json.loads((project / "visual.json").read_text(encoding="utf-8"))
    visual["moments"][0]["why"] += "."
    (project / "visual.json").write_text(json.dumps(visual), encoding="utf-8")
    assert client.post("/api/projects/demo/storyboard/compose", json={"base_rev": result.json()["rev"]}).status_code == 200
    assert list((project / "history").glob("*.json"))


def test_action_is_only_listed_with_a_visual_document(tmp_path):
    project = tmp_path / "demo"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "demo", "title": "Demo", "pipeline": "visual"}), encoding="utf-8")
    client = TestClient(create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False))
    def ids():
        return [row["id"] for row in client.get("/api/projects/demo/state").json()["next_actions"]]
    assert "storyboard.compose" not in ids()
    (project / "visual.json").write_text('{}', encoding="utf-8")
    assert "storyboard.compose" in ids()
    actions = client.get("/api/projects/demo/state").json()["next_actions"]
    action = next(row for row in actions if row["id"] == "storyboard.compose")
    assert not action["ready"]
    assert {"timing", "main_asset"} <= set(action["needs"])


def test_saving_visual_recomposes_after_picks_approval(tmp_path, monkeypatch):
    from bti.visual import store
    from bti.picks import context, doc
    root = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    project = tmp_path / "demo"
    project.mkdir()
    (project / "media").mkdir()
    for name in ("timing.json", "picks.json"):
        copyfile(root / name, project / name)
    copyfile(root / "media" / "painting.png", project / "media" / "painting.png")
    (project / "project.json").write_text(json.dumps({"id": "demo", "pipeline": "visual"}), encoding="utf-8")
    monkeypatch.setattr(context, "narration_view", lambda p: {"rev": "n", "approved": True})
    monkeypatch.setattr(doc, "approval_state", lambda *args: {"approved": True})
    visual = json.loads((root / "visual.json").read_text(encoding="utf-8"))
    rev = store.save(project, valid_opening(visual), base_rev=None, actor="cli:test")
    sb = json.loads((project / "storyboard.json").read_text(encoding="utf-8"))
    assert sb["made_from"]["visual"]
    before = sb["made_from"]["visual"]
    visual["moments"][0]["why"] += "."
    store.save(project, visual, base_rev=rev, actor="cli:test")
    after = json.loads((project / "storyboard.json").read_text(encoding="utf-8"))
    assert after["made_from"]["visual"] != before


def test_compose_makes_scorecard(tmp_path, monkeypatch):
    from bti.compose.api import compose_project
    from bti.scorecard import build
    root = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    project = tmp_path / "demo"
    project.mkdir()
    (project / "media").mkdir()
    for name in ("visual.json", "timing.json", "picks.json"):
        copyfile(root / name, project / name)
    copyfile(root / "media" / "painting.png", project / "media" / "painting.png")
    vp = project / "visual.json"
    vp.write_text(json.dumps(valid_opening(json.loads(vp.read_text(encoding="utf-8")))), encoding="utf-8")
    made = []
    monkeypatch.setattr(build, "make_for_project", lambda p, **kw: made.append(p))
    compose_project(project)
    assert made == [project]


def test_end_screen_project_setting_can_be_changed_and_survives_recompose(tmp_path):
    from bti.compose import compose
    from bti.editor.common import compute_rev
    from bti.identity.end_screen import SHOT_ID

    root = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    project = tmp_path / "demo"
    (project / "media").mkdir(parents=True)
    copyfile(root / "media" / "painting.png", project / "media" / "painting.png")
    visual, timing, picks = (json.loads((root / (name + ".json")).read_text()) for name in ("visual", "timing", "picks"))
    close, outro = visual["moments"][-2:]
    close.update(show={"whole": True}, move="hold", about=None, say=[])
    for role, moment in (("closing", close), ("outro", outro)):
        beat = next(b for b in timing["beats"] if b["id"] == moment["line"])
        beat["chapter"] = role
        timing["chapters"].append({"id": role, "role": role, "start": timing["words"][moment["w0"]]["s"]})
    timing["duration"] = timing["words"][-1]["e"] + 8
    for name, obj in (("timing", timing), ("picks", picks), ("visual", visual)):
        (project / (name + ".json")).write_text(json.dumps(obj))
    sb, _ = compose(visual, timing, picks, "gae")
    sb["project"], sb["timing"] = "demo", "timing.json"
    (project / "storyboard.json").write_text(json.dumps(sb))
    client = TestClient(create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False))
    path = "/api/projects/demo/identity"
    assert client.get(path).json()["end_screen"] == {"enabled": True, "duration_s": 7}
    rev = compute_rev(sb)
    invalid = client.put(path, json={"base_rev": rev, "end_screen": {"duration_s": 21}})
    assert invalid.status_code == 422
    reply = client.put(path, json={"base_rev": rev, "end_screen": {"enabled": False}})
    assert reply.status_code == 200, reply.text
    off = json.loads((project / "storyboard.json").read_text())
    assert off["shots"][-1]["id"] != SHOT_ID
    assert off["end"] == {"t": timing["duration"]}
    recomposed, _ = compose(visual, timing, picks, "gae", off)
    assert recomposed["end_screen"]["enabled"] is False
    assert recomposed["shots"][-1]["id"] != SHOT_ID
    assert off["end"] == recomposed["end"]
    assert off["shots"] == recomposed["shots"]
    assert client.put(path, json={"base_rev": rev, "end_screen": {"enabled": True}}).status_code == 409
    reply = client.put(path, json={"base_rev": reply.json()["rev"], "end_screen": {"enabled": True, "duration_s": 5}})
    assert reply.status_code == 200, reply.text
    on = json.loads((project / "storyboard.json").read_text())
    assert on["shots"][-1]["id"] == SHOT_ID
    assert on["shots"][-1]["start"]["t"] == timing["words"][-1]["e"]
    assert on["end"]["t"] - on["shots"][-1]["start"]["t"] == pytest.approx(5)
    reply = client.put(path, json={"base_rev": reply.json()["rev"], "end_screen": {"duration_s": 9}})
    assert reply.status_code == 200, reply.text
    assert SHOT_ID in reply.json()["changed"]
    resized = json.loads((project / "storyboard.json").read_text())
    assert resized["shots"] == on["shots"]
    assert resized["end"]["t"] - resized["shots"][-1]["start"]["t"] == pytest.approx(9)
