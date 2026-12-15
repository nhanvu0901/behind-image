import json

import pytest

from bti import auto


@pytest.mark.parametrize("old_gates", [None, {}, {"leftovers": False}, {"leftovers": True}])
def test_leftovers_default_for_new_and_legacy_projects(tmp_path, old_gates):
    path = auto.project_file(tmp_path)
    if old_gates is not None:
        path.write_text(json.dumps({"schema": "bti.auto/1", "enabled": True, "gates": old_gates}), encoding="utf-8")
    before = path.read_bytes() if path.is_file() else None
    view = auto.view(tmp_path)
    assert view["gates"]["leftovers"] is True
    assert (path.read_bytes() if path.is_file() else None) == before
    auto.update(tmp_path, {"enabled": True, "gates": {"picks": False}}, view["rev"])
    doc, _ = auto.read_project(tmp_path)
    assert auto.gate_allowed(doc, "leftovers")
    assert auto.gate_allowed(doc, "leftovers", manual=True) is (old_gates == {"leftovers": True})


def test_owner_can_switch_leftovers_off_then_explicitly_on(tmp_path):
    auto.update(tmp_path, {"enabled": True}, auto.view(tmp_path)["rev"])
    before = auto.view(tmp_path)
    assert before["gates"]["leftovers"] is True
    off = auto.update(tmp_path, {"gates": {"leftovers": False}}, before["rev"])
    later = auto.update(tmp_path, {"spend": {"model": False}}, off["rev"])
    assert later["gates"]["leftovers"] is False
    assert not auto.gate_allowed(auto.read_project(tmp_path)[0], "leftovers")
    on = auto.update(tmp_path, {"gates": {"leftovers": True}}, later["rev"])
    assert on["gates"]["leftovers"] is True
    assert auto.gate_allowed(auto.read_project(tmp_path)[0], "leftovers", manual=True)
