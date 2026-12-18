from bti.evals.runner import briefing
from bti.script import endcard, prompting, versions
from bti.script.brief import build_brief
from bti.script.measures import EAR_LIMITS
from bti.script.parse import parse_outline
from bti.script.store import Outline

from script_helpers import make_narration, make_outline, make_project


def test_reading_prompts_are_byte_identical_and_case_blocks_expand(tmp_path):
    project = make_project(tmp_path / "projects")
    plain = tmp_path / "plain"
    plain.mkdir()
    blocks = tmp_path / "blocks"
    blocks.mkdir()
    tokens = {
        "outline.md": "CASE_OUTLINE",
        "rules_voice.md": "CASE_VOICE",
        "script.md": "CASE_CHECKLIST",
        "ending_card.md": "CASE_ENDING",
        "narration_judge.md": "CASE_JUDGE",
    }
    for original in prompting.PROMPTS.glob("*.md"):
        text = original.read_text(encoding="utf-8")
        if original.name == "rules_voice.md":
            text += "\nListening targets: {{CASE_MAX_YEARS}} years and {{CASE_MAX_PEOPLE}} people.\n"
        (plain / original.name).write_text(text, encoding="utf-8")
        if name := tokens.get(original.name):
            text = text.rstrip("\n") + "\n{{" + name + "}}\n"
        (blocks / original.name).write_text(text, encoding="utf-8")
    (blocks / "kinds").mkdir()
    b = build_brief(project)
    case = {**b, "kind": "case", "second_kind": "reading"}
    outline, narration = make_outline(), make_narration()
    nums = {label: versions.numbers(narration, outline, brief=b) for label in ("A", "B")}

    def prompts(root, brief):
        return {
            "outline": prompting.build_prompt("outline", project, brief=brief, root=root, ending_card=None),
            "script": prompting.build_prompt("script", project, brief=brief, outline=outline, root=root, ending_card=None),
            "chapter": prompting.build_prompt("script", project, brief=brief, outline=outline, narration=narration,
                                              chapters=["c02"], root=root, ending_card=None, cut_message="Shorten this."),
            "reader": prompting.build_prompt("reader", project, narration=narration, root=root),
            "ending": endcard.build_prompt(brief, root),
            "judge": versions.judge_prompt(outline, {"A": "First.", "B": "Second."}, nums, root=root, brief=brief),
        }

    assert prompts(plain, b) == prompts(blocks, b)
    assert prompts(plain, case) == prompts(blocks, case)  # missing fragments are empty
    for brief in (b, case):
        text = prompts(blocks, brief)["script"]["user"]
        assert f"Listening targets: {EAR_LIMITS['years_said']} years and {EAR_LIMITS['people_named']} people." in text
        assert "{{CASE_MAX_YEARS}}" not in text and "{{CASE_MAX_PEOPLE}}" not in text
    for token, filename in prompting.KIND_BLOCK_FILES.items():
        (blocks / filename).write_text(f"Fragment {token}. {{{{CASE_CLASSIFICATION}}}}", encoding="utf-8")
    assert prompts(plain, b) == prompts(blocks, b)
    rendered = prompts(blocks, case)
    for phase in ("outline", "script", "chapter", "ending", "judge"):
        text = rendered[phase] if phase == "ending" else rendered[phase]["user"]
        token = "CASE_CHECKLIST" if phase in ("script", "chapter") else f"CASE_{phase.upper()}"
        assert f"Fragment {token}." in text and "KIND: case | second: reading" in text
    assert "Fragment CASE_VOICE." in rendered["script"]["user"]
    assert rendered["reader"] == prompts(plain, b)["reader"]
    sha = endcard.brief_sha(case, blocks)
    (blocks / "kinds/case_ending.md").write_text("Updated ending.", encoding="utf-8")
    assert endcard.brief_sha(case, blocks) != sha
    assert endcard.brief_sha(b, blocks) == endcard.brief_sha(b, plain)


def test_case_block_changes_the_eval_prompt_fingerprint(tmp_path):
    prompts = tmp_path / "prompts"
    (prompts / "kinds").mkdir(parents=True)
    (prompts / "outline.md").write_text("{{CASE_OUTLINE}}", encoding="utf-8")
    old = briefing("outline", tmp_path)
    (prompts / "kinds/case_outline.md").write_text("New fragment.", encoding="utf-8")
    new = briefing("outline", tmp_path)
    assert new["hash"] != old["hash"]
    assert "prompts/kinds/case_outline.md" in new["files"]


def test_optional_case_outline_metadata_survives_the_text_and_document_round_trips():
    outline = make_outline()
    old = prompting.render_outline(outline)
    text = old.replace("\nHOOKS", """
KIND: CASE | second: reading
## Timeline
- 1940s | Ada Flint | Reads the record
- incomplete row
PEOPLE:
| name | job |
| --- | --- |
| Ada Flint | keeper |
HOOKS""", 1)
    parsed = parse_outline(text)
    assert parsed.ok, parsed.error
    assert (parsed.outline.kind, parsed.outline.second) == ("case", "reading")
    assert parsed.outline.timeline == [{"date": "1940s", "who": "Ada Flint", "what": "Reads the record"}]
    assert parsed.outline.people == [{"name": "Ada Flint", "job": "keeper"}]
    assert "KIND: case | second: reading" in prompting.render_outline(parsed.outline)
    assert Outline.from_dict(parsed.outline.to_dict()).people == parsed.outline.people
    assert "timeline" not in outline.to_dict() and "kind" not in outline.to_dict()
