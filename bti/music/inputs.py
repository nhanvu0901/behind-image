"""The model's factual music-placement inputs, built from existing project files."""
from __future__ import annotations

import math
from pathlib import Path

from bti.editor.common import read_json
from bti.engine.errors import DataError
from bti.engine.timing import Timing
from bti.identity import end_screen
from bti.picks import context
from bti.script.store import DocumentCorrupt
from bti.title.store import chosen_text
from . import library, store
from .document import MusicError, available_calm_recording, main_recording, recording_seconds, validate
from .export import landmarks, placement_duration


def pauses(words, minimum=1.2):
    out = []
    for a, b in zip(words, words[1:]):
        end, start = a.get("e"), b.get("s")
        if isinstance(end, (float, int)) and not isinstance(end, bool) and isinstance(start, (float, int)) and not isinstance(start, bool) and math.isfinite(end) and math.isfinite(start) and start - end >= minimum:
            out.append({"start": round(end, 4), "end": round(start, 4), "duration": round(start - end, 4)})
    return out


def _timed_inputs(project):
    storyboard = read_json(project / "storyboard.json")
    timing = Timing.load(project / "timing.json")
    return storyboard, timing, placement_duration(storyboard, timing), landmarks(storyboard, timing)


def earlier_videos(pdir, rows):
    candidates = []
    current = Path(pdir).resolve()
    for path in current.parent.glob("*/music.json"):
        try:
            if path.parent.resolve() != current:
                candidates.append((path.stat().st_mtime_ns, path.parent))
        except OSError:
            continue

    result = []
    for _, project in sorted(candidates, reverse=True):
        try:
            doc = store.read(project)
            if doc is None:
                continue
            _, timing, duration, marks = _timed_inputs(project)
            cues = validate(doc, rows, timing, duration, marks)
            title = chosen_text(project) or context.project_json(project).get("title") or project.name
        except (DataError, DocumentCorrupt, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
            continue
        recordings = [{"recording": recording, "title": rows[recording].get("title") or recording,
                       "role": role, "seconds": round(seconds, 4)}
                      for (recording, role), seconds in recording_seconds(cues, by_role=True).items()]
        result.append({"project": project.name, "title": title,
                       "ident": next((cue["recording"] for cue in cues if cue["role"] == "ident"), None),
                       "main": main_recording(cues), "recordings": recordings})
        if len(result) == 3:
            break
    return result


def load(pdir, *, need_library=True):
    pdir = Path(pdir)
    try:
        sb, timing, duration, marks = _timed_inputs(pdir)
        catalogue = library.index()
        # Manual placements and saved documents can still refer to hidden recordings.
        rows = {key: {**row, "character": row.get("character") or row.get("forces") or "unknown"}
                for key, row in catalogue.items() if not need_library or available_calm_recording(row)}
        if need_library:
            qualifying = sum(available_calm_recording(row, min_duration=120) for row in rows.values())
            if qualifying < 3:
                error = MusicError(
                    f"The music library needs at least 3 calm recordings of 120 seconds or more. Found {qualifying}."
                )
                error.fix = "Add and describe more calm recordings, then choose the music again."
                raise error
        project = context.project_json(pdir)
        dossier = context.dossier(pdir)
        identity = context.identity(pdir)
        raw_identity = dossier.get("identity") if isinstance(dossier.get("identity"), dict) else {}
        identity["place"] = str(raw_identity.get("place") or project.get("place") or "")
        chapters = []
        for chapter in timing.chapters:
            if not isinstance(chapter, dict):
                continue
            ident = chapter.get("id")
            role = {"role": chapter["role"]} if chapter.get("role") else {}
            chapters.append({**role, "id": ident, "title": chapter.get("name"), "start": chapter.get("start"), "end": chapter.get("end"),
                             "lines": [b for b in timing.beats if isinstance(b, dict) and b.get("chapter") == ident]})
        model_board = {k: v for k, v in end_screen.without_shot(sb).items() if k != "end_screen"}
        if end_screen.is_enabled(sb):
            model_board["end"] = {"t": duration}
        return {"painting": identity, "narration": chapters, "timing": timing.data, "storyboard": model_board, "duration": duration,
                "landmarks": marks, "pauses": pauses(timing.words), "library": rows,
                "earlier_videos": earlier_videos(pdir, catalogue) if need_library else []}
    except MusicError:
        raise
    except Exception as exc:
        raise MusicError("storyboard, timing or project inputs cannot be read: %s" % exc) from exc
