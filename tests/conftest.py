"""Settings of the machine never decide a test: `config/picks.json` says what this machine does by default (the web search of the automatic
picks is on there), while every test starts from the code's own default (off) unless it sets the switch itself."""
import pytest


@pytest.fixture(autouse=True)
def _web_search_code_default(monkeypatch):
    try:
        from bti.picks import websettings
    except Exception:       # noqa: BLE001 - a folder whose tests do not load the app
        yield
        return
    monkeypatch.setattr(websettings, "_config", lambda: {})
    yield
