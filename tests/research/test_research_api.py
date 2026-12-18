"""The HTTP API of the web research (`/api/library/research`) on the real app, with the fakes of test_research_job: a fake You.com
client, a fake session, stand-in instruction files, a temporary library. Nothing reaches the web or a model."""
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_research_job import FakeSession, lib, make_env, manager, skills, you_full  # noqa: E402,F401

from bti.editor.app import create_app  # noqa: E402
from bti.editor import hints  # noqa: E402
from bti.library.research import store  # noqa: E402

BODY = {"title": "The Painting", "painter": "Jan Painter", "year": "1834", "museum": "Museum", "confirm_paid": True}


@pytest.fixture
def api(lib, skills, manager, tmp_path):
    you, sess = you_full(), FakeSession()
    app = create_app(projects_root=tmp_path / "projects", engine_module=None, media_module=None)
    app.state.research_env = lambda: make_env(skills, you, sess)
    app.state.research_manager = manager
    app.state.research_rebuild = False
    with TestClient(app) as c:
        c.you, c.sess, c.manager = you, sess, manager
        yield c


def wait_done(c, rid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        run = c.get(f"/api/library/research/{rid}").json()["run"]
        if run["status"] not in ("running", "rerun"):
            return run
        time.sleep(0.1)
    raise AssertionError("the run did not finish")


def test_start_needs_confirm_paid_and_says_the_cost(api):
    r = api.post("/api/library/research", json={**BODY, "confirm_paid": False})
    assert r.status_code == 422 and r.json()["code"] == "confirm_required"
    assert r.json()["estimate"]["cap_usd"] > 0 and r.json()["fix"]
    assert store.all_runs() == [] and api.you.calls == []


def test_a_run_through_the_api_to_the_library(api):
    r = api.post("/api/library/research", json={**BODY, "actor": "agent:claude-opus-5-5"})
    assert r.status_code == 200, r.text
    rid = r.json()["run"]["id"]
    assert r.json()["job"]["kind"] == "research"
    run = wait_done(api, rid)
    assert run["status"] == "ready"
    full = api.get(f"/api/library/research/{rid}", params={"actor": "agent:claude-opus-5-5"}).json()
    ids = [a["id"] for a in full["next_actions"]]
    assert ids[0] == "research.accept" and full["next_actions"][0]["ready"]
    assert "## 2. WHAT IS ON THE PICTURE" in api.get(f"/api/library/research/{rid}/text").text
    assert api.get(f"/api/library/research/{rid}/text", params={"which": "draft"}).status_code == 200
    pages = api.get(f"/api/library/research/{rid}/pages").json()["pages"]
    assert pages and api.get(f"/api/library/research/{rid}/pages/{pages[0]['id']}").json()["paragraphs"]
    assert api.get(f"/api/library/research/{rid}/pages/P99").json()["code"] == "research_page_not_found"
    small = api.get(f"/api/library/research/{rid}/picture", params={"w": 240})
    assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"
    assert api.get(f"/api/library/research/{rid}/picture", params={"w": 7}).status_code == 422
    rows = api.get("/api/library/research", params={"status": "ready"}).json()["runs"]
    assert [x["id"] for x in rows] == [rid]
    acc = api.post(f"/api/library/research/{rid}/accept", json={"actor": "agent:claude-opus-5-5"})
    assert acc.status_code == 200, acc.text
    assert acc.json()["run"]["status"] == "accepted" and acc.json()["entry"]["run"] == rid
    assert api.get("/api/library/artworks").status_code == 200
    again = api.post("/api/library/research", json=BODY)
    assert again.status_code == 200, again.text        # a research-only painting may be researched again (a new run replaces it once accepted)
    wait_done(api, again.json()["run"]["id"])


def test_a_run_started_on_the_page_is_accepted_only_by_the_owner(api):
    rid = api.post("/api/library/research", json=BODY).json()["run"]["id"]
    wait_done(api, rid)
    full = api.get(f"/api/library/research/{rid}", params={"actor": "agent:x"}).json()
    assert full["next_actions"][0]["needs"] == ["owner"] and full["next_actions"][0]["gate"] == "research_accept"
    r = api.post(f"/api/library/research/{rid}/accept", json={"actor": "agent:x"})
    assert r.status_code == 403 and r.json()["code"] == "gate_needs_human"
    r = api.post(f"/api/library/research/{rid}/accept", json={"actor": "cli:terminal"})
    assert r.status_code == 403
    assert api.post(f"/api/library/research/{rid}/accept", json={}).json()["run"]["status"] == "accepted"
    r = api.post(f"/api/library/research/{rid}/accept", json={})
    assert r.status_code == 409 and r.json()["code"] == "research_not_ready"


def test_one_open_run_per_painting_and_a_book_painting_needs_its_key(api, monkeypatch):
    rid = api.post("/api/library/research", json=BODY).json()["run"]["id"]
    wait_done(api, rid)
    r = api.post("/api/library/research", json=BODY)
    assert r.status_code == 409 and r.json()["code"] == "research_exists" and r.json()["run"] == rid
    from bti.library.research import entry
    monkeypatch.setattr(entry, "find_in_library", lambda *a, **k: "painter-the-painting")
    monkeypatch.setattr(entry, "is_research_only", lambda art: False)
    r = api.post("/api/library/research", json={**BODY, "title": "Another"})
    assert r.status_code == 409 and r.json()["code"] == "already_in_library" and r.json()["artwork_key"] == "painter-the-painting"
    r = api.post("/api/library/research", json={**BODY, "artwork_key": "no-such-painting"})
    assert r.status_code == 404 and r.json()["code"] == "artwork_not_found"


def test_web_off_and_no_key_refuse_before_a_run_is_made(api, skills, monkeypatch, tmp_path):
    you, sess = you_full(), FakeSession()
    api.app.state.research_env = lambda: make_env(skills, you, sess, switch=lambda: False)
    r = api.post("/api/library/research", json=BODY)
    assert r.status_code == 409 and r.json()["code"] == "web_off" and r.json()["fix"] == hints.HINTS["web_off"]["fix"]
    api.app.state.research_env = lambda: make_env(skills, None, sess)
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.delenv("YDC_API_KEY", raising=False)
    monkeypatch.setenv("BTI_ENV_FILE", str(tmp_path / "missing.env"))
    r = api.post("/api/library/research", json=BODY)
    assert r.status_code == 409 and r.json()["code"] == "web_no_key"
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    assert api.post("/api/library/research", json=BODY).json()["code"] == "real_models_off"
    assert store.all_runs() == []


def test_web_key_in_env_file_allows_a_run(api, skills, monkeypatch, tmp_path):
    from bti.media import youcom

    env_file = tmp_path / "research.env"
    env_file.write_text("YDC_API_KEY=test-research-key\n")
    monkeypatch.setenv("BTI_ENV_FILE", str(env_file))
    monkeypatch.delenv("YDC_API_KEY", raising=False)
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    api.app.state.research_env = lambda: make_env(skills, None, api.sess)

    def fake_client(*, api_key, timeout):
        assert api_key == "test-research-key"
        assert timeout == 180
        return api.you

    monkeypatch.setattr(youcom, "YouComClient", fake_client)
    r = api.post("/api/library/research", json=BODY)
    assert r.status_code == 200, r.text
    run = wait_done(api, r.json()["run"]["id"])
    assert run["status"] == "ready"
    assert api.you.calls
    assert "test-research-key" not in r.text
    assert "test-research-key" not in str(run)


def test_bad_fields(api):
    r = api.post("/api/library/research", json={**BODY, "title": ""})
    assert r.status_code == 422 and r.json()["fields"][0]["path"] == "title"
    r = api.post("/api/library/research", json={**BODY, "actor": "robot"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_field"
    assert api.get("/api/library/research", params={"status": "nope"}).status_code == 422
    assert api.get("/api/library/research/nope--run-20260101-1").json()["code"] == "research_not_found"
    assert api.get("/api/library/research/../../etc").status_code == 404


def test_nudity_question_is_the_owners_and_cancel(api, skills):
    from test_research_job import look_ok
    sess = FakeSession(look=lambda root, ctx: look_ok(root, ctx, nude="yes"))
    env = make_env(skills, api.you, sess)
    env.cfg["stop_on_nudity"] = True
    api.app.state.research_env = lambda: env
    rid = api.post("/api/library/research", json={**BODY, "actor": "agent:a"}).json()["run"]["id"]
    run = wait_done(api, rid)
    assert run["status"] == "needs_owner" and run["question"]["kind"] == "nudity"
    r = api.post(f"/api/library/research/{rid}/continue", json={"answer": "continue", "actor": "agent:a"})
    assert r.status_code == 403 and r.json()["gate"] == "research_owner_answer"
    assert api.post(f"/api/library/research/{rid}/continue", json={"answer": "maybe"}).status_code == 422
    out = api.post(f"/api/library/research/{rid}/cancel", json={}).json()
    assert out["run"]["status"] == "cancelled"
    assert api.post(f"/api/library/research/{rid}/continue", json={"answer": "stop"}).json()["code"] == "research_no_question"


def test_rerun_from_write_and_reject(api):
    rid = api.post("/api/library/research", json=BODY).json()["run"]["id"]
    wait_done(api, rid)
    r = api.post(f"/api/library/research/{rid}/rerun", json={"from": "write"})
    assert r.status_code == 422 and r.json()["code"] == "confirm_required"
    assert api.post(f"/api/library/research/{rid}/rerun", json={"from": "nowhere", "confirm_paid": True}).status_code == 422
    r = api.post(f"/api/library/research/{rid}/rerun", json={"from": "write", "note": "shorter", "confirm_paid": True})
    assert r.status_code == 200, r.text
    run = wait_done(api, rid)
    assert run["status"] == "ready" and run["note"] == "shorter"
    out = api.post(f"/api/library/research/{rid}/reject", json={"why": "not good"}).json()
    assert out["run"]["status"] == "rejected" and out["next_actions"] == []
    r = api.post(f"/api/library/research/{rid}/rerun", json={"from": "write", "confirm_paid": True})
    assert r.status_code == 409 and r.json()["code"] == "research_final"


def test_every_research_code_has_a_hint():
    for code in ("web_off", "web_no_key", "research_budget", "spend_cap", "already_in_library", "research_exists", "not_enough_material",
                 "research_not_ready", "research_not_found", "research_page_not_found", "research_no_text", "research_no_question",
                 "research_final", "research_prompt_missing", "research_no_picture", "research_picture_not_whole",
                 "research_picture_download", "research_no_output", "research_tampered", "research_nudity", "interrupted", "busy",
                 "confirm_required", "gate_needs_human", "real_models_off"):
        assert code in hints.HINTS, code


def test_three_researches_can_start_and_fourth_waits(api, monkeypatch):
    from threading import Event
    from bti.library.research import passes

    release = {str(n): Event() for n in range(4)}
    entered = {str(n): Event() for n in range(4)}

    def look(run, env, ctx):
        title = run["identity"]["title"]
        entered[title].set()
        assert release[title].wait(10)
        raise passes.Stop("not_enough_material", "not_enough_material", "test")

    monkeypatch.setitem(passes.RUNNERS, "look", look)
    started = []
    try:
        for n in range(3):
            response = api.post("/api/library/research", json={**BODY, "title": str(n)})
            assert response.status_code == 200, response.text
            started.append(response.json())
            assert entered[str(n)].wait(5)
        response = api.post("/api/library/research", json={**BODY, "title": "3"})
        assert response.status_code == 409 and response.json()["code"] == "busy"
        assert len(store.all_runs()) == 3
        for item in started:
            detail = api.get(f"/api/library/research/{item['run']['id']}").json()["run"]
            assert detail["job"]["id"] == item["job"]["id"]
        assert len(api.get("/api/library/research?status=running").json()["runs"]) == 3
        release["0"].set()
        assert api.manager.wait(started[0]["job"], 5)["state"] == "done"
        response = api.post("/api/library/research", json={**BODY, "title": "3"})
        assert response.status_code == 200, response.text
        started.append(response.json())
        assert entered["3"].wait(5)
        rid = started[1]["run"]["id"]
        assert api.post(f"/api/library/research/{rid}/cancel", json={}).json()["run"]["status"] == "cancelled"
        release["1"].set()
        assert api.manager.wait(started[1]["job"], 5)["state"] == "cancelled"
        assert store.load(rid)["status"] == "cancelled"
        assert api.get(f"/api/library/research/{started[2]['run']['id']}").json()["run"]["status"] == "running"
    finally:
        for event in release.values():
            event.set()
        for item in started:
            api.manager.wait(item["job"], 5)
