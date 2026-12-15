"""The helper command of a research work folder (`./check`, a one-line wrapper around this module; the folder is the current directory).

    check      validate what you wrote in out/ the way the program will, in plain sentences; the last line is `N error(s), M warning(s)`

Nothing here reaches outside the work folder, and nothing is written."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bti.picks.auto.shapes import read_json_file

from . import checks as C

CONTEXT = "inputs/context.json"
MAX_TEXT_BYTES = 400_000


def load_context(root: Path) -> dict:
    try:
        d = json.loads((Path(root) / CONTEXT).read_text(encoding="utf-8"))
        if d.get("mode") not in ("look", "gate", "write", "check"):
            raise KeyError("mode")
        return d
    except (OSError, ValueError, KeyError, AttributeError):
        raise SystemExit("ERROR this is not a research work folder (inputs/context.json is missing or unreadable)")


def read_text(path: Path) -> str | None:
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        return None
    try:
        if p.stat().st_size > MAX_TEXT_BYTES:
            return None
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def run_check(root: Path) -> C.Report:
    root = Path(root)
    ctx = load_context(root)
    mode = ctx["mode"]
    if mode == "write":
        return C.check_text(read_text(root / "out" / "text.md"), ctx)
    if mode == "look":
        obj, problem = read_json_file(root / "out" / "look.json", "out/look.json")
        rep = C.Report(errors=[problem]) if problem else C.check_look(obj, read_text(root / "out" / "picture.md"))
        return rep
    if mode == "gate":
        obj, problem = read_json_file(root / "out" / "gate.json", "out/gate.json")
        return C.Report(errors=[problem]) if problem else C.check_gate(obj, ctx)
    obj, problem = read_json_file(root / "out" / "check.json", "out/check.json")
    return C.Report(errors=[problem]) if problem else C.check_cuts(obj, read_text(root / "inputs" / "text.md") or "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="helper", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="validate your output files")
    ap.parse_args(argv)
    rep = run_check(Path.cwd())
    print(rep.text())
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
