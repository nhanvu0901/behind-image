"""The three agent providers serialize their runs even when jobs may overlap."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from bti.draft.inputs import DraftError
from bti.draft.providers import agy, claudecode, codex


@pytest.fixture(params=[
    (agy, "agy", {"event": "result", "result": {"status": "SUCCESS"}}),
    (claudecode, "claude", {"type": "result", "subtype": "success"}),
    (codex, "codex", {"type": "turn.completed"}),
], ids=["agy", "claude", "codex"])
def provider(request, tmp_path, monkeypatch):
    mod, binary, event = request.param
    # Only the in-process runner below can run; even CLI probes are faked.
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(mod, "check_cli", lambda *args: None)
    monkeypatch.setattr(mod, "build_command", lambda *args, **kwargs: ["fake"])
    if mod is claudecode:
        monkeypatch.setattr(mod.cc, "session_env", lambda model, env: env)

    def run(*, invoked, before_result=lambda: None, **kwargs):
        def runner(cmd, *, on_line, **kw):
            assert agy.LOCK.locked()
            invoked.set()
            before_result()
            on_line(json.dumps(event))
            return 0
        return mod.run(tmp_path, **{binary: "fake"}, runner=runner, **kwargs)

    return run


def test_parallel_wait_then_run_with_own_timeout(provider):
    waiting = threading.Event()
    invoked = threading.Event()
    first_running = threading.Event()
    release_first = threading.Event()
    updates = []

    def progress(p):
        updates.append(p)
        if p["last_action"] == "waiting_for_lock":
            waiting.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(provider, invoked=first_running, before_result=lambda: release_first.wait(5))
        try:
            assert first_running.wait(3)
            second = pool.submit(provider, invoked=invoked, wait_for_lock=True, timeout=0.5, on_progress=progress)
            assert waiting.wait(3)
            time.sleep(1.1)  # Longer than the second agent's own timeout.
            assert not invoked.is_set()
            assert not second.done()
        finally:
            release_first.set()
        assert first.result(timeout=3).status == "ok"
        result = second.result(timeout=3)
    assert invoked.is_set()
    assert result.status == "ok"
    assert result.elapsed < 1.1
    assert sum(p["last_action"] == "waiting_for_lock" for p in updates) >= 2
    assert not agy.LOCK.locked()


def test_without_opt_in_still_refuses_immediately(provider):
    invoked = threading.Event()
    with agy.LOCK:
        start = time.monotonic()
        with pytest.raises(DraftError) as exc:
            provider(invoked=invoked)
        assert time.monotonic() - start < 1
        assert exc.value.code == "agy_busy"
        assert not invoked.is_set()


def test_cancel_during_wait(provider):
    cancelled = threading.Event()
    waiting = threading.Event()
    invoked = threading.Event()

    def progress(p):
        if p["last_action"] == "waiting_for_lock":
            waiting.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with agy.LOCK:
            result = pool.submit(provider, invoked=invoked, wait_for_lock=True, cancel=cancelled, on_progress=progress)
            assert waiting.wait(3)
            cancelled.set()
            assert result.result(timeout=3).status == "cancelled"
            assert not invoked.is_set()
            assert agy.LOCK.locked()


def test_wait_has_a_hard_limit(provider, monkeypatch):
    monkeypatch.setattr(agy, "LOCK_WAIT_LIMIT_S", 0.03)
    invoked = threading.Event()
    with agy.LOCK:
        with pytest.raises(DraftError) as exc:
            provider(invoked=invoked, wait_for_lock=True)
        assert exc.value.code == "agy_busy"
        assert not invoked.is_set()


@pytest.mark.parametrize("visual", [False, True], ids=["legacy", "visual"])
def test_review_job_enables_wait_and_renews_part_window(tmp_path, visual):
    from bti.draft import review as legacy_review
    from bti.longjob import Cancelled
    from bti.visual import review as visual_review

    class Context:
        meta = {"action": "review"}
        windows = 0
        notes = []

        def cancelled(self):
            return False

        def run_process(self, *args, **kwargs):
            pytest.fail("the real runner must not start")

        def new_window(self):
            self.windows += 1

        def progress(self, fraction, note):
            self.notes.append(note)

    class Provider:
        def run(self, workspace, **kwargs):
            assert kwargs["wait_for_lock"] is True
            kwargs["on_progress"]({"last_action": "waiting_for_lock"})
            return agy.AgyResult(status="cancelled")

    ctx = Context()
    review = visual_review if visual else legacy_review
    with pytest.raises(Cancelled):
        review.run_model_review(tmp_path, [], model="fake", provider=Provider(), ctx=ctx)
    assert ctx.windows == 1
    assert ctx.notes == ["Đang chờ agent khác kết thúc…"]


@pytest.mark.parametrize("mod,binary,event", [
    (claudecode, "claude", {"type": "result", "subtype": "success"}),
    (codex, "codex", {"type": "turn.completed"}),
], ids=["claude", "codex"])
def test_custom_semaphore_lock_allows_parallel_runs_and_caps_concurrency(mod, binary, event, tmp_path, monkeypatch):
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(mod, "check_cli", lambda *args: None)
    monkeypatch.setattr(mod, "build_command", lambda *args, **kwargs: ["fake"])
    if mod is claudecode:
        monkeypatch.setattr(mod.cc, "session_env", lambda model, env: env)

    sem = threading.BoundedSemaphore(2)
    barrier = threading.Barrier(2, timeout=5)
    active = 0
    peak = 0
    guard = threading.Lock()
    entered_first_two = 0

    def run_one():
        def runner(cmd, *, on_line, **kw):
            nonlocal active, peak, entered_first_two
            assert not agy.LOCK.locked()
            with guard:
                active += 1
                peak = max(peak, active)
                entered_first_two += 1
                join_barrier = entered_first_two <= 2
            try:
                if join_barrier:
                    barrier.wait()
                else:
                    time.sleep(0.05)
                on_line(json.dumps(event))
                return 0
            finally:
                with guard:
                    active -= 1
        return mod.run(tmp_path, **{binary: "fake"}, runner=runner, wait_for_lock=True, lock=sem)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [f.result(timeout=5) for f in [pool.submit(run_one) for _ in range(3)]]
    assert [r.status for r in results] == ["ok", "ok", "ok"]
    assert peak == 2
    assert not agy.LOCK.locked()
