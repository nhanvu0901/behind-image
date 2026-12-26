"""Shared cross-project foreign-language lexicon (`config/pronounce_lexicon.json`).

Used by `azure_omni_vc` to emit clean Azure Neural SSML `<lang xml:lang="...">` tags for foreign
names and titles. Normalizes 2-letter language codes (`fr`, `it`, `nl`, ...) and BCP-47 locales
(`fr-FR`, `it-IT`, ...) into canonical BCP-47 tags.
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

_LANG_DIRECTIVE_RE = re.compile(r"^lang:([a-zA-Z]{2})(?:[-_]([a-zA-Z0-9]{2,4}))?$")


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


def azure_lang_table(project_table: dict[str, str] | None = None, lexicon_path: Path | None = None) -> dict[str, str]:
    """Merge shared lexicon + project `pronounce.json`, keeping ONLY valid `lang:<locale>` rules.

    Project `lang:` entries override lexicon `lang:` entries (case-insensitive phrase match).
    Plain-ASCII fake-English respellings (e.g. `"Broozh"`, `"Deh-lohb"`) are ignored so Azure
    `DragonHDOmni V2` pronounces the real spelling natively.
    """
    merged: dict[str, str] = {}
    key_by_lower: dict[str, str] = {}
    for source in (load_lexicon(lexicon_path), project_table or {}):
        if not isinstance(source, dict):
            continue
        for raw_k, raw_v in source.items():
            if not isinstance(raw_k, str) or not isinstance(raw_v, str):
                continue
            phrase = " ".join(raw_k.split()).strip()
            locale = parse_lang_locale(raw_v)
            if not phrase or locale is None:
                continue
            low = phrase.lower()
            prev = key_by_lower.get(low)
            if prev is not None and prev != phrase:
                merged.pop(prev, None)
            merged[phrase] = f"lang:{locale}"
            key_by_lower[low] = phrase
    return merged
