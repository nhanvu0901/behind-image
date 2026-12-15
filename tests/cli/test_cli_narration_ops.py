"""Brief 8: the narration's `replace_text` and `set_facts` through POST /api/projects/{pid}/narration/ops and `bti ops <project> narration`,
with the dry run, the change log (`bti changes`, `bti undo`), the stale revision and the refusal while the narration is approved and voiced."""
import json

import pytest

from cli_helpers import AppTransport, run_bti
from bti.script import store

CRITICS = "Religious critics have looked at this very counter and seen the Godeberta legend in it."
FIXED = "This counter may also tell the Godeberta legend."


@pytest.fixture()
def narr_app(root, make_client):
    """The fixture project of the operations tests (outline and narration of six beats b0001..b0006, facts f01 and f02), with beat b0003
    rewritten to a line that leans on "critics" (an `attribution_phrase` warning)."""
    from ops_helpers import PID, make_project
    d = make_project(root)
    n = store.load_narration(d)
    hit = n.find_beat("b0003")
    hit[0].beats[hit[1]].text = CRITICS + " The rest of the line stays."
    store.save_narration(d, n)
    return make_client(), PID, d


def url(pid):
    return "/api/projects/%s/narration" % pid


def flags(payload, code, beat):
    return [i for i in payload["issues"] if i.get("code") == code and i.get("beat") == beat]


def text_of(d, bid):
    n = store.load_narration(d)
    hit = n.find_beat(bid)
    return hit[0].beats[hit[1]].text


def test_replace_text_through_the_route_answers_the_new_issues_and_logs_the_batch(narr_app):
    c, pid, d = narr_app
    cur = c.get(url(pid)).json()
    assert flags(cur, "attribution_phrase", "b0003")
    r = c.post(url(pid) + "/ops", json={"base_rev": cur["rev"], "actor": "agent:test-model", "note": "one sentence",
                                        "ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}]})
    assert r.status_code == 200, r.json()
    a = r.json()
    assert not flags(a, "attribution_phrase", "b0003")                 # the warning that stopped the run is gone at once
    assert a["rev"] != cur["rev"] and a["applied"] == 1 and a["batch"] == "batch_0001" and a["dry_run"] is False
    assert a["changes"][0]["old"] == CRITICS and a["changes"][0]["new"] == FIXED and a["changes"][0]["target"] == {"beat": "b0003"}
    assert text_of(d, "b0003") == FIXED + " The rest of the line stays."
    log = c.get("/api/projects/%s/changes?doc=narration" % pid).json()["changes"]
    assert log[0]["batch"] == "batch_0001" and log[0]["doc"] == "narration" and log[0]["actor"] == "agent:test-model"
    assert log[0]["note"] == "one sentence" and log[0]["touched"] == ["beat:b0003"]


def test_a_stale_base_revision_is_refused_and_writes_nothing(narr_app):
    c, pid, d = narr_app
    before = (d / "script" / "narration.json").read_bytes()
    r = c.post(url(pid) + "/ops", json={"base_rev": "0" * 40, "ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}]})
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    assert (d / "script" / "narration.json").read_bytes() == before


def test_a_batch_with_one_bad_operation_writes_nothing(narr_app):
    c, pid, d = narr_app
    rev = c.get(url(pid)).json()["rev"]
    before = (d / "script" / "narration.json").read_bytes()
    r = c.post(url(pid) + "/ops", json={"base_rev": rev, "ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED},
                                                                 {"op": "set_facts", "beat": "b0003", "facts": ["f47"]}]})
    assert r.status_code == 422 and r.json()["code"] == "op_invalid" and "f47" in r.json()["detail"] and r.json()["op_index"] == 1
    assert (d / "script" / "narration.json").read_bytes() == before
    assert c.get("/api/projects/%s/changes" % pid).json()["changes"] == []


def test_set_facts_through_the_route(narr_app):
    c, pid, d = narr_app
    rev = c.get(url(pid)).json()["rev"]
    r = c.post(url(pid) + "/ops", json={"base_rev": rev, "ops": [{"op": "set_facts", "beat": "b0003", "facts": ["f02"]}]})
    assert r.status_code == 200 and r.json()["results"][0] == {"id": "b0003", "before": ["f01"], "after": ["f02"]}
    n = store.load_narration(d)
    assert n.find_beat("b0003")[0].beats[0].facts == ["f02"]


def test_dry_run_of_the_route_answers_the_change_and_writes_nothing(narr_app):
    c, pid, d = narr_app
    cur = c.get(url(pid)).json()
    before = (d / "script" / "narration.json").read_bytes()
    r = c.post(url(pid) + "/ops", json={"base_rev": cur["rev"], "dry_run": True, "ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}]})
    a = r.json()
    assert r.status_code == 200 and a["dry_run"] is True and a["batch"] is None and a["rev"] == cur["rev"] and a["rev_after"] != cur["rev"]
    assert not flags(a, "attribution_phrase", "b0003")
    assert (d / "script" / "narration.json").read_bytes() == before


def test_replace_text_is_refused_while_the_narration_is_approved_and_voiced(root, make_client):
    from ops_helpers import PID, make_project
    d = make_project(root)                                    # its narration is approved against the approved outline
    c = make_client()
    cur = c.get(url(PID)).json()
    assert cur["approved"] is True
    (d / "audio").mkdir(exist_ok=True)
    (d / "audio" / "mix.m4a").write_bytes(b"not really audio")
    old = text_of(d, "b0001")                                 # the whole line: its sentences repeat, so only all of it occurs once
    r = c.post(url(PID) + "/ops", json={"base_rev": cur["rev"], "ops": [{"op": "replace_text", "beat": "b0001", "old": old, "new": "A new line."}]})
    assert r.status_code == 409 and r.json()["code"] == "narration_voiced" and r.json()["fix"].startswith("Regenerate the voice after the change")
    assert text_of(d, "b0001") == old
    ok = c.post(url(PID) + "/ops", json={"base_rev": cur["rev"], "ops": [{"op": "set_facts", "beat": "b0001", "facts": ["f01", "f02"]}]})
    assert ok.status_code == 200                              # the facts do not change what the voice says
    (d / "audio" / "mix.m4a").unlink()
    rev = ok.json()["rev"]
    free = c.post(url(PID) + "/ops", json={"base_rev": rev, "ops": [{"op": "replace_text", "beat": "b0001", "old": old, "new": "A new line."}]})
    assert free.status_code == 200 and free.json()["approved"] is False      # without a voice the edit is taken; the approval no longer stands


# ------------------------------------------------------------------------------------------------------------------- the command
def write_ops(tmp_path, data, name="ops.json"):
    f = tmp_path / name
    f.write_text(json.dumps(data), encoding="utf-8")
    return str(f)


def test_bti_ops_narration_dry_run_prints_the_change_and_writes_nothing(narr_app, tmp_path):
    c, pid, d = narr_app
    t = AppTransport(c)
    before = (d / "script" / "narration.json").read_bytes()
    f = write_ops(tmp_path, [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}])
    r = run_bti(t, "ops", pid, "narration", "--file", f, "--dry-run")
    assert r.code == 0, r
    lines = r.out.splitlines()
    assert lines[0].startswith("dry run: nothing was written; 1 operation(s) applied; revision ") and lines[1] == "changes:"
    assert "b0003" in lines[2] and CRITICS in lines[2] and FIXED in lines[2]
    assert (d / "script" / "narration.json").read_bytes() == before
    body = [x for x in t.log if x[1].endswith("/narration/ops")][0][2]
    assert body["dry_run"] is True and body["actor"] == "cli:bti" and body["base_rev"] == c.get(url(pid)).json()["rev"]


def test_bti_ops_narration_writes_and_bti_undo_takes_it_back(narr_app, tmp_path):
    c, pid, d = narr_app
    t = AppTransport(c)
    f = write_ops(tmp_path, {"ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}]})
    r = run_bti(t, "ops", pid, "narration", "--file", f, "--note", "gate warning")
    assert r.code == 0 and r.out.splitlines()[0].startswith("batch batch_0001 written; 1 operation(s) applied"), r
    assert text_of(d, "b0003").startswith(FIXED)
    log = run_bti(t, "changes", pid, "narration")
    assert log.code == 0 and log.out.splitlines()[1].split()[:3] == ["batch_0001", "narration", "cli:bti"] and "gate warning" in log.out
    u = run_bti(t, "undo", pid, "batch_0001")
    assert u.code == 0 and u.out.splitlines()[0].startswith("undone batch_0001; the undo is batch batch_0002"), u
    assert text_of(d, "b0003") == CRITICS + " The rest of the line stays."
    again = run_bti(t, "undo", pid, "batch_0001")
    assert again.code == 4 and again.err.splitlines()[0].startswith("refused: undo_conflict")


def test_undo_of_a_beat_changed_since_is_a_conflict(narr_app):
    c, pid, d = narr_app
    rev = c.get(url(pid)).json()["rev"]
    a = c.post(url(pid) + "/ops", json={"base_rev": rev, "ops": [{"op": "replace_text", "beat": "b0003", "old": CRITICS, "new": FIXED}]}).json()
    b = c.post(url(pid) + "/ops", json={"base_rev": a["rev"], "ops": [{"op": "replace_text", "beat": "b0003", "old": "also", "new": "perhaps"}]}).json()
    r = c.post("/api/projects/%s/changes/batch_0001/undo" % pid, json={"base_rev": b["rev"], "actor": "cli:bti"})
    assert r.status_code == 409 and r.json()["code"] == "undo_conflict" and r.json()["conflicts"][0]["batches"] == ["batch_0002"]
    ok = c.post("/api/projects/%s/changes/batch_0002/undo" % pid, json={"base_rev": b["rev"], "actor": "cli:bti"})
    assert ok.status_code == 200 and text_of(d, "b0003").startswith(FIXED)


def test_bti_schema_ops_narration_lists_every_operation(narr_app):
    c, pid, _ = narr_app
    t = AppTransport(c)
    r = run_bti(t, "schema", "ops", "narration")
    assert r.code == 0 and r.out.splitlines()[0].startswith("operations of the narration")
    for name in ("split", "merge", "drop", "insert", "move", "drop_chapter", "add_chapter", "order_like_outline", "replace_text", "set_facts"):
        assert "  %s: " % name in r.out
    j = run_bti(t, "schema", "ops", "narration", "--json").json
    assert j["replace_text"]["schema"]["required"] == ["op", "beat", "old", "new"] and j["set_facts"]["example"]["facts"] == ["f47"]
