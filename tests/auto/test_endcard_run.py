"""worker endcard: the ending card in the automatic run. The card is a step of the run before the outline (`ending_card.generate` advances first for a project made
from a library painting); a card that cannot be made never stops the run: the outline is made without one and the result says so. With made-up answers (the loop
alone) and through the app with the mock model (the fixture project made from its painting)."""
import json
from types import SimpleNamespace

import pytest

from bti.auto_run import reasons
from bti.cli.transport import Reply
from bti.media import api as media_api
from bti.script import endcard as EC
from bti.script.providers import mock as mock_mod
from picks_helpers import png_bytes
from run_helpers import P, PID, Scripted, World, act, actions_of, made_state, run_to_end, set_auto, state
from test_loop import exported, posts, run_loop

CARD = act("ending_card.generate", "script", long_job=True, cost={"kind": "model", "about": "a few minutes"})
OUTLINE = act("outline.generate", "script", cost={"kind": "model", "about": "a few minutes"})
JOB = "/api/longjobs/j1"


# --------------------------------------------------------------------------------------------------------------------- the loop alone
def test_the_card_is_taken_first_and_a_failed_card_job_does_not_stop_the_run(tmp_path):
    t = Scripted(PID, [made_state([CARD, OUTLINE]), made_state([CARD, OUTLINE]), exported()],
                 posts={CARD["path"]: Reply(200, {"job_id": "j1"}), OUTLINE["path"]: Reply(200, {})},
                 jobs={JOB: [{"state": "error", "error_kind": "validation", "error": "refused twice"}]})
    res, _, log = run_loop(tmp_path, t)
    assert [p for p, _ in posts(t)] == [CARD["path"], OUTLINE["path"]]          # the card once (it is not taken again), then the outline
    assert res["reason"] == "exported" and res["outcome"] == "done"
    w = next(x for x in res["warnings"] if x["code"] == "ending_card_none")
    assert "validation" in w["detail"] and "thẻ kết" in res["sentence"]
    step = log.rec["steps"][0]
    assert step["action"] == "ending_card.generate" and "without one" in step["note"]


def test_a_refused_card_call_does_not_stop_the_run(tmp_path):
    refused = Reply(409, {"detail": "agent", "code": "agent_unavailable", "fix": "choose", "retry": "after_fix"})
    t = Scripted(PID, [made_state([CARD, OUTLINE]), made_state([CARD, OUTLINE]), exported()], posts={CARD["path"]: refused, OUTLINE["path"]: Reply(200, {})})
    res, _, _ = run_loop(tmp_path, t)
    assert [p for p, _ in posts(t)] == [CARD["path"], OUTLINE["path"]]
    assert res["reason"] == "exported" and any(x["code"] == "ending_card_none" and "agent_unavailable" in x["detail"] for x in res["warnings"])


def test_a_card_job_that_ends_well_leaves_no_warning(tmp_path):
    t = Scripted(PID, [made_state([CARD, OUTLINE]), made_state([OUTLINE]), exported()],
                 posts={CARD["path"]: Reply(200, {"job_id": "j1"}), OUTLINE["path"]: Reply(200, {})}, jobs={JOB: [{"state": "done", "progress": 1.0}]})
    res, _, _ = run_loop(tmp_path, t)
    assert res["reason"] == "exported" and not [x for x in res.get("warnings") or [] if x["code"] == "ending_card_none"]
    assert reasons.JOB_KIND_VI["ending_card"]


# ------------------------------------------------------------------------------------------------------------------- through the app
@pytest.fixture
def saytwice_fake_writer(monkeypatch):
    # the synthetic writer repeats filler: the repetition checks have their own tests (as in test_run_api.py)
    from bti.script import validate, generate
    monkeypatch.setattr(validate, "repetition_issues", lambda *args: [])
    monkeypatch.setattr(validate, "ground_repetition_issues", lambda *args: [])
    monkeypatch.setattr(generate, "repetition_repairs", lambda *args: {})


@pytest.fixture
def painted_world(client, world, tmp_path, monkeypatch):
    """The fixture project at its start, made from its painting of the library (the card applies); its cards in this test's folder."""
    monkeypatch.setenv(EC.ENV_DIR, str(tmp_path / "cards"))
    world.build("new")
    f = client.root / PID / "project.json"
    pj = json.loads(f.read_text(encoding="utf-8"))
    pj["artwork_key"] = "eyck-the-arnolfini-portrait"
    f.write_text(json.dumps(pj), encoding="utf-8")

    # With the source texts installed, the run can reach picks after the card.
    # Give the real selection action an offline Commons result and download.
    source_id = "File:Jan van Eyck - The Arnolfini Portrait.jpg"
    card = {"source_id": source_id, "title": "The Arnolfini Portrait", "kind": "image",
            "author": "Jan Van Eyck", "width": 2400, "height": 3200}
    monkeypatch.setitem(media_api._SOURCES, "commons", SimpleNamespace(search=lambda *a, **k: [card]))

    def import_candidate(pdir, source, sid, *, require_root):
        assert (source, sid, require_root) == ("commons", source_id, True)
        image = pdir / "media" / "arnolfini.png"
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(png_bytes(1920, 2560))
        return {"asset_key": "MAIN", "asset": {"file": "media/arnolfini.png", "title": card["title"],
                "kind": "image", "width": 1920, "height": 2560, "credit": {"source": "commons", "licence": "PD"}}}

    monkeypatch.setattr(media_api, "import_candidate", import_candidate)

    # This fixture has an outline/narration agent. The separate pictures agent
    # is unavailable here and has its own full-run fixture in test_run_joined.
    agents = tmp_path / "agents.json"
    configured = json.loads(agents.read_text(encoding="utf-8"))
    configured["picks"] = "no-picks-agent"
    agents.write_text(json.dumps(configured), encoding="utf-8")
    mock_mod.clear_canned()
    yield world
    mock_mod.clear_canned()


def test_the_run_makes_the_card_before_the_outline(client, painted_world, saytwice_fake_writer):
    st = state(client)
    assert st["ending_card"]["state"] == "none" and next(a for a in st["next_actions"] if a["advances"])["id"] == "ending_card.generate"
    set_auto(client, enabled=True)
    _, run = run_to_end(client)
    # Check the order through narration generation even when the run advances to picks.
    assert actions_of(run)[:4] == ["ending_card.generate", "outline.generate", "outline.approve", "narration.generate"]
    assert all(s["ok"] for s in run["steps"]), run["steps"]
    assert not [x for x in run["result"].get("warnings") or [] if x["code"] == "ending_card_none"]
    outline = client.get(P + "/outline").json()["outline"]
    assert outline["source"]["ending_card"]["brief_sha"]                                         # the outline was planned with the card
    assert state(client)["ending_card"]["state"] == "current"


def test_a_card_that_cannot_be_made_never_stops_the_run(client, painted_world, saytwice_fake_writer):
    mock_mod.set_canned(["not a card", "still not a card"])                                      # the card's two answers: refused twice
    set_auto(client, enabled=True)
    _, run = run_to_end(client)
    assert actions_of(run)[:4] == ["ending_card.generate", "outline.generate", "outline.approve", "narration.generate"]       # the run went on (see above)
    assert run["steps"][0]["job_state"] == "error" and "without one" in run["steps"][0]["note"]
    assert any(x["code"] == "ending_card_none" for x in run["result"]["warnings"])
    assert state(client)["ending_card"]["state"] == "failed"
    assert "ending_card" not in client.get(P + "/outline").json()["outline"]["source"]
