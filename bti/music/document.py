"""Validate music cue placement against a recording index and video timing."""
from __future__ import annotations

import math
from collections import defaultdict


class MusicError(ValueError):
    """A structured refusal suitable for conversion to the API error shape."""

    def __init__(self, detail, *, field=None, code="music_invalid"):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.fix = "Correct the music cue and try again."
        self.retry = "after_fix"
        self.field = field


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def available_calm_recording(row, *, min_duration=None):
    duration = row.get("duration")
    return (row.get("calm") is True and not row.get("hidden") and
            (min_duration is None or (_number(duration) and duration >= min_duration)))


def recording_seconds(cues, *, by_role=False):
    """Measure a recording's time in the video, counting its own cross-fade once."""
    spans = defaultdict(list)
    for cue in cues:
        key = (cue["recording"], cue["role"]) if by_role else cue["recording"]
        spans[key].append((cue["start"], cue["end"]))
    seconds = {}
    for key, intervals in spans.items():
        edge = total = 0.0
        for start, end in sorted(intervals):
            total += max(0.0, end - max(start, edge))
            edge = max(edge, end)
        seconds[key] = total
    return seconds


def main_recording(cues):
    seconds = recording_seconds(c for c in cues if c["role"] in ("bed", "ending"))
    return max(seconds, key=seconds.get, default=None)


def variety_errors(cues, library, duration, history):
    """Report variety errors together so the placement can be repaired in one pass."""
    ident = {c["recording"] for c in cues if c["role"] == "ident"}
    main = main_recording(cues)
    for role, selected, minimum in (("ident", ident, 45), ("main", {main} if main else set(), 180)):
        recent = {video.get(role) for video in history}
        if recent & selected and any(key not in recent and available_calm_recording(row, min_duration=minimum)
                                     for key, row in library.items()):
            yield MusicError(f"Choose a different {role} recording. The current choice was used for that role in a recent video.",
                             field="cues", code=f"{role}_repeats")
    for recording, seconds in recording_seconds(cues).items():
        half = duration / 2
        if seconds > half and not math.isclose(seconds, half, rel_tol=0.0, abs_tol=1e-9):
            yield MusicError(f"Recording {recording!r} covers more than half of the video. Use a shorter passage or different recordings.",
                             field="cues", code="recording_over_half")


def validate(doc, library, timing, duration, landmarks=None, *, earlier_videos=None, require_calm=False):
    """Validate and resolve cues; raise MusicError without changing the document.

    Standard timing anchors work alongside {"chapter": index}, {"ident": true}
    and {"end": true}; landmarks supplies ident and chapter times.
    Supplying earlier_videos enables the calm and variety checks for automatic
    placements. The job's check command can request calm validation on its own.
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("cues"), list):
        raise MusicError("cues must be a list", field="cues")
    if not _number(duration) or duration <= 0:
        raise MusicError("video duration must be positive")
    landmarks = landmarks or {}
    require_calm = require_calm or earlier_videos is not None

    def anchor(a):
        if not isinstance(a, dict):
            raise ValueError("anchor must be an object")
        if a.get("end") is True:
            return float(duration)
        if a.get("ident") is True:
            return float(landmarks["ident"])
        if "chapter" in a:
            i = a["chapter"]
            if not isinstance(i, int) or isinstance(i, bool) or i < 0:
                raise ValueError("chapter must be a nonnegative index")
            return float(landmarks["chapters"][i])
        stale = timing.stale(a)
        if stale:
            raise ValueError(stale)
        return timing.resolve(a)

    result = []
    for i, cue in enumerate(doc["cues"]):
        try:
            if not isinstance(cue, dict):
                raise ValueError("cue must be an object")
            if "level_db" in cue:
                error = MusicError("This music uses old numeric levels; choose the music again.", field="cues[%d]" % i)
                error.fix = "Choose the music again."
                raise error
            recording = cue.get("recording")
            if not isinstance(recording, str):
                raise ValueError("recording is not in the library")
            row = library.get(recording)
            if require_calm and (row is None or not available_calm_recording(row)):
                error = MusicError(f"Recording {recording!r} is not in the available calm catalogue.",
                                   field="cues[%d]" % i, code="recording_not_calm")
                error.fix = "Choose a recording from the calm catalogue."
                raise error
            if row is None:
                raise ValueError("recording is not in the library")
            start, end = anchor(cue.get("start")), anchor(cue.get("end"))
            offset, level = cue.get("offset"), cue.get("level")
            fade_in, fade_out = cue.get("fade_in"), cue.get("fade_out")
            if not all(_number(x) for x in (start, end, offset, fade_in, fade_out)):
                raise ValueError("times, offset and fades must be finite numbers")
            length = end - start
            if start < 0 or end > duration or length <= 0:
                raise ValueError("cue must lie within the video and have positive duration")
            recording_duration = row.get("duration")
            if not _number(recording_duration) or offset < 0 or offset + length > recording_duration:
                raise ValueError("recording is too short for the selected passage")
            if level not in ("soft", "normal", "strong"):
                raise ValueError("level must be soft, normal, or strong")
            if min(fade_in, fade_out) < 0 or fade_in + fade_out > length:
                raise ValueError("fades must fit within the cue")
            if cue.get("role") not in ("bed", "swell", "ident", "ending"):
                raise ValueError("unknown cue role")
            if recording_duration < 45 and cue["role"] != "swell":
                raise ValueError("a recording under 45 seconds can only be used as a swell")
            if not isinstance(cue.get("why"), str) or not cue["why"].strip():
                raise ValueError("cue needs a reason")
            result.append({**cue, "start": start, "end": end})
        except MusicError:
            raise
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            raise MusicError(str(exc), field="cues[%d]" % i) from exc
    result.sort(key=lambda c: c["start"])
    for i, (a, b) in enumerate(zip(result, result[1:])):
        overlap = a["end"] - b["start"]
        if overlap > min(a["fade_out"], b["fade_in"]):
            raise MusicError("overlap exceeds the cross-fade", field="cues[%d]" % (i + 1))
        if i and result[i - 1]["end"] > b["start"]:
            raise MusicError("three cues overlap", field="cues[%d]" % (i + 1))
    if earlier_videos is not None:
        error = next(variety_errors(result, library, duration, earlier_videos), None)
        if error:
            raise error
    return result
