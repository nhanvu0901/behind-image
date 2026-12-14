import pytest

from bti.script import generate, validate, versions
from bti.script.providers import mock
from run_helpers import P, actions_of, run_to_end, set_auto


@pytest.mark.parametrize(("pick", "approved"), [("B", True), ("A", False)])
def test_automatic_narration_gate_reads_only_the_winners_issues(client, world, tmp_path, monkeypatch, pick, approved):
    world.build("outline_waiting")
    outline_rev = client.get(P + "/outline").json()["rev"]
    assert client.post(P + "/outline/approve", json={"rev": outline_rev}).status_code == 200
    agent = client.get(P + "/agent").json()
    assert client.put(P + "/agent", json={"base_rev": agent["rev"], "narration_versions": 2}).status_code == 200
    set_auto(client, enabled=True, gates={"narration": True})

    (tmp_path / versions.PROMPT_FILE).write_text("Compare both versions and return a JSON pick.", encoding="utf-8")
    original_prompt = versions.judge_prompt
    monkeypatch.setattr(versions, "judge_prompt", lambda *a, **kw: original_prompt(*a, root=tmp_path))
    monkeypatch.setattr(versions, "assign_labels", lambda: {"A": "first", "B": "second"})

    original_writer = generate.run_narration
    first_rev = None

    def remember_first(*args, **kwargs):
        nonlocal first_rev
        narration = original_writer(*args, **kwargs)
        if kwargs.get("target") is None:
            first_rev = narration.rev()
        return narration

    warning = validate.issue("warning", "source_talk", "The first draft talks about the books.")
    monkeypatch.setattr(generate, "run_narration", remember_first)
    monkeypatch.setattr(validate, "validate_narration", lambda n, *a, **kw: [warning] if n.rev() == first_rev else [])
    mock.set_judge_canned(['{"pick":"%s","reasons":["A clear ending"],"weak_points_of_pick":[]}' % pick])
    try:
        _, run = run_to_end(client, until="script")
    finally:
        mock.set_judge_canned([])

    saved = client.get(P + "/narration").json()
    alt = client.get(P + "/narration/alt").json()
    assert saved["approved"] == approved
    if approved:
        assert run["reason"] == "until_reached"
        assert actions_of(run) == ["narration.generate", "narration.approve"]
        assert saved["issues"] == [] and alt["issues"] == [warning]
    else:
        assert run["reason"] == "quality_warning" and run["result"]["gate"] == "narration"
        assert actions_of(run) == ["narration.generate"]
        assert saved["issues"] == [warning] and alt["issues"] == []


def test_narration_generation_warnings_do_not_stop_the_automatic_gate():
    from bti.auto_run import checks

    issues = [validate.issue("warning", code, code) for code in versions.WARNING_CODES]
    _, stopping, tolerated = checks.vet("narration", issues)
    assert stopping == []
    assert {item["code"] for item in tolerated} == set(versions.WARNING_CODES)
