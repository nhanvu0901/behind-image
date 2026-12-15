"""Find a whole-work reproduction using the project's identity and free Wikimedia sources."""
from __future__ import annotations

import logging
import math
import re
from pathlib import Path
from urllib.parse import unquote

from bti.library.catalogue import ARTICLES, NAME_PARTICLES, norm, title_norm
from bti.media import api, http
from bti.media.errors import RealModelsOff
from bti.media.sources.commons import expected_size

from . import context, doc, service, websettings, whole, wholework
from .errors import PicksError
from .references import References, is_museum_page
from .whole import compare_whole as compare_whole

ACTION = "main_auto"
LABEL = "Tự chọn ảnh tranh chính"
log = logging.getLogger(__name__)
NOT_FOUND = "main_asset_not_found"
CHOOSE_MAIN = "Choose the main painting on the page, then run again."
RATIO_TOLERANCE = wholework.RATIO_TOLERANCE
# Allow small measurement and reproduction differences, but reject the observed 8% drift.
WIKIDATA_TOLERANCE = 1.05
COVERAGE_PREFERENCE = 0.02
MIN_NAME_CHARS = 4                  # a shorter name of the work matches too much
MAX_LEADS = 3                       # Wikidata items looked at for other names
MAX_NAME_SEARCHES = 2               # Commons searches with other names
WEB_MAX = 4                         # paid web searches of one run of this job (also never more than auto_web_search_max)
REFERENCE_HOSTS = ("wikipedia.org", "wikimedia.org", "artsandculture.google.com", "wga.hu")
MIN_WEB_SHORT_SIDE = api.MIN_SHORT_SIDE   # px: a picture found on the web must not be what the import would flag "small" (1200)
PAGE_TEXT_CHARS = 20000
_MUSEUM = re.compile(r"\b(?:museum|museo|mus[eé]e|museu|gallery|galleria|galerie|galer[ií]a|kunsthalle|collection|rijksmuseum|louvre|prado|"
                     r"hermitage|uffizi|pinacoteca|gem[aä]ldegalerie)\b", re.I)

# Fold articles, prepositions, conjunctions and saints' honorifics across the
# languages requested from Wikidata. The remaining words must match as tokens.
_TITLE_STOP_WORDS = ARTICLES | set("""
    am an auf aus bei das dem den der des die ein eine im in mit und vom von zu zum zur
    al alla alle aux avec dans d de dei del dell della delle di do dos du en et
    gli i la las lo los na no o os par per pour sur un una uno y
    and at by for from of on or to with
    s san sancta sanctus sankta sankt santa sainte saint sainct sant santo sint st ste
""".split())
_NUMBERED_PART = re.compile(r"\b(?:part|panel|episode) (?:\d+|[ivx]+|one|two|three|four|five)\b")

_PARTIAL = wholework.PARTIAL      # kept under its old name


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


def _names(identity: dict) -> list[str]:
    """The normalised names a match may use: the project's title first, then the other names the work is known by."""
    out = []
    for name in [identity["title"], *(identity.get("names") or [])]:
        n = title_norm(name)
        if len(n) >= MIN_NAME_CHARS and n not in out:
            out.append(n)
    return out


def _judge(card: dict, identity: dict, *, linked_reference: bool = False) -> tuple[int, str]:
    """The strength of the title match (0 when none) after excluding parts and derivative works, and why a card fails."""
    artist = norm(identity["artist"])
    displayed = title_norm(card.get("title"))
    filename = norm(re.sub(r"\.[^.]+$", "", unquote(card["source_id"]).removeprefix("File:")))
    article = title_norm(card.get("page_title"))
    titles = (displayed, filename, article)
    names = _names(identity)
    named = [name for name in names if any(_contains(text, name) for text in titles)]
    if not named and not linked_reference:
        return 0, "no known name of the work in its title"
    title = named[0] if named else ""
    # A work may itself have one of these words in its title. Check what the
    # source adds to the known title, including suffixes hidden by ObjectName.
    hit = next((w for text in titles if (w := wholework.partial_word(text, title))), None)
    if hit:
        return 0, f"a part or a copy of the work ({hit})"

    author = norm(card.get("author"))
    snippet = norm(card.get("snippet")) if article in names else ""
    # The linked source supplies attribution when the file has none.
    if artist and (author or not linked_reference):
        surname = artist.split()[-1]
        full_match = any(_contains(text, artist) for text in (author, filename, displayed, snippet))
        short_match = author in (surname, "") and _contains(filename, surname)
        if not (full_match or short_match):
            return 0, "the artist is not named"
    elif not artist and not linked_reference and not any(text in names for text in titles):
        return 0, "no artist known and the title is not exactly a name of the work"

    return (2 if any(text in names for text in titles) else 1), ""


def _match(card: dict, identity: dict) -> int:
    """Return the strength of the title match after excluding parts and derivative works."""
    return _judge(card, identity)[0]


def _shape_ok(w: int, h: int, ratio: float | None, tolerance=RATIO_TOLERANCE) -> bool:
    return wholework.shape(w, h, ratio, tolerance) != wholework.OFF


def _candidate_size(card: dict) -> tuple[int, int]:
    if card.get("source") in ("met", "web"):
        return int(card.get("width") or 0), int(card.get("height") or 0)
    return expected_size(card)


def _best(cards: list[dict], identity: dict, ratio: float | None, misses: list | None = None, check=None, tolerance=None,
          *, verified: bool = False, references=()) -> dict | None:
    """The best card of the work. Without `check` (the free search has no project and no reference pictures) every card stands as it
    is and the shape is judged by the default tolerance."""
    misses = [] if misses is None else misses
    check = check or (lambda card: (card, None))
    tolerance = tolerance or (lambda: RATIO_TOLERANCE)
    ranked = []
    years = set(re.findall(r"\b\d{4}\b", identity["year"]))
    for card, reference in [(card, True) for card in references] + [(card, False) for card in cards]:
        if card.get("kind") != "image" or not card.get("source_id"):
            continue
        match, why = _judge(card, identity, linked_reference=reference)
        w, h = _candidate_size(card) if reference else expected_size(card)
        if match and not min(w, h):
            why = "its size is not known"
        if why:
            misses.append({"card": _label(card), "why": why, "near": bool(match)})
            continue
        dates = set(re.findall(r"\b\d{4}\b", card.get("date") or ""))
        long_side = max(w, h)
        ranked.append(((match, long_side >= 3000, long_side, w * h,
                        max(card["width"], card["height"]), bool(years & dates)), card, (w, h)))
    chosen, _ = _choose_ranked(ranked, check, ratio, misses, tolerance, verified=verified)
    return chosen


def _choose_ranked(ranked, check, ratio, misses, tolerance, *, verified=False):
    """Use resolution among verified whole images within two points of the best coverage."""
    def order(row):
        if not verified:
            return row[0]
        w, h = row[2]
        long_side = max(w, h)
        return long_side >= 3000, long_side, w * h

    fallback = None, None
    accepted = []
    for _, card, (w, h) in sorted(ranked, key=order, reverse=True):
        chosen, coverage = check(card)
        if chosen is None:
            continue
        if chosen is not card:
            if fallback[0] is None:
                fallback = chosen, _candidate_size(chosen)
            continue
        if not _shape_ok(w, h, ratio, tolerance()):
            misses.append({"card": _label(card), "why": f"its shape ({w} × {h} px) differs from the work's", "near": True})
            continue
        if coverage is None or (not accepted and coverage >= 1 - COVERAGE_PREFERENCE):
            return card, (w, h)
        accepted.append((card, (w, h), coverage))
    if not accepted:
        return fallback
    best_coverage = max(row[2] for row in accepted)
    card, size, _ = next(row for row in accepted if row[2] + COVERAGE_PREFERENCE + 1e-9 >= best_coverage)
    return card, size


def _label(card: dict) -> str:
    if card.get("source") == "web":
        return str(card.get("page_url") or card.get("url") or card.get("source_id"))[:120]
    return str(card.get("source_id") or card.get("title"))[:120]


# ---------------------------------------------------------------------------------------------------------------- other names of the work
def dossier_names(dossier: dict) -> list[str]:
    """The titles the books give the work (the dossier's identity, its title variants, each source's own title)."""
    out = []
    ident = dossier.get("identity") if isinstance(dossier.get("identity"), dict) else {}
    values = [ident.get("title")]
    values += [v.get("value") for v in ((dossier.get("variants") or {}).get("title") or []) if isinstance(v, dict)]
    values += [s.get("title") for s in dossier.get("sources") or [] if isinstance(s, dict)]
    for value in values:
        if isinstance(value, str) and value.strip() and value.strip() not in out:
            out.append(value.strip())
    return out


def dossier_museums(dossier: dict) -> list[str]:
    """Museums the books name on the work's label (the `meta` lines of each source's outline: medium, size, museum)."""
    out = []
    for source in dossier.get("sources") or []:
        meta = ((source or {}).get("outline") or {}).get("meta") if isinstance(source, dict) else None
        for line in meta or []:
            text = line.get("text") if isinstance(line, dict) else line
            for part in re.split(r"[;,\n]", str(text or "")):
                part = " ".join(part.split()).strip(" .")
                if _MUSEUM.search(part) and len(part) <= 80 and part not in out:
                    out.append(part)
    return out[:3]


def _creator_tokens(name: str) -> list[str]:
    return [token for token in norm(name).split() if token not in NAME_PARTICLES]


def _lead_facts(wikipedia, candidates: list[dict], identity: dict, trail: dict, cancelled) -> list[dict]:
    """Wikidata facts of the works behind the articles the search found, when their creator is the project's artist."""
    out = []
    artist = _creator_tokens(identity["artist"])
    if not artist:
        trail["searches"].append("The project's artist is unknown")
        return out
    items = list(dict.fromkeys(card["wikidata_id"] for card in candidates if card.get("wikidata_id")))[:MAX_LEADS]
    work_facts = getattr(wikipedia, "work_facts", None)
    for item in items:
        if cancelled() or work_facts is None:
            break
        try:
            facts = work_facts(item)
        except http.MediaHTTPError as exc:
            trail["searches"].append(f"Wikidata {item}: failed ({exc})")
            continue
        if not facts:
            trail["searches"].append(f"Wikidata {item}: no work with a known creator")
            continue
        creators = [_creator_tokens(c) for c in facts.get("creators") or []]
        if artist not in creators:
            trail["searches"].append(f"Wikidata {item}: another artist ({', '.join(facts.get('creators') or [])})")
            continue
        trail["searches"].append(f"Wikidata {item}: {len(facts.get('names') or [])} names")
        out.append({**facts, "item": item})
    return out


def _title_words(name: str) -> set[str]:
    return set(name.split()) - _TITLE_STOP_WORDS


def _work_item(facts: list[dict], identity: dict, names: list[str], trail: dict) -> dict | None:
    """A unique strongest match among the works with a verified creator."""
    years = [int(year) for year in re.findall(r"(?<!\d)\d{3,4}(?!\d)", identity["year"])]
    words = [_title_words(name) for name in names]
    ranked = []
    for record in facts:
        if record.get("painting_series"):
            trail["searches"].append(f"Wikidata {record['item']}: a series does not identify a single reference painting")
            continue
        item_names = [title_norm(name) for name in record.get("names") or []]
        ranges = record.get("year_ranges") or []
        year_match = bool(years) and any(start <= max(years) and min(years) <= end for start, end in ranges)
        contradicts = bool(years and ranges and not year_match)
        exact = any(name in names for name in item_names)
        item_words = [_title_words(name) for name in item_names]
        matching = [wanted for wanted in words if wanted and any(wanted <= found for found in item_words)]
        if not exact and not matching:
            continue
        part = _NUMBERED_PART.search(item_names[0])
        if part and not any(_contains(name, part[0]) for name in names):
            trail["searches"].append(f"Wikidata {record['item']}: the item names a part the book title does not identify")
            continue
        if exact:
            ranked.append(((2, int(year_match) - int(contradicts)), record, "equal name"))
            continue
        if contradicts:
            trail["searches"].append(f"Wikidata {record['item']}: title words match but the years contradict")
            continue
        if not year_match and not any(len(wanted) >= 2 for wanted in matching):
            trail["searches"].append(f"Wikidata {record['item']}: one title word needs a matching year")
            continue
        ranked.append(((1, year_match), record, "same artist and title words"))

    if not ranked:
        trail["link"] = "No Wikidata item had enough matching creator, title and date evidence"
        return None
    rank = max(row[0] for row in ranked)
    best = [(record, reason) for strength, record, reason in ranked if strength == rank]
    if len(best) != 1:
        choices = ", ".join(record["item"] for record, _ in best)
        trail["link"] = f"Wikidata link ambiguous: {choices} match equally well"
        return None
    record, reason = best[0]
    trail["link"] = f"Wikidata {record['item']}: linked by {reason}"
    return record


def _work_references(commons, wikipedia, leads, identity, dossier, trail, cancelled, load_preview=None):
    identity["names"] = dossier_names(dossier)
    names = _names(identity)
    facts = _lead_facts(wikipedia, leads, identity, trail, cancelled)
    work = _work_item(facts, identity, names, trail)
    item = work["item"] if work else None
    if work:
        named_work = {**identity, "names": [*identity["names"], *(work.get("names") or [])]}
        viable_leads = [card for card in leads if card.get("wikidata_id") == item
                        and _judge(card, named_work, linked_reference=True)[0]]
    else:
        # An exact, attributed article can supply an image without Wikidata.
        # Skip articles tied to an item whose evidence did not identify the work.
        has_facts = hasattr(wikipedia, "work_facts")
        viable_leads = [card for card in leads if (not card.get("wikidata_id") or not has_facts)
                        and title_norm(card.get("page_title")) in names and _match(card, identity)]
        if viable_leads and not has_facts:
            item = viable_leads[0].get("wikidata_id")
            if item:
                trail["link"] = f"Wikidata {item}: linked by equal name of the attributed Wikipedia article"
    refs = References(load_preview)
    refs.load(commons, viable_leads, [work] if work else [], cancelled)
    trail["searches"].append(trail["link"])
    if not refs.entries:
        if work or viable_leads:
            reason = "the matched sources had no image or its preview could not be compared"
        elif not leads:
            reason = "Wikipedia supplied no lead images"
        else:
            reason = "no Wikipedia lead independently matched the work"
        trail["reference_missing"] = f"No reference image: {reason}"
        trail["searches"].append(trail["reference_missing"])
    return refs, [work] if work else [], item


def select(pdir, actor: str, cancelled, *, web=None, probe=None, load_preview=None) -> dict | None:
    """Find the whole work and import it as the main painting (one logged batch). Free sources first (Commons with the dated title, Wikipedia's lead
    images; then the other names Wikidata and the books give the work, and Commons with the artist and the museum that holds it); then, only while
    the owner's switch `auto_web_search` is on, at most `WEB_MAX` web searches (museum and reference sites first, then the whole web). `web` and
    `probe` are seams for the tests (the web source and the size check of a web picture), and `load_preview` can supply local evidence."""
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
    trail: dict = {"names": [title], "searches": [], "misses": [], "museums": [], "sites": []}
    errors = []
    leads = []
    candidates: list[dict] = []
    searches = [("Commons", dated, lambda: commons.search(dated, limit=24)),
                ("Wikipedia", subject, lambda: wikipedia.search_leads(subject))]
    for where, query, search in searches:
        if cancelled():
            return None
        try:
            found = search()
        except http.MediaHTTPError as exc:
            errors.append(exc)
            trail["searches"].append(f"{where} '{query}': failed ({exc})")
            continue
        trail["searches"].append(f"{where} '{query}': {len(found)} pictures")
        candidates.extend(found)
        if where == "Wikipedia":
            leads = found
    refs, facts, item = _work_references(commons, wikipedia, leads, identity, dossier, trail, cancelled, load_preview)
    wiki_ratio = None
    if item and not cancelled() and hasattr(wikipedia, "work_aspect"):
        try:
            wiki_ratio = wikipedia.work_aspect(item)
        except http.MediaHTTPError:
            pass
    ratio = wiki_ratio or ratio
    reference_cards = []
    if facts and refs.entries:
        identity["names"].extend(facts[0].get("names") or [])
        for _, card, _ in refs.entries:
            if cancelled():
                return None
            source = card.get("source")
            if source == "met" and not card.get("isPublicDomain"):
                continue
            if source == "met":
                w, h = (probe or default_probe)(pdir, card)
                card = {**card, "width": w, "height": h}
            if min(_candidate_size(card)) >= api.MIN_SHORT_SIDE:
                reference_cards.append({"kind": "image", **card})

    def tolerance():
        return WIKIDATA_TOLERANCE if wiki_ratio and not refs.entries else RATIO_TOLERANCE

    def check(card):
        if cancelled():
            return None, None
        if not refs.entries:
            return card, None
        status, reason, fallback, coverage = refs.assess(refs.picture(card), rank_coverage=True)
        if status == "whole":
            return card, coverage
        trail["misses"].append({"card": _label(card), "near": True, "coverage": coverage,
                                "source": card.get("source") or "commons",
                                "why": reason or "its picture could not be read for comparison with the reference"})
        return (None if facts else fallback), None

    def best(cards):
        return _best(cards, identity, ratio, trail["misses"], check, tolerance,
                     verified=bool(refs.entries), references=reference_cards)

    chosen = best(candidates)
    if chosen is None and dated != subject and not cancelled():
        # Search indexes may omit the date or give a different date range.
        try:
            found = commons.search(subject, limit=24)
            trail["searches"].append(f"Commons '{subject}': {len(found)} pictures")
            candidates.extend(found)
            chosen = best(found)
        except http.MediaHTTPError as exc:
            trail["searches"].append(f"Commons '{subject}': failed ({exc})")
    if chosen is None and len(errors) < len(searches) and not cancelled():
        chosen = _other_names(commons, candidates, identity, dossier, facts, trail, cancelled, best)
    if cancelled():
        return None
    via_web = None
    if chosen is None and websettings.enabled():
        via_web = _web(pdir, web, probe, identity, ratio, trail, cancelled, refs, check, tolerance)
        if cancelled():
            return None
        chosen = via_web["card"] if via_web else None
    if chosen is None:
        if len(errors) == len(searches) and not trail.get("web_searches"):
            raise service._translate(errors[0])
        trail["reference_large_enough"] = any(
            min(_candidate_size(card)) >= api.MIN_SHORT_SIDE for _, card, _ in refs.preferred()
        )
        raise _not_found(trail)
    source_id = chosen["source_id"]
    match = "khớp tác phẩm và tác giả" if identity["artist"] else "khớp tên tác phẩm"
    if via_web:
        w, h = via_web["size"]
        page = chosen.get("page_url") or chosen.get("article_url") or ""
        note = f"Tìm trên web (trang {page}): {source_id.split(' ')[0]} — {match}, ảnh toàn cảnh {w} × {h} px"
    else:
        note = f"{source_id} — {match}, ảnh toàn cảnh {chosen['width']} × {chosen['height']} px"
    if ratio:
        note += ", tỷ lệ phù hợp với kích thước tác phẩm"
    note += f". {trail['link']}."
    if not refs.entries:
        note += f" Chưa xác minh bằng ảnh tham chiếu. {trail['reference_missing']}."
    return service.import_asset(pdir, chosen.get("source") or "commons", source_id, as_main=True, actor=actor,
                                note=note[:2000], base_rev=doc.revision(picks),
                                whole_check=lambda _: "whole" if refs.entries else whole.UNVERIFIED)


def _other_names(commons, candidates: list[dict], identity: dict, dossier: dict, facts, trail: dict, cancelled, best) -> dict | None:
    """The second free try: the names Wikidata and the books give the work (on the pictures already found, then one Commons search for each new
    name), then Commons with the artist and the museum that holds the work. Sets `identity["names"]` and fills the trail."""
    known = {title_norm(identity["title"])}
    extra = []
    for name in dossier_names(dossier) + [n for f in facts for n in f.get("names") or []]:
        n = title_norm(name)
        if len(n) >= MIN_NAME_CHARS and n not in known:
            known.add(n)
            extra.append(name)
    identity["names"] = extra
    trail["names"] += extra
    trail["museums"] = list(dict.fromkeys([m["name"] for f in facts for m in f.get("museums") or [] if m.get("name")] + dossier_museums(dossier)))
    trail["sites"] = list(dict.fromkeys(m["site"] for f in facts for m in f.get("museums") or [] if m.get("site")))
    chosen = best(candidates) if extra else None
    queries = [" ".join(filter(None, (name, identity["artist"]))) for name in extra[:MAX_NAME_SEARCHES]]
    if trail["museums"] and identity["artist"]:
        queries.append(f"{identity['artist']} {trail['museums'][0]}")
    for query in queries:
        if chosen is not None or cancelled():
            break
        try:
            found = commons.search(query, limit=24)
        except http.MediaHTTPError as exc:
            trail["searches"].append(f"Commons '{query}': failed ({exc})")
            continue
        trail["searches"].append(f"Commons '{query}': {len(found)} pictures")
        candidates.extend(found)
        chosen = best(found)
    return chosen


def find_free(identity: dict, cancelled=lambda: False, *, ratio: float | None = None) -> dict:
    """The free part of `select` without a project: Commons with the dated title, Wikipedia's lead images, Commons without the date, then the
    other names Wikidata gives the work. Every picture passes the same whole-work tests (`wholework`: no word of a part or a copy, the work's
    shape when its size is known). Used by the web research of a painting (pass 0). -> {"card": the best card or None, "ratio": the work's
    width / height when it became known, "trail": what was searched and the near misses}. Raises nothing for a failed search (it is in the trail)."""
    identity = {"title": str(identity.get("title") or ""), "artist": str(identity.get("artist") or ""), "year": str(identity.get("year") or ""),
                "names": list(identity.get("names") or [])}
    trail: dict = {"names": [identity["title"]], "searches": [], "misses": [], "museums": [], "sites": []}
    if not title_norm(identity["title"]):
        return {"card": None, "ratio": ratio, "trail": trail}
    subject = " ".join(identity[key] for key in ("title", "artist") if identity[key])
    dated = " ".join(filter(None, (subject, identity["year"])))
    commons, wikipedia = api.get_source("commons"), api.get_source("wikipedia")
    candidates: list[dict] = []
    for where, query, search in (("Commons", dated, lambda: commons.search(dated, limit=24)),
                                 ("Wikipedia", subject, lambda: wikipedia.search_leads(subject))):
        if cancelled():
            return {"card": None, "ratio": ratio, "trail": trail}
        try:
            found = search()
        except http.MediaHTTPError as exc:
            trail["searches"].append(f"{where} '{query}': failed ({exc})")
            continue
        trail["searches"].append(f"{where} '{query}': {len(found)} pictures")
        candidates.extend(found)
    if ratio is None:
        lead = next((card for card in candidates if card.get("wikidata_id") and _match(card, identity) and
                     title_norm(card.get("page_title")) == title_norm(identity["title"])), None)
        if lead and not cancelled():
            try:
                ratio = wikipedia.work_aspect(lead["wikidata_id"])
            except http.MediaHTTPError:
                pass
    chosen = _best(candidates, identity, ratio)
    if chosen is None and dated != subject and not cancelled():
        try:
            found = commons.search(subject, limit=24)
            trail["searches"].append(f"Commons '{subject}': {len(found)} pictures")
            candidates.extend(found)
            chosen = _best(found, identity, ratio)
        except http.MediaHTTPError as exc:
            trail["searches"].append(f"Commons '{subject}': failed ({exc})")
    if chosen is None and not cancelled():
        chosen = _other_names(commons, wikipedia, candidates, identity, {}, ratio, trail, cancelled)
    if chosen is None:
        _best(candidates, identity, ratio, trail["misses"])
    return {"card": chosen, "ratio": ratio, "trail": trail}


# ---------------------------------------------------------------------------------------------------------------- the web (paid, switch on)
def _page_texts(payload: dict) -> dict[str, str]:
    """Page address -> the normalised words of the page (title, description, snippets, markdown), for the artist test of a web picture."""
    out = {}
    rows = (payload.get("results") or {}).get("web") if isinstance(payload.get("results"), dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("url"):
            continue
        contents = row.get("contents") if isinstance(row.get("contents"), dict) else {}
        parts = [row.get("title"), row.get("description"), " ".join(map(str, row.get("snippets") or [])),
                 str(contents.get("markdown") or "")[:PAGE_TEXT_CHARS]]
        out[str(row["url"])] = norm(" ".join(str(p or "") for p in parts))
    return out


def _web_card_judge(card: dict, identity: dict, page_text: str) -> tuple[int, str]:
    """The tests of `_judge` for a picture of some web page: a name of the work in the page's title or the picture's words, no word of a part or
    a copy beside it, and the artist named on the page."""
    names = _names(identity)
    texts = (title_norm(card.get("page_title")), title_norm(card.get("title")), title_norm(card.get("snippet")))
    named = [name for name in names if any(_contains(text, name) for text in texts)]
    if not named:
        return 0, "no known name of the work on the page"
    hit = next((w for text in texts[:2] if (w := wholework.partial_word(text, named[0]))), None)
    if hit:
        return 0, f"a part or a copy of the work ({hit})"
    artist = norm(identity["artist"])
    if artist and not (_contains(page_text, artist) or _contains(page_text, artist.split()[-1])):
        return 0, "the artist is not named on the page"
    return 1, ""


def default_probe(pdir, card: dict) -> tuple[int, int]:
    """The real size of a web picture: download it into the project's cache, read its size, delete it. (0, 0) when it cannot be had."""
    from bti.media.imageinfo import image_size
    from bti.media.sources import web as webmod
    folder = Path(pdir) / "cache" / "main_auto"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "probe.raw"
    got = None
    try:
        got = webmod.fetch_image(str(card.get("url") or ""), dest)
        w, h = image_size(got)
        return int(w or 0), int(h or 0)
    except Exception:       # noqa: BLE001 - a picture that cannot be had is simply not a candidate
        return 0, 0
    finally:
        for f in {dest, got} - {None}:
            Path(f).unlink(missing_ok=True)


def _web(pdir, web, probe, identity: dict, ratio, trail: dict, cancelled, refs, check, tolerance) -> dict | None:
    """At most `WEB_MAX` web searches (never more than the run's `auto_web_search_max`): each name of the work, first on the museum's site and the
    reference sites, then on the whole web. -> {"card", "size"} for the first picture that passes every test, else None."""
    from bti.media.sources import web as webmod
    web = web or api.get_source("web")
    probe = probe or default_probe
    cap = min(WEB_MAX, websettings.max_searches())
    hosts = tuple(dict.fromkeys([*(trail.get("sites") or []), *REFERENCE_HOSTS]))
    names = trail["names"][:2]
    plan = []
    for name in names:
        query = " ".join(filter(None, (name, identity["artist"])))
        plan += [(query, hosts), (query, ())]
    trail["web_searches"] = 0
    for query, domains in plan:
        if trail["web_searches"] >= cap or cancelled():
            break
        where = "museum and reference sites" if domains else "the whole web"
        try:
            with webmod.ticket():
                payload = web.search_payload(query, domains=domains)
                trail["web_searches"] += 1
                cards = web.candidates_from(payload, limit=24)
        except (webmod.WebError, RealModelsOff) as exc:
            trail["searches"].append(f"web '{query}' ({where}): refused ({getattr(exc, 'code', type(exc).__name__)})")
            break
        except http.MediaHTTPError as exc:
            trail["web_searches"] += 1
            trail["searches"].append(f"web '{query}' ({where}): failed ({exc})")
            continue
        trail["searches"].append(f"web '{query}' ({where}): {len(cards)} pictures")
        texts = _page_texts(payload)
        ranked = []
        for card in cards:
            page = str(card.get("page_url") or "")
            if cancelled():
                return None
            if (card.get("source") == "web" and is_museum_page(page, trail["sites"])
                    and _web_card_judge(card, identity, texts.get(page, ""))[0]):
                refs.add("museum", card)
                if any(origin == "museum" for origin, _, _ in refs.entries):
                    break
        for card in cards:
            if cancelled():
                return None
            if card.get("kind", "image") != "image" or not card.get("source_id"):
                continue
            if card.get("source") == "web":
                match, why = _web_card_judge(card, identity, texts.get(str(card.get("page_url")), ""))
                size = probe(pdir, card) if match else (0, 0)
            else:
                match, why = _judge(card, identity)
                size = _candidate_size(card) if refs.entries else expected_size(card)
            w, h = size
            if match and not min(w, h):
                why = "its size could not be read"
            elif match and min(w, h) < MIN_WEB_SHORT_SIDE:
                why = f"too small ({w} × {h} px, under {MIN_WEB_SHORT_SIDE} px on its short side)"
            if why:
                trail["misses"].append({"card": _label(card), "why": why, "near": bool(match)})
                continue
            ranked.append(((match, card.get("source") != "web", min(w, h)), card, (w, h)))
        chosen, size = _choose_ranked(ranked, check, ratio, trail["misses"], tolerance, verified=bool(refs.entries))
        if chosen:
            return {"card": chosen, "size": size}
    return None


def _not_found(trail: dict | None = None) -> PicksError:
    detail = "No Wikimedia image matches the whole painting."
    if trail:
        misses = sorted((trail.get("misses") or []), key=lambda m: not m["near"])
        summary = [trail[key] for key in ("link", "reference_missing") if trail.get(key)]
        searches = [entry for entry in trail.get("searches") or [] if entry not in summary]
        parts = [f"Names tried: {', '.join(trail.get('names') or [])}.", *(f"{entry}." for entry in summary),
                 f"Searched: {'; '.join(searches)}."]
        if trail.get("museums"):
            parts.append(f"Museum: {', '.join(trail['museums'])}.")
        if not websettings.enabled():
            parts.append("The web search is off.")
        detail = "No image of the whole painting was found. "
        contenders = [miss for miss in misses if miss["near"]]
        if contenders and not trail.get("reference_large_enough") and all(miss.get("coverage") is not None for miss in contenders):
            best = max(contenders, key=lambda miss: miss["coverage"])
            detail += ("All matching candidates show only part of the painting. No reference is large enough to import. "
                       f"The closest candidate, {best['card']}, covers {best['coverage']:.1%} of the reference. ")
            detail += ("Use picks.main_set if you want to select it manually. " if best["source"] == "commons"
                       else "You can select a reproduction manually on the picks page. ")
            misses = [best, *misses]
        near = "; ".join(list(dict.fromkeys(f"{m['card']}: {m['why']}" for m in misses))[:6])
        if near:
            parts.append(f"Nearest candidates: {near}.")
        detail += " ".join(parts)
    return PicksError(422, detail[:3000], NOT_FOUND, fix=CHOOSE_MAIN, retry="after_fix")


# ---------------------------------------------------------------------------------------------------------------- picks.main_set
_UPLOAD = re.compile(r"^/wikipedia/commons/(?:thumb/)?[0-9a-f]/[0-9a-f]{2}/([^/]+)(?:/[^/]*)?$")


def commons_file(text: str) -> str | None:
    """`File:<name>` from what the owner pastes: a Commons file name (with or without `File:`), its Commons or Wikipedia page
    (`…/wiki/File:<name>`), or its address on upload.wikimedia.org (also a thumbnail's). None when it is none of these."""
    from urllib.parse import urlsplit
    text = " ".join(str(text or "").split())
    if not text:
        return None
    if text.lower().startswith(("https://", "http://")):
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
        path = unquote(parts.path)
        if host == "upload.wikimedia.org":
            m = _UPLOAD.match(path)
            name = m.group(1) if m else None
        elif host == "commons.wikimedia.org" or host.endswith(".wikipedia.org") or host == "commons.m.wikimedia.org":
            m = re.match(r"^/wiki/(?:File|Image|Tập_tin):(.+)$", path, re.I)
            name = m.group(1) if m else None
        else:
            return None
    else:
        name = re.sub(r"^(?:file|image):", "", text, flags=re.I)
    if not name:
        return None
    name = name.replace("_", " ").strip()
    if not re.search(r"\.(?:jpe?g|png|tiff?|webp)$", name, re.I) or "/" in name or "|" in name:
        return None
    return "File:" + name


def set_main(pdir, text: str, actor: str = "human") -> dict:
    """picks.main_set: import a Commons file (named, or by its address) as the main painting, in one logged batch. Replaces the main painting
    when there is one (the old picture stays in the picks)."""
    source_id = commons_file(text)
    if source_id is None:
        raise PicksError(422, "Give a Wikimedia Commons file: its name (File:….jpg), its page or its address on upload.wikimedia.org.",
                         "invalid_field", field="file")
    picks = doc.load_or_new(pdir)
    def verify(asset):
        identity = context.identity(pdir)
        if not _names(identity):
            log.warning("No reference image for the manually chosen main painting: the work has no usable name.")
            return whole.UNVERIFIED
        commons, wikipedia = api.get_source("commons"), api.get_source("wikipedia")
        subject = " ".join(identity[key] for key in ("title", "artist") if identity[key])
        try:
            leads = wikipedia.search_leads(subject)
            trail = {"searches": []}
            refs, _, _ = _work_references(commons, wikipedia, leads, identity, context.dossier(pdir), trail, lambda: False)
            if not refs.entries:
                log.warning("Could not verify the manually chosen main painting. %s. %s.", trail["link"], trail["reference_missing"])
                return whole.UNVERIFIED
            status = refs.assess(whole.features(Path(pdir) / asset["file"]))[0]
            log.info("Main painting reference: %s.", trail["link"])
            return status
        except Exception as exc:  # The owner can still save the image when its comparison fails.
            log.warning("Could not verify the manually chosen main painting (%s).", type(exc).__name__)
        return whole.UNVERIFIED

    return service.import_asset(pdir, "commons", source_id, as_main=True, actor=actor,
                                note=f"{source_id} — đặt làm tranh chính theo yêu cầu", base_rev=doc.revision(picks),
                                whole_check=verify)
