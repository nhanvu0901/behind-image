from io import BytesIO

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
    for i, n in enumerate(parse.WILSON_ENTRIES):
        first = 2 + 4 * i
        entries.append(dict(n=n, title=f"Study {n}", artist="Jane Example", year="1901",
                            headline="The example", pdf_pages=[first, first + 3]))
    with pymupdf.open() as pdf:
        for _ in range(entries[-1]["pdf_pages"][-1]):
            pdf.new_page()
        page = pdf[1]
        for size in (wilson.PAGE_SIZE, (300, 200)):
            with BytesIO() as stream:
                Image.new("RGB", size, "blue").save(stream, format="PNG")
                page.insert_image(page.rect, stream=stream.getvalue())
        pdf.set_toc(wilson.bookmarks(entries))
        assert parse.parse_wilson(pdf) == entries
        pdf.save(books / "Art_Unpacked.pdf")

    path = lib / "clean_text" / BID
    path.mkdir(parents=True)
    (path / "page_0002.txt").write_text("[page-type] body\n\nA plain example.\n", encoding="utf-8")
    assert catalogue.build(only=[BID])["books"] == {BID: 11}
    works = catalogue.load_works(BID)
    assert works[0]["id"] == f"{BID}/011" and works[0]["pdf_pages"] == [2, 5]
    assert works[1]["id"] == f"{BID}/018" and works[1]["pdf_pages"] == [6, 9]
    assert extract.work_text(works[0])["text"] == "A plain example."
    assert works[0]["n_images"] == 1
    assert extract.images(BID, 2, 5)[0]["width"] == 300


def test_wilson_bookmarks_reject_an_omitted_or_unselected_entry():
    entries = [dict(n=n, title="Study", artist="Jane Example", year="1901",
                    headline="The example", pdf_pages=[2 + 4 * i, 5 + 4 * i])
               for i, n in enumerate(parse.WILSON_ENTRIES)]
    toc = wilson.bookmarks(entries)
    with pytest.raises(ValueError, match="11 selected"):
        parse.parse_wilson_toc(toc[4:], 45)
    toc[0][1] = "12 Unselected work"
    with pytest.raises(ValueError, match="Invalid Art Unpacked bookmark"):
        parse.parse_wilson_toc(toc, 45)


def test_transcription_preserves_every_content_line(tmp_path):
    target = tmp_path / "11-study.txt"
    target.write_text(
        "=== Page_016 ===\n[title] A study  \n\nA splling error, an em dash—left in place.¹\n"
        "=== Page_017 ===\n[meta] Ink on paper\n[caption] ‘Example’\n"
        "=== Page_018 ===\n[callout] 2. Gesture\n[callout 3] Movement\nKeep this sentence.\n[list] Companion works\n[section] Further examples\n"
        "=== Page_019 ===\n[caption] End.\n",
        encoding="utf-8",
    )
    pages = wilson.read_transcriptions(tmp_path, [{"n": 11, "printed": 16}])
    assert list(pages) == [16, 17, 18, 19]
    assert wilson.clean_page(pages[16]) == (
        "body", "[page-type] body\n\n# A study  \n\nA splling error, an em dash—left in place.¹\n",
    )
    assert wilson.clean_page(pages[17]) == (
        "plate", "[page-type] plate\n\n[meta] Ink on paper\n[caption] ‘Example’\n",
    )
    assert wilson.clean_page(pages[18]) == (
        "body", "[page-type] body\n\n## 2. Gesture\n## 3 Movement\nKeep this sentence.\n## Companion works\n## Further examples\n",
    )


def test_transcriptions_reject_missing_files_and_wrong_page_numbers(tmp_path):
    entries = [{"n": 11, "printed": 16}]
    with pytest.raises(ValueError, match=r"missing \[11\]"):
        wilson.read_transcriptions(tmp_path, entries)
    (tmp_path / "11-study.txt").write_text("=== Page_017 ===\nSome text.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected page marker"):
        wilson.read_transcriptions(tmp_path, entries)
