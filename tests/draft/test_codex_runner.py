"""The agent run with Codex (bti/draft/providers/codex.py, brief 4.5 part A), against a FAKE `codex` executable (tests/script/fake_codex.py).
No network, no real Codex, no model call. The fake is NOT a recording: it follows the documented shapes of `codex exec --json`."""
import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from bti.draft import run as R
from bti.draft import workspace as W
from bti.draft.compile import summary_text
from bti.draft.guard import Guard
from bti.draft.inputs import DraftError, load_inputs
from bti.draft.providers import agy, claudecode as dcc, codex as dcx
from bti.longjob import LongJobManager
from bti.script.providers import ProviderError, codex as cx
from helpers import GOOD

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "script"))
from codex_testkit import THREAD, gone, install_fake  # noqa: E402  (the fake `codex` and the "this process no longer runs" check, shared)

MODEL = "codex:gpt-6.2-sol@medium"
OWNER_SIGNED_OUT = "Codex trên máy chủ chưa đăng nhập. Hãy đăng nhập một lần trên máy chủ bằng lệnh `codex login`, rồi thử lại."


@pytest.fixture()
def fakex(tmp_path, monkeypatch, proj):
    f = install_fake(tmp_path / "bin", monkeypatch)
    f.mode("ok", specs=GOOD, victim=str(proj / "timing.json"))
    return f


@pytest.fixture()
def ws(proj, tmp_path):
    return W.build(load_inputs(proj), root=tmp_path / "ws")


def checker(ws):
    def check(turn):
        res, _ = W.workspace_compile(ws.root, draw=False)
        return summary_text(res) if res.errors else None
    return check


def gf(d):
    return Guard(d, extra=lambda: None, repo_root=d.parent)


# ------------------------------------------------------------------------------------------------ the command line
def test_normal_run_command_line_prompt_and_events(fakex, ws, proj):
    seen = []
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws), on_progress=seen.append, python=sys.executable,
                transcript_path=ws.root.parent / "events.jsonl", guard=Guard(proj, extra=lambda: None, repo_root=proj.parent))
    assert r.status == "ok" and r.turns == 1 and r.steps == 3 and r.last_action == "run_command" and r.conversation_id is None
    (c,) = fakex.calls("run")
    a = c["argv"]
    assert a == dcx.build_command(fakex.exe_path, MODEL, ws.root)[1:]                          # exactly the command the module builds
    assert a == ["exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=medium", "-c", "web_search=disabled", "--dangerously-bypass-approvals-and-sandbox",
                 "--skip-git-repo-check", "--cd", str(ws.root), "--json", "Read TASK.md in this folder and do the task."]       # the command of the brief, plus --json and the search switch
    for never in ("--search", "--sandbox", "--full-auto", "--yolo", "danger-full-access", "--add-dir", "--oss", "--profile", "resume"):
        assert never not in a, never
    assert c["stdin_len"] is None                                                              # standard input was closed, with nothing in it
    assert Path(c["cwd"]).resolve() == ws.root.resolve()
    assert fakex.prompts() == [dcx.PROMPT] and (ws.root / "out" / "c01.json").is_file()
    assert seen and seen[-1]["steps"] == 3 and seen[-1]["out_files"] == 2 and seen[-1]["last_action"] == "run_command"
    lines = [json.loads(x) for x in (ws.root.parent / "events.jsonl").read_text().splitlines()]
    assert lines[0]["type"] == "thread.started" and lines[-1]["type"] == "turn.completed"
    assert r.denials == [] and r.error_code is None and r.response == "done"
    assert not agy.LOCK.locked()


def test_the_environment_holds_the_login_and_the_helper_python_and_no_key(fakex, ws, monkeypatch):
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "SECRET_THING"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("CODEX_HOME", "/somewhere/codex-home")
    dcx.run(ws.root, model=MODEL, timeout=60, python=sys.executable)
    (c,) = fakex.calls("run")
    assert not {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "SECRET_THING", "BTI_CODEX_BIN"} & set(c["env"])
    assert {"BTI_PYTHON", "PYTHONUTF8", "CODEX_HOME", "PATH"} <= set(c["env"])


def test_the_settings_default_of_the_other_runner_is_refused_not_run(fakex, ws):
    with pytest.raises(DraftError) as e:
        dcx.run(ws.root, timeout=5)                                                            # model_for("draft") is an agy: id
    assert e.value.code == "codex_model" and fakex.calls("run") == []


def test_allow_rules_of_another_runner_are_accepted_and_ignored(fakex, ws):
    assert dcx.SUPPORTS_ALLOW is False and dcc.SUPPORTS_ALLOW is True
    r = dcx.run(ws.root, model=MODEL, timeout=60, allow=["Edit(./out/**)", "Bash(./check)"])
    assert r.status == "ok" and "Edit(./out/**)" not in json.dumps(fakex.calls())


def test_a_message_cmd_exe_would_misread_goes_through_standard_input(fakex, ws, monkeypatch):
    monkeypatch.setattr(cx, "arg_ok_for", lambda exe, a: '"' not in a)                          # as if `codex` were the npm .cmd shim
    r = dcx.run(ws.root, model=MODEL, timeout=60, prompt='Read "TASK.md" and do the task.')
    assert r.status == "ok"
    (c,) = fakex.calls("run")
    assert c["argv"][-1] == "-" and c["stdin_head"] == 'Read "TASK.md" and do the task.'


# ------------------------------------------------------------------------------------------------ the repair turn
def test_repair_turn_resumes_the_same_session_with_the_message_on_standard_input(fakex, ws):
    fakex.mode("bad_then_fixed")
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws), max_repairs=2)
    assert r.status == "ok" and r.turns == 2 and r.repairs == 1 and r.conversation_id is None
    assert r.steps == 6                                                                        # the steps of both turns count toward the limit
    first, second = fakex.calls("run")
    assert "resume" not in first["argv"]
    a = second["argv"]
    assert a[-3:] == ["resume", THREAD, "-"]                    # the session of the first turn; the message is not an argument
    assert a[:-3] == first["argv"][:-1]                                                        # the same options for both turns
    p = fakex.prompts()
    assert len(p) == 2 and "found problems" in p[1] and "chapter c01, shot 2" in p[1] and not p[1].startswith(dcx.PROMPT)
    res, _ = W.workspace_compile(ws.root, draw=False)
    assert not res.errors


def test_a_build_whose_resume_does_not_start_sends_the_repair_as_a_new_session(fakex, ws):
    fakex.mode("resume_unsupported")
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws), max_repairs=2)
    assert r.status == "ok" and r.turns == 2 and r.repairs == 1, (r.error_code, r.error_message)
    calls = fakex.calls("run")
    assert len(calls) == 3 and "resume" in calls[1]["argv"] and "resume" not in calls[2]["argv"] and calls[2]["argv"][-1] == "-"
    p = fakex.prompts()
    assert p[-1].startswith(dcx.PROMPT) and "found problems" in p[-1]                           # the new session reads the task again, then the problems
    res, _ = W.workspace_compile(ws.root, draw=False)
    assert not res.errors


def test_a_run_without_a_session_id_repairs_in_a_new_session(fakex, ws):
    fakex.mode("no_thread")
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws), max_repairs=2)
    assert r.status == "ok" and r.repairs == 1
    calls = fakex.calls("run")
    assert len(calls) == 2 and "resume" not in calls[1]["argv"] and calls[1]["stdin_head"].startswith(dcx.PROMPT)


def test_repairs_stop_after_the_limit_and_leave_the_errors(fakex, ws):
    fakex.mode("always_bad")
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws), max_repairs=2)
    assert r.status == "ok" and r.turns == 3 and r.repairs == 2
    assert len(fakex.calls("run")) == 3
    res, _ = W.workspace_compile(ws.root, draw=False)
    assert res.errors


def test_a_conversation_id_of_another_runner_is_ignored(fakex, ws):
    r = dcx.run(ws.root, model=MODEL, timeout=60, conversation_id="conv-from-agy")
    assert r.status == "ok" and r.conversation_id is None
    assert "conv-from-agy" not in json.dumps(fakex.calls())


# ------------------------------------------------------------------------------------------------ failures
@pytest.mark.parametrize("mode,code", [("error", "codex_error"), ("turn_failed", "codex_error"), ("auth", "codex_auth"), ("stderr_only", "codex_auth"),
                                       ("wrong_model", "codex_model"), ("noresult", "codex_no_result"), ("limit", "codex_rate_limit")])
def test_error_results_get_their_own_code(fakex, ws, mode, code):
    fakex.mode(mode)
    r = dcx.run(ws.root, model=MODEL, timeout=30, check=checker(ws))
    assert r.status == "error" and r.error_code == code, (r.error_code, r.error_message)
    assert len(fakex.calls("run")) == 1 and not agy.LOCK.locked()


def test_the_usage_limit_carries_the_time_the_program_printed(fakex, ws):
    fakex.mode("limit")
    r = dcx.run(ws.root, model=MODEL, timeout=30)
    assert r.error_code == "codex_rate_limit" and r.retry_after_seconds == 3 * 3600 + 12 * 60
    fakex.mode("limit_no_time")
    r = dcx.run(ws.root, model=MODEL, timeout=30)
    assert r.error_code == "codex_rate_limit" and r.retry_after_seconds is None


def test_a_web_search_stops_the_run_and_its_result_is_never_used(fakex, ws):
    fakex.mode("search")
    t0 = time.time()
    r = dcx.run(ws.root, model=MODEL, timeout=60, check=checker(ws))
    assert r.status == "error" and r.error_code == "codex_error" and "searched the web" in r.error_message and time.time() - t0 < 20
    assert r.last_action == "search_web"
    parent, child = fakex.pids()
    time.sleep(0.3)
    assert gone(parent) and gone(child)


def test_a_change_outside_the_folder_marks_the_run_tampered(fakex, ws, proj):
    fakex.mode("tamper")
    r = dcx.run(ws.root, model=MODEL, timeout=60, guard=Guard(proj, extra=lambda: None, repo_root=proj.parent))
    assert r.status == "tampered" and r.tampered


def test_time_out_kills_the_process_tree_and_keeps_the_partial_result(fakex, ws):
    fakex.mode("slow")
    t0 = time.time()
    r = dcx.run(ws.root, model=MODEL, timeout=2)
    assert r.status == "timeout" and r.error_code == "codex_timeout" and time.time() - t0 < 20
    parent, child = fakex.pids()
    time.sleep(0.5)
    assert gone(parent) and gone(child)
    assert not agy.LOCK.locked()


def test_cancel_kills_the_process_tree(fakex, ws):
    fakex.mode("slow")
    ev = threading.Event()
    threading.Timer(2.0, ev.set).start()
    r = dcx.run(ws.root, model=MODEL, timeout=60, cancel=ev)
    assert r.status == "cancelled"
    time.sleep(0.5)
    for pid in fakex.pids():
        assert gone(pid)
    assert not agy.LOCK.locked()


def test_missing_old_busy_and_the_safety_switch(ws, monkeypatch, fakex):
    monkeypatch.setenv("BTI_CODEX_BIN", "")
    with pytest.raises(DraftError) as e:
        dcx.run(ws.root, model=MODEL, timeout=5)
    assert e.value.code == "codex_missing"
    monkeypatch.setenv("BTI_CODEX_BIN", fakex.exe_path)
    fakex.mode("no_bypass")
    with pytest.raises(DraftError) as e:
        dcx.run(ws.root, model=MODEL, timeout=5)
    assert e.value.code == "codex_config" and fakex.calls("run") == []
    assert "--dangerously-bypass-approvals-and-sandbox" in R.vi(e.value.code, e.value.message)
    fakex.mode("ok")
    cx._HELP_OK.clear()
    assert agy.LOCK.acquire(blocking=False)                                                     # one run at a time, whichever runner
    try:
        with pytest.raises(DraftError) as e:
            dcx.run(ws.root, model=MODEL, timeout=5)
        assert e.value.code == "agy_busy"
    finally:
        agy.LOCK.release()
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    with pytest.raises(DraftError) as e:
        dcx.run(ws.root, model=MODEL, timeout=5)
    assert e.value.code == "real_models_off" and fakex.calls("run") == []


# ------------------------------------------------------------------------------------------------ the owner's sentences and the tables
CODES = ["codex_missing", "codex_auth", "codex_rate_limit", "codex_model", "codex_config", "codex_error", "codex_no_result", "codex_timeout"]


def test_every_codex_code_is_a_sentence_for_the_owner_and_the_signed_out_one_is_exact():
    for c in CODES:
        assert R.vi(c) == R.VI[c] and re.search(r"[ạảãàáâăèéêìíòóôõùúýđ]", R.VI[c])            # Vietnamese, not a bare code
    assert R.VI["codex_auth"] == OWNER_SIGNED_OUT
    assert "npm install -g @openai/codex" in R.VI["codex_missing"] and "codex login" in R.VI["codex_missing"]
    assert R.rate_limit_sentence("codex_rate_limit", 16200).startswith("Hạn mức Codex của tài khoản ChatGPT đã hết. Thử lại sau 4 giờ 30 phút (khoảng ")
    assert R.rate_limit_sentence("codex_rate_limit", None) == R.VI["codex_rate_limit"]
    assert "codex_rate_limit" in R.RATE_LIMIT_CODES
    assert R.rate_limit_sentence("claude_rate_limit", 16200).startswith("Hạn mức của gói Claude Code đã hết.")      # the other runners are unchanged
    assert R.rate_limit_sentence("agy_rate_limit", 176).startswith("Hạn mức của gói Antigravity đã hết.")


def test_the_page_and_the_agent_tables_have_the_same_codes():
    from bti.cli import exitcodes
    from bti.editor.hints import HINTS
    text = (HERE.parents[1] / "bti" / "editor" / "static" / "js" / "errmsg.js").read_text(encoding="utf-8")
    for c in CODES:
        assert re.search(r"\b%s:" % c, text), c
        assert c in HINTS, c
    assert OWNER_SIGNED_OUT in text
    assert [HINTS[c]["retry"] for c in ("codex_missing", "codex_auth", "codex_rate_limit", "codex_timeout")] == ["no", "after_fix", "later", "later"]      # the brief's table
    assert "codex_auth" in exitcodes.PERSON_CODES and exitcodes.exit_for_error(409, {"code": "codex_auth", "retry": "after_fix"}) == exitcodes.PERSON
    assert exitcodes.exit_for_error(409, {"code": "codex_missing", "retry": "no"}) == exitcodes.REFUSED
    assert exitcodes.exit_for_error(422, {"code": "codex_rate_limit", "retry": "later"}) == exitcodes.BUSY


def test_provider_codes_and_fallback_codes_name_the_runner():
    assert R.provider_code(cx.classify("Not logged in"), MODEL) == "codex_auth"
    assert R.provider_code(ProviderError("auth", "x"), "agy:x") == "agy_auth"
    assert (R.timeout_code(MODEL), R.error_code(MODEL)) == ("codex_timeout", "codex_error")
    assert (R.timeout_code("claude:claude-opus-5-5@high"), R.error_code("claude:claude-opus-5-5@high")) == ("claude_timeout", "claude_error")
    assert (R.timeout_code("agy:x"), R.error_code(None)) == ("agy_timeout", "agy_error")


def test_the_runner_of_each_family():
    assert R._agent_module(MODEL) is dcx and R._agent_module("claude:claude-opus-5-5@high") is dcc and R._agent_module("agy:gemini-x") is agy
    assert R._agent_module(None) is agy and R._agent_module("codex:broken") is agy             # a malformed id never reaches the Codex runner (it is refused as bad_model)
    assert R._norm_model(MODEL) == MODEL                                                       # not turned into an `agy:` id


# ------------------------------------------------------------------------------------------------ the job (bti/draft/run.py)
@pytest.fixture()
def mgr(proj):
    return LongJobManager(projects_root=proj.parent)


def finish(mgr, rec, timeout=120):
    j = mgr.wait(rec, timeout=timeout)
    assert j is not None and j["state"] not in ("queued", "running", "waiting"), j
    return j


def test_a_codex_model_picks_the_codex_runner_end_to_end(proj, mgr, fakex):
    rec = R.start(proj.name, proj, provider="agy", model=MODEL, manager=mgr, guard_factory=gf, python="python")
    j = finish(mgr, rec)
    assert j["state"] == "done", (j["error"], j["error_code"], j["log_tail"])
    doc = json.loads((proj / "proposals" / (j["result"]["proposal_id"] + ".json")).read_text(encoding="utf-8"))
    assert doc["author"] == "agent:codex:gpt-6.2-sol@medium" and doc["summary"] == "Fake agent summary"
    assert [e for e in doc["issues_left"] if e["level"] == "error"] == []
    run_dir = next(p for p in (proj / "cache" / "draft").iterdir() if p.is_dir())
    assert (run_dir / "events.jsonl").is_file() and (run_dir / "out" / "c01.json").is_file()
    assert fakex.calls("run")[0]["argv"][0] == "exec"
    assert '"turn.completed"' in (run_dir / "events.jsonl").read_text(encoding="utf-8")       # the program's own lines are kept beside the run


def test_start_is_refused_in_words_when_codex_is_missing_or_signed_out(proj, mgr, fakex, monkeypatch):
    fakex.mode("signed_out")
    with pytest.raises(DraftError) as e:
        R.start(proj.name, proj, provider="agy", model=MODEL, manager=mgr)
    assert e.value.code == "codex_auth" and R.vi(e.value.code) == OWNER_SIGNED_OUT
    monkeypatch.setenv("BTI_CODEX_BIN", "")
    with pytest.raises(DraftError) as e:
        R.start(proj.name, proj, provider="agy", model=MODEL, manager=mgr)
    assert e.value.code == "codex_missing"
    assert fakex.calls("run") == []


def test_the_model_name_of_a_codex_id_passes_the_name_check_and_a_malformed_one_is_refused(proj, mgr):
    assert R.MODEL_RE.fullmatch(MODEL) and not R.MODEL_RE.fullmatch("codex:x;ls@high")
    assert not R._bad_model_name(MODEL)
    for bad in ("codex:x@ultra", "codex:gpt-6.2-sol", "codex:x;ls@high"):
        assert R._bad_model_name(bad), bad
        with pytest.raises(DraftError) as e:
            R.start(proj.name, proj, provider="agy", model=bad, manager=mgr)
        assert e.value.code == "bad_model"


@pytest.mark.parametrize("mode,code", [("auth", "codex_auth"), ("wrong_model", "codex_model"), ("error", "codex_error"), ("noresult", "codex_no_result")])
def test_codex_error_codes_reach_the_job(proj, mgr, fakex, mode, code):
    fakex.mode(mode)
    j = finish(mgr, R.start(proj.name, proj, provider="agy", model=MODEL, manager=mgr, guard_factory=gf, python="python"))
    assert j["state"] == "error" and j["error_code"] == code, (j["error"], j["error_code"])
    if code != "codex_error":                                                                  # a plain error carries what the program said
        assert j["error"] == R.vi(code)
    if code == "codex_auth":
        assert j["error"] == OWNER_SIGNED_OUT


def test_the_usage_limit_reaches_the_job_with_the_time(proj, mgr, fakex):
    fakex.mode("limit")
    j = finish(mgr, R.start(proj.name, proj, provider="agy", model=MODEL, manager=mgr, guard_factory=gf, python="python"))
    assert j["state"] == "error" and j["error_code"] == "codex_rate_limit"
    assert j["error"].startswith("Hạn mức Codex của tài khoản ChatGPT đã hết. Thử lại sau 3 giờ 12 phút"), j["error"]
    assert j["meta"]["retry_after_seconds"] == 11520 and re.fullmatch(r"\d\d:\d\d|\d\d/\d\d \d\d:\d\d", j["meta"]["retry_at"])
