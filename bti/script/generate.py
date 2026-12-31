"""The two model jobs: draft the outline, write the narration chapter by chapter.

Both paths (button and paste) end in the same parsers and the same files. Finished chapters are saved as they
complete, so a failure, a cancel or a timeout keeps what was written.
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from pathlib import Path

from bti import textfold
from bti.media.errors import RealModelsOff
from bti.media.sources.web import WebSource

from . import cold_open, context_check, earlier_lines, painter_bio, reader
from .brief import build_brief
from .parse import parse_outline, parse_script
from .prompting import build_prompt, cut_note, render_chapter, word_range
from .providers import ProviderError, get_provider
from .runner import Job, JobError
from .sourcenames import find_attribution
from .stats import WPS_DEFAULT, count_words, sentences
from .store import (NARRATION_CONTEXT_FILE, NARRATION_READER_FILE, DocumentCorrupt, NChapter, Narration, Outline, clear_versions, disk_rev, keep_paste, clear_paste, load_narration, load_outline,
                    now_iso, save_narration, save_outline, script_dir, script_lock, write_json_atomic)
from .validate import (_bridge_issues, blocking, markup_in, outline_gate, outro_issues, repetition_issues, ground_repetition_issues, validate_outline,
                       voice_issues)

PER_CALL_TIMEOUT = 300.0
PAINTER_BIO_TIMEOUT = painter_bio.TIMEOUT
log = logging.getLogger("bti.script")

# THE length rule of the narration job: the budget of a chapter is a guide with a window (`prompting.word_range`: limits.BUDGET_WINDOW under or over it;
# the cold open, the answer and the closing keep their own limits). A chapter that comes out over the top of its window is written again ONCE, with a
# note that says how many words to cut (`prompting.cut_note`); at most MAX_CUTS chapters of one job get that second call (each one is a model call more);
# the rewrite is kept only when it can be used and is nearer to the budget, otherwise the first text stays and the checks warn as before
# (`chapter_off_budget`, `words_off_target`). The job says what happened in the chapter's message and in `result["shortened"]`.
MAX_CUTS = 4


def call_model(spec: dict, system: str, user: str, job: Job, *, timeout: float | None = None) -> str:
    """One provider call with a hard deadline and cancel. The call runs in a helper thread that is abandoned
    (it holds only the request, which has its own timeout) when the deadline passes or the job is cancelled."""
    timeout = float(timeout or spec.get("timeout") or PER_CALL_TIMEOUT)
    box: dict = {}
    complete = get_provider(spec["provider"])

    def target() -> None:
        try:
            box["text"] = complete(spec, system, user, timeout=timeout, cancel=job.cancel)
        except BaseException as e:      # noqa: BLE001
            box["err"] = e

    t = threading.Thread(target=target, daemon=True, name="model-call")
    t.start()
    deadline = time.time() + timeout + 5
    while t.is_alive():
        t.join(0.1)
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled")
        if time.time() > deadline:
            raise JobError("timeout", f"no answer within {int(timeout)} seconds")
    if "err" in box:
        e = box["err"]
        if isinstance(e, ProviderError):
            raise JobError("cancelled" if e.kind == "cancelled" else e.kind, e.message, getattr(e, "retry_after_seconds", None))
        raise e
    return box["text"]


def _retry_text(msg: str, limit: int = 1500) -> str:
    return msg if len(msg) <= limit else msg[:limit] + " ..."


_UNSET = object()


def _prepare_painter_bio(job: Job, pdir: Path, library_root: Path | None) -> list[dict]:
    """Bound the outline's wait even when an upstream socket fails to return."""
    deadline = time.monotonic() + PAINTER_BIO_TIMEOUT
    source = WebSource(search_timeout=painter_bio.REQUEST_TIMEOUT)
    warnings: list[dict] = []

    def warn(reason: str) -> None:
        warnings.append({"code": "painter_bio_failed",
                         "message": f"The painter biography could not be looked up ({reason})."})

    def lookup() -> None:
        try:
            painter_bio.lookup(pdir, library_root=library_root, deadline=deadline,
                               web_source=source, warnings=warnings, cancel=job.cancel)
        except RealModelsOff:
            pass                       # offline mode can still use the cache
        except Exception as error:     # an optional reference never blocks the outline
            warn(type(error).__name__)

    worker = threading.Thread(target=lookup, daemon=True, name="painter-bio")
    worker.start()
    while worker.is_alive():
        if job.stopped:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            warn("timeout")
            break
        worker.join(min(0.1, remaining))
    if source.searches:
        job.result["web"] = {"on": True, "max": 1, "searches": source.searches, "stopped": None}
    if job.stopped:
        raise JobError("cancelled", "cancelled")
    return list(warnings)


def run_outline(job: Job, pdir: Path, spec: dict, notes: str = "", *, wps: float = WPS_DEFAULT, base_rev=_UNSET,
                make_card: bool = False, library_root: Path | None = None) -> None:
    """`base_rev`: the revision of outline.json (None = no file) the owner's request started from. The route fixes it BEFORE it
    returns the job id; this thread never decides what the base was (R3B-014). Left out, it is read here (direct callers).
    `make_card` (worker endcard): for a project made from a library painting, make the painting's ending card first when it has none for these
    sources (the route sets it; `endcard_job.for_outline`); a card being made for the painting is waited for in any case, a current card is used.
    A card that cannot be made never stops the outline: it is made without one, and `result.warnings` says so."""
    from . import endcard, endcard_job
    start_rev = disk_rev(script_dir(pdir) / "outline.json", "outline") if base_rev is _UNSET else base_rev
    job.chapters = [{"id": "outline", "title": "Dàn ý", "state": "running", "attempts": 0, "words": 0, "message": ""}]
    warnings = _prepare_painter_bio(job, pdir, library_root)
    if warnings:
        job.result["warnings"] = warnings
    brief = build_brief(pdir, library_root=library_root)
    try:
        card_entry, card_warning = endcard_job.for_outline(job, pdir, brief, make_card=make_card)
    except JobError:
        raise                                       # cancelled while it waited for the card
    except Exception as e:      # noqa: BLE001 - the card never stops the outline (a damaged card file, a folder that cannot be read)
        card_entry, card_warning = None, {"code": "ending_card_failed", "message": "The ending card could not be read or made (%s): the outline was made without one." % type(e).__name__}
    card = card_entry["card"] if card_entry else None
    retry = None
    first = None        # attempt 1 when it was read but the approve gate's check refused it: (parse result, text)
    for attempt in (1, 2):
        job.set_chapter("outline", attempts=attempt, state="running" if attempt == 1 else "retrying")
        p = build_prompt("outline", pdir, notes=notes, brief=brief, retry_message=retry, wps=wps, ending_card=card)
        text = call_model(spec, p["system"], p["user"], job)
        res = parse_outline(text, set(brief["paragraph_ids"]))
        if res.ok and attempt == 1:
            # the same check as the approve route (`outline_has_errors`): the model sees its errors once and fixes them
            errs = blocking(validate_outline(res.outline, brief, card))
            if errs:
                first = (res, text)
                errors = " ".join(e["message"] for e in errs)
                retry = (f"The check refused this outline: {errors} Fix exactly that and keep the rest of your plan: the same question, "
                         f"the same facts and ids, the same chapters wherever the fix allows. Here is your previous answer:\n\n{text}")
                job.set_chapter("outline", state="retrying", message="retry: " + errs[0]["message"][:160])
                continue
        if not res.ok and first is not None:
            res, text = first           # the second answer cannot be read: keep the first outline; its errors stay for the gate
        if res.ok:
            o = res.outline
            o.source = {"kind": "model", "model": spec["id"], "created_at": now_iso()}
            if card_entry:              # worker endcard: which card the outline was planned with
                o.source["ending_card"] = {"brief_sha": card_entry["brief_sha"], "made_at": card_entry.get("made_at")}
            with script_lock(pdir):
                if job.stopped:
                    return
                if disk_rev(script_dir(pdir) / "outline.json", "outline") != start_rev:
                    # The outline was saved by the owner while the model ran. A generated outline replaces the whole
                    # document, so it is never written over their save: it goes to the paste box instead.
                    keep_paste(pdir, "outline", text)
                    job.set_chapter("outline", state="failed", message="outline changed while the model ran")
                    raise JobError("conflict", "The outline was saved while the model was writing, so the model's outline was "
                                               "not written over it. It was kept in the paste box; import it if you want it.")
                rev = save_outline(pdir, o, start_rev)
                clear_paste(pdir, "outline")
            job.set_chapter("outline", state="done", message=f"{len(o.chapters)} chương, {len(o.facts)} dữ kiện"
                            + ("; có thẻ kết" if card else "; không có thẻ kết" if card_warning else ""))
            job.result.update(rev=rev, issues=res.issues + endcard.outline_issues(o, card) + blocking(validate_outline(o, brief, card)))
            if first is not None and res is not first[0]:
                job.result["repaired"] = True        # a second attempt made because of the gate's errors
            if card_warning:
                job.result.setdefault("warnings", []).append(card_warning)
            return
        retry = _retry_text(res.error or "the outline could not be read")
        job.set_chapter("outline", message="retry: " + retry.splitlines()[0][:160])
    keep_paste(pdir, "outline", text)
    job.set_chapter("outline", state="failed", message=retry.splitlines()[0][:200])
    raise JobError("parse", "The model's answer could not be read as an outline, even after one retry. "
                            "Its text was kept in the paste box.\n" + retry)


def chapter_problems(ch: NChapter | None, cid: str) -> str | None:
    if ch is None or not ch.beats:
        return f"Chapter {cid} is missing from your answer, or has no paragraphs."
    bad = []
    for b in ch.beats:
        if not b.text.strip():
            bad.append(f"a paragraph in {cid} is empty")
        else:
            m = markup_in(b.text)
            if m:
                bad.append(f"a paragraph in {cid} contains {m}: \"{b.text[:60]}...\"")
    if bad:
        return ("Validation failed: " + "; ".join(bad[:4]) + ". The paragraphs must hold spoken words only, with the "
                "facts and the picture hint on the >> line.")
    return None


def chapter_words(ch: NChapter) -> int:
    return sum(count_words(b.text) for b in ch.beats)


def over_budget(words: int, outline, oc) -> bool:
    """True when `words` is over the top of the window of the chapter `oc` (`prompting.word_range`), for a (known) budget."""
    return oc.word_budget > 0 and words > word_range(outline, oc)[1]


def _read_chapter(text: str, outline, oc, pdir: Path, counter_start: int):
    """(the parse result, the chapter, what is wrong with it or None) of a model's answer for the chapter `oc`."""
    has_heads = any(ln.lstrip().startswith("##") for ln in text.splitlines())
    use = outline
    if not has_heads:
        use = copy.copy(outline)
        use.chapters = [oc]
    res = parse_script(text, use, project=pdir.name, counter_start=counter_start)
    problem = res.error if not res.ok else None
    ch = None
    if res.ok:
        ch = res.narration.chapter(oc.id)
        problem = chapter_problems(ch, oc.id)
        if problem is None and oc.role == "outro":
            problems = blocking(outro_issues(ch))
            if problems:
                problem = problems[0]["message"]
    return res, ch, problem


def _cut_once(job: Job, pdir: Path, spec: dict, outline, oc, narr, brief: dict, notes: str, wps: float, res, ch, calls: int, card=None, *,
              options: dict | None = None):
    """The one rewrite of a chapter that is over its budget. -> (parse result, chapter, record of what happened); the first text is returned
    (with a record that says why) whenever the rewrite cannot be used or is not nearer to the budget."""
    words, budget = chapter_words(ch), oc.word_budget
    top = word_range(outline, oc)[1]
    rec = {"chapter": oc.id, "words": words, "budget": budget}
    job.set_chapter(oc.id, state="retrying", attempts=calls + 1, message=f"viết lại ngắn hơn: {words} từ, ngân sách {budget}")
    try:
        p = build_prompt("script", pdir, notes=notes, chapters=[oc.id], narration=narr, outline=outline, brief=brief, wps=wps,
                         cut_message=cut_note(words, budget, top, ch), ending_card=card, options=options)
        text = call_model(spec, p["system"], p["user"], job)
    except JobError as e:
        if e.kind == "cancelled":
            raise
        return res, ch, {**rec, "kept": "first", "why": "the second call failed (%s)" % e.kind}
    res2, ch2, problem = _read_chapter(text, outline, oc, pdir, narr.counters["beat"])
    if problem is not None:
        return res, ch, {**rec, "kept": "first", "why": "the rewrite could not be used"}
    after = chapter_words(ch2)
    if abs(after - budget) >= abs(words - budget):
        return res, ch, {**rec, "after": after, "kept": "first", "why": "the rewrite is not nearer to the budget"}
    return res2, ch2, {**rec, "after": after, "kept": "rewrite"}


def _cut_message(rec: dict) -> str:
    """What the chapter line of the job says afterwards (Vietnamese: the page and `bti job` show it)."""
    if rec["kept"] == "rewrite":
        return f"đã cắt từ {rec['words']} xuống {rec['after']} từ (ngân sách {rec['budget']})"
    return f"giữ bản đầu {rec['words']} từ, vượt ngân sách {rec['budget']}: bản viết lại không dùng được hoặc không ngắn hơn"


def repetition_repairs(narr: Narration, brief: dict | None, outline: Outline | None = None) -> dict[str, str]:
    """One repair request per later chapter, with the original evidence in each request."""
    beats = {b.id: b for c in narr.chapters for b in c.beats}
    cold_opens = {c.id for c in narr.chapters if c.role == "cold_open"}
    plan: dict[str, list[str]] = {}
    for problem in repetition_issues(narr, brief, outline) + ground_repetition_issues(narr, outline):
        chapters = problem["chapters"]
        message = problem["message"]
        if problem["code"] in ("return_same_words", "sentence_repeated"):
            if chapters[-1] in cold_opens:
                continue
            first, later = problem["beats"]
            phrase = problem["words"]
            earlier = beats[first].text
            # A run can span sentences. Quote the whole beat in that case.
            quoted = next((s for s in sentences(earlier) if f" {phrase} " in
                           f" {' '.join(textfold.words_no_possessive(s))} "), earlier)
            facts = problem["facts"]
            cited = f" cite {', '.join(facts)} and" if facts else ""
            message = (
                f'Beats {first} and {later}{cited} repeat "{phrase}". '
                f'Earlier wording: "{quoted}" '
                f'First decide whether the repeated information in {later} is necessary: '
                f'if the second sentence adds no new fact or consequence, remove it; '
                f'if it adds information, keep only the new part in new words while preserving exact names, '
                f'quantities, established object names, and necessary technical terms rather than replacing '
                f'precise wording with vague synonyms just to clear a word overlap.'
            )
        targets = chapters[2:] if problem["code"] == "fact_said_too_often" else chapters[-1:]
        for cid in dict.fromkeys(targets):
            plan.setdefault(cid, []).append(message)
    return {cid: "Each point may be said at most twice. A return must use new words for a new reason; never repeat a sentence. Rewrite this chapter to fix these exact places: " + " ".join(dict.fromkeys(items))
            for cid, items in plan.items()}


def _attribution_repairs(narr: Narration) -> dict[str, str]:
    """One repair request per chapter that contains literature-review attribution phrases."""
    plan: dict[str, str] = {}
    for ch in narr.chapters:
        hits: list[str] = []
        seen: set[str] = set()
        for b in ch.beats:
            for phrase in find_attribution(b.text):
                key = phrase.lower()
                if key not in seen:
                    seen.add(key)
                    hits.append(phrase)
        if hits:
            quoted = ", ".join(f'"{h}"' for h in hits)
            plan[ch.id] = (
                f"Drop these attribution phrase(s): {quoted}. "
                "State the point in the narrator's own voice, or name the specific historical group or people instead."
            )
    return plan


def _check_modern_context(job: Job, pdir: Path, spec: dict, narr: Narration, outline: Outline) -> dict:
    """Check whether one unfamiliar historical concept needs a short clarification, or record skipped on failure."""
    rev = narr.rev()
    try:
        p = build_prompt("context_check", pdir, narration=narr, outline=outline)
        text = call_model(spec, p["system"], p["user"], job)
        answer = context_check.parse_context_check(text, narr)
    except Exception as e:      # Optional context check must never fail the narration.
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled") from e
        log.warning("modern-audience context check skipped for %s (%s)", pdir.name, getattr(e, "kind", type(e).__name__))
        return {"rev": rev, "skipped": True}
    return {"rev": rev, "answer": answer}


def _chapter_issue_keys(narr: Narration, brief: dict | None, outline: Outline | None, cid: str) -> set[tuple]:
    """Beat-id-independent signatures of repetition and attribution findings targeting `cid`."""
    keys: set[tuple] = set()
    for p in repetition_issues(narr, brief, outline) + ground_repetition_issues(narr, outline):
        targets = p["chapters"][2:] if p["code"] == "fact_said_too_often" else p["chapters"][-1:]
        if cid in targets:
            keys.add((p["code"], p.get("words", ""), tuple(p.get("facts") or ())))
    ch = narr.chapter(cid)
    if ch is not None:
        for b in ch.beats:
            for phrase in find_attribution(b.text):
                keys.add(("attribution", phrase.lower()))
    return keys


def _read_as_viewer(job: Job, pdir: Path, spec: dict, narr: Narration) -> dict:
    """Review this revision, or record that the optional check could not be completed."""
    rev = narr.rev()
    try:
        p = build_prompt("reader", pdir, narration=narr)
        text = call_model(spec, p["system"], p["user"], job)
        answer = reader.parse_reader(text, narr)
    except Exception as e:      # The optional reader must never fail the narration.
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled") from e
        log.warning("first-time viewer check skipped for %s (%s)", pdir.name, getattr(e, "kind", type(e).__name__))
        return {"rev": rev, "skipped": True}
    return {"rev": rev, "answer": answer}


class ProjectTarget:
    """Where `run_narration` reads and writes the narration: the project's own files, as always. Brief 7: the second version of a
    two-version job goes through the same code with another target (`bti/script/versions.py`), so that it never touches the project's
    narration while it is written."""

    project = True

    def __init__(self, pdir: Path):
        self.pdir = pdir

    def load(self) -> Narration | None:
        return load_narration(self.pdir)

    def save(self, n: Narration, *, backup: bool) -> str:
        return save_narration(self.pdir, n, backup=backup)

    def disk_rev(self) -> str | None:
        return disk_rev(script_dir(self.pdir) / "narration.json")

    def write_review(self, review: dict) -> None:
        write_json_atomic(script_dir(self.pdir) / NARRATION_READER_FILE, review)

    def write_context_check(self, record: dict) -> None:
        write_json_atomic(script_dir(self.pdir) / NARRATION_CONTEXT_FILE, record)

    def keep_paste(self, text: str) -> None:
        keep_paste(self.pdir, "narration", text)

    def clear_paste(self) -> None:
        clear_paste(self.pdir, "narration")


def run_narration(job: Job, pdir: Path, spec: dict, chapters: list[str] | None = None, notes: str = "", *,
                  wps: float = WPS_DEFAULT, base_locked=_UNSET, library_root: Path | None = None, target=None,
                  outline: Outline | None = None, brief: dict | None = None, context_spec: dict | None = None) -> Narration | None:
    """`base_locked`: the ids of the beats that were locked when the owner's request started (fixed by the route before the
    job id was returned); a beat locked after that, while the model ran, makes its chapter be skipped (R3B-014).
    `target` defaults to the project's own files. Both versions can share the approved `outline` and a `brief` with the same project notes.
    Returns the completed narration if its revision still stands when the viewer check finishes."""
    from . import endcard
    target = target or ProjectTarget(pdir)
    if outline is None:
        outline = load_outline(pdir)
    gate = outline_gate(outline)
    if gate:
        raise JobError("conflict", gate["message"])
    options = brief["options"] if brief is not None else None
    if brief is None:
        brief = build_brief(pdir, library_root=library_root)
    card = endcard.current(pdir, brief)       # worker endcard: the painting's card for these sources (the answer and the closing chapters get it)
    narr = target.load() or Narration(project=pdir.name, title=brief["painting"]["title"], language="en")
    want = [c.id for c in outline.chapters if (not chapters or c.id in chapters)]
    job.chapters = [{"id": c.id, "title": c.title, "state": "pending", "attempts": 0, "words": 0, "message": ""}
                    for c in outline.chapters if c.id in want]
    first_save = True
    start_locked = ({b.id for c in narr.chapters for b in c.beats if b.locked}     # locks that already stood (force replaced them)
                    if base_locked is _UNSET else set(base_locked))
    written: list[str] = []
    skipped: list[dict] = []
    removed: list[str] = []
    shortened: list[dict] = []          # the chapters that came out over their budget and were written again (see MAX_CUTS)
    repaired: list[str] = []
    reader_repaired: list[str] = []
    context_summary: dict | None = None

    def result_of(rev: str | None = None) -> dict:
        out = {"written": written, "skipped": skipped}
        if removed:
            out["removed"] = removed
        if shortened:
            out["shortened"] = shortened
        if repaired:
            out["repetition_repaired"] = repaired
        if reader_repaired:
            out["reader_repaired"] = reader_repaired
        if context_summary is not None:
            out["context_check"] = context_summary
        if rev is not None:
            out["rev"] = rev
        return out
    job.result = result_of()
    for cid in want:
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled")
        oc = outline.chapter(cid)
        retry, text = None, ""
        ok = False
        res = ch = None
        for attempt in (1, 2):
            job.set_chapter(cid, state="running" if attempt == 1 else "retrying", attempts=attempt)
            p = build_prompt("script", pdir, notes=notes, chapters=[cid], narration=narr, outline=outline,
                             brief=brief, retry_message=retry, wps=wps, ending_card=card, options=options)
            text = call_model(spec, p["system"], p["user"], job)
            res, ch, problem = _read_chapter(text, outline, oc, pdir, narr.counters["beat"])
            if problem is None:
                ok = True
                break
            retry = _retry_text(problem)
            job.set_chapter(cid, message="retry: " + retry.splitlines()[0][:160])
        if not ok:
            target.keep_paste(text)
            job.set_chapter(cid, state="failed", message=retry.splitlines()[0][:200])
            raise JobError("validation", f"Chapter {cid} failed validation twice ({retry.splitlines()[0][:200]}). "
                                         "The chapters written so far were kept, and the last answer is in the paste box.")
        done_message = ""
        if over_budget(chapter_words(ch), outline, oc) and len(shortened) < MAX_CUTS and not job.cancel.is_set():
            res, ch, rec = _cut_once(job, pdir, spec, outline, oc, narr, brief, notes, wps, res, ch, attempt, card, options=options)
            shortened.append(rec)
            done_message = _cut_message(rec)
            job.result = result_of()
        # Finish the chapter against the document AS IT IS ON DISK NOW, under the lock every save takes: only this chapter is
        # replaced; whatever the owner saved to other chapters while the model ran is kept.
        with script_lock(pdir):
            if job.stopped:
                return
            cur = target.load() or Narration(project=pdir.name, title=brief["painting"]["title"], language="en")
            old = cur.chapter(cid)
            new_locks = [b.id for b in (old.beats if old else []) if b.locked and b.id not in start_locked]
            if new_locks:
                skipped.append({"chapter": cid, "beats": new_locks, "reason": "locked while the job ran"})
                job.set_chapter(cid, state="skipped", message="beats locked while the job ran: " + ", ".join(new_locks))
                narr = cur
                job.result = result_of(cur.rev())
                job.changed()
                continue
            beats = ch.beats
            taken = {b.id for c in cur.chapters if c.id != cid for b in c.beats}
            for b in beats:                     # ids the owner's edits used in the meantime are never reused
                if b.id in taken or not b.id:
                    b.id = cur.new_beat_id()
                taken.add(b.id)
            cur.counters["beat"] = max(cur.counters["beat"], res.narration.counters["beat"])
            new = NChapter(cid, oc.role, oc.title, oc.card, beats)
            order = {c.id: i for i, c in enumerate(outline.chapters)}
            stale = [c.id for c in cur.chapters if c.id not in order]
            cur.chapters = [c for c in cur.chapters if c.id != cid and c.id in order] + [new]
            cur.chapters.sort(key=lambda c: order.get(c.id, 10_000))
            for scid in stale:
                if scid not in removed:
                    removed.append(scid)
            cur.source = {"kind": "model", "model": spec["id"], "created_at": now_iso(), "outline_sha1": outline.rev()}
            cur.title = cur.title or brief["painting"]["title"]
            rev = target.save(cur, backup=first_save)
            if first_save and not chapters and getattr(target, "project", False):
                clear_versions(pdir)            # brief 7: a new full narration replaces the one an earlier two-version job judged; its alt and judge files go
            first_save = False
            target.clear_paste()
            narr = cur                          # the next chapter's prompt sees the owner's edits too
            written.append(cid)
        job.result = result_of(rev)
        job.set_chapter(cid, state="done", words=sum(len(b.text.split()) for b in new.beats), message=done_message)

    # worker saytwice: one repair round after all selected chapters are written.
    repairs = repetition_repairs(narr, brief, outline)
    for cid, note in _attribution_repairs(narr).items():
        repairs[cid] = (repairs[cid] + " " + note) if cid in repairs else note
    for problem in voice_issues(narr, outline):
        if problem.get('level', 'warning') != 'warning' or problem['code'] in ('too_many_things', 'beats_too_thin', 'i_without_view'):
            continue
        cid = problem.get("chapter")
        if not cid:
            continue
        repairs[cid] = repairs.get(cid, "") + " " + problem["message"]
    # Cold-open structural checks: core question, closing invitation, length, exact duplicate.
    cold = cold_open.find_cold_open(narr, outline)
    co = cold_open.inspect(cold, brief)
    if co.get("present"):
        history = earlier_lines.load_history(pdir) if co.get("bridge") else []
        for problem in _bridge_issues(co, history):
            if problem["code"] in ("cold_open_no_closing_question", "cold_open_bridge_missing", "cold_open_bridge_length", "bridge_repeats"):
                cid = problem["chapter"]
                repairs[cid] = repairs.get(cid, "") + " " + problem["message"]
    for problem in endcard.narration_issues(narr, outline, card):         # worker endcard: a close that rests on a paragraph the card rules out
        cid = problem["chapter"]
        repairs[cid] = repairs.get(cid, "") + " " + problem["message"]
    def repair_chapter(cid: str, retry_message: str, *, viewer: bool = False, context: bool = False,
                       slack: int | None = None, targeted: bool = False) -> str | None:
        nonlocal narr
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled")
        old = narr.chapter(cid)
        if old is None or any(b.locked for b in old.beats):
            return None
        before = narr.rev()
        oc = outline.chapter(cid)
        row = next((c for c in job.chapters if c["id"] == cid), None)
        if row is None:
            row = {"id": cid, "title": oc.title, "attempts": 0, "words": chapter_words(old), "message": ""}
            job.chapters.append(row)
        prior_message = row["message"]
        if context:
            reason = "để giải thích bối cảnh cho người xem hiện đại"
        elif viewer:
            reason = "theo nhận xét của người xem lần đầu"
        else:
            reason = "để tránh lặp"
        optional = viewer or context
        job.set_chapter(cid, state="retrying", message="viết lại " + reason,
                        attempts=row["attempts"] + int(optional))
        if viewer:
            if targeted:
                retry_message += (
                    "\n\nUse the supplied chapter as the original text. "
                    "Change only the sentences identified by the review and the minimum neighbouring wording needed for grammar or continuity. "
                    "Preserve every unaffected beat, its order, factual meaning, certainty, citations, and visual suggestions. "
                    "Do not regenerate the chapter from its outline. Do not replace deleted words elsewhere."
                )
            else:
                retry_message += (
                    "\n\nUse the supplied chapter as the original text. "
                    "Preserve any beats, factual meaning, certainty, citations, and visual suggestions that still work, "
                    "and do not replace deleted words elsewhere."
                )
            retry_message += "\n\nHere is the exact chapter to revise:\n\n" + render_chapter(old)
        else:
            retry_message += "\n\nHere is the chapter to revise:\n\n" + render_chapter(old)
        try:
            prompt = build_prompt("script", pdir, notes=notes, chapters=[cid], narration=narr, outline=outline,
                                  brief=brief, retry_message=retry_message, wps=wps, ending_card=card, options=options)
            text = call_model(spec, prompt["system"], prompt["user"], job)
            res, ch, problem = _read_chapter(text, outline, oc, pdir, narr.counters["beat"])
        except Exception as e:
            if job.cancel.is_set() or (isinstance(e, JobError) and e.kind == "cancelled"):
                raise
            if not optional and not isinstance(e, JobError):
                raise
            if viewer:
                log.warning("first-time viewer rewrite skipped for %s/%s (%s)", pdir.name, cid, getattr(e, "kind", type(e).__name__))
            elif context:
                log.warning("modern-audience context rewrite skipped for %s/%s (%s)", pdir.name, cid, getattr(e, "kind", type(e).__name__))
            job.set_chapter(cid, state="done", message="giữ bản trước: không viết lại được")
            return None
        if problem:
            job.set_chapter(cid, state="done", message="giữ bản trước: bản viết lại không hợp lệ")
            return None
        if viewer and targeted:
            known_facts = {f.id for f in outline.facts}
            new_facts = {fid for b in ch.beats for fid in b.facts}
            if new_facts - known_facts:
                job.set_chapter(cid, state="done", message=(prior_message + "; " if prior_message else "") + "giữ bản trước: bản viết lại thêm dữ kiện không có trong dàn ý")
                return None
            required_facts = {fid for b in old.beats for fid in b.facts} & set(oc.facts)
            if required_facts - new_facts:
                job.set_chapter(cid, state="done", message=(prior_message + "; " if prior_message else "") + "giữ bản trước: bản viết lại làm mất dữ kiện của chương")
                return None
        from .limits import CONTEXT_EXPLAIN_SLACK_WORDS, VIEWER_REWRITE_SLACK_WORDS
        if slack is None:
            slack_words = CONTEXT_EXPLAIN_SLACK_WORDS if context else (VIEWER_REWRITE_SLACK_WORDS if viewer else 0)
        else:
            slack_words = slack
        if over_budget(chapter_words(ch) - slack_words, outline, oc) and chapter_words(ch) > chapter_words(old) + slack_words:
            job.set_chapter(cid, state="done", message=(prior_message + "; " if prior_message else "") + "giữ bản trước: bản viết lại quá dài")
            return None
        with script_lock(pdir):
            if job.stopped:
                return None
            cur = target.load()
            if cur is None or cur.rev() != before:
                narr = cur or narr
                job.set_chapter(cid, state="done", message="giữ bản đã thay đổi trong lúc viết lại")
                return None
            taken = {b.id for c in cur.chapters if c.id != cid for b in c.beats}
            for b in ch.beats:
                if not b.id or b.id in taken:
                    b.id = cur.new_beat_id()
                taken.add(b.id)
            cur.counters["beat"] = max(cur.counters["beat"], res.narration.counters["beat"])
            cur.chapters = [NChapter(cid, oc.role, oc.title, oc.card, ch.beats) if c.id == cid else c for c in cur.chapters]
            rev = target.save(cur, backup=False)
            narr = cur
        job.set_chapter(cid, state="done", words=chapter_words(ch),
                        message=(prior_message + "; " if prior_message else "") + "đã viết lại " + reason)
        return rev

    for cid in [c.id for c in outline.chapters if c.id in repairs and c.id in want]:
        if (rev := repair_chapter(cid, repairs[cid])) is not None:
            repaired.append(cid)
            job.result = result_of(rev)

    def complete(n: Narration) -> bool:
        return bool(outline.chapters) and all(
            (c := n.chapter(oc.id)) is not None and any(b.text.strip() for b in c.beats) for oc in outline.chapters
        )

    if job.stopped or not complete(narr):
        return

    from .limits import CONTEXT_EXPLAIN_SLACK_WORDS
    context_record = _check_modern_context(job, pdir, context_spec or spec, narr, outline)
    if "answer" in context_record:
        ctx_plan = context_check.build_rewrite_note(context_record["answer"], narr, outline)
        if ctx_plan is not None and not job.stopped and narr.rev() == context_record["rev"]:
            ctx_cid, ctx_note = ctx_plan
            pre_ctx_keys = _chapter_issue_keys(narr, brief, outline, ctx_cid)
            try:
                rev = repair_chapter(ctx_cid, ctx_note, context=True, slack=CONTEXT_EXPLAIN_SLACK_WORDS)
            except (DocumentCorrupt, OSError, JobError) as e:
                if job.stopped:
                    raise
                log.warning("modern-audience context rewrite skipped for %s/%s (%s)", pdir.name, ctx_cid, getattr(e, "kind", type(e).__name__))
                job.set_chapter(ctx_cid, state="done", message="giữ bản trước: không lưu được bản làm rõ bối cảnh")
                rev = None
            if rev is not None:
                context_record["rewritten"] = ctx_cid
                context_record["rev_after"] = rev
                context_summary = {"needed": True, "concept": context_record["answer"]["concept"], "chapter": ctx_cid, "rewritten": True}
                job.result = result_of(rev)
                if not job.stopped and narr.rev() == rev:
                    new_ctx_keys = _chapter_issue_keys(narr, brief, outline, ctx_cid) - pre_ctx_keys
                    if new_ctx_keys:
                        post_ctx_repairs = repetition_repairs(narr, brief, outline)
                        for cid, note in _attribution_repairs(narr).items():
                            post_ctx_repairs[cid] = (post_ctx_repairs[cid] + " " + note) if cid in post_ctx_repairs else note
                        if ctx_cid in post_ctx_repairs:
                            if (rev2 := repair_chapter(ctx_cid, post_ctx_repairs[ctx_cid], slack=0)) is not None:
                                context_record["rev_after"] = rev2
                                if ctx_cid not in repaired:
                                    repaired.append(ctx_cid)
                                job.result = result_of(rev2)
            else:
                context_summary = {"needed": True, "concept": context_record["answer"]["concept"], "chapter": ctx_cid, "rewritten": False}
        else:
            context_summary = {"needed": bool(context_record["answer"].get("needed")), "rewritten": False}
            if context_record["answer"].get("reason"):
                context_summary["reason"] = context_record["answer"]["reason"]
    else:
        context_summary = {"skipped": True}
    with script_lock(pdir):
        if job.stopped:
            return
        try:
            expected_rev = context_record.get("rev_after", context_record["rev"])
            if hasattr(target, "write_context_check") and target.disk_rev() == expected_rev:
                target.write_context_check(context_record)
        except (DocumentCorrupt, OSError) as e:
            log.warning("could not save modern-audience context check for %s (%s)", pdir.name, type(e).__name__)
    job.result = result_of(narr.rev())

    if job.stopped or not complete(narr):
        return
    review = _read_as_viewer(job, pdir, spec, narr)
    if "answer" in review:
        targets = reader.rewrite_notes(review["answer"], narr, outline)
        reviewed_rev = review["rev"]
        # The limit is one request per chapter: rewrite_notes already merges its findings.
        for cid, message in targets.items():
            if job.stopped or narr.rev() != reviewed_rev:
                break
            targeted = reader.is_targeted_rewrite(review["answer"], narr, outline, cid)
            try:
                rev = repair_chapter(cid, message, viewer=True, targeted=targeted)
            except (DocumentCorrupt, OSError, JobError) as e:
                if job.stopped:
                    raise
                log.warning("first-time viewer rewrite skipped for %s/%s (%s)", pdir.name, cid, getattr(e, "kind", type(e).__name__))
                job.set_chapter(cid, state="done", message="giữ bản trước: không lưu được bản viết lại")
                break
            if rev is not None:
                reviewed_rev = rev
                reader_repaired.append(cid)
                job.result = result_of(rev)
        if reader_repaired and not job.stopped and narr.rev() == reviewed_rev:
            post_repairs = repetition_repairs(narr, brief, outline)
            for cid, note in _attribution_repairs(narr).items():
                post_repairs[cid] = (post_repairs[cid] + " " + note) if cid in post_repairs else note
            post_targets = [cid for cid in reader_repaired if cid in post_repairs and cid in want]
            post_targets += [c.id for c in outline.chapters if c.id in post_repairs and c.id in want and c.id not in post_targets]
            for cid in post_targets:
                if job.stopped or narr.rev() != reviewed_rev:
                    break
                if (rev := repair_chapter(cid, post_repairs[cid])) is not None:
                    reviewed_rev = rev
                    if cid not in repaired:
                        repaired.append(cid)
                    job.result = result_of(rev)
        if reader_repaired and not job.stopped and narr.rev() == reviewed_rev and complete(narr):
            review = _read_as_viewer(job, pdir, spec, narr)
            review["rewritten"] = reader_repaired

    with script_lock(pdir):
        if job.stopped:
            return
        try:
            if target.disk_rev() != review["rev"]:
                return
            target.write_review(review)
        except (DocumentCorrupt, OSError) as e:
            log.warning("could not save first-time viewer check for %s (%s)", pdir.name, type(e).__name__)
            review = {"rev": review["rev"], "skipped": True}
        narr.reader_review = review
    job.result = {**result_of(review["rev"]), "issues": reader.review_issues(narr)}
    if "answer" in narr.reader_review:
        job.result["reader"] = narr.reader_review["answer"]
    return narr
