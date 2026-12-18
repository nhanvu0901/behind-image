import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'picks'))
from auto_helpers import make_auto_project


@pytest.mark.parametrize("repair,map_view,stale,region,cancel,wrong_path,cleanup", [
    (False, False, False, None, False, False, False),
    (True, False, False, None, False, False, False),
    (False, True, False, None, False, False, False),
    (False, False, True, None, False, False, False),
    (False, False, False, 'tight', False, False, False),
    (False, False, False, 'tight', False, True, False),
    (False, False, False, 'drop', False, False, False),
    (False, False, False, None, True, False, False),
    (False, False, False, None, False, False, True),
])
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
            if region == 'drop' and context_data['mode'] in ('choose', 'tighten'):
                if context_data['mode'] == 'choose':
                    (ws / 'out/choice.json').write_text('{}')
                rows = [{'name': 'HEAD', 'action': 'drop', 'reason': 'Không thấy trọn đầu trong ảnh cắt.'}]
                (ws / 'out/tighten.json').write_text(json.dumps({'regions': rows}))
                assert check(1) is None
                return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)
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
                moments[1]['show'] = {'region': 'head'}
                (ws / 'out/regions.json').write_text(json.dumps({'Head': {'name': 'Head', 'box': [.1,.1,.4,.5], 'description': 'a human face'}}))
            if map_view:
                moments[1]['show'] = {'map': {'places': ['Bruges, Belgium', 'Antwerp, Belgium']}, 'else': {'whole': True}}
            visual = {'schema': 'bti.visual/1', 'made_from': context_data['made_from'], 'cast': [], 'heads': ['head'] if region else [], 'wanted': [], 'moments': moments}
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
    assert 'repair' not in result['result']
    assert len(store.load(pdir)['moments']) == len(beats)
    assert all(doc.load(pdir)['beats'][b['id']]['items'] for b in beats)
    if cleanup:
        from bti.ops.log import ChangeLog
        assert 'OBSOLETE' not in doc.load(pdir)['assets']['A']['regions']
        assert any(any(op.get('op') == 'remove_region' and op.get('region') == 'OBSOLETE' for op in row['ops']) for row in ChangeLog(pdir).records('picks'))
    if region:
        head = doc.load(pdir)['assets']['A']['regions']['HEAD']
        assert head.get('tight', False) == (region == 'tight')
        assert store.load(pdir)['heads'] == ['HEAD']
        assert store.load(pdir)['moments'][1]['show'] == {'region': 'HEAD'}
        if region == 'drop':
            from bti.picks.auto.shapes import box_to_region
            main = doc.load(pdir)['assets']['A']
            rough = box_to_region([.1, .1, .4, .5], main['width'], main['height'])
            assert {k: head[k] for k in rough} == rough
            assert 'Không siết được vùng đầu HEAD; giữ khung thô.' in result['log_tail']
    if map_view:
        assert store.load(pdir)['moments'][1]['show']['map']['picture'] in doc.load(pdir)['assets']
        assert doc.load(pdir)['beats'][beats[1]['id']]['items'][0]['role'] == 'map'


@pytest.mark.parametrize(('broken_import', 'web_on', 'web_finds', 'by_run', 'restart', 'part'), [
    (False, False, False, False, None, None), (True, False, False, False, None, None),
    (False, True, False, False, None, None), (False, True, True, False, None, None),
    (False, True, False, True, None, None), (False, False, False, True, None, None),
    (False, True, True, False, 'resume', None), (False, False, False, False, 'missing_thumb', None),
    (False, False, False, False, 'missing_import', None),
    (False, False, False, False, None, 'valid'),
    (False, False, False, False, None, 'invalid'),
    (False, False, False, False, None, 'portrait'),
    (False, True, True, False, None, 'valid'),
])
def test_fake_agent_finds_one_picture_and_records_missed_one(tmp_path, monkeypatch, broken_import, web_on, web_finds, by_run, restart, part):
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
    agent_calls = []

    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            ctx = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            agent_calls.append(ctx['mode'])
            if ctx['mode'] == 'plan':
                moments = [{'id': f'm{i:04}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'} for i, b in enumerate(beats)]
                for i in range(2):
                    moments[i + 1]['show'] = {'want': f'w{i}', 'else': {'whole': True}}
                cast = [{'id': f's{i}', 'kind': 'idea', 'name': f'Subject {i}', 'also': [], 'strip': False, 'sub': '', 'shown_by': []} for i in range(2)]
                wants = [{'id': f'w{i}', 'subject': f's{i}', 'kind': 'portrait', 'search': text, 'alt': (['missing city view'] if i == 1 else []), 'period': 'then', 'status': 'open', 'picture': None, 'tried': []} for i, text in enumerate(['portrait', 'nothing exists'])]
                if part:
                    wants[0].update(kind='portrait' if part == 'portrait' else 'document', must_show='a seal')
                    if web_finds:
                        wants[1].update(kind='object', must_show='a handle')
                out = {'schema': 'bti.visual/1', 'made_from': ctx['made_from'], 'cast': cast, 'heads': [], 'wanted': wants, 'moments': moments}
                (ws / 'out/visual.json').write_text(json.dumps(out), encoding='utf-8')
            else:
                search_view = json.loads((ws / 'inputs/search.json').read_text())
                if set(search_view['wants']) == {'w1'}:
                    out = {'w1': {'pick': 1, 'caption': 'Another historical portrait', 'shows': ['s1'], 'period': None}}
                else:
                    out = {'w0': {'pick': 1, 'caption': 'A historical portrait', 'shows': ['s0'], 'period': 'then'}, 'w1': {'pick': None}}
                if part and set(out) == {'w1'}:
                    out['w1'].update(shows_it=True, box=[.5, .2, .9, .7])
                if part and 'w0' in out:
                    out['w0'].update(shows_it=True, box=[.1, .2, .5, .7] if part != 'invalid' else [0, 0, 2, 1])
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
    def run():
        rec = job.start(pdir.name, pdir, manager=manager,
                        guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
                        python=sys.executable, fetch_thumb=fake_thumb, by_run=by_run)
        return manager.wait(rec['id'], 60)

    if restart:
        from bti.longjob import PartError
        from bti.picks.auto.store import thumb_path

        def fail_write(*args, **kwargs):
            raise PartError('test_write_failure', 'Test write failure')

        with monkeypatch.context() as patch:
            patch.setattr(store, 'save', fail_write)
            assert run()['error_code'] == 'test_write_failure'
        before_retry = agent_calls[:]
        if restart == 'missing_thumb':
            thumb_path(pdir, 'commons', 'File:Portrait A.jpg').unlink()
        if restart == 'missing_import':
            imported = next(a for a in doc.load(pdir)['assets'].values() if a.get('caption') == 'A historical portrait')
            (pdir / imported['file']).unlink()
        queries_before_retry = web_queries[:]
        result = run()
        if restart == 'missing_thumb':
            assert result['result']['resumed_from'] == 'plan'
            assert agent_calls == before_retry + ['choose']
        else:
            assert result['result']['resumed_from'] == ('choose2' if web_on else 'choose')
            assert agent_calls == before_retry
            assert web_queries == queries_before_retry
    else:
        result = run()
    assert bool(web_queries) == web_on
    if web_on:
        assert 'missing city view' in web_queries
    assert result['state'] == 'done', result
    if web_on:
        assert [part['key'] for part in result['parts']] == ['plan', 'search', 'choose', 'web', 'choose2', 'prepare', 'write']
    assert result['result']['web']['searches'] == len(web_queries)
    visual = store.load(pdir)
    assert visual['wanted'][0]['status'] == ('none' if broken_import else 'found')
    assert visual['wanted'][1]['status'] == ('found' if web_finds else 'none')
    if not broken_import:
        selected = doc.load(pdir)['assets'][visual['wanted'][0]['picture']]
        assert (pdir / selected['file']).is_file()
        if part == 'valid':
            name = visual['wanted'][0]['part_region']
            region = selected['regions'][name]
            assert region['x'] == pytest.approx(.3 * selected['width'])
            assert region['y'] == pytest.approx(.45 * selected['height'])
            assert region['rx'] == pytest.approx(.2 * selected['width'])
            assert region['ry'] == pytest.approx(.25 * selected['height'])
        else:
            assert 'part_region' not in visual['wanted'][0]
            assert not selected.get('regions')
        if part == 'invalid':
            assert any('Bỏ box không hợp lệ' in line for line in result['log_tail'])
    if web_finds:
        assert 'missing city view' in visual['wanted'][1]['tried']
        first_key, second_key = [w['picture'] for w in visual['wanted']]
        assert first_key == second_key
        assert set(doc.load(pdir)['assets'][first_key]['shows']) == {'s0', 's1'}
        assert doc.load(pdir)['assets'][first_key]['period'] == 'then'
        if part == 'valid':
            first_region, second_region = [w['part_region'] for w in visual['wanted']]
            assert first_region != second_region
            regions = doc.load(pdir)['assets'][first_key]['regions']
            assert regions[second_region]['x'] == pytest.approx(.7 * selected['width'])
            assert first_region in regions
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
                'schema': 'bti.visual/1', 'made_from': ctx['made_from'], 'heads': [],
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


@pytest.mark.parametrize('repair', ['clean', 'add_region', 'still_failing', 'agent_failed', 'new_wanted', 'change_region', 'remove_region'])
def test_plan_repairs_after_tightening(tmp_path, monkeypatch, repair):
    from bti.draft.guard import Guard
    from bti.picks.auto import session, tighten
    from bti.visual import check, job, store

    pdir, visual, manager = _personpoint_project(tmp_path)
    visual['cast'] = [{'id': 'person', 'kind': 'person', 'name': 'The sitter', 'also': [], 'strip': False,
                       'sub': '', 'shown_by': [{'region': 'BUST'}]}]
    moment = visual['moments'][1]
    moment['say'] = [{'point': [{'region': 'HEAD', 'word': moment['w0'] + 1}]}]
    rough = {'BUST': {'box': [.1, .1, .9, .8], 'what': 'the sitter'},
             'HEAD': {'box': [.4, .25, .6, .45],
                      'what': 'head'}}
    person_error = f"{moment['id']}: do not point at person region HEAD."
    plan_issues, repair_calls, plan_workspaces = [], [], []
    run_check = check.run_check

    def record_plan_check(workspace):
        report = run_check(workspace)
        if (workspace / 'inputs/context.json').exists() and json.loads((workspace / 'inputs/context.json').read_bytes())['mode'] == 'plan':
            plan_issues[:] = report['issues']
        return report

    class Agent:
        def run(self, ws, *, check, **kwargs):
            context = json.loads((ws / 'inputs/context.json').read_text(encoding='utf-8'))
            if context['mode'] == 'plan':
                plan_workspaces.append(ws)
                visual['made_from'] = context['made_from']
                visual['heads'] = []
                (ws / 'out/visual.json').write_text(json.dumps(visual), encoding='utf-8')
                (ws / 'out/regions.json').write_text(json.dumps(rough), encoding='utf-8')
            elif context['mode'] == 'repair':
                repair_calls.append(ws)
                assert kwargs['max_repairs'] == 0
                assert ws == plan_workspaces[0]
                assert '{{' not in (ws / 'TASK.md').read_text(encoding='utf-8')
                assert '{{' not in (ws / 'inputs/PLAN.md').read_text(encoding='utf-8')
                issues = json.loads((ws / 'inputs/issues.json').read_bytes())
                assert any(i['message'] == person_error for i in issues)
                assert person_error in check(1)
                out = ws / 'out/visual.json'
                regions = ws / 'out/regions.json'
                script = json.loads(out.read_bytes())
                stored = json.loads(regions.read_bytes())
                assert stored['BUST']['tight'] is True
                assert stored['BUST']['x'] == 650
                if repair != 'still_failing':
                    script['moments'][1]['say'] = []
                if repair == 'add_region':
                    stored['Sleeve'] = {'box': [.25, .25, .55, .6], 'description': 'The sleeve'}
                    script['moments'][1]['show'] = {'region': 'sleeve'}
                if repair == 'new_wanted':
                    script['wanted'].append({'id': 'w1', 'subject': 'person', 'kind': 'portrait',
                                             'search': 'portrait', 'alt': [], 'period': 'then',
                                             'status': 'open', 'picture': None, 'tried': []})
                if repair == 'change_region':
                    stored['BUST']['x'] += 1
                if repair == 'remove_region':
                    del stored['BUST']
                out.write_text(json.dumps(script), encoding='utf-8')
                regions.write_text(json.dumps(stored), encoding='utf-8')
                items = [{'moment': moment['id'], 'rule': 'V8', 'why': 'Cannot frame the point.'}] if repair == 'still_failing' else []
                (ws / 'out/cannot_fix.json').write_text(json.dumps({'items': items}), encoding='utf-8')
                if repair == 'agent_failed':
                    return SimpleNamespace(status='error', steps=1, turns=1, repairs=0, elapsed=0)
                should_pass = repair in ('clean', 'add_region')
                assert run_check(ws)['ok'] is should_pass
                assert (check(1) is None) is should_pass
                return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)
            else:
                (ws / 'out/choice.json').write_text('{}', encoding='utf-8')
                config = json.loads((ws / 'tighten/inputs/context.json').read_text(encoding='utf-8'))
                rows = []
                for name, geom in config['tighten']['cutouts'].items():
                    bounds = [416, 238, 884, 638] if name == 'BUST' else geom['rough_px']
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
    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    rec = job.start(pdir.name, pdir, manager=manager, web={'on': False},
                    guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable)
    result = manager.wait(rec['id'], 60)
    assert len(repair_calls) == 1, result
    assert not any(i.get('level') != 'review' for i in plan_issues)
    assert any('Sửa kịch bản hình sau khi tìm hình' in row['note'] for row in result['parts'])
    metrics = result['result']['repair']
    assert metrics['issues_before'] == 1 and metrics['seconds'] >= 0
    if repair in ('clean', 'add_region'):
        assert result['state'] == 'done', result
        assert metrics['issues_after'] == 0
        assert store.load(pdir)['moments'][1]['say'] == []
        if repair == 'add_region':
            from bti.picks import doc
            assert 'SLEEVE' in doc.load(pdir)['assets']['A']['regions']
            assert store.load(pdir)['moments'][1]['show'] == {'region': 'SLEEVE'}
        return
    assert result['state'] == 'error' and result['error_code'] == 'validation_failed', result
    assert store.load(pdir) is None
    if repair == 'still_failing':
        assert f"V8 {moment['id']} {person_error}" in result['detail']
        assert any(i['message'] == person_error for i in result['result']['issues'])
        assert result['result']['cannot_fix'] == [{'moment': moment['id'], 'rule': 'V8', 'why': 'Cannot frame the point.'}]
    elif repair == 'new_wanted':
        assert 'wanted' in result['detail'].lower()
    elif repair in ('change_region', 'remove_region'):
        assert 'BUST' in result['detail']


def test_repair_workspace_shows_selected_pictures_and_fallbacks():
    from bti.visual.repair import with_settled_shows

    found = {'want': 'found', 'else': {'whole': True}}
    missing = {'want': 'missing', 'else': {'region': 'DETAIL'}}
    map_request = {'map': {'places': ['Lyon, France', 'Paris, France']}, 'else': {'whole': True}}
    visual = {
        'wanted': [{'id': 'found', 'status': 'found', 'picture': 'photo'},
                   {'id': 'missing', 'status': 'none', 'picture': None}],
        'moments': [{'id': f'm{i}', 'show': show}
                    for i, show in enumerate([found, missing, {'pair': [missing, found]}, map_request])],
    }

    script = with_settled_shows(visual)

    assert [m['show'] for m in script['moments']] == [
        {'picture': 'photo'}, {'region': 'DETAIL'}, {'picture': 'photo'}, {'whole': True},
    ]
    assert script['wanted'] == visual['wanted']
    assert visual['moments'][1]['show'] == missing


@pytest.mark.parametrize('restart', ['resume', 'timing', 'afresh', 'narration'])
def test_visual_plan_checkpoint(tmp_path, monkeypatch, restart):
    from bti.draft.guard import Guard
    from bti.longjob import PartError
    from bti.picks.auto import session
    from bti.script import store as script_store
    from bti.visual import job, store

    pdir, visual, manager = _personpoint_project(tmp_path)
    calls = []

    class Agent:
        def run(self, ws, *, check, **kwargs):
            context = json.loads((ws / 'inputs/context.json').read_bytes())
            calls.append(context['mode'])
            visual['made_from'] = context['made_from']
            visual['heads'] = []
            (ws / 'out/visual.json').write_text(json.dumps(visual), encoding='utf-8')
            assert check(1) is None
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)

    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    save = store.save

    def fail_once(*args, **kwargs):
        raise PartError('test_write_failure', 'Test write failure')

    def run(**kwargs):
        rec = job.start(pdir.name, pdir, manager=manager, web={'on': False},
                        guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), **kwargs)
        return manager.wait(rec['id'], 60)

    monkeypatch.setattr(store, 'save', fail_once)
    assert run()['error_code'] == 'test_write_failure'
    monkeypatch.setattr(store, 'save', save)
    if restart == 'timing':
        path = pdir / 'timing.json'
        timing = json.loads(path.read_bytes())
        timing['words'][0]['e'] += .01
        path.write_text(json.dumps(timing), encoding='utf-8')
    elif restart == 'narration':
        narration = script_store.load_narration(pdir)
        narration.chapters[0].title += ' changed'
        rev = script_store.save_narration(pdir, narration)
        assert not (pdir / 'cache/visual_plan/checkpoint.json').exists()
        script_store.approve(pdir, 'narration', rev)

    result = run(afresh=restart == 'afresh')
    assert result['state'] == 'done', result
    if restart == 'resume':
        assert calls == ['plan']
        assert result['result']['resumed_from'] == 'choose'
        assert any('Tiếp tục' in row['note'] for row in result['parts'])
    else:
        assert calls == ['plan', 'plan']
        assert 'resumed_from' not in result['result']
    assert not (pdir / 'cache/visual_plan/checkpoint.json').exists()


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


@pytest.mark.parametrize('found', [False, True], ids=['garden-drops', 'wider-hit'])
def test_visual_plan_resumes_dropped_garden_regions(tmp_path, monkeypatch, found):
    from PIL import Image
    from bti.draft.guard import Guard
    from bti.longjob import PartError
    from bti.ops.log import ChangeLog
    from bti.picks import doc
    from bti.picks.auto import search, session
    from bti.visual import check, checkpoint, job, store

    pdir, visual, manager = _personpoint_project(tmp_path)
    # Reduced Garden checkpoint with the original rough and confirmed pixel boxes.
    # PRINCE_OF_HELL's rough box contains PRINCE_HEAD, but its confirmed box does not.
    dropped = {
        'ADAM_FEET': [268, 1509, 576, 1705],
        'MAN_BITES_BERRY': [1459, 1443, 1767, 1705],
        'MUSIC_SINNER': [2941, 1420, 3149, 1574],
        'PRINCE_HEAD': [3398, 1268, 3590, 1442],
        'TREE_MAN_FACE': [3245, 744, 3437, 918],
        'EDGE_DETAIL': [0, 30, 96, 110],
    }
    confirmed = {
        'LEFT_PANEL': ([0, 30, 968, 2156], [25, 30, 901, 2156]),
        'GOD_ADAM_EVE': ([192, 1203, 788, 1705], [231, 1374, 753, 1780]),
        'RIGHT_PANEL': ([2872, 30, 3840, 2156], [2935, 30, 3823, 2156]),
        'PRINCE_OF_HELL': ([3360, 1268, 3724, 1836], [3511, 1324, 3756, 1810]),
        'HARP_LUTE': ([2942, 1136, 3226, 1574], [2947, 1179, 3205, 1620]),
        'HELL_INSTRUMENTS': ([2941, 1093, 3533, 1661], [2943, 1177, 3596, 1630]),
        'TREE_MAN': ([3033, 481, 3571, 1137], [3099, 558, 3552, 1132]),
        'GIANT_FRUIT_GROUP': ([1459, 1202, 2535, 1792], [1435, 1230, 2417, 1797]),
        'CENTRE_CROWD': ([922, 1202, 2918, 2156], [927, 1186, 2916, 2156]),
        'CENTRE_PANEL': ([906, 30, 2934, 2156], [916, 30, 2932, 2156]),
    }
    choices = {}
    regions = {}
    for name, (rough, stored) in {**confirmed, **{n: (b, None) for n, b in dropped.items()}}.items():
        label = name.lower().replace('_', ' ')
        choices[name] = {'action': 'tight' if stored else 'drop', 'box': None, 'stored_box': stored,
                         'rough_px': rough, 'confirmed': bool(stored), 'wider': False, 'existing': True,
                         'thing': label, 'what': label, 'reason': 'Không thấy chi tiết trong ảnh cắt.' if not stored else ''}
        regions[name] = {'box': [x / d for x, d in zip(rough, (3840, 2186, 3840, 2186))], 'what': label}
    picks = doc.load(pdir)
    main = picks['assets']['A']
    main.update(width=3840, height=2186, content_box={'x0': 0, 'y0': 30, 'x1': 3840, 'y1': 2156, 'how': 'set'})
    Image.new('RGB', (3840, 2186), (100, 120, 140)).save(pdir / main['file'])
    with doc.Held(pdir):
        doc.save(pdir, picks)

    feet, head, edge, berry, music = visual['moments'][1:6]
    timing_path = pdir / 'timing.json'
    timing = json.loads(timing_path.read_bytes())
    timing['words'][feet['w0']]['w'] = 'Adam'
    timing['words'][feet['w0'] + 1]['w'] = 'feet.'
    timing_path.write_text(json.dumps(timing), encoding='utf-8')
    feet.update(show={'region': 'ADAM_FEET'}, say=[{'point': [{'region': 'ADAM_FEET', 'word': feet['w0']}]}])
    head.update(show={'region': 'PRINCE_HEAD'}, move='push', **{'from': 'ADAM_FEET'})
    edge.update(show={'region': 'EDGE_DETAIL'}, move='pull', **{'from': 'EDGE_DETAIL'})
    berry.update(show={'region': 'MAN_BITES_BERRY'}, **{'from': 'TREE_MAN_FACE'})
    music.update(show={'region': 'MUSIC_SINNER'}, say=[{'point': [{'region': 'MUSIC_SINNER', 'word': music['w0']}]}])
    for name, moment in [('ADAM_FEET', feet), ('EDGE_DETAIL', edge)]:
        ident = name.lower()
        visual['cast'].append({'id': ident, 'kind': 'thing', 'name': choices[name]['thing'], 'also': [],
                               'strip': False, 'sub': '', 'shown_by': [{'region': name}]})
        moment['about'] = ident

    parts = {
        'plan': {'state': {'visual': visual, 'regions': regions}, 'files': [], 'result': {}},
        'search': {'state': {'search': search.new_state()}, 'files': [], 'result': {}},
        'choose': {'state': {'choice': {}, 'region_context': {}, 'region_choices': choices}, 'files': [], 'result': {}},
    }
    monkeypatch.setattr(checkpoint, 'key_for', lambda *a, **kw: 'garden')
    checkpoint.save(pdir, {'key': 'garden', 'narration': checkpoint.narration_hash(pdir), 'parts': parts},
                    cancelled=lambda: False)

    calls = []

    class Agent:
        def run(self, ws, *, check, model, **kwargs):
            data = json.loads((ws / 'inputs/context.json').read_bytes())
            assert data['mode'] == 'tighten'
            calls.append(model)
            cutouts = data['tighten']['cutouts']
            assert set(cutouts) == set(dropped)
            assert cutouts['ADAM_FEET']['crop_px'] == [37, 1362, 807, 1852]
            assert cutouts['EDGE_DETAIL']['crop_px'][:2] == [0, 30]
            rows = [{'name': name, 'action': 'drop', 'reason': 'Vẫn không thấy chi tiết trong ảnh cắt.'} for name in cutouts]
            if found:
                # The detail is below the original crop, inside the new one.
                rows[0] = {'name': 'ADAM_FEET', 'action': 'tight', 'box': [420, 500, 585, 620]}
            target = ws / 'out/tighten.json'
            target.write_text(json.dumps({'regions': rows}), encoding='utf-8')
            if found:
                assert 'check_sheet_ready' in check(1)
                rows[0]['confirmed'] = True
                target.write_text(json.dumps({'regions': rows}), encoding='utf-8')
            assert check(2) is None
            return SimpleNamespace(status='ok', steps=2, turns=2, repairs=0, elapsed=0)

    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    def run():
        rec = job.start(pdir.name, pdir, manager=manager, web={'on': False},
                        guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent))
        return manager.wait(rec['id'], 60), rec['meta']['model']

    if found:
        def interrupt_write(*args, **kwargs):
            raise PartError('test_write_failure', 'Test interruption after preparing the fallback')

        with monkeypatch.context() as transient:
            transient.setattr(check, 'validate', interrupt_write)
            interrupted, _ = run()
            assert interrupted['error_code'] == 'test_write_failure'
    result, model = run()
    assert result['state'] == 'done', result.get('error')
    assert calls == [model]
    assert result['result']['resumed_from'] == 'choose'
    saved = store.load(pdir)
    feet, head, edge, berry, music = saved['moments'][1:6]
    feet_region = 'ADAM_FEET' if found else 'GOD_ADAM_EVE'
    assert feet['show'] == {'region': feet_region}
    assert saved['cast'][0]['shown_by'] == [{'region': feet_region}]
    assert bool(feet['say']) == found
    assert head['show'] == {'region': 'RIGHT_PANEL'}
    assert head['from'] == feet_region
    assert edge['show'] == {'whole': True} and edge['from'] == 'whole'
    assert edge['about_not_shown']
    assert saved['cast'][1]['shown_by'] == []
    assert berry['show'] == {'region': 'GIANT_FRUIT_GROUP'} and berry['from'] == 'TREE_MAN'
    assert music['show'] == {'region': 'RIGHT_PANEL'} and music['say'] == []
    stored = doc.load(pdir)['assets']['A']['regions']
    assert set(stored) == set(confirmed) | ({'ADAM_FEET'} if found else set())
    if found:
        assert stored['ADAM_FEET']['tight'] is True
        assert stored['ADAM_FEET']['y'] > 1705
    else:
        assert any('ADAM_FEET' in note and 'bỏ 1 dấu chỉ' in note for note in result['result']['notes'])
    for name, fallback in {'PRINCE_HEAD': 'RIGHT_PANEL', 'MAN_BITES_BERRY': 'GIANT_FRUIT_GROUP',
                           'MUSIC_SINNER': 'RIGHT_PANEL', 'TREE_MAN_FACE': 'TREE_MAN',
                           'EDGE_DETAIL': 'toàn cảnh tranh'}.items():
        note = f'Không tìm thấy vùng {name}; dùng {fallback}'
        assert any(note in row for row in result['result']['notes'])
        assert any(note in row['note'] for row in ChangeLog(pdir).records('picks'))


@pytest.mark.parametrize("finish", ["done", "error", "cancelled"])
def test_visual_plan_waits_for_current_voice_before_writing(tmp_path, monkeypatch, finish):
    import threading
    import time

    from bti.draft.guard import Guard
    from bti.longjob import LongJobManager, Part, PartError
    from bti.picks.auto import session
    from bti.visual import checkpoint, job, store
    from bti.visual.timing_est import estimate_timing
    from bti.voice import align, files
    from bti.voice.assemble import layout
    from bti.voice.plan import make_plan
    from bti.voice.timingfile import build_timing

    root = tmp_path / "projects"
    root.mkdir()
    pdir = make_auto_project(root)
    from bti.picks import doc
    picks = doc.load(pdir)
    picks["assets"]["A"]["regions"]["R1"] = {"x": 650, "y": 625, "rx": 280, "ry": 240, "label": "Subject"}
    doc.save(pdir, picks)
    estimate = estimate_timing(pdir)
    assert estimate == estimate_timing(pdir)
    plan = make_plan(pdir, provider="fake")
    durations = [len(c.spoken) / 12 for c in plan.chunks]
    lay = layout(durations, [c.gap for c in plan.chunks], plan.cfg["silence"]["tail"])
    spans = [{"start": a, "end": b} for a, b in lay["spans"]]
    words, ranges = align.build_words(plan.chunks, spans, {})
    real = build_timing(plan, spans, words, ranges["ranges"], lay["duration"], plan.cfg)
    assert [w["w"] for w in estimate["words"]] == [w["w"] for w in real["words"]]
    assert [(b["id"], b["w0"], b["w1"]) for b in estimate["beats"]] == [
        (b["id"], b["w0"], b["w1"]) for b in real["beats"]]
    assert estimate != real
    closing = {b.id for ch in plan.narration.chapters if ch.role in ("closing", "outro") for b in ch.beats}

    release = threading.Event()
    manager = LongJobManager(projects_root=root)

    def voice(ctx):
        assert release.wait(15)
        if finish == "error":
            raise PartError("voice_worker_failed", "test failure")
        files.write_timing(pdir, real)
        files.update_manifest(pdir, lambda manifest: manifest.update(
            narration_rev=plan.narration.rev(), assembled={"sig": plan.assemble_sig},
            timing={"sig": plan.assemble_sig}))

    voice_job = manager.start("voice", pdir.name, pdir, [Part("voice", "voice", voice)])

    class Agent:
        def run(self, ws, *, check, **kwargs):
            context = json.loads((ws / "inputs/context.json").read_text())
            assert context["mode"] == "plan"
            assert context["made_from"] == checkpoint.hashes(pdir, estimate, plan.narration.rev(), estimated=True)
            assert manager.active(pdir.name, "voice") is not None
            visual = {"schema": "bti.visual/1", "made_from": context["made_from"], "cast": [],
                      "heads": [], "wanted": [], "moments": [
                          {"id": f"m{i}", "line": b["id"], "w0": b["w0"], "w1": b["w1"],
                           "about": None, "show": {"region": "R1"} if b["id"] in closing else {"whole": True},
                           "move": "hold", "from": "whole",
                           "say": [], "why": "Toàn cảnh."}
                          for i, b in enumerate(estimate["beats"])]}
            (ws / "out/visual.json").write_text(json.dumps(visual), encoding="utf-8")
            assert check(1) is None
            return SimpleNamespace(status="ok", steps=1, turns=1, repairs=0, elapsed=0)

    monkeypatch.setattr(session, "agent_module", lambda _: Agent())
    monkeypatch.setattr(session, "check_installed", lambda _: None)
    rec = job.start(pdir.name, pdir, manager=manager, web={"on": False},
                    guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent))
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = manager.get(rec["id"])
            if status["state"] == "error" or any(p["key"] == "prepare" and p["state"] == "running" for p in status["parts"]):
                break
            time.sleep(.02)
        assert status["state"] == "running", status
        assert status["parts"][-2]["state"] == "running", status
        assert store.load(pdir) is None
        assert not (pdir / "timing.json").exists()
        if finish == "cancelled":
            manager.cancel(rec["id"])
            assert manager.wait(rec["id"], 10)["state"] == "cancelled"
    finally:
        release.set()
        manager.wait(voice_job["id"], 15)

    result = manager.wait(rec["id"], 20)
    if finish == "done":
        assert result["state"] == "done", result
        assert store.load(pdir)["made_from"] == checkpoint.hashes(pdir, real, plan.narration.rev())
    else:
        assert result["state"] == finish, result
        assert store.load(pdir) is None
        if finish == "error":
            assert result["error_code"] == "timing_missing"


def test_guard_allows_only_voice_outputs_while_voice_job_is_active(tmp_path, monkeypatch):
    from bti.draft.guard import Guard
    from bti.longjob import manager

    pdir = tmp_path / "project"
    (pdir / "audio").mkdir(parents=True)
    (pdir / "media").mkdir()
    timing = pdir / "timing.json"
    mix = pdir / "audio/mix.m4a"
    media = pdir / "media/image.jpg"
    for path in (timing, mix, media):
        path.write_bytes(b"old")
    monkeypatch.setattr(manager, "active", lambda pid, kind: {"id": "voice"} if kind == "voice" else None)
    guard = Guard(pdir, extra=lambda: None, repo_root=tmp_path)
    guard.before()
    timing.write_bytes(b"real timing")
    mix.write_bytes(b"new voice mix")
    assert guard.after() == []
    media.write_bytes(b"changed")
    assert guard.after() == ["changed media/image.jpg"]
    monkeypatch.setattr(manager, "active", lambda pid, kind: None)
    guard.before()
    timing.write_bytes(b"changed timing")
    assert guard.after() == ["changed timing.json"]


def test_visual_plan_refuses_old_timing_when_voice_settings_changed(tmp_path):
    from bti.longjob import LongJobManager
    from bti.picks.auto.inputs import AutoError
    from bti.visual import job
    from bti.visual.timing_est import estimate_timing, voice_plan
    from bti.voice import files

    root = tmp_path / "projects"
    root.mkdir()
    pdir = make_auto_project(root)
    plan = voice_plan(pdir)
    files.write_timing(pdir, estimate_timing(pdir))
    files.update_manifest(pdir, lambda manifest: manifest.update(
        narration_rev=plan.narration.rev(), assembled={"sig": plan.assemble_sig},
        timing={"sig": plan.assemble_sig}, plan={"provider": plan.provider}))
    files.write_settings(pdir, {"tempo": 1.0})
    with pytest.raises(AutoError) as exc:
        job.start(pdir.name, pdir, manager=LongJobManager(projects_root=root))
    assert exc.value.code == "timing_missing"
