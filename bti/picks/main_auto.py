"""Find a whole-work reproduction using the project's identity and free Wikimedia sources."""
from __future__ import annotations

import math
import re
from urllib.parse import unquote

from bti.library.catalogue import norm, title_norm
from bti.media import api, http
from bti.media.sources.commons import expected_size

from . import context, doc, service
from .errors import PicksError

ACTION = "main_auto"
LABEL = "Tự chọn ảnh tranh chính"
NOT_FOUND = "main_asset_not_found"
CHOOSE_MAIN = "Choose the main painting on the page, then run again."

_PARTIAL = re.compile(
    r"\b(?:details?|crop|cropped|cropping|fragments?|close[ -]?ups?|cutouts?|sections?|"
    r"(?:left|right|central|center|centre|middle|side|outer|inner|single) (?:wing|panel)|"
    r"(?:panel|wing) (?:[0-9]+|[ivx]+|one|two|three)|"
    r"copy|copies|replica|facsimile|after|workshop of|school of|version by|"
    r"reproduction (?:of another work|after)|detailansicht|ausschnitt|"
    r"detalle|detalhe|dettaglio|particolare|fragmento)\b"
)


def _contains(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def _ratio(record: dict) -> float | None:
    dimensions = record.get("dimensions")
    if not isinstance(dimensions, dict):
        return None
    try:
        width, height = float(dimensions["width"]), float(dimensions["height"])
    except (KeyError, TypeError, ValueError):
        return None
    return width / height if min(width, height) > 0 and math.isfinite(width + height) else None


def _match(card: dict, identity: dict) -> int:
    """Return the strength of the title match after excluding parts and derivative works."""
    title = title_norm(identity["title"])
    artist = norm(identity["artist"])
    displayed = title_norm(card.get("title"))
    filename = norm(re.sub(r"\.[^.]+$", "", unquote(card["source_id"]).removeprefix("File:")))
    article = title_norm(card.get("page_title"))
    titles = (displayed, filename, article)
    # A work may itself have one of these words in its title. Check what the
    # source adds to the known title, including suffixes hidden by ObjectName.
    if any(_PARTIAL.search(f" {text} ".replace(f" {title} ", " ")) for text in titles):
        return 0
    if not any(_contains(text, title) for text in titles):
        return 0

    author = norm(card.get("author"))
    snippet = norm(card.get("snippet")) if article == title else ""
    if artist:
        surname = artist.split()[-1]
        full_match = any(_contains(text, artist) for text in (author, filename, displayed, snippet))
        short_match = author in (surname, "") and _contains(filename, surname)
        if not (full_match or short_match):
            return 0
    elif title not in titles:
        return 0

    return 2 if title in titles else 1


def _best(cards: list[dict], identity: dict, ratio: float | None) -> dict | None:
    ranked = []
    years = set(re.findall(r"\b\d{4}\b", identity["year"]))
    for card in cards:
        if card.get("kind") != "image" or not card.get("source_id"):
            continue
        match = _match(card, identity)
        w, h = expected_size(card)
        if not match or not min(w, h):
            continue
        if ratio and not 1 / 1.2 <= (w / h) / ratio <= 1.2:
            continue
        dates = set(re.findall(r"\b\d{4}\b", card.get("date") or ""))
        long_side = max(w, h)
        ranked.append(((match, long_side >= 3000, long_side, w * h,
                        max(card["width"], card["height"]), bool(years & dates)), card))
    return max(ranked, key=lambda row: row[0])[1] if ranked else None


def select(pdir, actor: str, cancelled) -> dict | None:
    picks = doc.load_or_new(pdir)
    if picks["main_asset"]:
        return {"asset_key": picks["main_asset"]}
    identity = context.identity(pdir)
    title = identity["title"]
    if not title_norm(title):
        raise _not_found()
    project, dossier = context.project_json(pdir), context.dossier(pdir)
    ratio = next((r for record in (dossier.get("identity") or {}, project.get("identity") or {}, project)
                  if (r := _ratio(record)) is not None), None)
    subject = " ".join(identity[key] for key in ("title", "artist") if identity[key])
    dated = " ".join(filter(None, (subject, identity["year"])))
    commons, wikipedia = api.get_source("commons"), api.get_source("wikipedia")
    errors = []
    candidates = []
    searches = [lambda: commons.search(dated, limit=24), lambda: wikipedia.search_leads(subject)]
    for search in searches:
        if cancelled():
            return None
        try:
            found = search()
        except http.MediaHTTPError as exc:
            errors.append(exc)
            continue
        candidates.extend(found)
    if ratio is None:
        lead = next((card for card in candidates if card.get("wikidata_id") and _match(card, identity) and
                     title_norm(card.get("page_title")) == title_norm(title)), None)
        if lead and not cancelled():
            try:
                ratio = wikipedia.work_aspect(lead["wikidata_id"])
            except http.MediaHTTPError:
                pass  # Dimensions are optional. The file metadata is already available.
    if cancelled():
        return None
    chosen = _best(candidates, identity, ratio)
    if chosen is None and dated != subject and not cancelled():
        # Search indexes may omit the date or give a different date range.
        try:
            chosen = _best(commons.search(subject, limit=24), identity, ratio)
        except http.MediaHTTPError:
            pass
    if cancelled():
        return None
    if chosen is None:
        if len(errors) == len(searches):
            raise service._translate(errors[0])
        raise _not_found()
    source_id = chosen["source_id"]
    match = "khớp tác phẩm và tác giả" if identity["artist"] else "khớp tên tác phẩm"
    note = f"{source_id} — {match}, ảnh toàn cảnh {chosen['width']} × {chosen['height']} px"
    if ratio:
        note += ", tỷ lệ phù hợp với kích thước tác phẩm"
    return service.import_asset(pdir, "commons", source_id, as_main=True, actor=actor,
                                note=note[:2000], base_rev=doc.revision(picks))


def _not_found() -> PicksError:
    return PicksError(422, "No Wikimedia image matches the whole painting.", NOT_FOUND,
                      fix=CHOOSE_MAIN, retry="after_fix")
