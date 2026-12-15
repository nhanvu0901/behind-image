"""Tests for pointseq: shared shot_min_s floor, point_word_not_name, and named_not_seen viewer review."""
from __future__ import annotations

import numpy as np
from bti.auto_run import checks
from bti.visual.review import prepare_sheets, review_and_repair
from bti.visual.validate import validate


def _doc_and_timing():
    words = [
        {"w": "The", "s": 0.0, "e": 0.3},
        {"w": "tiny", "s": 0.3, "e": 0.6},
        {"w": "candle", "s": 0.6, "e": 1.1},
        {"w": "burns", "s": 1.1, "e": 1.6},
        {"w": "brightly.", "s": 1.6, "e": 2.6},
        {"w": "Details", "s": 2.6, "e": 3.1},
        {"w": "carry", "s": 3.1, "e": 3.6},
        {"w": "an", "s": 3.6, "e": 4.0},
        {"w": "argument", "s": 4.0, "e": 4.7},
        {"w": "here.", "s": 4.7, "e": 5.5},
    ]
    timing = {"duration": 5.5, "words": words, "beats": [{"id": "b1", "w0": 0, "w1": 5}, {"id": "b2", "w0": 5, "w1": 10}]}
    picks = {
        "main_asset": "A",
        "assets": {
            "A": {
                "regions": {
                    "CANDLE": {"label": "lit candle"},
                    "ROUNDELS_WOMAN": {"label": "roundels beside the woman"},
                }
            }
        },
    }
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "n", "timing": "t"},
        "cast": [
            {"id": "candle", "kind": "thing", "name": "lit candle", "also": ["candle"], "strip": False, "sub": "", "shown_by": [{"region": "CANDLE"}]},
            {"id": "tiny_details", "kind": "idea", "name": "tiny details", "also": [], "strip": False, "sub": "", "shown_by": []},
        ],
        "wanted": [],
        "moments": [
            {"id": "m1", "line": "b1", "w0": 0, "w1": 5, "about": "candle", "show": {"region": "CANDLE"}, "move": "hold", "from": "whole",
             "say": [{"point": [{"region": "CANDLE", "word": 1}]}], "why": "Ngọn nến."},
            {"id": "m2", "line": "b2", "w0": 5, "w1": 10, "about": "tiny_details", "show": {"region": "ROUNDELS_WOMAN"}, "move": "hold", "from": "previous",
             "say": [], "why": "Chi tiết nhỏ."},
        ],
    }
    return visual, timing, picks


def test_v2_uses_style_shot_min_s_and_refuses_short_moment():
    visual, timing, picks = _doc_and_timing()
    # Shorten m1 to 1.8s (0.0..1.8) -> refused under gae's 2.5s floor, accepted under custom 1.6s style.
    timing["words"][4]["e"] = 1.8
    timing["words"][5]["s"] = 1.8
    assert any(i["rule"] == "V2" for i in validate(visual, timing, picks))
    assert not any(i["rule"] == "V2" for i in validate(visual, timing, picks, style={"compose": {"shot_min_s": 1.6}}))


def test_point_word_not_name_accepts_naming_word_and_refuses_idea_or_mismatch():
    visual, timing, picks = _doc_and_timing()
    # word 1 ("tiny") + 1 == word 2 ("candle") -> matches cast "candle"
    assert not [i for i in validate(visual, timing, picks) if i.get("code") == "point_word_not_name"]

    # Word 0 ("The", "tiny", "candle") -> word+2 is "candle", still valid.
    visual["moments"][0]["say"] = [{"point": [{"region": "CANDLE", "word": 0}]}]
    assert not [i for i in validate(visual, timing, picks) if i.get("code") == "point_word_not_name"]

    # Word 3 ("burns") does not name CANDLE.
    visual["moments"][0]["say"] = [{"point": [{"region": "CANDLE", "word": 3}]}]
    bad = [i for i in validate(visual, timing, picks) if i.get("code") == "point_word_not_name"]
    assert len(bad) == 1 and bad[0]["moment"] == "m1" and bad[0]["region"] == "CANDLE" and bad[0]["fix"]

    # Pointer on an idea moment (like m100 "Details" -> ROUNDELS_WOMAN) is refused.
    visual["moments"][0]["say"] = [{"point": [{"region": "CANDLE", "word": 2}]}]
    visual["moments"][1]["say"] = [{"point": [{"region": "ROUNDELS_WOMAN", "word": 5}]}]
    idea_bad = [i for i in validate(visual, timing, picks) if i.get("code") == "point_word_not_name"]
    assert len(idea_bad) == 1 and idea_bad[0]["moment"] == "m2" and idea_bad[0]["args"]["word"] == "Details"

    # Region's own identifier words (e.g. CHANDELIER held by cast member "candle") still satisfy the naming match.
    visual["cast"].append({"id": "holder", "kind": "thing", "name": "holder", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "CHANDELIER"}]})
    picks["assets"]["A"]["regions"]["CHANDELIER"] = {"label": "Đèn chùm"}
    timing["words"][0]["w"] = "chandelier"
    visual["moments"][0].update(about="holder", say=[{"point": [{"region": "CHANDELIER", "word": 0}]}])
    visual["moments"][1]["say"] = []
    assert not [i for i in validate(visual, timing, picks) if i.get("code") == "point_word_not_name"]


def test_prepare_sheets_renders_one_frame_per_naming_moment_and_handles_named_not_seen(tmp_path):
    visual, timing, picks = _doc_and_timing()
    visual["moments"][1].update(about="candle2", show={"region": "ROUNDELS_WOMAN"}, say=[{"point": [{"region": "ROUNDELS_WOMAN", "word": 5}]}])
    visual["cast"].append({"id": "candle2", "kind": "thing", "name": "roundels", "also": ["Details"], "strip": False, "sub": "", "shown_by": [{"region": "ROUNDELS_WOMAN"}]})
    times = []

    class Project:
        def timing(self):
            return timing

        def resolve(self):
            return {"shots": [{"id": "s_m1", "moment": "m1", "_t0": 0.0, "_t1": 5.5, "overlays": []}]}

        def frame_at(self, t, width):
            times.append(round(t, 2))
            return np.zeros((360, 640, 3), dtype=np.uint8)

    sb = {"assets": picks["assets"], "compose_notes": [{"moment": "m2", "what": "joined"}]}
    rows, sheets = prepare_sheets(Project(), visual, sb, tmp_path)
    assert len(sheets) == 1
    assert len(rows) == 1 and len(rows[0]["frames"]) == 5
    assert rows[0]["moments"] == ["m1", "m2"]
    assert rows[0]["frames"][3]["moment"] == "m1" and rows[0]["frames"][3]["thing"] == "lit candle"
    assert rows[0]["frames"][4]["moment"] == "m2" and rows[0]["frames"][4]["thing"] == "roundels"
    assert sorted(times) == sorted([0.82, 2.75, 4.67, 0.6, 2.9])  # word 1 (0.3) + 0.3, word 5 (2.6) + 0.3; drawn in parallel
    assert rows[0]["compose_notes"] == [{"moment": "m2", "what": "joined"}]

    edits = []
    def review(ids):
        return {"shots": [{"id": s, "problems": [{"code": "named_not_seen", "detail": "Nến bị tối."}]} for s in ids]}

    def edit(ids, instruction):
        edits.append((ids, instruction))
        return {"changed": ["s_m1"], "missing": {}}

    res = review_and_repair(lambda: rows, review, edit)
    assert len(edits) == 2 and edits[0][0] == ["m1", "m2"]
    assert res["warnings"][0]["code"] == "review_picture_mismatch"
    assert checks.vet("storyboard", res["warnings"])[0] != "ok"


def test_shared_view_uses_labels_for_multiple_named_regions():
    visual, timing, picks = _doc_and_timing()
    first, second = visual["moments"][:2]
    first["show"] = second["show"] = {"whole": True}
    timing["words"][first["w0"]]["w"] = "Candle"
    timing["words"][second["w0"]]["w"] = "Roundels"
    labels = [{"region": "CANDLE", "text": "Candle", "word": first["w0"]},
              {"region": "ROUNDELS_WOMAN", "text": "Roundels", "word": second["w0"]}]
    for m, label in zip((first, second), labels):
        m["say"] = [{"point": [{"region": label["region"], "word": label["word"]}]}]
    assert any(i.get("code") == "use_labels" for i in validate(visual, timing, picks))
    for m, label in zip((first, second), labels):
        m["say"] = [{"labels": [label]}]
    assert not [i for i in validate(visual, timing, picks)
                if i.get("code") in {"use_labels", "label_needs_group", "label_word_not_name"} or i["rule"] == "shape"]
