"""End-to-end unit tests for the 2-mode voice architecture (`chatterbox` draft vs `azure_omni_vc` final master)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bti.editor import state_api
from bti.editor.common import ApiError
from bti.editor.voice_api import make_router
from bti.voice import describe, files, run as voice_run
from bti.voice.chunks import build_chunks
from bti.voice.config import load_voice_config, provider_chunk_bounds, provider_tempo
from bti.voice.plan import make_plan, settings_signature
from conftest import write_project


def _long_narration_texts():
    return {
        "c1": [
            (
                "b0001",
                "In 1434, Jan van Eyck painted the portrait in Bruges. "
                "It shows Giovanni di Nicolao Arnolfini standing beside his bride. "
                "The chandelier holds a single burning candle above their hands. "
                "A small convex mirror hangs on the far wall behind them. "
                "Two tiny figures appear inside the curved glass reflection.",
            ),
        ],
    }


def test_chunk_bounds_and_tempo_by_provider(tmp_path):
    cfg = load_voice_config()
    assert cfg["provider"] == "chatterbox"
    assert cfg["tempo"] == 0.95
    assert cfg["new_project_tempo"] == 0.95
    assert provider_chunk_bounds(cfg, "chatterbox") == (40, 280)
    assert provider_chunk_bounds(cfg, "azure_omni_vc") == (160, 520)

    saved = {"tempo": 0.95, "pad": True}
    assert provider_tempo(saved, cfg, "chatterbox") == 0.95
    assert provider_tempo(saved, cfg, "azure_omni_vc") == 1.0


def test_beat_friendly_chunking_and_cache_isolation(tmp_path):
    cfg = load_voice_config()
    pdir = write_project(tmp_path, "two_mode", texts=_long_narration_texts())
    files.write_pronounce(pdir, {"Bruges": "Broozh", "Arnolfini": "lang:it-IT"})

    cb_plan = make_plan(pdir, cfg=cfg, provider="chatterbox", worker={"reference": "machiavelli_ref.wav"})
    az_plan = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker={"reference": "machiavelli_ref.wav"})

    assert cb_plan.settings["tempo"] == 0.95
    assert az_plan.settings["tempo"] == 1.0
    assert cb_plan.settings_sig != az_plan.settings_sig
    assert "azure_omni_vc:en-US-Andrew:DragonHDOmniV2Neural" in az_plan.settings_sig
    assert len(az_plan.chunks) < len(cb_plan.chunks)

    # Chatterbox uses project ASCII respelling and emits NO SSML.
    assert any("Broozh" in c.spoken for c in cb_plan.chunks)
    assert all(c.ssml == "" for c in cb_plan.chunks)

    # Azure ignores fake-English ASCII respellings and emits <lang> SSML on real spellings.
    assert all("Broozh" not in c.spoken for c in az_plan.chunks)
    joined_ssml = " ".join(c.ssml for c in az_plan.chunks)
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in joined_ssml
    assert '<lang xml:lang="nl-NL">Jan van Eyck</lang>' in joined_ssml
    assert '<lang xml:lang="it-IT">Giovanni di Nicolao Arnolfini</lang>' in joined_ssml

    # Same narration produces identical chatterbox chunk IDs regardless of azure config.
    cb_chunks_a = build_chunks(cb_plan.narration, {"Bruges": "Broozh"}, cfg, "sig")
    cb_chunks_b = build_chunks(cb_plan.narration, {"Bruges": "Broozh"}, cfg, "sig", provider_name="chatterbox")
    assert [c.id for c in cb_chunks_a] == [c.id for c in cb_chunks_b]


def test_status_describe_respects_manifest_provider(tmp_path):
    cfg = load_voice_config()
    worker = {"python": "py", "reference": "machiavelli_ref.wav", "exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7, "device": "cpu"}
    server = {"voice": worker}
    pdir = write_project(tmp_path, "finalized", texts=_long_narration_texts())

    az_plan = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker=worker)
    chunks_dir = files.chunks_dir(pdir)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    for c in az_plan.chunks:
        (chunks_dir / f"{c.id}.wav").write_bytes(b"RIFF")
    files.mix_path(pdir).parent.mkdir(parents=True, exist_ok=True)
    files.mix_path(pdir).write_bytes(b"mix")
    files.timing_path(pdir).write_text("{}", encoding="utf-8")
    files.update_manifest(pdir, lambda doc: doc.update({
        "provider": "azure_omni_vc",
        "plan": {
            "assemble_sig": az_plan.assemble_sig,
            "text_hash": az_plan.text_hash,
            "chunk_ids": [c.id for c in az_plan.chunks],
            "provider": "azure_omni_vc",
            "settings": az_plan.settings,
            "settings_sig": settings_signature("azure_omni_vc", worker, cfg=cfg),
        },
        "chunks": [{"id": c.id, "th": c.th} for c in az_plan.chunks],
    }))

    d = describe(pdir, cfg=cfg, server=server)
    assert d["provider"] == "azure_omni_vc"
    assert d["state"] == "done"
    assert d["reasons"] == []
    assert d["settings"]["tempo"] == 1.0


def test_voice_api_validates_provider_and_azure_env(tmp_path, monkeypatch):
    pdir = write_project(tmp_path, "api_test")
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _e(_, e):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": e.detail, **e.extra}, status_code=e.status)

    captured = []
    monkeypatch.setattr(voice_run, "start", lambda d, pid, **kw: (captured.append(kw), {"id": "job123"})[1])
    app.include_router(make_router(tmp_path, cfg=load_voice_config(), server={}))
    client = TestClient(app)

    r_bad = client.post("/api/projects/api_test/voice/generate", json={"scope": "all", "provider": "unknown"})
    assert r_bad.status_code == 400 and r_bad.json()["code"] == "bad_provider"

    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)
    r_no_env = client.post("/api/projects/api_test/voice/generate", json={"scope": "all", "provider": "azure_omni_vc"})
    assert r_no_env.status_code == 400 and r_no_env.json()["code"] == "azure_not_configured"

    # Default omits provider -> chatterbox.
    r_default = client.post("/api/projects/api_test/voice/generate", json={"scope": "changed"})
    assert r_default.status_code == 200 and captured[-1]["provider_name"] == "chatterbox"

    # Configured env -> forwards azure_omni_vc.
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k123456")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    r_az = client.post("/api/projects/api_test/voice/generate", json={"scope": "all", "provider": "azure_omni_vc"})
    assert r_az.status_code == 200 and captured[-1]["provider_name"] == "azure_omni_vc"


def test_state_spec_exposes_explicit_only_voice_generate_final():
    spec_draft = state_api.SPEC["voice.generate"]
    spec_final = state_api.SPEC["voice.generate_final"]
    assert spec_draft.cost == ("machine_time", "about 1 hour")
    assert spec_draft.auto_ok is True
    assert spec_final.cost[0] == "paid"
    assert spec_final.auto_ok is False
    assert spec_final.path == spec_draft.path
    # Ensure auto_run loop never references voice.generate_final.
    loop_src = Path(state_api.__file__).resolve().parents[1] / "auto_run" / "loop.py"
    assert "voice.generate_final" not in loop_src.read_text(encoding="utf-8")
