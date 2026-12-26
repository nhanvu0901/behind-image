import json
import sys
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import build_painting_queue as bpq  # noqa: E402


def test_parse_next20_html_strips_comments_and_trailing_commas(tmp_path):
    html = """<!doctype html>
<html><script>
const D = [
  // Curated entry with a URL-like double slash inside a string
  {
    "title": "Sample Painting",
    "artist": "Artist One",
    "year": "1500",
    "key": "eyck-the-arnolfini-portrait",
    "group": "queue",
    "status": "queued",
    "isNew": false,
    "queue": 1,
    "yt": "https://example.com//watch?v=1",
    "about": "Short summary",
    "hook": "Opening hook",
    "note": "Internal note",
    "file": "Sample_File.jpg",
    "image_url": "https://example.org/sample.jpg",
    "extra_ignored": "drop me",
  },
  /* block comment */
  {
    "title": "Alias Entry",
    "key": "klimt-kiss-old",
    "group": "active",
    "status": "active",
  },
];
</script></html>
"""
    p = tmp_path / "index.html"
    p.write_text(html, encoding="utf-8")

    items = bpq.parse_next20_html(p)
    assert len(items) == 2
    assert items[0]["yt"] == "https://example.com//watch?v=1"
    assert items[0]["queue"] == 1
    assert items[0]["image_url"] == "https://example.org/sample.jpg"
    assert "extra_ignored" not in items[0]
    assert items[1]["key"] == "klimt-kiss-old"


def test_build_queue_adds_missing_active_and_new_books_without_duplicates(tmp_path):
    html = """<script>
const D = [
  // Already present by canonical key
  { "title": "The Arnolfini Portrait", "key": "eyck-the-arnolfini-portrait", "group": "active", "status": "active" },
  // Already present by alias key
  { "title": "The Kiss", "key": "klimt-kiss-old", "group": "active", "status": "active" },
];
</script>"""
    n20 = tmp_path / "next20.html"
    n20.write_text(html, encoding="utf-8")

    artworks = {
        "eyck-the-arnolfini-portrait": {
            "title": "The Arnolfini Portrait",
            "artist": "Jan van Eyck",
            "year": "1434",
            "works": ["payne_gae/002", "millington_muse/001"],
        },
        "klimt-the-kiss": {
            "title": "The Kiss",
            "artist": "Gustav Klimt",
            "year": "1907-08",
            "works": ["hodge_aid/050", "wilson_artunpacked/003"],
            "aliases": ["klimt-kiss-old"],
        },
        "gericault-the-raft-of-the-medusa": {
            "title": "The Raft of the Medusa",
            "artist": "Théodore Géricault",
            "year": "1818-19",
            "works": ["payne_gae/010"],
            "secret_prose": "MUST NOT COPY",
        },
        "muse-only-work": {
            "title": "Muse Only Work",
            "artist": "Painter M",
            "year": "1888",
            "works": ["millington_muse/009"],
            "body": "MUST NOT COPY",
        },
        "both-new-books": {
            "title": "Both Books Work",
            "artist": "Painter B",
            "year": "1901",
            "works": ["wilson_artunpacked/004", "millington_muse/012", "payne_gae/099"],
        },
        "unrelated-old-book": {
            "title": "Old Book Work",
            "artist": "Painter O",
            "year": "1600",
            "works": ["payne_gae/020"],
        },
    }
    ap = tmp_path / "artworks.json"
    ap.write_text(json.dumps(artworks), encoding="utf-8")

    out = tmp_path / "nested" / "painting_queue.json"
    rc = bpq.main(["--next20", str(n20), "--artworks", str(ap), "--output", str(out)])
    assert rc == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema"] == "bti.painting_queue/1"
    assert doc["generated_at"].endswith("Z")

    keys = [it["key"] for it in doc["items"]]
    assert keys == [
        "eyck-the-arnolfini-portrait",
        "klimt-kiss-old",
        "gericault-the-raft-of-the-medusa",
        "both-new-books",
        "muse-only-work",
    ]
    assert "eyck-the-arnolfini-portrait" in keys and keys.count("eyck-the-arnolfini-portrait") == 1
    assert "klimt-the-kiss" not in keys

    by_key = {it["key"]: it for it in doc["items"]}
    medusa = by_key["gericault-the-raft-of-the-medusa"]
    assert medusa["group"] == "active"
    assert medusa["status"] == "active"
    assert medusa["books"] == ["payne_gae"]
    assert "secret_prose" not in medusa

    both = by_key["both-new-books"]
    assert both["group"] == "new_books"
    assert both["status"] == "new_book"
    assert both["new_book"] is True
    assert both["books"] == ["millington_muse", "wilson_artunpacked"]

    muse = by_key["muse-only-work"]
    assert muse["books"] == ["millington_muse"]
    assert "body" not in muse


def test_build_queue_preserves_existing_file_and_image_url(tmp_path):
    html = """<script>
const D = [
  { "title": "The Battle of Issus", "artist": "Albrecht Altdorfer", "key": "altdorfer-the-battle-of-issus", "group": "queue", "queue": 7, "file": "" },
  { "title": "The Kiss", "artist": "Gustav Klimt", "key": "klimt-the-kiss", "group": "active", "status": "active" },
];
</script>"""
    n20 = tmp_path / "next20.html"
    n20.write_text(html, encoding="utf-8")
    ap = tmp_path / "artworks.json"
    ap.write_text(json.dumps({}), encoding="utf-8")

    out = tmp_path / "painting_queue.json"
    out.write_text(
        json.dumps(
            {
                "schema": "bti.painting_queue/1",
                "items": [
                    {
                        "key": "altdorfer-the-battle-of-issus",
                        "file": "Albrecht_Altdorfer_-_Battle_of_Alexander_at_Issus.jpg",
                        "image_source": "wikidata",
                    },
                    {
                        "key": "klimt-the-kiss",
                        "image_url": "https://upload.wikimedia.org/kiss-verified.jpg",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    rc = bpq.main(["--next20", str(n20), "--artworks", str(ap), "--output", str(out)])
    assert rc == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    by_key = {it["key"]: it for it in doc["items"]}
    assert by_key["altdorfer-the-battle-of-issus"]["file"] == "Albrecht_Altdorfer_-_Battle_of_Alexander_at_Issus.jpg"
    assert by_key["altdorfer-the-battle-of-issus"]["image_source"] == "wikidata"
    assert by_key["klimt-the-kiss"]["image_url"] == "https://upload.wikimedia.org/kiss-verified.jpg"


def test_build_queue_missing_inputs_graceful(tmp_path):
    doc = bpq.build_queue(
        next20_path=tmp_path / "missing.html",
        artworks_path=tmp_path / "missing.json",
    )
    assert doc["schema"] == "bti.painting_queue/1"
    assert doc["items"] == []


def test_resolve_images_prefers_wikidata_painting_over_human_and_book():
    def fake_fetch(url: str) -> dict:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        action = (qs.get("action") or [""])[0]
        if "wikidata.org" in parsed.netloc and action == "wbsearchentities":
            return {"search": [{"id": "Q1"}, {"id": "Q2"}, {"id": "Q3"}]}
        if "wikidata.org" in parsed.netloc and action == "wbgetentities":
            return {
                "entities": {
                    # Human (Q5) must be rejected even though it appears first.
                    "Q1": {
                        "labels": {"en": {"value": "Pieter Bruegel the Elder"}},
                        "descriptions": {"en": {"value": "Flemish painter"}},
                        "claims": {
                            "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
                            "P18": [{"mainsnak": {"datavalue": {"value": "Bruegel_portrait.jpg"}}}],
                        },
                    },
                    # Book (Q571) must be rejected.
                    "Q2": {
                        "labels": {"en": {"value": "The Tower of Babel book"}},
                        "descriptions": {"en": {"value": "Book about Bruegel"}},
                        "claims": {
                            "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q571"}}}}],
                            "P18": [{"mainsnak": {"datavalue": {"value": "Book_cover.jpg"}}}],
                        },
                    },
                    # Actual painting (Q3305213) must win.
                    "Q3": {
                        "labels": {"en": {"value": "The Tower of Babel"}},
                        "descriptions": {"en": {"value": "painting by Pieter Bruegel the Elder"}},
                        "claims": {
                            "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q3305213"}}}}],
                            "P18": [
                                {"mainsnak": {"datavalue": {"value": "Tower_of_Babel_detail.jpg"}}},
                                {"mainsnak": {"datavalue": {"value": "Pieter_Bruegel_the_Elder_-_The_Tower_of_Babel_(Vienna)_-_Google_Art_Project.jpg"}}},
                            ],
                        },
                    },
                }
            }
        raise AssertionError(f"Unexpected URL: {url}")

    items = [
        {"key": "bruegel-the-tower-of-babel", "title": "The Tower of Babel", "artist": "Pieter Bruegel the Elder"},
        {"key": "already-has-file", "title": "Hunters", "artist": "Bruegel", "file": "Hunters.jpg"},
    ]
    stats = bpq.resolve_missing_images(items, force=False, fetcher=fake_fetch)
    assert stats["wikidata"] == 1
    assert stats["skipped"] == 1
    assert stats["unresolved"] == []
    assert items[0]["file"] == "Pieter_Bruegel_the_Elder_-_The_Tower_of_Babel_(Vienna)_-_Google_Art_Project.jpg"
    assert items[0]["image_source"] == "wikidata"
    assert items[1]["file"] == "Hunters.jpg"


def test_resolve_images_commons_fallback_rejects_bad_candidates():
    def fake_fetch(url: str) -> dict:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        action = (qs.get("action") or [""])[0]
        if "wikidata.org" in parsed.netloc:
            return {"search": [], "entities": {}}
        if "en.wikipedia.org" in parsed.netloc:
            return {"query": {"search": [], "pages": {}}}
        if "commons.wikimedia.org" in parsed.netloc and action == "query":
            return {
                "query": {
                    "pages": {
                        "1": {
                            "title": "File:The Night Watch detail.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 2000, "height": 1500, "url": "https://x/detail.jpg"}],
                        },
                        "2": {
                            "title": "File:The Night Watch crop.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 2000, "height": 1500, "url": "https://x/crop.jpg"}],
                        },
                        "3": {
                            "title": "File:The Night Watch book page.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 2000, "height": 1500, "url": "https://x/page.jpg"}],
                        },
                        "4": {
                            "title": "File:The Night Watch - Rembrandt.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 300, "height": 200, "url": "https://x/tiny.jpg"}],
                        },
                        "5": {
                            "title": "File:Portrait of Rembrandt.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 1600, "height": 2000, "url": "https://x/portrait.jpg"}],
                        },
                        "6": {
                            "title": "File:The Night Watch - HD.jpg",
                            "imageinfo": [{"mime": "image/jpeg", "width": 2400, "height": 2000, "url": "https://x/full.jpg"}],
                        },
                    }
                }
            }
        raise AssertionError(f"Unexpected URL: {url}")

    items = [{"key": "rembrandt-night-watch", "title": "The Night Watch", "artist": "Rembrandt"}]
    stats = bpq.resolve_missing_images(items, force=True, fetcher=fake_fetch)
    assert stats["commons"] == 1
    assert stats["unresolved"] == []
    assert items[0]["file"] == "The Night Watch - HD.jpg"
    assert items[0]["image_source"] == "commons"


def test_resolve_images_main_cli_flag_with_monkeypatch(tmp_path, monkeypatch):
    html = """<script>
const D = [
  { "title": "The Kiss", "artist": "Gustav Klimt", "key": "klimt-the-kiss", "group": "active" },
];
</script>"""
    n20 = tmp_path / "next20.html"
    n20.write_text(html, encoding="utf-8")
    ap = tmp_path / "artworks.json"
    ap.write_text(json.dumps({}), encoding="utf-8")
    out = tmp_path / "painting_queue.json"
    # Pre-seed an existing entry to verify --force-resolve overrides it.
    out.write_text(
        json.dumps({"items": [{"key": "klimt-the-kiss", "file": "Old_Bad.jpg"}]}),
        encoding="utf-8",
    )

    def fake_resolve(title, artist=None, *, fetcher=None):
        return "Gustav_Klimt_-_The_Kiss_-_Google_Art_Project.jpg", "wikipedia"

    monkeypatch.setattr(bpq, "resolve_painting_image", fake_resolve)
    rc = bpq.main(["--next20", str(n20), "--artworks", str(ap), "--output", str(out), "--force-resolve"])
    assert rc == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    item = doc["items"][0]
    assert item["file"] == "Gustav_Klimt_-_The_Kiss_-_Google_Art_Project.jpg"
    assert item["image_source"] == "wikipedia"
