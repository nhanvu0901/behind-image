import json

import pytest

from bti import agents


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("BTI_SETTINGS_FILE", str(path))
    return path


@pytest.mark.parametrize("actor", ["agent:opus", "cli:bti"])
@pytest.mark.parametrize("enabled", [True, False])
def test_auto_new_refuses_non_owner(client, settings_file, actor, enabled):
    response = client.put("/api/settings/auto-new", json={"enabled": enabled, "actor": actor})
    assert response.status_code == 403
    assert response.json()["code"] == "setting_needs_owner"
    assert response.json()["retry"] == "no"
    assert "Ask the owner" in response.json()["fix"]
    assert not settings_file.exists()


def test_owner_can_save_auto_new_without_granting_paid(client, settings_file):
    path = "/api/settings/auto-new"
    assert client.get(path).json()["enabled"] is False
    assert client.put(path, json={"enabled": "true"}).status_code == 422
    assert client.put(path, json={"enabled": True, "spend": {"paid": True}}).status_code == 422
    assert not settings_file.exists()
    settings_file.write_text(json.dumps({"agent": "opus"}), encoding="utf-8")
    assert client.put(path, json={"enabled": True}).status_code == 200
    assert client.get(path).json()["enabled"] is True
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved == {"agent": "opus", "auto_new": {"enabled": True, "actor": "human"}}
    assert client.put(path, json={"enabled": False, "actor": "human"}).json()["enabled"] is False


def test_agent_all_steps_can_be_updated_independently(client, settings_file, monkeypatch):
    monkeypatch.setattr(agents, "model_availability", lambda *args: {"available": True})
    assert client.get("/api/agents").json()["agent_all_steps"] is False
    assert client.put("/api/settings/agent", json={"agent": "gemini", "agent_all_steps": True}).status_code == 200
    assert client.put("/api/settings/agent", json={"agent": "opus"}).json()["agent_all_steps"] is True
    assert client.put("/api/settings/agent", json={"agent_all_steps": "false"}).status_code == 422
    assert client.put("/api/settings/agent", json={"agent_all_steps": False}).json()["machine_default"] == "opus"
    assert client.get("/api/agents").json()["agent_all_steps"] is False
