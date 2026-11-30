import json

from bti.visual import leftovers


def test_owner_acceptance_is_bound_to_storyboard_revision(tmp_path):
    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': []}), encoding='utf-8')
    assert leftovers.wait_reason(tmp_path) == 'not_reviewed'
    leftovers.accept(tmp_path)
    assert leftovers.wait_reason(tmp_path) is None
    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': [{'id': 'new'}]}), encoding='utf-8')
    assert leftovers.wait_reason(tmp_path) == 'not_reviewed'


def test_publish_restores_files_and_does_not_duplicate_history(tmp_path):
    from PIL import Image
    run = tmp_path / 'run'
    (run / '0').mkdir(parents=True)
    Image.new('RGB', (1280, 392), 'red').save(run / '0' / 'sheet-001.jpg')
    rows = [{'id': 's1', 'moment': 'm1', 'words': 'hello', 'frames': [{'number': 1, 'moment': 'm1', 'time': 61, 'sheet': 'sheet-001.jpg'}]}]
    (run / '0' / 'shots.json').write_text(json.dumps(rows), encoding='utf-8')
    report = {'revision': 'abc', 'run_id': 'run1', 'reviewed_at': '2026-11-29T12:00:00+00:00', 'standing': [{'shot': 's1', 'code': 'text_wrong', 'detail': 'wrong', 'first_round': 1}], 'cannot_fix': []}
    output = tmp_path / 'output'
    leftovers.publish(report, run, output)
    data = json.loads((output / 'review_leftovers.json').read_text(encoding='utf-8'))
    assert data['items'][0]['time'] == '1:01'
    assert (output / data['items'][0]['still']).is_file()
    leftovers.publish(report, run, output)
    lines = (output / 'review_leftovers_history.jsonl').read_text(encoding='utf-8').splitlines()
    assert len(lines) == 1 and json.loads(lines[0])['date'] == '2026-11-29T12:00:00+00:00'
    assert 'wrong' in (output / 'review_leftovers.md').read_text(encoding='utf-8')


def test_rebuild_old_run_tracks_first_round_and_last_findings(tmp_path):
    for n, shots in enumerate([
        [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'one'}]}, {'id': 's2', 'problems': [{'code': 'named_not_seen', 'detail': 'two'}]}],
        [{'id': 's1', 'problems': []}, {'id': 's2', 'problems': [{'code': 'named_not_seen', 'detail': 'still'}]}],
        [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'again'}]}],
    ]):
        out = tmp_path / str(n) / 'out'
        out.mkdir(parents=True)
        (out / 'review.json').write_text(json.dumps({'shots': shots}), encoding='utf-8')
    report = leftovers.recover_run(tmp_path)
    assert [(x['shot'], x['first_round']) for x in report['standing']] == [('s2', 1), ('s1', 1)]


def test_review_findings_and_cannot_fix_each_require_owner(tmp_path):
    from bti.draft.review import _revision, save_report
    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': []}), encoding='utf-8')
    rev = _revision(tmp_path)
    report = {'revision': rev, 'review_kind': 'visual', 'warnings': [], 'standing': [], 'cannot_fix': []}
    save_report(tmp_path, report)
    assert leftovers.wait_reason(tmp_path) is None
    report['standing'] = [{'shot': 's1', 'code': 'text_wrong', 'detail': 'dark'}]
    save_report(tmp_path, report)
    assert leftovers.wait_reason(tmp_path) == 'leftovers'
    report['standing'] = []
    report['cannot_fix'] = [{'moment': 'm1', 'finding': 'dark', 'drawn': 'dim', 'rule': 'C6', 'tried': 'edit'}]
    save_report(tmp_path, report)
    assert leftovers.wait_reason(tmp_path) == 'leftovers'
    report['cannot_fix'] = []
    report['warnings'] = [{'code': 'review_incomplete'}]
    save_report(tmp_path, report)
    assert leftovers.wait_reason(tmp_path) == 'not_reviewed'


def test_review_after_unreviewed_acceptance_requires_a_new_decision(tmp_path):
    from bti.draft.review import _revision, save_report
    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': []}), encoding='utf-8')
    leftovers.accept(tmp_path)
    assert leftovers.wait_reason(tmp_path) is None
    save_report(tmp_path, {'revision': _revision(tmp_path), 'review_kind': 'visual', 'run_id': 'new', 'warnings': [],
                           'standing': [{'shot': 's1', 'code': 'text_wrong', 'detail': 'dark'}], 'cannot_fix': []})
    assert leftovers.wait_reason(tmp_path) == 'leftovers'


def test_cannot_fix_still_comes_from_the_round_that_prompted_the_edit(tmp_path):
    from PIL import Image
    run = tmp_path / 'run'
    for n, color in ((0, 'red'), (1, 'blue')):
        directory = run / str(n)
        directory.mkdir(parents=True)
        Image.new('RGB', (1280, 392), color).save(directory / 'sheet-001.jpg')
        (directory / 'shots.json').write_text(json.dumps([{'id': 's1', 'moment': 'm1', 'words': 'hello',
            'frames': [{'number': 1, 'moment': 'm1', 'time': 5, 'sheet': 'sheet-001.jpg'}]}]), encoding='utf-8')
    note = {'moment': 'm1', 'finding': 'dark', 'drawn': 'dim', 'rule': 'C6', 'tried': 'edit', 'round': 1}
    data = leftovers.publish({'revision': 'rev', 'run_id': 'run', 'standing': [], 'cannot_fix': [note]}, run, tmp_path / 'out')
    with Image.open(tmp_path / 'out' / data['items'][0]['still']) as im:
        red, green, blue = im.getpixel((100, 100))
    assert red > 200 and blue < 20


def test_merge_keeps_latest_explanation_for_same_moment_and_finding():
    items = [
        {'kind': 'finding', 'moment': 'm1', 'detail': 'caption fault'},
        {'kind': 'cannot_fix', 'moment': 'm1', 'finding': 'caption fault', 'round': 1, 'drawn': 'first', 'rule': 'old'},
        {'kind': 'cannot_fix', 'moment': 'm1', 'finding': 'caption fault', 'round': 2, 'drawn': 'last', 'rule': 'new'},
        {'kind': 'cannot_fix', 'moment': 'm2', 'finding': 'caption fault', 'round': 2},
    ]
    result = leftovers.merge_items(items)
    assert len(result) == 2
    assert result[0]['drawn'] == 'last' and result[0]['rule'] == 'new'
