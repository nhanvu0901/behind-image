from bti.scorecard.pointer import pointer_metrics


def test_three_lines_find_missing_bad_ring_and_late_pointer():
    visual = {"moments": [{"id": "m1", "say": [{"point": [{"region": "A", "word": 0}, {"region": "B", "word": 1}]}]}]}
    timing = {"words": [{"s": 0}, {"s": 1}]}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"A": {"x": 100, "y": 100, "rx": 20, "ry": 20}, "B": {"x": 50, "y": 50, "rx": 2, "ry": 2}}}}}
    sb = {"shots": [{"id": "s", "start": {"t": 0}, "overlays": [{"technique": "AN-01", "start": {"t": 2}, "params": {"at": "A", "radius": 21}}]}],
          "compose_notes": [{"moment": "m1", "region": "B", "reason": "outside"}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert all(not metrics[k]["ok"] for k in ("pointer_not_enclosing", "pointer_off_word", "pointers_asked_vs_drawn"))
    assert metrics["pointers_asked_vs_drawn"]["asked"] == 2
    assert metrics["pointers_asked_vs_drawn"]["drawn"] == 1
    assert metrics["pointers_asked_vs_drawn"]["items"][0]["reason"] == "outside"


def test_person_and_fills_are_accepted_omissions():
    visual = {"moments": [{"id": "m1", "say": [{"point": [{"region": "A", "word": 0}]}]}]}
    timing = {"duration": 5, "words": [{"s": 0}]}
    region = {"x": 500, "y": 500, "rx": 250, "ry": 250}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"A": region}}}}
    camera = [{"at": {"rel": 0}, "cx": 500, "cy": 500, "zoom": 1}, {"at": {"rel": 1}, "cx": 500, "cy": 500, "zoom": 1}]
    sb = {"shots": [{"id": "s", "start": {"t": 0}, "slots": {"image": {"asset": "main"}}, "params": {"camera": camera}}], "compose_notes": [{"moment": "m1", "region": "A", "reason": "fills"}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    metric = metrics["pointers_asked_vs_drawn"]
    assert metric["ok"] and metric["value"] == 0
    assert metric["asked"] == metric["shown_by_camera"] == 1
    assert metric["drawn"] == 0


def test_ring_with_manual_center_must_enclose_requested_box():
    visual = {"moments": [{"id": "m1", "say": [{"point": [{"region": "A", "word": 0}]}]}]}
    timing = {"duration": 5, "words": [{"s": 0}]}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"A": {"x": 100, "y": 100, "rx": 20, "ry": 20}}}}}
    sb = {"shots": [{"id": "s", "start": {"t": 0}, "overlays": [{"technique": "AN-01", "start": {"t": 0}, "params": {"at": [110, 100], "radius": 29}}]}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert not metrics["pointer_not_enclosing"]["ok"]


def test_reading_box_counts_as_the_requested_pointer():
    visual = {"moments": [{"id": "m", "say": [{"point": [{"region": "A", "word": 0}]}, {"read": {"region": "A", "text": "Words"}}]}]}
    timing = {"duration": 5, "words": [{"s": 1}]}
    sb = {"shots": [{"id": "s", "start": {"t": 0}, "overlays": [{"technique": "DOC-01", "start": {"t": 0}, "dur": 5, "params": {"lit": [{"ref": "A"}]}}]}], "compose_notes": [{"moment": "m", "region": "A", "reason": "read"}]}
    m = {x["key"]: x for x in pointer_metrics(sb, visual, timing, {})}["pointers_asked_vs_drawn"]
    assert m["asked"] == 1 and m["drawn"] == 1 and m["ok"]


def test_enclosure_uses_the_storyboard_region_actually_rendered():
    visual = {"moments": [{"id": "m", "say": [{"point": [{"region": "A", "word": 0}]}]}]}
    timing = {"duration": 5, "words": [{"s": 0}]}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"A": {"x": 100, "y": 100, "rx": 5, "ry": 5}}}}}
    sb = {"assets": {"main": {"regions": {"A": {"x": 100, "y": 100, "rx": 50, "ry": 50}}}}, "shots": [{"id": "s", "start": {"t": 0}, "overlays": [{"technique": "AN-01", "start": {"t": 0}, "params": {"at": "A", "radius": 10}}]}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert not metrics["pointer_not_enclosing"]["ok"]


def test_stale_fills_note_does_not_hide_a_small_unpointed_region():
    visual = {"moments": [{"id": "m", "say": [{"point": [{"region": "A", "word": 0}]}]}]}
    timing = {"duration": 5, "words": [{"s": 1}]}
    region = {"x": 100, "y": 100, "rx": 5, "ry": 5}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"A": region}}}}
    camera = [{"at": {"rel": 0}, "cx": 100, "cy": 100, "zoom": 1}, {"at": {"rel": 1}, "cx": 100, "cy": 100, "zoom": 1}]
    sb = {"shots": [{"id": "s", "moment": "m", "start": {"t": 0}, "slots": {"image": {"asset": "main"}}, "params": {"camera": camera}, "overlays": []}], "compose_notes": [{"moment": "m", "region": "A", "reason": "fills"}]}
    metric = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}["pointers_asked_vs_drawn"]
    assert metric["ok"] and metric["items"][0]["reason"] == "unknown"


def test_frame_filling_label_is_counted_from_its_c7_note():
    visual = {"moments": [{"id": "m", "say": [
        {"labels": [{"region": "A", "word": 0}]}, {"point": [{"region": "A", "word": 1}]},
    ]}]}
    timing = {"duration": 5, "words": [{"s": 1}, {"s": 2}]}
    sb = {"shots": [], "compose_notes": [
        {"rule": "C6", "moment": "m", "region": "A", "reason": "outside"},
        {"rule": "C7", "moment": "m", "region": "A", "reason": "fills"},
    ]}
    metric = pointer_metrics(sb, visual, timing, {})[-1]
    assert metric["shown_by_camera"] == 1
    assert metric["value"] == 1
    assert [(item["reason"], item["acceptable"]) for item in metric["items"]] == [("fills", True), ("outside", False)]


def test_only_actionable_omission_reasons_are_counted_and_split():
    reasons = ('outside', 'timing', 'group', 'device_overlap', 'group_mixed_devices', 'repeat')
    visual = {'moments': [{'id': 'm', 'say': [{'point': [{'region': str(i), 'word': i} for i in range(len(reasons))]}]}]}
    timing = {'duration': 10, 'words': [{'s': i} for i in range(len(reasons))]}
    sb = {'shots': [], 'compose_notes': [{'moment': 'm', 'region': str(i), 'reason': reason} for i, reason in enumerate(reasons)]}
    metric = {m['key']: m for m in pointer_metrics(sb, visual, timing, {})}['pointers_asked_vs_drawn']
    assert metric['value'] == 5 and not metric['ok']
    assert metric['split'] == {**{reason: 1 for reason in sorted(reasons[:-1])}, 'under_strip': 0, 'outside_frame': 0, 'no_space': 0}


def test_a_request_never_takes_the_mark_of_a_later_moment():
    """BRIEF-1 C.5, the Eligius v2 shape: m39 asks for COIN_STACK at 256.4 s and has no mark; s_m74 draws it at 545.7 s for its own request."""
    visual = {"moments": [{"id": "m39", "say": [{"point": [{"region": "COIN_STACK", "word": 0}]}]},
                          {"id": "m74", "say": [{"point": [{"region": "COIN_STACK", "word": 1}]}]}]}
    timing = {"duration": 600, "words": [{"s": 256.4}, {"s": 545.5}]}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"COIN_STACK": {"x": 100, "y": 100, "rx": 20, "ry": 20}}}}}
    sb = {"shots": [{"id": "s_m39", "moment": "m39", "start": {"t": 250}, "overlays": []},
                    {"id": "s_m74", "moment": "m74", "start": {"t": 540},
                     "overlays": [{"technique": "AN-01", "start": {"t": 545.7}, "params": {"at": "COIN_STACK", "radius": 30}}]}],
          "compose_notes": [{"moment": "m39", "rule": "C6", "region": "COIN_STACK", "reason": "no_space"}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, picks)}
    assert metrics["pointer_off_word"]["ok"] and metrics["pointer_off_word"]["items"] == []
    asked = metrics["pointers_asked_vs_drawn"]
    assert asked["asked"] == 2 and asked["drawn"] == 1 and not asked["ok"]
    assert [(i["moment"], i["reason"]) for i in asked["items"]] == [("m39", "no_space")]


def test_a_mark_in_a_shot_without_moment_pairs_by_the_shot_that_holds_the_word():
    visual = {"moments": [{"id": "m1", "say": [{"point": [{"region": "A", "word": 0}]}]}]}
    timing = {"duration": 20, "words": [{"s": 3.0}]}
    sb = {"shots": [{"id": "s1", "start": {"t": 0}, "overlays": [{"technique": "AN-01", "start": {"t": 3.2}, "params": {"at": "A"}}]},
                    {"id": "s2", "start": {"t": 10}, "overlays": [{"technique": "AN-01", "start": {"t": 12}, "params": {"at": "A"}}]}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, {})}
    assert metrics["pointers_asked_vs_drawn"]["drawn"] == 1
    # the mark of s2 has no request of its own: reported as today, and the request is not called off the word
    assert [(i.get("shot"), "drawn_time" in i) for i in metrics["pointer_off_word"]["items"]] == [("s2", False)]


def test_two_requests_on_one_region_in_one_moment_take_the_nearest_marks():
    visual = {"moments": [{"id": "m", "say": [{"point": [{"region": "A", "word": 0}, {"region": "A", "word": 1}]}]}]}
    timing = {"duration": 20, "words": [{"s": 2.0}, {"s": 6.0}]}
    sb = {"shots": [{"id": "s", "moment": "m", "start": {"t": 0}, "overlays": [
        {"technique": "AN-01", "start": {"t": 6.1}, "params": {"at": "A"}},
        {"technique": "AN-01", "start": {"t": 2.1}, "params": {"at": "A"}}]}]}
    metrics = {m["key"]: m for m in pointer_metrics(sb, visual, timing, {})}
    assert metrics["pointer_off_word"]["ok"] and metrics["pointers_asked_vs_drawn"]["drawn"] == 2
