"""`POST /api/projects/{pid}/sources/refresh` (worker srcrefresh): take the project's book text from the library again (bti/library/refresh.py).

    body   {"actor": "..."} (optional: who asks, for the change log; `human` when left out)
    200    {changed, text_changed, files: {changed, added, removed}, stale: ["outline", "narration"], history, batch, brief_sha, from_brief_sha, sentence}
    409    sources_job_running (a job of the project runs: wait for it), sources_no_library, sources_work_missing, document_corrupt
No model, no cost, no gate. Mounted from app.py with the app's job registries (the same three the state answer reads)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Body, Request
from fastapi.concurrency import run_in_threadpool

from .common import ApiError


def sentence(res: dict) -> str:
    """The Vietnamese line of the answer (the page and `bti do` show it)."""
    if not res.get("changed"):
        return "Nguồn sách của dự án đã giống thư viện, không có gì để cập nhật."
    if not res.get("text_changed"):
        return "Đã cập nhật tệp nguồn từ thư viện; chữ sách không đổi nên dàn ý và lời dẫn vẫn dùng được."
    if res.get("stale"):
        names = {"outline": "dàn ý", "narration": "lời dẫn"}
        return ("Đã cập nhật chữ sách từ thư viện (bản cũ giữ trong history). " + " và ".join(names[k] for k in res["stale"]).capitalize()
                + " được viết từ chữ cũ nên cần viết lại; thẻ kết cũng được làm lại.")
    return "Đã cập nhật chữ sách từ thư viện (bản cũ giữ trong history)."


def make_router(projects_root: Path, *, pdir: Callable[[str], Path], script_jobs=None, preview_jobs=None, longjobs=None) -> APIRouter:
    r = APIRouter(prefix="/api", tags=["sources"])

    @r.post("/projects/{pid}/sources/refresh")
    async def refresh(pid: str, request: Request, body: Any = Body(default=None)):
        from bti.library import refresh as R
        from . import state_api
        d = pdir(pid)
        actor = body.get("actor") if isinstance(body, dict) else None
        if actor is not None and (not isinstance(actor, str) or not actor.strip() or len(actor) > 120):
            raise ApiError(422, "actor must be a short text", code="invalid_field", field="actor")
        mgr = getattr(request.app.state, "longjob_manager", None) or longjobs
        running = state_api.running_jobs(pid, d, script_jobs, preview_jobs, mgr)
        if running:
            raise ApiError(409, "a job of the project is running (%s): the sources are not changed under it" % ", ".join(str(j["kind"]) for j in running),
                           code="sources_job_running", jobs=[{"id": j["id"], "kind": j["kind"]} for j in running])
        try:
            res = await run_in_threadpool(R.refresh_sources, d, actor=(actor or "human").strip())
        except R.RefreshError as e:
            raise ApiError(e.status, e.message, code=e.code, **e.extra)
        return {**res, "sentence": sentence(res)}

    return r
