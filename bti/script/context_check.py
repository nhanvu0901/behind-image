"""Modern-audience context clarity pass: prompt inputs, JSON parsing, and chapter rewrite notes."""
from __future__ import annotations

import re

from . import reader
from .store import Narration, Outline

EXCLUDED_ROLES = ("cold_open", "closing", "outro")

SYSTEM = (
    "You are a modern-audience clarity editor for a YouTube documentary about one painting. "
    "Decide whether ONE unfamiliar historical, religious, social, or institutional concept "
    "needs a brief plain-English explanation. "
    "Answer with one JSON object and nothing else."
)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_needed(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes")
    return False


def _parse_int(value) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return int(value.strip())
    if type(value) is int:
        return value
    return None


def render_facts_for_context(outline: Outline) -> str:
    """Compact listing of outline facts so the checker knows which painting-specific claims are grounded."""
    lines = []
    for f in outline.facts:
        mark = f.does or "unmarked"
        line = f"{f.id} [{mark}, {f.certainty}] {f.claim}"
        if f.conflict:
            line += f" (conflict: {f.conflict})"
        lines.append(line)
    return "\n".join(lines) or "(no facts)"


def answer_summary(narration: Narration, outline: Outline) -> str:
    """Ending answer (and mid-video turn when present) so earlier chapters never spoil it."""
    from .prompting import answer_id
    from .validate import _steps_turn

    parts: list[str] = []
    turn_cid, _ = _steps_turn(outline)
    if turn_cid:
        turn_oc = outline.chapter(turn_cid)
        turn_nc = narration.chapter(turn_cid)
        if turn_oc is not None:
            body = " ".join(b.text.strip() for b in turn_nc.beats if b.text.strip()) if turn_nc else ""
            parts.append(f"Mid-video turn ({turn_oc.id} {turn_oc.title}): {body or turn_oc.purpose}".strip())
    ans_cid = answer_id(outline)
    if ans_cid:
        ans_oc = outline.chapter(ans_cid)
        ans_nc = narration.chapter(ans_cid)
        if ans_oc is not None:
            body = " ".join(b.text.strip() for b in ans_nc.beats if b.text.strip()) if ans_nc else ""
            parts.append(f"Ending answer ({ans_oc.id} {ans_oc.title}): {body or ans_oc.purpose}".strip())
    if not parts and outline.thesis.strip():
        parts.append(f"Question/thesis: {outline.thesis.strip()}")
    return "\n\n".join(parts) or "(no ending answer chapter)"


def parse_context_check(text: str, narration: Narration) -> dict:
    """Parse and validate the model's JSON answer for `PHASE: context_check`."""
    data = reader.first_object(text)
    if not isinstance(data, dict):
        raise ValueError("the context check answer is not a JSON object")
    reason = _text(data.get("reason"))
    if not _parse_needed(data.get("needed")):
        return {"needed": False, "reason": reason}

    chapter_id = _text(data.get("chapter"))
    chapter = narration.chapter(chapter_id)
    if chapter is None:
        return {"needed": False, "reason": reason or f"chapter {chapter_id!r} not found"}
    if chapter.role in EXCLUDED_ROLES:
        return {"needed": False, "reason": reason or f"chapter {chapter_id!r} has excluded role {chapter.role!r}"}

    concept = _text(data.get("concept"))
    explain = _text(data.get("explain"))
    if not concept or not explain:
        return {"needed": False, "reason": reason or "missing concept or explanation"}

    after_raw = _parse_int(data.get("after_paragraph"))
    after_paragraph: int | None = None
    if after_raw is not None:
        beats_by_num = {num: (ch, beat) for num, (ch, beat) in reader.numbered_beats(narration)}
        if after_raw in beats_by_num and beats_by_num[after_raw][0].id == chapter.id:
            after_paragraph = after_raw

    return {
        "needed": True,
        "concept": concept,
        "chapter": chapter.id,
        "after_paragraph": after_paragraph,
        "reason": reason,
        "explain": explain,
        "painting_link": _text(data.get("painting_link")),
    }


def build_rewrite_note(check: dict, narration: Narration, outline: Outline) -> tuple[str, str] | None:
    """Return (chapter_id, rewrite_note) when `check` requires inserting one clarification beat, else None."""
    if not isinstance(check, dict) or not check.get("needed"):
        return None
    chapter_id = _text(check.get("chapter"))
    concept = _text(check.get("concept"))
    explain = _text(check.get("explain"))
    if not chapter_id or not concept or not explain:
        return None
    chapter = narration.chapter(chapter_id)
    oc = outline.chapter(chapter_id)
    if chapter is None or oc is None or chapter.role in EXCLUDED_ROLES or oc.role in EXCLUDED_ROLES:
        return None

    anchor_snippet = ""
    after_paragraph = check.get("after_paragraph")
    if type(after_paragraph) is int:
        beats_by_num = {num: (ch, beat) for num, (ch, beat) in reader.numbered_beats(narration)}
        found = beats_by_num.get(after_paragraph)
        if found and found[0].id == chapter.id:
            anchor_snippet = " ".join(found[1].text.split()[:8])

    where = (
        f'right after the paragraph that begins "{anchor_snippet}"'
        if anchor_snippet
        else f'right where "{concept}" is first introduced in this chapter'
    )
    painting_link = _text(check.get("painting_link"))

    parts = [
        f'Add a brief clarification {where} to explain "{concept}" for a modern general viewer '
        f'(upper-intermediate English, B2 / IELTS 6.5). '
        'Add only the explanation a first-time listener needs: usually one sentence is enough; '
        'use a second only if the practical relationship would otherwise stay unclear. '
        'There is no minimum word count (keep every sentence at most 25 words).',
        f'For this clarification only, you are explicitly allowed to define this general historical concept in everyday plain English '
        f'using this explanation: {explain} '
        'Do NOT add extra dates or extra proper names, and do NOT use attribution phrases like "historians say" or "scholars note".',
    ]
    if painting_link:
        parts.append(
            f'This grounded connection to the painting is available if needed: {painting_link} '
            'Do not repeat a connection already clear from nearby sentences. '
            'Add NO invented painting-specific claims, and do NOT reveal or spoil the ending answer or mid-video turn.'
        )
    else:
        parts.append(
            'Do NOT invent any painting-specific claims, and do NOT reveal or spoil the ending answer or mid-video turn.'
        )
    parts.append(
        'Prefer fitting the clarification naturally into an existing beat when it fits; '
        'create a separate beat with a concrete visual `>> show:` suggestion and `>> facts: none` only when it needs a different visual focus. '
        'Preserve citation grounding so general background is never falsely cited as a book fact. '
        'Preserve every existing beat, its sentence order, its fact citations, and all voice and format rules in this chapter.'
    )
    return chapter.id, " ".join(parts)
