"""Validate the music document produced in a model workspace."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from bti.engine.timing import Timing
from bti.title.check import Report
from .document import MusicError, validate, variety_errors


def validate_ending(cues, landmarks):
    outro = landmarks.get("outro")
    closing = landmarks.get("closing")
    if outro is None or closing is None:
        return
    for cue in cues:
        if cue["role"] == "swell" and cue["end"] > outro:
            raise MusicError("Finish the final swell during the closing, before the outro.")
        if cue["role"] == "ending" and not (cue["start"] < outro and cue["end"] > closing):
            raise MusicError("Let the ending cue play during the closing, then fade under the outro or the end screen.")


def run_check(root):
    report = Report()
    try:
        data = json.loads((Path(root) / "inputs" / "context.json").read_text(encoding="utf-8"))
        doc = json.loads((Path(root) / "out" / "music.json").read_text(encoding="utf-8"))
        cues = validate(doc, data["library"], Timing(data["timing"]), data["duration"], data["landmarks"], require_calm=True)
        validate_ending(cues, data["landmarks"])
        report.errors.extend(error.code for error in
                             variety_errors(cues, data["library"], data["duration"], data.get("earlier_videos", [])))
        if report.ok:
            report.value = doc
    except MusicError as exc:
        report.errors.append(exc.code if exc.code == "recording_not_calm" else exc.detail)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report.errors.append(str(exc))
    return report


def main():
    if sys.argv[1:] != ["check"]:
        raise SystemExit("usage: python -m bti.music.helper check")
    report = run_check(Path.cwd())
    print(report.text())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
