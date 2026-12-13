"""The agent run with Codex (`codex`, OpenAI's command line agent): an unattended agent in a workspace of copies (brief 4.5, part A).

    codex exec -m <model> -c model_reasoning_effort=<effort> -c web_search=disabled --sandbox workspace-write
          --skip-git-repo-check --cd <workspace> --json "Read TASK.md in this folder and do the task."
    working directory = the workspace; standard input is closed; the task prompt is the message.
    standard output is a stream of JSON events, one per line: `thread.started` (with `thread_id`), `turn.started`, `item.started` /
    `item.completed` (an `agent_message`, a `command_execution`, a `file_change`, ...), then `turn.completed` or `turn.failed` / `error`.

Same contract as `agy.run` and the Claude Code runner (`run(...)`, the `AgyResult`, the guard that lists the project before and after,
one agent run at a time, a time limit that kills the whole process tree, cancel, the transcript file, every line in the job log) with
these differences, all deliberate:

  * CONFINEMENT IS WEAKER than the Claude Code runner's. `--sandbox workspace-write` lets the agent write anywhere inside the work
    folder (not only `out/`) and run any command there, with the network off; it can still READ files outside the folder. There are
    no per-command permission rules to pass, so `allow` is accepted and ignored (`SUPPORTS_ALLOW` is False). What holds a run to its
    task is: the work folder is a folder of copies, the results are read only from `out/` by the caller, the check command decides
    whether they are accepted, and the guard marks a run `tampered` when the project folder changed. Whether the sandbox is enforced
    on native Windows has to be seen on the server before the choice is switched on (it is in the report of the brief);
  * Codex's own web search is switched OFF (`-c web_search=disabled`; its default is a cached search). A `web_search` item in the
    stream therefore means the switch did not hold: the run is stopped and reported as `codex_error`, never used;
  * one `codex exec` is ONE turn: the program ends after it. A repair message is a second program that continues the same session,
    `codex exec <the same options> resume <thread_id> -` with the message on standard input. When that program ends without having
    started a turn (a build whose `resume` takes other options), the repair is sent once more as a NEW session whose message is the
    task prompt plus the repair text: the files of the first turn are still in the folder, so nothing is lost but the agent's memory;
  * `conversation_id` is accepted and ignored and the result's `conversation_id` stays None (the session id is used only inside one
    run, for the repair turn; a later job rebuilds the context from the thread, as for any run without a conversation);
  * `--json` is added to the command of the brief: without it there is no step count, no last action and no failure text.

Assumed from the Codex documentation and NOT verified against the real program (it is not installed where this was written): the
options above, the event names, `resume <thread_id> -` reading the message from standard input. tests/draft/test_codex_runner.py runs
all of it against a fake `codex` (tests/script/fake_codex.py).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from bti.proc import kill_tree
from bti.script.providers import ProviderError, codex as cx

from ..inputs import DraftError
from . import agy
from .agy import AgyResult, DefaultRunner, _cancel_fn
from .claudecode import _compact

PROMPT = agy.PROMPT
SANDBOX = "workspace-write"
SUPPORTS_ALLOW = False     # no per-command permission rules: `allow` is ignored (see the module text)
# What each item of the stream is called for the owner (the vocabulary of the other runners, so the progress line reads the same).
STEP_NAMES = {"command_execution": "run_command", "file_change": "write_to_file", "mcp_tool_call": "tool_call", "web_search": "search_web"}
CODES = {"auth": "codex_auth", "rate_limit": "codex_rate_limit", "config": "codex_model", "timeout": "codex_timeout"}
MESSAGES = {"codex_auth": "Codex is not signed in", "codex_rate_limit": "the Codex plan's usage limit is reached",
            "codex_model": "Codex does not know this model", "codex_timeout": "Codex did not answer in time"}


def find_codex() -> str | None:
    return cx.find_codex()


def clean_env(python: str | None = None) -> dict:
    """The environment of the script provider plus BTI_PYTHON (the Python of the helper commands) and UTF-8 for them."""
    env = cx.clean_env(python)
    env["PYTHONUTF8"] = "1"
    return env


def build_command(codex: str, model_id: str | None = None, ws_root: Path | str = ".", *, message: str | None = PROMPT,
                  resume: str | None = None) -> list[str]:
    """The command of one turn. `message`: the task prompt as the last argument (None: `-`, the message is read from standard input).
    `resume`: the session id of the first turn; the message of a resumed turn always comes from standard input."""
    from bti.settings import model_for
    parsed = cx.parse_model_id(model_id or model_for("draft"))
    if parsed is None:
        raise DraftError("codex_model", "the model id is not a Codex id (codex:<model>@<effort>)")
    cmd = [codex] + cx.exec_args(parsed[0], parsed[1], SANDBOX, ws_root)
    if resume:
        return cmd + ["resume", str(resume), "-"]
    return cmd + [message if message is not None else "-"]


def repair_text(problems: str) -> str:
    return agy.repair_text(problems)


def reset_seconds(text: str) -> int | None:
    return cx.parse_reset_seconds(text)


def classify(text: str) -> tuple[str, str]:
    """A failure text of the program -> (code, English message). The owner's sentence of each code lives in bti/draft/run.py."""
    err = cx.classify(text)
    code = getattr(err, "code", None) or CODES.get(err.kind, "codex_error")
    if code not in MESSAGES:
        return "codex_error", (text or "Codex reported an error").strip()[:300]
    return code, MESSAGES[code]


def check_cli(codex: str, env: dict) -> None:
    """Refuse a build of the program that lacks an option this run needs. Cached per executable."""
    try:
        cx.check_cli(codex, env)
    except ProviderError as e:
        raise DraftError("codex_config", e.message)


def run(ws_root: Path, *, model: str | None = None, timeout: float = 1800.0, max_repairs: int = 2, check=None, cancel=None,
        on_progress=None, transcript_path: Path | None = None, guard=None, prompt: str = PROMPT, python: str | None = None,
        codex: str | None = None, out_dir_name: str = "out", runner=None, conversation_id: str | None = None,
        allow: list[str] | None = None) -> AgyResult:
    """Run the agent. `runner` is `ctx.run_process` of the long job (cancel, the part limit, the job log and the process-tree kill are
    then the job's); without it a `DefaultRunner` is used. Raises DraftError before the program starts (not installed, too old, not
    a Codex id, another run in progress); once it has started, everything is reported in the returned AgyResult (never raised).
    `conversation_id` and `allow` are accepted and ignored (see the module text)."""
    import types
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        raise DraftError("real_models_off", "real models are disabled (BTI_NO_REAL_MODELS=1)")
    codex = codex or find_codex()
    if not codex:
        raise DraftError("codex_missing", "Codex (the `codex` command) is not installed on this machine")
    env = clean_env(python)
    check_cli(codex, env)
    first_cmd = build_command(codex, model, ws_root, message=prompt)
    first_stdin = None
    if not cx.arg_ok_for(codex, prompt):                 # a Windows .cmd shim and a message cmd.exe would re-read: send it on standard input
        first_cmd, first_stdin = build_command(codex, model, ws_root, message=None), prompt
    if not all(cx.arg_ok_for(codex, a) for a in first_cmd):
        raise DraftError("codex_config", "the `codex` found here is a Windows .cmd shim and an option of the run cannot pass through cmd.exe")
    if not agy.LOCK.acquire(blocking=False):             # one agent run at a time, whichever runner
        raise DraftError("agy_busy", "another agent run is in progress")
    res = AgyResult()
    res.denials = []                                    # the same field as the Claude Code runner's; this program reports no refusals
    cancelled = _cancel_fn(cancel)
    runner = runner or DefaultRunner(cancelled).run_process
    S = types.SimpleNamespace(handle=None, final=False, timed_out=False, err="", said="", seen=set(), last_tick=0.0, thread=None,
                              turn_started=False, turn_done=False, turn_failed=False)
    tf = None
    t0 = time.time()
    done = threading.Event()
    out_dir = Path(ws_root) / out_dir_name

    def tick(force=False):
        if on_progress and (force or time.time() - S.last_tick >= 1.0):
            S.last_tick = time.time()
            try:
                n_out = len(list(out_dir.glob("*.json"))) if out_dir.is_dir() else 0
            except OSError:
                n_out = 0
            on_progress({"steps": res.steps, "last_action": res.last_action, "turn": res.turns, "out_files": n_out, "elapsed": time.time() - t0})

    def finish(status=None, code=None, message=""):
        if status:
            res.status = status
        if code:
            res.error_code, res.error_message = code, message
        S.final = True

    def fail_from(text):
        code, msg = classify(text) if text.strip() else ("codex_no_result", "Codex ended without a result")
        if code == "codex_rate_limit":
            res.retry_after_seconds = reset_seconds(text)
        finish("error", code, msg)

    def on_err(line):
        S.err = (S.err + line + "\n")[-20000:]

    def handle_event(ev):
        res.n_events += 1
        kind = str(ev.get("type") or "")
        if kind == "thread.started":
            if isinstance(ev.get("thread_id"), str) and ev["thread_id"]:
                S.thread = ev["thread_id"]
        elif kind == "turn.started":
            S.turn_started = True
        elif kind == "turn.completed":
            S.turn_done = True
        elif kind in ("turn.failed", "error"):
            S.turn_failed = True
            S.said = (S.said + cx.failure_text(ev) + "\n")[-8000:]
        else:
            it = cx.item_of(ev)
            if it is not None:
                what = cx.item_kind(it)
                if what in cx.TOOL_ITEMS:
                    iid = it.get("id")
                    if iid is None or iid not in S.seen:
                        res.steps += 1
                        if iid is not None:
                            S.seen.add(iid)
                    res.last_action = STEP_NAMES.get(what, "tool_call")
                    if what == "web_search":             # the switch did not hold: stop, and never use the result
                        finish("error", "codex_error", "Codex searched the web although its web search is switched off; the run was stopped")
                        h = S.handle
                        if h is not None:
                            kill_tree(h._proc)
                elif what == "agent_message" and kind == "item.completed" and str(it.get("text") or "").strip():
                    res.response = str(it["text"])
        tick()

    def on_line(line):
        if tf is not None:
            try:
                tf.write(_compact(line) + "\n")
                tf.flush()
            except (OSError, ValueError):
                pass
        line = line.strip()
        if not line.startswith("{") or S.final:
            if line and not line.startswith("{"):
                S.err = (S.err + line + "\n")[-20000:]          # a plain sentence on stdout
            return
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if isinstance(ev, dict):
            try:
                handle_event(ev)
            except Exception as e:      # noqa: BLE001 - a failure of our own reading must not hang the run
                finish("error", "codex_error", "the run could not go on (%s)" % type(e).__name__)

    def on_start(h):
        S.handle = h
        h.close_stdin()                 # standard input is closed: the message is the argument (or was just written, for `-`)

    def watchdog():
        while not done.wait(0.5):
            if time.time() - t0 > timeout and not S.final:
                S.timed_out = True
                h = S.handle
                if h is not None:
                    kill_tree(h._proc)      # the runner has no kill of its own; this is the one place bti.proc is used directly
                return

    def one_turn(cmd, stdin_text):
        S.turn_started = S.turn_done = S.turn_failed = False
        S.said = ""
        S.seen = set()                  # item ids are told apart within one program; a resumed one may number its items from the start again
        try:
            rc = runner(cmd, cwd=Path(ws_root), env=env, on_line=on_line, stdin=stdin_text, on_start=on_start,
                        separate_stderr=True, on_stderr=on_err)
        except OSError as e:
            raise DraftError("codex_config", "Codex could not be started: %s" % type(e).__name__)
        res.returncode = rc
        S.handle = None

    try:
        if transcript_path is not None:
            Path(transcript_path).parent.mkdir(parents=True, exist_ok=True)
            tf = open(transcript_path, "w", encoding="utf-8")
        if guard is not None:
            guard.before()
        res.turns = 1
        threading.Thread(target=watchdog, daemon=True).start()
        cmd, stdin_text = first_cmd, first_stdin
        resumed = False                 # this turn continues the session of the first one
        problems = None
        while True:
            one_turn(cmd, stdin_text)
            if S.final or S.timed_out or cancelled():
                break
            if S.turn_failed or not S.turn_done:
                if resumed and not S.turn_started and not S.turn_failed:
                    # `resume` did not start a turn on this build: the same repair once more, as a new session that reads the task again
                    resumed = False
                    S.err = ""
                    cmd, stdin_text = build_command(codex, model, ws_root, message=None), prompt + "\n\n" + repair_text(problems)
                    continue
                fail_from(S.said if S.said.strip() else S.err)      # what the stream said wins over the progress lines of stderr
                break
            problems = check(res.turns) if check is not None else None
            if problems and res.repairs < max_repairs:
                res.repairs += 1
                res.turns += 1
                tick(True)
                if S.thread:
                    resumed = True
                    cmd, stdin_text = build_command(codex, model, ws_root, resume=S.thread), repair_text(problems)
                else:
                    resumed = False
                    cmd, stdin_text = build_command(codex, model, ws_root, message=None), prompt + "\n\n" + repair_text(problems)
                continue
            finish("ok")
            break
        if S.timed_out and res.status != "ok":
            res.status, res.error_code = "timeout", "codex_timeout"
            res.error_message = "the agent did not finish within %d seconds" % int(timeout)
        elif cancelled() and res.status != "ok":
            res.status = "cancelled"
        tick(True)
    finally:
        done.set()
        res.stderr_tail = S.err[-2000:]
        if res.status == "error" and res.error_code in (None, "codex_error", "codex_no_result") and S.err.strip() \
                and "searched the web" not in (res.error_message or ""):
            c2, m2 = classify(S.err)                     # the event can arrive before the reader of stderr has the sentence
            if c2 != "codex_error":
                res.error_code, res.error_message = c2, m2
                if c2 == "codex_rate_limit" and res.retry_after_seconds is None:
                    res.retry_after_seconds = reset_seconds(S.err)
        if tf is not None:
            try:
                tf.close()
            except OSError:
                pass
        res.elapsed = time.time() - t0
        try:
            if guard is not None:
                diffs = guard.after()
                if diffs:
                    res.status, res.tampered = "tampered", diffs[:50]
        finally:
            agy.LOCK.release()
    return res
