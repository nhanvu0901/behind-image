"""Collect and compare attributable reference images of a work."""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urljoin, urlsplit

from PIL import Image

from bti.media import api, http
from bti.media.errors import NotFound, RealModelsOff
from bti.media.sources import web

from . import whole

_IMAGE_ERRORS = (http.MediaHTTPError, OSError, ValueError, Image.DecompressionBombError, ImportError, NotFound)


class _OpenGraphImage(HTMLParser):
    image = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("property") == "og:image" and not self.image:
            self.image = attrs.get("content") or ""


def museum_card(page: str) -> dict | None:
    """Use the lead image of an official artwork page linked from the work item."""
    try:
        parsed = urlsplit(page)
        path = parsed.path.rstrip("/")
        if is_museum_page(page, ["metmuseum.org"]) and path.startswith("/art/collection/search/"):
            object_id = path.rsplit("/", 1)[-1]
            if object_id.isdecimal():
                candidate = api.get_source("met").fetch_meta(object_id)
                if candidate.get("thumb_url"):
                    return candidate
        with http.open_url(page, opener=web._real_open, tries=1, timeout=8) as response:
            parser = _OpenGraphImage()
            parser.feed(response.read(512_000).decode("utf-8", errors="replace"))
            image = urljoin(response.geturl(), parser.image) if parser.image else ""
        source_id = web.make_id(image, page) if image else None
    except _IMAGE_ERRORS:
        return None
    return {"source": "web", "source_id": source_id, "url": image, "page_url": page} if source_id else None


def _key(card: dict) -> str:
    source_id = unquote(str(card.get("source_id") or ""))
    return source_id.replace("_", " ") if card.get("source", "commons") != "web" else str(card.get("url") or source_id)


class References:
    def __init__(self, loader=None):
        self.loader = loader or self._preview
        self.cache = {}
        self.entries = []
        self._preferred = None

    @staticmethod
    def _preview(card):
        url = card.get("thumb_url") or card.get("url")
        if not url:
            return None
        with TemporaryDirectory(prefix="bti-main-painting-") as directory:
            path = web.fetch_image(url, Path(directory) / "preview", max_bytes=8_000_000, timeout=10)
            with Image.open(path) as image:
                if not card.get("width") or not card.get("height"):
                    card["width"], card["height"] = image.size
            return whole.features(path)

    def picture(self, card):
        key = _key(card)
        if key not in self.cache:
            try:
                self.cache[key] = self.loader(card)
            except _IMAGE_ERRORS:
                self.cache[key] = None
        return self.cache[key]

    def add(self, origin, card):
        if card and card.get("source_id") and all(_key(card) != _key(existing) for _, existing, _ in self.entries):
            picture = self.picture(card)
            if picture is not None and len(picture[1]) >= 12:
                self.entries.append((origin, card, picture))
                self._preferred = None

    def preferred(self):
        """Prefer mutually agreeing independent sources, then P18, the museum, and the article."""
        if self._preferred is not None:
            return self._preferred
        groups = []
        for i, entry in enumerate(self.entries):
            group = [entry]
            for other in self.entries[i + 1:]:
                if (other[0] not in {held[0] for held in group}
                        and all(whole.compare_features(other[2], held[2]).status == "whole" for held in group)):
                    group.append(other)
            groups.append(group)
        priority = {"wikidata": 2, "museum": 1, "wikipedia": 0}
        self._preferred = max(groups, key=lambda g: (len(g), max(priority[e[0]] for e in g)), default=[])
        return self._preferred

    def assess(self, picture, *, rank_coverage: bool = False) -> tuple[str, str, dict | None, float | None]:
        refs = self.preferred()
        if not refs or picture is None:
            return whole.UNVERIFIED, "", None, None
        compared = [(whole.compare_features(picture, ref), card) for _, card, ref in refs]
        whole_matches = [result for result, _ in compared if result.status == "whole"]
        if whole_matches:
            coverage = max(result.reference_coverage for result in whole_matches)
            if rank_coverage:
                # An agreeing reference can reveal a frame outside the painted area,
                # even when the candidate also matches a framed reference edge to edge.
                coverage = min(coverage, min(result.candidate_coverage for result in whole_matches))
            return "whole", "", None, coverage
        partials = [(result, card) for result, card in compared if result.status == "partial"]
        if partials:
            from bti.media.sources.commons import expected_size

            result, _ = max(partials, key=lambda pair: pair[0].reference_coverage)
            fallback = max((card for _, card in partials if min(expected_size(card)) >= api.MIN_SHORT_SIDE
                            and (card.get("source") != "met" or card.get("isPublicDomain"))),
                           key=lambda card: min(expected_size(card)), default=None)
            return whole.PARTIAL, result.reason, fallback, result.reference_coverage
        result, _ = max(compared, key=lambda pair: pair[0].reference_coverage)
        return whole.DIFFERENT, result.reason, None, None

    def load(self, commons, leads, facts, cancelled):
        fetch = getattr(commons, "fetch_meta", None)
        for record in facts[:1]:
            if fetch and record.get("image") and not cancelled():
                try:
                    self.add("wikidata", fetch(record["image"], thumb_width=500))
                except (http.MediaHTTPError, NotFound, RealModelsOff):
                    pass
            hosts = [museum["site"] for museum in record.get("museums", []) if museum.get("site")]
            for page in record.get("pages", []):
                if cancelled():
                    break
                if is_museum_page(page, hosts):
                    self.add("museum", museum_card(page))
                    break
        if leads and not cancelled():
            self.add("wikipedia", leads[0])


def is_museum_page(page, hosts):
    try:
        host = web.host_of(page)
    except ValueError:
        return False
    return any(host == site or host.endswith("." + site) for site in hosts)
