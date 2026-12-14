"""Stage the fixed-layout Art Unpacked EPUB as a private PDF and clean-text pages.

Run with python -m tools.clean_text.digital.wilson EPUB --verbatim DIR --chrome CHROME.
Chromium retains the edition's layout and fonts. The transcriptions supply the library text.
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
    39: [(181, (95, 279, 1138, 1320))],
    43: [(201, (335, 253, 1141, 1326))],
    49: [(225, (306, 207, 1138, 1320))],
}
CARDS = {"captionr", "co-artist", "co-arttit", "co-date"}
PAGE_MARKER = re.compile(r"=== Page_(\d{3}) ===")
HEADING_MARKER = re.compile(r"^\[(title|callout|list|section)( [^\[\]]+)?\](?= )")
HEADING_MARKUP = {"title": "#", "callout": "##", "list": "##", "section": "##"}


def tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def label_text(node: ET.Element) -> str:
    parts = [node.text or ""]
    for child in node:
        parts.append(" " if tag(child) == "br" else label_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def readable(node: ET.Element) -> str:
    return " ".join(label_text(node).replace("\xad", "").split())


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
    entries = {}
    for root in pages[6:9]:  # cover + numbered XHTML up to the three entry contents pages
        for link in root.findall('.//{*}p[@class="toc-ct"]/{*}a'):
            number = int(re.match(r"\d+", readable(link))[0])
            if number not in parse.WILSON_ENTRIES:
                continue
            target = re.fullmatch(r"Page_(\d{3})\.xhtml(?:#sec\d+)?", link.attrib["href"])
            if target is None or number in entries:
                raise ValueError(f"Invalid or duplicate entry link: {link.attrib['href']}")
            printed = int(target[1])
            body = pages[printed + 1].find("{*}body")
            head = next(p for p in body.iter() if p.get("class") in {"chtitle", "chtitle2"})
            n, headline = readable(head).split(".", 1)
            if int(n) != number:
                raise ValueError(f"Entry {number} does not match its page heading")
            artist, title, year = [readable(p) for p in pages[printed + 2].iter() if p.get("class") in CARDS]
            if number == 18:
                title, year = "Office of the Dead (Spinola Hours)", year.removeprefix("Spinola Hours, ")
            entries[number] = dict(n=number, artist=artist, title=title, year=year.removeprefix("exhibited "),
                                   headline=headline.strip(), printed=printed)
    ordered = []
    for i, n in enumerate(parse.WILSON_ENTRIES):
        entry = entries[n]
        first = 2 + 4 * i
        ordered.append({**entry, "pdf_pages": [first, first + 3]})
    return ordered


def bookmarks(entries: list[dict]) -> list[list]:
    out = []
    for entry in entries:
        first = entry["pdf_pages"][0]
        out.append([1, f"{entry['n']:02d} {entry['title']}", first])
        out.extend([2, f"{field.title()}: {entry[field]}", first] for field in ("artist", "year", "headline"))
    return out


def read_transcription(path: Path, first_printed: int) -> dict[int, list[str]]:
    """Read exactly the four printed-page blocks, retaining the content lines verbatim."""
    pages = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if marker := PAGE_MARKER.fullmatch(line):
            printed = int(marker[1])
            if printed != first_printed + len(pages) or len(pages) == 4:
                raise ValueError(f"Unexpected page marker in {path.name}: {line}")
            pages[printed] = []
        elif pages:
            pages[printed].append(line)
        elif line.strip():
            raise ValueError(f"Text before the first page marker in {path.name}")
    if len(pages) != 4:
        raise ValueError(f"Expected four numbered pages in {path.name}, got {len(pages)}")
    return pages


def clean_page(lines: list[str]) -> tuple[str, str]:
    """Translate heading markers and supply the page type without editing their payloads."""
    kind = "body" if any(line.strip() and not line.startswith(("[meta]", "[caption]", "[credit]"))
                         for line in lines) else "plate"
    output = [f"[page-type] {kind}", ""]
    for line in lines:
        if marker := HEADING_MARKER.match(line):
            line = HEADING_MARKUP[marker[1]] + (marker[2] or "") + line[marker.end():]
        output.append(line)
    return kind, "\n".join(output) + "\n"


def read_transcriptions(directory: Path, entries: list[dict]) -> dict[int, list[str]]:
    paths = {}
    for path in sorted(directory.glob("*.txt")):
        match = re.fullmatch(r"(\d+)-.+\.txt", path.name)
        if match is None:
            raise ValueError(f"Unexpected transcription file name: {path.name}")
        n = int(match[1])
        if n in paths:
            raise ValueError(f"Multiple transcription files for entry {n}")
        paths[n] = path
    wanted = {entry["n"] for entry in entries}
    if set(paths) != wanted:
        raise ValueError(f"Transcriptions differ from the selection (missing {sorted(wanted - paths.keys())}, "
                         f"unexpected {sorted(paths.keys() - wanted)})")
    pages = {}
    for entry in entries:
        pages.update(read_transcription(paths[entry["n"]], entry["printed"]))
    return pages


def render(z: ZipFile, pages: list[ET.Element], chrome: str, work: Path) -> pymupdf.Document:
    # Extract only the edition's layout assets. No scripts or HTML from the archive run outside
    # the local print document's content security policy.
    images = {f"OEBPS/images/{PurePosixPath(node.attrib['src']).name}"
              for root in pages for node in root.findall(".//{*}img")}
    for name in z.namelist():
        path = PurePosixPath(name)
        if name in images or (path.parts[:2] in {("OEBPS", "styles"), ("OEBPS", "fonts")} and not name.endswith("/")):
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
    for entry in entries:
        crops = []
        for printed, box in PLATES[entry["n"]]:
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
        page = pdf[entry["pdf_pages"][0]]
        # Put the crop behind the opaque page bitmap. The library can extract the
        # crop by xref without changing the full-page preview.
        page.insert_image(page.rect, filename=str(image), overlay=False)


def stage(epub: Path, verbatim: Path, chrome: str) -> None:
    with ZipFile(epub) as z, TemporaryDirectory(prefix="wilson-", dir=config.BOOKS_DIR) as temp:
        work = Path(temp)
        spine = read_spine(z)
        entries = find_entries(spine)
        transcriptions = read_transcriptions(verbatim, entries)
        selected = [(spine[0], None)]
        for entry in entries:
            printed = entry["printed"]
            selected.extend((spine[page + 1], page) for page in range(printed, printed + 4))
        pages = [root for root, _ in selected]
        clean_dir = config.LIB_DIR / "clean_text" / BOOK_ID
        clean_pages, meta_pages = {}, {}
        counts: Counter[str] = Counter()
        for p, (_, printed) in enumerate(selected, 1):
            kind, content = ("front", "[page-type] front\n") if printed is None else clean_page(transcriptions[printed])
            name = f"{p:04d}"
            clean_pages[name] = content
            meta_pages[name] = {"type": kind, "printed_page": str(printed) if printed is not None else None,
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
                        "residual_error_estimate": "Unquantified. Transcription payloads are copied without editing.",
                        "known_gaps": ["The source files cover only the selected entries.",
                                       "Original artwork resolution is limited by the fixed-layout EPUB."]},
        })


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("epub", type=Path)
    cli.add_argument("--verbatim", type=Path, required=True, help="Directory of the 11 numbered transcriptions")
    cli.add_argument("--chrome", default="chromium", help="Chromium or Chrome executable")
    args = cli.parse_args()
    stage(args.epub, args.verbatim, args.chrome)


if __name__ == "__main__":
    main()
