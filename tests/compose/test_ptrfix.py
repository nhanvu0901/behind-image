"""Pointer regressions using recorded Arnolfini region geometry."""

import pytest

from bti.engine.viewchecks import box_inside_frame, camera_at, cover_zoom, region_point_box, sharp_limit

from test_leftfix4 import ROGIER, arnolfini, compose_moments


def test_explicit_point_on_close_view_has_its_own_cue_before_a_later_label(arnolfini):
    _, picks = arnolfini
    picks["assets"]["arnolfini"]["regions"].update(
        PATTENS={"x": 298, "y": 4836, "rx": 294, "ry": 328, "tight": True},
        FLOOR_SHOES={"x": 1082, "y": 4206, "rx": 1082, "ry": 969},
    )
    shots, _ = compose_moments(
        arnolfini,
        {"id": "m18", "show": {"region": "PATTENS"}, "move": "push", "from": "whole",
         "say": [{"point": [{"region": "PATTENS", "word": 2}]}]},
        {"id": "m19", "show": {"region": "PATTENS"}},
        {"id": "m20", "show": {"region": "PATTENS"}},
        {"id": "m21", "show": {"picture": ROGIER}},
        {"id": "m22", "show": {"region": "FLOOR_SHOES"}, "move": "push", "from": "whole",
         "say": [{"labels": [{"region": "PATTENS", "text": "His overshoes", "word": 17}]}]},
    )
    assert list(shots) == ["m18", "m21", "m22"]
    (mark,) = [o for o in shots["m18"]["overlays"] if o["technique"] in ("AN-01", "X-HI-01")]
    assert mark["params"]["at"] == "PATTENS"
    assert mark["start"]["t"] == pytest.approx(2.5, abs=0.8)
    (label,) = [o for o in shots["m22"]["overlays"] if o["technique"] == "KEY-01"]
    assert label["params"]["labels"][0]["ref"] == "PATTENS"


def test_fitted_region_keeps_its_part_whole_at_the_pointer_word(arnolfini):
    _, picks = arnolfini
    asset = picks["assets"]["arnolfini"]
    regions = asset["regions"]
    regions.update(
        BEADS_AND_GLASS={"x": 1824, "y": 1639, "rx": 280, "ry": 147},
        BEADS={"x": 1594, "y": 1528, "rx": 36, "ry": 218, "tight": True},
    )
    shots, _ = compose_moments(
        arnolfini,
        {"id": "m28", "show": {"region": "BEADS_AND_GLASS"}, "move": "push", "from": "whole",
         "say": [{"point": [{"region": "BEADS", "word": 2}]}]},
    )
    shot = shots["m28"]
    assert shot["slots"]["image"]["region"] == "BEADS_AND_GLASS"
    keys = [(k["at"]["rel"] * 5, k["cx"], k["cy"], k["zoom"], k["ease"])
            for k in shot["params"]["camera"]]
    for t in (2.5, 5.0):
        pose = camera_at(keys, t)
        for name in ("BEADS_AND_GLASS", "BEADS"):
            assert box_inside_frame(region_point_box(regions[name]), *pose, tol=0)[0], (name, t, pose)
        assert cover_zoom(asset["width"], asset["height"]) <= pose[2] <= sharp_limit(asset["width"], asset["height"])
    (mark,) = [o for o in shot["overlays"] if o["technique"] in ("AN-01", "X-HI-01")]
    assert mark["params"]["at"] == "BEADS"
    assert mark["start"]["t"] == pytest.approx(2.5, abs=0.8)


def test_visible_part_that_fills_a_context_view_needs_no_mark(arnolfini):
    _, picks = arnolfini
    picks["assets"]["arnolfini"]["regions"].update(
        SILL_STILL_LIFE={"x": 370, "y": 2594, "rx": 106, "ry": 278},
        ORANGES={"x": 362, "y": 2596, "rx": 88, "ry": 265, "tight": True},
    )
    shots, notes = compose_moments(
        arnolfini,
        {"id": "m38", "show": {"region": "SILL_STILL_LIFE"}, "move": "push", "from": "whole",
         "say": [{"point": [{"region": "ORANGES", "word": 2}]}]},
    )
    assert not any(o["params"].get("at") == "ORANGES" for o in shots["m38"]["overlays"])
    assert any(n.get("region") == "ORANGES" and n.get("reason") == "fills" for n in notes)
