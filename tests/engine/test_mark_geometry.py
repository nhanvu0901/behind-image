"""Shared thresholds for screen-space marks."""

import pytest

from bti.engine.viewchecks import mark_band, visible_mark_box
from bti.style_defaults import DEFAULT_STYLE


CONFIG = DEFAULT_STYLE["compose"]


def test_mark_bands_use_ring_span_and_fill_area():
    ring = 1080 * CONFIG["pointer_ring"]
    assert mark_band((0, 0, ring, 30), CONFIG) == "small"
    assert mark_band((0, 0, ring + 1, 30), CONFIG) == "large"
    assert mark_band((0, 0, 1919, 1079), CONFIG) == "fills"
    assert mark_band((0, 0, 1919, 1080), CONFIG) == "fills"
    assert mark_band((0, 0, 1920, 40), CONFIG) == "large"
    early_fill = 1080 * CONFIG["pointer_fills"]
    assert mark_band((0, 0, 150, 730), CONFIG) == "large"
    for pointer_word in (True, False):
        assert mark_band((0, 0, early_fill - 1, early_fill), CONFIG, pointer_word=pointer_word) == "large"
        assert mark_band((0, 0, early_fill, early_fill), CONFIG, pointer_word=pointer_word) == "fills"


@pytest.mark.parametrize(("left", "expected"), [(11, None), (10, (0, 20, 90, 120)), (0, (0, 20, 100, 120))])
def test_mark_visibility_returns_the_clipped_box_at_90_percent(left, expected):
    assert visible_mark_box((-left, 20, 100 - left, 120), CONFIG["mark_visible_area_share"]) == expected


def test_mark_visibility_measures_area_across_both_axes():
    assert visible_mark_box((-6, -6, 94, 94), CONFIG["mark_visible_area_share"]) is None
