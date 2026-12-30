"""Cold-open checks on `c01` (chapter with role `cold_open`). Pure functions on strings and chapter objects: no model, no project, no I/O.

Rules checked on the cold-open chapter:
  * first sentence short (<= 25 words), naming the painting and painter outside quotations;
  * painting's title (by distinguishing words) and painter's name (by surname) both spoken outside quotations, and both within the first 72 words;
  * ends with a core question followed by one simple closing invitation (3 to 14 words);
  * no stock or plan-of-the-video phrases ("let's find out" and channel welcome allowed only in the closing invitation after the question);
  * cold-open word count between 35 and 90 words.
"""
from __future__ import annotations

import re

from .stats import count_words, sentences
from .store import Beat, NChapter, Narration, Outline
from . import limits as L
from . import sourcenames
from .. import textfold

MIN_WORDS = L.COLD_OPEN_MIN_WORDS              # the numbers live in bti/script/limits.py
MAX_WORDS = L.COLD_OPEN_MAX_WORDS
MAX_FIRST_LINE_WORDS = L.FIRST_LINE_MAX_WORDS
EARLY_WINDOW_WORDS = L.COLD_OPEN_EARLY_WINDOW_WORDS
BRIDGE_MIN_WORDS = L.BRIDGE_MIN_WORDS
BRIDGE_MAX_WORDS = L.BRIDGE_MAX_WORDS

_STOP_WORDS = frozenset({
    "the", "a", "an", "of", "in", "on", "at", "to", "by", "for", "and", "or", "with", "from", "into",
    "his", "her", "its", "their", "our", "my", "your", "this", "that", "these", "those", "is", "are",
    "was", "were", "as", "la", "le", "les", "de", "du", "des", "der", "die", "das", "den", "il", "lo",
    "gli", "i", "el", "los", "las", "y", "e", "et", "und",
})
_PARTICLES = frozenset({"van", "von", "da", "del", "della", "di", "de", "der", "den", "ter", "ten", "la", "le"})
_EPITHETS = re.compile(r"\b(?:the\s+(?:younger|elder)|il\s+(?:vecchio|giovane))\b", re.I)
_PLACEHOLDER_TITLES = frozenset({"unknown", "untitled", "none", "n/a", "na", "null", "test"})
_SAINT_ABBREVIATIONS = {"st": "saint", "ste": "sainte"}
_FIRST_SENTENCE_END = re.compile(r"""(?:(?<!\bSt)(?<!\bSte)\.|[!?])["”’')\]]*(?=\s|$)""", re.I)
_PLACEHOLDER_ARTISTS = frozenset({"unknown", "anonymous", "various", "unknown artist", "anonymous artist", "none", "n/a"})
# Painters commonly named in speech by their given/first name rather than their toponym or family name.
_FIRST_NAME_PAINTERS = frozenset({
    "rembrandt", "leonardo", "michelangelo", "raphael", "raffaello", "giotto", "titian", "donatello", "zhang",
})

# Explicit quoted spans (preserving apostrophes like Holbein's and Bruegel's)
_DBL_QUOTES = re.compile(r'["“][^"”\n]*["”]')
_SGL_QUOTES = re.compile(r"(?<!\w)[‘']([^’'\n]+)[’'](?!\w)")
# Spoken indirect quotation / translated inscription (e.g. "In English it says, Petrus Christus made me, 1449.")
_INSCRIPTION_QUOTE = re.compile(
    r"(?:"
    r"(?:in\s+\w+\s+(?:the\s+(?:line|writing|inscription|signature|text|motto|scroll|banner|lettering)|it)\s+(?:says|reads))"
    r"|(?:(?:the\s+(?:inscription|writing|signature|text|motto|scroll|banner|lettering|line)|it)\s+(?:says|reads))"
    r"|which\s+(?:says|reads)"
    r"|translates?\s+(?:as|to)"
    r")\b[^.!?\n]*(?:[.!?]|$)",
    re.I,
)

STOCK_PHRASES = (
    "in this video", "let's dive", "join me",
    "testament to", "delve", "tapestry of",
    "hidden meaning", "secrets of", "more than meets the eye",
)
_ROADMAP = [re.compile(r"\b" + re.escape(p).replace(r"\ ", r"\s+") + r"\b", re.I) for p in STOCK_PHRASES]
_ROADMAP += [re.compile(p, re.I) for p in (
    r"\bin\s+this\s+(?:episode|film|essay|talk)\b",
    r"\bwe(?:'re|\s+are|\s+will|'ll)\s+(?:going\s+to\s+)?(?:explore|examine|dive\s+into|look\s+at)\b",
    r"\bwelcome\s+back\b", r"\bin\s+the\s+next\s+(?:few|\d+)\s+minutes\b",
)]


def find_cold_open(n: Narration, outline: Outline | None) -> NChapter | None:
    """Return the narration chapter that corresponds to the outline's `cold_open` role (or the narration's own when there is no outline)."""
    if outline is not None:
        for oc in outline.chapters:
            if oc.role == "cold_open":
                return n.chapter(oc.id)
    for c in n.chapters:
        if c.role == "cold_open":
            return c
    return None


def strip_quotations(text: str) -> str:
    """Remove direct quotations and spoken translated-inscription clauses so names inside them do not count as ordinary speech."""
    s = _DBL_QUOTES.sub(" ", text or "")
    s = _SGL_QUOTES.sub(" ", s)
    s = _INSCRIPTION_QUOTE.sub(" ", s)
    return s


def first_n_words(beats: list[Beat], limit: int = EARLY_WINDOW_WORDS) -> tuple[str, int]:
    """(spoken text truncated at `limit` whitespace words preserving sentence punctuation, total words across `beats`)."""
    all_parts: list[str] = []
    early_parts: list[str] = []
    total = 0
    for b in beats:
        t = (b.text or "").strip()
        if not t:
            continue
        all_parts.append(t)
        ws = t.split()
        if total < limit:
            take = ws[: max(0, limit - total)]
            if take:
                early_parts.append(" ".join(take))
        total += len(ws)
    return " ".join(early_parts), total


def _title_words(text: str) -> list[str]:
    return [_SAINT_ABBREVIATIONS.get(word, word) for word in textfold.words_no_possessive(text)]


def title_tokens(title: str) -> list[str]:
    """Distinguishing tokens of a painting title (e.g. 'Hunters in the Snow' -> ['hunters', 'snow'])."""
    raw = (title or "").strip()
    if not raw or textfold.fold(raw).strip() in _PLACEHOLDER_TITLES:
        return []
    toks = [w for w in _title_words(raw) if w not in _STOP_WORDS]
    reduced = [w for w in toks if w not in _PARTICLES]
    if len(reduced) >= 2:
        return reduced
    return toks


def title_spoken(unquoted_text: str, title: str) -> bool:
    """True when the painting's distinguishing title words are spoken in `unquoted_text`."""
    req = title_tokens(title)
    if not req:
        return True
    have = set(_title_words(unquoted_text))
    if len(req) <= 3:
        return all(t in have for t in req)
    hits = sum(1 for t in req if t in have)
    return hits >= min(3, len(req))


def painter_surnames(artist: str) -> list[str]:
    """Distinguishing surname(s) for a painter, handling multi-word names and epithets like 'Pieter Bruegel the Elder' or 'Hans Holbein the Younger'."""
    raw = (artist or "").strip()
    if not raw or textfold.fold(raw).strip() in _PLACEHOLDER_ARTISTS:
        return []
    cleaned = _EPITHETS.sub(" ", raw).strip(" ,.")
    pairs = sourcenames.surnames(cleaned)
    out: list[str] = []
    for sur, given in pairs:
        parts = re.split(r"[-‐-―\s]+", textfold.fold(sur).strip())
        last = textfold.strip_possessive(parts[-1]) if parts else ""
        if len(last) >= 2 and last not in _PARTICLES and last not in _PLACEHOLDER_ARTISTS and last not in out:
            out.append(last)
        for g in given:
            first = textfold.strip_possessive(g)
            if first in _FIRST_NAME_PAINTERS and first not in out:
                out.append(first)
    if not out:
        toks = [w for w in textfold.words_no_possessive(cleaned) if w not in _STOP_WORDS]
        if toks:
            out.append(toks[-1])
    return out


def painter_spoken(unquoted_text: str, artist: str) -> bool:
    """True when any surname of the painter is spoken in `unquoted_text`."""
    surs = painter_surnames(artist)
    if not surs:
        return True
    have = set(textfold.words_no_possessive(unquoted_text))
    return any(s in have for s in surs)


# "Come" in an ordinary description (the hunters come home) is not an invitation; "today" only flags presenter openings.
_NON_BRIDGE_ROADMAP = (
    re.compile(r"\blet's\s+find\s+out\b", re.I),
    re.compile(r"\btoday,?\s+(?:we|i|let's)\b|\blet's\b|^\W*come\b|\b(?:now|please)\s+come\b|\bcome\s+(?:along|with\s+me|and\s+look)\b", re.I),
)
_QUESTION_END = re.compile(r'''\?["”’')\]]*$''')


def opening_sentences(ch: NChapter) -> list[tuple[Beat, str]]:
    return [(beat, sentence) for beat in ch.beats for sentence in sentences(beat.text)]


def bridge_index(parts: list[str]) -> int | None:
    if len(parts) >= 2 and _QUESTION_END.search(parts[-2]) and not _QUESTION_END.search(parts[-1]):
        return len(parts) - 1
    return None


def bridge_sentence(ch: NChapter) -> str:
    parts = [s for _, s in opening_sentences(ch)]
    return parts[-1] if bridge_index(parts) is not None else ""


def find_roadmap(text: str, *, bridge: bool = False) -> list[str]:
    """Return matching plan-of-the-video phrases found in `text`, in appearance order."""
    hits: list[tuple[int, str]] = []
    normalized = (text or "").replace("’", "'")
    for rx in _ROADMAP if bridge else [*_ROADMAP, *_NON_BRIDGE_ROADMAP]:
        m = rx.search(normalized)
        if m:
            hits.append((m.start(), m.group(0)))
    hits.sort(key=lambda x: x[0])
    seen: list[str] = []
    for _, phrase in hits:
        if phrase not in seen:
            seen.append(phrase)
    return seen


def inspect(ch: NChapter | None, brief: dict | None) -> dict:
    """Inspect a cold-open chapter against the six cold-open rules. Safe when `ch` is empty or `brief` is None."""
    if ch is None or not ch.beats:
        return {"present": False}
    non_empty = [b for b in ch.beats if (b.text or "").strip()]
    if not non_empty:
        return {"present": False}

    first_beat = non_empty[0]
    last_beat = non_empty[-1]
    early_text, total_words = first_n_words(non_empty, EARLY_WINDOW_WORDS)
    full_text = " ".join((b.text or "").strip() for b in non_empty)
    end = _FIRST_SENTENCE_END.search(full_text)
    first_sentence = full_text[:end.end()] if end else full_text
    unquoted_first = strip_quotations(first_sentence)
    unquoted_full = strip_quotations(full_text)
    unquoted_early = strip_quotations(early_text)

    painting = (brief or {}).get("painting") if isinstance(brief, dict) else None
    has_painting = isinstance(painting, dict) and bool((painting.get("title") or "").strip() or (painting.get("artist") or "").strip())
    title = str((painting or {}).get("title") or "").strip()
    artist = str((painting or {}).get("artist") or "").strip()

    missing: list[str] = []
    late: list[str] = []
    if has_painting:
        has_title_need = bool(title_tokens(title))
        has_artist_need = bool(painter_surnames(artist))
        t_ok = title_spoken(unquoted_full, title) if has_title_need else True
        a_ok = painter_spoken(unquoted_full, artist) if has_artist_need else True
        if not t_ok:
            missing.append("title")
        if not a_ok:
            missing.append("artist")
        if not missing:
            if has_title_need and not title_spoken(unquoted_early, title):
                late.append("title")
            if has_artist_need and not painter_spoken(unquoted_early, artist):
                late.append("artist")

    rows = opening_sentences(ch)
    parts = [s for _, s in rows]
    bridge_at = bridge_index(parts)
    roadmap_hits: dict[str, list[str]] = {}
    for index, (beat, sentence) in enumerate(rows):
        for phrase in find_roadmap(sentence, bridge=index == bridge_at):
            found = roadmap_hits.setdefault(beat.id, [])
            if phrase not in found:
                found.append(phrase)
    ends_on_question = bool(parts and _QUESTION_END.search(parts[-1]))

    return {
        "present": True,
        "chapter": ch.id,
        "first_beat_id": first_beat.id,
        "first_beat_words": count_words(first_sentence),
        "first_sentence_missing": [name for name, ok in (("title", title_spoken(unquoted_first, title)), ("artist", painter_spoken(unquoted_first, artist))) if not ok],
        "last_beat_id": last_beat.id,
        "has_closing_question": ends_on_question or bridge_at is not None,
        "bridge_missing": ends_on_question,
        "bridge_index": bridge_at,
        "bridge": parts[-1] if bridge_at is not None else "",
        "before_bridge": " ".join(parts[:-1]) if bridge_at is not None else "",
        "total_words": total_words,
        "missing_names": missing,
        "late_names": late,
        "title": title,
        "artist": artist,
        "roadmap": list(roadmap_hits.items()),
    }
