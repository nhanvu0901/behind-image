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

    # Synthetic catalogue with an alias, a book work (MUST NOT become thumb_url), and a research painting.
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
            "zeta-research": {
                "title": "Zeta Painting",
                "artist": "Painter Z",
                "year": "1650",
                "works": ["hodge_aid/003"],
                "research": "res-zeta-123",
            },
        },
    )
    _write_json(
        lib_dir / "books" / "hodge_aid" / "works.json",
        [
            {"id": "hodge_aid/001", "n": 1, "title": "Alpha Painting", "pdf_pages": [12, 15]},
            {"id": "hodge_aid/003", "n": 3, "title": "Zeta Painting", "pdf_pages": [22, 25]},
        ],
    )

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
                    "image_url": "https://upload.wikimedia.org/alpha-full.jpg",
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
                {
                    "title": "Zeta Painting",
                    "artist": "Painter Z",
                    "year": "1650",
                    "key": "zeta-research",
                    "group": "queue",
                    "status": "queued",
                    "queue": 7,
                },
            ],
        },
    )

    client, projects_root = _make_client(tmp_path, output_root=output_root)

    # Project linked to alpha via alias key (stage: script -> in_progress) with NO picks.json main_asset yet.
    _write_json(projects_root / "alpha-wip" / "project.json", {"id": "alpha-wip", "artwork_key": "alpha-old-key"})
    (projects_root / "alpha-wip" / "script.md").write_text("draft", encoding="utf-8")

    # Project linked to beta (stage: rendered via mp4 -> done) WITH a valid main_asset image file.
    _write_json(projects_root / "beta-done" / "project.json", {"id": "beta-done", "artwork_key": "beta-painting"})
    _write_json(projects_root / "beta-done" / "storyboard.json", {"version": 1, "items": []})
    (projects_root / "beta-done" / "final.mp4").write_bytes(b"mp4")
    beta_img = projects_root / "beta-done" / "assets" / "beta main.jpg"
    beta_img.parent.mkdir(parents=True, exist_ok=True)
    beta_img.write_bytes(b"jpeg")
    _write_json(
        projects_root / "beta-done" / "picks.json",
        {"main_asset": "main_painting", "assets": {"main_painting": {"file": "assets/beta main.jpg"}}},
    )

    # Project linked to gamma (stage: selected -> in_progress) with a missing main_asset file and traversal attempt.
    _write_json(projects_root / "gamma-proj" / "project.json", {"id": "gamma-proj", "artwork_key": "gamma-painting"})
    _write_json(
        projects_root / "gamma-proj" / "picks.json",
        {"main_asset": "bad", "assets": {"bad": {"file": "../alpha-wip/script.md"}}},
    )

    # Older project linked to alpha WITH a valid main_asset; should still be selected over alpha-wip that lacks one.
    _write_json(projects_root / "alpha-old" / "project.json", {"id": "alpha-old", "artwork_key": "alpha-painting"})
    alpha_img = projects_root / "alpha-old" / "assets" / "main.jpg"
    alpha_img.parent.mkdir(parents=True, exist_ok=True)
    alpha_img.write_bytes(b"jpeg")
    _write_json(
        projects_root / "alpha-old" / "picks.json",
        {"main_asset": "hero", "assets": {"hero": {"file": "assets/main.jpg"}}},
    )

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

    # Global invariant: NEVER return a scanned book page as thumb_url or full_thumb_url.
    for item in body["items"]:
        for field in ("thumb_url", "full_thumb_url"):
            val = item.get(field)
            assert not (isinstance(val, str) and "/api/library/works/" in val and "/page/" in val)

    by_key = {it["key"]: it for it in body["items"]}

    alpha = by_key["alpha-old-key"]
    assert alpha["raw_status"] == "queued"
    assert alpha["effective_status"] == "done"
    assert alpha["in_library"] is True
    assert alpha["thumb_url"] == "/api/projects/alpha-old/files/assets/main.jpg?w=900"
    assert alpha["full_thumb_url"] == "/api/projects/alpha-old/files/assets/main.jpg"
    assert alpha["commons_file"] == "Alpha.jpg"
    assert alpha["image_url"] == "https://upload.wikimedia.org/alpha-full.jpg"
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
    assert beta["thumb_url"] == "/api/projects/beta-done/files/assets/beta%20main.jpg?w=900"
    assert beta["full_thumb_url"] == "/api/projects/beta-done/files/assets/beta%20main.jpg"
    assert beta["image_url"] == ""
    assert beta["latest_project"] == {"id": "beta-done", "stage": "rendered"}
    assert beta["output"] is None

    gamma = by_key["gamma-painting"]
    assert gamma["effective_status"] == "in_progress"
    assert gamma["in_library"] is False
    assert gamma["thumb_url"] is None
    assert gamma["full_thumb_url"] is None
    assert gamma["latest_project"] == {"id": "gamma-proj", "stage": "selected"}

    delta = by_key["delta-painting"]
    assert delta["effective_status"] == "unstarted"
    assert delta["projects"] == []
    assert delta["latest_project"] is None
    assert delta["thumb_url"] is None
    assert delta["full_thumb_url"] is None

    epsilon = by_key["epsilon-painting"]
    assert epsilon["effective_status"] == "excluded"

    zeta = by_key["zeta-research"]
    assert zeta["in_library"] is True
    assert zeta["thumb_url"] == "/api/library/research/res-zeta-123/picture?w=480"
    assert zeta["full_thumb_url"] == "/api/library/research/res-zeta-123/picture?w=960"

    assert body["counts"] == {
        "total": 6,
        "done": 2,
        "in_progress": 1,
        "unstarted": 2,
        "excluded": 1,
        "active_or_done": 4,
        "priority": 2,
        "rest": 1,
        "new_books": 1,
    }


def test_queue_never_falls_back_to_book_page_when_no_project_or_research(tmp_path, monkeypatch):
    lib_dir = tmp_path / "library"
    monkeypatch.setattr(libcfg, "LIB_DIR", lib_dir)

    _write_json(
        lib_dir / "artworks.json",
        {
            "only-book": {
                "title": "Only In Book",
                "artist": "Painter X",
                "year": "1550",
                "works": ["hodge_aid/010"],
            }
        },
    )
    _write_json(
        lib_dir / "books" / "hodge_aid" / "works.json",
        [{"id": "hodge_aid/010", "n": 10, "title": "Only In Book", "pdf_pages": [50, 54]}],
    )
    _write_json(
        lib_dir / "painting_queue.json",
        {
            "schema": "bti.painting_queue/1",
            "generated_at": "2026-12-26T00:00:00Z",
            "items": [{"title": "Only In Book", "artist": "Painter X", "key": "only-book", "group": "queue", "queue": 9}],
        },
    )

    client, _ = _make_client(tmp_path)
    with client:
        r = client.get("/api/library/queue")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["thumb_url"] is None
    assert item["full_thumb_url"] is None
    assert item["commons_file"] == ""
    assert item["image_url"] == ""
