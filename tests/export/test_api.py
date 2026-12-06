import json
import os

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from bti.editor import export_api
from bti.editor.common import ApiError
from bti.export import run
from conftest import approve


@pytest.fixture()
def client(project, patch_run):
    app = FastAPI()
    app.state.projects_root = project.parent

    @app.exception_handler(ApiError)
    async def _e(_, e):
        return JSONResponse({"detail": e.detail, **e.extra}, status_code=e.status)

    app.include_router(export_api.router)
    with TestClient(app) as c:
        yield c


def test_get_before_export(client):
    j = client.get("/api/projects/arnolfini/export").json()
    assert j["state"] == "none" and j["blocked"] is None and j["plan"]["parts"] >= 3 and j["files"] == [] and j["manifest"] is None


def test_blocked_when_not_approved(client, project):
    sb = json.loads((project / "storyboard.json").read_text())
    sb["approvals"] = {"storyboard": None}
    (project / "storyboard.json").write_text(json.dumps(sb))
    j = client.get("/api/projects/arnolfini/export").json()
    assert j["blocked"]["code"] == "not_approved" and j["plan"] is None
    r = client.post("/api/projects/arnolfini/export/start")
    assert r.status_code == 409 and r.json()["code"] == "not_approved"


def test_start_then_everything_is_served(client):
    r = client.post("/api/projects/arnolfini/export/start")
    assert r.status_code == 200 and r.json()["job_id"]
    j = client.get("/api/projects/arnolfini/export").json()
    assert j["state"] == "done"
    assert [f["key"] for f in j["files"]] == ["video", "description", "chapters"]
    assert "Chapters:" in j["description"] and j["manifest"]["report_status"] == "ok"
    url = next(f["url"] for f in j["files"] if f["key"] == "video")
    full = client.get(url)
    assert full.status_code == 200 and full.headers["accept-ranges"] == "bytes" and full.headers["content-type"].startswith("video/mp4")
    body = full.content
    r = client.get(url, headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and r.content == body[:10] and r.headers["content-range"] == "bytes 0-9/%d" % len(body)
    r = client.get(url, headers={"Range": "bytes=-5"})
    assert r.status_code == 206 and r.content == body[-5:]
    r = client.get(url, headers={"Range": "bytes=%d-" % (len(body) - 3)})
    assert r.content == body[-3:]
    assert client.get(url, headers={"Range": "bytes=%d-" % (len(body) + 5)}).status_code == 416
    h = client.head(url)
    assert h.status_code == 200 and int(h.headers["content-length"]) == len(body) and h.content == b""
    assert "attachment" in client.get(url + "?download=1").headers["content-disposition"]


def test_second_start_while_the_manager_says_busy(client, manager):
    manager.running.add(("arnolfini", "export"))
    r = client.post("/api/projects/arnolfini/export/start")
    assert r.status_code == 409 and r.json()["code"] == "busy"


@pytest.mark.parametrize("name", ["a/b", "%2e%2e", "..%2fproject.json", "nope.mp4", ".hidden", "x" * 300, "export.json%00"])
def test_file_names_that_leave_or_do_not_exist_are_404(client, name):
    client.post("/api/projects/arnolfini/export/start")
    assert client.get("/api/projects/arnolfini/export/files/" + name).status_code == 404


def test_symlink_in_the_export_folder_is_not_followed(client, project):
    client.post("/api/projects/arnolfini/export/start")
    link = project / "export" / "evil.txt"
    try:
        os.symlink(project / "project.json", link)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert client.get("/api/projects/arnolfini/export/files/evil.txt").status_code == 404


def test_unknown_or_bad_project(client):
    assert client.get("/api/projects/nope/export").status_code == 404
    assert client.get("/api/projects/..%2f/export").status_code in (404, 422)
    assert client.get("/api/projects/nope/export/files/x.mp4").status_code == 404


@pytest.mark.parametrize("hdr,size,want", [(None, 10, None), ("bytes=0-4", 10, (0, 4)), ("bytes=5-", 10, (5, 9)), ("bytes=-3", 10, (7, 9)), ("bytes=0-99", 10, (0, 9)),
                                           ("bytes=0-1,4-5", 10, None), ("items=1-2", 10, None), ("bytes=-", 10, None), ("bytes=-99", 10, (0, 9))])
def test_parse_range(hdr, size, want):
    assert export_api.parse_range(hdr, size) == want


@pytest.mark.parametrize("hdr,size", [("bytes=10-", 10), ("bytes=5-2", 10), ("bytes=-0", 10), ("bytes=0-0", 0)])
def test_parse_range_unsatisfiable(hdr, size):
    with pytest.raises(export_api.RangeNotSatisfiable):
        export_api.parse_range(hdr, size)


def test_legacy_manifest_hides_subtitles_without_requiring_srt(client, project):
    client.post('/api/projects/arnolfini/export/start')
    path = project / 'export' / 'export.json'
    m = json.loads(path.read_text(encoding='utf-8'))
    m['files']['subtitles'] = 'arnolfini.srt'
    m['report'] += [{'key': 'subtitles', 'status': 'fail'}, {'key': 'cues', 'status': 'fail'}]
    m['report_status'] = 'fail'
    path.write_text(json.dumps(m), encoding='utf-8')
    (project / 'export' / 'arnolfini.srt').write_text('legacy', encoding='utf-8')
    assert client.get('/api/projects/arnolfini/export/files/arnolfini.srt').status_code == 404
    (project / 'export' / 'arnolfini.srt').unlink()
    desc = project / 'export' / 'description.txt'
    desc.write_text('Title\n\nSubtitles available - turn on CC.\n', encoding='utf-8')
    j = client.get('/api/projects/arnolfini/export').json()
    assert j['state'] == 'done'
    assert 'subtitles' not in j['manifest']['files']
    assert not {'subtitles', 'cues'} & {i['key'] for i in j['manifest']['report']}
    assert j['manifest']['report_status'] == 'ok'
    assert 'Subtitles available' not in j['description']
    url = '/api/projects/arnolfini/export/files/description.txt'
    response = client.get(url)
    assert 'Subtitles available' not in response.text
    part = client.get(url, headers={'Range': 'bytes=0-3'})
    assert part.status_code == 206 and part.content == response.content[:4]
    assert desc.read_text(encoding='utf-8').endswith('turn on CC.\n')


def test_readable_legacy_manifest_with_malformed_files_does_not_crash(client, project):
    client.post('/api/projects/arnolfini/export/start')
    path = project / 'export' / 'export.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest['files'] = ['unexpected']
    path.write_text(json.dumps(manifest), encoding='utf-8')
    response = client.get('/api/projects/arnolfini/export')
    assert response.status_code == 200
    assert response.json()['state'] == 'stale'
    assert response.json()['manifest']['files'] == {}


def test_legacy_report_preserves_unrelated_failures(client, project):
    client.post('/api/projects/arnolfini/export/start')
    path = project / 'export' / 'export.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest['report'] = [{'key': 'subtitles', 'status': 'fail'}, {'key': 'video', 'status': 'fail'}]
    path.write_text(json.dumps(manifest), encoding='utf-8')
    result = client.get('/api/projects/arnolfini/export').json()['manifest']
    assert result['report'] == [{'key': 'video', 'status': 'fail'}]
    assert result['report_status'] == 'fail'


def test_visual_export_waits_for_owner_and_acceptance_is_revision_bound(client, project, monkeypatch):
    from bti.editor import state_api
    meta_path = project / 'project.json'
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta['pipeline'] = 'visual'
    meta_path.write_text(json.dumps(meta), encoding='utf-8')
    monkeypatch.setattr(state_api, 'visual_composition_needs', lambda d: [])
    url = '/api/projects/arnolfini/export'
    data = client.get(url).json()['review_leftovers']
    assert data['reason'] == 'not_reviewed'
    refusal = client.post(url + '/start').json()
    assert refusal['code'] == 'review_leftovers_need_owner' and refusal['reason'] == 'not_reviewed'
    assert 'chưa được xem lại' in refusal['detail']
    assert client.post(url + '/accept-leftovers', json={'actor': 'agent:test', 'base_rev': data['revision']}).status_code == 403
    assert client.post(url + '/accept-leftovers', json={'base_rev': data['revision']}).status_code == 200
    accepted = client.get(url).json()['review_leftovers']
    assert accepted['reason'] is None and accepted['reviewed'] is False
    assert client.post(url + '/start').status_code == 200
    sb = json.loads((project / 'storyboard.json').read_text(encoding='utf-8'))
    sb['notes_for_test'] = 'changed'
    (project / 'storyboard.json').write_text(json.dumps(sb), encoding='utf-8')
    assert client.post(url + '/start').json()['code'] == 'review_leftovers_need_owner'


def test_visual_export_page_uses_only_its_own_output(client, project, tmp_path):
    from PIL import Image
    from bti.draft.review import _revision, save_report
    from bti.output import hooks, publish
    from bti.output.paths import folder_key
    from bti.visual import leftovers
    meta_path = project / 'project.json'
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta['pipeline'] = 'visual'
    meta_path.write_text(json.dumps(meta), encoding='utf-8')
    run = project / 'cache' / 'visual_review' / 'run1'
    (run / '0').mkdir(parents=True)
    Image.new('RGB', (1280, 392), 'red').save(run / '0' / 'sheet-001.jpg')
    (run / '0' / 'shots.json').write_text(json.dumps([{'id': 's1', 'moment': 'm1', 'words': 'hello',
        'frames': [{'number': 1, 'moment': 'm1', 'time': 12, 'sheet': 'sheet-001.jpg'}]}]), encoding='utf-8')
    finding = {'shot': 's1', 'code': 'text_wrong', 'detail': 'dark', 'first_round': 1, 'row': {'moment': 'm1'}}
    report = {'revision': _revision(project), 'review_kind': 'visual', 'run_id': 'run1', 'warnings': [],
              'standing': [finding], 'cannot_fix': []}
    save_report(project, report)
    output = tmp_path / 'output'
    folder = output / folder_key(meta, project.name)
    leftovers.publish(report, run, folder)
    state = folder / 'state.json'
    state.write_text(json.dumps({'schema': publish.SCHEMA, 'project': project.name}), encoding='utf-8')
    hooks.register(project.parent, output)
    try:
        review = client.get('/api/projects/arnolfini/export').json()['review_leftovers']
        assert review['reason'] == 'leftovers' and len(review['items']) == 1
        still_url = review['items'][0]['still_url']
        assert client.get(still_url).headers['content-type'].startswith('image/jpeg')
        # The other project may be a copy with the very same revision and review ID.
        state.write_text(json.dumps({'schema': publish.SCHEMA, 'project': 'other-project'}), encoding='utf-8')
        leftovers.publish({**report, 'standing': [{**finding, 'detail': 'different project'}]}, run, folder)
        review = client.get('/api/projects/arnolfini/export').json()['review_leftovers']
        assert review['output_folder_owner'] == 'other-project'
        item, = review['items']
        assert (item['shot'], item['moment'], item['time'], item['code'], item['detail']) == ('s1', 'm1', '0:12', 'text_wrong', 'dark')
        assert 'still_url' not in item
        assert client.get(still_url).status_code == 404
    finally:
        hooks.register(project.parent, None)


def test_agent_accepts_leftovers_only_when_allowed_and_records_actor(client, project, monkeypatch):
    from bti import auto
    from bti.editor import state_api
    from bti.ops.log import ChangeLog
    meta_path = project / 'project.json'
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta['pipeline'] = 'visual'
    meta_path.write_text(json.dumps(meta), encoding='utf-8')
    monkeypatch.setattr(state_api, 'visual_composition_needs', lambda d: [])
    url = '/api/projects/arnolfini/export'
    rev = client.get(url).json()['review_leftovers']['revision']
    body = {'actor': 'agent:test', 'base_rev': rev}
    assert client.post(url + '/accept-leftovers', json=body).status_code == 403
    current = auto.view(project)
    enabled = auto.update(project, {'enabled': True}, current['rev'])
    assert client.post(url + '/start', json={'actor': 'agent:test'}).json()['code'] == 'review_leftovers_need_owner'
    assert client.post(url + '/accept-leftovers', json=body).status_code == 403
    assert client.post(url + '/accept-leftovers', json={**body, 'actor': 'agent:auto'}).status_code == 403
    auto.update(project, {'gates': {'leftovers': True}}, enabled['rev'])
    assert client.post(url + '/accept-leftovers', json=body).status_code == 200
    acceptance = client.get(url).json()['review_leftovers']['acceptance']
    assert acceptance['by'] == 'agent:test' and acceptance['stands']
    entry = ChangeLog(project).records('leftovers')[-1]
    assert entry['actor'] == 'agent:test' and entry['items_count'] == 0


def test_active_run_accepts_default_leftovers_until_the_owner_switches_it_off(client, project, monkeypatch):
    from types import SimpleNamespace
    from bti.draft.review import _revision, save_report
    from bti.editor.auto_api import make_router

    client.app.include_router(make_router(pdir=lambda pid: project.parent / pid))
    meta_path = project / 'project.json'
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta_path.write_text(json.dumps({**meta, 'pipeline': 'visual'}), encoding='utf-8')
    rev = _revision(project)
    save_report(project, {'revision': rev, 'review_kind': 'visual', 'run_id': 'run1', 'warnings': [],
                          'standing': [{'shot': 's1', 'moment': 'm1', 'code': 'text_wrong', 'detail': 'wrong'}]})
    monkeypatch.setattr(client.app.state, 'longjob_manager', SimpleNamespace(active=lambda pid, kind: {'id': 'run'}),
                        raising=False)
    auto_url = '/api/projects/arnolfini/auto'
    rev_auto = client.get(auto_url).json()['rev']
    enabled = client.put(auto_url, json={'base_rev': rev_auto, 'enabled': True}).json()
    url = '/api/projects/arnolfini/export'
    body = {'actor': 'agent:auto', 'base_rev': rev}
    accepted = client.post(url + '/accept-leftovers', json=body)
    assert accepted.status_code == 200 and accepted.json()['by'] == 'agent:auto'
    assert accepted.json()['leftovers'] == client.get(url).json()['review_leftovers']['items']
    off = client.put(auto_url, json={'base_rev': enabled['rev'], 'gates': {'leftovers': False}})
    assert off.status_code == 200 and off.json()['gates']['leftovers'] is False
    assert client.post(url + '/accept-leftovers', json=body).status_code == 403
