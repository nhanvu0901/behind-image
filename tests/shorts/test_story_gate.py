from __future__ import annotations

import copy
import json

import pytest

from bti.shorts import plan as sp, story_gate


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
    assert all(60 <= f <= 126 for f in frames)


def test_schedule_bounds_8_to_11_cards():
    # 8 cards of 8 words -> feasible in [704, 816] frames (23.5..27.2s) -> lands in [780, 1140]
    f8 = story_gate.schedule([8] * 8)
    assert 780 <= sum(f8) <= 1140
    assert all(140 * f <= 1800 * 8 <= 165 * f for f in f8)

    # 11 cards of 10 words -> feasible in [1210, 1386] > 1140 -> rejected
    with pytest.raises(ValueError, match="word budget"):
        story_gate.schedule([10] * 11)

    # 3-word card impossible within 2.0..4.2s @ 100..165 WPM
    with pytest.raises(ValueError, match="impossible card length"):
        story_gate.schedule([3] * 10)

    # 10 cards of 4 words = 40 words cannot reach 26s within overall 135..165 WPM
    with pytest.raises(ValueError, match="word budget"):
        story_gate.schedule([4] * 10)


def test_four_and_five_word_punch_cards_schedule_and_validate(hunters_v2_a: dict):
    # 4-word punch card ("It wasn't a mistake.") and 5-word punch card inside a normal 11-card plan
    plan = copy.deepcopy(hunters_v2_a)
    plan["cards"][3]["text"] = "...it wasn't a mistake."
    plan["cards"][5]["text"] = "But look at that hound."
    # Keep total words healthy for overall 135..165 WPM in 26..38s
    plan["cards"][2]["text"] = "Three men and a whole pack of dogs walk back..."
    assert story_gate.word_count(plan["cards"][3]["text"]) == 4
    assert story_gate.word_count(plan["cards"][5]["text"]) == 5

    facts, beats, regions = _refs(plan)
    frames = story_gate.check_copy(plan, facts, beats, regions)
    assert isinstance(frames, list)
    assert 60 <= frames[3] <= 72
    assert 60 <= frames[5] <= 90
    assert 780 <= sum(frames) <= 1140
    total_words = sum(story_gate.word_count(c["text"]) for c in plan["cards"])
    overall_wpm = 1800 * total_words / sum(frames)
    assert 135 <= overall_wpm <= 165

    # Verify rendered=True accepts the exact same scheduled timings
    rendered_plan = copy.deepcopy(plan)
    cur = 0
    for c, f in zip(rendered_plan["cards"], frames):
        c["start_s"] = cur / story_gate.FPS
        c["end_s"] = (cur + f) / story_gate.FPS
        cur += f
    verified_total = story_gate.check_copy(rendered_plan, facts, beats, regions, rendered=True)
    assert verified_total == sum(frames)


def test_description_accepts_full_video_and_two_questions(hunters_v2_a: dict):
    facts, beats, regions = _refs(hunters_v2_a)
    plan_full = copy.deepcopy(hunters_v2_a)
    plan_full["description"] = "I'd take the ice. Why is he holding straw over the flames? See the full video."
    assert isinstance(story_gate.check_copy(plan_full, facts, beats, regions), list)

    plan_two_q = copy.deepcopy(hunters_v2_a)
    plan_two_q["description"] = "Would you stop here? Or keep walking to the ice? Watch the full video for the inn scene."
    assert isinstance(story_gate.check_copy(plan_two_q, facts, beats, regions), list)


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
        (lambda p: p.__setitem__("description", ""), "non-empty"),
        (lambda p: p.__setitem__("description", "Watch more in the related video."), "question"),
        (lambda p: p.__setitem__("description", "Why this? Why that? Why now? Watch the full video."), "question"),
        (lambda p: p.__setitem__("description", "Why is that man holding straw over the flames?"), "video"),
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
                "nameless": True,
                "plain_english": True,
                "strong_evidence": True,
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
            "nameless": True,
            "plain_english": True,
            "strong_evidence": True,
            "errors": ["s07: invented motive"],
        })

    with pytest.raises(ValueError, match="s07: invented motive"):
        story_gate.review_copy(hunters_v2_a, facts, beats, regions, fail_provider, {})

    for bad_key in ("nameless", "plain_english", "strong_evidence"):
        payload = {
            "grounded": True,
            "dependency": True,
            "reframe": True,
            "bridge": True,
            "original": True,
            "nameless": True,
            "plain_english": True,
            "strong_evidence": True,
            "errors": [],
        }
        payload[bad_key] = False

        def fail_key_provider(spec, sys_msg, user_msg, timeout=120.0, _payload=payload):
            return json.dumps(_payload)

        with pytest.raises(ValueError, match="story review failed"):
            story_gate.review_copy(hunters_v2_a, facts, beats, regions, fail_key_provider, {})

    frames = story_gate.gate(hunters_v2_a, facts, beats, regions, ok_provider, {})
    assert sum(frames) == 960


@pytest.mark.parametrize(
    "bad_text, expected_word",
    [
        ("Notice Giovanni standing beside the open bed.", "Giovanni"),
        ("But Van Eyck painted the mirror himself.", "Van"),
        ("Even in Bruges, the street stays empty.", "Bruges"),
        ("Even in bruges, the street stays empty.", "bruges"),
        ("BRUGES stays quiet behind that window.", "BRUGES"),
        ("Bruegel painted the hunters heading downhill.", "Bruegel"),
        ("Nicolaes ordered this whole set of panels.", "Nicolaes"),
        ("Jan worked on the upper layer carefully.", "Jan"),
        ("Eligius wears the bright red bishop hat.", "Eligius"),
    ],
)
def test_check_copy_rejects_proper_names_on_cards(hunters_v2_a: dict, bad_text: str, expected_word: str):
    p = copy.deepcopy(hunters_v2_a)
    facts, beats, regions = _refs(p)
    # Include harvested proper names (mid-sentence + sentence-initial multi-word + nobiliary particle).
    facts["f16"] = "(established) Scans from Inside Bruegel revealed a late change in Bruges."
    facts["f24"] = "(established) Nicolaes Jongelinck ordered the set of seasons panels."
    facts["f25"] = "(established) Jan van Eyck painted the room."
    beats["b0016"] = "The saint Eligius sits behind the wooden counter."
    p["cards"][4]["text"] = bad_text
    with pytest.raises(ValueError, match=f"proper name '{expected_word}'"):
        story_gate.check_copy(p, facts, beats, regions)


def test_check_copy_allows_safe_words_clause_starts_and_context_terms(hunters_v2_a: dict):
    p = copy.deepcopy(hunters_v2_a)
    # Title and description keep artist/painting names allowed
    assert "Bruegel" in p["title"]
    assert "Bruegel" in p["description"]
    facts, beats, regions = _refs(p)
    facts["f16"] = "(established) Scans from Inside Bruegel showed Latin text near a Bible."
    for text in (
        "Wait until May, when I'd walk this road.",
        "Look at the Latin inscription above.",
        "An X-ray shows another hand under paint.",
        "On Christmas, the open Bible stays here.",
        "Wait until Sunday, when the room clears.",
        "But look here—The hand is open.",
        "But look here–The hand is open.",
        'But he writes "The painter was here."',
        "But he writes “The painter was here.”",
        "Look at the hand of God above.",
        "Look at the face of Christ here.",
        "Only Death waits behind that door.",
    ):
        cand = copy.deepcopy(p)
        cand["cards"][4]["text"] = text
        frames = story_gate.check_copy(cand, facts, beats, regions)
        assert len(frames) == 11


def test_harvest_ignores_certainty_prefix_lowercase_and_title_case_words(hunters_v2_a: dict):
    p = copy.deepcopy(hunters_v2_a)
    facts, beats, regions = _refs(p)
    # Certainty prefix "(established) " must not make sentence-initial "None" / "Even" look mid-sentence.
    facts["f09"] = "(established) Even villagers work by the fire; hunters walk in snow."
    facts["f10"] = "(established) From the Book of Hours to the Italian Portrait."
    beats["b0015"] = "In The Hunters in the Snow, three hunters return."
    p["cards"][4]["text"] = "None of the hunters looks back at us."
    p["cards"][7]["text"] = "Even by the fire, the villagers are working."
    frames = story_gate.check_copy(p, facts, beats, regions)
    assert len(frames) == 11

    # "Snow" appears lowercase in facts -> NOT harvested. "Portrait" / "Book" / "Italian" excluded.
    harvested = story_gate._harvest_proper_names(facts, beats)
    for w in ("snow", "book", "italian", "portrait", "none", "even"):
        assert w not in harvested


def test_max_words_card_is_11_and_rejects_12_words(hunters_v2_a: dict):
    assert story_gate.MAX_WORDS_CARD == 11
    p = copy.deepcopy(hunters_v2_a)
    p["cards"][4]["text"] = "None of the tired hunters on this ridge looks back at us."
    assert story_gate.word_count(p["cards"][4]["text"]) == 12
    facts, beats, regions = _refs(p)
    with pytest.raises(ValueError, match="outside 4..11"):
        story_gate.check_copy(p, facts, beats, regions)


@pytest.mark.parametrize(
    "bad_text",
    [
        "Notice her dark mourning attire near the bed.",
        "The dark palette makes this room feel cold.",
        "One tentative guess links this to a loss.",
        "These black clothes read like a quiet funeral.",
        "That small mark symbolizes a hidden promise here.",
        "The tiny scene depicts winter chores outside.",
    ],
)
def test_check_copy_rejects_banned_jargon(hunters_v2_a: dict, bad_text: str):
    p = copy.deepcopy(hunters_v2_a)
    p["cards"][4]["text"] = bad_text
    facts, beats, regions = _refs(p)
    with pytest.raises(ValueError, match="banned museum/hedging jargon"):
        story_gate.check_copy(p, facts, beats, regions)


def test_compile_timeline_round_trips_through_rendered_gate(hunters_v2_a: dict):
    facts, beats, regions = _refs(hunters_v2_a)
    frames = story_gate.check_copy(hunters_v2_a, facts, beats, regions)
    assert isinstance(frames, list)
    compiled, _timeline = sp.compile_timeline(hunters_v2_a, frames)
    verified_total = story_gate.check_copy(compiled, facts, beats, regions, rendered=True)
    assert verified_total == compiled["frames"] == 960
