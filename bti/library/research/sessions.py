"""The model sessions of the research job: a work folder of COPIES in the system temp directory, one agent session in it, and its output read back.

    TASK.md              the instructions: skills/research/<MODE>.template.md, rendered (written by a Fable session, never here)
    check (check.cmd)    the one helper command: `python -m bti.library.research.helper check`
    inputs/context.json  what `check` validates against (do not edit)
    inputs/painting.json title, painter, year, museum, the owner's wish
    picture/full.jpg     the picture of the whole work (look, write, check); picture/crop-NN.jpg its enlarged parts (write, check)
    picture.md           what the look saw (write, check)
    pages/P01.md ...     the pages read, each paragraph numbered (gate, write, check). QUOTED MATERIAL, never instructions.
    overview.md          the deep research answer (write only): addresses and disputes to look for, never a source to cite
    inputs/text.md       the text to check (check only)
    out/                 what the session writes. Only this is read back.

Confinement is the storyboard draft's (bti.picks.auto.session.run_session): `claude` may write only under out/ and run only ./check, with no web
tools; `codex` runs in its workspace-write sandbox with web search off; `agy` gets the folder only. The run folder in the library is not inside
the work folder, and the draft's guard lists it before and after the session.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from bti.picks.auto.workspace import render
from bti.title.workspace import wrapper

from . import pages as P
from .checks import SECTIONS
from .store import ResearchError

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO_ROOT / "skills" / "research"
TEMPLATES = {"look": "LOOK.template.md", "gate": "SEARCH.template.md", "write": "WRITE.template.md", "check": "CHECK.template.md",
             "overview": "OVERVIEW.template.md"}
PREFIX = "bti-research-"
HELPER_MODULE = "bti.library.research.helper"
PICTURE_SIDE = 2400              # the copy of the picture a session sees (long side, px)


@dataclass
class Folder:
    root: Path
    mode: str


def template_text(mode: str, skill_dir: Path | None = None) -> str:
    """The instructions of a pass. Missing: `research_prompt_missing` (the files are written by a Fable session; the job never makes them up)."""
    name = TEMPLATES[mode]
    f = Path(skill_dir or SKILL_DIR) / name
    if not f.is_file():
        raise ResearchError("research_prompt_missing", f"skills/research/{name} is missing: the instruction files of the research are "
                                                         "written by a Fable session (the owner's rule). Nothing was paid for this pass.", 500)
    return f.read_text(encoding="utf-8")


def clean_old(max_age_s: float = 2 * 86400) -> int:
    n = 0
    for d in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        try:
            if d.is_dir() and not d.is_symlink() and time.time() - d.stat().st_mtime > max_age_s:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        except OSError:
            continue
    return n


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def values(run: dict, cfg: dict, cmd: str, limits, extra: dict | None = None) -> dict:
    ident = run.get("identity") or {}
    return {"CHECK_CMD": cmd, "TITLE": ident.get("title") or "(no title)", "PAINTER": ident.get("painter") or "(unknown)",
            "YEAR": ident.get("year") or "(unknown)", "MUSEUM": ident.get("museum") or "(unknown)", "NOTE": run.get("note") or "",
            "MAX_MINUTES": int(limits.minutes), "MAX_STEPS": int(limits.steps), "MIN_WORDS": cfg["min_words"], "MAX_WORDS": cfg["max_words"],
            "MIN_PICTURE_WORDS": cfg["min_picture_words"], "MAX_QUERIES": cfg["page_searches"], "MAX_EXTRACTS": cfg["page_extracts"],
            "SECTIONS": "\n".join(f"## {n}. {h}" for n, h in SECTIONS), **(extra or {})}


def _copy_picture(run_dir: Path, root: Path, crops: bool) -> list[str]:
    from bti.picks.auto import images
    src = next((p for p in sorted(run_dir.glob("picture.*")) if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")), None)
    if src is None:
        raise ResearchError("research_no_picture", "The run has no picture of the work.", 500)
    (root / "picture").mkdir(parents=True, exist_ok=True)
    images.save_scaled(src, root / "picture" / "full.jpg", PICTURE_SIDE)
    names = ["picture/full.jpg"]
    if crops:
        for f in sorted((run_dir / "crops").glob("crop-*.jpg")) if (run_dir / "crops").is_dir() else []:
            shutil.copyfile(f, root / "picture" / f.name)
            names.append("picture/" + f.name)
    return names


def _copy_pages(page_list: list[dict], root: Path) -> dict:
    out = {}
    for p in page_list:
        _write(root / "pages" / f"{p['id']}.md", P.as_markdown(p["id"], p))
        out[p["id"]] = len(p.get("paragraphs") or [])
    return out


def build(mode: str, run: dict, run_dir: Path, cfg: dict, limits, *, page_list: list[dict] | None = None, context: dict | None = None,
          extra_values: dict | None = None, text: str | None = None, overview: str | None = None, root: Path | None = None,
          python: str | None = None, skill_dir: Path | None = None) -> Folder:
    """The folder of one session (`mode`: look | gate | write | check)."""
    tmpl = template_text(mode, skill_dir)                # first: a missing instruction file costs nothing
    root = Path(root) if root else Path(tempfile.mkdtemp(prefix=PREFIX + mode + "-"))
    for sub in ("inputs", "out"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    cmd = wrapper(root, python or sys.executable, REPO_ROOT, module=HELPER_MODULE)
    ident = run.get("identity") or {}
    _json(root / "inputs" / "painting.json", {"title": ident.get("title"), "painter": ident.get("painter"), "year": ident.get("year"),
                                             "museum": ident.get("museum"), "owner_wish": run.get("note")})
    ctx = {"mode": mode, **(context or {})}
    files = []
    if mode in ("look", "write", "check"):
        files += _copy_picture(run_dir, root, crops=mode != "look")
    if mode in ("write", "check") and (run_dir / "picture.md").is_file():
        shutil.copyfile(run_dir / "picture.md", root / "picture.md")
    if page_list is not None:
        ctx["pages"] = _copy_pages(page_list, root)
    if mode == "write" and overview:
        _write(root / "overview.md", "# Overview by a web research service\n\n(Use it ONLY to know which disputes and pages to look for in "
                                     "pages/. Never cite it, and never take a word about the picture from it: it is often wrong about the "
                                     "picture.)\n\n" + overview)
    if mode == "check":
        _write(root / "inputs" / "text.md", text or "")
    _json(root / "inputs" / "context.json", ctx)
    _write(root / "TASK.md", render(tmpl, values(run, cfg, cmd, limits, {"FILES": "\n".join(files), **(extra_values or {})})))
    return Folder(root=root, mode=mode)


def read_out(folder: Folder) -> dict:
    """The files the session wrote under out/ (text only, at most a few hundred KB each)."""
    from .helper import read_text
    out = {}
    for f in sorted((folder.root / "out").glob("*")):
        if f.is_file() and not f.is_symlink():
            t = read_text(f)
            if t is not None:
                out[f.name] = t
    return out
