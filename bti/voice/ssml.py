"""Clean Azure Neural SSML builder for `azure_omni_vc` synthesis.

Applies English-first pronunciation directives inside a standard SSML `<speak>`/`<voice>` envelope:
  - `plain`: emits escaped plain text with NO tag, blocking shorter nested `<lang>`/`<sub>` rules.
  - `lang:<locale>`: wraps matched phrase in `<lang xml:lang="{locale}">...</lang>`.
  - `sub:<alias>`: wraps matched phrase in `<sub alias="{alias}">...</sub>`.

Standalone `&` is normalized to `and` before XML escaping to avoid Azure SSML entity parsing bugs.
Matching is case-insensitive (longest-match-first) while preserving the narration's exact casing.
Single-word ASCII rules require an uppercase initial in the narration so ordinary lowercase English
words are never tagged, and Latin inscription clauses (`fuit hic`, `fecit`, `pinxit`, `anno domini`)
are protected from mid-phrase `<lang>` or `<sub>` tags.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from .lexicon import parse_azure_directive

DEFAULT_VOICE = "en-US-Andrew:DragonHDOmniV2Neural"
DEFAULT_TEMPERATURE = 0.4
_ATTR_ENTITIES = {'"': "&quot;", "'": "&apos;"}
_STANDALONE_AMP_RE = re.compile(r"(?<!\S)&(?!\S)")

_LATIN_MARKER_RE = re.compile(r"(?<!\w)(?:fuit\s+hic|fecit|pinxit|anno\s+domini)(?!\w)", re.I)
_LATIN_TOKEN_RE = re.compile(r"[^\s,;!?—–―:()\[\]\"“”]+")
_CLAUSE_SEP_RE = re.compile(r"[,;:!?—–―]|(?<!\b[A-Z])\.(?=\s|$)")
_NAME_PARTICLES = frozenset({
    "van", "von", "de", "da", "di", "du", "la", "le", "el", "del", "der", "den", "des", "ter", "ten",
})
_LATIN_STOP_WORDS = frozenset({
    "a", "an", "the", "it", "this", "that", "these", "those",
    "he", "she", "they", "we", "you", "his", "her", "their", "its",
    "in", "on", "at", "by", "for", "with", "from", "to", "of",
    "and", "or", "but", "as", "if", "when", "where", "while", "which", "who", "whom", "whose",
    "because", "although", "though",
    "is", "are", "was", "were", "be", "been",
    "reads", "says", "wrote", "signed", "inscribed", "labeled", "labelled", "titled", "called",
    "named", "painted", "above", "below", "near", "here", "there", "latin", "reading",
    "means", "translating", "translated", "naming", "showing", "telling", "marking", "dating", "written",
})
_PROPER_OR_INITIAL_RE = re.compile(r"^[A-Z][a-zA-ZÀ-ÖØ-öø-ÿ.]*$")


def _esc_text(s: str) -> str:
    return escape(str(s))


def _esc_attr(s: str) -> str:
    return escape(str(s), _ATTR_ENTITIES)


def _normalize_text(text: str) -> str:
    return _STANDALONE_AMP_RE.sub("and", str(text or ""))


def _is_single_ascii_word(phrase: str) -> bool:
    return (" " not in phrase) and all(ord(ch) < 128 for ch in phrase)


def _strip_word_punct(tok: str) -> str:
    return tok.strip(".,;:!?\"“”‘’()[]{}")


def _clause_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    lo = 0
    for m in _CLAUSE_SEP_RE.finditer(text, 0, start):
        lo = m.end()
    hi = len(text)
    m_after = _CLAUSE_SEP_RE.search(text, end)
    if m_after is not None:
        hi = m_after.start()
    return lo, hi


def find_latin_spans(text: str) -> list[tuple[int, int]]:
    """Return merged `[start, end)` spans protecting Latin inscription clauses from `<lang>` tags.

    Detects Latin markers (`fuit hic`, `fecit`, `pinxit`, `anno domini`, case-insensitive), expands
    backward across adjacent proper-name/initial/particle tokens (up to clause start or English stop
    word), and expands forward across remaining Latin/year tokens in that clause.
    """
    s = str(text or "")
    if not s:
        return []
    raw_spans: list[tuple[int, int]] = []
    for marker in _LATIN_MARKER_RE.finditer(s):
        c_lo, c_hi = _clause_bounds(s, marker.start(), marker.end())
        span_start = marker.start()
        span_end = marker.end()

        # Backward expansion across adjacent proper-name, initial, and nobiliary particle tokens.
        before_tokens = list(_LATIN_TOKEN_RE.finditer(s, c_lo, marker.start()))
        for tok_m in reversed(before_tokens):
            tok = tok_m.group(0)
            core = _strip_word_punct(tok)
            if not core:
                break
            low = core.lower()
            if low in _LATIN_STOP_WORDS:
                break
            if low in _NAME_PARTICLES or _PROPER_OR_INITIAL_RE.fullmatch(tok):
                span_start = tok_m.start()
            else:
                break

        # Forward expansion across remaining Latin / year / proper-name tokens in the clause.
        after_tokens = list(_LATIN_TOKEN_RE.finditer(s, marker.end(), c_hi))
        for tok_m in after_tokens:
            tok = tok_m.group(0)
            core = _strip_word_punct(tok)
            if not core:
                break
            if core.lower() in _LATIN_STOP_WORDS:
                break
            span_end = tok_m.end()

        raw_spans.append((span_start, span_end))

    if not raw_spans:
        return []
    raw_spans.sort()
    merged: list[tuple[int, int]] = [raw_spans[0]]
    for a, b in raw_spans[1:]:
        pa, pb = merged[-1]
        if a <= pb:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def _overlaps_any(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    for a, b in spans:
        if start < b and end > a:
            return True
    return False


def _phrase_pattern(phrase: str) -> str:
    # Match straight or curly apostrophes interchangeably inside multi-word names
    # (e.g. "Les Demoiselles d'Avignon" vs "Les Demoiselles d’Avignon").
    parts = [re.escape(p) for p in re.split(r"['’]", phrase)]
    body = r"['’]".join(parts)
    # Allow flexible whitespace between words.
    body = re.sub(r"(?:\\\s)+", r"\\s+", body)
    return rf"(?<!\w){body}(?!\w)"


def _compile_rules(lang_rules: dict[str, str] | None) -> tuple[re.Pattern | None, dict[str, tuple[str, str, bool]]]:
    if not lang_rules:
        return None, {}
    valid: list[tuple[str, str, str]] = []
    for raw_phrase, raw_val in lang_rules.items():
        if not isinstance(raw_phrase, str):
            continue
        phrase = " ".join(raw_phrase.split()).strip()
        parsed = parse_azure_directive(raw_val)
        if not phrase or parsed is None:
            continue
        valid.append((phrase, parsed[0], parsed[1]))
    if not valid:
        return None, {}
    # Longest-match-first so e.g. "Jan van Eyck" ("plain") blocks nested "van Eyck",
    # and "Giovanni di Nicolao Arnolfini" matches before "Arnolfini".
    valid.sort(key=lambda item: (-len(item[0]), item[0]))
    lookup: dict[str, tuple[str, str, bool]] = {}
    branches: list[str] = []
    for phrase, kind, payload in valid:
        norm_key = " ".join(phrase.replace("’", "'").split()).lower()
        if norm_key in lookup:
            continue
        lookup[norm_key] = (kind, payload, _is_single_ascii_word(phrase))
        branches.append(_phrase_pattern(phrase))
    return re.compile("|".join(branches), re.IGNORECASE), lookup


def build_chunk_ssml_info(
    text: str,
    lang_rules: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
    temperature: float | None = DEFAULT_TEMPERATURE,
) -> tuple[str, bool]:
    """Return `(ssml_xml, has_tags)` for one narration chunk or chapter (`has_tags` is True if any `<lang>` or `<sub>` emitted)."""
    clean_text = _normalize_text(text)
    pattern, lookup = _compile_rules(lang_rules)
    if pattern is None:
        inner = _esc_text(clean_text)
        has_tags = False
    else:
        latin_spans = find_latin_spans(clean_text)
        pieces: list[str] = []
        pos = 0
        has_tags = False
        for m in pattern.finditer(clean_text):
            if m.start() > pos:
                pieces.append(_esc_text(clean_text[pos:m.start()]))
            matched = m.group(0)
            norm_key = " ".join(matched.replace("’", "'").split()).lower()
            entry = lookup.get(norm_key)
            if (
                entry is not None
                and entry[0] != "plain"
                and not _overlaps_any(m.start(), m.end(), latin_spans)
                and (not entry[2] or matched[:1].isupper())
            ):
                kind, payload, _ = entry
                if kind == "lang":
                    pieces.append(f'<lang xml:lang="{_esc_attr(payload)}">{_esc_text(matched)}</lang>')
                    has_tags = True
                elif kind == "sub":
                    pieces.append(f'<sub alias="{_esc_attr(payload)}">{_esc_text(matched)}</sub>')
                    has_tags = True
                else:
                    pieces.append(_esc_text(matched))
            else:
                pieces.append(_esc_text(matched))
            pos = m.end()
        if pos < len(clean_text):
            pieces.append(_esc_text(clean_text[pos:]))
        inner = "".join(pieces)

    temp_attr = f' parameters="temperature={temperature:g}"' if temperature is not None else ""
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<voice name="{_esc_attr(voice)}"{temp_attr}>{inner}</voice>'
        "</speak>"
    )
    return ssml, has_tags


def build_chunk_ssml(
    text: str,
    lang_rules: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
    temperature: float | None = DEFAULT_TEMPERATURE,
) -> str:
    """Build clean Azure Neural SSML XML for one chunk or chapter."""
    ssml, _ = build_chunk_ssml_info(text, lang_rules, voice=voice, temperature=temperature)
    return ssml
