import copy

import pytest

from bti.visual.edit import scope_ids, check_scope


def document():
    return {'moments': [{'id': 'm1', 'line': 'b1', 'why': 'one'},
                        {'id': 'm2', 'line': 'b1', 'why': 'two'},
                        {'id': 'm3', 'line': 'b2', 'why': 'three'}]}


def test_scope_moments_lines_and_all():
    doc = document()
    assert scope_ids(doc, {'moments': ['m2']}) == ['m2']
    assert scope_ids(doc, {'lines': ['b1']}) == ['m1', 'm2']
    assert scope_ids(doc, {'all': True}) == ['m1', 'm2', 'm3']


@pytest.mark.parametrize('scope', [{}, {'moments': ['missing']}, {'lines': ['missing']},
                                  {'all': True, 'moments': ['m1']}, {'moments': []}])
def test_scope_rejects_invalid_selection(scope):
    with pytest.raises(ValueError):
        scope_ids(document(), scope)


def test_scope_rejects_changes_outside_selection():
    before = document()
    after = copy.deepcopy(before)
    after['moments'][1]['why'] = 'changed'
    assert check_scope(before, after, ['m1'])
    assert not check_scope(before, after, ['m2'])


def test_edit_workspace_carries_script_scope_and_instruction(tmp_path):
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from bti.visual.edit import build_workspace
    image = Path(__file__).parent / 'fixtures/landscape/media/painting.png'
    painting = SimpleNamespace(key='A', file=image, title='T', artist='A', year='', regions={})
    inp = SimpleNamespace(pdir=tmp_path, painting=painting, facts={}, identity={}, details=[],
                          picks={'main_asset': 'A', 'assets': {'A': {'file': str(image)}}},
                          narration_rev='rev', beats=[{'id': 'b1', 'text': 'A town.'}])
    timing = {'words': [{'w': 'A', 's': 0, 'e': 1}, {'w': 'town.', 's': 1, 'e': 2}],
              'beats': [{'id': 'b1', 'w0': 0, 'w1': 2}]}
    visual = {'moments': [{'id': 'm1', 'line': 'b1'}]}
    root = build_workspace(inp, timing, visual, ['m1'], 'Show the town', root=tmp_path / 'edit')
    assert json.loads((root / 'inputs/visual.json').read_text()) == visual
    assert json.loads((root / 'inputs/scope.json').read_text()) == ['m1']
    assert 'Show the town' in (root / 'TASK.md').read_text()
    assert (root / 'inputs/catalogue.json').is_file()
    plan = (root / 'inputs/PLAN.md').read_text(encoding='utf-8')
    assert '{{CROP_CMD}}' not in plan and '{{CHECK_CMD}}' not in plan
    assert 'crop' in plan and 'check' in plan


def test_edit_exposes_and_runs_the_plan_crop(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    from bti.picks.auto.session import allow_rules
    from bti.visual.edit import build_workspace
    from bti.visual.workspace import build_plan

    image = Path(__file__).parent / 'fixtures/landscape/media/painting.png'
    painting = SimpleNamespace(key='A', file=image, title='T', artist='A', year='', regions={})
    inp = SimpleNamespace(pdir=tmp_path, painting=painting, facts={}, identity={}, details=[],
                          picks={'main_asset': 'A', 'assets': {'A': {'file': str(image)}}},
                          narration_rev='rev', beats=[])
    timing = {'words': [], 'beats': []}
    plan = build_plan(inp, timing, root=tmp_path / 'plan')
    edit = build_workspace(inp, timing, {}, [], 'Show a detail', root=tmp_path / 'edit')
    windows = sys.platform == 'win32'
    helper = 'crop.cmd' if windows else 'crop'
    command = f'./{helper}'
    assert f'{command} --box' in (edit / 'TASK.md').read_text(encoding='utf-8')
    assert f'Bash({command} --box * -o look/*)' in allow_rules(windows=windows)
    assert (edit / helper).read_bytes() == (plan / helper).read_bytes()
    args = [str(edit / helper), '--box', '0.1,0.1,0.5,0.5', '-o', 'look/detail.jpg']
    result = subprocess.run(['cmd', '/c', *args] if windows else args, cwd=edit, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (edit / 'look/detail.jpg').is_file()


def _signature_edit(tmp_path, *, old_issue=False, overlap=True, ids=('m2',)):
    import json

    from bti.visual.workspace import project_validation_inputs

    words = ['The', 'signature', 'is', 'here.', 'The', 'carving', 'is', 'small.', 'Here', 'is', 'the', 'painting.']
    beats = [{'id': f'b{i}', 'w0': start, 'w1': start + 4} for i, start in enumerate(range(0, 12, 4), 1)]
    timing = {'words': [{'w': word, 's': i, 'e': i + 1} for i, word in enumerate(words)], 'beats': beats}
    validation = project_validation_inputs(tmp_path, timing)
    signature = {'x': 1920, 'y': 1156, 'rx': 461, 'ry': 210, 'label': 'Signature'}
    couple = {'x': 1884, 'y': 1491, 'rx': 1528, 'ry': 947, 'label': 'Couple',
              'tight': True, 'rough': [307, 316, 3609, 3362]}
    picks = {'main_asset': 'A', 'assets': {'A': {'width': 3840, 'height': 5253,
              'regions': {'SIGNATURE': signature, 'COUPLE': couple}}}}
    couple_cast = {'id': 'couple', 'kind': 'person', 'name': 'The couple', 'also': [],
                   'strip': False, 'sub': '', 'shown_by': [{'region': 'COUPLE'}]}
    saint_cast = {'id': 'saint', 'kind': 'person', 'name': 'Saint', 'also': [],
                  'strip': False, 'sub': '', 'shown_by': [{'region': 'SAINT_BRUSH'}]}
    before = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'},
              'cast': [couple_cast], 'wanted': [], 'moments': [
                  {'id': f'm{i}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None,
                   'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Whole view.'}
                  for i, b in enumerate(beats, 1)]}
    before['moments'][0]['say'] = [{'point': [{'region': 'SIGNATURE', 'word': 1}]}]
    after = copy.deepcopy(before)
    after['cast'].append(saint_cast)
    after['moments'][1].update(show={'region': 'SAINT_BRUSH'}, about='saint')
    regions = {'SAINT_BRUSH': {'box': [.42, .172, .70, .292] if overlap else [.42, .5, .70, .62],
                               'what': 'Saint and brush'}}
    if old_issue:
        before['cast'].append(saint_cast)
        picks['assets']['A']['regions']['SAINT_BRUSH'] = {'x': 2150, 'y': 1219, 'rx': 538, 'ry': 315,
                                                       'label': 'Saint and brush'}
        regions = {}
    elif not overlap:
        # The writer uses the fractional box, even when an extra tight box is supplied.
        regions['SAINT_BRUSH'].update(tight=True, stored_box=[1612, 904, 2688, 1534])
    (tmp_path / 'inputs').mkdir()
    (tmp_path / 'out').mkdir()
    files = {'inputs/visual.json': before, 'inputs/picks.json': picks,
             'inputs/timing.json': validation['timing'], 'inputs/facts.json': validation['facts'],
             'inputs/scope.json': ids, 'inputs/context.json': {'repair_regions': True},
             'out/visual.json': after, 'out/regions.json': regions}
    for path, value in files.items():
        (tmp_path / path).write_text(json.dumps(value), encoding='utf-8')
    (tmp_path / 'inputs/sources.md').write_text(validation['sources'], encoding='utf-8')
    return before, after, picks, validation


def test_edit_accepts_same_moment_as_final_check_using_stored_region_geometry(tmp_path):
    from bti.visual import check, edit

    _, after, picks, validation = _signature_edit(tmp_path, overlap=False, ids=('m1', 'm2'))
    picks['assets']['A']['regions']['SAINT_BRUSH'] = {'x': 2150, 'y': 2942, 'rx': 538, 'ry': 315,
                                                   'label': 'Saint and brush'}
    assert not check.blocking_issues(check.validate(after, picks=picks, **validation))
    report = edit.edit_check(tmp_path)
    assert report['ok'], report['issues']


def test_inherited_outside_pointer_issue_is_reported_without_blocking(tmp_path):
    from bti.visual import check, edit

    before, _, picks, validation = _signature_edit(tmp_path, old_issue=True)
    assert check.blocking_issues(check.validate(before, picks=picks, **validation))
    report = edit.edit_check(tmp_path)
    finding = next(i for i in report['issues'] if 'do not point at person region SIGNATURE' in i['message'])
    assert finding['moment'] == 'm1'
    assert finding['level'] == 'review'
    assert finding['outside_scope']
    assert report['ok'], report['issues']


def test_edit_blocks_new_outside_pointer_issue_and_names_the_cast_change(tmp_path):
    from bti.visual import check, edit

    before, _, picks, validation = _signature_edit(tmp_path)
    assert not check.blocking_issues(check.validate(before, picks=picks, **validation))
    report = edit.edit_check(tmp_path)
    assert not report['ok'], report['issues']
    finding = next(i for i in check.blocking_issues(report['issues']) if i['rule'] == 'V8')
    assert finding['moment'] == 'm1'
    assert 'outside the edit scope' in finding['message']
    assert 'SAINT_BRUSH added to shown_by of saint makes SIGNATURE count as part of a person' in finding['message']
    assert 'Revise the edit' in finding['message']


def test_person_pointer_rule_still_blocks_inside_edit_scope(tmp_path):
    from bti.visual.edit import edit_check

    _signature_edit(tmp_path, ids=('m1', 'm2'))
    report = edit_check(tmp_path)
    assert not report['ok']
    assert any(i.get('level') != 'review' and 'do not point at person region SIGNATURE' in i['message']
               for i in report['issues'])


def test_edit_blocks_a_word_gap_reported_at_an_untouched_moment(tmp_path):
    import json
    from bti.visual.edit import edit_check

    _, after, _, _ = _signature_edit(tmp_path)
    after['moments'][1]['w1'] -= 1
    (tmp_path / 'out/visual.json').write_text(json.dumps(after), encoding='utf-8')
    report = edit_check(tmp_path)
    assert not report['ok']
    assert any(i['rule'] == 'V1' and i['moment'] == 'm3' and i.get('level') != 'review'
               for i in report['issues'])


def test_scope_rejects_new_moment_outside_requested_words(tmp_path):
    import json
    from bti.visual import edit
    from unittest.mock import patch
    before = {'moments': [{'id': 'm1', 'w0': 0, 'w1': 2}, {'id': 'm2', 'w0': 2, 'w1': 4}], 'wanted': []}
    after = {'moments': [before['moments'][0], {'id': 'new', 'w0': 2, 'w1': 3}, before['moments'][1]], 'wanted': []}
    (tmp_path / 'inputs').mkdir(); (tmp_path / 'out').mkdir()
    for path, value in [('inputs/visual.json', before), ('inputs/scope.json', ['m1']), ('out/visual.json', after),
                        ('inputs/timing.json', {}), ('inputs/picks.json', {})]:
        (tmp_path / path).write_text(json.dumps(value))
    with patch.object(edit, 'validate_edit', return_value=[]):
        report = edit.edit_check(tmp_path)
    assert not report['ok']
    assert report['issues'] == [{'rule': 'scope', 'moment': 'new',
                                 'message': 'New or changed moments must stay inside the requested scope.'}]


def test_shared_cast_changes_cannot_silently_change_unselected_moments():
    before = {'moments': [{'id': 'm1', 'about': 'p', 'say': []}, {'id': 'm2', 'about': 'p', 'say': []}],
              'cast': [{'id': 'p', 'name': 'Person', 'sub': 'old'}]}
    after = copy.deepcopy(before)
    after['cast'][0]['sub'] = 'changed'
    assert check_scope(before, after, ['m1'])


def test_missing_picture_for_existing_want_is_reported_by_moment():
    from bti.visual.edit import missing_by_moment
    visual = {'wanted': [{'id': 'w1', 'status': 'none', 'search': 'Bruges'}],
              'moments': [{'id': 'm1', 'show': {'want': 'w1', 'else': {'whole': True}}}]}
    assert missing_by_moment(visual, ['m1']) == {'m1': 'Bruges'}


def test_missing_picture_maps_split_moment_to_original_scope():
    from bti.visual.edit import missing_by_moment
    old = {'moments': [{'id': 'm1', 'line': 'b1', 'w0': 0, 'w1': 8}]}
    new = {'wanted': [{'id': 'w1', 'status': 'none', 'search': 'Bruges'}],
           'moments': [{'id': 'm1a', 'line': 'b1', 'w0': 0, 'w1': 4, 'show': {'whole': True}},
                       {'id': 'm1b', 'line': 'b1', 'w0': 4, 'w1': 8, 'show': {'want': 'w1', 'else': {'whole': True}}}]}
    assert missing_by_moment(new, ['m1'], before=old) == {'m1': 'Bruges'}


def test_opening_subtitle_can_change_when_the_painter_is_only_mentioned_later():
    before = {'moments': [{'id': 'm01', 'say': [{'intro': 'jan_van_eyck', 'word': 7}]},
                          {'id': 'm55', 'about': 'jan_van_eyck', 'say': []}],
              'cast': [{'id': 'jan_van_eyck', 'name': 'Jan van Eyck', 'strip': True,
                        'sub': 'who painted this panel'}]}
    after = copy.deepcopy(before)
    after['cast'][0]['sub'] = 'About 1390 to 1441, court painter in Bruges'
    assert check_scope(before, after, ['m01']) == []
    after['cast'][0]['name'] = 'A different painter'
    assert check_scope(before, after, ['m01'])
    before['moments'][1]['say'] = [{'intro': 'jan_van_eyck', 'word': 928}]
    after['moments'][1] = copy.deepcopy(before['moments'][1])
    after['cast'][0]['name'] = 'Jan van Eyck'
    assert check_scope(before, after, ['m01'])


def test_review_driven_edit_cannot_add_wanted_pictures(tmp_path):
    from bti.visual.edit import scope_issues
    before = {'moments': [{'id': 'm1', 'w0': 0, 'w1': 2}], 'wanted': []}
    after = {'moments': [{'id': 'm1', 'w0': 0, 'w1': 2, 'show': {'want': 'w1'}}],
             'wanted': [{'id': 'w1', 'status': 'open', 'picture': None, 'search': 'a pine marten'}]}
    blocked = scope_issues(tmp_path, before, after, ['m1'], {'allow_wanted': False})
    assert [i['message'] for i in blocked] == ['This edit cannot add wanted pictures; use an existing region or a pool picture.']
    assert scope_issues(tmp_path, before, after, ['m1'], {}) == []


def test_edit_workspace_without_wanted_pictures_says_so(tmp_path):
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from bti.visual.edit import build_workspace
    image = Path(__file__).parent / 'fixtures/landscape/media/painting.png'
    painting = SimpleNamespace(key='A', file=image, title='T', artist='A', year='', regions={})
    inp = SimpleNamespace(pdir=tmp_path, painting=painting, facts={}, identity={}, details=[],
                          picks={'main_asset': 'A', 'assets': {'A': {'file': str(image)}}},
                          narration_rev='rev', beats=[{'id': 'b1', 'text': 'A town.'}])
    timing = {'words': [{'w': 'A', 's': 0, 'e': 1}, {'w': 'town.', 's': 1, 'e': 2}],
              'beats': [{'id': 'b1', 'w0': 0, 'w1': 2}]}
    root = build_workspace(inp, timing, {'moments': [{'id': 'm1', 'line': 'b1'}]}, ['m1'], 'Fix m1',
                           root=tmp_path / 'edit', allow_wanted=False)
    task = (root / 'TASK.md').read_text(encoding='utf-8')
    assert 'cannot add wanted pictures' in task and 'add an open wanted picture' not in task
    assert json.loads((root / 'inputs/context.json').read_text(encoding='utf-8'))['allow_wanted'] is False


def test_scope_protects_outside_animations_and_allows_in_scope_animation_edits(tmp_path):
    from bti.visual.edit import _animations_to_render, scope_issues

    before = {
        'moments': [
            {'id': 'm1', 'w0': 0, 'w1': 4, 'show': {'animation': 'a_in', 'else': {'whole': True}}},
            {'id': 'm2', 'w0': 4, 'w1': 8, 'show': {'animation': 'a_out', 'else': {'whole': True}}},
            {'id': 'm3', 'w0': 8, 'w1': 12, 'show': {'animation': 'a_shared', 'else': {'whole': True}}},
            {'id': 'm4', 'w0': 12, 'w1': 16, 'show': {'animation': 'a_shared', 'else': {'whole': True}}},
        ],
        'wanted': [],
        'animations': [
            {'id': 'a_in', 'style': 'gallery_wall', 'title': 'In', 'status': 'ready', 'picture': 'k_in'},
            {'id': 'a_out', 'style': 'ink_to_oil', 'title': 'Out', 'status': 'ready', 'picture': 'k_out'},
            {'id': 'a_shared', 'style': 'archival_print', 'title': 'Shared', 'status': 'ready', 'picture': 'k_sh'},
            {'id': 'a_failed', 'style': 'gallery_wall', 'title': 'Failed', 'status': 'none', 'picture': None},
        ],
    }

    # Editing an in-scope animation (open + null picture + cues) and a shared animation is allowed.
    after_ok = copy.deepcopy(before)
    after_ok['animations'][0].update(
        status='open',
        picture=None,
        cues=[{'word': 0, 'caption': 'one'}, {'word': 1, 'caption': 'two'}, {'word': 2, 'caption': 'three'}],
    )
    after_ok['animations'][2]['title'] = 'Shared updated'
    assert scope_issues(tmp_path, before, after_ok, ['m1', 'm3'], {}) == []
    assert _animations_to_render(before, after_ok) == {'a_in', 'a_shared'}

    # Untouched `none` animation is skipped; editing or reopening it triggers re-render.
    after_none_reopened = copy.deepcopy(before)
    after_none_reopened['animations'][3]['status'] = 'open'
    assert _animations_to_render(before, after_none_reopened) == {'a_failed'}

    after_none_edited = copy.deepcopy(before)
    after_none_edited['animations'][3]['title'] = 'Failed retried'
    assert _animations_to_render(before, after_none_edited) == {'a_failed'}

    # Modifying or removing an animation used only outside scope is rejected.
    after_bad = copy.deepcopy(before)
    after_bad['animations'][1]['title'] = 'Changed outside'
    blocked = scope_issues(tmp_path, before, after_bad, ['m1'], {})
    assert blocked == [{'rule': 'scope', 'moment': None,
                        'message': 'Animations used outside the requested scope must remain unchanged.'}]

    after_removed = copy.deepcopy(before)
    after_removed['animations'] = [a for a in after_removed['animations'] if a['id'] != 'a_out']
    blocked_rm = scope_issues(tmp_path, before, after_removed, ['m1'], {})
    assert blocked_rm == [{'rule': 'scope', 'moment': None,
                           'message': 'Animations used outside the requested scope must remain unchanged.'}]
