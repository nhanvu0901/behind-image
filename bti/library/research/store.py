"""Research runs on disk, and the index of the accepted ones.

    library/research/<key>/run-<yyyymmdd>-<n>/
        run.json          the run: identity, who started it, state, passes, gate answers, calls and cost, warnings, question, words
        picture.<ext>     the picture of the whole work, as found or given
        picture.md        what our model saw on it (pass 0)
        crops/            enlarged parts of it (pass 0)
        pages/P01.json    every page read (address, title, publisher, date read, how it was found, text)
        gate.json         the gate's answers and the plan of further searches (pass 1)
        overview.json     the one deep research call's answer (pass 3): used only for addresses and disputes
        text.md           the text as written (pass 4)
        check.json        the check's findings (pass 5)
        cut.md            what the check cut, with the reason
        final.md          the text after the cuts: what an accept puts into the library
    library/research/index.json   {artwork key: the accepted run and what the library needs of it}
    library/research/_jobs/       the long jobs of the library (bti.longjob, scope "library")

A run's id is `<key>--<run>` (`arnolfini-portrait--run-20261215-1`). Nothing here is part of the library until `accept` (bti.library.research.library).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from bti.fsio import atomic_replace
from bti.library import config

KEY_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
RUN_RE = re.compile(r"run-\d{8}-\d{1,3}")
RID_RE = re.compile(r"([a-z0-9][a-z0-9-]{0,79})--(run-\d{8}-\d{1,3})")
PAGE_RE = re.compile(r"P\d{2}")
STATUSES = ("running", "rerun", "needs_owner", "ready", "accepted", "rejected", "replaced", "not_enough_material", "failed", "cancelled")
FINAL_STATUSES = ("accepted", "rejected", "replaced")
_LOCK = threading.RLock()


class ResearchError(Exception):
    """A refusal with an API code (`research_not_found`, ...); the API turns it into its error."""

    def __init__(self, code: str, detail: str, status: int = 422, **extra):
        super().__init__(detail)
        self.code, self.detail, self.status, self.extra = code, detail, status, extra


def root() -> Path:
    return config.LIB_DIR / "research"


def index_path() -> Path:
    return root() / "index.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def lock():
    with _LOCK:
        yield


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    atomic_replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    atomic_replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------------------------------------------------------- runs
def parse_id(rid: str) -> tuple[str, str]:
    m = RID_RE.fullmatch(str(rid or ""))
    if not m:
        raise ResearchError("research_not_found", "No research run has this id.", 404)
    return m.group(1), m.group(2)


def run_dir(rid: str) -> Path:
    key, run = parse_id(rid)
    return root() / key / run


def new_run(key: str, identity: dict, *, actor: str, artwork_key: str | None, note: str | None = None) -> dict:
    """Make the folder of a new run of `key` and its first run.json (state `running`)."""
    if not KEY_RE.fullmatch(key or ""):
        raise ResearchError("invalid_field", "The research key is not valid.", field="key")
    with lock():
        day = time.strftime("%Y%m%d", time.gmtime())
        base = root() / key
        base.mkdir(parents=True, exist_ok=True)
        n = 1
        while (base / f"run-{day}-{n}").exists():
            n += 1
        folder = base / f"run-{day}-{n}"
        folder.mkdir()
        run = {
            "id": f"{key}--run-{day}-{n}", "key": key, "run": f"run-{day}-{n}", "status": "running", "pass": "look",
            "identity": identity, "artwork_key": artwork_key, "actor": actor, "note": note,
            "started_at": now_iso(), "updated_at": now_iso(), "job_id": None,
            "passes": {}, "gate": None, "ledger": None, "warnings": [], "question": None, "answers": [],
            "picture": None, "words": 0, "picture_words": 0, "sources": [], "cut": [], "error": None, "kind": None,
            "accepted": None, "rejected": None, "history": [],
        }
        save(run)
        return run


def load(rid: str) -> dict:
    f = run_dir(rid) / "run.json"
    run = read_json(f)
    if not isinstance(run, dict) or run.get("id") != rid:
        raise ResearchError("research_not_found", "No research run has this id.", 404)
    return run


def save(run: dict) -> dict:
    run["updated_at"] = now_iso()
    write_json(run_dir(run["id"]) / "run.json", run)
    return run


def update(rid: str, fn) -> dict:
    """Read, change with `fn(run)`, write, under the lock."""
    with lock():
        run = load(rid)
        fn(run)
        return save(run)


def all_runs() -> list[dict]:
    out = []
    base = root()
    if not base.is_dir():
        return out
    for key_dir in sorted(base.iterdir()):
        if not key_dir.is_dir() or key_dir.is_symlink() or not KEY_RE.fullmatch(key_dir.name):
            continue
        for run_folder in sorted(key_dir.iterdir()):
            if run_folder.is_dir() and RUN_RE.fullmatch(run_folder.name):
                run = read_json(run_folder / "run.json")
                if isinstance(run, dict) and run.get("id") == f"{key_dir.name}--{run_folder.name}":
                    out.append(run)
    return sorted(out, key=lambda r: r.get("started_at") or "", reverse=True)


def runs_of(key: str) -> list[dict]:
    return [r for r in all_runs() if r.get("key") == key]


# ---------------------------------------------------------------------------------------------------------------- the index of accepted runs
def index() -> dict:
    d = read_json(index_path(), {})
    return d if isinstance(d, dict) else {}


def set_index(key: str, entry: dict | None) -> None:
    with lock():
        d = index()
        if entry is None:
            d.pop(key, None)
        else:
            d[key] = entry
        write_json(index_path(), dict(sorted(d.items())))


# ---------------------------------------------------------------------------------------------------------------- pages
def page_path(rid: str, page_id: str) -> Path:
    if not PAGE_RE.fullmatch(page_id or ""):
        raise ResearchError("research_page_not_found", "No stored page has this number.", 404)
    return run_dir(rid) / "pages" / f"{page_id}.json"


def pages(rid: str) -> list[dict]:
    d = run_dir(rid) / "pages"
    out = []
    for f in sorted(d.glob("P*.json")) if d.is_dir() else []:
        p = read_json(f)
        if isinstance(p, dict) and PAGE_RE.fullmatch(str(p.get("id") or "")):
            out.append(p)
    return out
