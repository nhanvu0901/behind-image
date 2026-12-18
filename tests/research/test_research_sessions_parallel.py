"""Concurrent research sessions: Claude Code / Codex overlap up to `parallel`; agy waits in line."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from bti.draft.inputs import DraftError
from bti.draft.providers import agy, claudecode, codex
from bti.library.research import passes as PS
from bti.library.research import store
from bti.picks.auto import session as S


def _make_run(tmp_path: Path, slug: str, monkeypatch) -> tuple[dict, Path]:
    base = tmp_path / "library" / "research"
    monkeypatch.setattr(store, "run_dir", lambda rid: base / rid)
    rid = f"{slug}--run-20261217-0001"
    rdir = base / rid
    rdir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (800, 600), (120, 100, 80)).save(rdir / "picture.jpg")
    run = {
        "id": rid,
        "identity": {"title": f"Work {slug}", "painter": "Painter", "year": "1500", "museum": "Museum"},
        "note": "",
        "passes": {},
        "warnings": [],
        "sessions": [],
    }
    return run, rdir


def _write_valid_look(ws_root: Path) -> None:
    out = ws_root / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "picture.md").write_text(" ".join(["detail"] * 300) + "\n", encoding="utf-8")
    (out / "look.json").write_text(json.dumps({
        "whole": True,
        "whole_why": "Full canvas visible.",
        "nudity_or_gore": False,
        "nudity_why": "",
        "crops": [{"box": [0.1, 0.1, 0.5, 0.5], "what": "upper left area"}],
        "cannot_make_out": [],
    }), encoding="utf-8")


def _patch_provider(mod, binary: str, event: dict, monkeypatch, on_inside):
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(mod, "check_cli", lambda *args: None)
    monkeypatch.setattr(mod, "build_command", lambda *args, **kwargs: ["fake"])
    if mod is claudecode:
        monkeypatch.setattr(mod.cc, "session_env", lambda model, env: env)
        monkeypatch.setattr(mod, "find_claude", lambda: "fake")
    elif mod is codex:
        monkeypatch.setattr(mod, "find_codex", lambda: "fake")
    elif mod is agy:
        monkeypatch.setattr(mod, "find_agy", lambda: "fake")

    orig_run = mod.run

    def wrapped_run(ws_root, **kwargs):
        def runner(cmd, cwd=None, *, on_line=None, **kw):
            on_inside(Path(ws_root))
            _write_valid_look(Path(ws_root))
            if on_line is not None:
                on_line(json.dumps(event))
            return 0
        kwargs["runner"] = runner
        kwargs[binary] = "fake"
        return orig_run(ws_root, **kwargs)

    monkeypatch.setattr(mod, "run", wrapped_run)


@pytest.mark.parametrize("model_id,mod,binary,event", [
    ("claude:claude-opus-5-5@high", claudecode, "claude", {"type": "result", "subtype": "success"}),
    ("codex:gpt-5.4@medium", codex, "codex", {"type": "turn.completed"}),
], ids=["claude", "codex"])
def test_research_claude_and_codex_sessions_overlap_and_respect_parallel(
    tmp_path, monkeypatch, model_id, mod, binary, event
):
    monkeypatch.setattr(PS, "_SESSION_SEMAPHORE", None)
    cfg = {
        "parallel": 2,
        "min_words": 100,
        "max_words": 4000,
        "min_picture_words": 50,
        "page_searches": 3,
        "page_extracts": 3,
        "session_minutes": {"look": 5, "write": 10, "check": 10},
    }
    barrier = threading.Barrier(2, timeout=5)
    lock = threading.Lock()
    active = 0
    peak = 0
    entered = 0

    def on_inside(ws_root: Path):
        nonlocal active, peak, entered
        assert not agy.LOCK.locked()
        with lock:
            active += 1
            peak = max(peak, active)
            entered += 1
            use_barrier = entered <= 2
        try:
            if use_barrier:
                barrier.wait()
            else:
                time.sleep(0.05)
        finally:
            with lock:
                active -= 1

    _patch_provider(mod, binary, event, monkeypatch, on_inside)
    env = PS.Env(cfg=cfg, sites={}, blocked=(), models=lambda role: model_id, check_installed=lambda m: None)
    runs = [_make_run(tmp_path, f"work-{i}", monkeypatch)[0] for i in range(4)]

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(PS._session, "look", "research.write", r, env, None) for r in runs]
        results = [f.result(timeout=10) for f in futs]

    assert all(rep.ok for rep, _ in results)
    assert peak == 2
    assert entered == 4
    assert not agy.LOCK.locked()


def test_research_agy_sessions_wait_in_line_without_agy_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(PS, "_SESSION_SEMAPHORE", None)
    cfg = {
        "parallel": 3,
        "min_words": 100,
        "max_words": 4000,
        "min_picture_words": 50,
        "page_searches": 3,
        "page_extracts": 3,
        "session_minutes": {"look": 5, "write": 10, "check": 10},
    }
    lock = threading.Lock()
    active = 0
    peak = 0
    first_in = threading.Event()
    release_first = threading.Event()

    def on_inside(ws_root: Path):
        nonlocal active, peak
        assert agy.LOCK.locked()
        with lock:
            active += 1
            peak = max(peak, active)
            is_first = not first_in.is_set()
            if is_first:
                first_in.set()
        try:
            if is_first:
                release_first.wait(5)
        finally:
            with lock:
                active -= 1

    _patch_provider(agy, "agy", {"event": "result", "result": {"status": "SUCCESS"}}, monkeypatch, on_inside)
    env = PS.Env(cfg=cfg, sites={}, blocked=(), models=lambda role: "agy:gemini-4-neon-medium", check_installed=lambda m: None)
    runs = [_make_run(tmp_path, f"agy-{i}", monkeypatch)[0] for i in range(2)]

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(PS._session, "look", "research.write", runs[0], env, None)
        assert first_in.wait(3)
        f2 = pool.submit(PS._session, "look", "research.write", runs[1], env, None)
        time.sleep(0.15)
        assert not f2.done()
        release_first.set()
        r1 = f1.result(timeout=5)
        r2 = f2.result(timeout=5)

    assert r1[0].ok and r2[0].ok
    assert peak == 1
    assert not agy.LOCK.locked()


def test_default_run_session_still_fails_fast_with_agy_busy(tmp_path, monkeypatch):
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(claudecode, "check_cli", lambda *args: None)
    monkeypatch.setattr(claudecode, "build_command", lambda *args, **kwargs: ["fake"])
    monkeypatch.setattr(claudecode.cc, "session_env", lambda model, env: env)
    monkeypatch.setattr(claudecode, "find_claude", lambda: "fake")
    with agy.LOCK:
        with pytest.raises(DraftError) as exc:
            S.run_session(tmp_path, model="claude:claude-opus-5-5@high", project_dir=tmp_path, label="test",
                          limits=S.Limits(minutes=1, steps=5), check_fn=lambda: None)
    assert exc.value.code == "agy_busy"
