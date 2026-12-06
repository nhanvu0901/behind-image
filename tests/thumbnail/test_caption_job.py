from types import SimpleNamespace

import pytest

from bti.editor.common import ApiError
from bti.thumbnail import helper, job
from bti.thumbnail.caption import CaptionError


def test_missing_template_is_reported_before_any_agent_can_run(tmp_path, monkeypatch):
    monkeypatch.setattr(job, "TEMPLATE", tmp_path / "missing.md")
    monkeypatch.setattr(job.title_inputs, "load", lambda *args: object())
    with pytest.raises(ApiError) as err:
        job.start(tmp_path, manager=None, actor="human")
    assert err.value.extra["code"] == "caption_template_missing"


def test_workspace_uses_template_fields_and_caption_schema(tmp_path, monkeypatch):
    monkeypatch.setattr(job.render, "caption_subject", lambda *args: ("clasped hands", "hands"))
    monkeypatch.setattr(job, "video_title", lambda *args: "Wives and Mirrors")
    inp = SimpleNamespace(outline={"thesis": "What happened?", "chapters": [{"id": "answer", "role": "answer"}]},
                          chapters=[{"id": "answer", "lines": [{"id": "b1", "text": "Somebody is absent."}]}],
                          identity={"title": "Painting", "artist": "Painter", "year": "1400"},
                          language="en", channel="Raking Light")
    template = "{{CHANNEL}} {{TITLE}} {{ARTIST}} {{YEAR}} {{VIDEO_TITLE}} {{SHOWS}} {{MIN_WORDS}} {{MAX_WORDS}} {{MAX_CHARS}} {{MAX_STEPS}} {{MAX_MINUTES}} {{CHECK_CMD}}"
    job.build_workspace(tmp_path, tmp_path, inp, template)
    prompt = (tmp_path / "TASK.md").read_text(encoding="utf-8")
    assert "{{" not in prompt
    assert "Raking Light Painting Painter 1400 Wives and Mirrors clasped hands 3 6 34 30 5" in prompt
    from bti.thumbnail.inputs import document
    thumb = document(tmp_path / "inputs" / "thumbnail.json")
    assert thumb["answer_thing"] == "hands"
    assert thumb["answer_text"] == "Somebody is absent."
    assert thumb["title_words"] == ["mirror", "wife"]


def test_agent_can_decline_but_must_cite_existing_lines_for_a_caption():
    answer = {"text": "", "why": "No additional fact.", "candidates": [], "lines": []}
    assert helper.check_answer(answer, {"b1": "Somebody is absent."}, "Wives and Mirrors") == {"text": ""}
    with pytest.raises(CaptionError) as err:
        helper.check_answer({**answer, "text": "Somebody is absent", "key": "absent", "break": 1, "lines": ["b2"]}, {"b1": "Somebody is absent."}, "Wives and Mirrors")
    assert err.value.code == "caption_line_unknown"


def test_caption_job_runs_one_session_and_keeps_only_caption_record(tmp_path, monkeypatch):
    from bti.output.fsutil import write_json
    from bti.thumbnail.caption import read_caption

    project = tmp_path / "painting"
    project.mkdir()
    inp = SimpleNamespace(outline={"thesis": "What happened?", "chapters": [{"id": "answer", "role": "answer"}]},
                          chapters=[{"id": "answer", "lines": [{"id": "b1", "text": "Somebody is absent."}]}],
                          identity={}, language="en", channel="Raking Light", narration_rev="rev1")
    monkeypatch.setattr(job.title_inputs, "load", lambda *args: inp)
    monkeypatch.setattr(job, "template_text", lambda: "{{CHECK_CMD}}")
    monkeypatch.setattr(job, "narration_view", lambda *args: {"approved": True})
    monkeypatch.setattr(job, "narration_rev", lambda *args: "rev1")
    monkeypatch.setattr(job.draft_run, "_resolve", lambda *args: SimpleNamespace(model="mock", public=lambda: {}))
    monkeypatch.setattr(job.session, "check_installed", lambda *_: None)
    turns = []

    def run_session(root, *, limits, check_fn, **kwargs):
        turns.append(limits.repairs)
        write_json(root / helper.OUT_FILE, {"text": "Somebody is absent", "key": "absent", "break": 1, "lines": ["b1"], "why": "The absence adds a clue.",
                                          "candidates": [{"text": "Somebody is absent", "key": "absent", "break": 1, "struck": ""}]})
        assert check_fn() is None
        return job.session.Outcome(status="ok", turns=1)

    class Manager:
        def active(self, *_):
            return None

        def start(self, *, parts, **kwargs):
            result = parts[0].run(SimpleNamespace(cancelled=lambda: False))
            return {"id": "fake", "result": result}

    monkeypatch.setattr(job.session, "run_session", run_session)
    record = job.start(project, manager=Manager(), actor="agent:auto", by_run=True)
    assert turns == [0]
    assert record["result"]["caption_explanation"] == "The absence adds a clue."
    assert read_caption(project)["text"] == "Somebody is absent"
    assert set(read_caption(project)) == {"text", "key", "break", "by", "at"}
