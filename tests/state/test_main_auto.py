"""Readiness of free main painting selection in the picks step."""
import json

from bti.editor.state_api import build_state
from bti.picks import doc
from picks_helpers import make_project
from state_helpers import action


def test_main_auto_advances_until_main_is_set(root):
    proj = make_project(root)
    path = proj / "project.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "pipeline": "visual"}))
    state = build_state(root, proj.name)
    main = action(state, "picks.main_auto")
    assert main["ready"] and main["advances"] and not main["uses_model"] and main["cost"] is None
    assert "main_asset" in action(state, "visual.plan")["needs"]

    picks = doc.empty()
    picks["assets"]["MAIN"] = {"file": "media/main.jpg", "kind": "image"}
    picks["main_asset"] = "MAIN"
    doc.save(proj, picks)
    main = action(build_state(root, proj.name), "picks.main_auto")
    assert not main["ready"] and not main["advances"]
