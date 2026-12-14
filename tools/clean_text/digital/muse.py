"""Stage the painting chapters of Muse from its US EPUB (ISBN 9781639361564).

Run from the repository root: python -m tools.clean_text.digital.muse path/to/Muse.epub
The EPUB is opened read-only. All outputs are private library data.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from pathlib import Path, PurePosixPath
from posixpath import normpath
import re
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf

from bti.library import catalogue, config, parse

BOOK_ID = "millington_muse"
PDF_NAME = "Millington_Muse.pdf"

# Chapter number -> title, artist, year, medium and custody (analysis, table 2).
# Use None where the holding is unconfirmed. Exhibition history is separate.
PAINTINGS = {
    1: ("Juan de Pareja", "Diego Velázquez", "1650", "Oil on canvas", "Metropolitan Museum of Art, New York"),
    2: ("The Weeping Woman", "Pablo Picasso", "1937", "Oil on canvas", "Tate, London"),
    3: ("The Kiss", "Gustav Klimt", "1907–08", "Oil and metallic leaf on canvas", "Belvedere, Vienna"),
    4: ("Portrait of an Artist (Pool with Two Figures)", "David Hockney", "1972", "Acrylic on canvas", "Private collection"),
    5: ("Self-Portrait as the Allegory of Painting", "Artemisia Gentileschi", "1638–39", "Oil on canvas", "Royal Collection"),
    6: ("Self-Portrait with the Portrait of Doctor Farill", "Frida Kahlo", "1951", "Oil painting", None),
    9: ("The Painter", "Marlene Dumas", "1994", "Painting", "Museum of Modern Art, New York"),
    12: ("The Black Dress", "Alex Katz", "1960", "Oil on canvas", "Museum Brandhorst collection, Munich"),
    13: ("Portrait of George Dyer in a Mirror", "Francis Bacon", "1968", "Oil on canvas", "Private collection"),
    14: ("The Turkish Bath", "Sylvia Sleigh", "1973", "Oil on canvas", "Smart Museum of Art, Chicago"),
    15: ("Dream Caused by the Flight of a Bee around a Pomegranate a Second before Waking", "Salvador Dalí", "1944",
         "Oil on panel", "Museo Nacional Thyssen-Bornemisza, Madrid"),
    21: ("Ophelia", "John Everett Millais", "1851–52", "Oil on canvas", "Tate, London"),
    22: ("Rosa Mutabilis", "Sidney Nolan", "1945", "Enamel on board", "Heide Museum of Modern Art, Bulleen"),
    23: ("Lady Ottoline Morrell", "Augustus John", "1919", "Oil painting", None),
    24: ("The Marchesa Casati", "Augustus John", "1919", "Oil painting", "Art Gallery of Ontario"),
    25: ("Christina’s World", "Andrew Wyeth", "1948", "Egg tempera on panel", "Museum of Modern Art, New York"),
    26: ("No Woman, No Cry", "Chris Ofili", "1998", "Mixed-media painting on canvas", "Tate, London"),
    27: ("Benefits Supervisor Sleeping", "Lucian Freud", "1995", "Oil on canvas", "Private collection"),
    28: ("Start the Riot", "Kim Leutwyler", "2015", "Painting on canvas", None),
    29: ("After Memling’s Portrait of a Man in a Red Hat", "Kehinde Wiley", "2013", "Painted wood panel", None),
}

INLINE = {"i": "i", "em": "i", "b": "b", "strong": "b", "sup": "sup"}
PREFIX = {"h2": "# ", "quote": "[quote] ", "li": "[note] ", "p": ""}
CSS = """
body { font-family: serif; font-size: 12pt; line-height: 1.35; }
h2 { font-size: 20pt; margin: 0 0 12pt; }
p { margin: 0 0 8pt; }
p.quote { margin: 0 0 2pt 18pt; }
p.li { font-size: 10pt; }
"""


def archive_path(document: str, href: str) -> str:
    return normpath(str(PurePosixPath(document).parent / unquote(href.split("#", 1)[0])))


def tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def chapter_files(book: ZipFile) -> tuple[dict[int, tuple[str, str]], str]:
    container = ET.fromstring(book.read("META-INF/container.xml"))
    opf_path = container.find(".//{*}rootfile").attrib["full-path"]
    opf = ET.fromstring(book.read(opf_path))
    manifest = {i.attrib["id"]: i for i in opf.findall("{*}manifest/{*}item")}
    spine = [archive_path(opf_path, manifest[ref.attrib["idref"]].attrib["href"])
             for ref in opf.findall("{*}spine/{*}itemref")]
    nav_path = archive_path(opf_path, next(i.attrib["href"] for i in manifest.values()
                                         if "nav" in i.get("properties", "").split()))
    nav = ET.fromstring(book.read(nav_path)).find(".//{*}nav[@role='doc-toc']")
    chapter_starts = [archive_path(nav_path, link.attrib["href"]) for link in nav.findall(".//{*}a")
                      if re.fullmatch(r"ch\d{2}\.xhtml", link.attrib["href"])]
    chapters = {}
    for n, opener in enumerate(chapter_starts, 1):
        body = str(PurePosixPath(opener).with_name(f"ch{n:02d}a.xhtml"))
        index = spine.index(opener)
        if PurePosixPath(opener).name != f"ch{n:02d}.xhtml" or spine[index + 1] != body:
            raise ValueError(f"Unexpected Muse spine at chapter {n}")
        chapters[n] = opener, body
    if len(chapters) != 29:
        raise ValueError("Expected 29 chapters in the Muse EPUB")
    return chapters, next(path for path in spine if PurePosixPath(path).name == "bibliography.xhtml")


@dataclass
class PrintPage:
    printed_page: int
    xhtml: str
    anchor: str
    blocks: list[tuple[str, str, str]] = field(default_factory=list)
    illustration: bytes | None = None
    continues: bool = False
    preceding_anchors: list[str] = field(default_factory=list)


def inline_parts(node: ET.Element, styles: tuple[str, ...] = ()):
    """Yield text runs and print anchors in XML order, keeping each inline element's tail."""
    if node.get("role") == "doc-pagebreak":
        if list(node) or node.text:
            raise ValueError("Unexpected content inside print anchor")
        yield None, node.attrib["id"]
        return
    if tag(node) in INLINE:
        styles += (INLINE[tag(node)],)
    if node.text:
        yield styles, node.text
    for child in node:
        yield from inline_parts(child, styles)
        if child.tail:
            yield styles, child.tail


def chapter_pages(book: ZipFile, paths: tuple[str, str]) -> list[PrintPage]:
    pages: list[PrintPage] = []

    def visit(node: ET.Element, path: str, in_quote: bool = False) -> None:
        kind = tag(node)
        if kind in {"body", "section", "div", "blockquote", "ol"}:
            if (node.text or "").strip() or any((child.tail or "").strip() for child in node):
                raise ValueError(f"Unexpected text in {kind} in {path}")
            for child in node:
                visit(child, path, in_quote or kind == "blockquote")
            return
        if kind == "img":
            pages[-1].illustration = book.read(archive_path(path, node.attrib["src"]))
            return
        if kind not in PREFIX:
            raise ValueError(f"Unexpected Muse block {kind} in {path}")
        if kind == "p" and in_quote:
            kind = "quote"

        plain, formatted = [], []

        def flush() -> bool:
            words = " ".join("".join(plain).split())
            if words:
                pages[-1].blocks.append((kind, words, "".join(formatted).strip()))
            plain.clear()
            formatted.clear()
            return bool(words)

        for styles, value in inline_parts(node):
            if styles is None:
                continues = flush()
                if continues:
                    pages[-1].continues = True
                pages.append(PrintPage(int(value.removeprefix("page_")), path, value))
            else:
                plain.append(value)
                rendered = escape(value)
                for style in reversed(styles):
                    rendered = f"<{style}>{rendered}</{style}>"
                formatted.append(rendered)
        flush()

    for path in paths:
        visit(ET.fromstring(book.read(path)).find("{*}body"), path)
    numbers = [p.printed_page for p in pages]
    if numbers != list(range(numbers[0], numbers[-1] + 1)):
        raise ValueError(f"Nonconsecutive Muse print anchors in {paths}")
    # Consecutive anchors before the title mark a blank print page. Keep its locator with the opener.
    while len(pages) > 1 and not pages[0].blocks and pages[0].illustration is None:
        first = pages.pop(0)
        pages[0].preceding_anchors = [*first.preceding_anchors, first.anchor]
    if not pages[0].blocks or pages[0].blocks[0][0] != "h2" or not pages[-1].blocks:
        raise ValueError(f"Muse chapter does not begin with its title and end with text: {paths}")
    return pages


def bibliography(book: ZipFile, path: str) -> dict[str, list[str]]:
    section = ET.fromstring(book.read(path)).find("{*}body/{*}section")
    references = {}
    heading = ""
    for node in section:
        if tag(node) in {"h2", "h3"}:
            heading = " ".join("".join(node.itertext()).split()).casefold()
        elif tag(node) == "ol":
            references[heading] = [" ".join("".join(item.itertext()).split()) for item in node]
    return references


def render(pdf: pymupdf.Document, source: PrintPage) -> None:
    page = pdf.new_page(width=520, height=700)
    content = []
    for kind, _, html in source.blocks:
        content.append(f"<h2>{html}</h2>" if kind == "h2" else f'<p class="{kind}">{html}</p>')
    if source.illustration:
        height, _ = page.insert_htmlbox(pymupdf.Rect(42, 40, 478, 140), "".join(content), css=CSS, scale_low=1)
        if height < 0:
            raise ValueError(f"Muse opener does not fit on print page {source.printed_page}")
        page.insert_image(pymupdf.Rect(70, 140, 450, 590), stream=source.illustration)
        page.insert_text((70, 620), "Chapter illustration by Dina Razin", fontsize=10)
    elif content:
        spare, _ = page.insert_htmlbox(pymupdf.Rect(42, 38, 478, 660), "".join(content), css=CSS, scale_low=1)
        if spare < 0:
            raise ValueError(f"Muse text does not fit on print page {source.printed_page}")
    page.insert_text((42, 678), f"Print page {source.printed_page}", fontsize=9)


def stage(epub: Path, books_dir: Path, clean_dir: Path) -> None:
    with ZipFile(epub) as book, pymupdf.open() as pdf:
        files, bibliography_path = chapter_files(book)
        references = bibliography(book, bibliography_path)
        bookmarks, page_texts, page_meta, chapter_meta = [], [], {}, {}
        for chapter in parse.MUSE_CHAPTERS:
            pages = chapter_pages(book, files[chapter])
            start = len(pdf) + 1
            title, artist, year, medium, custody = PAINTINGS[chapter]
            headline = pages[0].blocks[0][1]
            bookmarks.extend([[1, f"{chapter:02d} {title}", start], [2, f"Artist: {artist}", start],
                              [2, f"Year: {year}", start], [2, f"Headline: {headline}", start]])
            for source in pages:
                render(pdf, source)
                page_type = "body" if source.blocks else "blank"
                lines = [f"[page-type] {page_type}", *(PREFIX[kind] + words for kind, words, _ in source.blocks)]
                if source.continues:
                    lines.append("[continues]")
                page_texts.append(lines)
                entry = dict(type=page_type, printed_page=str(source.printed_page), method="script", read_by_model=False,
                             confidence="high", issues=[], corrections=[], chapter=chapter, xhtml=source.xhtml, anchor=source.anchor)
                if source.preceding_anchors:
                    entry["preceding_blank_anchors"] = source.preceding_anchors
                if source.illustration:
                    entry["illustration"] = {"kind": "chapter illustration", "artist": "Dina Razin"}
                page_meta[f"{len(pdf):04d}"] = entry
            name = next(heading for heading in references if headline.casefold().startswith(heading + " "))
            chapter_meta[str(chapter)] = {
                "title": title, "artist": artist, "year": year, "medium": medium, "custody": custody,
                "pdf_pages": [start, len(pdf)], "xhtml": list(files[chapter]), "bibliography": references[name],
            }
        pdf.set_toc(bookmarks)
        pdf.set_metadata({"title": config.BOOK_BY_ID[BOOK_ID]["title"], "author": "Ruth Millington"})
        parse.parse_muse(pdf)
        books_dir.mkdir(parents=True, exist_ok=True)
        pdf.save(books_dir / PDF_NAME, deflate=True, garbage=4)
        clean_dir.mkdir(parents=True, exist_ok=True)
        for number, lines in enumerate(page_texts, 1):
            (clean_dir / f"page_{number:04d}.txt").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
        catalogue.write_json(clean_dir / "meta.json", {
            "book_id": BOOK_ID, "format": 1, "epub_isbn": "9781639361564", "print_isbn": "9781639361557",
            "pages": page_meta, "chapters": chapter_meta, "summary": {
                "pages": len(pdf), "by_type": dict(Counter(p["type"] for p in page_meta.values())),
                "by_method": {"script": len(pdf)}, "read_by_model": 0, "known_gaps": [],
            },
        })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("epub", type=Path)
    args = parser.parse_args()
    stage(args.epub, config.BOOKS_DIR, config.LIB_DIR / "clean_text" / BOOK_ID)
