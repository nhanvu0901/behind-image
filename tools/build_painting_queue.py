#!/usr/bin/env python3
"""Build local, gitignored library/painting_queue.json from next20/index.html and library/artworks.json.

Strictly metadata only: never copies copyrighted book prose.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_NEXT20 = Path("/Users/nhanvu/Desktop/Claude Render/next20/index.html")
DEFAULT_ARTWORKS = REPO_ROOT / "library" / "artworks.json"
DEFAULT_OUTPUT = REPO_ROOT / "library" / "painting_queue.json"

NEXT20_FIELDS = (
    "title",
    "artist",
    "year",
    "key",
    "group",
    "status",
    "isNew",
    "queue",
    "yt",
    "about",
    "hook",
    "note",
    "file",
)

MISSING_ACTIVE_KEYS = (
    "eyck-the-arnolfini-portrait",
    "gericault-the-raft-of-the-medusa",
    "klimt-the-kiss",
    "turner-rain-steam-and-speed-the",
    "goya-the-third-of-may-1808",
)

NEW_BOOK_IDS = ("millington_muse", "wilson_artunpacked")


def _strip_js_comments_and_extract_array(html: str) -> str:
    """Locate `const D = [ ... ];` and strip JS comments/trailing commas safely outside strings."""
    m = re.search(r"\bconst\s+D\s*=\s*\[", html)
    if not m:
        raise ValueError("Could not find `const D = [...]` in next20 HTML")
    start = m.end() - 1
    n = len(html)

    # First pass: collect the balanced array literal while stripping comments outside strings.
    out: list[str] = []
    i = start
    depth = 0
    in_str = False
    str_ch = ""
    while i < n:
        ch = html[i]
        nxt = html[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == str_ch:
                in_str = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = True
            str_ch = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and html[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (html[i] == "*" and html[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            out.append(ch)
            if depth == 0:
                break
            i += 1
            continue
        out.append(ch)
        i += 1

    if depth != 0:
        raise ValueError("Unbalanced array literal for `const D = [...]`")

    cleaned = "".join(out)

    # Second pass: drop trailing commas before `]` or `}` outside strings.
    final: list[str] = []
    j = 0
    m_len = len(cleaned)
    in_str = False
    str_ch = ""
    while j < m_len:
        ch = cleaned[j]
        if in_str:
            final.append(ch)
            if ch == "\\" and j + 1 < m_len:
                final.append(cleaned[j + 1])
                j += 2
                continue
            if ch == str_ch:
                in_str = False
            j += 1
            continue
        if ch in ('"', "'"):
            in_str = True
            str_ch = ch
            final.append(ch)
            j += 1
            continue
        if ch == ",":
            k = j + 1
            while k < m_len and cleaned[k] in " \t\r\n":
                k += 1
            if k < m_len and cleaned[k] in ("]", "}"):
                j += 1
                continue
        final.append(ch)
        j += 1

    return "".join(final)


def parse_next20_html(path: Path | str) -> list[dict[str, Any]]:
    """Parse curated painting entries from next20/index.html. Returns [] if the file does not exist."""
    p = Path(path)
    if not p.is_file():
        return []
    html = p.read_text(encoding="utf-8")
    raw = _strip_js_comments_and_extract_array(html)
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("Expected `const D` to be a JSON array")
    items: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        item = {k: entry[k] for k in NEXT20_FIELDS if k in entry}
        items.append(item)
    return items


def _book_prefixes(works: Any) -> list[str]:
    if not isinstance(works, list):
        return []
    out: set[str] = set()
    for w in works:
        if isinstance(w, str) and "/" in w:
            out.add(w.split("/", 1)[0])
    return sorted(out)


def _metadata_entry(key: str, entry: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "title": entry.get("title") or key,
        "artist": entry.get("artist"),
        "year": entry.get("year"),
        "key": key,
        "books": _book_prefixes(entry.get("works")),
        **extra,
    }


def _alias_keys(key: str, entry: dict[str, Any]) -> set[str]:
    keys = {key}
    aliases = entry.get("aliases")
    if isinstance(aliases, list):
        for a in aliases:
            if isinstance(a, str) and a:
                keys.add(a)
    return keys


def build_queue(
    next20_path: Path | str | None = DEFAULT_NEXT20,
    artworks_path: Path | str | None = DEFAULT_ARTWORKS,
) -> dict[str, Any]:
    """Combine next20 entries with metadata-only enrichments from artworks.json."""
    items: list[dict[str, Any]] = []
    if next20_path:
        items.extend(parse_next20_html(next20_path))

    artworks: dict[str, Any] = {}
    if artworks_path:
        ap = Path(artworks_path)
        if ap.is_file():
            loaded = json.loads(ap.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                artworks = loaded

    alias_to_canonical: dict[str, str] = {}
    for k, entry in artworks.items():
        if not isinstance(k, str) or not isinstance(entry, dict):
            continue
        alias_to_canonical[k] = k
        for a in entry.get("aliases") or []:
            if isinstance(a, str) and a and a not in alias_to_canonical:
                alias_to_canonical[a] = k

    seen_keys: set[str] = set()
    for it in items:
        raw_key = it.get("key")
        if isinstance(raw_key, str) and raw_key:
            seen_keys.add(raw_key)
            can = alias_to_canonical.get(raw_key)
            if can:
                seen_keys.add(can)
                entry = artworks.get(can)
                if isinstance(entry, dict):
                    seen_keys.update(_alias_keys(can, entry))

    def already_seen(art_key: str, entry: dict[str, Any]) -> bool:
        keys = _alias_keys(art_key, entry)
        return bool(seen_keys & keys)

    def mark_seen(art_key: str, entry: dict[str, Any]) -> None:
        seen_keys.update(_alias_keys(art_key, entry))

    for art_key in MISSING_ACTIVE_KEYS:
        entry = artworks.get(art_key)
        if not isinstance(entry, dict) or already_seen(art_key, entry):
            continue
        items.append(_metadata_entry(art_key, entry, group="active", status="active"))
        mark_seen(art_key, entry)

    new_book_candidates: list[tuple[str, str, dict[str, Any], list[str]]] = []
    for art_key, entry in artworks.items():
        if not isinstance(art_key, str) or not isinstance(entry, dict):
            continue
        matched_books = sorted({b for b in _book_prefixes(entry.get("works")) if b in NEW_BOOK_IDS})
        if not matched_books or already_seen(art_key, entry):
            continue
        sort_title = str(entry.get("title") or art_key).lower()
        new_book_candidates.append((sort_title, art_key, entry, matched_books))

    new_book_candidates.sort(key=lambda row: (row[0], row[1]))
    for _sort_title, art_key, entry, matched_books in new_book_candidates:
        if already_seen(art_key, entry):
            continue
        items.append(
            _metadata_entry(
                art_key,
                entry,
                group="new_books",
                status="new_book",
                new_book=True,
                books=matched_books,
            )
        )
        mark_seen(art_key, entry)

    return {
        "schema": "bti.painting_queue/1",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build local library/painting_queue.json (gitignored).")
    parser.add_argument("--next20", type=Path, default=DEFAULT_NEXT20, help="Path to next20/index.html")
    parser.add_argument("--artworks", type=Path, default=DEFAULT_ARTWORKS, help="Path to library/artworks.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON path")
    args = parser.parse_args(argv)

    doc = build_queue(next20_path=args.next20, artworks_path=args.artworks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(doc['items'])} items to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
