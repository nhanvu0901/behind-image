"""worker srcrefresh: `sources.refresh` takes a project's book text from the library again (bti/library/refresh.py, bti/script/sources.py,
bti/editor/sources_api.py). Everything runs on a small library made in the test's own folder (two scan books, so no PDF is read) and on a project made
from it with `create_project`: the real library is never read or written here."""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "script"))

from bti.library import config, projects, refresh as R  # noqa: E402
from bti.script import endcard as EC, sources as srcmod, store  # noqa: E402
from bti.script.brief import build_brief  # noqa: E402
from script_helpers import make_narration, make_outline  # noqa: E402

KEY = "painter-the-test-portrait"
PAGES = {("hodge_aid", 3): [5, 6], ("hagen_wgps", 7): [20, 21]}
FIRST = "# THE TEST PORTRAIT\n\nThe mirror on the back wall shows two visitors.\n\nA single candle burns.\n"
SECOND = "## THE DOG\n\nThe small dog stands for faithfulness.\n"
MOCK_CHOICES = {"default": "gem", "agents": [{"id": "gem", "label": "Gemini giả", "model": "mock"}],
                "steps": {"script": ["script.outline", "script.narration", "script.title"], "ending_card": ["ending_card"]}}


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    """The test's own library: two works of one painting, in two scan books, with clean text pages."""
    root = tmp_path / "library"
    monkeypatch.setattr(config, "LIB_DIR", root)
    for (bid, n), pages in PAGES.items():
        (root / "books" / bid).mkdir(parents=True)
        (root / "books" / bid / "works.json").write_text(json.dumps([{"id": f"{bid}/{n:03d}", "n": n, "title": "The Test Portrait", "artist": "A. Painter",
                                                                         "year": "1434", "year_num": 1434, "pdf_pages": pages, "artwork_key": KEY}]), encoding="utf-8")
        (root / "clean_text" / bid).mkdir(parents=True)
        page(root, bid, pages[0], FIRST)
        page(root, bid, pages[1], SECOND)
    (root / "artworks.json").write_text(json.dumps({KEY: {"title": "The Test Portrait", "artist": "A. Painter", "year": "1434",
                                                          "works": [f"{b}/{n:03d}" for b, n in PAGES]}}), encoding="utf-8")
    monkeypatch.setenv(EC.ENV_DIR, str(tmp_path / "cards"))
    return root


def page(root: Path, bid: str, n: int, text: str) -> None:
    (root / "clean_text" / bid / f"page_{n:04d}.txt").write_text(text, encoding="utf-8")


@pytest.fixture()
def proj(lib, tmp_path):
    projects.create_project(None, "t1", tmp_path / "projects", artwork_key=KEY)
    return tmp_path / "projects" / "t1"


def correct(lib):
    """A correction of the library's text: one paragraph of the first page of Hodge."""
    page(lib, "hodge_aid", 5, FIRST.replace("two visitors.", "two visitors in the doorway."))


def snapshot(d: Path) -> dict:
    """Every file of the project outside source/, history/, changes/ and script/sources_refresh.json, with its bytes."""
    out = {}
    for f in d.rglob("*"):
        rel = f.relative_to(d).as_posix()
        if f.is_file() and not rel.startswith(("source/", "history/", "changes/")) and rel != "script/sources_refresh.json":
            out[rel] = f.read_bytes()
    return out


def other_documents(d: Path) -> None:
    """The documents that must not change: picks, regions, voice, storyboard."""
    (d / "picks.json").write_text(json.dumps({"main_asset": "MAIN", "assets": {"MAIN": {"regions": {"mirror": [1, 2, 3, 4]}}}}), encoding="utf-8")
    (d / "storyboard.json").write_text(json.dumps({"shots": [{"id": "s1"}]}), encoding="utf-8")
    (d / "voice").mkdir(exist_ok=True)
    (d / "voice" / "voice.json").write_text(json.dumps({"narration_hash": "abc"}), encoding="utf-8")
    (d / "timing.json").write_text(json.dumps({"words": []}), encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------------- the refresh itself
def test_the_same_text_writes_nothing(proj):
    before = {f.name: f.read_bytes() for f in (proj / "source").iterdir()}
    r = R.refresh_sources(proj)
    assert r["changed"] is False and r["text_changed"] is False and r["batch"] is None and r["history"] is None
    assert {f.name: f.read_bytes() for f in (proj / "source").iterdir()} == before
    assert not (proj / "history").exists() and not (proj / "changes").exists() and srcmod.read(proj) is None
    assert not (proj / R.BUILD_DIR).exists() and not (proj / R.NEW_DIR).exists()


def test_a_corrected_text_reaches_the_project_and_nothing_else_changes(lib, proj):
    other_documents(proj)
    store.save_outline(proj, make_outline())
    keep = snapshot(proj)
    pj = (proj / "project.json").read_bytes()
    old_text = (proj / "source" / "hodge_aid_003.txt").read_text(encoding="utf-8")
    correct(lib)
    r = R.refresh_sources(proj, actor="cli:test")
    assert r["changed"] and r["text_changed"] and r["files"] == {"changed": ["dossier.json", "hodge_aid_003.txt"], "added": [], "removed": []}
    assert "two visitors in the doorway." in (proj / "source" / "hodge_aid_003.txt").read_text(encoding="utf-8")
    kept = proj / r["history"]
    assert kept.parent == proj / "history" and kept.name.startswith("sources_")
    assert (kept / "hodge_aid_003.txt").read_text(encoding="utf-8") == old_text and (kept / "dossier.json").is_file()
    assert snapshot(proj) == keep and (proj / "project.json").read_bytes() == pj          # picks, regions, voice, storyboard, outline: untouched
    new_doc = json.loads((proj / "source" / "dossier.json").read_text(encoding="utf-8"))
    assert [s["file"] for s in new_doc["sources"]] == ["hodge_aid_003.txt", "hagen_wgps_007.txt"]     # the layout of create_project
    assert r["brief_sha"] == EC.brief_sha(build_brief(proj)) != r["from_brief_sha"]
    from bti.ops.log import ChangeLog
    rec = ChangeLog(proj).get(r["batch"])
    assert rec["doc"] == "sources" and rec["actor"] == "cli:test" and rec["history"] == r["history"] and rec["text_changed"] is True
    assert any(c["target"] == {"file": "hodge_aid_003.txt"} for c in rec["changes"])
    assert not (proj / R.BUILD_DIR).exists() and not (proj / R.NEW_DIR).exists()


def test_the_outline_and_the_narration_become_stale_until_they_are_written_again(lib, proj):
    o = make_outline()
    store.save_outline(proj, o)
    store.approve(proj, "outline", store.load_outline(proj).rev())
    store.save_narration(proj, make_narration())
    sha = EC.brief_sha(build_brief(proj))
    EC.store(KEY, sha, {"questions": [], "do_not_use": []}, proj, model="mock", agent=None, warnings=[])
    assert EC.state_of(proj)["state"] == "current"
    correct(lib)
    r = R.refresh_sources(proj)
    assert r["stale"] == ["outline", "narration"]
    s = srcmod.stale(proj, store.load_outline(proj), store.load_narration(proj))
    assert s["outline"] and s["narration"] and s["at"]
    assert EC.state_of(proj)["state"] == "stale"                                         # the ending card: by its brief hash
    assert store.load_outline(proj).approved_fresh()                                      # the approvals themselves are not touched
    o2 = store.load_outline(proj)
    o2.thesis = "Who are the two visitors in the doorway?"
    store.save_outline(proj, o2)                                                          # written again: no longer stale
    s = srcmod.stale(proj, store.load_outline(proj), store.load_narration(proj))
    assert not s["outline"] and s["narration"]


def test_a_refresh_with_only_the_same_text_marks_nothing(lib, proj):
    store.save_outline(proj, make_outline())
    doc = json.loads((proj / "source" / "dossier.json").read_text(encoding="utf-8"))
    doc["note"] = "an older dossier with one more field"                                  # the files differ, the text the model reads does not
    (proj / "source" / "dossier.json").write_text(json.dumps(doc), encoding="utf-8")
    r = R.refresh_sources(proj)
    assert r["changed"] and not r["text_changed"] and r["stale"] == [] and srcmod.read(proj) is None


@pytest.mark.parametrize("break_it, code", [("no_key", "sources_no_library"), ("missing_work", "sources_work_missing")])
def test_the_refusals_write_nothing(lib, proj, break_it, code):
    if break_it == "no_key":
        pj = json.loads((proj / "project.json").read_text(encoding="utf-8"))
        pj.pop("artwork_key")
        (proj / "project.json").write_text(json.dumps(pj), encoding="utf-8")
    else:
        (lib / "books" / "hagen_wgps" / "works.json").write_text("[]", encoding="utf-8")
    before = {f.name: f.read_bytes() for f in (proj / "source").iterdir()}
    with pytest.raises(R.RefreshError) as e:
        R.refresh_sources(proj)
    assert e.value.code == code and e.value.status == 409
    if code == "sources_work_missing":
        assert e.value.extra["missing"] == ["hagen_wgps/007"]
    assert {f.name: f.read_bytes() for f in (proj / "source").iterdir()} == before and not (proj / "history").exists()


def test_a_failed_swap_puts_the_old_folder_back(lib, proj, monkeypatch):
    correct(lib)
    before = {f.name: f.read_bytes() for f in (proj / "source").iterdir()}
    calls = []

    def flaky(src, dst):
        calls.append((Path(src).name, Path(dst).name))
        if len(calls) == 2:
            raise PermissionError("held by another program")
        os.replace(src, dst)
    monkeypatch.setattr(R, "atomic_replace", flaky)
    with pytest.raises(PermissionError):
        R.refresh_sources(proj)
    assert {f.name: f.read_bytes() for f in (proj / "source").iterdir()} == before
    assert not (proj / R.NEW_DIR).exists() and srcmod.read(proj) is None


def test_the_history_keeps_the_last_five_folders(lib, proj):
    for i in range(7):
        page(lib, "hodge_aid", 5, FIRST.replace("two visitors.", "two visitors (%d)." % i))
        R.refresh_sources(proj)                                                           # two in one second: `sources_<time>-1`, still in order
    kept = sorted(p.name for p in (proj / "history").glob("sources_*"))
    assert len(kept) == R.KEEP_HISTORY


# ------------------------------------------------------------------------------------------------------------------- the route and the state
@pytest.fixture()
def client(proj, tmp_path, monkeypatch):
    monkeypatch.setenv("BTI_AGY_BIN", "")
    monkeypatch.setenv("BTI_CLAUDE_BIN", "")
    f = tmp_path / "choices.json"
    f.write_text(json.dumps(MOCK_CHOICES), encoding="utf-8")
    monkeypatch.setenv("BTI_AGENT_CHOICES_FILE", str(f))
    (tmp_path / "settings.json").write_text(json.dumps({"agent": "gem"}), encoding="utf-8")
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    from bti.editor.app import create_app
    app = create_app(projects_root=proj.parent, engine_module=None, media_module=None, output_root=False)
    with TestClient(app) as c:
        yield c


def acts(st):
    return {a["id"]: a for a in st["next_actions"]}


def test_the_action_the_route_and_what_becomes_stale(client, lib, proj):
    P = "/api/projects/t1"
    st = client.get(P + "/state").json()
    a = acts(st)["sources.refresh"]
    assert a["ready"] and not a["advances"] and a["cost"] is None and not a["gate"] and a["step"] == "artwork" and a["label"] == "Cập nhật nguồn sách"
    assert a["method"] == "POST" and a["path"] == P + "/sources/refresh"
    store.save_outline(proj, make_outline())
    store.approve(proj, "outline", store.load_outline(proj).rev())                       # (the small test outline has no ground chapter: approved directly)
    store.save_narration(proj, make_narration())
    r = client.post(a["path"], json=a["body"])
    assert r.status_code == 200 and r.json()["changed"] is False and "giống thư viện" in r.json()["sentence"]
    correct(lib)
    r = client.post(a["path"], json={"actor": "cli:bti"})
    body = r.json()
    assert r.status_code == 200 and body["text_changed"] and body["stale"] == ["outline", "narration"] and "cần viết lại" in body["sentence"]
    st = client.get(P + "/state").json()
    x = acts(st)
    assert x["outline.generate"]["advances"] and x["outline.generate"]["ready"]
    assert "outline.approve" not in x                                                     # the outline's approval still stands: nothing to approve
    assert not x["narration.generate"]["advances"]                                         # first the outline, then the narration
    w = next(w for w in st["warnings"] if w["code"] == "sources_changed")
    assert w["documents"] == ["outline", "narration"] and "cần viết lại" in w["sentence"]
    assert "Chữ sách đã đổi" in next(s for s in st["steps"] if s["step"] == "script")["detail"]
    assert client.get(P + "/outline").json()["sources_stale"] is True and client.get(P + "/narration").json()["sources_stale"] is True
    o = store.load_outline(proj)                                                           # the outline written again (as the job would) and approved
    o.thesis = "Who stands in the doorway?"
    store.save_outline(proj, o)
    store.approve(proj, "outline", store.load_outline(proj).rev())
    x = acts(client.get(P + "/state").json())
    assert x["narration.generate"]["advances"] and x["narration.generate"]["ready"]
    assert not x["narration.approve"]["advances"]                                          # the old narration is not approved by a run
    assert client.get(P + "/outline").json()["sources_stale"] is False
    from bti.cli.render import status_text
    assert any("sources_changed" in line for line in status_text(client.get(P + "/state").json()))


def test_a_running_job_refuses_the_refresh(client, lib, proj):
    import threading
    jobs = client.app.state.script_jobs
    hold = threading.Event()
    job = jobs.start("outline", "t1", "mock", lambda j: hold.wait(5))
    try:
        st = client.get("/api/projects/t1/state").json()
        assert acts(st)["sources.refresh"]["needs"] == ["no_running_job"]
        correct(lib)
        r = client.post("/api/projects/t1/sources/refresh", json={})
        assert r.status_code == 409 and r.json()["code"] == "sources_job_running" and r.json()["retry"] == "later" and r.json()["jobs"][0]["id"] == job.id
    finally:
        hold.set()
    end = time.time() + 5
    while job.state not in ("done", "error", "cancelled") and time.time() < end:
        time.sleep(0.02)
    assert "two visitors." in (proj / "source" / "hodge_aid_003.txt").read_text(encoding="utf-8")          # nothing was written


def test_a_project_not_made_from_the_library_has_no_action(client, proj):
    pj = json.loads((proj / "project.json").read_text(encoding="utf-8"))
    pj.pop("artwork_key")
    (proj / "project.json").write_text(json.dumps(pj), encoding="utf-8")
    assert "sources.refresh" not in acts(client.get("/api/projects/t1/state").json())
    assert client.post("/api/projects/t1/sources/refresh", json={"actor": 5}).status_code == 422
    r = client.post("/api/projects/t1/sources/refresh", json={})
    assert r.status_code == 409 and r.json()["code"] == "sources_no_library" and r.json()["retry"] == "no"
