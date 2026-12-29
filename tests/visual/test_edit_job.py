import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'picks'))
from auto_helpers import make_auto_project


@pytest.mark.parametrize('missing,earlier,web_on', [
    (False, False, False), (True, False, False), (True, False, True),
    (True, True, False), ('found', True, False),
])
def test_edit_job_rechecks_repairs_saves_and_composes(tmp_path, monkeypatch, missing, earlier, web_on):
    from bti.visual import edit, store
    from bti.picks import context, service, websettings
    from bti.picks.auto import search, session
    from bti.longjob import LongJobManager
    from bti.draft.guard import Guard
    from bti.compose import api
    monkeypatch.setattr(websettings, 'settings', lambda: {
        'auto_web_search': 'on' if web_on else 'off', 'auto_web_search_max': 1, 'source': 'owner',
    })
    empty = {'items': [], 'errors': []}
    web_queries = []
    monkeypatch.setattr(service, 'search', lambda *args, **kwargs: empty)
    monkeypatch.setattr(search, 'default_web_search', lambda p, q, n: web_queries.append(q) or empty)
    root = tmp_path / 'projects'; root.mkdir()
    pdir = make_auto_project(root)
    words, beats = [], []
    for chapter in context.narration_view(pdir)['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words); words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
    timing = {'words': words, 'beats': beats}
    (pdir / 'timing.json').write_text(json.dumps(timing), encoding='utf-8')
    moments = [{'id': f'm{i}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None,
                'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'}
               for i, b in enumerate(beats)]
    cast = []
    if earlier:
        from bti.picks import doc
        picks = doc.load(pdir)
        asset = dict(picks['assets'][picks['main_asset']], caption='An earlier portrait')
        picks['assets']['earlier'] = asset
        with doc.Held(pdir):
            doc.save(pdir, picks)
        cast.append({'id': 'earlier', 'kind': 'person', 'name': 'Earlier subject', 'also': [], 'strip': False,
                     'sub': '', 'shown_by': [{'picture': 'earlier'}]})
        moments[1].update(show={'picture': 'earlier'}, about='earlier', why='First view.')
    visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'}, 'cast': cast, 'wanted': [], 'moments': moments}
    store.save(pdir, visual, base_rev=None)
    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            doc = json.loads((ws / 'inputs/visual.json').read_text(encoding='utf-8'))
            if (ws / 'inputs/search.json').exists():
                (ws / 'out/choice.json').write_text(json.dumps({'w1': {'pick': 1, 'caption': 'A historical portrait', 'shows': ['city'], 'period': 'then'} if missing == 'found' else {'pick': None}}), encoding='utf-8')
                assert check(1) is None
                return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)
            doc['moments'][0]['about'] = 'missing'
            (ws / 'out/visual.json').write_text(json.dumps(doc), encoding='utf-8')
            assert check(1)
            doc['moments'][0]['about'] = None
            doc['moments'][0]['why'] = 'Đã sửa.'
            if missing:
                if earlier:
                    doc['cast'][0]['shown_by'] = []
                doc['cast'].append({'id': 'city', 'kind': 'idea', 'name': 'City', 'also': [], 'strip': False, 'sub': '', 'shown_by': []})
                doc['wanted'].append({'id': 'w1', 'subject': 'city', 'kind': 'place', 'search': 'old city', 'alt': ['historic city'], 'period': 'then', 'status': 'open', 'picture': None, 'tried': []})
                doc['moments'][1]['show'] = {'want': 'w1', 'else': {'whole': True}}
                doc['moments'][1].update(about='city', move='push', why='New view.')
                if not earlier:
                    doc['moments'][1]['id'] = 'new_moment'
            (ws / 'out/visual.json').write_text(json.dumps(doc), encoding='utf-8')
            assert check(2) is None
            return SimpleNamespace(status='ok', steps=2, turns=2, repairs=1, elapsed=0)
    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    if earlier:
        from auto_helpers import install_sources, meta
        install_sources(monkeypatch)
        def fake_search(pdir, old, state, requests, **kwargs):
            for req in requests:
                candidate = {**meta('commons', 'File:Portrait A.jpg', 'Portrait A', ''), 'n': 1} if missing == 'found' else None
                state['wants'][req['id']] = {'status': 'done', 'candidates': [candidate] if candidate else [], 'tried_queries': [req['search']]}
            return state
        monkeypatch.setattr(search, 'run', fake_search)
    composed = []
    monkeypatch.setattr(api, 'compose_if_approved', lambda *a, **k: composed.append('automatic'))
    monkeypatch.setattr(api, 'compose_project', lambda *a, **k: composed.append('explicit') or {})
    manager = LongJobManager(); manager.configure(projects_root=root)
    app = FastAPI()
    app.state.projects_root = root
    app.state.longjob_manager = manager
    app.include_router(edit.router)
    start = edit.start
    def start_with_guard(*args, **kwargs):
        return start(*args, **kwargs, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
                     python=sys.executable)
    monkeypatch.setattr(edit, 'start', start_with_guard)
    response = TestClient(app).post(f'/api/projects/{pdir.name}/visual/edit', json={
        'actor': 'cli:tester', 'instruction': 'Sửa cảnh', 'scope': {'moments': ['m0', 'm1']},
    })
    assert response.status_code == 200, response.text
    result = manager.wait(response.json()['job_id'], 60)
    assert result['state'] == 'done', json.dumps(result, ensure_ascii=False, indent=2)
    assert web_queries == (['old city'] if web_on else [])
    assert result['result']['web'] == {'on': web_on, 'max': 1, 'searches': len(web_queries), 'stopped': None}
    assert store.load(pdir)['moments'][0]['why'] == 'Đã sửa.'
    assert composed == ['explicit']
    if missing:
        saved = store.load(pdir)
        final = saved['moments'][1]
        if earlier and missing != 'found':
            assert final == moments[1]
            assert saved['cast'][0]['shown_by'] == [{'picture': 'earlier'}]
            assert saved['wanted'] == []
            assert 'm1' not in result['result']['missing_moments']
            assert 'old city' in result['result']['kept_pictures'][0]['note']
            assert 'giữ hình trước đó' in result['result']['kept_pictures'][0]['note']
        else:
            assert final['show'] == {'want': 'w1', 'else': {'whole': True}}
            assert saved['wanted'][0]['status'] == ('found' if missing == 'found' else 'none')
        if missing == 'found':
            assert saved['wanted'][0]['picture'] != 'earlier'
        elif not earlier:
            assert 'old city' in result['result']['missing'][0]
            from bti.visual.helpers import resolve_want
            assert resolve_want(final['show'], {'w1': saved['wanted'][0]}) == {'whole': True}
    assert list((pdir / 'history').glob('visual_*.json'))


def test_edit_rejects_visual_script_from_old_narration_and_cleans_stale_picks_on_save(tmp_path, monkeypatch):
    from bti.visual import edit, store
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.picks.auto.write import Writer
    from bti.picks.auto.inputs import AutoError
    from bti.longjob import LongJobManager
    from bti.draft.guard import Guard
    from bti.compose import api
    root = tmp_path / 'projects'; root.mkdir()
    pdir = make_auto_project(root)
    view = context.narration_view(pdir)
    words, beats = [], []
    for chapter in view['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words); words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
    (pdir / 'timing.json').write_text(json.dumps({'words': words, 'beats': beats}), encoding='utf-8')
    stale_visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'}, 'cast': [], 'wanted': [],
                    'moments': [{'id': 'm0', 'line': 'b9999', 'w0': 0, 'w1': 1, 'about': None, 'show': {'whole': True},
                                 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Cũ.'}]}
    store.save(pdir, stale_visual, base_rev=None)
    monkeypatch.setattr(session, 'check_installed', lambda _: None)
    with pytest.raises(AutoError) as exc:
        edit.start(pdir.name, pdir, instruction='Sửa', scope={'moments': ['m0']})
    assert exc.value.code == 'validation_failed'

    stale_picks = doc.load(pdir)
    stale_picks['subjects'] = [{'id': 'old_subj', 'kind': 'person', 'name': 'Old', 'strip': True, 'where': None}]
    stale_picks['beats']['b0130'] = {'items': [{'asset': 'A', 'region': None, 'role': 'main', 'note': ''}],
                                     'status': 'picked', 'note': '', 'about': [{'id': 'old_subj', 'words': 'Old'}]}
    with doc.Held(pdir):
        doc.save(pdir, stale_picks)
    moments = [{'id': f'm{i}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None,
                'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'}
               for i, b in enumerate(beats)]
    current_visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'}, 'cast': [], 'wanted': [], 'moments': moments}
    store.save(pdir, current_visual, base_rev=store.revision(stale_visual))
    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            d = json.loads((ws / 'inputs/visual.json').read_text(encoding='utf-8'))
            d['moments'][0]['why'] = 'Mới.'
            (ws / 'out/visual.json').write_text(json.dumps(d), encoding='utf-8')
            assert check(1) is None
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)
    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(api, 'compose_project', lambda *a, **k: {})
    manager = LongJobManager(); manager.configure(projects_root=root)
    rec = edit.start(pdir.name, pdir, instruction='Sửa', scope={'moments': ['m0']}, manager=manager,
                     guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent), python=sys.executable)
    result = manager.wait(rec['id'], 60)
    assert result['state'] == 'done', result
    assert 'b0130' not in doc.load(pdir)['beats']


@pytest.mark.parametrize('outside_issue', [None, 'inherited', 'introduced'])
def test_review_repair_saves_a_new_roundel_and_composes_it(tmp_path, monkeypatch, outside_issue):
    from bti.compose import api
    from bti.draft.guard import Guard
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.scorecard import build
    from bti.visual import edit, store
    from bti.editor.state_api import visual_errors

    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)
    words, beats, moments = [], [], []
    for chapter in context.narration_view(pdir)['chapters']:
        for line in chapter['beats']:
            start = len(words)
            for word in line['text'].split():
                i = len(words)
                words.append({'w': word, 's': i * .8, 'e': (i + 1) * .8})
            beats.append({'id': line['id'], 'w0': start, 'w1': len(words)})
            moments.append({'id': f'm{len(moments)}', 'line': line['id'], 'w0': start, 'w1': len(words),
                            'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Toàn cảnh.'})
    visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'},
              'cast': [], 'wanted': [], 'moments': moments}
    if outside_issue is None:
        picks = doc.load(pdir)
        picks['assets']['A']['regions']['FIRST_HEAD'] = {'x': 125, 'y': 150, 'rx': 22, 'ry': 30, 'label': 'First head'}
        with doc.Held(pdir):
            doc.save(pdir, picks)
        visual['heads'] = ['FIRST_HEAD']
    if outside_issue:
        picks = doc.load(pdir)
        picks['assets']['A']['regions']['HEAD'] = {'x': 550, 'y': 280, 'rx': 30, 'ry': 35, 'label': 'Head'}
        with doc.Held(pdir):
            doc.save(pdir, picks)
        words[0]['w'] = 'Head'
        if outside_issue == 'inherited':
            visual['cast'] = [{'id': 'sitter', 'kind': 'person', 'name': 'Sitter', 'also': [],
                               'strip': False, 'sub': '', 'shown_by': [{'region': 'HEAD'}]}]
        moments[0]['say'] = [{'point': [{'region': 'HEAD', 'word': 0}]}]
    timing = {'words': words, 'beats': beats, 'duration': words[-1]['e']}
    (pdir / 'timing.json').write_text(json.dumps(timing), encoding='utf-8')
    store.save(pdir, visual, base_rev=None, compose=False)

    class Agent:
        def run(self, ws, *, check, **kwargs):
            edited = json.loads((ws / 'inputs/visual.json').read_text(encoding='utf-8'))
            edited.pop('heads', None)
            edited['moments'][1]['show'] = {'region': 'harrowing'}
            (ws / 'out/visual.json').write_text(json.dumps(edited), encoding='utf-8')
            assert check(1)
            region_file = ws / 'out/regions.json'
            main = doc.load(pdir)['assets']['A']
            width, height = main['width'], main['height']
            box = [520 / width, 245 / height, 580 / width, 315 / height]
            regions = {'Harrowing': {'box': box, 'description': 'Harrowing roundel'}}
            if outside_issue is None:
                regions['second_head'] = {'box': [.2, .2, .25, .3], 'what': 'second head'}
                regions['heads'] = ['second_head']
            region_file.write_text(json.dumps(regions), encoding='utf-8')
            (ws / 'out/cannot_fix.json').write_text('{"items": []}', encoding='utf-8')
            if outside_issue == 'introduced':
                edited['cast'].append({'id': 'sitter', 'kind': 'person', 'name': 'Sitter', 'also': [],
                                       'strip': False, 'sub': '', 'shown_by': [{'region': 'Harrowing'}]})
                (ws / 'out/visual.json').write_text(json.dumps(edited), encoding='utf-8')
                follow_up = check(2)
                assert follow_up and 'm0 is outside the edit scope' in follow_up
                assert 'HARROWING added to shown_by of sitter makes HEAD count as part of a person' in follow_up
                assert 'Revise the edit' in follow_up
                edited['cast'].clear()
                (ws / 'out/visual.json').write_text(json.dumps(edited), encoding='utf-8')
            assert check(3) is None
            return SimpleNamespace(status='ok', steps=3, turns=3, repairs=2, elapsed=0)

    monkeypatch.setattr(session, 'agent_module', lambda _: Agent())
    monkeypatch.setattr(build, 'make_for_project', lambda *_: None)
    ctx = SimpleNamespace(cancelled=lambda: False, progress=lambda *_: None, run_process=None)
    result = edit.run_edit(pdir.name, pdir, 'Show the Harrowing roundel', {'moments': ['m1']}, model='fake', ctx=ctx,
                           repair_regions=True, guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
                           python=sys.executable)
    picks = doc.load(pdir)
    assert picks['assets'][picks['main_asset']]['regions']['HARROWING']['label'] == 'Harrowing roundel'
    saved = store.load(pdir)
    if outside_issue is None:
        assert saved['heads'] == ['FIRST_HEAD', 'SECOND_HEAD']
        assert set(saved['heads']) <= picks['assets']['A']['regions'].keys()
    assert saved['moments'][1]['show'] == {'region': 'HARROWING'}
    assert saved['moments'][0] == moments[0]
    assert (pdir / 'storyboard.json').is_file()
    if outside_issue == 'inherited':
        assert [(i['rule'], i['moment']) for i in result['issues']] == [('V8', 'm0')]
        with pytest.raises(api.ApiError) as exc:
            api.compose_project(pdir)
        assert exc.value.extra['code'] == 'validation_failed'
        assert [(i['rule'], i['moment']) for i in exc.value.extra['issues']] == [('V8', 'm0')]
    else:
        assert not result['issues']
        assert not visual_errors(pdir)


def test_edit_rerenders_only_changed_or_open_animations_and_composes(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from bti.draft.guard import Guard
    from bti.media import clips as media_clips
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.scorecard import build
    from bti.visual import edit, store

    if shutil.which('ffmpeg') is None:
        pytest.skip('ffmpeg is required')
    monkeypatch.setenv('BTI_NO_REAL_MODELS', '1')

    root = tmp_path / 'projects'
    root.mkdir()
    pdir = make_auto_project(root)

    # Ensure we have at least 4 moments spanning middle chapters (not cold open / closing).
    nar_view = context.narration_view(pdir)
    words, beats, chapters, moments = [], [], [], []
    beat_rows = [line for ch in nar_view['chapters'] for line in ch['beats']]
    assert len(beat_rows) >= 2
    for idx, line in enumerate(beat_rows):
        cid = f'c{idx}'
        role = 'cold_open' if idx == 0 else ('closing' if idx == len(beat_rows) - 1 and len(beat_rows) > 3 else 'step')
        chapters.append({'id': cid, 'name': cid.upper(), 'role': role})
        start = len(words)
        for word in line['text'].split():
            i = len(words)
            words.append({'w': word, 's': i * 0.8, 'e': (i + 1) * 0.8})
        beats.append({'id': line['id'], 'chapter': cid, 'w0': start, 'w1': len(words)})
        moments.append({
            'id': f'm{idx}', 'line': line['id'], 'w0': start, 'w1': len(words),
            'about': None, 'show': {'whole': True}, 'move': 'hold', 'from': 'whole', 'say': [], 'why': 'Whole.',
        })
    # If fixture has too few beats, split the first beat's words? Instead build a clean 4-beat timing on existing beats.
    if len(moments) < 3:
        # Use 2 moments inside beat 1 (both non-cold-open? No, ensure chapter 1 has role='step').
        chapters[0]['role'] = 'step'
        m_last = moments[-1]
        mid = (m_last['w0'] + m_last['w1']) // 2
        m_second = {**m_last, 'id': 'm_split', 'w0': mid, 'w1': m_last['w1']}
        m_last['w1'] = mid
        moments.append(m_second)

    # Seed two valid animation MP4 assets in picks.json.
    seed_mp4 = tmp_path / 'seed.mp4'
    subprocess.run([
        'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'color=c=0xF3EBD9:s=320x180:r=30:d=1',
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(seed_mp4),
    ], check=True)
    stored_keep = media_clips.store_clip(
        pdir, 'anim:anim_keep:seed', seed_mp4,
        {'title': 'Keep Work', 'author': 'Behind the Image Studio', 'source': 'animation', 'by': '', 'style': 'gallery_wall', 'flag': None},
        require_root=False,
    )
    seed_mp4_2 = tmp_path / 'seed2.mp4'
    subprocess.run([
        'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'color=c=0xE8DFC8:s=320x180:r=30:d=1',
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(seed_mp4_2),
    ], check=True)
    stored_edit = media_clips.store_clip(
        pdir, 'anim:anim_edit:seed', seed_mp4_2,
        {'title': 'Edit Work', 'author': 'Behind the Image Studio', 'source': 'animation', 'by': '', 'style': 'ink_to_oil', 'flag': None},
        require_root=False,
    )
    picks = doc.load(pdir)
    main = picks['assets'][picks['main_asset']]
    main.setdefault('regions', {})['SUBJECT'] = {
        'x': main['width'] / 2, 'y': main['height'] / 2,
        'rx': main['width'] * 0.25, 'ry': main['height'] * 0.25,
        'label': 'subject',
    }
    picks['assets'][stored_keep['asset_key']] = stored_keep['asset']
    picks['assets'][stored_edit['asset_key']] = stored_edit['asset']
    with doc.Held(pdir):
        doc.save(pdir, picks)

    # Pick two non-cold-open, non-closing moments (fall back to step role set above).
    step_moments = [m for m in moments if chapters[next(i for i, b in enumerate(beats) if b['id'] == m['line'])]['role'] == 'step']
    assert len(step_moments) >= 2
    m_edit, m_keep = step_moments[0], step_moments[1]
    m_edit['show'] = {'animation': 'anim_edit', 'else': {'whole': True}}
    m_keep['show'] = {'animation': 'anim_keep', 'else': {'whole': True}}
    for m in moments:
        if chapters[next(i for i, b in enumerate(beats) if b['id'] == m['line'])]['role'] == 'closing':
            m['show'] = {'region': 'SUBJECT'}

    visual = {
        'schema': 'bti.visual/1',
        'made_from': {'narration': 'n', 'timing': 't'},
        'cast': [],
        'wanted': [],
        'animations': [
            {'id': 'anim_edit', 'style': 'ink_to_oil', 'title': 'Edit Work', 'status': 'ready', 'picture': stored_edit['asset_key']},
            {'id': 'anim_keep', 'style': 'gallery_wall', 'title': 'Keep Work', 'status': 'ready', 'picture': stored_keep['asset_key']},
        ],
        'moments': moments,
    }
    timing = {'words': words, 'beats': beats, 'chapters': chapters, 'duration': words[-1]['e']}
    (pdir / 'timing.json').write_text(json.dumps(timing), encoding='utf-8')
    store.save(pdir, visual, base_rev=None, compose=False)

    class FakeAgent:
        def run(self, ws, *, check, **kwargs):
            edited = json.loads((ws / 'inputs/visual.json').read_text(encoding='utf-8'))
            edited['animations'][0]['status'] = 'open'
            edited['animations'][0]['picture'] = None
            edited['animations'][0]['title'] = 'Edit Work Updated'
            (ws / 'out/visual.json').write_text(json.dumps(edited), encoding='utf-8')
            (ws / 'out/cannot_fix.json').write_text('{"items": []}', encoding='utf-8')
            assert check(1) is None
            return SimpleNamespace(status='ok', steps=1, turns=1, repairs=0, elapsed=0)

    rendered_ids = []

    def fake_renderer(spec, dur, out_path, **kwargs):
        rendered_ids.append(spec['id'])
        subprocess.run([
            'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
            '-f', 'lavfi', '-i', 'color=c=0x112233:s=320x180:r=30:d=1',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(out_path),
        ], check=True)
        return out_path

    monkeypatch.setattr(session, 'agent_module', lambda _: FakeAgent())
    monkeypatch.setattr(build, 'make_for_project', lambda *_: None)
    ctx = SimpleNamespace(cancelled=lambda: False, progress=lambda *_: None, log=lambda *_: None, run_process=None)
    result = edit.run_edit(
        pdir.name, pdir, 'Re-render anim_edit with new title', {'moments': [m_edit['id']]},
        model='fake', ctx=ctx, render_animation=fake_renderer,
        guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
        python=sys.executable,
    )
    assert rendered_ids == ['anim_edit']
    saved = store.load(pdir)
    anims = {a['id']: a for a in saved['animations']}
    assert anims['anim_edit']['status'] == 'ready'
    assert anims['anim_edit']['picture']
    assert anims['anim_edit']['picture'] != stored_edit['asset_key']
    assert anims['anim_keep']['status'] == 'ready'
    assert anims['anim_keep']['picture'] == stored_keep['asset_key']
    final_picks = doc.load(pdir)
    new_asset = final_picks['assets'][anims['anim_edit']['picture']]
    assert new_asset['kind'] == 'video'
    assert (pdir / new_asset['file']).is_file()
    assert (pdir / 'storyboard.json').is_file()
    assert not result['issues']
