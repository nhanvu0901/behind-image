from io import BytesIO
from xml.etree import ElementTree as ET

import pymupdf
import pytest
from PIL import Image

from bti.library import catalogue, config, extract, parse
from tools.clean_text.digital import wilson


BID = "wilson_artunpacked"


def test_staged_pdf_catalogues_fixed_spreads_and_only_exposes_artwork_crops(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    books = tmp_path / "books"
    books.mkdir()
    monkeypatch.setattr(config, "LIB_DIR", lib)
    monkeypatch.setattr(config, "BOOKS_DIR", books)
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(extract, "_DOCS", {})
    entries = []
    for n in range(1, 51):
        first = 4 * n + (4 if n > 1 else 0)
        entries.append(dict(n=n, title=f"Study {n}", artist="Jane Example", year="1901",
                            headline="The example", pdf_pages=[first, first + 3]))
    with pymupdf.open() as pdf:
        for _ in range(entries[-1]["pdf_pages"][-1]):
            pdf.new_page()
        page = pdf[3]
        for size in (wilson.PAGE_SIZE, (300, 200)):
            with BytesIO() as stream:
                Image.new("RGB", size, "blue").save(stream, format="PNG")
                page.insert_image(page.rect, stream=stream.getvalue())
        pdf.set_toc(wilson.bookmarks(entries))
        assert parse.parse_wilson(pdf) == entries
        pdf.save(books / "Art_Unpacked.pdf")

    path = lib / "clean_text" / BID
    path.mkdir(parents=True)
    (path / "page_0004.txt").write_text("[page-type] body\n\nA plain example.\n", encoding="utf-8")
    catalogue.write_json(lib / "overrides" / f"{BID}.json", {"2": {"flat_painting": False}})
    assert catalogue.build(only=[BID])["books"] == {BID: 50}
    works = catalogue.load_works(BID)
    assert works[0]["pdf_pages"] == [4, 7]
    assert works[1]["pdf_pages"] == [12, 15]
    assert extract.work_text(works[0])["text"] == "A plain example."
    assert works[0]["n_images"] == 1
    assert extract.images(BID, 4, 7)[0]["width"] == 300
    assert catalogue.get_artwork(works[1]["artwork_key"])["flat_painting"] is False


def test_wilson_bookmarks_reject_overlapping_spreads():
    toc = [[1, "01 Study", 2], [2, "Artist: Jane Example", 2], [2, "Year: 1901", 2],
           [2, "Headline: The example", 2], [1, "02 Another study", 5]]
    with pytest.raises(ValueError, match="Invalid Art Unpacked bookmark"):
        parse.parse_wilson_toc(toc, 242)


def test_xhtml_clean_page_keeps_callouts_metadata_and_endnote_numbers():
    root = ET.fromstring("""
        <html xmlns="http://www.w3.org/1999/xhtml"><body>
        <p class="chtitle">1. A study</p>
        <p class="noindent">A soft­<br/>wrapped word.<a href="notes.xhtml#fn_7"><sup>7</sup></a></p>
        <p class="caption1">Ink on paper<br/>Example collection</p>
        <p class="a-head"><span class="cicr1">!</span> Gesture</p>
        <p class="tab-head">linked practitioners</p>
        <p class="tab-text-h">Another artist</p>
        <p class="pgnuml">3</p>
        </body></html>
    """)
    kind, cleaned = wilson.clean_page(root, 3, 0)
    assert kind == "body"
    assert cleaned.split("\n\n") == [
        "[page-type] body", "# 1. A study", "A softwrapped word.", "[note] Endnote 7",
        "[meta] Ink on paper Example collection", "## Gesture", "[sidebar-start]",
        "linked practitioners", "Another artist", "[sidebar-end]\n",
    ]
