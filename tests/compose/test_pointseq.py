"""Tests for pointseq: borrowing time, keeping joined moments visible, sequential pointers, and never darkening a named thing."""
from __future__ import annotations

from copy import deepcopy
from bti.compose import compose
from bti.compose.schedule import schedule
from bti.engine import registry, storyboard
from bti.engine.timing import Timing
from bti.scorecard.pointer import pointer_metrics


def _scene(durations, *, regions=None, cast=None):
    words = []
    beats = []
    moments = []
    t = 0.0
    for idx, dur in enumerate(durations):
        w0 = len(words)
        n_words = max(4, int(round(dur / 0.5)))
        step = dur / n_words
        for k in range(n_words):
            token = f"word{idx}_{k}" + ("." if k == n_words - 1 else "")
            words.append({"w": token, "s": round(t, 4), "e": round(t + step * 0.9, 4)})
            t += step
        w1 = len(words)
        bid = f"b{idx:03d}"
        beats.append({"id": bid, "w0": w0, "w1": w1})
        moments.append({
            "id": f"m{idx:03d}", "line": bid, "w0": w0, "w1": w1,
            "about": None, "show": {"whole": True}, "move": "hold", "from": "whole",
            "say": [], "why": "Test moment.",
        })
    timing = {"duration": round(t, 4), "words": words, "beats": beats}
    default_regions = regions or {
        "MIRROR": {"x": 2000, "y": 1500, "rx": 180, "ry": 240, "label": "mirror"},
        "CANDLE": {"x": 1800, "y": 400, "rx": 35, "ry": 70, "label": "candle"},
        "SHOE_L": {"x": 1200, "y": 2600, "rx": 220, "ry": 120, "label": "left shoe"},
        "SHOE_R": {"x": 2700, "y": 2600, "rx": 35, "ry": 30, "label": "right shoe"},
        "WALL_WIDE": {"x": 2000, "y": 1500, "rx": 1000, "ry": 1200, "label": "wall"},
    }
    picks = {
        "main_asset": "A",
        "assets": {"A": {"kind": "image", "file": "a.png", "width": 4000, "height": 3000, "regions": default_regions}},
    }
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "n", "timing": "t"},
        "cast": cast or [],
        "wanted": [],
        "moments": moments,
    }
    return visual, timing, picks


def test_short_moment_borrows_from_neighbours_before_joining():
    entries = [
        {"id": "m1", "start": 0.0, "sentence_start": 0.0, "sentence_end": 4.0, "show": {"region": "R1"}, "line": "b1"},
        {"id": "m2", "start": 4.0, "sentence_start": 4.0, "sentence_end": 5.8, "show": {"region": "R2"}, "line": "b2"},
        {"id": "m3", "start": 5.8, "sentence_start": 5.8, "sentence_end": 10.0, "show": {"region": "R3"}, "line": "b3"},
    ]
    shots, notes = schedule(entries, 10.0, floor=2.5, borrowed_floor=3.0, borrow_max=0.7)
    assert [s["id"] for s in shots] == ["m1", "m2", "m3"]
    assert shots[1]["start"] == 3.65
    assert shots[2]["start"] == 6.15
    assert any(n["moment"] == "m2" and n["rule"] == "C1" and "borrowed" in n["what"] for n in notes)


def test_short_moment_respects_neighbour_floor_and_intro_start_and_joins_when_insufficient():
    entries = [
        {"id": "m1", "start": 0.0, "sentence_start": 0.0, "sentence_end": 2.6, "show": {"region": "R1"}, "line": "b1"},
        {"id": "m2", "start": 2.6, "sentence_start": 2.6, "sentence_end": 4.4, "show": {"region": "R2"}, "line": "b2"},
        {"id": "m3", "start": 4.4, "sentence_start": 4.4, "sentence_end": 7.5, "show": {"region": "R3"}, "line": "b3", "intro_start": 4.5},
    ]
    shots, notes = schedule(entries, 7.5, floor=2.5, borrowed_floor=3.0, borrow_max=0.7)
    assert [s["id"] for s in shots] == ["m1", "m3"]
    assert shots[1]["start"] == 4.4
    assert any(n["moment"] == "m2" and "joined into m1" in n["what"] for n in notes)


def test_joined_moments_keep_both_regions_visible_via_union_or_wider_or_whole():
    # Union holds both nearby regions when neighbours lack slack to lend.
    visual, timing, picks = _scene([2.6, 1.5, 2.6])
    visual["moments"][0]["show"] = {"region": "MIRROR"}
    visual["moments"][1]["show"] = {"region": "CANDLE"}
    visual["moments"][2]["show"] = {"region": "SHOE_L"}
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert len(sb["shots"]) == 2
    assert any("union of joined moments" in n["what"] for n in notes)
    cam0 = sb["shots"][0]["params"]["camera"]
    resolved = [(Timing(timing).resolve(k["at"], 0.0, sb["shots"][1]["start"]["t"]), k["cx"], k["cy"], k["zoom"], k["ease"]) for k in cam0]
    from bti.engine.viewchecks import region_point_box, box_inside_frame, camera_at
    regs = picks["assets"]["A"]["regions"]
    assert box_inside_frame(region_point_box(regs["MIRROR"]), *camera_at(resolved, 1.3), tol=0)[0]
    assert box_inside_frame(region_point_box(regs["CANDLE"]), *camera_at(resolved, 3.3), tol=0)[0]

    # When union cannot fit legibly on a low-res asset, falls back cleanly without engine errors.
    low = deepcopy(picks)
    low["assets"]["A"].update(width=400, height=300, regions={
        "LEFT": {"x": 40, "y": 40, "rx": 20, "ry": 20},
        "RIGHT": {"x": 360, "y": 260, "rx": 20, "ry": 20},
        "WIDE": {"x": 200, "y": 150, "rx": 180, "ry": 130},
    })
    v2, t2, _ = _scene([2.5, 1.5, 3.0], regions=low["assets"]["A"]["regions"])
    v2["moments"][0]["show"] = {"region": "LEFT"}
    v2["moments"][1]["show"] = {"region": "RIGHT"}
    v2["moments"][2]["show"] = {"whole": True}
    sb2, notes2 = compose(v2, t2, low, {"id": "gae"})
    assert not [i for i in storyboard.validate(sb2, Timing(t2), registry.load_bundle("gae")) if i["level"] == "error"]
    assert any("whole painting view" in n["what"] or "wider recorded view" in n["what"] for n in notes2)


def test_joined_mirror_dim_and_candle_ring_are_sequenced_without_overlap():
    # Neither neighbour has enough slack (2.6s and 2.6s) -> m1 (1.6s) joins m0,
    # keeping mirror dim and candle ring in sequence.
    visual, timing, picks = _scene([2.6, 1.6, 2.6])
    timing["words"][0]["w"] = "mirror"
    timing["words"][6]["w"] = "candle"
    visual["moments"][0].update(show={"region": "MIRROR"}, say=[{"point": [{"region": "MIRROR", "word": 0}]}])
    visual["moments"][1].update(show={"region": "CANDLE"}, say=[{"point": [{"region": "CANDLE", "word": 6}]}])
    visual["moments"][2].update(show={"whole": True})
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot0 = sb["shots"][0]
    ovs = shot0["overlays"]
    dims = [o for o in ovs if o["technique"] == "X-HI-01" and o["params"]["at"] == "MIRROR"]
    rings = [o for o in ovs if o["technique"] == "AN-01" and o["params"]["at"] == "CANDLE"]
    assert len(dims) == 1 and not rings
    assert dims[0]['dur'] - dims[0]['params']['ramp_in_s'] - dims[0]['params']['ramp_out_s'] >= 2.5 - 1e-6
    assert any(n.get('reason') == 'hold' and n.get('region') == 'CANDLE' for n in notes)



def test_mixed_device_point_list_is_sequenced_and_passes_scorecard():
    visual, timing, picks = _scene([4.0, 4.0])
    # SHOE_L is dim-sized, SHOE_R is ring-sized, in one point list!
    visual["moments"][0].update(
        show={"whole": True},
        say=[{"point": [{"region": "SHOE_L", "word": 1}, {"region": "SHOE_R", "word": 5}]}],
    )
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    ovs = [o for o in sb["shots"][0]["overlays"] if o["technique"] in ("AN-01", "X-HI-01")]
    assert [o["params"]["at"] for o in ovs] == ["SHOE_L", "SHOE_R"]
    assert [o["technique"] for o in ovs] == ["X-HI-01", "AN-01"]
    assert ovs[0]["dur"] < 2.5
    assert ovs[1]["params"]["hold_s"] >= 2.5
    assert ovs[0]["start"]["t"] + ovs[0]["dur"] <= ovs[1]["start"]["t"] + 1e-6
    assert not any(n.get("reason") == "group_mixed_devices" for n in notes)
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]
    pm = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert all(pm[k]["ok"] for k in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn"))


def test_dim_ends_before_another_visible_named_thing_but_stays_for_inside_thing():
    regs = {
        "MIRROR": {"x": 2000, "y": 1500, "rx": 450, "ry": 450, "label": "mirror"},
        "GLASS": {"x": 2000, "y": 1500, "rx": 80, "ry": 80, "label": "glass"},
        "CANDLE": {"x": 1200, "y": 800, "rx": 35, "ry": 60, "label": "candle"},
    }
    cast = [
        {"id": "glass", "kind": "thing", "name": "glass", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "GLASS"}]},
        {"id": "candle", "kind": "thing", "name": "candle", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "CANDLE"}]},
    ]
    visual, timing, picks = _scene([5.0, 4.0], regions=regs, cast=cast)
    # Word 2 names GLASS (inside MIRROR's dim); word 7 names CANDLE (outside MIRROR's dim, within same shot).
    timing["words"][0]["w"] = "mirror"
    timing["words"][2]["w"] = "glass"
    timing["words"][7]["w"] = "candle"
    visual["moments"][0].update(show={"whole": True}, say=[{"point": [{"region": "MIRROR", "word": 0}]}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    dim = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == "X-HI-01")
    dim_end = dim["start"]["t"] + dim["dur"]
    assert dim_end > timing["words"][2]["s"]
    assert dim_end <= timing["words"][7]["s"] + 1e-6
    assert any("ended at" in n["what"] and "CANDLE" in n["what"] for n in notes)


def test_ring_overlapping_another_named_thing_ends_before_that_word():
    regs = {
        "SMALL_A": {"x": 2000, "y": 1500, "rx": 20, "ry": 20, "label": "pin"},
        "NEAR_B": {"x": 2050, "y": 1500, "rx": 20, "ry": 20, "label": "clasp"},
    }
    cast = [
        {"id": "clasp", "kind": "thing", "name": "clasp", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "NEAR_B"}]},
    ]
    visual, timing, picks = _scene([5.0, 4.0], regions=regs, cast=cast)
    timing["words"][0]["w"] = "pin"
    timing["words"][6]["w"] = "clasp"
    visual["moments"][0].update(show={"whole": True}, say=[{"point": [{"region": "SMALL_A", "word": 0}]}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    ring_ov = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == "AN-01")
    assert ring_ov["start"]["t"] + ring_ov["dur"] <= timing["words"][6]["s"] + 1e-6
    assert any("ended at" in n["what"] and "NEAR_B" in n["what"] for n in notes)


def test_travel_shot_arrives_for_early_naming_pointer():
    regs = {
        "MIRROR": {"x": 2000, "y": 1500, "rx": 180, "ry": 240, "label": "mirror"},
        "CHANDELIER": {"x": 1800, "y": 420, "rx": 220, "ry": 220, "label": "chandelier"},
        "LIT_CANDLE": {"x": 1850, "y": 390, "rx": 25, "ry": 60, "label": "candle"},
    }
    visual, timing, picks = _scene([3.5, 2.5], regions=regs)
    w_ptr = visual["moments"][1]["w0"] + 1
    timing["words"][w_ptr].update(w="candle", s=3.95, e=4.35)
    visual["moments"][0].update(show={"region": "MIRROR"}, move="hold", **{"from": "whole"})
    visual["moments"][1].update(
        show={"region": "CHANDELIER"},
        move="travel",
        **{"from": "previous"},
        say=[{"point": [{"region": "LIT_CANDLE", "word": w_ptr}]}],
    )
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    ovs = sb["shots"][1]["overlays"]
    assert not any(o["technique"] == "AN-01" and o["params"]["at"] == "LIT_CANDLE" for o in ovs)
    assert any(n.get("reason") == "hold" for n in notes)
    assert not any("LIT_CANDLE" in n["what"] and "outside" in n["what"] for n in notes)


def test_single_pointer_holds_fully_visible_for_two_and_half_seconds():
    for region in ('MIRROR', 'CANDLE'):
        visual, timing, picks = _scene([4.0, 5.0])
        visual['moments'][0]['say'] = [{'point': [{'region': region, 'word': 6}]}]
        sb, _ = compose(visual, timing, picks, {'id': 'gae'})
        pointer = next(o for s in sb['shots'] for o in s.get('overlays', [])
                       if o['technique'] in ('AN-01', 'X-HI-01'))
        p = pointer['params']
        shown = (p['hold_s'] if pointer['technique'] == 'AN-01'
                 else pointer['dur'] - p['ramp_in_s'] - p['ramp_out_s'])
        assert shown >= 2.5 - 1e-6
