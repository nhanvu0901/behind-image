"""The book sources of a project changed under its outline and narration (worker srcrefresh): the record `sources.refresh` writes, and the one
rule that says which of the two documents are now written from other sources than the project has.

    projects/<pid>/script/sources_refresh.json   {schema, at, by, from_brief_sha, to_brief_sha, outline_rev, narration_rev, history, files}

A refresh that changes the source text (the hash of the brief, `endcard.brief_sha`, is not the same any more) records the revisions the outline and the
narration had at that moment. A document is STALE BY ITS SOURCES while its revision is still that one: it was planned or written from the old text. Writing
it again (the model, a paste, an edit by the owner) gives it another revision, and it is no longer stale. Nothing else changes: the approvals stay as they
are (`store.narration_approval` is the rule of an approval), the state answer makes `outline.generate` and `narration.generate` advance for a stale
document and keeps their approval actions from advancing, so the automatic run writes them again (bti/editor/state_api.py). The ending card needs no
record: it is stale by the hash of its brief (bti/script/endcard.py).
"""
from __future__ import annotations

from pathlib import Path

from .store import DocumentCorrupt, Narration, Outline, now_iso, read_object, script_dir, write_json_atomic

SCHEMA = "bti.sources_refresh/1"
FILE = "sources_refresh.json"


def record_path(pdir: Path) -> Path:
    return script_dir(Path(pdir)) / FILE


def read(pdir: Path) -> dict | None:
    """The record of the last refresh that changed the text, None when there is none (or it cannot be read: then nothing counts as stale)."""
    try:
        rec = read_object(record_path(pdir), "script")
    except DocumentCorrupt:
        return None
    return rec if isinstance(rec, dict) and rec.get("schema") == SCHEMA else None


def mark(pdir: Path, *, by: str, from_sha: str | None, to_sha: str, outline: Outline | None, narration: Narration | None, history: str,
         files: dict) -> dict:
    """Record that the source text changed: the outline and the narration as they are now are stale by their sources."""
    rec = {"schema": SCHEMA, "at": now_iso(), "by": by, "from_brief_sha": from_sha, "to_brief_sha": to_sha,
           "outline_rev": outline.rev() if outline is not None else None, "narration_rev": narration.rev() if narration is not None else None,
           "history": history, "files": files}
    p = record_path(pdir)
    p.parent.mkdir(exist_ok=True)
    write_json_atomic(p, rec, levels=0)
    return rec


def stale(pdir: Path, outline: Outline | None, narration: Narration | None, rec: dict | None = None) -> dict:
    """{"outline": bool, "narration": bool, "at": time of the refresh | None}: which documents are still the ones the last text change found."""
    rec = read(pdir) if rec is None else rec
    if not rec:
        return {"outline": False, "narration": False, "at": None}
    o = bool(outline is not None and rec.get("outline_rev") and outline.rev() == rec["outline_rev"])
    n = bool(narration is not None and rec.get("narration_rev") and narration.rev() == rec["narration_rev"])
    return {"outline": o, "narration": n, "at": rec.get("at")}
