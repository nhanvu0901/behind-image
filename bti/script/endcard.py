"""The ending card of a painting (worker endcard; owner decision 2026-12-03): for each question a video can ask of the painting, the plan of its
ending, made from the books by a model BEFORE the outline (prompts/ending_card.md), then given to the outline and to the answer and closing chapters of the
narration (the answer and the close). This module holds the parts that call no model: where a card is kept, which card is current, the prompt,
the reading and checking of the model's JSON, the blocks the prompts receive, and the two checks of the close. The job that calls the model is
`endcard_job.py`.

WHERE A CARD IS KEPT, AND WHY. One file per painting of the library: `library/cache/ending_cards/<artwork key>.json`, in the library beside the
projects folder (`<projects folder>/../library/cache/ending_cards/`: the repository's `library/` on the server; a test's own temporary folder in a
test, never the real library; `BTI_ENDING_CARDS_DIR` replaces it). The card belongs to the painting, not to a project: every project made from
that painting reuses it. The library is built by the library's own command (`python -m bti.library ...`); the app itself writes only
`projects/<slug>/` and `library/cache/` (bti/editor/library_api.py), and `library/cache/` is git-ignored, which matters: a card quotes and cites
copyrighted books and the repository is public. A card is derived data that can always be made again from the books, which is what that folder holds.

WHICH CARD IS CURRENT. A card is stored with the sha1 of the source brief it was made from (`render_brief`: the same text, with the same paragraph
ids, the outline is given). It is current for a project when the project's brief has that hash now; a change of the sources (a corrected book
text, a source excluded) makes it stale and it is made again. The file keeps the last KEEP_CARDS cards of the painting (by hash), so two projects
of one painting with different sources do not overwrite each other's card, and the last KEEP_FAILURES refusals (a card the model gave twice in a
form that was refused), so an automatic step does not spend a model call again on a brief that already failed.

A card is made only for a project made from a painting of the library (`project.json` `artwork_key`); a project made by hand has none.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .brief import PARA_ID_RE, render_brief
from .limits import ENDING_MAX_WORDS, MAX_SENTENCE_WORDS

MODEL_ENDING_MIN_WORDS = 50
from .stats import count_words
from .store import DocumentCorrupt, now_iso, read_object, write_json_atomic
from .. import textfold

SCHEMA = "bti.ending_card/1"
ROLE = "ending_card"                  # the agent role, and the step of config/agent_choices.json (default agent: Sonnet 5.5 High)
JOB_KIND = "ending_card"              # the kind of its job in the script-job registry
ENV_DIR = "BTI_ENDING_CARDS_DIR"
KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")
KEEP_CARDS = 4
KEEP_FAILURES = 4
QUESTIONS = (1, 2)                    # how many questions a card has
KINDS = ("either_or", "why", "what", "who")
OPENING_KINDS = ("clash", "hidden", "consequence", "unknown", "none")
ANSWER_KEPT = 20000                   # characters of a refused answer kept in the failure record (for the owner to read)


# ----------------------------------------------------------------------------------------------------------------- where it is kept
def cards_dir(pdir: Path) -> Path:
    """The folder of the cards for the project folder `pdir`: `BTI_ENDING_CARDS_DIR`, else `library/cache/ending_cards` beside the projects folder
    (the real path: a projects folder reached through a link is followed to where it is)."""
    env = os.environ.get(ENV_DIR)
    if env:
        return Path(env)
    return Path(pdir).resolve().parent.parent / "library" / "cache" / "ending_cards"


def artwork_key(pdir: Path) -> str | None:
    """The library painting of a project (`project.json` `artwork_key`), or None: a project made by hand has no card."""
    try:
        proj = read_object(Path(pdir) / "project.json", "project") or {}
    except DocumentCorrupt:
        return None
    key = proj.get("artwork_key")
    return key if isinstance(key, str) and KEY_RE.fullmatch(key) and ".." not in key else None


def card_path(key: str, pdir: Path) -> Path:
    return cards_dir(pdir) / f"{key}.json"


def brief_sha(brief: dict, root: Path | None = None) -> str:
    """Hash the source text and card format. Cards from older formats stay readable but stale."""
    material = "ending card: v2 two questions with material, opening, and short ending\n" + render_brief(brief, include_bio=False)
    if brief.get("kind") == "case":
        material += "\ncase\n" + build_prompt(brief, root)
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def lock_for(key: str) -> threading.Lock:
    """One lock per painting: one card of a painting is made at a time, and the outline of a project waits for a card being made."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def empty_doc(key: str) -> dict:
    return {"schema": SCHEMA, "artwork_key": key, "cards": [], "failures": []}


def read_doc(key: str, pdir: Path) -> tuple[dict, str | None]:
    """(the painting's document, a problem sentence or None). No file is an empty document; a damaged one too, with the problem named (the
    next card made replaces it)."""
    try:
        raw = read_object(card_path(key, pdir), "library")
    except DocumentCorrupt as e:
        return empty_doc(key), str(e)
    doc = empty_doc(key)
    if isinstance(raw, dict):
        doc["cards"] = [c for c in raw.get("cards") or [] if isinstance(c, dict) and isinstance(c.get("card"), dict) and isinstance(c.get("brief_sha"), str)]
        doc["failures"] = [f for f in raw.get("failures") or [] if isinstance(f, dict) and isinstance(f.get("brief_sha"), str)]
    return doc, None


def _write_doc(key: str, pdir: Path, doc: dict) -> None:
    p = card_path(key, pdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(p, doc, levels=0)


def lookup(key: str, sha: str, pdir: Path) -> dict | None:
    """The stored entry of the painting made from the brief `sha`, or None."""
    doc, _ = read_doc(key, pdir)
    return next((c for c in doc["cards"] if c["brief_sha"] == sha), None)


def latest(key: str, pdir: Path) -> dict | None:
    doc, _ = read_doc(key, pdir)
    return doc["cards"][0] if doc["cards"] else None


def failure_for(key: str, sha: str, pdir: Path) -> dict | None:
    """The last refusal recorded for the brief `sha` while no card of it exists, or None."""
    doc, _ = read_doc(key, pdir)
    if any(c["brief_sha"] == sha for c in doc["cards"]):
        return None
    return next((f for f in doc["failures"] if f["brief_sha"] == sha), None)


def store(key: str, sha: str, card: dict, pdir: Path, *, model: str, agent: dict | None, warnings: list[dict], painting: dict | None = None) -> dict:
    """Keep a card made from the brief `sha` for the project `pdir` (newest first; one card per brief; the last KEEP_CARDS) and forget the refusals of that brief."""
    doc, _ = read_doc(key, pdir)
    entry = {"brief_sha": sha, "made_at": now_iso(), "model": model, "agent": agent, "project": Path(pdir).name, "painting": painting or {},
             "warnings": warnings, "card": card}
    doc["cards"] = [entry] + [c for c in doc["cards"] if c["brief_sha"] != sha][: KEEP_CARDS - 1]
    doc["failures"] = [f for f in doc["failures"] if f["brief_sha"] != sha]
    _write_doc(key, pdir, doc)
    return entry


def record_failure(key: str, sha: str, pdir: Path, *, kind: str, error: str, model: str, answer: str = "") -> dict:
    doc, _ = read_doc(key, pdir)
    rec = {"brief_sha": sha, "at": now_iso(), "kind": kind, "error": error[:2000], "model": model, "project": Path(pdir).name, "answer": (answer or "")[:ANSWER_KEPT]}
    doc["failures"] = [rec] + [f for f in doc["failures"] if f["brief_sha"] != sha][: KEEP_FAILURES - 1]
    _write_doc(key, pdir, doc)
    return rec


def _brief_of(pdir: Path, brief: dict | None) -> dict:
    if brief is not None:
        return brief
    from .brief import build_brief
    return build_brief(pdir)


def current(pdir: Path, brief: dict | None = None) -> dict | None:
    """The card current for the project (made from its brief as it is now), or None (no painting, no card, a stale card, a damaged file)."""
    key = artwork_key(pdir)
    if not key:
        return None
    try:
        entry = lookup(key, brief_sha(_brief_of(pdir, brief)), pdir)
    except (DocumentCorrupt, OSError):
        return None
    return entry["card"] if entry else None


def state_of(pdir: Path, brief: dict | None = None) -> dict | None:
    """What the state answer, `bti status` and the page say about the card; None for a project without a library painting.
        {state: current | stale | failed | none, key, brief_sha, made_at, model, agent, questions: [text], do_not_use: n, warnings,
         failure: {at, kind, error} | null, problem: sentence | null}
    `stale`: the painting has a card for other sources or an older format. `failed`: no current card and the last try was refused."""
    key = artwork_key(pdir)
    if not key:
        return None
    sha = brief_sha(_brief_of(pdir, brief))
    doc, problem = read_doc(key, pdir)
    entry = next((c for c in doc["cards"] if c["brief_sha"] == sha), None)
    fail = None if entry else next((f for f in doc["failures"] if f["brief_sha"] == sha), None)
    shown = entry or (doc["cards"][0] if doc["cards"] else None)
    state = "current" if entry else "failed" if fail else "stale" if shown else "none"
    card = (shown or {}).get("card") or {}
    return {"state": state, "key": key, "brief_sha": sha, "made_at": (shown or {}).get("made_at"), "model": (shown or {}).get("model"),
            "agent": (shown or {}).get("agent"), "questions": [str(q.get("question") or "") for q in card.get("questions") or [] if isinstance(q, dict)],
            "do_not_use": len(do_not_use(card)), "warnings": (shown or {}).get("warnings") or [],
            "failure": {k: fail.get(k) for k in ("at", "kind", "error", "model")} if fail else None, "problem": problem}


# ----------------------------------------------------------------------------------------------------------------------- the prompt
def build_prompt(brief: dict, root: Path | None = None) -> str:
    """Fill the ending card prompt with the brief's book sources."""
    from .prompting import _fill, _read, fill_kind_blocks, number_placeholders
    template = fill_kind_blocks(_read("ending_card.md", root), brief, root)
    text = _fill(template, {"BRIEF": render_brief(brief, include_bio=False), "MAX_SENTENCE_WORDS": str(MAX_SENTENCE_WORDS), **number_placeholders()})
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def retry_note(problems: list[str]) -> str:
    from .prompting import RETRY_MARK
    return (f"\n{RETRY_MARK} Your card was refused: " + "; ".join(problems)[:1500]
            + "\nAnswer again with ONE JSON object in the layout above, citing only paragraph ids that are in the sources above.\n")


# --------------------------------------------------------------------------------------------------------------- reading the answer
@dataclass
class CardResult:
    card: dict | None = None
    problems: list[str] = field(default_factory=list)       # refusals: the answer is asked for again (once)
    warnings: list[dict] = field(default_factory=list)      # kept with the card, shown on the page


def _json_object(text: str) -> dict | None:
    t = (text or "").strip()
    cands = []
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        cands.append(m.group(1))
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        cands.append(t[i:j + 1])
    for c in cands:
        try:
            d = json.loads(c)
        except (ValueError, RecursionError):
            continue
        if isinstance(d, dict):
            return d
    return None


def _ids(v: Any) -> list[str]:
    return [str(x).strip().strip("[]") for x in v if isinstance(x, (str, int))] if isinstance(v, list) else []


def _str(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def parse_card(text: str, paragraph_ids: set[str]) -> CardResult:
    """Read and check the model's JSON. Refused (problems): not one JSON object, an invalid question count, a question without its text or its model
    ending, an ending outside the shared ending range, an ending citation that is not in the brief. Kept with a warning: a kind outside the four, a missing
    book list or list of where the books answer, an ending whose last sentence is not about the subject of its question (the model's own
    `same_subject` says no), a question with no view of the whole picture for the close (`close_view`) or no last look (`close_look`),
    and missing or inconsistent opening material."""
    out = CardResult()
    d = _json_object(text)
    if d is None:
        out.problems.append("the answer is not one JSON object")
        return out
    qs = d.get("questions")
    if not isinstance(qs, list) or not all(isinstance(q, dict) for q in qs):
        out.problems.append("`questions` must be a list of objects")
        return out
    if not QUESTIONS[0] <= len(qs) <= QUESTIONS[1]:
        out.problems.append(f"give {QUESTIONS[0]} to {QUESTIONS[1]} questions (the answer has {len(qs)})")
    cited: list[tuple[str, str]] = []           # (where, id)

    def cite(where: str, v: Any) -> list[str]:
        got = _ids(v)
        cited.extend((where, x) for x in got)
        return got

    def mention(where: str, s: str) -> None:
        cited.extend((where, m.group(0)) for m in PARA_ID_RE.finditer(s or ""))

    questions = []
    for n, q in enumerate(qs, 1):
        w = f"question {n}"
        text_q, ending = _str(q.get("question")), _str(q.get("ending"))
        if not text_q:
            out.problems.append(f"{w} has no `question`")
        if not ending:
            out.problems.append(f"{w} has no `ending`")
        else:
            words = count_words(ending)
            if not MODEL_ENDING_MIN_WORDS <= words <= ENDING_MAX_WORDS:
                out.problems.append(f"the ending of {w} has {words} words; write {MODEL_ENDING_MIN_WORDS} to {ENDING_MAX_WORDS}")
            if PARA_ID_RE.search(ending) or "[" in ending:
                out.warnings.append({"code": "card_ending_has_ids", "question": n, "message": f"The model ending of {w} contains paragraph ids or brackets; it is text for the ear."})
        kind = _str(q.get("kind"))
        if kind not in KINDS:
            out.warnings.append({"code": "card_kind_unknown", "question": n, "message": f"The kind of {w} is {kind!r}, not one of {', '.join(KINDS)}."})
        first_sight = _str(q.get("first_sight"))
        if not first_sight:
            out.warnings.append({"code": "card_first_sight_missing", "question": n,
                                 "message": f"{w} does not say what a viewer sees at first."})
        opening = q.get("opening") if isinstance(q.get("opening"), dict) else {}
        opening_kind = _str(opening.get("kind"))
        opening_fact = _str(opening.get("fact"))
        opening_ids = _ids(opening.get("paragraphs"))
        if opening_kind not in OPENING_KINDS:
            out.warnings.append({"code": "card_opening_kind_unknown", "question": n,
                                 "message": f"The opening kind of {w} is {opening_kind!r}; use one of {', '.join(OPENING_KINDS)}."})
        elif opening_kind == "none":
            if opening_fact:
                out.warnings.append({"code": "card_opening_none_has_fact", "question": n,
                                     "message": f"The opening of {w} says there is no turn but gives a fact."})
        elif not opening_fact or not opening_ids:
            out.warnings.append({"code": "card_opening_missing_evidence", "question": n,
                                 "message": f"The opening of {w} needs both a fact and its source paragraphs."})
        unknown_ids = sorted(set(opening_ids) - paragraph_ids)
        if unknown_ids:
            out.warnings.append({"code": "card_opening_unknown_paragraph", "question": n, "paragraphs": unknown_ids,
                                 "message": f"The opening of {w} cites paragraphs not in the brief: {', '.join(unknown_ids)}."})
        answer_thing = _str(q.get("answer_thing"))
        opening_words = _words(opening_fact)
        if opening_words and opening_words == _words(answer_thing):
            out.warnings.append({"code": "card_opening_is_answer", "question": n,
                                 "message": f"The opening of {w} gives away the thing kept for the answer."})
        view = q.get("view")
        view_out = None
        if isinstance(view, dict) and _str(view.get("text")):
            view_out = {"text": _str(view.get("text")), "paragraphs": cite(w + " view", view.get("paragraphs"))}
        close_view = q.get("close_view")
        close_view_out = None
        if isinstance(close_view, dict) and _str(close_view.get("text")):
            close_view_out = {"text": _str(close_view.get("text")), "paragraphs": cite(w + " close view", close_view.get("paragraphs"))}
        else:
            out.warnings.append({"code": "card_close_no_view", "question": n,
                                 "message": f"The ending of {w} has no view for the close. End on what the work comes to if the sources support it."})
        close_look = _str(q.get("close_look"))
        if not close_look:
            out.warnings.append({"code": "card_close_look_missing", "question": n, "message": f"The ending of {w} does not say what the picture holds during the close."})
        needs = []
        for k, nd in enumerate(q.get("needs") or [] if isinstance(q.get("needs"), list) else []):
            if isinstance(nd, dict) and _str(nd.get("fact")):
                needs.append({"fact": _str(nd.get("fact")), "paragraphs": cite(f"{w} need {k + 1}", nd.get("paragraphs"))})
                mention(f"{w} need {k + 1}", _str(nd.get("fact")))
        same = _str(q.get("same_subject"))
        if re.match(r"no\b", same, re.I):
            out.warnings.append({"code": "card_close_off_subject", "question": n,
                                 "message": f"The model says the last sentence of the ending of {w} is not about the subject of its question: {same}"})
        follows = _str(q.get("follows"))
        mention(f"{w} follows", follows)
        questions.append({"question": text_q, "kind": kind, "first_sight": first_sight,
                          "opening": {"kind": opening_kind, "fact": opening_fact,
                                      "paragraphs": [pid for pid in opening_ids if pid in paragraph_ids]},
                          "answer_thing": answer_thing,
                          "material": [pid for pid in _ids(q.get("material")) if pid in paragraph_ids],
                          "answer_paragraphs": cite(w + " answer", q.get("answer_paragraphs")), "view": view_out,
                          "close_subject": _str(q.get("close_subject")), "close_view": close_view_out, "close_look": close_look,
                          "needs": needs, "ending": ending,
                          "follows": follows, "same_subject": same})
    dnu = []
    raw_dnu = d.get("do_not_use")
    if raw_dnu is not None and not isinstance(raw_dnu, list):
        out.problems.append("`do_not_use` must be a list")
    for k, x in enumerate(raw_dnu if isinstance(raw_dnu, list) else []):
        if isinstance(x, dict):
            ps = cite(f"do_not_use {k + 1}", x.get("paragraphs"))
            mention(f"do_not_use {k + 1}", _str(x.get("why")))
            scope = x.get("scope", "ending")
            if scope not in ("all", "ending"):
                out.problems.append(f"do_not_use {k + 1}: scope must be all or ending")
            elif ps:
                dnu.append({"paragraphs": ps, "why": _str(x.get("why")), "scope": scope})
    endings, answers = [], []
    for k, x in enumerate(d.get("book_endings") or [] if isinstance(d.get("book_endings"), list) else []):
        if isinstance(x, dict):
            lp = _str(x.get("last_paragraph"))
            if lp:
                cited.append((f"book_endings {k + 1}", lp))
            mention(f"book_endings {k + 1}", _str(x.get("note")))
            endings.append({"source": _str(x.get("source")), "last_paragraph": lp, "kind": _str(x.get("kind")), "note": _str(x.get("note"))})
    for k, x in enumerate(d.get("book_answers") or [] if isinstance(d.get("book_answers"), list) else []):
        if isinstance(x, dict):
            answers.append({"source": _str(x.get("source")), "question": _str(x.get("question")),
                            "paragraphs": cite(f"book_answers {k + 1}", x.get("paragraphs")), "open": x.get("open") is True,
                            "last_thought": _str(x.get("last_thought"))})
    if not endings:
        out.warnings.append({"code": "card_no_book_endings", "message": "The card does not say where each book ends."})
    if not answers:
        out.warnings.append({"code": "card_no_book_answers", "message": "The card does not say where each book answers its question."})
    bad = sorted({x for _, x in cited if x not in paragraph_ids})
    if bad:
        where = sorted({w for w, x in cited if x in bad})
        out.problems.append("these paragraph ids are not in the sources: " + ", ".join(bad[:12]) + (" ..." if len(bad) > 12 else "")
                            + " (in " + ", ".join(where[:6]) + ")")
    if not out.problems:
        out.card = {"book_endings": endings, "book_answers": answers, "questions": questions, "do_not_use": dnu}
    return out


# ------------------------------------------------------------------------------------------------------------- what the prompts get
def do_not_use(card: dict | None, *, scope: str | None = None) -> dict[str, str]:
    """paragraph id -> why an ending must not rest on it."""
    out: dict[str, str] = {}
    for x in (card or {}).get("do_not_use") or []:
        if isinstance(x, dict) and (scope is None or x.get("scope", "ending") == scope):
            for p in x.get("paragraphs") or []:
                out.setdefault(str(p), _str(x.get("why")))
    return out


def _ids_text(ids: list[str]) -> str:
    return f" ({', '.join(ids)})" if ids else ""


def _close_line(q: dict) -> str:
    """The close of an entry: the view of the whole picture that is the last sentence of the video, over the last look (an older card, made
    before `close_view`, reads as a card without one). The parenthesis of the last look is left out when the card gives none."""
    subject, look = q.get("close_subject") or "-", _str(q.get("close_look"))
    seen = f" ({look})" if look else ""
    cv = q.get("close_view") if isinstance(q.get("close_view"), dict) else {}
    text = _str(cv.get("text"))
    line = f"- The close: the picture holds {subject} as a whole{seen}; the words turn back and say what the work comes to, never what is seen."
    if text:
        ids = _ids_text(cv.get("paragraphs") or [])
        return f"{line} The last sentence of the video is this view: {text}{ids}"
    return f"{line} The sources give no closing view. End on what the work comes to if the sources support it."


def _entry_lines(q: dict, head: str, *, include_material: bool = False) -> list[str]:
    view = q.get("view") or None
    L = [f"{head} ({q.get('kind') or 'question'}): {q.get('question')}"]
    if first_sight := _str(q.get("first_sight")):
        L.append(f"- What a viewer sees at first: {first_sight}")
    opening = q.get("opening") if isinstance(q.get("opening"), dict) else {}
    kind, fact = _str(opening.get("kind")), _str(opening.get("fact"))
    if kind == "none":
        L.append("- The fact that opens the video: none in the sources; the cold open has no turn")
    elif kind in OPENING_KINDS and fact:
        L.append(f"- The fact that opens the video ({kind}): {fact}{_ids_text(_ids(opening.get('paragraphs')))}")
    if include_material and (material := _ids(q.get("material"))):
        L.append("- The paragraphs that help to answer it: " + ", ".join(material))
    L += [f"- The thing kept for the answer: {q.get('answer_thing') or '-'}{_ids_text(q.get('answer_paragraphs') or [])}",
         f"- The view on the answer: {view['text']}{_ids_text(view.get('paragraphs') or [])}" if view else "- The view on the answer: none in the sources",
         _close_line(q)]
    if q.get("needs"):
        L.append("- The facts this ending needs (told in the chapters before it):")
        L += [f"  - {n['fact']}{_ids_text(n.get('paragraphs') or [])}" for n in q["needs"]]
    L.append(f"- A model ending (a plan in another voice, never words to copy): \"{q.get('ending')}\"")
    return L


def _dnu_lines(card: dict) -> list[str]:
    lines = []
    globally_excluded = do_not_use(card, scope="all")
    ending_excluded = {p: why for p, why in do_not_use(card, scope="ending").items() if p not in globally_excluded}
    for entries, heading in ((globally_excluded, "DO NOT USE ANYWHERE"), (ending_excluded, "DO NOT USE IN THE ANSWER OR CLOSING")):
        if lines:
            lines.append("")
        lines.append(heading)
        lines.extend(f"- {paragraph}: {why or '-'}" for paragraph, why in entries.items())
        if not entries:
            lines.append("- None listed.")
    return lines


def render_for_outline(card: dict) -> str:
    """The ENDING CARD block the outline prompt gets after the sources (plain text: per question, the opening, the answer thing, the view, the close
    (its view of the whole picture and the last look), the needs and the model ending; then the do-not-use list)."""
    L = ["ENDING CARD (made from these books for this painting before this outline; see \"The ending card\" in THE JOB)"]
    for n, q in enumerate(card.get("questions") or [], 1):
        L += [""] + _entry_lines(q, f"Question {n}", include_material=True)
    L += [""] + _dnu_lines(card)
    return "\n".join(L)


_STOP = set("a an the of in on at to for by with and or but is are was were be been being this that these those it its his her their our "
            "what who whom why how which does do did has have had not no from as into than then so if about painting picture shown show "
            "shows really can could would will".split())


def _words(s: str) -> set[str]:
    return {w for w in textfold.words_no_possessive(s) if w not in _STOP and len(w) > 2}


def match_entry(card: dict | None, thesis: str) -> tuple[dict | None, float]:
    """The question of the card that is the outline's thesis, with its score (the share of the question's words in the thesis); None when
    matching is unsure (no entry scores at least one half, or two entries score within 0.15 of each other)."""
    qs = [q for q in (card or {}).get("questions") or [] if isinstance(q, dict)]
    t = _words(thesis)
    scored = sorted(((len(_words(q.get("question")) & t) / max(1, len(_words(q.get("question")))), i) for i, q in enumerate(qs)), reverse=True)
    if not scored:
        return None, 0.0
    best, i = scored[0]
    if best < 0.5 or (len(scored) > 1 and best - scored[1][0] < 0.15):
        return None, best
    return qs[i], best


def answer_and_closing(outline) -> tuple[str | None, str | None]:
    """(the answer chapter's id, the closing chapter's id) of an outline: the closing is the chapter with ROLE closing, the answer the one before it."""
    chs = list(getattr(outline, "chapters", None) or [])
    idx = next((i for i, c in enumerate(chs) if c.role == "closing"), None)
    if idx is None:
        return None, None
    ans = chs[idx - 1].id if idx > 0 and chs[idx - 1].role not in ("cold_open", "ground") else None
    return ans, chs[idx].id


def render_for_narration(card: dict, thesis: str, answer_id: str | None, closing_id: str | None) -> str:
    """The block the answer and the closing chapters get: the entry of the card for the outline's thesis, or the whole card with the thesis when
    the match is unsure; then the paragraphs an ending must not rest on."""
    which = " and ".join(x for x in (f"the answer chapter {answer_id}" if answer_id else "", f"the closing chapter {closing_id}" if closing_id else "") if x)
    L = [f"THE ENDING CARD (for {which} only; see THE ENDING CARD in HOW THIS CHANNEL NARRATES)", f"This video's question (the outline's thesis): {thesis}", ""]
    entry, _ = match_entry(card, thesis)
    if entry is not None:
        L += ["The entry of the card for this question:"] + _entry_lines(entry, "Question")
    else:
        L += ["The card's entries: use the one whose question is this video's question; when none fits, follow the rules alone."]
        for n, q in enumerate(card.get("questions") or [], 1):
            L += [""] + _entry_lines(q, f"Question {n}")
    L += [""] + _dnu_lines(card)
    return "\n".join(L)


# ------------------------------------------------------------------------------------------------------------------------ the checks
def _issue(code: str, message: str, **where) -> dict:
    return {"level": "warning", "code": code, "message": message, **where}


def outline_issues(o, card: dict | None) -> list[dict]:
    """`closing_on_do_not_use`: a fact in the closing chapter's FACTS cites a paragraph the card lists as not to be used."""
    dnu = do_not_use(card)
    if not dnu:
        return []
    excluded = do_not_use(card, scope="all")
    facts = {f.id: f for f in o.facts}
    out = []
    for chapter in o.chapters:
        for fid in dict.fromkeys(chapter.facts):
            f = facts.get(fid)
            if f and f.sources and all(p in excluded for p in f.sources):
                out.append(_issue("fact_on_do_not_use_all",
                                  f"Chapter {chapter.id} uses fact {fid}, supported only by paragraphs excluded from the whole video.",
                                  chapter=chapter.id, fact=fid, paragraphs=list(f.sources)))
    ans_id, closing_id = answer_and_closing(o)
    for label, cid in (("The answer", ans_id), ("The closing", closing_id)):
        ch = o.chapter(cid) if cid else None
        for fid in ch.facts if ch else []:
            f = facts.get(fid)
            bad = [p for p in (f.sources if f else []) if p in dnu]
            if bad:
                why = "; ".join(f"{p}: {dnu[p]}" for p in bad if dnu[p]) or "listed by the card"
                out.append(_issue("closing_on_do_not_use", f"{label} {cid} lists fact {fid}, which cites {', '.join(bad)}: the ending card says an ending must not rest "
                                  f"on {'it' if len(bad) == 1 else 'them'} ({why}). Give the ending a view or a visible thing of the question's subject that rests on other paragraphs.",
                                  chapter=cid, fact=fid, paragraphs=bad))
    return out


def narration_issues(n, o, card: dict | None) -> list[dict]:
    """`close_on_do_not_use`: a fact cited by the answer or closing chapter rests only on paragraphs the card lists as not to be used."""
    dnu = do_not_use(card)
    if not dnu or o is None:
        return []
    ans_id, closing_id = answer_and_closing(o)
    facts = {f.id: f for f in o.facts}
    out = []
    for label, cid in (("the answer", ans_id), ("the close", closing_id)):
        ch = n.chapter(cid) if cid else None
        if ch is None:
            continue
        for b in ch.beats:
            for fid in dict.fromkeys(b.facts):
                f = facts.get(fid)
                if f and f.sources and all(p in dnu for p in f.sources):
                    why = "; ".join(f"{p}: {dnu[p]}" for p in f.sources if dnu[p]) or "listed by the ending card"
                    out.append(_issue("close_on_do_not_use", f"{ch.id}/{b.id}: {label} rests on fact {fid}, whose only sources ({', '.join(f.sources)}) the ending card lists as not "
                                      f"to be used ({why}). Rewrite {label} by its rules (the turn back, what the work comes to, the view), resting on a thing or a view that does not come "
                                      "from those paragraphs.", chapter=ch.id, beat=b.id, fact=fid, paragraphs=list(f.sources)))
    return out
