"""A frequency-based check for words that may be hard to follow by ear."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .. import textfold
from . import cold_open
from .stats import count_words, sentences

ART_WORDS = frozenset("""
    altar altarpiece arcade brushwork canvas chapel chandelier charcoal cloth colour composition
    engraving fade fresco glaze icon illuminated ink jug landscape linen matte mirror mosaic mural oak
    oil painter panel pigment plaster portrait print relief saint sculpture shade sketch sitter
    still-life studio tapestry tempera texture triptych varnish velvet watercolour watercolor
""".split())
_WORD = re.compile(r"(?<!\w)[^\W\d_]+(?:['’][^\W\d_]+)*(?!\w)")
_CLITIC = re.compile(r"(?:n't|'ve|'d|'ll|'re|'m|'s)$")
_CONTRACTED_BASES = {"ca": "can", "wo": "will", "sha": "shall", "ai": "be"}


@lru_cache(maxsize=1)
def common_words() -> frozenset[str]:
    path = Path(__file__).with_name("data") / "common_english.txt"
    return frozenset(w for w in path.read_text(encoding="utf-8").splitlines() if w and not w.startswith("#"))


def stems(word: str):
    """Yield simple candidate bases, including restored e, y and doubled consonants."""
    if len(word) < 4:
        return
    if word.endswith("s") and word[:-1].endswith(("er", "ing")):
        yield from stems(word[:-1])
    if word.endswith("ies") and len(word) > 4:
        yield word[:-3] + "y"
    for suffix in ("s", "es", "ed", "ing", "ly", "er", "est"):
        if not word.endswith(suffix):
            continue
        base = word[:-len(suffix)]
        if len(base) < 2:
            continue
        yield base
        if suffix in ("ed", "ing", "er", "est"):
            yield base + "e"
            if base[-1] == base[-2] and base[-1] not in "aeiou":
                yield base[:-1]
        if base.endswith("i"):
            yield base[:-1] + "y"


def _unquoted(text):
    # Leave sentence endings plus a placeholder so a following capital keeps its position.
    def mask(match):
        return "0" + ("." if re.search(r"[.!?][\"”’']$", match[0]) else "")
    return cold_open._SGL_QUOTES.sub(mask, cold_open._DBL_QUOTES.sub(mask, text))


def hard_words(narration, opening, brief):
    painting = (brief or {}).get("painting") or {}
    names = {word for key in ("title", "artist") for word in textfold.tokens(painting.get(key))}
    for person in (brief or {}).get("cast", []):
        names.update(textfold.tokens(person.get("name")))
        for alias in person.get("also") or []:
            names.update(textfold.tokens(alias))
    names.update(textfold.tokens(narration.title))
    common = common_words() | ART_WORDS | names
    bridge_rows = cold_open.opening_sentences(opening) if opening else []
    bridge_at = cold_open.bridge_index([s for _, s in bridge_rows])
    bridge = bridge_rows[bridge_at] if bridge_at is not None else None
    words = 0
    difficult = 0
    found = {}
    for chapter in narration.chapters:
        for beat in chapter.beats:
            words += count_words(beat.text)
            for sentence in sentences(_unquoted(beat.text)):
                urgent = chapter.role == "outro" or (bridge is not None and beat is bridge[0] and sentence == _unquoted(bridge[1]))
                for index, match in enumerate(_WORD.finditer(sentence)):
                    raw = match[0]
                    if raw[0].isupper() and (index > 0 or sentence[:match.start()].strip(" '\"“‘([")):
                        continue
                    word = textfold.fold(raw)
                    if word in common:
                        continue
                    base = _CLITIC.sub("", word)
                    if base != word:
                        base = _CONTRACTED_BASES.get(base, base)
                    if base in common or any(s in common for s in stems(base)):
                        continue
                    difficult += 1
                    if word not in found or (urgent and not found[word][2]):
                        found[word] = (chapter.id, beat.id, urgent)
    return [(word, chapter, beat) for word, (chapter, beat, urgent) in found.items()
            if urgent or difficult * 100 > words]
