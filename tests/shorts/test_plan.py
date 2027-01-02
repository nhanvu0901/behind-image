from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from bti.script import store as sstore
from bti.shorts import plan as sp


def _ok_review_json() -> str:
    return json.dumps({
        "grounded": True,
        "dependency": True,
        "reframe": True,
        "bridge": True,
        "original": True,
        "nameless": True,
        "plain_english": True,
        "strong_evidence": True,
        "errors": [],
    })


def test_load_resources_reads_content_box_labels_and_visual_fallback(short_project: Path):
    picks_path = short_project / "picks.json"
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    picks["assets"]["main"]["content_box"] = {"x0": 40, "y0": 30, "x1": 3800, "y1": 2700, "how": "found"}
    picks_path.write_text(json.dumps(picks), encoding="utf-8")

    res = sp.load_resources(short_project)
    assert res["content_box"] == (40.0, 30.0, 3800.0, 2700.0)
    assert "BLACK_HOUND" in res["regions"]
    assert "black hound" in res["region_labels"]["BLACK_HOUND"].lower()
    assert f"[close-up · {res['region_crop_h_pct']['SECOND_HUNTER_HEAD']}% H]" in res["region_labels"]["SECOND_HUNTER_HEAD"]
    assert f"[medium · {res['region_crop_h_pct']['BLACK_HOUND']}% H]" in res["region_labels"]["BLACK_HOUND"]
    assert f"[WIDE · {res['region_crop_h_pct']['HILLSIDE_AND_VALLEY']}% H]" in res["region_labels"]["HILLSIDE_AND_VALLEY"]
    assert res["region_crop_h_pct"]["SECOND_HUNTER_HEAD"] <= 45
    assert 46 <= res["region_crop_h_pct"]["BLACK_HOUND"] < sp.WIDE_MIN_PCT
    assert res["region_crop_h_pct"]["HILLSIDE_AND_VALLEY"] >= 95
    assert "SECOND_HUNTER_HEAD" in res["heads"]
    assert sp.WIDE_MIN_PCT == 72
    assert sp._scale_hint_9_16(71) == "[medium · 71% H]"
    assert sp._scale_hint_9_16(72) == "[WIDE · 72% H]"

    # Sparse picks.json (< 4 regions) should fall back to visual.json regions
    picks["assets"]["main"]["regions"] = {
        "HILLSIDE_AND_VALLEY": picks["assets"]["main"]["regions"]["HILLSIDE_AND_VALLEY"],
        "BLACK_HOUND": picks["assets"]["main"]["regions"]["BLACK_HOUND"],
    }
    picks_path.write_text(json.dumps(picks), encoding="utf-8")
    visual_path = short_project / "visual.json"
    visual = json.loads(visual_path.read_text(encoding="utf-8"))
    visual["regions"] = {
        "EXTRA_POND": {"box": [0.6, 0.2, 0.9, 0.8], "label": "frozen pond"},
        "EXTRA_FIRE": {"box": [0.02, 0.3, 0.2, 0.7], "label": "inn fire"},
        "WIDE_16_9_BAND": {"box": [0.1, 0.4, 0.9, 0.55], "label": "wide horizontal band"},
    }
    visual_path.write_text(json.dumps(visual), encoding="utf-8")

    res2 = sp.load_resources(short_project)
    assert "EXTRA_POND" in res2["regions"]
    assert "EXTRA_FIRE" in res2["regions"]
    assert "frozen pond" in res2["region_labels"]["EXTRA_POND"]
    # Raw area is only 0.12 (0.8 * 0.15), yet in 9:16 vertical framing it is near-full height
    assert res2["region_crop_h_pct"]["WIDE_16_9_BAND"] >= 95
    assert f"[WIDE · {res2['region_crop_h_pct']['WIDE_16_9_BAND']}% H]" in res2["region_labels"]["WIDE_16_9_BAND"]


def test_validate_plan_rejects_consecutive_distinct_wide_cards_allows_hold(short_project: Path, hunters_v2_a: dict):
    res = sp.load_resources(short_project)
    assert res["region_crop_h_pct"]["HOUND_AND_HUNTERS"] >= 72
    assert res["region_crop_h_pct"]["UPPER_POND"] >= 72

    bad = copy.deepcopy(hunters_v2_a)
    bad["cards"][1]["region"] = "HOUND_AND_HUNTERS"
    bad["cards"][2]["region"] = "UPPER_POND"
    with pytest.raises(sp.ShortError) as exc_info:
        sp.validate_plan(bad, short_project, resources=res)
    assert exc_info.value.code == "short_plan_invalid"
    assert "consecutive distinct WIDE" in exc_info.value.detail

    # Intentional same-region hold stays allowed even on a WIDE region
    hold = copy.deepcopy(hunters_v2_a)
    hold["cards"][5]["region"] = "UPPER_POND"
    hold["cards"][6]["region"] = "UPPER_POND"
    norm, _frames = sp.validate_plan(hold, short_project, resources=res)
    assert norm["cards"][5]["region"] == norm["cards"][6]["region"] == "UPPER_POND"


def test_validate_plan_small_image_wide_checks_crop_iou(short_project: Path, hunters_v2_a: dict):
    # On a small 1200x700 image, upscale cap forces even small regions >= 72% height.
    # Opposite ends (low IoU < 0.55) should pass; heavily overlapping regions (IoU >= 0.55) still fail.
    small_res = {
        "width": 1200,
        "height": 700,
        "content_box": None,
        "heads": {},
        "regions": {
            "LEFT_EDGE": (0.02, 0.30, 0.12, 0.65),
            "RIGHT_EDGE": (0.88, 0.30, 0.98, 0.65),
            "LEFT_NEAR": (0.05, 0.32, 0.15, 0.67),
        },
        "region_crop_h_pct": {
            "LEFT_EDGE": 72,
            "RIGHT_EDGE": 72,
            "LEFT_NEAR": 72,
        },
        "region_labels": {
            "LEFT_EDGE": "LEFT_EDGE — left [WIDE · 72% H]",
            "RIGHT_EDGE": "RIGHT_EDGE — right [WIDE · 72% H]",
            "LEFT_NEAR": "LEFT_NEAR — left near [WIDE · 72% H]",
        },
    }
    plan_ok = copy.deepcopy(hunters_v2_a)
    for c in plan_ok["cards"]:
        c["region"] = "LEFT_EDGE"
    plan_ok["cards"][2]["region"] = "RIGHT_EDGE"
    norm, _frames = sp.validate_plan(plan_ok, short_project, resources=small_res)
    assert norm["cards"][1]["region"] == "LEFT_EDGE"
    assert norm["cards"][2]["region"] == "RIGHT_EDGE"

    plan_bad = copy.deepcopy(plan_ok)
    plan_bad["cards"][2]["region"] = "LEFT_NEAR"
    with pytest.raises(sp.ShortError) as exc_info:
        sp.validate_plan(plan_bad, short_project, resources=small_res)
    assert exc_info.value.code == "short_plan_invalid"
    assert "consecutive distinct WIDE" in exc_info.value.detail


def test_normalize_and_compile_timeline(short_project: Path, hunters_v2_a: dict):
    res = sp.load_resources(short_project)
    norm, frames = sp.validate_plan(hunters_v2_a, short_project, resources=res)
    assert norm["schema"] == "bti.short/2"
    assert norm["format"] == "silent_story"
    assert norm["cover_t"] == 1.4
    assert norm["cards"][0]["mode"] == "full_on_black"
    assert norm["cards"][0]["motion"] == "hold"
    assert norm["cards"][-1]["mode"] == "full_on_black"
    assert norm["cards"][-1]["motion"] == "hold"
    assert all(c["mode"] == "detail_crop" for c in norm["cards"][1:-1])
    assert all(c["motion"] == "push_in" for c in norm["cards"][1:-1])

    compiled, timeline = sp.compile_timeline(norm, frames)
    assert compiled["frames"] == 960
    assert compiled["duration_s"] == 32.0
    assert len(timeline) == 11
    assert timeline[0]["start_frame"] == 0
    assert timeline[-1]["end_frame"] == 960
    s09 = next(c for c in timeline if c["id"] == "s09")
    expected_climax = round((s09["start_frame"] + s09["end_frame"]) / 60.0, 4)
    assert compiled["climax_t"] == expected_climax


def test_build_prompt_handles_json_braces_safely(short_project: Path, hunters_outline, hunters_narration):
    res = sp.load_resources(short_project)
    prompt = sp.build_prompt(hunters_outline, hunters_narration, res, main_title="The Hunters in the Snow")
    assert "{main_title}" not in prompt
    assert "{narration}" not in prompt
    assert "{facts}" not in prompt
    assert "{regions}" not in prompt
    assert '"climax_card":"s07"' in prompt
    assert "The Hunters in the Snow" in prompt
    assert "BLACK_HOUND" in prompt


def test_validate_plan_translates_error_codes(short_project: Path, hunters_v2_a: dict):
    bad_fact = copy.deepcopy(hunters_v2_a)
    bad_fact["cards"][0]["facts"] = ["f999"]
    with pytest.raises(sp.ShortError) as exc_info:
        sp.validate_plan(bad_fact, short_project)
    assert exc_info.value.code == "short_unknown_fact"

    bad_reg = copy.deepcopy(hunters_v2_a)
    bad_reg["cards"][0]["region"] = "MISSING_REGION"
    with pytest.raises(sp.ShortError) as exc_info:
        sp.validate_plan(bad_reg, short_project)
    assert exc_info.value.code == "short_region_missing"


def test_generate_plan_retries_once_and_runs_review(short_project: Path, hunters_v2_a: dict, hunters_outline, hunters_narration):
    calls: list[str] = []

    def fake_provider(spec, sys_msg, user_msg, timeout=120.0):
        calls.append(user_msg)
        if len(calls) == 1:
            bad = copy.deepcopy(hunters_v2_a)
            bad["cards"][0]["region"] = "BAD_REGION"
            return json.dumps(bad)
        if len(calls) == 2:
            assert "BAD_REGION" in user_msg
            assert "Previous draft:" in user_msg
            assert '"region": "BAD_REGION"' in user_msg
            return f"```json\n{json.dumps(hunters_v2_a)}\n```"
        return _ok_review_json()

    compiled, frames, rep = sp.generate_plan(
        short_project,
        hunters_outline,
        hunters_narration,
        provider=fake_provider,
        spec={"timeout": 60},
        main_title="The Hunters in the Snow",
    )
    assert len(calls) == 3  # attempt 1 -> repair attempt 2 -> semantic review
    assert rep["attempts"] == 2
    assert rep["semantic_checked"] is True
    assert compiled["frames"] == sum(frames) == 960


def test_generate_plan_fails_after_three_attempts(short_project: Path, hunters_v2_a: dict, hunters_outline, hunters_narration):
    calls: list[str] = []

    def bad_provider(spec, sys_msg, user_msg, timeout=120.0):
        calls.append(user_msg)
        bad = copy.deepcopy(hunters_v2_a)
        bad["cards"][0]["region"] = f"BAD_REGION_{len(calls)}"
        return json.dumps(bad)

    with pytest.raises(sp.ShortError) as exc_info:
        sp.generate_plan(
            short_project,
            hunters_outline,
            hunters_narration,
            provider=bad_provider,
            spec={"timeout": 60},
            main_title="The Hunters in the Snow",
        )
    assert exc_info.value.code == "short_region_missing"
    assert len(calls) == 3
    assert "Previous draft:" not in calls[0]
    assert "Previous draft:" in calls[1]
    assert "BAD_REGION_1" in calls[1]
    assert "Previous draft:" in calls[2]
    assert "BAD_REGION_2" in calls[2]


def test_generate_plan_supplied_and_blocked(short_project: Path, hunters_v2_a: dict, hunters_outline, hunters_narration):
    compiled, frames, rep = sp.generate_plan(
        short_project,
        hunters_outline,
        hunters_narration,
        plan=hunters_v2_a,
    )
    assert rep["supplied"] is True
    assert rep["semantic_checked"] is False
    assert compiled["duration_s"] == 32.0
    assert len(frames) == 11

    blocked_calls: list[str] = []

    def blocked_provider(spec, sys_msg, user_msg, timeout=120.0):
        blocked_calls.append(sys_msg)
        return json.dumps({"blocked": "no supported turn"})

    with pytest.raises(sp.ShortError) as exc_info:
        sp.generate_plan(
            short_project,
            hunters_outline,
            hunters_narration,
            provider=blocked_provider,
            spec={"timeout": 60},
        )
    assert exc_info.value.code == "short_plan_invalid"
    assert "blocked" in exc_info.value.detail
    assert len(blocked_calls) == 1
    assert "blocked" in blocked_calls[0]
