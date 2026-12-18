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
    frame = frame_rect(pose(keys[-1]))
    assert all(pose(key) == pose(keys[-1]) for key in keys)
    if pointed:
        assert any(n.get("region") == "THING" and n.get("reason") == "fills" for n in notes)
    assert frame[0] >= 1528 - 1e-6 and frame[2] <= 2686 + 1e-6
    assert keys[-1]["zoom"] == pytest.approx(1.66, abs=.02)
    for name in ("THING", "OTHER"):
        assert visible_share(BOXES[name], frame) == pytest.approx(1)
    for name in ("HEAD_A", "HEAD_B"):
        assert visible_share(BOXES[name], frame) == pytest.approx(0)
    if "held" in shots:
        assert all(pose(k) == pose(keys[-1]) for k in shots["held"]["params"]["camera"])
    else:
        assert any(n["moment"] == "held" and "joined into detail" in n["what"] for n in notes)
    assert any(n["rule"] == "C3" and "planned view is shown in part" in n["what"] for n in notes)


@pytest.mark.parametrize("person,fit", [(True, False), (False, True)])
def test_person_or_already_fitting_view_keeps_original_camera(person, fit, monkeypatch):
    data = scene(person=person, fit=fit)
    shots, notes = run(deepcopy(data))
    from bti.compose import detail
    monkeypatch.setattr(detail, "reframe_thing", lambda *args: None)
    previous, _ = run(deepcopy(data))
    assert shots["detail"]["params"]["camera"] == previous["detail"]["params"]["camera"]
    assert not any("planned view is shown in part" in n["what"] for n in notes)
    assert shots["detail"]["slots"]["image"]["region"] == "VIEW"


@pytest.mark.parametrize("long_hold", [False, True])
def test_separate_planned_hold_starts_at_previous_push_end(long_hold):
    data = scene(fit=True)
    detail, held = data[0]["moments"][1:3]
    detail["about"] = held["about"] = None
    style = {"id": "gae", "quality": {"painting_hold_max_s": 4}} if long_hold else None
    shots, _ = run(data, style)
    push_keys = shots["detail"]["params"]["camera"]
    hold_keys = shots["held"]["params"]["camera"]
    assert pose(push_keys[0]) != pose(push_keys[-1])
    assert pose(hold_keys[0]) == pose(push_keys[-1])
    if long_hold:
        assert pose(hold_keys[-1]) != pose(hold_keys[0])
    else:
        assert all(pose(k) == pose(hold_keys[0]) for k in hold_keys)
