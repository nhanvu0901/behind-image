"""Tests for label_too_long and optional word validation in bti.visual.validate."""
from __future__ import annotations

from bti.visual.validate import label_exceeds_word_limit, validate


def _script_with_labels(labels):
    words = [
        {"w": "Among", "s": 0.0, "e": 0.4},
        {"w": "them", "s": 0.4, "e": 0.8},
        {"w": "are", "s": 0.8, "e": 1.2},
        {"w": "three", "s": 1.2, "e": 1.8},
        {"w": "scenes.", "s": 1.8, "e": 3.0},
    ]
    timing = {"duration": 3.0, "words": words, "beats": [{"id": "b1", "w0": 0, "w1": 5}]}
    picks = {
        "main_asset": "A",
        "assets": {
            "A": {
                "regions": {
                    "R1": {"label": "first"},
                    "R2": {"label": "second"},
                    "R3": {"label": "third"},
                }
            }
        },
    }
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "n", "timing": "t"},
        "cast": [],
        "wanted": [],
        "moments": [
            {
                "id": "m1", "line": "b1", "w0": 0, "w1": 5, "about": None,
                "show": {"whole": True}, "move": "hold", "from": "whole",
                "say": [{"labels": labels}], "why": "Nhãn các phần.",
            }
        ],
    }
    return visual, timing, picks


def test_label_word_limit_accepts_short_names_and_refuses_long_descriptions():
    for ok in ("Flagellation", "Crucifixion", "Entombment", "Resurrection", "Agony in the Garden", "Descent from the Cross"):
        assert not label_exceeds_word_limit(ok), ok
    for bad in ("Christ praying in the garden", "Christ taken down from the cross", "Four plain content words", "A very long label"):
        assert label_exceeds_word_limit(bad), bad


def test_validate_reports_label_too_long_with_actionable_code_and_fix():
    v_ok, t, p = _script_with_labels([
        {"region": "R1", "text": "Agony in the Garden", "word": 1},
        {"region": "R2", "text": "Flagellation", "word": 2},
        {"region": "R3", "text": "Descent from the Cross", "word": 4},
    ])
    assert not [i for i in validate(v_ok, t, p) if i.get("level") != "review"]

    v_bad, t, p = _script_with_labels([
        {"region": "R1", "text": "Christ praying in the garden"},
        {"region": "R2", "text": "Flagellation"},
        {"region": "R3", "text": "Four plain content words"},
    ])
    issues = [i for i in validate(v_bad, t, p) if i.get("code") == "label_too_long"]
    assert len(issues) == 2
    assert issues[0]["rule"] == "V12" and issues[0]["moment"] == "m1" and issues[0]["region"] == "R1"
    assert issues[0]["args"]["max_words"] == 3 and issues[0]["fix"]
    assert issues[1]["region"] == "R3"


def test_validate_accepts_facts_claims_for_v12_and_checks_label_word_span():
    v, t, p = _script_with_labels([
        {"region": "R1", "text": "Agony in the Garden", "word": 1},
        {"region": "R2", "text": "Flagellation", "word": 2},
        {"region": "R3", "text": "Crucifixion", "word": 4},
    ])
    # Without facts, proper names missing from narration/regions raise V12 review remarks.
    no_facts = [i for i in validate(v, t, p) if i.get("rule") == "V12" and i.get("level") == "review"]
    assert len(no_facts) == 3

    # With facts dict or claims list containing the proper names, V12 raises zero remarks.
    facts_dict = {"f31": "Ten roundels show the Agony in the Garden, the Flagellation and the Crucifixion."}
    assert not [i for i in validate(v, t, p, facts=facts_dict) if i.get("rule") == "V12"]
    facts_list = [{"id": "f31", "claim": "Scenes include Agony in the Garden, Flagellation, and Crucifixion."}]
    assert not [i for i in validate(v, t, p, facts=facts_list) if i.get("rule") == "V12"]

    # An unbacked label still raises a V12 review remark; out-of-moment word raises an error.
    v_out, t, p = _script_with_labels([
        {"region": "R1", "text": "Agony in the Garden", "word": 5},
        {"region": "R2", "text": "Invented", "word": 2},
        {"region": "R3", "text": "Crucifixion", "word": 4},
    ])
    out_issues = validate(v_out, t, p, facts=facts_dict)
    assert any(i.get("level", "error") == "error" and "inside the moment" in i["message"] for i in out_issues)
    assert any(i.get("level") == "review" and "Invented" in i["message"] for i in out_issues)
