import copy
import json

import pytest

from bti.evals.runner import briefing
from bti.script import generate, narration_editor as editor, ops, prompting, reader, store, validate
from bti.script.providers import mock
from bti.script.stats import MAX_SENTENCE_WORDS
from test_context_check import _rich_narration_and_outline
from test_jobs import MOCK, approved, run  # noqa: F401


def patch(bid, old, new):
    return {"op": "replace_text", "beat": bid, "old": old, "new": new}


def response(*changes, **review):
    return {"ops": list(changes), "unresolved": [],
            "review": {"follows": True, "missing": "", "lost": [], **review}}


def test_strict_response_and_no_op():
    n, o = _rich_narration_and_outline()
    proposal = response()
    assert editor.parse(json.dumps(proposal)) == proposal
    for wrong in ("bad", "[]", "{}", "text " + json.dumps(proposal),
                  json.dumps(response(follows="yes")), json.dumps({**proposal, "ops": {}})):
        with pytest.raises(ValueError):
            editor.parse(wrong)
    result, review, context = editor.apply(n, o, {"c02"}, proposal)
    assert result.rev() == review["rev"] == context["rev"] == n.rev()
    assert review["ops"] == review["unresolved"] == []


def test_independent_ops_keep_structure_and_use_typed_replace(monkeypatch):
    n, o = _rich_narration_and_outline()
    before = copy.deepcopy(n)
    beat, locked = n.chapter("c02").beats
    locked.locked = True
    calls = []
    replace = ops.replace_text

    def spy(doc, *args):
        assert doc is not n
        calls.append(args)
        return replace(doc, *args)

    monkeypatch.setattr(ops, "replace_text", spy)
    good = patch(beat.id, "each year", "every year")
    wrong = [None, {"op": "drop"}, patch("unknown", "not there", ""),
             patch(beat.id, "", "x"), patch(beat.id, "a", "the"), patch(beat.id, beat.text, ""),
             patch(locked.id, "banquet", "meal"), patch("b0004", "banner", "flag"),
             patch(beat.id, "company", "[PAUSE]"), patch(beat.id, "year", "year — here"),
             patch(beat.id, "every year", "sometimes"), {**good, "facts": []}]
    proposal = response(*wrong[:5], good, *wrong[5:])
    proposal["unresolved"].append("Insufficient evidence")
    changed, review, _ = editor.apply(n, o, {"c02"}, proposal)
    assert (beat.id, "each year", "every year") in calls
    assert review["ops"] == [good] and len(review["unresolved"]) == len(wrong) + 1
    assert review["unresolved"][0] == "Insufficient evidence"
    assert review["rev"] == changed.rev() != n.rev()
    assert beat.text == before.chapter("c02").beats[0].text
    expected = copy.deepcopy(n)
    expected.chapter("c02").beats[0].text = beat.text.replace("each year", "every year")
    assert changed.to_dict() == expected.to_dict()


@pytest.mark.parametrize("quote", ['"We—wait."', '“We—wait.”', "'Don't wait.'", "‘Don’t wait.’", "«We wait.»"])
def test_verbatim_quotes_and_dashes(quote):
    n, o = _rich_narration_and_outline()
    beat = n.chapter("c02").beats[0]
    beat.text = f"The letter says {quote}"
    good = patch(beat.id, "says", "reads")
    proposal = response(patch(beat.id, "wait", "stay"), patch(beat.id, quote, "We wait."),
                        patch(beat.id, "letter", "letter—"), good)
    candidate, review, _ = editor.apply(n, o, {"c02"}, proposal)
    assert review["ops"] == [good]
    assert candidate.chapter("c02").beats[0].text == f"The letter reads {quote}"


@pytest.mark.parametrize("size,extra,accepted", [(24, 1, True), (25, 1, False), (26, 1, False), (29, -4, True)])
def test_sentence_cap(size, extra, accepted):
    n, o = _rich_narration_and_outline()
    beat = n.chapter("c02").beats[0]
    beat.text = "Word " * (size - 1) + "ends."
    proposal = response(patch(beat.id, beat.text, "Word " * (size + extra - 1) + "ends."))
    _, review, _ = editor.apply(n, o, {"c02"}, proposal)
    assert MAX_SENTENCE_WORDS == 25 and bool(review["ops"]) == accepted


def test_cold_open_and_outro_protection_and_full_input():
    n, o = _rich_narration_and_outline()
    opening = n.chapters[0]
    opening.beats.append(store.Beat(n.new_beat_id(), "Let's look closer."))
    n.chapter("c02").beats[1].locked = True
    o.facts[0].conflict = "No agreement on the year."
    issues = validate.validate_narration(n, o)
    text = editor.build_prompt(n, o, {"c01", "c02", "c06"}, issues)
    assert all(b.text in text and b.id in text for c in n.chapters for b in c.beats)
    for expected in ("b0003 locked", "b0004 out of scope", "protected question/bridge", "protected outro",
                     "max_run_over_8", "longest_runs", "f01 [ground, established]", o.facts[0].conflict):
        assert expected in text
    assert "{{" not in text
    proposal = response(patch("b0001", "Why", "When"), patch(opening.beats[-1].id, "closer", "again"),
                        patch(n.chapters[-1].beats[0].id, "Subscribe", "Comment"))
    candidate, review, _ = editor.apply(n, o, {"c01", "c06"}, proposal)
    assert candidate == n and len(review["unresolved"]) == 3


def test_partial_run_reads_all_but_only_patches_requested_chapter(approved, monkeypatch):
    jobs, d = approved
    assert run(jobs, "narration", d, lambda j: generate.run_narration(j, d, MOCK)).state == "done"
    original = store.load_narration(d)
    call = generate.call_model
    prompts = []

    def answer(spec, system, user, job, **kw):
        if system != editor.SYSTEM:
            return call(spec, system, user, job, **kw)
        prompts.append(user)
        n = store.load_narration(d)
        return json.dumps(response(*(patch(n.chapter(cid).beats[0].id, "Look closely", "Look carefully")
                                     for cid in ("c02", "c03")), lost=[2]))

    monkeypatch.setattr(generate, "call_model", answer)
    j = run(jobs, "narration", d, lambda j: generate.run_narration(j, d, MOCK, ["c03"]))
    assert j.state == "done" and len(prompts) == 1
    assert original.chapter("c02").beats[0].text in prompts[0]
    n = store.load_narration(d)
    assert n.chapter("c02") == original.chapter("c02")
    assert n.chapter("c03").beats[0].text.startswith("Look carefully"), j.result.get("unresolved")
    assert j.result["unresolved"][0]["reason"] == "out of scope"
    assert reader.current_review(n)["rev"] == j.result["rev"] == n.rev()
    assert reader.current_review(n)["answer"]["lost"] == [2]


def test_cut_that_drops_assigned_fact_keeps_first_draft(approved, monkeypatch):
    jobs, d = approved
    original = mock._mock_script

    def lose_fact(user, retry, cut=False):
        text = original(user, retry, cut)
        return text.replace("f03", "f02") if cut else text

    monkeypatch.setattr(mock, "_mock_script", lose_fact)
    job = run(jobs, "narration", d, lambda j: generate.run_narration(j, d, MOCK, ["c02"], "[mock:long c02]"))
    assert job.state == "done"
    cut, = job.result["shortened"]
    assert cut["kept"] == "first" and "facts" in cut["why"]
    ch = store.load_narration(d).chapter("c02")
    assert generate.chapter_words(ch) == cut["words"]
    assert any("f03" in b.facts for b in ch.beats)


def test_editor_prompt_changes_fingerprint(tmp_path):
    p = tmp_path / "prompts/narration_editor.md"
    p.parent.mkdir()
    p.write_text("first")
    first = briefing("narration", tmp_path)
    p.write_text("second")
    assert "prompts/narration_editor.md" in first["files"]
    assert briefing("narration", tmp_path)["hash"] != first["hash"]


@pytest.mark.parametrize("kind", ["reading", "case"])
def test_writer_budget_history_and_planner_contracts(tproj, monkeypatch, kind):
    n, o = _rich_narration_and_outline()
    brief = {**prompting.build_brief(tproj), "kind": kind}
    history = prompting.earlier_lines.EarlierLines("another-film", "HistoryMarker", "EarlierAsk")
    monkeypatch.setattr(prompting.earlier_lines, "load", lambda _: [history])
    plan = prompting.build_prompt("outline", tproj, brief=brief, ending_card=None)["user"]
    for rule in ("THE SIX PRINCIPLES", "HOW SURE YOU SOUND", "THE COLD OPEN", "THE GROUND",
                 "THE CHAPTERS", "THE ANSWER", "THE CLOSE", "THE OUTRO", "THE ENDING CARD"):
        assert rule in plan
    for rule in ("THIS VIDEO IS A CASE", "THE ORDER OF TIME", "TIMELINE", "WHOSE CLAIM"):
        assert (rule in plan) == (kind == "case")
    assert "{{" not in plan
    for c in o.chapters:
        prompt = prompting.build_prompt("script", tproj, chapters=[c.id], outline=o, narration=n,
                                        brief=brief, ending_card=None)
        text = prompt["user"]
        assert "BEFORE YOU ANSWER, CHECK THE WHOLE SCRIPT ONCE" not in text
        assert "{{" not in text
        assert ("HistoryMarker" in text) == (c.role in {"cold_open", "outro"})
        assert ("THE ORDER OF TIME" in text) == (kind == "case" and c.role != "outro")
        if c.role == "outro":
            assert "THE SIX PRINCIPLES" not in text and n.chapter("c03").beats[0].text not in text
            assert ">> facts: none | show: the view of the close, held" in text
        # Offline budget on actual prompting.py output, including the fixture's variable content.
        # Whitespace tokens catch repeated checklists without downloading tokenizer data in CI.
        limit = 1500 if c.role == "outro" else (4000 if kind == "case" else 3000)
        assert len((prompt["system"] + "\n" + text).split()) < limit


def test_rejects_lost_qualification_moved_dash_and_new_validation_error(monkeypatch):
    n, o = _rich_narration_and_outline()
    b = n.chapter("c02").beats[0]
    b.text = "If they met here, they would probably dine together — every year."
    validate_original = validate.validate_narration

    def with_extra_error(doc, *args, **kwargs):
        issues = validate_original(doc, *args, **kwargs)
        if "elsewhere" in doc.chapter("c02").beats[0].text:
            issues.append({"level": "error", "code": "new_rule", "beat": b.id})
        return issues

    monkeypatch.setattr(validate, "validate_narration", with_extra_error)
    proposal = response(patch(b.id, "probably", ""), patch(b.id, "would", "will"),
                        patch(b.id, "together — every year", "together every — year"),
                        patch(b.id, "here", "elsewhere"), patch(b.id, "dine", "eat"))
    changed, review, _ = editor.apply(n, o, {"c02"}, proposal)
    assert [item["reason"] for item in review["unresolved"]] == [
        "certainty marker changed", "certainty marker changed", "new em dash", "new_rule"]
    assert changed.chapter("c02").beats[0].text == b.text.replace("dine", "eat")


def test_translated_inscription_and_numeric_detail_are_preserved():
    n, o = _rich_narration_and_outline()
    b = n.chapter("c02").beats[0]
    b.text = "The panel dates to 1449. In English it says, Petrus Christus made me."
    good = patch(b.id, "panel dates to", "panel is from")
    candidate, review, _ = editor.apply(n, o, {"c02"}, response(
        patch(b.id, "1449", "1450"), patch(b.id, "made", "painted"), good))
    assert review["ops"] == [good]
    assert candidate.chapter("c02").beats[0].text == b.text.replace("panel dates to", "panel is from")


def test_closing_view_cited_in_wrong_beat_needs_structural_retry(tproj):
    n, o = _rich_narration_and_outline()
    chapter = n.chapter("c05")
    o.facts[0].certainty = "view"
    chapter.beats.append(store.Beat(n.new_beat_id(), "The light fades."))
    problems = generate._structural_problems(chapter, o, o.chapter("c05"), {}, None, tproj)
    assert any("the close must end on the view" in p for p in problems)


@pytest.mark.parametrize("before,after", [
    ("The detail may imply that he stayed.", "The detail could mean that he stayed."),
    ("Or he may have painted it twice.", "He might instead have painted it twice."),
    ("He probably stayed in Bruges.", "He likely stayed in Bruges."),
    ("Their convex lenses may stress depth. Or they may simply reflect light.",
     "Their convex lenses may stress depth, or simply reflect light."),
    ("He probably stayed. He probably painted it.", "He probably stayed and painted it."),
])
def test_certainty_marker_equivalents_and_merged_hedges_allowed(before, after):
    n, o = _rich_narration_and_outline()
    b = n.chapter("c02").beats[0]
    b.text = before
    good = patch(b.id, before, after)
    changed, review, _ = editor.apply(n, o, {"c02"}, response(good))
    assert review["ops"] == [good]
    assert review["unresolved"] == []
    assert changed.chapter("c02").beats[0].text == after


@pytest.mark.parametrize("before,after", [
    ("The detail may suggest a date.", "The detail suggests a date."),
    ("He may stay. She may leave.", "He stays. She leaves."),
    ("He may stay. She may leave.", "He may stay. She leaves."),
    ("He may stay, and he may paint. He may leave.", "He may stay, paint, and leave."),
    ("He probably stayed. He probably painted it.", "He probably stayed. He painted it."),
    ("He stayed in Bruges.", "He might have stayed in Bruges."),
    ("He may stay.", "He may stay and might leave."),
    ("He probably stayed in Bruges.", "He might have stayed in Bruges."),
    ("He would stay in Bruges.", "He may stay in Bruges."),
    ("If he stayed, he painted it.", "When he stayed, he painted it."),
    ("He would stay in Bruges.", "He stayed in Bruges."),
])
def test_certainty_marker_drops_inserts_and_cross_bucket_swaps_rejected(before, after):
    n, o = _rich_narration_and_outline()
    b = n.chapter("c02").beats[0]
    b.text = before
    changed, review, _ = editor.apply(n, o, {"c02"}, response(patch(b.id, before, after)))
    assert review["ops"] == []
    assert [item["reason"] for item in review["unresolved"]] == ["certainty marker changed"]
    assert changed.chapter("c02").beats[0].text == before
