"""Shared geometry for the C6 pointer ladder."""
from __future__ import annotations

from bti.engine.viewchecks import box_inside_frame


def classify(box, pose, person, config):
    """Return (ladder step, longer side as a fraction of frame height)."""
    cx, cy, zoom = pose
    if not box or not box_inside_frame(box, cx, cy, zoom, tol=0)[0]:
        return "outside", None
    width, height = box[2] - box[0], box[3] - box[1]
    if width <= 0 or height <= 0:
        return "outside", None
    size = max(width, height) * zoom / 1080
    if person:
        return "person", size
    if size >= config["pointer_fills"]:
        return "fills", size
    if size <= config["pointer_ring"]:
        return "ring", size
    return "dim", size


def window(words, shot_start, shot_end, sentence_end, hard_end, config):
    """Find a common end for a point group, borrowing up to 0.7s before speech."""
    if not words:
        return None
    first = min(words)
    minimum, early, maximum = config["pointer_min_s"], config["pointer_early_s"], config["pointer_max_s"]
    earliest = max(shot_start, first - early)
    beginning = first if shot_end - first >= minimum else max(earliest, shot_end - minimum)
    needed = max(beginning + minimum, max(words) + 0.1)
    stop = min(hard_end, max(min(shot_end, sentence_end, beginning + maximum), needed))
    if beginning > first or stop + 1e-9 < needed or stop > beginning + maximum + 1e-9:
        return None
    return [round(beginning if t == first else t, 6) for t in words], round(stop, 6)
