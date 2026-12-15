"""A fake `codex` (the Codex command line) for the tests of brief 4.5, part A. It is NOT a recording: the real program was not available
when this was written, so the shapes follow the Codex documentation of 2026-12 (`codex exec --json` prints one JSON event per line:
`thread.started`, `turn.started`, `item.started` / `item.completed`, `turn.completed`, `turn.failed`, `error`; `codex login status`
exits 0 when signed in). Behaviour is set by the file `mode` next to this script and the file `cfg.json` (both written by the tests).
Every start is logged to `calls.jsonl` (argv, cwd, the NAMES of the environment variables, what came in on standard input).

  codex exec --help                      lists the required options (omits --json in `old_cli` and the bypass flag in `no_bypass`)
  codex login status                     exit 0; mode `signed_out`: exit 1
  codex exec ... --output-last-message <file> -            one call: the whole of stdin is the prompt
  codex exec ... <message>                                 an agent turn in the folder of --cd; the program ends after the turn
  codex exec ... resume <thread_id> -                      the next turn of that session, its message on stdin
"""
import json
import os
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
mode = open(os.path.join(here, "mode")).read().strip() if os.path.exists(os.path.join(here, "mode")) else "ok"
cfg = json.load(open(os.path.join(here, "cfg.json"))) if os.path.exists(os.path.join(here, "cfg.json")) else {}
args = sys.argv[1:]
THREAD = "0199a213-81c0-7800-8aa1-bbab2a035a53"
LIMIT_TEXT = "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro) or try again in 3 hours 12 minutes."


def log(extra=None):
    d = {"argv": args, "cwd": os.getcwd(), "env": sorted(os.environ)}
    d.update(extra or {})
    with open(os.path.join(here, "calls.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(d) + "\n")


def emit(ev):
    print(json.dumps(ev), flush=True)


def item(n, kind, when="item.completed", **kw):
    emit({"type": when, "item": dict({"id": "item_%d" % n, "type": kind}, **kw)})


def start_child():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.path.join(here, "pids"), "w").write("%d %d" % (os.getpid(), child.pid))


def sleep_with_child():
    start_child()
    time.sleep(60)


HELP = """Run Codex non-interactively

Usage: codex exec [OPTIONS] [PROMPT] [COMMAND]

Commands:
  resume  Resume a previous session by id or pick the most recent with --last

Arguments:
  [PROMPT]  Initial instructions for the agent. If not provided as an argument (or if `-` is used), instructions are read from stdin

Options:
  -c, --config <key=value>             Override a configuration value
  -i, --image <FILE>...                Optional image(s) to attach to the initial prompt
  -m, --model <MODEL>                  Model the agent should use
  -s, --sandbox <SANDBOX_MODE>         Select the sandbox policy [possible values: read-only, workspace-write, danger-full-access]
      --dangerously-bypass-approvals-and-sandbox  Skip approvals and run without sandboxing
  -C, --cd <DIR>                       Tell the agent to use the specified directory as its working root
      --skip-git-repo-check            Allow running Codex outside a Git repository
      --json                           Print events to stdout as JSONL
  -o, --output-last-message <FILE>     Specifies file where the last message from the agent should be written
"""

if args[:2] == ["exec", "--help"]:
    log()
    omitted = {"old_cli": "--json", "no_bypass": "--dangerously-bypass-approvals-and-sandbox"}.get(mode)
    print("\n".join(line for line in HELP.splitlines() if not omitted or omitted not in line))
    sys.exit(0)

if args[:2] == ["login", "status"]:
    log()
    if mode == "signed_out":
        sys.stderr.write("Not logged in\n")
        sys.exit(1)
    if mode == "auth_slow":
        sleep_with_child()
    print("Logged in using ChatGPT")
    sys.exit(0)

if args[:1] != ["exec"]:
    log()
    sys.stderr.write("error: unrecognized subcommand\n")
    sys.exit(2)


def opt(name):
    return args[args.index(name) + 1] if name in args else None


resumed = "resume" in args
message = args[-1]
stdin_text = None
if message == "-":
    if mode == "never_reads":
        time.sleep(60)
    stdin_text = sys.stdin.buffer.read().decode("utf-8")
    message = stdin_text
else:
    try:
        left = sys.stdin.buffer.read()          # standard input must be closed (or empty): a prompt argument plus piped text would be "extra context"
    except (OSError, ValueError):
        left = b""
    stdin_text = left.decode("utf-8", "replace") if left else None
base_log = {"stdin_len": None if stdin_text is None else len(stdin_text), "stdin_head": (stdin_text or "")[:80], "stdin_tail": (stdin_text or "")[-80:],
            "resumed": resumed}

# ------------------------------------------------------------------------------------------------ failures both uses share
def fail_modes():
    if mode in ("not_signed_in", "auth"):
        emit({"type": "error", "message": "Not logged in. Run `codex login` to sign in."})
        sys.exit(1)
    if mode in ("limit", "limit_no_time"):
        emit({"type": "thread.started", "thread_id": THREAD})
        emit({"type": "turn.started"})
        emit({"type": "turn.failed", "error": {"message": LIMIT_TEXT if mode == "limit" else "You've hit your usage limit."}})
        sys.exit(1)
    if mode == "wrong_model":
        emit({"type": "thread.started", "thread_id": THREAD})
        emit({"type": "turn.started"})
        emit({"type": "error", "message": "The model `%s` does not exist or you do not have access to it." % opt("-m")})
        emit({"type": "turn.failed", "error": {"message": "The model `%s` does not exist or you do not have access to it." % opt("-m")}})
        sys.exit(1)
    if mode == "error":
        emit({"type": "thread.started", "thread_id": THREAD})
        emit({"type": "turn.started"})
        emit({"type": "turn.failed", "error": {"message": cfg.get("text", "stream disconnected before completion")}})
        sys.exit(1)
    if mode == "stderr_only":
        sys.stderr.write(cfg.get("text", "Not logged in") + "\n")
        sys.exit(1)
    if mode in ("silent_fail", "noresult"):
        sys.exit(1)
    if mode == "slow":
        emit({"type": "thread.started", "thread_id": THREAD})
        emit({"type": "turn.started"})
        sleep_with_child()


# ------------------------------------------------------------------------------------------------ one call
if "--output-last-message" in args:
    log(base_log)
    fail_modes()
    answer = cfg.get("answer", "FINAL SCRIPT\n\n## c01 COLD OPEN\nHello there.\n")
    if mode == "garbage":
        print("not json at all")
        sys.exit(0)
    emit({"type": "thread.started", "thread_id": THREAD})
    emit({"type": "turn.started"})
    item(0, "reasoning", text="Thinking about the script")
    if mode == "writes":
        open("leak.txt", "w").write("x")
        item(1, "file_change", changes=[{"path": "leak.txt", "kind": "add"}], status="completed")
    if mode == "searched":
        item(1, "web_search", query="arnolfini portrait")
    if mode == "ran_command":                 # a read-only look around is not a tool the answer is refused for
        item(1, "command_execution", command="ls", aggregated_output="", exit_code=0, status="completed")
    if mode == "empty":
        answer = "  "
    item(2, "agent_message", text=answer)
    out_file = opt("--output-last-message")
    if out_file and mode != "no_file":
        open(out_file, "w", encoding="utf-8").write(answer)
    emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 0, "output_tokens": 40}})
    sys.exit(0)

# ------------------------------------------------------------------------------------------------ an agent turn in a folder
tf = os.path.join(here, "turns")
turn = int(open(tf).read()) if os.path.exists(tf) else 0
log(dict(base_log, turn=turn))
with open(os.path.join(here, "prompts.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(message) + "\n")

if resumed and mode in ("resume_unsupported", "resume_fails"):
    sys.stderr.write("error: unexpected argument 'resume' found\n\nUsage: codex exec [OPTIONS] [PROMPT]\n")
    sys.exit(2)
fail_modes()


def write_specs(good=True):
    os.makedirs("out", exist_ok=True)
    for cid, sp in cfg["specs"].items():
        sp = json.loads(json.dumps(sp))
        if not good:
            sp["shots"][1]["technique"] = "NOPE-9"
        open(os.path.join("out", cid + ".json"), "w").write(json.dumps(sp))
    open(os.path.join("out", "notes.md"), "w").write("Fake agent summary\n")


open(tf, "w").write(str(turn + 1))
emit({"type": "thread.started", "thread_id": None if mode == "no_thread" else THREAD})
emit({"type": "turn.started"})
item(0, "reasoning", text="Reading the task")
item(1, "command_execution", "item.started", command="cat TASK.md", status="in_progress")
item(1, "command_execution", command="cat TASK.md", aggregated_output="...", exit_code=0, status="completed")
if mode == "stuck":                           # a session that works on and on: one step after another, never done
    start_child()
    for n in range(2, 400):
        item(n, "command_execution", command="ls", aggregated_output="", exit_code=0, status="completed")
        time.sleep(0.15)
if mode == "search":
    start_child()                             # the child is there before the search shows, so the test can see the whole tree go
    item(2, "web_search", "item.started", query="arnolfini portrait")
    time.sleep(60)
if mode == "tamper":
    open(cfg["victim"], "a").write("\n")
if mode == "turn_failed":
    emit({"type": "turn.failed", "error": {"message": "stream disconnected before completion"}})
    sys.exit(1)
bad_modes = ("bad_then_fixed", "resume_unsupported", "no_thread")
good = not ((mode in bad_modes and turn == 0) or mode in ("always_bad", "resume_fails"))
write_specs(good)
item(2, "file_change", changes=[{"path": "out/c01.json", "kind": "add"}], status="completed")
item(3, "command_execution", "item.started", command="./check", status="in_progress")
item(3, "command_execution", command="./check", aggregated_output="ok", exit_code=0, status="completed")
item(4, "agent_message", text="done")
emit({"type": "turn.completed", "usage": {"input_tokens": 24763, "cached_input_tokens": 24448, "output_tokens": 122}})
sys.exit(0)
