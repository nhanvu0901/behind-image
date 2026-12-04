from bti.script.parse import ParseResult, _parse_fact_line
from bti.script.store import OChapter, load_outline, save_outline
from bti.script.validate import validate_narration, validate_outline
from script_helpers import make_narration, make_outline, words


def test_fact_mark_is_read_only_before_the_claim():
    marked = _parse_fact_line("f01 | StEp | likely | PAY-01 | A step | aside | conflict: disputed", "f99", ParseResult(False), None)
    legacy = _parse_fact_line("f02 | likely | PAY-01 | The last step | step", "f99", ParseResult(False), None)
    assert (marked.does, marked.claim, marked.conflict) == ("step", "A step | aside", "disputed")
    assert (legacy.does, legacy.claim) == ("", "The last step | step")


def test_mark_is_saved_only_if_present(tmp_path):
    outline = make_outline(approved=True)
    old_rev = outline.rev()
    outline.facts[0].does = "ground"
    rev = save_outline(tmp_path, outline)
    loaded = load_outline(tmp_path)
    assert rev != old_rev
    assert loaded.to_dict()["facts"][0]["does"] == "ground"
    assert "does" not in loaded.to_dict()["facts"][1]
    assert not loaded.approved_fresh()


def test_outline_line_checks_find_missing_marks_and_steps_and_a_misplaced_ground():
    outline = make_outline()
    codes = {"fact_no_mark", "chapter_no_step", "ground_mark_elsewhere", "off_line_share"}
    assert not codes.intersection(i["code"] for i in validate_outline(outline))
    outline.facts[1].does = "ground"
    issues = {i["code"]: i for i in validate_outline(outline) if i["code"] in codes}
    assert (issues["fact_no_mark"]["level"], issues["fact_no_mark"]["fact"]) == ("error", "f01")
    assert (issues["chapter_no_step"]["level"], issues["chapter_no_step"]["chapter"]) == ("error", "c02")
    assert (issues["ground_mark_elsewhere"]["level"], issues["ground_mark_elsewhere"]["fact"]) == ("warning", "f02")
    outline.chapters.insert(1, OChapter("c04", "ground", facts=["f02"]))
    assert "ground_mark_elsewhere" not in {i["code"] for i in validate_outline(outline)}


def test_outline_share_uses_chapter_budgets_and_ranks_contributors():
    outline = make_outline()
    outline.facts[0].does = "other"
    outline.facts[1].does = "aside"
    outline.chapters[1].facts = ["f01", "f02"]
    outline.chapters[2].facts = ["f02"]
    outline.chapters[2].word_budget = 50
    finding, = [i for i in validate_outline(outline) if i["code"] == "off_line_share"]
    assert finding["level"] == "warning" and finding["chapters"] == ["c02", "c03"]
    assert "43 percent" in finding["message"]
    outline.chapters[2].word_budget = 100
    finding, = [i for i in validate_outline(outline) if i["code"] == "off_line_share"]
    assert finding["level"] == "error" and "50 percent" in finding["message"]
    assert "chapter_no_step" not in {i["code"] for i in validate_outline(outline)}


def test_narration_share_splits_words_by_fact_and_counts_uncited_beats():
    outline = make_outline()
    narration = make_narration(sizes=(20,), per_chapter=2)
    assert "line_share" not in {i["code"] for i in validate_narration(narration, outline)}
    outline.facts[0].does = "step"
    outline.facts[1].does = "background"
    first, second = narration.chapters[0].beats
    first.facts = ["f01", "f02"]
    second.facts = []
    findings = {i["code"]: i for i in validate_narration(narration, outline)}
    assert findings["line_share"]["level"] == "info"
    assert findings["line_share"]["args"]["shares"] == {
        "ground": 0, "step": 25, "other": 0, "aside": 0, "background": 25, "unmarked": 50,
    }
    assert "off_line_over" not in findings
    second.text = words(80)
    second.facts = ["f02"]
    finding = next(i for i in validate_narration(narration, outline) if i["code"] == "off_line_over")
    assert finding["level"] == "warning" and "94 percent" in finding["message"]
