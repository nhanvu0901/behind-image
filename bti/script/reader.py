"""The first-time viewer's prompt input, answer, and narration findings."""
from __future__ import annotations

import json
import re

from .store import Narration, Outline

SYSTEM = ("You watch documentary videos about paintings as an ordinary first-time viewer. "
          "You know nothing about the painting beyond what the narration tells you. "
          "You judge plainly, and you answer with one JSON object and nothing else.")


def numbered_beats(narration: Narration):
    return enumerate(((chapter, beat) for chapter in narration.chapters for beat in chapter.beats), 1)


def render_for_reader(narration: Narration) -> str:
    lines = []
    number = 0
    for chapter in narration.chapters:
        lines.append(f"{chapter.id} {chapter.title.upper()}")
        for beat in chapter.beats:
            number += 1
            lines.append(f"[{number}] {beat.text}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _first_object(text: str) -> dict:
    decoder = json.JSONDecoder()
    for start in re.finditer(r"\{", text or ""):
        try:
            answer, _ = decoder.raw_decode(text, start.start())
        except (ValueError, RecursionError):
            continue
        return answer
    raise ValueError("the reader's answer has no JSON object")


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _items(value) -> list:
    return value if isinstance(value, list) else []


def parse_reader(text: str, chapter_ids, beat_count: int) -> dict:
    data = _first_object(text)
    known = set(chapter_ids)
    chapters = {}
    for row in _items(data.get("chapters")):
        if isinstance(row, dict) and (cid := _text(row.get("id"))) in known:
            chapters[cid] = _text(row.get("adds"))
    lost = []
    for value in _items(data.get("lost")):
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
            value = int(value)
        if type(value) is int and 1 <= value <= beat_count and value not in lost:
            lost.append(value)
    follows = data.get("follows")
    return {"question": _text(data.get("question")), "answer": _text(data.get("answer")),
            "follows": follows is True or _text(follows).lower() == "yes", "missing": _text(data.get("missing")),
            "chapters": chapters, "lost": lost,
            "unexplained": [s for value in _items(data.get("unexplained")) if (s := _text(value))]}


def rewrite_notes(answer: dict, narration: Narration, outline: Outline) -> dict[str, str]:
    first_lost = {}
    lost = set(answer["lost"])
    for number, (chapter, beat) in numbered_beats(narration):
        if number in lost:
            first_lost.setdefault(chapter.id, " ".join(beat.text.split()[:8]))
    notes = {}
    for chapter in outline.chapters:
        finding = []
        if chapter.role == "chapter" and answer["chapters"].get(chapter.id, "").lower() == "nothing":
            finding.append("Of this chapter they said that it told them nothing the answer needs.")
        if chapter.role not in ("cold_open", "outro") and chapter.id in first_lost:
            finding.append(f'At the paragraph that begins "{first_lost[chapter.id]}" they could not tell why they were being told this.')
        if finding:
            notes[chapter.id] = (
                f"A first-time viewer read the whole narration without the outline. They took the video's question to be: {answer['question']} "
                + " ".join(finding)
                + " Write this chapter again so that it is a step toward the answer: build it on its facts marked step or other, tell for each "
                  "the human fact that makes it bear on the question, and keep any aside to a sentence or two in the middle. Keep every fact "
                  "of the chapter's FACTS line, its budget and the voice rules, and do not announce the reasoning."
            )
    return notes


def review_issues(narration: Narration) -> list[dict]:
    from .validate import issue

    review = narration.reader_review
    if not review or review.get("rev") != narration.rev():
        return []
    if review.get("skipped"):
        return [issue("info", "reader_skipped", "The first-time viewer check could not be completed.")]
    answer = review.get("answer")
    if not isinstance(answer, dict):
        return []
    question, response = _text(answer.get("question")), _text(answer.get("answer"))
    out = [issue("info", "reader_question", f"The first-time viewer heard this question: {question} Their answer: {response}",
                 args={"question": question, "answer": response})]
    adds = answer.get("chapters")
    if isinstance(adds, dict):
        for chapter in narration.chapters:
            if chapter.role == "chapter" and _text(adds.get(chapter.id)).lower() == "nothing":
                out.append(issue("warning", "reader_chapter_adds_nothing",
                                 f"The first-time viewer found that chapter {chapter.id} tells them nothing the answer needs.", chapter=chapter.id))
    lost = {v for v in _items(answer.get("lost")) if type(v) is int}
    for number, (chapter, beat) in numbered_beats(narration):
        if number in lost and chapter.role != "outro":
            out.append(issue("warning", "reader_lost", f"The first-time viewer could not tell why paragraph {number} was there.",
                             chapter=chapter.id, beat=beat.id, args={"paragraph": number}))
    if answer.get("follows") is False:
        missing = _text(answer.get("missing"))
        out.append(issue("warning", "reader_answer_unprepared", f"The answer did not follow for a first-time viewer. What was missing: {missing}",
                         args={"missing": missing}))
    unexplained = [s for v in _items(answer.get("unexplained")) if (s := _text(v))]
    if unexplained:
        out.append(issue("info", "reader_unexplained", f"The first-time viewer wanted to know more about: {', '.join(unexplained)}.",
                         args={"unexplained": unexplained}))
    return out
