"""The fake `codex` executable for tests (brief 4.5 part A): how to put it on a temporary path, and how to tell that a process no longer runs.
Shared by tests/script, tests/draft, tests/picks and tests/settings (those add this folder to `sys.path`). No real Codex, no model call."""
import json
import os
import stat
import sys
import time
from pathlib import Path

from bti.script import models as models_mod
from bti.script.providers import codex as cx

HERE = Path(__file__).resolve().parent
THREAD = "0199a213-81c0-7800-8aa1-bbab2a035a53"                                      # the session id the fake reports


def install_fake(d: Path, monkeypatch):
    """Put the fake `codex` in `d` and point the app at it. Shared with tests/draft, tests/picks and tests/settings."""
    d.mkdir(exist_ok=True)
    src = (HERE / "fake_codex.py").read_text(encoding="utf-8")
    script = d / "fake_codex.py"
    script.write_text(src, encoding="utf-8")
    if os.name == "nt":                                                             # no shebang there: a .cmd launcher
        exe = d / "codex.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = d / "codex"
        exe.write_text(f"#!{sys.executable}\n" + src, encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    (d / "cfg.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("BTI_CODEX_BIN", str(exe))
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    cx._HELP_OK.clear()
    models_mod.reset_cache()

    class F:
        dir = d
        exe_path = str(exe)

        def mode(self, m, **cfg):
            (d / "mode").write_text(m)
            c = json.loads((d / "cfg.json").read_text(encoding="utf-8"))
            c.update(cfg)
            (d / "cfg.json").write_text(json.dumps(c), encoding="utf-8")

        def calls(self, kind=None):
            p = d / "calls.jsonl"
            rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []
            if kind in ("call", "run"):                                             # the model calls only (not --help, not login status)
                rows = [r for r in rows if r["argv"][:1] == ["exec"] and "--help" not in r["argv"]]
            return rows

        def prompts(self):
            p = d / "prompts.jsonl"
            return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []

        def pids(self):
            for _ in range(100):
                p = d / "pids"
                if p.is_file() and len(p.read_text().split()) == 2:
                    return [int(x) for x in p.read_text().split()]
                time.sleep(0.05)
            raise AssertionError("the fake never started its child")
    f = F()
    f.mode("ok")
    return f


def gone(pid: int) -> bool:
    """The process no longer runs (a killed process nobody has reaped yet still has a pid: it counts as gone)."""
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    return os.path.isdir("/proc") and not os.path.exists(f"/proc/{pid}")
