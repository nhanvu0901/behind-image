"""Run a confined agent session to write a thumbnail prompt."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from bti.draft import run as draft_run
from bti.draft.inputs import DraftError
from bti.editor.common import ApiError
from bti.longjob import Busy, Part, PartError
from bti.output import hooks
from bti.output.fsutil import write_json, write_text
from bti.picks import doc as picks_doc
from bti.picks.context import narration_view
from bti.picks.auto import session
from bti.picks.auto.workspace import render as render_template
from bti.title import inputs as title_inputs, store as titles
from bti.title.workspace import wrapper

from . import helper, store

KIND = "thumbnail_prompt"
ROLE = "script.title"
LABEL = "Viết prompt ảnh bìa"
LIMITS = session.Limits(minutes=5, steps=30, repairs=1)
REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "skills" / "thumbnail" / "PROMPT.template.md"


def build_workspace(root, inp, title, regions, template, *, python=None):
    ident = {k: inp.identity.get(k) or "" for k in ("title", "artist", "year")}
    (root / "out").mkdir()
    write_json(root / "inputs" / "narration.json", {"language": inp.language, "chapters": inp.chapters})
    write_json(root / "inputs" / "outline.json", inp.outline)
    write_json(root / "inputs" / "thumbnail.json", {**ident, "youtube_title": title, "regions": regions})
    cmd = wrapper(root, python or sys.executable, REPO, module="bti.thumbnail.helper")
    write_text(root / "TASK.md", render_template(template, {
        "CHANNEL": inp.channel, "TITLE": ident["title"], "ARTIST": ident["artist"], "YEAR": ident["year"],
        "VIDEO_TITLE": title, "MIN_WORDS": helper.MIN_WORDS, "MAX_WORDS": helper.MAX_WORDS,
        "MAX_CHARS": helper.MAX_CHARS, "KICKER_MIN_WORDS": helper.KICKER_MIN_WORDS, "KICKER_MAX_WORDS": helper.KICKER_MAX_WORDS,
        "KICKER_MAX_CHARS": helper.KICKER_MAX_CHARS, "MAX_STEPS": LIMITS.steps, "MAX_MINUTES": int(LIMITS.minutes),
        "PROMPT_MIN_WORDS": helper.PROMPT_MIN_WORDS, "PROMPT_MAX_WORDS": helper.PROMPT_MAX_WORDS, "CHECK_CMD": cmd,
    }))


def start(pdir, *, manager, actor, model=None, python=None, guard_factory=None):
    if model is not None and (not isinstance(model, str) or draft_run._bad_model_name(model)):
        raise ApiError(422, "The model name is not valid.", code="bad_model", field="model")
    choice = titles.read(pdir)[0].get("youtube_title")
    if not choice:
        raise ApiError(409, "Choose the YouTube title first.", code="youtube_title_needed")
    try:
        inp = title_inputs.load(pdir)
    except titles.TitleError as exc:
        raise ApiError(exc.status, exc.message, code=exc.code, **exc.extra) from exc
    regions = store.regions_of(picks_doc.load(pdir))
    if not regions:
        raise ApiError(409, "The main painting has no named regions.", code="thumbnail_regions_needed")
    try:
        template = TEMPLATE.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ApiError(409, "The thumbnail prompt template is missing.", code="thumbnail_prompt_template_missing") from exc
    resolution = draft_run._resolve(pdir, ROLE, model)
    try:
        session.check_installed(resolution.model)
    except DraftError as exc:
        raise ApiError(409, exc.message, code=exc.code) from exc
    other = draft_run.other_agent_job(pdir.name, KIND, manager)
    if other:
        raise ApiError(409, "Another agent job is running for this project.", code="agent_job_running", job_id=other["id"])

    def run(ctx):
        if ctx.cancelled():
            return None
        with tempfile.TemporaryDirectory(prefix="bti-thumbnail-prompt-") as folder:
            root = Path(folder)
            build_workspace(root, inp, choice["text"], regions, template, python=python)

            def problems():
                try:
                    helper.run_check(root)
                except helper.PromptError as exc:
                    return str(exc)
                return None

            try:
                out = session.run_session(root, model=resolution.model, project_dir=pdir, ctx=ctx, label=LABEL,
                                          limits=LIMITS, check_fn=problems, python=python, guard_factory=guard_factory,
                                          allow=session.allow_rules(helpers=("check",)))
            except DraftError as exc:
                raise PartError(exc.code, session.refuse_text(exc)) from exc
            if ctx.cancelled() or out.status == "cancelled":
                return None
            if out.status != "ok":
                if out.retry_after_seconds:
                    ctx.meta.update(draft_run.rate_limit_fields(out.retry_after_seconds))
                if out.status == "tampered" or not (root / helper.OUT_FILE).is_file():
                    raise PartError(out.code or "thumbnail_prompt_no_output", out.message or "The agent did not finish a usable prompt.")
            try:
                answer = helper.run_check(root)
            except helper.PromptError as exc:
                raise PartError(exc.code, str(exc)) from exc
            if out.status != "ok":
                raise PartError(out.code or "thumbnail_prompt_no_output", out.message or "The agent did not finish its prompt.")

        with titles.lock(pdir):
            current = titles.read(pdir)[0].get("youtube_title") or {}
            narration = narration_view(pdir)
            if (current.get("text") != choice["text"] or narration["rev"] != inp.narration_rev
                    or not narration["approved"] or store.regions_of(picks_doc.load(pdir)) != regions):
                raise PartError("stale_revision", "The chosen title, approved narration or painting regions changed while writing the prompt.")
            if ctx.cancelled():
                return None
            store.write(pdir, answer, title=choice["text"], narration_rev=inp.narration_rev)
        publication = hooks.notify(pdir.parent, pdir.name, "thumbnail prompt done", sheets=False, clean=False)
        return {"prompt": answer["prompt"], "sentence": "Đã viết prompt ảnh bìa.",
                "output": (publication or {}).get("key"), "output_skipped": (publication or {}).get("skipped")}

    try:
        return manager.start(kind=KIND, pid=pdir.name, project_dir=pdir,
                             parts=[Part(key="prompt", title=LABEL, run=run, est_seconds=60)],
                             meta={"model": resolution.model, "agent": resolution.public(), "limits": LIMITS.public(), "requested_by": actor})
    except Busy as exc:
        raise ApiError(409, "An agent job is already running.", code="longjob_running") from exc
