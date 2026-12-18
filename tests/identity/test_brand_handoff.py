"""The handoff to the channel card after a whole-painting view."""
from __future__ import annotations

import copy

import pytest

from bti.draft.zones import whole_camera
from bti.engine import registry, storyboard, techniques  # noqa: F401
from bti.engine.timing import Timing
from bti.identity import apply_identity, read


def pose(key):
    return key["cx"], key["cy"], key["zoom"]


def key(at, camera):
    cx, cy, zoom = camera
    return {"at": {"rel": at}, "cx": cx, "cy": cy, "zoom": zoom, "ease": "linear"}


@pytest.fixture
def scene():
    bundle = registry.load_bundle("gae")
    timing = Timing({"duration": 41.6, "words": [{"w": "Opening", "s": 2.0, "e": 2.5}]})
    canvas = {"w": 1920, "h": 1080, "fps": 30}
    fit = pose(whole_camera(3840, 5252, canvas, read(bundle.style).fit_pct)[0])
    detail = (1920, 1644, 0.5)

    def shot(sid, start, technique, keys, region=False):
        slots = {"image": {"asset": "main"}}
        if region:
            slots["image"]["region"] = "r1"
        params = bundle.param_defaults(technique)
        params["camera"] = keys
        return {"id": sid, "start": {"t": start}, "technique": technique,
                "slots": slots, "params": params, "intent": "explore",
                "overlays": [], "transition_in": None, "locked": False,
                "source": "agent", "note": ""}

    shots = [
        shot("s0000", 0.0, "STATIC-01", [key(0, fit), key(1, fit)]),
        shot("s0001", 8.4, "CAM-01", [key(0, detail), key(1, detail)], True),
        shot("s0002", 15.2, "CAM-03", [key(0, detail), key(0.75, (fit[0], fit[1], 0.206)), key(1, fit)]),
        shot("s0003", 24.0, "CAM-01", [key(0, detail), key(0.435, detail)], True),
        {"id": "s0004", "start": {"t": 32.5}, "technique": "X-CARD-02",
         "intent": "structure", "slots": {}, "params": {}, "overlays": [],
         "transition_in": None, "locked": False, "source": "agent", "note": ""},
    ]
    board = {"schema": "bti.storyboard/1", "style": "gae", "canvas": canvas,
             "assets": {"main": {"kind": "image", "file": "main.jpg", "width": 3840, "height": 5252,
                                 "regions": {"r1": {"x": 1920, "y": 1644, "rx": 100, "ry": 100}}}},
             "shots": shots, "end": {"t": 41.6}}

    def apply(doc):
        return apply_identity(doc, "raking", bundle.style, timing, {"main_asset": "main"},
                              defaults=bundle.param_defaults)

    return board, apply, bundle, timing, fit


def test_whole_view_continues_into_card(scene):
    board, apply, bundle, timing, fit = scene
    result, report = apply(board)
    previous, shot, card = result["shots"][-3:]
    assert previous == board["shots"][-3]
    assert shot["technique"] == "STATIC-01"
    assert shot["slots"] == {"image": {"asset": "main"}}
    assert [k["at"] for k in shot["params"]["camera"]] == [{"rel": 0.0}, {"rel": 1.0}]
    assert all(pose(k) == fit for k in shot["params"]["camera"])
    assert pose(card["params"]["camera"][0]) == fit
    assert shot["id"] in report["changed"]
    assert any(s["shot"] == shot["id"] and s["reason"] == "already_whole" for s in report["skipped"])
    assert not [i for i in storyboard.validate(result, timing, bundle) if i["level"] == "error"]


def test_single_region_view_keeps_pullback(scene):
    board, apply, _, _, fit = scene
    del board["shots"][-3]
    result, _ = apply(board)
    shot = result["shots"][-2]
    original = board["shots"][-2]
    assert shot["technique"] == original["technique"]
    assert shot["slots"] == original["slots"]
    assert shot["params"]["camera"][:-1] == original["params"]["camera"]
    assert pose(shot["params"]["camera"][-1]) == fit


@pytest.mark.parametrize("technique", ["AN-01", "X-HI-01", "KEY-01", "DOC-01", "NUM-01", "X-ANN-01", "X-ANN-02"])
def test_marked_view_keeps_pullback(scene, technique):
    board, apply, bundle, _, fit = scene
    shot = board["shots"][-2]
    shot["overlays"] = [{"id": "o1", "technique": technique, "start": {"t": 24.5}, "dur": 3.0,
                         "slots": {}, "params": bundle.param_defaults(technique)}]
    result, _ = apply(board)
    actual = result["shots"][-2]
    assert actual["technique"] == shot["technique"]
    assert actual["slots"] == shot["slots"]
    assert actual["overlays"] == shot["overlays"]
    assert actual["params"]["camera"][:-1] == shot["params"]["camera"]
    assert pose(actual["params"]["camera"][-1]) == fit


def test_reapplication_is_identical(scene):
    board, apply, _, _, _ = scene
    original = copy.deepcopy(board)
    once, _ = apply(board)
    twice, report = apply(once)
    assert board == original
    assert twice == once
    assert report["changed"] == []


@pytest.mark.parametrize("change", ["locked", "other_asset", "magnifier"])
def test_protected_view(scene, change):
    board, apply, bundle, _, fit = scene
    shot = board["shots"][-2]
    if change == "locked":
        shot["locked"] = True
    elif change == "other_asset":
        board["assets"]["other"] = copy.deepcopy(board["assets"]["main"])
        shot["slots"]["image"]["asset"] = "other"
    else:
        shot["technique"] = "X-LAY-02"
        shot["params"] = {**bundle.param_defaults("X-LAY-02"), "camera": shot["params"]["camera"]}
    result, _ = apply(board)
    actual = result["shots"][-2]
    if change == "magnifier":
        expected = copy.deepcopy(shot)
        expected["params"]["camera"].append(key(1, fit))
        expected["source"] = "identity"
        assert actual == expected
    else:
        assert actual == shot


def test_near_fit_preserves_both_handoff_poses(scene):
    board, apply, _, _, fit = scene
    near = (fit[0] + 0.5, fit[1] - 0.5, fit[2] * 0.998)
    board["shots"][-3]["params"]["camera"][-1] = key(1, near)
    result, _ = apply(board)
    camera = result["shots"][-2]["params"]["camera"]
    assert [pose(k) for k in camera] == [near, fit]


def test_still_whole_opening_keeps_pullback(scene):
    board, apply, _, _, fit = scene
    del board["shots"][1:3]          # the opening shot holds the whole painting; the region shot follows it
    result, report = apply(board)
    shot, original = result["shots"][-2], board["shots"][-2]
    assert shot["technique"] == original["technique"]
    assert shot["slots"] == original["slots"]
    assert pose(shot["params"]["camera"][-1]) == fit
    assert not any(s["reason"] == "already_whole" for s in report["skipped"])


def test_structure_shot_between_is_passed_over(scene):
    board, apply, _, _, fit = scene
    board["shots"][3]["start"] = {"t": 26.0}
    board["shots"].insert(3, {"id": "s0005", "start": {"t": 24.0}, "technique": "X-CARD-01", "intent": "structure",
                              "slots": {}, "params": {"title": "Part"}, "overlays": [], "transition_in": None,
                              "locked": False, "source": "agent", "note": ""})
    result, report = apply(board)
    shot = result["shots"][-2]
    assert shot["technique"] == "STATIC-01"
    assert all(pose(k) == fit for k in shot["params"]["camera"])
