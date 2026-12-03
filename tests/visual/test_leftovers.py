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


def test_publish_crops_the_still_by_the_frame_box(tmp_path):
    from PIL import Image
    run = tmp_path / 'run'
    (run / '0').mkdir(parents=True)
    sheet = Image.new('RGB', (1704, 544), 'black')
    sheet.paste(Image.new('RGB', (426, 240), (255, 0, 0)), (852, 272 + 32))
    sheet.save(run / '0' / 'sheet-002.jpg')
    frame = {'number': 7, 'moment': 'm1', 'time': 5, 'sheet': 'sheet-002.jpg', 'box': [852, 304, 426, 240]}
    rows = [{'id': 's1', 'moment': 'm1', 'words': 'hi', 'frames': [frame]}]
    (run / '0' / 'shots.json').write_text(json.dumps(rows), encoding='utf-8')
    report = {'revision': 'a', 'run_id': 'r', 'standing': [{'shot': 's1', 'code': 'text_wrong', 'detail': 'd', 'first_round': 1}], 'cannot_fix': []}
    output = tmp_path / 'output'
    leftovers.publish(report, run, output)
    still = json.loads((output / 'review_leftovers.json').read_text(encoding='utf-8'))['items'][0]['still']
    with Image.open(output / still) as image:
        assert image.size == (426, 240)
        r, g, b = image.getpixel((200, 100))
        assert r > 200 and g < 60


def test_publish_falls_back_to_the_old_grid_when_a_report_has_no_box(tmp_path):
    from PIL import Image
    run = tmp_path / 'run'
    (run / '0').mkdir(parents=True)
    sheet = Image.new('RGB', (1280, 784), 'black')
    sheet.paste(Image.new('RGB', (640, 360), (0, 0, 255)), (640, 392 + 32))   # frame 4 of the old grid
    sheet.save(run / '0' / 'sheet-001.jpg')
    rows = [{'id': 's1', 'moment': 'm1', 'words': 'hi', 'frames': [{'number': 4, 'moment': 'm1', 'time': 5, 'sheet': 'sheet-001.jpg'}]}]
    (run / '0' / 'shots.json').write_text(json.dumps(rows), encoding='utf-8')
    report = {'revision': 'a', 'run_id': 'r', 'standing': [{'shot': 's1', 'code': 'text_wrong', 'detail': 'd', 'first_round': 1}], 'cannot_fix': []}
    leftovers.publish(report, run, tmp_path / 'output')
    still = json.loads((tmp_path / 'output' / 'review_leftovers.json').read_text(encoding='utf-8'))['items'][0]['still']
    with Image.open(tmp_path / 'output' / still) as image:
        assert image.size == (640, 360) and image.getpixel((100, 100))[2] > 200


def test_picture_search_fallbacks_are_reported_without_a_gate(tmp_path):
    from bti.draft.review import _revision, save_report

    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': []}), encoding='utf-8')
    pictures = [{'shot': 's1', 'moment': 'm1', 'want': 'w1', 'search': '1516 inventory of Margaret of Austria'}]
    report = {'revision': _revision(tmp_path), 'review_kind': 'visual', 'run_id': 'run1',
              'warnings': [], 'standing': [], 'cannot_fix': [], 'pictures_not_found': pictures}
    save_report(tmp_path, report)
    assert leftovers.wait_reason(tmp_path) is None
    run = tmp_path / 'run'
    run.mkdir()
    output = tmp_path / 'output'
    leftovers.publish(report, run, output)
    published = json.loads((output / 'review_leftovers.json').read_text(encoding='utf-8'))
    assert published['items'] == [] and published['pictures_not_found'] == pictures
    assert '## Pictures not found\n\n- s1 / m1: 1516 inventory' in (output / 'review_leftovers.md').read_text(encoding='utf-8')


def test_old_fallback_warning_and_published_item_do_not_keep_the_gate(tmp_path):
    from bti.draft.review import _revision, load_report, save_report

    (tmp_path / 'storyboard.json').write_text(json.dumps({'shots': []}), encoding='utf-8')
    revision = _revision(tmp_path)
    finding = {'shot': 's1', 'code': 'context_missing', 'detail': 'Inventory is missing', 'row': {'moment': 'm1'}}
    save_report(tmp_path, {'revision': revision, 'review_kind': 'visual', 'run_id': 'old',
                           'warnings': [{'shot': 's1', 'code': 'review_context_missing',
                                         'message': 'Không tìm thấy hình cho inventory.'}],
                           'standing': [finding], 'cannot_fix': []})
    report = load_report(tmp_path, revision)
    assert report['standing'] == report['warnings'] == []
    assert report['pictures_not_found'] == [{'shot': 's1', 'search': 'inventory', 'moment': 'm1'}]
    output_root = tmp_path / 'output'
    cached = output_root / tmp_path.name / 'review_leftovers.json'
    cached.parent.mkdir(parents=True)
    cached.write_text(json.dumps({'revision': revision, 'run_id': 'old', 'items': [finding]}), encoding='utf-8')
    assert leftovers.items_for_project(tmp_path, output_root=output_root) == []
    assert leftovers.wait_reason(tmp_path) is None
