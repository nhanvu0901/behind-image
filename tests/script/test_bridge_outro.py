import pytest

from bti.script import cold_open, parse, prompting, store, validate, vocabulary


def opening(text):
    return store.NChapter("c01", "cold_open", beats=[store.Beat("b0001", text)])


def checks(narration, outline=None, **kwargs):
    return {i["code"]: i for i in validate.validate_narration(narration, outline, **kwargs)}


@pytest.mark.parametrize(("line", "expected"), [
    ("", {"cold_open_bridge_missing"}),
    ("Let's take a look.", {"cold_open_bridge_length", "bridge_generic"}),
    ("Let's find out.", {"cold_open_bridge_length", "bridge_generic", "cold_open_roadmap"}),
    ("Today, let's walk down that hill behind the hunters and look.", set()),
    ("In this video, come and look at the hunters.", {"cold_open_roadmap"}),
])
def test_bridge_checks(line, expected):
    chapter = opening(f"The hunters walk home over a hill. Why are the mountains here? {line}")
    assert cold_open.inspect(chapter, None)["has_closing_question"]
    codes = checks(store.Narration(chapters=[chapter]))
    assert set(codes) & {"cold_open_bridge_missing", "cold_open_bridge_length", "bridge_generic", "cold_open_roadmap"} == expected


def test_bridge_uses_outline_and_named_details():
    chapter = opening("The sky is dark. What happened here? Come and look at the old gate with me.")
    n = store.Narration(chapters=[chapter])
    assert "bridge_generic" in checks(n)
    assert "bridge_generic" not in checks(n, brief={"sources": [], "details": [{"id": "D1", "name": "Ancient gate"}]})
    outline = store.Outline(chapters=[store.OChapter("c01", "cold_open", show=["D1"], purpose="Show the gate.")])
    assert "bridge_generic" not in checks(n, outline)


@pytest.mark.parametrize(("text", "facts", "code"), [
    ("Which face do you watch first? Tell me below, and subscribe for more paintings.", [], "outro_two_asks"),
    ("Thanks for watching this close look at a quiet room. Subscribe for another painting.", [], "outro_banned"),
    ("This was painted in 1642. Which face would you look at first? Tell me below.", [], "outro_tells_fact"),
    ("Which face would you look at first in this quiet room? Tell me below.", ["f01"], "outro_tells_fact"),
    ("The answer comes later in f01. Which face would you look at first? Tell me below.", [], "outro_tells_fact"),
    ("Look here.", [], "outro_word_count"),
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
    assert prompting.word_range(outline, outline.chapters[-1]) == (12, 28)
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

    project = tmp_path / "current"
    project.mkdir()
    for index in range(10):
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
    for phase in ("outline", "script"):
        prompt = prompting.build_prompt(phase, project, outline=outline,
                                        ending_card=None)["user"]
        assert "THE BRIDGES AND OUTROS OF EARLIER VIDEOS (never reuse their words or their openings)" in prompt
        assert "earlier-0" not in prompt and "earlier-1" not in prompt
        assert prompt.index("earlier-9") < prompt.index("earlier-2")
        assert "comment" in prompt and "follow those bright shoes 9." in prompt
    n = store.Narration(chapters=[
        opening("Why do the shoes shine? Across the room, the shoes catch our eye."),
        store.NChapter("c02", "closing", beats=[store.Beat("b0002", "The room is still.")]),
        store.NChapter("c03", "outro", beats=[store.Beat(
            "b0003", "What draws your eye when you first see these two faces? Tell us below."
        )]),
    ])
    assert {"bridge_repeats", "outro_repeats"} <= checks(n, project_dir=project).keys()
    n.chapters[0].beats[0].text = "Why do the shoes shine? Start at the shoes and see where they lead."
    n.chapters[-1].beats[0].text = "For more paintings seen at the pace of this quiet walk, you can subscribe."
    assert not {"bridge_repeats", "outro_repeats"} & checks(n, project_dir=project).keys()


def test_hard_words_include_locations_and_skip_names_quotes_and_inflections():
    n = store.Narration(chapters=[
        opening("The hunters saw Aldebar. Why did they leave? Let's scrutinize the mirror behind the two hunters."),
        store.NChapter("c02", "closing", beats=[store.Beat("b0002", 'The panel showed "pulchritudinous" trunks and faded 1642.')]),
        store.NChapter("c03", "outro", beats=[store.Beat(
            "b0003", "If you want more walks through paintings like Xanthippe, subscribe and stay with us."
        )]),
    ])
    result = [i for i in validate.validate_narration(n, None, brief={
        "painting": {"title": "Xanthippe"}, "sources": [],
    }) if i["code"] == "hard_words"]
    assert [(i["beat"], i["word"]) for i in result] == [("b0001", "scrutinize")]


def test_hard_words_distinguish_common_b2_words():
    common = "frightened nickname drowned forgave starving wicked mocked insult shrinks vanish bribe courtroom".split()
    difficult = "leprosy harassed pamphlets obedience captive reign martyrs defiant".split()
    text = ", ".join(common + difficult) + "."
    n = store.Narration(chapters=[
        store.NChapter("c01", "outro", beats=[store.Beat("b0001", text)]),
    ])
    flagged = {i["word"] for i in validate.validate_narration(n, None) if i["code"] == "hard_words"}
    assert flagged.isdisjoint(common), sorted(flagged.intersection(common))
    assert flagged == set(difficult)


def test_hard_words_checks_base_forms_and_both_compound_parts(monkeypatch):
    monkeypatch.setattr(vocabulary, "common_words", lambda: frozenset({
        "forgive", "freeze", "drown", "stop", "hope", "try", "study", "thin", "wide",
        "happy", "simple", "court", "room", "nick", "name", "up", "hill",
    }))
    n = store.Narration(chapters=[
        store.NChapter("c01", "outro", beats=[store.Beat(
            "b0001",
            "Forgave, froze, drowned, stopped, hoped, tries, studied, thinner, widest, "
            "happily, simply, courtrooms, nickname, courtroom, uphill, nicknimbus, nimbusroom.",
        )]),
    ])
    assert vocabulary.hard_words(n, None, None) == [
        ("nicknimbus", "c01", "b0001"),
        ("nimbusroom", "c01", "b0001"),
    ]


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


def test_hard_word_density_is_strict_and_outro_words_are_always_checked():
    text = "The quiet room holds the light for us to see. " * 11
    body = store.NChapter("c01", "chapter", beats=[store.Beat("b0001", text + "The picture is ineffable.")])
    n = store.Narration(chapters=[body])
    assert "hard_words" not in checks(n)
    body.beats[0].text += " The picture is ineffable."
    hard = [i for i in validate.validate_narration(n, None) if i["code"] == "hard_words"]
    assert [(i["word"], i["beat"]) for i in hard] == [("ineffable", "b0001")]
    body.beats[0].text = text
    n.chapters.extend([
        store.NChapter("c02", "closing", beats=[store.Beat("b0002", "The room is still.")]),
        store.NChapter("c03", "outro", beats=[store.Beat("b0003", "Does that ineffable look stay with you when you leave the room? Tell me below.")]),
    ])
    assert checks(n)["hard_words"]["beat"] == "b0003"


def test_repetition_ignores_all_stop_word_runs_and_keeps_the_newest_opening():
    from bti.script.earlier_lines import EarlierLines, repeated_from

    earlier = [
        EarlierLines("latest", bridge="Watch the rise of light along the river."),
        EarlierLines("older", bridge="Turn to the still boats in the dark."),
    ]
    assert repeated_from("Watch the clouds form above the fields.", "bridge", earlier) == "latest"
    assert repeated_from("See the still boats under a wide sky.", "bridge", earlier) == "older"
    assert repeated_from("Walk on to the empty hill.", "bridge", earlier) is None


@pytest.mark.parametrize("phrase", [
    "In this video", "Let's dive into", "In the next few minutes", "Welcome back", "Join me",
])
def test_forbidden_roadmap_phrases_still_flag_in_the_bridge(phrase):
    chapter = opening(f"The river winds under the door. Why does it run there? {phrase}, look at the river.")
    issues = checks(store.Narration(chapters=[chapter]))
    assert "cold_open_roadmap" in issues
