"""Brief 8: the narration's operations in the project's change log (`bti changes`, `bti undo`), and the voice check of a text change.

A batch of `POST /api/projects/{pid}/narration/ops` that wrote the narration adds one record to the same log the picks and the storyboard use
(`bti.ops.log.ChangeLog`, folder `changes/`), with `doc: "narration"`, the actor, the note, the operations and one `changes` entry per operation
(a Vietnamese sentence, and for `replace_text` the old and the new words, for `set_facts` the ids before and after). The log keeps a copy of the
narration before and after the batch, like the other documents.

The undo of a narration batch puts back only what it changed:
  - a batch of `replace_text` / `set_facts` only: each beat it touched gets back its words and its facts, when that beat is still exactly as the
    batch left it (else `undo_conflict` names the beat); everything else of the narration stays;
  - any other batch (it moved, split, merged, dropped or added beats or chapters): only while the narration is still exactly as the batch left it
    (same revision); then the narration before the batch comes back whole (the approval record stays the current one, the beat counter never
    goes down).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from bti.ops.errors import OpError
from bti.ops.log import ChangeLog, number, valid_batch_id

from . import store
from .ops import TEXT_OPS

BEAT_LOCAL_OPS = ("replace_text", "set_facts")

SENTENCES = {
    "replace_text": "Đoạn {id}: đổi “{old}” thành “{new}”",
    "replace_text_removed": "Đoạn {id}: bỏ “{old}”",
    "set_facts": "Đoạn {id}: dữ kiện {before} → {after}",
    "split": "Đoạn {beat}: tách ở từ {at_word}, phần sau thành đoạn {id}",
    "merge": "Đoạn {beat}: gộp vào đoạn trước ({id})",
    "drop": "Đoạn {beat}: đã bỏ",
    "drop_chapter": "Chương {chapter}: đã bỏ",
    "add_chapter": "Chương {chapter}: đã thêm (chưa có đoạn nào)",
    "order_like_outline": "Các chương: xếp theo thứ tự của dàn ý",
    "insert": "Chương {chapter}: thêm đoạn {id}",
    "move": "Đoạn {beat}: chuyển chỗ",
    "undo_beat": "Đoạn {id}: trở lại như trước khi sửa",
    "undo_whole": "Lời dẫn: trở lại như trước lô {batch}",
}


def _ids(xs: list) -> str:
    return ", ".join(xs) if xs else "(không có)"


def change_of(op: dict, result: dict) -> dict:
    """The `changes` entry of one applied operation."""
    kind = op.get("op")
    if kind == "replace_text":
        key = "replace_text" if result.get("new") else "replace_text_removed"
        return {"target": {"beat": result["id"]}, "time": None, "what": SENTENCES[key].format(**result),
                "old": result["old"], "new": result["new"], "before": result["before"], "after": result["after"]}
    if kind == "set_facts":
        return {"target": {"beat": result["id"]}, "time": None,
                "what": SENTENCES["set_facts"].format(id=result["id"], before=_ids(result["before"]), after=_ids(result["after"])),
                "facts_before": result["before"], "facts_after": result["after"]}
    vals = {k: op.get(k, "") for k in ("beat", "chapter", "at_word")}
    vals["id"] = result.get("id", "")
    target = {"beat": op["beat"]} if op.get("beat") else ({"chapter": op["chapter"]} if op.get("chapter") else {"part": "chapters"})
    return {"target": target, "time": None, "what": SENTENCES.get(str(kind), str(kind)).format(**vals)}


def voice_exists(pdir: Path) -> bool:
    """Whether a voice was made from the narration (its mix or its dry voice, or a voice record that has a built plan)."""
    from bti.voice import files as vfiles
    if vfiles.mix_path(pdir).is_file() or vfiles.dry_path(pdir).is_file():
        return True
    try:
        m = vfiles.read_manifest(pdir)
    except store.DocumentCorrupt:
        return True                       # a voice record is there, even if it cannot be read
    return bool(m and (m.get("plan") or m.get("assembled")))


def voiced(pdir: Path, n: store.Narration, outline: store.Outline | None) -> bool:
    """Brief 8, 1.4: the narration's approval stands AND a voice exists: a text change would make that voice wrong."""
    return bool(store.narration_approval(n, outline)["approved"]) and voice_exists(pdir)


def changes_text(ops: list) -> bool:
    return any(isinstance(o, dict) and o.get("op") in TEXT_OPS for o in ops)


def log_batch(pdir: Path, *, actor: str, note: str, ops: list, changes: list, before: store.Narration, after: store.Narration,
              rev_before: str, rev_after: str, undo_of: str | None = None) -> str | None:
    """Add the record of a batch that wrote the narration. A narration that was written stays written even if the log cannot be (None)."""
    b, a = before.to_dict(), after.to_dict()
    record = {"doc": "narration", "time": store.now_iso(), "actor": actor, "note": note, "ops": ops, "applied": len(ops),
              "changes": changes, "created": {}, "rev_before": rev_before, "rev_after": rev_after,
              "touched": touched(b, a), "undo_of": undo_of, "scope": None}
    try:
        return ChangeLog(pdir).write(record, b, a)
    except OSError:
        return None


def _beats(doc: dict) -> dict[str, tuple[str, dict]]:
    return {bt.get("id"): (c.get("id"), bt) for c in doc.get("chapters") or [] if isinstance(c, dict)
            for bt in c.get("beats") or [] if isinstance(bt, dict)}


def touched(before: dict, after: dict) -> list[str]:
    """The beats (`beat:<id>`) whose chapter, words, facts, pictures, lock or note differ between two narrations, and `chapters` when the
    chapters or the order of the beats differ."""
    bb, ab = _beats(before), _beats(after)
    keys = ["beat:" + k for k in sorted(set(bb) | set(ab)) if bb.get(k) != ab.get(k)]
    shape = lambda d: [(c.get("id"), c.get("title"), [bt.get("id") for bt in c.get("beats") or []]) for c in d.get("chapters") or []]   # noqa: E731
    if shape(before) != shape(after):
        keys.append("chapters")
    return keys


def undo(pdir: Path, batch: str, req: dict) -> dict:
    """Undo one narration batch of the log (see the module text). `req` is the checked undo request (base_rev, actor, note).
    Returns `{"rev", "applied", "batch", "dry_run", "changes", "issues", "created", "undo_of", "narration"}`; raises `OpError`
    (`stale_revision`, `batch_not_found`, `undo_unavailable`, `undo_conflict`) or `VoicedError`."""
    log = ChangeLog(pdir)
    rec = log.get(batch) if valid_batch_id(batch) else None
    if rec is None or rec.get("doc") != "narration":
        raise OpError("batch_not_found", "There is no narration batch %s in the change log of this project." % str(batch)[:40])
    with store.script_lock(pdir):
        cur = store.load_narration(pdir)
        if cur is None:
            raise OpError("undo_conflict", "Batch %s cannot be undone: the project has no narration any more." % batch, conflicts=[])
        rev = cur.rev()
        if rev != req["base_rev"]:
            raise OpError("stale_revision", "base_rev is not the current revision of the narration document.", current_rev=rev)
        both = log.copies(batch)
        if both is None:
            raise OpError("undo_unavailable", "The copies of batch %s were removed when the change log was pruned." % batch)
        before, after = both
        ops = rec.get("ops") or []
        local = bool(ops) and all(isinstance(o, dict) and o.get("op") in BEAT_LOCAL_OPS for o in ops)
        new = store.Narration.from_dict(cur.to_dict())
        changes: list[dict] = []
        if local:
            bb, ab, nb = _beats(before), _beats(after), {}
            for c in new.chapters:
                for bt in c.beats:
                    nb[bt.id] = bt
            ids = [k.partition(":")[2] for k in rec.get("touched") or [] if k.startswith("beat:")]
            later = [r for r in log.records("narration") if number(r["batch"]) > number(batch)]
            conflicts = []
            for bid in ids:
                was, now = ab.get(bid), nb.get(bid)
                if was is None or now is None or now.text != was[1].get("text") or now.facts != (was[1].get("facts") or []):
                    conflicts.append({"thing": {"beat": bid}, "key": "beat:" + bid,
                                      "batches": [r["batch"] for r in later if "beat:" + bid in (r.get("touched") or [])]})
            if conflicts:
                raise OpError("undo_conflict", "Batch %s cannot be undone: beat %s changed since it was applied."
                              % (batch, ", ".join(c["thing"]["beat"] for c in conflicts)), conflicts=conflicts)
            for bid in ids:
                old = bb.get(bid)
                if old is None:
                    continue
                nb[bid].text, nb[bid].facts = old[1].get("text") or "", list(old[1].get("facts") or [])
                changes.append({"target": {"beat": bid}, "time": None, "what": SENTENCES["undo_beat"].format(id=bid),
                                "old": ab[bid][1].get("text"), "new": old[1].get("text")})
        else:
            if rev != rec.get("rev_after"):
                raise OpError("undo_conflict", "Batch %s cannot be undone: it changed the structure of the narration and the narration changed "
                              "since (only the latest structural change can be undone, and only while nothing changed after it)." % batch,
                              conflicts=[{"thing": {"part": "narration"}, "key": "chapters", "batches": []}])
            new = store.Narration.from_dict(before)
            new.approval = cur.approval
            new.counters["beat"] = max(new.counters.get("beat", 0), cur.counters.get("beat", 0))
            changes.append({"target": {"part": "narration"}, "time": None, "what": SENTENCES["undo_whole"].format(batch=batch)})
        o = store.load_outline(pdir)
        if _words_differ(cur, new) and voiced(pdir, cur, o):
            raise VoicedError()
        if new.rev() == rev:
            return {"rev": rev, "applied": 1, "batch": None, "dry_run": False, "changes": [], "created": {}, "undo_of": batch, "narration": cur}
        try:
            new_rev = store.save_narration(pdir, new, rev)
        except store.StaleRevision as e:
            raise OpError("stale_revision", "base_rev is not the current revision of the narration document.", current_rev=str(e))
        written = store.load_narration(pdir)
        bid = log_batch(pdir, actor=req["actor"], note=req.get("note") or "", ops=[{"op": "undo", "batch": batch}], changes=changes,
                        before=cur, after=written, rev_before=rev, rev_after=new_rev, undo_of=batch)
        return {"rev": new_rev, "applied": 1, "batch": bid, "dry_run": False, "changes": changes, "created": {}, "undo_of": batch,
                "narration": written}


def _words_differ(a: store.Narration, b: store.Narration) -> bool:
    words = lambda n: [(c.id, [(bt.id, bt.text) for bt in c.beats]) for c in n.chapters]       # noqa: E731
    return words(a) != words(b)


class VoicedError(Exception):
    """The narration is approved and voiced: a change of its words is refused (`narration_voiced`)."""


VOICED_DETAIL = "the narration is approved and its voice is made: changing its words would make the voice wrong; nothing was written"
