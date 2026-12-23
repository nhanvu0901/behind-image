
import pytest

from bti.media import clips
from bti.media.sources import web as web_source
from bti.picks import websettings
from bti.picks.auto import clips as auto, search, webround


@pytest.mark.parametrize(("on", "budget", "first_count", "expected"), [
    (False, 10, 1, 0), (True, 0, 1, 0), (True, 1, 1, 1), (True, 10, 3, 1), (True, 10, 1, 2),
])
def test_video_queries_share_budget_and_make_bounded_sheets(tmp_path, monkeypatch, on, budget, first_count, expected):
    def fake_search(project, query, limit):
        assert web_source.has_ticket()
        queries.append(query)
        ids = "abcde"[:first_count] if len(queries) == 1 else "bcde"
        return {"items": [{"url": "https://youtu.be/" + i * 11, "is_video": True} for i in ids]}

    def fake_metadata(url, *, timeout):
        metadata_calls.append(url)
        return {"title": "Gilding", "duration": 20, "chapters": [
            {"title": "Gilding", "start_time": 6, "end_time": 13}]}, []

    def fake_preview(project, url, start, end, **kw):
        assert kw["preview"] and kw["max_height"] == 360 and 4 <= end - start <= 12
        assert start == 6
        previews.append(url)
        path = project / "cache/clips/preview" / f"{clips.video_id(url)}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return {"sheet": path, "info": kw["info"], "credit": {
            "title": "Gilding", "author": "Studio", "licence": "Demo", "flag": "unknown"}}

    queries, metadata_calls, previews = [], [], []
    monkeypatch.setattr(clips, "tool_status", lambda: {"available": True})
    monkeypatch.setattr(clips, "video_metadata_with_cues", fake_metadata)
    monkeypatch.setattr(clips, "fetch_section", fake_preview)
    state = search.new_state()
    state["wants"] = {"w1": {"candidates": [{"n": 1}]}, "w2": {"candidates": [{"n": 1}]}}
    reqs = [{"id": wid, "type": "clip", "search": "gilding"} for wid in state["wants"]]
    web = search.Web(on=on, max=budget + 2, spent=2)
    auto.search_round_two(tmp_path, reqs, state, {"w1": {"pick": None}, "w2": {"pick": 1}},
                          web=web, cancelled=lambda: False, log=pytest.fail, paid_search=fake_search)
    assert queries == ["gilding", "gilding documentary"][:expected]
    assert web.spent == expected + 2
    assert not web_source.has_ticket()
    if on and not budget:
        assert state["wants"]["w1"]["code"] == "web_budget"
    if expected:
        assert len(metadata_calls) == (4 if expected == 2 else first_count)
        assert len(previews) == min(3, len(metadata_calls))
        assert webround.second_wants(state) == ["w1"]
        assert state["round2"]["map"]["w1"][0] == 2
        assert webround.second_search_view(state, None)["wants"]["w1"]["candidates"][0]["n"] == 1


def test_cli_refuses_when_owner_switch_is_off(monkeypatch, capsys):
    monkeypatch.setattr(websettings, "for_run", lambda: {"on": False, "max": 80})
    monkeypatch.setattr(auto, "search_round_two", lambda *a, **kw: pytest.fail("paid search entered"))
    with pytest.raises(SystemExit) as exc:
        auto.main(["gilding"])
    assert exc.value.code == 3
    assert "auto_web_search is off" in capsys.readouterr().err


def test_free_clip_reuses_download_for_sheet_and_cut(tmp_path, monkeypatch):
    from types import SimpleNamespace

    downloads = []

    def download(meta, dest, **kw):
        downloads.append(dest)
        dest.write_bytes(b"source")
        return dest

    def normalize(src, dest, **cut):
        assert cut == {"start": 3, "duration": 6}
        dest.write_bytes(b"cut")

    def contact_sheet(raw, out, **kw):
        assert kw["every"] == 1
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"sheet")

    source = SimpleNamespace(download=download, fetch_meta=lambda _: {"title": "Archive film", "kind": "video", "mime": "video/mp4"},
                             credit=lambda _: {"source": "commons", "source_url": "https://example.org/video", "author": "Archive"})
    monkeypatch.setattr(auto.api, "get_source", lambda name: source)
    monkeypatch.setattr(clips, "probe_video", lambda p: {"width": 640, "height": 360, "duration": 6 if p.read_bytes() == b"cut" else 20})
    monkeypatch.setattr(clips, "contact_sheet", contact_sheet)
    monkeypatch.setattr(clips, "normalize", normalize)
    card = {"source": "commons", "source_id": "File:Archive.mp4", "media": "video"}
    sheet = auto.free_sheet(tmp_path, card, {}, lambda: 0, log=pytest.fail, time_left=lambda: 10)
    assert (tmp_path / sheet).read_bytes() == b"sheet"
    assert card["clip_window"] == [0, 20]
    result = auto.import_choice(tmp_path, card, 3, 9)
    assert auto.import_choice(tmp_path, card, 3, 9) == result
    assert len(downloads) == 1
    asset = result["asset"]
    assert (tmp_path / asset["file"]).read_bytes() == b"cut"
    assert asset["kind"] == "video"
    assert asset["credit"]["source_start"] == 3 and asset["credit"]["source_end"] == 9


def test_paid_provider_uses_ticket_and_restricts_domains(tmp_path, monkeypatch):
    from bti.media.youcom import RawCall

    class FakeClient:
        def search(self, query, profile):
            assert web_source.has_ticket()
            assert query == "gilding"
            assert profile == {"include_domains": ("youtube.com",)}
            return RawCall(payload={"results": {"web": [
                {"url": "https://youtu.be/aaaaaaaaaaa", "title": "Gilding"}]}})

    monkeypatch.setattr(web_source.WebSource, "_make_client", lambda self: FakeClient())
    outside = auto._paid_search("gilding", timeout=1)
    assert outside == {"errors": [{"code": "web_off"}]}
    with web_source.ticket():
        inside = auto._paid_search("gilding", timeout=1)
    assert inside["items"][0]["is_video"]


def test_search_round_two_skips_null_ytdlp_metadata_and_handles_none_first_pick(tmp_path, monkeypatch):
    import json
    from subprocess import CompletedProcess

    bad_url = "https://www.youtube.com/watch?v=" + "a" * 11
    good_url = "https://www.youtube.com/watch?v=" + "b" * 11
    logs = []
    previews = []

    def fake_search(project, query, limit):
        return {"items": [
            {"url": bad_url, "is_video": True},
            {"url": good_url, "is_video": True},
        ]}

    def fake_run(cmd, *, timeout):
        if bad_url in cmd:
            return CompletedProcess(cmd, 1, "null\n", "ERROR: Video unavailable")
        payload = {"title": "Gilding", "duration": 20, "chapters": [
            {"title": "Gilding", "start_time": 6, "end_time": 13}]}
        return CompletedProcess(cmd, 0, json.dumps(payload), "")

    def fake_preview(project, url, start, end, **kw):
        previews.append(url)
        path = project / "cache/clips/preview" / f"{clips.video_id(url)}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return {"sheet": path, "info": kw["info"], "credit": {
            "title": "Gilding", "author": "Studio", "licence": "Demo", "flag": "unknown"}}

    monkeypatch.setattr(clips, "tool_status", lambda: {"available": True})
    monkeypatch.setattr(clips, "_ytdlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(clips, "_run_capture", fake_run)
    monkeypatch.setattr(clips, "fetch_section", fake_preview)
    state = search.new_state()
    state["wants"] = {"w1": {"candidates": [{"n": 1}]}}
    reqs = [{"id": "w1", "type": "clip", "search": "gilding"}]
    web = search.Web(on=True, max=10, spent=0)

    auto.search_round_two(
        tmp_path, reqs, state, {"w1": None},
        web=web, cancelled=lambda: False, log=logs.append, paid_search=fake_search,
    )
    assert previews == [good_url]
    assert any(bad_url in msg and "Video unavailable" in msg for msg in logs)
    assert state["round2"]["wants"] == ["w1"]


def test_preview_windows_sample_mid_video_when_no_moments():
    assert auto._preview_windows({"duration": 100}, []) == [[25, 37], [55, 67]]
    assert auto._preview_windows({"duration": 45}, []) == [[11, 23], [24, 36]]
    assert auto._preview_windows({"duration": 44}, []) == [[0, 12]]
    assert auto._preview_windows({"duration": 10}, []) == [[0, 10]]
    assert auto._preview_windows({"duration": 3}, []) == []


def test_search_round_two_adds_art_history_variant_when_fewer_than_two_eligible(tmp_path, monkeypatch):
    queries = []

    def fake_search(project, query, limit):
        queries.append(query)
        if query == "gilding":
            return {"items": [{"url": "https://youtu.be/" + "a" * 11, "is_video": True}]}
        if query == "gilding documentary":
            return {"items": []}
        return {"items": [{"url": "https://youtu.be/" + "b" * 11, "is_video": True}]}

    monkeypatch.setattr(clips, "tool_status", lambda: {"available": True})
    monkeypatch.setattr(clips, "video_metadata_with_cues", lambda url, *, timeout: ({"title": "G", "duration": 20}, []))
    monkeypatch.setattr(clips, "fetch_section", lambda *a, **kw: {"sheet": tmp_path / "missing.jpg", "info": kw["info"], "credit": {"title": "G", "author": "A", "licence": "D", "flag": "unknown"}})
    state = search.new_state()
    state["wants"] = {"w1": {"candidates": []}}
    reqs = [{"id": "w1", "type": "clip", "search": "gilding"}]
    web = search.Web(on=True, max=10, spent=0)
    auto.search_round_two(tmp_path, reqs, state, {}, web=web, cancelled=lambda: False, log=lambda _: None, paid_search=fake_search)
    assert queries == ["gilding", "gilding documentary", "gilding art history"]
    assert web.spent == 3
