"""The new cold open, dated research, and the held turn of the steps."""
import pytest

from bti.script.parse import parse_outline
from bti.script.store import Beat, Fact, NChapter, Narration
from bti.script.validate import validate_narration, validate_outline
from script_helpers import words


OUTLINE = """OUTLINE
THESIS: Is this a civic parade or a farewell?
FACTS
f01 | ground | The crowd faces the harbour. | PAY-01 | established
f02 | step | Copper badges were issued to the harbour patrol. | PAY-02 | established
f03 | other | In 1912 Ada Reed argued the lantern signalled a departing ship. | PAY-03 | established
f04 | step | The painted gate stands open. | PAY-04 | established
CHAPTERS
## c01 COLD OPEN
ROLE: cold_open
CARD: no
PURPOSE: Ask whether this is a parade.
BUDGET: 56
FACTS: f01
SHOW: whole
## c02 THE GROUND
ROLE: ground
CARD: no
PURPOSE: Introduce the harbour.
BUDGET: 110
FACTS: f01
SHOW: crowd
## c03 THE BADGES
ROLE: chapter
CARD: yes
PURPOSE: From: copper badges. Gain: who could wear them.
Hinge: so
BUDGET: 384
FACTS: f02
SHOW: badges
## c04 THE SIGNAL
ROLE: chapter
CARD: yes
PURPOSE: From: lantern. Gain: why it was lit. The turn is fact f03.
Hinge: and yet
BUDGET: 150
FACTS: f03
SHOW: lantern
## c05 THE GATE
ROLE: chapter
CARD: yes
PURPOSE: From: gate. Gain: see the ships out. Hinge: so
BUDGET: 300
FACTS: f04
SHOW: gate
"""

OPENING = ("This is Harbour Watch, painted by Iris Bell in 1811. The crowd faces the harbour as though it has all stopped for a parade. "
           "Down by the water, a lantern burns in full daylight. So was this really a civic parade? Come down to the harbour gate with me.")
REPORT = "In 1912 the art historian Ada Reed argued that the lantern signalled a departing ship."
TURN_CODES = {"steps_turn_revealed_early", "steps_turn_position"}


def _story():
    parsed = parse_outline(OUTLINE)
    assert parsed.ok and not parsed.issues, parsed.issues
    outline = parsed.outline
    narration = Narration("harbour", "Harbour Watch", "en")
    for chapter in outline.chapters:
        text = words(chapter.word_budget, chapter.title.split()[-1].lower())
        if chapter.id == "c01":
            text = OPENING
        if chapter.id == "c04":
            text = REPORT
        beat = Beat(narration.new_beat_id(), text, chapter.facts.copy(), chapter.show)
        narration.chapters.append(NChapter(chapter.id, chapter.role, chapter.title, chapter.card, [beat]))
    outline.approval = {"approved": True, "sha1": outline.rev()}
    return outline, narration


def test_hinge_dated_research_first_reading_question_and_late_turn_are_allowed():
    outline, narration = _story()
    assert outline.chapter("c04").purpose.endswith("Hinge: and yet")
    assert not TURN_CODES & {row["code"] for row in validate_outline(outline)}
    brief = {"painting": {"title": "Harbour Watch", "artist": "Iris Bell"}}
    issues = validate_narration(narration, outline, brief=brief)
    allowed = TURN_CODES | {"attribution_phrase", "source_author_named", "cold_open_no_closing_question", "cold_open_bridge_missing"}
    assert not allowed & {row["code"] for row in issues}


@pytest.mark.parametrize("early", ["c01", "c02"])
def test_turn_fact_in_the_opening_or_ground_gets_a_warning(early):
    outline, narration = _story()
    outline.chapter(early).facts.append("f03")
    beat = narration.chapter(early).beats[0]
    beat.facts.append("f03")
    for issues in (validate_outline(outline), validate_narration(narration, outline)):
        warning, = [row for row in issues if row["code"] == "steps_turn_revealed_early"]
        assert (warning["level"], warning["chapter"], warning["fact"], warning["turn_chapter"]) == ("warning", early, "f03", "c04")
        assert not any(row["code"] == "ground_fact_late" and row.get("fact") == "f03" for row in issues)


@pytest.mark.parametrize("percent", [44, 45, 55, 67, 68, 69])
def test_turn_position_uses_planned_and_spoken_word_counts_inclusively(percent):
    outline, narration = _story()
    budgets = [50, 100, 10 * percent - 150, 100, 900 - 10 * percent]
    for chapter, spoken, length in zip(outline.chapters, narration.chapters, budgets):
        chapter.word_budget = length
        spoken.beats[0].text = words(length)
    for issues in (validate_outline(outline), validate_narration(narration, outline)):
        warnings = [row for row in issues if row["code"] == "steps_turn_position"]
        if 45 <= percent <= 68:
            assert not warnings
        else:
            warning, = warnings
            assert warning["level"] == "warning" and warning["chapter"] == "c04"
            assert warning["args"]["pct"] == percent


def test_named_research_is_a_report_and_source_author_guard_still_applies():
    outline, narration = _story()
    outline.facts.append(Fact("f05", "In 1924 Max Friedlander suggested the flare might be newer.", ["PAY-05"], "likely"))
    beat = narration.chapter("c04").beats[0]
    beat.text = "In 1924 a restorer named Max Friedlander suggested the flare might be newer."
    beat.facts = ["f05"]
    codes = {row["code"] for row in validate_narration(narration, outline) if row.get("beat") == beat.id}
    assert not codes & {"softener_stack", "instruction_echo", "attribution_phrase"}
    brief = {"sources": [{"author": "Max Friedlander", "paragraphs": [], "included": False}]}
    assert any(row["code"] == "source_author_named" for row in validate_narration(narration, outline, brief=brief))
    beat.facts = []
    assert any(row["code"] == "softener_stack" for row in validate_narration(narration, outline))


def test_case_allows_both_answers_and_background_in_history_chapters():
    outline, narration = _story()
    ground = outline.chapter("c02")
    ground.facts.append("f03")
    narration.chapter(ground.id).beats[0].facts.append("f03")
    background = [outline.facts[i] for i in (1, 3)]
    for fact in background:
        fact.does = "background"
    outline.chapter("c03").word_budget = 180
    narration.chapter("c03").beats[0].text = words(250)
    narration.chapter("c05").beats[0].text = words(80)
    case = {"kind": "case"}
    reading = {"kind": "reading"}
    outline.kind = "case"  # The model's optional label cannot change the project's behavior.
    checks = TURN_CODES | {"off_line_share", "chapter_no_step"}
    assert checks <= {i["code"] for i in validate_outline(outline, reading)}
    assert not checks & {i["code"] for i in validate_outline(outline, case)}
    assert TURN_CODES | {"off_line_over"} <= {i["code"] for i in validate_narration(narration, outline, brief=reading)}
    assert not (TURN_CODES | {"off_line_over"}) & {i["code"] for i in validate_narration(narration, outline, brief=case)}
    outline.chapters[0].word_budget = 91
    assert all("cold_open_budget" in {i["code"] for i in validate_outline(outline, b)} for b in (case, reading))
    for fact in background:
        fact.does = "aside"
    assert "off_line_share" in {i["code"] for i in validate_outline(outline, case)}


def test_case_source_author_exception_is_for_named_people_in_the_outline():
    outline, narration = _story()
    narration.chapter("c04").beats[0].text = "Ada Reed inspected the canvas. The dealer spoke to Iris Wyatt."
    brief = {"kind": "case", "sources": [{"author": "Ada Reed", "paragraphs": [], "included": False}, {"author": "Iris Wyatt", "paragraphs": [], "included": False}]}
    def names(settings):
        return [name for issue in validate_narration(narration, outline, brief=settings)
                if issue["code"] == "source_author_named" for name in issue["names"]]

    outline.people = [{"name": "Bert Reed", "job": "dealer"}]
    assert names(brief) == ["Reed", "Wyatt"]
    outline.people = [{"name": "Ada Reed", "job": "restorer"}]
    assert names(brief) == ["Wyatt"]
    assert names({**brief, "kind": "reading"}) == ["Reed", "Wyatt"]
