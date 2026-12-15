import json

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from bti.editor.common import ApiError
from bti.visual.api import router
from test_validation import valid, timing


def test_visual_routes_validate_and_check_revision(tmp_path):
    project = tmp_path / "demo"
    project.mkdir()
    (project / "timing.json").write_text(json.dumps(timing()), encoding="utf-8")
    app = FastAPI()
    app.state.projects_root = tmp_path
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse({"detail": exc.detail, **exc.extra}, status_code=exc.status)
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/api/projects/demo/visual").json()["visual"] is None
    body = {"visual": valid(), "base_rev": None, "actor": "agent:test"}
    saved = client.put("/api/projects/demo/visual", json=body)
    assert saved.status_code == 200
    assert saved.json()["visual"] == valid()
    assert client.put("/api/projects/demo/visual", json=body).status_code == 409
    body["base_rev"] = saved.json()["rev"]
    body["visual"]["moments"][0]["w1"] = 1
    refused = client.put("/api/projects/demo/visual", json=body)
    assert refused.status_code == 422
    assert refused.json()["issues"]
    assert client.get("/api/projects/demo/visual").json()["rev"] == saved.json()["rev"]


def test_editor_app_mounts_visual_routes(tmp_path):
    from bti.editor.app import create_app
    (tmp_path / "demo").mkdir()
    app = create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False)
    client = TestClient(app)
    response = client.get("/api/projects/demo/visual")
    assert response.status_code == 200
    assert response.json()["visual"] is None
    (tmp_path / "demo" / "timing.json").write_text(json.dumps(timing()), encoding="utf-8")
    saved = client.put("/api/projects/demo/visual", json={"visual": valid(), "base_rev": None, "actor": "agent:test"})
    assert saved.status_code == 200
    assert client.get("/api/projects/demo/visual").json()["rev"] == saved.json()["rev"]


def test_review_notes_are_returned_without_refusing_a_save(tmp_path):
    from bti.editor.app import create_app
    project = tmp_path / "demo"
    project.mkdir()
    (project / "timing.json").write_text(json.dumps(timing()), encoding="utf-8")
    client = TestClient(create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False))
    doc = valid()
    doc["cast"][0].update(kind="person", name="River", strip=False)
    result = client.put("/api/projects/demo/visual", json={"visual": doc, "base_rev": None, "actor": "agent:test"})
    assert result.status_code == 200
    assert any(i["rule"] == "V6" and i["level"] == "review" for i in result.json()["issues"])


def test_visual_plan_action_starts_long_job(tmp_path, monkeypatch):
    from bti.editor.app import create_app
    from bti.visual import job
    (tmp_path / 'demo').mkdir()
    calls = []
    def start(pid, pdir, **kwargs):
        calls.append((pid, pdir, kwargs))
        return {'id': '1234567890abcdef', 'meta': {'model': 'fake', 'agent': {}}}
    monkeypatch.setattr(job, 'start', start)
    app = create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False)
    client = TestClient(app)
    route = '/api/projects/demo/visual/plan'
    res = client.post(route, json={})
    assert res.status_code == 200 and res.json()['job_id'] == '1234567890abcdef'
    assert calls[0][0] == 'demo' and calls[0][2]['afresh'] is False
    assert client.post(route, json={'afresh': True}).status_code == 200
    assert calls[1][2]['afresh'] is True
    assert client.post(route, json={'afresh': 'true'}).status_code == 422
    assert len(calls) == 2


def test_visual_plan_is_listed_in_state_actions():
    from bti.editor.state_api import SPECS, BUILDERS
    spec = next(s for s in SPECS if s.id == 'visual.plan')
    assert spec.step == 'picks' and spec.path.endswith('/visual/plan') and spec.long_job
    assert 'visual.plan' in BUILDERS


def test_action_cost_mentions_web_when_owner_enabled_it(monkeypatch):
    from bti.editor.state_api import SPECS, cost_about
    from bti.picks import websettings
    monkeypatch.setattr(websettings, 'for_run', lambda: {'on': True, 'max': 7})
    spec = next(s for s in SPECS if s.id == 'visual.plan')
    assert '7 web searches' in cost_about(spec)


def test_visual_plan_can_be_taken_by_the_automatic_run():
    from bti.editor.state_api import RUN_MANUAL
    assert 'visual.plan' not in RUN_MANUAL


def test_only_owner_and_automatic_run_use_web_switch_for_visual_plan(tmp_path, monkeypatch):
    from bti.editor.app import create_app
    from bti.visual import job
    (tmp_path / 'demo').mkdir()
    calls = []
    monkeypatch.setattr(job, 'start', lambda pid, pdir, **kw: calls.append(kw) or {'id': 'fake', 'meta': {}})
    app = create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False)
    client = TestClient(app)
    for actor in ('cli:test', 'agent:auto', 'human'):
        r = client.post('/api/projects/demo/visual/plan', json={'actor': actor})
        assert r.status_code == 200
    assert calls[0]['web'] == {'on': False, 'max': 0}
    assert calls[1]['by_run'] is True and calls[1]['web'] is None
    assert calls[2]['by_run'] is False and calls[2]['web'] is None


def test_visual_review_cost_discloses_web_budget_only_for_visual_pipeline(monkeypatch):
    from types import SimpleNamespace
    from bti.editor.state_api import SPEC, cost_about
    from bti.picks import websettings
    monkeypatch.setattr(websettings, 'for_run', lambda: {'on': True, 'max': 7})
    review = SPEC['storyboard.review']
    assert review.cost[0] == 'model'
    assert '7 web searches' in cost_about(review, SimpleNamespace(pipeline={'value': 'visual'}))
    assert 'web searches' not in cost_about(review, SimpleNamespace(pipeline={'value': 'legacy'}))


@pytest.mark.parametrize('web_on', [True, False])
def test_visual_edit_cost_discloses_web_search_like_plan(monkeypatch, web_on):
    from bti.editor.state_api import SPEC, cost_about
    from bti.picks import websettings
    monkeypatch.setattr(websettings, 'for_run', lambda: {'on': web_on, 'max': 7})
    suffix = ', up to 7 web searches (You.com)' if web_on else ''
    for action in ('visual.edit', 'visual.plan'):
        spec = SPEC[action]
        repair = ', plus one model repair turn if the final check needs it' if action == 'visual.plan' else ''
        assert cost_about(spec) == spec.cost[1] + repair + suffix


def test_visual_edit_holds_project_agent_slot():
    from bti.draft.run import other_agent_job
    class Manager:
        def active(self, pid, kind):
            return {'id': 'edit', 'kind': 'picks', 'meta': {'action': 'edit', 'visual_action': 'edit'}} if kind == 'picks' else None
    assert other_agent_job('p1', 'draft', Manager())['id'] == 'edit'


def test_public_review_action_has_one_identifier():
    from bti.editor.state_api import SPEC
    assert 'storyboard.review' in SPEC
    assert 'visual.review' not in SPEC


def test_resolve_maps_action_is_registered_and_calls_resolver(tmp_path, monkeypatch):
    from bti.editor.app import create_app
    from bti.editor.state_api import SPECS, BUILDERS
    from bti.visual import maps
    project = tmp_path / 'demo'
    project.mkdir()
    called = []
    monkeypatch.setattr(maps, 'resolve_project', lambda p, actor: called.append((p, actor)) or {'notes': []})
    app = create_app(projects_root=tmp_path, engine_module=None, media_module=None, output_root=False)
    response = TestClient(app).post('/api/projects/demo/visual/resolve-maps', json={'actor': 'cli:test'})
    assert response.status_code == 200 and called == [(project, 'cli:test')]
    assert any(s.id == 'visual.resolve_maps' and not s.long_job for s in SPECS)
    assert 'visual.resolve_maps' in BUILDERS
