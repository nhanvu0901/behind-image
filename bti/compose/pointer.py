"""Shared geometry for the C6 pointer ladder."""
from __future__ import annotations

from bti.engine.viewchecks import box_inside_frame, region_point_box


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


def tight_pointer(item, asset, cast):
    """The single tight point of a named thing, with a start closer to its spoken word."""
    from bti.visual.helpers import point_is_person

    if item.get("move") not in ("hold", "push") or cast.get(item.get("about"), {}).get("kind") != "thing":
        return None
    points = [point.get("region") for intent in item.get("say", []) for point in intent.get("point", [])]
    if len(points) != 1:
        return None
    regions = asset.get("regions") or {}
    name = points[0]
    detail = regions.get(name) or {}
    target = region_point_box(regions.get((item.get("show") or {}).get("region")))
    if (detail.get("tight") and region_point_box(detail) and target
            and target[0] <= detail["x"] <= target[2] and target[1] <= detail["y"] <= target[3]
            and not point_is_person(name, cast.values(), regions)):
        return name
    return None


def window(words, shot_start, shot_end, sentence_end, hard_end, config, *, list_member_s: float | None = None):
    """Find a common end for a point group, borrowing up to 0.7s before speech and extending lists past sentence."""
    if not words:
        return None
    first = min(words)
    last_w = max(words)
    minimum, early, maximum = config["pointer_min_s"], config["pointer_early_s"], config["pointer_max_s"]
    earliest = max(shot_start, first - early)
    beginning = first if shot_end - first >= minimum else max(earliest, shot_end - minimum)
    if len(words) > 1:
        tail_full = float(list_member_s) if list_member_s is not None else (minimum + 0.9)
        needed = max(beginning + minimum, last_w + 0.1)
        desired_stop = max(min(shot_end, sentence_end, beginning + maximum), needed, last_w + tail_full)
        stop = min(hard_end, desired_stop)
        max_stop = max(beginning + maximum, last_w + tail_full)
        if beginning > first or stop + 1e-9 < needed or stop > max_stop + 1e-9:
            return None
        return [round(beginning if t == first else t, 6) for t in words], round(stop, 6)
    needed = max(beginning + minimum, last_w + 0.1)
    stop = min(hard_end, max(min(shot_end, sentence_end, beginning + maximum), needed))
    if beginning > first or stop + 1e-9 < needed or stop > beginning + maximum + 1e-9:
        return None
    return [round(beginning if t == first else t, 6) for t in words], round(stop, 6)


def dim_contains_box(center: tuple[float, float], rx: float, ry: float, shape: str,
                     box: tuple[float, float, float, float]) -> bool:
    """True when all four corners of `box` sit inside the lit `X-HI-01` shape."""
    cx, cy = float(center[0]), float(center[1])
    rx_val = max(1e-6, float(rx))
    ry_val = max(1e-6, float(ry))
    for x, y in ((box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3])):
        if shape == "rect":
            if abs(x - cx) > rx_val + 1e-6 or abs(y - cy) > ry_val + 1e-6:
                return False
        else:
            if ((x - cx) / rx_val) ** 2 + ((y - cy) / ry_val) ** 2 > 1.0 + 1e-6:
                return False
    return True


def ring_hits_box(center: tuple[float, float], radius: float, box: tuple[float, float, float, float]) -> bool:
    """True when a circle centered at `center` with `radius` overlaps `box`."""
    nx = min(max(float(center[0]), float(box[0])), float(box[2]))
    ny = min(max(float(center[1]), float(box[1])), float(box[3]))
    return ((float(center[0]) - nx) ** 2 + (float(center[1]) - ny) ** 2) <= float(radius) ** 2 + 1e-6


def box_inside_box(inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]) -> bool:
    """True when `inner` lies completely inside `outer`."""
    return (float(outer[0]) - 1e-6 <= float(inner[0]) and float(inner[2]) <= float(outer[2]) + 1e-6
            and float(outer[1]) - 1e-6 <= float(inner[1]) and float(inner[3]) <= float(outer[3]) + 1e-6)
