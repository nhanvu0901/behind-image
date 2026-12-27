"""worker endcard: the ending card of a painting (bti/script/endcard.py, endcard_job.py) with the mock model only: the card job (a good card, ids refused then
asked again, a card refused twice), where it is kept and when it is stale, the outline job that makes it first or waits for it and never stops for it, the blocks
the outline and the two last chapters of the narration receive, the two checks of the close, the routes, the state answer and the card started when a project
is made. No real model is called."""
import hashlib
import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bti.script import endcard as EC
from bti.script import endcard_job as EJ
from bti.script import generate, store, validate
from bti.script.brief import build_brief, render_brief
from bti.script.prompting import RETRY_MARK, build_prompt
from bti.script.providers import mock as mock_mod
from bti.script.runner import ScriptJobs
from script_helpers import make_narration, make_outline

MOCK = {"id": "mock", "provider": "mock", "model": "mock", "key_env": None}
KEY = "test-painting"
MOCK_CHOICES = {"default": "gem", "agents": [{"id": "gem", "label": "Gemini giả", "model": "mock"}],
                "steps": {"script": ["script.outline", "script.narration"], "ending_card": ["ending_card"]}, "step_defaults": {"ending_card": "gem"}}


@pytest.fixture(autouse=True)
def _cards(tmp_path, monkeypatch):
    """The cards of this test in its own folder; the mock agent for the card's step."""
    monkeypatch.setenv(EC.ENV_DIR, str(tmp_path / "cards"))
    f = tmp_path / "choices.json"
    f.write_text(json.dumps(MOCK_CHOICES), encoding="utf-8")
    monkeypatch.setenv("BTI_AGENT_CHOICES_FILE", str(f))
    (tmp_path / "settings.json").write_text(json.dumps({"agent": "gem"}), encoding="utf-8")         # the machine's default agent: the mock (the outline's too)
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    mock_mod.clear_canned()
    yield
    mock_mod.clear_canned()


def paint(d: Path, key: str = KEY) -> Path:
    pj = json.loads((d / "project.json").read_text(encoding="utf-8"))
    pj["artwork_key"] = key
    (d / "project.json").write_text(json.dumps(pj), encoding="utf-8")
    return d


@pytest.fixture()
def painted(tproj):
    return paint(tproj)


def wait(job, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if job.state in ("done", "error", "cancelled"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job still {job.state}")


def card_job(d, jobs=None, **kw):
    jobs = jobs or ScriptJobs()
    return wait(jobs.start(EC.JOB_KIND, d.name, "mock", lambda j: EJ.run_card(j, d, MOCK, **kw)))


def outline_job(d, jobs=None, make_card=True):
    jobs = jobs or ScriptJobs()
    return wait(jobs.start("outline", d.name, "mock", lambda j: generate.run_outline(j, d, MOCK, make_card=make_card), allow=(EC.JOB_KIND,)))


def kinds_of_calls():
    return ["card" if mock_mod.CARD_MARK in c["user"][:2000] else "outline" if c["user"].startswith("PHASE: outline") else "script" for c in mock_mod.CALLS]


def card_answer(d, **change) -> str:
    """The mock's good card for this project, as JSON text, with `change` applied to its first question."""
    text = mock_mod._mock_card(EC.build_prompt(build_brief(d)))
    card = json.loads(text.strip("`").removeprefix("json"))
    card["questions"][0].update(change)
    return json.dumps(card)


# ------------------------------------------------------------------------------------------------------------------- the card job
def test_a_good_card_is_kept_per_painting_with_the_hash_of_its_brief(painted, tmp_path):
    j = card_job(painted)
    assert j.state == "done", j.error
    brief = build_brief(painted)
    f = tmp_path / "cards" / f"{KEY}.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert doc["schema"] == EC.SCHEMA and doc["artwork_key"] == KEY and len(doc["cards"]) == 1
    entry = doc["cards"][0]
    assert entry["brief_sha"] == EC.brief_sha(brief) and entry["model"] == "mock" and entry["project"] == painted.name
    assert len(entry["card"]["questions"]) == 2 and entry["card"]["do_not_use"]
    assert all(q["material"] for q in entry["card"]["questions"])
    opening, no_turn = entry["card"]["questions"]
    assert opening["first_sight"] and opening["opening"]["kind"] in EC.OPENING_KINDS[:-1]
    assert opening["opening"]["fact"] and set(opening["opening"]["paragraphs"]) <= set(brief["paragraph_ids"])
    assert opening["opening"]["paragraphs"] and no_turn["first_sight"]
    assert no_turn["opening"] == {"kind": "none", "fact": "", "paragraphs": []}
    assert not entry["warnings"]
    st = EC.state_of(painted)
    assert st["state"] == "current" and st["questions"] == [q["question"] for q in entry["card"]["questions"]]
    assert j.result["questions"] == 2 and j.chapters[0]["id"] == EJ.ROW and j.chapters[0]["state"] == "done"
    # the prompt is prompts/ending_card.md with the SAME source block as the outline's (the same paragraph ids)
    user = mock_mod.CALLS[-1]["user"]
    assert render_brief(brief) in user and "{{" not in user and "ANSWER WITH ONE JSON OBJECT" in user
    assert "[PAY-01]" in user and "[PAY-01]" in build_prompt("outline", painted, ending_card=None)["user"]


def test_unknown_paragraph_ids_are_refused_and_asked_again_once(painted):
    bad = card_answer(painted, answer_paragraphs=["PAY-99"])
    mock_mod.set_canned([bad, card_answer(painted)])
    j = card_job(painted)
    assert j.state == "done", j.error
    assert len(mock_mod.CALLS) == 2 and RETRY_MARK in mock_mod.CALLS[1]["user"] and "PAY-99" in mock_mod.CALLS[1]["user"]
    assert j.chapters[0]["attempts"] == 2
    assert EC.state_of(painted)["state"] == "current"


def test_a_card_refused_twice_is_recorded_and_the_outline_goes_on_without_one(painted):
    mock_mod.set_canned(["no json here", card_answer(painted, ending="far too short")])
    j = card_job(painted)
    assert j.state == "error" and j.error_kind == "validation"
    st = EC.state_of(painted)
    assert st["state"] == "failed" and "words" in st["failure"]["error"]
    raw = json.loads((Path(EC.cards_dir(painted)) / f"{KEY}.json").read_text(encoding="utf-8"))
    assert raw["failures"][0]["answer"].startswith("{")                                   # the last answer is kept for the owner
    mock_mod.CALLS.clear()
    o = outline_job(painted)
    assert o.state == "done", o.error
    assert kinds_of_calls() == ["outline"]                                                  # these sources were refused: no second card call
    assert o.result["warnings"][0]["code"] == "ending_card_failed" and "không có thẻ kết" in o.chapters[-1]["message"]
    assert "ENDING CARD (made from" not in mock_mod.CALLS[0]["user"] and "ending_card" not in store.load_outline(painted).source


@pytest.mark.parametrize("change, problem", [
    ({"questions": []}, "1 to 2 questions"),
    ({"questions": "x"}, "must be a list"),
    ({"do_not_use": [{"paragraphs": ["ZZZ-01"], "why": "x"}]}, "ZZZ-01"),
])
def test_the_checks_of_a_card(painted, change, problem):
    card = json.loads(card_answer(painted))
    card.update(change)
    r = EC.parse_card(json.dumps(card), set(build_brief(painted)["paragraph_ids"]))
    assert r.card is None and any(problem in p for p in r.problems), r.problems


def test_three_questions_and_a_view_with_a_bad_id_are_refused(painted):
    ids = set(build_brief(painted)["paragraph_ids"])
    card = json.loads(card_answer(painted))
    card["questions"].append(card["questions"][0])
    assert any("1 to 2" in p for p in EC.parse_card(json.dumps(card), ids).problems)
    view = card_answer(painted, view={"text": "v", "paragraphs": ["PAY-77"]}, follows="PAY-78 and why")
    probs = EC.parse_card(view, ids).problems
    assert any("PAY-77" in p and "PAY-78" in p for p in probs)
    ok = EC.parse_card(card_answer(painted, same_subject="no: the last sentence is about the varnish", kind="how"), ids)
    assert ok.card is not None and {w["code"] for w in ok.warnings} >= {"card_close_off_subject", "card_kind_unknown"}


@pytest.mark.parametrize(("words", "valid"), [(49, False), (50, True), (160, True), (161, False)])
def test_card_ending_length_range(painted, words, valid):
    ids = set(build_brief(painted)["paragraph_ids"])
    result = EC.parse_card(card_answer(painted, ending=" ".join(["word"] * words) + "."), ids)
    assert (result.card is not None) == valid
    if not valid:
        assert any(f"{words} words" in problem for problem in result.problems)


def test_a_change_of_the_sources_makes_the_card_stale_and_the_outline_makes_it_again(painted):
    assert card_job(painted).state == "done"
    assert EC.current(painted) is not None
    src = painted / "source" / "payne_gae_001.txt"
    src.write_text(src.read_text(encoding="utf-8") + "\nA corrected paragraph about the mirror.\n", encoding="utf-8")
    st = EC.state_of(painted)
    assert st["state"] == "stale" and EC.current(painted) is None
    mock_mod.CALLS.clear()
    o = outline_job(painted)
    assert o.state == "done" and kinds_of_calls() == ["card", "outline"]
    doc, _ = EC.read_doc(KEY, painted)
    assert len(doc["cards"]) == 2 and doc["cards"][0]["brief_sha"] == EC.brief_sha(build_brief(painted))     # the older card of the older sources is kept
    assert EC.state_of(painted)["state"] == "current"


def test_two_projects_of_one_painting_share_the_card(painted, tmp_path):
    assert card_job(painted).state == "done"
    other = tmp_path / "t2"
    import shutil
    shutil.copytree(painted, other)
    pj = json.loads((other / "project.json").read_text(encoding="utf-8"))
    pj["id"] = "t2"
    (other / "project.json").write_text(json.dumps(pj), encoding="utf-8")
    assert EC.state_of(other)["state"] == "current"
    mock_mod.CALLS.clear()
    assert outline_job(other).state == "done" and kinds_of_calls() == ["outline"]


# ------------------------------------------------------------------------------------------------------------------- the outline
def test_the_outline_job_makes_the_card_first_and_gets_it_after_the_sources(painted):
    j = outline_job(painted)
    assert j.state == "done", j.error
    assert kinds_of_calls() == ["card", "outline"]
    assert [c["id"] for c in j.chapters] == [EJ.ROW, "outline"] and all(c["state"] == "done" for c in j.chapters)
    user = mock_mod.CALLS[1]["user"]
    block = user.index("ENDING CARD (made from")
    assert user.rindex("=== SOURCE") < block < user.index("THE JOB")                       # after the sources, before the instructions
    card = EC.current(painted)
    q = card["questions"][0]
    assert q["question"] in user and q["answer_thing"] in user and q["close_view"]["text"] in user and q["close_look"] in user and q["ending"] in user
    assert (f"- The close: the picture holds {q['close_subject']} as a whole ({q['close_look']}); the words turn back and say what the work comes to, never what is seen. The last sentence of the video is this view: "
            f"{q['close_view']['text']} ({', '.join(q['close_view']['paragraphs'])})") in user
    assert "DO NOT USE IN THE ANSWER OR CLOSING" in user and card["do_not_use"][0]["paragraphs"][0] in user
    o = store.load_outline(painted)
    assert o.source["ending_card"]["brief_sha"] == EC.brief_sha(build_brief(painted))
    assert "có thẻ kết" in j.chapters[-1]["message"] and "warnings" not in j.result
    # the copied prompt is the same text
    assert "ENDING CARD (made from" in build_prompt("outline", painted)["user"]


def test_a_project_not_made_from_a_painting_has_no_card_and_its_outline_is_unchanged(tproj):
    j = outline_job(tproj)
    assert j.state == "done" and kinds_of_calls() == ["outline"] and [c["id"] for c in j.chapters] == ["outline"]
    assert "warnings" not in j.result and "ENDING CARD (made from" not in mock_mod.CALLS[0]["user"]
    assert EC.state_of(tproj) is None and EC.current(tproj) is None


def test_an_agent_that_cannot_run_never_stops_the_outline(painted, monkeypatch):
    monkeypatch.setattr(EJ, "resolve_spec", lambda pdir: (None, {"id": "x"}, "Claude Code chưa đăng nhập"))
    j = outline_job(painted)
    assert j.state == "done" and kinds_of_calls() == ["outline"]
    assert j.result["warnings"][0]["code"] == "ending_card_agent_unavailable"
    assert EC.state_of(painted)["state"] == "none"                                         # nothing was learnt about the card: no refusal is recorded


def test_a_failed_card_call_never_stops_the_outline(painted, monkeypatch):
    real = generate.call_model

    def failing(spec, system, user, job, **kw):
        if mock_mod.CARD_MARK in user[:2000]:
            from bti.script.runner import JobError
            raise JobError("timeout", "no answer within 900 seconds")
        return real(spec, system, user, job, **kw)
    monkeypatch.setattr(generate, "call_model", failing)
    j = outline_job(painted)
    assert j.state == "done", j.error
    assert j.chapters[0]["id"] == EJ.ROW and j.chapters[0]["state"] == "failed"
    assert j.result["warnings"][0]["code"] == "ending_card_failed" and "timeout" in j.result["warnings"][0]["message"]
    assert EC.state_of(painted)["state"] == "none"


def test_the_outline_waits_for_a_card_of_the_painting_being_made(painted):
    lock = EC.lock_for(KEY)
    lock.acquire()
    try:
        jobs = ScriptJobs()
        job = jobs.start("outline", painted.name, "mock", lambda j: generate.run_outline(j, painted, MOCK, make_card=True))
        time.sleep(0.6)
        assert job.state == "running" and mock_mod.CALLS == [] and "chờ thẻ kết" in job.chapters[0]["message"]
        r = EC.parse_card(card_answer(painted), set(build_brief(painted)["paragraph_ids"]))
        EC.store(KEY, EC.brief_sha(build_brief(painted)), r.card, painted, model="mock", agent=None, warnings=[])
    finally:
        lock.release()
    wait(job)
    assert job.state == "done" and kinds_of_calls() == ["outline"] and "ENDING CARD (made from" in mock_mod.CALLS[0]["user"]


def test_an_outline_starts_while_the_card_job_runs_but_nothing_else_does(painted):
    jobs = ScriptJobs()
    hold = threading.Event()
    card = jobs.start(EC.JOB_KIND, painted.name, "mock", lambda j: hold.wait(5), exclusive=True)
    try:
        from bti.script.runner import BusyError
        with pytest.raises(BusyError):
            jobs.start("narration", painted.name, "mock", lambda j: None, exclusive=True)
        jobs.start("outline", painted.name, "mock", lambda j: None, exclusive=True, allow=(EC.JOB_KIND,))
    finally:
        hold.set()
        wait(card)


def test_the_outline_warning_when_the_closing_cites_a_paragraph_the_card_rules_out():
    o = make_outline()
    o.chapters[-1].facts = ["f02"]                                                           # f02 rests on PAY-02
    card = {"questions": [], "do_not_use": [{"paragraphs": ["PAY-02"], "why": "a caption of another work"}]}
    issues = [i for i in validate.validate_outline(o, card=card) if i["code"] == "closing_on_do_not_use"]
    assert {(i["chapter"], tuple(i["paragraphs"])) for i in issues} == {("c02", ("PAY-02",)), ("c03", ("PAY-02",))}
    assert all(i["level"] == "warning" and "caption of another work" in i["message"] for i in issues)
    assert not [i for i in validate.validate_outline(o) if i["code"] == "closing_on_do_not_use"]
    assert not [i for i in validate.validate_outline(o, card={"do_not_use": [{"paragraphs": ["PAY-01"], "why": "x"}]}) if i["code"] == "closing_on_do_not_use"]


# ------------------------------------------------------------------------------------------------------------------- the narration
def test_only_the_answer_and_the_closing_chapters_get_the_card(painted):
    assert outline_job(painted).state == "done"
    o = store.load_outline(painted)
    store.approve(painted, "outline", o.rev())
    ans, clo = EC.answer_and_closing(o)
    assert (ans, clo) == (o.chapters[-3].id, o.chapters[-2].id)
    assert o.chapters[-1].role == "outro"
    mock_mod.CALLS.clear()
    j = wait(ScriptJobs().start("narration", painted.name, "mock", lambda job: generate.run_narration(job, painted, MOCK)))
    assert j.state == "done", j.error
    seen = {}
    for c in mock_mod.CALLS:
        if not c["user"].startswith("PHASE: script"):
            continue
        cid = re.search(r"Chapters to write now: ([\w, ]+)", c["user"]).group(1)
        seen.setdefault(cid, set()).add("THE ENDING CARD (for" in c["user"])
    assert seen[ans] == {True} and seen[clo] == {True}
    assert all(v == {False} for k, v in seen.items() if k not in (ans, clo))
    first = next(c["user"] for c in mock_mod.CALLS if f"Chapters to write now: {clo}" in c["user"])
    task = first.split("YOUR TASK", 1)[1]
    assert "ENDING CARD (" not in first.split("YOUR TASK", 1)[0].split("THE APPROVED OUTLINE", 1)[0]       # not in the brief of the narration
    assert f"the closing chapter {clo}" in task and o.thesis in task and "DO NOT USE IN THE ANSWER OR CLOSING" in task
    whole = build_prompt("script", painted, outline=o)["user"]                              # the whole narration (copy prompt): in its task, once
    assert whole.count("THE ENDING CARD (for") == 1 and f"the answer chapter {ans} and the closing chapter {clo}" in whole


def test_the_entry_of_the_thesis_or_the_whole_card_when_matching_is_unsure():
    q1 = {"question": "Who are the two people in the room?", "kind": "who", "ending": "e1", "answer_thing": "the mirror", "view": None, "needs": []}
    q2 = {"question": "Why does the mirror show the painter?", "kind": "why", "ending": "e2", "answer_thing": "the signature", "view": None, "needs": []}
    card = {"questions": [q1, q2], "do_not_use": []}
    entry, score = EC.match_entry(card, "Who are the two people standing in this room?")
    assert entry is q1 and score >= 0.5
    block = EC.render_for_narration(card, "Who are the two people standing in this room?", "c05", "c06")
    assert "The entry of the card for this question:" in block and "e1" in block and "e2" not in block
    unsure = EC.render_for_narration(card, "What does the dog mean?", "c05", "c06")
    assert "The card's entries" in unsure and "e1" in unsure and "e2" in unsure and "What does the dog mean?" in unsure


def test_the_narration_warning_and_its_repair(tproj, monkeypatch):
    o = make_outline(True)
    n = make_narration()
    card = {"questions": [], "do_not_use": [{"paragraphs": ["PAY-01"], "why": "garbled scan"}]}           # f01 rests only on PAY-01
    issues = [i for i in validate.validate_narration(n, o, card=card) if i["code"] == "close_on_do_not_use"]
    assert issues and {i["chapter"] for i in issues} == {"c02", "c03"} and all(i["level"] == "warning" and "garbled scan" in i["message"] for i in issues)
    assert not [i for i in validate.validate_narration(n, o) if i["code"] == "close_on_do_not_use"]
    o.facts[0].sources = ["PAY-01", "HOD-01"]                                                # a fact with another source is not ruled out
    assert not EC.narration_issues(n, o, card)
    from bti.auto_run import checks
    assert "close_on_do_not_use" in checks.TOLERATED["narration"] and "closing_on_do_not_use" in checks.TOLERATED["outline"]


def test_the_narration_job_asks_the_closing_again_when_it_rests_on_a_ruled_out_paragraph(painted, monkeypatch):
    assert outline_job(painted).state == "done"
    o = store.load_outline(painted)
    store.approve(painted, "outline", o.rev())
    clo = EC.answer_and_closing(o)[1]
    monkeypatch.setattr(generate, "repetition_repairs", lambda *a: {})
    monkeypatch.setattr(generate, "voice_issues", lambda *a: [])
    monkeypatch.setattr(EC, "narration_issues", lambda n, outline, card: [{"level": "warning", "code": "close_on_do_not_use", "chapter": clo,
                                                                           "message": "MARK the close rests on a ruled-out paragraph."}] if card else [])
    mock_mod.CALLS.clear()
    j = wait(ScriptJobs().start("narration", painted.name, "mock", lambda job: generate.run_narration(job, painted, MOCK)))
    assert j.state == "done", j.error
    again = [c for c in mock_mod.CALLS if c["retry"] and "MARK the close" in c["user"]]
    assert len(again) == 1 and f"Chapters to write now: {clo}" in again[0]["user"]


# ------------------------------------------------------------------------------------------------------------- routes, state, creation
@pytest.fixture()
def client(tproj):
    from bti.editor.app import create_app
    app = create_app(projects_root=tproj.parent, engine_module=None, media_module=None, output_root=False)
    with TestClient(app) as c:
        yield c


def wait_http(c, jid, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["state"] in ("done", "error", "cancelled"):
            return j
        time.sleep(0.03)
    raise AssertionError(j)


def test_the_routes_and_the_state_answer(client, tproj):
    pid = tproj.name
    assert client.get(f"/api/projects/{pid}/ending-card").json()["state"] == "no_painting"
    r = client.post(f"/api/projects/{pid}/ending-card/generate", json={})
    assert r.status_code == 409 and r.json()["code"] == "ending_card_no_painting" and r.json()["fix"]
    st = client.get(f"/api/projects/{pid}/state").json()
    assert "ending_card" not in st and "ending_card.generate" not in [a["id"] for a in st["next_actions"]]
    paint(tproj)
    st = client.get(f"/api/projects/{pid}/state").json()
    assert st["ending_card"]["state"] == "none"
    acts = [a for a in st["next_actions"] if a["advances"]]
    assert [a["id"] for a in acts][:2] == ["ending_card.generate", "outline.generate"]          # the card before the outline
    a = acts[0]
    assert a["ready"] and a["cost"]["kind"] == "model" and a["agent"]["id"] == "gem" and a["path"] == f"/api/projects/{pid}/ending-card/generate"
    r = client.post(a["path"], json=a["body"])
    assert r.status_code == 200, r.text
    assert wait_http(client, r.json()["job_id"])["state"] == "done"
    got = client.get(f"/api/projects/{pid}/ending-card").json()
    assert got["state"] == "current" and got["card"]["questions"] and got["agent"]["id"] == "gem"
    st = client.get(f"/api/projects/{pid}/state").json()
    card_act = next(x for x in st["next_actions"] if x["id"] == "ending_card.generate")
    assert st["ending_card"]["state"] == "current" and card_act["ready"] and not card_act["advances"]
    from bti.cli.render import card_line
    assert card_line(st).startswith("ending card: current (2 questions")


def test_a_card_refused_does_not_advance_and_the_state_says_so(client, painted):
    mock_mod.set_canned(["x", "y"])
    r = client.post(f"/api/projects/{painted.name}/ending-card/generate", json={})
    j = wait_http(client, r.json()["job_id"])
    assert j["state"] == "error" and j["error_kind"] == "validation"
    st = client.get(f"/api/projects/{painted.name}/state").json()
    assert st["ending_card"]["state"] == "failed"
    act = next(x for x in st["next_actions"] if x["id"] == "ending_card.generate")
    assert act["ready"] and not act["advances"]
    assert next(x for x in st["next_actions"] if x["advances"])["id"] == "outline.generate"


def test_the_outline_route_starts_while_the_card_job_runs_and_uses_its_card(client, painted, monkeypatch):
    real, gate = generate.call_model, threading.Event()

    def slow_card(spec, system, user, job, **kw):                                                  # the card's call waits until the test lets it go
        if mock_mod.CARD_MARK in user[:2000]:
            gate.wait(10)
        return real(spec, system, user, job, **kw)
    monkeypatch.setattr(generate, "call_model", slow_card)
    try:
        r1 = client.post(f"/api/projects/{painted.name}/ending-card/generate", json={})
        assert r1.status_code == 200
        end = time.time() + 10
        while not EC.lock_for(KEY).locked() and time.time() < end:                                # the card job holds the painting's lock
            time.sleep(0.01)
        r2 = client.post(f"/api/projects/{painted.name}/outline/generate", json={})
        assert r2.status_code == 200, r2.text                                                     # not refused as busy: it waits for the card
        assert client.post(f"/api/projects/{painted.name}/narration/generate", json={}).status_code == 409
        st = client.get(f"/api/projects/{painted.name}/state").json()
        assert {j["kind"] for j in st["jobs"]} == {"ending_card", "outline"}
        assert "ending_card.cancel" in [a["id"] for a in st["next_actions"]]
        assert "no_running_job" in next(a for a in st["next_actions"] if a["id"] == "outline.generate")["needs"]
    finally:
        gate.set()
    assert wait_http(client, r1.json()["job_id"])["state"] == "done"
    j2 = wait_http(client, r2.json()["job_id"])
    assert j2["state"] == "done" and kinds_of_calls() == ["card", "outline"]
    assert [c["id"] for c in j2["chapters"]] == ["outline"]                                       # the outline used the card the other job made


def test_a_new_project_of_a_painting_gets_its_card_by_itself(tproj, painted):
    jobs = ScriptJobs()
    EJ.start_auto(jobs, tproj.parent, painted.name).join(10)
    job = next(j for j in jobs._jobs.values() if j.kind == EC.JOB_KIND)
    wait(job)
    assert job.state == "done" and EC.state_of(painted)["state"] == "current"
    EJ.start_auto(jobs, tproj.parent, painted.name).join(10)                                       # a current card: nothing more
    assert sum(1 for j in jobs._jobs.values() if j.kind == EC.JOB_KIND) == 1


def test_no_card_is_started_without_a_painting_or_an_agent(tproj, monkeypatch):
    jobs = ScriptJobs()
    EJ.start_auto(jobs, tproj.parent, tproj.name).join(10)
    paint(tproj)
    monkeypatch.setattr(EJ, "resolve_spec", lambda pdir: (None, {}, "no agent"))
    EJ.start_auto(jobs, tproj.parent, tproj.name).join(10)
    assert not jobs._jobs and mock_mod.CALLS == []


def test_the_library_route_starts_the_card_of_a_new_project(client, tproj, monkeypatch):
    from bti.library import projects as libprojects
    started = []
    monkeypatch.setattr(libprojects, "create_project", lambda *a, **k: {"id": tproj.name})
    monkeypatch.setattr(EJ, "start_auto", lambda jobs, root, pid: started.append((root, pid)))
    r = client.post("/api/library/projects", json={"artwork_key": "x"})
    assert r.status_code == 200 and len(started) == 1
    assert Path(started[0][0]).resolve() == tproj.parent.resolve() and started[0][1] == tproj.name


def test_a_card_that_cannot_be_written_never_stops_the_outline(painted, monkeypatch):
    def broken(*a, **k):
        raise PermissionError("the cards folder cannot be written")
    monkeypatch.setattr(EC, "store", broken)
    j = outline_job(painted)
    assert j.state == "done", j.error
    assert j.result["warnings"][0]["code"] == "ending_card_failed" and "PermissionError" in j.result["warnings"][0]["message"]
    monkeypatch.setattr(EC, "lookup", broken)                                                    # even reading it: the outline goes on
    j = outline_job(painted)
    assert j.state == "done" and j.result["warnings"][0]["code"] == "ending_card_failed"


def test_card_bans_are_scoped_in_prompts_and_outline_checks(painted):
    doc = json.loads(card_answer(painted))
    doc["do_not_use"] = [{"paragraphs": ["PAY-01"], "why": "another work", "scope": "all"},
                         {"paragraphs": ["PAY-02"], "why": "background"}]
    ids = set(build_brief(painted)["paragraph_ids"])
    card = EC.parse_card(json.dumps(doc), ids).card
    assert [row["scope"] for row in card["do_not_use"]] == ["all", "ending"]
    for text in (EC.render_for_outline(card), EC.render_for_narration(card, "Question", "c02", "c03")):
        assert "DO NOT USE ANYWHERE" in text and "DO NOT USE IN THE ANSWER OR CLOSING" in text
        assert text.index("PAY-01: another work") < text.index("DO NOT USE IN THE ANSWER OR CLOSING") < text.index("PAY-02: background")
    outline = make_outline()
    outline.chapters[0].facts = ["f01"]
    outline.chapters[1].facts = ["f02"]
    outline.chapters[-1].facts = ["f02"]
    found = {(i["code"], i["chapter"]) for i in EC.outline_issues(outline, card)}
    assert found == {("fact_on_do_not_use_all", "c01"), ("closing_on_do_not_use", "c02"), ("closing_on_do_not_use", "c03")}
    doc["do_not_use"][0]["scope"] = "body"
    assert EC.parse_card(json.dumps(doc), ids).problems


def test_unscoped_card_is_stale_and_can_be_made_again(painted):
    import hashlib

    brief = build_brief(painted)
    old_sha = hashlib.sha1(render_brief(brief).encode("utf-8")).hexdigest()
    card = json.loads(card_answer(painted))
    EC.store(KEY, old_sha, card, painted, model="mock", agent=None, warnings=[])
    assert EC.state_of(painted)["state"] == "stale"
    assert EC.current(painted, brief) is None and EJ.needs_making(painted)
    assert outline_job(painted).state == "done"
    assert EC.state_of(painted)["state"] == "current"


def test_endcard_prompt_fills_max_sentence_words_and_accepts_short_ending(painted):
    brief = build_brief(painted)
    prompt = EC.build_prompt(brief)
    assert "{{MAX_SENTENCE_WORDS}}" not in prompt
    assert "{{" not in prompt
    doc = json.loads(card_answer(painted))
    short_ending = " ".join(["word"] * 50) + "."
    doc["questions"][0]["ending"] = short_ending
    ids = set(brief["paragraph_ids"])
    res = EC.parse_card(json.dumps(doc), ids)
    assert not res.problems and res.card is not None
    # 49 words is still refused.
    doc["questions"][0]["ending"] = " ".join(["word"] * 49) + "."
    assert EC.parse_card(json.dumps(doc), ids).problems


def test_endcard_narration_checks_answer_chapter_for_do_not_use(painted):
    doc = json.loads(card_answer(painted))
    doc["do_not_use"] = [{"paragraphs": ["PAY-02"], "why": "background", "scope": "ending"}]
    ids = set(build_brief(painted)["paragraph_ids"])
    card = EC.parse_card(json.dumps(doc), ids).card
    o = make_outline()
    n = make_narration()
    n.chapters[1].beats[0].facts = ["f02"]  # c02 is the answer chapter
    n.chapters[2].beats[0].facts = ["f01"]
    issues = EC.narration_issues(n, o, card)
    assert {(i["code"], i["chapter"]) for i in issues} == {("close_on_do_not_use", "c02")}


def test_the_close_of_a_card_is_a_view_of_the_whole_picture_and_a_last_look(painted):
    ids = set(build_brief(painted)["paragraph_ids"])
    r = EC.parse_card(card_answer(painted), ids)
    q = r.card["questions"][0]
    assert q["close_view"]["text"] and q["close_view"]["paragraphs"] and q["close_look"] == "the two of them standing together"
    assert "close_thing" not in q and "close_paragraphs" not in q                       # new cards never carry the old fields
    assert r.card["book_answers"][0]["last_thought"] and r.card["book_answers"][0]["paragraphs"]
    assert not {w["code"] for w in r.warnings} & {"card_close_no_view", "card_close_look_missing", "card_no_book_answers"}
    bad = EC.parse_card(card_answer(painted, close_view={"text": "v", "paragraphs": ["PAY-77"]}), ids)
    assert bad.card is None and any("PAY-77" in p and "question 1 close view" in p for p in bad.problems)   # its ids are cited like the view's
    doc = json.loads(card_answer(painted, close_view=None, close_look=""))
    doc["book_answers"] = []
    kept = EC.parse_card(json.dumps(doc), ids)
    assert kept.card is not None and kept.card["questions"][0]["close_view"] is None    # kept with warnings, never refused
    msgs = {w["code"]: w["message"] for w in kept.warnings}
    assert msgs["card_close_no_view"] == "The ending of question 1 has no view for the close. End on what the work comes to if the sources support it."
    assert msgs["card_close_look_missing"] == "The ending of question 1 does not say what the picture holds during the close."
    assert msgs["card_no_book_answers"] == "The card does not say where each book answers its question."
    del doc["book_answers"]
    assert "card_no_book_answers" in {w["code"] for w in EC.parse_card(json.dumps(doc), ids).warnings}


def test_the_close_line_the_prompts_get_with_and_without_a_view():
    q = {"question": "Who?", "kind": "who", "answer_thing": "the mirror", "view": None, "needs": [], "ending": "e", "close_subject": "the couple",
         "close_view": {"text": "The room keeps a promise.", "paragraphs": ["PAY-02"]}, "close_look": "the two of them standing together"}
    lines = EC._entry_lines(q, "Question")
    assert ("- The close: the picture holds the couple as a whole (the two of them standing together); the words turn back and say what the work comes to, never what is seen. The last sentence of the video is this view: "
            "The room keeps a promise. (PAY-02)") in lines
    q["close_view"] = None
    no_view = "The sources give no closing view. End on what the work comes to if the sources support it."
    assert f"- The close: the picture holds the couple as a whole (the two of them standing together); the words turn back and say what the work comes to, never what is seen. {no_view}" in EC._entry_lines(q, "Question")
    q["close_look"] = ""
    assert f"- The close: the picture holds the couple as a whole; the words turn back and say what the work comes to, never what is seen. {no_view}" in EC._entry_lines(q, "Question")
    old = {"question": "Who?", "close_subject": "the couple", "close_thing": "their hands", "close_paragraphs": ["PAY-02"], "ending": "e"}    # a stored older card
    assert f"- The close: the picture holds the couple as a whole; the words turn back and say what the work comes to, never what is seen. {no_view}" in EC._entry_lines(old, "Question")


def test_a_card_made_before_the_close_view_is_stale_and_made_again(painted):
    brief = build_brief(painted)
    old_sha = hashlib.sha1(("scoped ending card\n" + render_brief(brief)).encode("utf-8")).hexdigest()
    assert EC.brief_sha(brief) != old_sha
    card = json.loads(card_answer(painted))
    for q in card["questions"]:
        q.pop("close_view"), q.pop("close_look")
        q.update(close_thing="their joined hands", close_paragraphs=["PAY-01"])
    EC.store(KEY, old_sha, card, painted, model="mock", agent=None, warnings=[])
    st = EC.state_of(painted)
    assert st["state"] == "stale" and st["questions"]                                       # an older card is read without a crash
    assert EC.render_for_outline(card) and EC.current(painted, brief) is None and EJ.needs_making(painted)


def test_material_keeps_only_known_paragraphs_and_is_only_for_the_outline(painted):
    ids = set(build_brief(painted)["paragraph_ids"])
    known = sorted(ids)[:2]
    parsed = EC.parse_card(card_answer(painted, material=[known[0], "PAY-99", known[1]]), ids)
    assert parsed.card["questions"][0]["material"] == known
    line = "- The paragraphs that help to answer it: " + ", ".join(known)
    assert line in EC.render_for_outline(parsed.card)
    assert line not in EC.render_for_narration(parsed.card, "", "c05", "c06")


def test_card_keeps_first_sight_and_opening_in_both_prompts(painted):
    ids = set(build_brief(painted)["paragraph_ids"])
    data = json.loads(card_answer(painted, first_sight=" Two people stand in a room. ",
                                 opening={"kind": "clash", "fact": " The dates do not fit. ", "paragraphs": ["[PAY-01]"]}))
    data["questions"][1].update(first_sight="The room looks quiet.", opening={"kind": "none", "fact": "", "paragraphs": []})
    result = EC.parse_card(json.dumps(data), ids)
    assert not result.problems and not result.warnings
    q = result.card["questions"][0]
    assert q["first_sight"] == "Two people stand in a room."
    assert q["opening"] == {"kind": "clash", "fact": "The dates do not fit.", "paragraphs": ["PAY-01"]}
    opening_lines = ["- What a viewer sees at first: Two people stand in a room.",
                     "- The fact that opens the video (clash): The dates do not fit. (PAY-01)"]
    assert EC._entry_lines(q, "Question")[1:3] == opening_lines
    for prompt in (EC.render_for_outline(result.card),
                   EC.render_for_narration(result.card, q["question"], "c05", "c06")):
        assert all(line in prompt for line in opening_lines)
    assert "- The fact that opens the video: none in the sources; the cold open has no turn" in EC.render_for_outline(result.card)


@pytest.mark.parametrize(("change", "code"), [
    ({"first_sight": "  "}, "card_first_sight_missing"),
    ({"opening": {"kind": "odd", "fact": "The dates differ.", "paragraphs": ["PAY-01"]}}, "card_opening_kind_unknown"),
    ({"opening": {"kind": "none", "fact": "The dates differ.", "paragraphs": []}}, "card_opening_none_has_fact"),
    ({"opening": {"kind": "clash", "fact": "", "paragraphs": ["PAY-01"]}}, "card_opening_missing_evidence"),
    ({"opening": {"kind": "hidden", "fact": "The glass is convex.", "paragraphs": []}}, "card_opening_missing_evidence"),
    ({"opening": {"kind": "unknown", "fact": "No record gives a name.", "paragraphs": ["PAY-99"]}}, "card_opening_unknown_paragraph"),
    ({"answer_thing": "the mirror", "opening": {"kind": "hidden", "fact": "A Mirror!", "paragraphs": ["PAY-01"]}}, "card_opening_is_answer"),
])
def test_card_opening_problems_are_warnings(painted, change, code):
    ids = set(build_brief(painted)["paragraph_ids"])
    data = json.loads(card_answer(painted, first_sight="Two people stand in a room.",
                                 opening={"kind": "none", "fact": "", "paragraphs": []}))
    data["questions"][0].update(change)
    result = EC.parse_card(json.dumps(data), ids)
    assert result.card and not result.problems
    assert any(w["code"] == code and w["question"] == 1 for w in result.warnings)
    if code == "card_opening_unknown_paragraph":
        assert result.card["questions"][0]["opening"]["paragraphs"] == []


def test_older_card_without_openings_is_readable_and_stale(painted):
    brief = build_brief(painted)
    old_sha = hashlib.sha1(("ending card: two questions with material\n" + render_brief(brief)).encode("utf-8")).hexdigest()
    card = json.loads(card_answer(painted))
    for q in card["questions"]:
        q.pop("first_sight", None)
        q.pop("opening", None)
    EC.store(KEY, old_sha, card, painted, model="mock", agent=None, warnings=[])
    assert EC.brief_sha(brief) != old_sha
    assert EC.state_of(painted)["state"] == "stale" and EC.current(painted, brief) is None and EJ.needs_making(painted)
    q = card["questions"][0]
    assert EC._entry_lines(q, "Question")[1].startswith("- The thing kept for the answer:")
    assert q["question"] in EC.render_for_outline(card)
    assert q["question"] in EC.render_for_narration(card, q["question"], "c05", "c06")


def test_three_question_card_without_material_is_readable_but_replaced(painted):
    brief = build_brief(painted)
    old_sha = hashlib.sha1(("ending card: close view\n" + render_brief(brief)).encode("utf-8")).hexdigest()
    card = json.loads(card_answer(painted))
    card["questions"].append(dict(card["questions"][0]))
    for q in card["questions"]:
        q.pop("material", None)
    EC.store(KEY, old_sha, card, painted, model="mock", agent=None, warnings=[])
    assert EC.lookup(KEY, old_sha, painted)["card"] == card
    assert EC.state_of(painted)["state"] == "stale"
    assert EC.current(painted, brief) is None
    assert "Question 3" in EC.render_for_outline(card)
    j = outline_job(painted)
    assert j.state == "done", j.error
    assert len(EC.current(painted, brief)["questions"]) == 2


def test_match_entry_normalizes_possessives_and_curly_apostrophes():
    card = {
        "questions": [
            {"question": "Why does Belshazzar’s hand freeze before Rembrandt’s wall?"},
            {"question": "Who commissioned the banquet table?"},
        ]
    }
    entry, score = EC.match_entry(card, "Why does Belshazzar's hand freeze before Rembrandt's wall?")
    assert entry is card["questions"][0] and score == 1.0
    entry2, score2 = EC.match_entry(card, "Why does Belshazzar freeze before Rembrandt on this wall?")
    assert entry2 is card["questions"][0] and score2 >= 0.75
