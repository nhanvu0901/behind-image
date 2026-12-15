"""Is a picture the whole work? The tests shared by the main-painting search (`main_auto`) and the research job's first pass.

Three signs, each on its own:
- words: the picture's own words (file name, title, page title) add a word of a part or a copy to the known name of the work;
- shape: its width / height differs from the work's known size (from the library, or a museum's "H × W cm" line);
- look: a model that looked at the picture answered plainly whether it shows the whole work.

`verdict` puts them together. Any sign against wins; a picture passes only when no sign is against it and at least the words or the
look say yes. Nothing here fetches or calls a model, so it runs in tests and in any job.
"""
from __future__ import annotations

import math
import re

RATIO_TOLERANCE = 1.2               # a picture's width / height may differ this much from the work's

PARTIAL = re.compile(
    r"\b(?:details?|crop|cropped|cropping|fragments?|close[ -]?ups?|cutouts?|sections?|"
    r"(?:left|right|central|center|centre|middle|side|outer|inner|single) (?:wing|panel)|"
    r"(?:panel|wing) (?:[0-9]+|[ivx]+|one|two|three)|"
    r"copy|copies|replica|facsimile|after|workshop of|school of|version by|"
    r"reproduction (?:of another work|after)|detailansicht|ausschnitt|"
    r"detalle|detalhe|dettaglio|particolare|fragmento)\b"
)

# "82 × 60 cm", "82.2 x 60 cm", "H 82 cm, W 60 cm", "height 82 cm; width 60 cm", "82 by 60 cm"
_PAIR = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:cm|mm|in)?\s*(?:×|x|X|by)\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|in)\b")
_HEIGHT = re.compile(r"\b(?:h|height|hauteur|höhe|hoogte)\b\.?\s*:?\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|in)\b", re.I)
_WIDTH = re.compile(r"\b(?:w|width|l|largeur|breite|breedte)\b\.?\s*:?\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|in)\b", re.I)

OK, OFF, UNKNOWN = "ok", "off", "unknown"


def partial_word(text: str, name: str = "") -> str | None:
    """The word of a part or a copy in `text` once the known `name` of the work is taken out of it (a title may itself hold such a word),
    or None. `text` and `name` are compared as given: normalise both the same way first."""
    padded = f" {text or ''} "
    if name:
        padded = padded.replace(f" {name} ", " ")
    m = PARTIAL.search(padded)
    return m.group(0) if m else None


def shape(w: float, h: float, ratio: float | None, tolerance: float = RATIO_TOLERANCE) -> str:
    """`ok` when a w × h picture has the work's width / height (within `tolerance`), `off` when not, `unknown` when either is not known."""
    if not ratio or not (w and h) or w <= 0 or h <= 0:
        return UNKNOWN
    return OK if 1 / tolerance <= (w / h) / ratio <= tolerance else OFF


def shape_ok(w: float, h: float, ratio: float | None) -> bool:
    """True unless the shape is known to be off (an unknown work's size lets any picture pass, as before)."""
    if not ratio:
        return True
    return bool(w and h) and shape(w, h, ratio) == OK


def _num(text: str) -> float:
    return float(text.replace(",", "."))


def size_ratio(text: str) -> float | None:
    """The work's width / height from a museum's size line. Museums give height first ("82 × 60 cm" is 82 high, 60 wide), and so does this.
    None when no size is found or it is not a sensible one."""
    text = str(text or "")
    h = w = None
    m = _HEIGHT.search(text)
    n = _WIDTH.search(text)
    if m and n:
        h, w = _num(m.group(1)), _num(n.group(1))
    else:
        p = _PAIR.search(text)
        if p:
            h, w = _num(p.group(1)), _num(p.group(2))
    if not h or not w or not math.isfinite(h + w) or h <= 0 or w <= 0:
        return None
    r = w / h
    return r if 0.05 <= r <= 20 else None


def verdict(*, words: str | None = None, shape_sign: str = UNKNOWN, look: bool | None = None) -> dict:
    """Put the three signs together.

    words: the part or copy word found (None when none); shape_sign: OK / OFF / UNKNOWN; look: the looking model's plain yes (True) or
    no (False) to "is this the whole work", None when it did not answer plainly.
    -> {"whole": bool, "why": str, "signs": {...}}. Not whole when any sign is against; whole when none is against and the looking model
    said yes or the shape is known to fit; otherwise not whole ("not shown to be whole")."""
    signs = {"words": words, "shape": shape_sign, "look": look}
    if words:
        return {"whole": False, "why": f"its words name a part or a copy ({words})", "signs": signs}
    if shape_sign == OFF:
        return {"whole": False, "why": "its shape differs from the work's known size", "signs": signs}
    if look is False:
        return {"whole": False, "why": "the looking model says it is not the whole work", "signs": signs}
    if look is True or shape_sign == OK:
        return {"whole": True, "why": "", "signs": signs}
    return {"whole": False, "why": "nothing shows that it is the whole work", "signs": signs}
