"""Beat operations. They never renumber ids: a split makes a fresh id, a drop leaves a gap that is never reused."""
from __future__ import annotations

from .store import Beat, NChapter, Narration, Outline, now_iso


class OpError(Exception):
    pass


def _locate(n: Narration, bid: str) -> tuple[NChapter, int]:
    hit = n.find_beat(bid)
    if hit is None:
        raise OpError(f"beat {bid} not found")
    return hit


def _union(a: list[str], b: list[str]) -> list[str]:
    return a + [x for x in b if x not in a]


def split_beat(n: Narration, bid: str, at_word: int) -> str:
    """Split at a word: the first `at_word` words stay in the beat, the rest become a new beat after it (returned id)."""
    ch, i = _locate(n, bid)
    b = ch.beats[i]
    if b.locked:
        raise OpError(f"beat {bid} is locked")
    words = b.text.split()
    if not 0 < at_word < len(words):
        raise OpError(f"cannot split a beat of {len(words)} words at word {at_word}")
    new = Beat(n.new_beat_id(), " ".join(words[at_word:]), list(b.facts), list(b.show))
    b.text = " ".join(words[:at_word])
    ch.beats.insert(i + 1, new)
    return new.id


def merge_with_previous(n: Narration, bid: str) -> str:
    """Join a beat to the one before it in the same chapter; returns the id that remains."""
    ch, i = _locate(n, bid)
    if i == 0:
        raise OpError(f"beat {bid} is the first of its chapter; there is nothing to merge it with")
    prev, b = ch.beats[i - 1], ch.beats[i]
    if prev.locked or b.locked:
        raise OpError("a locked beat cannot be merged")
    prev.text = (prev.text.rstrip() + " " + b.text.lstrip()).strip()
    prev.facts, prev.show = _union(prev.facts, b.facts), _union(prev.show, b.show)
    if b.note:
        prev.note = (prev.note + " " + b.note).strip()
    del ch.beats[i]
    return prev.id


def drop_beat(n: Narration, bid: str) -> None:
    ch, i = _locate(n, bid)
    if ch.beats[i].locked:
        raise OpError(f"beat {bid} is locked")
    del ch.beats[i]


def drop_chapter(n: Narration, chapter_id: str) -> None:
    """Remove a chapter and its beats from the narration. Refused while any of its beats is locked (the rule `drop` uses)."""
    ch = n.chapter(chapter_id)
    if ch is None:
        raise OpError(f"chapter {chapter_id} not found")
    locked = [b.id for b in ch.beats if b.locked]
    if locked:
        raise OpError(f"beat {', '.join(locked)} is locked: chapter {chapter_id} cannot be dropped")
    n.chapters = [c for c in n.chapters if c.id != chapter_id]


def add_chapter(n: Narration, outline: Outline | None, chapter_id: str) -> None:
    """Add an outline chapter that the narration lacks, at the outline's position, with the outline's title and no beats."""
    oc = outline.chapter(chapter_id) if outline is not None else None
    if oc is None:
        raise OpError(f"chapter {chapter_id} is not in the outline")
    if n.chapter(chapter_id) is not None:
        raise OpError(f"chapter {chapter_id} is already in the narration")
    n.chapters.append(NChapter(oc.id, oc.role, oc.title, oc.card, []))
    order = {c.id: i for i, c in enumerate(outline.chapters)}
    n.chapters.sort(key=lambda c: order.get(c.id, 10_000))


def order_like_outline(n: Narration, outline: Outline | None) -> None:
    """Put the chapters in the outline's order; chapters the outline does not have keep their relative order at the end."""
    if outline is None:
        raise OpError("there is no outline to follow")
    order = {c.id: i for i, c in enumerate(outline.chapters)}
    n.chapters.sort(key=lambda c: order.get(c.id, 10_000))


def insert_beat(n: Narration, chapter_id: str, after: str | None = None, text: str = "",
                facts: list[str] | None = None, show: list[str] | None = None) -> str:
    """Insert a new beat in a chapter, after beat `after` (None = at the start). Returns the new id."""
    ch = n.chapter(chapter_id)
    if ch is None:
        raise OpError(f"chapter {chapter_id} not found")
    idx = 0
    if after:
        hit = n.find_beat(after)
        if hit is None or hit[0] is not ch:
            raise OpError(f"beat {after} is not in chapter {chapter_id}")
        idx = hit[1] + 1
    b = Beat(n.new_beat_id(), text, list(facts or []), list(show or []))
    ch.beats.insert(idx, b)
    return b.id


def move_beat(n: Narration, bid: str, to_chapter: str | None = None, after: str | None = None) -> None:
    """Move a beat after beat `after` (None = to the start of the chapter), in its own chapter or in `to_chapter`."""
    ch, i = _locate(n, bid)
    dest = n.chapter(to_chapter) if to_chapter else ch
    if dest is None:
        raise OpError(f"chapter {to_chapter} not found")
    if after == bid:
        raise OpError("a beat cannot be moved after itself")
    b = ch.beats.pop(i)
    idx = 0
    if after:
        hit = n.find_beat(after)
        if hit is None or hit[0] is not dest:
            ch.beats.insert(i, b)
            raise OpError(f"beat {after} is not in chapter {dest.id}")
        idx = hit[1] + 1
    dest.beats.insert(idx, b)


def _join(text: str, old: str, new: str) -> str:
    """`text` with its one `old` replaced by `new`. Where the words meet the rest of the line, a double space left behind becomes one, and a
    space left at the start or the end of the line goes; the rest of the line (its other spaces, every punctuation mark) is untouched."""
    at = text.index(old)
    head, tail = text[:at], text[at + len(old):]
    mid = new
    if not mid:
        if head.endswith(" ") and tail.startswith(" "):
            tail = tail[1:]
    else:
        if head.endswith(" ") and mid.startswith(" "):
            mid = mid[1:]
        if mid.endswith(" ") and tail.startswith(" "):
            tail = tail[1:]
    out = head + mid + tail
    if not head and out.startswith(" ") and not text.startswith(" "):
        out = out.lstrip(" ")
    if not tail and out.endswith(" ") and not text.endswith(" "):
        out = out.rstrip(" ")
    return out


def replace_text(n: Narration, bid: str, old: str, new: str) -> dict:
    """Brief 8: change some words of one beat. `old` must occur exactly once in the beat's text (a safe edit against a stale read: the
    rest of the line stays as it is); `new` replaces it and may be empty (the words go, a double space left behind collapses).
    Returns {"id", "old", "new", "before", "after"} (`before`/`after` are the whole text of the beat)."""
    ch, i = _locate(n, bid)
    b = ch.beats[i]
    if b.locked:
        raise OpError(f"beat {bid} is locked")
    if not old:
        raise OpError("bad operation: old must be the exact words now in the beat, not empty")
    count = b.text.count(old)
    if count == 0:
        raise OpError(f"replace_text: the words {_short(old)!r} are not found in beat {bid}")
    if count > 1:
        raise OpError(f"replace_text: the words {_short(old)!r} are found {count} times in beat {bid}; send more of the line so they occur once")
    before = b.text
    after = _join(before, old, new)
    if not after.strip():
        raise OpError(f"replace_text: beat {bid} would have no words left; use drop to remove the beat")
    b.text = after
    return {"id": bid, "old": old, "new": new, "before": before, "after": after}


def set_facts(n: Narration, outline: Outline | None, bid: str, facts: list[str]) -> dict:
    """Brief 8: replace the fact ids a beat cites. Every id must be in the outline's fact table. Returns {"id", "before", "after"}."""
    ch, i = _locate(n, bid)
    b = ch.beats[i]
    if b.locked:
        raise OpError(f"beat {bid} is locked")
    if outline is None:
        raise OpError("set_facts: there is no outline, so there is no fact table to check the ids against")
    known = outline.fact_ids()
    unknown = [f for f in facts if f not in known]
    if unknown:
        raise OpError(f"set_facts: fact {', '.join(unknown[:6])} is not in the outline's fact table")
    clean = list(dict.fromkeys(facts))
    before = list(b.facts)
    b.facts = clean
    return {"id": bid, "before": before, "after": clean}


def _short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _need(op: dict, key: str, typ, what: str, optional: bool = False):
    v = op.get(key)
    if v is None:
        if optional:
            return None
        raise OpError(f"bad operation: {key} ({what}) is required")
    if isinstance(v, bool) or not isinstance(v, typ):
        raise OpError(f"bad operation: {key} must be {what}, not {type(v).__name__}")
    return v


def _str_list(op: dict, key: str):
    v = op.get(key)
    if v is None:
        return None
    if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
        raise OpError(f"bad operation: {key} must be a list of strings")
    return v


def apply_op(n: Narration, op: dict, outline: Outline | None = None) -> dict:
    """Dispatch for the API: {"op": "split|merge|drop|insert|move|drop_chapter|add_chapter|order_like_outline|replace_text|set_facts" (`add_chapter` and
    `set_facts` need the outline), ...}. Returns {"id": ...} where relevant (`replace_text` and `set_facts` also the words or ids before and after).
    Every field is type-checked; nothing is coerced (a list is not turned into text, a string is not turned into a list)."""
    if not isinstance(op, dict):
        raise OpError("bad operation: each operation must be an object")
    kind = op.get("op")
    if kind == "split":
        return {"id": split_beat(n, _need(op, "beat", str, "a beat id"), _need(op, "at_word", int, "an integer"))}
    if kind == "merge":
        return {"id": merge_with_previous(n, _need(op, "beat", str, "a beat id"))}
    if kind == "drop":
        drop_beat(n, _need(op, "beat", str, "a beat id"))
        return {}
    if kind == "drop_chapter":
        drop_chapter(n, _need(op, "chapter", str, "a chapter id"))
        return {}
    if kind == "add_chapter":
        add_chapter(n, outline, _need(op, "chapter", str, "a chapter id"))
        return {}
    if kind == "order_like_outline":
        order_like_outline(n, outline)
        return {}
    if kind == "insert":
        return {"id": insert_beat(n, _need(op, "chapter", str, "a chapter id"), _need(op, "after", str, "a beat id", True),
                                  _need(op, "text", str, "a string", True) or "", _str_list(op, "facts"), _str_list(op, "show"))}
    if kind == "move":
        move_beat(n, _need(op, "beat", str, "a beat id"), _need(op, "to_chapter", str, "a chapter id", True),
                  _need(op, "after", str, "a beat id", True))
        return {}
    if kind == "replace_text":
        if op.get("new") is None:
            raise OpError("bad operation: new (a string; empty removes the words) is required")
        return replace_text(n, _need(op, "beat", str, "a beat id"), _need(op, "old", str, "a string"), _need(op, "new", str, "a string"))
    if kind == "set_facts":
        facts = _str_list(op, "facts")
        if facts is None:
            raise OpError("bad operation: facts (a list of fact ids) is required")
        return set_facts(n, outline, _need(op, "beat", str, "a beat id"), facts)
    raise OpError(f"unknown operation {kind!r}")


# Brief 8: the narration operations as `GET /api/ops/schema` and `bti schema ops narration` show them (summary, JSON Schema, an example each).
# `apply_op` above is what checks and applies them; this table only describes them, in the same order as the dispatcher.
def _schema(required: list[str], props: dict) -> dict:
    return {"type": "object", "required": ["op"] + required, "additionalProperties": False,
            "properties": {"op": {"type": "string"}, **props}}


_BEAT = {"type": "string", "description": "a beat id, like b0007"}
_CHAPTER = {"type": "string", "description": "a chapter id, like c03"}
_IDS = {"type": "array", "items": {"type": "string"}}

NARRATION_OPS: dict[str, dict] = {
    "split": {"summary": "Split a beat at a word: the first at_word words stay, the rest become a new beat after it.",
              "schema": _schema(["beat", "at_word"], {"beat": _BEAT, "at_word": {"type": "integer", "minimum": 1}}),
              "example": {"op": "split", "beat": "b0007", "at_word": 12}},
    "merge": {"summary": "Join a beat to the beat before it in the same chapter (texts, facts and pictures together).",
              "schema": _schema(["beat"], {"beat": _BEAT}), "example": {"op": "merge", "beat": "b0008"}},
    "drop": {"summary": "Remove a beat (its id is never reused).", "schema": _schema(["beat"], {"beat": _BEAT}),
             "example": {"op": "drop", "beat": "b0009"}},
    "drop_chapter": {"summary": "Remove a chapter and its beats; refused while one of its beats is locked.",
                     "schema": _schema(["chapter"], {"chapter": _CHAPTER}), "example": {"op": "drop_chapter", "chapter": "c07"}},
    "add_chapter": {"summary": "Add an outline chapter the narration lacks, at the outline's place, with no beats.",
                    "schema": _schema(["chapter"], {"chapter": _CHAPTER}), "example": {"op": "add_chapter", "chapter": "c07"}},
    "order_like_outline": {"summary": "Put the chapters in the outline's order.", "schema": _schema([], {}),
                           "example": {"op": "order_like_outline"}},
    "insert": {"summary": "Insert a new beat in a chapter after a beat (no after: at the start), with its text, facts and pictures.",
               "schema": _schema(["chapter"], {"chapter": _CHAPTER, "after": _BEAT, "text": {"type": "string"}, "facts": _IDS, "show": _IDS}),
               "example": {"op": "insert", "chapter": "c03", "after": "b0011", "text": "The mirror shows two more people in the doorway.", "facts": ["f12"]}},
    "move": {"summary": "Move a beat after another beat (no after: to the start), in its chapter or in to_chapter.",
             "schema": _schema(["beat"], {"beat": _BEAT, "to_chapter": _CHAPTER, "after": _BEAT}),
             "example": {"op": "move", "beat": "b0012", "to_chapter": "c04", "after": "b0015"}},
    "replace_text": {"summary": "Change some words of one beat: old must occur exactly once in the beat's text; new replaces it (empty removes the words).",
                     "schema": _schema(["beat", "old", "new"], {"beat": _BEAT, "old": {"type": "string", "minLength": 1}, "new": {"type": "string"}}),
                     "example": {"op": "replace_text", "beat": "b0054",
                                 "old": "Religious critics have looked at this very counter and seen the Godeberta legend in it.",
                                 "new": "This counter may also tell the Godeberta legend."}},
    "set_facts": {"summary": "Replace the fact ids a beat cites; every id must be in the outline's fact table.",
                  "schema": _schema(["beat", "facts"], {"beat": _BEAT, "facts": _IDS}),
                  "example": {"op": "set_facts", "beat": "b0053", "facts": ["f47"]}},
}

# the operations that change the words of a beat, and so make a voice that was read from the narration wrong (see the route's `narration_voiced`)
TEXT_OPS = ("replace_text",)
