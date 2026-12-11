import json

from bti import auto, settings
from bti.library import catalogue, projects


def test_auto_new_is_copied_only_at_creation(tmp_path, monkeypatch):
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(tmp_path / "settings.json"))
    root = tmp_path / "projects"
    work = {"id": "payne_gae/002", "title": "The Arnolfini Portrait", "artwork_key": "arn"}
    monkeypatch.setattr(catalogue, "load_work", lambda *args: work)

    def build_dossier(key, artwork, out_dir):
        out_dir.mkdir()
        return {"identity": {"title": work["title"], "artist": "", "year": ""}, "sources": []}

    monkeypatch.setattr(projects.dossiers, "build_one", build_dossier)

    def create(slug):
        projects.create_project([work["id"]], slug, root)
        return root / slug

    old = create("before")
    assert not auto.project_file(old).exists()
    assert auto.view(old)["enabled"] is False

    settings.set_auto_new(True, "human")
    new = create("enabled")
    saved = auto.project_file(new).read_bytes()
    assert json.loads(saved)["initialized_by"] == "human"
    assert auto.view(new)["enabled"] is True
    assert auto.view(new)["gates"] == auto.DEFAULT_GATES
    assert auto.view(new)["spend"] == auto.DEFAULT_SPEND
    assert auto.view(new)["spend"]["paid"] is False
    assert not auto.spend_allowed(auto.read_project(new)[0], "paid")
    assert not auto.project_file(old).exists()
    assert auto.view(old)["enabled"] is False

    settings.set_auto_new(False, "human")
    later = create("disabled")
    assert not auto.project_file(later).exists()
    assert auto.view(later)["enabled"] is False
    assert auto.project_file(new).read_bytes() == saved
    assert auto.view(new)["enabled"] is True
