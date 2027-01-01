"""Canned provider for tests and for trying the page without a key. No network.

It reads the prompt it is given (the same text a real model gets) and answers in the layouts the parsers read.
Owner notes can steer it, which is how the page and the tests exercise the retry, cancel and failure paths:
  [mock:bad c02]        the first answer for chapter c02 has markup in it; the retry answer is clean
  [mock:alwaysbad c02]  every answer for chapter c02 has markup in it (the job fails after its retry)
  [mock:long c02]       the first answer for chapter c02 is half as long again as its budget; the answer to the note that asks for a cut is within it
  [mock:alwayslong c02] every answer for chapter c02 is half as long again as its budget (the cut does not help: the first text is kept)
  [mock:cutbad c02]     like long, but the answer to the cut note has markup in it (the first text is kept)
  [mock:cutfail c02]    like long, but the call that asks for the cut fails (the first text is kept)
  [mock:cutslow]        the call that asks for a cut takes ~10 seconds (cancel can be tried during the second call)
  [mock:badoutline]     the first outline answer cannot be read; the retry is fine
  [mock:slow]           the call takes ~10 seconds (cancel and timeout can be tried)
  [mock:ratelimit]      the call fails with a rate-limit error
An ending-card prompt (prompts/ending_card.md; worker endcard) is answered with a card citing the first paragraphs of the sources; its retry the same.
The judge of two narrations (brief 7; recognised by its system line, bti/script/versions.py) is answered with a pick of A, or with the next of
`set_judge_canned`'s answers.
"""
from __future__ import annotations

import json
import re
import time
from itertools import cycle, islice

from .. import cold_open
from ..limits import ANSWER_MAX_WORDS
from ..stats import count_words
from . import ProviderError

CALLS: list[dict] = []           # what the mock was asked, for tests (prompts only, never keys)
_CANNED: list[str] = []
_CONTEXT_CANNED: list[str] = []
_READER_CANNED: list[str] = []
_JUDGE_CANNED: list[str] = []
DELAY = 0.05


def set_canned(answers: list[str]) -> None:
    global _CANNED
    _CANNED = list(answers)


def clear_canned() -> None:
    global _CANNED
    _CANNED = []


def set_context_canned(answers: list[str]) -> None:
    _CONTEXT_CANNED[:] = answers


def set_reader_canned(answers: list[str]) -> None:
    _READER_CANNED[:] = answers


def set_judge_canned(answers: list[str]) -> None:
    """Brief 7: the next answers of the narration judge (each is used once; with none left the mock picks A)."""
    _JUDGE_CANNED[:] = answers


def _mock_judge() -> str:
    if _JUDGE_CANNED:
        return _JUDGE_CANNED.pop(0)
    return json.dumps({"pick": "A", "reasons": ["mock: the two texts are the same, so the first one shown is picked"], "weak_points_of_pick": []})


def _sleep(seconds: float, cancel) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if cancel is not None and cancel.is_set():
            raise ProviderError("cancelled", "cancelled")
        time.sleep(0.05)


def _clean(s: str) -> str:
    s = re.sub(r"[\[\]<>|*#`{}]", "", s)
    s = re.sub(r"\([^)]*\)", "", s)
    s = re.sub(r"[;:—–]", ",", s)
    return re.sub(r"\s+", " ", s).strip()


def _first_sentence(t: str, limit: int = 230) -> str:
    m = re.match(r"(.+?[.!?])(\s|$)", t.strip())
    s = (m.group(1) if m else t.strip())
    return _clean(s)[:limit].rstrip(" ,") + ("" if s.endswith((".", "!", "?")) else ".")


def _paras(user: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in re.finditer(r"^\[([A-Z]{3}-\d{2,3})\](?: \(quotation\))? (.+)$", user, re.M)]


def _mock_outline(user: str, retry: bool) -> str:
    paras = _paras(user)
    if "[mock:badoutline]" in user and not retry:
        return "I could not work out a structure for this one. Sorry.\n\nHere are some thoughts about the painting."
    target = 2000
    m = re.search(r"The owner asks for about (\d+) words", user)
    if m:
        target = int(m.group(1))
    if not paras:
        paras = [("PAY-01", "The picture rewards a long look.")]
    title = (re.search(r"^Title: (.+)$", user, re.M) or [0, "the painting"])[1]
    details = re.findall(r"^(D\d+) (.+?)  \[", user, re.M)
    chap_titles = ["COLD OPEN", "THE GROUND", "THE ROOM", "THE MIRROR", "TWO READINGS", "CLOSING", "OUTRO"]
    n = len(chap_titles)
    chunk = max(1, len(paras) // 8)
    facts, certs = [], ["established", "likely", "disputed", "established"]
    for i in range(8):
        sel = paras[(i * chunk) % len(paras):][:2] or paras[:1]
        ids = ", ".join(p[0] for p in sel)
        cert = certs[i % 4]
        line = f"f{i + 1:02d} | {cert} | {ids} | {_first_sentence(sel[0][1])}"
        if cert == "disputed":
            line += f" | conflict: the sources frame this differently ({sel[0][0]} against {sel[-1][0]})"
        facts.append(line)
    b0 = max(70, round(target * 0.06)) if target >= 700 else round(target * 0.10)
    b0 = min(cold_open.MAX_WORDS, max(cold_open.MIN_WORDS, b0))
    outro = 18
    rem = max(target - b0 - outro, 1)
    ground = round(rem * 0.13)
    answer = min(ANSWER_MAX_WORDS, round(rem * 0.23))
    closing = min(40, round(rem * 0.21))
    body = max(rem - ground - answer - closing, 2)
    budgets = [b0, ground, round(body * 0.21 / 0.43), body - round(body * 0.21 / 0.43), answer, closing, outro]
    L = ["Here is the outline.", "", "```", "OUTLINE", "", f"THESIS: What is {title} really showing, and how much of it can the sources prove?", "",
         "HOOKS", f"h1: Look at the mirror on the back wall of {title}, and ask who is standing in it.",
         "h2: Most people call this a wedding portrait, but almost nothing in the room says so.",
         "h3: A painter signed his name above a mirror as if he were a witness.", "HOOK CHOICE: h1", "", "FACTS"] + facts + ["", "CHAPTERS"]
    for i, t in enumerate(chap_titles):
        if i == n - 1:
            ask = "comment, ask what draws the eye first" if sum(map(ord, title)) % 2 else "subscribe"
            L += [f"## c{i + 1:02d} {t}", "ROLE: outro", "CARD: no", f"BUDGET: {outro}", f"PURPOSE: {ask}",
                  "FACTS: none", "SHOW: the view of the close, held", ""]
            continue
        role = "cold_open" if i == 0 else "ground" if i == 1 else "closing" if i == n - 2 else "chapter"
        fs = ", ".join(f"f{(i + k) % 8 + 1:02d}" for k in range(2))
        show = "; ".join(filter(None, [details[i][0] if i < len(details) else "", "the whole painting" if i in (0, n - 2) else "a detail of the room"]))
        L += [f"## c{i + 1:02d} {t}", f"ROLE: {role}", f"CARD: {'no' if role == 'cold_open' else 'yes'}", f"BUDGET: {budgets[i]}",
              f"PURPOSE: {'Open on a puzzle the viewer can see' if i == 0 else 'Close on what the sources allow' if role == 'closing' else 'Carry the argument by one object at a time'}.",
              f"FACTS: {fs}", f"SHOW: {show}", ""]
    L += [f"TARGET WORDS: {target}", "```", "", "Word count: n/a"]
    return "\n".join(L)


def _pick_mock_bridge(title: str, user: str = "") -> str:
    options = (
        "Let's find out.",
        "Welcome to Raking Light.",
        "Let's look closer together.",
        "Let's see what is really going on.",
        "Welcome to Raking Light, let's see why.",
        "Take a closer look and see.",
    )
    start = sum(map(ord, title)) % len(options)
    low = user.lower()
    for offset in range(len(options)):
        cand = options[(start + offset) % len(options)]
        if cand.lower() not in low:
            return cand
    return options[start]


def _cold_open_beats(target: int, bad: bool, title: str, artist: str, user: str = "") -> list[str]:
    """Fit the mock spoken opening to the requested word count, including a closing question and simple invitation."""
    first = _clean(f"This is {title}, painted by {artist}.")
    first = " ".join(first.split()[:cold_open.MAX_FIRST_LINE_WORDS]).rstrip(",.!?") + "."
    question = "What does this painting actually show?"
    bridge = _pick_mock_bridge(title, user)
    remaining = target - count_words(first) - count_words(question) - count_words(bridge)
    scene = (
        "Two figures stand together in a quiet room as light falls across the wall.",
        "At first the two people seem to be alone and at ease with each other.",
        "Yet the light at the back of the room suggests more space beyond what they can see.",
        "The room seems still enough to hold a single moment while the people wait beside each other.",
        "The painter lets our eyes rest on the people before we look around the room.",
    )
    middle = []
    for line in islice(cycle(scene), 20):
        if remaining <= 0:
            break
        words = line.split()[:remaining]
        middle.append(" ".join(words).rstrip(",.") + ".")
        remaining -= len(words)
    if bad:
        first = f"[PAUSE] **{first}** <b>"
    opening = [first, *middle]
    return [" ".join(opening[i:i + 3]) for i in range(0, len(opening), 3)] + [f"{question} {bridge}"]


def _chapter_beats(cid: str, title: str, budget: int, claims: list[str], bad: bool, factor: float = 1.0) -> list[str]:
    """Beats that add up to `budget` words and never pass it (inside the window of the budget, prompting.word_range); `factor` > 1 is a chapter that is too long."""
    out, words = [], 0
    pool = claims or ["The picture rewards a long look."]
    ceiling = budget * factor
    i = 0
    while True:
        c = pool[i % len(pool)]
        joins = ["Look closely and you will see it. ", "Here the readings help us, though they do not agree on everything. ",
                 "That detail is small, but it carries a lot of weight, and it is worth slowing down for. ",
                 "Now move your eye across the panel, and notice how the room holds its objects in place. "]
        text = joins[i % len(joins)] + c + " So the question becomes what a viewer in the fourteen thirties would have made of it."
        if out and words + len(text.split()) > ceiling:
            break
        out.append(text)
        words += len(text.split())
        i += 1
        if words >= ceiling:
            break
    if bad and out:
        out[0] = "[PAUSE] **" + out[0] + "** <b>"
    return out


MOCK_ANSWER = "The answer sits in the small mirror on the back wall, where two more figures stand in the glass. So the room keeps a meeting that someone saw."
MOCK_CLOSE = "The two of them stand together in the quiet room, and the picture keeps that day."


_ATTRIBUTION_REWRITES: tuple[tuple[str, str], ...] = (
    ("one reading", "one view"),
    ("another reading", "another view"),
    ("a reading", "a view"),
    ("has been read as", "looks like"),
    ("is read as", "looks like"),
    ("some see", "look closely at"),
    ("others see", "others notice"),
    ("historians", "observers"),
    ("scholars", "observers"),
    ("critics", "observers"),
    ("has been described as", "looks like"),
    ("according to", "from"),
    ("it has been suggested", "perhaps"),
    ("is thought to", "may"),
    ("is believed", "may be"),
)


def _deattribute(text: str) -> str:
    """Rewrite attribution phrases in echoed source claims so mock narration satisfies `attribution_phrase`."""
    from .. import sourcenames
    s = text
    for phrase, repl in _ATTRIBUTION_REWRITES:
        s = re.sub(r"\b" + re.escape(phrase).replace(r"\ ", r"\s+") + r"\b", repl, s, flags=re.I)
    for rx in sourcenames._ATTRIBUTION:
        s = rx.sub("", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _mock_script(user: str, retry: bool, cut: bool = False) -> str:
    sec = user.split("THE APPROVED OUTLINE", 1)[-1].split("YOUR TASK", 1)[0]
    sec = sec.split("\nTHE CHAPTERS ALREADY WRITTEN (context only;", 1)[0]
    sec = sec.split("\nTHE BRIDGES AND OUTROS OF EARLIER VIDEOS (", 1)[0]
    from ..parse import parse_outline
    o = parse_outline(sec).outline
    m = re.search(r"Chapters to write now: ([\w, ]+)", user)
    want = [x.strip() for x in m.group(1).split(",")] if m else [c.id for c in (o.chapters if o else [])]
    title = (re.search(r"^Title:\s*(.+)$", user, re.M) or [0, "The Test Painting"])[1].strip()
    artist = (re.search(r"^Artist:\s*(.+)$", user, re.M) or [0, "A. Painter"])[1].strip()
    facts = {f.id: f for f in (o.facts if o else [])}
    from ..prompting import answer_id, word_range
    ending = {c.id for c in (o.chapters if o else []) if c.role == "closing"} | ({answer_id(o)} if o else set())
    out = ["Sure, here is the narration.", "", "HOOK OPTIONS", "1. Look at the mirror.", "2. A wedding?", "", "FINAL SCRIPT", ""]
    for c in (o.chapters if o else []):
        if c.id not in want:
            continue
        bad = (f"[mock:alwaysbad {c.id}]" in user) or (f"[mock:bad {c.id}]" in user and not retry) or (f"[mock:cutbad {c.id}]" in user and cut)
        long_ = (f"[mock:alwayslong {c.id}]" in user) or (not cut and any(f"[mock:{k} {c.id}]" in user for k in ("long", "cutbad", "cutfail")))
        out.append(f"## {c.id} {c.title}")
        if c.role == "cold_open":
            lo, hi = word_range(o, c)
            target = max(hi, c.word_budget) * 3 // 2 if long_ else min(hi, max(lo, c.word_budget))
            beats = _cold_open_beats(target, bad, title, artist, user)
        elif c.role == "outro":
            if c.purpose.lower().startswith("comment"):
                text = "Which of those two faces would you look at first in that quiet room? Tell me below."
            else:
                text = "For another painting seen as slowly as we saw this room, you can subscribe here."
            beats = [text]
        elif c.id in ending and not long_:          # the answer and the closing keep their own word limits (prompting.word_range)
            beats = [MOCK_CLOSE if c.role == "closing" else MOCK_ANSWER]
            if bad:
                beats[0] = "[PAUSE] **" + beats[0] + "** <b>"
        else:
            claims = [_deattribute(facts[f].claim) for f in c.facts if f in facts]
            beats = _chapter_beats(c.id, c.title, c.word_budget, claims, bad, 1.5 if long_ else 1.0)
        for k, t in enumerate(beats):
            fs = ", ".join(c.facts[k % max(1, len(c.facts)):][:2]) if c.facts else "none" if c.role == "outro" else ""
            show = (c.show[k % len(c.show)] if c.show else "the whole painting")
            out += [t, f">> facts: {fs} | show: {show}", ""]
    out += ["WORD COUNT: n/a"]
    return "\n".join(out)


CARD_MARK = "write an ENDING CARD"          # the ending-card prompt says it in its first paragraph
MOCK_ENDING = ("The answer sits in the small mirror on the back wall. Two figures stand in its glass, facing the couple. "
               "Above them, the painter signed the wall the way a witness would sign. So the picture keeps a meeting that someone saw. "
               "Now the mirror holds the witnesses in the room with them. The woman's open hand makes the promise theirs to keep. "
               "The painter gives the day a place where the two of them can stand together even after everyone has gone home. "
               "I think the room was painted to remember that day.")


def _mock_card(user: str) -> str:
    """A card that the checks accept: the paragraph ids are those of the sources in the prompt (the first ones for the answer and the close, the
    last one ruled out)."""
    ids = [p[0] for p in _paras(user)] or ["PAY-01"]
    first, second, last = ids[0], ids[min(1, len(ids) - 1)], ids[-1]
    code = first.split("-")[0]
    q = {"question": "Who are the two people standing in this room, and why were they painted?", "kind": "who",
         "material": list(dict.fromkeys([first, second])),
         "first_sight": "Two people stand together in a quiet room.",
         "opening": {"kind": "hidden", "fact": "The reflection reveals more of the room than we see at first.", "paragraphs": [first]},
         "answer_thing": "the two figures in the mirror", "answer_paragraphs": [first],
         "view": {"text": "The picture may record a promise made in front of witnesses.", "paragraphs": [second]},
         "close_subject": "the couple",
         "close_view": {"text": "The room may have been painted to remember the day of a promise.", "paragraphs": [second]},
         "close_look": "the two of them standing together",
         "needs": [{"fact": "The mirror shows two people who are not in front of us.", "paragraphs": [first]}],
         "ending": MOCK_ENDING, "follows": f"{first}: the book answers the question there", "same_subject": "yes: both are about the couple"}
    card = {"book_endings": [{"source": code, "last_paragraph": last, "kind": "a thing on the picture", "note": ""}],
            "book_answers": [{"source": code, "question": q["question"], "paragraphs": [first], "open": False,
                              "last_thought": "the picture keeps a meeting that someone saw"}],
            "questions": [q, {**q, "question": "What did the painter use the mirror to show?", "kind": "what",
                              "first_sight": "The two people seem to be alone in the room.",
                              "opening": {"kind": "none", "fact": "", "paragraphs": []},
                              "material": [first]}],
            "do_not_use": [{"paragraphs": [last], "why": "a side subject for every question listed"}]}
    return "```json\n" + json.dumps(card, ensure_ascii=False, indent=1) + "\n```"


def _mock_context_check(user: str) -> str:
    if _CONTEXT_CANNED:
        return _CONTEXT_CANNED.pop(0)
    return json.dumps({"needed": False, "reason": "mock: everyday concepts only"})


def _mock_reader(user: str) -> str:
    if _READER_CANNED:
        return _READER_CANNED.pop(0)
    chapters = re.findall(r"^(c\d+) [^\n]*\n\[\d+\] ", user, re.M)
    return json.dumps({"question": "What is shown in the painting?", "answer": "The details explain the scene.",
                       "follows": "yes", "chapters": [{"id": cid, "adds": "Another detail explains the scene."} for cid in chapters[1:]],
                       "lost": [], "unexplained": []})


def complete(spec: dict, system: str, user: str, *, timeout: float = 60, on_progress=None, cancel=None) -> str:
    from ..prompting import CUT_MARK, RETRY_MARK
    CALLS.append({"model": spec.get("id"), "user_len": len(user), "retry": RETRY_MARK in user, "cut": CUT_MARK in user,
                  "user": user})
    if len(CALLS) > 200:
        del CALLS[:100]
    if cancel is not None and cancel.is_set():
        raise ProviderError("cancelled", "cancelled")
    if "[mock:ratelimit]" in user:
        raise ProviderError("rate_limit", "rate limit or quota reached (mock)")
    if CUT_MARK in user and re.search(r"\[mock:cutfail c\d+\]", user):
        raise ProviderError("http", "the call failed (mock)")
    _sleep(10 if "[mock:slow]" in user or (CUT_MARK in user and "[mock:cutslow]" in user) else DELAY, cancel)
    if _CANNED:
        ans = _CANNED.pop(0)
        if on_progress:
            on_progress(1.0)
        return ans
    retry = RETRY_MARK in user
    from ..versions import SYSTEM as JUDGE_SYSTEM
    if system == JUDGE_SYSTEM:
        text = _mock_judge()
    elif "PHASE: outline" in user[:40]:
        text = _mock_outline(user, retry)
    elif "PHASE: script" in user[:40]:
        text = _mock_script(user, retry, CUT_MARK in user)
    elif user.startswith("PHASE: narration_editor"):
        text = json.dumps({"ops": [], "unresolved": [], "review": {
            "question": "What is shown in the painting?", "answer": "The details explain the scene.",
            "follows": True, "missing": "", "lost": [], "context": {"needed": False}}})
    elif user.startswith("PHASE: context_check"):
        text = _mock_context_check(user)
    elif user.startswith("PHASE: reader"):
        text = _mock_reader(user)
    elif CARD_MARK in user[:2000]:
        text = _mock_card(user)
    else:
        text = "mock response"
    if on_progress:
        on_progress(1.0)
    return text
