"""The video's effective kind, shared by the state, prompts and checks."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

LABELS = {
    "reading": "Đọc tranh",
    "case": "Vụ việc quanh tác phẩm",
    "event": "Sự kiện trong tranh",
    "life": "Cuộc đời họa sĩ",
    "making": "Quá trình sáng tác",
    "idea": "Ý tưởng nghệ thuật",
}
TABLE = Path(__file__).resolve().parents[2] / "config" / "artwork_kinds.json"


@lru_cache(maxsize=1)
def classifications() -> dict:
    return {row["key"]: row for row in json.loads(TABLE.read_text(encoding="utf-8"))}


def _research_kind(key) -> str | None:
    """The kind an accepted web research gave the painting (library/research/index.json, brief 2), read live (no restart)."""
    if not isinstance(key, str):
        return None
    try:
        from bti.library.research import store
        e = store.index().get(key)
    except (ImportError, OSError, ValueError):
        return None
    k = e.get("kind") if isinstance(e, dict) else None
    return k if k in LABELS else None


def setting(project: dict) -> dict:
    key = project.get("artwork_key")
    row = classifications().get(key) if isinstance(key, str) else None
    override = project.get("kind")
    if isinstance(override, str) and override in LABELS:
        value, source = override, "owner"
    elif row:
        value, source = row["kind"], "library"
    elif _research_kind(key):
        value, source = _research_kind(key), "research"
    else:
        value, source = "reading", "default"
    second = row["second"] if row else None
    return {"value": value, "label": LABELS[value], "source": source, "second": second if second != value else None,
            "shares": dict(row["shares"]) if row else {}}
