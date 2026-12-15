"""Tests for the composer & engine form rules (formrules)."""
from __future__ import annotations

from copy import deepcopy

from bti.compose import compose
from bti.draft.camera import ensure_no_one_sided_edge
from bti.engine import registry, storyboard
from bti.engine.techniques.explain_over import key_label_layout, key_layout_inputs, min_read_seconds
from bti.engine.timing import Timing
from bti.engine.viewchecks import box_inside_frame, camera_at, region_point_box
from bti.scorecard.pointer import pointer_metrics


def _make_scene(durations, *, width=3840, height=5253, regions=None, cast=None, words_list=None):
    words = []
    beats = []
    moments = []
    t = 0.0
    for idx, dur in enumerate(durations):
        w0 = len(words)
        tokens = (words_list[idx] if words_list and idx < len(words_list) else [f"word{idx}_{k}" for k in range(max(4, int(round(dur / 0.45))))])
        step = dur / len(tokens)
        for k, tok in enumerate(tokens):
            words.append({"w": tok + ("." if k == len(tokens) - 1 and not tok.endswith(".") else ""),
                          "s": round(t, 4), "e": round(t + step * 0.9, 4)})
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
    picks = {
        "main_asset": "A",
        "assets": {"A": {"kind": "image", "file": "main.png", "width": width, "height": height, "regions": regions or {}}},
    }
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "n", "timing": "t"},
        "cast": cast or [],
        "wanted": [],
        "moments": moments,
    }
    return visual, timing, picks


def test_pull_reframes_to_keep_a_single_point_visible_for_its_overlay():
    regions = {
        "LOW": {"x": 1900, "y": 2950, "rx": 250, "ry": 250},
        "SUBJECT": {"x": 1800, "y": 2250, "rx": 760, "ry": 1490},
        "DETAIL": {"x": 2850, "y": 250, "rx": 140, "ry": 90},
    }
    visual, timing, picks = _make_scene([5, 10], height=3800, regions=regions)
    first, second = visual["moments"]
    first["show"] = {"region": "LOW"}
    second.update(show={"region": "SUBJECT"}, move="pull", **{"from": "previous"},
                  say=[{"point": [{"region": "DETAIL", "word": second["w0"] + 4}]}])

    sb, _ = compose(visual, timing, picks, {"id": "gae"})

    shot = next(shot for shot in sb["shots"] if shot["moment"] == second["id"])
    mark = next((ov for ov in shot["overlays"] if ov["params"].get("at") == "DETAIL"), None)
    assert mark is not None
    tm = Timing(timing)
    keys = [(tm.resolve(k["at"], shot["start"]["t"], timing["duration"]),
             k["cx"], k["cy"], k["zoom"], k["ease"]) for k in shot["params"]["camera"]]
    box = region_point_box(regions["DETAIL"])
    for i in range(21):
        pose = camera_at(keys, mark["start"]["t"] + i * mark["dur"] / 20)
        assert box_inside_frame(box, *pose, tol=0)[0]


def test_camera_makes_vertical_label_room_for_three_adjacent_parts():
    regions = {
        "GROUP": {"x": 2100, "y": 1000, "rx": 335, "ry": 265},
        "LEFT": {"x": 1890, "y": 1000, "rx": 125, "ry": 265},
        "MIDDLE": {"x": 2100, "y": 1000, "rx": 60, "ry": 265},
        "RIGHT": {"x": 2310, "y": 1000, "rx": 125, "ry": 265},
    }
    visual, timing, picks = _make_scene([12], regions=regions)
    visual["moments"][0].update(show={"region": "GROUP"}, move="push", say=[{"labels": [
        {"region": "RIGHT", "text": "Right", "word": 5},
        {"region": "MIDDLE", "text": "Middle", "word": 12},
        {"region": "LEFT", "text": "Left", "word": 18},
    ]}])

    sb, _ = compose(visual, timing, picks, {"id": "gae"})

    mark = next(ov for ov in sb["shots"][0]["overlays"] if ov["technique"] == "KEY-01")
    assert [row["ref"] for row in mark["params"]["labels"]] == ["RIGHT", "MIDDLE", "LEFT"]
    last = sb["shots"][0]["params"]["camera"][-1]
    inputs = key_layout_inputs(mark["params"]["labels"], sb["assets"]["A"],
                               (last["cx"], last["cy"], last["zoom"]), registry.load_bundle("gae"),
                               mark["dur"], mark["params"]["avoid_regions"])
    positions, _ = key_label_layout(*inputs)
    _, mid_baseline, _ = positions[1]
    group_top, group_bottom = inputs[5][1], inputs[5][3]
    assert mid_baseline < group_top or mid_baseline > group_bottom
    metric = pointer_metrics(sb, visual, timing, picks)[-1]
    assert metric["drawn"] == 3 and metric["value"] == 0


def test_rule1_key01_frames_union_uses_word_field_avoids_regions_and_cuts_long_labels():
    regs = {
        "MIRROR": {"x": 1940, "y": 1560, "rx": 300, "ry": 300, "label": "convex mirror"},
        "MIRROR_GLASS": {"x": 1940, "y": 1560, "rx": 160, "ry": 155, "label": "mirror glass"},
        "AGONY_ROUNDEL": {"x": 1946, "y": 1800, "rx": 16, "ry": 16, "label": "bottom roundel: Christ praying in the garden", "thing": "Agony in the Garden"},
        "FLAGELLATION_ROUNDEL": {"x": 1712, "y": 1484, "rx": 16, "ry": 16, "label": "roundel of Christ's whipping", "thing": "Flagellation"},
        "CRUCIFIXION_ROUNDEL": {"x": 1950, "y": 1324, "rx": 16, "ry": 16, "label": "roundel of death on the cross", "thing": "Crucifixion"},
        "ROUNDELS_LEFT": {"x": 1814, "y": 1570, "rx": 182, "ry": 310, "label": "left roundels"},
    }
    sent = ["Among", "them", "are", "Christ", "praying", "in", "the", "garden", "Christ", "being", "whipped", "and", "Christ", "on", "the", "cross"]
    visual, timing, picks = _make_scene([6.0, 5.0], regions=regs, words_list=[sent, ["Then", "the", "next", "shot", "starts", "here"]])
    visual["moments"][0].update(
        show={"region": "ROUNDELS_LEFT"},
        move="push",
        say=[{"labels": [
            {"region": "AGONY_ROUNDEL", "text": "Agony in the Garden", "word": 4},
            {"region": "FLAGELLATION_ROUNDEL", "text": "Flagellation", "word": 10},
            {"region": "CRUCIFIXION_ROUNDEL", "text": "Crucifixion", "word": 15},
            {"region": "MIRROR_GLASS", "text": "This label has far too many words", "word": 2},
        ]}],
    )
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot0 = sb["shots"][0]
    end_z = shot0["params"]["camera"][-1]["zoom"]
    assert end_z >= 1.35
    ov = next(o for o in shot0["overlays"] if o["technique"] == "KEY-01")
    assert [row["text"] for row in ov["params"]["labels"]] == ["Agony in the Garden", "Flagellation", "Crucifixion"]
    assert any("label_too_long" in n["what"] for n in notes)
    assert ov["params"]["highlight_parts"] is True
    assert ov["params"]["leader"] == "hairline"
    assert "MIRROR_GLASS" in ov["params"]["avoid_regions"]
    assert "MIRROR" in ov["params"]["avoid_regions"]
    # Explicit word timing makes the three labels appear strictly at their spoken words.
    ats = [row["at"] for row in ov["params"]["labels"]]
    assert ats[0] < ats[1] < ats[2]

    # Labels without explicit `word` appear together at at=0 with a note.
    v_noword = deepcopy(visual)
    v_noword["moments"][0]["say"] = [{"labels": [
        {"region": "AGONY_ROUNDEL", "text": "Agony in the Garden"},
        {"region": "FLAGELLATION_ROUNDEL", "text": "Flagellation"},
        {"region": "CRUCIFIXION_ROUNDEL", "text": "Crucifixion"},
    ]}]
    sb_nw, notes_nw = compose(v_noword, timing, picks, {"id": "gae"})
    ov_nw = next(o for o in sb_nw["shots"][0]["overlays"] if o["technique"] == "KEY-01")
    assert [row["at"] for row in ov_nw["params"]["labels"]] == [0, 0, 0]
    assert any("together" in n["what"] for n in notes_nw)


def test_rule5_number_frames_counted_region_keeps_bright_sits_outside_or_omits():
    regs = {
        "MIRROR_ON_WALL": {"x": 1926, "y": 1566, "rx": 303, "ry": 302, "label": "convex mirror"},
        "MICRO_DOT": {"x": 1926, "y": 1566, "rx": 10, "ry": 10, "label": "tiny dot"},
    }
    sent0 = ["Ten", "tiny", "round", "scenes", "run", "around", "the", "mirror"]
    sent1 = ["Two", "tiny", "marks", "are", "on", "the", "whole", "wall"]
    sent2 = ["One", "microscopic", "dot", "is", "too", "small", "to", "see"]
    visual, timing, picks = _make_scene(
        [5.0, 5.0, 5.0], regions=regs,
        words_list=[sent0, sent1, sent2],
    )
    visual["moments"][0].update(show={"region": "MIRROR_ON_WALL"}, move="push", say=[{"number": {"text": "10", "of": "tiny round scenes"}}])
    visual["moments"][1].update(show={"whole": True}, move="hold", say=[{"number": {"text": "2", "of": "marks"}}])
    visual["moments"][2].update(show={"region": "MICRO_DOT"}, move="push", say=[{"number": {"text": "1", "of": "micro dot"}}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})

    # Moment 0: NUM-01 has highlight_regions=["MIRROR_ON_WALL"] and emits C7 note.
    ov0 = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == "NUM-01")
    assert ov0["params"]["highlight_regions"] == ["MIRROR_ON_WALL"]
    assert ov0["params"]["align"] in ("left", "right")
    assert any(n["moment"] == "m000" and n["rule"] == "C7" and "MIRROR_ON_WALL" in n["what"] for n in notes)

    # Moment 1 (whole view -> no counted region shown): NUM-01 omitted with compose_note.
    assert not any(o["technique"] == "NUM-01" for o in sb["shots"][1]["overlays"])
    assert any(n["moment"] == "m001" and n["rule"] == "C7" and "number omitted" in n["what"] for n in notes)

    # Moment 2 (MICRO_DOT 20x20 px -> max S at sharp_limit=2.0 is 40/1080 = 0.037 < 0.06): NUM-01 omitted with compose_note.
    assert not any(o["technique"] == "NUM-01" for o in sb["shots"][2]["overlays"])
    assert any(n["moment"] == "m002" and n["rule"] == "C7" and "MICRO_DOT" in n["what"] and "number omitted" in n["what"] for n in notes)


def test_rule3_last_ring_of_list_held_at_least_2_5s_and_passes_pointer_scorecard():
    regs = {
        "CLOSING": {"x": 1920, "y": 2600, "rx": 1200, "ry": 1100, "label": "main subject"},
        "LEFT": {"x": 1820, "y": 1570, "rx": 180, "ry": 300, "label": "left side"},
        "R1": {"x": 1946, "y": 1800, "rx": 36, "ry": 36, "label": "one"},
        "R2": {"x": 1712, "y": 1484, "rx": 36, "ry": 36, "label": "two"},
        "R3": {"x": 1950, "y": 1324, "rx": 36, "ry": 36, "label": "three"},
    }
    # The last ring word is near 3.6s. The next shot can lend time before the closing line.
    visual, timing, picks = _make_scene(
        [4.0, 6.0, 3.0], regions=regs,
        words_list=[["Look", "at", "one", "and", "two", "and", "also", "three"], ["Then", "the", "next", "thing", "begins", "here", "after", "that"]],
    )
    visual["moments"][0].update(
        show={"region": "LEFT"}, move="push",
        say=[{"point": [{"region": "R1", "word": 2}, {"region": "R2", "word": 4}, {"region": "R3", "word": 7}]}],
    )
    visual["moments"][-1]["show"] = {"region": "CLOSING"}
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    rings = [o for o in sb["shots"][0]["overlays"] if o["technique"] == "AN-01"]
    assert len(rings) == 3
    last_ring = rings[-1]
    assert last_ring["params"]["hold_s"] >= 2.5 - 1e-6
    assert sb["shots"][1]["start"]["t"] > 4.0
    assert any("last ring holds 2.5s" in n["what"] or "held past sentence" in n["what"] for n in notes)
    pm = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert all(pm[k]["ok"] for k in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn")), pm

    # Tight boundary: the final ring cannot hold 2.5 seconds and is omitted.
    v2, t2, p2 = _make_scene(
        [4.0, 3.0, 3.0], regions=regs,
        words_list=[["Look", "at", "one", "and", "two", "and", "also", "three"], ["Short", "next", "shot", "only", "three", "seconds"]],
    )
    v2["moments"][0].update(
        show={"region": "LEFT"}, move="push",
        say=[{"point": [{"region": "R1", "word": 2}, {"region": "R2", "word": 4}, {"region": "R3", "word": 7}]}],
    )
    v2["moments"][-1]["show"] = {"region": "CLOSING"}
    sb2, _ = compose(v2, t2, p2, {"id": "gae"})
    rings2 = [o for o in sb2["shots"][0]["overlays"] if o["technique"] == "AN-01"]
    assert len(rings2) == 2
    assert rings2[-1]["start"]["t"] + rings2[-1]["dur"] <= t2["words"][7]["s"] + 1e-6
    pm2 = {m["key"]: m for m in pointer_metrics(sb2, v2, t2, p2)}
    assert all(pm2[k]["ok"] for k in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn")), pm2


def test_rule4_no_one_sided_edge_bleed_across_pull_back_and_content_box():
    # Exact reproduction of Arnolfini s_m043 pull-back from right-edge close-up to whole painting.
    keys = [
        {"at": {"rel": 0.0}, "cx": 2793.41, "cy": 1266.0, "zoom": 0.91727, "ease": "inout_cubic"},
        {"at": {"rel": 1.0}, "cx": 1920.0, "cy": 2626.5, "zoom": 0.19634, "ease": "linear"},
    ]
    cleaned, changed = ensure_no_one_sided_edge(keys, (0.0, 0.0, 3840.0, 5253.0))
    assert changed and len(cleaned) >= 4
    resolved = [(k["at"]["rel"], k["cx"], k["cy"], k["zoom"], k["ease"]) for k in cleaned]
    for step in range(51):
        cx, cy, z = camera_at(resolved, step / 50.0)
        hw, hh = 1920.0 / (2.0 * z), 1080.0 / (2.0 * z)
        fx0, fy0, fx1, fy1 = cx - hw, cy - hh, cx + hw, cy + hh
        left_out = max(0.0, -fx0) * z
        right_out = max(0.0, fx1 - 3840.0) * z
        top_out = max(0.0, -fy0) * z
        bot_out = max(0.0, fy1 - 5253.0) * z
        if left_out > 0.1 or right_out > 0.1:
            assert abs(left_out - right_out) < 0.2, (step, left_out, right_out)
        if top_out > 0.1 or bot_out > 0.1:
            assert abs(top_out - bot_out) < 0.2, (step, top_out, bot_out)

    # Left-edge pull-back with a non-zero content_box also has zero one-sided bleed.
    pbox = (100.0, 80.0, 3740.0, 5170.0)
    left_keys = [
        {"at": {"rel": 0.0}, "cx": 1091.0, "cy": 943.0, "zoom": 0.8654, "ease": "inout_cubic"},
        {"at": {"rel": 1.0}, "cx": 1920.0, "cy": 2625.0, "zoom": 0.20, "ease": "linear"},
    ]
    cleaned_l, changed_l = ensure_no_one_sided_edge(left_keys, pbox)
    assert changed_l
    res_l = [(k["at"]["rel"], k["cx"], k["cy"], k["zoom"], k["ease"]) for k in cleaned_l]
    for step in range(51):
        cx, cy, z = camera_at(res_l, step / 50.0)
        hw, hh = 1920.0 / (2.0 * z), 1080.0 / (2.0 * z)
        lo_x = max(0.0, pbox[0] - (cx - hw)) * z
        hi_x = max(0.0, (cx + hw) - pbox[2]) * z
        lo_y = max(0.0, pbox[1] - (cy - hh)) * z
        hi_y = max(0.0, (cy + hh) - pbox[3]) * z
        if lo_x > 0.1 or hi_x > 0.1:
            assert abs(lo_x - hi_x) < 0.2
        if lo_y > 0.1 or hi_y > 0.1:
            assert abs(lo_y - hi_y) < 0.2

    # End-to-end compose on a right-edge region followed by whole pull-back preserves valid storyboard.
    regs = {"BED_TOP": {"x": 3300, "y": 1100, "rx": 540, "ry": 600, "label": "bed"}}
    v_e2e, t_e2e, p_e2e = _make_scene([3.5, 5.5], regions=regs)
    v_e2e["moments"][0].update(show={"region": "BED_TOP"}, move="push")
    v_e2e["moments"][1].update(show={"whole": True}, move="pull", **{"from": "previous"})
    sb_e2e, _ = compose(v_e2e, t_e2e, p_e2e, {"id": "gae"})
    assert not [i for i in storyboard.validate(sb_e2e, Timing(t_e2e), registry.load_bundle("gae")) if i["level"] == "error"]
    s1 = sb_e2e["shots"][1]
    tm1 = Timing(t_e2e)
    st1, en1 = tm1.resolve(s1["start"]), t_e2e["duration"]
    r1 = [(tm1.resolve(k["at"], st1, en1), k["cx"], k["cy"], k["zoom"], k["ease"]) for k in s1["params"]["camera"]]
    for step in range(41):
        cx, cy, z = camera_at(r1, st1 + (en1 - st1) * step / 40.0)
        hw = 1920.0 / (2.0 * z)
        lo_x = max(0.0, -(cx - hw)) * z
        hi_x = max(0.0, (cx + hw) - 3840.0) * z
        if lo_x > 0.1 or hi_x > 0.1:
            assert abs(lo_x - hi_x) < 0.2


def test_key_precheck_omits_each_offscreen_label_with_reason(monkeypatch):
    from importlib import import_module
    composer = import_module('bti.compose.composer')
    keys = [{'at': {'rel': 0}, 'cx': 1920, 'cy': 1000, 'zoom': 1.5, 'ease': 'linear'},
            {'at': {'rel': 1}, 'cx': 1920, 'cy': 1000, 'zoom': 1.5, 'ease': 'linear'}]
    monkeypatch.setattr(composer, 'build_main_camera', lambda *args, **kwargs: deepcopy(keys))
    regions = {
        'LEFT': {'x': -500, 'y': 1000, 'rx': 10, 'ry': 10},
        'MID': {'x': 1920, 'y': 1000, 'rx': 10, 'ry': 10},
        'RIGHT': {'x': 4340, 'y': 1000, 'rx': 10, 'ry': 10},
    }
    visual, timing, picks = _make_scene([8], regions=regions)
    visual['moments'][0].update(show={'region': 'MID'}, say=[{'labels': [
        {'region': 'LEFT', 'text': 'Left part'},
        {'region': 'MID', 'text': 'Middle part'},
        {'region': 'RIGHT', 'text': 'Right part'},
    ]}])
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    overlay = next(o for o in sb['shots'][0]['overlays'] if o['technique'] == 'KEY-01')
    refs = {row['ref'] for row in overlay['params']['labels']}
    omitted = {n.get('region') for n in notes if n.get('reason') == 'outside_frame'}
    assert omitted == {'LEFT', 'RIGHT'}
    assert refs == {'MID'}
    assert all('outside' in n['what'] for n in notes if n.get('reason') == 'outside_frame')


def test_key_precheck_notes_every_label_without_space(monkeypatch):
    from bti.engine.techniques import explain_over
    original_art = explain_over.Art
    # Oversized text forces a genuinely full frame, exercising the real solver.
    monkeypatch.setattr(explain_over, 'Art', lambda text, kind, cap, *args: original_art(text, kind, cap * 30, *args))
    regions = {'CENTRE': {'x': 1920, 'y': 1500, 'rx': 50, 'ry': 50}}
    visual, timing, picks = _make_scene([8], regions=regions)
    rows = [{'region': 'CENTRE', 'text': 'WideName%s' % index} for index in range(5)]
    visual['moments'][0].update(show={'region': 'CENTRE'}, say=[{'labels': rows}])
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    keys = [o for o in sb['shots'][0]['overlays'] if o['technique'] == 'KEY-01']
    kept = [label['text'] for label in keys[0]['params']['labels']] if keys else []
    dropped = [n for n in notes if n.get('reason') == 'no_space']
    assert dropped
    assert len(kept) + len(dropped) == len(rows)
    for note in dropped:
        assert 'no space inside frame' in note['what']
        assert note['region'] == 'CENTRE'
        assert any(row['text'] in note['what'] for row in rows if row['text'] not in kept)


def _six_labelled_moments(monkeypatch, *, factor=8, spoken_apart=True):
    """Six moments on the whole painting (C1 joins them into one shot), one label each; the labels are drawn `factor` times
    larger than normal so that the six do not fit on screen at once, as on a triptych shown whole with a crowded avoid list."""
    from bti.engine.techniques import explain_over
    original_art = explain_over.Art
    monkeypatch.setattr(explain_over, 'Art', lambda text, kind, cap, *args: original_art(text, kind, cap * factor, *args))
    regions = {'P%d' % (k + 1): {'x': 700 + 1200 * (k % 3), 'y': 900 + 600 * (k // 3), 'rx': 80, 'ry': 80} for k in range(6)}
    visual, timing, picks = _make_scene([6] * 6, width=3840, height=2400, regions=regions)
    first = visual['moments'][0]
    for k, moment in enumerate(visual['moments']):
        word = moment['w0'] + 1 if spoken_apart else first['w0'] + 1 + k
        label = {'region': 'P%d' % (k + 1), 'text': 'Part%d' % (k + 1), 'word': word}
        owner = moment if spoken_apart else first
        if not owner['say']:
            owner['say'] = [{'labels': []}]
        owner['say'][0]['labels'].append(label)
    return visual, timing, picks


def test_joined_moments_show_crowded_labels_in_turn_instead_of_dropping_one(monkeypatch):
    visual, timing, picks = _six_labelled_moments(monkeypatch)
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert len(sb['shots']) == 1
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle('gae'))
    assert not [issue for issue in issues if issue['level'] == 'error']
    shot = sb['shots'][0]
    keys = [o for o in shot['overlays'] if o['technique'] == 'KEY-01']
    assert not [n for n in notes if n.get('reason') in ('no_space', 'outside_frame')]
    assert len(keys) >= 2
    assert any('consecutive keys' in n['what'] for n in notes)
    shown = [row['text'] for key in keys for row in key['params']['labels']]
    assert shown == ['Part%d' % k for k in range(1, 7)]
    words = timing['words']
    spoken = {'Part%d' % (k + 1): words[m['w0'] + 1]['s'] for k, m in enumerate(visual['moments'])}
    fade = float(keys[0]['params'].get('fade_s', 0.3))
    for key, following in zip(keys, keys[1:] + [None]):
        rows = key['params']['labels']
        assert len(rows) >= 2                                   # never a one-label key (device_too_little)
        start, stop = key['start']['t'], key['start']['t'] + key['dur']
        assert shot['start']['t'] <= start < stop <= timing['duration'] + 1e-6
        for row in rows:
            assert abs(start + row['at'] - spoken[row['text']]) < 1e-3
        leave = float(key['params'].get('leave_s', 0.5))
        if following is not None:
            # the key starts leaving when the next one starts and is gone leave_s later (a cross-fade, never stacked to the end)
            assert key['params'].get('spoken_leave') is True
            assert abs(stop - leave - following['start']['t']) < 1e-6
            last = rows[-1]
            assert following['start']['t'] - (start + last['at']) - fade >= min_read_seconds(last['text']) - 1e-6
        else:
            assert not key['params'].get('spoken_leave')            # the last key stays to the end of the shot
    metrics = {m['key']: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert metrics['pointers_asked_vs_drawn']['ok']


def test_crowded_labels_are_not_split_if_the_next_key_is_too_short(monkeypatch):
    visual, timing, picks = _six_labelled_moments(monkeypatch)
    for moment in visual['moments'][3:]:
        moment['say'][0]['labels'][0]['word'] = len(timing['words']) - 1

    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle('gae'))
    assert not [issue for issue in issues if issue['level'] == 'error']
    keys = [ov for shot in sb['shots'] for ov in shot['overlays'] if ov['technique'] == 'KEY-01']
    assert len(keys) == 1
    assert not keys[0]['params'].get('spoken_leave')


def test_crowded_labels_spoken_close_together_are_not_split(monkeypatch):
    # Labels a word apart leave no reading time between keys, so the crowded key uses the edge.
    visual, timing, picks = _six_labelled_moments(monkeypatch, spoken_apart=False)
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    keys = [o for s in sb['shots'] for o in s['overlays'] if o['technique'] == 'KEY-01']
    assert len(keys) == 1
    assert len(keys[0]['params']['labels']) == 6
    assert [n for n in notes if n.get('reason') == 'edge']
    assert not [n for n in notes if n.get('reason') == 'no_space']
    assert not any('consecutive keys' in n['what'] for n in notes)


def test_number_kept_at_edge_when_counted_region_fills_the_frame():
    regions = {"SHIELD": {"x": 960, "y": 800, "rx": 950, "ry": 790}}
    visual, timing, picks = _make_scene([8.0], width=1920, height=1600, regions=regions)
    visual["moments"][0].update(show={"region": "SHIELD"}, say=[{"number": {"text": "12", "of": "rivets"}}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    number = next(o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "NUM-01")
    assert number["params"]["frame_edge"]
    assert number["params"]["highlight_regions"] == ["SHIELD"]
    assert any(n.get("reason") == "edge" and n.get("region") == "SHIELD" for n in notes)
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]
