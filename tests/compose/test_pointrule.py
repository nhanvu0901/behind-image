"""The pointer ladder measures the target at the word's camera pose."""
from bti.compose.pointer import classify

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


def test_named_hand_is_person_even_if_cast_only_names_figure():
    from bti.compose.composer import _mark_is_person
    regions = {"WOMAN_FIGURE": {"x": 500, "y": 500, "rx": 200, "ry": 300},
               "WOMAN_HAND": {"x": 500, "y": 500, "rx": 10, "ry": 10}}
    cast = [{"kind": "person", "shown_by": [{"region": "WOMAN_FIGURE"}]}]
    assert _mark_is_person("WOMAN_HAND", cast, regions)


def test_named_person_part_is_protected_even_without_cast_entry():
    from bti.compose.composer import _mark_is_person
    assert _mark_is_person("WOMAN_HAND", [], {"WOMAN_HAND": {"x": 1, "y": 1, "rx": 1, "ry": 1}})


def test_tall_narrow_bed_counts_as_full_by_the_size_threshold():
    from bti.engine.registry import load_bundle
    config = load_bundle("gae").style["compose"]
    kind, size = classify((400, 67.5, 600, 1012.5), (500, 540, 1), False, config)
    assert size == 0.875
    assert kind == "fills"


def test_small_long_candle_gets_a_ring():
    kind, size = classify((486, 420, 514, 580), (500, 500, .667), False, CFG)
    assert size < .20 and kind == "ring"
