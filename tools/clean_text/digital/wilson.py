"""Stage the fixed-layout Art Unpacked EPUB as a private PDF and clean-text pages.

Run from the repository root with python -m tools.clean_text.digital.wilson EPUB --chrome CHROME.
Chromium retains the edition's layout and fonts. XHTML, in flow order, supplies the library text.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf
from PIL import Image

from bti.fsio import atomic_replace
from bti.library import catalogue, config, parse

BOOK_ID = "wilson_artunpacked"
PAGE_SIZE = (1200, 1433)
# Rectangles measured against the edition's page JPEGs. Tuples ordered left to right
# reassemble a plate printed across a spread. The Spinola crop is the right folio.
PLATES = {
    11: [(56, (74, 799, 1200, 1320)), (57, (0, 799, 1136, 1320))],
    18: [(89, (348, 228, 1135, 1320))],
    22: [(109, (410, 209, 1140, 1322))],
    25: [(121, (185, 210, 1135, 1320))],
    27: [(129, (150, 207, 1138, 1320))],
    28: [(132, (460, 486, 1200, 1321)), (133, (0, 486, 1138, 1321))],
    30: [(141, (330, 201, 1138, 1320))],
    34: [(160, (849, 207, 1200, 1320)), (161, (0, 207, 1137, 1320))],
    35: [(164, (949, 413, 1200, 1320)), (165, (0, 413, 1138, 1320))],
    39: [(181, (95, 279, 1138, 1320))],
    43: [(201, (335, 253, 1141, 1326))],
    49: [(225, (306, 207, 1138, 1320))],
}
BLOCKS = {"p", "h1", "h2", "h3"}
FURNITURE = {"pgn", "pgt", "pgnuml", "pgnumr"}
CARDS = {"captionr", "co-artist", "co-arttit", "co-date"}
RELATED = {"tab-head", "tab-text-h", "bhead", "bhead1", "chead", "practitioners"}


def tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def note_link(node: ET.Element) -> re.Match | None:
    return re.search(r"#fn_(\d+)$", node.get("href", "")) if tag(node) == "a" else None


def text(node: ET.Element) -> str:
    """Join the visual lines and keep inline emphasis adjacent to its words."""
    parts = [node.text or ""]
    for child in node:
        if tag(child) == "br":
            parts.append(" ")
        elif not note_link(child) and child.get("class") != "cicr1":
            parts.append(text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def readable(node: ET.Element) -> str:
    raw = re.sub(r"[\xad¬][ \t]*\n?[ \t]*", "", text(node))
    return " ".join(raw.split())


def read_spine(z: ZipFile) -> list[ET.Element]:
    container = ET.fromstring(z.read("META-INF/container.xml"))
    package = PurePosixPath(container.find(".//{*}rootfile").attrib["full-path"])
    opf = ET.fromstring(z.read(str(package)))
    manifest = {item.attrib["id"]: item.attrib["href"] for item in opf.findall(".//{*}manifest/{*}item")}
    paths = [str(package.parent / manifest[item.attrib["idref"]]) for item in opf.findall(".//{*}spine/{*}itemref")]
    if [PurePosixPath(path).stem for path in paths] != ["Cover"] + [f"Page_{p:03}" for p in range(241)]:
        raise ValueError("Expected the Art Unpacked fixed-layout spine (cover, then pages 000–240)")
    return [ET.fromstring(z.read(path)) for path in paths]


def find_entries(pages: list[ET.Element]) -> list[dict]:
    starts = {}
    for root in pages:
        for link in root.findall('.//{*}p[@class="toc-ct"]/{*}a'):
            target = re.fullmatch(r"Page_(\d{3})\.xhtml(?:#sec\d+)?", link.attrib["href"])
            if target is None:
                raise ValueError(f"Invalid entry link: {link.attrib['href']}")
            page = int(target[1]) + 2
            body = pages[page - 1].find("{*}body")
            head = next(p for p in body.iter() if p.get("class") in {"chtitle", "chtitle2"})
            number, headline = readable(head).split(".", 1)
            card = [readable(p) for p in pages[page].iter() if p.get("class") in CARDS]
            artist, title, year = card
            n = int(number)
            if n in starts:
                raise ValueError(f"Duplicate entry link for {n}")
            if n == 14:
                title, year = "Vitruvian Man", year.removeprefix("known as the Vitruvian Man, ")
            if n == 18:
                title, year = "Office of the Dead (Spinola Hours)", year.removeprefix("Spinola Hours, ")
            year = year.removeprefix("exhibited ").removeprefix("third state, ").removeprefix("Women of Allah, ")
            starts[n] = dict(n=n, artist=artist, title=title, year=year, headline=headline.strip(), pdf_pages=[page, page + 3])
    entries = [starts[n] for n in sorted(starts)]
    parse.parse_wilson_toc(bookmarks(entries), len(pages))
    return entries


def bookmarks(entries: list[dict]) -> list[list]:
    out = []
    for entry in entries:
        first = entry["pdf_pages"][0]
        out.append([1, f"{entry['n']:02d} {entry['title']}", first])
        out.extend([2, f"{field.title()}: {entry[field]}", first] for field in ("artist", "year", "headline"))
    return out


def page_type(printed: int, offset: int | None, nodes: list[ET.Element]) -> str:
    if offset is not None:
        body = any(node.get("class") in {"noindent", "noindentb"} for node in nodes)
        return "plate" if offset == 1 and not body else "body"
    if 4 <= printed <= 7:
        return "contents"
    if 232 <= printed <= 239:
        return "notes" if printed <= 233 else "credits" if printed <= 237 else "index"
    return "back" if printed == 240 else "front"


def clean_page(root: ET.Element, printed: int, offset: int | None) -> tuple[str, str]:
    nodes = [n for n in root.find("{*}body").iter() if tag(n) in BLOCKS]
    kind = page_type(printed, offset, nodes)
    lines = [f"[page-type] {kind}"]
    in_sidebar = False
    for node in nodes:
        cls = node.get("class") or ""
        value = readable(node)
        if not value or cls in FURNITURE:
            continue
        related = cls in RELATED
        if related and not in_sidebar:
            lines.append("[sidebar-start]" if cls in {"tab-head", "bhead", "bhead1"} else "[sidebar-start] Linked practitioners")
        if in_sidebar and not related:
            lines.append("[sidebar-end]")
        in_sidebar = related

        if cls in {"chtitle", "chtitle2"} or tag(node) == "h1":
            prefix = "# "
        elif cls in {"a-head", "sub-head"} or tag(node) in {"h2", "h3"}:
            prefix = "## "
        elif cls in CARDS or (offset in {0, 1} and cls.startswith("caption")):
            prefix = "[meta] "
        elif cls.startswith("caption"):
            prefix = "[caption] "
        elif cls in {"notes", "notes1"}:
            prefix = "[note] "
            value = re.sub(r"^(\d+)(?=\D)", r"\1 ", value)
        elif cls.startswith("illus"):
            prefix = "[credit] "
        elif cls == "quote":
            prefix = "[quote] "
        else:
            prefix = ""
        lines.append(prefix + value)
        for link in node.iter():
            match = note_link(link)
            if match:
                lines.append(f"[note] Endnote {match[1]}")
    if in_sidebar:
        lines.append("[sidebar-end]")
    return kind, "\n\n".join(lines) + "\n"


def render(z: ZipFile, pages: list[ET.Element], chrome: str, work: Path) -> pymupdf.Document:
    # Extract only the edition's layout assets. No scripts or HTML from the archive run outside
    # the local print document's content security policy.
    for name in z.namelist():
        path = PurePosixPath(name)
        if path.parts[:2] in {("OEBPS", "styles"), ("OEBPS", "fonts"), ("OEBPS", "images")} and not name.endswith("/"):
            if len(path.parts) != 3:
                raise ValueError(f"Unexpected layout asset path: {name}")
            z.extract(name, work)
    html_dir = work / "OEBPS/xhtml"
    html_dir.mkdir()
    out = pymupdf.open()

    def stylesheet(root: ET.Element) -> str:
        link = root.find(".//{*}link")
        return link.attrib["href"] if link is not None else "../styles/stylesheet.css"

    for n, (css, group) in enumerate(groupby(pages, key=stylesheet)):
        batch = list(group)
        sheets = []
        for root in batch:
            body = root.find("{*}body")
            for node in body.iter():
                node.tag = tag(node)
            markup = "".join(ET.tostring(n, encoding="unicode", method="html") for n in body)
            sheets.append(f'<section class="sheet">{markup}</section>')
        source = html_dir / f"batch{n}.html"
        source.write_text(
            '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; style-src file: \'unsafe-inline\'; img-src file:; font-src file:">'
            f'<link rel="stylesheet" href="{css}"><style>'
            '@page {size: 1200px 1433px; margin: 0} body {margin: 0; width: auto; height: auto}'
            '.sheet {position: relative; width: 1200px; height: 1432px; overflow: hidden; break-after: page}'
            '.sheet:last-child {break-after: auto}</style>' + "".join(sheets), encoding="utf-8")
        result = work / f"batch{n}.pdf"
        subprocess.run([chrome, "--headless", "--disable-background-networking", "--no-pdf-header-footer",
                        f"--user-data-dir={work / 'chrome'}", f"--print-to-pdf={result}", source.as_uri()],
                       check=True, capture_output=True, timeout=180)
        with pymupdf.open(result) as pdf:
            if len(pdf) != len(batch):
                raise ValueError(f"Chromium rendered {len(pdf)} pages for a batch of {len(batch)}")
            out.insert_pdf(pdf, links=False)
    return out


def embed_plates(pdf: pymupdf.Document, entries: list[dict], work: Path) -> None:
    for n, parts in PLATES.items():
        crops = []
        for printed, box in parts:
            with Image.open(work / f"OEBPS/images/Page_{printed:03}.jpg") as im:
                if im.size != PAGE_SIZE:
                    raise ValueError(f"Unexpected plate dimensions on p. {printed}")
                crops.append(im.crop(box).convert("RGB"))
        plate = Image.new("RGB", (sum(im.width for im in crops), crops[0].height))
        x = 0
        for crop in crops:
            plate.paste(crop, (x, 0))
            x += crop.width
        image = work / "plate.jpg"
        plate.save(image, quality=95, subsampling=0)
        page = pdf[entries[n - 1]["pdf_pages"][0]]
        # Put the crop behind the opaque page bitmap. The library can extract the
        # crop by xref without changing the full-page preview.
        page.insert_image(page.rect, filename=str(image), overlay=False)


def stage(epub: Path, chrome: str) -> None:
    with ZipFile(epub) as z, TemporaryDirectory(prefix="wilson-", dir=config.BOOKS_DIR) as temp:
        work = Path(temp)
        pages = read_spine(z)
        entries = find_entries(pages)
        offsets = {}
        for entry in entries:
            first, last = entry["pdf_pages"]
            offsets.update({page: page - first for page in range(first, last + 1)})
        clean_dir = config.LIB_DIR / "clean_text" / BOOK_ID
        clean_pages, meta_pages = {}, {}
        counts: Counter[str] = Counter()
        for p, root in enumerate(pages, 1):
            kind, content = clean_page(root, p - 2, offsets.get(p))
            name = f"{p:04d}"
            clean_pages[name] = content
            meta_pages[name] = {"type": kind, "printed_page": str(p - 2) if p > 1 else None,
                                "method": "script", "read_by_model": False, "confidence": "high",
                                "issues": [], "corrections": []}
            counts[kind] += 1
        with render(z, pages, chrome, work) as pdf:
            embed_plates(pdf, entries, work)
            pdf.set_toc(bookmarks(entries))
            pdf.set_metadata({"title": config.BOOK_BY_ID[BOOK_ID]["title"], "author": "Matthew Wilson"})
            target = work / "Art_Unpacked.pdf"
            pdf.save(target, garbage=4, deflate=True)
        with pymupdf.open(target) as pdf:
            for entry in parse.parse_wilson(pdf):
                first, _ = entry["pdf_pages"]
                if not pdf[first - 1].get_text().strip() or not pdf[first - 1].get_images():
                    raise ValueError(f"Rendered PDF page {first} is missing text or layout assets")
        atomic_replace(target, config.BOOKS_DIR / target.name)
        clean_dir.mkdir(parents=True, exist_ok=True)
        for name, content in clean_pages.items():
            target = work / f"page_{name}.txt"
            target.write_text(content, encoding="utf-8")
            atomic_replace(target, clean_dir / target.name)
        catalogue.write_json(clean_dir / "meta.json", {
            "book_id": BOOK_ID, "format": 1, "generated": datetime.now(timezone.utc).isoformat(), "pages": meta_pages,
            "summary": {"pages": len(pages), "by_type": counts, "by_method": {"script": len(pages)}, "read_by_model": 0,
                        "residual_error_estimate": "Unquantified. Text supplied by the edition's XHTML.",
                        "known_gaps": ["Edition typos retained. Callouts use XHTML block order.",
                                       "Original artwork resolution is limited by the fixed-layout EPUB."]},
        })


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("epub", type=Path)
    cli.add_argument("--chrome", default="chromium", help="Chromium or Chrome executable")
    args = cli.parse_args()
    stage(args.epub, args.chrome)


if __name__ == "__main__":
    main()
