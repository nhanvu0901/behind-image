"""Fill the prompt templates in prompts/ by string replacement. The text the "copy prompt" button gives and the text
sent to a model through the API are the same text."""
from __future__ import annotations

import re
from pathlib import Path

from . import earlier_lines
from .brief import REPO_ROOT, build_brief, load_options, render_brief
from .stats import MAX_SENTENCE_WORDS, WPS_DEFAULT, sentences
from .limits import ANSWER_MAX_WORDS, BUDGET_WINDOW, CLOSING_MAX_WORDS, GROUND_TARGET, LOOK_INVITES_MAX, OFF_LINE_MAX, OUTRO_MAX_WORDS, OUTRO_MIN_WORDS
from .store import NChapter, Narration, Outline

PROMPTS = REPO_ROOT / "prompts"
KIND_BLOCK_FILES = {
    "CASE_OUTLINE": "kinds/case_outline.md",
    "CASE_VOICE": "kinds/case_voice.md",
    "CASE_CHECKLIST": "kinds/case_checklist.md",
    "CASE_ENDING": "kinds/case_ending.md",
    "CASE_JUDGE": "kinds/case_judge.md",
}
SYSTEM = ("You are a careful researcher and narrator for a video channel about paintings. "
          "Follow the instructions in the user message exactly, including the output layout.")
RETRY_MARK = "YOUR PREVIOUS ANSWER WAS REJECTED."
CUT_MARK = "YOUR PREVIOUS ANSWER IS TOO LONG."          # the note of the one rewrite of a chapter that came out over its budget (generate.py)


class PromptError(Exception):
    pass


_SHAPE_BLOCK = re.compile(r"<!--\s*shape:([a-z_,]+)\s*-->(.*?)<!--\s*/shape\s*-->", re.S)


def _filter_shapes(text: str, active_roles: set[str] | None) -> str:
    if active_roles is None:
        return text

    def keep(m: re.Match) -> str:
        roles = {r.strip() for r in m.group(1).split(",") if r.strip()}
        return m.group(2) if roles & active_roles else ""

    return _SHAPE_BLOCK.sub(keep, text)


def _read(name: str, root: Path | None = None, *, active_roles: set[str] | None = None) -> str:
    p = (root or PROMPTS) / name
    if not p.is_file():
        raise PromptError(f"missing template {name}")
    raw = _filter_shapes(p.read_text(encoding="utf-8"), active_roles)
    return re.sub(r"<!--.*?-->\s*", "", raw, flags=re.S).strip()


def _shape_roles(outline: Outline, want: list[str]) -> set[str] | None:
    """Active shape roles for a subset of chapters; None when writing the whole script."""
    if len(want) == len(outline.chapters):
        return None
    ans = answer_id(outline)
    roles: set[str] = set()
    for cid in want:
        oc = outline.chapter(cid)
        if oc is None:
            continue
        if oc.role in ("cold_open", "ground", "closing", "outro"):
            roles.add(oc.role)
        elif oc.id == ans:
            roles.add("answer")
        else:
            roles.add("chapter")
    return roles or None


def _chapter_paragraphs(outline: Outline, want: list[str]) -> set[str] | None:
    """Source paragraph IDs cited by the requested subset of chapters; None keeps the full brief."""
    if len(want) == len(outline.chapters):
        return None
    selected = [oc for cid in want if (oc := outline.chapter(cid)) is not None]
    if not selected:
        return None
    if all(oc.role == "outro" for oc in selected):
        return set()
    facts_by_id = {f.id: f for f in outline.facts}
    pids = {pid for oc in selected for fid in oc.facts if (f := facts_by_id.get(fid)) for pid in f.sources}
    return pids or None


def _format_section(which: str, root: Path | None) -> str:
    p = (root or PROMPTS) / "rules_format.md"
    if not p.is_file():
        raise PromptError("missing template rules_format.md")
    text = p.read_text(encoding="utf-8")
    parts = re.split(r"<!--\s*section:(\w+)\s*-->", text)
    secs = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    if which not in secs:
        raise PromptError(f"rules_format.md has no section {which}")
    return secs[which]


def outline_kind_lines(o: Outline) -> list[str]:
    lines = []
    if o.kind:
        lines.append(f"KIND: {o.kind}" + (f" | second: {o.second}" if o.second else ""))
    if o.timeline:
        lines += ["TIMELINE", *(" | ".join(row[key] for key in ("date", "who", "what")) for row in o.timeline)]
    if o.people:
        lines += ["PEOPLE", *(" | ".join(row[key] for key in ("name", "job")) for row in o.people)]
    return lines


def render_outline(o: Outline, *, include_kind: bool = True) -> str:
    """The outline in the same text layout `parse_outline` reads."""
    L = ["OUTLINE", "", f"THESIS: {o.thesis}"]
    if include_kind and (metadata := outline_kind_lines(o)):
        L += ["", *metadata]
    L += ["", "HOOKS"]
    L += [f"{h.id}: {h.text}" for h in o.hook_options]
    if o.hook_choice:
        L.append(f"HOOK CHOICE: {o.hook_choice}")
    L += ["", "FACTS"]
    for f in o.facts:
        mark = f" | {f.does}" if f.does else ""
        line = f"{f.id}{mark} | {f.certainty} | {', '.join(f.sources)} | {f.claim}"
        if f.conflict:
            line += f" | conflict: {f.conflict}"
        L.append(line)
    L += ["", "CHAPTERS"]
    for c in o.chapters:
        L += [f"## {c.id} {c.title}", f"ROLE: {c.role}", f"CARD: {'yes' if c.card else 'no'}", f"BUDGET: {c.word_budget}",
              f"PURPOSE: {c.purpose}", f"FACTS: {', '.join(c.facts) or ('none' if c.role == 'outro' else '')}", f"SHOW: {'; '.join(c.show)}", ""]
    L.append(f"TARGET WORDS: {o.budget_total}")
    return "\n".join(L)


def render_written(n: Narration, chapter_ids: list[str]) -> str:
    out = []
    for c in n.chapters:
        if c.id in chapter_ids and c.beats:
            out.append(f"## {c.id} {c.title}\n" + "\n\n".join(b.text for b in c.beats))
    return "\n\n".join(out)


def render_chapter(c: NChapter) -> str:
    """One written chapter in the layout the model answers in (its own answer, given back to it to be cut)."""
    out = [f"## {c.id} {c.title}"]
    for b in c.beats:
        out += [b.text, ">> facts: " + (", ".join(b.facts) or ("none" if c.role == "outro" else "")) + " | show: " + "; ".join(b.show), ""]
    return "\n".join(out).strip()


def word_range(outline: Outline, chapter) -> tuple[int, int]:
    """(lo, hi): the words a chapter of the outline may have. A body chapter may run BUDGET_WINDOW under or over its budget; the cold open
    keeps that window clipped to its own limits; the answer (the chapter right before the closing) and the closing have only a top."""
    budget = chapter.word_budget
    lo, hi = round(budget * (1 - BUDGET_WINDOW)), round(budget * (1 + BUDGET_WINDOW))
    if chapter.role == "outro":
        return OUTRO_MIN_WORDS, OUTRO_MAX_WORDS
    if chapter.role == "closing":
        return 0, min(CLOSING_MAX_WORDS, hi)
    if chapter.role == "cold_open":
        from .cold_open import MAX_WORDS, MIN_WORDS
        clip = lambda x: min(max(x, MIN_WORDS), MAX_WORDS)
        return clip(lo), clip(hi)
    if chapter.id == answer_id(outline):
        return 0, min(ANSWER_MAX_WORDS, hi)
    return lo, hi


def answer_id(outline: Outline) -> str | None:
    """The answer chapter: the chapter right before the closing (as `validate.validate_outline` finds it)."""
    chs = list(outline.chapters)
    idx = next((i for i, c in enumerate(chs) if c.role == "closing"), None)
    return chs[idx - 1].id if idx else None


def is_body(outline: Outline, chapter) -> bool:
    """A chapter with the budget window: not the cold open, the answer or the closing (they keep their own limits)."""
    return chapter.role not in ("cold_open", "closing", "outro") and chapter.id != answer_id(outline)


def task_line(outline: Outline, chapter) -> str:
    """The line of the script prompt's task that gives a chapter its length."""
    lo, hi = word_range(outline, chapter)
    if chapter.role in ("cold_open", "outro") or is_body(outline, chapter):
        return f"- {chapter.id} {chapter.title}: about {chapter.word_budget} words ({lo} to {hi})"
    return f"- {chapter.id} {chapter.title}: at most {hi} words"


def cut_note(words: int, budget: int, top: int, written: NChapter) -> str:
    """The note of the rewrite of a chapter that is over its budget (`word_range`): how many words to cut, what to cut first, and the text to cut."""
    return (f"{CUT_MARK} It has {words} words. The budget of this chapter is {budget}, and it may run to {top} at most. Write the chapter again with about {budget} words: that is at least {words - top} words fewer. Keep its order, its best lines, every fact it cites, what each thing it names is or meant, and for a cold open keep both the core question and the closing invitation after it; cut the least necessary wording first: a second example, a repeated explanation, a side note on a minor point. Add nothing new. Here is your previous answer:\n\n" + render_chapter(written))


def number_placeholders() -> dict[str, str]:
    """Every narration number the checks hold (bti/script/limits.py, the sentence targets, the listening limits), as `{{NAME}}` values. A prompt
    that writes one of these numbers by hand can name the placeholder instead, so the prompt and the check never drift apart (REVIEW-main B4).
    A name no template uses is simply not filled."""
    from . import limits as L
    from .measures import CASE_MAX_PEOPLE, CASE_MAX_STEPS_BACK, CASE_MAX_YEARS
    from .stats import STYLE_TARGETS
    names = ("ANSWER_MAX_WORDS", "CLOSING_MAX_WORDS", "ENDING_MIN_WORDS", "ENDING_MAX_WORDS", "OUTRO_MIN_WORDS", "OUTRO_MAX_WORDS",
             "COLD_OPEN_MIN_WORDS", "COLD_OPEN_MAX_WORDS", "COLD_OPEN_EARLY_WINDOW_WORDS", "FIRST_LINE_MAX_WORDS",
             "BRIDGE_MIN_WORDS", "BRIDGE_MAX_WORDS", "TURN_MIN_PCT", "TURN_MAX_PCT")
    out = {name: str(getattr(L, name)) for name in names}
    out.update({"MAX_SENTENCE_WORDS": str(MAX_SENTENCE_WORDS),
                "SENTENCE_MEDIAN_MIN": str(STYLE_TARGETS["median"][0]), "SENTENCE_MEDIAN_MAX": str(STYLE_TARGETS["median"][1]),
                "SHORT_SENTENCES_PCT": str(round(STYLE_TARGETS["share_under_4_max"] * 100)),
                "CASE_MAX_YEARS": str(CASE_MAX_YEARS), "CASE_MAX_PEOPLE": str(CASE_MAX_PEOPLE), "CASE_MAX_STEPS_BACK": str(CASE_MAX_STEPS_BACK)})
    return out


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


def fill_kind_blocks(template: str, brief: dict, root: Path | None = None) -> str:
    """Expand only the optional blocks the template actually references."""
    names = set(re.findall(r"\{\{(CASE_\w+)\}\}", template))
    for name, filename in KIND_BLOCK_FILES.items():
        if name not in names:
            continue
        token = "{{" + name + "}}"
        block = ""
        if brief.get("kind") == "case" and ((root or PROMPTS) / filename).is_file():
            block = _read(filename, root)
            classification = "KIND: case"
            if second := brief.get("second_kind"):
                classification += f" | second: {second}"
            block = _fill(block, {"CASE_CLASSIFICATION": classification})
        if not block:
            template = re.sub(r"(?m)^[ \t]*" + re.escape(token) + r"[ \t]*(?:\n|$)", "", template)
        template = template.replace(token, block)
    return template.strip()


def _notes(notes: str, opt_notes: str = "") -> str:
    n = "\n".join(x for x in (opt_notes.strip(), (notes or "").strip()) if x)
    return f"OWNER NOTES FOR THIS RUN (follow them; they override your taste)\n{n}" if n else ""


_CARD_AUTO = object()


def build_prompt(phase: str, pdir: Path, *, notes: str = "", chapters: list[str] | None = None,
                 narration: Narration | None = None, outline: Outline | None = None, brief: dict | None = None,
                 retry_message: str | None = None, cut_message: str | None = None, wps: float = WPS_DEFAULT, root: Path | None = None,
                 ending_card=_CARD_AUTO, options: dict | None = None) -> dict:
    """-> {"system", "user", "text"}; `text` is `user` (what the owner pastes into another chat). `retry_message` is the validator's sentence for a second try
    of an answer that could not be used; `cut_message` (made by `cut_note()`) is the note of the rewrite of a chapter that is over its budget.
    `ending_card` (worker endcard): the ending card of the painting (bti/script/endcard.py), None for none; left out, the card current for the project is used,
    so the "copy prompt" text and the text sent to a model stay the same. The outline gets it after the sources (the ENDING CARD block); a script
    prompt gets it in its task only when it writes the answer chapter or the closing chapter."""
    if phase == "context_check":
        from .context_check import SYSTEM as CONTEXT_SYSTEM, answer_summary, render_facts_for_context
        from .reader import render_for_reader
        if narration is None or outline is None:
            raise PromptError("the context_check prompt needs a narration and an outline")
        text = _fill(_read("context_check.md", root), {
            "QUESTION": outline.thesis.strip(),
            "ANSWER_SUMMARY": answer_summary(narration, outline),
            "FACTS": render_facts_for_context(outline),
            "NARRATION": render_for_reader(narration),
        }) + "\n"
        return {"system": CONTEXT_SYSTEM, "user": text, "text": text}
    if phase == "reader":
        from .reader import SYSTEM as READER_SYSTEM, render_for_reader
        if narration is None:
            raise PromptError("the reader prompt needs a narration")
        text = _fill(_read("reader.md", root), {"NARRATION": render_for_reader(narration)}) + "\n"
        return {"system": READER_SYSTEM, "user": text, "text": text}
    brief = brief or build_brief(pdir)
    if ending_card is _CARD_AUTO:
        from . import endcard
        ending_card = endcard.current(pdir, brief)
    opts = load_options(pdir) if options is None else options
    if phase == "outline" and opts["target_words"] is not None:
        notes = f"The owner asks for about {opts['target_words']} words.\n{notes}"
    want: list[str] = []
    active_roles: set[str] | None = None
    only_paragraphs: set[str] | None = None
    if phase == "script":
        if outline is None:
            raise PromptError("the script prompt needs an outline")
        want = chapters or [c.id for c in outline.chapters]
        bad = [c for c in want if outline.chapter(c) is None]
        if bad:
            raise PromptError(f"unknown chapter(s): {', '.join(bad)}")
        active_roles = _shape_roles(outline, want)
        only_paragraphs = _chapter_paragraphs(outline, want)
    elif phase != "outline":
        raise PromptError(f"unknown phase {phase!r}")
    limits = {"MAX_SENTENCE_WORDS": str(MAX_SENTENCE_WORDS), "GROUND_MIN": str(GROUND_TARGET[0]), "GROUND_MAX": str(GROUND_TARGET[1]),
              "BUDGET_WINDOW": str(round(BUDGET_WINDOW * 100)), "OFF_LINE_PERCENT": str(round(OFF_LINE_MAX * 100)),
              "LOOK_INVITES_MAX": str(LOOK_INVITES_MAX), **number_placeholders()}
    voice_raw = _read("rules_voice.md", root, active_roles=active_roles)
    history = earlier_lines.render(earlier_lines.load(pdir)) if active_roles is None or active_roles & {"cold_open", "outro"} else ""
    vals = {"BRIEF": render_brief(brief, only_paragraphs=only_paragraphs), "TARGET_WORDS": str(outline.budget_total) if outline else "", "WORDS_PER_SECOND": str(wps), **limits,
            "NOTES": _notes(notes, opts["notes"]), "EARLIER_LINES": history, "RULES_VOICE": _fill(fill_kind_blocks(voice_raw, brief, root), limits)}
    if phase == "outline":
        vals["FORMAT_OUTLINE"] = _format_section("outline", root)
        if ending_card:                     # worker endcard: "When an ENDING CARD is given below the sources" (prompts/outline.md, point 6)
            from . import endcard
            vals["BRIEF"] += "\n\n" + endcard.render_for_outline(ending_card)
        text = _fill(fill_kind_blocks(_read("outline.md", root), brief, root), vals)
    else:
        rest = [c.id for c in outline.chapters if c.id not in want]
        if active_roles == {"outro"}:
            rest = [c.id for c in outline.chapters if c.role == "closing" or c.id == answer_id(outline)]
        prev = render_written(narration, rest) if narration else ""
        vals["OUTLINE"] = render_outline(outline, include_kind=brief.get("kind") == "case")
        vals["FORMAT_SCRIPT"] = _format_section("script", root)
        vals["PREVIOUS"] = ("THE CHAPTERS ALREADY WRITTEN (context only; do not repeat them, do not rewrite them)\n" + prev + "\n") if prev else ""
        budgets = "\n".join(task_line(outline, c) for c in outline.chapters if c.id in want)
        if len(want) == len(outline.chapters):
            task = "Write the whole narration, every chapter, in outline order.\n"
        else:
            task = "Write ONLY the chapters listed here. Do not write the others.\n"
        vals["TASK"] = f"{task}{budgets}\nChapters to write now: {', '.join(want)}"
        cold = next((c for c in narration.chapters if c.role == "cold_open" and c.id in rest), None) if narration else None
        if cold:
            for c in outline.chapters:
                if c.id not in want:
                    continue
                for beat in cold.beats:
                    shared = [fid for fid in c.facts if fid in beat.facts]
                    quoted = ' '.join(f'"{s}"' for s in sentences(beat.text)) if shared else ''
                    if quoted:
                        vals["TASK"] += (f"\n- {c.id}: The cold open cites {', '.join(shared)}: {quoted} "
                                         "Tell the cited facts in full here in new words. Share no run of four words "
                                         "with these sentences except names, numbers and dates; keep exact names, "
                                         "quantities, and established object phrases rather than swapping them for "
                                         "vague synonyms just to avoid a four-word overlap.")
        if ending_card:                     # worker endcard: the answer and the closing chapters only (prompts/rules_voice.md, THE ENDING CARD)
            from . import endcard
            ans, clo = endcard.answer_and_closing(outline)
            if (ans and ans in want) or (clo and clo in want):
                vals["TASK"] += "\n\n" + endcard.render_for_narration(ending_card, outline.thesis, ans if ans in want else None, clo if clo in want else None)
        text = _fill(fill_kind_blocks(_read("script.md", root, active_roles=active_roles), brief, root), vals)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    if retry_message:
        text += f"\n{RETRY_MARK} {retry_message}\nWrite the answer again, complete, in the exact layout above.\n"
    if cut_message:
        text += f"\n{cut_message}\n\nWrite the answer again, complete, in the exact layout above.\n"
    return {"system": SYSTEM, "user": text, "text": text}
