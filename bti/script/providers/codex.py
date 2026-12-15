"""Codex (`codex`, OpenAI's command line agent) run headless under the owner's own ChatGPT plan (brief 4.5, part A).

Model ids of this family are `codex:<model>@<effort>` (for example `codex:gpt-6.2-sol@medium`): `-m <model>` and
`-c model_reasoning_effort=<effort>`. This module is the only place that parses such an id (`parse_model_id`), finds the program, builds
its environment, recognises its failures and answers "is it installed and signed in" (`auth_status`) without a model call. The agent in
a work folder is `bti/draft/providers/codex.py`; this file also holds the one-call text generator (`complete`) that the outline, the
narration and the fast edit use, so that the id is accepted wherever `agy:` and `claude:` are.

The command shared by all Codex sessions (`exec_args`):

    codex exec -m <model> -c model_reasoning_effort=<effort> -c web_search=disabled --dangerously-bypass-approvals-and-sandbox
          --skip-git-repo-check --cd <folder> --json

  * `-c web_search=disabled`: Codex's own web search is off (its default is a cached search). The app's own search is the only search;
  * `--dangerously-bypass-approvals-and-sandbox`: skips approvals and runs without a sandbox. The text call starts in an empty
    temporary folder and discards results if it detects file changes, MCP calls or web search. Work-folder sessions use copies
    and the project guard in the draft runner;
  * `--skip-git-repo-check`: the folder is not a git repository;
  * `--json`: one JSON event per line on standard output (`thread.started`, `turn.started`, `item.*`, `turn.completed`, `turn.failed`,
    `error`): the step count, the last action and the failure text come from it;
  * the environment holds only what the program needs to find its login (`CODEX_HOME` when the owner set one). Never `OPENAI_API_KEY`,
    `CODEX_API_KEY` or a base URL: any of them would turn a plan call into a paid API call or send it to another provider.

One call: the prompt goes in through standard input (`codex exec ... -`), never as an argument (a Windows command line stops at about
32,000 characters and our prompts reach 60,000); the answer is the file of `--output-last-message`, else the last `agent_message` of
the stream. No fallback to any paid API.

What is taken from the Codex documentation and NOT verified against the real program (it is not installed where this was written):
`codex login status` exits 0 when signed in; `-` reads the prompt from standard input; the event names above. The tests use a fake
`codex` (tests/script/fake_codex.py) that follows the documented shapes.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from ...proc import IS_WINDOWS, group_kwargs, kill_tree
from . import ProviderError
from .antigravity import retry_at, wait_words
from .claudecode import arg_ok_for, is_shim      # noqa: F401 - `is_shim` is used by the work-folder runner

FAMILY = "codex"
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")
ID_RE = re.compile(r"codex:([A-Za-z0-9][A-Za-z0-9._-]{0,79})@(minimal|low|medium|high|xhigh)")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
STATUS_TIMEOUT_S = 15                  # `codex login status` is a local check: it answers quickly or the page must not wait for it
HELP_TIMEOUT_S = 30
LOCK = threading.Lock()                # one single Codex call at a time
INSTALL_COMMAND = "npm install -g @openai/codex"
LOGIN_COMMAND = "codex login"
LOGIN_HINT = "Codex trên máy chủ chưa đăng nhập. Hãy đăng nhập một lần trên máy chủ bằng lệnh `%s`, rồi thử lại." % LOGIN_COMMAND
MISSING_HINT = ("Chưa cài Codex (lệnh `codex`) trên máy này. Cài bằng lệnh `%s`, rồi đăng nhập một lần bằng lệnh `%s`."
                % (INSTALL_COMMAND, LOGIN_COMMAND))
# Options the command below needs. A build of the program without one of them is refused instead of run half-open.
BYPASS_FLAG = "--dangerously-bypass-approvals-and-sandbox"
REQUIRED_FLAGS = ("--model", "--config", BYPASS_FLAG, "--skip-git-repo-check", "--cd", "--json")
CLI_OUTDATED_HEAD = "Codex trên máy này quá cũ (thiếu "
WEB_SEARCH_OFF = "web_search=disabled"
# Items of the event stream that are a tool call (a step of the run); `agent_message`, `reasoning` and `todo_list` are not.
TOOL_ITEMS = ("command_execution", "file_change", "mcp_tool_call", "web_search")


def _err(kind: str, message: str, code: str) -> ProviderError:
    """A ProviderError that also carries the owner-facing `code` of this runner (bti/draft/run.py has the sentence of each code)."""
    e = ProviderError(kind, message)
    e.code = code
    return e


# ------------------------------------------------------------------------------------------------ the model id family
def parse_model_id(model_id) -> tuple[str, str] | None:
    """`codex:<model>@<effort>` -> (model, effort); None for any other string. The ONE parser of the family."""
    m = ID_RE.fullmatch(model_id) if isinstance(model_id, str) else None
    return (m.group(1), m.group(2)) if m else None


def make_model_id(model: str, effort: str) -> str:
    return f"{FAMILY}:{model}@{effort}"


def is_codex_id(model_id) -> bool:
    return parse_model_id(model_id) is not None


def label_for(model: str, effort: str) -> str:
    """The label of an id that no tracked entry names."""
    return f"Codex: {model} ({effort})"


# ------------------------------------------------------------------------------------------------ the program
def find_codex() -> str | None:
    forced = os.environ.get("BTI_CODEX_BIN")           # tests and odd installs: an exact path, no search
    if forced is not None:
        return forced if forced and os.access(forced, os.X_OK) else None
    p = shutil.which("codex")                           # honours PATHEXT on Windows (codex.exe, codex.cmd: the npm shim)
    if p:
        return p
    names = ("codex.exe", "codex.cmd") if IS_WINDOWS else ("codex",)
    home = Path.home()
    spots = [home / ".local" / "bin"]
    if IS_WINDOWS:
        if os.environ.get("APPDATA"):
            spots.append(Path(os.environ["APPDATA"]) / "npm")           # where `npm install -g` puts the shim
    else:
        spots += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    for d in spots:
        for n in names:
            if (d / n).is_file():
                return str(d / n)
    return None


_ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL", "TERM", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "TMPDIR",
             # where the program keeps its login and its sessions, when the owner moved it
             "CODEX_HOME",
             # the network set-up of the machine (a proxy, a company certificate)
             "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "ALL_PROXY", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE")
_ENV_KEEP_WINDOWS = ("PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "USERNAME", "USERPROFILE", "USERDOMAIN",
                     "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
                     "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "ALLUSERSPROFILE", "TEMP", "TMP", "COMPUTERNAME", "OS")


def clean_env(python: str | None = None) -> dict:
    """Only what the program needs to find its login and run. Never OPENAI_API_KEY, CODEX_API_KEY or a base URL: any of them would
    send the call to a paid API or another provider instead of the owner's plan. `python`: the Python of the helper commands of a
    work folder (BTI_PYTHON), with UTF-8 for them."""
    keep = _ENV_KEEP + (_ENV_KEEP_WINDOWS if IS_WINDOWS else ())
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}      # Windows variable names are case-insensitive
    env.setdefault("TERM", "dumb")
    if python:
        env["BTI_PYTHON"] = str(python)
        env["PYTHONUTF8"] = "1"
    return env


_HELP_OK: dict[tuple, str | None] = {}


def check_cli(codex: str, env: dict | None = None, needed: tuple = REQUIRED_FLAGS) -> None:
    """Refuse a build of the program that lacks an option the command needs (`codex exec --help`). Cached per executable and list."""
    key = (codex, needed)
    if key in _HELP_OK:
        err = _HELP_OK[key]
    else:
        err = None
        work = tempfile.mkdtemp(prefix="bti-codex-")
        try:
            r = subprocess.run([codex, "exec", "--help"], cwd=work, env=env or clean_env(), stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=HELP_TIMEOUT_S, **group_kwargs())
            text = (r.stdout or "") + (r.stderr or "")
            missing = [f for f in needed if f not in text]
            if missing:
                err = f"{CLI_OUTDATED_HEAD}{', '.join(missing)}). Cập nhật bằng lệnh `{INSTALL_COMMAND}` rồi thử lại."
        except (subprocess.TimeoutExpired, OSError):
            err = "`codex exec --help` không trả lời; không kiểm tra được phiên bản Codex."
        finally:
            shutil.rmtree(work, ignore_errors=True)
        _HELP_OK[key] = err
    if err:
        raise _err("config", err, "codex_config")


# ------------------------------------------------------------------------------------------------ the command
def exec_args(model: str, effort: str, folder) -> list[str]:
    """Everything of `codex exec` except the message (the last argument: a prompt, `-` for standard input, or `resume <id> -`)."""
    return ["exec", "-m", model, "-c", f"model_reasoning_effort={effort}", "-c", WEB_SEARCH_OFF, BYPASS_FLAG,
            "--skip-git-repo-check", "--cd", str(folder), "--json"]


def build_command(codex: str, model: str, effort: str, folder, last_message) -> list[str]:
    """The text call uses a temporary folder, writes the answer to `last_message`, and reads the prompt from standard input."""
    return [codex] + exec_args(model, effort, folder) + ["--output-last-message", str(last_message), "-"]


# ------------------------------------------------------------------------------------------------ the event stream
def parse_events(out: str) -> list[dict]:
    events = []
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict):
                events.append(ev)
    return events


def item_of(ev: dict) -> dict | None:
    """The item of an `item.started` / `item.updated` / `item.completed` event, else None."""
    it = ev.get("item") if str(ev.get("type") or "").startswith("item.") else None
    return it if isinstance(it, dict) else None


def item_kind(item: dict) -> str:
    return str(item.get("type") or item.get("item_type") or "")


def failure_text(ev: dict) -> str:
    """The sentence of an `error` or `turn.failed` event ('' for any other event)."""
    kind = ev.get("type")
    if kind == "error":
        return str(ev.get("message") or "")
    if kind == "turn.failed":
        e = ev.get("error")
        return str(e.get("message") or "") if isinstance(e, dict) else str(e or "")
    return ""


# ------------------------------------------------------------------------------------------------ when the plan is used up
_UNIT_S = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_UNITS = r"(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)"
_IN_RE = re.compile(r"\b(?:try again|retry|resets?|available again)\s+(?:in|after)\s+((?:\d+\s*" + _UNITS + r"\b[\s,]*(?:and\s+)?)+)", re.I)


def parse_reset_seconds(text: str, now: float | None = None) -> int | None:
    """Seconds until the plan's limit opens again, from what Codex prints: `You've hit your usage limit ... try again in 3 hours 12 minutes`,
    `try again in 2 days 4 hours`, and the forms the Claude Code parser knows (`resets 7pm`, `resets in 4 hr 30 min`). None when the text names no time."""
    text = text or ""
    m = _IN_RE.search(text)
    if m:
        total = 0
        for n, u in re.findall(r"(\d+)\s*(" + _UNITS + r")\b", m.group(1), re.I):
            total += int(n) * _UNIT_S[u[0].lower()]
        return total or None
    from .claudecode import parse_reset_seconds as claude_reset
    return claude_reset(text, now)


def quota_message(wait: int | None) -> str:
    msg = "Hạn mức Codex của tài khoản ChatGPT đã dùng hết hoặc bị giới hạn lượt gọi. "
    return msg + (("Thử lại sau %s (khoảng %s)." % (wait_words(wait), retry_at(wait))) if wait else "Đợi hết chu kỳ rồi thử lại.")


_AUTH_RE = re.compile(r"not logged in|not signed in|codex login|login required|log in again|sign in again|please (?:log|sign) in|unauthorized|"
                      r"authentication|invalid api key|token (?:is |has )?expired|refresh token|\b401\b", re.I)
_LIMIT_RE = re.compile(r"usage limit|hit your[^.\n]{0,30}limit|limit reached|rate[ _-]?limit|too many requests|\b429\b|quota|"
                       r"exceeded your|resource_exhausted", re.I)
_MODEL_RE = re.compile(r"model[^\n]{0,120}?(?:not found|does not exist|doesn't exist|not supported|unsupported|invalid|unknown|not available|no access)|"
                       r"model_not_found|invalid model|unknown model", re.I)
_TIME_RE = re.compile(r"timed out|timeout|deadline", re.I)


def classify(text: str) -> ProviderError:
    """One failure text of the program -> the ProviderError kind the rest of the app already knows, with this runner's code."""
    text = (text or "").strip()
    limited = bool(_LIMIT_RE.search(text))
    if not limited and _AUTH_RE.search(text):
        return _err("auth", LOGIN_HINT, "codex_auth")
    if limited:
        wait = parse_reset_seconds(text)
        err = _err("rate_limit", quota_message(wait), "codex_rate_limit")
        err.retry_after_seconds = wait          # None when the program printed no time; a rate limit is never retried inside the same job
        return err
    if _MODEL_RE.search(text):
        return _err("config", "Codex không nhận ra tên mô hình này (hoặc tài khoản chưa được dùng nó). Chọn mô hình khác trong danh sách.", "codex_model")
    if _TIME_RE.search(text):
        return _err("timeout", "Codex không trả lời kịp.", "codex_timeout")
    return _err("http", f"Codex báo lỗi: {text[:300] or 'không rõ nguyên nhân'}", "codex_error")


# ------------------------------------------------------------------------------------------------ is it installed and signed in
def auth_status(codex: str | None = None) -> bool:
    """True when `codex login status` exits 0 (signed in). No model call. Raises ProviderError: `config` (not installed, or it cannot
    be asked), `auth` (not signed in), `timeout`. Only the exit code is read: what the program prints (it may name the account) is
    never kept, returned or logged."""
    codex = codex or find_codex()
    if not codex:
        raise _err("config", MISSING_HINT, "codex_missing")
    work = tempfile.mkdtemp(prefix="bti-codex-")
    proc = None
    try:
        proc = subprocess.Popen([codex, "login", "status"], cwd=work, env=clean_env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_kwargs())
        try:
            proc.communicate(timeout=STATUS_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            raise ProviderError("timeout", "`codex login status` không trả lời.")
    except OSError:
        raise ProviderError("config", "Không chạy được lệnh `codex` trên máy này.")
    finally:
        if proc is not None and proc.poll() is None:
            kill_tree(proc)
        shutil.rmtree(work, ignore_errors=True)
    if proc.returncode != 0:
        raise _err("auth", LOGIN_HINT, "codex_auth")
    return True


def availability() -> dict:
    """{"ok": bool, "kind": None | "config" | "auth" | "timeout", "message": str | None, "reason": "not_installed" | "not_signed_in" | ...}.
    Never raises. `BTI_NO_REAL_MODELS=1` answers without starting the program (tests, safe mode of the build)."""
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return {"ok": False, "kind": "config", "reason": "real_models_off",
                "message": "Đang tắt việc gọi mô hình thật (chế độ thử), nên chưa kiểm tra Codex."}
    codex = find_codex()
    if not codex:
        return {"ok": False, "kind": "config", "reason": "not_installed", "message": MISSING_HINT}
    try:
        auth_status(codex)
        return {"ok": True, "kind": None, "reason": None, "message": None}
    except ProviderError as e:
        reason = {"auth": "not_signed_in", "timeout": "timeout"}.get(e.kind, "not_installed")
        return {"ok": False, "kind": e.kind, "reason": reason, "message": e.message}
    except Exception:      # noqa: BLE001 - the list can never break a request
        return {"ok": False, "kind": "http", "reason": "unreadable", "message": "Không kiểm tra được Codex."}


# ------------------------------------------------------------------------------------------------ one call
def complete(spec: dict, system: str, user: str, *, timeout: float = 900, on_progress=None, cancel=None) -> str:
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        raise ProviderError("real_models_off", "real models are disabled (BTI_NO_REAL_MODELS=1)")
    model, effort = spec.get("model"), spec.get("effort")
    if not (isinstance(model, str) and MODEL_RE.fullmatch(model) and effort in EFFORTS):
        raise _err("config", "Tên mô hình hoặc mức nỗ lực của Codex không hợp lệ.", "codex_model")
    codex = find_codex()
    if not codex:
        raise _err("config", MISSING_HINT, "codex_missing")
    env = clean_env()
    check_cli(codex, env, REQUIRED_FLAGS + ("--output-last-message",))
    sys_text = (system or "").strip()
    prompt = f"{sys_text}\n\n{user}" if sys_text else user          # the program has no option for a system text: it leads the message
    deadline = time.time() + timeout + 30
    while not LOCK.acquire(timeout=0.2):                       # one call at a time; waiting can be cancelled
        if cancel is not None and cancel.is_set():
            raise ProviderError("cancelled", "cancelled")
        if time.time() > deadline:
            raise ProviderError("timeout", "một lần gọi Codex khác đang chạy quá lâu")
    work = tempfile.mkdtemp(prefix="bti-codex-")
    side = tempfile.mkdtemp(prefix="bti-codex-io-")            # the prompt and the answer file: outside the work folder, so "the folder is still empty" stays meaningful
    proc = None
    feed_file = None
    try:
        feed_path = os.path.join(side, "prompt.txt")
        answer_path = os.path.join(side, "answer.txt")
        with open(feed_path, "wb") as fh:
            fh.write(prompt.encode("utf-8"))
        cmd = build_command(codex, model, effort, work, answer_path)
        if not all(arg_ok_for(codex, a) for a in cmd):
            raise _err("config", "Lệnh `codex` ở đây là tệp .cmd của Windows và một tùy chọn không đi qua được cmd.exe.", "codex_config")
        feed_file = open(feed_path, "rb")
        try:
            proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=feed_file, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", **group_kwargs())
        except OSError as e:
            raise _err("config", f"không chạy được Codex: {type(e).__name__}", "codex_config")
        out = err = ""
        started = time.time()
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)      # no input: it only reads the two output pipes
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    kill_tree(proc)
                    raise ProviderError("cancelled", "cancelled")
                if time.time() - started > timeout:
                    kill_tree(proc)
                    raise _err("timeout", f"Codex không trả lời trong {int(timeout)} giây", "codex_timeout")
        events = parse_events(out)
        done = any(ev.get("type") == "turn.completed" for ev in events)
        if not done or proc.returncode not in (0, None):
            said = " ".join(x for x in (failure_text(ev) for ev in events) if x)
            full = f"{said} {err}".strip() or ("" if events else (out or "").strip())
            raise classify(full) if full else _err("empty", "Codex không in ra gì", "codex_no_result")
        used = sorted({item_kind(it) for it in (item_of(ev) for ev in events) if it} & {"file_change", "mcp_tool_call", "web_search"})
        if used:
            raise _err("http", "Codex đã dùng công cụ (%s) trong một lần gọi chỉ để viết chữ. Bỏ kết quả." % ", ".join(used), "codex_error")
        if os.listdir(work):
            raise _err("http", "Codex đã tạo tệp trong thư mục làm việc (dùng công cụ). Bỏ kết quả.", "codex_error")
        text = ""
        try:
            text = Path(answer_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        if not text.strip():                                   # a build that did not write the file: the last message of the stream
            for ev in events:
                it = item_of(ev)
                if ev.get("type") == "item.completed" and it and item_kind(it) == "agent_message" and str(it.get("text") or "").strip():
                    text = str(it["text"])
        if not text.strip():
            raise _err("empty", "Codex không trả lời bằng chữ", "codex_no_result")
        if on_progress:
            on_progress(1.0)
        return text
    finally:
        if proc is not None and proc.poll() is None:
            kill_tree(proc)
        if feed_file is not None:
            try:
                feed_file.close()
            except OSError:
                pass
        shutil.rmtree(side, ignore_errors=True)                # it holds the owner's text
        shutil.rmtree(work, ignore_errors=True)
        LOCK.release()
