#!/usr/bin/env python3
"""Build local, gitignored library/painting_queue.json from next20/index.html and library/artworks.json.

Strictly metadata only: never copies copyrighted book prose.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_NEXT20 = Path("/Users/nhanvu/Desktop/Claude Render/next20/index.html")
DEFAULT_ARTWORKS = REPO_ROOT / "library" / "artworks.json"
DEFAULT_OUTPUT = REPO_ROOT / "library" / "painting_queue.json"

USER_AGENT = "BehindTheImage/1.0 (local art queue tool)"
REQUEST_DELAY_S = 0.15
MAX_429_RETRIES = 3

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
    "image_url",
    "image_source",
)

MISSING_ACTIVE_KEYS = (
    "eyck-the-arnolfini-portrait",
    "gericault-the-raft-of-the-medusa",
    "klimt-the-kiss",
    "turner-rain-steam-and-speed-the",
    "goya-the-third-of-may-1808",
)

NEW_BOOK_IDS = ("millington_muse", "wilson_artunpacked")

# Wikidata P31 (instance of) allow/reject sets for visual artworks.
ARTWORK_P31 = {
    "Q3305213",   # painting
    "Q838948",    # work of art
    "Q11060274",  # print
    "Q93184",     # drawing
    "Q15711026",  # altarpiece
    "Q79218",     # triptych
    "Q134194",    # fresco
    "Q219423",    # mural
    "Q4502142",   # visual artwork
}
REJECT_P31 = {
    "Q5",        # human / artist biography
    "Q571",      # book
    "Q7725634",  # literary work
}

ALLOWED_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
STOPWORDS = {
    "the", "and", "for", "with", "from", "van", "der", "von", "del", "della", "saint",
    "elder", "younger", "master", "painting", "attributed",
}

ALWAYS_BAD_RE = re.compile(
    r"(?:^|[\s_\-.,()\[\]/])"
    r"(?:detail|details|crop|cropped|fragment|signature|frame|framed|book|page|pages|"
    r"grave|tomb|statue|bust|stamp|coin|postcard|plaque|map|interior|exterior)"
    r"(?:$|[\s_\-.,()\[\]/])",
    re.IGNORECASE,
)
MUSEUM_RE = re.compile(r"(?:^|[\s_\-.,()\[\]/])museum(?:$|[\s_\-.,()\[\]/])", re.IGNORECASE)
SKETCH_RE = re.compile(r"(?:^|[\s_\-.,()\[\]/])(?:sketch|study)(?:$|[\s_\-.,()\[\]/])", re.IGNORECASE)
PRINT_RE = re.compile(r"(?:^|[\s_\-.,()\[\]/])(?:engraving|etching)(?:$|[\s_\-.,()\[\]/])", re.IGNORECASE)
TITLE_PRINT_RE = re.compile(r"\b(?:engraving|etching|print)\b", re.IGNORECASE)
PORTRAIT_WORD_RE = re.compile(r"\b(?:portrait|photograph|photo|self-portrait)\b", re.IGNORECASE)
MUSEUM_BONUS_RE = re.compile(
    r"\b(?:metropolitan|louvre|national gallery|prado|uffizi|rijksmuseum|hermitage|"
    r"kunsthistorisches|tate|moma|art institute|musee d'orsay|orsay|maurits?huis|"
    r"alte pinakothek|gemaldegalerie|belvedere|borghese)\b",
    re.IGNORECASE,
)

Fetcher = Callable[[str], dict[str, Any]]


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _tokens(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", _fold(text)) if len(w) >= 3 and w not in STOPWORDS]


def _artist_surname(artist: str | None) -> str:
    toks = _tokens(artist or "")
    return toks[-1] if toks else ""


def _is_bad_filename(filename: str, title: str = "", artist: str = "") -> bool:
    """Return True if a Commons filename looks like a crop, detail, book page, or artist portrait."""
    if not filename:
        return True
    name = filename.removeprefix("File:").strip()
    low = name.lower()
    if not any(low.endswith(ext) for ext in ALLOWED_IMAGE_EXTS):
        return True
    norm = _fold(name)
    title_norm = _fold(title)
    if ALWAYS_BAD_RE.search(norm):
        return True
    if SKETCH_RE.search(norm) and not SKETCH_RE.search(title_norm):
        return True
    if PRINT_RE.search(norm) and not TITLE_PRINT_RE.search(title_norm):
        return True
    # Reject likely portraits/photographs of the artist unless the title itself is a portrait.
    if artist and not PORTRAIT_WORD_RE.search(title_norm):
        surname = _artist_surname(artist)
        if surname and surname in norm:
            if re.search(rf"\b(?:portrait\s+of\s+(?:.*\b)?{re.escape(surname)}|photo(?:graph)?\s+of\s+(?:.*\b)?{re.escape(surname)}|{re.escape(surname)}\s+(?:photo(?:graph)?|portrait))\b", norm):
                return True
    return False


def _p31_ids(entity: dict[str, Any]) -> set[str]:
    claims = entity.get("claims")
    if not isinstance(claims, dict):
        return set()
    out: set[str] = set()
    for stmt in claims.get("P31") or []:
        if not isinstance(stmt, dict):
            continue
        val = ((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("id"), str):
            out.add(val["id"])
    return out


def _p18_filenames(entity: dict[str, Any]) -> list[str]:
    claims = entity.get("claims")
    if not isinstance(claims, dict):
        return []
    out: list[str] = []
    for stmt in claims.get("P18") or []:
        if not isinstance(stmt, dict):
            continue
        val = ((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
    return out


def _entity_label_desc(entity: dict[str, Any]) -> str:
    labels = entity.get("labels") or {}
    descs = entity.get("descriptions") or {}
    lbl = (labels.get("en") or {}).get("value") or ""
    dsc = (descs.get("en") or {}).get("value") or ""
    return f"{lbl} {dsc}".strip()


def _pick_wikidata_image(
    entities: dict[str, Any],
    ordered_ids: list[str],
    title: str,
    artist: str,
    *,
    require_artist_match: bool = False,
) -> str | None:
    title_toks = _tokens(title)
    artist_toks = _tokens(artist)
    surname = _artist_surname(artist)

    best_file: str | None = None
    best_score = -10**9

    for qid in ordered_ids:
        ent = entities.get(qid)
        if not isinstance(ent, dict) or ent.get("missing") is not None:
            continue
        p31 = _p31_ids(ent)
        if p31 & REJECT_P31:
            continue
        p18s = _p18_filenames(ent)
        if not p18s:
            continue
        meta_norm = _fold(_entity_label_desc(ent))
        is_artwork = bool(p31 & ARTWORK_P31)
        if not is_artwork and p31:
            # Has explicit P31 values, none of which is a visual artwork.
            continue

        title_hits = sum(1 for t in title_toks if t in meta_norm)
        artist_hits = sum(1 for a in artist_toks if a in meta_norm)
        surname_hit = bool(surname and surname in meta_norm)

        if title_toks and title_hits == 0:
            continue
        if require_artist_match and surname and not surname_hit:
            continue

        for fname in p18s:
            if _is_bad_filename(fname, title=title, artist=artist):
                continue
            score = 0
            if is_artwork:
                score += 30
            if MUSEUM_RE.search(_fold(fname)):
                score -= 5
            score += title_hits * 5
            if title_toks and title_hits == len(title_toks):
                score += 8
            score += artist_hits * 4
            if surname_hit:
                score += 6
            if "google art project" in fname.lower():
                score += 6
            if score > best_score:
                best_score = score
                best_file = fname

    return best_file


def _score_commons_page(page: dict[str, Any], title: str, artist: str, *, require_artist_match: bool = False) -> float:
    iis = page.get("imageinfo")
    if not isinstance(iis, list) or not iis or not isinstance(iis[0], dict):
        return float("-inf")
    ii = iis[0]
    mime = ii.get("mime") or ""
    if mime not in ("image/jpeg", "image/png"):
        return float("-inf")
    width = ii.get("width") or 0
    height = ii.get("height") or 0
    if width < 500 or height < 350:
        return float("-inf")

    raw_title = str(page.get("title") or "")
    fname = raw_title.removeprefix("File:").strip()
    if _is_bad_filename(fname, title=title, artist=artist):
        return float("-inf")

    fname_norm = _fold(fname)
    title_toks = _tokens(title)
    artist_toks = _tokens(artist)
    surname = _artist_surname(artist)

    title_hits = sum(1 for t in title_toks if t in fname_norm)
    if title_toks and title_hits == 0:
        return float("-inf")

    artist_hits = sum(1 for a in artist_toks if a in fname_norm)
    if require_artist_match and surname and surname not in fname_norm:
        return float("-inf")

    score = 0.0
    if MUSEUM_RE.search(fname_norm):
        score -= 10
    if "google art project" in fname_norm:
        score += 10
    if MUSEUM_BONUS_RE.search(fname_norm):
        score += 3
    score += title_hits * 4
    if title_toks and title_hits == len(title_toks):
        score += 8
    score += artist_hits * 3
    if surname and surname in fname_norm:
        score += 4
    if width >= 1500 and height >= 1000:
        score += 4
    elif width >= 1000 and height >= 700:
        score += 2
    return score


class _PoliteHttp:
    def __init__(self, delay_s: float = REQUEST_DELAY_S, sleep_fn: Callable[[float], None] = time.sleep) -> None:
        self.delay_s = delay_s
        self.sleep_fn = sleep_fn
        self._last_at = 0.0

    def get_json(self, url: str) -> dict[str, Any]:
        for attempt in range(MAX_429_RETRIES + 1):
            wait = self.delay_s - (time.monotonic() - self._last_at)
            if wait > 0:
                self.sleep_fn(wait)
            self._last_at = time.monotonic()
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data if isinstance(data, dict) else {}
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < MAX_429_RETRIES:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        backoff = float(retry_after) if retry_after else (1.5 * (2 ** attempt))
                    except ValueError:
                        backoff = 1.5 * (2 ** attempt)
                    self.sleep_fn(min(max(backoff, 0.5), 30.0))
                    continue
                raise
        return {}


def _resolve_via_wikidata(title: str, artist: str, fetcher: Fetcher) -> str | None:
    queries: list[tuple[str, bool]] = []
    if artist:
        queries.append((f"{title} {artist}".strip(), False))
    queries.append((title.strip(), bool(artist)))

    for query, require_artist in queries:
        if not query:
            continue
        url = (
            "https://www.wikidata.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "wbsearchentities",
                    "search": query,
                    "language": "en",
                    "format": "json",
                    "limit": "8",
                }
            )
        )
        data = fetcher(url)
        hits = [r["id"] for r in (data.get("search") or []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
        if not hits:
            continue
        ent_url = (
            "https://www.wikidata.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(hits),
                    "props": "claims|labels|descriptions",
                    "languages": "en",
                    "format": "json",
                }
            )
        )
        ent_data = fetcher(ent_url)
        entities = ent_data.get("entities") if isinstance(ent_data.get("entities"), dict) else {}
        found = _pick_wikidata_image(entities, hits, title, artist, require_artist_match=require_artist)
        if found:
            return found
    return None


def _resolve_via_wikipedia(title: str, artist: str, fetcher: Fetcher) -> str | None:
    queries: list[str] = []
    if artist:
        queries.append(f'"{title}" {artist}')
        queries.append(f"{title} {artist}")
    else:
        queries.append(f'"{title}"')

    title_toks = _tokens(title)
    for query in queries:
        sr_url = (
            "https://en.wikipedia.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": "6",
                    "format": "json",
                }
            )
        )
        sr_data = fetcher(sr_url)
        results = (sr_data.get("query") or {}).get("search") or []
        page_ids: list[str] = []
        for r in results:
            if not isinstance(r, dict):
                continue
            pid = r.get("pageid")
            ptitle = _fold(str(r.get("title") or ""))
            if pid is None:
                continue
            if title_toks and not any(t in ptitle for t in title_toks):
                continue
            page_ids.append(str(pid))
        if not page_ids:
            continue

        pp_url = (
            "https://en.wikipedia.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "query",
                    "prop": "pageprops",
                    "ppprop": "wikibase_item",
                    "pageids": "|".join(page_ids),
                    "format": "json",
                }
            )
        )
        pp_data = fetcher(pp_url)
        pages = (pp_data.get("query") or {}).get("pages") or {}
        qids: list[str] = []
        for pid in page_ids:
            pobj = pages.get(pid) or {}
            qid = (pobj.get("pageprops") or {}).get("wikibase_item")
            if isinstance(qid, str) and qid and qid not in qids:
                qids.append(qid)
        if not qids:
            continue

        ent_url = (
            "https://www.wikidata.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(qids),
                    "props": "claims|labels|descriptions",
                    "languages": "en",
                    "format": "json",
                }
            )
        )
        ent_data = fetcher(ent_url)
        entities = ent_data.get("entities") if isinstance(ent_data.get("entities"), dict) else {}
        found = _pick_wikidata_image(entities, qids, title, artist, require_artist_match=False)
        if found:
            return found
    return None


def _resolve_via_commons(title: str, artist: str, fetcher: Fetcher) -> str | None:
    queries: list[tuple[str, bool]] = []
    if artist:
        queries.append((f"{title} {artist}".strip(), False))
    queries.append((title.strip(), bool(artist)))

    for query, require_artist in queries:
        if not query:
            continue
        url = (
            "https://commons.wikimedia.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrnamespace": "6",
                    "gsrlimit": "12",
                    "prop": "imageinfo",
                    "iiprop": "url|mime|size",
                    "gsrsearch": query,
                }
            )
        )
        data = fetcher(url)
        pages = ((data.get("query") or {}).get("pages") or {}).values()
        best_file: str | None = None
        best_score = float("-inf")
        for page in pages:
            if not isinstance(page, dict):
                continue
            score = _score_commons_page(page, title, artist, require_artist_match=require_artist)
            if score > best_score:
                best_score = score
                best_file = str(page.get("title") or "").removeprefix("File:").strip()
        if best_file and best_score >= 0:
            return best_file
    return None


def resolve_painting_image(
    title: str,
    artist: str | None = None,
    *,
    fetcher: Fetcher | None = None,
) -> tuple[str | None, str | None]:
    """Resolve (commons_filename, source) via 3 tiers: Wikidata P18 -> English Wikipedia -> Commons search."""
    t = (title or "").strip()
    a = (artist or "").strip()
    if not t:
        return None, None
    get_json = fetcher or _PoliteHttp().get_json

    for tier_name, tier_fn in (
        ("wikidata", _resolve_via_wikidata),
        ("wikipedia", _resolve_via_wikipedia),
        ("commons", _resolve_via_commons),
    ):
        try:
            fname = tier_fn(t, a, get_json)
        except Exception:  # noqa: BLE001
            fname = None
        if fname:
            return fname, tier_name
    return None, None


def load_existing_media(path: Path | str | None) -> dict[str, dict[str, str]]:
    """Load existing verified file / image_url / image_source values keyed by item key."""
    if not path:
        return {}
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw_items = doc.get("items") if isinstance(doc, dict) else None
    if not isinstance(raw_items, list):
        return {}
    saved: dict[str, dict[str, str]] = {}
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not isinstance(key, str) or not key:
            continue
        rec: dict[str, str] = {}
        for field in ("file", "image_url", "image_source"):
            val = entry.get(field)
            if isinstance(val, str) and val.strip():
                rec[field] = val.strip()
        if rec:
            saved[key] = rec
    return saved


def apply_existing_media(items: list[dict[str, Any]], saved: dict[str, dict[str, str]]) -> int:
    """Preserve already-verified file/image_url values without overwriting them."""
    preserved = 0
    for item in items:
        key = item.get("key")
        if not isinstance(key, str) or key not in saved:
            continue
        rec = saved[key]
        changed = False
        if "file" in rec:
            item["file"] = rec["file"]
            changed = True
        if "image_url" in rec:
            item["image_url"] = rec["image_url"]
            changed = True
        if "image_source" in rec and not item.get("image_source"):
            item["image_source"] = rec["image_source"]
        if changed:
            preserved += 1
    return preserved


def resolve_missing_images(
    items: list[dict[str, Any]],
    *,
    force: bool = False,
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Resolve full-painting Commons filenames for items lacking both file and image_url (or all if force=True)."""
    get_json = fetcher or _PoliteHttp().get_json
    stats: dict[str, Any] = {
        "skipped": 0,
        "wikidata": 0,
        "wikipedia": 0,
        "commons": 0,
        "unresolved": [],
    }
    for item in items:
        has_media = bool(str(item.get("file") or "").strip() or str(item.get("image_url") or "").strip())
        if has_media and not force:
            stats["skipped"] += 1
            continue
        title = str(item.get("title") or "").strip()
        artist = str(item.get("artist") or "").strip()
        fname, source = resolve_painting_image(title, artist, fetcher=get_json)
        if fname and source:
            item["file"] = fname
            item["image_source"] = source
            stats[source] += 1
        else:
            stats["unresolved"].append(item.get("key") or title or "(unknown)")
    return stats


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
    existing_path: Path | str | None = None,
    *,
    force_resolve: bool = False,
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

    if existing_path and not force_resolve:
        saved = load_existing_media(existing_path)
        apply_existing_media(items, saved)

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
    parser.add_argument(
        "--existing",
        type=Path,
        default=None,
        help="Existing queue JSON to preserve verified file/image_url values from (defaults to --output if it exists)",
    )
    parser.add_argument(
        "--resolve-images",
        action="store_true",
        help="Resolve full-painting Wikimedia Commons filenames for items lacking file and image_url",
    )
    parser.add_argument(
        "--force-resolve",
        action="store_true",
        help="Re-resolve images for all items even if file or image_url already exists",
    )
    args = parser.parse_args(argv)

    existing_path = args.existing if args.existing is not None else (args.output if args.output.is_file() else None)
    doc = build_queue(
        next20_path=args.next20,
        artworks_path=args.artworks,
        existing_path=existing_path,
        force_resolve=args.force_resolve,
    )

    if args.resolve_images or args.force_resolve:
        stats = resolve_missing_images(doc["items"], force=args.force_resolve)
        print(
            "Image resolution summary: "
            f"wikidata={stats['wikidata']} "
            f"wikipedia={stats['wikipedia']} "
            f"commons={stats['commons']} "
            f"skipped={stats['skipped']} "
            f"unresolved={len(stats['unresolved'])}"
        )
        if stats["unresolved"]:
            print("Unresolved items:")
            for label in stats["unresolved"]:
                print(f"  - {label}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(doc['items'])} items to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
