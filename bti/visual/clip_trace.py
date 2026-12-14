"""Where did a clip go? Walk a project's visual-script history and say, for each clip the script asked for, in which saved version it
was found, which moments showed it, and which change (actor and note) left it shown by no moment (brief 9).

    python -m bti.visual.clip_trace projects/<id>

Read-only: it reads `history/visual_*.json` (each the version a save replaced), `history/visual_change_*.json` (who saved, with the
revisions before and after), `visual.json` and `storyboard.json`, and prints one block per clip."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .helpers import clip_counts, show_parts
from .store import revision


def _read(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _stamp(path: Path) -> int:
    try:
        return int(path.stem.rsplit("_", 1)[-1])
    except ValueError:
        return 0


def versions(project: Path) -> list[dict]:
    """The saved versions, oldest first: {"file", "rev", "doc"}; the current visual.json last."""
    out = []
    for path in sorted((project / "history").glob("visual_[0-9]*.json"), key=_stamp):
        doc = _read(path)
        if doc is not None:
            out.append({"file": f"history/{path.name}", "rev": revision(doc), "doc": doc})
    current = _read(project / "visual.json")
    if current is not None:
        out.append({"file": "visual.json", "rev": revision(current), "doc": current})
    return out


def changes(project: Path) -> dict[str, dict]:
    """Revision after a change -> {"actor", "note", "before"} (the last change that produced it)."""
    out = {}
    for path in sorted((project / "history").glob("visual_change_*.json"), key=_stamp):
        row = _read(path)
        if row and row.get("after"):
            out[row["after"]] = {"actor": row.get("actor"), "note": row.get("note", ""), "before": row.get("before")}
    return out


def shown_by(doc: dict, want: dict) -> list[str]:
    ids = []
    for moment in doc.get("moments") or []:
        if not isinstance(moment, dict):
            continue
        for part in show_parts(moment.get("show")):
            if part.get("want") == want["id"] or (want.get("picture") and part.get("picture") == want.get("picture")):
                ids.append(str(moment.get("id")))
    return ids


def trace(project: Path) -> dict:
    """{"clips": [{"want", "subject", "history": [{"file", "rev", "status", "picture", "moments", "change"}], "lost": row | None}],
    "counts": clip_counts(current, storyboard)}."""
    project = Path(project)
    rows = versions(project)
    made = changes(project)
    ids = []
    for row in rows:
        for want in row["doc"].get("wanted") or []:
            if isinstance(want, dict) and want.get("kind") == "clip" and want.get("id") not in ids:
                ids.append(want["id"])
    clips = []
    for wid in ids:
        history, lost = [], None
        for row in rows:
            want = next((w for w in row["doc"].get("wanted") or [] if isinstance(w, dict) and w.get("id") == wid), None)
            entry = {"file": row["file"], "rev": row["rev"], "change": made.get(row["rev"]),
                     "status": want.get("status") if want else "absent", "picture": want.get("picture") if want else None,
                     "moments": shown_by(row["doc"], want) if want else []}
            history.append(entry)
            if lost is None and entry["status"] == "found" and not entry["moments"]:
                lost = entry
        clips.append({"want": wid, "history": history, "lost": lost})
    current = rows[-1]["doc"] if rows else None
    return {"clips": clips, "counts": clip_counts(current, _read(project / "storyboard.json"))}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m bti.visual.clip_trace projects/<id>")
        return 2
    report = trace(Path(argv[0]))
    counts = report["counts"]
    print(f"clips: {counts['asked']} asked, {counts['found']} found, {counts['shown']} shown in storyboard.json")
    for clip in report["clips"]:
        print(f"\n{clip['want']}:")
        for entry in clip["history"]:
            change = entry["change"] or {}
            who = f"  <- {change.get('actor')}" + (f" ({change['note']})" if change.get("note") else "") if change else ""
            print(f"  {entry['file']}: {entry['status']}, picture {entry['picture']}, moments {', '.join(entry['moments']) or 'none'}{who}")
        if clip["lost"]:
            lost = clip["lost"]
            change = lost["change"] or {}
            print(f"  FIRST FOUND AND SHOWN BY NO MOMENT: {lost['file']}" + (f", saved by {change.get('actor')}" if change else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
