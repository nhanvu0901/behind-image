from io import BytesIO
import json
from zipfile import ZipFile

from PIL import Image
import pymupdf
import pytest

from bti.library import catalogue, config, dossiers, extract, parse
from tools.clean_text.digital import muse


def make_epub(path):
    portrait = BytesIO()
    Image.new("RGB", (200, 240), "white").save(portrait, "PNG")
    with ZipFile(path, "w") as book:
        book.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
        manifest, spine, nav, bibliography = [], [], [], []
        for n in range(1, 30):
            for suffix in ("", "a"):
                name = f"ch{n:02d}{suffix}"
                manifest.append(f'<item id="{name}" href="text/{name}.xhtml"/>')
                spine.append(f'<itemref idref="{name}"/>')
            page = n * 10
            nav.append(f'<a href="ch{n:02d}.xhtml">Muse {n}</a>')
            bibliography.append(f"<h3>Muse {n}</h3><ol><li>Reference {n}</li></ol>")
            book.writestr(f"text/ch{n:02d}.xhtml", f"""<html><body><section>
<h2><span role="doc-pagebreak" id="page_{page}"/><span role="doc-pagebreak" id="page_{page + 1}"/>
Muse {n} <span>Chapter Title</span></h2><div><img src="../portrait.png"/></div></section></body></html>""")
            book.writestr(f"text/ch{n:02d}a.xhtml", f"""<html><body><p><span role="doc-pagebreak" id="page_{page + 2}"/>
<span class="stickup">T</span>his is <i>the first</i> sentence. Here is a
<span role="doc-pagebreak" id="page_{page + 3}"/>continuation.</p>
<blockquote><p><i>“A line of verse.”</i></p><p>Its author</p></blockquote>
<ol><li>A chapter footnote.</li></ol></body></html>""")
        book.writestr("portrait.png", portrait.getvalue())
        book.writestr("text/nav.xhtml", '<html><nav role="doc-toc">' + "".join(nav) + "</nav></html>")
        book.writestr("text/bibliography.xhtml", "<html><body><section>" + "".join(bibliography) + "</section></body></html>")
        book.writestr("book.opf", '<package><manifest><item id="nav" href="text/nav.xhtml" properties="nav"/>'
                      '<item id="bib" href="text/bibliography.xhtml"/>' + "".join(manifest) + "</manifest><spine>"
                      + "".join(spine) + '<itemref idref="bib"/></spine></package>')


def test_muse_import_keeps_chapter_bounds_text_and_page_previews(tmp_path, monkeypatch):
    books_dir = tmp_path / "books"
    library = tmp_path / "library"
    clean = library / "clean_text" / muse.BOOK_ID
    epub = tmp_path / "fixture.epub"
    monkeypatch.setattr(config, "LIB_DIR", library)
    monkeypatch.setattr(config, "BOOKS_DIR", books_dir)
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(extract, "_DOCS", {})
    make_epub(epub)
    clean.mkdir(parents=True)
    stale_page = clean / "page_0060.txt"
    stale_page.write_text("A page from an earlier selection.", encoding="utf-8")
    muse.stage(epub, books_dir, clean)

    assert not stale_page.exists()
    assert catalogue.build(only=[muse.BOOK_ID])["books"] == {muse.BOOK_ID: 17}
    works = catalogue.load_works(muse.BOOK_ID)
    assert [work["n"] for work in works] == list(parse.MUSE_CHAPTERS)
    assert not {14, 15, 27}.intersection(work["n"] for work in works)
    assert [work["pdf_pages"] for work in works] == [[n, n + 2] for n in range(1, 52, 3)]
    assert works[0]["title"] == "Juan de Pareja"
    assert works[0]["headline"] == "Muse 1 Chapter Title"
    assert (clean / "page_0002.txt").read_text().endswith("[continues]\n")
    assert "[note] A chapter footnote." in (clean / "page_0003.txt").read_text()

    text = extract.work_text(works[0])
    assert text["text_source"] == "clean"
    assert text["text"] == ("# Muse 1 Chapter Title\n\nThis is the first sentence. Here is a continuation.\n\n"
                            "> “A line of verse.”\n\n> Its author\n\nA chapter footnote.")
    assert "Muse 2 Chapter Title" not in text["text"]

    dossier = dossiers.build_one(works[0]["artwork_key"], {"works": [works[0]["id"]]})
    assert dossier["sources"][0]["pdf_pages"] == [1, 3]
    assert dossier["images"] == []
    with pymupdf.open(books_dir / muse.PDF_NAME) as pdf:
        assert pdf[0].get_images()
        assert "Chapter illustration by Dina Razin" in pdf[0].get_text()
        assert any("Italic" in span["font"] for block in pdf[1].get_text("dict")["blocks"]
                   for line in block.get("lines", []) for span in line["spans"])
    with Image.open(extract.render_page(muse.BOOK_ID, 1, 320)) as preview:
        assert preview.width == 320

    meta = json.loads((clean / "meta.json").read_text())
    assert meta["pages"]["0001"]["preceding_blank_anchors"] == ["page_10"]
    assert meta["chapters"]["1"]["bibliography"] == ["Reference 1"]
    assert not {"7", "14", "15", "27"}.intersection(meta["chapters"])


def test_muse_rejects_bookmark_for_wrong_chapter():
    with pymupdf.open() as pdf:
        toc = []
        for chapter in parse.MUSE_CHAPTERS:
            pdf.new_page()
            page = len(pdf)
            toc.extend([[1, f"{chapter:02d} Painting", page], [2, "Artist: Artist", page],
                        [2, "Year: 1900", page], [2, "Headline: Chapter", page]])
        toc[1][2] = 2
        pdf.set_toc(toc)
        with pytest.raises(ValueError, match="Invalid Muse artist bookmark for chapter 1"):
            parse.parse_muse(pdf)
