"""The automatic title step with an inherited storyboard and a fake title agent."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "title"))

from bti import settings
from bti.script import models
from bti.title import store
from run_helpers import P, PID, World, actions_of, run_to_end, set_auto
from title_helpers import FakeTitleAgent, good_choice, install_agent


@pytest.fixture
def inherited_storyboard(client, monkeypatch):
    world = World(client, monkeypatch)
    world.build("narration_approved")
    world.put_storyboard()
    pdir = client.root / PID
    path = pdir / "storyboard.json"
    sb = json.loads(path.read_text(encoding="utf-8"))
    sb["made_from"] = {"timing": "old-timing"}
    path.write_text(json.dumps(sb), encoding="utf-8")
    set_auto(client, enabled=True)
    return pdir


@pytest.fixture
def title_agent(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(work))
    (tmp_path / "agents.json").write_text(
        json.dumps({role: "mock" for role in settings.ROLES}), encoding="utf-8"
    )
    models.reset_cache()
    return install_agent(monkeypatch, FakeTitleAgent())


@pytest.mark.parametrize(("kind", "expected_title_action"), [
    ("missing", ["title.generate"]),
    ("current", []),
    ("person", []),
    ("stale", ["title.generate"]),
])
def test_run_writes_missing_or_stale_title_with_old_storyboard(
    client, inherited_storyboard, title_agent, kind, expected_title_action
):
    pdir = inherited_storyboard
    narration_rev = store.narration_rev(pdir)
    if kind == "person":
        rev = client.get(P + "/title").json()["rev"]
        reply = client.put(P + "/title", json={"base_rev": rev, "text": "The Owner's Title"})
        assert reply.status_code == 200, reply.text
    elif kind in ("current", "stale"):
        store.write_generated(
            pdir, good_choice()["candidates"], by="agent:mock",
            narration_rev_=narration_rev if kind == "current" else "old-narration",
            written={},
        )

    before = client.get(P + "/title").json()
    _, run = run_to_end(client, until="voice")

    assert run["reason"] == "until_reached", run["result"]
    assert actions_of(run) == [*expected_title_action, "voice.generate"]
    after = client.get(P + "/title").json()
    if expected_title_action:
        assert after["state"] == "done"
        assert after["narration_rev"] == narration_rev
        assert after["written"]["requested_by"] == "agent:auto"
    else:
        assert after["rev"] == before["rev"]


def test_run_finishes_the_title_before_stopping_at_the_script(client, inherited_storyboard, title_agent):
    _, run = run_to_end(client, until="script")

    assert run["reason"] == "until_reached"
    assert actions_of(run) == ["title.generate"]
