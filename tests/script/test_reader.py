import json

import pytest

from bti.script import generate, prompting, reader, store
from bti.script.providers import mock
from bti.script.runner import JobError
from bti.script.validate import validate_narration
from script_helpers import make_narration
from test_jobs import MOCK, approved, run  # noqa: F401


def test_reader_prompt_shows_numbered_spoken_text_only(tproj):
    n = make_narration(sizes=(20, 20), per_chapter=1)
    n.chapters[1].title = "The Room"
    n.chapters[0].beats[0].text = "Look at the mirror."
    n.chapters[1].beats[0].text = "Two figures stand there."
    p = prompting.build_prompt("reader", tproj, narration=n)
    assert p["system"].startswith("You watch documentary videos about paintings")
    assert p["user"].startswith("PHASE: reader")
    assert "c01 COLD OPEN\n[1] Look at the mirror.\n\nc02 THE ROOM\n[2] Two figures stand there." in p["user"]
    assert not any(s in p["user"] for s in ("{{NARRATION}}", "f01", "b0001", ">> facts:", "PAY-01"))


def test_reader_parser_takes_first_object_and_filters_unknown_ids():
    from bti.script.reader import parse_reader

    data = dict(question="What is it?", answer="A mirror.", follows="no", missing="A reflection",
                chapters=[{"id": "c02", "adds": "nothing"}, {"id": "c09", "adds": "unknown"}],
                lost=[0, 2, 3, True, "1", 2], unexplained=["The frame", 9])
    answer = parse_reader("Before {broken} ```json\n" + json.dumps(data) + "\n``` After {}", {"c02"}, 2)
    assert answer == dict(question="What is it?", answer="A mirror.", follows=False, missing="A reflection",
                          chapters={"c02": "nothing"}, lost=[2, 1], unexplained=["The frame"])
    assert parse_reader('{"follows": true}', {"c02"}, 2)["chapters"] == {}


def test_reader_parser_rejects_broken_json():
    from bti.script.reader import parse_reader

    with pytest.raises(ValueError):
        parse_reader("I could not answer. {", {"c02"}, 2)


def test_reader_does_not_warn_when_cold_open_and_closing_add_nothing():
    n = make_narration()
    n.reader_review = {"rev": n.rev(), "answer": {"follows": True, "chapters": {"c01": "nothing", "c03": "nothing"}}}
    assert [i["chapter"] for i in reader.review_issues(n) if i["code"] == "reader_chapter_adds_nothing"] == []


def _read_job(approved):
    jobs, pdir = approved
    return run(jobs, "narration", pdir, lambda job: generate.run_narration(job, pdir, MOCK))


def _reader_calls():
    return [c for c in mock.CALLS if c["user"].startswith("PHASE: reader")]


def _rewrite_calls():
    return [c["user"] for c in mock.CALLS if c["retry"] and "A first-time viewer read" in c["user"]]


def test_reader_rewrites_one_chapter_and_keeps_the_second_answer(approved):
    add = {"id": "c03", "adds": "Nothing"}
    first = {"question": "Who is standing there?", "follows": "yes", "chapters": [add]}
    second = {"question": "What does the mirror show?", "answer": "Two figures.", "follows": "no",
              "missing": "What makes them witnesses.", "chapters": [{"id": "c04", "adds": "nothing"}],
              "lost": [1], "unexplained": ["The frame"]}
    mock.set_reader_canned([json.dumps(first), json.dumps(second)])
    try:
        job = _read_job(approved)
    finally:
        mock.set_reader_canned([])
    assert job.state == "done", job.error
    assert len(_reader_calls()) == 2
    rewrite, = _rewrite_calls()
    assert "Chapters to write now: c03" in rewrite
    assert "Who is standing there? Of this chapter they said that it told them nothing the answer needs." in rewrite
    assert job.result["reader"]["question"] == "What does the mirror show?"
    _, pdir = approved
    n = store.load_narration(pdir)
    o = store.load_outline(pdir)
    issues = {i["code"]: i for i in validate_narration(n, o) if i["code"].startswith("reader_")}
    assert issues["reader_question"]["args"]["answer"] == "Two figures."
    assert issues["reader_chapter_adds_nothing"]["chapter"] == "c04"
    assert issues["reader_lost"]["beat"] == n.chapters[0].beats[0].id
    assert issues["reader_answer_unprepared"]["args"]["missing"] == "What makes them witnesses."
    assert issues["reader_unexplained"]["args"]["unexplained"] == ["The frame"]
    n.chapters[0].beats[0].text += " Look again."
    store.save_narration(pdir, n)
    assert not any(i["code"].startswith("reader_") for i in validate_narration(store.load_narration(pdir), o))


def test_reader_caps_rewrites_at_three_in_outline_order(approved, monkeypatch):
    first = {"question": "What is it?", "follows": "yes",
             "chapters": [{"id": cid, "adds": "nothing"} for cid in ("c05", "c04", "c03")]}
    # Flag the first beat of every chapter, including the cold open.
    def flag_lost(user):
        import re

        found = re.findall(r"^c\d+ [^\n]+\n\[(\d+)\]", user, re.M)
        return json.dumps({**first, "lost": [int(k) for k in found]})

    answers = [flag_lost, lambda _: '{"follows":"yes"}']
    monkeypatch.setattr(mock, "_mock_reader", lambda user: answers.pop(0)(user))
    job = _read_job(approved)
    assert job.state == "done", job.error
    assert len(_reader_calls()) == 2
    calls = _rewrite_calls()
    assert [t.split("Chapters to write now: ")[1].splitlines()[0] for t in calls] == ["c02", "c03", "c04"]
    assert 'At the paragraph that begins "' in calls[0]
    assert "they said that it told them nothing the answer needs." in calls[1]
    assert "they could not tell why they were being told this." in calls[1]


@pytest.mark.parametrize("fail", ["call", "parse"])
def test_reader_failure_is_an_info_issue_and_the_job_still_finishes(approved, monkeypatch, fail):
    call_model = generate.call_model

    def call(spec, system, user, job, **kw):
        if user.startswith("PHASE: reader"):
            if fail == "call":
                raise JobError("http", "mock reader call failed")
            return "invalid response"
        return call_model(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", call)
    job = _read_job(approved)
    assert job.state == "done", job.error
    _, pdir = approved
    issues = validate_narration(store.load_narration(pdir), store.load_outline(pdir))
    assert any(i["level"] == "info" and i["code"] == "reader_skipped" for i in issues)


def test_reader_waits_until_all_chapters_are_written(approved):
    jobs, pdir = approved
    job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK, chapters=["c01"]))
    assert job.state == "done", job.error
    assert not _reader_calls()


def test_reader_feedback_never_overwrites_a_concurrent_owner_edit(approved, monkeypatch):
    _, pdir = approved
    call_model = generate.call_model
    first_text = "The owner changed this paragraph."

    def call(spec, system, user, job, **kw):
        if user.startswith("PHASE: reader"):
            with store.script_lock(pdir):
                current = store.load_narration(pdir)
                current.chapter("c03").beats[0].text = first_text
                store.save_narration(pdir, current)
            return '{"follows":"yes","chapters":[{"id":"c03","adds":"nothing"}]}'
        return call_model(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", call)
    job = _read_job(approved)
    assert job.state == "done", job.error
    current = store.load_narration(pdir)
    assert current.chapter("c03").beats[0].text == first_text
    assert "reader" not in job.result
    assert not any(i["code"].startswith("reader_") for i in validate_narration(current, store.load_outline(pdir)))
