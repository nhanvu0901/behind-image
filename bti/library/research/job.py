"""The long job "Nghiên cứu tranh trên web" (kind `research`, scope `library`): one part per pass of `passes.PASSES`.

A run (`store`) is the record the owner and the agents read; the job only carries it forward. Each part loads the run, does nothing when the
run is no longer `running` (an earlier pass stopped it), runs its pass and saves the run. A pass that stops the run on purpose
(`needs_owner`, `not_enough_material`) ends the job quietly; a failure fails the job with its code, after the run says why.

Up to `config/research.json`'s `parallel` jobs (default 3) run at a time. A run left `running` by a job that is gone (the server
restarted) is shown as `failed` with code `interrupted` and can be started again from the pass it stopped in (`rerun`)."""
from __future__ import annotations

from . import passes as PS
from . import store
from .budget import BudgetStop
from .client import WebStop
from .store import ResearchError

KIND = "research"
# A cancelled or timed-out part can still be unwinding after its job ends.
_working: dict[str, str] = {}
EST = {"look": 240, "gate": 300, "pages": 120, "overview": 240, "write": 900, "check": 600}
RERUN_FROM = ("look", "gate", "pages", "overview", "write", "check")
FAIL_SENTENCES = {
    "research_budget": "Lần chạy đã dùng hết số lần gọi hoặc số tiền cho phép.",
    "spend_cap": "You.com báo tài khoản đã hết tiền hoặc chạm hạn mức chi; lần chạy dừng và không thử lại.",
    "web_off": "Tìm kiếm web đang tắt (công tắc trên trang cài đặt).",
    "web_no_key": "Máy chưa có YDC_API_KEY nên không đọc được web.",
    "real_models_off": "Công tắc an toàn đang chặn mọi lần gọi trả tiền (BTI_NO_REAL_MODELS).",
}


def _manager(manager=None):
    if manager is not None:
        return manager
    import bti.longjob as lj
    return lj.manager


def _active_job(rid: str, manager) -> dict | None:
    from bti.longjob import LIBRARY_PID
    return manager.active(LIBRARY_PID, kind=KIND, meta={"run": rid})


def _ensure_idle(rid: str, manager) -> None:
    job = _active_job(rid, manager)
    job_id = job["id"] if job else _working.get(rid)
    if job_id:
        raise ResearchError("busy", "This run is still working.", 409, job_id=job_id)


def _history(run: dict, what: str, **extra) -> None:
    run.setdefault("history", []).append({"at": store.now_iso(), "what": what, **extra})


def _finish_stop(run: dict, e: PS.Stop) -> None:
    run["status"] = e.status
    run["error"] = None if e.status == "needs_owner" else {"code": e.code, "detail": e.detail}
    run["question"] = e.question if e.status == "needs_owner" else None
    if e.status == "needs_owner":
        run["error"] = None
    _history(run, e.status, code=e.code, **({"pass": run.get("pass")}))


def make_part(name: str, rid: str, env: PS.Env, last: str):
    from bti.longjob import Part, PartError

    def run_part(ctx):
        with store.lock():
            run = store.load(rid)
            if run.get("job_id") not in (None, ctx.job_id) or ctx.cancelled():
                return None
            _working[rid] = ctx.job_id
        try:
            return run_pass(ctx)
        finally:
            with store.lock():
                _working.pop(rid, None)

    def run_pass(ctx):
        with store.lock():
            run = store.load(rid)
            if run["status"] != "running":
                return {"skipped": True, "status": run["status"]}
            if ctx.cancelled():
                run["status"] = "cancelled"
                _history(run, "cancelled", **{"pass": name})
                store.save(run)
                return None
            run["pass"] = name
            run["job_id"] = ctx.job_id
            run["passes"][name] = {"state": "running", "started_at": store.now_iso()}
            store.save(run)
        fail = None
        try:
            PS.RUNNERS[name](run, env, ctx)
        except PS.Stop as e:
            if e.status == "cancelled":
                run["status"] = "cancelled"
                _history(run, "cancelled", **{"pass": name})
            else:
                _finish_stop(run, e)
                if e.status == "failed":
                    fail = (e.code, e.detail)
        except BudgetStop as e:
            run["status"], run["error"] = "failed", {"code": e.code, "detail": e.detail}
            _history(run, "failed", code=e.code, **{"pass": name})
            fail = (e.code, e.detail)
        except (WebStop, ResearchError) as e:
            run["status"], run["error"] = "failed", {"code": e.code, "detail": e.detail}
            _history(run, "failed", code=e.code, **{"pass": name})
            fail = (e.code, e.detail)
        finally:
            state = run["passes"].get(name) or {}
            if state.get("state") == "running":
                state["state"] = "stopped" if run["status"] != "running" else "done"
            run["passes"][name] = state
            run["sources"] = PS._sources(run)
        with store.lock():
            if ctx.cancelled() and run["status"] != "cancelled":
                run["status"], run["error"], run["question"] = "cancelled", None, None
                _history(run, "cancelled", **{"pass": name})
            if run["status"] == "running" and name == last:
                run["status"] = "ready"
                run["pass"] = None
                _history(run, "ready", words=run.get("words"))
            store.save(run)
        if fail:
            raise PartError(fail[0], FAIL_SENTENCES.get(fail[0], fail[1]), detail=fail[1])
        return {"status": run["status"], "pass": name}

    return Part(key=name, title=PS.LABELS[name], run=run_part, est_seconds=EST.get(name))


def start(rid: str, *, from_pass: str = "look", env: PS.Env | None = None, manager=None) -> dict:
    """Start (or go on with) the job of run `rid` from `from_pass`; -> the job's public record. Raises ResearchError("busy", 409)."""
    from bti.longjob import LIBRARY_PID, Busy
    if from_pass not in PS.PASSES:
        raise ResearchError("invalid_field", "unknown pass", field="from")
    env = env or PS.default_env()
    names = list(PS.PASSES[PS.PASSES.index(from_pass):])
    m = _manager(manager)
    parts = [make_part(n, rid, env, names[-1]) for n in names]
    with store.lock():          # a reader (`view`) never sees the run `running` with no job, or with the job of an earlier start
        _ensure_idle(rid, m)
        run = store.load(rid)
        before = store.load(rid)
        run["status"], run["pass"], run["error"], run["job_id"] = "running", from_pass, None, None   # before the job's thread reads it
        _history(run, "started", **{"from": from_pass})
        store.save(run)
        try:
            rec = m.start(kind=KIND, pid=LIBRARY_PID, project_dir=m.library_dir(), parts=parts,
                          meta={"action": "research", "run": rid, "from": from_pass, "requested_by": run.get("actor")},
                          parallel=env.cfg["parallel"])
        except Busy as e:
            store.save(before)
            raise ResearchError("busy", "All web research slots are busy: wait for a run to finish or cancel one.", 409, job_id=e.job_id)
        except Exception:
            store.save(before)
            raise
        store.update(rid, lambda r: r.update(job_id=r.get("job_id") or rec["id"]))
    return rec


def view(run: dict, manager=None) -> dict:
    """The run as it stands: a run marked `running` whose job is no longer active becomes `failed` (`interrupted`)."""
    if run.get("status") != "running":
        return run
    with store.lock():
        run = store.load(run["id"])
        if run.get("status") != "running":
            return run
        try:
            m = _manager(manager)
            job = m.get(run["job_id"]) if run.get("job_id") else None
            if (job is None or job.get("state") not in ("queued", "waiting", "running")
                    or (job.get("meta") or {}).get("run") not in (None, run["id"])):
                job = _active_job(run["id"], m) or job
        except Exception:       # noqa: BLE001
            job = None
        if job is not None and (job.get("meta") or {}).get("run") not in (None, run["id"]):
            job = None
        if job is not None and job.get("state") in ("queued", "waiting", "running"):
            if run.get("job_id") != job["id"]:
                run["job_id"] = job["id"]
                store.save(run)
            parts = job.get("parts") or []
            run["job"] = {"id": job.get("id"), "state": job.get("state"), "progress": job.get("progress"),
                          "note": parts[_part_index(job)].get("note") if parts else None}
            return run
        if job is not None and job.get("state") == "done":
            fresh = store.load(run["id"])           # the last part saved the run after the job's state was read
            if fresh.get("status") != "running":
                return fresh

        def mark(r):
            if r.get("status") == "running":
                r["status"] = "failed"
                r["error"] = {"code": "interrupted", "detail": "The job stopped before the run finished (the server restarted or the job "
                                                               f"ended). Start it again from the pass `{r.get('pass') or 'look'}`."}
                _history(r, "failed", code="interrupted", **{"pass": r.get("pass")})
            return r
        return store.update(run["id"], mark)


def _part_index(job: dict) -> int:
    for i, p in enumerate(job.get("parts") or []):
        if isinstance(p, dict) and p.get("state") == "running":
            return i
    return 0


@store.lock()
def rerun(rid: str, from_pass: str, *, note: str | None = None, actor: str | None = None, env: PS.Env | None = None, manager=None) -> dict:
    """Run again from `from_pass` in the same run folder. The counts of calls start again; the dollars add up under the same cap."""
    if from_pass not in RERUN_FROM:
        raise ResearchError("invalid_field", "a run can start again from look, gate, pages, overview, write or check", field="from")
    _ensure_idle(rid, _manager(manager))
    run = view(store.load(rid), manager)
    if run["status"] == "running":
        raise ResearchError("busy", "This run is still working.", 409, job_id=run.get("job_id"))
    if run["status"] in store.FINAL_STATUSES:
        raise ResearchError("research_final", f"This run is {run['status']}; start a new run instead.", 409)
    before = store.load(rid)
    order = PS.PASSES
    for name in order[order.index(from_pass):]:
        run["passes"].pop(name, None)
    if PS.PASSES.index(from_pass) <= PS.PASSES.index("gate"):
        run["gate"] = None
    ledger = dict(run.get("ledger") or {})
    if ledger:
        ledger["counts"] = {}
        run["ledger"] = ledger
    if note is not None:
        run["note"] = note
    run["rerun_from"] = from_pass
    run["question"], run["error"] = None, None
    run["status"] = "rerun"                                     # not `running` until the job is started
    _history(run, "rerun", **{"from": from_pass, "by": actor})
    store.save(run)
    try:
        return start(rid, from_pass=from_pass, env=env, manager=manager)
    except Exception:
        store.save(before)
        raise


@store.lock()
def answer(rid: str, value: str, *, actor: str, env: PS.Env | None = None, manager=None) -> dict:
    """The owner answers the run's question (nudity: `continue` | `stop`). -> the run (and the job when it goes on)."""
    run = store.load(rid)
    q = run.get("question")
    if run["status"] != "needs_owner" or not q:
        raise ResearchError("research_no_question", "This run asks nothing now.", 409)
    if value not in q.get("answers", []):
        raise ResearchError("invalid_field", "answer must be one of " + ", ".join(q.get("answers", [])), field="answer")
    _ensure_idle(rid, _manager(manager))
    before = store.load(rid)
    run.setdefault("answers", []).append({"kind": q.get("kind"), "answer": value, "by": actor, "at": store.now_iso()})
    run["question"] = None
    if value == "stop":
        run["status"] = "cancelled"
        _history(run, "cancelled", by=actor)
        store.save(run)
        return {"run": run}
    run["status"] = "rerun"
    store.save(run)
    nxt = PS.PASSES[PS.PASSES.index(run.get("pass") or "look") + 1]
    try:
        return {"run": run, "job": start(rid, from_pass=nxt, env=env, manager=manager)}
    except Exception:
        store.save(before)
        raise


@store.lock()
def cancel(rid: str, manager=None) -> dict:
    run = store.load(rid)
    if run["status"] == "running":
        m = _manager(manager)
        job = _active_job(rid, m)
        if job:
            m.cancel(job["id"])

    def mark(r):
        if r["status"] in ("running", "needs_owner", "rerun"):
            r["status"] = "cancelled"
            r["question"] = None
            _history(r, "cancelled")
        return r
    return store.update(rid, mark)


__all__ = ["KIND", "start", "view", "rerun", "answer", "cancel"]
