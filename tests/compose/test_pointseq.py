"""Tests for pointseq: borrowing time, keeping joined moments visible, sequential pointers, and never darkening a named thing."""
from __future__ import annotations

from copy import deepcopy

import pytest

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
    assert any("whole painting view" in n["what"] or "wider recorded view" in n["what"] or "kept the view" in n["what"] for n in notes2)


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


@pytest.mark.parametrize("in_list", [False, True], ids=["single-ring", "list-ring"])
def test_ring_start_respects_spoken_word_tolerance(in_list):
    visual, timing, picks = _scene([6.0])
    word = 8  # Spoken at 4 s, inside the shot, with only 2 s left for the hold.
    timing["words"][word]["w"] = "shoe."
    points = [{"region": "SHOE_R", "word": word}]
    if in_list:
        points.insert(0, {"region": "CANDLE", "word": 2})
    visual["moments"][0]["say"] = [{"point": points}]

    sb, _ = compose(visual, timing, picks, {"id": "gae"})

    (ring,) = [o for o in sb["shots"][0]["overlays"]
               if o["technique"] == "AN-01" and o["params"]["at"] == "SHOE_R"]
    word_s = timing["words"][word]["s"]
    tolerance = registry.load_bundle("gae").style["compose"]["pointer_word_tolerance_s"]
    assert ring["start"]["t"] >= word_s - tolerance
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert metrics["pointer_off_word"]["value"] == 0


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


ARNOLFINI_REGIONS = {
    'ROOM_FURNISHINGS': {'x': 1374, 'y': 2167, 'rx': 1374, 'ry': 1981},
    'ROOM_BACK': {'x': 2622, 'y': 1744, 'rx': 1218, 'ry': 1584},
    'RUG': {'x': 2034, 'y': 3690, 'rx': 350, 'ry': 350},
    'MAN_HEAD': {'x': 1091, 'y': 943, 'rx': 438, 'ry': 372},
    'WOMAN_HEAD': {'x': 3032, 'y': 1266, 'rx': 342, 'ry': 365},
    'MIRROR': {'x': 1939, 'y': 1569, 'rx': 180, 'ry': 180},
    'BEADS': {'x': 2400, 'y': 1500, 'rx': 40, 'ry': 90}}


def _arnolfini_scene():
    """The four moments of 3:53-4:15 of the video of 2026-12-02: the whole painting, the room (a name card and a pointer),
    the back of the room (a name card and a pointer of its own), the rug."""
    visual, timing, picks = _scene([6.8, 4.3, 5.4, 5.3], regions=deepcopy(ARNOLFINI_REGIONS))
    picks['assets']['A'].update(width=3840, height=5253)
    visual['cast'] = [{'id': 'jan', 'kind': 'person', 'name': 'Jan', 'also': [], 'strip': True,
                       'sub': '', 'shown_by': [{'region': 'MAN_HEAD'}]},
                      {'id': 'wife', 'kind': 'person', 'name': 'Wife', 'also': [], 'strip': True,
                       'sub': '', 'shown_by': [{'region': 'WOMAN_HEAD'}]}]
    m = visual['moments']
    m[0].update(show={'whole': True}, move='pull')
    m[1].update(show={'region': 'ROOM_FURNISHINGS'}, move='push', about='jan', **{'from': 'previous'},
                say=[{'intro': 'jan', 'word': m[1]['w0']}, {'point': [{'region': 'MIRROR', 'word': m[1]['w0'] + 2}]}])
    m[2].update(show={'region': 'ROOM_BACK'}, move='travel', about='wife', **{'from': 'ROOM_FURNISHINGS'},
                say=[{'intro': 'wife', 'word': m[2]['w0']}, {'point': [{'region': 'BEADS', 'word': m[2]['w0'] + 3}]}])
    m[3].update(show={'region': 'RUG'}, move='push', **{'from': 'previous'})
    return visual, timing, picks


def test_arnolfini_four_moments_keep_room_then_move_to_rug():
    from bti.draft.camera import head_cut
    from bti.engine.camera_motion import turned_back
    from bti.engine.viewchecks import box_inside_frame, cover_zoom, region_point_box
    visual, timing, picks = _arnolfini_scene()
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    shots = {s.get('moment'): s for s in sb['shots']}
    assert 'm002' not in shots and any(n['moment'] == 'm002' and 'kept the view of m001' in n['what'] for n in notes)
    room, rug = shots['m001'], shots['m003']
    heads = [region_point_box(ARNOLFINI_REGIONS[n]) for n in ('MAN_HEAD', 'WOMAN_HEAD')]
    for k in room['params']['camera']:
        assert k['zoom'] >= cover_zoom(3840, 5253)
        for box in heads + [region_point_box(ARNOLFINI_REGIONS[n]) for n in ('MIRROR', 'BEADS')]:
            assert box_inside_frame(box, k['cx'], k['cy'], k['zoom'], tol=0)[0], (box, k)
    # Both moments keep their name cards and pointers on the one held view.
    cards = {o['params']['text'] for o in room['overlays'] if o['technique'] == 'X-ANN-01'}
    rings = {o['params'].get('at') for o in room['overlays'] if o['technique'] in ('AN-01', 'X-HI-01', 'HI-01')}
    assert cards == {'Jan', 'Wife'} and {'MIRROR', 'BEADS'} <= rings
    assert not [n for n in notes if 'omitted' in n['what'] and n['moment'] in ('m001', 'm002')]
    for shot in sb['shots']:
        cam = shot['params'].get('camera') or []
        assert not turned_back(cam), shot['id']
        assert not any(head_cut(h, (k['cx'], k['cy'], k['zoom'])) for h in heads for k in cam[-1:]), shot['id']
    assert rug['params']['camera'][-1]['cy'] > room['params']['camera'][-1]['cy']     # one push down to the rug
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle('gae')) if i['level'] == 'error']


def test_a_moment_whose_person_is_outside_the_first_view_is_not_joined():
    visual, timing, picks = _arnolfini_scene()
    regions = picks['assets']['A']['regions']
    regions['DOG_HEAD'] = {'x': 2028, 'y': 4578, 'rx': 180, 'ry': 182}
    visual['cast'].append({'id': 'dog', 'kind': 'person', 'name': 'Dog', 'also': [], 'strip': True, 'sub': '',
                           'shown_by': [{'region': 'DOG_HEAD'}]})
    visual['moments'][2]['say'] = [{'intro': 'dog', 'word': visual['moments'][2]['w0']}]
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert any(s.get('moment') == 'm002' for s in sb['shots'])
    assert not any(n['moment'] == 'm002' and 'kept the view' in n['what'] for n in notes)


def test_a_thing_card_survives_on_a_kept_view(monkeypatch):
    import importlib
    module = importlib.import_module('bti.compose.composer')
    monkeypatch.setattr(module, 'thing_repeated_later', lambda *a, **k: True)
    visual, timing, picks = _arnolfini_scene()
    visual['cast'].append({'id': 'mirror', 'kind': 'thing', 'name': 'mirror', 'also': [], 'strip': True, 'sub': '',
                           'term': True, 'shown_by': [{'region': 'MIRROR'}]})
    visual['moments'][1]['say'] = [{'intro': 'jan', 'word': visual['moments'][1]['w0']}]
    visual['moments'][2]['say'] = [{'intro': 'mirror', 'word': visual['moments'][2]['w0'] + 1}]
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    room = next(s for s in sb['shots'] if s.get('moment') == 'm001')
    assert any(n['moment'] == 'm002' and 'kept the view' in n['what'] for n in notes)
    assert {'Jan', 'mirror'} <= {o['params']['text'] for o in room['overlays'] if o['technique'] == 'X-ANN-01'}


def test_large_region_with_two_unrelated_heads_still_fills_the_frame():
    from bti.draft.camera import head_cut
    from bti.engine.viewchecks import cover_zoom, region_point_box
    regions = {'LARGE': {'x': 1920, 'y': 2626, 'rx': 1900, 'ry': 2600},
               'FIRST_HEAD': {'x': 1000, 'y': 700, 'rx': 200, 'ry': 200},
               'SECOND_HEAD': {'x': 2800, 'y': 4500, 'rx': 200, 'ry': 200}}
    visual, timing, picks = _scene([8], regions=regions)
    picks['assets']['A'].update(width=3840, height=5253)
    visual['moments'][0].update(show={'region': 'LARGE'}, move='hold')
    visual['cast'] = [{'id': n, 'kind': 'person', 'shown_by': [{'region': n}], 'name': n, 'strip': False, 'sub': ''} for n in ('FIRST_HEAD', 'SECOND_HEAD')]
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    cam = sb['shots'][0]['params']['camera']
    heads = [region_point_box(regions[n]) for n in ('FIRST_HEAD', 'SECOND_HEAD')]
    assert all(k['zoom'] >= cover_zoom(3840, 5253) for k in cam)
    assert cam[-1]['cy'] == regions['LARGE']['y']
    assert not any(head_cut(h, (k['cx'], k['cy'], k['zoom'])) for h in heads for k in cam)


def test_joined_view_does_not_lose_a_person_introduction():
    regions = {'ROOM': {'x': 1920, 'y': 1800, 'rx': 1900, 'ry': 1500},
               'JAN_FIGURE': {'x': 1800, 'y': 2000, 'rx': 700, 'ry': 1600},
               'JAN_HEAD': {'x': 1800, 'y': 800, 'rx': 250, 'ry': 250}}
    visual, timing, picks = _scene([5, 5], regions=regions)
    picks['assets']['A'].update(width=3840, height=5253)
    visual['cast'] = [{'id': 'jan', 'kind': 'person', 'name': 'Jan', 'also': [], 'strip': True,
                       'sub': '', 'shown_by': [{'region': 'JAN_FIGURE'}]}]
    visual['moments'][0].update(show={'region': 'ROOM'})
    visual['moments'][1].update(show={'region': 'JAN_FIGURE'}, about='jan', say=[{'intro': 'jan', 'word': visual['moments'][1]['w0']}])
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert any(o['technique'] == 'X-ANN-01' and o['params']['text'] == 'Jan' for shot in sb['shots'] for o in shot.get('overlays', []))
    assert not any('intro jan omitted: subject is not shown' in n['what'] for n in notes)


def test_head_safe_hold_still_checks_small_label_parts():
    regions = {'ROOM': {'x': 1920, 'y': 2100, 'rx': 1800, 'ry': 1900},
               'JAN_HEAD': {'x': 1000, 'y': 800, 'rx': 300, 'ry': 300},
               'DOT_A': {'x': 1700, 'y': 1400, 'rx': 8, 'ry': 8},
               'DOT_B': {'x': 1800, 'y': 1500, 'rx': 8, 'ry': 8},
               'DOT_C': {'x': 1900, 'y': 1600, 'rx': 8, 'ry': 8}}
    visual, timing, picks = _scene([8], regions=regions)
    picks['assets']['A'].update(width=3840, height=5253)
    visual['cast'] = [{'id': 'jan', 'kind': 'person', 'shown_by': [{'region': 'JAN_HEAD'}], 'name': 'Jan', 'strip': False, 'sub': ''}]
    visual['moments'][0].update(show={'region': 'ROOM'}, move='hold', say=[{'labels': [
        {'region': 'DOT_A', 'text': 'A', 'word': 1}, {'region': 'DOT_B', 'text': 'B', 'word': 4},
        {'region': 'DOT_C', 'text': 'C', 'word': 7}]}])
    _, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert any(n['rule'] == 'C3' and 'labelled part' in n['what'] for n in notes)


def test_a_path_that_turns_back_after_the_fits_becomes_one_way_and_keeps_its_pointer(monkeypatch):
    """Review item 6: the repair of a turning path re-checks the pointer at its word instead of dropping keys blindly."""
    import importlib
    from bti.engine.camera_motion import turned_back
    from bti.engine.viewchecks import box_inside_frame, camera_at, region_point_box
    module = importlib.import_module('bti.compose.composer')
    visual, timing, picks = _scene([8])
    word = visual['moments'][0]['w0'] + 4
    visual['moments'][0].update(show={'region': 'WALL_WIDE'}, move='hold', say=[{'point': [{'region': 'MIRROR', 'word': word}]}])
    down_and_back = [{'at': {'rel': r}, 'cx': 2000, 'cy': y, 'zoom': 0.8, 'ease': 'linear'} for r, y in ((0, 1500), (0.5, 2400), (1, 1500))]
    monkeypatch.setattr(module, 'build_main_camera', lambda *a, **k: deepcopy(down_and_back))
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    shot = sb['shots'][0]
    cam = shot['params']['camera']
    assert not turned_back(cam)
    end = sb['shots'][1]['start']['t'] if len(sb['shots']) > 1 else timing['duration']
    keys = [(Timing(timing).resolve(k['at'], 0.0, end), k['cx'], k['cy'], k['zoom'], k['ease']) for k in cam]
    mirror = region_point_box(picks['assets']['A']['regions']['MIRROR'])
    for t in (timing['words'][word]['s'], timing['words'][word]['s'] + 2.5):       # at its word and while fully shown
        assert box_inside_frame(mirror, *camera_at(keys, t), tol=0)[0], t
    assert any(n['rule'] == 'C3' and 'turned back after the fits' in n['what'] for n in notes)
    assert any(o['technique'] in ('AN-01', 'X-HI-01') and o['params'].get('at') == 'MIRROR' for o in shot['overlays'])


def test_one_key_overlay_joins_two_roundel_names_at_their_words_and_counts_them():
    regs = {
        "MIRROR": {"x": 2000, "y": 1500, "rx": 300, "ry": 300},
        "FLAGELLATION": {"x": 1780, "y": 1470, "rx": 35, "ry": 40},
        "CRUCIFIXION": {"x": 2010, "y": 1280, "rx": 40, "ry": 40},
    }
    visual, timing, picks = _scene([3.6, 4.0], regions=regs)
    for moment, region, name, offset in zip(visual["moments"], ("FLAGELLATION", "CRUCIFIXION"),
                                           ("Flagellation", "Crucifixion"), (3, 2)):
        wi = moment["w0"] + offset
        timing["words"][wi]["w"] = name
        moment.update(show={"region": "MIRROR"}, say=[{"labels": [{"region": region, "word": wi, "text": name}]}])
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    overlay, = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "KEY-01"]
    start = overlay["start"]["t"]
    assert abs(start + overlay["dur"] - timing["duration"]) < 1e-6
    assert [row["text"] for row in overlay["params"]["labels"]] == ["Flagellation", "Crucifixion"]
    assert [round(start + row["at"], 3) for row in overlay["params"]["labels"]] == [
        round(timing["words"][m["say"][0]["labels"][0]["word"]]["s"], 3) for m in visual["moments"]]
    metric = pointer_metrics(sb, visual, timing, picks)[-1]
    assert metric["asked"] == metric["drawn"] == 2
    # 12-03: the joined key passed here but the saved storyboard was refused (spoken_timing not in the registry).
    assert overlay["params"].get("spoken_timing") is True
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]


def test_ring_ends_at_a_second_name_even_if_the_parts_are_far_apart():
    regions = {
        "PIN": {"x": 1550, "y": 1500, "rx": 25, "ry": 25},
        "CLASP": {"x": 2250, "y": 1500, "rx": 25, "ry": 25},
    }
    cast = [{"id": "clasp", "kind": "thing", "name": "clasp", "also": [], "strip": False,
             "sub": "", "shown_by": [{"region": "CLASP"}]}]
    visual, timing, picks = _scene([6], regions=regions, cast=cast)
    visual["moments"][0]["say"] = [{"point": [{"region": "PIN", "word": 0}]}]
    timing["words"][0]["w"], timing["words"][3]["w"] = "pin", "clasp"
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    ring = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == "AN-01")
    assert ring["start"]["t"] + ring["dur"] == timing["words"][3]["s"]
    assert any(n["rule"] == "C6" and "ended" in n["what"] and "CLASP" in n["what"] for n in notes)



def test_large_region_reframe_preserves_the_pointer_and_a_safe_push(tmp_path):
    from bti.engine.viewchecks import camera_at, region_point_box
    from bti.scorecard.metrics import _ctx_for, _metric_head_cut_views, _metric_region_framing
    from bti.visual.views import THING_VISIBLE_SHARE, region_view_fits

    regions = {
        "CAP": dict(x=920, y=610, rx=170, ry=230),
        "CABINET": dict(x=1300, y=1310, rx=300, ry=600),
        "LOCK": dict(x=1280, y=1410, rx=14, ry=8),
    }
    visual, timing, picks = _scene([8, 22, 7], regions=regions)
    visual["heads"] = ["CAP"]
    picks["assets"]["A"].update(width=1920, height=2400)
    item = visual["moments"][1]
    timing["words"][item["w0"] + 14]["w"] = "lock"
    item.update(show={"region": "CABINET"}, move="push",
                say=[{"point": [{"region": "LOCK", "word": item["w0"] + 14}]}])
    board, _ = compose(visual, timing, picks, "gae")
    ctx = _ctx_for(tmp_path, board, timing, registry.load_bundle("gae"))
    i = next(i for i, shot in enumerate(ctx.shots) if shot.get("moment") == item["id"])
    span = ctx.spans[i]
    keys = ctx.keys_of(i, span)
    box = region_point_box(regions["CABINET"])
    assert all(region_view_fits(box, camera_at(keys, t), THING_VISIBLE_SHARE) for t in span)
    assert keys[0][3] < keys[-1][3]
    assert any(o["technique"] in ("AN-01", "X-HI-01") for o in ctx.shots[i]["overlays"])
    assert _metric_head_cut_views(ctx, "A", visual)["items"] == []
    assert _metric_region_framing(ctx, "A", visual)["items"] == []

    for key in ctx.shots[i]["params"]["camera"]:
        key.update(cx=1300, cy=1600, zoom=2)
    assert _metric_region_framing(ctx, "A", visual)["items"][0]["region"] == "CABINET"
