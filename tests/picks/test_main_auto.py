"""Automatic main painting selection through the real picks and long-job routes."""
import json

from fastapi.testclient import TestClient

from bti.editor.app import create_app
from bti.longjob import manager
from bti.media import api
from bti.picks import doc
from bti.ops.log import ChangeLog


def card(filename, width, height, *, author="A. Painter", **extra):
    return {"source": "commons", "source_id": f"File:{filename}.jpg", "title": "The Test Painting",
            "author": author, "kind": "image", "width": width, "height": height, **extra}


def setup(root, proj, monkeypatch, commons, leads=()):
    class Commons:
        def search(self, query, limit):
            assert "Test Painting" in query and "Painter" in query
            return commons

    class Wikipedia:
        def search_leads(self, query):
            return leads

    monkeypatch.setitem(api._SOURCES, "commons", Commons())
    monkeypatch.setitem(api._SOURCES, "wikipedia", Wikipedia())
    return TestClient(create_app(projects_root=root, engine_module=None, media_module=None))


def start(client, proj):
    response = client.post(f"/api/projects/{proj.name}/picks/main-auto", json={"actor": "cli:test"})
    assert response.status_code == 200, response.text
    return manager.wait(response.json()["job_id"], timeout=5)


def test_main_auto_imports_whole_work_and_logs_one_batch(root, proj, monkeypatch):
    dossier = proj / "source/dossier.json"
    data = json.loads(dossier.read_text())
    data["identity"]["dimensions"] = {"width": 80, "height": 100}
    dossier.write_text(json.dumps(data))
    best = card("A. Painter - The Test Painting", 3200, 4000, page_title="The Test Painting")
    client = setup(root, proj, monkeypatch, [
        card("The Test Painting (detail)", 8000, 10000),
        card("The Test Painting - panel 2", 7200, 9000),
        card("Copy after A. Painter - The Test Painting", 6400, 8000),
        card("The Test Painting - Other frame", 7000, 4000),
        card("B. Artist - The Test Painting", 6400, 8000, author="B. Artist"),
        card("The Test Painting", 2400, 3000),
    ], [best])

    def download(pdir, source, source_id, *, require_root):
        assert (source, source_id, require_root) == ("commons", best["source_id"], True)
        path = pdir / "media" / "main.jpg"
        path.parent.mkdir(exist_ok=True)
        path.touch()
        return {"asset_key": "MAIN", "asset": {"kind": "image", "file": "media/main.jpg",
                 "width": 3200, "height": 4000, "credit": {"source": "commons", "licence": "PD"}}}

    monkeypatch.setattr(api, "import_candidate", download)
    job = start(client, proj)
    assert job["state"] == "done", job
    picks = doc.load(proj)
    assert picks["main_asset"] == "MAIN"
    assert picks["assets"]["MAIN"]["credit"]["licence"] == "PD"
    assert picks["assets"]["MAIN"]["whole_check"] == "whole_unverified"
    assert any(issue["code"] == "whole_unverified" for issue in client.get(f"/api/projects/{proj.name}/state").json()["problems"])
    batch, = ChangeLog(proj).records("picks")
    assert batch["actor"] == "cli:test"
    assert best["source_id"] in batch["note"] and "3200 × 4000" in batch["note"]


def test_main_auto_refuses_without_importing(root, proj, monkeypatch):
    client = setup(root, proj, monkeypatch, [card("The Test Painting (cropped)", 8000, 10000)])
    monkeypatch.setattr(api, "import_candidate", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected import")))
    job = start(client, proj)
    assert (job["state"], job["error_code"], job["retry"]) == ("error", "main_asset_not_found", "after_fix")
    assert "choose the main painting on the page" in job["fix"].lower()
    assert doc.load(proj) is None and ChangeLog(proj).records() == []
