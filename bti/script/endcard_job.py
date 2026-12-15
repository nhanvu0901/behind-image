"""The model side of the ending card (worker endcard): the card job, the card the outline job makes first, and the card started by itself when a
project is made from a painting. The parts without a model are in `endcard.py`.

    run_card(job, pdir, spec)            the body of the job `ending_card` (POST /api/projects/{pid}/ending-card/generate, the action
                                         `ending_card.generate`): one model call, one retry with the problems listed, then the card is stored
    for_outline(job, pdir, brief, make)  called by the outline job before its own call: waits for a card of the same painting that is being made,
                                         uses a current card, or (make=True) makes it first. A failure never stops the outline: it runs without a
                                         card and the job's result says so (`warnings`).
    start_auto(jobs, root, pid)          called when a project is made from the library: makes the card in the background when the painting has no
                                         current card and the step's agent can run. Never raises.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from . import endcard as EC
from .brief import build_brief
from .prompting import SYSTEM
from .runner import BusyError, Job, JobError

log = logging.getLogger("bti.script")

ROW = "ending_card"                    # the line of the job's progress list
ROW_TITLE = "Thẻ kết"
WAIT_POLL = 0.25
JOB_TIMEOUT = 2400.0                   # two calls of a slow model


def resolve_spec(pdir: Path) -> tuple[dict | None, dict, str | None]:
    """(the spec of the model of the `ending_card` step for this project, or None; the agent as the job records it; why it cannot run, or None)."""
    from bti import agents as AG
    from . import models as M
    res = AG.model_for_project(pdir, EC.ROLE)
    av = AG.model_availability(res.model)
    if not av.get("available"):
        return None, res.public(), av.get("reason") or "the agent of the ending card cannot run on this machine"
    spec = M.resolve(res.model)
    if spec is None or not M.public(spec)["enabled"]:
        return None, res.public(), "the model of the ending card is not available"
    return spec, res.public(), None


def _acquire(lock: threading.Lock, job: Job) -> None:
    while not lock.acquire(timeout=WAIT_POLL):
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled")


def make(job: Job, pdir: Path, spec: dict, brief: dict, *, key: str, sha: str, agent: dict | None = None) -> dict:
    """The model call(s) of one card, under the painting's lock (the caller holds it). -> the stored entry; JobError when the answer was refused
    twice (recorded, so that nothing automatic asks again for these sources) or the call failed (not recorded: nothing was learnt about the card)."""
    from .generate import call_model
    prompt = EC.build_prompt(brief)
    ids = {para["id"] for source in brief["sources"] if source.get("kind") != "painter_bio"
           for para in source["paragraphs"]}
    problems: list[str] = []
    text = ""
    for attempt in (1, 2):
        job.set_chapter(ROW, attempts=attempt, state="running" if attempt == 1 else "retrying")
        text = call_model(spec, SYSTEM, prompt if attempt == 1 else prompt + EC.retry_note(problems), job)
        res = EC.parse_card(text, ids)
        if not res.problems:
            if job.stopped:
                raise JobError("cancelled", "cancelled")
            entry = EC.store(key, sha, res.card, pdir, model=spec["id"], agent=agent, warnings=res.warnings,
                             painting={k: v for k, v in (brief.get("painting") or {}).items() if k != "meta"})
            job.set_chapter(ROW, state="done", message="%d câu hỏi, %d đoạn bị loại" % (len(res.card["questions"]), len(EC.do_not_use(res.card))))
            return entry
        problems = res.problems
        job.set_chapter(ROW, message="retry: " + "; ".join(problems)[:160])
    why = "; ".join(problems)
    EC.record_failure(key, sha, pdir, kind="validation", error=why, model=spec["id"], answer=text)
    job.set_chapter(ROW, state="failed", message=why[:200])
    raise JobError("validation", "The model's ending card was refused twice: " + why)


def run_card(job: Job, pdir: Path, spec: dict, *, force: bool = True, agent: dict | None = None) -> None:
    """The job `ending_card`. `force`: make it again even when a current card exists (the action asked by hand); the card started by itself
    (`start_auto`) does not."""
    pdir = Path(pdir)
    job.chapters = [{"id": ROW, "title": ROW_TITLE, "state": "running", "attempts": 0, "words": 0, "message": ""}]
    key = EC.artwork_key(pdir)
    if not key:
        raise JobError("config", "This project is not made from a painting of the library (project.json has no artwork_key): it has no ending card.")
    brief = build_brief(pdir)
    sha = EC.brief_sha(brief)
    lock = EC.lock_for(key)
    if lock.locked():
        job.set_chapter(ROW, message="chờ thẻ kết đang làm cho cùng bức tranh")
    _acquire(lock, job)
    try:
        entry = None if force else EC.lookup(key, sha, pdir)
        if entry is not None:
            job.set_chapter(ROW, state="done", message="đã có thẻ kết cho các nguồn này")
        else:
            entry = make(job, pdir, spec, brief, key=key, sha=sha, agent=agent)
        job.result = {"key": key, "brief_sha": sha, "questions": len(entry["card"]["questions"]), "warnings": entry.get("warnings") or []}
    finally:
        lock.release()


def _warning(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def for_outline(job: Job, pdir: Path, brief: dict, *, make_card: bool) -> tuple[dict | None, dict | None]:
    """(the card the outline uses or None, a warning or None). Waits while a card of the painting is being made; with `make_card` makes the card
    first when the painting has none current, unless these sources were already refused once (then the outline goes on without one: the action
    `ending_card.generate` makes it again by hand) or the step's agent cannot run."""
    key = EC.artwork_key(pdir)
    if not key:
        return None, None
    sha = EC.brief_sha(brief)
    lock = EC.lock_for(key)
    if lock.locked():
        job.set_chapter("outline", message="chờ thẻ kết của bức tranh làm xong")
    _acquire(lock, job)
    try:
        entry = EC.lookup(key, sha, pdir)
        if entry is not None:
            return entry, None
        if not make_card:
            return None, _warning("ending_card_missing", "The painting has no ending card for these sources: the outline was made without one.")
        fail = EC.failure_for(key, sha, pdir)
        if fail is not None:
            return None, _warning("ending_card_failed", "The ending card of these sources was refused before (%s): the outline was made without one. "
                                                        "Make it again with ending_card.generate." % str(fail.get("error") or "")[:200])
        spec, agent, why = resolve_spec(pdir)
        if spec is None:
            return None, _warning("ending_card_agent_unavailable", "The ending card could not be made (%s): the outline was made without one." % why)
        job.chapters.insert(0, {"id": ROW, "title": ROW_TITLE, "state": "running", "attempts": 0, "words": 0, "message": ""})
        job.changed()
        try:
            return make(job, pdir, spec, brief, key=key, sha=sha, agent=agent), None
        except JobError as e:
            if e.kind == "cancelled":
                raise
            job.set_chapter(ROW, state="failed", message=str(e.message)[:200])
            return None, _warning("ending_card_failed", "The ending card could not be made (%s: %s): the outline was made without one."
                                  % (e.kind, str(e.message)[:200]))
        except Exception as e:      # noqa: BLE001 - the card's file could not be written, or the like: never the outline's failure
            log.warning("ending card of %s could not be made", Path(pdir).name, exc_info=True)
            job.set_chapter(ROW, state="failed", message=type(e).__name__)
            return None, _warning("ending_card_failed", "The ending card could not be made (%s): the outline was made without one." % type(e).__name__)
    finally:
        lock.release()


def needs_making(pdir: Path) -> bool:
    """Does the outline job of this project have a card to make first (a painting with no current card and no refusal of these sources)?"""
    try:
        key = EC.artwork_key(pdir)
        if not key:
            return False
        sha = EC.brief_sha(build_brief(pdir))
        return EC.lookup(key, sha, pdir) is None and EC.failure_for(key, sha, pdir) is None
    except Exception:       # noqa: BLE001 - a guess for a time limit, never a refusal
        return False


def start_auto(jobs, projects_root: Path, pid: str) -> threading.Thread:
    """Start the card of a project just made from a painting, in a background thread (the availability check of the agent may take a few
    seconds): nothing when the project has no painting, the painting has a current card or a refusal of these sources, the agent cannot run, or
    another model job of the project runs. Never raises."""
    def go() -> None:
        try:
            d = Path(projects_root) / pid
            key = EC.artwork_key(d)
            if not key:
                return
            brief = build_brief(d)
            sha = EC.brief_sha(brief)
            if EC.lookup(key, sha, d) is not None or EC.failure_for(key, sha, d) is not None:
                return
            spec, agent, why = resolve_spec(d)
            if spec is None:
                log.info("ending card of %s not started: %s", pid, why)
                return
            jobs.start(EC.JOB_KIND, pid, spec["id"], lambda job: run_card(job, d, spec, force=False, agent=agent), exclusive=True, agent=agent,
                       timeout=JOB_TIMEOUT)
        except BusyError:
            log.info("ending card of %s not started: another model job runs", pid)
        except Exception:       # noqa: BLE001 - making a project never fails because of its card
            log.warning("ending card of %s could not be started", pid, exc_info=True)
    t = threading.Thread(target=go, daemon=True, name="ending-card-auto")
    t.start()
    return t
