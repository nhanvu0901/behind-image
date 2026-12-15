"""Does a chapter title fit the chapter mark? (ID-MARK-01 and ID-MARK-02, the line "N. Title" of a chapter card.)

The engine sets that line in the bundled EB Garamond Regular at a cap height of `cap_pct` % of the frame height (4.5 by default) and
never wraps it. A line wider than MAX_W_PCT % of the frame width is made smaller, down to a cap height of CAP_FLOOR_PCT %; a line
still too wide at that floor is not drawn at all (the engine lists it as `identity_text_does_not_fit`; since BRIEF-1 the storyboard gate stops on it).
This module measures the same thing with Pillow alone, so the script step can warn about a title before any frame is rendered.

Measured on a 1920 x 1080 frame (2026-12-12): at the full size a title of about 45 to 50 characters in title case fits after "N. "
(about 30 when every letter is a wide capital such as W or M); past that the line shrinks, and past about 130 characters it is dropped.
Two to five everyday words (at most about 35 characters) always fit at the full size.
The constants mirror bti/engine/techniques/identity.py and style/gae/techniques.json; a test keeps them equal.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from .titles import mark_title

FRAME_W, FRAME_H = 1920, 1080
CAP_PCT = 4.5               # default `cap_pct` of ID-MARK-01 and ID-MARK-02 (style/gae/techniques.json)
CAP_FLOOR_PCT = 1.8         # TITLE_CAP_FLOOR of the engine: the smallest cap height a mark line is shrunk to
MAX_W_PCT = 88.0            # MAX_LINE_W_PCT of the engine: a line is never wider than this share of the frame
FONT_FILE = "EBGaramond-Regular.ttf"

FULL, SHRUNK, DROPPED = "full", "shrunk", "dropped"


def _font_path() -> Path:
    root = Path(os.environ.get("BTI_STYLE_ROOT", Path(__file__).resolve().parents[2] / "style"))
    return root / "gae" / "fonts" / FONT_FILE


@lru_cache(maxsize=None)
def _font(size: int):
    from PIL import ImageFont
    return ImageFont.truetype(str(_font_path()), size)


@lru_cache(maxsize=None)
def _cap_ratio() -> float:
    big = 2000
    return -_font(big).getbbox("H", anchor="ls")[1] / big


def _size(cap_pct: float) -> int:
    """The font size the engine uses for a cap height of `cap_pct` % of the frame height (same rounding as `_measure_glyph_line`)."""
    return max(6, int(round(cap_pct / 100.0 * FRAME_H / _cap_ratio())))


def line_width_pct(line: str, cap_pct: float = CAP_PCT) -> float:
    """Width of the drawn line in percent of the frame width, at the cap height `cap_pct`."""
    return _font(_size(cap_pct)).getlength(line) / FRAME_W * 100.0


def line_fit(line: str, cap_pct: float = CAP_PCT) -> str:
    """FULL when the line is drawn at its own size, SHRUNK when the engine makes it smaller to fit, DROPPED when it is not drawn."""
    if line_width_pct(line, cap_pct) <= MAX_W_PCT:
        return FULL
    if line_width_pct(line, min(cap_pct, CAP_FLOOR_PCT)) <= MAX_W_PCT:
        return SHRUNK
    return DROPPED


def title_fit(title: str, number: int = 1, cap_pct: float = CAP_PCT) -> str:
    """How the chapter title `title` (as the outline writes it, e.g. "THE MIRROR") fits the mark of chapter card `number`."""
    return line_fit(mark_title(number, title), cap_pct)


def font_available() -> bool:
    return _font_path().is_file()
