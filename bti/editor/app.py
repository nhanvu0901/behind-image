"""FastAPI app factory for the editing page backend (design section 9).

Run: uvicorn bti.editor.app:create_app --factory --host 127.0.0.1 --port 8560
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from PIL import Image
from starlette.exceptions import HTTPException as StarletteHTTPException

from bti.engine import limits
from bti.engine.errors import DataError, RenderError
from bti.library.catalogue import LibraryDataError
from bti.longjob import manager as longjob_manager
from bti.longjob.api import router as longjob_router
from bti.script.runner import ScriptJobs
from bti.script.store import DocumentCorrupt, ProjectGone, forget_lock, make_parent, read_file_text, script_lock

from . import audio as audio_mod
from . import hints as hints_mod
from . import frames as frames_mod
from . import jobs as jobs_mod
from . import proposals as prop_mod
from .common import (ApiError, DepthLimitMiddleware, ITEM_RE, REPO_ROOT, STYLE_RE, compute_rev, finite_number,
                     forget_save_lock, id_field, now_iso, quarantine, read_json, safe_join, save_lock as storyboard_lock,
                     scrub_paths, segment_ok, storyboard_approval, storyboard_shape_problem, strip_derived, text_field, valid_pid, write_json_atomic)
from . import engine_adapter as engine_adapter_mod
from .draft_api import router as draft_router
from .engine_adapter import ENGINE_LOCK, EngineAdapter
from .export_api import router as export_router
from .media_adapter import LicenceRejected, MediaAdapter
from .picks_api import router as picks_router
from .voice_api import router as voice_router
from .settings_api import router as settings_router
from bti.fsio import atomic_replace

PLACEHOLDER = """<!doctype html><meta charset="utf-8"><title>BTI editor</title>
<body style="font-family:sans-serif;margin:3em"><h1>BTI editor backend is running</h1>
<p>The frontend has not been installed yet (<code>bti/editor/static/index.html</code> is missing).</p>
<p><a href="/api/health">/api/health</a> &middot; <a href="/api/projects">/api/projects</a> &middot;
<a href="/docs">/docs</a></p></body>"""

for _ext, _mt in ((".m4a", "audio/mp4"), (".mp4", "video/mp4"), (".webp", "image/webp"), (".js", "text/javascript")):
    mimetypes.add_type(_mt, _ext)

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VID_EXT = {".mp4", ".webm", ".mov", ".m4v"}
UPLOAD_EXT = IMG_EXT | VID_EXT
MAX_UPLOAD = 80 * 1024 * 1024


def create_app(projects_root: str | Path | None = None, style_root: str | Path | None = None,
               engine_module: Any = "auto", media_module: Any = "auto",
               static_dir: str | Path | None = None, workers: int = 2, output_root: "str | Path | bool | None" = None) -> FastAPI:
    """`engine_module` / `media_module`: "auto" imports the real facade lazily,
    None forces the stub, a module object is used as given (tests). `output_root` (outfolder): the output folder (bti/output/); None = beside the projects folder, unless
    the projects folder was given explicitly (then none); False = none."""
    root = Path(projects_root or os.environ.get("BTI_PROJECTS_ROOT") or REPO_ROOT / "projects").resolve()
    sroot = Path(style_root or REPO_ROOT / "style").resolve()
    static = Path(static_dir or Path(__file__).parent / "static")
    engine = EngineAdapter(root, sroot, engine_module)
    media = MediaAdapter(root, media_module)
    jobs = jobs_mod.JobManager(workers, root)
    script_jobs = ScriptJobs(projects_root=root)          # one registry, shared by the script router and by delete-project
    longjob_manager.configure(projects_root=root)         # the long-job runner (voice, draft, export, picks suggestions): one per process
    rev_cache: dict[str, tuple[tuple, str]] = {}
    identity_layout_cache: dict[str, tuple[str, list[dict]]] = {}
    readable: dict[str, tuple] = {}                        # pid -> (mtime_ns, size) of a storyboard.json known to load

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            longjob_manager.startup()       # release a heavy lock of ours whose process died with the last run
        except Exception:                   # noqa: BLE001 - the lock folder may not exist on this machine
            logging.getLogger("bti.editor").warning("heavy-slot start-up check failed", exc_info=True)
        sd = getattr(app.state, "short_dispatcher", None)
        if sd is not None:
            output_hooks.register_short_wake(sd.wake)
            sd.start()
        try:
            yield
        finally:
            if sd is not None:
                output_hooks.register_short_wake(None)
                sd.stop()
            jobs.shutdown()

    app = FastAPI(title="BTI editor", docs_url="/docs", redoc_url=None, lifespan=lifespan)
    app.add_middleware(DepthLimitMiddleware)       # a JSON body nested deeper than 40 levels is 422 before any route sees it
    app.add_middleware(hints_mod.ErrorHintMiddleware)     # outermost: completes the error bodies no handler made (long-job routes, body limits)
    app.state.engine, app.state.media, app.state.jobs = engine, media, jobs
    app.state.script_jobs = script_jobs
    app.state.projects_root = root
    # outfolder: the output folder (bti/output/): where it is, and the hooks that fill it as the project moves (the last parts of the voice and export jobs look the root up here)
    from bti.output import hooks as output_hooks, paths as output_paths
    app.state.output_root = output_paths.output_root_for(root, output_root, projects_root_given=projects_root is not None)
    output_hooks.register(root, app.state.output_root)
    app.state.short_dispatcher = None
    if app.state.output_root is not None:
        from bti.shorts.job import ShortDispatcher
        app.state.short_dispatcher = ShortDispatcher(root, app.state.output_root, longjob_manager, script_jobs=script_jobs)
        app.add_middleware(output_hooks.OutputSyncMiddleware, projects_root=root, output_root=app.state.output_root)

    def reply(request: Request, body: dict, status: int, headers: dict | None = None) -> JSONResponse:
        """Every error answer carries `code`, `fix` and `retry` (bti/editor/hints.py); a key the error already has is never changed."""
        return JSONResponse(hints_mod.complete(body, status, hints_mod.pid_of_path(request.url.path)), status_code=status, headers=headers)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        return reply(request, {"detail": e.detail, **e.extra}, e.status)

    from bti.deploy_guard import DeployBusy

    @app.exception_handler(DeployBusy)
    async def _deploy_busy(request: Request, e: DeployBusy):
        return reply(request, {"detail": "A deploy is in progress; wait for it to finish.", "code": "project_busy"}, 409)

    @app.exception_handler(DataError)
    async def _data_error(request: Request, e: DataError):
        # the project's own data is unusable (missing or corrupt timing, unknown style...): the page can show the message
        return reply(request, {"detail": scrub_paths(e.message), "data_error": e.what, "code": hints_mod.data_error_code(e.what)}, 409)

    @app.exception_handler(RenderError)
    async def _render_error(request: Request, e: RenderError):
        # a technique could not draw because of the storyboard's values: the owner can fix them (never a 500)
        return reply(request, render_failed_body(e), 422)

    @app.exception_handler(DocumentCorrupt)
    async def _doc_corrupt(request: Request, e: DocumentCorrupt):
        # a file of the project (script document, project.json, a source text, a library file) cannot be read: 409 naming it
        return reply(request, {"detail": scrub_paths(str(e)), "data_error": getattr(e, "what", "script"), "code": "document_corrupt"}, 409)

    @app.exception_handler(LibraryDataError)
    async def _library_error(request: Request, e: LibraryDataError):
        return reply(request, {"detail": scrub_paths(str(e)), "data_error": "library", "code": "library_data_corrupt"}, 409)

    @app.exception_handler(ProjectGone)
    async def _project_gone(request: Request, e: ProjectGone):
        return reply(request, {"detail": "project not found", "code": "project_not_found"}, 404)

    @app.exception_handler(UnicodeEncodeError)
    async def _unicode_error(request: Request, e: UnicodeEncodeError):
        return reply(request, {"detail": "the text contains a character that cannot be stored (a lone surrogate); "
                                         "remove it and send again", "code": "bad_text_character"}, 422)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, e: StarletteHTTPException):
        # the framework's own refusals (no such route, wrong method): the same body as before, plus code, fix and retry
        code = {404: "route_not_found", 405: "method_not_allowed"}.get(e.status_code)
        return reply(request, {"detail": e.detail, **({"code": code} if code else {})}, e.status_code, getattr(e, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _request_invalid(request: Request, e: RequestValidationError):
        errors = jsonable_encoder(e.errors())
        return reply(request, {"detail": errors, "code": "invalid_request", "fields": hints_mod.validation_fields(errors)}, 422)

    @app.exception_handler(Exception)
    async def _any_error(request: Request, e: Exception):
        m = re.match(r"^/api/projects/([^/]+)", request.url.path)
        if isinstance(e, (FileNotFoundError, NotADirectoryError)) and m and not (root / m.group(1)).is_dir():
            return reply(request, {"detail": "project not found", "code": "project_not_found"}, 404)     # deleted while this request was running
        # last line of defence: a bug is still answered as JSON, without the Python message; the traceback goes to the log
        logging.getLogger("bti.editor").exception("unhandled error", exc_info=e)
        return reply(request, {"detail": f"internal error ({type(e).__name__}); this is a bug of the server, not of your input",
                               "code": "internal_error"}, 500)

    # ------------------------------------------------------------ helpers
    def pdir(pid: str) -> Path:
        if not valid_pid(pid):
            raise ApiError(404, "project not found", code="project_not_found")
        d = root / pid
        if not d.is_dir() or d.is_symlink() and not d.resolve().is_relative_to(root):
            raise ApiError(404, "project not found", code="project_not_found")
        return d

    def slock(pid: str):
        """The storyboard lock of project `pid` (lock order: see bti/script/store.py). The project must exist (404)."""
        return storyboard_lock(pdir(pid))

    def render_failed_body(e: RenderError) -> dict:
        return {"detail": scrub_paths(e.message), "code": "render_failed", "shot": e.shot, "overlay": e.overlay, "technique": e.technique,
            "asset": getattr(e, "asset", None)}

    def history_files(d: Path) -> list[Path]:
        h = d / "history"
        if not h.is_dir() or h.is_symlink():
            return []
        fs = [f for f in h.glob("*.json") if f.is_file() and not f.is_symlink()]
        return sorted(fs, key=lambda f: (f.stat().st_mtime_ns, f.name), reverse=True)

    def newest_valid_history(d: Path) -> str | None:
        for f in history_files(d):
            try:
                if isinstance(read_json(f), dict):
                    return f.name
            except (OSError, ValueError):
                continue
        return None

    def check_readable(pid: str, d: Path) -> None:
        """storyboard.json must load as an object, else a 409 that names the problem and the newest good copy in history/.
        (The answer is cached per file version, so the check costs one stat for a healthy file.)"""
        f = d / "storyboard.json"
        try:
            st = f.stat()
        except OSError:
            raise ApiError(404, "storyboard not found", code="storyboard_not_found")
        sig = (st.st_mtime_ns, st.st_size)
        if readable.get(pid) == sig:
            return
        try:
            text = read_file_text(f, "storyboard", missing_ok=False)
            doc = json.loads(text)
            problem = storyboard_shape_problem(doc)
        except DocumentCorrupt as e:
            problem = str(e).split("is corrupt: ", 1)[-1][:120]
        except (ValueError, RecursionError) as e:
            problem = ("it is not valid JSON (line %d, column %d)" % (e.lineno, e.colno)) if isinstance(e, json.JSONDecodeError) \
                else "it is not valid JSON"
        if problem:
            readable.pop(pid, None)
            engine.forget(pid)
            best = newest_valid_history(d)
            raise ApiError(409, "storyboard.json is corrupt: " + problem
                           + (f"; the newest good copy is history/{best} (POST .../storyboard/restore brings it back)" if best
                              else "; there is no good copy in history/"),
                           corrupt=True, restore_from=best, code="storyboard_corrupt",
                           **({} if best else {"fix": hints_mod.hint("no_history_copy", 404, pid)["fix"]}))
        readable[pid] = sig

    def project(pid: str):
        d = pdir(pid)
        if not (d / "storyboard.json").is_file():
            raise ApiError(404, "storyboard not found", code="storyboard_not_found")
        check_readable(pid, d)
        return engine.project(pid)

    def saved_storyboard(pid: str) -> dict:
        p = project(pid)
        with ENGINE_LOCK:
            return p.storyboard()

    def current_rev(pid: str) -> str:
        f = pdir(pid) / "storyboard.json"
        try:
            st = f.stat()
        except OSError:
            raise ApiError(404, "storyboard not found", code="storyboard_not_found")
        sig = (st.st_mtime_ns, st.st_size)
        hit = rev_cache.get(pid)
        if hit and hit[0] == sig:
            return hit[1]
        rev = compute_rev(saved_storyboard(pid))
        rev_cache[pid] = (sig, rev)
        return rev

    def render_key(pid: str, *, storyboard: dict | None = None, rev: str | None = None) -> str:
        """Key of everything a still depends on: the storyboard, the timing file, the style files and the media files it uses.
        The cached JPEGs and the ETag use it, so none of them can outlive a change of any of those."""
        d = pdir(pid)
        sb = saved_storyboard(pid) if storyboard is None else storyboard

        def sig(path: Path | None) -> str:
            try:
                st = path.stat() if path is not None else None
            except OSError:
                st = None
            return f"{st.st_mtime_ns}:{st.st_size}" if st else "-"
        parts = [current_rev(pid) if rev is None else rev]
        rel = sb.get("timing") or "timing.json"
        tf = None
        if isinstance(rel, str):
            try:
                tf = safe_join(d, rel)
            except ApiError:
                tf = None
        parts.append("timing=" + sig(tf))
        style = sb.get("style", "gae")
        sd = sroot / style if isinstance(style, str) and STYLE_RE.fullmatch(style) else None
        if sd is not None:
            parts.append("style=" + ",".join(sig(sd / n) for n in ("style.json", "techniques.json")))
            parts.append("patches=" + ",".join(sig(f) for f in sorted((sd / "patches").glob("*.json"))) if (sd / "patches").is_dir() else "patches=-")
        for k, a in sorted((sb.get("assets") or {}).items()) if isinstance(sb.get("assets"), dict) else []:
            f = None
            if isinstance(a, dict) and isinstance(a.get("file"), str):
                try:
                    f = safe_join(d, a["file"])
                except ApiError:
                    f = None
            parts.append(f"{k}={sig(f)}")
        return hashlib.sha1("|".join(parts).encode()).hexdigest()

    def state(pid: str) -> dict:
        p = project(pid)
        with ENGINE_LOCK:
            sb = p.storyboard()
            resolved = p.resolve()
            issues = p.validate()
            timing = p.timing()
            rev = compute_rev(sb)
            key = render_key(pid, storyboard=sb, rev=rev)
            if not any(i.get("level") == "error" for i in issues):
                cached = identity_layout_cache.get(pid)
                if cached is not None and cached[0] == key:
                    layout = cached[1]
                else:
                    layout = p.identity_text_issues(sb, resolved=resolved)
                    if not any(i.get("level") == "error" for i in layout):
                        identity_layout_cache[pid] = (key, layout)
                issues += layout
        from bti.draft.review import issues_for
        issues += issues_for(pdir(pid), rev)
        return {"storyboard": resolved, "timing": timing, "issues": issues, "rev": rev, "render_key": key}

    def save_result(pid: str, p) -> dict:
        with ENGINE_LOCK:
            sb = p.storyboard()
            resolved = p.resolve()
            issues = p.validate()
        rev = compute_rev(sb)
        rev_cache.pop(pid, None)
        return {"rev": rev, "storyboard": resolved, "issues": issues, "render_key": render_key(pid)}

    def commit(pid: str, p, doc: dict) -> dict:
        """validate, save through the engine, return PUT-shaped result. Caller holds the project's storyboard lock."""
        doc = strip_derived(doc)
        with ENGINE_LOCK:
            issues = p.validate(doc)
        errors = [i for i in issues if i["level"] == "error"]
        if errors:
            raise ApiError(422, "validation failed", issues=issues, code="validation_failed")
        try:
            with ENGINE_LOCK:
                p.save(doc)
        except (ApiError, DataError):
            raise
        except Exception as e:      # noqa: BLE001 - the engine's ValidationError carries the issues; nothing was written
            if isinstance(e, (ValueError, TypeError, KeyError)) or hasattr(e, "issues"):
                raise ApiError(422, f"save refused: {e}", issues=getattr(e, "issues", []) or [], code="save_refused")
            raise
        readable.pop(pid, None)
        return save_result(pid, p)

    def audio_path(pid: str, sb: dict) -> Path | None:
        rel = sb.get("audio")
        if not isinstance(rel, str) or not rel:
            return None
        try:
            f = safe_join(pdir(pid), rel)
        except ApiError:
            return None
        return f if f.is_file() else None

    def need_dict(body: Any, key: str) -> dict:
        v = body.get(key) if isinstance(body, dict) else None
        if not isinstance(v, dict):
            raise ApiError(422, f"{key} (object) is required", code="invalid_field", field=key)
        return v

    def with_thumb(pid: str, asset: dict) -> dict:
        out = dict(asset)
        f = asset.get("file")
        out["thumb_url"] = f"/api/projects/{pid}/files/{f}?w=320" if isinstance(f, str) and f else None
        return out

    # ------------------------------------------------------------ health, style
    @app.get("/api/health")
    def health():
        return {"ok": True, **engine.health(), **media.health()}

    @app.get("/api/styles/{style}")
    def get_style(style: str):
        if not STYLE_RE.fullmatch(style):
            raise ApiError(404, "style not found", code="style_not_found")
        out = engine.load_style(style)  # the engine returns the MERGED registry (techniques.json plus patches)
        techs = fill_previews(out["techniques"], sroot / style / "previews")
        return {"style": out.get("style", {}), "techniques": techs, "intents": out.get("intents", [])}

    @app.get("/style/{style}/previews/{file}")
    def style_preview(style: str, file: str):
        if not STYLE_RE.fullmatch(style):
            raise ApiError(404, "not found", code="not_found")
        f = safe_join(sroot / style / "previews", file)
        if not f.is_file():
            raise ApiError(404, "not found", code="not_found")
        return FileResponse(f)

    # ------------------------------------------------------------ projects
    @app.get("/api/projects")
    def list_projects():
        """One row per project folder. A folder whose data cannot be read is a row `{id, title: <folder>, data_error, stage: null}`
        (the page shows it as damaged); one damaged project never breaks the list for the others."""
        out = []
        if root.is_dir():
            for d in sorted(root.iterdir()):
                if not (valid_pid(d.name) and d.is_dir()):
                    continue
                try:
                    row = project_row(d)
                except (DocumentCorrupt, LibraryDataError) as e:
                    row = damaged_row(d, str(e))
                except Exception as e:      # noqa: BLE001 - whatever is wrong inside one folder, the others are still listed
                    row = damaged_row(d, f"the project data cannot be read ({type(e).__name__})")
                if row is not None:
                    out.append(row)
        return out

    def damaged_row(d: Path, why: str) -> dict:
        try:
            ts = _iso(d.stat().st_mtime)
        except OSError:
            ts = None
        return {"id": d.name, "title": d.name, "duration": None, "updated_at": ts, "stage": None,
                "has_storyboard": (d / "storyboard.json").is_file(), "data_error": why[:300]}

    def project_row(d: Path) -> dict | None:
        from .library_api import stage_of
        from .pipeline_api import project_meta
        f = d / "storyboard.json"
        has_pj = (d / "project.json").is_file()
        if not (f.is_file() or has_pj):
            return None
        pj = project_meta(d, strict=True)             # DocumentCorrupt (naming project.json) when it is not an object
        extra = {"stage": stage_of(d), "has_storyboard": f.is_file()}
        if not f.is_file():  # selected from a book, no storyboard yet
            return {"id": d.name, "title": pj.get("title") or d.name, "duration": None,
                    "updated_at": _iso((d / "project.json").stat().st_mtime), **extra,
                    "artist": pj.get("artist"), "year": pj.get("year"),
                    "artwork_key": pj.get("artwork_key"), "sources": pj.get("sources") if isinstance(pj.get("sources"), list) else []}
        try:
            sb = read_json(f)
            if not isinstance(sb, dict):
                raise ValueError("not an object")
            dur = None
            try:
                tf = sb.get("timing") if isinstance(sb.get("timing"), str) and sb.get("timing") else "timing.json"
                dur = read_json(safe_join(d, tf)).get("duration")
            except Exception:
                pass
            if dur is None:
                dur = (sb.get("end") or {}).get("t") if isinstance(sb.get("end"), dict) else None
            title = sb.get("title") if isinstance(sb.get("title"), str) and sb.get("title") else d.name
            return {"id": d.name, "title": title, "duration": dur, "updated_at": _iso(f.stat().st_mtime), **extra}
        except Exception:
            return {"id": d.name, "title": d.name, "duration": None, "updated_at": _iso(f.stat().st_mtime),
                    "error": "storyboard unreadable", **extra}

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        return state(pid)

    @app.put("/api/projects/{pid}/storyboard")
    def put_storyboard(pid: str, body: dict = Body(...)):
        sb_new = need_dict(body, "storyboard")
        base = body.get("base_rev")
        if not isinstance(base, str) or not base:
            raise ApiError(422, "base_rev (string) is required", code="invalid_request", field="base_rev")
        p = project(pid)
        with slock(pid):
            saved = saved_storyboard(pid)               # also re-checks, under the lock, that the project still exists
            cur = compute_rev(saved)
            if base != cur:
                raise ApiError(409, "base_rev does not match the saved revision", rev=cur, code="stale_revision")
            doc = strip_derived(sb_new)
            doc["approvals"] = saved.get("approvals") or {"storyboard": None}  # server-owned
            return commit(pid, p, doc)

    @app.post("/api/projects/{pid}/storyboard/restore")
    def restore_storyboard(pid: str, body: dict = Body(default={})):
        """Bring back a good copy from history/ when storyboard.json is unreadable (or missing). The damaged file is moved
        aside (storyboard.json.corrupt-<time>), never deleted. Body: {file?} (a name in history/; default: the newest good one)."""
        d = pdir(pid)
        with slock(pid):
            d = pdir(pid)                               # still there, now that we hold the lock?
            f = d / "storyboard.json"
            if f.is_file():
                try:
                    healthy = isinstance(read_json(f), dict)
                except (OSError, ValueError):
                    healthy = False
                if healthy:
                    raise ApiError(409, "storyboard.json is readable; there is nothing to restore", code="nothing_to_restore")
            name = body.get("file")
            if name is None:
                name = newest_valid_history(d)
                if name is None:
                    raise ApiError(404, "there is no good copy in history/", code="no_history_copy")
            elif not isinstance(name, str) or name not in {h.name for h in history_files(d)}:
                raise ApiError(404, "no such file in history/", code="history_file_not_found", field="file")
            try:
                doc = read_json(d / "history" / name)
            except (OSError, ValueError):
                doc = None
            if not isinstance(doc, dict):
                raise ApiError(422, f"history/{name} is not a readable storyboard", code="history_file_unreadable")
            moved = quarantine(f) if f.exists() else None
            write_json_atomic(f, doc)
            readable.pop(pid, None)
            rev_cache.pop(pid, None)
            engine.forget(pid)
        return {"restored_from": name, "quarantined": moved.name if moved else None, "rev": compute_rev(doc)}

    @app.post("/api/projects/{pid}/validate")
    def post_validate(pid: str, body: dict = Body(...)):
        sb = need_dict(body, "storyboard")
        p = project(pid)
        with ENGINE_LOCK:
            return {"issues": p.validate(strip_derived(sb))}

    @app.post("/api/projects/{pid}/defaults")
    def post_defaults(pid: str, body: dict = Body(...)):
        tech = body.get("technique")
        if not isinstance(tech, str) or not tech:
            raise ApiError(422, "technique is required", code="invalid_field", field="technique")
        ctx = body.get("context") or {}
        if not isinstance(ctx, dict):
            raise ApiError(422, "context must be an object", code="invalid_field", field="context")
        p = project(pid)
        saved_assets = saved_storyboard(pid).get("assets")
        slots = default_slots(engine.load_style(_style_of(saved_storyboard(pid))).get("techniques") or [], tech, ctx,
                              saved_assets if isinstance(saved_assets, dict) else {})
        ectx = engine_context(ctx)
        try:
            with ENGINE_LOCK:
                params = p.default_params(tech, ectx)
        except (ApiError, DataError):
            raise
        except KeyError:
            raise ApiError(422, f"unknown technique {tech!r}", code="unknown_technique", field="technique")
        return {"params": params, "slots": slots}

    @app.post("/api/projects/{pid}/approve")
    def approve(pid: str, body: dict = Body(...)):
        rev = body.get("rev")
        from .auto_api import gate_actor                    # c5cli: an actor that is not `human` needs the owner's `auto` to allow the gate
        actor = gate_actor(pdir(pid), "storyboard", body)
        p = project(pid)
        with slock(pid):
            from .pipeline_api import project_meta
            from .state_api import visual_composition_needs
            if project_meta(pdir(pid), strict=True).get("pipeline", "legacy") == "visual" and visual_composition_needs(pdir(pid)):
                raise ApiError(422, "Hãy sửa kịch bản hình và tạo lại storyboard trước khi duyệt.", code="validation_failed")
            saved = saved_storyboard(pid)
            cur = compute_rev(saved)
            if rev != cur:
                raise ApiError(409, "rev is not the current revision", rev=cur, code="stale_revision")
            with ENGINE_LOCK:
                issues = p.validate(saved)
            if any(i["level"] == "error" for i in issues):
                raise ApiError(422, "cannot approve while there are errors", issues=issues, code="storyboard_has_errors")
            todo = [i for i in issues if i.get("code") == "incomplete"]
            if todo:
                raise ApiError(422, "cannot approve while items are incomplete: "
                               + "; ".join(f"{i['path']}: {i['message']}" for i in todo[:8])
                               + (f" (and {len(todo) - 8} more)" if len(todo) > 8 else ""), issues=issues, incomplete=True, code="storyboard_incomplete")
            # introflow: the cards, the channel-name beat and the end of the video must sit where the voice puts them (the action storyboard.retime fixes it)
            from bti.draft import retime as retime_mod
            off_voice = retime_mod.project_off_voice(pdir(pid), saved)
            if off_voice:
                raise ApiError(409, retime_mod.off_voice_message(off_voice), code="storyboard_off_voice", problems=off_voice[:20])
            # whatever validate accepts the engine must be able to draw: draw small frames across shots and overlays
            # compiled under ENGINE_LOCK, drawn by a thread pool without holding ENGINE_LOCK (D16)
            drawn = engine_adapter_mod.draw_check_stepwise(p, saved)
            bad = [i for i in drawn if i.get("code") == "undrawable"]
            if bad:
                raise ApiError(422, "cannot approve while items cannot be drawn: "
                               + "; ".join(f"{i['path']}: {i['message']}" for i in bad[:8])
                               + (f" (and {len(bad) - 8} more)" if len(bad) > 8 else ""),
                               issues=issues + bad, undrawable=True, code="undrawable")
            doc = strip_derived(saved)
            doc["approvals"] = {**(doc.get("approvals") or {}), "storyboard": {"rev": cur, "approved_at": now_iso(), "by": actor}}
            commit(pid, p, doc)
            return {"approvals": doc["approvals"]}

    # ------------------------------------------------------------ frames, audio, previews
    JPEG_HEADERS = {"Content-Type": "image/jpeg"}

    def guarded(p, doc: dict | None, fn):
        """Run a render. When it fails and the document has validation errors, the answer is a 422 that carries those issues
        (the page debounces drafts that are half edited: that is not a server bug); otherwise the 500 stays (JSON)."""
        try:
            return fn()
        except RenderError as e:        # a technique failed on the storyboard's values: 422 render_failed, with the issues if any
            with ENGINE_LOCK:
                issues = p.validate(doc) if doc is not None else p.validate()
            errs = [i for i in issues if i["level"] == "error"]
            body = render_failed_body(e)
            body.pop("detail")
            raise ApiError(422, e.message, **body, **({"issues": issues} if errs else {}))
        except ApiError as e:
            if e.status == 500 and e.extra.get("render_failed"):
                with ENGINE_LOCK:
                    issues = p.validate(doc) if doc is not None else p.validate()
                errs = [i for i in issues if i["level"] == "error"]
                if errs:
                    raise ApiError(422, "this storyboard cannot be drawn: " + f"{errs[0]['path']}: {errs[0]['message']}",
                                   issues=issues, code="storyboard_has_errors")
            raise

    def etag_response(request: Request, data: bytes, key: str, rev: str | None, extra: str = "") -> Response:
        """`rev` is what the page put in the URL. Only the RENDER key (`render_key` of GET /api/projects/{pid}: storyboard +
        timing + style + media) makes the URL immutable; the storyboard revision alone cannot, because timing.json can change
        behind it. Any other value is revalidated by ETag."""
        tag = f'"{key[:16]}{extra}"'
        cc = "private, max-age=31536000, immutable" if rev == key else "private, no-cache"
        headers = {"Cache-Control": cc, "ETag": tag}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(data, media_type="image/jpeg", headers=headers)

    @app.get("/api/projects/{pid}/frame")
    def get_frame(pid: str, request: Request, t: float = Query(...), width: int = Query(960), rev: str | None = Query(None)):
        t = frames_mod.clean_t(t)
        width = frames_mod.clean_width(width)
        p = project(pid)
        key = render_key(pid)
        data = guarded(p, None, lambda: frames_mod.cached_jpeg(p, pdir(pid) / "cache" / "frames", key, t, width))
        return etag_response(request, data, key, rev)

    @app.post("/api/projects/{pid}/frame")
    def post_frame(pid: str, body: dict = Body(...)):
        t = frames_mod.clean_t(body.get("t"))
        width = frames_mod.clean_width(body.get("width"))
        draft = strip_derived(need_dict(body, "storyboard"))
        p = project(pid)
        data = guarded(p, draft, lambda: frames_mod.render_jpeg(p, t, width, draft=draft))
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{pid}/thumb/{shot_id}")
    def get_thumb(pid: str, shot_id: str, request: Request, rev: str | None = Query(None)):
        if not ITEM_RE.fullmatch(shot_id):
            raise ApiError(404, "shot not found", code="shot_not_found")
        p = project(pid)
        with ENGINE_LOCK:
            res = p.resolve()
        shot = next((s for s in res.get("shots") or [] if s.get("id") == shot_id), None)
        if shot is None or shot.get("_t0") is None or shot.get("_t1") is None:
            raise ApiError(404, "shot not found", code="shot_not_found")
        t = shot["_t0"] + 0.4 * (shot["_t1"] - shot["_t0"])
        key = render_key(pid)
        data = guarded(p, None, lambda: frames_mod.cached_jpeg(p, pdir(pid) / "cache" / "frames", key, t, 320, tag="th"))
        return etag_response(request, data, key, rev, extra=f"-{shot_id}-{int(round(t * 1000))}")

    @app.get("/api/projects/{pid}/waveform")
    def get_waveform(pid: str, bins: int = Query(4000)):
        if not 100 <= bins <= 20000:
            raise ApiError(422, "bins must be between 100 and 20000", code="invalid_field", field="bins")
        sb = saved_storyboard(pid)
        a = audio_path(pid, sb)
        if a is None:
            raise ApiError(404, "no audio file", code="no_audio_file")
        return audio_mod.waveform(a, pdir(pid) / "cache", bins)

    @app.get("/api/projects/{pid}/audio")
    def get_audio(pid: str):
        sb = saved_storyboard(pid)
        a = audio_path(pid, sb)
        if a is None:
            raise ApiError(404, "no audio file", code="no_audio_file")
        return FileResponse(a, media_type=mimetypes.guess_type(a.name)[0] or "application/octet-stream")

    MAX_PREVIEW_S = limits.PREVIEW_MAX_SECONDS
    MAX_PREVIEW_FRAMES = limits.PREVIEW_MAX_FRAMES

    def int_field(body: dict, key: str, default: int, lo: int, hi: int) -> int:
        return int(finite_number(body.get(key), key, lo, hi, integer=True, default=default))

    @app.post("/api/projects/{pid}/preview")
    def post_preview(pid: str, body: dict = Body(...)):
        t0 = float(frames_mod.clean_t(body.get("t0"), "t0"))
        t1 = float(frames_mod.clean_t(body.get("t1"), "t1"))
        if not t1 > t0:
            raise ApiError(422, "t1 must be greater than t0", code="invalid_field", field="t1")
        if t1 - t0 > MAX_PREVIEW_S:
            raise ApiError(422, f"a preview is limited to {int(MAX_PREVIEW_S)} seconds", code="preview_too_long")
        width = int_field(body, "width", 640, limits.PREVIEW_WIDTH_MIN, limits.PREVIEW_WIDTH_MAX)
        fps = int_field(body, "fps", 15, limits.FPS_MIN, limits.FPS_MAX)
        if (t1 - t0) * fps > MAX_PREVIEW_FRAMES:
            raise ApiError(422, f"a preview is limited to {MAX_PREVIEW_FRAMES} frames (seconds x fps); shorten it or lower fps", code="preview_too_many_frames")
        draft = body.get("storyboard")
        if draft is not None and not isinstance(draft, dict):
            raise ApiError(422, "storyboard must be an object", code="invalid_field", field="storyboard")
        p = project(pid)
        d = pdir(pid)
        doc = strip_derived(draft) if draft else saved_storyboard(pid)
        with ENGINE_LOCK:
            issues = p.validate(doc)
        if any(i["level"] == "error" for i in issues):
            raise ApiError(422, "this storyboard cannot be rendered: fix its errors first", issues=issues, code="storyboard_has_errors")
        a = audio_path(pid, doc)
        draft = strip_derived(draft) if draft else None
        pp, plock = engine.preview_project(pid)       # a separate engine instance: the render never holds ENGINE_LOCK
        jid = jobs.submit(pid, lambda progress: jobs_mod.render_preview(pp, d, a, t0, t1, width, fps, draft, pid, progress,
                                                                         plock))
        return {"job_id": jid}

    from .script_api import make_router as _script_router; app.include_router(_script_router(root, jobs=script_jobs))  # script stage; also serves /api/jobs/{id} for both job kinds

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        j = jobs.get(job_id)
        if j is None:
            raise ApiError(404, "job not found", code="job_not_found")
        return j

    @app.get("/api/projects/{pid}/files/{path:path}")
    def get_file(pid: str, path: str, w: int | None = Query(None)):
        f = safe_join(pdir(pid), path)
        if not f.is_file():
            raise ApiError(404, "not found", code="not_found")
        if w is not None:
            return _thumb_response(pdir(pid), f, w)
        return FileResponse(f, media_type=mimetypes.guess_type(f.name)[0] or "application/octet-stream")

    # ------------------------------------------------------------ assets, media
    def confirm_alive(d: Path) -> None:
        """After a media import or upload (no lock was held while it ran): take the script and storyboard locks, in the usual
        order, and check the project still exists. If a delete won the race the media facade (`require_root`) could not
        re-create anything, what it had written went away with the folder; nothing is left under the old slug and the
        answer is 404. The lock objects of the deleted project are dropped again."""
        with script_lock(d), storyboard_lock(d):
            alive = d.is_dir()
        if not alive:
            forget_lock(d)
            forget_save_lock(d)
            raise ApiError(404, "project not found", code="project_not_found")

    @app.get("/api/projects/{pid}/assets")
    def get_assets(pid: str):
        sb = saved_storyboard(pid)
        return {k: with_thumb(pid, a) for k, a in (sb.get("assets") or {}).items() if isinstance(a, dict)}

    @app.put("/api/projects/{pid}/assets/{key}/regions")
    def put_regions(pid: str, key: str, body: dict = Body(...)):
        regions = body.get("regions")
        if not isinstance(regions, dict):
            raise ApiError(422, "regions (object) is required", code="invalid_field", field="regions")
        for name, r in regions.items():
            if not (isinstance(name, str) and name and isinstance(r, dict)
                    and all(isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool) for k in ("x", "y"))):
                raise ApiError(422, f"region {name!r} needs numeric x and y", code="invalid_field", field="regions")
        p = project(pid)
        with slock(pid):
            doc = strip_derived(saved_storyboard(pid))
            if key not in (doc.get("assets") or {}):
                raise ApiError(404, "asset not found", code="asset_not_found")
            doc["assets"][key]["regions"] = regions
            out = commit(pid, p, doc)
        return {"key": key, "regions": regions, "rev": out["rev"], "issues": out["issues"]}

    @app.get("/api/media/search")
    def media_search(q: str = "", source: str = "commons", kind: str = "image", limit: int = 24):
        return media.search(q, source, kind, max(1, min(100, limit)))

    @app.get("/api/media/stub-thumb/{name}")
    def stub_thumb(name: str):
        if media.mode != "stub" or not ITEM_RE.fullmatch(name):
            raise ApiError(404, "not found", code="not_found")
        return Response(media.stub_thumb(name), media_type="image/jpeg")

    @app.post("/api/projects/{pid}/assets/import")
    def assets_import(pid: str, body: dict = Body(...)):
        source, sid = body.get("source"), body.get("source_id")
        if not isinstance(source, str) or not isinstance(sid, str) or not source or not sid:
            raise ApiError(422, "source and source_id are required", code="invalid_field",
                           field="source" if not isinstance(source, str) or not source else "source_id")
        d = pdir(pid)
        try:
            out = media.import_candidate(d, source, sid)
        except LicenceRejected as e:
            raise ApiError(422, str(e), reason=str(e), code="licence_rejected")
        confirm_alive(d)              # the network work is done: only now take the locks and make sure the project still exists
        return {"asset_key": out["asset_key"], "asset": with_thumb(pid, out["asset"])}

    @app.post("/api/projects/{pid}/assets/upload")
    def assets_upload(pid: str, file: UploadFile = File(...), title: str = Form(""), artist: str = Form(""),
                      year: str = Form(""), licence: str = Form(""), source_url: str = Form(""),
                      author: str = Form("")):
        d = pdir(pid)
        ext = Path(file.filename or "").suffix.lower()
        if ext not in UPLOAD_EXT:
            raise ApiError(422, f"unsupported file type {ext!r}; use {sorted(UPLOAD_EXT)}", code="unsupported_file_type", field="file")
        tmpdir = d / "cache" / "uploads"
        make_parent(tmpdir / "x", 2)
        fd, tmp = tempfile.mkstemp(suffix=ext, dir=str(tmpdir))
        try:
            size = 0
            with os.fdopen(fd, "wb") as out:
                while chunk := file.file.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise ApiError(413, "file too large", code="file_too_large")
                    out.write(chunk)
            if ext in VID_EXT:
                from bti.media import clips
                try:
                    info = clips.probe_video(Path(tmp))
                    if info["width"] <= 0 or info["height"] <= 0 or info["duration"] <= 0:
                        confirm_alive(d)
                        raise ApiError(422, "video has no readable frames", code="video_unreadable",
                                       reason="video has no readable frames")
                except clips.MediaError as exc:
                    confirm_alive(d)
                    raise ApiError(422, str(exc), code="video_unreadable", reason=str(exc))
            else:
                from bti.media import imageinfo
                bad = imageinfo.readable_problem(Path(tmp)) and imageinfo.image_problem(Path(tmp))
                if bad:
                    confirm_alive(d)        # the folder may have been deleted while the file was checked: that is a 404, not a bad image
                    raise ApiError(422, bad[1], code=bad[0], reason=bad[1])
            title = title.strip() or title_from_filename(file.filename)       # never the name of our own temp file
            meta = {"title": title, "artist": artist, "year": year, "licence": licence, "source_url": source_url,
                    "author": author, "original_name": title_from_filename(file.filename)}
            try:
                res = media.add_upload(d, Path(tmp), meta)
            except LicenceRejected as e:
                raise ApiError(422, str(e), reason=str(e), code="licence_rejected")
            confirm_alive(d)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return {"asset_key": res["asset_key"], "asset": with_thumb(pid, res["asset"])}

    # ------------------------------------------------------------ proposals
    def load_proposal(pid: str, prop_id: str) -> dict:
        if not ITEM_RE.fullmatch(prop_id):
            raise ApiError(404, "proposal not found", code="proposal_not_found")
        f = pdir(pid) / "proposals" / f"{prop_id}.json"
        if not f.is_file():
            raise ApiError(404, "proposal not found", code="proposal_not_found")
        text = read_file_text(f, "proposal")             # DocumentCorrupt (409 naming the file) when it cannot be read at all
        try:
            doc = json.loads(text)
        except ValueError:
            quarantine(f)
            raise ApiError(404, "proposal file was corrupt and has been quarantined", code="proposal_corrupt")
        if not isinstance(doc, dict) or not isinstance(doc.get("storyboard"), dict):
            raise ApiError(422, "proposal has no storyboard object", code="proposal_malformed")
        problem = prop_mod.shape_problem(doc["storyboard"])
        if problem:
            raise ApiError(422, f"proposal {prop_id!r} is malformed: {problem}", code="proposal_malformed")
        doc["id"] = prop_id
        return doc

    @app.get("/api/projects/{pid}/proposals")
    def list_proposals(pid: str):
        """`{items: [...], skipped: [{file, reason}]}`: a file that cannot be read never breaks the list and never vanishes
        silently; it is named here with the reason."""
        d = pdir(pid) / "proposals"
        saved = saved_storyboard(pid) if has_storyboard(pid) else {}      # no storyboard yet: every item of a proposal is an addition
        out, skipped = [], []
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                if not ITEM_RE.fullmatch(f.stem):
                    skipped.append({"file": f.name, "reason": "the file name is not a valid proposal id"})
                    continue
                try:
                    doc = load_proposal(pid, f.stem)
                    n = len(prop_mod.diff(saved, doc["storyboard"]))
                except ApiError as e:
                    skipped.append({"file": f.name, "reason": str(e.detail)[:200]})
                    continue
                except DocumentCorrupt as e:
                    skipped.append({"file": f.name, "reason": str(e)[:200]})
                    continue
                except Exception as e:      # noqa: BLE001 - a shape the checks did not foresee: skip it, say so
                    skipped.append({"file": f.name, "reason": f"unreadable ({type(e).__name__})"})
                    continue
                item = {"id": doc["id"], "created_at": doc.get("created_at"), "author": doc.get("author"),
                        "summary": doc.get("summary"), "n_changes": n}
                if isinstance(doc.get("issues_left"), list):
                    item["n_issues_left"] = len(doc["issues_left"])
                out.append(item)
        out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return {"items": out, "skipped": skipped}

    @app.get("/api/projects/{pid}/proposals/{prop_id}")
    def get_proposal(pid: str, prop_id: str):
        doc = load_proposal(pid, prop_id)
        if not has_storyboard(pid):
            # the first draft of a project: nothing to compare with, so it is never stale and the whole document is the change
            return {"proposal": {**doc, "stale": False, "first": True}, "changes": prop_mod.diff({}, doc["storyboard"])}
        saved = saved_storyboard(pid)
        changes = prop_mod.diff(saved, doc["storyboard"])
        return {"proposal": {**doc, "stale": doc.get("base_rev") != compute_rev(saved)}, "changes": changes}

    def has_storyboard(pid: str) -> bool:
        return (pdir(pid) / "storyboard.json").is_file()

    def adopt_first_draft(pid: str, doc: dict, accept: Any) -> dict:
        """`apply` on a project that has no storyboard yet: the proposal's document becomes the first storyboard.json. Only
        `accept: "all"` makes sense (there is nothing to pick changes against). It is validated like any save: when it has errors
        nothing stays on disk."""
        if accept != "all":
            raise ApiError(422, 'this project has no storyboard yet: accept the whole proposal (accept: "all")',
                           code="accept_all_required")
        d = pdir(pid)
        new = prop_mod.adopt(doc["storyboard"])
        with slock(pid):
            if (d / "storyboard.json").is_file():          # somebody saved one while this request waited for the lock
                raise ApiError(409, "a storyboard was saved in the meantime; open the proposal again", code="stale")
            from bti.engine import storyboard as SB
            SB.save(d, new, [])                             # atomic write; the validation below decides whether it stays
            engine.forget(pid)
            readable.pop(pid, None)
            try:
                p = engine.project(pid)
                with ENGINE_LOCK:
                    issues = p.validate()
            except BaseException:
                (d / "storyboard.json").unlink(missing_ok=True)
                engine.forget(pid)
                raise
            errors = [i for i in issues if i["level"] == "error"]
            if errors:
                (d / "storyboard.json").unlink(missing_ok=True)
                engine.forget(pid)
                rev_cache.pop(pid, None)
                raise ApiError(422, "the proposal's storyboard has errors and was not adopted", issues=issues, code="proposal_has_errors")
            out = save_result(pid, p)
        return {**out, "applied": ["first_draft"], "skipped_locked": []}

    @app.post("/api/projects/{pid}/proposals/{prop_id}/apply")
    def apply_proposal(pid: str, prop_id: str, body: dict = Body(...)):
        doc = load_proposal(pid, prop_id)
        if not has_storyboard(pid):
            res = adopt_first_draft(pid, doc, body.get("accept"))
            from bti.draft.thread import record_acceptance
            record_acceptance(pdir(pid), prop_id, "applied")
            return res
        p = project(pid)
        with slock(pid):
            saved = saved_storyboard(pid)
            cur_rev = compute_rev(saved)
            # Edit proposal contract: must match base_rev and timing snapshot
            prop_base_rev = doc.get("base_rev") or (doc.get("made_from") or {}).get("base_rev")
            is_edit_proposal = prop_id.startswith("edit_")
            if is_edit_proposal:
                if prop_base_rev is None or prop_base_rev != cur_rev:
                    raise ApiError(409, "a storyboard was saved in the meantime; open the proposal again", code="stale", current_rev=cur_rev)
                made_from = doc.get("made_from") or {}
                made_timing = made_from.get("timing")
                if made_timing:
                    try:
                        from bti.draft.inputs import load_inputs
                        cur_inp = load_inputs(pdir(pid), for_edit=True)
                        cur_timing_hash = cur_inp.hashes().get("timing")
                        if cur_timing_hash != made_timing:
                            raise ApiError(409, "timing has changed since this proposal was created; re-run edit", code="stale", current_rev=cur_rev)
                    except ApiError:
                        raise
                    except Exception:
                        raise ApiError(409, "timing has changed or is unavailable; re-run edit", code="stale", current_rev=cur_rev)
            elif body.get("base_rev") is not None and body["base_rev"] != cur_rev:
                raise ApiError(409, "a storyboard was saved in the meantime; open the proposal again", code="stale", current_rev=cur_rev)
            from bti.editor.state_api import _try, storyboard_old_narration
            old_narration = prop_id.startswith("draft_") and body.get("accept") == "all" and body.get("base_rev") == cur_rev and _try(lambda: storyboard_old_narration(pdir(pid), saved), False)
            if old_narration:
                # Only a fresh draft made after this storyboard may replace it.
                from bti.draft import run as draft_run
                draft = draft_run.state(pdir(pid))
                prop_path = pdir(pid) / "proposals" / (prop_id + ".json")
                if (draft.get("state") != "done" or draft.get("proposal") != prop_id
                        or prop_path.stat().st_mtime_ns <= (pdir(pid) / "storyboard.json").stat().st_mtime_ns):
                    raise ApiError(409, "a fresh draft is required", code="stale")
                new = prop_mod.adopt(doc["storyboard"])
                out = commit(pid, p, new)
                from bti.draft.thread import record_acceptance
                record_acceptance(pdir(pid), prop_id, "applied")
                return {**out, "applied": ["first_draft"], "skipped_locked": []}
            new, applied, skipped = prop_mod.apply(saved, doc["storyboard"], body.get("accept"))
            if not applied:
                out = save_result(pid, p)
            else:
                if prop_id.startswith("draft_"):
                    from bti.identity.artwork import project_artwork, write_artwork
                    write_artwork(new, project_artwork(pdir(pid)))
                new["approvals"] = saved.get("approvals") or {"storyboard": None}
                out = commit(pid, p, new)
            from bti.draft.thread import record_acceptance
            status = "applied" if applied and body.get("accept") == "all" else ("partially_applied" if applied else "none")
            record_acceptance(pdir(pid), prop_id, status, accepted_shots=applied)
            return {**out, "applied": applied, "skipped_locked": skipped}

    def forget_project(pid: str) -> None:
        engine.forget(pid)
        identity_layout_cache.pop(pid, None)
        rev_cache.pop(pid, None)
        readable.pop(pid, None)

    from .library_api import make_router as _library_router
    app.include_router(_library_router(root))
    from .research_api import make_router as _research_router  # brief 2: web research of a painting into the library
    app.include_router(_research_router())
    # the four stages and the long-job routes. They MUST come before the GET catch-all `/{path:path}` at the end of this
    # function: a router included after it never answers a GET.
    app.include_router(longjob_router)
    app.include_router(voice_router)
    app.include_router(picks_router)
    from bti.visual.api import router as visual_router; app.include_router(visual_router)  # visualdoc
    # pipewire: review2 provides these routers when its modules are integrated.
    import importlib.util
    if importlib.util.find_spec("bti.visual.edit") is not None:
        from bti.visual.edit import router as visual_edit_router
        app.include_router(visual_edit_router)
    if importlib.util.find_spec("bti.visual.review") is not None:
        from bti.visual.review import router as visual_review_router
        app.include_router(visual_review_router)
    from bti.compose.api import router as compose_router; app.include_router(compose_router)  # composer
    from .tighten_api import router as tighten_router; app.include_router(tighten_router)
    app.include_router(draft_router)
    app.include_router(export_router)
    app.include_router(settings_router)
    from bti.output.api import router as _output_router              # outfolder: POST .../output/build, GET .../output
    app.include_router(_output_router)
    from bti.scorecard.api import router as _scorecard_router        # scorecard: GET .../scorecard, POST .../scorecard/make
    app.include_router(_scorecard_router)
    from .agent_api import make_router as _agent_router              # which agent works on a project (step select)
    app.include_router(_agent_router(pdir=pdir))
    from .identity_api import make_router as _identity_router        # opening, channel-name beat and chapter marks (needs this app's save path)
    app.include_router(_identity_router(root, pdir=pdir, project=project, saved_storyboard=saved_storyboard, commit=commit, slock=slock,
                                        load_style=lambda sid: engine.load_style(sid).get("style") or {}))
    # introflow: fit the storyboard to the voice again (POST .../storyboard/retime; the function is bti/draft/retime.py)
    from .retime_api import make_router as _retime_router
    app.include_router(_retime_router(root, pdir=pdir, project=project, saved_storyboard=saved_storyboard, commit=commit, slock=slock,
                                      load_style=lambda sid: engine.load_style(sid).get("style") or {}))
    # titlestep: the video's title (GET/PUT .../title, POST .../title/generate; the package is bti/title/); it also registers how a new title reaches an existing storyboard
    from .music_api import make_router as _music_router
    app.include_router(_music_router(pdir=pdir))

    from .title_api import make_router as _title_router
    app.include_router(_title_router(root, pdir=pdir, project=project, saved_storyboard=saved_storyboard, commit=commit, slock=slock,
                                     load_style=lambda sid: engine.load_style(sid).get("style") or {}))
    from .thumbnail_api import make_router as _thumbnail_router
    app.include_router(_thumbnail_router(pdir=pdir, manager=longjob_manager))
    from .auto_api import make_router as _auto_router               # c5cli: automatic running (which gates an agent may approve)
    app.include_router(_auto_router(pdir=pdir))
    from .state_api import make_router as _state_router              # where a project stands and what may be called next (agents)
    app.include_router(_state_router(root, pdir=pdir, script_jobs=script_jobs, preview_jobs=jobs, longjobs=longjob_manager))
    from .sources_api import make_router as _sources_router          # worker srcrefresh: take a project's book text from the library again (sources.refresh)
    app.include_router(_sources_router(root, pdir=pdir, script_jobs=script_jobs, preview_jobs=jobs, longjobs=longjob_manager))
    from .ops_api import make_router as _ops_router                  # typed operations for the picks and the storyboard (bti/ops/)
    app.include_router(_ops_router(root, pdir=pdir, project=project, saved_storyboard=saved_storyboard, slock=slock, forget=forget_project))
    from .pipeline_api import make_router as _pipeline_router
    app.include_router(_pipeline_router(root, script_jobs=script_jobs, preview_jobs=jobs, longjobs=longjob_manager, on_delete=forget_project))  # steps of a project (stepper, home) and delete-project

    # ------------------------------------------------------------ static (dynamic, so a late frontend works)
    @app.get("/{path:path}", include_in_schema=False)
    def static_files(path: str):
        if path.startswith("api/"):
            raise ApiError(404, "not found", code="route_not_found")
        if path == "" or path.endswith("/"):
            path += "index.html"
        try:
            f = safe_join(static, path)
        except ApiError:
            raise
        if f.is_file():
            return FileResponse(f, headers={"Cache-Control": "no-cache"})
        if path == "index.html":
            return HTMLResponse(PLACEHOLDER)
        raise ApiError(404, "not found", code="not_found")

    return app


def fill_previews(techniques: list, pdir: Path) -> list:
    """An entry whose `preview` is null gets previews/<ID>.mp4 and .jpg when those files exist (registry is read-only here)."""
    out = []
    for t in techniques:
        pv = t.get("preview")
        if not (isinstance(pv, dict) and (pv.get("clip") or pv.get("thumb"))):
            clip, thumb = pdir / f"{t.get('id')}.mp4", pdir / f"{t.get('id')}.jpg"
            if clip.is_file() or thumb.is_file():
                t = {**t, "preview": {"clip": f"previews/{clip.name}" if clip.is_file() else None,
                                      "thumb": f"previews/{thumb.name}" if thumb.is_file() else None}}
        out.append(t)
    return out


def title_from_filename(name: str | None, limit: int = 120) -> str:
    """The title of an upload that came without one: the stem of the file's own name, cleaned (no folders, no control
    characters, one space between words)."""
    base = re.split(r"[\\/]", name or "")[-1]
    stem = Path(base).stem if base else ""
    stem = re.sub(r"\s+", " ", "".join(ch for ch in stem if ch.isprintable())).strip()
    return stem[:limit] or "upload"


def _style_of(sb) -> str:
    st = sb.get("style", "gae") if isinstance(sb, dict) else "gae"
    return st if isinstance(st, str) else "gae"


def _pos_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 < v < 1e9


def default_slots(techniques: list, tech: str, ctx: dict, saved_assets: dict) -> dict:
    """Slots `/defaults` proposes for technique `tech`: {slot name: {"asset": key}}.
    An `image` slot may take the context image (the first image asset of the context). A `video` or `mask` slot is filled only
    when the context names, for that very slot, an asset of exactly that kind; otherwise it stays empty and the item is
    incomplete (a warning), never wrongly filled."""
    from bti.engine.storyboard import slot_kind
    spec = next((t for t in techniques if isinstance(t, dict) and t.get("id") == tech), None)
    if spec is None:
        return {}
    c_assets = ctx.get("assets") if isinstance(ctx.get("assets"), dict) else {}
    c_slots = ctx.get("slots") if isinstance(ctx.get("slots"), dict) else {}

    def kind_of(k):
        a = c_assets.get(k) if isinstance(c_assets.get(k), dict) and c_assets[k].get("kind") else saved_assets.get(k)
        return a.get("kind") if isinstance(a, dict) else None

    def key_of(slot):
        v = c_slots.get(slot)
        k = v.get("asset") if isinstance(v, dict) else None
        return k if isinstance(k, str) and k else None
    image_key = next((key_of(n) for n in sorted(c_slots, key=lambda n: (n not in ("image", "left", "background"), n))
                      if key_of(n) and kind_of(key_of(n)) in ("image", None)), None)
    out, first_image = {}, True
    for sd in spec.get("slots") or []:
        want = slot_kind(sd)
        if want is None:
            continue
        named = key_of(sd["name"])
        if named and kind_of(named) == want:
            out[sd["name"]] = {"asset": named}
        elif want == "image" and first_image and image_key:
            out[sd["name"]] = {"asset": image_key}
        if want == "image":
            first_image = False
    return out


def engine_context(ctx: dict) -> dict:
    """Translate the page's /defaults context (item, shot_id, slots, assets{key:{width,height,regions,...}}, canvas, camera)
    into what Project.default_params understands: `asset`, `asset_right`, `shot_id`, `camera`, `region`, `text`..."""
    out = {k: v for k, v in ctx.items() if k not in ("item", "slots", "assets", "canvas", "duration", "overlay_id")}
    assets = ctx.get("assets") if isinstance(ctx.get("assets"), dict) else {}
    slots = ctx.get("slots") if isinstance(ctx.get("slots"), dict) else {}
    keys = []
    for name in sorted(slots, key=lambda n: (n not in ("image", "left", "background"), n)):
        v = slots[name]
        k = v.get("asset") if isinstance(v, dict) else None
        if isinstance(k, str) and k not in keys:
            keys.append(k)

    def info(k):
        a = assets.get(k) if isinstance(assets.get(k), dict) else {}
        w, h = a.get("width") or a.get("w"), a.get("height") or a.get("h")
        if not (_pos_num(w) and _pos_num(h)):
            return k  # no usable size in the context (missing, negative, not a number): the engine looks the key up in the saved storyboard
        return {"key": k, "w": w, "h": h, "title": a.get("title"), "artist": a.get("artist"), "year": a.get("year"),
                "regions": a.get("regions") or {}}
    if keys and "asset" not in out:
        out["asset"] = info(keys[0])
        a0 = assets.get(keys[0]) if isinstance(assets.get(keys[0]), dict) else {}
        out.setdefault("title", a0.get("title"))
        ay = ", ".join(x for x in (a0.get("artist"), a0.get("year")) if x)
        if ay:
            out.setdefault("artist_year", ay)
    if len(keys) > 1 and "asset_right" not in out:
        out["asset_right"] = info(keys[1])
    return {k: v for k, v in out.items() if v is not None}


def _iso(ts: float) -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts))


def _thumb_response(pdir_: Path, f: Path, w: int) -> Response:
    if not 16 <= w <= 2048:
        raise ApiError(422, "w must be between 16 and 2048", code="invalid_field", field="w")
    from .common import file_signature
    cache = pdir_ / "cache" / "thumbs"
    make_parent(cache / "x", 2)                # never re-creates a deleted project folder (ProjectGone -> 404)
    out = cache / f"{file_signature(f)}_{w}.jpg"
    if not out.is_file():
        try:
            if f.suffix.lower() in IMG_EXT:
                with Image.open(f) as im:
                    im.draft("RGB", (w * 2, w * 2))
                    im = im.convert("RGB")
                    im.thumbnail((w, w * 4))
                    tmp = out.with_suffix(".tmp.jpg")
                    im.save(tmp, "JPEG", quality=82)
                    atomic_replace(tmp, out)
            else:
                tmp = out.with_suffix(".tmp.jpg")
                ff = shutil.which("ffmpeg")
                ok = False
                if ff:
                    r = subprocess.run([ff, "-y", "-v", "error", "-nostdin", "-i", str(f), "-frames:v", "1",
                                        "-vf", f"scale={w}:-2", str(tmp)], capture_output=True, timeout=60)
                    ok = (r.returncode == 0 and tmp.is_file())
                if not ok:
                    import cv2
                    cap = cv2.VideoCapture(str(f))
                    try:
                        got, fr = cap.read()
                    finally:
                        cap.release()
                    if not got or fr is None:
                        raise ApiError(415, "cannot make a thumbnail of this file", code="thumbnail_failed")
                    h0, w0 = fr.shape[:2]
                    if w0 > 0:
                        nh = max(2, int(round(h0 * (w / float(w0)))))
                        fr = cv2.resize(fr, (w, nh), interpolation=cv2.INTER_AREA)
                    cv2.imwrite(str(tmp), fr, [cv2.IMWRITE_JPEG_QUALITY, 82])
                    if not tmp.is_file():
                        raise ApiError(415, "cannot make a thumbnail of this file", code="thumbnail_failed")
                atomic_replace(tmp, out)
        except ApiError:
            raise
        except Exception:
            raise ApiError(415, "cannot make a thumbnail of this file", code="thumbnail_failed")
    return FileResponse(out, media_type="image/jpeg")
