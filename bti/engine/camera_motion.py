"""Shared measurements of camera movement on a picture (worker camcalm).

One rule for "the camera turns back" and one for "two shots show the same view", used by the composer, the visual-script
validation, the scorecard and the review sheets alike. Poses are `(cx, cy, zoom)` in picture pixels, zoom = screen px per
picture px on a 1920x1080 frame.
"""
from __future__ import annotations

import math

from .limits import CANVAS_H as _H, CANVAS_W as _W          # noqa: E402 - the one canvas size
FRAME_W, FRAME_H = float(_W), float(_H)
TURN_TOL = 0.03          # a reversal of the frame's centre smaller than 3% of the frame is noise
ZOOM_TURN_TOL = 0.05     # a zoom reversal under 5% is noise (the deliberate 4% "arrive early, then push" step is not a turn)
SAME_VIEW_OVERLAP = 0.70
SAME_VIEW_ZOOM = 0.25


def turn_backs(keys, tol: float = TURN_TOL, zoom_tol: float = ZOOM_TURN_TOL) -> dict:
    """Reversals of the camera path per axis: `{'cx'|'cy'|'zoom': {'count': n, 'size': s}}`.

    A reversal is measured where it happens: the way back from the furthest point of a leg, in frame units at the zoom of
    that furthest point (share of the frame width for cx, of the frame height for cy, relative change for zoom). Only a way
    back larger than the tolerance counts; `size` is the largest such way back in those units."""
    keys = [k for k in keys or [] if isinstance(k, dict)
            and all(isinstance(k.get(a), (int, float)) and not isinstance(k.get(a), bool) for a in ('cx', 'cy', 'zoom'))]
    result = {}
    for axis in ('cx', 'cy', 'zoom'):
        count, size = 0, 0.0
        if keys:
            ext_val, ext_zoom = float(keys[0][axis]), max(1e-9, float(keys[0]['zoom']))
            direction = 0
            for key in keys[1:]:
                value, zoom = float(key[axis]), max(1e-9, float(key['zoom']))
                if axis == 'zoom':
                    moved = math.log(value / max(ext_val, 1e-9))
                    limit = math.log(1.0 + zoom_tol)
                    amount = abs(math.exp(abs(moved)) - 1.0)
                else:
                    span = (FRAME_W if axis == 'cx' else FRAME_H) / ext_zoom
                    moved = (value - ext_val) / span
                    limit = tol
                    amount = abs(moved)
                if direction == 0:
                    if abs(moved) > limit:
                        direction = 1 if moved > 0 else -1
                        ext_val, ext_zoom = value, zoom
                elif moved * direction >= 0:
                    ext_val, ext_zoom = value, zoom
                elif abs(moved) > limit:
                    count += 1
                    size = max(size, amount)
                    direction = -direction
                    ext_val, ext_zoom = value, zoom
        result[axis] = {'count': count, 'size': round(size, 4)}
    return result


def turned_back(keys) -> bool:
    """True when the path turns back on any axis."""
    return any(v['count'] for v in turn_backs(keys).values())


def frame_rect(pose, w=None, h=None):
    """The visible frame `(x0, y0, x1, y1)` of a pose, clipped to the picture when its size is given."""
    x, y, z = float(pose[0]), float(pose[1]), max(1e-9, float(pose[2]))
    rect = (x - FRAME_W / 2 / z, y - FRAME_H / 2 / z, x + FRAME_W / 2 / z, y + FRAME_H / 2 / z)
    if w is None or h is None:
        return rect
    return (max(0.0, rect[0]), max(0.0, rect[1]), min(float(w), rect[2]), min(float(h), rect[3]))


def view_overlap(pose_a, pose_b, w, h) -> float:
    """Share of the second pose's visible picture that the first pose also shows."""
    a, b = frame_rect(pose_a, w, h), frame_rect(pose_b, w, h)
    area = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return inter / area if area else 0.0


def same_view(pose_a, pose_b, w, h) -> tuple[bool, float]:
    """`(similar, overlap)`: the second view shows mostly what the first shows (overlap of about 70% or more) at nearly
    the same zoom (a change under about 25%). Compare settled region frames or the mean poses of whole shots."""
    share = view_overlap(pose_a, pose_b, w, h)
    ratio = float(pose_b[2]) / max(float(pose_a[2]), 1e-9)
    return share >= SAME_VIEW_OVERLAP and abs(ratio - 1.0) < SAME_VIEW_ZOOM, share


def mean_pose(keys):
    """What a shot shows overall: the time-weighted mean of its poses (plain mean when the key times are unknown)."""
    keys = [k for k in keys or [] if isinstance(k, dict)
            and all(isinstance(k.get(a), (int, float)) for a in ('cx', 'cy', 'zoom'))]
    if not keys:
        return None
    def when(k):
        at = k.get('at') if isinstance(k.get('at'), dict) else {}
        for name in ('_t', 'rel', 't'):
            if isinstance(at.get(name), (int, float)):
                return float(at[name])
        return None
    times = [when(k) for k in keys]
    if (len(keys) > 1 and all(t is not None for t in times)
            and all(b > a for a, b in zip(times, times[1:]))):
        duration = times[-1] - times[0]
        return tuple(sum((times[i + 1] - times[i]) * (float(keys[i][axis]) + float(keys[i + 1][axis])) / 2
                         for i in range(len(keys) - 1)) / duration for axis in ('cx', 'cy', 'zoom'))
    return tuple(sum(float(k[axis]) for k in keys) / len(keys) for axis in ('cx', 'cy', 'zoom'))
