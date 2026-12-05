import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_visual_action_routers_start_jobs(tmp_path, monkeypatch):
    from bti.visual import edit, review
    from bti.editor.common import ApiError
    project = tmp_path / 'p1'; project.mkdir()
    app = FastAPI(); app.state.projects_root = tmp_path
    app.add_exception_handler(ApiError, lambda request, exc: __import__('fastapi').responses.JSONResponse({'code': exc.code}, status_code=exc.status))
    app.include_router(edit.router); app.include_router(review.router)
    monkeypatch.setattr(edit, 'start', lambda pid, pdir, **kw: {'id': 'edit-job'})
    monkeypatch.setattr(review, 'start', lambda pid, pdir, **kw: {'id': 'review-job'})
    client = TestClient(app)
    response = client.post('/api/projects/p1/visual/edit', json={'instruction': 'Change it', 'scope': {'all': True}})
    assert response.status_code == 200 and response.json()['job_id'] == 'edit-job'
    response = client.post('/api/projects/p1/visual/review', json={})
    assert response.status_code == 200 and response.json()['job_id'] == 'review-job'


@pytest.mark.parametrize("endpoint,body", [("edit", {"instruction": "x", "scope": {"all": True}}), ("review", {})])
def test_application_exposes_visual_action_routes(tmp_path, monkeypatch, endpoint, body):
    from bti.editor.app import create_app
    from bti.visual import edit, review
    (tmp_path / 'p1').mkdir()
    app = create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False)
    monkeypatch.setattr(edit, 'start', lambda *a, **k: {'id': 'edit-job'})
    monkeypatch.setattr(review, 'start', lambda *a, **k: {'id': 'review-job'})
    client = TestClient(app)
    assert client.post('/api/projects/p1/visual/' + endpoint, json=body).status_code == 200


@pytest.mark.parametrize('web_on', [True, False])
def test_automatic_visual_review_repairs_share_owners_web_budget(tmp_path, monkeypatch, web_on):
    from types import SimpleNamespace
    from bti.visual import review, store
    from bti.draft import review as legacy, run
    from bti.picks import websettings
    from bti.picks.auto import search, session
    p = tmp_path / 'p1'; p.mkdir()
    (p / 'storyboard.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(store, 'load', lambda p: {'moments': [{'id': 'm1'}]})
    monkeypatch.setattr(run, '_resolve', lambda *a: SimpleNamespace(model='fake', public=lambda: {}))
    monkeypatch.setattr(run, 'other_agent_job', lambda *a, **k: None)
    monkeypatch.setattr(session, 'check_installed', lambda *a: None)
    monkeypatch.setattr(websettings, 'for_run', lambda: {'on': web_on, 'max': 1})
    budgets = []
    monkeypatch.setattr('bti.engine.api.open_project', lambda d: SimpleNamespace(
        resolve=lambda: {'shots': [{'id': 's1', 'version': len(budgets)}]}))
    monkeypatch.setattr(review, '_rows', lambda *a: [{'id': 's1', 'moment': 'm1'}])
    monkeypatch.setattr(legacy, 'save_report', lambda *a: None)
    monkeypatch.setattr('bti.output.hooks.notify', lambda *a, **k: None)
    queries = []
    monkeypatch.setattr(search, 'default_web_search', lambda p, q, n: queries.append(q) or {'items': []})
    def fake_edit(*args, web_budget, **kwargs):
        budgets.append(web_budget)
        search.web_ask(p, {}, search.new_state(), web_budget, 'replacement', ask_take=lambda *a: None,
                       clock=lambda: 0, skipped={})
        return {}
    def review_round(ids, directory):
        return {'shots': [{'id': 's1', 'problems': [{'code': 'picture_mismatch', 'detail': 'wrong subject'}]}]}
    ctx = SimpleNamespace(cancelled=lambda: False, progress=lambda *a: None)
    class Manager:
        def start(self, **kwargs):
            return kwargs['parts'][0].run(ctx)
    result = review.start('p1', p, manager=Manager(), run_ok=True, review_round=review_round, edit_fn=fake_edit)
    assert len(budgets) == 2 and budgets[0] is budgets[1]
    assert queries == (['replacement'] if web_on else [])
    assert result['web'] == {'on': web_on, 'max': 1, 'searches': len(queries), 'stopped': None}


def test_visual_review_uses_review_step_and_keeps_edit_on_picks(tmp_path, monkeypatch):
    import json
    from bti.visual import review, store
    from bti.picks.auto import session
    p = tmp_path / 'p1'; p.mkdir()
    (p / 'storyboard.json').write_text('{}', encoding='utf-8')
    (p / 'agent.json').write_text(json.dumps({
        'schema': 'bti.agent/1',
        'agent': None,
        'steps': {'picks': 'opus', 'review': 'neon'},
    }), encoding='utf-8')
    monkeypatch.setattr(store, 'load', lambda p: {'moments': []})
    monkeypatch.setattr(session, 'check_installed', lambda *a: None)
    captured = {}
    def fake_run_job(pid, project_dir, model, ctx, **kw):
        captured['review_model'] = model
        captured['edit_model'] = kw.get('edit_model')
        return {'rounds': 0}
    monkeypatch.setattr(review, 'run_job', fake_run_job)
    class Manager:
        def start(self, **kwargs):
            kwargs['parts'][0].run(None)
            return {'id': 'job', 'meta': kwargs['meta']}
    rec = review.start('p1', p, manager=Manager())
    assert rec['meta']['model'] == 'agy:gemini-pro-orchestrator-neon'
    assert rec['meta']['agent']['id'] == 'neon'
    assert captured == {
        'review_model': 'agy:gemini-pro-orchestrator-neon',
        'edit_model': 'claude:claude-opus-5-5@high',
    }


def test_visual_review_falls_back_to_picks_when_review_step_unset(tmp_path, monkeypatch):
    import json
    from bti.visual import review, store
    from bti.picks.auto import session
    p = tmp_path / 'p1'; p.mkdir()
    (p / 'storyboard.json').write_text('{}', encoding='utf-8')
    (p / 'agent.json').write_text(json.dumps({
        'schema': 'bti.agent/1',
        'agent': None,
        'steps': {'picks': 'argon'},
    }), encoding='utf-8')
    monkeypatch.setattr(store, 'load', lambda p: {'moments': []})
    monkeypatch.setattr(session, 'check_installed', lambda *a: None)
    captured = {}
    def fake_run_job(pid, project_dir, model, ctx, **kw):
        captured['review_model'] = model
        captured['edit_model'] = kw.get('edit_model')
        return {'rounds': 0}
    monkeypatch.setattr(review, 'run_job', fake_run_job)
    class Manager:
        def start(self, **kwargs):
            kwargs['parts'][0].run(None)
            return {'id': 'job', 'meta': kwargs['meta']}
    rec = review.start('p1', p, manager=Manager())
    assert rec['meta']['model'] == 'agy:gemini-pro-orchestrator-g1-pro'
    assert captured == {
        'review_model': 'agy:gemini-pro-orchestrator-g1-pro',
        'edit_model': 'agy:gemini-pro-orchestrator-g1-pro',
    }


@pytest.mark.parametrize('code,expected_word', [
    ('claude_credit', 'hết số dư'),
    ('agy_credit', 'hết hạn mức hoặc số dư'),
    ('claude_rate_limit', 'Hạn mức'),
    ('agy_rate_limit', 'Hạn mức'),
])
def test_visual_review_credit_and_quota_stop_with_part_error(tmp_path, monkeypatch, code, expected_word):
    from types import SimpleNamespace
    from bti.draft.inputs import DraftError
    from bti.longjob import PartError
    from bti.picks.auto import session
    from bti.visual import review, store
    p = tmp_path / 'p1'; p.mkdir()
    (p / 'storyboard.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(store, 'load', lambda p: {'moments': []})
    monkeypatch.setattr(session, 'check_installed', lambda *a: None)
    def fail(*a, **kw):
        raise DraftError(code, 'provider error', retry_after_seconds=120 if code.endswith('rate_limit') else None)
    monkeypatch.setattr(review, 'run_job', fail)
    ctx = SimpleNamespace(cancelled=lambda: False, meta={})
    class Manager:
        def start(self, **kwargs):
            kwargs['parts'][0].run(ctx)
            return {'id': 'job'}
    with pytest.raises(PartError) as exc:
        review.start('p1', p, manager=Manager())
    assert exc.value.code == code
    assert expected_word in exc.value.message


@pytest.mark.parametrize('old_report', [False, True])
def test_review_reuses_distant_verdicts_after_a_small_revision(tmp_path, monkeypatch, old_report):
    import json
    from types import SimpleNamespace
    from bti.visual import review, store
    from bti.visual.leftovers import publish
    from bti.draft.review import _revision, load_report, save_report

    p = tmp_path
    shots = [{'id': f's{i}', 'moment': f'm{i}', '_t0': i, '_t1': i + 1} for i in range(7)]
    timed_words = [{'w': f'word{i}', 's': i + .3, 'e': i + .7} for i in range(7)]
    monkeypatch.setattr(store, 'load', lambda p: {'moments': []})
    monkeypatch.setattr('bti.engine.api.open_project', lambda p: SimpleNamespace(
        resolve=lambda: {'shots': shots}, timing=lambda: {'words': timed_words}))
    monkeypatch.setattr('bti.output.hooks.notify', lambda *a, **k: None)
    calls = []
    edits = []
    def fake_review(ids, directory):
        calls.append(ids)
        return {'shots': [{'id': sid, 'problems': [{'code': 'text_wrong', 'detail': 'Duplicate text'}]
                          if sid == 's6' else []} for sid in ids]}
    def fake_edit(*args, **kwargs):
        edits.append(args[3]['moments'])
        return {}
    ctx = SimpleNamespace(cancelled=lambda: False, progress=lambda *a: None)
    def run():
        (p / 'storyboard.json').write_text(json.dumps({'shots': shots}), encoding='utf-8')
        return review.run_job('p', p, 'fake', ctx, review_round=fake_review, edit_fn=fake_edit,
                              web={'on': False, 'max': 0})

    assert run()['standing'][0]['shot'] == 's6'
    assert calls[0] == [s['id'] for s in shots]
    if old_report:
        report = load_report(p, _revision(p))
        del report['shot_fingerprints'], report['shot_order']
        save_report(p, report)
        review.capture_review_baseline(p)
    calls.clear()
    edits.clear()
    shots[1]['params'] = {'sub': 'About 1390 to 1441, court painter in Bruges'}
    result = run()
    assert calls == [['s0', 's1', 's2']]
    assert edits == []
    assert result['carried_over_shots'] == 4
    assert result['standing'][0]['shot'] == 's6'
    report = load_report(p, _revision(p))
    assert report['carried_over_shots'] == 4
    publish(report, p / 'cache' / 'visual_review' / report['run_id'], p / 'output')
    leftovers = json.loads((p / 'output' / 'review_leftovers.json').read_text(encoding='utf-8'))
    assert leftovers['carried_over_shots'] == 4
    calls.clear()
    for i in range(4):
        timed_words[i]['w'] = f'changed{i}'
    assert run()['carried_over_shots'] == 0
    assert calls[0] == [s['id'] for s in shots]
