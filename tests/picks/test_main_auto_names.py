"""picks.main_auto, brief 9 B.1: other names of the work (Wikidata, the books), Commons with the artist and the museum, the paid web search
(only with the owner's switch on, at most 4 searches), the minimum size of a web picture, the detail of a failure, and picks.main_set."""
import json

import pytest
from fastapi.testclient import TestClient

from bti.editor.app import create_app
from bti.media import api, http
from bti.media.sources import web as webmod
from bti.picks import main_auto, service, websettings
from bti.picks.errors import PicksError


def card(filename, width=3000, height=4000, *, author="A. Painter", title=None, **extra):
    return {"source": "commons", "source_id": f"File:{filename}.jpg", "title": title or filename, "author": author, "kind": "image",
            "width": width, "height": height, **extra}


def web_card(page, picture, *, page_title, snippet=""):
    return {"source": "web", "source_id": f"{picture} {page}", "title": page_title, "page_url": page, "url": picture, "width": 0, "height": 0,
            "kind": "image", "author": "site", "page_title": page_title, "snippet": snippet, "via": "web"}


class Commons:
    def __init__(self, answers=None):
        self.answers, self.queries = answers or {}, []

    def search(self, query, limit):
        self.queries.append(query)
        return list(self.answers.get(query, []))


class Wikipedia:
    def __init__(self, leads=(), facts=None):
        self.leads, self.facts, self.items = list(leads), facts or {}, []

    def search_leads(self, query):
        return self.leads

    def work_aspect(self, item):
        return None

    def work_facts(self, item):
        self.items.append(item)
        return self.facts.get(item)


class Web:
    """A fake You.com source: each search answers the next (payload, cards) pair."""
    def __init__(self, answers=(), refuse=None):
        self.answers, self.calls, self.refuse = list(answers), [], refuse

    def search_payload(self, query, *, domains=()):
        assert webmod.has_ticket()
        if self.refuse:
            raise self.refuse
        self.calls.append((query, tuple(domains)))
        payload, cards = self.answers.pop(0) if self.answers else ({}, [])
        self._cards = cards
        return payload

    def candidates_from(self, payload, limit=24):
        return self._cards


def page(url, title, markdown=""):
    return {"results": {"web": [{"url": url, "title": title, "contents": {"markdown": markdown}}]}}


@pytest.fixture
def imports(monkeypatch):
    got = []

    def fake(pdir, source, source_id, as_main=False, *, base_rev=None, actor="human", note="", whole_check=None):
        got.append({"source": source, "source_id": source_id, "as_main": as_main, "actor": actor, "note": note})
        return {"asset_key": "MAIN", "batch": "b1"}
    monkeypatch.setattr(service, "import_asset", fake)
    return got


def switch(monkeypatch, on, max_n=80):
    monkeypatch.setattr(websettings, "settings", lambda: {"auto_web_search": "on" if on else "off", "auto_web_search_max": max_n, "source": "owner"})


def sources(monkeypatch, commons, wikipedia, web=None):
    monkeypatch.setitem(api._SOURCES, "commons", commons)
    monkeypatch.setitem(api._SOURCES, "wikipedia", wikipedia)
    if web is not None:
        monkeypatch.setitem(api._SOURCES, "web", web)


def edit_dossier(proj, **fields):
    path = proj / "source/dossier.json"
    data = json.loads(path.read_text())
    data.update(fields)
    path.write_text(json.dumps(data))


def never():
    return False


def test_a_wikidata_name_of_the_work_finds_the_lead_picture(proj, monkeypatch, imports):
    switch(monkeypatch, False)
    lead = card("A. Painter - La Prova", 3000, 4000, page_title="La Prova", wikidata_id="Q7")
    wiki = Wikipedia([lead], {"Q7": {"names": ["La Prova", "The Test Painting"], "creators": ["A. Painter"], "museums": []}})
    sources(monkeypatch, Commons(), wiki)
    main_auto.select(proj, "cli:test", never)
    assert wiki.items == ["Q7"]
    assert imports == [{"source": "commons", "source_id": "File:A. Painter - La Prova.jpg", "as_main": True, "actor": "cli:test",
                        "note": imports[0]["note"]}]
    assert "khớp tác phẩm và tác giả" in imports[0]["note"]


def test_a_work_by_another_artist_gives_no_names(proj, monkeypatch, imports):
    switch(monkeypatch, False)
    lead = card("B. Other - La Prova", page_title="La Prova", wikidata_id="Q7", author="B. Other")
    wiki = Wikipedia([lead], {"Q7": {"names": ["La Prova"], "creators": ["B. Other"], "museums": []}})
    sources(monkeypatch, Commons(), wiki)
    with pytest.raises(PicksError) as e:
        main_auto.select(proj, "cli:test", never)
    assert e.value.code == "main_asset_not_found" and imports == []
    assert "Wikidata Q7: another artist (B. Other)" in e.value.detail


def test_a_title_the_books_give_is_searched_on_commons(proj, monkeypatch, imports):
    switch(monkeypatch, False)
    edit_dossier(proj, variants={"title": [{"value": "The Test Painting", "works": []}, {"value": "Portrait of the Testers", "works": []}]},
                 sources=[{"title": "Testers in Ghent", "outline": {}}])
    commons = Commons({"Testers in Ghent A. Painter": [card("A. Painter - Testers in Ghent")]})
    sources(monkeypatch, commons, Wikipedia())
    main_auto.select(proj, "cli:test", never)
    assert commons.queries == ["The Test Painting A. Painter 1434", "The Test Painting A. Painter",
                               "Portrait of the Testers A. Painter", "Testers in Ghent A. Painter"]
    assert imports[0]["source_id"] == "File:A. Painter - Testers in Ghent.jpg"


def test_commons_is_searched_with_the_artist_and_the_museum_on_the_books_label(proj, monkeypatch, imports):
    switch(monkeypatch, False)
    edit_dossier(proj, sources=[{"title": "The Test Painting", "outline": {"meta": ["Oil on oak, 82 x 60 cm, Test Gallery, London"]}}])
    commons = Commons({"A. Painter Test Gallery": [card("A. Painter, The Test Painting (Test Gallery)")]})
    sources(monkeypatch, commons, Wikipedia())
    main_auto.select(proj, "cli:test", never)
    assert commons.queries[-1] == "A. Painter Test Gallery"
    assert imports[0]["source_id"] == "File:A. Painter, The Test Painting (Test Gallery).jpg"


def test_with_the_switch_off_nothing_paid_runs_and_the_failure_says_what_was_tried(proj, monkeypatch, imports):
    switch(monkeypatch, False)
    web = Web()
    commons = Commons({"The Test Painting A. Painter 1434": [card("The Test Painting (detail)"), card("The Test Painting", 600, 4000)]})
    sources(monkeypatch, commons, Wikipedia(), web)
    edit_dossier(proj, identity={"title": "The Test Painting", "artist": "A. Painter", "year": "1434", "dimensions": {"width": 60, "height": 80}})
    with pytest.raises(PicksError) as e:
        main_auto.select(proj, "cli:test", never)
    detail = e.value.detail
    assert web.calls == [] and imports == []
    assert "Names tried: The Test Painting." in detail and "The web search is off." in detail
    assert "Commons 'The Test Painting A. Painter 1434': 2 pictures" in detail
    assert "File:The Test Painting.jpg: its shape (600 × 4000 px) differs from the work's" in detail
    assert "File:The Test Painting (detail).jpg: a part or a copy of the work (detail)" in detail
    assert e.value.extra["fix"] == main_auto.CHOOSE_MAIN


def test_the_web_tries_museum_and_reference_sites_first_then_the_whole_web(proj, monkeypatch, imports):
    switch(monkeypatch, True)
    lead = card("Unrelated building", page_title="Ghent", wikidata_id="Q7")
    wiki = Wikipedia([lead], {"Q7": {"names": ["The Test Painting"], "creators": ["A. Painter"],
                                     "museums": [{"name": "Test Museum", "site": "testmuseum.org"}]}})
    small = web_card("https://testmuseum.org/work/1", "https://testmuseum.org/img/1.jpg", page_title="The Test Painting")
    big = web_card("https://art.example.org/tp", "https://art.example.org/tp.jpg", page_title="The Test Painting | Art site")
    web = Web([(page("https://testmuseum.org/work/1", "The Test Painting", "by A. Painter"), [small]),
               (page("https://art.example.org/tp", "The Test Painting | Art site", "A painting by A. Painter, 1434."), [big])])
    sizes = {small["url"]: (900, 1200), big["url"]: (2400, 3000)}
    sources(monkeypatch, Commons(), wiki, web)
    main_auto.select(proj, "cli:test", never, probe=lambda pdir, c: sizes[c["url"]])
    query = "The Test Painting A. Painter"
    assert web.calls == [(query, ("testmuseum.org",) + main_auto.REFERENCE_HOSTS), (query, ())]
    imp, = imports
    assert (imp["source"], imp["source_id"], imp["as_main"]) == ("web", big["source_id"], True)
    assert "Tìm trên web (trang https://art.example.org/tp)" in imp["note"] and "2400 × 3000 px" in imp["note"]


def test_a_web_picture_must_name_the_artist_on_its_page_and_be_no_part(proj, monkeypatch, imports):
    switch(monkeypatch, True)
    part = web_card("https://a.org/1", "https://a.org/1.jpg", page_title="The Test Painting (detail)")
    nobody = web_card("https://b.org/2", "https://b.org/2.jpg", page_title="The Test Painting")
    payload = {"results": {"web": [{"url": "https://a.org/1", "title": "x", "description": "A. Painter"},
                                   {"url": "https://b.org/2", "title": "The Test Painting", "description": "a famous picture"}]}}
    web = Web([(payload, [part, nobody])] * 2)
    sources(monkeypatch, Commons(), Wikipedia(), web)
    with pytest.raises(PicksError) as e:
        main_auto.select(proj, "cli:test", never, probe=lambda pdir, c: (3000, 4000))
    assert imports == [] and len(web.calls) == 2
    assert "https://a.org/1: a part or a copy of the work (detail)" in e.value.detail
    assert "https://b.org/2: the artist is not named on the page" in e.value.detail


@pytest.mark.parametrize("max_n, names, expected", [(80, 1, 2), (80, 3, 4), (1, 3, 1)])
def test_the_web_makes_at_most_four_searches_and_never_more_than_the_switch_allows(proj, monkeypatch, imports, max_n, names, expected):
    switch(monkeypatch, True, max_n)
    extra = [{"value": n, "works": []} for n in ("The Test Painting", "Second Name", "Third Name")[:names]]
    edit_dossier(proj, variants={"title": extra})
    web = Web()
    sources(monkeypatch, Commons(), Wikipedia(), web)
    with pytest.raises(PicksError):
        main_auto.select(proj, "cli:test", never, probe=lambda pdir, c: (3000, 4000))
    assert len(web.calls) == expected


def test_a_refused_web_search_stops_the_web_and_still_says_not_found(proj, monkeypatch, imports):
    switch(monkeypatch, True)
    web = Web(refuse=webmod.WebNoKey())
    sources(monkeypatch, Commons(), Wikipedia(), web)
    with pytest.raises(PicksError) as e:
        main_auto.select(proj, "cli:test", never)
    assert e.value.code == "main_asset_not_found"
    assert "refused (web_no_key)" in e.value.detail


def test_failed_free_sources_still_raise_their_own_error_with_the_switch_off(proj, monkeypatch, imports):
    switch(monkeypatch, False)

    class Down:
        def search(self, *a, **k):
            raise http.MediaHTTPError("down", 503)
        search_leads = search
    sources(monkeypatch, Down(), Down())
    with pytest.raises(PicksError) as e:
        main_auto.select(proj, "cli:test", never)
    assert e.value.code != "main_asset_not_found"


@pytest.mark.parametrize("text, expected", [
    ("File:A b.jpg", "File:A b.jpg"), ("A_b.JPG", "File:A b.JPG"),
    ("https://commons.wikimedia.org/wiki/File:Georges_de_La_Tour_-_The_Fortune_Teller.jpg", "File:Georges de La Tour - The Fortune Teller.jpg"),
    ("https://en.wikipedia.org/wiki/File:X_y.png", "File:X y.png"),
    ("https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/X_y.jpg/1200px-X_y.jpg", "File:X y.jpg"),
    ("https://upload.wikimedia.org/wikipedia/commons/a/ab/X_y.jpg", "File:X y.jpg"),
    ("https://example.com/File:x.jpg", None), ("x.pdf", None), ("", None)])
def test_commons_file_reads_a_name_or_an_address(text, expected):
    assert main_auto.commons_file(text) == expected


def test_picks_main_set_imports_the_file_as_the_main_painting(root, proj, monkeypatch, imports):
    client = TestClient(create_app(projects_root=root, engine_module=None, media_module=None))
    monkeypatch.setattr(service, "payload", lambda d, pid, info: {"picks": None})
    r = client.post(f"/api/projects/{proj.name}/picks/main-set",
                    json={"file": "https://commons.wikimedia.org/wiki/File:A_Painter_-_The_Test_Painting.jpg", "actor": "cli:test"})
    assert r.status_code == 200, r.text
    assert r.json()["asset_key"] == "MAIN"
    assert imports == [{"source": "commons", "source_id": "File:A Painter - The Test Painting.jpg", "as_main": True, "actor": "cli:test",
                        "note": "File:A Painter - The Test Painting.jpg — đặt làm tranh chính theo yêu cầu"}]
    r = client.post(f"/api/projects/{proj.name}/picks/main-set", json={"file": "https://example.com/a.jpg"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_field"


def test_the_state_lists_main_set_and_main_autos_web_cost(root, proj, monkeypatch):
    client = TestClient(create_app(projects_root=root, engine_module=None, media_module=None))
    switch(monkeypatch, False)
    actions = {a["id"]: a for a in client.get(f"/api/projects/{proj.name}/state").json()["next_actions"]}
    assert actions["picks.main_set"]["needs"] == [] and actions["picks.main_set"]["fill"] == ["file"]
    assert actions["picks.main_auto"]["cost"] is None
    switch(monkeypatch, True, 80)
    actions = {a["id"]: a for a in client.get(f"/api/projects/{proj.name}/state").json()["next_actions"]}
    assert "up to 4 web searches" in actions["picks.main_auto"]["cost"]["about"]
