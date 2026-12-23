import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "picks"))
from auto_helpers import make_auto_project

from bti.visual import job, store


@pytest.mark.parametrize(("start", "end", "valid"), [
    (5, 9, True), (5, 15, True), (5, 8.99, False), (5, 15.01, False),
    (4, 9, False), (10, 16, False), (False, 9, False), ("5", 9, False), (5, float("nan"), False),
])
def test_clip_choice_checks_source_window(start, end, valid):
    visual = {"cast": [], "wanted": [{"id": "w1", "kind": "clip"}]}
    search = {"wants": {"w1": {"candidates": [{"n": 1, "clip_window": [5, 15]}]}}}
    row = {"pick": 1, "start": start, "end": end, "caption": {"title": "Foundry film", "by": "London, 1920"},
           "period": "later", "shows": []}
    assert (job.choice_errors({"w1": row}, visual, search) == []) == valid
    row["caption"] = "Foundry film"
    assert (job.choice_errors({"w1": row}, visual, search) == []) == valid


@pytest.mark.parametrize(("web_on", "refused", "bad_caption", "resume"), [
    (False, False, False, False), (True, False, False, False), (True, True, False, False),
    (False, False, True, False), (False, False, False, True), (False, False, True, True),
])
def test_visual_job_cuts_the_selected_clip_and_records_an_import(tmp_path, monkeypatch, web_on, refused, bad_caption, resume):
    from bti.draft.guard import Guard
    from bti.longjob import LongJobManager, PartError
    from bti.media import clips
    from bti.ops.log import ChangeLog
    from bti.picks import context, doc
    from bti.picks.auto import session
    from bti.visual import check, checkpoint

    root = tmp_path / "projects"
    root.mkdir()
    pdir = make_auto_project(root)
    view = context.narration_view(pdir)
    words, beats = [], []
    for chapter in view["chapters"]:
        for line in chapter["beats"]:
            start = len(words)
            for word in line["text"].split():
                i = len(words)
                words.append({"w": word, "s": i * .8, "e": (i + 1) * .8})
            beats.append({"id": line["id"], "w0": start, "w1": len(words)})
    (pdir / "timing.json").write_text(json.dumps({"words": words, "beats": beats}), encoding="utf-8")

    stages, searches, imports = [], [], []
    sheet = pdir / "cache/clips/preview/sheet.jpg"
    sheet.parent.mkdir(parents=True)
    sheet.write_bytes(b"sheet")
    file = pdir / "media/clip.mp4"
    file.write_bytes(b"clip")
    caption = {"title": "restoration" if bad_caption else "Restoration", "by": "Alyona Nagel"}

    def fake_session(ws, **kwargs):
        ctx = json.loads((ws / "inputs/context.json").read_text())
        stages.append(ctx["mode"])
        if ctx["mode"] == "plan":
            moments = [{"id": f"m{i:04}", "line": b["id"], "w0": b["w0"], "w1": b["w1"], "about": None,
                        "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": "Toàn cảnh."}
                       for i, b in enumerate(beats)]
            moments[1]["show"] = {"want": "w1", "else": {"whole": True}}
            subject = {"id": "s1", "kind": "idea", "name": "Casting", "also": [], "strip": False, "sub": "", "shown_by": []}
            want = {"id": "w1", "subject": "s1", "kind": "clip", "search": "casting", "alt": [], "period": "then",
                    "status": "open", "picture": None, "tried": []}
            if refused:
                want["refused"] = ["aaaaaaaaaaa"]
            visual = {"schema": "bti.visual/1", "made_from": ctx["made_from"], "cast": [subject], "heads": [], "wanted": [want], "moments": moments}
            (ws / "out/visual.json").write_text(json.dumps(visual))
        else:
            want, = json.loads((ws / "inputs/wants.json").read_text())
            if want["candidates"]:
                candidate, = want["candidates"]
                assert (ws / candidate["sheet"]).read_bytes() == b"sheet"
                answer = {"pick": 1, "start": 5, "end": 11, "caption": caption,
                          "period": "later", "shows": ["s1"]}
            else:
                answer = {"pick": None}
            (ws / "out/choice.json").write_text(json.dumps({"w1": answer}))
        assert kwargs["check_fn"]() is None
        return SimpleNamespace(status="ok", retry_after_seconds=None)

    def free_search(project, query, beat, sources, limit, *, kind):
        assert kind == "video"
        searches.extend(sources)
        if not web_on and sources == ["commons"]:
            return {"items": [{"source": "commons", "source_id": "File:Foundry.mp4", "kind": "video"}]}
        return {"items": []}

    def fake_sheet(project, candidate, limited, now):
        candidate["clip_window"] = [4, 12]
        return sheet.relative_to(pdir).as_posix()

    def paid_search(project, query, limit):
        return {"items": [{"url": "https://youtu.be/aaaaaaaaaaa", "is_video": True}]}

    def import_clip(project, candidate, start, end):
        imports.append((candidate["source"], start, end))
        credit = {"source": candidate["source"], "source_start": start, "source_end": end}
        return {"asset_key": "restoration", "asset": {"file": "media/clip.mp4", "kind": "video", "title": "Restoration",
                                                       "width": 640, "height": 360, "duration": 6, "credit": credit}}

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected provider call")

    monkeypatch.setattr(session, "check_installed", lambda model: None)
    monkeypatch.setattr(session, "run_session", fake_session)
    monkeypatch.setattr(clips, "tool_status", lambda: {"available": True})
    def metadata(url, **kwargs):
        assert not refused, "refused videos must be skipped before preview"
        return {"title": "Casting", "duration": 20, "chapters": [{"title": "Casting", "start_time": 4, "end_time": 12}]}, []

    monkeypatch.setattr(clips, "video_metadata_with_cues", metadata)
    monkeypatch.setattr(clips, "fetch_section", lambda *a, **kw: {"sheet": sheet, "info": kw["info"],
                        "credit": {"title": "Casting film", "author": "Archive", "licence": "Demo", "flag": "unknown"}})
    manager = LongJobManager()
    manager.configure(projects_root=root)

    def run(importer):
        rec = job.start(pdir.name, pdir, manager=manager, web={"on": web_on, "max": 1, "search": unexpected},
                        guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
                        python=sys.executable, search=free_search, fetch_clip_sheet=fake_sheet,
                        clip_search=paid_search if web_on else unexpected, import_clip=importer)
        return manager.wait(rec["id"], 60)

    if resume:
        def interrupt(*args):
            raise PartError("test_interrupt", "Stop after choosing the clip")

        assert run(interrupt)["error_code"] == "test_interrupt"
        assert checkpoint.read(pdir)["parts"]["choose"]["state"]["choice"]["w1"]["caption"] == caption

    result = run(import_clip)
    assert result["state"] == "done", result
    if resume:
        assert result["result"]["resumed_from"] == "choose"
    assert result["result"]["web"]["searches"] == int(web_on)
    assert "commons" in searches
    if refused:
        want = store.load(pdir)["wanted"][0]
        assert (want["status"], want["picture"], want["refused"]) == ("none", None, ["aaaaaaaaaaa"])
        assert stages == ["plan", "choose"]
        assert not imports
        return
    assert stages == ["plan", "choose"] + (["choose"] if web_on else [])
    assert imports == [("youtube" if web_on else "commons", 5, 11)]
    visual = store.load(pdir)
    picks = doc.load(pdir)
    assert visual["wanted"][0]["picture"] == "restoration"
    asset = picks["assets"]["restoration"]
    assert asset["kind"] == "video" and asset["credit"]["source_end"] == 11
    refusals = [line for line in result["log_tail"] if "Bỏ chú thích" in line]
    if bad_caption:
        assert "caption" not in asset and "caption_by" not in asset
        assert len(refusals) == 1 and "w1" in refusals[0]
        issues = check.validate(visual, {"words": words, "beats": beats}, picks)
        assert [issue["level"] for issue in issues if issue.get("code") == "picture_no_caption"] == ["warning"]
    else:
        assert (asset["caption"], asset["caption_by"]) == ("Restoration", "Alyona Nagel")
        assert not refusals
    assert any("nhập clip" in change["note"] for change in ChangeLog(pdir).records("picks"))
    assert not sheet.exists()


def test_run_web_gives_clips_fresh_deadline_and_reserves_budget(tmp_path, monkeypatch):
    from bti.draft.guard import Guard
    from bti.longjob import LongJobManager
    from bti.media import clips
    from bti.picks import context
    from bti.picks.auto import search, session, webround

    root = tmp_path / "projects"
    root.mkdir()
    pdir = make_auto_project(root)
    view = context.narration_view(pdir)
    words, beats = [], []
    for chapter in view["chapters"]:
        for line in chapter["beats"]:
            start = len(words)
            for word in line["text"].split():
                i = len(words)
                words.append({"w": word, "s": i * .8, "e": (i + 1) * .8})
            beats.append({"id": line["id"], "w0": start, "w1": len(words)})
    (pdir / "timing.json").write_text(json.dumps({"words": words, "beats": beats}), encoding="utf-8")

    now = {"t": 100.0}
    observed = {}

    def fake_session(ws, **kwargs):
        ctx = json.loads((ws / "inputs/context.json").read_text())
        if ctx["mode"] == "plan":
            moments = [{"id": f"m{i:04}", "line": b["id"], "w0": b["w0"], "w1": b["w1"], "about": None,
                        "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": "Toàn cảnh."}
                       for i, b in enumerate(beats)]
            moments[1]["show"] = {"want": "w_img", "else": {"whole": True}}
            moments[2]["show"] = {"want": "w_clip", "else": {"whole": True}}
            visual = {
                "schema": "bti.visual/1", "made_from": ctx["made_from"], "heads": [],
                "cast": [{"id": "s1", "kind": "work", "name": "Foundry", "also": [], "strip": False, "sub": "", "shown_by": []}],
                "wanted": [
                    {"id": "w_img", "subject": "s1", "kind": "work", "search": "foundry painting", "alt": [], "period": "then",
                     "status": "open", "picture": None, "tried": []},
                    {"id": "w_clip", "subject": "s1", "kind": "clip", "search": "casting metal", "alt": [], "period": None,
                     "status": "open", "picture": None, "tried": []},
                ],
                "moments": moments,
            }
            (ws / "out/visual.json").write_text(json.dumps(visual))
        else:
            (ws / "out/choice.json").write_text(json.dumps({"w_img": {"pick": None}, "w_clip": {"pick": None}}))
        return SimpleNamespace(status="ok", retry_after_seconds=None)

    def fake_image_round2(pdir, requests, found, first, *, web, **kw):
        observed["img_max_during_round2"] = web.max
        # Advance clock past the image search deadline to verify clip round 2 gets a fresh clock.
        now["t"] += search.SEARCH_SECONDS + 120.0
        found.setdefault("round2", {"searched": False, "wants": [], "map": {}, "budget": []})["searched"] = True
        return found

    def fake_clip_round2(pdir, requests, found, first, *, web, time_left, **kw):
        observed["clip_max_during_round2"] = web.max
        observed["clip_time_left"] = time_left()

    monkeypatch.setattr(session, "check_installed", lambda model: None)
    monkeypatch.setattr(session, "run_session", fake_session)
    monkeypatch.setattr(webround, "search_round_two", fake_image_round2)
    monkeypatch.setattr(clips, "tool_status", lambda: {"available": True})
    from bti.picks.auto import clips as auto_clips
    monkeypatch.setattr(auto_clips, "search_round_two", fake_clip_round2)

    manager = LongJobManager()
    manager.configure(projects_root=root)
    rec = job.start(pdir.name, pdir, manager=manager,
                    web={"on": True, "max": 10, "search": lambda *a, **kw: {"items": []}},
                    guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
                    python=sys.executable, clock=lambda: now["t"],
                    search=lambda *a, **kw: {"items": []}, wiki_search=lambda *a, **kw: {"items": []})
    result = manager.wait(rec["id"], 60)
    assert result["state"] == "done", result
    assert observed["img_max_during_round2"] == 8          # 2 reserved for 1 open clip want
    assert observed["clip_max_during_round2"] == 10        # reserve released for clips
    assert observed["clip_time_left"] == pytest.approx(search.SEARCH_SECONDS, abs=1.0)
