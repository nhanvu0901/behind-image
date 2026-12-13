import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "output"))

from output_helpers import Project

from bti.editor.app import create_app
from bti.output import hooks
from bti.picks.auto import session
from bti.thumbnail import helper, store

PROMPT = """Attach a photograph of the painting if the image model accepts uploads.
Create a YouTube thumbnail at 1280 x 720 pixels with a 16:9 aspect ratio and leave the lower right clear for the duration. Use The Dutch Portrait by Jan Vermeer, 1665. Enlarge the mirror above the woman's shoulder on the left two thirds of the frame. Keep the rest as the darkest background from the same painting. Set “Nobody Knows Her” on two lines in warm white serif lettering with Knows larger. Keep the original colours and brushwork. Use no extra text, arrows, red circles, logos, or figures."""
ANSWER = {"detail": "MIRROR", "detail_words": "the mirror above the woman's shoulder", "headline": "Nobody Knows Her",
          "key": "Knows", "lines": ["b0002"], "prompt": PROMPT, "why": "Chi tiết đến từ lời dẫn."}


def test_checker_requires_known_regions_citations_and_the_requested_format():
    thumb = {"regions": [{"name": "MIRROR", "what": "A mirror"}], "youtube_title": "Who Is Beside the Mirror?"}
    lines = {"b0002": "Nobody knows her name."}
    assert helper.check_answer(ANSWER, lines, thumb) == ANSWER
    for change in ({"detail": "FAKE"}, {"lines": []}, {"lines": ["b9999"]}, {"key": "Other"},
                   {"headline": "Mirror Was Stolen"}, {"prompt": PROMPT[:30]}, {"prompt": PROMPT.replace("16:9", "4:3")},
                   {"prompt": PROMPT.replace("“Nobody Knows Her”", "a headline")}, {"why": "A mirror."}):
        with pytest.raises(helper.PromptError):
            helper.check_answer({**ANSWER, **change}, lines, thumb)
    no_headline = {**ANSWER, "headline": "", "key": "", "lines": [],
                   "prompt": PROMPT.replace("Set “Nobody Knows Her” on two lines in warm white serif lettering with Knows larger.",
                                            "Leave the thumbnail free of any words or lettering.")}
    assert helper.check_answer(no_headline, lines, thumb)["headline"] == ""


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("BTI_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BTI_AGENTS_FILE", str(tmp_path / "agents.json"))
    monkeypatch.setenv("BTI_AGENT_CHOICES_FILE", str(tmp_path / "choices.json"))
    monkeypatch.setattr(hooks, "MIN_GAP", 0)
    p = Project(tmp_path).create().outline().approve_outline().narration().approve_narration().picks()
    app = create_app(projects_root=p.root, output_root=p.out, engine_module=None, media_module=None)
    with TestClient(app) as client:
        yield client, p
    hooks.flush()
    hooks.register(p.root, None)


def test_prompt_job_publishes_text_after_a_title_choice(project, monkeypatch):
    client, p = project
    path = f"/api/projects/{p.pid}"
    endpoint = path + "/export/thumbnail-prompt"
    assert client.post(endpoint).json()["code"] == "youtube_title_needed"
    waiting = next(a for a in client.get(path + "/state").json()["next_actions"] if a["id"] == "thumbnail.prompt")
    assert not waiting["ready"] and "youtube_title_needed" in waiting["needs"]
    assert not waiting["advances"] and not waiting["gate"]

    def fake_agent(root, **kwargs):
        task = (root / "TASK.md").read_text()
        assert "{{" not in task and "90 to 220 words" in task
        assert "Who Is Beside the Mirror?" in task
        workspace = json.loads((root / "inputs" / "thumbnail.json").read_text())
        assert workspace["regions"][0] == {"name": "MIRROR", "what": "Tấm gương trên tường"}
        (root / helper.OUT_FILE).write_text(json.dumps(ANSWER), encoding="utf-8")
        assert kwargs["check_fn"]() is None
        return session.Outcome(status="ok")

    monkeypatch.setattr(session, "check_installed", lambda _model: None)
    monkeypatch.setattr(session, "run_session", fake_agent)
    base = client.get(path + "/title").json()["rev"]
    chosen = client.put(path + "/title/choose", json={"base_rev": base, "text": "Who Is Beside the Mirror?"})
    assert chosen.status_code == 200
    posted = client.post(endpoint)
    assert posted.status_code == 200, posted.text
    job_url = "/api/longjobs/" + posted.json()["job_id"]
    for _ in range(200):
        status = client.get(job_url).json()
        if status["state"] not in ("queued", "waiting", "running"):
            break
        time.sleep(0.02)
    assert status["state"] == "done", status
    assert client.get(endpoint).json()["thumbnail_prompt"] == PROMPT
    assert client.get(path + "/state").json()["thumbnail_prompt"] == PROMPT
    file = p.out / p.key / store.OUTPUT_FILE
    assert file.read_text(encoding="utf-8") == PROMPT
    assert not (file.parent / "thumbnails").exists()

    assert client.put(path + "/title/choose", json={"base_rev": chosen.json()["rev"], "text": "A New Title"}).status_code == 200
    assert hooks.flush()
    assert client.get(endpoint).json()["thumbnail_prompt"] is None
    assert not file.exists()
