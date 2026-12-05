import json
from bti.visual.check import run_check
from test_validation import valid, timing


def test_check_refuses_errors_but_reports_whole_without_refusal(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()), encoding='utf-8')
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({'main_asset': 'A', 'assets': {'A': {'regions': {'RIVER': {}}}}}), encoding='utf-8')
    doc = valid()
    doc['moments'][0].update(w1=1, show={'region': 'SKY'})
    doc['cast'][0]['strip'] = True
    (tmp_path / 'out/visual.json').write_text(json.dumps(doc), encoding='utf-8')
    report = run_check(tmp_path)
    assert {'V1', 'V2', 'V3', 'V6'} <= {i['rule'] for i in report['issues']}
    assert not report['ok']
    doc = valid()
    first = doc['moments'][0]
    first.update(about=None, show={'whole': True}, w1=4)
    doc['moments'] = [first, {**first, 'id': 'm2', 'w0': 4, 'w1': 8}, {**first, 'id': 'm3', 'w0': 8, 'w1': 12}]    # a whole view in the middle is a review note
    long = {"words": [{"w": w, "s": i * .8, "e": (i + 1) * .8} for i, w in enumerate(["A", "river", "flows", "towards", "Bruges", "and", "the", "sea", "under", "a", "grey", "sky."])],
            "beats": [{"id": "b1", "w0": 0, "w1": 12}]}
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(long), encoding='utf-8')
    (tmp_path / 'out/visual.json').write_text(json.dumps(doc), encoding='utf-8')
    report = run_check(tmp_path)
    assert report['ok'] and any(i['rule'] == 'V9' for i in report['issues'])


def test_choose_check_reports_invalid_candidate(tmp_path):
    (tmp_path / 'inputs').mkdir()
    (tmp_path / 'out').mkdir()
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'choose'}))
    (tmp_path / 'inputs/visual.json').write_text(json.dumps({'cast': [{'id': 'a'}], 'wanted': [{'id': 'w1'}]}))
    (tmp_path / 'inputs/search.json').write_text(json.dumps({'wants': {'w1': {'candidates': [{'n': 1}]}}}))
    (tmp_path / 'out/choice.json').write_text(json.dumps({'w1': {'pick': 7}}))
    assert not run_check(tmp_path)['ok']
    (tmp_path / 'out/choice.json').write_text(json.dumps({'w1': {'pick': 1, 'caption': 'A city', 'shows': ['a'], 'period': 'then'}}))
    assert run_check(tmp_path)['ok']


def test_check_rejects_invalid_new_regions(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()))
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({'main_asset': 'A', 'assets': {'A': {'regions': {}}}}))
    (tmp_path / 'out/visual.json').write_text(json.dumps(valid()))
    (tmp_path / 'out/regions.json').write_text(json.dumps({'RIVER': {'box': [0.9, 0.2, 0.1, 0.3], 'what': 'river'}}))
    assert not run_check(tmp_path)['ok']


def test_check_rejects_outdated_source_hashes(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()))
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({'main_asset': 'A', 'assets': {'A': {'regions': {}}}}))
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'plan', 'made_from': {'narration': 'new', 'timing': 'new'}}))
    (tmp_path / 'out/visual.json').write_text(json.dumps(valid()))
    assert not run_check(tmp_path)['ok']


def test_choose_check_requires_tightening_when_cutouts_present(tmp_path):
    for folder in ('inputs', 'out', 'tighten'):
        (tmp_path / folder).mkdir()
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'choose'}))
    (tmp_path / 'inputs/visual.json').write_text(json.dumps({'cast': [], 'wanted': []}))
    (tmp_path / 'inputs/search.json').write_text(json.dumps({'wants': {}}))
    (tmp_path / 'out/choice.json').write_text('{}')
    assert not run_check(tmp_path)['ok']


def test_choose_check_names_region_file_from_choose_root(tmp_path):
    for folder in ('inputs', 'out', 'tighten/inputs'):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'choose'}))
    (tmp_path / 'inputs/visual.json').write_text(json.dumps({'cast': [], 'wanted': []}))
    (tmp_path / 'inputs/search.json').write_text(json.dumps({'wants': {}}))
    (tmp_path / 'out/choice.json').write_text('{}')
    (tmp_path / 'tighten/inputs/context.json').write_text(json.dumps({'mode': 'tighten', 'tighten': {}}))
    report = run_check(tmp_path)
    assert 'out/tighten.json' in report['issues'][0]['message']
    assert all('tighten/out/' not in issue['message'] for issue in report['issues'])


def test_plan_check_counts_kept_and_new_regions(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()))
    existing = {f'R{i}': {} for i in range(80)}
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({'main_asset': 'A', 'assets': {'A': {'regions': existing}}}))
    (tmp_path / 'out/visual.json').write_text(json.dumps(valid()))
    (tmp_path / 'out/regions.json').write_text(json.dumps({'NEW': {'box': [.1, .1, .2, .2], 'what': 'a detail'}}))
    report = run_check(tmp_path)
    assert not report['ok']
    assert any('80' in i['message'] and '1' in i['message'] and 'reuse' in i['message'].lower() for i in report['issues'])


def test_choose_check_counts_additional_region_file(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'choose', 'kept_regions': 80, 'planned_regions': []}))
    (tmp_path / 'inputs/visual.json').write_text(json.dumps({'cast': [], 'wanted': []}))
    (tmp_path / 'inputs/search.json').write_text(json.dumps({'wants': {}}))
    (tmp_path / 'out/choice.json').write_text('{}')
    (tmp_path / 'out/regions.json').write_text(json.dumps({'NEW': {'box': [.1, .1, .2, .2], 'what': 'a detail'}}))
    report = run_check(tmp_path)
    assert not report['ok']
    assert any('80' in i['message'] and '1' in i['message'] and 'reuse' in i['message'].lower() for i in report['issues'])


def test_plan_count_excludes_unused_proven_agent_regions(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()))
    existing = {f'R{i}': {} for i in range(80)}
    existing['RIVER'] = existing.pop('R0')
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({
        'main_asset': 'A', 'assets': {'A': {'width': 100, 'height': 100, 'regions': existing}},
    }))
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'agent_regions': ['R1']}))
    (tmp_path / 'out/visual.json').write_text(json.dumps(valid()))
    (tmp_path / 'out/regions.json').write_text(json.dumps({'NEW': {'box': [.1, .1, .2, .2], 'what': 'a detail'}}))
    assert run_check(tmp_path)['ok']


def test_choose_tighten_file_reports_count_for_extra_names(tmp_path):
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/context.json').write_text(json.dumps({'mode': 'choose', 'kept_regions': 80, 'existing_regions': [], 'planned_regions': []}))
    (tmp_path / 'inputs/visual.json').write_text(json.dumps({'cast': [], 'wanted': []}))
    (tmp_path / 'inputs/search.json').write_text(json.dumps({'wants': {}}))
    (tmp_path / 'out/choice.json').write_text('{}')
    (tmp_path / 'out/tighten.json').write_text(json.dumps({'regions': [{'name': 'EXTRA', 'action': 'tight'}]}))
    report = run_check(tmp_path)
    assert not report['ok']
    assert any('80' in i['message'] and '1' in i['message'] and 'reuse' in i['message'].lower() for i in report['issues'])


def test_check_command_prints_missing_caption_as_error(tmp_path, monkeypatch, capsys):
    from bti.visual.check import main
    for name in ('inputs', 'out'):
        (tmp_path / name).mkdir()
    (tmp_path / 'inputs/timing.json').write_text(json.dumps(timing()))
    (tmp_path / 'inputs/picks.json').write_text(json.dumps({'main_asset': 'A', 'assets': {'A': {'regions': {}}, 'pic': {'title': 'A woven tapestry'}}}))
    doc = valid()
    doc['moments'][0]['show'] = {'picture': 'pic'}
    (tmp_path / 'out/visual.json').write_text(json.dumps(doc))
    monkeypatch.chdir(tmp_path)
    assert main() == 1
    assert 'ERROR V3 (picture_no_caption)' in capsys.readouterr().out
