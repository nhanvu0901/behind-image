"""`sources.refresh` (worker srcrefresh): bring the book text of an existing project up to the library's current text.

A project copies its sources when it is made (`projects.create_project`: `source/` and `source/dossier.json`), so a correction of the library's text
(bti/library/textfix.py) never reaches it by itself. `refresh_sources` builds the dossier of the SAME artwork and the SAME work ids again with
`dossiers.build_one`, the way `create_project` does, into a folder of the project, and swaps it in for `source/`:

    1. the old `source/` is moved to `history/sources_<time>/` (the newest KEEP_HISTORY of them are kept), the new one takes its place: two renames under
       the script lock of the project; if the second fails the first is undone, so `source/` is never half written;
    2. when the text the models read changed (the hash of the brief, `endcard.brief_sha`), the outline and the narration as they are now are marked stale
       by their sources (bti/script/sources.py), and the ending card is stale by the same hash;
    3. one batch in the change log (`changes/`, document `sources`; it cannot be undone there: the old folder is in history/).

Nothing else of the project is touched: project.json, picks, regions, voice, storyboard, the outline and the narration themselves. Nothing is written when
the new text is the same as the old (byte for byte). No model is called; the library is only read.
"""
from __future__ import annotations

import hashlib
import shutil
import time
from pathlib import Path

from bti.fsio import atomic_replace

from . import catalogue, config, dossiers

KEEP_HISTORY = 5
HISTORY_PREFIX = "sources_"
BUILD_DIR = ".sources_build"            # inside the project: what build_one writes
NEW_DIR = ".sources_new"                # inside the project: the folder that becomes source/


class RefreshError(Exception):
    """A refusal: `code` (the stable word the page translates), `status` (HTTP), `message` (English) and extra fields for the error body."""

    def __init__(self, code: str, message: str, status: int = 409, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


def _files(folder: Path) -> dict[str, str]:
    """name -> sha1 of every file directly in `folder` ({} when there is none)."""
    if not folder.is_dir():
        return {}
    return {f.name: hashlib.sha1(f.read_bytes()).hexdigest() for f in sorted(folder.iterdir()) if f.is_file()}


def _diff(old: dict[str, str], new: dict[str, str]) -> dict:
    return {"changed": sorted(k for k in old.keys() & new.keys() if old[k] != new[k]), "added": sorted(new.keys() - old.keys()),
            "removed": sorted(old.keys() - new.keys())}


def _work_ids(dossier: dict | None) -> list[str]:
    """The work ids the project was made from: those of its own dossier (`source/dossier.json`, written by create_project)."""
    src = (dossier or {}).get("sources") if isinstance((dossier or {}).get("sources"), list) else []
    out = []
    for s in src:
        wid = s.get("work_id") if isinstance(s, dict) else None
        if isinstance(wid, str) and config.WORK_ID_RE.fullmatch(wid) and wid not in out:
            out.append(wid)
    return out


def _remove(p: Path) -> None:
    """Remove a working folder of this module inside the project (never anything else)."""
    if p.name in (BUILD_DIR, NEW_DIR) and p.is_dir():
        shutil.rmtree(p, ignore_errors=True)


def _order(p: Path) -> tuple[str, int]:
    """`sources_<time>` and `sources_<time>-<n>` (two in one second) in the order they were made."""
    stamp, _, n = p.name[len(HISTORY_PREFIX):].partition("-")
    return stamp, int(n) if n.isdigit() else 0


def _prune(history: Path) -> None:
    olds = sorted((p for p in history.glob(HISTORY_PREFIX + "*") if p.is_dir() and not p.is_symlink()), key=_order)
    for p in olds[: max(0, len(olds) - KEEP_HISTORY)]:
        shutil.rmtree(p, ignore_errors=True)


def refresh_sources(d: Path, *, actor: str = "human") -> dict:
    """Rebuild `source/` of the project folder `d` from the library (see the module doc). Raises RefreshError (nothing written) when the project
    is not made from the library, a work of it is not in the library any more, or its files cannot be read. -> {changed, text_changed, files,
    stale, history, batch, brief_sha, from_brief_sha}."""
    from bti.script import endcard, sources as srcmod, store
    from bti.script.brief import build_brief

    d = Path(d)
    try:
        proj = store.read_object(d / "project.json", "project") or {}
        dossier = store.read_object(d / "source" / "dossier.json", "source")
    except store.DocumentCorrupt as e:
        raise RefreshError("document_corrupt", str(e), data_error=e.what)
    key = proj.get("artwork_key")                      # what create_project writes: a project made by hand has none
    wids = _work_ids(dossier)
    if not isinstance(key, str) or not key or not wids:
        raise RefreshError("sources_no_library", "this project is not made from a painting of the library (project.json has no artwork_key, or its "
                                                 "dossier no work ids), so its sources cannot be taken from the library again")
    missing = []
    for wid in wids:
        bid, n = wid.split("/")
        if catalogue.load_work(bid, int(n)) is None:
            missing.append(wid)
    if missing:
        raise RefreshError("sources_work_missing", "these works of the project are not in the library any more: " + ", ".join(missing), missing=missing)

    try:
        old_sha = endcard.brief_sha(build_brief(d))
    except Exception:       # noqa: BLE001 - an old source that cannot be read is replaced, and counts as changed text
        old_sha = None
    build, new = d / BUILD_DIR, d / NEW_DIR
    _remove(build)
    _remove(new)
    try:
        doc = dossiers.build_one(key, {"works": wids}, out_dir=build)
        got = [s["work_id"] for s in doc["sources"]]
        if sorted(got) != sorted(wids):
            raise RefreshError("sources_work_missing", "the library gave other works than the project's: " + ", ".join(sorted(set(wids) ^ set(got))),
                               missing=sorted(set(wids) - set(got)))
        new.mkdir()
        for s in doc["sources"]:                         # the layout of create_project: the texts beside dossier.json, `file` their own name
            base = Path(s["file"]).name
            shutil.copyfile(build / s["file"], new / base)
            s["file"] = base
        catalogue.write_json(new / "dossier.json", doc)
    except BaseException:
        _remove(build)
        _remove(new)
        raise
    _remove(build)

    old_files, new_files = _files(d / "source"), _files(new)
    if old_files == new_files:
        _remove(new)
        return {"changed": False, "text_changed": False, "files": _diff(old_files, new_files), "stale": [], "history": None, "batch": None,
                "brief_sha": old_sha, "from_brief_sha": old_sha}

    history = d / "history"
    with store.script_lock(d):
        history.mkdir(exist_ok=True)
        name = HISTORY_PREFIX + time.strftime("%Y%m%dT%H%M%S")
        n = 0
        while (history / name).exists():
            n += 1
            name = HISTORY_PREFIX + time.strftime("%Y%m%dT%H%M%S") + "-%d" % n
        kept = history / name
        if (d / "source").exists():
            atomic_replace(d / "source", kept)
        try:
            atomic_replace(new, d / "source")
        except OSError:
            if kept.exists() and not (d / "source").exists():
                atomic_replace(kept, d / "source")       # put the old folder back: the project keeps the text it had
            _remove(new)
            raise
        files = _diff(old_files, new_files)
        try:
            new_sha = endcard.brief_sha(build_brief(d))
        except Exception:       # noqa: BLE001 - a new text the brief cannot read: the documents count as stale
            new_sha = None
        text_changed = new_sha is None or old_sha != new_sha
        stale: list[str] = []
        if text_changed:
            o, nar = store.load_outline(d), store.load_narration(d)
            srcmod.mark(d, by=actor, from_sha=old_sha, to_sha=new_sha or "", outline=o, narration=nar, history="history/" + name, files=files)
            stale = [k for k, v in (("outline", o), ("narration", nar)) if v is not None]
    _prune(history)
    batch = _log(d, actor, files, old_files, new_files, old_sha, new_sha, "history/" + name, text_changed, stale)
    return {"changed": True, "text_changed": text_changed, "files": files, "stale": stale, "history": "history/" + name, "batch": batch,
            "brief_sha": new_sha, "from_brief_sha": old_sha}


def _log(d: Path, actor: str, files: dict, old_files: dict, new_files: dict, old_sha, new_sha, history: str, text_changed: bool, stale: list[str]) -> str | None:
    """One batch of the change log (document `sources`): what changed, where the old folder is. Never fails the refresh."""
    from bti.ops.log import ChangeLog
    from bti.script.store import now_iso
    what = []
    for k, verb in (("changed", "đổi chữ"), ("added", "thêm"), ("removed", "bỏ")):
        what += [{"target": {"file": f}, "time": None, "what": "Nguồn %s: %s" % (f, verb)} for f in files[k]]
    record = {"doc": "sources", "time": now_iso(), "actor": actor,
              "note": "Cập nhật nguồn sách từ thư viện" + ("; dàn ý và lời dẫn cần viết lại" if stale else "") + " (bản cũ: %s)" % history,
              "ops": [{"op": "refresh_sources"}], "applied": 1, "changes": what, "created": {"shots": [], "overlays": [], "assets": [], "refs": {}},
              "rev_before": old_sha, "rev_after": new_sha, "touched": [], "undo_of": None, "scope": None,
              "text_changed": text_changed, "stale": stale, "history": history}
    try:
        return ChangeLog(d).write(record, {"brief_sha": old_sha, "files": old_files}, {"brief_sha": new_sha, "files": new_files})
    except OSError:
        return None
