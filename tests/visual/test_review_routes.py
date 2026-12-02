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


def test_automatic_visual_review_disables_paid_search(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bti.visual import review, store
    from bti.draft import run
    from bti.picks.auto import session
    p = tmp_path / 'p1'; p.mkdir()
    (p / 'storyboard.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(store, 'load', lambda p: {'moments': []})
    monkeypatch.setattr(run, '_resolve', lambda *a: SimpleNamespace(model='fake', public=lambda: {}))
    monkeypatch.setattr(run, 'other_agent_job', lambda *a, **k: None)
    monkeypatch.setattr(session, 'check_installed', lambda *a: None)
    captured = {}
    monkeypatch.setattr(review, 'run_job', lambda *a, **kw: captured.update(kw))
    class Manager:
        def start(self, **kwargs):
            kwargs['parts'][0].run(None)
            return {'id': 'job'}
    review.start('p1', p, manager=Manager(), run_ok=True)
    assert captured['web'] == {'on': False, 'max': 0}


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
