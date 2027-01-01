"""Stage 2 tests for `bti.short/2` HTTP API, state_api conditional visibility, spend policy, and removed paid route."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from conftest import setup_fresh_published_export
from fastapi.testclient import TestClient

from bti import auto as auto_mod
from bti.editor.app import create_app
from bti.output.paths import SHORT_VIDEO, folder_of
from bti.shorts import plan as short_plan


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


def test_short_visible_with_published_export_and_paid_route_removed(short_project: Path, tmp_path: Path, hunters_v2_a: dict, monkeypatch):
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
        assert "short.generate_final" not in by_id

        # GET /export/short returns clean silent_story status
        sh = client.get("/api/projects/hunters-v5/export/short").json()
        assert sh["state"] == "none" and sh["published"] is True
        assert sh["provider"] == "silent" and sh["format"] == "silent_story"

        # Paid generate-final route is gone
        removed = client.post("/api/projects/hunters-v5/export/short/generate-final", json={"confirm_paid": True})
        assert removed.status_code in (404, 405)

        # Supplied v2 plan accepted and repeated POST reuses completed Short
        called = []

        def fake_start(d, mgr, **kw):
            called.append(kw)
            sdir = d / "short"
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / SHORT_VIDEO).write_bytes(b"MP4_V2_BYTES")
            (sdir / "short.txt").write_text("TITLE\nWhere?\n", encoding="utf-8")
            (folder_of(out_root, "bruegel-hunters") / SHORT_VIDEO).write_bytes(b"MP4_V2_BYTES")
            (sdir / "status.json").write_text(
                json.dumps({
                    "schema": "bti.short.status/1",
                    "format": "silent_story",
                    "provider": "silent",
                    "state": "done",
                    "source_rev": rev,
                    "title": hunters_v2_a["title"],
                    "cards": 11,
                }),
                encoding="utf-8",
            )
            return {"state": "done", "reused": True, "video": SHORT_VIDEO, "text": "short.txt"}

        monkeypatch.setattr("bti.shorts.job.start_short", fake_start)
        r = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short", "force": False, "plan": hunters_v2_a})
        assert r.status_code == 200 and r.json()["state"] == "done" and r.json()["reused"] is True
        assert called[0]["plan"] is not None and called[0]["force"] is False

        # force=True passes through cleanly
        r_force = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short", "force": True, "plan": hunters_v2_a})
        assert r_force.status_code == 200
        assert called[1]["force"] is True

        # Video (full + range + HEAD) and text routes work
        hv = client.head("/api/projects/hunters-v5/export/short/video")
        assert hv.status_code == 200
        rv = client.get("/api/projects/hunters-v5/export/short/video", headers={"Range": "bytes=0-3"})
        assert rv.status_code == 206 and rv.content == b"MP4_"
        rt = client.get("/api/projects/hunters-v5/export/short/text")
        assert rt.status_code == 200 and "TITLE" in rt.text

        # Once current v2 Short exists, short.generate hides from next_actions
        st2 = client.get("/api/projects/hunters-v5/state").json()
        assert "short.generate" not in {a["id"] for a in st2["next_actions"]}
        assert st2["short"]["state"] == "done"
        assert st2["short"]["format"] == "silent_story"


def test_short_generate_enforces_machine_and_model_spend(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    root = tmp_path / "projects"
    out_root = tmp_path / "output"
    root.mkdir()
    out_root.mkdir()
    pdir = _copy_project(short_project, root)
    _publish_export(pdir, out_root)

    # Save valid v2 plan on disk
    norm, frames = short_plan.validate_plan(hunters_v2_a, pdir=pdir)
    compiled, _tl = short_plan.compile_timeline(norm, frames)
    short_plan.save_plan(pdir, compiled)

    # Disallow machine_time spending -> 403 even with saved plan
    auto_doc = auto_mod.default_doc()
    auto_doc["enabled"] = True
    auto_doc["spend"] = {"model": True, "machine_time": False, "paid": False}
    (pdir / "auto.json").write_text(json.dumps(auto_doc), encoding="utf-8")

    app = create_app(projects_root=root, output_root=out_root, engine_module=None, media_module=None)
    with TestClient(app) as client:
        r = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short"})
        assert r.status_code == 403 and r.json()["code"] == "spend_needs_human"

        # Allow machine_time, disallow model -> force=True without supplied plan requires model spend!
        auto_doc["spend"] = {"model": False, "machine_time": True, "paid": False}
        (pdir / "auto.json").write_text(json.dumps(auto_doc), encoding="utf-8")
        r_force = client.post("/api/projects/hunters-v5/export/short/generate", json={"actor": "cli:short", "force": True})
        assert r_force.status_code == 403 and r_force.json()["code"] == "spend_needs_human"
