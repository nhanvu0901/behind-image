from bti.auto_run.loop import Reply

from run_helpers import Scripted, act, made_state
from test_loop import PID, exported, posts, run_loop


def test_thumbnail_failure_after_export_is_logged_and_does_not_prevent_render(tmp_path):
    caption = act("thumbnail.caption", step="export", cost={"kind": "model"}, advances=False)
    make = act("thumbnail.make", step="export", cost={"kind": "machine_time"}, advances=False)
    export = act("export.start", step="export")
    ready = {**exported(), "next_actions": [caption, make], "thumbnail": {"caption": False}}
    transport = Scripted(PID, [made_state([export]), ready, ready, ready], posts={
        export["path"]: Reply(200, {}),
        caption["path"]: Reply(422, {"code": "caption_invalid"}),
        make["path"]: Reply(200, {"variants": {"whole": {"file": "whole.jpg"}}}),
    })

    result, _, log = run_loop(tmp_path, transport)

    assert result["reason"] == "exported"
    assert [path for path, _ in posts(transport)] == [export["path"], caption["path"], make["path"]]
    assert result["thumbnail_failures"][0]["code"] == "caption_invalid"
    assert log.rec["steps"][-2]["ok"] is False


def test_existing_caption_is_kept_and_thumbnail_render_is_still_attempted(tmp_path):
    caption = act("thumbnail.caption", step="export", cost={"kind": "model"}, advances=False)
    make = act("thumbnail.make", step="export", cost={"kind": "machine_time"}, advances=False)
    ready = {**exported(), "next_actions": [caption, make], "thumbnail": {"caption": True}}
    transport = Scripted(PID, [ready, ready], posts={
        make["path"]: Reply(200, {"variants": {"caption": {"reason": "caption_no_quiet_slot"}}}),
    })

    result, _, _ = run_loop(tmp_path, transport)

    assert [path for path, _ in posts(transport)] == [make["path"]]
    assert result["reason"] == "exported"
    assert result["thumbnail_omissions"] == [{"variant": "caption", "code": "caption_no_quiet_slot"}]
