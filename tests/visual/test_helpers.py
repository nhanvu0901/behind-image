from bti.visual.helpers import moment_words, sentence_for_word, cast_member, show_matches, pool_shows, point_is_person


def test_small_arnolfini_details_inside_cast_regions_are_not_people():
    # Stored-pixel bounds reconstructed from the failed planning job.
    boxes = {
        "MAN_FULL": (115, 525, 2035, 4885),
        "MAN_UPPER": (638, 555, 2302, 2343),
        "WOMAN_FULL": (1920, 788, 3840, 5200),
        "CHAIR_CARVING": (2228, 840, 2688, 1628),
        "DATE_LINE": (1605, 1012, 2127, 1238),
        "BLUE_HEM": (2370, 3824, 2514, 4300),
        "BEADS_STRING": (1556, 1304, 1632, 1748),
        "ORANGE_SILL": (354, 2330, 450, 2398),
        "CHERRY_TREE": (292, 1269, 336, 1519),
        "WOMAN_SHOES": (1847, 3255, 2143, 3423),
        "GARGOYLE": (2192, 1952, 2284, 2096),
        "SAINT_CARVING": (2430, 934, 2506, 1142),
    }
    regions = {name: {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2,
                      "rx": (x1 - x0) / 2, "ry": (y1 - y0) / 2}
               for name, (x0, y0, x1, y1) in boxes.items()}
    cast = [
        {"kind": "person", "shown_by": [{"region": "MAN_FULL"}, {"region": "MAN_UPPER"}]},
        {"kind": "person", "shown_by": [{"region": "WOMAN_FULL"}]},
        {"kind": "person", "shown_by": [{"region": "CHAIR_CARVING"}]},
    ]
    assert [name for name in list(boxes)[4:] if point_is_person(name, cast, regions)] == []


def test_person_guard_requires_a_majority_of_the_target_and_a_quarter_of_the_cast_box():
    cast = [{"kind": "person", "shown_by": [{"region": "BUST"}, {"region": "EXPLICIT"}]}]
    regions = {
        "BUST": {"x": 50, "y": 50, "rx": 50, "ry": 50},
        "HEAD": {"x": 50, "y": 25, "rx": 25, "ry": 25},
        "HALF_OUTSIDE": {"x": 100, "y": 50, "rx": 25, "ry": 50},
        "MOSTLY_INSIDE": {"x": 94, "y": 50, "rx": 10, "ry": 10},
    }
    assert point_is_person("HEAD", cast, regions)
    assert point_is_person("EXPLICIT", cast, regions)
    assert not point_is_person("HALF_OUTSIDE", cast, regions)
    assert not point_is_person("MOSTLY_INSIDE", cast, regions)


def test_moment_words_and_speech_times():
    timing = {"words": [{"w": "The", "s": 0.1, "e": 0.3}, {"w": "river.", "s": 0.4, "e": 1.0}, {"w": "Next", "s": 1.2, "e": 1.5}]}
    assert moment_words({"w0": 0, "w1": 2}, timing) == (["The", "river."], 0.1, 1.0)
    assert sentence_for_word(timing, 1) == (0, 2)
    assert sentence_for_word(timing, 2) == (2, 3)


def test_cast_show_and_pool():
    cast = [{"id": "river", "shown_by": [{"region": "RIVER"}, {"picture": "P"}]}]
    assert cast_member(cast, "river") == cast[0]
    assert cast_member(cast, "missing") is None
    assert show_matches({"region": "RIVER"}, cast[0])
    assert not show_matches({"region": "SKY"}, cast[0])
    assert pool_shows({"assets": {"A": {}, "P": {"shows": ["river"]}}, "main_asset": "A"}) == {"P": ["river"]}


def test_word_helpers_reject_empty_or_out_of_range():
    import pytest
    timing = {"words": [{"w": "one.", "s": 0, "e": 2}]}
    with pytest.raises(ValueError):
        moment_words({"w0": 0, "w1": 0}, timing)
    with pytest.raises(IndexError):
        sentence_for_word(timing, 1)


def test_none_wanted_resolves_to_its_explicit_fallback():
    from bti.visual.helpers import resolve_show
    show = {"want": "w1", "else": {"region": "RIVER"}}
    assert resolve_show(show, [{"id": "w1", "status": "none"}]) == {"region": "RIVER"}
    assert resolve_show(show, [{"id": "w1", "status": "found", "picture": "P"}]) == {"picture": "P"}
    assert show == {"want": "w1", "else": {"region": "RIVER"}}
