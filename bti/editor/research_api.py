"""HTTP API of the web research of a painting (brief 2): `/api/library/research`. Mounted from app.py.

A run researches one painting on the web (You.com: Search, Extract, one Research call), a model looks at the picture and writes the
text, a second model checks it in a new session; the owner (or the agent that started the run) accepts it into the library as the
source `web_research`. The job is a long job of the library (`GET /api/projects/library/longjobs`); up to `config/research.json`'s `parallel` researches (default 3) run at a time.

Starting a run costs money: the body must carry `confirm_paid: true` (422 `confirm_required` otherwise). Whoever started a run accepts
it: a run started on the page (actor `human`) only by the owner; a run an agent or a terminal started (`agent:<model>`, `cli:<name>`)
by that side too. A run that asked the owner about nudity or gore is accepted only by the owner, and only the owner answers it.

Seams for the tests: `app.state.research_env` (a `passes.Env` or a callable returning one) and `app.state.research_manager`."""
from __future__ import annotations

import io
import os
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response

from bti.library import catalogue
from bti.library.research import budget, entry, job, passes, store
from bti.library.research.store import ResearchError
from bti.script import env as script_env

from .auto_api import actor_of
from .common import ApiError

BUSY_FIX = ("Wait until a running research is finished (GET /api/library/research?status=running lists them) or cancel one "
            "(POST /api/library/research/{id}/cancel), then call again.")
MAX = {"title": 200, "painter": 120, "year": 40, "museum": 160, "picture": 600, "note": 1000, "artwork_key": 120}
OPEN_STATUSES = ("running", "rerun", "needs_owner", "ready")
PICTURE_WIDTHS = (120, 240, 480, 960)


def _err(e: ResearchError) -> ApiError:
    extra = dict(e.extra)
    if e.code == "busy":
        extra.setdefault("fix", BUSY_FIX)
    if e.code == "invalid_field" and "field" in extra:
        extra.setdefault("fields", [{"path": extra["field"], "problem": e.detail}])
    return ApiError(e.status, e.detail, code=e.code, **extra)


def _env(request: Request) -> passes.Env:
    e = getattr(request.app.state, "research_env", None)
    if callable(e) and not isinstance(e, passes.Env):
        e = e()
    return e or passes.default_env()


def _manager(request: Request):
    return getattr(request.app.state, "research_manager", None)


def _str(body: dict, name: str, *, required: bool = False) -> str | None:
    v = body.get(name)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ApiError(422, f"{name} is required", code="invalid_field", fields=[{"path": name, "problem": "required"}])
        return None
    if not isinstance(v, str):
        raise ApiError(422, f"{name} must be a string", code="invalid_field", fields=[{"path": name, "problem": "must be a string"}])
    v = " ".join(v.split()) if name != "note" else v.strip()
    if len(v) > MAX[name]:
        raise ApiError(422, f"{name} is too long (at most {MAX[name]} characters)", code="invalid_field",
                       fields=[{"path": name, "problem": f"at most {MAX[name]} characters"}])
    return v


def _flag(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def preflight(env: passes.Env) -> None:
    """Refuse before a run is made when the web cannot be read: the owner's switch, the key, the safety switch."""
    switch = env.switch
    if switch is None:
        from bti.picks import websettings
        switch = websettings.enabled
    if not switch():
        raise ApiError(409, "The web search is off (the owner's switch on the settings page).", code="web_off")
    if env.web_client is None:
        if os.environ.get("BTI_NO_REAL_MODELS") == "1":
            raise ApiError(409, "Paid calls are switched off on this machine (BTI_NO_REAL_MODELS).", code="real_models_off")
        if not (script_env.get_key("YDC_API_KEY") or "").strip():
            raise ApiError(409, "This machine has no YDC_API_KEY, so the web cannot be read.", code="web_no_key")


# ---------------------------------------------------------------------------------------------------------------- what can be done next
def _a(id_: str, label: str, method: str, path: str, *, body=None, gate=None, long_job=False, uses_model=False, cost=None,
       advances=True, ready=True, needs=None) -> dict:
    return {"id": id_, "step": "research", "label": label, "method": method, "path": path, "body": body, "ready": ready,
            "needs": needs or [], "gate": gate, "auto_ok": gate is None, "long_job": long_job, "uses_model": uses_model, "agent": None,
            "cost": cost, "advances": advances and ready}


def next_actions(run: dict, actor: str = "human") -> list[dict]:
    rid, st = run["id"], run.get("status")
    base = f"/api/library/research/{rid}"
    out: list[dict] = []
    if st == "running":
        out.append(_a("research.cancel", "Dừng lần nghiên cứu", "POST", base + "/cancel", advances=False))
    elif st == "needs_owner":
        human = actor == "human"
        for ans in (run.get("question") or {}).get("answers", []):
            out.append(_a(f"research.answer.{ans}", "Tiếp tục" if ans == "continue" else "Dừng", "POST", base + "/continue",
                          body={"answer": ans}, gate="research_owner_answer", ready=human,
                          needs=[] if human else ["owner"], uses_model=ans == "continue", long_job=ans == "continue"))
        out.append(_a("research.cancel", "Dừng lần nghiên cứu", "POST", base + "/cancel", advances=False))
    elif st == "ready":
        ok, why = entry.can_accept(run, actor)
        out.append(_a("research.accept", "Nhận vào thư viện", "POST", base + "/accept", gate=None if ok else "research_accept",
                      ready=ok, needs=[] if ok else ["owner"]))
        out.append(_a("research.reject", "Bỏ lần nghiên cứu", "POST", base + "/reject", body={"why": None}, advances=False))
        out.append(_a("research.rerun", "Chạy lại từ một bước", "POST", base + "/rerun", body={"from": "write", "note": None},
                      long_job=True, uses_model=True, cost={"kind": "paid", "about": "up to the run's cap"}, advances=False))
    elif st in ("failed", "cancelled", "not_enough_material"):
        frm = run.get("pass") if run.get("pass") in job.RERUN_FROM else "look"
        if st == "not_enough_material":
            frm = "gate"
        out.append(_a("research.rerun", "Chạy lại", "POST", base + "/rerun", body={"from": frm, "note": None}, long_job=True,
                      uses_model=True, cost={"kind": "paid", "about": "up to the run's cap"}))
        if st != "cancelled":
            out.append(_a("research.reject", "Bỏ lần nghiên cứu", "POST", base + "/reject", body={"why": None}, advances=False))
    return out


def _brief(run: dict) -> dict:
    """The row of a run in a list."""
    ident = run.get("identity") or {}
    return {"id": run["id"], "key": run.get("key"), "status": run.get("status"), "pass": run.get("pass"), "title": ident.get("title"),
            "painter": ident.get("painter"), "year": ident.get("year"), "actor": run.get("actor"), "started_at": run.get("started_at"),
            "updated_at": run.get("updated_at"), "words": run.get("words"), "pages": len(run.get("sources") or []),
            "dollars": (run.get("ledger") or {}).get("dollars"), "kind": run.get("kind"), "error": run.get("error"),
            "question": run.get("question"), "artwork_key": run.get("artwork_key"),
            "picture_url": f"/api/library/research/{run['id']}/picture?w=240" if (run.get("picture") or {}).get("file") else None}


def _full(run: dict, actor: str = "human") -> dict:
    idx = store.index().get(run.get("key") or "")
    return {"run": run, "next_actions": next_actions(run, actor), "in_library": idx,
            "text_url": f"/api/library/research/{run['id']}/text",
            "picture_url": f"/api/library/research/{run['id']}/picture" if (run.get("picture") or {}).get("file") else None}


# ---------------------------------------------------------------------------------------------------------------- the router
def make_router() -> APIRouter:
    r = APIRouter(prefix="/api/library/research")

    def load(rid: str, request: Request) -> dict:
        try:
            return job.view(store.load(rid), _manager(request))
        except ResearchError as e:
            raise _err(e)

    @r.get("")
    def list_runs(request: Request, status: str | None = Query(None), key: str | None = Query(None)):
        if status is not None and status not in store.STATUSES:
            raise ApiError(422, "unknown status", code="invalid_field",
                           fields=[{"path": "status", "problem": "unknown status", "allowed": list(store.STATUSES)}])
        m = _manager(request)
        rows = []
        for run in store.all_runs():
            if key and run.get("key") != key:
                continue
            run = job.view(run, m)
            if status and run.get("status") != status:
                continue
            rows.append(_brief(run))
        cfg = _env(request).cfg
        return {"runs": rows, "estimate": budget.estimate(cfg), "in_library": store.index()}

    @r.post("")
    @store.lock()
    def start(request: Request, body: dict = Body(...)):
        actor = actor_of(body)
        title = _str(body, "title", required=True)
        painter = _str(body, "painter", required=True)
        ident = {"title": title, "painter": painter, "year": _str(body, "year"), "museum": _str(body, "museum"),
                 "picture": _str(body, "picture")}
        note = _str(body, "note")
        art_key = _str(body, "artwork_key")
        arts = catalogue.load_artworks()
        if art_key:
            k = arts.resolve(art_key)
            if not k:
                raise ApiError(404, "No painting of the library has this key.", code="artwork_not_found")
            art_key = k
        else:
            hit = entry.find_in_library(title, painter, arts)
            if hit and not entry.is_research_only(arts.get(hit)):
                raise ApiError(409, "This painting is already in the library (from a book). Send its key as artwork_key to add web "
                                    "research to it.", code="already_in_library", artwork_key=hit)
            art_key = hit
        key = art_key if art_key and store.KEY_RE.fullmatch(art_key) else entry.make_key(title, painter)
        open_runs = [x for x in (job.view(x, _manager(request)) for x in store.runs_of(key)) if x.get("status") in OPEN_STATUSES]
        if open_runs:
            raise ApiError(409, f"This painting already has a run that is {open_runs[0]['status']}: finish it (accept, reject or cancel) "
                                "first.", code="research_exists", run=open_runs[0]["id"], status_now=open_runs[0]["status"])
        env = _env(request)
        est = budget.estimate(env.cfg)
        if not _flag(body.get("confirm_paid")):
            raise ApiError(422, "confirm_paid must be true: a web research costs money (about $%.2f, at most $%.2f)."
                           % (est["planned_usd"], est["cap_usd"]), code="confirm_required", estimate=est)
        preflight(env)
        run = store.new_run(key, ident, actor=actor, artwork_key=art_key, note=note)
        try:
            rec = job.start(run["id"], env=env, manager=_manager(request))
        except ResearchError as e:
            entry.remove_folder(run["id"])
            raise _err(e)
        except Exception:
            entry.remove_folder(run["id"])
            raise
        return {**_full(store.load(run["id"]), actor), "job": rec, "estimate": est}

    @r.get("/{rid}")
    def show(rid: str, request: Request, actor: str | None = Query(None)):
        who = actor_of({"actor": actor}) if actor else "human"
        return _full(load(rid, request), who)

    @r.get("/{rid}/text")
    def text(rid: str, request: Request, which: str = Query("final")):
        if which not in ("final", "draft"):
            raise ApiError(422, "which must be final or draft", code="invalid_field",
                           fields=[{"path": "which", "problem": "final or draft", "allowed": ["final", "draft"]}])
        load(rid, request)
        f = store.run_dir(rid) / ("final.md" if which == "final" else "text.md")
        if not f.is_file():
            raise ApiError(404, "This run has no text yet.", code="research_no_text")
        return PlainTextResponse(f.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")

    @r.get("/{rid}/picture")
    def picture(rid: str, request: Request, w: int | None = Query(None)):
        run = load(rid, request)
        name = str((run.get("picture") or {}).get("file") or "")
        f = store.run_dir(rid) / name
        if not name or "/" in name or not f.is_file():
            raise ApiError(404, "This run has no picture.", code="research_no_picture")
        if w is None:
            return FileResponse(f)
        if w not in PICTURE_WIDTHS:
            raise ApiError(422, "w must be one of %s" % ", ".join(map(str, PICTURE_WIDTHS)), code="invalid_field",
                           fields=[{"path": "w", "problem": "not an allowed width", "allowed": list(PICTURE_WIDTHS)}])
        from PIL import Image
        with Image.open(f) as im:
            im = im.convert("RGB")
            im.thumbnail((w, w * 4))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
        return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=300"})

    @r.get("/{rid}/pages")
    def page_list(rid: str, request: Request):
        run = load(rid, request)
        used = {s.get("id") for s in run.get("sources") or []}
        return {"pages": [{"id": p.get("id"), "url": p.get("url"), "title": p.get("title"), "publisher": p.get("publisher"),
                           "words": p.get("words"), "used": p.get("id") in used} for p in store.pages(rid)]}

    @r.get("/{rid}/pages/{page_id}")
    def page(rid: str, page_id: str, request: Request):
        load(rid, request)
        try:
            f = store.page_path(rid, page_id)
        except ResearchError as e:
            raise _err(e)
        p = store.read_json(f)
        if not isinstance(p, dict):
            raise ApiError(404, "No stored page has this number.", code="research_page_not_found")
        return p

    @r.post("/{rid}/continue")
    def answer(rid: str, request: Request, body: dict = Body(...)):
        actor = actor_of(body)
        load(rid, request)
        if actor != "human":
            raise ApiError(403, "Only the owner answers a question about nudity or gore.", code="gate_needs_human",
                           gate="research_owner_answer", actor=actor)
        value = body.get("answer")
        if not isinstance(value, str):
            raise ApiError(422, "answer must be continue or stop", code="invalid_field",
                           fields=[{"path": "answer", "problem": "continue or stop", "allowed": ["continue", "stop"]}])
        try:
            out = job.answer(rid, value, actor=actor, env=_env(request), manager=_manager(request))
        except ResearchError as e:
            raise _err(e)
        return {**_full(out["run"], actor), **({"job": out["job"]} if out.get("job") else {})}

    @r.post("/{rid}/accept")
    def accept(rid: str, request: Request, body: dict = Body(default={})):
        actor = actor_of(body)
        load(rid, request)
        try:
            out = entry.accept(rid, actor=actor, rebuild=getattr(request.app.state, "research_rebuild", True))
        except ResearchError as e:
            raise _err(e)
        return {**_full(out["run"], actor), "entry": out["entry"], "artwork_key": out["artwork_key"],
                "dossier_words": out["dossier_words"]}

    @r.post("/{rid}/reject")
    def reject(rid: str, request: Request, body: dict = Body(default={})):
        actor = actor_of(body)
        why = body.get("why")
        if why is not None and not isinstance(why, str):
            raise ApiError(422, "why must be a string", code="invalid_field", fields=[{"path": "why", "problem": "must be a string"}])
        load(rid, request)
        try:
            run = entry.reject(rid, actor=actor, why=why)
        except ResearchError as e:
            raise _err(e)
        return _full(run, actor)

    @r.post("/{rid}/rerun")
    def rerun(rid: str, request: Request, body: dict = Body(...)):
        actor = actor_of(body)
        frm = body.get("from")
        if not isinstance(frm, str) or frm not in job.RERUN_FROM:
            raise ApiError(422, "from must be one of " + ", ".join(job.RERUN_FROM), code="invalid_field",
                           fields=[{"path": "from", "problem": "unknown pass", "allowed": list(job.RERUN_FROM)}])
        note = _str(body, "note")
        env = _env(request)
        if not _flag(body.get("confirm_paid")):
            raise ApiError(422, "confirm_paid must be true: running again costs money (the run's cap still holds).",
                           code="confirm_required", estimate=budget.estimate(env.cfg))
        load(rid, request)
        if frm in ("look", "gate", "pages", "overview"):
            preflight(env)
        try:
            rec = job.rerun(rid, frm, note=note, actor=actor, env=env, manager=_manager(request))
        except ResearchError as e:
            raise _err(e)
        return {**_full(store.load(rid), actor), "job": rec}

    @r.post("/{rid}/cancel")
    def cancel(rid: str, request: Request, body: dict = Body(default={})):
        actor = actor_of(body)
        load(rid, request)
        try:
            run = job.cancel(rid, _manager(request))
        except ResearchError as e:
            raise _err(e)
        return _full(run, actor)

    return r


__all__ = ["make_router", "next_actions", "preflight", "BUSY_FIX"]
