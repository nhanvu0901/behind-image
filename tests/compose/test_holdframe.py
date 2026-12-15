"""Region and pointer regressions from the Arnolfini export."""

import pytest

from bti.engine.registry import load_bundle
from bti.engine.viewchecks import box_inside_frame, camera_at, cover_zoom, region_point_box, sharp_limit
from bti.scorecard.targets import load_targets

from test_facedrift import assert_centred_on_region
from test_leftfix4 import arnolfini, compose_moments


@pytest.mark.parametrize("move", ["hold", "push", "travel", "pull"])
def test_beads_frame_centres_the_whole_region_without_a_pointer(arnolfini, move):
    visual, picks = arnolfini
    asset = picks["assets"]["arnolfini"]
    beads = (1590, 1558, 43, 187)
    asset["regions"].update(
        BEADS_CLOSE=dict(zip(("x", "y", "rx", "ry"), beads)),
        MIRROR_WALL_WIDE={"x": 2074, "y": 1426, "rx": 555, "ry": 456},
    )
    visual["cast"].append({"id": "bead_strand", "kind": "thing", "shown_by": [{"region": "BEADS_CLOSE"}]})
    shots, _ = compose_moments(
        arnolfini,
        {"id": "m41", "show": {"region": "MIRROR_WALL_WIDE"}, "move": "push"},
        {"id": "m42", "show": {"region": "BEADS_CLOSE"}, "about": "bead_strand", "move": move},
    )
    shot = shots["m42"]
    assert not any(o["technique"] in ("AN-01", "X-HI-01") for o in shot["overlays"])
    end = shot["params"]["camera"][-1]
    assert_centred_on_region(end, beads)
    assert end["zoom"] == sharp_limit(asset["width"], asset["height"])
    if move == "hold":
        assert_centred_on_region(shot["params"]["camera"][0], beads)


@pytest.mark.parametrize("about", [None, "giovanni"])
def test_tall_figure_fills_the_frame_on_its_centre_or_subject_head(arnolfini, about):
    visual, picks = arnolfini
    asset = picks["assets"]["arnolfini"]
    figure = {"x": 1238, "y": 2662, "rx": 992, "ry": 2108}
    asset["regions"]["MAN_FIGURE"] = figure
    shots, _ = compose_moments(
        (visual, picks), {"id": "figure", "show": {"region": "MAN_FIGURE"}, "about": about}
    )
    keys = shots["figure"]["params"]["camera"]
    assert all(k["zoom"] >= cover_zoom(asset["width"], asset["height"]) for k in keys)
    end = keys[-1]
    if about:
        head = region_point_box(asset["regions"]["MAN_HEAD"])
        assert box_inside_frame(head, end["cx"], end["cy"], end["zoom"], tol=0.02)[0]
    else:
        assert end["cy"] == figure["y"]


def test_transition_from_whole_to_region_covers_the_frame_from_the_first_key(arnolfini):
    _, picks = arnolfini
    shots, _ = compose_moments(
        arnolfini,
        {"id": "whole", "show": {"whole": True}},
        {"id": "rug", "show": {"region": "RUG_CLOSE"}, "move": "push", "from": "previous"},
        spacing=8.0,
    )
    asset = picks["assets"]["arnolfini"]
    cover = cover_zoom(asset["width"], asset["height"])
    assert shots["whole"]["params"]["camera"][-1]["zoom"] < cover
    assert all(key["zoom"] >= cover for key in shots["rug"]["params"]["camera"])


def test_m33_omits_spotlight_whose_padded_box_would_fill_the_frame(arnolfini):
    shots, notes = compose_moments(
        arnolfini, {"id": "m33", "show": {"region": "RUG_CLOSE"}, "move": "push", "about": "rug",
                    "say": [{"point": [{"region": "RUG", "word": 1}]}]},
    )
    end = shots["m33"]["params"]["camera"][-1]
    rug = arnolfini[1]["assets"]["arnolfini"]["regions"]["RUG"]
    margin = load_bundle("gae").style["compose"]["pointer_dim_margin"]
    assert 2 * rug["ry"] * end["zoom"] * margin >= 1080
    assert not any(o["params"].get("at") == "RUG" for o in shots["m33"]["overlays"])
    assert any(n.get("region") == "RUG" and n.get("reason") == "fills" for n in notes)


def test_m40_retains_a_spotlight_within_the_scorecard_height_limit(arnolfini):
    shots, _ = compose_moments(
        arnolfini, {"id": "m40", "show": {"region": "CHERRY_TREE"}, "about": "cherry_tree",
                    "say": [{"point": [{"region": "CHERRY_TREE", "word": 1}]}]},
    )
    shot = shots["m40"]
    spotlight, = [o for o in shot["overlays"] if o["technique"] in ("AN-01", "X-HI-01")]
    assert spotlight["technique"] == "X-HI-01"
    assert spotlight["params"]["at"] == "CHERRY_TREE"
    keys = [(k["at"]["rel"] * 5.0, k["cx"], k["cy"], k["zoom"], k["ease"])
            for k in shot["params"]["camera"]]
    start = spotlight["start"]["t"]
    end = start + spotlight["dur"]
    peak = max(camera_at(keys, start)[2], camera_at(keys, end)[2],
               *(k[3] for k in keys if start < k[0] < end))
    assert 2 * spotlight["params"]["ry"] * peak / 1080 <= load_targets("gae")["mark_max_height_pct"] + 1e-9


def test_pull_starts_centred_on_its_named_source_region(arnolfini):
    shots, _ = compose_moments(
        arnolfini, {"id": "pull", "show": {"region": "RUG_CLOSE"}, "move": "pull", "from": "RUG"},
        spacing=8.0,
    )
    shot = shots["pull"]
    start = shot["params"]["camera"][0]
    assert_centred_on_region(start, (2034, 3690, 186, 432))
    assert start["zoom"] > shot["params"]["camera"][-1]["zoom"]
