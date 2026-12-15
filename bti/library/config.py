"""Paths and the fixed list of books of the library (no LLM, no network)."""
from __future__ import annotations

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BOOKS_DIR = REPO_ROOT / "books"
LIB_DIR = REPO_ROOT / "library"
PROJECTS_DIR = REPO_ROOT / "projects"

WORK_ID_RE = re.compile(r"([a-z0-9_]{1,40})/(\d{3})")
BOOK_ID_RE = re.compile(r"[a-z0-9_]{1,40}")

BOOKS = [
    dict(id="payne_gae", key="Great_Art_Explained", title="Great Art Explained", author="James Payne",
         pdf_type="digital", unit="chapter_per_artwork"),
    dict(id="hodge_aid", key="Art in detail", title="Art in Detail: 100 Masterpieces", author="Susie Hodge",
         pdf_type="scan", unit="fixed_spread"),
    dict(id="hagen_wgps", key="What Great Paintings Say", title="What Great Paintings Say, Vol. 2",
         author="Rose-Marie and Rainer Hagen", pdf_type="scan", unit="fixed_spread"),
    dict(id="grovier_nws", key="A_New_Way_of_Seeing", title="A New Way of Seeing", author="Kelly Grovier",
         pdf_type="digital", unit="chapter_per_artwork"),
    dict(id="brookehitching_mad", key="Madmans_Gallery", title="The Madman's Gallery",
         author="Edward Brooke-Hitching", pdf_type="digital", unit="short_entries"),
    dict(id="dasal_artcurious", key="ArtCurious", title="ArtCurious", author="Jennifer Dasal",
         pdf_type="digital", unit="themed_chapter"),
    dict(id="wilson_artunpacked", key="Art_Unpacked", title="Art Unpacked: 50 Works of Art: Uncovered, Explored, Explained",
         author="Matthew Wilson", pdf_type="digital", unit="fixed_spread", page_bitmap=(1200, 1433)),
    dict(id="millington_muse", key="Millington_Muse", title="Muse: Uncovering the Hidden Figures Behind Art History’s Masterpieces",
         author="Ruth Millington", pdf_type="digital", unit="chapter_per_artwork", artwork_images=False,
         include_source_notes=True),
]
TRUST_NOTE_LOW = "Bản dịch máy, không dùng làm nguồn sự kiện: văn xuôi thiếu tin cậy, nhiều tên riêng bị dịch sai."
# The note for a work whose machine-translated text was restored and reviewed (trust level `restored`, see restored.py).
TRUST_NOTE_RESTORED = ("Bản khôi phục từ bản dịch máy, đã rà soát: dùng được cho ý và mô tả; "
                       "số liệu, năm và trích dẫn phải có nguồn khác xác nhận.")
BOOK_BY_ID = {b["id"]: b for b in BOOKS}


def long_path(f: Path) -> Path:
    """A path the Windows API accepts when it is 260 characters or longer (the extended-length `\\\\?\\` prefix). Elsewhere, or
    when the path is short, the same path. Book file names run to 230 characters, so `books/<name>` can pass the limit."""
    s = str(f)
    if os.name == "nt" and len(s) >= 240 and not s.startswith("\\\\?\\"):
        return Path("\\\\?\\" + os.path.abspath(s))
    return f


def book_pdf(book_id: str) -> Path | None:
    key = BOOK_BY_ID[book_id]["key"]
    for f in sorted(BOOKS_DIR.glob("*.pdf")):
        if key in f.name:
            return long_path(f)
    return None


def book_dir(book_id: str) -> Path:
    return LIB_DIR / "books" / book_id
