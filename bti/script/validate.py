"""Validation of an outline and of a narration (design section 2.7).

Issue = {"level": "error"|"warning"|"info", "code", "message", "chapter"?, "beat"?}.
Errors block approval. Warnings and info never do.
"""
from __future__ import annotations

import re
from functools import lru_cache
from itertools import combinations, groupby
from pathlib import Path

from . import cold_open, earlier_lines, reader, sourcenames
from .measures import CASE_LIMITS, EAR_LIMITS
from .stats import MAX_SENTENCE_WORDS, STYLE_TARGETS, WPS_DEFAULT, count_words, minutes, narration_stats, sentences
from .limits import TURN_MAX_PCT, TURN_MIN_PCT
from .limits import (
    ANSWER_MAX_WORDS, BUDGET_WINDOW, CLOSING_MAX_TURN_BACK_FACTS, CLOSING_MAX_WORDS,
    ENDING_MAX_WORDS, ENDING_MIN_WORDS, GROUND_TOLERANCE, LOOK_INVITES_MAX, OFF_LINE_MAX, OFF_LINE_TOLERANCE, OUTRO_MAX_WORDS, OUTRO_MIN_WORDS, SOFTENERS_PER_1000, TOTAL_OVER_BUDGET_WINDOW, WORDS_PER_THING,
)
from .prompting import answer_id, is_body, word_range
from .store import FACT_MARKS, Narration, Outline, chapter_order_differs
from .. import textfold

MARKUP = [
    (re.compile(r"^\s*#{1,6}\s"), "a heading mark (#)"),
    (re.compile(r"^\s*>>"), "a metadata line (>>)"),
    (re.compile(r"\*\*|__"), "bold marks"),
    (re.compile(r"`"), "a code mark"),
    (re.compile(r"<[^>\n]{1,40}>"), "an HTML or angle-bracket tag"),
    (re.compile(r"\[[^\]\n]{1,80}\]"), "square brackets (a tag or stage direction)"),
    (re.compile(r"\((?:pause|beat|music|sfx|cut|b-?roll|show|visual|on screen|silence)\b[^)]{0,200}\)", re.I), "a stage direction"),
    (re.compile(r"\b(?:facts|show)\s*:\s*\S", re.I), "a facts/show metadata fragment"),
    (re.compile(r"\b[A-Z]{3}-\d{2,3}\b"), "a source paragraph id"),
    (re.compile(r"\bf\d{2,}\b"), "a fact id"),
    (re.compile(r"^\s*(?:word count|hook|chapter \d+)\b\s*[:=]", re.I), "a label"),
    (re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S"), "a list marker"),
    (re.compile(r"\|"), "a table bar"),
]
NARRATOR_I = re.compile(r"\b(?:I(?:['’](?:m|ve))?|my|me)\b", re.I)
LOOK_INVITE_RE = re.compile(
    r"^\W*(?:(?:and|but|so|now|then)(?:\s*,\s*|\s+))?"
    r"(?:look|turn|come\s+back|go\s+back|follow|notice|see|watch)\b",
    re.I,
)
_SHARED_LOOKING = re.compile(r"\byou\s+and\s+(?:i|me)\b(?!['’]\w)", re.I)
_UNMARKED_QUOTE = re.compile(r"\b(?:reads|wrote|says)\s*,\s*(?=\w).*$", re.I)
NON_CONCLUSIONS = (
    r"i\s+cannot\s+decide", r"i\s+can['’]t\s+decide",
    r"i\s+am\s+not\s+sure", r"i['’]m\s+not\s+sure",
    r"i\s+cannot\s+tell", r"i\s+do\s+not\s+know",
    r"i\s+don['’]t\s+know", r"does\s+not\s+tell\s+me",
    r"cannot\s+make\s+up\s+my\s+mind",
)
NON_CONCLUSION_RE = re.compile(r"\b(?:" + "|".join(NON_CONCLUSIONS) + r")\b", re.I)

SPOKEN_CHARS = re.compile(r"[;()…]|\.\.\.")
OFF_LINE_MARKS = {"aside", "background"}


def issue(level: str, code: str, message: str, **where) -> dict:
    return {"level": level, "code": code, "message": message, **where}


def markup_in(text: str) -> str | None:
    for rx, label in MARKUP:
        if rx.search(text):
            return label
    return None


def _outline_line_issues(o: Outline, *, case: bool) -> list[dict]:
    off_line_marks = {"aside"} if case else OFF_LINE_MARKS
    off_line_label = "aside" if case else "aside or background"
    marks = {f.id: f.does for f in o.facts}
    ground = {fid for c in o.chapters if c.role in ("cold_open", "ground") for fid in c.facts}
    out = []
    for f in o.facts:
        if not f.does:
            out.append(issue("error", "fact_no_mark",
                             f"Fact {f.id} does not say what it does for the question. Give every fact line its second part: ground, step, other, aside or background.",
                             fact=f.id))
        elif f.does == "ground" and f.id not in ground:
            out.append(issue("warning", "ground_mark_elsewhere",
                             f"Fact {f.id} is marked ground, but the ground chapter does not list it.", fact=f.id))

    off_line_words = []
    for c in o.chapters:
        chapter_marks = [marks.get(fid, "") for fid in set(c.facts)]
        if not case and c.role == "chapter" and not {"step", "other"}.intersection(chapter_marks):
            out.append(issue("error", "chapter_no_step",
                             f"Chapter {c.id} has no fact marked step or other, so it is not a step toward the answer. An aside or background fact has no chapter of its own: "
                             "move these facts into the step whose things stand beside them, or leave them out.", chapter=c.id))
        if c.word_budget > 0 and chapter_marks:
            count = sum(mark in off_line_marks for mark in chapter_marks)
            if count:
                off_line_words.append((c.id, c.word_budget * count / len(chapter_marks)))
    budget = sum(max(c.word_budget, 0) for c in o.chapters if c.role != "outro")
    share = sum(words for _, words in off_line_words) / budget if budget else 0
    if share > OFF_LINE_MAX:
        level = "error" if share > OFF_LINE_MAX + OFF_LINE_TOLERANCE else "warning"
        chapters = [cid for cid, _ in sorted(off_line_words, key=lambda item: -item[1])[:2]]
        pct, limit = round(share * 100), round(OFF_LINE_MAX * 100)
        out.append(issue(level, "off_line_share",
                         f"About {pct} percent of the planned words go to facts marked {off_line_label}; the limit is {limit} percent. "
                         "Leave out the asides a viewer will least wonder about, or give their words to the steps. "
                         f"Most of it is in {', '.join(chapters)}.", chapters=chapters, args={"pct": pct, "limit": limit}))
    return out


def _narration_line_issues(n: Narration, outline: Outline, *, case: bool) -> list[dict]:
    marks = {f.id: f.does or "unmarked" for f in outline.facts}
    counts = dict.fromkeys((*FACT_MARKS, "unmarked"), 0.0)
    total = 0
    for c in n.chapters:
        if c.role == "outro":
            continue
        for b in c.beats:
            cited = [marks.get(fid, "unmarked") for fid in dict.fromkeys(b.facts)] or ["unmarked"]
            words = count_words(b.text)
            total += words
            for mark in cited:
                counts[mark] += words / len(cited)
    shares = {mark: round(words * 100 / total, 2) if total else 0 for mark, words in counts.items()}
    summary = ", ".join(f"{mark} {pct:g}%" for mark, pct in shares.items())
    out = [issue("info", "line_share", f"Share of narration words by fact mark: {summary}.", args={"shares": shares})]
    off_line_marks = {"aside"} if case else OFF_LINE_MARKS
    off_line = sum(counts[mark] for mark in off_line_marks) / total if total else 0
    off_line_label = "asides" if case else "asides and background"
    if off_line > OFF_LINE_MAX + OFF_LINE_TOLERANCE:
        pct, limit = round(off_line * 100), round(OFF_LINE_MAX * 100)
        out.append(issue("warning", "off_line_over",
                         f"About {pct} percent of the words are spent on {off_line_label}; the outline's limit is {limit} percent.",
                         args={"pct": pct, "limit": limit}))
    return out


_FACT_STOP_WORDS = earlier_lines.STOP_WORDS | {"it", "he", "him", "them", "youre", "im", "hers", "ours", "theirs", "yours"}
_NAME_PARTICLES = cold_open._PARTICLES | {"al", "bin", "dos", "du", "e", "ibn", "le", "of", "y"}


def _name_runs(claim: str):
    """Find name-like sequences in prose for people beyond the painting's known artist."""
    tokens = re.findall(r"[^\W\d_]\.(?=\s)|[^\W\d_]+(?:[’'-][^\W\d_]+)*|\S", claim)

    def capitalized(token):
        return token[0].isupper() and (not token.isupper() or token.endswith("."))

    for is_name, group in groupby(tokens, key=lambda w: capitalized(w) or w in _NAME_PARTICLES or w in {"&", "-"}):
        if is_name:
            run = list(group)
            names = [i for i, token in enumerate(run) if capitalized(token)]
            if len(names) > 1:
                yield tuple(earlier_lines.words(" ".join(run[names[0]:names[-1] + 1])))


def _inside_name(run, names):
    length = len(run)
    return any(run == name[i:i + length] for name in names for i in range(len(name) - length + 1))


def _fact_overlaps(outline: Outline, painting: dict):
    """Find the longest substantive shared run for each pair of claims."""
    size = 5
    facts = [(fact.id, tuple(earlier_lines.words(fact.claim)), set(_name_runs(fact.claim))) for fact in outline.facts]
    known = {tuple(earlier_lines.words(painting.get(key))) for key in ("artist", "title")}
    for (first, a, names_a), (second, b, names_b) in combinations(facts, 2):
        if len(a) < size or len(b) < size or first == second:
            continue
        positions = {}
        for j in range(len(b) - size + 1):
            positions.setdefault(b[j:j + size], []).append(j)
        best = ()
        for i in range(len(a) - size + 1):
            for j in positions.get(a[i:i + size], ()):
                if i and j and a[i - 1] == b[j - 1]:
                    continue  # this run already started at the preceding word
                length = size
                while i + length < len(a) and j + length < len(b) and a[i + length] == b[j + length]:
                    length += 1
                run = a[i:i + length]
                if length <= len(best) or all(w in _FACT_STOP_WORDS for w in run):
                    continue
                if _inside_name(run, known) or (_inside_name(run, names_a) and _inside_name(run, names_b)):
                    continue
                best = run
        if best:
            yield first, second, " ".join(best)


def _chapter_title_fit(c, number: int) -> list[dict]:
    """A warning when the title of a chapter with a card does not fit the chapter mark at its type size (fix 4-B). Only the length is
    judged, never the meaning: the engine shrinks a line that is too wide and drops one that does not fit even when shrunk."""
    from ..identity import markfit
    if not markfit.font_available():
        return []
    fit = markfit.title_fit(c.title, number)
    if fit == markfit.FULL:
        return []
    if fit == markfit.SHRUNK:
        return [issue("warning", "chapter_title_shrunk", f"The title of chapter {c.id} is too long for one line of the chapter card at its type "
                      "size, so the card shows it smaller than the other titles; use fewer words.", chapter=c.id, chars=len(c.title.strip()))]
    return [issue("warning", "chapter_title_dropped", f"The title of chapter {c.id} is too long for the chapter card even when shrunk, so the "
                  "card shows no title; use fewer words.", chapter=c.id, chars=len(c.title.strip()))]


_STEP_TURN = re.compile(
    r"\b(?:the\s+)?turn(?:\s+of\s+the\s+steps)?\s*(?::|is\b|[-–—])?\s*(?:fact\s+)?(f\d+)\b"
    r"|\b(f\d+)\s+(?:is|marks)\s+the\s+turn\b", re.I,
)
_STEP_HINGE = re.compile(r"\bhinge\s*:", re.I)


def _steps_turn(outline):
    """Find the fact explicitly named as the turn in a step's purpose."""
    for chapter in outline.chapters:
        if chapter.role != "chapter" or not is_body(outline, chapter):
            continue
        purpose = _STEP_HINGE.split(chapter.purpose, maxsplit=1)[0]
        match = _STEP_TURN.search(purpose)
        if match and (fact := (match[1] or match[2]).lower()) in outline.fact_ids():
            return chapter.id, fact
    return None, None


def _turn_position(turn, lengths):
    lengths = list(lengths)
    total = sum(max(words, 0) for _, words in lengths)
    before = 0
    for chapter, words in lengths:
        if chapter == turn and words > 0:
            if before * 100 < TURN_MIN_PCT * total or before * 100 > TURN_MAX_PCT * total:
                pct = round(100 * before / total, 1)
                yield issue("warning", "steps_turn_position",
                            f"The turn chapter {turn} starts at {pct:g}% of the words. Start it between {TURN_MIN_PCT}% and {TURN_MAX_PCT}%.",
                            chapter=turn, args={"pct": pct, "min": TURN_MIN_PCT, "max": TURN_MAX_PCT})
            break
        before += max(0, words)


def _early_turn(chapter, fact, turn, **where):
    return issue("warning", "steps_turn_revealed_early",
                 f"{chapter} uses fact {fact} before the turn of the steps. Save it for {turn}.",
                 chapter=chapter, fact=fact, turn_chapter=turn, **where)


_EITHER_OR_THESIS = re.compile(
    r"\beither\b.+\bor\b|^\s*(?:is|are|was|were|did|does|do|can|could|should|will|would)\b.+\bor\b|,\s*or\b.+\?\s*$",
    re.I,
)


def _is_either_or_thesis(thesis: str | None) -> bool:
    return bool(thesis and _EITHER_OR_THESIS.search(thesis))


def validate_outline(o: Outline, brief: dict | None = None, card: dict | None = None) -> list[dict]:
    """`card` (worker endcard): the painting's ending card current for these sources (bti/script/endcard.py), for the warning `closing_on_do_not_use`."""
    out: list[dict] = []
    case = (brief or {}).get("kind") == "case"
    if not o.thesis.strip():
        out.append(issue("error", "no_thesis", "The thesis is empty: write the one question this video answers."))
    if not o.chapters:
        out.append(issue("error", "no_chapters", "The outline has no chapters."))
    outros = [c for c in o.chapters if c.role == "outro"]
    if not outros:
        out.append(issue("warning", "outro_missing", "Add an outro after the close, with one ask."))
    else:
        out.extend(_outro_structure(o.chapters))
        for c in outros:
            if c.facts:
                out.append(issue("error", "outro_facts", "Write FACTS: none for the outro.", chapter=c.id))
            if not OUTRO_MIN_WORDS <= c.word_budget <= OUTRO_MAX_WORDS:
                out.append(issue("error", "outro_budget", f"Budget {OUTRO_MIN_WORDS} to {OUTRO_MAX_WORDS} words for the outro.", chapter=c.id))
    story = [c for c in o.chapters if c.role != "outro"]
    # A cold-open fact whose sole return is in the last 40% is late, except for the closing's turn back.
    ground = o.chapters[1] if len(o.chapters) > 1 and o.chapters[1].role == "ground" else None
    if ground is None:
        level = "warning" if o.approved_fresh() else "error"
        out.append(issue(level, "ground_missing", "The second chapter must be the ground chapter."))
    elif o.budget_total > 0 and not GROUND_TOLERANCE[0] <= ground.word_budget / o.budget_total <= GROUND_TOLERANCE[1]:
        out.append(issue("warning", "ground_budget", f"Ground {ground.id} has {ground.word_budget} of the outline’s {o.budget_total} words; use {GROUND_TOLERANCE[0]:.0%}–{GROUND_TOLERANCE[1]:.0%}.", chapter=ground.id))
    cold = next((c for c in o.chapters if c.role == "cold_open"), None)
    if cold:
        if len(cold.facts) > 3:
            out.append(issue("warning", "cold_open_too_many_facts",
                             f"Cold open {cold.id} lists {len(cold.facts)} facts; keep at most three.",
                             chapter=cold.id, args={"count": len(cold.facts), "max": 3}))
        for f in o.facts:
            if f.id in cold.facts and f.does in ({"aside"} if case else OFF_LINE_MARKS):
                out.append(issue("warning", "cold_open_side_fact",
                                 f"Cold open {cold.id} lists fact {f.id}, marked {f.does}; leave it out of the opening.",
                                 chapter=cold.id, fact=f.id))
        if cold.word_budget > cold_open.MAX_WORDS:
            out.append(issue("warning", "cold_open_budget",
                             f"Cold open {cold.id} budgets {cold.word_budget} words; use at most {cold_open.MAX_WORDS}.",
                             chapter=cold.id, args={"words": cold.word_budget, "max": cold_open.MAX_WORDS}))
    turn, turn_fact = _steps_turn(o)
    if turn and not case:
        out.extend(_turn_position(turn, ((c.id, c.word_budget) for c in o.chapters)))
        for c in o.chapters:
            if c.role in ("cold_open", "ground") and turn_fact in c.facts:
                out.append(_early_turn(c.id, turn_fact, turn))
    ans_cid = answer_id(o)
    is_case = case or o.kind == "case"
    for fid in sorted(set(cold.facts) - {turn_fact} if cold else set()):
        other = [(i, c) for i, c in enumerate(story) if c is not cold and fid in c.facts]
        if len(other) == 1 and other[0][0] >= 0.6 * len(story) and (ground is None or fid not in ground.facts):
            c = other[0][1]
            if c.role != "closing" and not (is_case and c.id == ans_cid):
                out.append(issue("error", "ground_fact_late", f"Fact {fid} appears in the cold open and only returns late in {c.id}; tell it in the ground.", fact=fid, chapter=c.id))
    seen, card_number = set(), 0
    for c in o.chapters:
        card_number += 1 if c.card else 0
        if not c.id or c.id in seen:
            out.append(issue("error", "duplicate_chapter", f"Chapter id {c.id!r} is empty or used twice.", chapter=c.id))
        seen.add(c.id)
        if not c.title.strip():
            out.append(issue("error", "chapter_no_title", f"Chapter {c.id} has no title.", chapter=c.id))
        elif c.card:
            out.extend(_chapter_title_fit(c, card_number))
        if c.word_budget <= 0:
            out.append(issue("error", "chapter_no_budget", f"Chapter {c.id} has no word budget.", chapter=c.id))
    fids = [f.id for f in o.facts]
    if len(set(fids)) != len(fids):
        out.append(issue("error", "duplicate_fact", "Two facts share an id."))
    for first, second, words in _fact_overlaps(o, (brief or {}).get("painting") or {}):
        out.append(issue("warning", "facts_overlap", f"Facts {first} and {second} share the words {words!r}.",
                         facts=[first, second], words=words))
    known_f = set(fids)
    views = {f.id for f in o.facts if f.certainty == "view"}
    if not views:
        out.append(issue("info", "views_none", "The fact table has no views; the narration will have no narrator I."))
    for c in o.chapters:
        if c.role in ("cold_open", "ground"):
            for fid in sorted(views.intersection(c.facts)):
                out.append(issue("warning", "view_in_ground", f"View {fid} is listed in {c.id}; keep views out of the cold open and ground.", fact=fid, chapter=c.id))
    closing = next((c for c in o.chapters if c.role == "closing"), None)
    if views and closing and not views.intersection(closing.facts):
        out.append(issue("warning", "closing_no_view", "The closing has no view in its FACTS; keep one view for it.", chapter=closing.id))
    if closing:
        idx = o.chapters.index(closing)
        if len(views.intersection(closing.facts)) > 1:
            out.append(issue("warning", "closing_extra_facts", "Keep at most one view in the closing's FACTS.", chapter=closing.id))
        turn_backs = set(closing.facts) - views
        if len(turn_backs) > CLOSING_MAX_TURN_BACK_FACTS:
            out.append(issue("warning", "closing_extra_facts",
                             f"The closing lists {len(turn_backs)} returning facts. Keep at most {CLOSING_MAX_TURN_BACK_FACTS}.",
                             chapter=closing.id))
        earlier_facts = {fid for c in o.chapters[:idx] for fid in c.facts}
        missing_homes = sorted(turn_backs - earlier_facts)
        if missing_homes:
            out.append(issue("warning", "closing_extra_facts",
                             f"Closing facts {', '.join(missing_homes)} have no earlier home. Tell each in an earlier chapter before returning to it.",
                             chapter=closing.id, facts=missing_homes))
        if closing.word_budget > CLOSING_MAX_WORDS:
            out.append(issue("warning", "closing_budget_high", f"Keep the closing budget at most {CLOSING_MAX_WORDS} words.", chapter=closing.id))
        if idx and o.chapters[idx - 1].word_budget > ANSWER_MAX_WORDS:
            answer = o.chapters[idx - 1]
            out.append(issue("warning", "answer_budget_high", f"Keep the answer budget at most {ANSWER_MAX_WORDS} words.", chapter=answer.id))
    active_paras: set[str] = set()
    excluded_paras: set[str] = set()
    if brief and "sources" in brief:
        for s in brief["sources"]:
            pids = {p["id"] for p in s.get("paragraphs", [])}
            if s.get("included"):
                active_paras |= pids
            else:
                excluded_paras |= pids
        all_known = active_paras | excluded_paras
    elif brief and "paragraph_ids" in brief:
        active_paras = set(brief["paragraph_ids"])
        excluded_paras = set(brief.get("excluded_paragraph_ids", []))
        all_known = active_paras | excluded_paras
    else:
        all_known = None

    for f in o.facts:
        if not f.sources:
            out.append(issue("warning", "fact_no_source", f"Fact {f.id} cites no source paragraph.", fact=f.id))
        elif all_known is not None:
            bad = [s for s in f.sources if s not in all_known]
            if bad:
                out.append(issue("warning", "unknown_source_id", f"Fact {f.id} cites {', '.join(bad)}, not in the brief.", fact=f.id))
            exc = [s for s in f.sources if s in excluded_paras]
            if exc:
                if len(exc) == len(f.sources):
                    out.append(issue("error", "source_excluded", f"Fact {f.id} has all its sources excluded ({', '.join(exc)}).", fact=f.id))
                else:
                    out.append(issue("warning", "source_excluded", f"Fact {f.id} cites excluded source: {', '.join(exc)}.", fact=f.id))
        if f.certainty == "disputed" and not f.conflict:
            out.append(issue("warning", "disputed_no_conflict", f"Fact {f.id} is disputed but no conflict is described.", fact=f.id))
        for_owner = sourcenames.find_owner_address(f.claim) + sourcenames.find_owner_address(f.conflict or "")
        if for_owner:
            # a fact's text states what the sources say and nothing else: the narration is written from it and could speak a remark to the owner
            out.append(issue("warning", "fact_for_owner",
                             f"Fact {f.id} has a remark for the owner or an instruction in its text ({'; '.join(repr(x) for x in for_owner[:3])}); "
                             "the narration is written from it and may speak it. Delete it, or move it to a NOTE line.", fact=f.id, found=for_owner[:3]))
    for c in o.chapters:
        for fid in c.facts:
            if fid not in known_f:
                out.append(issue("warning", "unknown_fact", f"Chapter {c.id} uses fact {fid}, which is not in the fact table.", chapter=c.id))
    for fid in sorted(known_f):
        chapters = [c.id for c in o.chapters if fid in c.facts]
        if len(chapters) > 2:
            out.append(issue("error", "fact_in_too_many_chapters", f"Fact {fid} is in chapters {', '.join(chapters)}; give it one home and at most one return.", fact=fid, chapters=chapters))
    used = {fid for c in o.chapters for fid in c.facts}
    for f in o.facts:
        if f.id not in used:
            out.append(issue("warning", "fact_unused", f"Fact {f.id} is not used by any chapter.", fact=f.id))
    if o.hook_options and o.hook_choice not in {h.id for h in o.hook_options}:
        out.append(issue("warning", "no_hook_choice", "No hook option is chosen."))
    if o.chapters and o.budget_total < 900:
        out.append(issue("warning", "outline_short", f"The chapter budgets add up to {o.budget_total} words, below the usual minimum of about 900.", words=o.budget_total))
    for i, note in enumerate(o.notes, 1):
        out.append(issue("warning", "outline_note", f"Note for the owner: {note}", note=i))
    for i, item in enumerate(o.left_out, 1):               # fix 7-A: shown beside the notes; info, so it is not a problem and never stops a run
        src = f" ({', '.join(item['sources'])})" if item.get("sources") else ""
        why = f": {item['reason']}" if item.get("reason") else ""
        out.append(issue("info", "outline_left_out", f"Left out: {item['thing']}{src}{why}", left_out=i, thing=item["thing"],
                         sources=list(item.get("sources") or []), reason=item.get("reason") or ""))
    if card:
        from .endcard import outline_issues
        out.extend(outline_issues(o, card))
    if any(f.does for f in o.facts):
        out.extend(_outline_line_issues(o, case=case))
    return out


def outline_gate(o: Outline | None) -> dict | None:
    """None when the outline is approved and fresh, else an issue (the "stale outline approval" error)."""
    if o is None:
        return issue("error", "outline_missing", "There is no outline: the narration follows an approved outline.")
    if not o.approval.get("approved"):
        return issue("error", "outline_not_approved", "The outline is not approved. Approve it before approving the narration.")
    if o.approval.get("sha1") != o.rev():
        return issue("error", "outline_stale", "Stale outline approval: the outline changed after it was approved. Approve it again.")
    return None


def _ngrams(words: list[str], n: int) -> set[tuple]:
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def source_overlap(n: Narration, brief: dict, size: int = 8) -> float:
    """Share of narration words inside an 8-word run copied from an included source (information only)."""
    tok = lambda s: re.findall(r"[a-z0-9']+", textfold.fold(s))     # same folding on both sides (đ is d, not a word break)
    src: set[tuple] = set()
    for s in brief.get("sources", []):
        if s["included"]:
            src |= _ngrams(tok(" ".join(p["text"] for p in s["paragraphs"])), size)
    covered = total = 0
    for c in n.chapters:
        for b in c.beats:
            w = tok(b.text)
            total += len(w)
            mark = [False] * len(w)
            for i in range(len(w) - size + 1):
                if tuple(w[i:i + size]) in src:
                    for j in range(i, i + size):
                        mark[j] = True
            covered += sum(mark)
    return round(covered / total, 3) if total else 0.0


def _closing_turn_backs(n: Narration, outline: Outline | None) -> dict[str, set[str]]:
    """Use the outline's planned returns, or the citations when there is no outline."""
    views = {f.id for f in outline.facts if f.certainty == "view"} if outline else set()
    earlier: set[str] = set()
    returns = {}
    for c in (outline.chapters if outline else n.chapters):
        facts = set(c.facts) if outline else {fid for b in c.beats for fid in b.facts}
        if c.role == "closing":
            returns[c.id] = (facts & earlier) - views
        earlier.update(facts)
    return returns


_COMMON_VERBS = frozenset("""
    am are be been being is was were has have had do does did can could may might must shall should will would
    come comes get gets give gives go goes keep keeps know knows lie lies live lives look looks make makes
    mean means paid put puts remain remains say says said see sees seen show shows sit sits stand stands stood
    take takes took think thinks thought tell tells told wear wears wore write writes wrote
""".split())
_MONTHS = frozenset("january february march april may june july august september october november december".split())
_DATE_NUMBER = re.compile(r"\d+(?:st|nd|rd|th)?")


def _short_reference(run: tuple[str, ...]) -> bool:
    # Up to three content words can be a short name or location even with
    # several connecting words. A common verb or regular past tense can make it a claim.
    return (sum(word not in _FACT_STOP_WORDS for word in run) <= 3
            and not any(word in _COMMON_VERBS or (len(word) > 3 and word.endswith("ed")) for word in run))


def repetition_issues(n: Narration, brief: dict | None = None, outline: Outline | None = None) -> list[dict]:
    """Count tellings by chapter and compare the wording of beats in order."""
    beats = [(c.id, b) for c in n.chapters for b in c.beats]
    turn_backs = _closing_turn_backs(n, outline)
    ground_facts = {f.id for f in outline.facts if f.does == "ground"} if outline else set()
    other_facts = outline.fact_ids() - ground_facts if outline else set()
    chapter_roles = {c.id: c.role for c in outline.chapters} if outline else {}
    tellings = {}
    for c in n.chapters:
        later = chapter_roles.get(c.id, c.role) not in ("cold_open", "ground")
        for b in c.beats:
            cited = set(b.facts)
            if later and cited & other_facts:
                cited -= ground_facts
            for fact in cited:
                tellings.setdefault(fact, {})[c.id] = b

    tokens = textfold.words_no_possessive
    painting = (brief or {}).get("painting", {})
    names = [painting.get("title", "") or n.title, painting.get("artist", "")]
    for person in (brief or {}).get("cast", []):
        if isinstance(person, dict):
            aliases = person.get("also")
            names.extend([person.get("name", ""), *(aliases if isinstance(aliases, list) else [])])
    exempt = {tuple(tokens(name)) for name in names if name and tokens(name)}
    def only_names_and_dates(run):
        reachable = {0}
        for i, word in enumerate(run):
            if i in reachable:
                reachable.update(i + len(name) for name in exempt if run[i:i + len(name)] == name)
                if _DATE_NUMBER.fullmatch(word):
                    reachable.add(i + 1)
                elif word in _MONTHS and (
                    (i > 0 and _DATE_NUMBER.fullmatch(run[i - 1]))
                    or (i + 1 < len(run) and _DATE_NUMBER.fullmatch(run[i + 1]))
                ):
                    reachable.add(i + 1)
        return len(run) in reachable

    words = [tokens(b.text) for _, b in beats]
    full_sentences = [{tuple(tokens(s)) for s in sentences(b.text)} for _, b in beats]
    out = []
    for fact, chapters in sorted(tellings.items()):
        if len(chapters) > 2:
            matches = list(chapters.items())
            places = [f"{c}/{b.id}: {' '.join(b.text.split()[:8])}" for c, b in matches]
            out.append(issue("warning", "fact_said_too_often", f"Fact {fact} is cited in {', '.join(places)}; keep at most two mentions.", fact=fact, beats=[b.id for _, b in matches], chapters=list(chapters), places=places, chapter=matches[-1][0], beat=matches[-1][1].id))
    for i, (c1, b1) in enumerate(beats):
        for j in range(i + 1, len(beats)):
            c2, b2 = beats[j]
            common = sorted(set(b1.facts) & set(b2.facts))
            details = dict(chapter=c2, beat=b2.id, chapters=[c1, c2], beats=[b1.id, b2.id], facts=common)
            same_telling = c1 == c2 and bool(common)
            closing_return = c1 != c2 and not turn_backs.get(c2, set()).isdisjoint(common)
            repeated_sentences = full_sentences[i] & full_sentences[j]
            if same_telling or closing_return:
                for sentence in sorted(repeated_sentences):
                    if only_names_and_dates(sentence):
                        continue
                    phrase = ' '.join(sentence)
                    out.append(issue("warning", "sentence_repeated", f"Beats {b1.id} and {b2.id} repeat '{phrase}'; rewrite the later wording.",
                                     words=phrase, **details))
                continue
            runs = set(repeated_sentences)
            for a in range(len(words[i])):
                for b in range(len(words[j])):
                    if words[i][a] != words[j][b] or (a and b and words[i][a-1] == words[j][b-1]):
                        continue
                    k = 0
                    while a+k < len(words[i]) and b+k < len(words[j]) and words[i][a+k] == words[j][b+k]:
                        k += 1
                    if k >= 4:
                        runs.add(tuple(words[i][a:a+k]))
            for run in sorted(runs, key=lambda x: (-len(x), x)):
                whole_sentence = run in repeated_sentences
                if only_names_and_dates(run) or (not whole_sentence and _short_reference(run)):
                    continue
                phrase = ' '.join(run)
                if len(run) >= 6 or whole_sentence:
                    out.append(issue("warning", "sentence_repeated", f"Beats {b1.id} and {b2.id} repeat '{phrase}'; rewrite the later wording.", words=phrase, **details))
                if common and len(run) >= 4:
                    out.append(issue("warning", "return_same_words", f"Beats {b1.id} and {b2.id} cite {', '.join(common)} and repeat '{phrase}'; paraphrase the return for a new reason.", words=phrase, **details))
    return out


def ground_repetition_issues(n: Narration, outline: Outline | None) -> list[dict]:
    """Flag ground retellings while allowing short planned returns and closing clauses."""
    chapters = outline.chapters if outline else n.chapters
    if len(chapters) < 2 or chapters[1].role != "ground":
        return []
    ground = n.chapter(chapters[1].id)
    if ground is None:
        return []
    facts = {f for b in ground.beats for f in b.facts}
    if outline:
        facts.update(chapters[1].facts)
    ground_facts = facts | ({f.id for f in outline.facts if f.does == "ground"} if outline else set())
    ground_runs: dict[str, set[tuple]] = {}
    for b in ground.beats:
        runs = _ngrams(textfold.words_no_possessive(b.text), 5)
        for fid in b.facts:
            ground_runs.setdefault(fid, set()).update(runs)
    later = {c.id: c for c in chapters[2:]}
    turn_backs = _closing_turn_backs(n, outline)
    returned: set[str] = set()
    out = []
    for c in n.chapters:
        plan = later.get(c.id)
        if plan is None:
            continue
        planned_facts = set(plan.facts) if outline else set()
        closing = plan.role == "closing"
        closing_returns = turn_backs.get(c.id, set())
        for b in c.beats:
            beat_facts = set(b.facts)
            shared = facts & beat_facts
            if not shared:
                continue
            retold = set()
            if closing:
                runs = _ngrams(textfold.words_no_possessive(b.text), 5)
                retold = {fid for fid in shared if runs.intersection(ground_runs.get(fid, ()))}
                if not retold and beat_facts - ground_facts:
                    continue
            shared -= closing_returns
            beat_facts -= closing_returns
            planned_first_return = shared <= planned_facts and shared.isdisjoint(returned)
            ground_only = beat_facts <= (ground_facts if closing else facts)
            if shared and (count_words(b.text) > 30 or (ground_only and not planned_first_return)):
                retold.update(shared)
            if retold:
                out.append(issue("warning", "ground_told_again", f"Beat {b.id} in {c.id} retells ground facts {', '.join(sorted(retold))}; keep only a short return serving a new point.", chapter=c.id, beat=b.id, facts=sorted(retold), chapters=[ground.id, c.id]))
            returned.update(shared)
    return out


def _outro_structure(chapters) -> list[dict]:
    roles = [c.role for c in chapters]
    if "outro" not in roles:
        return []
    out = []
    if roles[-2:] != ["closing", "outro"] or roles.count("outro") != 1 or roles.count("closing") != 1:
        out.append(issue("error", "outro_order", "Keep one closing chapter followed by one outro at the end."))
    for c in chapters:
        if c.role == "outro" and c.card:
            out.append(issue("error", "outro_card", "Set CARD: no for the outro.", chapter=c.id))
    return out


_OUTRO_BANNED = re.compile(r"\b(?:thanks for watching|in summary|don't forget|smash|hit (?:the|subscribe)|bell|like button|like and subscribe)\b")
_OUTRO_COMMENT = re.compile(r"\b(?:comment(?:s|ing)?|below|tell me)\b")
_OUTRO_SUBSCRIBE = re.compile(r"\bsubscrib(?:e|es|ed|ing|er|ers)\b")


def outro_issues(ch, history=()) -> list[dict]:
    if len(ch.beats) != 1:
        return [issue("error", "outro_beats", "Write the outro as one beat.", chapter=ch.id)]
    beat = ch.beats[0]
    text = beat.text
    normalized = " ".join(textfold.fold(text).split())
    where = {"chapter": ch.id, "beat": beat.id}
    out = []
    if not OUTRO_MIN_WORDS <= count_words(text) <= OUTRO_MAX_WORDS:
        out.append(issue("error", "outro_word_count", f"Keep the outro to {OUTRO_MIN_WORDS} to {OUTRO_MAX_WORDS} words.", **where))
    if len(sentences(text)) > 2:
        out.append(issue("error", "outro_sentences", "Keep the outro to one or two sentences.", **where))
    if _OUTRO_COMMENT.search(normalized) and _OUTRO_SUBSCRIBE.search(normalized):
        out.append(issue("warning", "outro_two_asks", "Ask for a comment or a subscription, once.", **where))
    if match := _OUTRO_BANNED.search(normalized):
        out.append(issue("warning", "outro_banned", f"Replace the stock outro phrase {match[0]!r} with your own words.", **where))
    if beat.facts:
        out.append(issue("error", "outro_facts", "Write facts: none for the outro beat.", **where))
    if re.search(r"\d", text) or beat.facts:
        out.append(issue("warning", "outro_tells_fact", "Keep numbers and facts out of the outro and write facts: none.", **where))
    if previous := earlier_lines.repeated_from(text, "outro", history):
        out.append(issue("warning", "outro_repeats", f"Write a fresh outro. This one repeats wording from {previous}.", **where, previous=previous))
    return out


def _bridge_issues(co, history) -> list[dict]:
    where = {"chapter": co["chapter"], "beat": co["last_beat_id"]}
    out = []
    if not co["has_closing_question"]:
        out.append(issue("warning", "cold_open_no_closing_question",
                         f"Cold open {co['chapter']} does not end with the video's core question.", **where))
    elif co["bridge_missing"]:
        out.append(issue("warning", "cold_open_bridge_missing",
                         f"Cold open {co['chapter']} ends on a question without a short closing invitation.", **where))
    bridge = co["bridge"]
    if not bridge:
        return out
    if not cold_open.BRIDGE_MIN_WORDS <= count_words(bridge) <= cold_open.BRIDGE_MAX_WORDS:
        out.append(issue("warning", "cold_open_bridge_length",
                         f"Use {cold_open.BRIDGE_MIN_WORDS} to {cold_open.BRIDGE_MAX_WORDS} words for the closing invitation.", **where))
    if previous := earlier_lines.repeated_bridge(bridge, history):
        out.append(issue("warning", "bridge_repeats", f"Write a fresh closing invitation. This one repeats {previous} word for word.", **where, previous=previous))
    return out


def validate_narration(n: Narration, outline: Outline | None, *, wps: float = WPS_DEFAULT, brief: dict | None = None, card: dict | None = None,
                       project_dir: Path | None = None, stats: dict | None = None) -> list[dict]:
    """Check the narration, including variation against stored projects when a project path is given. `stats` is the caller's own
    `narration_stats(n, outline, wps, painter=...)` for the same input, so a caller that shows the numbers computes them once."""
    out = _outro_structure(n.chapters)
    opening = cold_open.find_cold_open(n, outline)
    co = cold_open.inspect(opening, brief)
    uses_history = co.get("bridge") or any(c.role == "outro" for c in n.chapters)
    history = earlier_lines.load_history(project_dir) if project_dir is not None and uses_history else []
    gate = outline_gate(outline)
    if gate:
        out.append(gate)
    settings = brief or {}
    st = stats if stats is not None else narration_stats(n, outline, wps, painter=(settings.get("painting") or {}).get("artist", ""))
    case = settings.get("kind") == "case"
    limits = CASE_LIMITS if case else EAR_LIMITS
    excess = {key: {"count": st["ear"][key], "limit": limit} for key, limit in limits.items() if st["ear"][key] > limit}
    if excess:
        counts = ", ".join(f"{key.replace('_', ' ')}: {item['count']} (limit {item['limit']})" for key, item in excess.items())
        if case:
            out.append(issue("warning", "case_ear_limits", f"The case narration exceeds the listening targets: {counts}.", args=excess))
        else:
            out.append(issue("warning", "ear_limits", f"The narration exceeds the listening targets: {counts}.", args=excess))
    have = {c.id for c in n.chapters}
    if outline:
        turn, turn_fact = _steps_turn(outline)
        if turn and not case:
            out.extend(_turn_position(turn, ((ch["id"], ch["words"]) for ch in st["chapters"])))
            for planned in outline.chapters:
                if planned.role in ("cold_open", "ground") and (early := n.chapter(planned.id)):
                    for beat in early.beats:
                        if turn_fact in beat.facts:
                            out.append(_early_turn(early.id, turn_fact, turn, beat=beat.id))
        for oc in outline.chapters:
            c = n.chapter(oc.id)
            if c is None:
                out.append(issue("error", "chapter_missing", f"Chapter {oc.id} {oc.title} is missing from the narration.", chapter=oc.id,
                                 args={"chapter": oc.id}))
            elif (c.role == "outro") != (oc.role == "outro"):
                out.append(issue("error", "outro_role", "Keep the outro role from the outline.", chapter=oc.id))
            elif not any(b.text.strip() for b in c.beats):
                out.append(issue("error", "empty_chapter", f"Chapter {oc.id} {oc.title} has no text in the narration.", chapter=oc.id,
                                 args={"chapter": oc.id}))
        if chapter_order_differs(n, outline):
            out.append(issue("error", "chapter_order", "The chapters of the narration are not in the order of the outline.",
                             args={}))
        for c in n.chapters:
            if outline.chapter(c.id) is None:
                # an error for approval (saving stays allowed): a narration approval belongs to one outline, and a chapter the
                # outline does not have means the narration was written for another one
                out.append(issue("error", "chapter_not_in_outline", f"Chapter {c.id} {c.title} is not in the outline.",
                                 chapter=c.id, args={"chapter": c.id}))
    known = outline.fact_ids() if outline else None
    authors = sourcenames.author_names(brief)           # without the brief (an approval, a test) the names of the books are not known: only the phrases are checked
    if case and outline:
        authors = sourcenames.without_story_people(authors, [row["name"] for row in outline.people])
    for c in n.chapters:
        if c.role == "outro":
            out.extend(outro_issues(c, history))
        for b in c.beats:
            where = {"chapter": c.id, "beat": b.id}
            w = count_words(b.text)
            if not b.text.strip():
                out.append(issue("error", "empty_beat", f"Beat {b.id} in {c.id} is empty.", **where))
                continue
            m = markup_in(b.text)
            if m:
                out.append(issue("error", "markup_in_text", f"Beat {b.id} in {c.id} has {m} in its text; the text must be spoken words only.", **where))
            elif SPOKEN_CHARS.search(b.text):
                out.append(issue("warning", "spoken_chars", f"Beat {b.id} in {c.id} has punctuation the voice should avoid (; ( ) or ...); use commas, full stops, or an occasional colon.", **where))
            named = sourcenames.find_authors(b.text, authors)
            if named:
                out.append(issue("warning", "source_author_named",
                                 f"Beat {b.id} in {c.id} names the author of a source book ({', '.join(named)}); the narrator tells it in his own voice, "
                                 "without the name.", **where, names=named))
            talk = sourcenames.find_source_talk(b.text)
            if talk:
                out.append(issue("warning", "source_talk",
                                 f"Beat {b.id} in {c.id} speaks about the sources themselves ({'; '.join(repr(x) for _, x in talk[:3])}), or carries a remark "
                                 "meant for the owner; tell it in the narrator's own voice instead.", **where, found=[x for _, x in talk[:3]]))
            attr = sourcenames.find_attribution(b.text)
            if attr:
                out.append(issue("warning", "attribution_phrase",
                                 f"Beat {b.id} in {c.id} attributes a claim instead of speaking in the narrator's own voice ({'; '.join(repr(x) for x in attr[:3])}); "
                                 "say what is uncertain plainly in your own words.", **where, found=attr[:3]))
            if w > 90:
                out.append(issue("warning", "beat_too_long", f"Beat {b.id} in {c.id} has {w} words (more than 90); split it.", **where))
            b_sentences = sentences(b.text)
            long_s = [s for s in b_sentences if count_words(s) > MAX_SENTENCE_WORDS]
            if long_s:
                max_w = max(count_words(s) for s in long_s)
                out.append(issue("warning", "long_sentence",
                                 f"Beat {b.id} in {c.id} has a sentence with {max_w} words (more than {MAX_SENTENCE_WORDS}); split it.",
                                 **where))
            if not b.show:
                out.append(issue("warning", "no_show", f"Beat {b.id} in {c.id} has no hint of what is on screen.", **where))
            if known is not None:
                for f in b.facts:
                    if f not in known:
                        out.append(issue("warning", "unknown_fact", f"Beat {b.id} cites fact {f}, which is not in the outline.", **where))
    out.extend(voice_issues(n, outline))
    out.extend(repetition_issues(n, brief, outline))
    out.extend(ground_repetition_issues(n, outline))
    if outline and any(f.does for f in outline.facts):
        out.extend(_narration_line_issues(n, outline, case=case))
    out.extend(reader.review_issues(n))
    if card:                                    # worker endcard
        from .endcard import narration_issues
        out.extend(narration_issues(n, outline, card))
    target = st["target_words"]
    if target:
        ratio = st["words"] / target
        if ratio < 1 - BUDGET_WINDOW:
            pct = round((1 - BUDGET_WINDOW) * 100)
            out.append(issue("error", "words_under", f"Only {st['words']} words, under {pct}% of the outline’s {target} words."))
        elif ratio > 1 + TOTAL_OVER_BUDGET_WINDOW:
            pct = round(TOTAL_OVER_BUDGET_WINDOW * 100)
            out.append(issue("warning", "words_off_target", f"{st['words']} words; the outline budgets {target} words (more than {pct}% over)."))
    for ch in st["chapters"]:
        oc = outline.chapter(ch["id"]) if outline else None
        if not (oc and ch["budget"] and ch["id"] in have and ch["words"] and is_body(outline, oc)):
            continue                            # the cold open, the answer and the closing have their own checks
        lo, hi = word_range(outline, oc)
        if not lo <= ch["words"] <= hi:
            out.append(issue("warning", "chapter_off_budget", f"Chapter {ch['id']} {ch['title']} has {ch['words']} words; its budget is {ch['budget']} (outside {lo} to {hi}).", chapter=ch["id"]))
    if co["present"]:
        out.extend(_bridge_issues(co, history))
        cid = co["chapter"]
        if co["missing_names"]:
            what = " and ".join({"title": "the painting's name", "artist": "the painter's name"}[k] for k in co["missing_names"])
            out.append(issue("warning", "cold_open_missing_name",
                             f"Cold open {cid} does not speak {what} in ordinary speech outside quotations.",
                             chapter=cid, args={"chapter": cid, "missing": co["missing_names"], "title": co["title"], "artist": co["artist"]}))
        elif co["late_names"]:
            what = " and ".join({"title": "the painting's name", "artist": "the painter's name"}[k] for k in co["late_names"])
            out.append(issue("warning", "cold_open_late_name",
                             f"Cold open {cid} speaks {what} after the first {cold_open.EARLY_WINDOW_WORDS} words; speak both within the first {cold_open.EARLY_WINDOW_WORDS} words.",
                             chapter=cid, args={"chapter": cid, "late": co["late_names"], "title": co["title"], "artist": co["artist"], "max_words": cold_open.EARLY_WINDOW_WORDS}))
        if co["first_beat_words"] > cold_open.MAX_FIRST_LINE_WORDS:
            out.append(issue("warning", "cold_open_first_line_long",
                             f"First line {co['first_beat_id']} in {cid} has {co['first_beat_words']} words (more than {cold_open.MAX_FIRST_LINE_WORDS}); keep the opening sentence brief.",
                             chapter=cid, beat=co["first_beat_id"],
                             args={"chapter": cid, "beat": co["first_beat_id"], "words": co["first_beat_words"], "max": cold_open.MAX_FIRST_LINE_WORDS}))
        for bid, found in co["roadmap"]:
            out.append(issue("warning", "cold_open_roadmap",
                             f"Beat {bid} in {cid} uses a stock or plan-of-the-video phrase ({'; '.join(repr(x) for x in found[:3])}); open on the painting and question instead.",
                             chapter=cid, beat=bid, args={"chapter": cid, "beat": bid, "found": found[:3]}))
        if co["total_words"] < cold_open.MIN_WORDS or co["total_words"] > cold_open.MAX_WORDS:
            out.append(issue("warning", "cold_open_word_count",
                             f"Cold open {cid} has {co['total_words']} words (keep it between {cold_open.MIN_WORDS} and {cold_open.MAX_WORDS}).",
                             chapter=cid, args={"chapter": cid, "words": co["total_words"], "min": cold_open.MIN_WORDS, "max": cold_open.MAX_WORDS}))
    out.append(issue("info", "length", f"{st['words']} words, about {st['minutes']:.1f} minutes at {wps} words per second."))
    med = st["sentence_profile"]["median"]
    med_str = f"{med:.1f}".rstrip("0").rstrip(".") if isinstance(med, float) else f"{med}"
    out.append(issue("info", "sentence_median", f"Median sentence length: {med_str} words (target {STYLE_TARGETS['median'][0]} to {STYLE_TARGETS['median'][1]}, none over {MAX_SENTENCE_WORDS})."))
    for note in st["sentence_profile"]["notes"]:
        out.append(issue("info", "sentence_profile", note))
    if outline and brief:
        cited = {fid for c in n.chapters for b in c.beats for fid in b.facts}
        used_paras = {p for f in outline.facts if f.id in cited for p in f.sources}
        parts = []
        for s in brief.get("sources", []):
            ids = {p["id"] for p in s["paragraphs"]}
            if ids and s["included"]:
                parts.append(f"{s['code']} {len(ids & used_paras)}/{len(ids)}")
        if parts:
            out.append(issue("info", "source_share", "Source paragraphs behind the cited facts: " + ", ".join(parts) + "."))
        ov = source_overlap(n, brief)
        out.append(issue("info", "overlap", f"{ov:.0%} of the words sit in runs of 8 or more words copied from the sources (information only)."))
    return out


def blocking(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i["level"] == "error"]


def _without_direct_speech(text: str) -> str:
    def keep_sentence_end(match: re.Match) -> str:
        end = match[0][-2]
        return end if end in ".?!" else " "

    return cold_open._SGL_QUOTES.sub(keep_sentence_end, cold_open._DBL_QUOTES.sub(keep_sentence_end, text))


def _narrator_sentences(n: Narration, outline: Outline | None):
    """Yield sentences with a first-person narrator and the words used to check that voice."""
    cold = cold_open.find_cold_open(n, outline)
    opening = cold_open.opening_sentences(cold) if cold is not None else []
    bridge_at = cold_open.bridge_index([sentence for _, sentence in opening])
    bridge_beat, bridge = opening[bridge_at] if bridge_at is not None else (None, "")
    unquoted_bridge = _without_direct_speech(bridge).strip()
    for c in n.chapters:
        if c.role == "outro":
            continue
        for b in c.beats:
            parts = sentences(_without_direct_speech(b.text or ""))
            if b is bridge_beat and parts and parts[-1] == unquoted_bridge:
                parts.pop()
            for s in parts:
                spoken = _SHARED_LOOKING.sub(" ", _UNMARKED_QUOTE.sub(" ", cold_open.strip_quotations(s)))
                if NARRATOR_I.search(spoken):
                    yield c, b, s, spoken


_DATED_REPORT = re.compile(
    r"^In\s+(\d{4})\b[ ,]+([^,:;!?]{1,120}?)\s+"
    r"(?:argued|asserted|concluded|described|discovered|found|identified|noted|"
    r"proposed|reported|showed|suggested|wrote)\b", re.I,
)


def _after_dated_report(sentence, citations, facts):
    """Remove the dated reporting clause from style counts when the fact table supports it."""
    report = _DATED_REPORT.match(sentence)
    if report:
        year, subject = report.groups()
        names = set(_name_runs(subject))
        for fid in citations:
            fact = facts.get(fid)
            if (fact is not None and fact.certainty != "view" and re.search(rf"\b{year}\b", fact.claim)
                    and names.intersection(_name_runs(fact.claim))):
                return sentence[report.end():]
    return sentence


# narrcheck: observational measures; these never block approval. An automatic run tolerates them, except `closing_last_not_view`, which stops it at the
# narration gate (bti/auto_run/checks.py). The narration job's repair round writes a chapter again for most of these warnings (generate.run_narration).
def voice_issues(n: Narration, outline: Outline | None = None) -> list[dict]:
    from .stats import LEDGER_RE, WORD_RE, voice_counts
    rows = [(c, b, s) for c in n.chapters for b in c.beats for s in sentences(b.text)]
    facts = {f.id: f for f in outline.facts} if outline else {}
    assessed = [_after_dated_report(s, b.facts, facts) for _, b, s in rows]
    soft_counts = [voice_counts(s)[0] for s in assessed]
    out = []
    def add(code, c, b, s, fix, **extra):
        out.append(issue('warning', code, f'{c.id}/{b.id}: "{s}". {fix}', chapter=c.id, beat=b.id, sentence=s, **extra))
    total = sum(count_words(b.text) for c in n.chapters for b in c.beats)
    ranked = sorted(((count, c, b, s) for count, (c, b, s) in zip(soft_counts, rows)), key=lambda x: -x[0])
    soft = sum(x[0] for x in ranked)
    if total and soft * 1000 / total > SOFTENERS_PER_1000:
        for count, c, b, s in ranked[:10]:
            if count:
                add('softener_density', c, b, s, f'{soft * 1000 / total:.1f} softeners per 1000 words; remove unnecessary hedges and state supported facts plainly.', count=count)
    # Count sentences, not occurrences, and discard quoted speech before splitting.
    ans_cid = answer_id(outline) if outline else None
    either_or = bool(outline and _is_either_or_thesis(outline.thesis))

    def _allows_i(ch) -> bool:
        if ch.role in ("cold_open", "ground", "outro"):
            return False
        if either_or and ch.id == ans_cid:
            return False
        return True

    spoken = (cold_open._SGL_QUOTES.sub(' ', cold_open._DBL_QUOTES.sub(' ', b.text or ''))
              for c in n.chapters if c.role != "outro" for b in c.beats)
    i_sentences = sum(bool(NARRATOR_I.search(s)) for text in spoken for s in sentences(text))
    views = {f.id for f in outline.facts if f.certainty == "view"} if outline else set()
    listed_views = views.intersection(fid for c in outline.chapters if _allows_i(c) for fid in c.facts) if outline else set()
    minimum = min(3, len(listed_views))
    if i_sentences < minimum and rows:
        target_row = next((row for row in rows if _allows_i(row[0])), None)
        msg = f'Only {i_sentences} sentences use the narrator’s I; use I for the {minimum} available views.'
        if target_row is not None:
            c, b, s = target_row
            add('i_too_few', c, b, s, msg, count=i_sentences, minimum=minimum)
        else:
            out.append(issue('warning', 'i_too_few', msg, count=i_sentences, minimum=minimum))
    for index, c in enumerate(n.chapters):
        if c.role != 'closing' or not c.beats:
            continue
        text = ' '.join(b.text or '' for b in c.beats)
        words = count_words(text)
        parts = sentences(text)
        if words > CLOSING_MAX_WORDS or (parts and count_words(parts[-1]) > MAX_SENTENCE_WORDS) or re.search(r'\b\d{4}\b', text):
            add('closing_too_long', c, c.beats[0], text,
                f'Keep the close to at most {CLOSING_MAX_WORDS} words and the last sentence to at most {MAX_SENTENCE_WORDS} words. Leave out recaps and new history.',
                words=words)
        if index:
            answer = n.chapters[index - 1]
            answer_text = ' '.join(b.text or '' for b in answer.beats)
            answer_words = count_words(answer_text)
            if answer_words > ANSWER_MAX_WORDS and answer.beats:
                add('answer_too_long', answer, answer.beats[0], answer_text,
                    f'Answer directly in at most {ANSWER_MAX_WORDS} words. Go straight to the thing kept for the answer.', words=answer_words)
            ending_words = answer_words + words
            if ending_words > ENDING_MAX_WORDS:
                add('ending_too_long', c, c.beats[0], text,
                    f'Keep the answer and close together to {ENDING_MIN_WORDS} to {ENDING_MAX_WORDS} words.', words=ending_words)
            elif ending_words >= ENDING_MIN_WORDS:
                out.append(issue('info', 'ending_length', f'The answer and close have {ending_words} words.', chapter=c.id, words=ending_words))
    for c, b, s, spoken in _narrator_sentences(n, outline):
        if outline is not None and not views.intersection(b.facts):
            add('i_without_view', c, b, s, 'This I gives an opinion that is not in the fact table: say a view of the table there, or tell the thing plainly without I.')
        if c.role == 'ground':
            add('i_in_ground', c, b, s, 'The ground is record: tell it plainly, without I.')
        if NON_CONCLUSION_RE.search(spoken):
            add('i_concludes_nothing', c, b, s, 'Make the narrator’s I say something that reaches a conclusion.')
    if outline is not None:
        rewritten = reader.current_review(n).get("rewritten")
        if not isinstance(rewritten, list):
            rewritten = []
        for chapter in outline.chapters:
            narrated = n.chapter(chapter.id)
            if chapter.role == 'closing' or not narrated or not narrated.beats:
                continue                        # the closing's view is checked by closing_last_not_view below
            cited = {fid for b in narrated.beats for fid in b.facts}
            for fid in dict.fromkeys(f for f in chapter.facts if f not in cited and f in facts):
                claim = facts[fid].claim
                if chapter.id in rewritten and facts[fid].does in {"ground", *OFF_LINE_MARKS}:
                    out.append(issue("info", "fact_left_out_for_viewer",
                                     f"{chapter.id}: the first-time viewer's rewrite left out fact {fid}.", fact=fid, chapter=chapter.id))
                elif fid in views:
                    out.append(issue('warning', 'view_unused', f'{chapter.id}: view {fid} is listed for this chapter but no beat says it. Say it there once, in one sentence, as the opinion it is and at its author\'s own distance: "{claim}"', fact=fid, chapter=chapter.id))
                else:
                    out.append(issue('warning', 'fact_untold', f'{chapter.id}: fact {fid} is listed for this chapter but no beat cites it. Tell it there, the thing together with what it is or meant, or cite it in the beat that already tells it: "{claim}"', fact=fid, chapter=chapter.id))
        closing = next((oc for oc in outline.chapters if oc.role == 'closing'), None)
        c = n.chapter(closing.id) if closing else None
        kept = [fid for fid in closing.facts if fid in views] if closing else []
        if kept and c and c.beats and not set(kept).intersection(c.beats[-1].facts):
            fid = kept[0]
            claim = facts[fid].claim
            out.append(issue('warning', 'closing_last_not_view', f'{c.id}: the close must end on the view kept for it ({fid}). Make it the last sentence, in a beat that cites it, and put nothing after it: "{claim}"', chapter=c.id, beat=c.beats[-1].id, fact=fid))
    # Match only the explicit forms; leave sentence-to-fact certainty mapping alone,
    # since a beat can contain multiple sentences and multiple cited facts.
    bookish = re.compile(r"\b(?:I\s+read\s+(?:this\b|[^.!?]+?\s+as\b)|my\s+reading|one\s+reads|I\s+interpret|I\s+would\s+argue|I['’]d\s+argue|I\s+contend|arguably|it\s+can\s+be\s+argued|in\s+my\s+reading)\b", re.I)
    form = re.compile(r"^\W*(I think|I believe|to me|for me|I['’]d say|this shows|it looks like|it looks as if|this can be seen as|you could take it as|what it does is)\b", re.I)
    form_counts = {}
    for c in n.chapters:
        if c.role == "outro":
            continue
        for b in c.beats:
            unquoted = cold_open._SGL_QUOTES.sub(' ', cold_open._DBL_QUOTES.sub(' ', b.text or ''))
            for s in sentences(unquoted):
                if bookish.search(s):
                    add('i_bookish', c, b, s, 'Rewrite only this beat in the way a person talks.')
                match = form.match(s)
                if match and (outline is None or views.intersection(b.facts)):
                    opening = match.group(1).lower().replace('’', "'")
                    form_counts[opening] = form_counts.get(opening, 0) + 1
                    count = form_counts[opening]
                    if count > 3:
                        add('view_form_repeated', c, b, s, f'The opening {opening!r} occurs {count} times; rewrite this beat using another allowed form.', form=opening, count=count)
    prompt_runs = _instruction_runs()
    previous_chapter = previous_opener = None
    opener_run = 0
    cold = cold_open.find_cold_open(n, outline)
    cold_opening = cold_open.opening_sentences(cold) if cold is not None else []
    cold_bridge_at = cold_open.bridge_index([s for _, s in cold_opening])
    cold_bridge_key = (cold_opening[cold_bridge_at][0].id, cold_opening[cold_bridge_at][1]) if cold_bridge_at is not None else None
    look_invites = 0
    for row, (c, b, s) in enumerate(rows):
        is_bridge_row = cold_bridge_key is not None and c is cold and (b.id, s) == cold_bridge_key
        count = soft_counts[row]
        if count >= 2: add('softener_stack', c,b,s, 'Use at most one necessary softener.', count=count)
        found = LEDGER_RE.findall(s)
        if found: add('ledger_words', c,b,s, 'Replace bookkeeping words with a concrete, plain observation.', found=found)
        if not is_bridge_row:
            words = WORD_RE.findall(assessed[row])
            lowered = [w.lower() for w in words]
            spans = []
            for i in range(len(words) - 5):
                best = i
                for source, pos in prompt_runs.get(tuple(lowered[i:i+6]), []):
                    length = 6
                    while i + length < len(words) and pos + length < len(source) and lowered[i + length] == source[pos + length]:
                        length += 1
                    best = max(best, i + length)
                if best > i and not any(a <= i and best <= z for a, z in spans):
                    spans.append((i, best))
            for a,z in spans:
                add('instruction_echo', c,b,s, 'Rewrite the borrowed instruction in fresh words.', found=' '.join(words[a:z]))
        match = re.match(r'^\W*(and|but|so|now|or)\b', s, re.I)
        opener = match.group(1).lower() if match else None
        if opener and c is previous_chapter and opener == previous_opener:
            opener_run += 1
        else:
            opener_run = 1
        if opener == 'or' or opener_run == 3:
            add('opener_repeated', c, b, s,
                'Vary the opening when three sentences in a row in a chapter start with the same word (And, But, So or Now). Avoid starting a sentence with Or.')
        previous_chapter, previous_opener = c, opener
        if c.role != 'outro' and not is_bridge_row and LOOK_INVITE_RE.match(s):
            look_invites += 1
            if look_invites > LOOK_INVITES_MAX:
                add('look_invites', c, b, s,
                    'Bring the thing in by where it is; keep the invitations to look for the far moves of the eye.')
    for c in n.chapters:
        if c.role == "outro":
            continue
        thin = sum(len(sentences(b.text)) == 1 and count_words(b.text) < 14 for b in c.beats)
        if thin * 2 > len(c.beats):
            out.append(issue('info', 'beats_too_thin', f'{c.id}: {thin} of {len(c.beats)} beats are single sentences under 14 words.', chapter=c.id, count=thin, total=len(c.beats)))
        for b in c.beats:
            parts = [part.strip() for item in b.show for part in item.split(';') if part.strip()]
            if len(parts) > len(sentences(b.text)) and count_words(b.text) < WORDS_PER_THING * len(parts):
                add('too_many_things', c,b,b.text, 'Name fewer things in this beat, or give each a sentence that says something about it.', parts=len(parts))
    return out


@lru_cache(maxsize=1)
def _instruction_runs():
    from pathlib import Path
    from .stats import WORD_RE
    prompt_dir = Path(__file__).resolve().parents[2] / 'prompts'
    runs = {}
    for path in prompt_dir.glob('*.md'):
        words = [x.lower() for x in WORD_RE.findall(path.read_text(encoding='utf-8'))]
        for i in range(len(words)-5):
            runs.setdefault(tuple(words[i:i+6]), []).append((words, i))
    return runs
