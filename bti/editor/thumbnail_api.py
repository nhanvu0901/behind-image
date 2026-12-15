"""Start the export step's text-only thumbnail prompt job."""
from fastapi import APIRouter, Body

from bti.thumbnail import job, store
from bti.title import store as titles

from .auto_api import actor_of


def publishing_payload(d, manager):
    doc, _ = titles.read(d)
    publishing = titles.publishing(doc)
    return {"publishing_title": {"rev": titles.revision(doc), **publishing},
            "thumbnail_prompt": store.for_title(d, publishing["youtube_title"]),
            "thumbnail_prompt_job": manager.active(d.name, job.KIND) if manager is not None else None}


def make_router(*, pdir, manager):
    router = APIRouter(prefix="/api/projects/{pid}/export/thumbnail-prompt", tags=["export"])

    @router.get("")
    def get_prompt(pid: str):
        return publishing_payload(pdir(pid), manager)

    @router.post("")
    def post_prompt(pid: str, body: dict = Body(default={})):
        rec = job.start(pdir(pid), manager=manager, actor=actor_of(body), model=body.get("model"))
        return {"job_id": rec["id"]}

    return router
