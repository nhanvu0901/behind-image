"""Shared cross-project pronunciation lexicon (`config/pronounce_lexicon.json`).

Maps verified foreign names and titles to either Chatterbox Multilingual v3 native-language directives
(`"lang:fr"`, `"lang:it"`, ...) or ASCII English phonetic respellings.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from bti.fsio import atomic_replace

from . import speak

REPO_ROOT = Path(__file__).resolve().parents[2]
LEXICON_PATH = REPO_ROOT / "config" / "pronounce_lexicon.json"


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


def match_in_text(text: str, lexicon: dict[str, str]) -> dict[str, str]:
    """Return only the lexicon entries that actually appear in `text`."""
    if not (text or "").strip() or not lexicon:
        return {}
    from . import pronounce

    candidates: list[tuple[str, str, tuple[str, ...]]] = []
    max_n = 0
    for k, v in lexicon.items():
        parsed = speak._table_run_key(k.split())
        if parsed is None:
            continue
        key_tokens = parsed[0]
        if not key_tokens:
            continue
        max_n = max(max_n, len(key_tokens))
        candidates.append((k, v, key_tokens))
    if not candidates:
        return {}
    present = pronounce._spoken_tokens_runs(text, max_n)
    out: dict[str, str] = {}
    for k, v, key_tokens in candidates:
        stripped = tuple(w[:-1] if len(w) > 1 and w.endswith("'") else w for w in key_tokens)
        if key_tokens in present or stripped in present:
            out[k] = v
    return out


def merge_into_lexicon(new_entries: dict[str, str], path: Path | None = None) -> int:
    """Atomically add newly discovered validated `lang:<code>` entries without overwriting existing ones.

    Safe on read-only or unavailable paths (returns `0` on `OSError`).
    """
    if not new_entries:
        return 0
    p = Path(path) if path is not None else LEXICON_PATH
    existing = load_lexicon(p)
    existing_lower = {" ".join(k.lower().split()) for k in existing}
    merged = dict(existing)
    added = 0
    for k, v in new_entries.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        key = " ".join(k.split()).strip(" \t\r\n.,;:!?\"“”‘’()[]{}")
        if not key or " ".join(key.lower().split()) in existing_lower:
            continue
        lang = speak.parse_lang_directive(v)
        if lang is None:
            continue
        merged[key] = f"lang:{lang}"
        existing_lower.add(" ".join(key.lower().split()))
        added += 1
    if not added:
        return 0
    tmp_path: Path | None = None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".part", dir=str(p.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        atomic_replace(tmp_path, p)
        tmp_path = None
        return added
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return 0
