"""The Codex provider (`codex exec`, brief 4.5 part A), against a FAKE `codex` executable on a temporary path (tests/script/fake_codex.py).
No network, no real Codex, no model call. The fake is NOT a recording: it follows the documented shapes (see its docstring)."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest
from codex_testkit import gone, install_fake  # (the fake `codex` on a temporary path, shared with tests/draft, tests/picks and tests/settings)

from bti.script import generate, models as models_mod
from bti.script.providers import ProviderError, codex as cx, get_provider
from bti.script.runner import ScriptJobs

HERE = Path(__file__).resolve().parent
MODEL = "codex:gpt-6.2-sol@medium"
SPEC = {"id": MODEL, "provider": "codex", "model": "gpt-6.2-sol", "effort": "medium"}
OWNER_SIGNED_OUT = "Codex trên máy chủ chưa đăng nhập. Hãy đăng nhập một lần trên máy chủ bằng lệnh `codex login`, rồi thử lại."


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    return install_fake(tmp_path / "bin", monkeypatch)


def call(**kw):
    return get_provider("codex")(SPEC, "SYS TEXT", "USER TEXT", timeout=kw.pop("timeout", 20), **kw)


# ------------------------------------------------------------------------------------------------ the id family
@pytest.mark.parametrize("model_id,parsed", [("codex:gpt-6.2-sol@medium", ("gpt-6.2-sol", "medium")), ("codex:gpt-5-codex@high", ("gpt-5-codex", "high")),
                                             ("codex:o4@minimal", ("o4", "minimal")), ("codex:a@xhigh", ("a", "xhigh")), ("codex:x_y@low", ("x_y", "low"))])
def test_the_family_parser_accepts_model_and_effort(model_id, parsed):
    assert cx.parse_model_id(model_id) == parsed and cx.is_codex_id(model_id)
    assert cx.make_model_id(*parsed) == model_id


@pytest.mark.parametrize("bad", ["codex:gpt-6.2-sol", "codex:@high", "codex:x@ultra", "codex:x@max", "codex: x@high", "codex:x y@high", "codex:-x@high",
                                 "codex:x@high ", "Codex:x@high", "codex:x@high@low", "claude:x@high", "agy:x", "gpt-6.2-sol", "", None, 7,
                                 "codex:x;rm@high", 'codex:x"@high', "codex:" + "a" * 81 + "@high"])
def test_the_family_parser_refuses_everything_else(bad):
    assert cx.parse_model_id(bad) is None and not cx.is_codex_id(bad)


def test_the_command_switches_web_search_off_and_names_no_key_or_other_provider():
    cmd = cx.build_command("codex", "gpt-6.2-sol", "medium", "/work", "/side/answer.txt")
    assert cmd == ["codex", "exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=medium", "-c", "web_search=disabled",
                   "--dangerously-bypass-approvals-and-sandbox",
                   "--skip-git-repo-check", "--cd", "/work", "--json", "--output-last-message", "/side/answer.txt", "-"]
    for never in ("--search", "--sandbox", "--full-auto", "--yolo", "danger-full-access", "--oss", "--profile", "--add-dir"):
        assert never not in cmd, never
    assert not any("api_key" in a.lower() or "base_url" in a.lower() or "model_provider" in a.lower() for a in cmd)


# ------------------------------------------------------------------------------------------------ one call
def test_success_and_what_the_program_was_given(fake, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    monkeypatch.setenv("CODEX_API_KEY", "must-not-leak")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("CODEX_HOME", "/somewhere/codex-home")
    seen = []
    assert call(on_progress=seen.append) == "FINAL SCRIPT\n\n## c01 COLD OPEN\nHello there.\n" and seen == [1.0]
    (c,) = fake.calls("call")
    a = c["argv"]
    assert a[:8] == ["exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=medium", "-c", "web_search=disabled",
                     "--dangerously-bypass-approvals-and-sandbox"]
    assert "--skip-git-repo-check" in a and "--json" in a and a[-1] == "-"
    assert c["stdin_head"].startswith("SYS TEXT\n\nUSER TEXT") and "USER TEXT" not in " ".join(a)       # the prompt goes through stdin, never as an argument
    assert not {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"} & set(c["env"]) and "CODEX_HOME" in c["env"] and "PATH" in c["env"]
    assert not cx.LOCK.locked()


def test_runs_in_an_empty_temp_folder_outside_the_repo_and_removes_it_with_the_prompt(fake):
    call()
    (c,) = fake.calls("call")
    work, repo = Path(c["cwd"]), HERE.parent.parent
    assert not work.exists() and repo not in work.parents and work != repo
    a = c["argv"]
    assert Path(a[a.index("--cd") + 1]) == work
    side = Path(a[a.index("--output-last-message") + 1]).parent
    assert side != work and not side.exists()                                         # the folder that held the owner's text is gone


def test_the_answer_is_read_from_the_stream_when_the_file_was_not_written(fake):
    fake.mode("no_file", answer="Chữ có dấu: Việt Nam.\n")
    assert call() == "Chữ có dấu: Việt Nam.\n"


def test_a_read_only_command_is_not_a_reason_to_refuse_the_answer(fake):
    fake.mode("ran_command")
    assert call().startswith("FINAL SCRIPT")


def test_not_signed_in_is_an_auth_error_with_the_owners_sentence(fake):
    fake.mode("not_signed_in")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "auth" and e.value.code == "codex_auth" and e.value.message == OWNER_SIGNED_OUT


def test_a_refused_model_name_is_a_config_error(fake):
    fake.mode("wrong_model")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "config" and e.value.code == "codex_model"


@pytest.mark.parametrize("text,kind,code", [
    ("You've hit your usage limit. Upgrade to Pro or try again in 3 hours 12 minutes.", "rate_limit", "codex_rate_limit"),
    ("exceeded retry limit, last status: 429 Too Many Requests", "rate_limit", "codex_rate_limit"),
    ("Your access token could not be refreshed because your refresh token was revoked. Please log out and sign in again.", "auth", "codex_auth"),
    ("unexpected status 401 Unauthorized", "auth", "codex_auth"),
    ("The model `gpt-9` does not exist or you do not have access to it.", "config", "codex_model"),
    ("request timed out", "timeout", "codex_timeout"),
    ("stream disconnected before completion", "http", "codex_error"),
    ("", "http", "codex_error"),
])
def test_failure_texts_map_to_the_known_kinds(text, kind, code):
    e = cx.classify(text)
    assert (e.kind, e.code) == (kind, code)


def test_a_failed_turn_is_classified_from_what_the_stream_said(fake):
    fake.mode("error", text="stream disconnected before completion")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "http" and e.value.code == "codex_error" and "stream disconnected" in e.value.message


def test_the_usage_limit_names_the_time_it_opens_again(fake):
    fake.mode("limit")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "rate_limit" and e.value.code == "codex_rate_limit" and e.value.retry_after_seconds == 3 * 3600 + 12 * 60
    assert "Codex" in e.value.message and "3 giờ" in e.value.message


def test_a_usage_limit_without_a_time_says_so_without_inventing_one(fake):
    fake.mode("limit_no_time")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "rate_limit" and e.value.retry_after_seconds is None and "Đợi hết chu kỳ" in e.value.message


@pytest.mark.parametrize("text,seconds", [("try again in 3 hours 12 minutes", 11520), ("Try again in 2 days 4 hours.", 187200), ("try again in 45 seconds", 45),
                                          ("retry after 5 min", 300), ("try again in 1 day", 86400), ("try again later", None), ("", None)])
def test_parse_reset_seconds(text, seconds):
    assert cx.parse_reset_seconds(text) == seconds


@pytest.mark.parametrize("mode,kind,code", [("writes", "http", "codex_error"), ("searched", "http", "codex_error"), ("empty", "empty", "codex_no_result"),
                                            ("garbage", "http", "codex_error"), ("silent_fail", "empty", "codex_no_result")])
def test_output_that_cannot_be_trusted_is_refused(fake, mode, kind, code):
    fake.mode(mode)
    with pytest.raises(ProviderError) as e:
        call()
    assert (e.value.kind, e.value.code) == (kind, code)
    assert not cx.LOCK.locked()


def test_a_failure_written_only_on_stderr_is_still_classified(fake):
    fake.mode("stderr_only", text="Not logged in")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "auth" and e.value.message == OWNER_SIGNED_OUT


@pytest.mark.parametrize(("mode", "missing"), [("old_cli", "--json"), ("no_bypass", "--dangerously-bypass-approvals-and-sandbox")])
def test_an_old_build_without_an_option_is_refused_and_never_run(fake, mode, missing):
    fake.mode(mode)
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "config" and e.value.code == "codex_config"
    assert missing in e.value.message and "npm install -g @openai/codex" in e.value.message
    assert fake.calls("call") == []


def test_a_missing_program_and_a_bad_spec_and_the_safety_switch(fake, monkeypatch):
    with pytest.raises(ProviderError) as e:
        get_provider("codex")({"id": "x", "provider": "codex", "model": "gpt 6", "effort": "medium"}, "", "U", timeout=5)
    assert e.value.kind == "config" and e.value.code == "codex_model"
    with pytest.raises(ProviderError) as e:
        get_provider("codex")({"id": "x", "provider": "codex", "model": "gpt-6.2-sol", "effort": "max"}, "", "U", timeout=5)
    assert e.value.code == "codex_model"
    monkeypatch.setenv("BTI_CODEX_BIN", "")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "config" and e.value.code == "codex_missing"
    assert "npm install -g @openai/codex" in e.value.message and "codex login" in e.value.message
    monkeypatch.setenv("BTI_CODEX_BIN", fake.exe_path)
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    with pytest.raises(ProviderError) as e:
        call()
    assert e.value.kind == "real_models_off" and fake.calls("call") == []


def test_cancel_kills_the_program_and_its_children(fake):
    fake.mode("slow")
    ev, box = threading.Event(), {}

    def run():
        try:
            call(cancel=ev, timeout=60)
        except ProviderError as e:
            box["e"] = e
    t = threading.Thread(target=run)
    t.start()
    parent, child = fake.pids()
    assert not gone(parent) and not gone(child)
    ev.set()
    t.join(10)
    assert box["e"].kind == "cancelled"
    time.sleep(0.3)
    assert gone(parent) and gone(child)                                              # the whole tree, not only the parent
    assert not cx.LOCK.locked()


def test_the_time_limit_kills_the_tree(fake):
    fake.mode("slow")
    t0 = time.time()
    with pytest.raises(ProviderError) as e:
        call(timeout=2)
    assert e.value.kind == "timeout" and time.time() - t0 < 20 and e.value.code == "codex_timeout"
    parent, child = fake.pids()
    time.sleep(0.3)
    assert gone(parent) and gone(child)
    assert not cx.LOCK.locked()


def test_a_60000_character_prompt_reaches_the_program_whole(fake):
    big = "đ" * 30000 + "x" * 30000
    get_provider("codex")(SPEC, "", big, timeout=20)
    (c,) = fake.calls("call")
    assert c["stdin_len"] == 60000 and c["stdin_tail"].endswith("x" * 80)


def test_cancel_interrupts_while_the_program_has_not_read_its_input(fake):
    fake.mode("never_reads")
    ev = threading.Event()
    threading.Timer(0.5, ev.set).start()
    t0 = time.time()
    with pytest.raises(ProviderError) as e:
        call(cancel=ev, timeout=60)
    assert e.value.kind == "cancelled" and time.time() - t0 < 5


def test_one_call_at_a_time(fake):
    assert cx.LOCK.acquire(blocking=False)
    try:
        ev = threading.Event()
        threading.Timer(0.5, ev.set).start()
        with pytest.raises(ProviderError) as e:
            call(cancel=ev)
        assert e.value.kind == "cancelled" and fake.calls("call") == []
    finally:
        cx.LOCK.release()


def test_no_fallback_to_a_paid_api(fake, tproj, monkeypatch):
    """A Codex failure ends the job with an error; no other provider is called."""
    fake.mode("limit")
    import bti.script.providers as P
    seen = []
    orig = P.get_provider
    monkeypatch.setattr(generate, "get_provider", lambda n: (seen.append(n), orig(n))[1])
    jobs = ScriptJobs()
    job = jobs.start("outline", tproj.name, SPEC["id"], lambda j: generate.run_outline(j, tproj, SPEC))
    for _ in range(300):
        if job.state in ("done", "error"):
            break
        time.sleep(0.05)
    assert job.state == "error" and job.error_kind == "rate_limit" and seen == ["codex"]
    assert "3 giờ" in job.error and "Codex" in job.error                             # the owner is told how long, in Vietnamese


def test_the_clean_environment_carries_no_project_variable_and_no_key(monkeypatch):
    bad = ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "FFMPEG_PATH",
           "BTI_PROJECTS", "CLAUDE_CODE_OAUTH_TOKEN")
    for k in bad:
        monkeypatch.setenv(k, "x")
    env = cx.clean_env()
    assert not set(bad) & set(env)
    assert "PATH" in env and env.get("TERM")
    assert cx.clean_env(python="/usr/bin/python3")["BTI_PYTHON"] == "/usr/bin/python3"


# ------------------------------------------------------------------------------------------------ installed and signed in (no model call)
def test_availability_signed_in(fake):
    assert cx.availability() == {"ok": True, "kind": None, "reason": None, "message": None}
    assert [c["argv"] for c in fake.calls()] == [["login", "status"]]                 # one local question, no model call


def test_availability_not_signed_in(fake):
    fake.mode("signed_out")
    a = cx.availability()
    assert a == {"ok": False, "kind": "auth", "reason": "not_signed_in", "message": OWNER_SIGNED_OUT}


def test_availability_not_installed(fake, monkeypatch):
    monkeypatch.setenv("BTI_CODEX_BIN", "")
    a = cx.availability()
    assert a["ok"] is False and a["reason"] == "not_installed" and "npm install -g @openai/codex" in a["message"] and "codex login" in a["message"]


def test_availability_slow_answer_and_the_safety_switch(fake, monkeypatch):
    fake.mode("auth_slow")
    monkeypatch.setattr(cx, "STATUS_TIMEOUT_S", 1)
    a = cx.availability()
    assert a["ok"] is False and a["reason"] == "timeout"
    parent, child = fake.pids()
    time.sleep(0.3)
    assert gone(parent) and gone(child)
    n = len(fake.calls())
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    a = cx.availability()
    assert a["ok"] is False and a["reason"] == "real_models_off" and len(fake.calls()) == n      # the program is not started


# ------------------------------------------------------------------------------------------------ the list of models
def test_resolve_knows_any_well_formed_id_without_starting_the_program(fake):
    spec = models_mod.resolve(MODEL)
    assert spec == {"id": MODEL, "label": "Codex: gpt-6.2-sol (medium)", "provider": "codex", "model": "gpt-6.2-sol", "effort": "medium", "timeout": 900}
    assert models_mod.resolve("codex:gpt-6.2-sol") is None and models_mod.resolve("codex:x@max") is None
    assert fake.calls() == []
    pub = models_mod.public(spec)
    assert pub["enabled"] is True and pub["provider"] == "codex" and pub["paid"] is False and pub["codex"] == {"ok": True, "reason": None}


def test_resolve_folds_in_the_cached_availability_while_it_is_fresh(fake):
    fake.mode("signed_out")
    assert models_mod.codex_status()["reason"] == "not_signed_in"
    spec = models_mod.resolve(MODEL)
    assert spec["unavailable"] == OWNER_SIGNED_OUT and spec["unavailable_reason"] == "not_signed_in"
    pub = models_mod.public(spec)
    assert pub["enabled"] is False and pub["message"] == OWNER_SIGNED_OUT and pub["codex"] == {"ok": False, "reason": "not_signed_in"}


def test_the_answer_is_cached_and_a_failure_for_a_minute(fake):
    assert models_mod.codex_status()["ok"] and models_mod.codex_status()["ok"]
    assert len(fake.calls()) == 1 and models_mod._codex_cache["ttl"] == models_mod.CACHE_SECONDS
    fake.mode("signed_out")
    assert models_mod.codex_status()["ok"]                                            # still the cached answer
    assert models_mod.codex_status(refresh=True)["ok"] is False and models_mod._codex_cache["ttl"] == models_mod.FAIL_SECONDS
    assert len(fake.calls()) == 2


def test_the_tracked_models_file_is_unchanged_by_the_family():
    """Brief 4.5 adds one agent choice, not a models.json entry: the id resolves by its family."""
    raw = models_mod.load_raw()
    assert not [m for m in raw if m["provider"] == "codex"]
    assert "codex" in models_mod.PROVIDERS
