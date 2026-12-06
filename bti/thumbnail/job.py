"""One confined agent session to write the optional thumbnail caption."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from bti.draft import run as draft_run
from bti.draft.inputs import DraftError
from bti.editor.common import ApiError, save_lock
from bti.export import run as export_run
from bti.longjob import Busy, Part, PartError
from bti.output import hooks
from bti.output.fsutil import write_json, write_text
from bti.picks.context import narration_view
from bti.picks.auto import session
from bti.picks.auto.workspace import render as render_template
from bti.script.store import now_iso
from bti.title import inputs as title_inputs
from bti.title.store import TitleError, narration_rev
from bti.title.workspace import wrapper

from . import helper, render
from .caption import MAX_CHARS, MAX_WORDS, MIN_WORDS, CaptionError, content_words, read_caption, singular
from .inputs import answer_chapter, document, video_title, writable_thumbnail_dir

KIND = "thumbnail_caption"
ROLE = "script.title"
LIMITS = session.Limits(minutes=5, steps=30, repairs=0)
REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "skills" / "thumbnail" / "CAPTION.template.md"


def template_text():
    try:
        return TEMPLATE.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ApiError(409, "The thumbnail caption template is missing.", code="caption_template_missing") from exc


def build_workspace(root, pdir, inp, template, *, python=None):
    outline = inp.outline
    chapter = answer_chapter(outline, {"chapters": inp.chapters})
    answer = [b["text"] for c in inp.chapters if c["id"] == chapter for b in c["lines"]]
    narration = document(pdir / "script" / "narration.json")
    shows, clue = render.caption_subject(pdir, outline, narration)
    title = video_title(pdir)
    ident = {k: inp.identity.get(k) or "" for k in ("title", "artist", "year")}
    thumb = {**ident, "video_title": title, "shows": shows, "answer_text": "\n".join(answer), "answer_thing": clue,
             "title_words": sorted({singular(w) for w in content_words(title)})}
    (root / "out").mkdir()
    write_json(root / "inputs" / "narration.json", {"language": inp.language, "chapters": inp.chapters})
    write_json(root / "inputs" / "outline.json", outline)
    write_json(root / "inputs" / "thumbnail.json", thumb)
    cmd = wrapper(root, python or sys.executable, REPO, module="bti.thumbnail.helper")
    write_text(root / "TASK.md", render_template(template, {
        "CHANNEL": inp.channel, "TITLE": ident["title"], "ARTIST": ident["artist"], "YEAR": ident["year"],
        "VIDEO_TITLE": title, "SHOWS": shows, "MIN_WORDS": MIN_WORDS, "MAX_WORDS": MAX_WORDS,
        "MAX_CHARS": MAX_CHARS, "MAX_STEPS": LIMITS.steps,
        "MAX_MINUTES": int(LIMITS.minutes), "CHECK_CMD": cmd,
    }))
    return title


def refresh_output(pdir):
    hooks.schedule(pdir.parent, pdir.name, "thumbnails done")


def start(pdir, *, manager, actor, model=None, by_run=False, python=None, guard_factory=None):
    if model is not None and (not isinstance(model, str) or draft_run._bad_model_name(model)):
        raise ApiError(422, "the model name is not valid", code="bad_model", field="model")
    try:
        inp = title_inputs.load(pdir)
    except TitleError as exc:
        raise ApiError(exc.status, exc.message, code=exc.code, **exc.extra) from exc
    template = template_text()
    resolution = draft_run._resolve(pdir, ROLE, model)
    try:
        session.check_installed(resolution.model)
    except DraftError as exc:
        raise ApiError(409, exc.message, code=exc.code) from exc
    other = draft_run.other_agent_job(pdir.name, KIND, manager, run_ok=by_run)
    if other:
        raise ApiError(409, "Another agent job is running for this project.", code="agent_job_running", job_id=other["id"])
    previous = read_caption(pdir)

    def run(ctx):
        def reject(code, detail):
            if not by_run and export_run.state(pdir, manager)["state"] == "done":
                with save_lock(pdir):
                    if read_caption(pdir) == previous:
                        render.render_project(pdir, caption_reason=code)
                refresh_output(pdir)
            return PartError(code, detail)

        if ctx.cancelled():
            return None
        with tempfile.TemporaryDirectory(prefix="bti-thumbnail-") as folder:
            root = Path(folder)
            title = build_workspace(root, pdir, inp, template, python=python)

            def problems():
                try:
                    helper.run_check(root)
                except CaptionError as exc:
                    return str(exc)
                return None

            try:
                out = session.run_session(root, model=resolution.model, project_dir=pdir, ctx=ctx, label="Viết chữ ảnh bìa",
                                          limits=LIMITS, check_fn=problems, python=python, guard_factory=guard_factory,
                                          allow=session.allow_rules(helpers=("check",)))
            except DraftError as exc:
                raise reject(exc.code, session.refuse_text(exc)) from exc
            if ctx.cancelled() or out.status == "cancelled":
                return None
            if out.status != "ok":
                # The runner may use 'error' for a check refusal, so preserve
                # the checker code when an answer was actually written.
                if out.status != "tampered" and (root / helper.OUT_FILE).is_file():
                    try:
                        helper.run_check(root)
                    except CaptionError as exc:
                        raise reject(exc.code, str(exc)) from exc
                if out.retry_after_seconds:
                    ctx.meta.update(draft_run.rate_limit_fields(out.retry_after_seconds))
                raise reject(out.code or "caption_no_output", out.message or "The agent did not finish a usable caption.")
            try:
                answer = helper.run_check(root)
                text = answer["text"]
            except CaptionError as exc:
                raise reject(exc.code, str(exc)) from exc

        with save_lock(pdir):
            if read_caption(pdir) != previous:
                return {"caption": read_caption(pdir), "kept_existing": True}
            if (narration_rev(pdir) != inp.narration_rev or video_title(pdir) != title
                    or not narration_view(pdir)["approved"]):
                raise PartError("stale_revision", "The approved narration or title changed while the caption was being written.")
            caption = {key: value for key, value in answer.items() if key in ("text", "key", "break")}
            caption.update(by="agent:" + resolution.model, at=now_iso())
            write_json(writable_thumbnail_dir(pdir) / "caption.json", caption)
            if not by_run and export_run.state(pdir, manager)["state"] == "done":
                render.render_project(pdir)
        if not by_run:
            refresh_output(pdir)
        return {"caption": caption, "caption_reason": None if text else "caption_declined",
                "caption_explanation": answer["why"][:400],
                "sentence": "Đã viết chữ ảnh bìa." if text else "Không chọn được câu phù hợp cho ảnh bìa."}

    try:
        return manager.start(kind=KIND, pid=pdir.name, project_dir=pdir,
                             parts=[Part(key="caption", title="Viết chữ ảnh bìa", run=run, est_seconds=60)],
                             meta={"action": "caption", "model": resolution.model, "agent": resolution.public(),
                                   "limits": LIMITS.public(), "requested_by": actor})
    except Busy as exc:
        raise ApiError(409, "A thumbnail caption job is already running.", code="longjob_running") from exc
