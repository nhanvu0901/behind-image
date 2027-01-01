from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from bti.shorts.plan import (
    ShortError,
    generate_plan,
    load_resources,
    resolve_animation_ids,
    validate_plan,
    verify_grounding,
)

NEED_FFPROBE = pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="ffmpeg/ffprobe unavailable")


def _set_word_count(plan: dict, target: int) -> dict:
    p = copy.deepcopy(plan)
    # Put all non-CTA words across beats in <= 15-word sentences
    words = [f"word{i}" for i in range(target - 8)]
    p["beats"] = []
    # Split into chunks of 10 words
    idx = 0
    beat_no = 1
    while idx < len(words):
        chunk = words[idx:idx + 10]
        p["beats"].append({"id": f"s{beat_no:02d}", "text": " ".join(chunk) + ".", "facts": ["f16"]})
        idx += 10
        beat_no += 1
    cta_id = f"s{beat_no:02d}"
    p["beats"].append({"id": cta_id, "text": "Tap the related video for the full story.", "facts": []})
    p["shots"] = [
        {"beats": [p["beats"][0]["id"]], "layout": "hook", "variant": "hook_scan", "region": "CLOSEST_HUNTER_TRACKS"},
        {"beats": [b["id"] for b in p["beats"][1:-1]], "layout": "full_bleed", "region": "HUNTERS_AND_TREES"},
        {"beats": [cta_id], "layout": "cta_handoff", "region": "CLOSING_WINTER_VALLEY"},
    ]
    return p


@NEED_FFPROBE
def test_option_a_validates_cleanly(short_project, hunters_outline, hunters_narration, option_a):
    rep = validate_plan(option_a, short_project, hunters_outline, check_media=True)
    assert rep["ok"] is True
    assert rep["words"] == 94
    assert rep["warnings"] == []
    assert rep["media_durations"][3] > 17.0

    grep = verify_grounding(option_a, hunters_outline, hunters_narration)
    assert grep["unsupported"] == []
    assert grep["semantic_checked"] is False
    assert grep["facts_valid"] is False  # deterministic alone cannot prove semantic validity


def test_word_count_boundaries(short_project, hunters_outline, option_a):
    for bad in (79, 126):
        with pytest.raises(ShortError) as ei:
            validate_plan(_set_word_count(option_a, bad), short_project, hunters_outline, check_media=False)
        assert ei.value.code == "short_plan_invalid"

    for good in (80, 125):
        rep = validate_plan(_set_word_count(option_a, good), short_project, hunters_outline, check_media=False)
        assert rep["words"] == good
        assert rep["warnings"] == [f"word_count_off_target:{good}"]


def test_sentence_21_words_rejected(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["beats"][2]["text"] = " ".join(["paint"] * 21) + "."
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"


def test_em_dash_rejected(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["beats"][2]["text"] = "Three hunters \u2014 walking downhill past bare trees."
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"


def test_unknown_field_and_bad_cta_rejected(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["extra"] = 1
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"

    p2 = copy.deepcopy(option_a)
    p2["cta_text"] = "Watch more"
    with pytest.raises(ShortError) as ei:
        validate_plan(p2, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"


def test_unknown_fact_rejected(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["beats"][0]["facts"] = ["f99"]
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_unknown_fact"


def test_non_cta_empty_facts_rejected(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["beats"][0]["facts"] = []
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"


def test_box_validation_and_unknown_region(short_project, hunters_outline, option_a):
    p = copy.deepcopy(option_a)
    p["shots"][1]["region"] = "NO_SUCH_REGION"
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_region_missing"

    for bad_box in ([0.5, 0.2, 0.5, 0.8], [-0.1, 0.2, 0.5, 0.8], [0.1, 0.2, 1.2, 0.8], [True, 0.2, 0.5, 0.8], [0.1, float("nan"), 0.5, 0.8]):
        p2 = copy.deepcopy(option_a)
        p2["shots"][1]["region"] = bad_box
        with pytest.raises(ShortError) as ei:
            validate_plan(p2, short_project, hunters_outline, check_media=False)
        assert ei.value.code == "short_region_missing"

    p3 = copy.deepcopy(option_a)
    p3["shots"][1]["region"] = [0.1, 0.1, 0.5, 0.9]
    assert validate_plan(p3, short_project, hunters_outline, check_media=False)["ok"] is True


def test_missing_media_and_path_traversal(short_project, hunters_outline, option_a, tmp_path):
    p = copy.deepcopy(option_a)
    p["shots"][3]["media"] = "../escape.mp4"
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_media_missing"

    p2 = copy.deepcopy(option_a)
    p2["shots"][3]["media"] = "https://example.com/v.mp4"
    with pytest.raises(ShortError) as ei:
        validate_plan(p2, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_media_missing"

    # Symlink escaping pdir
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"fake")
    link = short_project / "media" / "evil_link.mp4"
    os.symlink(outside, link)
    picks_path = short_project / "picks.json"
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    picks["assets"]["evil"] = {"file": "media/evil_link.mp4", "kind": "video", "width": 640, "height": 360}
    picks_path.write_text(json.dumps(picks), encoding="utf-8")
    p3 = copy.deepcopy(option_a)
    p3["shots"][3]["media"] = "evil"
    with pytest.raises(ShortError) as ei:
        validate_plan(p3, short_project, hunters_outline, check_media=True)
    assert ei.value.code == "short_media_missing"


def test_beats_order_duplicate_missing_and_hook_cta_rules(short_project, hunters_outline, option_a):
    # Duplicate beat in shots
    p = copy.deepcopy(option_a)
    p["shots"][1]["beats"] = ["s02", "s03"]
    with pytest.raises(ShortError) as ei:
        validate_plan(p, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"

    # Missing beat in shots
    p2 = copy.deepcopy(option_a)
    p2["shots"][1]["beats"] = []
    with pytest.raises(ShortError) as ei:
        validate_plan(p2, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"

    # Non-sequential beat id
    p3 = copy.deepcopy(option_a)
    p3["beats"][2]["id"] = "s09"
    with pytest.raises(ShortError) as ei:
        validate_plan(p3, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"

    # First shot not hook
    p4 = copy.deepcopy(option_a)
    p4["shots"][0]["layout"] = "full_bleed"
    p4["shots"][0].pop("variant", None)
    with pytest.raises(ShortError) as ei:
        validate_plan(p4, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"

    # Last shot not cta_handoff
    p5 = copy.deepcopy(option_a)
    p5["shots"][-1]["layout"] = "full_bleed"
    with pytest.raises(ShortError) as ei:
        validate_plan(p5, short_project, hunters_outline, check_media=False)
    assert ei.value.code == "short_plan_invalid"


def test_animation_id_resolution(short_project, option_a):
    res = load_resources(short_project)
    p = copy.deepcopy(option_a)
    p["shots"][3]["media"] = "anim2"
    resolved = resolve_animation_ids(p, res)
    assert resolved["shots"][3]["media"] == "inside_bruegel_late"


def test_grounding_rejects_unsupported_number_name_and_semantic_claim(hunters_outline, hunters_narration, option_a):
    p_num = copy.deepcopy(option_a)
    p_num["beats"][4]["text"] = "Bruegel added him late in 1599."
    rep_num = verify_grounding(p_num, hunters_outline, hunters_narration)
    assert rep_num["facts_valid"] is False
    assert any("1599" in u["reason"] for u in rep_num["unsupported"])

    p_name = copy.deepcopy(option_a)
    p_name["beats"][4]["text"] = "Bruegel and Rembrandt added him late."
    rep_name = verify_grounding(p_name, hunters_outline, hunters_narration)
    assert rep_name["facts_valid"] is False
    assert any("Rembrandt" in u["reason"] for u in rep_name["unsupported"])

    def fake_grounding_fail(spec, system, user, timeout=60):
        return json.dumps({"unsupported": [{"beat": "s08", "reason": "composition intent not in source"}]})

    rep_sem = verify_grounding(option_a, hunters_outline, hunters_narration, provider=fake_grounding_fail)
    assert rep_sem["semantic_checked"] is True
    assert rep_sem["facts_valid"] is False
    assert rep_sem["unsupported"][0]["beat"] == "s08"

    def fake_grounding_ok(spec, system, user, timeout=60):
        return json.dumps({"unsupported": []})

    rep_ok = verify_grounding(option_a, hunters_outline, hunters_narration, provider=fake_grounding_ok)
    assert rep_ok["semantic_checked"] is True
    assert rep_ok["facts_valid"] is True


def test_generate_plan_supplied_bypasses_model_and_retries_once(short_project, hunters_outline, hunters_narration, option_a):
    def boom(*a, **kw):
        raise AssertionError("model should not be called when plan is supplied")

    norm, rep = generate_plan(
        short_project, hunters_outline, hunters_narration,
        plan=option_a, provider=boom, check_media=False,
    )
    assert rep["supplied"] is True
    assert rep["attempts"] == 0
    assert norm["title"] == option_a["title"]

    calls = []
    bad = copy.deepcopy(option_a)
    bad["cta_text"] = "Wrong CTA"

    def repair_provider(spec, system, user, timeout=60):
        calls.append(user)
        if len(calls) == 1:
            return json.dumps(bad)
        if "FACTS:" in user:
            return json.dumps({"unsupported": []})
        return json.dumps(option_a)

    norm2, rep2 = generate_plan(
        short_project, hunters_outline, hunters_narration,
        provider=repair_provider, spec={"id": "fake", "provider": "fake", "timeout": 30}, check_media=False,
    )
    assert rep2["supplied"] is False
    assert rep2["attempts"] == 2
    assert rep2["grounding"]["facts_valid"] is True
    assert norm2["cta_text"] == "THE FULL STORY ↓"
