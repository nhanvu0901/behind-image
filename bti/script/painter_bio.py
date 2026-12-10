"""Optional painter facts, cached per artist and read without network by the brief."""
from __future__ import annotations

import hashlib
import re
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

from bti.media import http
from bti.media.sources import web
from bti.picks import websettings

from .store import DocumentCorrupt, now_iso, read_object, write_json_atomic

TIMEOUT = 10.0
REQUEST_TIMEOUT = 4.0
SOURCE_CODE = "BIO"
WIKIPEDIA = "https://en.wikipedia.org"
WIKIDATA = "https://www.wikidata.org"
_OCCUPATION = re.compile(r"\b(?:painter|artist)\b", re.I)
_OTHER_TOPIC = re.compile(r"\b(?:painting|portrait|sculpture|museum|gallery|book|film|song|band|martial|makeup|tattoo)\b"
                          r"|\b(?:painter|artist)['’]s\b", re.I)
_BIO_LEAD = re.compile(r"^(.{1,240}?)\b(?:was|is) (?:an?|the)\s+([^.!?;]{1,100})", re.I)
_AFTER_ROLE = re.compile(r"\b(?:by|of|for|from|in|at|with|who|whose)\b", re.I)
_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _artist(pdir: Path) -> str | None:
    project = read_object(pdir / "project.json", "project") or {}
    artist = project.get("artist")
    return (" ".join(artist.split()) or None) if isinstance(artist, str) else None


def _identity(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _cache_path(pdir: Path, artist: str, library_root: Path | None) -> Path:
    lib = library_root if library_root is not None else pdir.resolve().parent.parent / "library"
    key = _identity(artist)
    ascii_name = unicodedata.normalize("NFKD", key).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:48].rstrip("-") or "artist"
    suffix = hashlib.sha256(key.encode()).hexdigest()[:12]
    return Path(lib) / "cache" / "painter_bio" / f"{slug}-{suffix}.json"


def _is_web_url(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"https?://[^\s/]+[^\s]*", value, re.I))


def _read_cache(path: Path) -> dict | None:
    doc = read_object(path, "library")
    if doc is None:
        return None
    paragraphs = doc.get("paragraphs")
    if not isinstance(paragraphs, list) or len(paragraphs) > 3:
        raise DocumentCorrupt("invalid painter biography cache", "library")
    for index, para in enumerate(paragraphs, 1):
        if (not isinstance(para, dict) or para.get("id") != f"BIO-{index:02d}"
                or not isinstance(para.get("text"), str) or not _is_web_url(para.get("url"))):
            raise DocumentCorrupt("invalid painter biography paragraph", "library")
    return doc


def cached(pdir: Path, *, library_root: Path | None = None, artist: str | None = None) -> dict | None:
    """The stored result (including an empty result), or None if absent or unreadable."""
    try:
        artist = artist or _artist(pdir)
        return _read_cache(_cache_path(pdir, artist, library_root)) if artist else None
    except (DocumentCorrupt, OSError):
        return None


def _remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("painter biography lookup timed out")
    return seconds


def _get_json(url: str, deadline: float) -> dict:
    doc = http.get_json(url, timeout=min(REQUEST_TIMEOUT, _remaining(deadline)), tries=1)
    if not isinstance(doc, dict):
        raise ValueError("expected a JSON object from Wikimedia")
    return doc


def _artist_role(text: str) -> bool:
    occupation = _AFTER_ROLE.split(text, maxsplit=1)[0]
    return bool(_OCCUPATION.search(occupation) and not _OTHER_TOPIC.search(occupation))


def _biographical(text: str, name: str | None = None) -> bool:
    lead = _BIO_LEAD.match(text)
    if not lead or not _artist_role(lead[2]):
        return False
    subject = _identity(lead[1])
    return name is None or bool(re.match(rf"^{re.escape(name)}(?!\w)", subject))


def _short(text: str) -> str:
    words = text.split()
    if len(words) <= 80:
        return " ".join(words)
    head = " ".join(words[:80])
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", head)
    return " ".join(sentences[:-1]) if len(sentences) > 1 else head.rstrip(",;:") + "…"


def _year(statements: list) -> tuple[str, bool] | None:
    preferred = [claim for claim in statements if claim.get("rank") == "preferred"]
    years = set()
    approximate = False
    for claim in preferred or statements:
        if claim.get("rank") == "deprecated":
            continue
        value = (claim.get("mainsnak", {}).get("datavalue") or {}).get("value") or {}
        if value.get("precision", 0) < 9:
            continue
        match = re.fullmatch(r"([+-])(\d+)-\d\d-\d\dT00:00:00Z", value.get("time", ""))
        if match and int(match[2]):
            years.add(str(int(match[2])) + (" BCE" if match[1] == "-" else ""))
            approximate |= bool(claim.get("qualifiers", {}).get("P1480"))  # sourcing circumstances, e.g. circa
    # Equally ranked conflicting years do not establish a date.
    return (next(iter(years)), approximate) if len(years) == 1 else None


def _wikidata_dates(item: str, artist: str, deadline: float) -> str:
    doc = _get_json(f"{WIKIDATA}/wiki/Special:EntityData/{item}.json", deadline)
    claims = doc.get("entities", {}).get(item, {}).get("claims", {})
    born, died = (_year(claims.get(prop, [])) for prop in ("P569", "P570"))
    return " ".join(f"Wikidata records that {artist} {event} {'around' if date[1] else 'in'} {date[0]}."
                    for event, date in (("was born", born), ("died", died)) if date)


def _wikipedia(artist: str, deadline: float, warnings: list[dict]) -> list[tuple[str, str]]:
    title = quote(artist.replace(" ", "_"), safe="")
    try:
        summary = _get_json(f"{WIKIPEDIA}/api/rest_v1/page/summary/{title}", deadline)
    except http.MediaHTTPError as error:
        if error.status == 404:
            return []
        raise
    if summary.get("type") in {"disambiguation", "no-extract"}:
        return []
    extract = summary.get("extract") or ""
    description = summary.get("description") or ""
    if not (_artist_role(description) or _biographical(" ".join(extract.split()))):
        return []
    url = (summary.get("content_urls") or {}).get("desktop", {}).get("page")
    if not _is_web_url(url):
        url = f"{WIKIPEDIA}/wiki/{title}"
    paragraphs = [(_short(line), url) for line in extract.splitlines() if line.strip()][:2]
    item = summary.get("wikibase_item")
    if isinstance(item, str) and re.fullmatch(r"Q[1-9]\d*", item):
        try:
            dates = _wikidata_dates(item, artist, deadline)
        except (http.MediaHTTPError, ValueError, AttributeError, TypeError, TimeoutError) as error:
            warnings.append({"code": "painter_bio_failed",
                             "message": f"Painter dates could not be read from Wikidata ({type(error).__name__})."})
        else:
            if dates:
                paragraphs.append((dates, f"{WIKIDATA}/wiki/{item}"))
    return paragraphs


def _web(artist: str, source: web.WebSource, deadline: float, cancel: threading.Event | None) -> list[tuple[str, str]]:
    def check_request() -> None:
        _remaining(deadline)
        if cancel is not None and cancel.is_set():
            raise InterruptedError("painter biography lookup was cancelled")

    with web.ticket():
        pages = source.search_pages(f'"{artist}" painter biography birth death worked known for', before_request=check_request)
    paragraphs = []
    seen = set()
    name = _identity(artist)
    for page in pages:
        url = page["url"]
        if not _is_web_url(url):
            continue
        snippets = page.get("snippets")
        texts = [page.get("description"), *(snippets if isinstance(snippets, list) else [])]
        for raw in texts:
            if not isinstance(raw, str):
                continue
            excerpt = " ".join(raw.split())
            if not _biographical(excerpt, name):
                continue
            text = _short(excerpt)
            if text not in seen:
                seen.add(text)
                paragraphs.append((text, url))
                if len(paragraphs) == 3:
                    return paragraphs
    return paragraphs


def lookup(pdir: Path, *, library_root: Path | None = None, deadline: float | None = None,
           web_source: web.WebSource | None = None, warnings: list[dict] | None = None,
           cancel: threading.Event | None = None) -> dict | None:
    """Look up a painter once. A service failure can be retried by a later job."""
    artist = _artist(pdir)
    if not artist:
        return None
    if deadline is None:
        deadline = time.monotonic() + TIMEOUT
    warnings = warnings if warnings is not None else []
    path = _cache_path(pdir, artist, library_root)
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(path, threading.Lock())
    if not lock.acquire(timeout=_remaining(deadline)):
        raise TimeoutError("painter biography lookup is still running")
    try:
        doc = _read_cache(path)
        if doc is not None:
            return doc
        if cancel is not None and cancel.is_set():
            return None
        paragraphs = _wikipedia(artist, deadline, warnings)
        source = "wikipedia"
        if not paragraphs and websettings.enabled():
            if cancel is not None and cancel.is_set():
                return None
            if web_source is None:
                web_source = web.WebSource(search_timeout=REQUEST_TIMEOUT)
            paragraphs = _web(artist, web_source, deadline, cancel)
            source = "you.com"
        doc = {"artist": artist, "fetched_at": now_iso(), "source": source if paragraphs else "not_found",
               "paragraphs": [{"id": f"BIO-{i:02d}", "text": text, "url": url}
                              for i, (text, url) in enumerate(paragraphs, 1)]}
        _remaining(deadline)
        write_json_atomic(path, doc, levels=3)
        return doc
    finally:
        lock.release()
