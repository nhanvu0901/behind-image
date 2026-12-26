"""Tests for cache-only `voice.reassemble` ($0 TTS) and pause settings API."""
from __future__ import annotations

import json
import wave

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bti.editor.common import ApiError
from bti.editor.voice_api import make_router
from bti.longjob.config import ServerConfig
from bti.longjob.fakes import FakeProbes
from bti.longjob.heavy import HeavySlot
from bti.longjob.manager import LongJobManager
from bti.voice import align as align_mod
from bti.voice import files, run as voice_run
from bti.voice.plan import make_plan
from bti.voice.providers.fake import FakeProvider
from conftest import FakeCtx, needs_ffmpeg, write_project


def _make_client(tmp_path, cfg):
    mgr = LongJobManager(heavy=HeavySlot(ServerConfig(), probes=FakeProbes()))
    mgr.configure(projects_root=tmp_path)
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _e(_, e):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": e.detail, **e.extra}, status_code=e.status)

    app.include_router(make_router(tmp_path, cfg=cfg, server={}, provider="fake", manager=mgr))
    c = TestClient(app)
    c.mgr = mgr
    c.root = tmp_path
    return c


@needs_ffmpeg
def test_reassemble_rebuilds_from_cache_without_azure_key_or_synth(tmp_path, cfg, monkeypatch):
    # Prepare project with cached chunk WAVs, then delete Azure env keys and forbid resolve().
    pdir = write_project(tmp_path, "rcache")
    plan = make_plan(pdir, cfg=cfg, provider="fake")
    chunks_dir = files.chunks_dir(pdir)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    FakeProvider().synth(plan.chunks, chunks_dir, FakeCtx(tmp_path / "w"))

    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)

    def _forbid_resolve(*a, **k):
        raise AssertionError("voice.reassemble must never resolve or call a TTS provider")

    monkeypatch.setattr(voice_run, "resolve", _forbid_resolve)

    c = _make_client(tmp_path, cfg)
    r = c.post("/api/projects/rcache/voice/reassemble", json={"aligner": "even", "force": True})
    assert r.status_code == 200, r.text
    rec = c.mgr.wait(r.json()["job_id"], 120)
    assert rec["state"] == "done", rec
    assert not any(p["key"].startswith("synth-") or p["key"] == "pronounce" for p in rec["parts"])
    assert files.mix_path(pdir).is_file()
    assert files.dry_path(pdir).is_file()
    assert files.timing_path(pdir).is_file()
    d = c.get("/api/projects/rcache/voice").json()
    assert d["state"] == "done"


def test_reassemble_with_aligned_aligner_runs_pause_extension_once(tmp_path, cfg, monkeypatch):
    pdir = write_project(
        tmp_path,
        "ralign",
        texts={
            "c1": [
                ("b0001", "The mirror hangs behind the couple."),
                ("b0002", "Two strangers appear in the glass."),
            ],
        },
    )
    plan = make_plan(pdir, cfg=cfg, provider="azure_omni_vc", worker=None)
    chunks_dir = files.chunks_dir(pdir)
    chunks_dir.mkdir(parents=True, exist_ok=True)

    # Write a single multi-beat 24 kHz mono WAV with a clean 0.45s quiet valley between b0001 and b0002.
    sr24 = 24000
    t_word = np.arange(int(0.25 * sr24), dtype=np.float32) / sr24
    word_sig = (0.25 * np.sin(2.0 * np.pi * 220.0 * t_word)).astype(np.float32)
    short_gap = np.zeros(int(0.05 * sr24), dtype=np.float32)
    beat_gap = np.zeros(int(0.45 * sr24), dtype=np.float32)
    n1 = len("The mirror hangs behind the couple.".split())
    n2 = len("Two strangers appear in the glass.".split())
    pieces = []
    for i in range(n1):
        pieces.append(word_sig)
        if i < n1 - 1:
            pieces.append(short_gap)
    pieces.append(beat_gap)
    for i in range(n2):
        pieces.append(word_sig)
        if i < n2 - 1:
            pieces.append(short_gap)
    wav_data = np.concatenate(pieces)
    cpath = files.chunk_path(pdir, plan.chunks[0].id)
    with wave.open(str(cpath), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr24)
        wf.writeframes((np.clip(wav_data, -1.0, 1.0) * 32767).astype("<i2").tobytes())

    heard_calls = []

    class FakeAligned:
        name = "whisper"
        quality = "aligned"

        def heard(self, chunks, spans, wav, ctx=None, workdir=None):
            heard_calls.append(str(wav))
            c0 = chunks[0]
            sp_s = spans[0]["start"]
            toks = c0.spoken.split()
            items = []
            pos = sp_s
            for idx, tok in enumerate(toks):
                items.append({"w": tok, "s": round(pos, 4), "e": round(pos + 0.25, 4)})
                pos += 0.25 + (0.45 if idx == n1 - 1 else 0.05)
            return {0: items}

    monkeypatch.setattr(align_mod, "choose", lambda *a, **k: FakeAligned())
    monkeypatch.setattr(
        "bti.voice.assemble.normalise",
        lambda src, dst, loud, bitrate: (dst.write_bytes(b"M4A"), {"i": -15.0, "tp": -1.8, "lra": 6.0})[1],
    )
    # Use assemble_dry wrapper that bypasses ffmpeg decode so timestamps match the synthetic 48kHz audio directly.
    real_assemble_dry = voice_run.assemble_dry
    monkeypatch.setattr(
        voice_run,
        "assemble_dry",
        lambda pdir_, chunks, settings, cfg_, workdir, ctx=None: real_assemble_dry(
            pdir_, chunks, settings, cfg_, workdir, ctx=ctx,
            decode=lambda path, tempo: np.repeat(wav_data, 2).astype(np.float32),
        ),
    )

    mgr = LongJobManager(heavy=HeavySlot(ServerConfig(), probes=FakeProbes()))
    mgr.configure(projects_root=tmp_path)
    job = voice_run.start_reassemble(
        pdir, "ralign", cfg=cfg, server={}, provider_name="azure_omni_vc", force=True, manager=mgr,
    )
    rec = mgr.wait(job, 60)
    assert rec["state"] == "done", rec
    assert len(heard_calls) == 1  # aligner ran EXACTLY ONCE

    m = files.read_manifest(pdir)
    p_report = m["assembled"]["pauses"]
    assert p_report["extended"] == 1
    assert p_report["added_s"] == pytest.approx(0.40, abs=0.03)
    timing = json.loads(files.timing_path(pdir).read_text(encoding="utf-8"))
    b1, b2 = timing["beats"][0], timing["beats"][1]
    assert (b2["start"] - b1["end"]) == pytest.approx(0.85, abs=0.03)


def test_reassemble_missing_chunk_returns_409_and_starts_no_job(tmp_path, cfg):
    pdir = write_project(tmp_path, "rmiss")
    plan = make_plan(pdir, cfg=cfg, provider="fake")
    chunks_dir = files.chunks_dir(pdir)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    FakeProvider().synth(plan.chunks, chunks_dir, FakeCtx(tmp_path / "w"))
    # Delete 1 cached chunk WAV.
    files.chunk_path(pdir, plan.chunks[0].id).unlink()

    c = _make_client(tmp_path, cfg)
    r = c.post("/api/projects/rmiss/voice/reassemble", json={})
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "missing_voice_chunks"
    assert plan.chunks[0].id in body["missing"]
    assert c.mgr.active("rmiss", "voice") is None


def test_voice_settings_saves_and_validates_pause_settings(tmp_path, cfg):
    write_project(tmp_path, "rset")
    c = _make_client(tmp_path, cfg)

    r = c.put("/api/projects/rset/voice/settings", json={
        "pause_extension": {"enabled": True, "beat_min_s": 0.92, "fade_ms": 15},
        "pause_overrides": {"b0001": "strong", "b0002": 1.35, "b0003": "none"},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pause_extension"]["beat_min_s"] == 0.92
    assert body["pause_extension"]["fade_ms"] == 15
    assert body["pause_overrides"] == {"b0001": "strong", "b0002": 1.35, "b0003": "none"}

    # Reset with null.
    r2 = c.put("/api/projects/rset/voice/settings", json={"pause_overrides": None})
    assert r2.status_code == 200
    assert r2.json()["pause_overrides"] == {}

    # Reject invalid values.
    for bad in (
        {"pause_extension": "yes"},
        {"pause_extension": {"unknown": 1}},
        {"pause_extension": {"beat_min_s": 5.0}},
        {"pause_extension": {"enabled": "true"}},
        {"pause_overrides": []},
        {"pause_overrides": {"b0001": "invalid_tier"}},
        {"pause_overrides": {"b0001": 4.0}},
    ):
        rb = c.put("/api/projects/rset/voice/settings", json=bad)
        assert rb.status_code == 422, (bad, rb.text)
        assert rb.json()["code"] in ("bad_pause_extension", "bad_pause_overrides")
