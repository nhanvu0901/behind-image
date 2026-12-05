import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'picks'))
from auto_helpers import make_auto_project


@pytest.mark.parametrize("repair,map_view,stale,region,cancel,wrong_path,cleanup", [(False, False, False, False, False, False, False), (True, False, False, False, False, False, False), (False, True, False, False, False, False, False), (False, False, True, False, False, False, False), (False, False, False, True, False, False, False), (False, False, False, True, False, True, False), (False, False, False, False, True, False, False), (False, False, False, False, False, False, True)])
def test_fake_agent_job_saves_script_and_projects_all_lines(tmp_path, monkeypatch, repair, map_view, stale, region, cancel, wrong_path, cleanup):
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.longjob import LongJobManager
    from bti.visual import job, store
    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    if map_view:
        from auto_helpers import install_sources, FakeSource
        from bti.media import api as media_api
        install_sources(monkeypatch)
        monkeypatch.setitem(media_api._SOURCES, 'wikipedia', FakeSource('wikipedia'))
    view = context.narration_view(pdir)
    words, beats = [], []
    for chapter in view['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words)
                words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
    timing = {'words': words, 'beats': beats}
    (pdir / 'timing.json').write_text(json.dumps(timing), encoding='utf-8')
    if cleanup:
        from bti.picks.auto.write import Writer
        writer = Writer(pdir, 'agent:test', redo=True)
        writer.send([{'op': 'set_region', 'asset': 'A', 'region': 'OBSOLETE', 'x': 10, 'y': 10},
                     {'op': 'set_picks', 'beat': beats[0]['id'], 'items': [{'asset': 'A', 'region': 'OBSOLETE', 'role': 'detail'}]}], 'setup')
    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            context_data = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            if cancel:
                manager.cancel(manager.active(pdir.name, kind='picks')['id'])
                return SimpleNamespace(status='cancelled', steps=1, turns=1, repairs=0, elapsed=0)
            if context_data['mode'] == 'choose':
                (ws / 'out/choice.json').write_text('{}')
                data = json.loads((ws / 'tighten/inputs/regions.json').read_text(encoding='utf-8'))['regions'][0]
                w, h = data['cutout_size']
                row = {'name': 'HEAD', 'action': 'tight', 'box': [int(w*.2), int(h*.2), int(w*.8), int(h*.8)], 'thing': 'a human face', 'confirmed': False}
                target = ws / 'out/tighten.json'
                target.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': [row]}))
                first_check = check(1)
                assert 'tighten/look/check_' in first_check
                assert 'tighten/out/tighten.json' not in first_check
                row['confirmed'] = True
                target.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': [row]}))
                assert check(2) is None
                if wrong_path:
                    target.replace(ws / 'tighten/out/tighten.json')
                return SimpleNamespace(status='ok', steps=2, turns=2, repairs=1, elapsed=0)
            moments = [{'id': f'm{i:04}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'} for i, b in enumerate(beats)]
            if region:
                moments[1]['show'] = {'region': 'HEAD'}
                (ws / 'out/regions.json').write_text(json.dumps({'HEAD': {'box': [.1,.1,.4,.5], 'what': 'a human face'}}))
            if map_view:
                moments[1]['show'] = {'map': {'places': ['Bruges, Belgium', 'Antwerp, Belgium']}, 'else': {'whole': True}}
            visual = {'schema': 'bti.visual/1', 'made_from': context_data['made_from'], 'cast': [], 'wanted': [], 'moments': moments}
            if repair:
                broken = json.loads(json.dumps(visual))
                broken['moments'][0].update(w1=1, about='missing')
                (ws / 'out/visual.json').write_text(json.dumps(broken), encoding='utf-8')
                problem = check(1)
                assert 'word' in problem and 'seconds' in problem and 'cast' in problem
            (ws / 'out/visual.json').write_text(json.dumps(visual), encoding='utf-8')
            assert check(2 if repair else 1) is None
            if stale:
                changed = json.loads((pdir / 'timing.json').read_text(encoding='utf-8'))
                changed['words'][0]['e'] += .1
                (pdir / 'timing.json').write_text(json.dumps(changed), encoding='utf-8')
            return SimpleNamespace(status='ok', steps=2 if repair else 1, turns=2 if repair else 1, repairs=int(repair), elapsed=0)
    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    from bti.draft.guard import Guard
    manager = LongJobManager()
    manager.configure(projects_root=root)
    fake_map_source = SimpleNamespace(search=lambda q: [{'_lon': 3.2 if q.startswith('Bruges') else 4.4, '_lat': 51.2}])
    rec = job.start(pdir.name, pdir, manager=manager, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable, map_source=fake_map_source)
    result = manager.wait(rec['id'], 60)
    if cancel:
        assert result['state'] == 'cancelled' and store.load(pdir) is None
        return
    if stale:
        assert result['state'] == 'error' and store.load(pdir) is None
        return
    assert result['state'] == 'done', result
    assert len(store.load(pdir)['moments']) == len(beats)
    assert all(doc.load(pdir)['beats'][b['id']]['items'] for b in beats)
    if cleanup:
        from bti.ops.log import ChangeLog
        assert 'OBSOLETE' not in doc.load(pdir)['assets']['A']['regions']
        assert any(any(op.get('op') == 'remove_region' and op.get('region') == 'OBSOLETE' for op in row['ops']) for row in ChangeLog(pdir).records('picks'))
    if region:
        assert doc.load(pdir)['assets']['A']['regions']['HEAD']['tight'] is True
    if map_view:
        assert store.load(pdir)['moments'][1]['show']['map']['picture'] in doc.load(pdir)['assets']
        assert doc.load(pdir)['beats'][beats[1]['id']]['items'][0]['role'] == 'map'


@pytest.mark.parametrize("broken_import,web_on,web_finds,by_run", [(False, False, False, False), (True, False, False, False), (False, True, False, False), (False, True, True, False), (False, True, False, True), (False, False, False, True)])
def test_fake_agent_finds_one_picture_and_records_missed_one(tmp_path, monkeypatch, broken_import, web_on, web_finds, by_run):
    from auto_helpers import install_sources, FakeSource, fake_thumb
    from bti.picks import context, doc, websettings
    from bti.picks.auto import session
    from bti.longjob import LongJobManager
    from bti.visual import job, store
    from bti.media import api as media_api
    from bti.draft.guard import Guard
    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    view = context.narration_view(pdir)
    words, beats = [], []
    for chapter in view['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words)
                words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
    (pdir / 'timing.json').write_text(json.dumps({'words': words, 'beats': beats}), encoding='utf-8')
    install_sources(monkeypatch)
    monkeypatch.setitem(media_api._SOURCES, 'wikipedia', FakeSource('wikipedia'))
    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            ctx = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            if ctx['mode'] == 'plan':
                moments = [{'id': f'm{i:04}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'} for i, b in enumerate(beats)]
                for i in range(2):
                    moments[i + 1]['show'] = {'want': f'w{i}', 'else': {'whole': True}}
                cast = [{'id': f's{i}', 'kind': 'idea', 'name': f'Subject {i}', 'also': [], 'strip': False, 'sub': '', 'shown_by': []} for i in range(2)]
                wants = [{'id': f'w{i}', 'subject': f's{i}', 'kind': 'portrait', 'search': text, 'alt': (['missing city view'] if i == 1 else []), 'period': 'then', 'status': 'open', 'picture': None, 'tried': []} for i, text in enumerate(['portrait', 'nothing exists'])]
                out = {'schema': 'bti.visual/1', 'made_from': ctx['made_from'], 'cast': cast, 'wanted': wants, 'moments': moments}
                (ws / 'out/visual.json').write_text(json.dumps(out), encoding='utf-8')
            else:
                search_view = json.loads((ws / 'inputs/search.json').read_text())
                if set(search_view['wants']) == {'w1'}:
                    out = {'w1': {'pick': 1, 'caption': 'Another historical portrait', 'shows': ['s1'], 'period': None}}
                else:
                    out = {'w0': {'pick': 1, 'caption': 'A historical portrait', 'shows': ['s0'], 'period': 'then'}, 'w1': {'pick': None}}
                (ws / 'out/choice.json').write_text(json.dumps(out), encoding='utf-8')
            assert check(1) is None
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)
    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    if broken_import:
        from bti.picks.auto import write
        from bti.ops import OpError
        original_send = write.Writer.send
        def fail_import(self, ops, note):
            if any(op['op'] == 'import' for op in ops):
                raise OpError('import_failed', 'failed to download')
            return original_send(self, ops, note)
        monkeypatch.setattr(write.Writer, 'send', fail_import)
    manager = LongJobManager()
    manager.configure(projects_root=root)
    web_queries = []
    def fake_web(project, query, limit):
        web_queries.append(query)
        if web_finds and query == 'missing city view':
            from auto_helpers import meta
            item = meta('commons', 'File:Portrait A.jpg', 'Another portrait', 'unused')
            return {'items': [item], 'errors': []}
        return {'items': [], 'errors': []}
    monkeypatch.setattr(websettings, 'settings', lambda: {'auto_web_search': 'on' if web_on else 'off', 'auto_web_search_max': 10, 'source': 'default'})
    monkeypatch.setattr('bti.picks.auto.search.default_web_search', fake_web)
    rec = job.start(pdir.name, pdir, manager=manager, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable, fetch_thumb=fake_thumb, by_run=by_run)
    result = manager.wait(rec['id'], 60)
    assert bool(web_queries) == web_on
    if web_on:
        assert 'missing city view' in web_queries
    assert result['state'] == 'done', result
    if web_on:
        assert [part['key'] for part in result['parts']] == ['plan', 'search', 'choose', 'web', 'choose2', 'write']
    assert result['result']['web']['searches'] == len(web_queries)
    visual = store.load(pdir)
    assert visual['wanted'][0]['status'] == ('none' if broken_import else 'found')
    assert visual['wanted'][1]['status'] == ('found' if web_finds else 'none')
    if web_finds:
        assert 'missing city view' in visual['wanted'][1]['tried']
        first_key, second_key = [w['picture'] for w in visual['wanted']]
        assert first_key == second_key
        assert set(doc.load(pdir)['assets'][first_key]['shows']) == {'s0', 's1'}
        assert doc.load(pdir)['assets'][first_key]['period'] == 'then'
        return
    assert 'missing city view' in visual['wanted'][1]['tried'] and any('nothing exists' in x for x in result['result']['missing'])
    from bti.editor.state_api import build_state
    state = build_state(root, pdir.name, longjobs=manager)
    assert any('missing city view' in sentence for sentence in state['visual_missing'])
    from bti.cli.render import status_text
    assert any('missing city view' in line for line in status_text(state))
    picks = doc.load(pdir)
    if broken_import:
        assert visual['wanted'][0]['picture'] is None
        return
    assert picks['assets'][visual['wanted'][0]['picture']]['caption'] == 'A historical portrait'
    assert picks['beats'][beats[2]['id']]['missing'][0]['queries']
    before_assets = set(picks['assets'])
    again = job.start(pdir.name, pdir, manager=manager, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable, fetch_thumb=fake_thumb)
    second = manager.wait(again['id'], 60)
    assert second['state'] == 'done', second
    assert before_assets <= set(doc.load(pdir)['assets'])
    assert len(store.load(pdir)['wanted']) == 2


def test_session_refusal_preserves_its_error_code(tmp_path, monkeypatch):
    from bti.draft.inputs import DraftError
    from bti.picks.auto import session
    from bti.longjob import LongJobManager
    from bti.visual import job
    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    from bti.picks import context
    words, beats = [], []
    for chapter in context.narration_view(pdir)['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words)
                words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
    (pdir / 'timing.json').write_text(json.dumps({'words': words, 'beats': beats}), encoding='utf-8')
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    def refuse(*args, **kwargs):
        raise DraftError('agy_auth', 'sign in required')
    monkeypatch.setattr(session, 'run_session', refuse)
    manager = LongJobManager()
    manager.configure(projects_root=root)
    rec = job.start(pdir.name, pdir, manager=manager)
    result = manager.wait(rec['id'], 60)
    assert result['state'] == 'error' and result['error_code'] == 'agy_auth'


def test_visual_plan_refuses_when_another_agent_is_running(tmp_path, monkeypatch):
    from bti.picks.auto import session
    from bti.picks.auto.inputs import AutoError
    from bti.visual import job
    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    (pdir / 'timing.json').write_text(json.dumps({'words': [], 'beats': []}), encoding='utf-8')
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    class Manager:
        def active(self, pid, kind):
            return {'id': '1234567890abcdef', 'kind': kind} if kind == 'draft' else None
    with pytest.raises(AutoError) as exc:
        job.start(pdir.name, pdir, manager=Manager())
    assert exc.value.code == 'agent_job_running'
    assert exc.value.extra['job_id'] == '1234567890abcdef'


def test_visual_plan_removes_old_narration_lines_first_and_undoes_in_one_batch(tmp_path, monkeypatch):
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.picks.auto.write import Writer
    from bti.longjob import LongJobManager
    from bti.visual import job, store
    from bti.draft.guard import Guard
    from bti.script import store as sstore
    from bti.script.store import Beat, NChapter, Narration
    from bti.ops.adapters import PicksAdapter
    from bti.ops.log import ChangeLog
    from bti.ops.runner import run_undo
    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    old_beats = context.narration_view(pdir)['beat_ids']
    writer = Writer(pdir, 'agent:old', redo=True)
    writer.send([
        {'op': 'set_region', 'asset': 'A', 'region': 'OLD_REG', 'x': 20, 'y': 20},
        {'op': 'set_subjects', 'subjects': [{'id': 'old_subj', 'kind': 'person', 'name': 'Old Person', 'also': [], 'strip': True, 'sub': '', 'where': {'region': 'OLD_REG'}}]},
        {'op': 'set_picks', 'beat': old_beats[0], 'items': [{'asset': 'A', 'region': 'OLD_REG', 'role': 'detail'}],
         'names': [{'name': 'Old Person', 'also': [], 'line': old_beats[0], 'where': {'region': 'OLD_REG'}, 'sure': True, 'words': ''}]},
        {'op': 'set_about', 'beat': old_beats[0], 'about': [{'id': 'old_subj', 'words': 'Old Person'}]},
        *[{'op': 'set_picks', 'beat': bid, 'items': [{'asset': 'A', 'region': None, 'role': 'main'}]} for bid in old_beats[1:]],
    ], 'narration A picks')
    old_picks_snapshot = doc.load(pdir)

    # Rewrite narration to B with brand-new line ids and new timing.
    n_b = Narration('t1', 'The Test Painting', 'en')
    ch = NChapter('c01', 'cold_open', 'COLD OPEN', False)
    ch.beats = [
        Beat('b0264', 'Giovanni Arnolfini wears a dark cloak here.', ['f01'], ['the cloak']),
        Beat('b0265', 'The mirror hangs behind them on the wall.', ['f01'], ['the mirror']),
    ]
    n_b.chapters = [ch]
    sstore.save_narration(pdir, n_b)
    sstore.approve(pdir, 'narration', n_b.rev())
    words, beats = [], []
    for line in ch.beats:
        start = len(words)
        for w in line.text.split():
            i = len(words)
            words.append({'w': w, 's': i * .8, 'e': (i + 1) * .8})
        beats.append({'id': line.id, 'w0': start, 'w1': len(words)})
    (pdir / 'timing.json').write_text(json.dumps({'words': words, 'beats': beats}), encoding='utf-8')

    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            ctx = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            if ctx['mode'] == 'choose':
                (ws / 'out/choice.json').write_text('{}')
                data = json.loads((ws / 'tighten/inputs/regions.json').read_text(encoding='utf-8'))['regions'][0]
                w, h = data['cutout_size']
                row = {'name': 'CLOAK', 'action': 'tight', 'box': [int(w * .2), int(h * .2), int(w * .8), int(h * .8)], 'thing': 'a dark cloak', 'confirmed': False}
                target = ws / 'out/tighten.json'
                target.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': [row]}))
                assert 'tighten/look/check_' in check(1)
                row['confirmed'] = True
                target.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': [row]}))
                assert check(2) is None
                return SimpleNamespace(status='ok', steps=2, turns=2, repairs=1, elapsed=0)
            (ws / 'out/regions.json').write_text(json.dumps({'CLOAK': {'box': [.1, .1, .4, .5], 'what': 'dark cloak'}}))
            visual = {
                'schema': 'bti.visual/1', 'made_from': ctx['made_from'],
                'cast': [{'id': 'giovanni', 'kind': 'person', 'name': 'Giovanni Arnolfini', 'also': [], 'strip': True, 'sub': '', 'shown_by': [{'region': 'CLOAK'}]}],
                'wanted': [],
                'moments': [
                    {'id': 'm0001', 'line': 'b0264', 'w0': beats[0]['w0'], 'w1': beats[0]['w1'], 'about': 'giovanni', 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [{'intro': 'giovanni', 'word': 0}], 'why': 'Giới thiệu.'},
                    {'id': 'm0002', 'line': 'b0265', 'w0': beats[1]['w0'], 'w1': beats[1]['w1'], 'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'},
                ],
            }
            (ws / 'out/visual.json').write_text(json.dumps(visual), encoding='utf-8')
            assert check(1) is None
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)

    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    manager = LongJobManager()
    manager.configure(projects_root=root)
    rec = job.start(pdir.name, pdir, manager=manager, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable)
    result = manager.wait(rec['id'], 60)
    assert result['state'] == 'done', result

    after_picks = doc.load(pdir)
    assert set(after_picks['beats']) == {'b0264', 'b0265'}
    assert after_picks.get('names', []) == []
    assert [s['id'] for s in after_picks['subjects']] == ['giovanni']
    assert 'OLD_REG' not in after_picks['assets']['A']['regions']

    records = ChangeLog(pdir).records('picks')
    latest = records[-1]
    assert latest['ops'][0] == {'op': 'remove_stale_beats'}
    assert any(op.get('op') == 'set_subjects' for op in latest['ops'])
    assert {op.get('beat') for op in latest['ops'] if op.get('op') == 'set_picks'} == {'b0264', 'b0265'}

    undo_res = run_undo({'picks': PicksAdapter(pdir)}, latest['batch'], {'base_rev': doc.revision(after_picks), 'actor': 'human', 'note': 'undo'}, ChangeLog(pdir))
    assert undo_res['applied'] == 1
    restored = doc.load(pdir)
    assert set(restored['beats']) == set(old_beats)
    assert restored['subjects'] == old_picks_snapshot['subjects']
    assert restored['names'] == old_picks_snapshot['names']
    assert 'OLD_REG' in restored['assets']['A']['regions']


def _personpoint_project(tmp_path):
    from bti.longjob import LongJobManager
    from bti.picks import context

    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    beats = [{'id': line_id, 'w0': i * 2, 'w1': i * 2 + 2}
             for i, line_id in enumerate(context.narration_view(pdir)['beat_ids'])]
    words = [{'w': word, 's': i * 2, 'e': (i + 1) * 2}
             for i, word in enumerate(['The', 'head.'] * len(beats))]
    (pdir / 'timing.json').write_text(json.dumps({'words': words, 'beats': beats}), encoding='utf-8')
    visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'},
              'cast': [], 'wanted': [], 'moments': [
                  {'id': f'm{i}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'],
                   'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole',
                   'say': [], 'why': 'Toàn cảnh.'}
                  for i, b in enumerate(beats)
              ]}
    manager = LongJobManager()
    manager.configure(projects_root=root)
    return pdir, visual, manager


@pytest.mark.parametrize('tightening_changes_verdict', [False, True], ids=['same-regions', 'tightened-bust'])
def test_plan_and_write_check_person_points(tmp_path, monkeypatch, tightening_changes_verdict):
    from bti.draft.guard import Guard
    from bti.picks.auto import session, tighten
    from bti.visual import check, job, store

    pdir, visual, manager = _personpoint_project(tmp_path)
    visual['cast'] = [{'id': 'person', 'kind': 'person', 'name': 'The sitter', 'also': [], 'strip': False,
                       'sub': '', 'shown_by': [{'region': 'BUST'}]}]
    moment = visual['moments'][1]
    moment['say'] = [{'point': [{'region': 'HEAD', 'word': moment['w0'] + 1}]}]
    rough = {'BUST': {'box': [.1, .1, .9, .8], 'what': 'the sitter'},
             'HEAD': {'box': [.4, .25, .6, .45] if tightening_changes_verdict else [.25, .14, .75, .65],
                      'what': 'head'}}
    person_error = f"{moment['id']}: do not point at person region HEAD."
    plan_issues, write_issues = [], []
    run_check, validate = check.run_check, check.validate

    def record_plan_check(workspace):
        report = run_check(workspace)
        if (workspace / 'out/visual.json').is_file():
            plan_issues[:] = report['issues']
            # Let the write part independently validate the same disallowed script.
            if not tightening_changes_verdict:
                return {'ok': True, 'issues': []}
        return report

    def record_write_check(script, timing, picks, **kwargs):
        issues = validate(script, timing, picks, **kwargs)
        write_issues[:] = issues
        return issues

    class Agent:
        def run(self, ws, *, check, **kwargs):
            context = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            if context['mode'] == 'plan':
                visual['made_from'] = context['made_from']
                (ws / 'out/visual.json').write_text(json.dumps(visual), encoding='utf-8')
                (ws / 'out/regions.json').write_text(json.dumps(rough), encoding='utf-8')
            else:
                (ws / 'out/choice.json').write_text('{}', encoding='utf-8')
                config = json.loads((ws / 'tighten/inputs/context.json').read_text(encoding='utf-8'))
                rows = []
                for name, geom in config['tighten']['cutouts'].items():
                    bounds = [416, 238, 884, 638] if tightening_changes_verdict and name == 'BUST' else geom['rough_px']
                    box = tighten.stored_to_cutout(bounds, geom)
                    rows.append({'name': name, 'action': 'tight', 'box': box, 'confirmed': False,
                                 'thing': 'painted head' if name == 'HEAD' else 'the sitter'})
                answer = ws / 'out/tighten.json'
                answer.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': rows}), encoding='utf-8')
                assert check(1)
                for row in rows:
                    row['confirmed'] = True
                answer.write_text(json.dumps({'schema': 'bti.picks.tighten/1', 'regions': rows}), encoding='utf-8')
            problems = check(2)
            assert problems is None, problems
            return SimpleNamespace(status='ok', steps=2, turns=2, repairs=0, elapsed=0)

    monkeypatch.setattr(check, 'run_check', record_plan_check)
    monkeypatch.setattr(check, 'validate', record_write_check)
    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    rec = job.start(pdir.name, pdir, manager=manager, web={'on': False},
                    guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable)
    result = manager.wait(rec['id'], 60)
    assert result['state'] == 'error' and result['error_code'] == 'validation_failed', result['error']
    assert [r['key'] for r in result['parts'] if r['state'] == 'error'] == ['write']
    assert any(i['message'] == person_error for i in write_issues)
    if tightening_changes_verdict:
        assert not any(i.get('level') != 'review' for i in plan_issues)
    else:
        assert [(i['rule'], i.get('code')) for i in plan_issues] == [(i['rule'], i.get('code')) for i in write_issues]
    assert f"V8 {moment['id']} {person_error}" in result.get('detail', '')
    assert result['result']['issues'] == write_issues
    assert store.load(pdir) is None


def test_edit_write_reports_all_issues_and_limits_detail_to_ten_lines(tmp_path, monkeypatch, capsys):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from bti.cli.main import main
    from bti.cli.transport import Reply
    from bti.draft.guard import Guard
    from bti.longjob.api import make_router
    from bti.picks import doc
    from bti.picks.auto import session
    from bti.visual import edit, job, store

    pdir, visual, manager = _personpoint_project(tmp_path)
    picks = doc.load(pdir)
    picks['assets']['A']['regions']['RIVER'] = {'x': 50, 'y': 50, 'rx': 20, 'ry': 20}
    with doc.Held(pdir):
        doc.save(pdir, picks)
    visual['cast'] = [
        {'id': f'thing{i}', 'kind': 'thing', 'name': f'Thing {i}', 'also': [], 'strip': False,
         'sub': '', 'shown_by': [{'region': 'RIVER'}]} for i in range(11)
    ]
    store.save(pdir, visual, base_rev=None, compose=False)

    class Agent:
        def run(self, ws, *, check, **kwargs):
            edited = json.loads((ws / 'inputs/visual.json').read_text(encoding='utf-8'))
            edited['moments'][0]['why'] = 'Đã sửa.'
            (ws / 'out/visual.json').write_text(json.dumps(edited), encoding='utf-8')
            problems = check(1)
            assert problems is None, problems
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)

    apply_maps = job.apply_maps

    def remove_region_before_final_read(script, maps):
        # Simulate someone changing the picks after the workspace check.
        with doc.Held(pdir):
            current = doc.load(pdir)
            del current['assets']['A']['regions']['RIVER']
            doc.save(pdir, current)
        return apply_maps(script, maps)

    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    monkeypatch.setattr(job, 'apply_maps', remove_region_before_final_read)
    rec = edit.start(pdir.name, pdir, instruction='Sửa', scope={'moments': ['m0']}, manager=manager,
                     guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable)
    manager.wait(rec['id'], 60)
    app = FastAPI()
    app.include_router(make_router(manager))
    client = TestClient(app)

    def request(method, path, body, timeout):
        response = client.request(method, path, json=body)
        return Reply(response.status_code, response.json())

    transport = SimpleNamespace(request=request)
    args = ['job', rec['id']]
    assert main(args + ['--json'], transport=transport, env={}) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['state'] == 'error' and result['error_code'] == 'validation_failed', result['error']
    assert result['code'] == 'validation_failed'
    assert result['error'] == 'Kịch bản hình không hợp lệ sau khi tìm hình.'
    detail = result.get('detail', '').splitlines()
    assert len(detail) == 10
    assert detail[0].startswith('V3 - thing0:')
    assert detail[-1].startswith('V3 - thing9:')
    issues = result['result']['issues']
    assert [i['subject'] for i in issues if i.get('level') != 'review'] == [f'thing{i}' for i in range(11)]
    assert result['retry'] == 'after_fix' and result['fix']
    assert main(args, transport=transport, env={}) == 0
    output = capsys.readouterr().out
    assert detail[0] in output and detail[-1] in output and result['fix'] in output
    assert main(args + ['--wait', '--json'], transport=transport, env={}) == 4
    refusal = json.loads(capsys.readouterr().out)
    assert all(refusal[key] == result[key] for key in ('code', 'detail', 'fix', 'retry'))
    assert refusal['job']['result']['issues'] == issues
    assert store.load(pdir) == visual
