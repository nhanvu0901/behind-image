"""Shared cross-project pronunciation lexicon (`config/pronounce_lexicon.json`).

Used by `azure_omni_vc` with an English-first pronunciation policy:
  - `"plain"`: leave in native English documentary voice (blocks shorter nested `<lang>` rules
    and inherited project `"lang:..."` entries).
  - `"lang:<bcp47>"`: emit `<lang xml:lang="...">` for rare/hard foreign names & titles.
    Normalizes 2-letter language codes (`fr`, `it`, `nl`, ...) and BCP-47 locales (`fr-FR`, ...).
  - `"sub:<alias>"`: emit `<sub alias="...">` (manual override only, never auto-generated).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LEXICON_PATH = REPO_ROOT / "config" / "pronounce_lexicon.json"

LANG_TO_BCP47: dict[str, str] = {
    "fr": "fr-FR",
    "it": "it-IT",
    "nl": "nl-NL",
    "de": "de-DE",
    "es": "es-ES",
    "ja": "ja-JP",
    "pt": "pt-PT",
}

MAX_SUB_ALIAS_LEN = 120
_LANG_DIRECTIVE_RE = re.compile(r"^lang:([a-zA-Z]{2})(?:[-_]([a-zA-Z0-9]{2,4}))?$")


def _norm_key(phrase: str) -> str:
    return " ".join(phrase.replace("’", "'").split()).lower()


def parse_lang_locale(value: str | None) -> str | None:
    """Parse `'lang:fr'` or `'lang:fr-FR'` into a canonical BCP-47 locale (e.g. `'fr-FR'`), or None.

    2-letter codes are mapped through `LANG_TO_BCP47`. Explicit BCP-47 codes are normalized to
    `xx-YY` (or `xx-Yyyy`) casing.
    """
    if not isinstance(value, str):
        return None
    m = _LANG_DIRECTIVE_RE.fullmatch(value.strip())
    if not m:
        return None
    lang = m.group(1).lower()
    region = m.group(2)
    if region:
        norm_region = region.upper() if len(region) == 2 else region.title()
        return f"{lang}-{norm_region}"
    return LANG_TO_BCP47.get(lang)


def parse_azure_directive(value: str | None) -> tuple[str, str] | None:
    """Parse an Azure pronunciation directive into `(kind, payload)`, or `None`.

    Supported forms:
      - `"plain"` (case-insensitive) -> `("plain", "")`
      - `"lang:<code/bcp47>"` -> `("lang", locale)`
      - `"sub:<alias>"` (non-empty, <= 120 chars, no `<` or `>`) -> `("sub", alias)`
    Anything else (e.g. Chatterbox ASCII respellings) returns `None`.
    """
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    low = s.lower()
    if low == "plain":
        return ("plain", "")
    if low.startswith("lang:"):
        locale = parse_lang_locale(s)
        return ("lang", locale) if locale is not None else None
    if low.startswith("sub:"):
        alias = s[4:].strip()
        if not alias or len(alias) > MAX_SUB_ALIAS_LEN or "<" in alias or ">" in alias:
            return None
        return ("sub", alias)
    return None


def _format_directive(kind: str, payload: str) -> str:
    if kind == "plain":
        return "plain"
    if kind == "lang":
        return f"lang:{payload}"
    if kind == "sub":
        return f"sub:{payload}"
    raise ValueError(f"unknown directive kind: {kind!r}")


def is_lang_directive(value: str | None) -> bool:
    """True when `value` starts with `'lang:'` (even if malformed/unknown locale)."""
    return isinstance(value, str) and value.strip().lower().startswith("lang:")


def load_lexicon(path: Path | None = None) -> dict[str, str]:
    """Load the shared pronunciation lexicon; returns `{}` if missing or unreadable."""
    p = Path(path) if path is not None else LEXICON_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in data.items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
    }


def shared_plain_keys(path: Path | None = None) -> set[str]:
    """Return normalized lowercase phrases marked `'plain'` in the shared lexicon."""
    out: set[str] = set()
    for raw_k, raw_v in load_lexicon(path).items():
        if parse_azure_directive(raw_v) == ("plain", ""):
            norm = _norm_key(raw_k)
            if norm:
                out.add(norm)
    return out


def azure_lang_table(project_table: dict[str, str] | None = None, lexicon_path: Path | None = None) -> dict[str, str]:
    """Merge shared lexicon + project `pronounce.json`, keeping valid Azure directives.

    Merge precedence (case-insensitive, curly-apostrophe normalized):
      1. Start with all valid directives (`plain`, `lang:<locale>`, `sub:<alias>`) from the shared lexicon.
      2. Merge valid directives from `project_table`:
         - Shared `"plain"` BLOCKS an inherited project `"lang:..."` entry.
         - Explicit project `"sub:..."` overrides shared `"plain"` or `"lang:..."`.
         - Explicit project `"plain"` overrides shared `"lang:..."`.
         - Project `"lang:..."` overrides shared `"lang:..."` when the key is NOT shared `"plain"`.
      Chatterbox ASCII respellings (e.g. `"Broozh"`, `"Deh-lohb"`) are ignored.
    """
    merged: dict[str, str] = {}
    key_by_lower: dict[str, str] = {}
    shared_plain: set[str] = set()

    def _put(phrase: str, low: str, value: str) -> None:
        prev = key_by_lower.get(low)
        if prev is not None and prev != phrase:
            merged.pop(prev, None)
        merged[phrase] = value
        key_by_lower[low] = phrase

    for raw_k, raw_v in load_lexicon(lexicon_path).items():
        phrase = " ".join(raw_k.split()).strip()
        parsed = parse_azure_directive(raw_v)
        if not phrase or parsed is None:
            continue
        low = _norm_key(phrase)
        kind, payload = parsed
        if kind == "plain":
            shared_plain.add(low)
        _put(phrase, low, _format_directive(kind, payload))

    if isinstance(project_table, dict):
        for raw_k, raw_v in project_table.items():
            if not isinstance(raw_k, str) or not isinstance(raw_v, str):
                continue
            phrase = " ".join(raw_k.split()).strip()
            parsed = parse_azure_directive(raw_v)
            if not phrase or parsed is None:
                continue
            low = _norm_key(phrase)
            kind, payload = parsed
            if low in shared_plain and kind == "lang":
                continue
            _put(phrase, low, _format_directive(kind, payload))

    return merged
