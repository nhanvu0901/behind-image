import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

engine = pytest.importorskip("bti.engine.api")

from bti.editor.app import create_app  # noqa: E402
from bti.engine.base import Ctx, tag_asset  # noqa: E402

API = "/api/projects/layout"


@pytest.fixture()
def project(tmp_path):
    d = tmp_path / "layout"
    d.mkdir()
    image = d / "painting.png"
    Image.new("RGB", (1920, 1080), "grey").save(image)
    (d / "timing.json").write_text(json.dumps({"duration": 10, "words": []}), encoding="utf-8")
    (d / "storyboard.json").write_text(json.dumps({
        "schema": "bti.storyboard/1", "project": "layout", "style": "gae",
        "canvas": {"w": 1920, "h": 1080, "fps": 30}, "end": {"t": 10},
        "assets": {"painting": {"kind": "image", "file": image.name, "width": 1920, "height": 1080}},
        "shots": [{
            "id": "card", "start": {"t": 0}, "technique": "ID-BRAND-04",
            "slots": {"image": {"asset": "painting"}}, "intent": "structure",
            "params": {"text": "RAKING LIGHT", "title": "A Title", "subtitle": "Painter, 1600"},
        }],
    }), encoding="utf-8")
    with TestClient(create_app(tmp_path, engine_module=engine, media_module=None)) as client:
        yield client, image


def test_identity_layout_is_only_compiled_again_after_a_render_input_changes(project, monkeypatch):
    client, image = project
    original = engine.Project.identity_text_issues
    checked = []

    def inspect(self, storyboard, *, resolved):
        checked.append(storyboard)
        return original(self, storyboard, resolved=resolved)

    monkeypatch.setattr(engine.Project, "identity_text_issues", inspect)
    first = client.get(API)
    second = client.get(API)
    assert first.status_code == second.status_code == 200
    assert not [i for i in first.json()["issues"] if i["level"] == "error"]
    assert len(checked) == 1
    Image.new("RGB", (1920, 1080), "blue").save(image)
    after = client.get(API)
    assert after.status_code == 200
    assert len(checked) == 2 and after.json()["render_key"] != first.json()["render_key"]


@pytest.mark.parametrize("missing", [False, True])
def test_bad_card_assets_are_reported_without_compiling_layout(project, monkeypatch, missing):
    client, image = project
    if missing:
        image.unlink()
    else:
        image.write_bytes(b"damaged")

    def unexpected(*args, **kwargs):
        pytest.fail("validation already detects the damaged asset")

    monkeypatch.setattr(engine.Project, "identity_text_issues", unexpected)
    r = client.get(API)
    assert r.status_code == client.get(API + "/state").status_code == 200
    expected = "asset_file_missing" if missing else "asset_file_unreadable"
    assert expected in {i["code"] for i in r.json()["issues"]}


def test_layout_compilation_failure_is_a_shot_issue_in_a_readable_response(project, monkeypatch):
    client, _ = project

    def unreadable(self, key):
        raise tag_asset(OSError("the decoded image is no longer available"), key, self)

    with monkeypatch.context() as m:
        m.setattr(Ctx, "image", unreadable)
        failed = client.get(API)
    assert failed.status_code == client.get(API + "/state").status_code == 200
    issue, = [i for i in failed.json()["issues"] if i["code"] == "undrawable"]
    assert issue["path"] == "shots[0]" and issue["shot"] == "card" and issue["args"]["asset"] == "painting"
    recovered = client.get(API)
    assert recovered.status_code == 200
    assert recovered.json()["render_key"] == failed.json()["render_key"]
    assert not [i for i in recovered.json()["issues"] if i["code"] == "undrawable"]
