import pytest

from bti.script import validate
from bti.script.brief import build_brief
from bti.script.store import Beat
import functools

from script_helpers import make_narration as _mk, make_outline, words

make_narration = functools.partial(_mk, per_chapter=4)


def codes(issues, level=None):
    return sorted(i["code"] for i in issues if level is None or i["level"] == level)


def good():
    n = make_narration((84, 200, 100))
    # The synthetic opening is within 35–90 words and ends on a question.
    n.chapters[0].beats[-1].text = n.chapters[0].beats[-1].text[:-1] + "?"
    n.chapters[1].beats[-1].facts = ["f02"]                         # every fact a chapter lists is told there
    return n, make_outline(approved=True)


def test_a_clean_narration_has_no_errors_or_warnings():
    n, o = good()
    iss = validate.validate_narration(n, o)
    assert codes(iss, "error") == [] and set(codes(iss, "warning")) <= {"fact_said_too_often", "return_same_words", "sentence_repeated", "i_too_few", "closing_too_long", "answer_too_long", "ending_too_long", "cold_open_bridge_missing"}
    assert "length" in codes(iss, "info")
    assert not validate.blocking(iss)


def test_error_chapter_missing():
    n, o = good()
    n.chapters.pop(1)
    iss = validate.validate_narration(n, o)
    assert "chapter_missing" in codes(iss, "error")
    n2, _ = good()
    n2.chapters[0].beats.clear()                                   # present but empty is its own error (R3U-002)
    iss2 = validate.validate_narration(n2, o)
    assert "empty_chapter" in codes(iss2, "error") and "chapter_missing" not in codes(iss2, "error")
    assert [i["args"]["chapter"] for i in iss2 if i["code"] == "empty_chapter"] == [o.chapters[0].id]


def test_error_empty_beat():
    n, o = good()
    n.chapters[0].beats[0].text = "   "
    iss = validate.validate_narration(n, o)
    assert "empty_beat" in codes(iss, "error")


@pytest.mark.parametrize("bad", ["[PAUSE] And so it begins.", "## c01 COLD OPEN", ">> facts: f01", "This is **bold** text.",
                                 "See PAY-07 for more.", "As f03 says.", "A <b>tag</b> inside.", "Wait (pause) for it.",
                                 "- a list marker", "Show: the mirror", "a | table", "`code`"])
def test_error_markup_in_text(bad):
    n, o = good()
    n.chapters[0].beats[0].text = "Good spoken words here. " + bad if not bad.startswith(("#", ">", "-")) else bad
    iss = validate.validate_narration(n, o)
    assert "markup_in_text" in codes(iss, "error"), bad


def test_plain_text_is_not_markup():
    for ok in ("In 1434, Jan van Eyck painted it, and he signed it.", "He said it cost 82 pounds.", "A well-known artist's style."):
        assert validate.markup_in(ok) is None


def test_error_words_under_70_percent_and_warning_off_target():
    o = make_outline(approved=True)                                 # target 400
    n = make_narration((60, 120, 60))                               # 240 words = 60%
    assert "words_under" in codes(validate.validate_narration(n, o), "error")
    n = make_narration((134, 268, 134))                             # 536 = 134%: inside the 35% over-budget window
    assert "words_off_target" not in codes(validate.validate_narration(n, o))
    n = make_narration((136, 272, 136))                             # 544 = 136%: no error, more than 35% over target
    iss = validate.validate_narration(n, o)
    assert "words_under" not in codes(iss, "error") and "words_off_target" in codes(iss, "warning")
    assert next(i for i in iss if i["code"] == "words_off_target")["message"] == "544 words; the outline budgets 400 words (more than 35% over)."
    n = make_narration((70, 140, 70))                               # 280 = 70%: inside the 30% window
    assert "words_off_target" not in codes(validate.validate_narration(n, o))
    n = make_narration((100, 200, 100))
    assert "words_off_target" not in codes(validate.validate_narration(n, o))
    n = make_narration((140, 280, 140))                             # 560 = 140%
    assert "words_off_target" in codes(validate.validate_narration(n, o), "warning")


def test_error_stale_outline_approval():
    n, o = good()
    assert validate.outline_gate(o) is None
    o.thesis += " (edited after approval)"
    iss = validate.validate_narration(n, o)
    assert "outline_stale" in codes(iss, "error")
    o.approval = {"approved": False, "sha1": None, "approved_at": None}
    assert "outline_not_approved" in codes(validate.validate_narration(n, o), "error")
    assert "outline_missing" in codes(validate.validate_narration(n, None), "error")


def test_warning_chapter_off_budget_only_for_body_chapters_outside_the_window():
    o = make_outline(approved=True)                                  # c01 cold open, c02 the answer (right before the closing), c03 closing
    n = make_narration((40, 100, 160))                               # far off every budget: the three have their own checks
    assert "chapter_off_budget" not in codes(validate.validate_narration(n, o))
    o.chapters[2].role = "chapter"                                   # no closing: c02 and c03 are body chapters
    n = make_narration((100, 100, 100))                              # c02 budget 200, has 100 = 50%
    iss = validate.validate_narration(n, o)
    w = [i for i in iss if i["code"] == "chapter_off_budget"]
    assert [i["chapter"] for i in w] == ["c02"]
    assert w[0]["message"] == "Chapter c02 THE ROOM has 100 words; its budget is 200 (outside 140 to 260)."
    for size in (140, 260):                                          # -30% and +30% are inside the window
        assert "chapter_off_budget" not in codes(validate.validate_narration(make_narration((100, size, 100)), o))
    for size in (136, 268):
        assert "chapter_off_budget" in codes(validate.validate_narration(make_narration((100, size, 100)), o))


def test_warning_beat_over_90_words():
    n, o = good()
    n.chapters[1].beats[0].text = words(91)
    iss = validate.validate_narration(n, o)
    assert [i["beat"] for i in iss if i["code"] == "beat_too_long"] == [n.chapters[1].beats[0].id]
    n.chapters[1].beats[0].text = words(90)
    assert "beat_too_long" not in codes(validate.validate_narration(n, o))


def test_unknown_fact_and_no_show_are_warnings_unknown_chapter_is_an_error():
    n, o = good()
    n.chapters[0].beats[0].facts = ["f01", "f77"]
    n.chapters[0].beats[1].show = []
    n.chapters.append(type(n.chapters[0])("c09", "chapter", "EXTRA", False, [Beat("b0099", "x")]))
    iss = validate.validate_narration(n, o)
    assert {"unknown_fact", "no_show"} <= set(codes(iss, "warning"))
    assert "chapter_not_in_outline" in codes(iss, "error")           # round 2 (R2B-001): a chapter the outline lacks blocks approval


def test_warning_spoken_chars_is_a_warning_only():
    n, o = good()
    n.chapters[0].beats[0].text = "Jan van Eyck (the painter) arrived; he stayed. " + words(20)
    iss = validate.validate_narration(n, o)
    assert "spoken_chars" in codes(iss, "warning") and "markup_in_text" not in codes(iss, "error")

    # Colons and em/en dashes are allowed for natural spoken pacing without triggering spoken_chars
    n2, o2 = good()
    n2.chapters[0].beats[0].text = "But one detail didn't fit: the clothes — and the weave."
    iss2 = validate.validate_narration(n2, o2)
    assert "spoken_chars" not in codes(iss2, "warning") and "markup_in_text" not in codes(iss2, "error")


def test_info_source_share_and_overlap(tproj):
    b = build_brief(tproj)
    n, o = good()
    o.facts[0].sources = ["PAY-01", "PAY-02"]
    n.chapters[0].beats[0].text = ("The mirror hangs on the back wall and shows two people who are not in front of us. " + "plus a little more of our own. ")
    iss = validate.validate_narration(n, o, brief=b)
    share = next(i for i in iss if i["code"] == "source_share")
    assert "PAY 2/3" in share["message"]
    ov = next(i for i in iss if i["code"] == "overlap")
    assert ov["level"] == "info"                                           # never a gate
    assert validate.source_overlap(n, b) > 0.04


def test_sentence_profile_is_information():
    n, o = good()
    for c in n.chapters:
        for b in c.beats:
            b.text = " ".join(["Word " * 40 + "end."] * 1)             # one 41-word sentence per beat
    iss = validate.validate_narration(n, o)
    prof = [i for i in iss if i["code"] == "sentence_profile"]
    assert prof and all(i["level"] == "info" for i in prof)


def test_outline_validation():
    o = make_outline()
    o.chapters[1].role = "ground"
    assert validate.blocking(validate.validate_outline(o)) == []
    o.thesis, o.chapters[0].title, o.chapters[1].word_budget = "", "", 0
    o.chapters.append(type(o.chapters[0])("c01", "chapter", "dup", False, "", 10))
    errs = codes(validate.validate_outline(o), "error")
    assert {"no_thesis", "chapter_no_title", "chapter_no_budget", "duplicate_chapter"} <= set(errs)
    assert "no_chapters" in codes(validate.validate_outline(type(o)()), "error")
    o2 = make_outline()
    o2.facts[1].conflict = None
    o2.facts[0].sources = []
    o2.chapters[0].facts = ["f01", "f42"]
    w = codes(validate.validate_outline(o2, {"paragraph_ids": ["PAY-01"]}), "warning")
    assert {"fact_no_source", "disputed_no_conflict", "unknown_fact"} <= set(w)


def test_outline_source_excluded(tproj):
    from bti.script.brief import build_brief, save_options
    save_options(tproj, {"exclude": ["hodge_aid"]})
    b = build_brief(tproj)
    o = make_outline()
    o.chapters[1].role = "ground"

    # Fact cites one excluded source and one active source -> warning "source_excluded"
    o.facts[0].sources = ["PAY-01", "HOD-01"]
    iss = validate.validate_outline(o, b)
    assert "source_excluded" in codes(iss, "warning")
    assert not any(i["code"] == "source_excluded" and i["level"] == "error" for i in iss)
    assert not validate.blocking(iss)

    # Fact cites ONLY excluded source(s) -> error "source_excluded" (blocking approval)
    o.facts[0].sources = ["HOD-01", "HOD-02"]
    iss_err = validate.validate_outline(o, b)
    assert any(i["code"] == "source_excluded" and i["level"] == "error" for i in iss_err)
    blockers = validate.blocking(iss_err)
    assert any(i["code"] == "source_excluded" for i in blockers)


def test_warning_long_sentence_and_median_summary():
    from bti.script.stats import MAX_SENTENCE_WORDS
    n, o = good()
    # Beat with a sentence <= the limit has no warning
    n.chapters[0].beats[0].text = " ".join(["Word"] * MAX_SENTENCE_WORDS) + "."
    iss = validate.validate_narration(n, o)
    assert "long_sentence" not in codes(iss, "warning")

    # Beat with a sentence > the limit (one number: stats.MAX_SENTENCE_WORDS, 25) triggers warning "long_sentence"
    n.chapters[0].beats[0].text = " ".join(["Word"] * (MAX_SENTENCE_WORDS + 1)) + "."
    iss2 = validate.validate_narration(n, o)
    assert "long_sentence" in codes(iss2, "warning")
    long_iss = [i for i in iss2 if i["code"] == "long_sentence"]
    assert len(long_iss) == 1
    assert long_iss[0]["beat"] == n.chapters[0].beats[0].id
    assert long_iss[0]["chapter"] == n.chapters[0].id
    assert not validate.blocking(long_iss)  # warning, not error

    # Summary line with median sentence length
    med_iss = [i for i in iss2 if i["code"] == "sentence_median"]
    assert len(med_iss) == 1
    assert med_iss[0]["level"] == "info"
    assert "Median sentence length" in med_iss[0]["message"]




def test_outline_reports_the_shared_birth_statement():
    from bti.script.store import Fact, Outline

    outline = Outline(facts=[
        Fact("f02", "Rembrandt van Rijn, born in Leiden in 1606 and trained in Leiden..."),
        Fact("f27", "When Rembrandt was born in Leiden in 1606, the war had all but stopped"),
    ])
    overlap, = [i for i in validate.validate_outline(outline) if i["code"] == "facts_overlap"]
    assert overlap["level"] == "warning"
    assert overlap["facts"] == ["f02", "f27"]
    assert "f02" in overlap["message"] and "f27" in overlap["message"]
    assert "born in leiden in 1606" in overlap["message"]


@pytest.mark.parametrize("shared,painting", [
    ("it was so that they", {}),
    ("Juan de la Cruz y García", {}),
    ("the return of the prodigal son", {"title": "The Return of the Prodigal Son"}),
])
def test_outline_ignores_names_titles_and_stop_words(shared, painting):
    from bti.script.store import Fact, Outline

    outline = Outline(facts=[Fact("f01", f"First {shared} walked left."), Fact("f02", f"Then {shared} came back.")])
    assert "facts_overlap" not in codes(validate.validate_outline(outline, {"painting": painting}))


def test_a_chapter_title_too_long_for_the_card_is_warned_shrunk_or_dropped():
    """Fix 4-B: only the length is judged. A title that the chapter mark shrinks is tolerated; one it cannot draw at all is its own code."""
    o = make_outline()
    assert not [i for i in validate.validate_outline(o) if i["code"].startswith("chapter_title_")]
    o.chapters[1].title = "THE MERCHANT WHO WANTED TO BE SEEN BY THE WHOLE OF BRUGES AND BEYOND"
    got = [i for i in validate.validate_outline(o) if i["code"].startswith("chapter_title_")]
    assert [(i["code"], i["level"], i["chapter"]) for i in got] == [("chapter_title_shrunk", "warning", "c02")]
    o.chapters[1].title = "WORD " * 40
    got = [i for i in validate.validate_outline(o) if i["code"].startswith("chapter_title_")]
    assert [i["code"] for i in got] == ["chapter_title_dropped"]
    o.chapters[0].title = "WORD " * 40                    # a chapter without a card shows no title on screen: not judged
    assert [i["chapter"] for i in validate.validate_outline(o) if i["code"].startswith("chapter_title_")] == ["c02"]
