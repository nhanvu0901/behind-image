"""Tests for the Modern-Audience Context Clarity pass (`script.context_check`) and loosened budget/turn limits."""
from __future__ import annotations

import json

import pytest

from bti.script import context_check, generate, limits, prompting, store, validate
from bti.script.providers import mock
from bti.script.runner import JobError
from bti.script.stats import count_words
from script_helpers import make_narration, make_outline
from test_jobs import MOCK, approved, run  # noqa: F401


def _rich_narration_and_outline():
    o = store.Outline(
        thesis="Why does this civic painting show armed citizens at dinner?",
        chapters=[
            store.OChapter("c01", "cold_open", "COLD OPEN", False, "Open on the feast.", 60, ["f01"]),
            store.OChapter("c02", "ground", "THE GROUND", True, "Place the guild in the city.", 120, ["f01", "f02"]),
            store.OChapter("c03", "chapter", "THE TABLE", True, "From: the banner. Gain: who paid.", 180, ["f03"]),
            store.OChapter("c04", "chapter", "THE ANSWER", False, "Reveal why the banquet matters.", 70, ["f03"]),
            store.OChapter("c05", "closing", "CLOSING", False, "Close on the men.", 60, ["f01"]),
            store.OChapter("c06", "outro", "OUTRO", False, "Subscribe.", 18, []),
        ],
        facts=[
            store.Fact("f01", "A Dutch civic guard company gathers around a table.", ["PAY-01"], certainty="established", does="ground"),
            store.Fact("f02", "The banquet marks a feast day.", ["PAY-02"], certainty="established", does="ground"),
            store.Fact("f03", "The banner names their district.", ["HOD-01"], certainty="established", does="step"),
        ],
        target_words=508,
    )
    o.approval = {"approved": True, "sha1": o.rev()}
    n = store.Narration(project="guard", title="Banquet", language="en")
    texts = {
        "c01": ["This is Banquet painted by Iris Bell. Armed men gather around a feast table. Why did they sit like this?"],
        "c02": [
            "The men belong to a Dutch civic guard company that meets each year in this hall.",
            "The banquet marks a feast day for the neighborhood.",
        ],
        "c03": ["Their woven banner names the district they protect."],
        "c04": ["They posed to record their own status after the peace."],
        "c05": ["They sit together as equals in the light."],
        "c06": ["Subscribe for another slow look at a painting."],
    }
    for oc in o.chapters:
        beats = [store.Beat(n.new_beat_id(), t, list(oc.facts), ["the table"]) for t in texts[oc.id]]
        n.chapters.append(store.NChapter(oc.id, oc.role, oc.title, oc.card, beats))
    return n, o


def test_context_check_prompt_fills_all_placeholders(tproj):
    n, o = _rich_narration_and_outline()
    p = prompting.build_prompt("context_check", tproj, narration=n, outline=o)
    assert p["system"].startswith("You are a modern-audience clarity editor")
    assert p["user"].startswith("PHASE: context_check")
    assert o.thesis in p["user"]
    assert "f01 [ground, established]" in p["user"]
    assert "Ending answer (c04 THE ANSWER): They posed to record their own status after the peace." in p["user"]
    assert "[2] The men belong to a Dutch civic guard company" in p["user"]
    for placeholder in ("{{QUESTION}}", "{{ANSWER_SUMMARY}}", "{{FACTS}}", "{{NARRATION}}"):
        assert placeholder not in p["user"]


def test_parse_context_check_needed_false_and_missing():
    n, _ = _rich_narration_and_outline()
    assert context_check.parse_context_check('{"needed": false, "reason": "All concepts are everyday."}', n) == {
        "needed": False,
        "reason": "All concepts are everyday.",
    }
    assert context_check.parse_context_check("{}", n) == {"needed": False, "reason": ""}
    assert context_check.parse_context_check('{"needed": "no", "reason": "ok"}', n)["needed"] is False
    with pytest.raises(ValueError):
        context_check.parse_context_check("no json here", n)


def test_parse_context_check_valid_and_after_paragraph_bounds():
    n, _ = _rich_narration_and_outline()
    # c02 contains global paragraphs [2] and [3]
    payload = {
        "needed": "yes",
        "concept": "civic guard company",
        "chapter": "c02",
        "after_paragraph": 2,
        "reason": "Modern viewers do not know what a civic guard company did.",
        "explain": "In Dutch towns, these part-time citizen militias protected the walls and policed the streets.",
        "painting_link": "That is why armed men gathered here for a yearly feast.",
    }
    parsed = context_check.parse_context_check("```json\n" + json.dumps(payload) + "\n```", n)
    assert parsed == {
        "needed": True,
        "concept": "civic guard company",
        "chapter": "c02",
        "after_paragraph": 2,
        "reason": payload["reason"],
        "explain": payload["explain"],
        "painting_link": payload["painting_link"],
    }

    # after_paragraph pointing to a different chapter or out of bounds becomes None
    wrong_ch = {**payload, "after_paragraph": 1}
    assert context_check.parse_context_check(json.dumps(wrong_ch), n)["after_paragraph"] is None
    oob = {**payload, "after_paragraph": 99}
    assert context_check.parse_context_check(json.dumps(oob), n)["after_paragraph"] is None
    bool_para = {**payload, "after_paragraph": True}
    assert context_check.parse_context_check(json.dumps(bool_para), n)["after_paragraph"] is None


@pytest.mark.parametrize("excluded_cid", ["c01", "c05", "c06", "c99"])
def test_parse_context_check_rejects_excluded_or_missing_chapters(excluded_cid):
    n, _ = _rich_narration_and_outline()
    payload = {
        "needed": True,
        "concept": "guild chapel",
        "chapter": excluded_cid,
        "after_paragraph": 1,
        "reason": "Important context.",
        "explain": "A chapel funded by a trade guild.",
        "painting_link": "",
    }
    parsed = context_check.parse_context_check(json.dumps(payload), n)
    assert parsed["needed"] is False


@pytest.mark.parametrize("field", ["concept", "explain"])
def test_parse_context_check_downgrades_empty_required_fields(field):
    n, _ = _rich_narration_and_outline()
    payload = {
        "needed": True,
        "concept": "guild chapel",
        "chapter": "c02",
        "explain": "A chapel paid for by a trade guild.",
    }
    payload[field] = "   "
    assert context_check.parse_context_check(json.dumps(payload), n)["needed"] is False


def test_build_rewrite_note_anchor_and_fallback():
    n, o = _rich_narration_and_outline()
    check = {
        "needed": True,
        "concept": "civic guard company",
        "chapter": "c02",
        "after_paragraph": 2,
        "reason": "Unfamiliar civic institution.",
        "explain": "Part-time citizen militias watched the gates and policed the streets.",
        "painting_link": "That is why these armed men sit together at a feast.",
    }
    cid, note = context_check.build_rewrite_note(check, n, o)
    assert cid == "c02"
    assert 'right after the paragraph that begins "The men belong to a Dutch civic guard"' in note
    assert "45–65" not in note
    assert "45-65" not in note
    assert "no minimum word count" in note.lower()
    assert ">> facts: none" in note
    assert ">> show:" in note
    assert "explicitly allowed" in note
    assert check["explain"] in note
    assert check["painting_link"] in note
    assert "Do not repeat a connection already clear from nearby sentences." in note
    assert "do NOT reveal or spoil the ending answer or mid-video turn" in note

    # Empty painting_link adds no forced tie-back instruction
    _, note_no_link = context_check.build_rewrite_note({**check, "painting_link": ""}, n, o)
    assert "Tie it to this painting" not in note_no_link
    assert "grounded connection to the painting" not in note_no_link

    # Without after_paragraph, falls back to first introduction of concept
    cid2, note2 = context_check.build_rewrite_note({**check, "after_paragraph": None}, n, o)
    assert cid2 == "c02"
    assert 'right where "civic guard company" is first introduced in this chapter' in note2

    # needed=False returns None
    assert context_check.build_rewrite_note({"needed": False}, n, o) is None


def test_run_narration_context_check_runs_before_reader_and_uses_context_spec(approved, monkeypatch):
    jobs, pdir = approved
    order: list[str] = []
    ctx_spec = {**MOCK, "id": "mock-context-neon"}
    original_call = generate.call_model

    def spy_call(spec, system, user, job, **kw):
        if user.startswith("PHASE: context_check"):
            order.append(f"context_check:{spec['id']}")
        elif user.startswith("PHASE: reader"):
            order.append(f"reader:{spec['id']}")
        return original_call(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", spy_call)
    mock.set_context_canned([json.dumps({"needed": False, "reason": "Everyday scene."})])
    mock.set_reader_canned([json.dumps({"follows": "yes"})])
    try:
        job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK, context_spec=ctx_spec))
    finally:
        mock.set_context_canned([])
        mock.set_reader_canned([])

    assert job.state == "done", job.error
    assert order == ["context_check:mock-context-neon", "reader:mock"]
    assert job.result["context_check"] == {"needed": False, "rewritten": False, "reason": "Everyday scene."}
    saved = store.read_object(store.script_dir(pdir) / store.NARRATION_CONTEXT_FILE, "script")
    assert saved["answer"]["needed"] is False
    # Zero context-rewrite calls happened
    assert not [c for c in mock.CALLS if c["retry"] and "Add a brief clarification" in c["user"]]


def test_run_narration_context_check_inserts_one_beat_with_slack_before_reader(approved, monkeypatch):
    jobs, pdir = approved
    events: list[str] = []
    original_mock_script = mock._mock_script
    original_call = generate.call_model
    ctx_spec = {**MOCK, "id": "mock-context-neon"}
    inserted_sentence = (
        "In a Dutch town, a guild chapel was a small side altar funded by local craftspeople. "
        "It gave tradesmen a shared place to gather and honor their trade each year."
    )

    def respond_script(user, retry, cut=False):
        text = original_mock_script(user, retry, cut)
        if "Chapters to write now: c02" in user and retry and "Add a brief clarification" in user:
            events.append("context_rewrite")
            # Insert a 31-word dedicated clarification beat with >> facts: none so it exceeds tight budgets only within +80 slack
            marker = "\nWORD COUNT: n/a"
            extra = (
                f"\n{inserted_sentence} "
                "That background explains why their gathering hall mattered to the whole city.\n"
                ">> facts: none | show: the hall where the group gathered\n"
            )
            return text.replace(marker, extra + marker, 1)
        return text

    def spy_call(spec, system, user, job, **kw):
        if user.startswith("PHASE: context_check"):
            events.append("context_check")
            assert spec["id"] == "mock-context-neon"
        elif user.startswith("PHASE: reader"):
            events.append("reader")
            assert inserted_sentence in user
        return original_call(spec, system, user, job, **kw)

    monkeypatch.setattr(mock, "_mock_script", respond_script)
    monkeypatch.setattr(generate, "call_model", spy_call)
    mock.set_context_canned([json.dumps({
        "needed": True,
        "concept": "guild chapel",
        "chapter": "c02",
        "after_paragraph": 2,
        "reason": "Modern viewers do not know what a guild chapel did.",
        "explain": "A guild chapel was a side altar paid for by local tradespeople for shared gatherings.",
        "painting_link": "That explains why the room mattered to the city.",
    })])
    mock.set_reader_canned([json.dumps({"follows": "yes"})])
    try:
        # Force c02 near its budget top so CONTEXT_EXPLAIN_SLACK_WORDS=80 is actually exercised
        o = store.load_outline(pdir)
        o.chapter("c02").word_budget = 80
        store.save_outline(pdir, o)
        store.approve(pdir, "outline", o.rev())
        job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK, context_spec=ctx_spec))
    finally:
        mock.set_context_canned([])
        mock.set_reader_canned([])

    assert job.state == "done", job.error
    assert events == ["context_check", "context_rewrite", "reader"]
    assert job.result["context_check"] == {
        "needed": True,
        "concept": "guild chapel",
        "chapter": "c02",
        "rewritten": True,
    }
    n = store.load_narration(pdir)
    c02_texts = [b.text for b in n.chapter("c02").beats]
    assert any(inserted_sentence in t for t in c02_texts)
    assert any(b.facts == [] and inserted_sentence in b.text for b in n.chapter("c02").beats)
    saved = store.read_object(store.script_dir(pdir) / store.NARRATION_CONTEXT_FILE, "script")
    assert saved["rewritten"] == "c02"
    assert saved["rev_after"] == n.rev()


def test_run_narration_context_check_post_repair_cleans_attribution_before_reader(approved, monkeypatch):
    from bti.script.sourcenames import find_attribution

    jobs, pdir = approved
    events: list[str] = []
    original_mock_script = mock._mock_script
    original_call = generate.call_model

    def respond_script(user, retry, cut=False):
        text = original_mock_script(user, retry, cut)
        marker = "\nWORD COUNT: n/a"
        if "Chapters to write now: c02" in user and retry and "Add a brief clarification" in user:
            events.append("context_rewrite")
            extra = (
                "\nHistorians argue that a guild chapel served as a shared hall for local tradespeople.\n"
                ">> facts: none | show: the hall where the group gathered\n"
            )
            return text.replace(marker, extra + marker, 1)
        if "Chapters to write now: c02" in user and retry and "Drop these attribution phrase(s):" in user:
            events.append("post_context_repair")
            extra = (
                "\nA guild chapel served as a shared hall for local tradespeople.\n"
                ">> facts: none | show: the hall where the group gathered\n"
            )
            return text.replace(marker, extra + marker, 1)
        return text

    def spy_call(spec, system, user, job, **kw):
        if user.startswith("PHASE: context_check"):
            events.append("context_check")
        elif user.startswith("PHASE: reader"):
            events.append("reader")
            assert "Historians argue" not in user
            assert "A guild chapel served as a shared hall for local tradespeople." in user
        return original_call(spec, system, user, job, **kw)

    monkeypatch.setattr(mock, "_mock_script", respond_script)
    monkeypatch.setattr(generate, "call_model", spy_call)
    mock.set_context_canned([json.dumps({
        "needed": True,
        "concept": "guild chapel",
        "chapter": "c02",
        "after_paragraph": 2,
        "reason": "Modern viewers do not know what a guild chapel did.",
        "explain": "A guild chapel served as a shared hall for local tradespeople.",
        "painting_link": "",
    })])
    mock.set_reader_canned([json.dumps({"follows": "yes"})])
    try:
        job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK))
    finally:
        mock.set_context_canned([])
        mock.set_reader_canned([])

    assert job.state == "done", job.error
    assert events == ["context_check", "context_rewrite", "post_context_repair", "reader"]
    assert "c02" in job.result["repetition_repaired"]
    n = store.load_narration(pdir)
    assert not [b.id for c in n.chapters for b in c.beats if find_attribution(b.text)]
    saved = store.read_object(store.script_dir(pdir) / store.NARRATION_CONTEXT_FILE, "script")
    assert saved["rev_after"] == n.rev()


def test_run_narration_context_check_failure_is_non_fatal(approved, monkeypatch):
    jobs, pdir = approved
    original_call = generate.call_model

    def spy_call(spec, system, user, job, **kw):
        if user.startswith("PHASE: context_check"):
            raise JobError("http", "mock context check failure")
        return original_call(spec, system, user, job, **kw)

    monkeypatch.setattr(generate, "call_model", spy_call)
    job = run(jobs, "narration", pdir, lambda j: generate.run_narration(j, pdir, MOCK))
    assert job.state == "done", job.error
    assert job.result["context_check"] == {"skipped": True}
    saved = store.read_object(store.script_dir(pdir) / store.NARRATION_CONTEXT_FILE, "script")
    assert saved["skipped"] is True


def test_loosened_budget_and_turn_limits():
    assert limits.CONTEXT_EXPLAIN_SLACK_WORDS == 80
    assert limits.TOTAL_OVER_BUDGET_WINDOW == 0.35
    assert limits.TURN_MAX_PCT == 68

    o = make_outline(approved=True)  # target 400
    n_134 = make_narration((134, 268, 134), per_chapter=4)  # 536 = 134%
    assert "words_off_target" not in [i["code"] for i in validate.validate_narration(n_134, o)]
    n_136 = make_narration((136, 272, 136), per_chapter=4)  # 544 = 136%
    assert "words_off_target" in [i["code"] for i in validate.validate_narration(n_136, o)]
    assert count_words(" ".join(b.text for c in n_136.chapters for b in c.beats)) == 544

    # Turn at 67% passes; turn at 69% warns
    turn_o = store.Outline(
        "Is it a parade?",
        [],
        None,
        [
            store.OChapter("c01", "cold_open", "OPEN", False, "Open.", 50, ["f01"]),
            store.OChapter("c02", "ground", "GROUND", True, "Ground.", 100, ["f01"]),
            store.OChapter("c03", "chapter", "STEP", True, "Step.", 520, ["f02"]),
            store.OChapter("c04", "chapter", "TURN", True, "The turn is fact f03.", 100, ["f03"]),
            store.OChapter("c05", "chapter", "END", True, "End.", 230, ["f04"]),
        ],
        [
            store.Fact("f01", "A.", ["PAY-01"], certainty="established", does="ground"),
            store.Fact("f02", "B.", ["PAY-02"], certainty="established", does="step"),
            store.Fact("f03", "C.", ["PAY-03"], certainty="established", does="other"),
            store.Fact("f04", "D.", ["PAY-04"], certainty="established", does="step"),
        ],
        1000,
    )
    turn_o.approval = {"approved": True, "sha1": turn_o.rev()}
    assert not [i for i in validate.validate_outline(turn_o) if i["code"] == "steps_turn_position"]
    turn_o.chapter("c03").word_budget = 540  # (50 + 100 + 540) / 1000 = 69%
    turn_o.chapter("c05").word_budget = 210
    assert [i for i in validate.validate_outline(turn_o) if i["code"] == "steps_turn_position"]
