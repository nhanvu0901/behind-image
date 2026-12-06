"""Thumbnail readiness follows the narration and the completed export."""

from bti.export import run
from bti.thumbnail import job
from state_helpers import action, build, make_book_project


def test_thumbnail_actions_follow_narration_and_export(client, monkeypatch, tmp_path):
    make_book_project(client.root)
    pid = build("exported", client, monkeypatch)
    path = f"/api/projects/{pid}/state"
    monkeypatch.setattr(job, "TEMPLATE", tmp_path / "absent.md")
    st = client.get(path).json()
    assert action(st, "thumbnail.caption")["cost"]["kind"] == "model"
    assert "thumbnail_template" in action(st, "thumbnail.caption")["needs"]
    assert action(st, "thumbnail.set_caption")["fill"] == ["text"]
    assert "thumbnail.make" not in {a["id"] for a in st["next_actions"]}

    monkeypatch.setattr(run, "read_manifest", lambda *_: {"schema": run.SCHEMA})
    st = client.get(path).json()
    assert action(st, "thumbnail.make")["ready"]
    assert action(st, "thumbnail.make")["cost"]["kind"] == "machine_time"
