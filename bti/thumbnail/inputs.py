"""Use the project's own painting, regions and answer chapter."""
from __future__ import annotations

import math
import re
from pathlib import Path

from bti.editor.common import ApiError, safe_join
from bti.export.describe import video_title_of
from bti.output.fsutil import read_json
from bti.script import endcard, store
from bti.title.store import chosen_text
from bti.visual.helpers import resolve_want, visible_pair_parts

from .crop import Box, Region, head_regions

PERSON = re.compile(r"\b(person|people|man|woman|men|women|couple|face|head|saint|child|boy|girl|figure|nude|naked"
                    r"|khuôn mặt|gương mặt|(?:đôi )?vợ chồng|(?:hai )?người đàn (ông|bà)|người phụ nữ|chàng trai|thánh)\b", re.I)
FACE = re.compile(r"\b(face|head|khuôn mặt|gương mặt)\b", re.I)
NUDE = re.compile(r"\b(nudes?|naked|unclothed|khỏa thân|trần truồng)\b", re.I)
PERSON_PART = re.compile(r"\b(hands?|coat|clothes|shoes?|sleeve|gown|skirt|carving)\b", re.I)
PERSON_GROUP = re.compile(r"\b(couple|group|crowd|đôi vợ chồng|hai người)\b", re.I)


def document(path):
    data = read_json(path)
    return data if isinstance(data, dict) else {}


def video_title(pdir):
    chosen = chosen_text(pdir)
    if chosen:
        return chosen
    return video_title_of(document(pdir / "storyboard.json"))


def answer_chapter(outline, narration):
    for chapters in (outline.get("chapters", []), narration.get("chapters", [])):
        explicit = next((c for c in chapters if c.get("role") == "answer"), None)
        if explicit:
            return explicit["id"]
        for before, after in zip(chapters, chapters[1:]):
            if after.get("role") == "closing" and before.get("role") not in ("cold_open", "ground"):
                return before["id"]
    return None


def answer_thing(pdir, thesis):
    try:
        card = endcard.current(pdir)
    except (OSError, ValueError, store.DocumentCorrupt):
        return ""
    entry, _ = endcard.match_entry(card, thesis)
    return (entry or {}).get("answer_thing") or ""


def thumbnail_dir(pdir):
    return Path(pdir) / "export" / "thumbnails"


def writable_thumbnail_dir(pdir):
    folder = thumbnail_dir(pdir)
    if not pdir.is_dir() or folder.is_symlink() or not folder.resolve().is_relative_to(pdir.resolve()):
        raise OSError("The thumbnail folder is no longer inside the project.")
    return folder


def main_painting(pdir, picks):
    key = picks.get("main_asset")
    asset = (picks.get("assets") or {}).get(key) or {}
    try:
        path = safe_join(pdir, asset.get("file"))
    except ApiError:
        return None, key, asset
    return path if path.is_file() else None, key, asset


def _description(row):
    names = [str(row.get(k) or "") for k in ("label", "what", "thing", "kind", "name", "sub", "id")]
    aliases = row.get("also")
    if isinstance(aliases, list):
        names.extend(alias for alias in aliases if isinstance(alias, str))
    return " ".join(names).replace("_", " ")


def regions_of(asset, key, picks, visual, size, *, surface=None):
    refs = {}
    for subject in [*(picks.get("subjects") or []), *(visual.get("cast") or [])]:
        for location in subject.get("shown_by") or subject.get("where") or []:
            if location.get("region") and location.get("asset", key) == key:
                refs.setdefault(location["region"], []).append(subject)
    w, h = size
    surface = surface or Box(0, 0, w, h)
    sx, sy = w / (asset.get("width") or w), h / (asset.get("height") or h)
    regions = []
    for name, row in (asset.get("regions") or {}).items():
        x, y, rx, ry = (row.get(k) for k in ("x", "y", "rx", "ry"))
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (x, y, rx, ry)):
            continue
        box = Box(max(surface.x0, (x - rx) * sx) - surface.x0, max(surface.y0, (y - ry) * sy) - surface.y0,
                  min(surface.x1, (x + rx) * sx) - surface.x0, min(surface.y1, (y + ry) * sy) - surface.y0)
        if box.width <= 0 or box.height <= 0:
            continue
        related = refs.get(name, [])
        description = str(row.get("thing") or row.get("what") or row.get("label") or "")
        name_words = name.replace("_", " ")
        tags = name_words + " " + _description(row)
        face = bool(FACE.search(tags))
        # A named face or figure is also usable on legacy projects without cast.
        # A caption mentioning a person does not turn an object into a person box.
        subject_text = re.sub(r"^(?:the|an?) ", "", description.casefold())
        person = face or not PERSON_PART.search(name_words) and (
            row.get("kind") == "person" or any(s.get("kind") == "person" for s in related)
            or bool(PERSON.match(subject_text)) or bool(PERSON.match(name_words)))
        nude = any(NUDE.search(words) for words in [tags, *(_description(s) for s in related)])
        group = bool(PERSON_GROUP.match(name_words) or PERSON_GROUP.match(subject_text))
        regions.append(Region(name, box, bool(person or nude), face, nude, bool(related), description, group=group))
    return regions


def _terms(text):
    return set(re.findall(r"[^\W_]+", text.casefold())) - {"a", "an", "of", "the", "in", "on", "with", "and", "s"}


def detail_regions(regions, visual, timing, chapter, narration, thing, size):
    by_name = {r.name: r for r in regions if r.box.area < size[0] * size[1]}
    chapter_lines = {beat["id"] for row in narration.get("chapters", []) if row["id"] == chapter for beat in row["beats"]}
    timed = {beat["id"]: beat for beat in timing.get("beats", [])}
    wanted = {w["id"]: w for w in visual.get("wanted", [])}
    shown = set()
    for m in visual.get("moments", []):
        line = m.get("line")
        beat = timed.get(line)
        if not chapter or not (beat.get("chapter") == chapter if beat else line in chapter_lines):
            continue
        show = m.get("show") or {}
        if "pair" in show:
            shows = [resolved for _, resolved in visible_pair_parts(show["pair"], wanted)]
        elif "map" in show:
            # A map with a drawable place or image never shows its fallback.
            shown_map = show["map"]
            shows = [] if shown_map.get("places") or shown_map.get("picture") else [show.get("else", {})]
        elif "dates" in show or "relations" in show:
            shows = []                     # a time axis or a tree is drawn on its own ground, not on the painting
        else:
            shows = [resolve_want(show, wanted)]
        shown.update(view.get("region") for view in shows)
    chosen = sorted((r for r in by_name.values() if r.name in shown), key=lambda r: -r.box.area)
    matches = []
    if clue := _terms(thing):
        for r in by_name.values():
            name = _terms(r.name)
            description = _terms(r.words)
            if not name:
                continue
            score = 3 if name == clue else 2 if clue <= name or name <= clue else 1 if clue <= description else 0
            if score:
                matches.append((score, -abs(len(clue) - len(name)), r))
    if matches:
        chosen.append(max(matches, key=lambda item: item[:2])[2])
    # Prefer the measured face boxes before estimated heads. Within each
    # group, start at the largest and try the remaining ones when necessary.
    faces = sorted(head_regions(regions), key=lambda r: (r.inferred_head, -r.box.area))
    return list(dict.fromkeys(r for r in [*chosen, *faces] if not r.nude or r.face))
