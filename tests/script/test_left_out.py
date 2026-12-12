"""Fix 7-A: the LEFT OUT lines of an outline (things a viewer can see that the sources explain and no chapter tells) are read, kept and shown to
the owner beside the NOTE lines, and never given to the narration."""
from bti.script import store, validate
from bti.script.parse import parse_outline
from bti.script.prompting import build_prompt, render_outline
from script_helpers import make_outline

BASE = ("OUTLINE\nTHESIS: T\nHOOKS\nh1: a\nHOOK CHOICE: h1\nFACTS\nf01 | established | PAY-01 | A fact.\n"
        "CHAPTERS\n## c01 COLD OPEN\nBUDGET: 100\nFACTS: f01\n## c02 GROUND\nROLE: ground\nCARD: yes\nBUDGET: 100\nFACTS: f01\nSHOW: the whole painting\n")
LINES = ("NOTE: Paragraph PAY-02 seems to describe another painting.\n"
         "LEFT OUT: the carved figures on the bench | HOD-11 | a third detail in a chapter that holds two\n"
         "- Left-out: the saint on the chair | HOD-12, HOD-13\n"
         "LEFT OUT: the brush on the wall | no source explains its use\n")


def test_left_out_lines_are_read_with_thing_ids_and_reason():
    r = parse_outline(BASE + LINES + "TARGET WORDS: 200")
    assert r.ok
    o = r.outline
    assert o.left_out == [
        {"thing": "the carved figures on the bench", "sources": ["HOD-11"], "reason": "a third detail in a chapter that holds two"},
        {"thing": "the saint on the chair", "sources": ["HOD-12", "HOD-13"], "reason": ""},
        {"thing": "the brush on the wall", "sources": [], "reason": "no source explains its use"},
    ]
    assert o.notes == ["Paragraph PAY-02 seems to describe another painting."]          # the NOTE lines are untouched and not used up
    assert o.chapters[-1].show == ["the whole painting"]                                # before the fix the lines fell into the last SHOW
    assert all("carved" not in f.claim for f in o.facts)                                # never a fact of the table


def test_an_outline_without_left_out_lines_stays_valid_and_keeps_its_revision():
    plain = parse_outline(BASE + "TARGET WORDS: 200").outline
    assert plain.left_out == [] and "left_out" not in plain.to_dict()
    o = make_outline()
    rev = o.rev()
    assert store.Outline.from_dict(o.to_dict()).rev() == rev
    assert store.doc_problem("outline", o.to_dict()) is None


def test_left_out_is_kept_through_the_store_and_checked_as_a_document():
    o = parse_outline(BASE + LINES + "TARGET WORDS: 200").outline
    d = o.to_dict()
    assert store.doc_problem("outline", d) is None
    back = store.Outline.from_dict(d)
    assert back.left_out == o.left_out and back.rev() == o.rev()
    assert store.doc_problem("outline", {**d, "left_out": "x"}) is not None
    assert store.doc_problem("outline", {**d, "left_out": [{"thing": ""}]}) is not None
    assert store.doc_problem("outline", {**d, "left_out": [{"thing": "t", "sources": "HOD-1"}]}) is not None
    assert store.doc_problem("outline", {**d, "left_out": [{"thing": "t"}] * (store.MAX_LEFT_OUT + 1)}) is not None


def test_left_out_is_shown_among_the_checks_as_info_beside_the_notes():
    o = parse_outline(BASE + LINES + "TARGET WORDS: 200").outline
    iss = validate.validate_outline(o)
    lo = [i for i in iss if i["code"] == "outline_left_out"]
    assert [i["level"] for i in lo] == ["info"] * 3                                     # not a problem: never counted, never stops an automatic run
    assert lo[0]["message"] == "Left out: the carved figures on the bench (HOD-11): a third detail in a chapter that holds two"
    assert lo[0]["thing"] == "the carved figures on the bench" and lo[0]["sources"] == ["HOD-11"]
    assert [i["code"] for i in iss if i["code"] == "outline_note"] == ["outline_note"]


def test_left_out_never_reaches_the_narration_prompt(tproj):
    o = parse_outline(BASE + LINES + "TARGET WORDS: 200").outline
    assert "carved figures" not in render_outline(o) and "LEFT OUT" not in render_outline(o)
    o2 = make_outline(approved=True)
    o2.left_out = [{"thing": "the carved figures on the bench", "sources": ["HOD-11"], "reason": "a third detail"}]
    t = build_prompt("script", tproj, outline=o2)["text"]
    assert "carved figures" not in t and "HOD-11" not in t
