import json

from fastapi.testclient import TestClient

from bti.editor.app import create_app
from bti.library import config as libcfg


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _make_client(tmp_path, output_root=False):
    projects_root = tmp_path / "projects"
    projects_root.mkdir(parents=True, exist_ok=True)
    app = create_app(
        projects_root=projects_root,
        engine_module=None,
        media_module=None,
        output_root=output_root,
    )
    return TestClient(app), projects_root


def test_queue_unconfigured_when_file_missing(tmp_path, monkeypatch):
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    monkeypatch.setattr(libcfg, "LIB_DIR", lib_dir)

    client, _ = _make_client(tmp_path)
    with client:
        r = client.get("/api/library/queue")
    assert r.status_code == 200
    assert r.json() == {"configured": False, "items": [], "counts": {}}


def test_queue_live_enrichment_and_counts(tmp_path, monkeypatch):
    lib_dir = tmp_path / "library"
    output_root = tmp_path / "output"
    monkeypatch.setattr(libcfg, "LIB_DIR", lib_dir)

    # Synthetic catalogue with an alias and a work entry for thumbnail lookup.
    _write_json(
        lib_dir / "artworks.json",
        {
            "alpha-painting": {
                "title": "Alpha Painting",
                "artist": "Painter A",
                "year": "1600",
                "works": ["hodge_aid/001"],
                "aliases": ["alpha-old-key"],
            },
            "beta-painting": {
                "title": "Beta Painting",
                "artist": "Painter B",
                "year": "1700",
                "works": ["millington_muse/002"],
            },
        },
    )
    _write_json(
        lib_dir / "books" / "hodge_aid" / "works.json",
        [{"id": "hodge_aid/001", "n": 1, "title": "Alpha Painting", "pdf_pages": [12, 15]}],
    )

    # Synthetic queue covering done (via output/index.json), done (via rendered project),
    # in_progress (via project alias), priority, rest, new_books, and excluded.
    _write_json(
        lib_dir / "painting_queue.json",
        {
            "schema": "bti.painting_queue/1",
            "generated_at": "2026-12-26T00:00:00Z",
            "items": [
                {
                    "title": "Alpha Painting",
                    "artist": "Painter A",
                    "year": "1600",
                    "key": "alpha-old-key",
                    "group": "queue",
                    "status": "queued",
                    "queue": 1,
                    "file": "Alpha.jpg",
                },
                {
                    "title": "Beta Painting",
                    "artist": "Painter B",
                    "year": "1700",
                    "key": "beta-painting",
                    "group": "new_books",
                    "status": "new_book",
                    "new_book": True,
                },
                {
                    "title": "Gamma Painting",
                    "artist": "Painter C",
                    "year": "1800",
                    "key": "gamma-painting",
                    "group": "queue",
                    "status": "queued",
                    "queue": 30,
                },
                {
                    "title": "Delta Painting",
                    "artist": "Painter D",
                    "year": "1850",
                    "key": "delta-painting",
                    "group": "active",
                    "status": "active",
                },
                {
                    "title": "Epsilon Painting",
                    "artist": "Painter E",
                    "year": "1900",
                    "key": "epsilon-painting",
                    "group": "excluded",
                    "status": "skip",
                },
            ],
        },
    )

    client, projects_root = _make_client(tmp_path, output_root=output_root)

    # Project linked to alpha via alias key (stage: script -> in_progress).
    _write_json(projects_root / "alpha-wip" / "project.json", {"id": "alpha-wip", "artwork_key": "alpha-old-key"})
    (projects_root / "alpha-wip" / "script.md").write_text("draft", encoding="utf-8")

    # Project linked to beta (stage: rendered via mp4 -> done).
    _write_json(projects_root / "beta-done" / "project.json", {"id": "beta-done", "artwork_key": "beta-painting"})
    _write_json(projects_root / "beta-done" / "storyboard.json", {"version": 1, "items": []})
    (projects_root / "beta-done" / "final.mp4").write_bytes(b"mp4")

    # Project linked to gamma via artwork_key (stage: selected -> in_progress).
    _write_json(projects_root / "gamma-proj" / "project.json", {"id": "gamma-proj", "artwork_key": "gamma-painting"})

    # output/index.json marks alpha as done with video metadata.
    _write_json(
        output_root / "index.json",
        {
            "schema": "bti.output.index/1",
            "folders": [
                {
                    "key": "alpha-painting",
                    "status": "done",
                    "step": "export",
                    "last_run": "2026-12-26T10:00:00Z",
                    "length_seconds": 1800,
                    "video": True,
                }
            ],
        },
    )

    with client:
        r = client.get("/api/library/queue")
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is True
    assert body["generated_at"] == "2026-12-26T00:00:00Z"

    by_key = {it["key"]: it for it in body["items"]}

    alpha = by_key["alpha-old-key"]
    assert alpha["raw_status"] == "queued"
    assert alpha["effective_status"] == "done"
    assert alpha["in_library"] is True
    assert alpha["thumb_url"] == "/api/library/works/hodge_aid/001/page/12.jpg?w=240"
    assert alpha["commons_file"] == "Alpha.jpg"
    assert alpha["latest_project"] == {"id": "alpha-wip", "stage": "script"}
    assert alpha["output"] == {
        "status": "done",
        "step": "export",
        "last_run": "2026-12-26T10:00:00Z",
        "length_seconds": 1800,
        "video": True,
    }

    beta = by_key["beta-painting"]
    assert beta["effective_status"] == "done"
    assert beta["in_library"] is True
    assert beta["latest_project"] == {"id": "beta-done", "stage": "rendered"}
    assert beta["output"] is None

    gamma = by_key["gamma-painting"]
    assert gamma["effective_status"] == "in_progress"
    assert gamma["in_library"] is False
    assert gamma["thumb_url"] is None
    assert gamma["latest_project"] == {"id": "gamma-proj", "stage": "selected"}

    delta = by_key["delta-painting"]
    assert delta["effective_status"] == "unstarted"
    assert delta["projects"] == []
    assert delta["latest_project"] is None

    epsilon = by_key["epsilon-painting"]
    assert epsilon["effective_status"] == "excluded"

    assert body["counts"] == {
        "total": 5,
        "done": 2,
        "in_progress": 1,
        "unstarted": 1,
        "excluded": 1,
        "active_or_done": 4,
        "priority": 1,
        "rest": 1,
        "new_books": 1,
    }
