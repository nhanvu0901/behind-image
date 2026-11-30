from bti.scorecard.audit import screen_audit


def fixture():
    timing = {"duration": 8, "words": [{"w": "candle", "s": 1}, {"w": "idea", "s": 2}], "beats": [{"id": "b", "w0": 0, "w1": 2, "start": 0, "end": 8}]}
    regions = {"CANDLE": {"x": 100, "y": 100, "rx": 10, "ry": 10}, "MIRROR": {"x": 500, "y": 500, "rx": 30, "ry": 30}}
    picks = {"main_asset": "main", "assets": {"main": {"regions": regions}}}
    visual = {"cast": [{"id": "c", "kind": "thing", "name": "candle", "shown_by": [{"region": "CANDLE"}]}, {"id": "i", "kind": "idea", "name": "idea", "shown_by": []}], "moments": [{"id": "m", "w0": 0, "w1": 1, "about": "c"}, {"id": "n", "w0": 1, "w1": 2, "about": "i"}]}
    shot = {"id": "s", "start": {"t": 0}, "slots": {"image": {"asset": "main"}}, "params": {"camera": [{"at": {"rel": 0}, "cx": 500, "cy": 500, "zoom": 1}]}, "overlays": [{"technique": "X-HI-01", "start": {"t": 0}, "dur": 5, "params": {"at": "MIRROR", "rx": 30, "ry": 30}}]}
    return {"shots": [shot]}, timing, picks, visual


def test_dim_on_another_thing_and_skipped_idea():
    result = screen_audit(*fixture())
    assert result["counts"]["darkened"] == 1
    assert result["counts"]["pointer_elsewhere"] == 1
    assert result["skipped"] == 1
    assert result["sizes"][0]["value"] == round(20 / 1080, 4)


def test_borrowed_picture_is_separate():
    sb, timing, picks, visual = fixture()
    sb["shots"][0]["slots"]["image"]["asset"] = "other"
    result = screen_audit(sb, timing, picks, visual)
    assert result["counts"]["borrowed"] == 1
    assert result["counts"]["off_screen"] == 0


def test_legacy_subject_spoken_words_and_person_only_offscreen():
    sb, timing, picks, _ = fixture()
    picks.update(subjects=[{"id": "c", "name": "Candle", "kind": "person", "where": {"region": "CANDLE"}}], beats={"b": {"about": [{"id": "c", "words": "candle"}]}})
    sb["shots"][0]["params"]["camera"][0]["zoom"] = 5
    result = screen_audit(sb, timing, picks)
    assert result["counts"]["off_screen"] == 1
    assert result["counts"]["darkened"] == 0
    assert not result["sizes"]


def test_camera_arrival_after_one_second_is_reported():
    sb, timing, picks, visual = fixture()
    sb['shots'][0]['overlays'] = []
    sb['shots'][0]['params']['camera'] = [
        {'at': {'rel': 0}, 'cx': 2000, 'cy': 100, 'zoom': 2},
        {'at': {'rel': 1}, 'cx': 100, 'cy': 100, 'zoom': 2},
    ]
    result = screen_audit(sb, timing, picks, visual)
    assert result['counts']['off_screen'] == 1
    assert result['counts']['late'] == 1
    assert next(x for x in result['items'] if x['kind'] == 'late')['value'] > 1


def test_late_arrival_can_be_in_the_next_shot():
    sb, timing, picks, visual = fixture()
    sb['shots'][0]['params']['camera'] = [{'at': {'rel': 0}, 'cx': 2000, 'cy': 100, 'zoom': 2}]
    sb['shots'][0]['overlays'] = []
    sb['shots'].append({'id': 'next', 'start': {'t': 4}, 'slots': {'image': {'asset': 'main'}}, 'params': {'camera': [{'at': {'rel': 0}, 'cx': 100, 'cy': 100, 'zoom': 2}]}})
    result = screen_audit(sb, timing, picks, visual)
    assert result['counts']['late'] == 1
    assert next(x for x in result['items'] if x['kind'] == 'late')['value'] == 3


def test_person_is_not_reported_late_even_if_camera_arrives_later():
    sb, timing, picks, visual = fixture()
    visual['cast'][0]['kind'] = 'person'
    sb['shots'][0]['overlays'] = []
    sb['shots'][0]['params']['camera'] = [{'at': {'rel': 0}, 'cx': 2000, 'cy': 100, 'zoom': 2}, {'at': {'rel': 1}, 'cx': 100, 'cy': 100, 'zoom': 2}]
    result = screen_audit(sb, timing, picks, visual)
    assert result['counts']['off_screen'] == 1
    assert result['counts']['late'] == 0


def test_point_word_is_a_separate_request_when_subject_is_an_idea():
    sb, timing, picks, visual = fixture()
    visual['moments'] = [{'id': 'm', 'w0': 0, 'w1': 2, 'about': 'i', 'say': [{'point': [{'region': 'CANDLE', 'word': 0}]}]}]
    result = screen_audit(sb, timing, picks, visual)
    assert result['named'] == 1
    assert result['counts']['darkened'] == 1


def test_borrowed_picture_can_be_followed_by_late_painting_region():
    sb, timing, picks, visual = fixture()
    sb['shots'][0]['slots']['image']['asset'] = 'other'
    sb['shots'].append({'id': 'next', 'start': {'t': 4}, 'slots': {'image': {'asset': 'main'}}, 'params': {'camera': [{'at': {'rel': 0}, 'cx': 100, 'cy': 100, 'zoom': 2}]}})
    result = screen_audit(sb, timing, picks, visual)
    assert result['counts']['borrowed'] == 1
    assert result['counts']['late'] == 1


def test_screen_audit_does_not_change_scorecard_grade(tmp_path):
    from bti.scorecard.metrics import compute_metrics
    sb, timing, picks, visual = fixture()
    result = compute_metrics(tmp_path, sb=sb, timing=timing, picks=picks, visual=visual)
    assert result['screen_audit']['counts']['darkened'] == 1
    assert result['summary']['total'] == len(result['metrics'])
    assert all(m['key'] != 'screen_audit' for m in result['metrics'])


def test_ring_elsewhere_does_not_darken():
    sb, timing, picks, visual = fixture()
    sb['shots'][0]['overlays'][0].update(technique='AN-01', params={'at': 'MIRROR', 'radius': 30})
    result = screen_audit(sb, timing, picks, visual)
    assert result['counts']['pointer_elsewhere'] == 1
    assert result['counts']['darkened'] == 0


def test_name_alias_sets_spoken_time_instead_of_moment_start():
    sb, timing, picks, visual = fixture()
    timing['words'] = [{'w': 'the', 's': 1}, {'w': 'flame', 's': 2}]
    visual['cast'][0]['also'] = ['flame']
    visual['moments'] = [{'id': 'm', 'w0': 0, 'w1': 2, 'about': 'c'}]
    result = screen_audit(sb, timing, picks, visual)
    assert next(item for item in result['items'] if item['kind'] == 'darkened')['time'] == 2


def test_invalid_audit_input_cannot_prevent_scorecard(tmp_path):
    from bti.scorecard.metrics import compute_metrics
    sb, timing, picks, _ = fixture()
    visual = {'cast': [None], 'moments': []}
    result = compute_metrics(tmp_path, sb=sb, timing=timing, picks=picks, visual=visual)
    assert result['screen_audit']['error'] == 'unavailable'
    assert result['summary']['total'] == len(result['metrics'])


def test_point_only_region_has_unknown_size_not_zero():
    sb, timing, picks, visual = fixture()
    picks['assets']['main']['regions']['CANDLE'] = {'x': 100, 'y': 100}
    result = screen_audit(sb, timing, picks, visual)
    assert result['named'] == 1
    assert result['sizes'] == []


def test_legacy_uses_beat_time_if_word_indices_are_missing():
    sb, timing, picks, _ = fixture()
    timing['words'] = [{'w': 'candle', 's': 1}, {'w': 'candle', 's': 5}]
    timing['beats'] = [{'id': 'b', 'start': 4, 'end': 8}]
    picks.update(subjects=[{'id': 'c', 'name': 'candle', 'kind': 'thing', 'where': {'region': 'CANDLE'}}], beats={'b': {'about': [{'id': 'c', 'words': 'candle'}]}})
    sb['shots'][0]['overlays'][0]['dur'] = 8
    result = screen_audit(sb, timing, picks)
    assert next(item for item in result['items'] if item['kind'] == 'darkened')['time'] == 5
