import pytest

from bti.script import cold_open, parse, prompting, store, validate


def opening(text):
    return store.NChapter("c01", "cold_open", beats=[store.Beat("b0001", text)])


def checks(narration, outline=None, **kwargs):
    return {i["code"]: i for i in validate.validate_narration(narration, outline, **kwargs)}


@pytest.mark.parametrize(("line", "expected"), [
    ("", {"cold_open_bridge_missing"}),
    ("Look.", {"cold_open_bridge_length"}),
    ("Let's find out.", set()),
    ("Welcome to Raking Light.", set()),
    ("Today, let's walk down that hill behind the hunters and look.", set()),
    ("In this video, come and look at the hunters.", {"cold_open_roadmap"}),
])
def test_bridge_checks(line, expected):
    chapter = opening(f"The hunters walk home over a hill. Why are the mountains here? {line}")
    co = cold_open.inspect(chapter, None)
    assert co["has_closing_question"]
    assert co["bridge_missing"] is (not line)
    codes = checks(store.Narration(chapters=[chapter]))
    assert set(codes) & {"cold_open_no_closing_question", "cold_open_bridge_missing", "cold_open_bridge_length", "bridge_generic", "cold_open_roadmap"} == expected


def test_simple_invitation_and_welcome_never_emit_bridge_generic():
    chapter = opening("The sky is dark. What happened here? Welcome to Raking Light, let's see why.")
    n = store.Narration(chapters=[chapter])
    found = checks(n)
    assert "bridge_generic" not in found
    assert not (set(found) & {"cold_open_no_closing_question", "cold_open_bridge_missing", "cold_open_bridge_length", "cold_open_roadmap"})


def test_let_us_find_out_is_blocked_mid_cold_open_and_allowed_as_invitation():
    mid = opening("The sky is dark. Let's find out later. What happened here? Welcome to Raking Light.")
    assert "cold_open_roadmap" in checks(store.Narration(chapters=[mid]))
    end = opening("The sky is dark. What happened here? Let's find out.")
    assert "cold_open_roadmap" not in checks(store.Narration(chapters=[end]))


def test_raking_light_not_counted_in_people_named():
    from bti.script import measures, stats
    assert measures.people_named("Welcome to Raking Light. Let's look at the room.") == []
    n = store.Narration(chapters=[
        opening("This is a room. Why is it dark? Welcome to Raking Light, asked Jane Smith."),
    ])
    assert stats.narration_stats(n)["ear"]["people_named"] == 0


@pytest.mark.parametrize(("text", "facts", "code"), [
    ("Which face do you watch first? Tell me below, and subscribe for more paintings.", [], "outro_two_asks"),
    ("Thanks for watching this close look at a quiet room. Subscribe for another painting.", [], "outro_banned"),
    ("Hit subscribe if you want to look closely at another painting with us.", [], "outro_banned"),
    ("This was painted in 1642. Which face would you look at first? Tell me below.", [], "outro_tells_fact"),
    ("Which face would you look at first in this quiet room? Tell me below.", ["f01"], "outro_tells_fact"),
    ("The answer comes later in f01. Which face would you look at first? Tell me below.", [], "outro_tells_fact"),
    ("Look here.", [], "outro_word_count"),
    ("Which side convinces you? Let us know below.", [], None),
    ("Which face would you look at first in this quiet room? Tell me below.", [], None),
])
def test_outro_content(text, facts, code):
    n = store.Narration(chapters=[
        store.NChapter("c01", "closing", beats=[store.Beat("b0001", "The room holds its quiet.")]),
        store.NChapter("c02", "outro", beats=[store.Beat("b0002", text, facts)]),
    ])
    result = checks(n)
    if code:
        assert code in result
        assert result[code]["level"] == ("error" if code == "outro_word_count" else "warning")
    else:
        assert not any(k.startswith("outro_") for k in result)


def test_outro_role_parses_validates_and_round_trips(tmp_path):
    outline = parse.parse_outline("""OUTLINE
THESIS: What is in the room?
CHAPTERS
## c01 Ground
ROLE: ground
BUDGET: 18
## c02 Close
ROLE: closing
BUDGET: 70
## c03 At the door
ROLE: outro
CARD: no
BUDGET: 16
PURPOSE: comment, ask which face draws the eye
FACTS: none
SHOW: the view of the close, held
""").outline
    n = parse.parse_script("""## c03 At the door
Which face would you look at first in this quiet room? Tell me below.
>> facts: none | show: the view of the close, held
""", outline).narration
    assert n.chapters[0].role == "outro"
    assert outline.chapters[-2].word_budget == 70
    assert not n.chapters[0].beats[0].facts
    assert "outro_missing" not in {i["code"] for i in validate.validate_outline(outline)}
    assert prompting.word_range(outline, outline.chapters[-1]) == (8, 28)
    store.save_outline(tmp_path, outline)
    store.save_narration(tmp_path, n)
    assert store.load_outline(tmp_path).to_dict() == outline.to_dict()
    assert store.load_narration(tmp_path).to_dict() == n.to_dict()


def test_legacy_closing_still_validates():
    outline = store.Outline(thesis="What is in the room?", chapters=[
        store.OChapter("c01", "cold_open", "Opening", word_budget=40),
        store.OChapter("c02", "ground", "Ground", word_budget=14),
        store.OChapter("c03", "closing", "Close", word_budget=40),
    ])
    issues = validate.validate_outline(outline)
    assert not validate.blocking(issues)
    assert [i["level"] for i in issues if i["code"] == "outro_missing"] == ["warning"]


def test_history_is_shared_by_prompts_and_repeat_warnings(tmp_path):
    import os
    from bti.script import earlier_lines

    limit = earlier_lines.HISTORY_LIMIT
    project = tmp_path / "current"
    project.mkdir()
    for index in range(limit + 2):
        previous = tmp_path / f"earlier-{index}"
        previous.mkdir()
        n = store.Narration(chapters=[
            opening(f"Why is the room dark? Across the floor we follow those bright shoes {index}."),
            store.NChapter("c03", "outro", beats=[store.Beat(
                "b0002", "Which face draws your eye in that quiet room? Tell me below."
            )]),
        ])
        store.save_narration(previous, n)
        file = store.script_dir(previous) / "narration.json"
        os.utime(file, (1000 + index, 1000 + index))
        store.save_outline(previous, store.Outline(chapters=[store.OChapter("c03", "outro", purpose="comment, ask about the face")]))
    outline = store.Outline(chapters=[store.OChapter("c01", "cold_open", word_budget=50)])
    newest = limit + 1
    for phase in ("outline", "script"):
        prompt = prompting.build_prompt(phase, project, outline=outline,
                                        ending_card=None)["user"]
        assert "THE BRIDGES AND OUTROS OF EARLIER VIDEOS (never reuse their exact invitation or outro wording)" in prompt
        lines = prompt.splitlines()
        assert "earlier-0" not in lines and "earlier-1" not in lines
        assert lines.index(f"earlier-{newest}") < lines.index("earlier-2")
        assert "comment" in prompt and f"follow those bright shoes {newest}." in prompt
    # Validator history includes projects beyond HISTORY_LIMIT, e.g. earlier-0.
    n = store.Narration(chapters=[
        opening("Why do the shoes shine? Across the floor we follow those bright shoes 0."),
        store.NChapter("c02", "closing", beats=[store.Beat("b0002", "The room is still.")]),
        store.NChapter("c03", "outro", beats=[store.Beat(
            "b0003", "What draws your eye when you first see these two faces? Tell us below."
        )]),
    ])
    assert {"bridge_repeats", "outro_repeats"} <= checks(n, project_dir=project).keys()
    # Two different greetings starting with "Welcome to Raking Light..." do not collide.
    n.chapters[0].beats[0].text = "Why do the shoes shine? Welcome to Raking Light, let's check the floor."
    n.chapters[-1].beats[0].text = "For more paintings seen at the pace of this quiet walk, you can subscribe."
    assert not {"bridge_repeats", "outro_repeats"} & checks(n, project_dir=project).keys()


def test_outro_structure_checks_both_documents():
    close = store.OChapter("c02", "closing", "Close", word_budget=35)
    outro = store.OChapter("c03", "outro", "At the door", card=True, word_budget=29, facts=["f01"])
    outline = store.Outline(thesis="What is there?", chapters=[outro, close])
    assert {"outro_order", "outro_card", "outro_budget", "outro_facts"} <= {
        i["code"] for i in validate.blocking(validate.validate_outline(outline))
    }
    n = store.Narration(chapters=[
        store.NChapter("c02", "closing", beats=[store.Beat("b0001", "The room is still.")]),
        store.NChapter("c03", "outro", beats=[store.Beat("b0002", "Look here."), store.Beat("b0003", "Tell me below.")]),
    ])
    assert "outro_beats" in checks(n)
    n.chapters[-1].beats = [store.Beat("b0002", "Look at the room. Which face do you see first? Tell me below.")]
    assert "outro_sentences" in checks(n)
    n.chapters[-1].role = "chapter"
    assert "outro_role" in checks(n, outline)


def test_repeated_bridge_matches_exact_normalized_sentence_only():
    from bti.script.earlier_lines import EarlierLines, repeated_bridge

    earlier = [
        EarlierLines("latest", bridge="Welcome to Raking Light, let's look closer."),
        EarlierLines("older", bridge="Let's find out.", outro="Tell me below what you saw first."),
    ]
    assert repeated_bridge("welcome to raking light lets look closer!", earlier) == "latest"
    assert repeated_bridge("Welcome to Raking Light, let's see why.", earlier) is None
    assert repeated_bridge("Let’s find out.", earlier) == "older"
    assert repeated_bridge("Tell me below what you saw first.", earlier) is None
    assert repeated_bridge("Walk on to the empty hill.", earlier) is None


def test_repeated_outro_ignores_benign_single_content_word_cta_overlap():
    from bti.script.earlier_lines import EarlierLines, repeated_outro

    earlier = [
        EarlierLines("older", outro="If you enjoyed looking at this workshop, subscribe for more stories."),
    ]
    # Single-content-word 3-word CTA overlap ("subscribe for more") does not falsely trigger.
    assert repeated_outro("You can subscribe for more quiet afternoons in front of old paintings.", earlier) is None
    # Exact match or distinctive 2-content-word run still triggers.
    assert repeated_outro("If you enjoyed looking at this workshop, subscribe for more stories.", earlier) == "older"
    assert repeated_outro("Come back if you enjoyed looking at another panel.", earlier) == "older"


@pytest.mark.parametrize("phrase", [
    "In this video", "Let's dive into", "In the next few minutes", "Welcome back", "Join me",
])
def test_forbidden_roadmap_phrases_still_flag_in_the_bridge(phrase):
    chapter = opening(f"The river winds under the door. Why does it run there? {phrase}, look at the river.")
    issues = checks(store.Narration(chapters=[chapter]))
    assert "cold_open_roadmap" in issues
