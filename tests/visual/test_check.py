import json
import pytest
from bti.visual.check import run_check
from test_validation import valid, timing


def _region_workspace(root, doc, regions, mode='plan', timeline=None, *, before=None, existing=None, require_heads=False):
    for name in ('inputs', 'out'):
        (root / name).mkdir()
    context = {'mode': mode} if mode != 'edit' else {'repair_regions': True}
    files = {'inputs/timing.json': timeline or timing(), 'inputs/visual.json': before if before is not None else valid(),
             'inputs/picks.json': {'main_asset': 'A', 'assets': {'A': {'width': 100, 'height': 100, 'regions': existing or {}}}},
             'inputs/context.json': {**context, 'require_heads': require_heads},
             'inputs/facts.json': {}, 'inputs/scope.json': ['m1'],
             'out/visual.json': doc, 'out/regions.json': regions}
    (root / 'inputs/sources.md').write_text('', encoding='utf-8')
    for path, data in files.items():
        (root / path).write_text(json.dumps(data), encoding='utf-8')


@pytest.mark.parametrize(('name', 'fields'), [
    ('group', {'name': 'group', 'description': 'three people'}),
    ('three_walkers', {'what': 'three people'}),
    ('Walkers_', {'what': 'three people'}),
])
def test_region_replay_passes_and_prints_one_info_line(tmp_path, monkeypatch, capsys, name, fields):
    from bti.visual.check import main

    visual = valid()
    visual['cast'][0].update(id='walkers', name='walkers', shown_by=[{'region': name}])
    first = visual['moments'][0]
    visual['moments'] = [dict(first, w1=2),
                         dict(first, id='m2', w0=2, w1=4, show={'region': name}, about='walkers',
                              say=[{'point': [{'region': name, 'word': 3}]}]),
                         dict(first, id='m3', line='b2', w0=4, w1=6)]
    timeline = {'words': [{'w': word, 's': i * 1.5, 'e': (i + 1) * 1.5}
                          for i, word in enumerate('A landscape, three walkers, a seashore.'.split())],
                 'beats': [{'id': 'b1', 'w0': 0, 'w1': 4}, {'id': 'b2', 'w0': 4, 'w1': 6}]}
    _region_workspace(tmp_path, visual, {name: {'box': [.1, .1, .5, .5], **fields}}, timeline=timeline)
    monkeypatch.chdir(tmp_path)
    assert main() == 0
    output = capsys.readouterr().out
    info = [line for line in output.splitlines() if line.startswith('INFO ')]
    assert len(info) == 1 and name in info[0] and name.upper() in info[0]
    if 'description' in fields:
        assert 'description' in info[0] and 'what' in info[0] and 'name' in info[0]
    assert output.splitlines()[-1] == 'OK'


@pytest.mark.parametrize('mode', ['plan', 'edit', 'repair'])
def test_regions_report_all_bad_rows_with_field_reasons(tmp_path, mode):
    from bti.visual.edit import edit_check

    _region_workspace(tmp_path, valid(), {
        'bad-name': {'box': [.1, .1, .5, .5], 'what': ' '},
        'outside': {'box': [.1, .1, 1.5, .5]},
        'WRONG_ROW': [],
    }, mode)
    report = (edit_check if mode == 'edit' else run_check)(tmp_path)
    assert not report['ok']
    messages = [issue['message'] for issue in report['issues']]
    assert any('bad-name' in message and '[A-Z][A-Z0-9_]{0,23}' in message and 'THREE_WALKERS' in message for message in messages)
    assert any('bad-name' in message and '`what`' in message for message in messages)
    assert any('outside' in message and '`what`' in message for message in messages)
    assert any('outside' in message and 'box [0.1, 0.1, 1.5, 0.5] lies outside the painting' in message for message in messages)
    assert any('WRONG_ROW' in message and 'object' in message for message in messages)


def test_region_names_that_differ_only_in_case_do_not_overwrite(tmp_path):
    row = {'box': [.1, .1, .5, .5], 'what': 'a detail'}
    _region_workspace(tmp_path, valid(), {'Walkers': row, 'walkers': row})
    report = run_check(tmp_path)
    assert not report['ok']
    assert any('Walkers' in issue['message'] and 'walkers' in issue['message'] and 'WALKERS' in issue['message']
               for issue in report['issues'])


def test_read_answer_only_renames_references_to_new_regions(tmp_path):
    from bti.visual.check import read_plan_answer

    visual = valid()
    visual['cast'][0]['shown_by'] = [{'region': 'walkers'}, {'region': 'legacy'}, {'picture': 'walkers'}]
    visual['moments'][0].update(show={'pair': [{'picture': 'walkers'}, {'want': 'walkers', 'else': {'region': 'Walkers'}}]},
                               say=[{'read': {'region': 'walkers', 'text': 'walkers'}},
                                    {'labels': [{'region': 'WAlkers', 'text': 'walkers'}]}],
                               why='walkers', **{'from': 'walkers'})
    _region_workspace(tmp_path, visual, {'walkers': {'box': [.1, .1, .5, .5], 'what': 'people'}})
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': {'legacy': {}}}}}
    normalized, regions, _ = read_plan_answer(tmp_path, picks)
    assert set(regions) == {'WALKERS'}
    assert normalized['cast'][0]['shown_by'] == [{'region': 'WALKERS'}, {'region': 'legacy'}, {'picture': 'walkers'}]
    moment = normalized['moments'][0]
    assert moment['show'] == {'pair': [{'picture': 'walkers'}, {'want': 'walkers', 'else': {'region': 'WALKERS'}}]}
    assert moment['say'] == [{'read': {'region': 'WALKERS', 'text': 'walkers'}},
                             {'labels': [{'region': 'WALKERS', 'text': 'walkers'}]}]
    assert moment['from'] == 'WALKERS' and moment['why'] == 'walkers'


@pytest.mark.parametrize('mode', ['plan', 'repair'])
def test_head_lists_in_plan_and_repair(tmp_path, mode):
    from bti.visual import check, repair

    before = dict(valid(), heads=['FIRST_HEAD', 'SECOND_HEAD'])
    visual = dict(valid(), heads=['SECOND_HEAD', 'third_head'])
    stored = {name: {'x': x, 'y': 20, 'rx': 5, 'ry': 5}
              for name, x in [('RIVER', 10), ('FIRST_HEAD', 20), ('SECOND_HEAD', 35)]}
    regions = {'third_head': {'box': [.45, .1, .55, .3], 'what': 'third head'},
               'fourth_head': {'box': [.6, .1, .7, .3], 'what': 'fourth head'},
               'heads': ['THIRD_HEAD', 'fourth_head']}
    if mode == 'repair':
        regions.update(stored)
    _region_workspace(tmp_path, visual, regions, mode, before=before, existing=stored, require_heads=True)
    picks = json.loads((tmp_path / 'inputs/picks.json').read_text())
    if mode == 'repair':
        answer, _, issues = repair.evaluate(tmp_path, before, timing(), picks, facts={}, sources='')
        assert not check.blocking_issues(issues)
        assert answer['heads'] == ['FIRST_HEAD', 'SECOND_HEAD', 'THIRD_HEAD', 'FOURTH_HEAD']
        assert before['heads'] == ['FIRST_HEAD', 'SECOND_HEAD']
    else:
        answer, _, _ = check.read_plan_answer(tmp_path, picks)
        assert answer['heads'] == ['THIRD_HEAD', 'FOURTH_HEAD']
    assert run_check(tmp_path)['ok']


@pytest.mark.parametrize(('required', 'explicit_empty'), [(True, False), (False, False), (True, True)])
def test_repair_preserves_missing_or_explicit_empty_heads(tmp_path, required, explicit_empty):
    from bti.visual import repair
    from bti.visual.views import annotated_heads

    before = valid()
    if explicit_empty:
        before['heads'] = []
    stored = {name: {'x': x, 'y': 20, 'rx': 5, 'ry': 5} for name, x in [('RIVER', 10), ('FIRST_HEAD', 20)]}
    _region_workspace(tmp_path, valid(), stored, 'repair', before=before, existing=stored, require_heads=required)
    picks = json.loads((tmp_path / 'inputs/picks.json').read_text())
    answer, _, issues = repair.evaluate(tmp_path, before, timing(), picks, facts={}, sources='')
    assert any(issue.get('code') == 'heads_required' for issue in issues) == (required and not explicit_empty)
    assert ('heads' in answer) == explicit_empty
    assert set(annotated_heads({**picks['assets']['A'], 'heads': answer.get('heads')})) == (
        set() if explicit_empty else {'FIRST_HEAD'})


@pytest.mark.parametrize('mode', ['repair', 'edit'])
@pytest.mark.parametrize(('visual_heads', 'region_heads', 'expected'), [
    ([], ['MISSING'], 'invalid_head_region'),
    ('FIRST_HEAD', [], 'heads'),
    ([], None, 'heads'),
    ([], [{'bad': 'FIRST_HEAD'}], 'heads.1'),
])
def test_repair_and_edit_report_invalid_heads(tmp_path, mode, visual_heads, region_heads, expected):
    from bti.visual.edit import edit_check

    before = dict(valid(), heads=['FIRST_HEAD'])
    visual = dict(valid(), heads=visual_heads)
    stored = {name: {'x': x, 'y': 20, 'rx': 5, 'ry': 5} for name, x in [('RIVER', 10), ('FIRST_HEAD', 20)]}
    regions = {**(stored if mode == 'repair' else {}), 'heads': region_heads}
    _region_workspace(tmp_path, visual, regions, mode, before=before, existing=stored)
    report = (edit_check if mode == 'edit' else run_check)(tmp_path)
    assert not report['ok']
    if expected == 'invalid_head_region':
        assert any(issue.get('code') == expected and 'MISSING' in issue['message'] for issue in report['issues'])
    else:
        assert any(issue['rule'] == 'shape' and issue.get('path') == expected for issue in report['issues'])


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
    doc['moments'] = [first, {**first, 'id': 'm2', 'w0': 4, 'w1': 8}, {**first, 'id': 'm3', 'line': 'b2', 'w0': 8, 'w1': 12}]
    long = {"words": [{"w": w, "s": i * .8, "e": (i + 1) * .8} for i, w in enumerate(["A", "river", "flows", "towards", "Bruges", "and", "the", "sea", "under", "a", "grey", "sky."])],
            "beats": [{"id": "b1", "w0": 0, "w1": 8}, {"id": "b2", "w0": 8, "w1": 12}]}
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


def test_check_prints_the_out_of_range_box(tmp_path, monkeypatch, capsys):
    from bti.visual.check import main

    _region_workspace(tmp_path, valid(), {'RIVER': {'box': [.1, .1, 1.5, .5], 'what': 'river'}})
    monkeypatch.chdir(tmp_path)
    assert main() == 1
    assert 'ERROR region: RIVER: box [0.1, 0.1, 1.5, 0.5] lies outside the painting; every number must be between 0 and 1' in capsys.readouterr().out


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
