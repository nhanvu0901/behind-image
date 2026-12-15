"""A research run in the library (brief 2, D): the index, the artworks merged, the dossier source, accept and reject, the project made from a
painting known only from the web, the brief's SOURCE WEB, the kind, the paintings table. A temporary library; no book data."""
import json
from pathlib import Path

import pytest
from PIL import Image

from bti.library import catalogue, config, dossiers, projects
from bti.library.research import entry as E
from bti.library.research import store
from bti.library.research.store import ResearchError

FINAL = """## 1. THE WORK
The Painting, oil on oak, 82 × 60 cm, is in the Museum. [P01§1]

## 2. WHAT IS ON THE PICTURE
A man in a red hat holds a letter in his left hand. [EYE]

## 3. WHO AND WHAT IT SHOWS
The man is the painter's father, a letter of 1834 says. [P02§1]

## 4. THE PAINTER AT THAT TIME
The painter lived in Antwerp then. [P01§1]

## 5. HOW IT WAS MADE
Oil on two oak boards. [P01§1]

## 6. WHAT HAPPENED TO IT
It was sold at auction in 1815. [P01§2]

## 7. WHAT IS DISPUTED
Some think the man is a merchant. [P02§1]

## 8. LETTERS, DOCUMENTS AND TRUE STORIES
The painter wrote that the hat was red for his father. [P02§1]

## 9. WHAT COULD NOT BE FOUND
No drawing for the painting was found.
"""


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    monkeypatch.setattr(config, "LIB_DIR", root)
    (root / "artworks.json").write_text(json.dumps({"other-book-painting": {"title": "Book Painting", "artist": "Other", "year": "1600",
                                                                              "works": ["payne_gae/1"]}}))
    return root


def ready_run(actor="agent:claude:x", key="painter-the-painting", artwork_key=None, picture_note=None):
    run = store.new_run(key, {"title": "The Painting", "painter": "Jan Painter", "year": "1834", "museum": "Museum"}, actor=actor,
                        artwork_key=artwork_key)
    folder = store.run_dir(run["id"])
    (folder / "final.md").write_text(FINAL)
    Image.new("RGB", (600, 820), (200, 30, 30)).save(folder / "picture.jpg")
    for i, url in enumerate(("https://museum.example/c/1", "https://archive.example/letter"), 1):
        store.write_json(store.page_path(run["id"], f"P{i:02d}"), {"id": f"P{i:02d}", "url": url, "title": f"Page {i}",
                                                                    "publisher": url.split("/")[2], "paragraphs": ["a", "b"], "words": 2})
    run.update(status="ready", kind="case", words=180, picture={"file": "picture.jpg", "width": 600, "height": 820,
                                                                   "note": picture_note or {"web": "https://img.example/p.jpg https://museum.example/c/1"},
                                                                   "url": "https://img.example/p.jpg"})
    run["sources"] = [{"id": "P01"}, {"id": "P02"}]
    return store.save(run)


def test_accept_puts_a_web_only_painting_into_the_artworks_and_builds_its_dossier(lib):
    run = ready_run()
    out = E.accept(run["id"], actor="agent:claude:x")
    assert out["run"]["status"] == "accepted" and store.index()["painter-the-painting"]["run"] == run["id"]
    arts = catalogue.load_artworks()
    a = arts["painter-the-painting"]
    assert a["works"] == [] and a["research"] == run["id"] and "other-book-painting" in arts
    d = dossiers.load("painter-the-painting")
    src = d["sources"][0]
    assert src["book_id"] == "web_research" and src["trust"] == "research" and src["text_source"] == "research"
    assert src["pdf_pages"] is None and len(src["web_pages"]) == 2
    assert d["identity"]["title"] == "The Painting" and d["identity"]["artist"] == "Jan Painter"
    assert d["totals"]["words_research"] > 20 and d["no_normal_source"] is False
    text = (lib / "dossiers" / "painter-the-painting" / "sources" / "web_research.txt").read_text()
    assert "## 2. What Is On The Picture" in text and "red hat" in text
    # the catalogue file itself is not changed: a rebuild cannot lose the painting
    assert "painter-the-painting" not in json.loads((lib / "artworks.json").read_text())


def test_research_of_a_book_artwork_adds_to_it(lib):
    run = ready_run(key="other-book-painting", artwork_key="other-book-painting")
    E.accept(run["id"], actor="human", rebuild=False)
    a = catalogue.load_artworks()["other-book-painting"]
    assert a["works"] == ["payne_gae/1"] and a["research"] == run["id"]


def test_whoever_started_accepts(lib):
    web = ready_run(actor="human")
    with pytest.raises(ResearchError) as e:
        E.accept(web["id"], actor="agent:claude:x")
    assert e.value.code == "gate_needs_human" and e.value.status == 403 and e.value.extra["gate"] == "research_accept"
    assert E.accept(web["id"], actor="human")["run"]["status"] == "accepted"


def test_an_agent_cannot_accept_a_run_the_owner_answered_for_nudity(lib):
    run = ready_run()
    run["answers"] = [{"kind": "nudity", "answer": "continue", "by": "human"}]
    store.save(run)
    with pytest.raises(ResearchError):
        E.accept(run["id"], actor="agent:claude:x")


def test_only_a_ready_run_is_accepted_and_a_second_replaces_the_first(lib):
    first = ready_run()
    E.accept(first["id"], actor="human", rebuild=False)
    with pytest.raises(ResearchError) as e:
        E.accept(first["id"], actor="human")
    assert e.value.code == "research_not_ready"
    second = ready_run()
    E.accept(second["id"], actor="human", rebuild=False)
    assert store.index()["painter-the-painting"]["run"] == second["id"]
    assert store.load(first["id"])["status"] == "replaced" and store.run_dir(first["id"]).is_dir()


def test_reject(lib):
    run = ready_run()
    assert E.reject(run["id"], actor="human", why="wrong painting")["status"] == "rejected"
    assert store.index() == {}


def test_a_project_from_a_web_only_painting_has_the_web_source_and_the_brief_shows_it(lib, tmp_path):
    from bti.script import brief as B
    run = ready_run()
    E.accept(run["id"], actor="human")
    proj = projects.create_project(None, None, tmp_path / "projects", artwork_key="painter-the-painting")
    assert proj["title"] == "The Painting" and proj["sources"][0]["book_id"] == "web_research"
    pdir = tmp_path / "projects" / proj["id"]
    assert (pdir / "source" / "web_research.txt").is_file()
    b = B.build_brief(pdir, library_root=lib)
    s = b["sources"][0]
    assert s["code"] == "WEB" and s["included"] and s["trust"] == "research" and not s["low_trust"]
    assert s["paragraphs"][0]["id"].startswith("WEB-") and b["no_normal_source"] is False and b["details"] == []
    text = B.render_brief(b)
    assert "=== SOURCE WEB: research of " in text and "checked against 2 pages" in text and "[WEB RESEARCH:" in text
    assert "[WEB-02] A man in a red hat" in text


def test_web_research_can_be_left_out_of_a_project(lib, tmp_path):
    run = ready_run()
    E.accept(run["id"], actor="human", rebuild=False)
    with pytest.raises(projects.ProjectError):
        projects.create_project(None, None, tmp_path / "projects", artwork_key="painter-the-painting", exclude=["web_research"])


def test_slug_library_is_reserved(lib, tmp_path):
    run = ready_run()
    E.accept(run["id"], actor="human", rebuild=False)
    with pytest.raises(projects.ProjectError, match="reserved"):
        projects.create_project(None, "library", tmp_path / "projects", artwork_key="painter-the-painting")


def test_kind_comes_from_the_index(lib):
    from bti.script.kinds import setting
    run = ready_run()
    E.accept(run["id"], actor="human", rebuild=False)
    k = setting({"artwork_key": "painter-the-painting"})
    assert k["value"] == "case" and k["source"] == "research"
    assert setting({"artwork_key": "painter-the-painting", "kind": "idea"})["source"] == "owner"


def test_merge_refuses_a_web_only_painting(lib):
    run = ready_run()
    E.accept(run["id"], actor="human", rebuild=False)
    with pytest.raises(ValueError, match="web research"):
        dossiers.merge_artworks("painter-the-painting", "other-book-painting")


def test_paintings_table_says_researched(lib, monkeypatch):
    import importlib
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    pt = importlib.import_module("paintings_table")
    monkeypatch.setattr(pt, "LIB", lib)
    run = ready_run()
    E.accept(run["id"], actor="human")
    rows = {r["key"]: r for r in pt.load()}
    pt.annotate(list(rows.values()))
    assert pt.status_of(rows["painter-the-painting"]) == "researched"
    assert "researched" in pt.ORDER


def test_main_picture_commons_and_web(lib, tmp_path):
    seen = {}
    run = ready_run(picture_note={"commons": "File:The Painting.jpg"})
    out = E.set_main_picture(tmp_path, run["id"], set_main=lambda pdir, name, actor: seen.setdefault("c", name) and {"asset_key": "a1"})
    assert out["ok"] and out["how"] == "commons" and seen["c"] == "File:The Painting.jpg"
    run2 = ready_run()
    out = E.set_main_picture(tmp_path, run2["id"], upload=lambda pdir, f, meta, as_main: seen.setdefault("w", (f.name, meta, as_main)) and {"asset_key": "a2"})
    assert out["ok"] and out["how"] == "web" and seen["w"][0] == "picture.jpg" and seen["w"][2] is True
    bad = E.set_main_picture(tmp_path, run2["id"], upload=lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert bad["ok"] is False


def test_make_key_and_find_in_library(lib):
    assert E.make_key("The Painting of the Year", "Jan Painter") == "painter-the-painting-of-the-year"
    assert E.find_in_library("Book Painting", "Other") == "other-book-painting"
    assert E.find_in_library("Unknown", "Nobody") is None
