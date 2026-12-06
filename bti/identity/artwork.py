"""The painting's identity, shared by storyboard builders."""
from __future__ import annotations

from .titles import one_line

FIELDS = ("title", "artist", "year")


def project_artwork(project_dir) -> dict:
    """Use the project dossier and its library metadata copied into project.json."""
    if project_dir is None:
        return {}
    from bti.picks import context
    from bti.script.store import DocumentCorrupt

    try:
        record = context.identity(project_dir)
    except DocumentCorrupt:
        try:
            record = context.project_json(project_dir)
        except DocumentCorrupt:
            return {}
    return {key: value for key in FIELDS if (value := one_line(record.get(key)))}


def write_artwork(storyboard: dict, artwork: dict) -> None:
    """Persist known facts without removing other storyboard metadata."""
    if not artwork:
        return
    meta = storyboard.get("meta")
    storyboard["meta"] = {**(meta if isinstance(meta, dict) else {}), **artwork}
    if artwork.get("title"):
        storyboard["title"] = artwork["title"]


def asset_title(asset: dict, *, artist="", year="") -> str:
    """Strip filename credits only when they match the known artist or year."""
    title = one_line(asset.get("title"))
    artist = one_line(asset.get("artist")) or artist
    year = one_line(asset.get("year")) or year
    prefix, sep, rest = title.partition(" - ")
    if sep and rest.strip() and artist and prefix.casefold() == artist.casefold():
        title = rest.strip()
    stem, sep, suffix = title.rpartition(" (")
    if sep and stem.strip() and year and suffix.casefold() == (year + ")").casefold():
        title = stem.strip()
    return title
