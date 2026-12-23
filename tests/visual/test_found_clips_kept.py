"""Check clip links, removals during repair, and asked / found / shown counts."""
import copy
import json

from bti.compose import compose
from bti.visual import check, repair
from bti.visual.helpers import clip_counts, relink_found_clips, unused_wants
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


def test_a_moment_that_still_shows_the_clip_by_its_key_gets_its_want_back():
    before, _, _ = clip_documents()
    before["moments"][1]["show"]["else"] = {"region": "FURNACE"}
    after = copy.deepcopy(before)
    after["moments"][1].update(id="m1b", show={"picture": "clip"})
    assert relink_found_clips(before, after) == []
    assert after["moments"][1]["show"] == {"want": "w1", "else": {"region": "FURNACE"}}


def test_a_split_line_keeps_the_model_views_and_marks_when_the_clip_is_taken_out():
    before, _, _ = clip_documents()
    before["moments"][1]["show"] = {"picture": "clip"}
    after = copy.deepcopy(before)
    first, second = dict(after["moments"][1]), dict(after["moments"][1])
    first.update(w1=first["w0"] + 3, show={"region": "FURNACE"}, move="push",
                 say=[{"point": [{"region": "FURNACE", "word": first["w0"] + 1}]}],
                 why="The furnace detail is clearer in the painting.")
    second.update(id="m1b", w0=first["w1"], show={"whole": True})
    after["moments"][1:2] = [first, second]
    answer = copy.deepcopy(after)
    finding, = relink_found_clips(before, after)
    assert after == answer
    assert finding["moment"] == "m1"
    assert finding["args"] == {"want": "w1", "why": first["why"]}
    assert relink_found_clips(after, copy.deepcopy(after)) == []


def test_the_clip_link_goes_back_only_when_that_does_not_add_blocking_issues():
    before, timing, picks = clip_documents()
    after = copy.deepcopy(before)
    after["moments"][1]["show"] = {"picture": "clip"}
    kept, issues = repair.keep_found_clips(before, after, lambda doc: validate(doc, timing, picks))
    assert kept["moments"][1]["show"] == before["moments"][1]["show"]
    assert not unused(issues)

    def worse(doc):
        issues = validate(doc, timing, picks)
        if "want" in doc["moments"][1]["show"]:
            issues.append({"rule": "x", "moment": None, "message": "bad"})
        return issues

    kept, _ = repair.keep_found_clips(before, after, worse)
    assert kept is after


def test_a_found_clip_taken_out_by_repair_stays_out_and_the_finding_carries_why(tmp_path):
    before, timing, picks = clip_documents()
    answer = repair.with_settled_shows(before)
    assert answer["moments"][1]["show"] == {"picture": "clip"}
    why = "The footage depicts a later process. Hold on the painting under this line."
    answer["moments"][1].update(show={"whole": True}, why=why)
    (tmp_path / "out").mkdir()
    (tmp_path / "out/visual.json").write_text(json.dumps(answer), encoding="utf-8")
    (tmp_path / "out/regions.json").write_text("{}", encoding="utf-8")
    visual, _, issues = repair.evaluate(tmp_path, before, timing, picks, facts={}, sources="")
    assert not check.blocking_issues(issues), issues
    assert visual == answer
    warning, = unused(issues)
    assert warning["args"]["want"] == "w1"
    finding, = [i for i in issues if i.get("code") == "clip_taken_out"]
    assert (finding["rule"], finding["level"], finding["moment"]) == ("V4", "review", "m1")
    assert finding["args"] == {"want": "w1", "why": why}
    assert why in finding["message"]

    board, _ = compose(visual, timing, picks, {"id": "gae"})
    assert not any(s["technique"] == "FOOT-01" for s in board["shots"])
    assert clip_counts(visual, board) == {"asked": 1, "found": 1, "shown": 0}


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


# ------------------------------------------------------------------------------------------------ the clip rules of the plan
def clip_codes(issues):
    return sorted(i["code"] for i in issues if i.get("code") in ("clips_too_few", "clips_too_many", "clips_in_a_row", "clip_in_opening", "clip_in_close"))


def full_video_documents(clip_count=2, *, duration=180.0, middle_count=12):
    """A full-length video (cold open + middle chapters + close) with `clip_count` spaced middle-chapter clips."""
    total = middle_count + 2
    step = duration / total
    words, beats, moments, wanted = [], [], [], []
    for i in range(total):
        first = len(words)
        tokens = f"Sentence number {i} talks about craft.".split()
        t0, t1 = i * step, (i + 1) * step
        wstep = (t1 - t0) / len(tokens)
        words.extend({"w": w, "s": t0 + j * wstep, "e": t0 + (j + 1) * wstep} for j, w in enumerate(tokens))
        chapter = "c0" if i == 0 else ("c2" if i == total - 1 else "c1")
        beats.append({"id": f"b{i}", "chapter": chapter, "w0": first, "w1": len(words)})
        moments.append({"id": f"m{i}", "line": f"b{i}", "w0": first, "w1": len(words), "about": None,
                        "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": f"Line {i}."})
    for k in range(clip_count):
        wid = f"w{k + 1}"
        wanted.append({"id": wid, "subject": "s1", "kind": "clip", "search": f"craft {k + 1}", "alt": [], "period": None,
                       "status": "open", "picture": None, "tried": []})
        moments[1 + 2 * k]["show"] = {"want": wid, "else": {"whole": True}}
    timing = {"duration": duration,
              "chapters": [{"id": "c0", "name": "Open", "role": "cold_open"},
                           {"id": "c1", "name": "Middle"},
                           {"id": "c2", "name": "Closing", "role": "closing"}],
              "beats": beats, "words": words}
    visual = {"schema": "bti.visual/1", "made_from": {"narration": "test", "timing": "test"},
              "cast": [{"id": "s1", "kind": "work", "name": "Foundry", "also": [], "strip": False, "sub": "", "shown_by": []}],
              "moments": moments, "wanted": wanted}
    picks = {"main_asset": "main", "assets": {"main": {"file": "media/painting.png", "width": 320, "height": 180, "regions": {}}}}
    return visual, timing, picks


def test_one_clip_in_a_middle_line_breaks_no_clip_rule():
    visual, timing, picks = clip_documents()
    assert clip_codes(validate(visual, timing, picks)) == []


def test_two_clips_in_a_row_and_a_clip_in_the_close_are_warnings():
    visual, timing, picks = clip_documents()
    second = dict(visual["wanted"][0], id="w2", picture="clip2")
    visual["wanted"].append(second)
    picks["assets"]["clip2"] = dict(picks["assets"]["clip"])
    visual["moments"][2]["show"] = {"want": "w2", "else": {"whole": True}}
    issues = validate(visual, timing, picks)
    codes = clip_codes(issues)
    assert "clips_in_a_row" in codes and "clip_in_close" in codes
    assert all(i["level"] == "warning" for i in issues if i.get("code") in codes)
    assert not check.blocking_issues([i for i in issues if i.get("code") in codes])


def test_more_than_six_clips_asked_is_a_warning_and_a_clip_with_no_footage_does_not_count():
    visual, timing, picks = clip_documents()
    for n in range(2, 8):
        visual["wanted"].append(dict(visual["wanted"][0], id=f"w{n}", status="open", picture=None))
    issue, = [i for i in validate(visual, timing, picks) if i.get("code") == "clips_too_many"]
    assert issue["level"] == "warning" and issue["args"]["max"] == 6
    visual["wanted"][-1]["status"] = "none"
    assert "clips_too_many" not in clip_codes(validate(visual, timing, picks))


def test_full_video_requires_two_to_six_clips_during_planning_and_warns_after(tmp_path):
    def write_plan_workspace(root, visual, timing, picks):
        (root / "inputs").mkdir(parents=True, exist_ok=True)
        (root / "out").mkdir(parents=True, exist_ok=True)
        (root / "inputs/context.json").write_text(json.dumps({"mode": "plan", "made_from": visual["made_from"]}))
        (root / "inputs/timing.json").write_text(json.dumps(timing))
        (root / "inputs/picks.json").write_text(json.dumps(picks))
        (root / "out/visual.json").write_text(json.dumps(visual))

    # 1 clip on a full video: warning in validate(), blocking ERROR in planning run_check().
    visual, timing, picks = full_video_documents(clip_count=1)
    issue, = [i for i in validate(visual, timing, picks) if i.get("code") == "clips_too_few"]
    assert issue["level"] == "warning" and issue["args"] == {"clips": ["w1"], "min": 2, "max": 6}
    assert not check.blocking_issues([issue])
    ws1 = tmp_path / "one_clip"
    write_plan_workspace(ws1, visual, timing, picks)
    rep1 = check.run_check(ws1)
    assert not rep1["ok"]
    plan_issue, = [i for i in rep1["issues"] if i.get("code") == "clips_too_few"]
    assert "level" not in plan_issue

    # 2 to 6 clips on a full video: no clips_too_few / clips_too_many.
    for count in (2, 3, 4, 5, 6):
        v, t, p = full_video_documents(clip_count=count, middle_count=max(12, count * 2))
        assert clip_codes(validate(v, t, p)) == []
        ws_ok = tmp_path / f"ok_{count}"
        write_plan_workspace(ws_ok, v, t, p)
        rep_ok = check.run_check(ws_ok)
        assert not [i for i in rep_ok["issues"] if i.get("code") in ("clips_too_few", "clips_too_many")]

    # 7 clips on a full video: blocking ERROR during planning.
    v7, t7, p7 = full_video_documents(clip_count=7, middle_count=15)
    ws7 = tmp_path / "seven_clips"
    write_plan_workspace(ws7, v7, t7, p7)
    rep7 = check.run_check(ws7)
    assert not rep7["ok"]
    plan_many, = [i for i in rep7["issues"] if i.get("code") == "clips_too_many"]
    assert "level" not in plan_many

    # If one of two clips is not found after search (status == "none"), validate() warns without blocking repair/refuse-clip.
    v2, t2, p2 = full_video_documents(clip_count=2)
    v2["wanted"][1]["status"] = "none"
    after_issue, = [i for i in validate(v2, t2, p2) if i.get("code") == "clips_too_few"]
    assert after_issue["level"] == "warning"
    assert not check.blocking_issues([after_issue])
