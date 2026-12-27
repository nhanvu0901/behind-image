"""The first-time viewer's prompt input, answer, and narration findings."""
from __future__ import annotations

import json
import re

from .limits import COLD_OPEN_EARLY_WINDOW_WORDS
from .store import Narration, Outline

MAX_WORDS = 20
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


first_object = _first_object       # brief 7: the judge of two narrations reads its answer with the same tolerant reader (bti/script/versions.py)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _items(value) -> list:
    return value if isinstance(value, list) else []


def word_findings(words, narration: Narration):
    """Map each reported word or phrase to the first matching beat of each chapter."""
    beats = list(numbered_beats(narration))
    findings = {}
    seen = set()
    for value in _items(words):
        word = _text(value)
        key = " ".join(word.casefold().split())
        if not key or key in seen or not any(c.isalnum() for c in key):
            continue
        seen.add(key)
        pattern = r"\s+".join(re.escape(part) for part in key.split())
        match = re.compile(r"(?<!\w)" + pattern + r"(?!\w)")
        chapters = {}
        for _, (chapter, beat) in beats:
            if chapter.id not in chapters and match.search(beat.text.casefold()):
                chapters[chapter.id] = beat.id
        if chapters:
            findings[word] = chapters
            if len(findings) == MAX_WORDS:
                break
    return findings


def parse_reader(text: str, narration: Narration) -> dict:
    data = _first_object(text)
    known = {chapter.id for chapter in narration.chapters}
    beat_count = sum(len(chapter.beats) for chapter in narration.chapters)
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
    unexplained: list[str] = []
    unexplained_at: list[dict] = []
    for value in _items(data.get("unexplained")):
        if isinstance(value, dict):
            what = _text(value.get("what"))
            if not what:
                continue
            unexplained.append(what)
            para = value.get("paragraph")
            if isinstance(para, str) and re.fullmatch(r"[0-9]{1,9}", para.strip()):
                para = int(para)
            if type(para) is int and 1 <= para <= beat_count:
                unexplained_at.append({"paragraph": para, "what": what})
        elif (s := _text(value)):
            unexplained.append(s)
    out = {"question": _text(data.get("question")), "answer": _text(data.get("answer")),
           "follows": follows is True or _text(follows).lower() == "yes", "missing": _text(data.get("missing")),
           "chapters": chapters, "lost": lost,
           "unexplained": unexplained,
           "words": list(word_findings(data.get("words"), narration))}
    if unexplained_at:
        out["unexplained_at"] = unexplained_at
    return out


def rewrite_notes(answer: dict, narration: Narration, outline: Outline) -> dict[str, str]:
    from .prompting import answer_id

    beats_by_num = {number: (chapter, beat) for number, (chapter, beat) in numbered_beats(narration)}
    first_lost = {}
    lost = set(answer.get("lost") or [])
    for number, (chapter, beat) in beats_by_num.items():
        if number in lost:
            first_lost.setdefault(chapter.id, " ".join(beat.text.split()[:8]))
    unexplained_by_chapter: dict[str, list[tuple[str, str]]] = {}
    for row in _items(answer.get("unexplained_at")):
        if not isinstance(row, dict):
            continue
        para, what = row.get("paragraph"), _text(row.get("what"))
        if type(para) is int and what and para in beats_by_num:
            ch, beat = beats_by_num[para]
            if ch.role != "outro":
                unexplained_by_chapter.setdefault(ch.id, []).append((" ".join(beat.text.split()[:8]), what))
    words_by_chapter = {}
    for word, locations in word_findings(answer.get("words"), narration).items():
        for chapter in locations:
            words_by_chapter.setdefault(chapter, []).append(word)
    ans_cid = answer_id(outline)
    missing_answer = _text(answer.get("missing")) if answer.get("follows") is False else ""
    notes = {}
    for chapter in outline.chapters:
        finding = []
        parts = []
        has_lost = chapter.role not in ("cold_open", "outro") and chapter.id in first_lost
        if chapter.role == "chapter" and (answer.get("chapters") or {}).get(chapter.id, "").lower() == "nothing":
            finding.append("Of this chapter they said that it told them nothing the answer needs.")
        if has_lost:
            finding.append(f'At the paragraph that begins "{first_lost[chapter.id]}" they could not tell why they were being told this.')
        if finding:
            keep = ("every fact marked step or other, the budget and the voice rules" if has_lost
                    else "every fact of the chapter's FACTS line, its budget and the voice rules")
            parts.append(
                f"A first-time viewer read the whole narration without the outline. They took the video's question to be: {answer.get('question', '')} "
                + " ".join(finding)
                + " Write this chapter again so that it is a step toward the answer: build it on its facts marked step or other, tell for each "
                  f"the human fact that makes it bear on the question, and keep any aside to a sentence or two in the middle. Keep {keep}, "
                  "and do not announce the reasoning."
            )
        if chapter.id in unexplained_by_chapter:
            items = "; ".join(f'at the paragraph that begins "{snip}" ({what})' for snip, what in unexplained_by_chapter[chapter.id])
            note = (
                f"A first-time viewer found these places unclear or unexplained: {items}. "
                "Clarify each briefly in place using only what the sources say: restore any dropped context or contrast link between sentences; "
                "when a sentence is illogical, contradicts another, or frames an obvious mismatch as merely unknown, fix the faulty logic or state the mismatch directly from the sources rather than hiding behind vague passive hedging like \"is unknown\"; "
                "only when the sources genuinely leave a detail out, note that plainly or drop the loose mention rather than guessing. "
                "Keep sentences crisp and spoken — split into a short follow-up sentence instead of stuffing explanatory clauses into a long sentence. "
                "Keep every fact (never drop a fact that identifies who a figure is or explains a cause), the order of the sentences, the budget and the voice rules."
            )
            if chapter.role == "cold_open":
                note += f" Keep the painting and painter names within the first {COLD_OPEN_EARLY_WINDOW_WORDS} words, the core question, and the closing invitation."
            parts.append(note)
        if chapter.id == ans_cid and missing_answer:
            parts.append(
                f"A first-time viewer felt the answer did not follow from the earlier chapters. What was missing: {missing_answer} "
                "Revise this answer chapter so it rests only on what earlier chapters and the sources establish: "
                "state the missing link briefly if the sources support it, or remove any unsupported assumption. "
                "Add nothing outside the sources; keep the budget and the voice rules."
            )
        if chapter.id in words_by_chapter:
            words = ", ".join(words_by_chapter[chapter.id])
            note = (
                "A listener whose English is at an upper-intermediate level (B2, about IELTS 6.5) did not understand these words at first hearing: "
                f"{words}. Say the same things with everyday words in their place. When a thing has no everyday name, keep its name and explain it "
                "in a brief phrase or short follow-up sentence without bloating a long sentence. Change only the sentences that hold these words; "
                "keep every fact (never drop a fact that identifies who a figure is or explains a cause), the order of the sentences, the budget and the voice rules."
            )
            if chapter.role == "cold_open":
                note += f" Keep the painting and painter names within the first {COLD_OPEN_EARLY_WINDOW_WORDS} words, the core question, and the closing invitation."
            elif chapter.role == "outro":
                note += " Keep its one ask."
            parts.append(note)
        if has_lost:
            parts.append(
                "If the paragraph they were lost at rests on a fact marked ground, aside or background that this chapter does not need there, "
                "say that fact as a short clause inside the sentence that uses it, or leave it out of this chapter. Every fact marked step or other stays."
            )
        if parts:
            notes[chapter.id] = " ".join(parts)
    return notes


def current_review(narration: Narration) -> dict:
    review = narration.reader_review
    return review if review and review.get("rev") == narration.rev() else {}


def review_issues(narration: Narration) -> list[dict]:
    from .validate import issue

    review = current_review(narration)
    if not review:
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
    for word, locations in word_findings(answer.get("words"), narration).items():
        chapter = next(iter(locations))
        out.append(issue("warning", "hard_words", f"The first-time viewer did not understand {word!r}.",
                         chapter=chapter, beat=locations[chapter], word=word))
    return out
