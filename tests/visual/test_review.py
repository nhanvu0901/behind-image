import json
from types import SimpleNamespace

import pytest

from bti.visual.review import review_and_repair, run_model_review


def row(sid, moment, words):
    return {'id': sid, 'moment': moment, 'words': words}


def test_clean_review_needs_no_edits():
    rows = [row('s1', 'm1', 'words')]
    result = review_and_repair(lambda: rows, lambda ids: {'shots': [{'id': 's1', 'problems': []}]},
                               lambda *a: (_ for _ in ()).throw(AssertionError('unexpected edit')))
    assert result['rounds'] == 0 and result['warnings'] == []


def test_findings_grouped_once_and_only_changed_shots_reviewed():
    rows = [row('s1', 'm1', 'first'), row('s2', 'm2', 'second')]
    seen, edits = [], []
    def review(ids):
        seen.append(ids)
        return {'shots': [{'id': s, 'problems': ([{'code': 'picture_mismatch', 'detail': 'wrong city'}] if len(seen) == 1 and s == 's1' else [])} for s in ids]}
    def edit(ids, instruction):
        edits.append((ids, instruction)); return {'changed': ['s1'], 'missing': {}}
    result = review_and_repair(lambda: rows, review, edit)
    assert seen == [['s1', 's2'], ['s1']]
    assert len(edits) == 1 and edits[0][0] == ['m1'] and 'wrong city' in edits[0][1]
    assert result['rounds'] == 1 and result['warnings'] == []


def test_missing_picture_reported_once_without_retry():
    rows = [row('s1', 'm1', 'the city')]
    calls = []
    def review(ids):
        calls.append(ids)
        return {'shots': [{'id': 's1', 'problems': [{'code': 'picture_mismatch', 'detail': 'city'}]}]}
    def edit(ids, instruction):
        return {'changed': ['s1'], 'missing': {'m1': 'Bruges'}}
    result = review_and_repair(lambda: rows, review, edit)
    assert calls == [['s1'], ['s1']] and result['rounds'] == 1
    assert result['warnings'] == result['standing'] == []
    assert result['pictures_not_found'][0]['search'] == 'Bruges'


def test_missing_replacement_keeps_the_original_finding_and_publishes_a_note(tmp_path):
    from bti.visual.leftovers import publish

    rows = [row('s1', 'm1', 'the tomb')]
    def review(ids):
        return {'shots': [{'id': 's1', 'problems': [{'code': 'picture_mismatch', 'detail': 'the dog is not visible'}]}]}
    note = 'Đã tìm “tomb effigy with a dog” nhưng chưa thấy hình phù hợp, nên giữ hình trước đó.'
    def edit(ids, instruction):
        return {'changed': [], 'kept_pictures': [{'moment': 'm1', 'note': note}]}
    result = review_and_repair(lambda: rows, review, edit)
    assert [item['shot'] for item in result['standing']] == ['s1']
    assert result['pictures_not_found'] == []
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    output = tmp_path / 'output'
    publish({**result, 'revision': 'test', 'run_id': 'test'}, evidence, output)
    assert f'Edit round 1 (m1): {note}' in (output / 'review_leftovers.md').read_text(encoding='utf-8')


def test_short_answer_asks_again_for_missing_shot(tmp_path):
    rows = [row('s1', 'm1', 'one'), row('s2', 'm2', 'two')]
    class Provider:
        def __init__(self): self.calls = []
        def run(self, ws, **kw):
            requested = json.loads((ws / 'shots.json').read_text(encoding='utf-8'))
            self.calls.append([r['id'] for r in requested])
            chosen = requested[:1]
            (ws / 'out/review.json').write_text(json.dumps({'shots': [{'id': r['id'], 'problems': []} for r in chosen]}))
            return SimpleNamespace(status='ok')
    provider = Provider()
    answer = run_model_review(tmp_path, rows, provider=provider, model='fake')
    assert provider.calls == [['s1', 's2'], ['s2']]
    assert answer['incomplete'] == 0 and len(answer['shots']) == 2


def test_two_repairs_max_and_remaining_finding_keeps_words():
    rows = [row('s1', 'm1', 'spoken words')]
    reviews, edits = [], []
    def review(ids):
        reviews.append(ids)
        return {'shots': [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'Tên sai'}]}]}
    def edit(ids, instruction):
        edits.append(ids); return {'changed': ['s1'], 'missing': {}}
    result = review_and_repair(lambda: rows, review, edit)
    assert len(reviews) == 3 and len(edits) == 2
    assert result['warnings'][0]['words'] == 'spoken words' and 'Tên sai' in result['warnings'][0]['message']


def test_replaced_shot_does_not_leave_old_finding():
    rows = [row('s1', 'm1', 'words')]
    def review(ids):
        return {'shots': [{'id': sid, 'problems': ([{'code': 'context_missing', 'detail': 'Thiếu'}] if sid == 's1' else [])} for sid in ids]}
    def edit(ids, instruction):
        rows[:] = [row('s2', 'm1', 'words')]
        return {'changed': ['s2'], 'missing': {}}
    assert review_and_repair(lambda: rows, review, edit)['warnings'] == []


def test_sheets_show_one_mark_timed_frame_and_moment_context(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets
    class Project:
        def timing(self): return {'words': [{'w': 'city', 's': 1.2, 'e': 1.8}]}
        def resolve(self): return {'shots': [{'id': 's1', 'moment': 'm1', '_t0': 0, '_t1': 4, 'overlays': [{'technique': 'HI-01', '_t0': 1}]}]}
        def frame_at(self, t, width):
            return np.zeros((360, 640, 3), dtype=np.uint8)
    visual = {'moments': [{'id': 'm1', 'about': 'city', 'why': 'Cho thấy thành phố.'}], 'cast': [{'id': 'city', 'name': 'Bruges'}]}
    rows, sheets = prepare_sheets(Project(), visual, {'compose_notes': [{'moment': 'm1', 'what': 'note'}]}, tmp_path)
    assert rows[0]['about'] == 'Bruges' and rows[0]['words'] == 'city'
    assert rows[0]['why'] == 'Cho thấy thành phố.' and rows[0]['compose_notes'][0]['what'] == 'note'
    assert len(rows[0]['frames']) == 3 and sheets[0].is_file()


def test_sample_stays_inside_short_mark():
    from bti.visual.review import sample_time
    shot = {'overlays': [{'technique': 'HI-01', '_t0': 1.0, '_t1': 1.5}]}
    assert 1.0 < sample_time(shot, 0.0, 4.0) < 1.5


def test_changed_shots_includes_previous_shot_when_its_end_moves():
    from bti.visual.review import changed_shots
    before = [{'id': 's1', '_t0': 0, '_t1': 3}, {'id': 's2', '_t0': 3, '_t1': 8}]
    after = [{'id': 's1', '_t0': 0, '_t1': 4}, {'id': 's2', '_t0': 4, '_t1': 8}]
    assert changed_shots(before, after) == ['s1', 's2']


def test_missing_picture_does_not_retry_replacement_shot():
    rows = [row('s1', 'm1', 'city')]
    reviews = []
    def review(ids):
        reviews.append(ids)
        return {'shots': [{'id': sid, 'problems': [{'code': 'picture_mismatch', 'detail': 'Thành phố'}]} for sid in ids]}
    def edit(ids, instruction):
        rows[:] = [row('s2', 'm1b', 'city')]
        return {'changed': ['s2'], 'missing': {'m1': 'Bruges', 'm1b': 'Bruges'}}
    result = review_and_repair(lambda: rows, review, edit)
    assert reviews == [['s1'], ['s2']]
    assert result['warnings'] == result['standing'] == []
    assert result['pictures_not_found'][0]['search'] == 'Bruges'


def test_approval_only_change_does_not_invalidate_review(tmp_path):
    import json
    from bti.draft.review import _input_signature
    (tmp_path / 'timing.json').write_text('{}', encoding='utf8')
    picks = {'schema': 'bti.picks/1', 'main_asset': None, 'assets': {}, 'beats': {}, 'approval': {'approved': False}}
    (tmp_path / 'picks.json').write_text(json.dumps(picks), encoding='utf8')
    before = _input_signature(tmp_path)
    picks['approval'] = {'approved': True, 'sha1': 'same-content', 'approved_at': 'now'}
    (tmp_path / 'picks.json').write_text(json.dumps(picks), encoding='utf8')
    assert _input_signature(tmp_path) == before
    picks['beats']['b1'] = {'items': []}
    (tmp_path / 'picks.json').write_text(json.dumps(picks), encoding='utf8')
    assert _input_signature(tmp_path) != before


def test_prepare_sheets_ignores_moments_from_old_narration_lines(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets
    class Project:
        def timing(self):
            return {'words': [{'w': 'city', 's': 1.2, 'e': 1.8}], 'beats': [{'id': 'b_new', 'w0': 0, 'w1': 1}]}
        def resolve(self):
            return {'shots': [{'id': 's1', 'moment': 'm_old', '_t0': 0, '_t1': 4, 'overlays': []}]}
        def frame_at(self, t, width):
            return np.zeros((360, 640, 3), dtype=np.uint8)
    visual = {'moments': [{'id': 'm_old', 'line': 'b_old', 'about': 'old_cast', 'why': 'Cũ.'}],
              'cast': [{'id': 'old_cast', 'name': 'Old Name'}]}
    rows, _ = prepare_sheets(Project(), visual, {'compose_notes': [{'moment': 'm_old', 'what': 'note'}]}, tmp_path)
    assert rows[0]['about'] is None and rows[0]['why'] is None


def test_edit_reports_cannot_fix_from_each_repair():
    rows = [row('s1', 'm1', 'first'), row('s2', 'm2', 'second')]
    first = {'moment': 'm1', 'finding': 'dark', 'drawn': 'dim', 'rule': 'C6', 'tried': 'recompose'}
    second = {'moment': 'm2', 'finding': 'dark', 'drawn': 'dim', 'rule': 'C6', 'tried': 'new view'}
    reviews, edits = [], []

    def review(ids):
        reviews.append(ids)
        return {'shots': [{'id': sid, 'problems': [{'code': 'text_wrong', 'detail': 'dark'}]} for sid in ids]}

    def edit(ids, instruction):
        edits.append(ids)
        if len(edits) == 1:
            return {'changed': ['s1', 's2'], 'cannot_fix': [first]}
        return {'changed': ['s2'], 'cannot_fix': [second]}

    result = review_and_repair(lambda: rows, review, edit)
    assert edits == [['m1', 'm2'], ['m2']]
    assert reviews == [['s1', 's2'], ['s1', 's2'], ['s2']]
    assert result['cannot_fix'] == [dict(first, round=1), dict(second, round=2)]


def test_cannot_fix_report_is_optional_and_checked(tmp_path, caplog):
    import json
    from bti.visual.edit import read_cannot_fix
    assert read_cannot_fix(tmp_path) == []
    assert 'cannot_fix.json' in caplog.text
    (tmp_path / 'out').mkdir()
    path = tmp_path / 'out' / 'cannot_fix.json'
    path.write_text('{bad', encoding='utf-8')
    assert read_cannot_fix(tmp_path) == []
    item = {'moment': 'm1', 'finding': 'dark', 'drawn': 'dim', 'rule': 'C6', 'tried': 'zoom'}
    path.write_text(json.dumps({'items': [item]}), encoding='utf-8')
    assert read_cannot_fix(tmp_path) == [item]


def test_standing_findings_keep_first_round_and_repair_notes():
    rows = [row('s1', 'm1', 'spoken')]
    calls = []
    def review(ids):
        calls.append(ids)
        return {'shots': [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'dark'}]}]}
    result = review_and_repair(lambda: rows, review, lambda *_: {'changed': ['s1']})
    assert result['standing'][0]['shot'] == 's1'
    assert result['standing'][0]['first_round'] == 1
    assert result['standing'][0]['detail'] == 'dark'


def test_edit_missing_report_note_is_kept_by_review():
    rows = [row('s1', 'm1', 'words')]
    answers = iter([{'shots': [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'bad'}]}]},
                    {'shots': [{'id': 's1', 'problems': []}]}])
    result = review_and_repair(lambda: rows, lambda _: next(answers),
                               lambda *_: {'changed': ['s1'], 'cannot_fix_note': 'missing report'})
    assert result['edit_notes'] == [{'round': 1, 'note': 'missing report'}]


def test_review_keeps_findings_from_outside_the_edit_scope_as_notes():
    rows = [row('s1', 'm1', 'words')]
    answers = iter([{'shots': [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'bad'}]}]},
                    {'shots': [{'id': 's1', 'problems': []}]}])
    issue = {'rule': 'V8', 'moment': 'm2', 'message': 'm2: do not point at person region HEAD.',
             'outside_scope': True, 'level': 'review'}
    result = review_and_repair(lambda: rows, lambda _: next(answers),
                               lambda *_: {'changed': ['s1'], 'issues': [issue]})
    assert result['edit_notes'] == [{'round': 1, 'moment': 'm2', 'note': issue['message']}]
    assert not result['standing']


def test_review_records_the_reason_for_taking_out_a_found_clip():
    rows = [row('s1', 'm1', 'words')]
    answers = iter([{'shots': [{'id': 's1', 'problems': [{'code': 'text_wrong', 'detail': 'bad'}]}]},
                    {'shots': [{'id': 's1', 'problems': []}]}])
    why = 'The clip depicts the wrong process.'
    issue = {'rule': 'V4', 'moment': 'm1', 'level': 'review', 'code': 'clip_taken_out',
             'message': f'm1: the model took out the found clip w1. {why}', 'args': {'want': 'w1', 'why': why}}
    result = review_and_repair(lambda: rows, lambda _: next(answers),
                               lambda *_: {'changed': ['s1'], 'issues': [issue]})
    assert result['edit_notes'] == [{**issue, 'round': 1, 'note': issue['message']}]
    assert not result['standing']


def test_first_round_follows_moment_when_composition_replaces_shot_id():
    rows = [row('s1', 'm1', 'words')]
    def review(ids):
        return {'shots': [{'id': sid, 'problems': [{'code': 'text_wrong', 'detail': 'dark'}]} for sid in ids]}
    calls = []
    def edit(ids, instruction):
        calls.append(ids)
        rows[:] = [row('s2', 'm1', 'words')]
        return {'changed': ['s2']}
    result = review_and_repair(lambda: rows, review, edit)
    assert result['standing'][0]['shot'] == 's2'
    assert result['standing'][0]['first_round'] == 1


def test_aliases_share_one_finding_across_repair_rounds():
    from bti.visual.review import review_and_repair
    rows = [{'id': 's1', 'moment': 'm1', 'words': 'a detail'}]
    calls = []
    def review(ids):
        code = 'named_not_seen' if not calls else 'picture_mismatch'
        calls.append(code)
        return {'shots': [{'id': 's1', 'problems': [{'code': code, 'detail': 'Chi tiết khó thấy.'}]}]}
    result = review_and_repair(lambda: rows, review, lambda ids, instruction: {'changed': ['s1']})
    assert result['standing'][0]['code'] == 'picture_mismatch'
    assert result['standing'][0]['first_round'] == 1
    assert result['warnings'][0]['code'] == 'review_picture_mismatch'


def test_review_frame_contains_measurements_for_named_region(tmp_path):
    import json
    import numpy as np
    from bti.visual.review import prepare_sheets
    region = {'x': 100, 'y': 100, 'rx': 20, 'ry': 20}
    picks = {'main_asset': 'main', 'assets': {'main': {'regions': {'CANDLE': region}}}}
    (tmp_path / 'picks.json').write_text(json.dumps(picks), encoding='utf-8')
    timing = {'duration': 4, 'words': [{'w': 'candle', 's': 1, 'e': 1.5}]}
    shot = {'id': 's1', 'moment': 'm1', 'start': {'t': 0},
            'slots': {'image': {'asset': 'main'}},
            'params': {'camera': [{'at': {'t': 0}, 'cx': 100, 'cy': 100, 'zoom': 2}]}, 'overlays': []}
    class Project:
        dir = tmp_path
        def timing(self): return timing
        def resolve(self): return {'shots': [{**shot, '_t0': 0, '_t1': 4}]}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)
    visual = {'moments': [{'id': 'm1', 'about': 'candle', 'w0': 0, 'w1': 1}],
              'cast': [{'id': 'candle', 'name': 'candle', 'kind': 'thing', 'shown_by': [{'region': 'CANDLE'}]}]}
    rows, _ = prepare_sheets(Project(), visual, {'assets': picks['assets'], 'shots': [shot]}, tmp_path / 'sheets')
    screen = rows[0]['frames'][0]['screen']
    assert screen['in_frame'] is True and screen['darkened'] is False
    assert screen['size_frame_height'] == round(80 / 1080, 4)
    assert screen['regions'][0]['region'] == 'CANDLE'


def test_review_region_positions_and_edge_wording(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets, write_review_workspace

    # The camera at zoom 2 shows x=520..1480 and y=730..1270.
    regions = {
        'R1': {'x': 568, 'y': 1000, 'rx': 10, 'ry': 10},
        'R2': {'x': 1000, 'y': 757, 'rx': 10, 'ry': 10},
        'R3': {'x': 1432, 'y': 1000, 'rx': 10, 'ry': 10},
        'R4': {'x': 1000, 'y': 1243, 'rx': 10, 'ry': 10},
        'R5': {'x': 760, 'y': 1000, 'rx': 240, 'ry': 20},
        'R6': {'x': 1000, 'y': 865, 'rx': 20, 'ry': 135},
        'R7': {'x': 1240, 'y': 1000, 'rx': 240, 'ry': 20},
        'R8': {'x': 1000, 'y': 1135, 'rx': 20, 'ry': 135},
        'R9': {'x': 1000, 'y': 1000, 'rx': 40, 'ry': 175},
        'R10': {'x': 616, 'y': 1000, 'rx': 10, 'ry': 10},
    }
    assets = {'main': {'regions': regions}, 'other': {}}
    (tmp_path / 'picks.json').write_text(json.dumps({'main_asset': 'main'}), encoding='utf-8')
    timing = {'duration': 8, 'words': [{'w': 'detail', 's': 1, 'e': 2}, {'w': 'detail', 's': 5, 'e': 6}]}
    shots = [
        {'id': f's{i}', 'moment': f'm{i}', 'start': {'t': start},
         'slots': {'image': {'asset': asset}},
         'params': {'camera': [{'at': {'t': start}, 'cx': 1000, 'cy': 1000, 'zoom': 2}]}}
        for i, start, asset in [(1, 0, 'main'), (2, 4, 'other')]
    ]

    class Project:
        dir = tmp_path
        def timing(self): return timing
        def resolve(self):
            return {'shots': [{**shot, '_t0': start, '_t1': start + 4}
                              for shot, start in zip(shots, (0, 4))]}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)

    visual = {
        'moments': [{'id': 'm1', 'about': 'subject', 'w0': 0, 'w1': 1},
                    {'id': 'm2', 'about': 'subject', 'w0': 1, 'w1': 2}],
        'cast': [{'id': 'subject', 'name': 'detail', 'kind': 'thing',
                  'shown_by': [{'region': name} for name in (*regions, 'missing')]}],
    }
    rows, _ = prepare_sheets(Project(), visual, {'assets': assets, 'shots': shots}, tmp_path / 'sheets')
    workspace = write_review_workspace(tmp_path / 'review', rows)
    saved = json.loads((workspace / 'shots.json').read_text(encoding='utf-8'))
    measured = {r['region']: r for r in saved[0]['frames'][0]['screen']['regions']}
    expected = [(0.05, 0.5, True), (0.5, 0.05, True), (0.95, 0.5, True), (0.5, 0.95, True),
                (0.25, 0.5, True), (0.5, 0.25, True), (0.75, 0.5, True), (0.5, 0.75, True),
                (0.5, 0.5, False), (0.1, 0.5, True)]
    for name, (x, y, edge) in zip(regions, expected):
        region = measured[name]
        assert (region['centre_x'], region['centre_y'], region['at_edge']) == (x, y, edge)
        assert region['in_frame'] is True
        assert region['position'] == f'centre {x:.0%} across, {y:.0%} down' + ('; at the edge' if edge else '')
    unknown = [measured['missing'], *saved[1]['frames'][0]['screen']['regions']]
    for region in unknown:
        assert region['centre_x'] is region['centre_y'] is region['at_edge'] is region['position'] is None


def test_run_model_review_works_through_agy_runner_with_neon(tmp_path, monkeypatch):
    import os
    import stat
    import sys
    from PIL import Image
    from bti.draft.providers import agy

    ws = tmp_path / 'ws'
    ws.mkdir()
    Image.new('RGB', (640, 392), 'black').save(ws / 'sheet-001.jpg')
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    script = bin_dir / 'fake_agy.py'
    script.write_text(
        'import json, os, sys\n'
        'here = os.path.dirname(os.path.abspath(__file__))\n'
        'if sys.argv[1:2] == ["--help"]:\n'
        '    print("Usage: agy\\n  --input-format x\\n  --output-format x\\n  --dangerously-skip-permissions x\\n  --model x")\n'
        '    sys.exit(0)\n'
        'open(os.path.join(here, "argv.json"), "w").write(json.dumps(sys.argv[1:]))\n'
        'assert os.path.isfile("sheet-001.jpg")\n'
        'assert os.path.isfile("shots.json") and os.path.isfile("TASK.md")\n'
        'print(json.dumps({"event": "init", "conversation_id": "c-neon"}), flush=True)\n'
        'for line in sys.stdin:\n'
        '    os.makedirs("out", exist_ok=True)\n'
        '    open("out/review.json", "w", encoding="utf-8").write(json.dumps({"shots": [{"id": "s1", "problems": []}]}))\n'
        '    print(json.dumps({"event": "step_update", "step_update": {"step_index": 0, "step_type": "view_file"}}), flush=True)\n'
        '    print(json.dumps({"event": "result", "result": {"conversation_id": "c-neon", "status": "SUCCESS", "response": "ok"}}), flush=True)\n'
        '    break\n',
        encoding='utf-8',
    )
    if os.name == 'nt':
        exe = bin_dir / 'agy.cmd'
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding='utf-8')
    else:
        exe = bin_dir / 'agy'
        exe.write_text(f'#!{sys.executable}\n{script.read_text(encoding="utf-8")}', encoding='utf-8')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv('BTI_AGY_BIN', str(exe))
    monkeypatch.delenv('BTI_NO_REAL_MODELS', raising=False)
    agy._HELP_OK.clear()

    rows = [{'id': 's1', 'moment': 'm1', 'words': 'candle', 'frames': [{'number': 1, 'sheet': 'sheet-001.jpg'}]}]
    answer = run_model_review(ws, rows, model='agy:gemini-pro-orchestrator-neon')
    assert answer == {'shots': [{'id': 's1', 'problems': []}], 'incomplete': 0}
    argv = json.loads((bin_dir / 'argv.json').read_text(encoding='utf-8'))
    assert argv[argv.index('--model') + 1] == 'gemini-pro-orchestrator-neon'


def test_clean_final_look_clears_old_repair_explanations():
    rows = [row('s1', 'm1', 'Lucca and Bruges'), row('s2', 'm2', 'other')]
    calls = []
    note = {'moment': 'm1', 'finding': 'Only Lucca', 'drawn': 'Lucca', 'rule': 'map', 'tried': 'repair'}
    def review(ids):
        calls.append(ids)
        problem = [{'code': 'context_missing', 'detail': 'Only Lucca'}] if len(calls) == 1 else []
        return {'shots': [{'id': sid, 'problems': problem if sid == 's1' else []} for sid in ids]}
    result = review_and_repair(lambda: rows, review, lambda *_: {'changed': ['s1'], 'cannot_fix': [note]})
    assert calls == [['s1', 's2'], ['s1']]
    assert result['rounds'] == 1
    assert result['standing'] == result['cannot_fix'] == result['warnings'] == []


@pytest.mark.parametrize('clean', [False, True])
def test_final_look_after_resume_keeps_only_standing_repair_explanations(clean):
    rows = [{**row('s1', 'm1', 'Lucca and Bruges'), 'fingerprint': 'before'}]
    note = {'moment': 'm1', 'finding': 'Only Lucca', 'drawn': 'Lucca', 'rule': 'map', 'tried': 'repair'}
    problem = {'code': 'context_missing', 'detail': 'Only Lucca'}
    checkpoints = []

    def review(ids):
        if rows[0]['fingerprint'] == 'after':
            raise TimeoutError
        return {'shots': [{'id': 's1', 'problems': [problem]}]}

    def edit(ids, instruction):
        rows[0] = {**rows[0], 'fingerprint': 'after'}
        return {'cannot_fix': [note]}

    with pytest.raises(TimeoutError):
        review_and_repair(lambda: rows, review, edit, evidence_run_id='first',
                          checkpoint=checkpoints.append)

    def final_review(ids):
        assert ids == ['s1']
        return {'shots': [{'id': 's1', 'problems': [] if clean else [problem]}]}

    def unexpected_edit(*args):
        pytest.fail('A refused moment was sent to a second edit after resume')

    result = review_and_repair(lambda: rows, final_review, unexpected_edit,
                               previous_report=checkpoints[-1], evidence_run_id='resumed')
    assert result['rounds'] == 1
    assert result['cannot_fix'] == ([] if clean else [dict(note, round=1)])


def test_preexisting_fallback_does_not_become_a_review_finding():
    rows = [{**row('s1', 'm1', 'city'), 'pictures_not_found': [
        {'want': 'w1', 'moment': 'm1', 'search': 'Bruges'}]}, row('s2', 'm2', 'letter')]
    result = review_and_repair(lambda: rows, lambda ids: {'shots': [
        {'id': 's1', 'problems': [{'code': 'context_missing', 'detail': 'City is missing'}]},
        {'id': 's2', 'problems': [{'code': 'text_wrong', 'detail': 'Date is wrong'}]},
    ]}, lambda ids, _: {'changed': []} if ids == ['m2'] else (_ for _ in ()).throw(AssertionError(ids)))
    assert [item['shot'] for item in result['standing']] == ['s2']
    assert result['pictures_not_found'] == [{'want': 'w1', 'moment': 'm1', 'search': 'Bruges', 'shot': 's1'}]


def test_mark_unneeded_accepted_repaired_and_leftover_as_review_mark_unneeded():
    rows = [{**row('s1', 'm1', 'two joined hands'), 'pictures_not_found': [{'want': 'w1', 'moment': 'm1', 'search': 'Bruges'}]}]
    edits = []
    def review(ids):
        return {'shots': [{'id': 's1', 'problems': [{'code': 'mark_unneeded', 'detail': 'Vòng tròn thừa ở đôi tay.'}]}]}
    def edit(ids, instruction):
        edits.append((ids, instruction))
        return {'changed': ['s1'], 'missing': {}}
    result = review_and_repair(lambda: rows, review, edit)
    assert len(edits) == 2 and edits[0][0] == ['m1']
    assert 'Dấu chỉ không cần thiết' in edits[0][1] and 'Vòng tròn thừa ở đôi tay.' in edits[0][1]
    assert result['standing'][0]['code'] == 'mark_unneeded'
    assert result['warnings'][0]['code'] == 'review_mark_unneeded'


def test_mark_missing_is_labelled_repaired_and_counted(tmp_path):
    from bti.auto_run import checks
    from bti.auto_run.loop import Run
    from bti.visual import leftovers

    rows = [row('s1', 'm1', 'Johannes de Eyck fuit hic')]
    detail = 'Lời dẫn dịch dòng chữ trên tường nhưng chưa hiện chữ đọc.'
    problem = {'code': 'mark_missing', 'detail': detail}
    edits = []

    def edit(ids, instruction):
        edits.append((ids, instruction))
        return {'changed': ['s1']}

    result = review_and_repair(lambda: rows, lambda _: {'shots': [{'id': 's1', 'problems': [problem]}]}, edit)
    assert len(edits) == 2 and edits[0][0] == ['m1']
    instruction = edits[0][1]
    assert 'Thiếu dấu chỉ hoặc chữ đọc' in instruction and detail in instruction
    for rule in ('`read`', '`point`', '`labels`', 'PLAN.md', 'tay, mặt, thân người, quần áo'):
        assert rule in instruction
    assert [w['code'] for w in result['warnings']] == ['review_mark_missing']
    assert checks.judge('storyboard', result['warnings'])['stopping'][0]['why_vi'] == 'thiếu dấu chỉ hoặc chữ đọc'
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    published = leftovers.publish(result, evidence, tmp_path / 'output')
    assert len(published['items']) == 1 and published['items'][0]['code'] == 'mark_missing'
    assert Run._leftovers_summary(published['items'], None)['leftovers_count'] == 1


@pytest.mark.parametrize(('first', 'second'), [('mark_unneeded', 'mark_missing'), ('mark_missing', 'mark_unneeded')])
def test_opposite_mark_finding_stays_as_one_leftover_after_the_shot_id_changes(first, second, tmp_path):
    from bti.visual.leftovers import publish

    rows = [{**row('s1', 'm0', 'the tiny dog'), 'moments': ['m0', 'm1']}]
    edits = []
    details = {'mark_unneeded': 'Vòng quanh con chó là thừa.', 'mark_missing': 'Thêm dấu chỉ để thấy con chó.'}

    def review(ids):
        code = first if ids == ['s1'] else second
        thing = 'tiny dog' if ids == ['s1'] else 'Tiny  Dog'
        return {'shots': [{'id': ids[0], 'problems': [
            {'code': code, 'detail': details[code], 'moment': 'm1', 'thing': thing}]}]}

    def edit(ids, instruction):
        edits.append((ids, instruction))
        rows[:] = [row('s2', 'm1', 'the tiny dog')]
        return {'changed': ['s2']}

    result = review_and_repair(lambda: rows, review, edit)
    assert len(edits) == result['rounds'] == 1
    assert len(result['standing']) == 1
    leftover = result['standing'][0]
    assert (leftover['shot'], leftover['code']) == ('s2', second)
    assert all(detail in leftover['detail'] for detail in details.values())
    assert result['history'][0]['s1'][0]['detail'] == details[first]
    assert result['history'][1]['s2'][0]['detail'] == details[second]
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    output = tmp_path / 'output'
    publish(result, evidence, output)
    assert all(detail in (output / 'review_leftovers.md').read_text(encoding='utf-8') for detail in details.values())


@pytest.mark.parametrize(('moment', 'thing'), [('m1', 'mirror'), ('m2', 'tiny dog')])
def test_opposite_mark_for_another_thing_or_moment_can_still_be_repaired(moment, thing):
    rows = [{**row('s1', 'm1', 'the tiny dog and mirror'), 'moments': ['m1', 'm2']}]
    findings = iter([
        [{'code': 'mark_unneeded', 'detail': 'Vòng quanh con chó là thừa.', 'moment': 'm1', 'thing': 'tiny dog'}],
        [{'code': 'mark_missing', 'detail': 'Thiếu dấu chỉ.', 'moment': moment, 'thing': thing}],
        [],
    ])
    result = review_and_repair(lambda: rows, lambda _: {'shots': [{'id': 's1', 'problems': next(findings)}]},
                               lambda *_: {'changed': ['s1']})
    assert result['rounds'] == 2 and result['standing'] == []


def test_opposite_mark_is_left_over_while_another_moment_gets_a_second_repair():
    rows = [row('s1', 'm1', 'the tiny dog'), row('s2', 'm2', 'the year')]
    extra = {'code': 'mark_unneeded', 'detail': 'Vòng quanh con chó là thừa.', 'thing': 'tiny dog'}
    missing = {'code': 'mark_missing', 'detail': 'Thêm dấu chỉ để thấy con chó.', 'thing': 'tiny dog'}
    wrong = {'code': 'text_wrong', 'detail': 'Hiện sai năm.'}
    answers = iter([{'s1': [extra], 's2': []}, {'s1': [missing], 's2': [wrong]}, {'s2': []}])
    edits = []

    def review(ids):
        problems = next(answers)
        assert set(ids) == problems.keys()
        return {'shots': [{'id': sid, 'problems': problems[sid]} for sid in ids]}

    def edit(ids, instruction):
        edits.append((ids, instruction))
        return {'changed': ['s1', 's2'] if len(edits) == 1 else ['s2']}

    result = review_and_repair(lambda: rows, review, edit)
    assert [ids for ids, _ in edits] == [['m1'], ['m2']]
    assert missing['detail'] not in edits[1][1]
    assert [(item['shot'], item['code']) for item in result['standing']] == [('s1', 'mark_missing')]


def test_unknown_model_code_is_logged_and_keeps_known_findings(tmp_path, caplog):
    rows = [row('s1', 'm1', 'the city'), row('s2', 'm2', 'the year')]
    known = {'code': 'mark_missing', 'detail': 'Thiếu nhãn chỉ con số trên tờ giấy.'}
    unknown = {'code': 'invented_code', 'detail': 'Chi tiết lạ.'}
    payload = {'shots': [{'id': 's1', 'problems': [unknown]}, {'id': 's2', 'problems': [unknown, known]}]}
    calls = []

    def run(workspace, **kwargs):
        calls.append(workspace)
        (workspace / 'out/review.json').write_text(json.dumps(payload), encoding='utf-8')
        return SimpleNamespace(status='ok')

    answer = run_model_review(tmp_path, rows, model='fake', provider=SimpleNamespace(run=run))
    assert calls == [tmp_path] and answer['incomplete'] == 0
    assert answer['shots'] == [{'id': 's1', 'problems': []}, {'id': 's2', 'problems': [known]}]
    result = review_and_repair(lambda: rows, lambda _: payload, lambda ids, _: {'changed': []} if ids == ['m2'] else pytest.fail(ids))
    assert [warning['code'] for warning in result['warnings']] == ['review_mark_missing']
    assert 'invented_code' in caplog.text and 's1' in caplog.text


def test_prepare_sheets_lists_drawn_marks_in_shots_json(tmp_path):
    import numpy as np
    from bti.visual.review import prepare_sheets
    words = [
        {'w': 'Look', 's': 0.0, 'e': 0.4},
        {'w': 'at', 's': 0.4, 'e': 0.7},
        {'w': 'candle,', 's': 0.7, 'e': 1.2},
        {'w': 'mirror', 's': 1.2, 'e': 1.8},
        {'w': 'and', 's': 1.8, 'e': 2.1},
        {'w': 'window.', 's': 2.1, 'e': 2.8},
    ]
    overlays = [
        {'technique': 'AN-01', '_t0': 0.6, '_t1': 1.5, 'params': {'at': 'CANDLE'}},
        {'technique': 'X-HI-01', '_t0': 1.1, '_t1': 2.0, 'params': {'at': 'MIRROR'}},
        {'technique': 'KEY-01', '_t0': 1.2, '_t1': 2.8, 'params': {
            'labels': [{'ref': 'MIRROR', 'text': 'Convex mirror', 'at': 0.0},
                       {'ref': 'WINDOW', 'text': 'Glass window', 'at': 0.9}]}},
    ]
    class Project:
        def timing(self):
            return {'words': words}
        def resolve(self):
            return {'shots': [{'id': 's1', 'moment': 'm1', '_t0': 0.0, '_t1': 3.0, 'overlays': overlays}]}
        def frame_at(self, t, width):
            return np.zeros((360, 640, 3), dtype=np.uint8)
    visual = {
        'moments': [{'id': 'm1', 'w0': 0, 'w1': 6, 'say': [
            {'point': [{'region': 'CANDLE', 'word': 2}, {'region': 'MIRROR', 'word': 3}]},
            {'labels': [{'region': 'MIRROR', 'text': 'Convex mirror', 'word': 3},
                        {'region': 'WINDOW', 'text': 'Glass window', 'word': 5}]},
        ]}],
        'cast': [],
    }
    rows, _ = prepare_sheets(Project(), visual, {}, tmp_path)
    assert rows[0]['marks'] == [
        {'kind': 'ring', 'region': 'CANDLE', 'word': 'candle,'},
        {'kind': 'dim', 'region': 'MIRROR', 'word': 'mirror'},
        {'kind': 'label', 'region': 'MIRROR', 'text': 'Convex mirror', 'word': 'mirror'},
        {'kind': 'label', 'region': 'WINDOW', 'text': 'Glass window', 'word': 'window.'},
    ]


def test_second_edit_skips_shots_the_first_edit_left_or_could_not_fix():
    rows = [{**row('s1', 'm1', 'first'), 'fingerprint': 'f1'}, {**row('s2', 'm2', 'second'), 'fingerprint': 'f2'},
            {**row('s3', 'm3', 'third'), 'fingerprint': 'f3'}]
    state = {'s3': 'f3'}
    edits = []

    def current():
        return [rows[0], rows[1], {**rows[2], 'fingerprint': state['s3']}]

    def review(ids):
        return {'shots': [{'id': s, 'problems': [{'code': 'picture_mismatch', 'detail': 'wrong thing'}]} for s in ids]}

    def edit(ids, instruction):
        edits.append(ids)
        if len(edits) == 1:
            state['s3'] = 'f3-new'  # only s3 changes; m2 is reported as not fixable
            return {'changed': [], 'cannot_fix': [{'moment': 'm2', 'finding': 'too small'}]}
        return {'changed': []}

    review_and_repair(current, review, edit)
    assert edits[0] == ['m1', 'm2', 'm3']
    assert edits[1] == ['m3']


def test_omitted_marks_note_names_only_the_marks_the_composer_dropped():
    from bti.visual.review import omitted_marks_note
    notes = [{'moment': 'm1', 'rule': 'C6', 'what': 'point dog omitted: region already pointed to twice'},
             {'moment': 'm1', 'rule': 'C3', 'what': 'framed the union of labelled parts'},
             {'moment': 'm9', 'rule': 'C6', 'what': 'point cat omitted: fills'}]
    text = omitted_marks_note(notes, ['m1'])
    assert 'm1: point dog omitted' in text and 'union' not in text and 'cat' not in text
    assert omitted_marks_note(notes, ['m2']) == ''


def test_sheet_frames_are_drawn_in_parallel_and_kept_in_order(monkeypatch):
    import threading
    import time
    from bti.visual import review as R
    monkeypatch.setattr(R.os, 'cpu_count', lambda: 8)
    seen = set()

    class Project:
        def frame_at(self, t, width):
            seen.add(threading.get_ident())
            time.sleep(0.02 * (5 - t))                 # later times finish first
            return t

    assert R._render_frames(Project(), [0, 1, 2, 3, 4], lambda: False) == [0, 1, 2, 3, 4]
    assert len(seen) > 1


@pytest.mark.parametrize('fixed', [True, False])
def test_auto_review_adds_one_repair_for_only_the_mismatched_moment(fixed):
    rows = [{**row('s1', 'm1', 'city'), 'moments': ['m1', 'm2'], 'fingerprint': 'a'},
            {**row('s2', 'm3', 'caption'), 'fingerprint': 'b'}]
    edits = []

    def review(ids):
        mismatch = {'code': 'picture_mismatch', 'detail': 'Sai thành phố.', 'moment': 'm2'}
        return {'shots': [{'id': sid, 'problems': (
            [{'code': 'text_wrong', 'detail': 'Chữ bị lặp.'}] if sid == 's2'
            else [] if fixed and len(edits) == 3 else [mismatch])} for sid in ids]}

    def edit(ids, instruction):
        edits.append((ids, instruction))
        rows[0]['fingerprint'] += 'x'
        return {}

    result = review_and_repair(lambda: rows, review, edit, repair_mismatches=True)
    assert result['mismatch_repair_done'] and result['rounds'] == 3
    assert edits[-1][0] == ['m2'] and '`else`' in edits[-1][1]
    assert {i['code'] for i in result['standing']} == ({'text_wrong'} if fixed else {'text_wrong', 'picture_mismatch'})


def test_auto_review_targets_a_mismatch_in_an_existing_review():
    rows = [{**row('s1', 'm1', 'city'), 'fingerprint': 'a'}, {**row('s2', 'm2', 'caption'), 'fingerprint': 'b'}]
    calls = []
    findings = {'s1': {'code': 'picture_mismatch', 'detail': 'Sai thành phố.'}, 's2': {'code': 'text_wrong', 'detail': 'Chữ bị lặp.'}}
    previous = {'shot_fingerprints': {'s1': 'a', 's2': 'b'}, 'shot_order': ['s1', 's2'], 'run_id': 'old',
                'standing': [{**findings[r['id']], 'shot': r['id'], 'row': r.copy(), 'first_round': 1} for r in rows]}

    def review(ids):
        assert ids == ['s1']
        return {'shots': [{'id': 's1', 'problems': []}]}

    def edit(ids, instruction):
        calls.append(ids)
        rows[0]['fingerprint'] = 'changed'
        return {}

    result = review_and_repair(lambda: rows, review, edit, previous_report=previous, repair_mismatches=True)
    assert calls == [['m1']]
    assert [i['code'] for i in result['standing']] == ['text_wrong']


def test_a_review_finding_of_a_cropped_main_image_requires_replacing_the_source():
    rows = [row('s1', 'm1', 'words')]
    report = review_and_repair(
        lambda: rows,
        lambda ids: {'shots': [{'id': 's1', 'problems': [
            {'code': 'picture_mismatch', 'detail': 'The mirror is missing from this cropped painting.'}]}]},
        lambda *args: pytest.fail('a scoped repair cannot replace the main image'),
        repair_mismatches=True,
    )
    assert [i['code'] for i in report['standing']] == ['main_painting_partial']
