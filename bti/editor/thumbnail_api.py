"""The export step's thumbnails, and the optional caption."""
from fastapi import APIRouter, Body
from fastapi.responses import FileResponse

from bti import auto
from bti.export import run as export_run
from bti.thumbnail import job, render
from bti.thumbnail.caption import CaptionError, has_caption, save_caption
from bti.thumbnail.inputs import document, thumbnail_dir

from .auto_api import actor_of
from .common import ApiError, save_lock


def payload(pdir):
    folder = thumbnail_dir(pdir)
    if folder.is_symlink() or not folder.resolve().is_relative_to(pdir.resolve()):
        return {}
    manifest = document(folder / render.MANIFEST)
    if not manifest:
        return {}
    base = f"/api/projects/{pdir.name}/export/thumbnails/"
    return {**manifest, "images": {name: base + name for name in render.available_files(pdir, manifest)}}


def make_router(*, pdir, manager):
    router = APIRouter(prefix="/api/projects/{pid}/export/thumbnails", tags=["thumbnails"])

    @router.get("")
    def get_thumbnails(pid: str):
        return payload(pdir(pid))

    @router.get("/{name}")
    def get_image(pid: str, name: str, download: bool = False):
        d = pdir(pid)
        if name not in payload(d).get("images", {}):
            raise ApiError(404, "The thumbnail file is not available.", code="thumbnail_file_not_found")
        return FileResponse(thumbnail_dir(d) / name, media_type="image/jpeg", filename=name,
                            content_disposition_type="attachment" if download else "inline",
                            headers={"Cache-Control": "no-cache"})

    @router.post("/make")
    def make(pid: str, body: dict = Body(default={})):
        d = pdir(pid)
        mgr = manager
        actor = actor_of(body)
        with save_lock(d):
            if export_run.state(d, mgr)["state"] != "done":
                raise ApiError(409, "Finish exporting the video first.", code="export_not_done")
            reason = body.get("caption_reason") if actor == auto.RUN_ACTOR and mgr.active(pid, "auto") and not has_caption(d) else None
            result = render.render_project(d, caption_reason=reason if isinstance(reason, str) else None)
        job.refresh_output(d)
        return result

    @router.post("/caption")
    def generate(pid: str, body: dict = Body(default={})):
        d = pdir(pid)
        mgr = manager
        actor = actor_of(body)
        by_run = actor == auto.RUN_ACTOR and bool(mgr.active(pid, "auto"))
        with save_lock(d):
            record = job.start(d, manager=mgr, actor=actor, model=body.get("model"), by_run=by_run)
        meta = record.get("meta") or {}
        return {"job_id": record["id"], "model": meta.get("model"), "agent": meta.get("agent")}

    @router.put("/caption")
    def set_caption(pid: str, body: dict = Body(...)):
        d = pdir(pid)
        with save_lock(d):
            try:
                result = {"caption": save_caption(d, body.get("text"), by=actor_of(body),
                                                  key=body.get("key"), line_break=body.get("break"))}
            except CaptionError as exc:
                raise ApiError(422, str(exc), code=exc.code) from exc
            if export_run.state(d, manager)["state"] == "done":
                result["thumbnails"] = render.render_project(d)
        job.refresh_output(d)
        return result

    return router
