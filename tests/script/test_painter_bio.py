import json
import threading

import pytest

from bti.media import http
from bti.media.sources import web
from bti.media.youcom import RawCall
from bti.script import endcard, generate, painter_bio, store
from bti.script.brief import build_brief, render_brief
from bti.script.providers import mock
from bti.script.runner import ScriptJobs
from script_helpers import make_project
from test_jobs import make_outline_job


ARTIST = "Petrus Christus"
WIKI_URL = "https://en.wikipedia.org/wiki/Petrus_Christus"
SUMMARY = {
    "type": "standard", "description": "Early Netherlandish painter",
    "extract": "Petrus Christus was an Early Netherlandish painter active in Bruges.",
    "wikibase_item": "Q123", "content_urls": {"desktop": {"page": WIKI_URL}},
}


@pytest.fixture
def painter(tmp_path, monkeypatch):
    tproj = make_project(tmp_path / "projects")
    project_path = tproj / "project.json"
    project = json.loads(project_path.read_text())
    project["artist"] = ARTIST
    project_path.write_text(json.dumps(project))
    monkeypatch.setattr(painter_bio.websettings, "enabled", lambda: False)
    return tproj


def never(*args, **kwargs):
    pytest.fail("unexpected lookup")


def dated(year):
    return {"rank": "normal", "mainsnak": {"datavalue": {"value": {
        "time": f"+{year}-00-00T00:00:00Z", "precision": 9,
    }}}}


def test_wikipedia_and_wikidata_miss_then_cache_hit(painter, monkeypatch):
    calls = []
    monkeypatch.setattr(painter_bio.websettings, "enabled", lambda: True)

    def get_json(url, **kwargs):
        calls.append(url)
        if url.endswith("/summary/Petrus_Christus"):
            return SUMMARY
        birth = {**dated(1410), "qualifiers": {"P1480": [{"snaktype": "value"}]}}
        return {"entities": {"Q123": {"claims": {"P569": [birth], "P570": [dated(1475)]}}}}

    monkeypatch.setattr(http, "get_json", get_json)
    monkeypatch.setattr(web.WebSource, "search_pages", never)
    doc = painter_bio.lookup(painter)
    assert doc["artist"] == ARTIST
    assert doc["fetched_at"] and doc["source"] == "wikipedia"
    assert doc["paragraphs"][0] == {"id": "BIO-01", "text": SUMMARY["extract"], "url": WIKI_URL}
    dates = doc["paragraphs"][1]
    assert dates["id"] == "BIO-02" and "around 1410" in dates["text"] and "died in 1475" in dates["text"]
    assert dates["url"] == "https://www.wikidata.org/wiki/Q123"
    assert len(calls) == 2 and calls[1].endswith("/Q123.json")
    monkeypatch.setattr(http, "get_json", never)
    assert painter_bio.lookup(painter) == doc
    other = make_project(painter.parent, "other-painting")
    project_file = other / "project.json"
    project = json.loads(project_file.read_text())
    project_file.write_text(json.dumps({**project, "artist": "petrus  christus"}))
    assert painter_bio.lookup(other) == doc


@pytest.mark.parametrize("summary", [
    {**SUMMARY, "description": "French footballer", "extract": "Petrus Christus was a footballer. His father was an artist."},
    {**SUMMARY, "description": "Painting by an unknown artist", "extract": "Petrus Christus is a painting by an artist."},
    {**SUMMARY, "description": "", "extract": "Petrus Christus was a student of the painter Jan van Eyck."},
    {**SUMMARY, "description": "Dutch martial artist", "extract": "Petrus Christus is a Dutch martial artist."},
    {**SUMMARY, "type": "disambiguation"},
])
def test_wrong_page_is_cached_and_web_switch_off(painter, monkeypatch, summary):
    monkeypatch.setattr(http, "get_json", lambda *a, **k: summary)
    monkeypatch.setattr(web.WebSource, "search_pages", never)
    doc = painter_bio.lookup(painter)
    assert doc["source"] == "not_found"
    assert doc["paragraphs"] == []
    monkeypatch.setattr(http, "get_json", never)
    assert painter_bio.lookup(painter) == doc


def test_paid_fallback_reports_the_search_and_reuses_cache(painter, monkeypatch):
    monkeypatch.setattr(painter_bio.websettings, "enabled", lambda: True)

    def missing(*args, **kwargs):
        raise http.MediaHTTPError("missing", 404)

    monkeypatch.setattr(http, "get_json", missing)
    url = "https://example.org/artists/petrus-christus"

    class Client:
        def search(self, query, profile):
            assert web.has_ticket()
            assert ARTIST in query
            return RawCall(payload={"results": {"web": [
                {"url": "https://example.org/unrelated", "description": "Jan van Eyck was a painter who influenced Petrus Christus."},
                {"url": url, "description": SUMMARY["extract"]},
            ]}})

    monkeypatch.setattr(web.WebSource, "_make_client", lambda self: Client())
    job = make_outline_job(ScriptJobs(), painter)
    assert job.state == "done", job.error
    assert job.result["web"]["searches"] == 1
    assert painter_bio.lookup(painter)["paragraphs"] == [{"id": "BIO-01", "url": url, "text": SUMMARY["extract"]}]
    assert "[BIO-01]" in mock.CALLS[-1]["user"]
    assert any("BIO-01" in fact.sources for fact in store.load_outline(painter).facts)
    monkeypatch.setattr(web.WebSource, "search_pages", never)
    cached_job = make_outline_job(ScriptJobs(), painter)
    assert cached_job.state == "done"
    assert cached_job.result.get("web", {}).get("searches", 0) == 0


def test_brief_has_bio_ids_and_ending_card_hash_is_unchanged(painter, monkeypatch):
    original = build_brief(painter)
    monkeypatch.setattr(http, "get_json", lambda *a, **k: {**SUMMARY, "wikibase_item": None})
    painter_bio.lookup(painter)
    brief = build_brief(painter)
    assert brief["sources"][:-1] == original["sources"]
    assert brief["sources"][-1]["code"] == "BIO"
    assert "BIO-01" in brief["paragraph_ids"]
    assert "web lookup of the painter's life" in render_brief(brief)
    assert f"[BIO-01] {SUMMARY['extract']} ({WIKI_URL})" in render_brief(brief)
    assert endcard.brief_sha(brief) == endcard.brief_sha(original)
    assert endcard.build_prompt(brief) == endcard.build_prompt(original)


def test_lookup_failure_does_not_stop_outline(painter, monkeypatch):
    def unavailable(*args, **kwargs):
        raise http.MediaHTTPError("unavailable", 503)

    monkeypatch.setattr(http, "get_json", unavailable)
    monkeypatch.setattr(web.WebSource, "search_pages", never)
    job = make_outline_job(ScriptJobs(), painter)
    assert job.state == "done", job.error
    assert any(w["code"] == "painter_bio_failed" for w in job.result["warnings"])
    assert painter_bio.cached(painter) is None


def test_outline_moves_on_when_lookup_exceeds_deadline(painter, monkeypatch):
    release = threading.Event()

    def stuck(*args, **kwargs):
        release.wait(5)
        return SUMMARY

    monkeypatch.setattr(http, "get_json", stuck)
    monkeypatch.setattr(generate, "PAINTER_BIO_TIMEOUT", 0.05)
    try:
        job = make_outline_job(ScriptJobs(), painter)
        assert job.state == "done", job.error
        assert any(w["code"] == "painter_bio_failed" for w in job.result["warnings"])
        assert not release.is_set()
    finally:
        release.set()
