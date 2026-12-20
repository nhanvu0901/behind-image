"""Framing a named thing within a larger annotated view."""
from copy import deepcopy

import pytest

from bti.compose import compose
from bti.engine.camera_motion import frame_rect
from bti.visual.views import visible_share


BOXES = {
    "HEAD_A": (648, 572, 1528, 1362),
    "HEAD_B": (2686, 896, 3406, 1796),
    "VIEW": (1542, 1018, 2258, 1886),
    "THING": (1544, 1308, 1636, 1750),
    "OTHER": (1632, 1258, 2256, 1874),
}


def region(box):
    l, t, r, b = box
    return dict(x=(l + r) / 2, y=(t + b) / 2, rx=(r - l) / 2, ry=(b - t) / 2)


def scene(*, pointed=True, person=False, fit=False):
    boxes = dict(BOXES)
    if fit:
        boxes["VIEW"] = (1542, 1250, 2258, 1886)
        boxes["THING"] = (1800, 1308, 1892, 1750)
        boxes["HEAD_A"] = (0, 572, 600, 1362)
        boxes["HEAD_B"] = (3240, 896, 3840, 1796)
    asset = dict(width=3840, height=5253, regions={n: region(b) for n, b in boxes.items()})
    picks = {"main_asset": "painting", "assets": {"painting": asset}}
    cast = [
        {"id": "object", "kind": "thing", "shown_by": [{"region": "THING"}, {"region": "VIEW"}]},
        {"id": "figure", "kind": "person", "shown_by": [{"region": "HEAD_B"}]},
    ]
    if person:
        cast[1]["shown_by"].append({"region": "VIEW"})
    words, beats, moments = [], [], []
    for i, (mid, show) in enumerate([("opening", {"whole": True}), ("detail", {"region": "VIEW"}),
                                     ("held", {"region": "VIEW"}), ("end", {"whole": True})]):
        w0 = len(words)
        words.extend({"w": word, "s": 8*i + 2*j, "e": 8*i + 2*j + 1.9}
                     for j, word in enumerate(("Look", "at", "this", "detail.")))
        beats.append(dict(id=mid, w0=w0, w1=len(words)))
        moments.append(dict(id=mid, line=mid, w0=w0, w1=len(words), show=show,
                            move="push" if mid == "detail" else "hold", **{"from": "previous"},
                            about=("figure" if person else "object") if mid in ("detail", "held") else None,
                            say=[{"point": [{"region": "THING", "word": w0+1}]}] if pointed and mid == "detail" else []))
    return {"cast": cast, "heads": ["HEAD_A", "HEAD_B"], "moments": moments}, {"words": words, "beats": beats, "duration": 32}, picks


def run(data, style=None):
    doc, notes = compose(*data, style or {"id": "gae"})
    return {s["moment"]: s for s in doc["shots"]}, notes


def pose(key):
    return key["cx"], key["cy"], key["zoom"]


@pytest.mark.parametrize("pointed", [True, False])
def test_thing_and_other_region_fit_between_heads(pointed):
    shots, notes = run(scene(pointed=pointed))
    keys = shots["detail"]["params"]["camera"]
    assert keys[0]["zoom"] == pytest.approx(1.66, abs=.02)
    if pointed:
        from bti.engine.viewchecks import camera_at

        spotlight = next(o for o in shots["detail"]["overlays"] if o["technique"] == "X-HI-01" and o["params"]["at"] == "THING")
        assert spotlight["params"]["shape"] == "rect"
        start = spotlight["start"]["t"]
        stop = start + spotlight["dur"]
        camera = [(8 + k["at"]["rel"] * 8, *pose(k), k["ease"]) for k in keys]
        peak = max(camera_at(camera, start)[2], camera_at(camera, stop)[2],
                   *(k[3] for k in camera if start < k[0] < stop))
        assert 2 * spotlight["params"]["ry"] * peak <= .30 * 1080 + 1e-6
    for key in keys:
        frame = frame_rect(pose(key))
        assert frame[0] >= 1528 - 1e-6 and frame[2] <= 2686 + 1e-6
        for name in ("THING", "OTHER"):
            assert visible_share(BOXES[name], frame) == pytest.approx(1)
        for name in ("HEAD_A", "HEAD_B"):
            assert visible_share(BOXES[name], frame) == pytest.approx(0)
    if "held" in shots:
        held_keys = shots["held"]["params"]["camera"]
        assert pose(held_keys[0]) == pose(keys[-1])
        for key in held_keys:
            frame = frame_rect(pose(key))
            assert all(visible_share(BOXES[name], frame) == pytest.approx(1) for name in ("THING", "OTHER"))
            assert all(visible_share(BOXES[name], frame) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))
    else:
        assert any(n["moment"] == "held" and "joined into detail" in n["what"] for n in notes)
    assert any(n["rule"] == "C3" and "planned view is shown in part" in n["what"] for n in notes)


@pytest.mark.parametrize("person,fit", [(True, False), (False, True)])
def test_person_or_already_fitting_view_keeps_original_camera(person, fit, monkeypatch):
    data = scene(person=person, fit=fit)
    shots, notes = run(deepcopy(data))
    from bti.compose import detail
    monkeypatch.setattr(detail, "reframe_thing", lambda *args, **kwargs: None)
    previous, _ = run(deepcopy(data))
    assert shots["detail"]["params"]["camera"] == previous["detail"]["params"]["camera"]
    assert not any("planned view is shown in part" in n["what"] for n in notes)
    assert shots["detail"]["slots"]["image"]["region"] == "VIEW"


@pytest.mark.parametrize("long_hold", [False, True])
def test_separate_planned_hold_starts_at_previous_push_end(long_hold):
    data = scene(fit=True)
    # Keep THING near the locator threshold so scheduling leaves detail and held separate
    # while the settled camera remains too close for the magnifier.
    data[2]["assets"]["painting"]["regions"]["THING"] = region((1800, 1500, 1892, 1620))
    detail, held = data[0]["moments"][1:3]
    detail["about"] = held["about"] = None
    style = {"id": "gae", "quality": {"painting_hold_max_s": 4}} if long_hold else None
    shots, _ = run(data, style)
    push_keys = shots["detail"]["params"]["camera"]
    hold_keys = shots["held"]["params"]["camera"]
    assert pose(push_keys[0]) != pose(push_keys[-1])
    assert pose(hold_keys[0]) == pose(push_keys[-1])
    assert shots["held"]["transition_in"] is None
    if long_hold:
        assert pose(hold_keys[-1]) != pose(hold_keys[0])
    else:
        assert all(pose(k) == pose(hold_keys[0]) for k in hold_keys)


def test_head_free_search_prefers_centre_clear_of_outer_tenth():
    from bti.compose.detail import centre_at_edge, reframe_thing

    boxes = {**BOXES, "VIEW": (1411, 0, 2507, 1068), "THING": (1610, 260, 1650, 430)}
    asset = dict(width=3840, height=5253, heads=["HEAD_A", "HEAD_B"],
                 regions={n: region(b) for n, b in boxes.items()})
    old = (2324.5, 448, 1920 / 1593)
    new = reframe_thing(old, asset, (0, 0, 3840, 5253), boxes["VIEW"], boxes["THING"])
    assert new is not None
    assert not centre_at_edge(boxes["THING"], new)
    crop = frame_rect(new)
    assert visible_share(boxes["THING"], crop) == pytest.approx(1)
    assert all(visible_share(boxes[name], crop) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))


@pytest.mark.parametrize("reading", [False, True])
def test_single_label_or_reading_can_reframe_a_corner_thing(reading):
    from bti.compose.detail import labels_fit, centre_at_edge

    data = scene()
    detail = data[0]["moments"][1]
    box = (1660, 1308, 1752, 1750)
    data[2]["assets"]["painting"]["regions"]["THING"] = region(box)
    detail["say"] = [{"read": {"region": "THING", "word": 5, "text": "A line"}}] if reading else [
        {"labels": [{"region": "THING", "word": 5, "text": "Part"}]}]
    shots, notes = run(data)
    shot = shots["detail"]
    for key in shot["params"]["camera"]:
        camera = pose(key)
        assert not centre_at_edge(box, camera)
        if not reading:
            assert labels_fit([box], camera, (0, 0, 3840, 5253))
        assert all(visible_share(BOXES[name], frame_rect(camera)) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))
    assert any(o["technique"] == ("DOC-01" if reading else "KEY-01") for o in shot["overlays"])
    keys = shot["params"]["camera"]
    assert pose(keys[0]) != pose(keys[-1])
    if "held" in shots:
        assert pose(shots["held"]["params"]["camera"][0]) == pose(keys[-1])


def test_label_set_keeps_margin_on_every_part():
    from bti.compose.detail import labels_fit

    data = scene()
    detail = data[0]["moments"][1]
    thing = (1600, 1308, 1692, 1750)
    other = (1632, 1290, 2256, 1838)
    data[2]["assets"]["painting"]["regions"].update(THING=region(thing), OTHER=region(other))
    detail["say"] = [{"labels": [{"region": "THING", "word": 5, "text": "Part one"},
                                {"region": "OTHER", "word": 6, "text": "Part two"}]}]
    shots, _ = run(data)
    shot = shots["detail"]
    for key in shot["params"]["camera"]:
        assert labels_fit([thing, other], pose(key), (0, 0, 3840, 5253))
    assert sum(len(o["params"]["labels"]) for o in shot["overlays"] if o["technique"] == "KEY-01") == 2


def test_label_margin_exempts_only_the_painted_edge():
    from bti.compose.detail import labels_fit

    painting = (0, 0, 3840, 5253)
    camera = (960, 540, 1)
    assert labels_fit([(0, 100, 100, 200)], camera, painting)
    assert labels_fit([(0, 10, 100, 200)], camera, painting)
    assert labels_fit([(0, 100, 100, 200), (20, 300, 70, 350)], camera, painting)
    assert not labels_fit([(10, 100, 100, 200)], (965, 540, 1), painting)


@pytest.mark.parametrize("boxes, view, head_free", [
    ([(2426, 932, 2514, 1148), (2284, 1118, 2484, 1528)], (1555, 919, 2669, 1545), True),
    ([(4, 4504, 596, 5162), (1842, 3256, 2138, 3428)], (4, 3256, 2138, 5162), False),
])
def test_label_clearance_uses_available_space(boxes, view, head_free):
    from bti.compose.detail import label_margin, labels_fit

    data = scene()
    moment = data[0]["moments"][1]
    moment["say"] = [{"labels": [{"region": "THING", "word": 5, "text": "Part one"},
                                 {"region": "OTHER", "word": 6, "text": "Part two"}]}]
    data[2]["assets"]["painting"]["regions"].update({n: region(b) for n, b in zip(("THING", "OTHER", "VIEW"), (*boxes, view))})
    shots, notes = run(data)
    shot = shots["detail"]
    painting = (0, 0, 3840, 5253)
    for key in shot["params"]["camera"]:
        p = pose(key)
        frame = frame_rect(p)
        assert all(visible_share(box, frame) == pytest.approx(1) for box in boxes)
        assert all(visible_share(BOXES[name], frame) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))
        if head_free:
            assert 1528 - 1e-6 <= frame[0] < frame[2] <= 2686 + 1e-6
            assert label_margin(boxes, p, painting) == pytest.approx((1 - 596 / (1158 * 1080 / 1920)) / 2, abs=1e-5)
        else:
            assert labels_fit(boxes, p, painting)
            assert frame[3] == pytest.approx(5253, abs=.01)
            assert (3256 - frame[1]) / (frame[3] - frame[1]) >= .05 - 1e-6
    assert sum(len(o["params"]["labels"]) for o in shot["overlays"] if o["technique"] == "KEY-01") == 2
    assert any(("available head-free space" if head_free else "painted edge") in n["what"] for n in notes)


def test_separate_hold_of_reframed_thing_does_not_reverse():
    data = scene()
    # Keep THING near the locator boundary so detail and held are scheduled separately
    # while the reframed view stays too tight to magnify.
    thing_box = (1544, 1500, 1636, 1671)
    other_box = (1632, 1400, 2256, 1770)
    data[2]["assets"]["painting"]["regions"]["THING"] = region(thing_box)
    data[2]["assets"]["painting"]["regions"]["OTHER"] = region(other_box)
    # A longer first shot reaches the tight side of the available crop.
    cursor = 0
    for i, seconds in enumerate((8, 12, 6, 8)):
        for j in range(4):
            word = data[1]["words"][4 * i + j]
            word.update(s=cursor + seconds * j / 4, e=cursor + seconds * (j + 1) / 4 - .1)
        cursor += seconds
    data[1]["duration"] = cursor
    shots, _ = run(data, {"id": "gae", "quality": {"painting_hold_max_s": 4}})
    push = shots["detail"]["params"]["camera"]
    hold = shots["held"]["params"]["camera"]
    assert push[-1]["zoom"] > push[0]["zoom"]
    assert pose(hold[0]) == pose(push[-1])
    assert shots["held"]["transition_in"] is None
    assert all(k["zoom"] >= hold[0]["zoom"] - 1e-9 for k in hold)
    for axis in ("cx", "cy", "zoom"):
        assert all((push[-1][axis] - push[0][axis]) * (k[axis] - hold[0][axis]) >= -1e-9 for k in hold)
    for key in hold:
        crop = frame_rect(pose(key))
        assert visible_share(thing_box, crop) == pytest.approx(1)
        assert visible_share(other_box, crop) == pytest.approx(1)
        assert all(visible_share(BOXES[name], crop) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))


@pytest.mark.parametrize("seconds,left_edge,compose_style,expected_ratio", [
    (9, 600, {}, 1 + 5 * 9 / 960),
    (29, 600, {}, 1.15),
    (29, 1450, {}, (2460 - 1450) / 960),
    (29, 1480, {}, (2460 - 1480) / 960),
    (29, 1490, {}, 1.0),
    (3, 600, {}, 1.0),
    (9, 600, {"reframe_drift_px_s": 2}, 1 + 2 * 9 / 960),
    (29, 600, {"reframe_drift_max_ratio": 1.08}, 1.08),
    (9, 600, {"reframe_drift_px_s": 0.5}, 1.012),
])
def test_reframed_view_drift_scales_with_duration(seconds, left_edge, compose_style, expected_ratio):
    from bti.compose.detail import CLOSE_HOLD_S, labels_fit
    from bti.engine.viewchecks import camera_at

    data = scene(pointed=False)
    moment, following = data[0]["moments"][1:3]
    moment.update(about=None, move="hold", say=[
        {"labels": [{"region": "THING", "word": 5, "text": "Part one"},
                    {"region": "OTHER", "word": 6, "text": "Part two"}]},
    ])
    following.update(show={"whole": True}, about=None)
    boxes = {
        "VIEW": (1600, 1400, 2400, 1800),
        "THING": (1700, 1450, 1800, 1550),
        "OTHER": (2200, 1650, 2300, 1750),
        "HEAD_A": (left_edge - 300, 1400, left_edge, 1800),
        "HEAD_B": (2460, 1400, 2760, 1800),
    }
    asset = data[2]["assets"]["painting"]
    asset.update(heads=["HEAD_A", "HEAD_B"], regions={name: region(box) for name, box in boxes.items()})
    cursor = 0
    for i, duration in enumerate((8, seconds, 8, 8)):
        for j in range(4):
            word = data[1]["words"][4 * i + j]
            word.update(s=cursor + duration * j / 4, e=cursor + duration * (j + 1) / 4 - .1)
        cursor += duration
    data[1]["duration"] = cursor

    shots, notes = run(data, {"id": "gae", "compose": compose_style})
    shot = shots["detail"]
    start = shot["start"]["t"]
    duration = shots["held"]["start"]["t"] - start
    if seconds < CLOSE_HOLD_S:
        # The scheduler may extend a short labelled shot to fit its labels.
        assert duration < CLOSE_HOLD_S
    else:
        assert duration == pytest.approx(seconds)
    assert any(n["moment"] == "detail" and "reframed to favor the subject" in n["what"] for n in notes)
    keys = shot["params"]["camera"]
    assert pose(keys[-1]) == pytest.approx((1979.95, 1600, 2.0))
    ratio = keys[-1]["zoom"] / keys[0]["zoom"]
    if left_edge in (1450, 1480):
        assert expected_ratio - .0025 <= ratio <= expected_ratio
    else:
        assert ratio == pytest.approx(expected_ratio, abs=1e-5)
    camera = [(start + k["at"]["rel"] * duration, *pose(k), k["ease"]) for k in keys]
    for step in range(21):
        view = camera_at(camera, start + duration * step / 20)
        frame = frame_rect(view)
        assert all(visible_share(boxes[name], frame) == pytest.approx(0) for name in ("HEAD_A", "HEAD_B"))
        assert labels_fit([boxes["THING"], boxes["OTHER"]], view, (0, 0, 3840, 5253))
    assert sum(len(o["params"]["labels"]) for o in shot["overlays"] if o["technique"] == "KEY-01") == 2


@pytest.mark.parametrize("seconds", [14.8, 28.6])
def test_reframed_drift_uses_available_gap_between_heads(seconds, monkeypatch):
    from bti.compose import detail
    from bti.engine.viewchecks import camera_at

    data = scene(pointed=False)
    moment, following = data[0]["moments"][1:3]
    moment.update(about=None, move="hold")
    following.update(show={"whole": True}, about=None)
    boxes = {**BOXES, "VIEW": (1528, 1258, 2624, 1874)}
    asset = data[2]["assets"]["painting"]
    asset.update(heads=["HEAD_A", "HEAD_B"], regions={name: region(box) for name, box in boxes.items()})
    # Isolate drift from view selection. Match the measured settled frame,
    # including the crop search's 0.05 px clearance at the left head.
    settled = (2076.05, 1566, round(1920 / 1096, 5))
    monkeypatch.setattr(detail, "reframe_region", lambda *args, **kwargs: settled)
    cursor = 0
    for i, duration in enumerate((8, seconds, 8, 8)):
        for j in range(4):
            data[1]["words"][4 * i + j].update(s=cursor + duration * j / 4,
                                                e=cursor + duration * (j + 1) / 4 - .1)
        cursor += duration
    data[1]["duration"] = cursor

    shots, notes = run(data)
    shot = shots["detail"]
    start = shot["start"]["t"]
    assert shots["held"]["start"]["t"] - start == pytest.approx(seconds)
    assert any(n["moment"] == "detail" and "reframed to favor the subject" in n["what"] for n in notes)
    keys = shot["params"]["camera"]
    assert pose(keys[-1]) == settled
    ratio = keys[-1]["zoom"] / keys[0]["zoom"]
    limit = (2686 - 1528) / 1096
    assert limit - .0025 <= ratio <= limit
    assert ratio >= 1.05
    camera = [(start + k["at"]["rel"] * seconds, *pose(k), k["ease"]) for k in keys]
    for step in range(201):
        frame = frame_rect(camera_at(camera, start + seconds * step / 200))
        assert frame[0] >= 1528 and frame[2] <= 2686
        assert all(visible_share(boxes[name], frame) == 0 for name in ("HEAD_A", "HEAD_B"))


def test_reframed_drift_followed_by_wanted_picture():
    visual, timing, picks = scene(pointed=False)
    moment, following = visual["moments"][1:3]
    moment.update(about=None, move="hold", say=[
        {"labels": [{"region": "THING", "word": 5, "text": "Part one"},
                    {"region": "OTHER", "word": 6, "text": "Part two"}]},
    ])
    boxes = {
        "VIEW": (1600, 1400, 2400, 1800),
        "THING": (1700, 1450, 1800, 1550),
        "OTHER": (2200, 1650, 2300, 1750),
        "HEAD_A": (1150, 1400, 1450, 1800),
        "HEAD_B": (2460, 1400, 2760, 1800),
    }
    picks["assets"]["painting"]["regions"] = {name: region(box) for name, box in boxes.items()}
    visual["wanted"] = [{"id": "w1", "status": "found", "picture": "B"}]
    following.update(show={"want": "w1", "else": {"whole": True}}, about=None)
    picks["assets"]["B"] = {"width": 1920, "height": 1080, "caption": "Example picture"}

    shots, notes = run((visual, timing, picks))
    assert any(n["moment"] == "detail" and "reframed to favor the subject" in n["what"] for n in notes)
    keys = shots["detail"]["params"]["camera"]
    assert keys[-1]["zoom"] > keys[0]["zoom"]
    assert shots["detail"]["start"]["t"] < shots["held"]["start"]["t"]
    assert shots["held"]["technique"] == "X-LAY-01"
    assert shots["held"]["slots"]["image"]["asset"] == "B"


def test_worn_thing_in_bust_keeps_planned_view_and_margin():
    """A worn garment directly under a head in a bust view keeps the bust rather than cramping to an edge."""
    from bti.compose.detail import box_margin

    boxes = {
        "FAR_LEFT_HEAD": (0, 210, 175, 530),
        "SECOND_GIRL_HEAD": (188, 156, 432, 554),
        "YOUNG_MAN_HEAD": (555, 85, 865, 420),
        "SECOND_GIRL_BUST": (6, 125, 458, 787),
        "WOVEN_SCARF": (78, 560, 438, 686),
    }
    painting = (0, 0, 1920, 1588)
    asset = dict(width=1920, height=1588, regions={n: region(b) for n, b in boxes.items()})
    picks = {"main_asset": "painting", "assets": {"painting": asset}}
    cast = [
        {"id": "scarf", "kind": "thing", "shown_by": [{"region": "SECOND_GIRL_BUST"}, {"region": "WOVEN_SCARF"}]},
    ]
    words, beats, moments = [], [], []
    specs = [
        ("opening", {"whole": True}, "hold", None, []),
        ("scarf_pointed", {"region": "SECOND_GIRL_BUST"}, "push", "scarf", [{"point": [{"region": "WOVEN_SCARF", "word": 5}]}]),
        ("scarf_plain", {"region": "SECOND_GIRL_BUST"}, "travel", "scarf", []),
        ("end", {"whole": True}, "hold", None, []),
    ]
    for i, (mid, show, move, about, say) in enumerate(specs):
        w0 = len(words)
        words.extend({"w": w, "s": 8 * i + 2 * j, "e": 8 * i + 2 * j + 1.9}
                     for j, w in enumerate(("Look", "at", "the", "scarf.")))
        beats.append(dict(id=mid, w0=w0, w1=len(words)))
        moments.append(dict(id=mid, line=mid, w0=w0, w1=len(words), show=show, move=move,
                            **{"from": "previous"}, about=about, say=say))
    # Insert a different view between scarf_pointed and scarf_plain so scarf_plain runs independently.
    moments[2]["show"] = {"region": "SECOND_GIRL_BUST"}
    visual = {"cast": cast, "heads": ["FAR_LEFT_HEAD", "SECOND_GIRL_HEAD", "YOUNG_MAN_HEAD"], "moments": moments}
    shots, notes = run((visual, {"words": words, "beats": beats, "duration": 32}, picks))
    shot = shots["scarf_pointed"]
    assert shot["slots"]["image"]["region"] == "SECOND_GIRL_BUST"
    assert not any(n["moment"] == "scarf_pointed" and "planned view is shown in part" in n["what"] for n in notes)
    end_pose = pose(shot["params"]["camera"][-1])
    assert visible_share(boxes["SECOND_GIRL_HEAD"], frame_rect(end_pose)) == pytest.approx(1)
    assert visible_share(boxes["WOVEN_SCARF"], frame_rect(end_pose)) == pytest.approx(1)
    assert box_margin(boxes["WOVEN_SCARF"], end_pose, painting) >= 0.05 - 1e-6
    assert any(o["technique"] == "X-HI-01" and o["params"]["at"] == "WOVEN_SCARF" for o in shot["overlays"])


def test_reframe_region_protects_unpointed_subject_thing():
    """Even without a point intent, reframe_region keeps the about-thing inside the planned view."""
    boxes = {
        "FAR_LEFT_HEAD": (0, 210, 175, 530),
        "SECOND_GIRL_HEAD": (188, 156, 432, 554),
        "YOUNG_MAN_HEAD": (555, 85, 865, 420),
        "SECOND_GIRL_BUST": (6, 125, 458, 787),
        "WOVEN_SCARF": (78, 560, 438, 686),
    }
    asset = dict(width=1920, height=1588, regions={n: region(b) for n, b in boxes.items()})
    picks = {"main_asset": "painting", "assets": {"painting": asset}}
    cast = [
        {"id": "scarf", "kind": "thing", "shown_by": [{"region": "SECOND_GIRL_BUST"}, {"region": "WOVEN_SCARF"}]},
    ]
    words, beats, moments = [], [], []
    for i, (mid, show, about) in enumerate([
        ("opening", {"whole": True}, None),
        ("plain", {"region": "SECOND_GIRL_BUST"}, "scarf"),
        ("end", {"whole": True}, None),
    ]):
        w0 = len(words)
        words.extend({"w": w, "s": 8 * i + 2 * j, "e": 8 * i + 2 * j + 1.9}
                     for j, w in enumerate(("Look", "at", "the", "scarf.")))
        beats.append(dict(id=mid, w0=w0, w1=len(words)))
        moments.append(dict(id=mid, line=mid, w0=w0, w1=len(words), show=show,
                            move="travel" if mid == "plain" else "hold", **{"from": "previous"},
                            about=about, say=[]))
    visual = {"cast": cast, "heads": ["FAR_LEFT_HEAD", "SECOND_GIRL_HEAD", "YOUNG_MAN_HEAD"], "moments": moments}
    shots, _ = run((visual, {"words": words, "beats": beats, "duration": 24}, picks))
    end_pose = pose(shots["plain"]["params"]["camera"][-1])
    assert visible_share(boxes["WOVEN_SCARF"], frame_rect(end_pose)) == pytest.approx(1)


@pytest.mark.parametrize("show,move", [
    ({"whole": True}, "hold"),
    ({"region": "VIEW"}, "pull"),
])
def test_reframe_thing_skips_whole_and_pull(show, move):
    data = scene(pointed=True)
    # Keep THING above the magnifier area threshold (2%) so it stays a normal painting shot,
    # and put a distinct region before `detail` so a whole-painting `detail` is not joined into opening.
    data[2]["assets"]["painting"]["regions"]["THING"] = region((1544, 1280, 2240, 1870))
    if show.get("whole"):
        data[0]["moments"][1]["show"] = {"region": "VIEW"}
        target_id = "held"
        moment = data[0]["moments"][2]
        moment.update(show=show, move=move, say=[{"point": [{"region": "THING", "word": 9}]}])
    else:
        target_id = "detail"
        moment = data[0]["moments"][1]
        moment.update(show=show, move=move)
    shots, notes = run(data)
    assert not any(n["moment"] == target_id and "planned view is shown in part" in n["what"] for n in notes)
    if show.get("whole"):
        assert shots[target_id]["slots"]["image"].get("region") is None
    else:
        assert shots[target_id]["slots"]["image"]["region"] == "VIEW"


def test_reframe_thing_respects_point_zoom_limit():
    """reframe_thing must not zoom a pointed subject past its drawable limit and drop the pointer."""
    data = scene(pointed=True)
    # Use a wider planned view (not a close push) containing a pointed subject where
    # cropping out flanking heads at full region_fit would exceed point_zoom_limits.
    boxes = {
        "HEAD_A": (648, 572, 1528, 1362),
        "HEAD_B": (2686, 896, 3406, 1796),
        "VIEW": (1540, 1020, 2660, 2400),
        "THING": (1620, 1260, 2520, 1860),
    }
    data[2]["assets"]["painting"]["regions"] = {n: region(b) for n, b in boxes.items()}
    data[0]["moments"][2]["show"] = {"whole": True}
    shots, notes = run(data)
    shot = shots["detail"]
    assert not any(n["moment"] == "detail" and n.get("reason") == "fills" for n in notes)
    assert any(o["technique"] in ("X-HI-01", "AN-01") and o["params"]["at"] == "THING" for o in shot["overlays"])


def test_continues_view_checks_new_point_devices():
    """A held follow-up shot must not blindly inherit a previous crop that hides its new pointer."""
    data = scene(pointed=False)
    # Keep THING near the locator threshold so scheduling leaves detail and held separate,
    # while OUTSIDE_DETAIL lies above the head-free crop used by the preceding shot.
    data[2]["assets"]["painting"]["regions"]["THING"] = region((1544, 1500, 1636, 1660))
    outside = (1542, 1018, 2258, 1600)
    data[2]["assets"]["painting"]["regions"]["OUTSIDE_DETAIL"] = region(outside)
    data[0]["moments"][1]["say"] = [{"point": [{"region": "THING", "word": 5}]}]
    data[0]["moments"][2]["say"] = [{"point": [{"region": "OUTSIDE_DETAIL", "word": 9}]}]
    shots, notes = run(data)
    assert "held" in shots
    held = shots["held"]
    end_pose = pose(held["params"]["camera"][-1])
    assert visible_share(outside, frame_rect(end_pose)) == pytest.approx(1)
    assert not any(n["moment"] == "held" and n.get("reason") == "outside" for n in notes)


def test_unmagnifiable_point_joins_consecutive_same_view_moments():
    """A point already large in its planned view does not split consecutive same-view moments."""
    data = scene(pointed=True)
    # THING is 442px tall inside VIEW (51% of frame), never eligible for X-LAY-02.
    shots, notes = run(data)
    assert "held" not in shots
    assert any(n["moment"] == "held" and "joined into detail" in n["what"] for n in notes)


def test_pull_to_whole_keeps_smooth_pull_drift_when_heads_repaired():
    """A pull back to the whole painting stays alive with a head-safe pull instead of freezing."""
    data = scene(pointed=False)
    # Start on a close view, then pull back to whole painting (where a raw pull crosses heads).
    data[0]["moments"][1].update(show={"region": "VIEW"}, move="push", about=None, say=[])
    data[0]["moments"][2].update(show={"whole": True}, move="pull", about=None, say=[])
    shots, _ = run(data)
    pull_cam = shots["held"]["params"]["camera"]
    assert len(pull_cam) >= 2
    assert pull_cam[0]["zoom"] > pull_cam[-1]["zoom"]


def test_reframed_shot_pushes_in_when_widening_is_blocked():
    """When widening from a reframed crop is blocked by heads, drift gently pushes in instead of freezing."""
    data = scene(pointed=False)
    moment, following = data[0]["moments"][1:3]
    moment.update(about=None, move="hold", say=[])
    following.update(show={"whole": True}, about=None)
    # Narrow gap between HEAD_A and HEAD_B so widening immediately clips heads, while
    # held zoom (~1.66) still has headroom below sharp_limit (2.0) to push in gently.
    boxes = {
        "HEAD_A": (648, 572, 1528, 1362),
        "HEAD_B": (2686, 896, 3406, 1796),
        "VIEW": (1530, 1260, 2684, 1870),
    }
    data[2]["assets"]["painting"]["regions"] = {n: region(b) for n, b in boxes.items()}
    shots, _ = run(data)
    cam = shots["detail"]["params"]["camera"]
    assert len(cam) >= 2
    assert cam[-1]["zoom"] > cam[0]["zoom"]


def test_joined_moments_with_contained_point_keep_planned_region():
    """Joining two same-view moments where a point lies inside the view must never switch to an unrelated region."""
    boxes = {
        "FAR_LEFT_HEAD": (0, 210, 175, 530),
        "SECOND_GIRL_HEAD": (188, 156, 432, 554),
        "OLD_WOMAN_HEAD": (1379, 243, 1741, 635),
        "SECOND_GIRL_BUST": (6, 125, 458, 787),
        "WOVEN_SCARF": (78, 560, 438, 686),
        "UNRELATED_CORNER": (1600, 15, 1900, 200),
    }
    asset = dict(width=1920, height=1588, regions={n: region(b) for n, b in boxes.items()})
    picks = {"main_asset": "painting", "assets": {"painting": asset}}
    cast = [
        {"id": "scarf", "kind": "thing", "shown_by": [{"region": "SECOND_GIRL_BUST"}, {"region": "WOVEN_SCARF"}]},
    ]
    words, beats, moments = [], [], []
    specs = [
        ("opening", {"whole": True}, "hold", None, []),
        ("right", {"region": "OLD_WOMAN_HEAD"}, "push", None, []),
        ("m65", {"region": "SECOND_GIRL_BUST"}, "travel", "scarf", [{"point": [{"region": "WOVEN_SCARF", "word": 9}]}]),
        ("m66", {"region": "SECOND_GIRL_BUST"}, "hold", "scarf", []),
        ("end", {"whole": True}, "hold", None, []),
    ]
    for i, (mid, show, move, about, say) in enumerate(specs):
        w0 = len(words)
        words.extend({"w": w, "s": 8 * i + 2 * j, "e": 8 * i + 2 * j + 1.9}
                     for j, w in enumerate(("Look", "at", "the", "scarf.")))
        beats.append(dict(id=mid, w0=w0, w1=len(words)))
        moments.append(dict(id=mid, line=mid, w0=w0, w1=len(words), show=show, move=move,
                            **{"from": "previous"}, about=about, say=say))
    visual = {"cast": cast, "heads": ["FAR_LEFT_HEAD", "SECOND_GIRL_HEAD", "OLD_WOMAN_HEAD"], "moments": moments}
    shots, notes = run((visual, {"words": words, "beats": beats, "duration": 40}, picks))
    assert "m66" not in shots
    assert shots["m65"]["slots"]["image"]["region"] == "SECOND_GIRL_BUST"
    assert not any("UNRELATED_CORNER" in n["what"] for n in notes)
