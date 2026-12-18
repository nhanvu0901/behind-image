"""`bti research` against the app in the test process (fakes only: no web, no model)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
from cli_helpers import AppTransport, run_bti  # noqa: E402
from test_research_api import api, wait_done  # noqa: E402,F401
from test_research_job import FakeSession, lib, look_ok, make_env, manager, skills  # noqa: E402,F401

from bti.cli import exitcodes as X  # noqa: E402
from bti.library.research import store  # noqa: E402

START = ("research", "start", "--title", "The Painting", "--painter", "Jan Painter", "--year", "1834", "--museum", "Museum")


def test_start_without_yes_cost_asks_a_person_and_sends_nothing(api):
    t = AppTransport(api)
    r = run_bti(t, *START)
    assert r.code == X.PERSON and "cost_not_confirmed" in r.err and t.log == []


def test_start_wait_accept_by_the_agent_that_started_it(api):
    t = AppTransport(api)
    r = run_bti(t, *START, "--yes-cost", "--wait", "--interval", "0", "--actor", "agent:claude-opus-5-5", "--json")
    assert r.code == X.DONE, r
    rid = r.json["run"]["id"]
    assert r.json["run"]["status"] == "ready"
    assert t.log[0][2]["actor"] == "agent:claude-opus-5-5" and t.log[0][2]["confirm_paid"] is True
    r = run_bti(t, "research", "list", "--status", "ready")
    assert r.code == 0 and rid in r.out
    r = run_bti(t, "research", "text", rid)
    assert r.code == 0 and "## 1. THE WORK" in r.out
    r = run_bti(t, "research", "show", rid, "--actor", "agent:claude-opus-5-5")
    assert r.code == 0 and "/accept" in r.out
    r = run_bti(t, "research", "accept", rid, "--actor", "agent:claude-opus-5-5")
    assert r.code == 0 and "in the library as" in r.out
    assert store.load(rid)["status"] == "accepted"


def test_a_cli_actor_cannot_accept_a_run_of_the_page(api):
    rid = api.post("/api/library/research", json={"title": "The Painting", "painter": "Jan Painter", "confirm_paid": True}).json()["run"]["id"]
    wait_done(api, rid)
    r = run_bti(AppTransport(api), "research", "accept", rid)
    assert r.code == X.PERSON and "gate_needs_human" in r.err


def test_nudity_ends_the_wait_with_a_person_needed(api, skills):
    sess = FakeSession(look=lambda root, ctx: look_ok(root, ctx, nude="yes"))
    env = make_env(skills, api.you, sess)
    env.cfg["stop_on_nudity"] = True
    api.app.state.research_env = lambda: env
    r = run_bti(AppTransport(api), *START, "--yes-cost", "--wait", "--interval", "0")
    assert r.code == X.PERSON and "research_nudity" in r.err
    rid = store.all_runs()[0]["id"]
    r = run_bti(AppTransport(api), "research", "cancel", rid)
    assert r.code == 0 and "cancelled" in r.out


def test_rerun_needs_from_and_yes_cost_and_a_bad_id_is_usage(api):
    rid = api.post("/api/library/research", json={"title": "The Painting", "painter": "Jan Painter", "confirm_paid": True}).json()["run"]["id"]
    wait_done(api, rid)
    t = AppTransport(api)
    assert run_bti(t, "research", "rerun", rid, "--yes-cost").code == X.USAGE
    assert run_bti(t, "research", "rerun", rid, "--from", "write").code == X.PERSON
    r = run_bti(t, "research", "rerun", rid, "--from", "write", "--yes-cost", "--wait", "--interval", "0")
    assert r.code == 0, r
    assert run_bti(t, "research", "show", "not-an-id").code == X.USAGE
    r = run_bti(t, "research", "reject", rid, "--why", "too thin")
    assert r.code == 0 and store.load(rid)["rejected"]["why"] == "too thin"
    r = run_bti(t, "research", "show", "nope--run-20260101-1")
    assert r.code == X.REFUSED and "research_not_found" in r.err
