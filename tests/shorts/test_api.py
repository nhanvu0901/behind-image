"""Stage 2 tests for Short HTTP API, state_api conditional visibility, spend policy, and paid confirmation."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from bti import auto as auto_mod
from bti.editor.app import create_app
from bti.output import fsutil
from bti.output.paths import FINAL_VIDEO, SHORT_VIDEO, STATE_FILE, folder_of
from bti.shorts import publish as short_publish


def _copy_project(src: Path, dst_root: Path, pid: str = "hunters-v5") -> Path:
    dst = dst_root / pid
    shutil.copytree(src, dst)
    (dst / "project.json").write_text(
        json.dumps({"id": pid, "title": "The Hunters in the Snow", "artist": "Bruegel", "year": "1565", "artwork_key": "bruegel-hunters", "created": "2027-01-01T10:00:00+0000"}),
        encoding="utf-8",
    )
    auto_doc = auto_mod.default_doc()
    auto_doc["enabled"] = True
    auto_doc["spend"] = {"model": True, "machine_time": True, "paid": False}
    (dst / "auto.json").write_text(json.dumps(auto_doc), encoding="utf-8")
    return dst


from conftest import setup_fresh_published_export


def _publish_export(pdir: Path, out_root: Path) -> str:
    _folder, rev, _final = setup_fresh_published_export(pdir, out_root, key="bruegel-hunters", short_requested=False)
    return rev


def test_short_actions_and_key_hidden_without_published_export(short_project: Path, tmp_path: Path):
    root = tmp_path / "projects"
    root.mkdir()
    _copy_project(short_project, root)

    app = create_app(projects_root=root, output_root=False, engine_module=None, media_module=None)
    with TestClient(app) as client:
        st = client.get("/api/projects/hunters-v5/state").json()
        assert "short" not in st
        ids = {a["id"] for a in st["next_actions"]}
        assert "short.generate" not in ids
        assert "short.generate_final" not in ids


def test_short_visible_with_published_export_and_never_advances(short_project: Path, tmp_path: Path, option_a: dict, monkeypatch):
    root = tmp_path / "projects"
    out_root = tmp_path / "output"
    root.mkdir()
    out_root.mkdir()
    pdir = _copy_project(short_project, root)
    rev = _publish_export(pdir, out_root)

    app = create_app(projects_root=root, output_root=out_root, engine_module=None, media_module=None)
    with TestClient(app) as client:
        st = client.get("/api/projects/hunters-v5/state").json()
        assert "short" in st
        by_id = {a["id"]: a for a in st["next_actions"]}
        assert "short.generate" in by_id
        assert by_id["short.generate"]["advances"] is False
        assert by_id["short.generate_final"]["auto_ok"] is False
        assert by_id["short.generate_final"]["advances"] is False

        # GET /export/short returns clean status
        sh = client.get("/api/projects/hunters-v5/export/short").json()
        assert sh["state"] == "none" and sh["published"] is True

        # CLI cannot switch provider to azure_omni_vc on /generate
        bad_prov = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short", "provider": "azure_omni_vc"})
        assert bad_prov.status_code == 403 and bad_prov.json()["code"] == "spend_needs_human"

        # Paid endpoint rejects CLI/agent actors
        paid_cli = client.post("/api/projects/hunters-v5/export/short/generate-final", json={"actor": "cli:short", "confirm_paid": True})
        assert paid_cli.status_code == 403 and paid_cli.json()["code"] == "spend_needs_human"

        # Paid endpoint requires confirm_paid: true even for human
        paid_unconfirmed = client.post("/api/projects/hunters-v5/export/short/generate-final", json={"confirm_paid": False})
        assert paid_unconfirmed.status_code == 422 and paid_unconfirmed.json()["code"] == "confirm_required"

        # Supplied Option A plan accepted and repeated POST reuses completed Short
        called = []

        def fake_start(d, mgr, **kw):
            called.append(kw)
            sdir = d / "short"
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / SHORT_VIDEO).write_bytes(b"MP4")
            (folder_of(out_root, "bruegel-hunters") / SHORT_VIDEO).write_bytes(b"MP4")
            (sdir / "status.json").write_text(json.dumps({"schema": "bti.short.status/1", "state": "done", "source_rev": rev}), encoding="utf-8")
            return {"state": "done", "reused": True, "video": SHORT_VIDEO, "text": "short.txt"}

        monkeypatch.setattr("bti.shorts.job.start_short", fake_start)
        r = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short", "force": False, "plan": option_a})
        assert r.status_code == 200 and r.json()["state"] == "done" and r.json()["reused"] is True
        assert called[0]["plan"] is not None and called[0]["paid"] is False

        # Once current Short exists, short.generate hides from next_actions
        st2 = client.get("/api/projects/hunters-v5/state").json()
        assert "short.generate" not in {a["id"] for a in st2["next_actions"]}
        assert st2["short"]["state"] == "done"


def test_short_generate_enforces_spend_policy(short_project: Path, tmp_path: Path):
    root = tmp_path / "projects"
    out_root = tmp_path / "output"
    root.mkdir()
    out_root.mkdir()
    pdir = _copy_project(short_project, root)
    _publish_export(pdir, out_root)

    # Disallow machine_time spending
    auto_doc = auto_mod.default_doc()
    auto_doc["enabled"] = True
    auto_doc["spend"] = {"model": True, "machine_time": False, "paid": False}
    (pdir / "auto.json").write_text(json.dumps(auto_doc), encoding="utf-8")

    app = create_app(projects_root=root, output_root=out_root, engine_module=None, media_module=None)
    with TestClient(app) as client:
        r = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short"})
        assert r.status_code == 403 and r.json()["code"] == "spend_needs_human"
