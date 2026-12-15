"""Store the validated text with the publishing title and narration it used."""
from pathlib import Path

from bti.output.fsutil import read_json
from bti.script import store as scripts

FILE = "thumbnail_prompt.json"
OUTPUT_FILE = "thumbnail_prompt.md"


def regions_of(picks: dict | None) -> list[dict]:
    picks = picks or {}
    asset = picks.get("assets", {}).get(picks.get("main_asset"), {})
    return [{"name": name, "what": row.get("what") or row.get("thing") or row.get("label") or name}
            for name, row in asset.get("regions", {}).items()]


def current(pdir: Path, youtube_title: dict | None, narration_rev: str | None) -> str | None:
    if not youtube_title or not narration_rev:
        return None
    doc = read_json(pdir / FILE)
    if (isinstance(doc, dict) and doc.get("youtube_title") == youtube_title["text"]
            and doc.get("narration_rev") == narration_rev and isinstance(doc.get("prompt"), str)):
        return doc["prompt"] or None
    return None


def for_title(pdir: Path, youtube_title: dict | None) -> str | None:
    """Read the current prompt for consumers without a narration snapshot."""
    if not youtube_title:
        return None
    try:
        narration = scripts.load_narration(pdir)
        outline = scripts.load_outline(pdir)
        if narration is not None and scripts.narration_approval(narration, outline)["approved"]:
            return current(pdir, youtube_title, narration.rev())
    except scripts.DocumentCorrupt:
        pass
    return None


def write(pdir: Path, answer: dict, *, title: str, narration_rev: str) -> None:
    scripts.write_json_atomic(pdir / FILE, {**answer, "youtube_title": title, "narration_rev": narration_rev}, levels=0)
