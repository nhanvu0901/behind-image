"""HTTP API of step 6, the export (design 2026-11-16 section 8).

    GET  /api/projects/{pid}/export                  what is ready, the plan, the manifest and report card, the files
    POST /api/projects/{pid}/export/start            start the long job (progress and cancel: /api/longjobs/{id})
    GET  /api/projects/{pid}/export/files/{name}     a file of the export folder, with range requests

Mounted by app.py through `router`; the projects folder comes from `app.state.projects_root`.
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from fastapi import APIRouter, Request, Body
from fastapi.responses import Response, StreamingResponse

from bti.export import check, run
from bti.export.errors import ExportError
from bti.export.settings import load_settings

from .common import ApiError, valid_pid

router = APIRouter(prefix="/api")

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
CHUNK = 1024 * 1024
TYPES = {".mp4": "video/mp4", ".txt": "text/plain; charset=utf-8", ".json": "application/json"}


def project_dir(request: Request, pid: str) -> Path:
    root = Path(request.app.state.projects_root)
    if not valid_pid(pid):
        raise ApiError(404, "project not found", code="project_not_found")
    d = root / pid
    if not d.is_dir() or (d.is_symlink() and not d.resolve().is_relative_to(root.resolve())):
        raise ApiError(404, "project not found", code="project_not_found")
    return d


def _fail(e: ExportError) -> ApiError:
    return ApiError(e.status, e.message, code=e.code, **e.extra)


class RangeNotSatisfiable(Exception):
    pass


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """`(first, last)` byte positions (inclusive) of a single `bytes=` range; None when there is no usable header (serve the
    whole file); RangeNotSatisfiable when the range lies outside the file. Several ranges are answered with the whole file."""
    if not header:
        return None
    m = re.fullmatch(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", header)
    if not m:
        return None
    a, b = m.groups()
    if a == "" and b == "":
        return None
    if a == "":                                   # the last n bytes
        n = int(b)
        if n == 0 or size == 0:
            raise RangeNotSatisfiable()
        return max(0, size - n), size - 1
    first = int(a)
    last = size - 1 if b == "" else min(int(b), size - 1)
    if first >= size or last < first:
        raise RangeNotSatisfiable()
    return first, last


def _iter_file(path: Path, first: int, last: int):
    remaining = last - first + 1
    with open(path, "rb") as f:
        f.seek(first)
        while remaining > 0:
            data = f.read(min(CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def export_file(d: Path, name: str, range_header: str | None, head: bool = False, download: bool = False) -> Response:
    """A regular file directly inside `<project>/export`; never a link, never a path."""
    edir = d / "export"
    if not NAME_RE.fullmatch(name or "") or ".." in name:
        raise ApiError(404, "not found", code="export_file_not_found")
    if Path(name).suffix.lower() in (".srt", ".ass", ".ssa"):
        raise ApiError(404, "not found", code="export_file_not_found")
    p = edir / name
    try:
        if p.is_symlink() or not p.is_file() or p.resolve().parent != edir.resolve():
            raise ApiError(404, "not found", code="export_file_not_found")
        size = p.stat().st_size
    except OSError:
        raise ApiError(404, "not found", code="export_file_not_found")
    if name == "description.txt":
        try:
            original = p.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ApiError(404, "not found", code="export_file_not_found")
        cleaned = clean_description(original)
        if cleaned != original:
            data = cleaned.encode("utf-8")
            base = {"Accept-Ranges": "bytes", "Content-Disposition": '%s; filename="%s"' % ("attachment" if download else "inline", name), "Cache-Control": "no-cache"}
            try:
                rng = parse_range(range_header, len(data))
            except RangeNotSatisfiable:
                return Response(status_code=416, headers={**base, "Content-Range": "bytes */%d" % len(data)})
            first, last = rng if rng else (0, len(data) - 1)
            headers = {**base, "Content-Length": str(max(0, last - first + 1))}
            if rng:
                headers["Content-Range"] = "bytes %d-%d/%d" % (first, last, len(data))
            return Response(content=b"" if head else data[first:last + 1], status_code=206 if rng else 200,
                            headers=headers, media_type="text/plain; charset=utf-8")
    ctype = TYPES.get(p.suffix.lower()) or mimetypes.guess_type(name)[0] or "application/octet-stream"
    base = {"Accept-Ranges": "bytes", "Content-Disposition": '%s; filename="%s"' % ("attachment" if download else "inline", name), "Cache-Control": "no-cache"}
    try:
        rng = parse_range(range_header, size)
    except RangeNotSatisfiable:
        return Response(status_code=416, headers={**base, "Content-Range": "bytes */%d" % size})
    first, last = rng if rng else (0, size - 1)
    length = max(0, last - first + 1)
    headers = {**base, "Content-Length": str(length)}
    status = 200
    if rng:
        status = 206
        headers["Content-Range"] = "bytes %d-%d/%d" % (first, last, size)
    if head or length == 0:
        return Response(status_code=status, headers=headers, media_type=ctype)
    return StreamingResponse(_iter_file(p, first, last), status_code=status, headers=headers, media_type=ctype)


def _job_dict(manager, pid: str):
    try:
        return run._active(manager, pid)
    except Exception:   # noqa: BLE001 - the long-job runner is not there (yet): there is no job
        return None


def clean_description(text: str) -> str:
    """Remove the obsolete stock CC promise from a legacy description in responses."""
    return re.sub(r"(?im)^\s*Subtitles available\s*[-—]\s*turn on CC\.\s*$", "", text).rstrip() + "\n"


def public_manifest(m: dict | None) -> dict | None:
    if m is None:
        return None
    out = dict(m)
    names = m.get("files") if isinstance(m.get("files"), dict) else {}
    out["files"] = {k: v for k, v in names.items() if k in run.FILE_NAMES}
    out.pop("cues", None)
    out.pop("cue_problems", None)
    out["report"] = [item for item in (m.get("report") or []) if item.get("key") not in ("subtitles", "cues")]
    out["report_status"] = check.worst(out["report"])
    return out


def review_leftovers_payload(d: Path) -> dict | None:
    from .pipeline_api import project_meta
    from bti.draft.review import _revision, load_report
    from bti.visual.leftovers import acceptance_of, project_review, wait_reason
    if project_meta(d, strict=True).get('pipeline', 'legacy') != 'visual' or not (d / 'storyboard.json').is_file():
        return None
    try:
        revision = _revision(d)
    except (OSError, ValueError, TypeError):
        return None
    report = load_report(d, revision) or {}
    items, owner = project_review(d, report=report)
    for item in items:
        still = item.get('still')
        if isinstance(still, str):
            item['still_url'] = f'/api/projects/{d.name}/export/review-stills/{Path(still).name}'
    reviewed = report.get('review_kind') == 'visual' and not any(w.get('code') == 'review_incomplete' for w in report.get('warnings', []) if isinstance(w, dict))
    result = {'reason': wait_reason(d), 'revision': revision, 'reviewed': reviewed, 'items': items, 'acceptance': acceptance_of(d)}
    if owner:
        result['output_folder_owner'] = owner
    return result


def payload(d: Path, manager=None) -> dict:
    """The page's picture of the export. Never raises for a project that is simply not ready: `blocked` says why."""
    pid = d.name
    settings = load_settings()
    try:
        mgr = manager or run.get_manager()
    except Exception:   # noqa: BLE001
        mgr = None
    job = _job_dict(mgr, pid) if mgr is not None else None
    st = run.state(d, manager=mgr if mgr is not None else _NoManager())
    m = run.read_manifest(d)
    out: dict = {"state": st["state"], "detail": st["detail"], "reason": st.get("reason"), "job": job, "blocked": None, "plan": None,
                 "manifest": public_manifest(m), "files": [], "description": None}
    try:
        inp = run.load_inputs(d)
        out["plan"] = run.plan_for(d, settings, inputs=inp)
    except ExportError as e:
        out["blocked"] = {"code": e.code, "detail": e.message}
    except Exception:   # noqa: BLE001 - e.g. the engine cannot open the storyboard: say so, do not fail the page
        out["blocked"] = {"code": "plan_failed", "detail": "the export could not be planned"}
    if m and st["state"] in ("done", "stale"):
        names = m.get("files") if isinstance(m.get("files"), dict) else {}
        base = "/api/projects/%s/export/files/" % pid
        for key in run.FILE_NAMES:
            n = names.get(key)
            f = d / "export" / n if isinstance(n, str) else None
            if f is not None and f.is_file():
                out["files"].append({"key": key, "name": n, "size": f.stat().st_size, "url": base + n})
        try:
            if isinstance(names.get("description"), str):
                out["description"] = clean_description((d / "export" / names["description"]).read_text(encoding="utf-8")[:20000])
        except OSError:
            pass
    from .thumbnail_api import publishing_payload
    out.update(publishing_payload(d, mgr))
    out['review_leftovers'] = review_leftovers_payload(d)
    return out


class _NoManager:
    def active(self, *a, **k):
        return None


@router.get("/projects/{pid}/export")
def get_export(pid: str, request: Request):
    return payload(project_dir(request, pid))


def _require_owner_for_export_faults(project_dir):
    from bti.auto_run.checks import export_stoppers

    issues = export_stoppers(project_dir)
    if issues:
        raise ApiError(403, "Còn lỗi cần chủ dự án xem trước khi xuất.", code="automatic_export_blocked", issues=issues)


@router.post("/projects/{pid}/export/start")
def start_export(pid: str, request: Request, body: dict = Body(default={})):
    d = project_dir(request, pid)
    from .auto_api import actor_of
    from .pipeline_api import project_meta
    from .state_api import visual_composition_needs
    from bti.visual.leftovers import wait_reason
    from .common import save_lock
    with save_lock(d):
        if actor_of(body) != "human":
            _require_owner_for_export_faults(d)
        visual = project_meta(d, strict=True).get("pipeline", "legacy") == "visual"
        if visual and visual_composition_needs(d):
            raise ApiError(422, "Hãy sửa kịch bản hình và tạo lại storyboard trước khi xuất.", code="validation_failed")
        reason = wait_reason(d) if visual and (d / 'storyboard.json').is_file() else None
        if reason:
            detail = ('Storyboard này chưa được xem lại; hãy quyết định ở bước Xuất video.' if reason == 'not_reviewed'
                      else 'Hãy xem các điểm còn lại và cho phép xuất ở bước Xuất video.')
            raise ApiError(403, detail, code="review_leftovers_need_owner", reason=reason)
        try:
            job = run.start(d)
        except ExportError as e:
            raise _fail(e)
    jid = job.get("id") if isinstance(job, dict) else getattr(job, "id", job)
    return {"job_id": jid, "job": job if isinstance(job, dict) else None}


@router.post('/projects/{pid}/export/accept-leftovers')
def accept_leftovers(pid: str, request: Request, body: dict = Body(default={})):
    from bti.auto import RUN_ACTOR
    from bti.longjob import manager as default_manager
    from .auto_api import gate_actor
    from .common import save_lock
    from bti.visual import leftovers
    d = project_dir(request, pid)
    manager = getattr(request.app.state, 'longjob_manager', None) or default_manager
    by_run = body.get('actor') == RUN_ACTOR and bool(manager.active(pid, 'auto'))
    actor = gate_actor(d, 'leftovers', body, by_run=by_run)
    from .pipeline_api import project_meta
    if project_meta(d, strict=True).get('pipeline', 'legacy') != 'visual':
        raise ApiError(409, 'Dự án này không dùng rà soát hình.', code='validation_failed')
    with save_lock(d):
        try:
            current = leftovers._revision(d)
        except (OSError, ValueError, TypeError):
            raise ApiError(409, 'Chưa đọc được storyboard.', code='validation_failed')
        if body.get('base_rev') != current:
            raise ApiError(409, 'Storyboard đã thay đổi.', code='stale_revision', rev=current)
        if actor != 'human':
            _require_owner_for_export_faults(d)
        return leftovers.accept_detail(d, actor=actor, output_root=getattr(request.app.state, 'output_root', None))


@router.get('/projects/{pid}/export/review-stills/{name}')
def review_still(pid: str, name: str, request: Request):
    from bti.output.publish import folder_lock, read_state
    from bti.visual.leftovers import review_output_folder

    d = project_dir(request, pid)
    if not NAME_RE.fullmatch(name) or not name.endswith('.jpg'):
        raise ApiError(404, 'not found', code='export_file_not_found')
    folder = review_output_folder(d)
    if folder is None:
        raise ApiError(404, 'not found', code='export_file_not_found')
    with folder_lock(folder):
        state = read_state(folder) or {}
        stills = folder / 'review_leftovers'
        path = stills / name
        if state.get('project') == pid and not stills.is_symlink() and not path.is_symlink() and path.is_file():
            return Response(path.read_bytes(), media_type='image/jpeg')
    raise ApiError(404, 'not found', code='export_file_not_found')


@router.api_route("/projects/{pid}/export/files/{name}", methods=["GET", "HEAD"])
def get_export_file(pid: str, name: str, request: Request, download: int = 0):
    return export_file(project_dir(request, pid), name, request.headers.get("range"), head=request.method == "HEAD", download=bool(download))


# ------------------------------------------------------------------------------------------------ short (9:16)
def _short_http_error(exc) -> ApiError:
    code = getattr(exc, "code", "short_render_failed")
    status_map = {
        "spend_needs_human": 403,
        "confirm_required": 422,
        "short_not_published": 409,
        "short_output_owner": 409,
        "busy": 409,
        "short_plan_invalid": 422,
        "short_unknown_fact": 422,
        "short_unsupported_claim": 422,
        "short_region_missing": 422,
        "short_media_missing": 422,
        "short_duration_invalid": 422,
    }
    status = status_map.get(code, 409)
    extra = {}
    if getattr(exc, "fields", None):
        extra["fields"] = [{"path": f, "problem": exc.detail} for f in exc.fields]
    if getattr(exc, "retry", None):
        extra["retry"] = exc.retry
    if getattr(exc, "fix", None):
        extra["fix"] = exc.fix
    return ApiError(status, exc.detail, code=code, **extra)


@router.get("/projects/{pid}/export/short")
def get_short(pid: str, request: Request):
    from bti.shorts import job as short_job
    d = project_dir(request, pid)
    mgr = getattr(request.app.state, "longjob_manager", None) or run.get_manager()
    out_root = getattr(request.app.state, "output_root", None)
    st = short_job.public_status(d, output_root=out_root, manager=mgr)
    if st is None:
        return {
            "schema": short_job.STATUS_SCHEMA,
            "state": "none",
            "current": False,
            "published": False,
            "provider": "chatterbox",
            "source_provider": None,
            "job_id": None,
            "progress": 0.0,
            "error": None,
            "warnings": [],
            "video": None,
            "text": None,
            "video_url": None,
            "text_url": None,
        }
    return st


@router.post("/projects/{pid}/export/short/generate")
def start_short_generate(pid: str, request: Request, body: dict = Body(default={})):
    from bti import auto as auto_mod
    from bti.shorts import ShortError, job as short_job
    from .auto_api import actor_of
    d = project_dir(request, pid)
    if not isinstance(body, dict):
        raise ApiError(422, "body must be an object", code="invalid_field", field="body")
    if body.get("provider") == "azure_omni_vc":
        raise ApiError(
            403,
            "Paid Azure Short voice requires the owner on the Export page.",
            code="spend_needs_human",
            kind="paid",
        )
    actor = actor_of(body)
    force = bool(body.get("force", False))
    plan = body.get("plan")
    if plan is not None and not isinstance(plan, dict):
        raise ApiError(422, "plan must be a JSON object", code="short_plan_invalid", field="plan")

    if actor != "human":
        auto_doc, _prob = auto_mod.read_project(d)
        if not auto_mod.spend_allowed(auto_doc, "machine_time"):
            raise ApiError(403, "Owner has not permitted machine_time spending for this project.", code="spend_needs_human", kind="machine_time", actor=actor)
        if plan is None and not short_job._has_valid_saved_plan(d) and not auto_mod.spend_allowed(auto_doc, "model"):
            raise ApiError(403, "Owner has not permitted model spending for this project.", code="spend_needs_human", kind="model", actor=actor)

    mgr = getattr(request.app.state, "longjob_manager", None) or run.get_manager()
    out_root = getattr(request.app.state, "output_root", None)
    try:
        return short_job.start_short(d, mgr, actor=actor, force=force, plan=plan, paid=False, output_root=out_root)
    except ShortError as exc:
        raise _short_http_error(exc)


@router.post("/projects/{pid}/export/short/generate-final")
def start_short_generate_final(pid: str, request: Request, body: dict = Body(default={})):
    from bti.shorts import ShortError, job as short_job
    from .auto_api import paid_actor
    d = project_dir(request, pid)
    if not isinstance(body, dict):
        raise ApiError(422, "body must be an object", code="invalid_field", field="body")
    actor = paid_actor(body)
    if body.get("confirm_paid") is not True:
        raise ApiError(422, "confirm_paid: true is required for paid Azure Short voice.", code="confirm_required", field="confirm_paid")
    plan = body.get("plan")
    if plan is not None and not isinstance(plan, dict):
        raise ApiError(422, "plan must be a JSON object", code="short_plan_invalid", field="plan")
    mgr = getattr(request.app.state, "longjob_manager", None) or run.get_manager()
    out_root = getattr(request.app.state, "output_root", None)
    try:
        return short_job.start_short(
            d,
            mgr,
            actor=actor,
            force=bool(body.get("force", True)),
            plan=plan,
            paid=True,
            confirm_paid=True,
            output_root=out_root,
        )
    except ShortError as exc:
        raise _short_http_error(exc)


@router.api_route("/projects/{pid}/export/short/video", methods=["GET", "HEAD"])
def get_short_video(pid: str, request: Request, download: int = 0):
    d = project_dir(request, pid)
    sdir = d / "short"
    p = sdir / "short.mp4"
    try:
        if p.is_symlink() or not p.is_file() or p.resolve().parent != sdir.resolve():
            raise ApiError(404, "not found", code="export_file_not_found")
        size = p.stat().st_size
    except OSError:
        raise ApiError(404, "not found", code="export_file_not_found")
    base = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": '%s; filename="short.mp4"' % ("attachment" if download else "inline"),
        "Cache-Control": "no-cache",
    }
    try:
        rng = parse_range(request.headers.get("range"), size)
    except RangeNotSatisfiable:
        return Response(status_code=416, headers={**base, "Content-Range": "bytes */%d" % size})
    first, last = rng if rng else (0, size - 1)
    length = max(0, last - first + 1)
    headers = {**base, "Content-Length": str(length)}
    status = 200
    if rng:
        status = 206
        headers["Content-Range"] = "bytes %d-%d/%d" % (first, last, size)
    if request.method == "HEAD" or length == 0:
        return Response(status_code=status, headers=headers, media_type="video/mp4")
    return StreamingResponse(_iter_file(p, first, last), status_code=status, headers=headers, media_type="video/mp4")


@router.get("/projects/{pid}/export/short/text")
def get_short_text(pid: str, request: Request, download: int = 0):
    d = project_dir(request, pid)
    sdir = d / "short"
    p = sdir / "short.txt"
    try:
        if p.is_symlink() or not p.is_file() or p.resolve().parent != sdir.resolve():
            raise ApiError(404, "not found", code="export_file_not_found")
        data = p.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ApiError(404, "not found", code="export_file_not_found")
    headers = {
        "Content-Disposition": '%s; filename="short.txt"' % ("attachment" if download else "inline"),
        "Cache-Control": "no-cache",
    }
    return Response(content=data, media_type="text/plain; charset=utf-8", headers=headers)
