"""Fix 4-A: how a chapter title fits the chapter mark, measured without the engine, and kept equal to the engine's own rules."""
import json
from pathlib import Path

import pytest

from bti.identity import markfit

ROOT = Path(__file__).resolve().parents[2]


def test_the_constants_are_the_engines():
    from bti.engine.techniques import identity as eng
    assert markfit.MAX_W_PCT == eng.MAX_LINE_W_PCT
    assert markfit.CAP_FLOOR_PCT == eng.TITLE_CAP_FLOOR
    techs = json.loads((ROOT / "style" / "gae" / "techniques.json").read_text(encoding="utf-8"))
    items = techs if isinstance(techs, list) else techs.get("techniques", techs)
    items = items if isinstance(items, list) else list(items.values())
    for tid in ("ID-MARK-01", "ID-MARK-02"):
        spec = next(t for t in items if isinstance(t, dict) and t.get("id") == tid)
        assert {p["name"]: p.get("default") for p in spec["params"]}["cap_pct"] == markfit.CAP_PCT


@pytest.mark.parametrize("cap", [markfit.CAP_PCT, markfit.CAP_FLOOR_PCT])
def test_the_measure_matches_the_engines_measure(cap):
    from bti.engine.techniques.identity import _measure_glyph_line
    for line in ("5. Steam Takes Over", "12. A Wedding That May Never Have Happened", "3. " + "Wealth Worn With Restraint " * 6):
        fit = _measure_glyph_line(line, "eb_regular", markfit.CAP_PCT, 0.0, markfit.MAX_W_PCT, markfit.FRAME_W, markfit.FRAME_H,
                                  kern=False, min_cap_pct=markfit.CAP_FLOOR_PCT)
        size_full = markfit._size(markfit.CAP_PCT)
        want = markfit.DROPPED if fit is None else (markfit.FULL if fit[4] == size_full else markfit.SHRUNK)
        assert markfit.line_fit(line) == want, line


def test_short_titles_fit_long_ones_shrink_and_very_long_ones_are_dropped():
    assert markfit.title_fit("STEAM TAKES OVER", 2) == markfit.FULL
    assert markfit.title_fit("A WEDDING THAT MAY NEVER HAVE HAPPENED", 4) == markfit.FULL           # seven words still fit
    assert markfit.title_fit("THE MERCHANT WHO WANTED TO BE SEEN BY THE WHOLE OF BRUGES AND BEYOND", 4) == markfit.SHRUNK
    assert markfit.title_fit("WORD " * 40, 4) == markfit.DROPPED


def test_about_forty_five_characters_fit_at_full_size():
    # the measured limit the report gives: a title of about 45 characters in title case still fits at the card's own size
    assert markfit.title_fit("WHY THE GREEN DRESS COST A FORTUNE TO MAKE", 12) == markfit.FULL             # 42 characters
    assert markfit.title_fit("WHAT THE MERCHANT WANTED HIS VISITORS TO SEE", 12) == markfit.FULL          # 44 characters
