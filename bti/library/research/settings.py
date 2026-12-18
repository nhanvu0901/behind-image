"""The research job's settings: `config/research.json` (money, counts, sizes) and `config/research_sites.json` (sites)."""
from __future__ import annotations

import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[3] / "config"

DEFAULTS = {
    "stop_on_nudity": False, "parallel": 3,
    "budget_usd": 0.20, "cap_usd": 1.00, "max_searches": 12, "max_extracts": 10, "max_research": 1,
    "prices_usd": {"index_search": 0.008, "extract": 0.001, "deep_research": 0.10},
    "search_count": 6, "crawl_timeout": 20, "gate_searches": 2, "page_searches": 4, "page_extracts": 8,
    "min_words": 2500, "max_words": 4000, "min_picture_words": 1500, "small_picture_px": 2000,
    "page_chars": 60000, "session_minutes": {"look": 15, "write": 40, "check": 30},
}


def _read(name: str) -> dict:
    try:
        data = json.loads((CONFIG / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def settings() -> dict:
    """DEFAULTS overlaid with `config/research.json` (a wrong value keeps the default)."""
    out = json.loads(json.dumps(DEFAULTS))
    for key, value in _read("research.json").items():
        if key.startswith("_") or key not in DEFAULTS:
            continue
        default = DEFAULTS[key]
        if isinstance(default, dict) and isinstance(value, dict):
            out[key].update({k: v for k, v in value.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0})
        elif isinstance(default, bool) and isinstance(value, bool):
            out[key] = value
        elif type(default) in (int, float) and isinstance(value, (int, float)) and not isinstance(value, bool) and value >= (1 if key == "parallel" else 0):
            out[key] = type(default)(value) if isinstance(default, float) else int(value)
    return out


def _hosts(values) -> list[str]:
    out = []
    for v in values if isinstance(values, list) else []:
        h = str(v).strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
        if h and "/" not in h and " " not in h and h not in out:
            out.append(h)
    return out


def sites() -> dict:
    """{"boost": [...], "exclude": [...]} from `config/research_sites.json`."""
    data = _read("research_sites.json")
    return {"boost": _hosts(data.get("boost")), "exclude": _hosts(data.get("exclude"))}


def blocked() -> tuple[str, ...]:
    """Hosts never read by the research job: the picture search's blocked hosts and this job's exclude list."""
    from bti.media.sources import web
    return web.blocked_hosts(sites()["exclude"])
