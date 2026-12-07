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
_IRREGULAR_VERBS = {
    form: base
    for base, forms in (
        ("be", "am is are was were been"),
        ("bear", "bore borne born"),
        ("begin", "began begun"),
        ("bite", "bit bitten"),
        ("blow", "blew blown"),
        ("break", "broke broken"),
        ("bring", "brought"),
        ("build", "built"),
        ("buy", "bought"),
        ("catch", "caught"),
        ("choose", "chose chosen"),
        ("come", "came"),
        ("do", "did done"),
        ("draw", "drew drawn"),
        ("drink", "drank drunk"),
        ("drive", "drove driven"),
        ("eat", "ate eaten"),
        ("fall", "fell fallen"),
        ("feel", "felt"),
        ("fight", "fought"),
        ("find", "found"),
        ("fly", "flew flown"),
        ("forget", "forgot forgotten"),
        ("forgive", "forgave forgiven"),
        ("freeze", "froze frozen"),
        ("get", "got gotten"),
        ("give", "gave given"),
        ("go", "went gone"),
        ("grow", "grew grown"),
        ("hang", "hung"),
        ("have", "has had"),
        ("hear", "heard"),
        ("hide", "hid hidden"),
        ("hold", "held"),
        ("keep", "kept"),
        ("know", "knew known"),
        ("lay", "laid"),
        ("lead", "led"),
        ("leave", "left"),
        ("lend", "lent"),
        ("lie", "lay lain"),
        ("lose", "lost"),
        ("make", "made"),
        ("mean", "meant"),
        ("meet", "met"),
        ("pay", "paid"),
        ("ride", "rode ridden"),
        ("rise", "rose risen"),
        ("run", "ran"),
        ("say", "said"),
        ("see", "saw seen"),
        ("sell", "sold"),
        ("send", "sent"),
        ("shake", "shook shaken"),
        ("shoot", "shot"),
        ("show", "shown"),
        ("sing", "sang sung"),
        ("sit", "sat"),
        ("sleep", "slept"),
        ("speak", "spoke spoken"),
        ("spend", "spent"),
        ("stand", "stood"),
        ("steal", "stole stolen"),
        ("swim", "swam swum"),
        ("take", "took taken"),
        ("teach", "taught"),
        ("tear", "tore torn"),
        ("tell", "told"),
        ("think", "thought"),
        ("throw", "threw thrown"),
        ("understand", "understood"),
        ("wake", "woke woken"),
        ("wear", "wore worn"),
        ("win", "won"),
        ("write", "wrote written"),
    )
    for form in forms.split()
}


@lru_cache(maxsize=1)
def common_words() -> frozenset[str]:
    path = Path(__file__).with_name("data") / "common_english.txt"
    return frozenset(w for w in path.read_text(encoding="utf-8").splitlines() if w and not w.startswith("#"))


def stems(word: str):
    """Yield simple candidate bases, including restored e, y and doubled consonants."""
    if word in _IRREGULAR_VERBS:
        yield _IRREGULAR_VERBS[word]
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
        if suffix == "ly":
            yield base + "le"  # simply → simple
            yield base + "e"  # truly → true
            if word.endswith("lly"):
                yield word[:-1]  # fully → full
            if word.endswith("ically"):
                yield word[:-4]  # basically → basic
        if base.endswith("i"):
            yield base[:-1] + "y"


def _is_common_compound(word: str, common: frozenset[str]) -> bool:
    # Skip single-letter articles and initials.
    return any(word[:split] in common and word[split:] in common
               for split in range(2, len(word) - 1))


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
    frequency_words = common_words()
    common = frequency_words | ART_WORDS | names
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
                    if any(candidate in common or _is_common_compound(candidate, frequency_words)
                           for candidate in (base, *stems(base))):
                        continue
                    difficult += 1
                    if word not in found or (urgent and not found[word][2]):
                        found[word] = (chapter.id, beat.id, urgent)
    return [(word, chapter, beat) for word, (chapter, beat, urgent) in found.items()
            if urgent or difficult * 100 > words]
