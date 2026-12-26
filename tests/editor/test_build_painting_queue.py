import json
import sys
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


def test_build_queue_missing_inputs_graceful(tmp_path):
    doc = bpq.build_queue(
        next20_path=tmp_path / "missing.html",
        artworks_path=tmp_path / "missing.json",
    )
    assert doc["schema"] == "bti.painting_queue/1"
    assert doc["items"] == []
