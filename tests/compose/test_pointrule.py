"""The pointer ladder measures the target at the word's camera pose."""
import pytest

from bti.compose.composer import _box_visible_during
from bti.compose.pointer import classify
from bti.style_defaults import DEFAULT_STYLE

CFG = {"pointer_fills": .45, "pointer_ring": .20, "pointer_dim_aspect": 2.0, "pointer_min_s": 1.5, "pointer_early_s": .7, "pointer_max_s": 6.0}


def test_pointer_ladder():
    pose = (500, 500, 1)
    assert classify((490, 490, 510, 510), pose, False, CFG)[0] == "ring"
    assert classify((390, 450, 610, 550), pose, False, CFG)[0] == "dim"
    assert classify((200, 200, 800, 800), pose, False, CFG)[0] == "fills"
    assert classify((490, 490, 510, 510), pose, True, CFG)[0] == "person"
    assert classify((2000, 490, 2020, 510), pose, True, CFG)[0] == "outside"
    assert classify((400, 495, 600, 505), pose, False, CFG)[0] == "ring"
    assert classify((350, 495, 650, 505), pose, False, CFG)[0] == "dim"


def test_group_window_starts_at_each_word_and_shares_ending():
    from bti.compose.pointer import window
    starts, end = window([10, 10.5, 11], 8, 12, 12, 13, CFG)
    assert starts == [10, 10.5, 11] and end == 13


def test_late_pointer_uses_early_allowance_before_extending_cut():
    from bti.compose.pointer import window
    starts, end = window([10], 8, 11, 12, 13, CFG)
    assert starts == [9.5] and end == 11
    starts, end = window([10], 9.8, 10.5, 12, 12, CFG)
    assert starts == [9.8] and end == 11.3


def test_person_mark_guard_ignores_region_names_and_protects_cast_head_geometry():
    from bti.compose.composer import _mark_is_person
    regions = {
        "WOMAN_HEAD": {"x": 500, "y": 200, "rx": 60, "ry": 80},
        "HEAD_DETAIL": {"x": 500, "y": 200, "rx": 30, "ry": 40},
        "woman_hand": {"x": 500, "y": 500, "rx": 10, "ry": 10},
        "FINGERS_REST": {"x": 500, "y": 500, "rx": 10, "ry": 10},
    }
    cast = [{"kind": "person", "shown_by": [{"region": "WOMAN_HEAD"}]}]
    assert _mark_is_person("HEAD_DETAIL", cast, regions)
    assert _mark_is_person("woman_hand", cast, regions) is False
    assert _mark_is_person("FINGERS_REST", cast, regions) is False
    assert _mark_is_person("woman_hand", [], regions) is False
    assert _mark_is_person("FINGERS_REST", [], regions) is False
    figure_cast = [{"kind": "person", "shown_by": [{"region": "WOMAN_FIGURE"}]}]
    regions["WOMAN_FIGURE"] = {"x": 500, "y": 500, "rx": 200, "ry": 300}
    assert _mark_is_person("woman_hand", figure_cast, regions) is False
    assert _mark_is_person("FINGERS_REST", figure_cast, regions) is False


def test_tall_narrow_bed_counts_as_full_by_the_size_threshold():
    from bti.engine.registry import load_bundle
    config = load_bundle("gae").style["compose"]
    kind, size = classify((400, 67.5, 600, 1012.5), (500, 540, 1), False, config)
    assert size == 0.875
    assert kind == "fills"


def test_small_long_candle_gets_a_ring():
    kind, size = classify((486, 420, 514, 580), (500, 500, .667), False, CFG)
    assert size < .20 and kind == "ring"


@pytest.mark.parametrize(("percent", "visible"), [(89, False), (90, True), (100, True)])
def test_mark_visibility_threshold_during_hold(percent, visible):
    config = DEFAULT_STYLE["compose"]
    box = (0, 100, 100, 200)
    camera = [(0, 960, 540, 1, "linear"), (1, 1060 - percent, 540, 1, "linear")]
    assert _box_visible_during(box, camera, 0, 1, config["mark_visible_area_share"]) is visible


def test_partly_visible_dim_uses_tolerance_and_ring_still_needs_whole_box():
    config = DEFAULT_STYLE["compose"]
    pose = (960, 540, 1)
    assert classify((-30, 100, 270, 200), pose, False, config)[0] == "dim"
    assert classify((-10, 100, 90, 200), pose, False, config)[0] == "outside"
    assert classify((0, 100, 100, 200), pose, False, config)[0] == "ring"
