"""Clean Azure Neural SSML builder for `azure_omni_vc` synthesis.

Wraps matched foreign-language phrases in `<lang xml:lang="{locale}">...</lang>` inside a standard
SSML `<speak>`/`<voice>` envelope. Standalone `&` is normalized to `and` before XML escaping to
avoid Azure SSML entity parsing bugs.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from .lexicon import parse_lang_locale

DEFAULT_VOICE = "en-US-Andrew:DragonHDOmniV2Neural"
_ATTR_ENTITIES = {'"': "&quot;", "'": "&apos;"}
_STANDALONE_AMP_RE = re.compile(r"(?<!\S)&(?!\S)")


def _esc_text(s: str) -> str:
    return escape(str(s))


def _esc_attr(s: str) -> str:
    return escape(str(s), _ATTR_ENTITIES)


def _normalize_text(text: str) -> str:
    return _STANDALONE_AMP_RE.sub("and", str(text or ""))


def _phrase_pattern(phrase: str) -> str:
    # Match straight or curly apostrophes interchangeably inside multi-word names
    # (e.g. "Les Demoiselles d'Avignon" vs "Les Demoiselles d’Avignon").
    parts = [re.escape(p) for p in re.split(r"['’]", phrase)]
    body = r"['’]".join(parts)
    # Allow flexible whitespace between words.
    body = re.sub(r"(?:\\\s)+", r"\\s+", body)
    return rf"(?<!\w){body}(?!\w)"


def _compile_rules(lang_rules: dict[str, str] | None) -> tuple[re.Pattern | None, dict[str, str]]:
    if not lang_rules:
        return None, {}
    valid: list[tuple[str, str]] = []
    for raw_phrase, raw_val in lang_rules.items():
        if not isinstance(raw_phrase, str):
            continue
        phrase = " ".join(raw_phrase.split()).strip()
        locale = parse_lang_locale(raw_val)
        if not phrase or locale is None:
            continue
        valid.append((phrase, locale))
    if not valid:
        return None, {}
    # Longest-match-first so e.g. "Jan van Eyck" matches before "van Eyck",
    # and "Giovanni di Nicolao Arnolfini" matches before "Arnolfini".
    valid.sort(key=lambda item: (-len(item[0]), item[0]))
    lookup: dict[str, str] = {}
    branches: list[str] = []
    for phrase, locale in valid:
        norm_key = " ".join(phrase.replace("’", "'").split())
        if norm_key in lookup:
            continue
        lookup[norm_key] = locale
        branches.append(_phrase_pattern(phrase))
    # Case-aware matching (no re.IGNORECASE) so e.g. proper nouns stay distinct.
    return re.compile("|".join(branches)), lookup


def build_chunk_ssml_info(
    text: str,
    lang_rules: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
) -> tuple[str, bool]:
    """Return `(ssml_xml, has_lang_tags)` for one narration chunk."""
    clean_text = _normalize_text(text)
    pattern, lookup = _compile_rules(lang_rules)
    if pattern is None:
        inner = _esc_text(clean_text)
        has_lang = False
    else:
        pieces: list[str] = []
        pos = 0
        has_lang = False
        for m in pattern.finditer(clean_text):
            if m.start() > pos:
                pieces.append(_esc_text(clean_text[pos:m.start()]))
            matched = m.group(0)
            norm_key = " ".join(matched.replace("’", "'").split())
            locale = lookup.get(norm_key)
            if locale:
                pieces.append(f'<lang xml:lang="{_esc_attr(locale)}">{_esc_text(matched)}</lang>')
                has_lang = True
            else:
                pieces.append(_esc_text(matched))
            pos = m.end()
        if pos < len(clean_text):
            pieces.append(_esc_text(clean_text[pos:]))
        inner = "".join(pieces)

    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<voice name="{_esc_attr(voice)}">{inner}</voice>'
        "</speak>"
    )
    return ssml, has_lang


def build_chunk_ssml(
    text: str,
    lang_rules: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
) -> str:
    """Build clean Azure Neural SSML XML for one chunk."""
    ssml, _ = build_chunk_ssml_info(text, lang_rules, voice=voice)
    return ssml
