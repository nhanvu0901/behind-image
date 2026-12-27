"""Two narrations per run and a judge that picks one of them (brief 7).

With the project's option `narration_versions` set to 2 (`bti.agents.narration_versions`), a full `narration.generate` writes two whole
narrations from the same approved outline, one after the other in ONE job, each through the whole path of `generate.run_narration` (write,
repetition repair, first-time viewer read and its repairs, validation). A judge model then picks ONE whole narration; nothing is ever
mixed between the two.

    first     the version written first. It goes through the project's store exactly as a single narration does today.
    second    the version written second, from the same outline and notes, starting from the document as it was BEFORE the first
              one (so both get the same prompts). It is written in memory (`MemoryTarget`) and never touches narration.json unless it wins.
              It can use a separate writer. The primary writer takes over if that writer is unavailable.
    A / B     the names the judge sees. They are given at random (`assign_labels`), the writing order is not told, and the mapping is
              recorded in the job's result and in narration_judge.json.

The rules that stand around the judge, in code:
    * a version with an error-level validation issue loses to one without: the judge is not asked;
    * both have errors: the one with fewer wins, and the judge is still asked (its answer is recorded, it does not decide);
      the same number of errors, or none on either side: the judge decides;
    * the judge fails, times out or gives no valid pick: the FIRST version stays when the error counts tie, the narration gets the warning `judge_failed`,
      and the job is done. The judge never blocks a narration;
    * the second version fails to write: the first stays, warning `second_version_failed`, no judge call;
    * the owner changed or approved the first version while the second was written and judged: the owner's document stays, the second
      becomes the kept alternative, warning `judge_pick_not_stored`.

Stored beside narration.json (names in `store`): narration_alt.json (the version that was not picked, same schema), its viewer read
narration_alt.reader.json, and narration_judge.json (this module's record). A later full narration.generate or a full paste removes them;
writing single chapters again keeps them. `earlier_lines.py` reads `*/script/narration.json` only, so the alternative never counts as
a video's lines.

The judge's instructions are prompts/narration_judge.md, loaded by name. This module only builds the material the judge reads (the
outline's question and chapters, both narrations as plain text, each one's numbers) and checks the answer. While that file is still its
placeholder (`TODO`), no judge call is made and the outcome is `judge_failed`.
"""
from __future__ import annotations

import copy
import logging
import random
from pathlib import Path

from . import endcard, generate, reader, validate
from .brief import build_brief
from .prompting import PromptError, _fill, _read, render_written, fill_kind_blocks, outline_kind_lines
from .runner import Job, JobError
from .measures import EAR_COUNTS
from .stats import WPS_DEFAULT, narration_stats
from .store import (NARRATION_ALT_FILE, NARRATION_ALT_READER_FILE, NARRATION_CONTEXT_FILE, NARRATION_JUDGE_FILE, NARRATION_READER_FILE, DocumentCorrupt, Narration, Outline,
                    load_narration, load_outline, now_iso, read_object, save_narration, script_dir, script_lock, write_json_atomic)

log = logging.getLogger(__name__)

SCHEMA = "bti.narration_judge/1"
ROLE = "narration_judge"                      # the judge's role and agent step (bti/settings.py, config/agent_choices.json)
PROMPT_FILE = "narration_judge.md"
PLACEHOLDER = "TODO"                          # the prompt file as this brief leaves it: the main agent writes the instructions
SYSTEM = "Follow the instructions in the user message exactly. Answer with one JSON object and nothing else."
MATERIAL_KEYS = ("OUTLINE", "NARRATION_A", "NARRATION_B", "NUMBERS_A", "NUMBERS_B")
SPAN_FIRST, SPAN_SECOND, SPAN_JUDGE = (0.0, 0.45), (0.45, 0.9), (0.9, 0.9)
ORDER = ("first", "second")
WARNING_CODES = ("judge_failed", "second_version_failed", "judge_pick_not_stored", "second_writer_unavailable")
MAX_REASONS, MAX_REASON_CHARS = 8, 400


class JudgeFailed(Exception):
    """The judge gave nothing usable (`why` is the sentence the warning carries)."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


# ------------------------------------------------------------------------------------------------ the second version's document
class MemoryTarget:
    """The document of the second version while it is written: the same calls `generate.ProjectTarget` answers, kept in memory."""

    project = False

    def __init__(self, start: Narration):
        self._doc = copy.deepcopy(start.to_dict())
        self.review: dict | None = None
        self.context_check: dict | None = None
        self.last_text = ""                   # the answer that failed twice, when one did (the project's paste box is not touched)

    def load(self) -> Narration:
        n = Narration.from_dict(copy.deepcopy(self._doc))
        n.reader_review = copy.deepcopy(self.review)
        return n

    def save(self, n: Narration, *, backup: bool = True) -> str:
        rev = n.rev()
        if n.approval.get("sha1") != rev:      # the store's rule: an approval stands only for the revision it was given to
            n.approval = {"approved": False, "sha1": None, "approved_at": None}
        self._doc = copy.deepcopy(n.to_dict())
        return rev

    def disk_rev(self) -> str:
        return Narration.from_dict(copy.deepcopy(self._doc)).rev()

    def write_review(self, review: dict) -> None:
        self.review = copy.deepcopy(review)

    def write_context_check(self, record: dict) -> None:
        self.context_check = copy.deepcopy(record)

    def keep_paste(self, text: str) -> None:
        self.last_text = text

    def clear_paste(self) -> None:
        self.last_text = ""


class _Side:
    """The job as the second version's pass sees it: the same cancel flag, chapter rows and progress, and a `result` of its own (the
    job's own result keeps describing what is in the project's store)."""

    def __init__(self, job: Job):
        object.__setattr__(self, "_job", job)
        object.__setattr__(self, "result", {})

    def __getattr__(self, name):
        return getattr(self._job, name)

    def __setattr__(self, name, value):
        if name == "result":
            object.__setattr__(self, name, value)
        else:
            setattr(self._job, name, value)


# ------------------------------------------------------------------------------------------------ what the judge reads
def assign_labels() -> dict:
    """{"A": "first" | "second", "B": the other}, at random: the judge has no position habit to lean on."""
    first = random.choice(("A", "B"))
    return {first: "first", ("B" if first == "A" else "A"): "second"}


def numbers(n: Narration, outline: Outline | None, *, wps: float = WPS_DEFAULT, brief: dict | None = None, card: dict | None = None,
            pdir: Path | None = None) -> dict:
    """The numbers the code already computes for one version: words, softeners per 1,000 words, the sentence-length shares (stats.py) and
    the validation issues with level and code (validate.py)."""
    settings = brief or {}
    st = narration_stats(n, outline, wps, painter=(settings.get("painting") or {}).get("artist", ""))
    issues = validate.validate_narration(n, outline, wps=wps, brief=brief, card=card, project_dir=pdir, stats=st)
    slim = [{k: i[k] for k in ("level", "code", "chapter", "beat") if i.get(k)} for i in issues]
    return {"words": st["words"], "target_words": st["target_words"], "minutes": st["minutes"], "softeners_per_1000": st["softeners_per_1000"],
            "sentence_profile": st["sentence_profile"], "ear": {key: st["ear"][key] for key in EAR_COUNTS},
            "show_ear": True, "issues": slim,
            "errors": sum(1 for i in issues if i.get("level") == "error"), "warnings": sum(1 for i in issues if i.get("level") == "warning")}


def render_outline_for_judge(o: Outline, *, case: bool = False) -> str:
    """The outline as the judge gets it: the video's question and the chapters with their purposes."""
    lines = [f"QUESTION: {o.thesis}"]
    if case and (metadata := outline_kind_lines(o)):
        lines += ["", *metadata]
    lines += ["", "CHAPTERS"]
    lines += [f"{c.id} {c.title} ({c.role}, {c.word_budget} words): {c.purpose}" for c in o.chapters]
    return "\n".join(lines)


def render_plain(n: Narration) -> str:
    """A narration as plain text: each chapter's title, then its lines."""
    return render_written(n, [c.id for c in n.chapters])


def render_numbers(num: dict) -> str:
    profile = num.get("sentence_profile") or {}
    lines = [f"words: {num['words']}" + (f" (the outline budgets {num['target_words']})" if num.get("target_words") else ""),
             f"softeners per 1,000 words: {num['softeners_per_1000']}"]
    if num.get("show_ear"):
        lines.append("listening counts: " + ", ".join(f"{key.replace('_', ' ')} {num['ear'][key]}" for key in EAR_COUNTS))
    if profile:
        lines.append("sentence lengths: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in profile.items()))
    issues = num.get("issues") or []
    if not issues:
        lines.append("validation issues: none")
    else:
        lines.append(f"validation issues ({num['errors']} error, {num['warnings']} warning):")
        counts: dict[tuple[str, str], int] = {}
        for i in issues:
            key = (i["level"], i["code"])
            counts[key] = counts.get(key, 0) + 1
        lines += [f"- {level} {code}" + (f" x{k}" if k > 1 else "") for (level, code), k in counts.items()]
    return "\n".join(lines)


def judge_prompt(outline: Outline, plain: dict, nums: dict, *, root: Path | None = None, brief: dict | None = None) -> dict:
    """-> {"system", "user"}. `plain` and `nums` are keyed by the judge's labels "A" and "B". The instructions are prompts/narration_judge.md;
    a template may place the material itself ({{OUTLINE}}, {{NARRATION_A}}, {{NARRATION_B}}, {{NUMBERS_A}}, {{NUMBERS_B}}); when it names
    none of them the material follows the instructions. JudgeFailed while the file is missing, empty or still its placeholder."""
    try:
        template = _read(PROMPT_FILE, root)
    except (PromptError, OSError) as e:
        raise JudgeFailed("the judge's instructions cannot be read (prompts/%s): %s" % (PROMPT_FILE, e)) from e
    if not template or template.lstrip().startswith(PLACEHOLDER):
        raise JudgeFailed("the judge's instructions are not written yet (prompts/%s is still its placeholder)" % PROMPT_FILE)
    template = fill_kind_blocks(template, brief or {}, root)
    values = {"OUTLINE": render_outline_for_judge(outline, case=(brief or {}).get("kind") == "case"), "NARRATION_A": plain["A"], "NARRATION_B": plain["B"],
              "NUMBERS_A": render_numbers(nums["A"]), "NUMBERS_B": render_numbers(nums["B"])}
    if any("{{%s}}" % k in template for k in MATERIAL_KEYS):
        user = _fill(template, values)
    else:
        user = "\n\n".join([template, "THE OUTLINE\n" + values["OUTLINE"],
                            "NARRATION A\n" + values["NARRATION_A"], "NUMBERS OF NARRATION A\n" + values["NUMBERS_A"],
                            "NARRATION B\n" + values["NARRATION_B"], "NUMBERS OF NARRATION B\n" + values["NUMBERS_B"]])
    return {"system": SYSTEM, "user": user.strip() + "\n"}


def _strings(value) -> list[str]:
    items = value if isinstance(value, list) else ([value] if isinstance(value, str) else [])
    return [s.strip()[:MAX_REASON_CHARS] for s in items if isinstance(s, str) and s.strip()][:MAX_REASONS]


def parse_pick(text: str) -> dict:
    """The judge's answer, read with the tolerant JSON reader of the viewer-read step -> {"pick": "A" | "B", "reasons", "weak_points_of_pick"}.
    ValueError when there is no object or no valid pick."""
    data = reader.first_object(text)
    if not isinstance(data, dict):
        raise ValueError("the judge's answer is not a JSON object")
    pick = data.get("pick")
    if pick not in ("A", "B"):
        raise ValueError("the judge's answer has no pick of A or B")
    return {"pick": pick, "reasons": _strings(data.get("reasons")), "weak_points_of_pick": _strings(data.get("weak_points_of_pick"))}


def ask_judge(job: Job, judge: dict | None, outline: Outline, docs: dict, nums: dict, labels: dict, *, root: Path | None = None, brief: dict | None = None) -> dict:
    """One judge call -> `parse_pick`'s answer. `judge` is {"spec": the model's spec or None, "problem": why it cannot run}.
    JudgeFailed for anything that gives no valid pick (a cancelled job stays cancelled)."""
    spec = (judge or {}).get("spec")
    if spec is None:
        raise JudgeFailed((judge or {}).get("problem") or "the judge's agent cannot run on this machine")
    prompt = judge_prompt(outline, {label: render_plain(docs[which]) for label, which in labels.items()},
                          {label: nums[which] for label, which in labels.items()}, root=root, brief=brief)
    try:
        text = generate.call_model(spec, prompt["system"], prompt["user"], job)
    except JobError as e:
        if e.kind == "cancelled" or job.cancel.is_set():
            raise
        raise JudgeFailed("the judge call failed (%s)" % e.kind) from e
    except Exception as e:      # noqa: BLE001 - the judge never blocks a narration
        if job.cancel.is_set():
            raise JobError("cancelled", "cancelled") from e
        raise JudgeFailed("the judge call failed (%s)" % type(e).__name__) from e
    try:
        return parse_pick(text)
    except ValueError as e:
        raise JudgeFailed(str(e)) from e


# ------------------------------------------------------------------------------------------------ the job
def _warning(code: str, message: str) -> dict:
    return validate.issue("warning", code, message)


def _writer_warning(problem: str) -> dict:
    return _warning("second_writer_unavailable", f"The second writer was unavailable ({problem[:300]}). The primary writer took over the second draft.")


def _error_codes(num: dict) -> str:
    return ", ".join(sorted({i["code"] for i in num["issues"] if i["level"] == "error"}))


def decide(job: Job, judge: dict | None, outline: Outline, docs: dict, nums: dict, labels: dict, *, root: Path | None = None, brief: dict | None = None) -> dict:
    """Which version wins, by the rules at the top of this module -> {"picked", "picked_by", "reasons", "weak_points_of_pick", "judge", "warnings"}.
    `picked` is in writing order ("first" | "second"); `judge` is the judge's own answer when it was asked ({"pick", "picked", "reasons",
    "weak_points_of_pick"}), {"failed": why} when it gave nothing usable, None when it was not asked."""
    e1, e2 = nums["first"]["errors"], nums["second"]["errors"]
    if (e1 == 0) != (e2 == 0):
        picked = "first" if e1 == 0 else "second"
        other = "second" if picked == "first" else "first"
        return {"picked": picked, "picked_by": "errors", "judge": None, "weak_points_of_pick": [], "warnings": [],
                "reasons": ["Chosen by rule, without the judge: the other version has %d error-level issue(s) (%s) and this one has none."
                            % (nums[other]["errors"], _error_codes(nums[other]))]}
    back = {which: label for label, which in labels.items()}
    warnings: list[dict] = []
    try:
        answer = ask_judge(job, judge, outline, docs, nums, labels, root=root, brief=brief)
        said = {**answer, "picked": labels[answer["pick"]]}
    except JudgeFailed as e:
        log.warning("narration judge gave no pick for %s (%s)", job.pid, e.why)
        said = {"failed": e.why}
        kept = "The version with fewer error-level issues was chosen" if e1 != e2 else "The version written first was chosen"
        warnings.append(_warning("judge_failed", f"Two versions of the narration were written, but the judge gave no pick ({e.why}). "
                                                 f"{kept}. The alternative is available at GET .../narration/alt."))
    if e1 != e2:
        picked = "first" if e1 < e2 else "second"
        agrees = said.get("picked") == picked
        return {"picked": picked, "picked_by": "fewer_errors", "judge": said, "warnings": warnings,
                "weak_points_of_pick": said.get("weak_points_of_pick", []) if agrees else [],
                "reasons": ["Chosen by rule: both versions have error-level issues, this one has fewer (%d against %d)." % (min(e1, e2), max(e1, e2))]
                           + (said.get("reasons", []) if agrees else [])}
    if "failed" in said:
        return {"picked": "first", "picked_by": "judge_failed", "judge": said, "reasons": [], "weak_points_of_pick": [], "warnings": warnings}
    return {"picked": said["picked"], "picked_by": "judge", "judge": said, "reasons": said["reasons"],
            "weak_points_of_pick": said["weak_points_of_pick"], "warnings": warnings, "label": back[said["picked"]]}


def _write_record(pdir: Path, record: dict) -> None:
    try:
        write_json_atomic(script_dir(pdir) / NARRATION_JUDGE_FILE, record)
    except (DocumentCorrupt, OSError) as e:
        log.warning("could not save the judge's record for %s (%s)", pdir.name, type(e).__name__)


def _resolve_context_spec(pdir: Path) -> dict | None:
    """Resolve `script.context_check` when enabled on this machine; None lets `run_narration` fall back to `spec`."""
    from bti import agents as agents_mod
    from . import models as models_mod
    try:
        res = agents_mod.model_for_project(pdir, "script.context_check")
        spec = models_mod.resolve(res.model)
        if spec is not None and models_mod.public(spec)["enabled"]:
            return spec
    except Exception:      # noqa: BLE001
        pass
    return None


def run_two(job: Job, pdir: Path, spec: dict, judge: dict | None, notes: str = "", *, wps: float = WPS_DEFAULT, base_locked=generate._UNSET,
            library_root: Path | None = None, prompt_root: Path | None = None, outline: Outline | None = None,
            second_spec: dict | None = None, second_writer_problem: str | None = None,
            context_spec: dict | None = None) -> None:
    """The body of a full narration.generate when the project asks for two versions. `judge`: {"spec", "agent", "problem"} of the judge's
    model as the route resolved it (`spec` None when its agent cannot run: the versions are still written, the rules decide what they can)."""
    before = load_narration(pdir)             # the document both versions start from
    if outline is None:
        outline = load_outline(pdir)
    if context_spec is None:
        context_spec = _resolve_context_spec(pdir)
    brief = build_brief(pdir, library_root=library_root)
    job.span, job.message = SPAN_FIRST, "Bản 1/2: đang viết"
    first = generate.run_narration(job, pdir, spec, None, notes, wps=wps, base_locked=base_locked,
                                   outline=outline, brief=brief, context_spec=context_spec)
    first_result = dict(job.result)
    if job.stopped:
        return
    if first is None or first_result["skipped"]:
        job.span = None
        job.result = {**first_result, "versions": 1, "second_version": "not written: the first version is not complete"}
        return
    rev_first = first.rev()
    second_spec = second_spec or spec
    writer_warnings = [_writer_warning(second_writer_problem)] if second_writer_problem else []
    writers = {"first": spec["id"], "second": second_spec["id"]}
    judge_agent = (judge or {}).get("agent")
    judge_model = ((judge or {}).get("spec") or {}).get("id") or (judge_agent or {}).get("model")

    def record(**kw) -> dict:
        return {"schema": SCHEMA, "at": now_iso(), "outline_rev": outline.rev() if outline else None, "writer_model": spec.get("id"),
                "writers": writers, "judge_model": judge_model, "judge_agent": judge_agent, **kw}

    # ---- the second version starts from the same document, with fresh beat IDs
    start = before or Narration(project=pdir.name, title=first.title, language="en")
    start.counters["beat"] = max(start.counters["beat"], first.counters["beat"])

    def write_second(writer: dict):
        target, side = MemoryTarget(start), _Side(job)
        narration = generate.run_narration(side, pdir, writer, None, notes, wps=wps, base_locked=base_locked,
                                           target=target, outline=outline, brief=brief, context_spec=context_spec)
        return narration, target, side.result

    job.span, job.message = SPAN_SECOND, "Bản 2/2: đang viết"
    second, why = None, ""
    try:
        try:
            second, target, second_result = write_second(second_spec)
        except JobError as e:
            if job.stopped or second_spec["id"] == spec["id"] or e.kind not in {"auth", "config", "real_models_off"}:
                raise
            writer_warnings.append(_writer_warning(f"{second_spec['id']}: {e.message}"))
            writers["second"] = spec["id"]
            second, target, second_result = write_second(spec)
        if job.stopped:
            return
        if second is None or second_result["skipped"]:
            second = None
            why = "the second version is not complete"
    except JobError as e:
        if e.kind == "cancelled" or job.stopped:
            raise
        why = "%s: %s" % (e.kind, e.message)
    except Exception as e:      # noqa: BLE001 - the first version is whole and stored: the second one never takes it away
        if job.stopped:
            raise JobError("cancelled", "cancelled") from e
        log.warning("second narration version failed for %s (%s)", pdir.name, type(e).__name__)
        why = type(e).__name__
    if second is None:
        warnings = [*writer_warnings, _warning("second_version_failed", "The second version of the narration could not be written (%s). The first version was kept; no judge was asked." % why[:300])]
        with script_lock(pdir):
            if job.stopped:
                return
            _write_record(pdir, record(picked="first", picked_by="second_version_failed", pick=None, labels=None, reasons=[], weak_points_of_pick=[],
                                       judge=None, winner_rev=rev_first, alt_rev=None, numbers=None, issues=warnings))
        job.span, job.message = None, ""
        job.result = {**first_result, "versions": 2, "picked": "first", "picked_by": "second_version_failed", "judge_reasons": [],
                      "writers": writers, "issues": [*first_result.get("issues", []), *warnings]}
        return

    # ---- the numbers, the rules, the judge
    job.span, job.message = SPAN_JUDGE, "Đang chấm chọn giữa hai bản"
    job.changed()
    card = endcard.current(pdir, brief)
    docs = {"first": first, "second": second}
    nums = {which: numbers(doc, outline, wps=wps, brief=brief, card=card, pdir=pdir) for which, doc in docs.items()}
    labels = assign_labels()
    verdict = decide(job, judge, outline, docs, nums, labels, root=prompt_root, brief=brief)
    if job.stopped:
        return
    picked, warnings = verdict["picked"], [*writer_warnings, *verdict["warnings"]]

    # ---- the winner through the project's store, the other one beside it
    with script_lock(pdir):
        if job.stopped:
            return
        stored, rev = "first", rev_first
        if picked == "second":
            cur = load_narration(pdir)
            if cur is None or cur.rev() != rev_first or cur.approval.get("approved"):
                warnings.append(_warning("judge_pick_not_stored", "The second version of the narration was picked, but the narration was changed or approved while "
                                                                  "it was being written and judged: your document was kept, and the picked version is the one kept "
                                                                  "beside it (GET .../narration/alt)."))
                rev = cur.rev() if cur is not None else rev_first
            else:
                rev = save_narration(pdir, second, base_rev=rev_first, backup=False)
                try:
                    if target.review is not None:
                        write_json_atomic(script_dir(pdir) / NARRATION_READER_FILE, target.review)
                    if target.context_check is not None:
                        write_json_atomic(script_dir(pdir) / NARRATION_CONTEXT_FILE, target.context_check)
                except (DocumentCorrupt, OSError) as e:
                    log.warning("could not save first-time viewer check for %s (%s)", pdir.name, type(e).__name__)
                stored = "second"
        loser, loser_review = (first, first.reader_review) if stored == "second" else (second, target.review)
        try:
            write_json_atomic(script_dir(pdir) / NARRATION_ALT_FILE, loser.to_dict())
            alt_reader = script_dir(pdir) / NARRATION_ALT_READER_FILE
            if loser_review is not None:
                write_json_atomic(alt_reader, loser_review)
            else:
                alt_reader.unlink(missing_ok=True)
            alt_rev = loser.rev()
        except (DocumentCorrupt, OSError) as e:
            log.warning("could not save the alternative narration for %s (%s)", pdir.name, type(e).__name__)
            alt_rev = None
        back = {which: label for label, which in labels.items()}
        _write_record(pdir, record(picked=stored, picked_by=verdict["picked_by"] if stored == picked else "owner_edit", pick=back[picked], labels=labels,
                                   reasons=verdict["reasons"], weak_points_of_pick=verdict["weak_points_of_pick"], judge=verdict["judge"],
                                   winner_rev=rev, alt_rev=alt_rev, numbers={back[which]: {**nums[which], "written": which} for which in ORDER},
                                   issues=warnings))
    winner_result = second_result if stored == "second" else first_result
    judge_said = verdict["judge"] or {}
    job.span, job.message = None, ""
    job.result = {**winner_result, "rev": rev, "versions": 2, "picked": stored, "picked_by": verdict["picked_by"] if stored == picked else "owner_edit",
                  "labels": labels, "writers": writers, "judge_reasons": judge_said.get("reasons", []), "pick_reasons": verdict["reasons"],
                  "weak_points_of_pick": verdict["weak_points_of_pick"], "alt_rev": alt_rev,
                  "issues": [*winner_result.get("issues", []), *warnings]}


# ------------------------------------------------------------------------------------------------ reading what a job left
def load_record(pdir: Path) -> dict | None:
    """narration_judge.json, or None when there is none or it cannot be read (it is information: it never breaks a page)."""
    try:
        rec = read_object(script_dir(pdir) / NARRATION_JUDGE_FILE, "narration judge")
    except DocumentCorrupt:
        return None
    return rec if isinstance(rec, dict) and rec.get("schema") == SCHEMA else None


def stored_issues(pdir: Path) -> list[dict]:
    """The warnings a two-version job left on the narration."""
    rec = load_record(pdir)
    out = []
    for i in (rec or {}).get("issues") or []:
        if isinstance(i, dict) and i.get("code") in WARNING_CODES and isinstance(i.get("message"), str):
            out.append(_warning(i["code"], i["message"]))
    return out


def load_alt(pdir: Path) -> Narration | None:
    """The version that was not picked (None when there is none). DocumentCorrupt when the file cannot be read."""
    d = read_object(script_dir(pdir) / NARRATION_ALT_FILE, "script")
    if d is None:
        return None
    n = Narration.from_dict(d)
    try:
        n.reader_review = read_object(script_dir(pdir) / NARRATION_ALT_READER_FILE, "script")
    except DocumentCorrupt:
        pass
    return n


def summary(pdir: Path, rev: str | None = None) -> dict | None:
    """The `versions` field of GET .../narration: None when no two-version job made this narration, else
    {judged, picked, picked_by, pick_reasons, weak_points_of_pick, alt_rev, labels, judge_model, writers, at, current}.
    `judged`: two versions were compared and one was picked (false when the second version could not be written).
    `current`: the narration is still the revision the job stored."""
    rec = load_record(pdir)
    if rec is None:
        return None
    strings = lambda v: [s for s in v if isinstance(s, str)] if isinstance(v, list) else []      # noqa: E731
    return {"judged": rec.get("picked_by") != "second_version_failed" and rec.get("alt_rev") is not None,
            "picked": rec.get("picked"), "picked_by": rec.get("picked_by"), "pick_reasons": strings(rec.get("reasons")),
            "weak_points_of_pick": strings(rec.get("weak_points_of_pick")), "alt_rev": rec.get("alt_rev"), "labels": rec.get("labels"),
            "judge_model": rec.get("judge_model"), "writers": rec.get("writers"), "at": rec.get("at"),
            "current": rev is not None and rec.get("winner_rev") == rev}
