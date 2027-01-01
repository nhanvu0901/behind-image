import json

import pytest

from bti.script import generate, store, versions
from bti.script.brief import save_options
from bti.script.providers import mock
from bti.script.runner import JobError
from script_helpers import make_narration
from test_jobs import MOCK, approved, run  # noqa: F401

NORMAL_LABELS = {"A": "first", "B": "second"}
REASONS = ["The question stays open until the last chapter."]
WEAK_POINTS = ["The second chapter could be shorter."]


@pytest.fixture
def two(approved, tmp_path, monkeypatch):
    jobs, pdir = approved
    prompt = "Compare the two narrations and return a JSON pick."
    (tmp_path / versions.PROMPT_FILE).write_text(prompt, encoding="utf-8")
    mock.CALLS.clear()
    monkeypatch.setattr(versions, "assign_labels", lambda: NORMAL_LABELS)

    def start(answer, **options):
        mock.set_judge_canned([answer])
        try:
            job = run(jobs, "narration", pdir, lambda j: versions.run_two(
                j, pdir, MOCK, {"spec": MOCK}, "Use short sentences.", prompt_root=tmp_path, context_spec=MOCK, **options))
        finally:
            mock.set_judge_canned([])
        assert job.state == "done", job.error
        assert job.progress == 1
        return job.result, store.load_narration(pdir), versions.load_alt(pdir), versions.load_record(pdir)

    return pdir, prompt, start


def answer(pick):
    return json.dumps({"pick": pick, "reasons": REASONS, "weak_points_of_pick": WEAK_POINTS})


def judge_calls(prompt):
    return [c["user"] for c in mock.CALLS if c["user"].startswith(prompt)]


def first_beat(narration):
    return narration.chapters[0].beats[0].id


@pytest.mark.parametrize(("mapping", "winner"), [
    (NORMAL_LABELS, "second"),
    ({"A": "second", "B": "first"}, "first"),
])
def test_two_full_passes_and_random_labels(two, monkeypatch, mapping, winner):
    pdir, prompt, start = two
    monkeypatch.setattr(versions, "assign_labels", lambda: mapping)
    result, narration, alt, record = start("Here is the pick.\n```json\n" + answer("B") + "\n```")

    assert len([c for c in mock.CALLS if c["user"].startswith("PHASE: narration_editor")]) == 2
    [material] = judge_calls(prompt)
    for label in ("A", "B"):
        assert f"NARRATION {label}" in material and f"NUMBERS OF NARRATION {label}" in material
    assert "QUESTION:" in material and "softeners per 1,000 words:" in material and "validation issues" in material
    assert result["versions"] == 2 and result["picked"] == winner
    assert result["labels"] == record["labels"] == mapping
    assert result["judge_reasons"] == record["reasons"] == REASONS
    assert result["rev"] == record["winner_rev"] == narration.rev()
    assert result["alt_rev"] == record["alt_rev"] == alt.rev()
    assert (first_beat(narration) > first_beat(alt)) == (winner == "second")
    assert result["written"] == [c.id for c in narration.chapters]
    assert narration.reader_review["rev"] == narration.rev()
    assert alt.reader_review["rev"] == alt.rev()
    assert record["pick"] == "B" and record["weak_points_of_pick"] == WEAK_POINTS
    assert record["judge_model"] == "mock" and record["at"]
    assert record["numbers"]["B"]["written"] == winner
    assert (store.script_dir(pdir) / store.NARRATION_ALT_FILE).is_file()


@pytest.mark.parametrize(("errors", "calls", "pick", "basis"), [
    ((1, 0), 0, "second", "errors"),
    ((2, 1), 1, "second", "fewer_errors"),
    ((1, 1), 1, "first", "judge"),
])
def test_validation_error_precedence(two, monkeypatch, errors, calls, pick, basis):
    _, prompt, start = two
    original = versions.numbers
    counts = iter(errors)

    def numbers(*args, **kwargs):
        n = original(*args, **kwargs)
        count = next(counts)
        warnings = [i for i in n["issues"] if i["level"] != "error"]
        return {**n, "errors": count, "issues": warnings + [{"level": "error", "code": "test_error"}] * count}

    monkeypatch.setattr(versions, "numbers", numbers)
    result, narration, alt, record = start(answer("A"))

    assert result["picked"] == pick and record["picked_by"] == basis
    assert (first_beat(narration) > first_beat(alt)) == (pick == "second")
    assert len(judge_calls(prompt)) == calls
    assert result["judge_reasons"] == (REASONS if calls else [])


@pytest.mark.parametrize("timeout", [False, True])
def test_judge_failure_keeps_first_and_records_warning(two, monkeypatch, timeout):
    pdir, prompt, start = two
    original = generate.call_model

    def call(spec, system, user, job, **kwargs):
        if system == versions.SYSTEM and timeout:
            raise JobError("timeout", "judge timed out")
        return original(spec, system, user, job, **kwargs)

    monkeypatch.setattr(generate, "call_model", call)
    result, narration, alt, record = start("That is not JSON.")

    assert len(judge_calls(prompt)) == int(not timeout)
    assert result["picked"] == "first" and result["judge_reasons"] == []
    assert first_beat(narration) < first_beat(alt)
    assert record["picked_by"] == "judge_failed"
    assert {"code": "judge_failed", "level": "warning"} in [
        {k: i[k] for k in ("code", "level")} for i in result["issues"]]
    assert versions.stored_issues(pdir)[0]["code"] == "judge_failed"


def test_second_write_failure_keeps_first_without_asking_judge(two, monkeypatch):
    pdir, prompt, start = two
    original = generate.run_narration

    def fail_second(*args, **kwargs):
        if kwargs.get("target") is not None:
            raise JobError("validation", "second draft failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(generate, "run_narration", fail_second)
    result, narration, alt, record = start(answer("B"))

    assert result["versions"] == 2 and result["picked"] == "first" and result["judge_reasons"] == []
    assert result["rev"] == narration.rev()
    assert alt is None and record["judge"] is None
    assert {"code": "second_version_failed", "level": "warning"} in [
        {k: i[k] for k in ("code", "level")} for i in result["issues"]]
    assert judge_calls(prompt) == []
    assert versions.summary(pdir, narration.rev())["judged"] is False


def test_both_drafts_use_the_same_outline_revision_and_notes(two, monkeypatch):
    pdir, _, start = two
    before = store.load_outline(pdir)
    save_options(pdir, {"notes": "Focus on the wooden frame."})
    original = generate.run_narration

    def change_outline(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs.get("target") is None:
            outline = store.load_outline(pdir)
            rev = outline.rev()
            outline.thesis = "The owner changed the question during the job."
            store.save_outline(pdir, outline, rev)
            save_options(pdir, {"notes": "Focus on the silver frame."})
        return result

    monkeypatch.setattr(generate, "run_narration", change_outline)
    _, narration, alt, record = start(answer("B"))

    assert store.load_outline(pdir).rev() != before.rev()
    assert narration.source["outline_sha1"] == alt.source["outline_sha1"] == record["outline_rev"] == before.rev()
    writer_prompts = [c["user"] for c in mock.CALLS if c["user"].startswith("PHASE: script")]
    assert writer_prompts and all("Focus on the wooden frame." in p and "Focus on the silver frame." not in p for p in writer_prompts)


def test_winner_keeps_the_backup_from_before_the_job(two):
    pdir, _, start = two
    old = make_narration()
    store.save_narration(pdir, old)
    result, narration, _, _ = start(answer("B"))

    assert result["picked"] == "second"
    assert narration.rev() != old.rev()
    previous = store.read_object(store.script_dir(pdir) / "narration.prev.json", "script")
    assert store.Narration.from_dict(previous).rev() == old.rev()


def test_edit_after_first_draft_stays_when_judge_picks_second(two, monkeypatch):
    pdir, _, start = two
    original = generate.run_narration

    def edit_first(*args, **kwargs):
        first = original(*args, **kwargs)
        if kwargs.get("target") is None:
            edited = store.load_narration(pdir)
            edited.chapters[0].beats[0].text = "The owner edited this beat."
            store.save_narration(pdir, edited, first.rev())
        return first

    monkeypatch.setattr(generate, "run_narration", edit_first)
    result, narration, alt, record = start(answer("B"))

    assert result["picked_by"] == "owner_edit"
    assert narration.chapters[0].beats[0].text == "The owner edited this beat."
    assert alt.chapters[0].beats[0].text != narration.chapters[0].beats[0].text
    assert record["judge"]["picked"] == "second" and record["winner_rev"] == narration.rev()
    assert [i["code"] for i in result["issues"] if i["code"] == "judge_pick_not_stored"] == ["judge_pick_not_stored"]


def test_second_writer_auth_failure_restarts_with_primary_writer(two, monkeypatch):
    _, prompt, start = two
    secondary = {**MOCK, "id": "fake-secondary-writer"}
    original = generate.call_model
    failed = []

    def call(spec, system, user, job, **kwargs):
        if spec["id"] == secondary["id"]:
            failed.append(user)
            raise JobError("auth", "Fake second writer needs to sign in.")
        return original(spec, system, user, job, **kwargs)

    monkeypatch.setattr(generate, "call_model", call)
    result, narration, alt, record = start(answer("B"), second_spec=secondary)
    assert len(failed) == 1
    assert result["picked"] == "second" and alt is not None
    assert result["writers"] == record["writers"] == {"first": "mock", "second": "mock"}
    assert narration.source["model"] == "mock"
    [warning] = [i for i in result["issues"] if i["code"] == "second_writer_unavailable"]
    assert "Fake second writer needs to sign in." in warning["message"]
    [material] = judge_calls(prompt)
    assert secondary["id"] not in material
