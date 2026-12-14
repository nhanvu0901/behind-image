"""Visual document routes. Mount `router` in the editor application."""
from fastapi import APIRouter, Body, Request
from bti.editor.common import ApiError
from bti.editor.picks_api import _pdir
from bti.ops.batch import _ACTOR
from bti.script.store import read_object, StaleRevision
from . import store
from .validate import validate
from .workspace import project_validation_inputs

router = APIRouter(prefix="/api")


@router.get("/projects/{pid}/visual")
def get_visual(pid: str, request: Request):
    project = _pdir(request, pid)
    document = store.load(project)
    timing = read_object(project / "timing.json", "timing")
    picks = read_object(project / "picks.json", "picks")
    issues = (validate(document, picks=picks, **project_validation_inputs(project, timing))
              if document is not None and timing is not None else [])
    return {"visual": document, "rev": store.revision(document) if document is not None else None, "issues": issues}


@router.get("/projects/{pid}/visual/words")
def get_visual_words(pid: str, request: Request):
    project = _pdir(request, pid)
    timing = read_object(project / "timing.json", "timing")
    if not isinstance(timing, dict):
        return {"present": False, "words": [], "beats": [], "chapters": [], "duration": None}
    return {
        "present": True,
        "words": timing.get("words") or [],
        "beats": timing.get("beats") or [],
        "chapters": timing.get("chapters") or [],
        "duration": timing.get("duration"),
    }


@router.put("/projects/{pid}/visual")
def put_visual(pid: str, request: Request, body: dict = Body(...)):
    project = _pdir(request, pid)
    if "base_rev" not in body or (body["base_rev"] is not None and not isinstance(body["base_rev"], str)):
        raise ApiError(422, "base_rev must be a revision or null", code="invalid_request", field="base_rev")
    actor = body.get("actor")
    if not isinstance(actor, str) or not _ACTOR.fullmatch(actor):
        raise ApiError(422, "actor must identify the caller", code="invalid_request", field="actor")
    document = body.get("visual")
    timing = read_object(project / "timing.json", "timing")
    if timing is None:
        raise ApiError(409, "timing is required", code="timing_missing")
    picks = read_object(project / "picks.json", "picks")
    issues = validate(document, picks=picks, **project_validation_inputs(project, timing))
    from .check import blocking_issues
    if blocking_issues(issues):
        raise ApiError(422, "visual document has issues", code="validation_failed", issues=issues)
    try:
        rev = store.save(project, document, base_rev=body["base_rev"], actor=actor)
    except StaleRevision:
        current = store.load(project)
        raise ApiError(409, "base_rev is stale", code="stale_revision", current_rev=store.revision(current) if current else None)
    return {"visual": document, "rev": rev, "issues": issues}


@router.post("/projects/{pid}/visual/wants/{wid}/refuse-clip")
def refuse_clip(pid: str, wid: str, request: Request, body: dict = Body(...)):
    """Take a claimed YouTube video out of its want and use the planned fallback."""
    from bti.editor.auto_api import actor_of
    from bti.longjob import Busy, manager
    from bti.media.clips import video_id
    from .helpers import resolve_want, show_matches

    project = _pdir(request, pid)
    try:
        with manager.compose_slot(pid, project):
            document = store.load(project)
            if document is None or body.get("base_rev") != store.revision(document):
                raise ApiError(409, "base_rev is stale", code="stale_revision")
            want = next((w for w in document["wanted"] if w["id"] == wid and w["kind"] == "clip"), None)
            picks = read_object(project / "picks.json", "picks") or {}
            asset = (picks.get("assets") or {}).get(want.get("picture")) if want else None
            vid = video_id((asset.get("credit") or {}).get("source_url")) if asset and asset.get("kind") == "video" else None
            if not vid:
                raise ApiError(422, "the want must have a selected YouTube clip", code="invalid_request")
            want.update(status="none", picture=None, refused=list(dict.fromkeys([*want.get("refused", []), vid])))
            wants = {w["id"]: w for w in document["wanted"]}
            subject = next(c for c in document["cast"] if c["id"] == want["subject"])
            for moment in document["moments"]:
                show = moment["show"]
                parts = show.get("pair", [show])
                if not any(part.get("want") == wid for part in parts):
                    continue
                replacements = [resolve_want(part, wants) for part in parts]
                if any(show_matches(view, subject) for view in replacements):
                    continue
                if moment.get("about") == want["subject"]:
                    moment.setdefault("about_not_shown", "Đã loại clip nguồn và dùng hình dự phòng.")
                moment["say"] = [intent for intent in moment["say"] if intent.get("intro") != want["subject"]]
            return put_visual(pid, request, {"visual": document, "base_rev": body["base_rev"], "actor": actor_of(body)})
    except Busy as exc:
        raise ApiError(409, "Another agent is working on this project.", code="agent_job_running", job_id=exc.job_id) from exc


@router.post('/projects/{pid}/visual/plan')
def plan_visual(pid: str, request: Request, body: dict = Body(default={})):
    from bti.visual import job
    from bti.picks.auto.inputs import AutoError
    from bti.draft.inputs import DraftError
    from bti.longjob import Busy
    from bti.editor.auto_api import actor_of
    from bti.auto import RUN_ACTOR
    try:
        actor = actor_of(body)
        afresh = body.get('afresh', False)
        if not isinstance(afresh, bool):
            raise ApiError(422, 'afresh must be a boolean', code='invalid_request', field='afresh')
        web = None if actor in ('human', RUN_ACTOR) else {'on': False, 'max': 0}
        result = job.start(pid, _pdir(request, pid), model=body.get('model'),
                           manager=getattr(request.app.state, 'longjob_manager', None), by_run=actor == RUN_ACTOR,
                           afresh=afresh, web=web)
    except AutoError as e:
        raise ApiError(e.status, e.message, code=e.code, **e.extra)
    except DraftError as e:
        raise ApiError(409, e.message, code=e.code)
    except Busy as e:
        raise ApiError(409, 'A picks job is already running.', code='busy', job_id=e.job_id)
    return {'job_id': result['id'], 'model': (result.get('meta') or {}).get('model'), 'agent': (result.get('meta') or {}).get('agent')}


@router.post('/projects/{pid}/visual/resolve-maps')
def resolve_maps(pid: str, request: Request, body: dict = Body(default={})):
    from bti.editor.auto_api import actor_of
    from bti.visual.maps import resolve_project
    from bti.media.errors import RealModelsOff
    from bti.longjob import manager, Busy
    from bti.auto import RUN_ACTOR
    project = _pdir(request, pid)
    actor = actor_of(body)
    try:
        with manager.compose_slot(pid, project, run_ok=actor == RUN_ACTOR):
            return resolve_project(project, actor)
    except Busy as exc:
        raise ApiError(409, 'Another agent is working on this project.', code='agent_job_running', job_id=exc.job_id) from exc
    except RealModelsOff as exc:
        raise ApiError(403, str(exc), code='real_models_off') from exc
    except ValueError as exc:
        raise ApiError(409, str(exc), code='invalid_request') from exc
