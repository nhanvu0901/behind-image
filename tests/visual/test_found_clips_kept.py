"""Brief 9 B.3: a FOUND clip is never lost between the search and the video.

The warning `wanted_unused` (blocking only while planning), the repair after the search and a review edit that put a dropped clip back on
its line, and the count of clips at the end of a run (asked / found / shown)."""
import copy
import json

from bti.compose import compose
from bti.visual import check, repair
from bti.visual.helpers import clip_counts, restore_found_clips, unused_wants
from bti.visual.validate import validate
from test_check import _region_workspace
from test_validation import valid


def clip_documents(seconds=6):
    """Three lines; the second one asked for a clip (w1), found as the 6-second video `clip`."""
    sentences = ["Look at this painting.", "The metal is cast in the old foundry.", "Return to the painting."]
    words, beats, moments = [], [], []
    for i, (sentence, start, end) in enumerate(zip(sentences, [0, 5, 15], [5, 15, 20])):
        first = len(words)
        tokens = sentence.split()
        step = (end - start) / len(tokens)
        words.extend({"w": w, "s": start + j * step, "e": start + (j + 1) * step} for j, w in enumerate(tokens))
        beats.append({"id": f"b{i}", "chapter": "c2" if i == 2 else "c1", "w0": first, "w1": len(words)})
        moments.append({"id": f"m{i}", "line": f"b{i}", "w0": first, "w1": len(words), "about": None,
                        "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": sentence})
    moments[1]["show"] = {"want": "w1", "else": {"whole": True}}
    timing = {"duration": 20, "chapters": [{"id": "c1", "name": "The Foundry"}, {"id": "c2", "name": "Closing"}], "beats": beats, "words": words}
    want = {"id": "w1", "subject": "s1", "kind": "clip", "search": "casting", "alt": [], "period": None, "status": "found",
            "picture": "clip", "tried": []}
    visual = {"schema": "bti.visual/1", "made_from": {"narration": "test", "timing": "test"},
              "cast": [{"id": "s1", "kind": "work", "name": "Foundry", "also": [], "strip": False, "sub": "", "shown_by": []}],
              "moments": moments, "wanted": [want]}
    video = {"kind": "video", "file": "media/clip.mp4", "title": "Imported footage", "caption": "Casting Film", "caption_by": "Dir: Alice Smith, 1920", "width": 320, "height": 180, "duration": seconds,
             "credit": {"title": "Foundry Film", "author": "Example Archive", "source": "youtube",
                        "source_url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "source_start": 12.0, "source_end": 12.0 + seconds}}
    picks = {"main_asset": "main", "assets": {"main": {"file": "media/painting.png", "width": 320, "height": 180, "regions": {}},
                                             "clip": video}}
    return visual, timing, picks


def unused(issues):
    return [i for i in issues if i.get("code") == "wanted_unused"]


# ---------------------------------------------------------------------------------------------------------------- the warning
def test_a_found_clip_no_moment_shows_is_a_warning_that_does_not_block():
    visual, timing, picks = clip_documents()
    assert not unused(validate(visual, timing, picks))
    visual["moments"][1]["show"] = {"whole": True}
    issue, = unused(validate(visual, timing, picks))
    assert (issue["rule"], issue["level"], issue["args"]) == ("V4", "warning", {"want": "w1", "kind": "clip", "status": "found"})
    assert "the clip found for this want is shown by no moment" in issue["message"]
    assert issue not in check.blocking_issues([issue])


def test_a_moment_that_shows_the_found_picture_by_its_key_uses_the_want():
    visual, timing, picks = clip_documents()
    visual["moments"][1]["show"] = {"picture": "clip"}
    assert unused_wants(visual) == []


def test_an_open_want_no_moment_shows_says_use_it_or_remove_it():
    doc = valid()
    doc["wanted"] = [{"id": "w9", "subject": doc["cast"][0]["id"], "kind": "place", "search": "a river", "alt": [], "period": None,
                      "status": "open", "picture": None, "tried": []}]
    issue, = unused(validate(doc, {"words": [{"w": w, "s": i, "e": i + 1} for i, w in enumerate("A river flows towards Bruges.".split())],
                                   "beats": [{"id": "b1", "w0": 0, "w1": 5}]}))
    assert "or remove it from wanted" in issue["message"]


def test_while_planning_the_check_refuses_a_want_no_moment_shows(tmp_path):
    doc = valid()
    doc["wanted"] = [{"id": "w9", "subject": doc["cast"][0]["id"], "kind": "place", "search": "a river", "alt": [], "period": None,
                      "status": "open", "picture": None, "tried": []}]
    _region_workspace(tmp_path, doc, {})
    report = check.run_check(tmp_path)
    assert not report["ok"]
    issue, = unused(report["issues"])
    assert "level" not in issue


# ---------------------------------------------------------------------------------------------------------------- putting it back
def test_a_moment_that_still_shows_the_clip_by_its_key_gets_its_want_back():
    before, _, _ = clip_documents()
    after = copy.deepcopy(before)
    after["moments"][1].update(id="m1b", show={"picture": "clip"})
    notes = restore_found_clips(before, after)
    assert notes == [{"want": "w1", "moment": "m1b", "action": "relinked", "dropped_marks": 0}]
    assert after["moments"][1]["show"] == {"want": "w1", "else": {"whole": True}}


def test_a_rewritten_line_gets_the_clip_back_on_its_plain_moment_without_marks_on_the_painting():
    before, _, _ = clip_documents()
    after = copy.deepcopy(before)
    first, second = dict(after["moments"][1]), dict(after["moments"][1])
    first.update(id="m1a", w1=first["w0"] + 3, show={"region": "FURNACE"}, move="push",
                 say=[{"point": [{"region": "FURNACE", "word": first["w0"] + 1}]}])
    second.update(id="m1b", w0=first["w1"], show={"pair": [{"whole": True}, {"region": "FURNACE"}]})
    after["moments"][1:2] = [first, second]
    notes = restore_found_clips(before, after)
    assert notes == [{"want": "w1", "moment": "m1a", "action": "placed", "dropped_marks": 1}]
    m1a = after["moments"][1]
    assert m1a["show"] == {"want": "w1", "else": {"region": "FURNACE"}} and m1a["say"] == [] and m1a["move"] == "push"


def test_a_line_left_with_no_plain_moment_is_not_given_the_clip():
    before, _, _ = clip_documents()
    after = copy.deepcopy(before)
    after["moments"][1]["show"] = {"pair": [{"whole": True}, {"region": "FURNACE"}]}
    assert restore_found_clips(before, after)[0]["action"] == "not_placed"
    assert after["moments"][1]["show"] == {"pair": [{"whole": True}, {"region": "FURNACE"}]}


def test_the_clip_goes_back_only_when_that_does_not_add_blocking_issues():
    before, timing, picks = clip_documents()
    after = copy.deepcopy(before)
    after["moments"][1]["show"] = {"whole": True}
    kept, issues = repair.keep_found_clips(before, after, lambda doc: validate(doc, timing, picks))
    assert kept["moments"][1]["show"] == {"want": "w1", "else": {"whole": True}}
    assert [i["code"] for i in issues if i.get("code") in ("clip_restored", "wanted_unused")] == ["clip_restored"]
    worse = lambda doc: validate(doc, timing, picks) + ([{"rule": "x", "moment": None, "message": "bad"}] if "want" in doc["moments"][1]["show"] else [])
    kept, issues = repair.keep_found_clips(before, after, worse)
    assert kept is after and unused(issues)


def test_the_repair_after_the_search_cannot_lose_the_found_clip(tmp_path):
    before, timing, picks = clip_documents()
    answer = repair.with_settled_shows(before)
    assert answer["moments"][1]["show"] == {"picture": "clip"}
    answer["moments"][1]["show"] = {"whole": True}                  # the repair model rewrote the clip's view
    (tmp_path / "out").mkdir()
    (tmp_path / "out/visual.json").write_text(json.dumps(answer), encoding="utf-8")
    (tmp_path / "out/regions.json").write_text("{}", encoding="utf-8")
    visual, additions, issues = repair.evaluate(tmp_path, before, timing, picks, facts={}, sources="")
    assert not check.blocking_issues(issues), issues
    assert visual["moments"][1]["show"] == {"want": "w1", "else": {"whole": True}}
    assert any(i.get("code") == "clip_restored" for i in issues) and not unused(issues)

    board, _ = compose(visual, timing, picks, {"id": "gae"})
    shot, = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    assert shot["slots"] == {"footage": {"asset": "clip"}}
    assert clip_counts(visual, board) == {"asked": 1, "found": 1, "shown": 1}


def test_the_counts_say_when_a_found_clip_is_not_shown():
    visual, timing, picks = clip_documents()
    visual["moments"][1]["show"] = {"whole": True}
    board, _ = compose(visual, timing, picks, {"id": "gae"})
    assert clip_counts(visual, board) == {"asked": 1, "found": 1, "shown": 0}
    visual["wanted"].append({**visual["wanted"][0], "id": "w2", "status": "none", "picture": None})
    assert clip_counts(visual, None) == {"asked": 2, "found": 1, "shown": 0}


# ---------------------------------------------------------------------------------------------------------------- the trace of a project
def test_the_trace_names_the_save_that_left_the_clip_unshown(tmp_path, capsys):
    from bti.visual import clip_trace
    from bti.visual.store import revision

    planned, _, _ = clip_documents()
    planned["wanted"][0].update(status="open", picture=None)
    found, _, _ = clip_documents()
    reviewed = copy.deepcopy(found)
    reviewed["moments"][1]["show"] = {"whole": True}
    history = tmp_path / "history"
    history.mkdir()
    (history / "visual_1.json").write_text(json.dumps(planned))
    (history / "visual_2.json").write_text(json.dumps(found))
    (tmp_path / "visual.json").write_text(json.dumps(reviewed))
    (history / "visual_change_3.json").write_text(json.dumps({"actor": "agent:review", "note": "review pass",
                                                              "before": revision(found), "after": revision(reviewed)}))
    report = clip_trace.trace(tmp_path)
    clip, = report["clips"]
    assert [(h["status"], h["moments"]) for h in clip["history"]] == [("open", ["m1"]), ("found", ["m1"]), ("found", [])]
    assert clip["lost"]["file"] == "visual.json" and clip["lost"]["change"]["actor"] == "agent:review"
    assert report["counts"] == {"asked": 1, "found": 1, "shown": 0}
    assert clip_trace.main([str(tmp_path)]) == 0
    assert "FIRST FOUND AND SHOWN BY NO MOMENT: visual.json, saved by agent:review" in capsys.readouterr().out
