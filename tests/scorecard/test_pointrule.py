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
