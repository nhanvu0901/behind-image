from __future__ import annotations

import copy
import json

import pytest

from bti.shorts import story_gate


def _refs(plan: dict):
    facts = {f: f"fact {f}" for c in plan["cards"] for f in c["facts"]}
    beats = {b: f"beat {b}" for c in plan["cards"] for b in c["beats"]}
    for b in plan["bridge_beats"]:
        beats[b] = f"bridge {b}"
    regions = {c["region"]: f"region {c['region']}" for c in plan["cards"]}
    return facts, beats, regions


def test_hunters_v2_a_passes_check_and_schedules_32s(hunters_v2_a: dict):
    facts, beats, regions = _refs(hunters_v2_a)
    frames = story_gate.check_copy(hunters_v2_a, facts, beats, regions)
    assert isinstance(frames, list)
    assert len(frames) == 11
    assert sum(frames) == 960  # 32.0s at 30fps
    assert all(72 <= f <= 126 for f in frames)


def test_schedule_bounds_8_to_11_cards():
    # 8 cards of 8 words -> feasible in [704, 816] frames (23.5..27.2s) -> lands in [780, 1140]
    f8 = story_gate.schedule([8] * 8)
    assert 780 <= sum(f8) <= 1140
    assert all(140 * f <= 1800 * 8 <= 165 * f for f in f8)

    # 11 cards of 10 words -> feasible in [1210, 1386] > 1140 -> rejected
    with pytest.raises(ValueError, match="word budget"):
        story_gate.schedule([10] * 11)

    # 4-word card impossible within 2.4..4.2s @ 140..165 WPM
    with pytest.raises(ValueError, match="impossible card length"):
        story_gate.schedule([4] * 10)


def test_accepts_8_card_plan_and_rejects_7_or_12(hunters_v2_a: dict):
    plan8 = copy.deepcopy(hunters_v2_a)
    plan8["cards"] = plan8["cards"][:8]
    # Ensure ending finishes cleanly, valid split, setup->punch, 2 pivots, eye cue, climax_card in s05..s07
    plan8["cards"][0]["text"] = "I wanted to step inside this winter scene..."
    plan8["cards"][1]["text"] = "...until I followed the hunters down the hill."
    plan8["cards"][2]["text"] = "Three men and a whole pack of dogs return..."
    plan8["cards"][3]["text"] = "...with just one fox between them."
    plan8["cards"][4]["text"] = "None of the hunters looks back at us."
    plan8["cards"][5]["text"] = "But look closely at that black hound."
    plan8["cards"][6]["text"] = "Yet just down the hill stands a couple."
    plan8["cards"][7]["text"] = "I would still step inside near the ice."
    plan8["climax_card"] = "s07"
    facts, beats, regions = _refs(plan8)
    frames = story_gate.check_copy(plan8, facts, beats, regions)
    assert len(frames) == 8
    assert 780 <= sum(frames) <= 1140

    plan7 = copy.deepcopy(plan8)
    plan7["cards"] = plan7["cards"][:7]
    with pytest.raises(ValueError, match="8..11"):
        story_gate.check_copy(plan7, facts, beats, regions)

    plan12 = copy.deepcopy(hunters_v2_a)
    extra = copy.deepcopy(plan12["cards"][-1])
    extra["id"] = "s12"
    extra["text"] = "Even the sky stays cold above them."
    plan12["cards"].append(extra)
    with pytest.raises(ValueError, match="8..11"):
        story_gate.check_copy(plan12, facts, beats, regions)


@pytest.mark.parametrize(
    "mutator, match",
    [
        (lambda p: p.__setitem__("schema", "bti.short/1"), "wrong schema"),
        (lambda p: p.__setitem__("archetype", "dramatic"), "archetype"),
        (lambda p: p.__setitem__("climax_card", "s01"), "climax_card"),
        (lambda p: p.__setitem__("climax_card", "s11"), "climax_card"),
        (lambda p: p.__setitem__("description", "Watch more in the related video."), "question"),
        (lambda p: p["cards"][5].__setitem__("text", "Subscribe for the full story now."), "CTA"),
        (lambda p: (p["cards"][1].__setitem__("text", "...I followed the hunters home."), p["cards"][8].__setitem__("text", "Just down the hill, on the ice...")), "pivot"),
        (lambda p: p["cards"][1].__setitem__("text", "Until I followed the hunters home."), "unpaired"),
        (lambda p: p["cards"][10].__setitem__("text", "I would still step inside..."), "ending"),
        (lambda p: p["cards"][2].__setitem__("text", "One fox sits on the ridge..."), "setup->punch"),
        (lambda p: p["cards"][0].__setitem__("region", "NO_SUCH_REGION"), "region"),
        (lambda p: p["cards"][0].__setitem__("facts", ["f999"]), "fact"),
        (lambda p: p["cards"][0].__setitem__("beats", ["b999"]), "beat"),
        (lambda p: p["cards"][5].__setitem__("text", p["cards"][4]["text"]), "duplicate"),
    ],
)
def test_check_copy_rejections(hunters_v2_a: dict, mutator, match: str):
    p = copy.deepcopy(hunters_v2_a)
    mutator(p)
    facts, beats, regions = _refs(hunters_v2_a)
    with pytest.raises(ValueError, match=match):
        story_gate.check_copy(p, facts, beats, regions)


def test_inventory_run_rejected(hunters_v2_a: dict):
    p = copy.deepcopy(hunters_v2_a)
    p["cards"][4]["text"] = "The hunters walk down the snowy ridge."
    p["cards"][5]["text"] = "A black hound turns. Look closely."
    p["cards"][6]["text"] = "There is a fire beside the inn."
    facts, beats, regions = _refs(p)
    with pytest.raises(ValueError, match="inventory list run"):
        story_gate.check_copy(p, facts, beats, regions)


def test_review_copy_accepts_fenced_json_and_rejects_failures(hunters_v2_a: dict):
    facts, beats, regions = _refs(hunters_v2_a)

    def ok_provider(spec, sys_msg, user_msg, timeout=120.0):
        return (
            "```json\n"
            + json.dumps({
                "grounded": True,
                "dependency": True,
                "reframe": True,
                "bridge": True,
                "original": True,
                "errors": [],
            })
            + "\n```"
        )

    res = story_gate.review_copy(hunters_v2_a, facts, beats, regions, ok_provider, {})
    assert res["errors"] == []

    def fail_provider(spec, sys_msg, user_msg, timeout=120.0):
        return json.dumps({
            "grounded": False,
            "dependency": True,
            "reframe": True,
            "bridge": True,
            "original": True,
            "errors": ["s07: invented motive"],
        })

    with pytest.raises(ValueError, match="s07: invented motive"):
        story_gate.review_copy(hunters_v2_a, facts, beats, regions, fail_provider, {})

    frames = story_gate.gate(hunters_v2_a, facts, beats, regions, ok_provider, {})
    assert sum(frames) == 960
