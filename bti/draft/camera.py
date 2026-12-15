"""Program-computed camera moves for shots on the main painting (worker boxcam).

The storyboard model names the target region (`slots.image.region`; omitted = whole painting) and optionally where the move starts
(`"from": "previous"` | `"whole"` | `"<REGION>"`); the compiler calls `build_main_camera` to compute every keyframe from `bti.engine.viewchecks.region_frame`.
"""
from __future__ import annotations

import math

from bti.engine import viewchecks as VC
from bti.engine.camera_motion import turned_back
from bti.engine.timing import AnchorError, Timing

OFFERED_CAMERA_TECHNIQUES = ("CAM-01", "CAM-03", "CAM-04", "CAM-05", "STATIC-01")

ARRIVE_BEFORE_WORD_S = 0.30     # arrive at least 0.3 s before the naming overlay's word
ARRIVE_DEFAULT_FRAC = 0.45      # without a naming word, arrive by 45% of the shot
HOLD_MIN_S = 2.0                # end hold requirement (matches VC.ARRIVE_MIN_S)
HOLD_MIN_SHARE = 0.55           # or 55% of the shot (matches VC.ARRIVE_MIN_SHARE)
MIN_TRAVEL_S = 0.60             # shorter than this cannot comfortably ease across a painting
MAX_TRAVEL_SPEED = 0.35         # frame-widths / second (derived from stored Arnolfini storyboard speeds)
ZOOM_RATE_MAX = 1.0             # octaves / second: abs(log2(end_zoom / start_zoom)) / travel_s <= 1.0
# The two limits above are checked on a move's average speed. A travel eases in and out, so its fastest moment is the
# ease's peak times the average: inout_cubic peaks at 3x (a whip at the limit), inout_sine at about 1.57x.
TRAVEL_EASE = "inout_sine"
HOLD_PUSH_PCT = 0.04            # gentle push after early arrival so the frame stays alive without losing the detail
SAME_REGION_PUSH_PCT = 0.08     # start 8% wider on same-region push / no-race fallback
PULL_START_PCT = 0.18           # default tighter start when CAM-03 has no prior frame
STATIC_DRIFT_PCT = 0.03         # gentle matte drift for STATIC-01
# Calm views (worker camcalm): a big region is held, a person's head is never cut by the frame's edge.
HEAD_ROOM = 0.03                # share of the frame height kept free above a head the view keeps
HEAD_IN_REGION = 0.70           # a head belongs to a region's view when this share of it lies inside the region
CUT_SLIVER = 0.05               # a head showing less than this share at a frame edge is outside the view, not cut
LARGE_REGION_SHARE = 0.60       # a region covering this share of the painted area or more is held, never scanned
HOLD_DRIFT_PCT = 0.02           # the slow push of a held view
DRIFT_MIN_PX_S = 3.5            # a held view's frame edges never move slower than this (px/s at 1080p): a long hold never reads as a freeze
DRIFT_MAX_PCT = 0.12            # ... but one shot's drift pushes (or pulls) by at most this much
ARRIVAL_RAMP_MAX_S = 1.5        # after an eased arrival the drift speeds up from rest over this long at most ...
ARRIVAL_RAMP_SHARE = 0.4        # ... and over at most this share of the drift
DRIFT_HELD_PX_S = 1.0            # an end slower than this is a hold; a faster one is a designed move, left as it is
ENDS_AT_REST = ("inout_sine", "inout_cubic", "out_cubic", "out_quad")    # eases whose speed is zero at the end


def _share_inside(inner, outer) -> float:
    """Share of box `inner`'s area that lies inside box `outer`."""
    if not inner or not outer:
        return 0.0
    area = max(0.0, inner[2] - inner[0]) * max(0.0, inner[3] - inner[1])
    inter = max(0.0, min(inner[2], outer[2]) - max(inner[0], outer[0])) * max(0.0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    return inter / area if area > 0 else (1.0 if outer[0] <= inner[0] <= outer[2] and outer[1] <= inner[1] <= outer[3] else 0.0)


def _pose_rect(pose) -> tuple[float, float, float, float]:
    hw, hh = 960.0 / float(pose[2]), 540.0 / float(pose[2])
    return (float(pose[0]) - hw, float(pose[1]) - hh, float(pose[0]) + hw, float(pose[1]) + hh)


def head_cut(head, pose, *, sliver=CUT_SLIVER) -> bool:
    """True when the frame's edge cuts `head`: part of it shows, but not all of it."""
    if VC.box_inside_frame(head, *pose, tol=1.0)[0]:
        return False
    return _share_inside(head, _pose_rect(pose)) > sliver


def _keeps(box, pose, room: float, top: float) -> bool:
    """`box` lies wholly inside the frame, with `room` picture px free above it (never above the painted area's top)."""
    return VC.box_inside_frame((box[0], max(top, box[1] - room), box[2], box[3]), *pose, tol=1.0)[0]


def heads_in_region(heads, rbox) -> list:
    """The heads that belong to a region's view: those mostly inside it (a head touching its edge does not count)."""
    return [hb for hb in heads or [] if rbox and _share_inside(hb, rbox) >= HEAD_IN_REGION]


def _view_search(desired, z: float, w: float, h: float, pbox, rbox, heads, keep, *,
                 fit_pct: float, z_cap: float):
    """`(pose, missing)`: the covering pose at zoom `z` nearest `desired` that never cuts a head, keeps as many `keep`
    boxes whole as it can (`missing` = how many it cannot) and stays on the region `rbox`. `(None, None)` when every pose
    at this zoom cuts some head."""
    fw2, fh2 = 960.0 / z, 540.0 / z
    room = HEAD_ROOM * 2.0 * fh2
    heads = [tuple(b) for b in heads or []]
    keep = [tuple(b) for b in keep or []]
    head_set = set(heads)

    def fit(x, y):
        return VC.fit_frame_to_box(x, y, z, w, h, pbox, fit_pct=fit_pct, z_cap=z_cap)

    def band(c, half, lo, hi):
        if hi - lo >= 2.0 * half:
            return min(max(c, lo + half), hi - half)
        return min(max(c, hi - half), lo + half)

    base = fit(desired[0], desired[1])
    if rbox:
        base = fit(band(base[0], fw2, rbox[0], rbox[2]), band(base[1], fh2, rbox[1], rbox[3]))
    xs, ys = {base[0], float(desired[0])}, {base[1], float(desired[1])}
    for b in heads + keep:
        top = max(pbox[1], b[1] - room) if b in head_set else b[1]
        xs.update((b[2] - fw2 + 0.5, b[0] + fw2 - 0.5, b[0] - fw2 - 0.5, b[2] + fw2 + 0.5))
        ys.update((b[3] - fh2 + 0.5, top + fh2 - 0.5, b[1] - fh2 - 0.5, b[3] + fh2 + 0.5))
    best, best_score = None, None
    for x in sorted(xs):
        for y in sorted(ys):
            pose = fit(x, y)
            if any(head_cut(hb, pose) for hb in heads):
                continue
            missing = sum(not _keeps(b, pose, room if b in head_set else 0.0, pbox[1]) for b in keep)
            dist = math.hypot((pose[0] - base[0]) * z / 1920.0, (pose[1] - base[1]) * z / 1080.0)
            score = (missing, round(dist, 6))
            if best_score is None or score < best_score:
                best, best_score = pose, score
    return (best, best_score[0]) if best is not None else (None, None)


def head_safe_pose(pose, painting, heads, boxes, *, accept=lambda pose: True, center=None, min_zoom=0.0):
    """Find a nearby pose with every head whole or outside, keeping a required centre when given."""
    def cuts(head, candidate):
        return (_share_inside(head, _pose_rect(candidate)) > 1e-9
                and not VC.box_inside_frame(head, *candidate, tol=0.02)[0])

    if not any(cuts(head, pose) for head in heads):
        return pose

    x0, y0, x1, y1 = painting
    lo = max(min_zoom, min(pose[2], 1920 / (x1 - x0), 1080 / (y1 - y0)))
    hi = max(pose[2], VC.sharp_limit(x1 - x0, y1 - y0))
    # A required box cannot fit beyond this zoom.
    for left, top, right, bottom in boxes:
        hi = min(hi, 1920 / max(1, right - left), 1080 / max(1, bottom - top))
    if hi < lo:
        return None

    def at_zoom(zoom):
        zoom = round(zoom, 5)
        if center is not None:
            candidates = [strict_inside_or_matte(*center, zoom, painting)]
        else:
            hw, hh = 960 / zoom, 540 / zoom
            xs, ys = {pose[0]}, {pose[1]}
            for left, top, right, bottom in [*heads, *boxes]:
                xs.update((right - hw + 0.04, left + hw - 0.04))
                ys.update((bottom - hh + 0.04, top + hh - 0.04))
            for left, top, right, bottom in heads:
                xs.update((left - hw - 0.04, right + hw + 0.04))
                ys.update((top - hh - 0.04, bottom + hh + 0.04))
            # The nearest legal centre is either the old centre or on one of these edges.
            candidates = {strict_inside_or_matte(x, y, zoom, painting) for x in xs for y in ys}

        def distance(candidate):
            return math.hypot((candidate[0] - pose[0]) / 1920, (candidate[1] - pose[1]) / 1080)

        for candidate in sorted(candidates, key=lambda c: (distance(c), c)):
            if (all(VC.box_inside_frame(box, *candidate, tol=0.02)[0] for box in boxes)
                    and not any(cuts(head, candidate) for head in heads) and accept(candidate)):
                return candidate
        return None

    def score(candidate):
        dx = (candidate[0] - pose[0]) * pose[2] / 1920
        dy = (candidate[1] - pose[1]) * pose[2] / 1080
        dz = math.log(candidate[2] / pose[2])
        return math.hypot(dx, dy, dz)

    best = at_zoom(pose[2])
    for bound in (lo, hi):
        previous = pose[2]
        for step in range(1, 17):
            zoom = pose[2] * (bound / pose[2]) ** (step / 16)
            if best is not None and abs(math.log(zoom / pose[2])) > score(best):
                break
            candidate = at_zoom(zoom)
            if candidate is not None:
                if best is None or score(candidate) < score(best):
                    best = candidate
            elif best is not None:
                previous = zoom
                continue
            if candidate is not None and (step == 1 or round(previous, 5) != round(pose[2], 5)):
                # Refine near this zoom so a marginally wider crop can win.
                for fraction in (0.25, 0.5, 0.75):
                    nearby = at_zoom(previous + (zoom - previous) * fraction)
                    if nearby is not None and score(nearby) < score(best):
                        best = nearby
            previous = zoom
    return best


def _key(rel: float, frame: tuple[float, float, float], ease: str = "linear") -> dict:
    return {"at": {"rel": round(float(rel), 4)}, "cx": round(float(frame[0]), 2),
            "cy": round(float(frame[1]), 2), "zoom": round(float(frame[2]), 5), "ease": ease}


def strict_inside_or_matte(cx: float, cy: float, z: float, pbox: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """Keep `(cx, cy, z)` strictly inside `pbox` along covered axes, or centered on the matte on BOTH sides."""
    x0, y0, x1, y1 = float(pbox[0]), float(pbox[1]), float(pbox[2]), float(pbox[3])
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    cx_mid, cy_mid = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    zf = max(1e-6, float(z))
    hw, hh = 1920.0 / (2.0 * zf), 1080.0 / (2.0 * zf)

    def _clamp_axis(c: float, half: float, lo_edge: float, hi_edge: float, mid: float, span: float) -> float:
        if 2.0 * half <= span + 1e-6:
            lo = math.ceil((lo_edge + half) * 100.0 - 1e-9) / 100.0
            hi = math.floor((hi_edge - half) * 100.0 + 1e-9) / 100.0
            if lo > hi:
                return round(mid, 2)
            return min(max(round(float(c), 2), lo), hi)
        return round(mid, 2)

    nx = _clamp_axis(cx, hw, x0, x1, cx_mid, bw)
    ny = _clamp_axis(cy, hh, y0, y1, cy_mid, bh)
    return (nx, ny, round(zf, 5))


def region_view_pose(bounds, painting, sharp_zoom, cover, heads=(), *, points=()):
    """Fit the region and its point targets, or favour its subject's head when it must crop."""
    def fitting_zoom(box):
        return min(1920 / max(1.0, box[2] - box[0]), 1080 / max(1.0, box[3] - box[1]))

    left, top, right, bottom = bounds
    fit_zoom = fitting_zoom(bounds)
    zoom = round(max(cover, min(sharp_zoom, 0.90 * fit_zoom)), 5)
    cx, cy = (left + right) / 2, (top + bottom) / 2
    if fit_zoom < cover:
        own_heads = heads_in_region(heads, bounds)
        if own_heads:
            left, top, right, bottom = own_heads[0]
            hw, hh = 960 / zoom, 540 / zoom
            top = max(painting[1], top - HEAD_ROOM * 2 * hh)
            # Stay as near the region centre as the subject's head and headroom allow.
            cx = min(max(cx, right - hw), left + hw) if right - left <= 2 * hw else (left + right) / 2
            cy = min(max(cy, bottom - hh), top + hh) if bottom - top <= 2 * hh else (top + bottom) / 2
    pose = strict_inside_or_matte(cx, cy, zoom, painting)
    points = [(box, limit) for box, limit in points
              if painting[0] <= box[0] <= box[2] <= painting[2] and painting[1] <= box[1] <= box[3] <= painting[3]]
    clipped = {box for box, _ in points if not VC.box_inside_frame(box, *pose, tol=0)[0]}
    # Leave large, already visible parts of a contextual view alone. When the
    # mark names the view itself or the view clips it, give the requested mark room.
    mark_limit = min((limit for box, limit in points if limit is not None and (box == bounds or box in clipped)),
                     default=zoom)
    if not clipped and zoom <= mark_limit:
        return pose

    boxes = [bounds, *(box for box, _ in points)]
    union = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    fit_zoom = fitting_zoom(union)
    if fit_zoom < cover:
        return pose
    zoom = max(cover, min(zoom, mark_limit, round(0.90 * fit_zoom, 5)))
    return strict_inside_or_matte((union[0] + union[2]) / 2, (union[1] + union[3]) / 2, zoom, painting)


def _invert_ease(ease_name: str, target_p: float) -> float:
    fn = VC.EASE.get(ease_name, VC.EASE["linear"])
    if ease_name == "linear":
        return min(1.0, max(0.0, float(target_p)))
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if fn(mid) < target_p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def ensure_no_one_sided_edge(keys: list[dict], pbox: tuple[float, float, float, float]) -> tuple[list[dict], bool]:
    """Ensure every frame along `keys` lies strictly inside `pbox` or symmetrically on the matte on BOTH sides."""
    if not keys:
        return keys, False
    x0, y0, x1, y1 = float(pbox[0]), float(pbox[1]), float(pbox[2]), float(pbox[3])
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    cx_mid, cy_mid = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    z_cov_x, z_cov_y = 1920.0 / bw, 1080.0 / bh

    changed = False
    cleaned = []
    for k in keys:
        kc = dict(k)
        kc["at"] = dict(k["at"])
        nx, ny, nz = strict_inside_or_matte(k["cx"], k["cy"], k["zoom"], pbox)
        if abs(nx - float(k["cx"])) > 0.02 or abs(ny - float(k["cy"])) > 0.02:
            changed = True
        kc["cx"], kc["cy"], kc["zoom"] = nx, ny, nz
        cleaned.append(kc)

    if len(cleaned) < 2:
        return cleaned, changed

    out: list[dict] = []
    for a, b in zip(cleaned[:-1], cleaned[1:]):
        out.append(a)
        a_at, b_at = a["at"], b["at"]
        time_key = "rel" if ("rel" in a_at and "rel" in b_at) else ("t" if ("t" in a_at and "t" in b_at) else None)
        if time_key is None:
            continue
        ta, tb = float(a_at[time_key]), float(b_at[time_key])
        za, zb = float(a["zoom"]), float(b["zoom"])
        if tb <= ta + 1e-6 or abs(zb - za) <= 1e-7:
            continue
        log_ratio = math.log(zb / za)
        if abs(log_ratio) <= 1e-9:
            continue
        crossings = []
        if ((za > z_cov_x > zb) or (za < z_cov_x < zb)) and (abs(a["cx"] - cx_mid) > 0.5 or abs(b["cx"] - cx_mid) > 0.5):
            p_x = math.log(z_cov_x / za) / log_ratio
            if 0.005 < p_x < 0.995:
                crossings.append((p_x, math.ceil(z_cov_x * 1e5 - 1e-9) / 1e5))
        if ((za > z_cov_y > zb) or (za < z_cov_y < zb)) and (abs(a["cy"] - cy_mid) > 0.5 or abs(b["cy"] - cy_mid) > 0.5):
            p_y = math.log(z_cov_y / za) / log_ratio
            if 0.005 < p_y < 0.995:
                crossings.append((p_y, math.ceil(z_cov_y * 1e5 - 1e-9) / 1e5))
        if not crossings:
            continue
        crossings.sort(key=lambda item: item[0])
        deduped = []
        for p_c, z_c in crossings:
            if deduped and abs(p_c - deduped[-1][0]) < 1e-3:
                if z_c > deduped[-1][1]:
                    deduped[-1] = (p_c, z_c)
            else:
                deduped.append((p_c, z_c))
        ease_name = a.get("ease") or "linear"
        out[-1]["ease"] = "linear"
        prev_t = ta
        for p_c, z_c in deduped:
            u_c = _invert_ease(ease_name, p_c)
            t_c = round(ta + u_c * (tb - ta), 4)
            if not (prev_t + 1e-4 < t_c < tb - 1e-4):
                continue
            cx_c = a["cx"] + (b["cx"] - a["cx"]) * p_c
            cy_c = a["cy"] + (b["cy"] - a["cy"]) * p_c
            nx, ny, nz = strict_inside_or_matte(cx_c, cy_c, z_c, pbox)
            out.append({"at": {time_key: t_c}, "cx": nx, "cy": ny, "zoom": nz, "ease": "linear"})
            prev_t = t_c
            changed = True
    out.append(cleaned[-1])
    return out, changed


def _travel_speed_fw(a: tuple[float, float, float], b: tuple[float, float, float], dur: float) -> float:
    """Travel speed between poses `a` and `b` over `dur` seconds in frame-widths/second (midpoint frame width)."""
    fw_mid = 1920.0 / math.sqrt(max(1e-6, float(a[2]) * float(b[2])))
    return math.hypot(b[0] - a[0], b[1] - a[1]) / fw_mid / max(1e-6, float(dur))


def _dist_fw(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    fw_mid = 1920.0 / math.sqrt(max(1e-6, float(a[2]) * float(b[2])))
    return math.hypot(b[0] - a[0], b[1] - a[1]) / fw_mid


def _zoom_rate(a: tuple[float, float, float], b: tuple[float, float, float], dur: float) -> float:
    """Zoom rate between poses `a` and `b` over `dur` seconds in octaves/second."""
    z0 = max(1e-6, float(a[2]))
    z1 = max(1e-6, float(b[2]))
    return abs(math.log2(z1 / z0)) / max(1e-6, float(dur))


def _arrive_time(dur: float, t0: float, naming_t: float | None) -> float:
    """Latest arrival offset (seconds into the shot) satisfying early arrival and >= min(2.0s, 55%*dur) hold."""
    hold_need = min(HOLD_MIN_S, HOLD_MIN_SHARE * dur)
    t_hold_cap = max(0.0, dur - hold_need)
    t_name_cap = ((naming_t - t0) - ARRIVE_BEFORE_WORD_S) if naming_t is not None else (ARRIVE_DEFAULT_FRAC * dur)
    return max(0.0, min(t_name_cap, t_hold_cap))


def naming_overlay_time(overlays: list | None, region_name: str | None, tm: Timing, t0: float, t1: float) -> float | None:
    """Earliest start time (in video seconds) of a spotlight or label targeting `region_name` inside `[t0, t1]`."""
    if not region_name or not overlays or tm is None:
        return None
    hits: list[float] = []
    for ov in overlays:
        if not isinstance(ov, dict):
            continue
        tid = ov.get("technique")
        p = ov.get("params") if isinstance(ov.get("params"), dict) else {}
        matched = False
        if tid in ("HI-01", "X-HI-01", "AN-01") and p.get("at") == region_name:
            matched = True
        elif tid in ("X-ANN-01", "X-ANN-02", "X-ANN-03"):
            matched = True
        elif tid == "KEY-01":
            for it in p.get("labels") or []:
                if isinstance(it, dict) and it.get("ref") == region_name and isinstance(it.get("at"), dict):
                    try:
                        kt = tm.resolve(it["at"])
                        hits.append(max(t0, min(t1, kt)))
                    except (AnchorError, KeyError, TypeError):
                        pass
        if matched and isinstance(ov.get("start"), dict):
            try:
                ot = tm.resolve(ov["start"])
                hits.append(max(t0, min(t1, ot)))
            except (AnchorError, KeyError, TypeError):
                pass
    return min(hits) if hits else None


def _build_main_camera(tid: str, region_name: str | None, from_ref: str | None, asset: dict, box,
                       prev_frame: tuple[float, float, float] | None, t0: float, t1: float,
                       overlays: list | None = None, tm: Timing | None = None, *,
                       fit_pct: float = VC.WHOLE_FIT_PCT, frame_fill: float | None = None,
                       sharp_zoom: float | None = None, heads=None, person: bool | None = None,
                       keep=None, points=None, fit_region: bool = False, point_zoom_limits=None) -> list[dict]:
    """Compute `[key, ...]` camera keys for an offered main-painting camera shot (`CAM-01/03/04/05`, `STATIC-01`)."""
    w = float(asset.get("width") or 1920.0)
    h = float(asset.get("height") or 1080.0)
    pbox = box if (isinstance(box, (list, tuple)) and len(box) == 4 and box[2] > box[0] and box[3] > box[1]) else (0.0, 0.0, w, h)
    regs = asset.get("regions") or {}
    reg = regs.get(region_name) if isinstance(region_name, str) else None
    rbox = VC.region_point_box(reg)
    fitted = fit_region and rbox is not None
    point_rows: list[tuple[str, tuple, float]] = []
    for p_name, p_at in sorted((p for p in points or [] if isinstance(p, (list, tuple)) and len(p) == 2), key=lambda p: p[1]):
        p_box = VC.region_point_box(regs.get(p_name))
        if p_box and not (point_rows and point_rows[-1][0] == p_name):
            point_rows.append((p_name, tuple(p_box), float(p_at)))

    whole = VC.whole_painting_frame(w, h, pbox, fit_pct=fit_pct)
    z_cap = VC.sharp_limit(w, h, sharp_zoom=sharp_zoom)
    z_cov = VC.cover_zoom(w, h, pbox)
    can_fill = z_cov <= z_cap + 1e-9
    z_floor = max(whole[2], z_cov) if (reg is not None and can_fill and not fitted) else whole[2]
    dur = max(0.2, float(t1) - float(t0))

    travel = (
        VC.region_travel_frames(
            reg, w, h, pbox, fit_pct=fit_pct, frame_fill=frame_fill, sharp_zoom=sharp_zoom,
            regions=regs, region_name=region_name, dur=dur, max_speed=MAX_TRAVEL_SPEED,
        )
        if reg is not None and not fitted else None
    )
    end = (
        travel["head"] if travel is not None
        else VC.region_frame(reg, w, h, pbox, fit_pct=fit_pct, frame_fill=frame_fill,
                             sharp_zoom=sharp_zoom, regions=regs, region_name=region_name)
    )
    if fitted:
        limits = point_zoom_limits or {}
        fit_points = [(p_box, limits.get(p_name)) for p_name, p_box, _ in point_rows]
        end = region_view_pose(rbox, pbox, z_cap, z_cov, heads or (), points=fit_points)
        z_floor = z_cov
        z_cap = max(z_cap, z_cov)
    t_name = naming_overlay_time(overlays, region_name, tm, t0, t1) if (region_name and tm is not None) else None
    t_arr = _arrive_time(dur, t0, t_name)

    def clamp(cx: float, cy: float, z: float) -> tuple[float, float, float]:
        z_eff = max(z_floor, float(z)) if reg is not None else float(z)
        if fitted:
            return strict_inside_or_matte(cx, cy, round(min(z_cap, z_eff), 5), pbox)
        return VC.fit_frame_to_box(cx, cy, z_eff, w, h, pbox, fit_pct=fit_pct, z_cap=z_cap)

    def filling_default() -> tuple[float, float, float]:
        if fitted:
            return strict_inside_or_matte(end[0], end[1], z_cov, pbox)
        if reg is not None and can_fill:
            return VC.fit_frame_to_box(end[0], end[1], z_cov, w, h, pbox, fit_pct=fit_pct, z_cap=z_cap)
        return whole

    def resolve_from(ref: str | None) -> tuple[float, float, float]:
        if ref == "whole":
            return filling_default() if fitted else whole
        if ref in (None, "previous"):
            if prev_frame is None or (fitted and prev_frame[2] < z_floor):
                return filling_default()
            return prev_frame
        target_reg = regs.get(ref) if isinstance(ref, str) else None
        if target_reg is not None:
            target_box = VC.region_point_box(target_reg)
            if fit_region and target_box:
                return region_view_pose(target_box, pbox, z_cap, z_cov, heads or ())
            return VC.region_frame(target_reg, w, h, pbox, fit_pct=fit_pct, frame_fill=frame_fill,
                                   sharp_zoom=sharp_zoom, regions=regs, region_name=ref)
        return prev_frame if prev_frame is not None else filling_default()

    def ensure_rbox(frame: tuple[float, float, float], target_end: tuple[float, float, float]) -> tuple[float, float, float]:
        """If clamping pushed `frame` so high in zoom that `rbox` is no longer inside it, fall back safely toward `target_end`."""
        if rbox is not None and not VC.box_inside_frame(rbox, *frame)[0]:
            return target_end
        return frame

    def push_on_end(pct: float = SAME_REGION_PUSH_PCT, ease: str = "inout_sine") -> list[dict]:
        if reg is None:
            # Whole painting: keep whole painting fit at start and gently drift in without clipping.
            end_drift = clamp(whole[0], whole[1], min(z_cap, whole[2] * (1.0 + min(pct, 0.035))))
            return [_key(0.0, whole, ease), _key(1.0, end_drift, "linear")]
        z0 = max(z_floor, end[2] / (1.0 + pct))
        start = ensure_rbox(clamp(end[0], end[1], z0), end)
        # If zoom was already near whole/cover floor so z0 == end[2], try a tiny inward push without exceeding sharp limit.
        if not fitted and abs(end[2] - start[2]) < 1e-4 and end[2] * (1.0 + 0.03) <= z_cap + 1e-6:
            end_pushed = ensure_rbox(clamp(end[0], end[1], min(z_cap, end[2] * 1.03)), end)
            return [_key(0.0, start, ease), _key(1.0, end_pushed, "linear")]
        return [_key(0.0, start, ease), _key(1.0, end, "linear")]

    def travel_to_end(start: tuple[float, float, float], travel_ease: str = TRAVEL_EASE,
                      fallback_pct: float = SAME_REGION_PUSH_PCT, fallback_ease: str = "inout_sine") -> list[dict]:
        dist = _dist_fw(start, end)
        z_ratio = abs(end[2] / max(1e-6, start[2]) - 1.0)
        if dist < 0.05 and z_ratio < 0.08:
            # Nearly the view the camera is already on: drift on from it. Starting 8% wider would pop out and push back.
            if rbox is None or VC.box_inside_frame(rbox, *start)[0]:
                if dist < 0.01 and z_ratio < 0.01:
                    drift_end = ensure_rbox(clamp(end[0], end[1], min(z_cap, max(end[2], start[2]) * (1.0 + STATIC_DRIFT_PCT))), end)
                    return [_key(0.0, start, "inout_sine"), _key(1.0, drift_end, "linear")]
                return [_key(0.0, start, "inout_sine"), _key(1.0, end, "linear")]
            return push_on_end(fallback_pct, fallback_ease)
        if t_arr < MIN_TRAVEL_S:
            return push_on_end(fallback_pct, fallback_ease)
        speed = dist / t_arr
        if speed > MAX_TRAVEL_SPEED + 1e-9 or _zoom_rate(start, end, t_arr) > ZOOM_RATE_MAX + 1e-9:
            return push_on_end(fallback_pct, fallback_ease)
        arrive_rel = max(0.05, min(0.90, t_arr / dur))
        z_arr = end[2] if start[2] >= end[2] else max(z_floor, end[2] / (1.0 + HOLD_PUSH_PCT))
        z_arr = min(max(z_arr, min(start[2], end[2])), max(start[2], end[2]))
        arr = ensure_rbox(clamp(end[0], end[1], z_arr), end)
        return [_key(0.0, start, travel_ease), _key(arrive_rel, arr, "linear"), _key(1.0, end, "linear")]

    # Calm views (worker camcalm). A region taller or wider than a covering frame, or covering most of the painting, is
    # held at covering zoom near where the camera is; only a person's figure (head first) or pointers along it in spoken
    # order move the camera along it, and always one way. A held view never cuts a person's head and keeps the heads that
    # belong to its region (mostly inside it). Heads come from the caller (the cast's people), else from the head finder.
    rbox_in = VC._clamp_rbox_to_pbox(rbox, pbox) if rbox is not None else None
    p_area = max(1.0, (pbox[2] - pbox[0]) * (pbox[3] - pbox[1]))
    area_share = ((rbox_in[2] - rbox_in[0]) * (rbox_in[3] - rbox_in[1]) / p_area) if rbox_in else 0.0
    found_head = travel.get("head_box") if travel is not None else None
    known_heads = [tuple(b) for b in heads] if heads is not None else ([tuple(found_head)] if found_head else [])
    is_person = bool(person) if person is not None else found_head is not None
    keep_boxes = [tuple(b) for b in keep] if keep is not None else heads_in_region(known_heads, rbox_in)
    big = (reg is not None and can_fill and not is_person and not fit_region
           and (travel is not None or area_share >= LARGE_REGION_SHARE))

    def continuity_start(target: tuple[float, float, float]) -> tuple[float, float, float] | None:
        """Where the shot starts when it moves on from the view before it (None: the shot starts on its own view)."""
        if from_ref is not None:
            return resolve_from(from_ref)
        if prev_frame is None:
            return None
        if tid == "CAM-05":
            return prev_frame
        if tid == "CAM-03" and prev_frame[2] > target[2] * 1.04:
            return prev_frame
        if tid == "CAM-01" and prev_frame[2] <= target[2] * 1.02:
            return prev_frame
        return None

    def one_way(poses) -> bool:
        return not turned_back([{"cx": p[0], "cy": p[1], "zoom": p[2]} for p in poses])

    def kept_count(pose, boxes) -> int:
        room = HEAD_ROOM * 1080.0 / pose[2]
        return sum(_keeps(b, pose, room if b in known_heads else 0.0, pbox[1]) for b in boxes)

    def hold_path(extra_keep=()) -> list[dict]:
        keep_all = keep_boxes + [b for b in extra_keep if b not in keep_boxes]
        if prev_frame is not None and from_ref != "whole":
            desired = prev_frame
        else:
            desired = (0.5 * (rbox_in[0] + rbox_in[2]), 0.5 * (rbox_in[1] + rbox_in[3]), z_cov)
        pose, _ = _view_search(desired, z_cov, w, h, pbox, rbox_in, known_heads, keep_all, fit_pct=fit_pct, z_cap=z_cap)
        if pose is None:
            # Every covering view cuts a head: the whole painting is the last resort.
            return [_key(0.0, whole, "linear"), _key(1.0, whole, "linear")]
        start = continuity_start(pose)
        if start is not None and (_dist_fw(start, pose) > 0.03 or abs(pose[2] / max(1e-6, start[2]) - 1.0) > 0.03):
            if (t_arr >= MIN_TRAVEL_S and _dist_fw(start, pose) / t_arr <= MAX_TRAVEL_SPEED + 1e-9
                    and _zoom_rate(start, pose, t_arr) <= ZOOM_RATE_MAX + 1e-9):
                arrive_rel = max(0.05, min(0.90, t_arr / dur))
                return [_key(0.0, start, TRAVEL_EASE), _key(arrive_rel, pose, "linear"), _key(1.0, pose, "linear")]
        return [_key(0.0, pose, "linear"), _key(1.0, held_drift(pose, keep_all), "linear")]

    def held_drift(pose, keep_all) -> tuple[float, float, float]:
        """The end of a held view's slow push: about the centre, else with one edge or corner of the frame fixed, so
        the push keeps every kept head whole and cuts none; no push when none of them does."""
        z1 = min(z_cap, pose[2] * (1.0 + HOLD_DRIFT_PCT))
        dw, dh = 960.0 / pose[2] - 960.0 / z1, 540.0 / pose[2] - 540.0 / z1
        for ax, ay in ((0, 0), (0, -1), (0, 1), (-1, 0), (1, 0), (-1, -1), (1, -1), (-1, 1), (1, 1)):
            drift = VC.fit_frame_to_box(pose[0] + ax * dw, pose[1] + ay * dh, z1, w, h, pbox, fit_pct=fit_pct, z_cap=z_cap)
            if not any(head_cut(hb, drift) for hb in known_heads) and kept_count(drift, keep_all) >= kept_count(pose, keep_all):
                return drift
        return pose

    def points_path() -> list[dict] | None:
        """Pointers along a big region in spoken order: arrive at each named part before its word, one way."""
        boxes = [b for _, b, _ in point_rows]
        centre = (0.5 * (rbox_in[0] + rbox_in[2]), 0.5 * (rbox_in[1] + rbox_in[3]), z_cov)
        _, missing = _view_search(centre, z_cov, w, h, pbox, rbox_in, known_heads, keep_boxes + boxes,
                                  fit_pct=fit_pct, z_cap=z_cap)
        if missing == 0:
            return None                 # one held view keeps every named part: hold it
        poses = []
        for _, b, _ in point_rows:
            p, miss = _view_search((0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3]), z_cov), z_cov, w, h, pbox, None,
                                   known_heads, [b], fit_pct=fit_pct, z_cap=z_cap)
            if p is None or miss:
                return None
            poses.append(p)
        if not one_way(poses):
            return None
        first = continuity_start(poses[0])
        for origin in ([first] if first is not None and one_way([first] + poses) else []) + [poses[0]]:
            keys = [_key(0.0, origin, "linear")]
            cur, cur_t, ok = origin, 0.0, True
            for (_, _, at), p in zip(point_rows, poses):
                if _dist_fw(cur, p) < 0.02 and abs(p[2] / max(1e-6, cur[2]) - 1.0) < 0.02:
                    continue
                need = max(MIN_TRAVEL_S, _dist_fw(cur, p) / MAX_TRAVEL_SPEED,
                           abs(math.log2(p[2] / max(1e-6, cur[2]))) / ZOOM_RATE_MAX)
                arrive = min(dur, max(0.0, at - t0 - ARRIVE_BEFORE_WORD_S))
                depart = arrive - need
                if depart < cur_t - 1e-6:
                    ok = False
                    break
                if depart / dur > keys[-1]["at"]["rel"] + 1e-3:
                    keys.append(_key(depart / dur, cur, "inout_sine"))
                else:
                    keys[-1]["ease"] = "inout_sine"
                keys.append(_key(arrive / dur, p, "linear"))
                cur, cur_t = p, arrive
            if ok:
                if keys[-1]["at"]["rel"] < 1.0 - 1e-4:
                    keys.append(_key(1.0, cur, "linear"))
                return keys
        return None

    if big:
        if len(point_rows) >= 2:
            path = points_path()
            if path is not None:
                return path
        return hold_path([b for _, b, _ in point_rows])

    # Oversized tall/wide regions: stay at filling zoom and travel from head end to tail end, or hold head end when short.
    if travel is not None:
        head_box = travel["head_box"]

        def clear_of_heads(pose, own_head):
            """The pose moved, at its zoom, as little as it takes to cut no one's head (keeping the person's own)."""
            if not known_heads or not any(head_cut(hb, pose) for hb in known_heads):
                return pose
            moved, missing = _view_search(pose, pose[2], w, h, pbox, None, known_heads,
                                          [tuple(own_head)] if own_head is not None else [], fit_pct=fit_pct, z_cap=z_cap)
            return moved if moved is not None and not missing else pose

        def ends(frames):
            return dict(frames, head=clear_of_heads(frames["head"], head_box), tail=clear_of_heads(frames["tail"], None))

        travel = ends(travel)
        head_pose = travel["head"]
        tail_pose = travel["tail"]

        def ensure_head(frame: tuple[float, float, float], target_pose: tuple[float, float, float]) -> tuple[float, float, float]:
            if head_box is not None and not VC.box_inside_frame(head_box, *frame)[0]:
                return target_pose
            return frame

        def hold_head(pose: tuple[float, float, float], pct: float = SAME_REGION_PUSH_PCT,
                      ease: str = "inout_sine") -> list[dict]:
            z0 = max(z_floor, pose[2] / (1.0 + pct))
            start = ensure_head(clamp(pose[0], pose[1], z0), pose)
            if abs(pose[2] - start[2]) < 1e-4 and pose[2] * 1.03 <= z_cap + 1e-6:
                end_pushed = ensure_head(clamp(pose[0], pose[1], min(z_cap, pose[2] * 1.03)), pose)
                return [_key(0.0, start, ease), _key(1.0, end_pushed, "linear")]
            return [_key(0.0, start, ease), _key(1.0, pose, "linear")]

        def direct_travel() -> list[dict]:
            dist_ht = _dist_fw(head_pose, tail_pose)
            if dur < MIN_TRAVEL_S or dist_ht < 0.05 or dist_ht / dur > MAX_TRAVEL_SPEED + 1e-9:
                return hold_head(head_pose, SAME_REGION_PUSH_PCT, "inout_sine")
            if t_name is not None and head_box is not None and t_name > t0 + 1e-6:
                pose_at_name = VC.camera_at([(t0, *head_pose, "inout_sine"), (t1, *tail_pose, "linear")], t_name)
                if not VC.box_inside_frame(head_box, *pose_at_name)[0]:
                    hold_s = min(dur - MIN_TRAVEL_S, max(0.0, t_name - t0))
                    rem = dur - hold_s
                    if rem >= MIN_TRAVEL_S:
                        t_rem = VC.region_travel_frames(
                            reg, w, h, pbox, fit_pct=fit_pct, frame_fill=frame_fill, sharp_zoom=sharp_zoom,
                            regions=regs, region_name=region_name, dur=rem, max_speed=MAX_TRAVEL_SPEED,
                        )
                        t_rem = ends(t_rem) if t_rem is not None else None
                        if t_rem is not None:
                            d_rem = _dist_fw(t_rem["head"], t_rem["tail"])
                            if d_rem >= 0.05 and d_rem / rem <= MAX_TRAVEL_SPEED + 1e-9:
                                hold_rel = max(0.05, min(0.90, hold_s / dur))
                                t_hold = t0 + hold_rel * dur
                                keys_chk = [(t0, *t_rem["head"], "linear"), (t_hold, *t_rem["head"], "inout_sine"), (t1, *t_rem["tail"], "linear")]
                                if VC.box_inside_frame(head_box, *VC.camera_at(keys_chk, t_name))[0]:
                                    return [_key(0.0, t_rem["head"], "linear"),
                                            _key(hold_rel, t_rem["head"], "inout_sine"),
                                            _key(1.0, t_rem["tail"], "linear")]
                    return hold_head(head_pose, HOLD_PUSH_PCT, "inout_sine")
            return [_key(0.0, head_pose, "inout_sine"), _key(1.0, tail_pose, "linear")]

        if tid == "STATIC-01":
            return hold_head(head_pose, STATIC_DRIFT_PCT, "linear")

        prior_start: tuple[float, float, float] | None = None
        prior_ease = TRAVEL_EASE
        if tid == "CAM-01":
            prior_ease = "inout_sine"
            if from_ref is not None:
                prior_start = resolve_from(from_ref)
            elif prev_frame is not None and prev_frame[2] <= head_pose[2] * 1.02 and (not can_fill or prev_frame[2] >= z_cov - 1e-5):
                prior_start = prev_frame
        elif tid == "CAM-03":
            prior_ease = TRAVEL_EASE
            if from_ref is not None:
                prior_start = resolve_from(from_ref)
            elif prev_frame is not None and prev_frame[2] > head_pose[2] * 1.04:
                prior_start = prev_frame
        elif tid == "CAM-04":
            prior_ease = "inout_sine"
            if from_ref is not None:
                prior_start = resolve_from(from_ref)
        else:
            prior_ease = TRAVEL_EASE
            prior_start = resolve_from(from_ref) if from_ref is not None else prev_frame

        if prior_start is not None:
            # A person's figure is travelled head first and one way: from where the camera is to the head end and on
            # to the tail when that goes on in the same direction; from beyond the head (the feet) up to the head,
            # where the view then stays. Too fast a move to reach the head end cuts to it instead.
            dist_p = _dist_fw(prior_start, head_pose)
            z_ratio_p = abs(head_pose[2] / max(1e-6, prior_start[2]) - 1.0)
            if (dist_p >= 0.05 or z_ratio_p >= 0.08) and t_arr >= MIN_TRAVEL_S:
                if dist_p / t_arr <= MAX_TRAVEL_SPEED + 1e-9 and _zoom_rate(prior_start, head_pose, t_arr) <= ZOOM_RATE_MAX + 1e-9:
                    arrive_rel = max(0.05, min(0.90, t_arr / dur))
                    rem_dur = dur * (1.0 - arrive_rel)
                    t_rem = (
                        VC.region_travel_frames(
                            reg, w, h, pbox, fit_pct=fit_pct, frame_fill=frame_fill, sharp_zoom=sharp_zoom,
                            regions=regs, region_name=region_name, dur=rem_dur, max_speed=MAX_TRAVEL_SPEED,
                        )
                        if rem_dur >= MIN_TRAVEL_S else None
                    )
                    t_rem = ends(t_rem) if t_rem is not None else None
                    if t_rem is not None:
                        d_rem = _dist_fw(t_rem["head"], t_rem["tail"])
                        d_to_head = _dist_fw(prior_start, t_rem["head"])
                        onward = [_key(0.0, prior_start, prior_ease),
                                  _key(arrive_rel, t_rem["head"], "inout_sine"),
                                  _key(1.0, t_rem["tail"], "linear")]
                        if (d_rem >= 0.05 and d_rem / rem_dur <= MAX_TRAVEL_SPEED + 1e-9
                                and d_to_head / t_arr <= MAX_TRAVEL_SPEED + 1e-9
                                and _zoom_rate(prior_start, t_rem["head"], t_arr) <= ZOOM_RATE_MAX + 1e-9
                                and not turned_back(onward)):
                            return onward
                    z_arr = head_pose[2] if prior_start[2] >= head_pose[2] else max(z_floor, head_pose[2] / (1.0 + HOLD_PUSH_PCT))
                    arr = ensure_head(clamp(head_pose[0], head_pose[1], z_arr), head_pose)
                    to_head = [_key(0.0, prior_start, prior_ease), _key(arrive_rel, arr, "linear"), _key(1.0, head_pose, "linear")]
                    if turned_back(to_head):
                        to_head = [_key(0.0, prior_start, prior_ease), _key(arrive_rel, head_pose, "linear"), _key(1.0, head_pose, "linear")]
                    return to_head
        return direct_travel()

    if tid == "STATIC-01":
        return push_on_end(STATIC_DRIFT_PCT, "linear")

    if tid == "CAM-01":
        if from_ref is not None:
            return travel_to_end(resolve_from(from_ref), "inout_sine")
        if (prev_frame is not None and rbox is not None and VC.box_inside_frame(rbox, *prev_frame)[0]
                and prev_frame[2] <= end[2] * 1.02 and (not fitted or prev_frame[2] >= z_floor)):
            return travel_to_end(prev_frame, "inout_sine")
        return push_on_end(SAME_REGION_PUSH_PCT, "inout_sine")

    if tid == "CAM-03":
        if from_ref is not None:
            start = resolve_from(from_ref)
        elif prev_frame is not None and prev_frame[2] > end[2] * 1.04:
            start = prev_frame
        else:
            start = clamp(end[0], end[1], min(z_cap, end[2] * (1.0 + PULL_START_PCT)))
        if reg is None:
            # Pulling back to the whole painting: smooth pull-back across the shot, guarding against excessive speed and zoom rate.
            octaves = min(ZOOM_RATE_MAX * dur, 30.0)         # 2 ** 30 is far past any zoom cap; a long shot must not overflow the power
            z_pull_max = max(whole[2], min(z_cap, math.floor(end[2] * (2.0 ** octaves) * 1e5) / 1e5))
            if _zoom_rate(start, end, dur) > ZOOM_RATE_MAX + 1e-9:
                z_target = z_pull_max if start[2] >= end[2] else max(whole[2], end[2])
                start = VC.fit_frame_to_box(start[0], start[1], z_target, w, h, pbox, fit_pct=fit_pct, z_cap=z_pull_max)
            if _travel_speed_fw(start, end, dur) > MAX_TRAVEL_SPEED + 1e-9:
                start = VC.fit_frame_to_box(whole[0], whole[1], min(z_pull_max, whole[2] * 1.35), w, h, pbox, fit_pct=fit_pct, z_cap=z_pull_max)
            if abs(start[2] - end[2]) < 1e-3 and _dist_fw(start, end) < 0.02:
                start = VC.fit_frame_to_box(whole[0], whole[1], min(z_pull_max, whole[2] * (1.0 + PULL_START_PCT)), w, h, pbox, fit_pct=fit_pct, z_cap=z_pull_max)
            return [_key(0.0, start, TRAVEL_EASE), _key(1.0, end, "linear")]
        # Pulling back to a wider band/region: arrive early at the filling region frame so the named region sits cleanly in frame.
        dist = _dist_fw(start, end)
        if (dist >= 0.05 or start[2] > end[2] * 1.08) and t_arr >= MIN_TRAVEL_S and (dist / t_arr) <= MAX_TRAVEL_SPEED + 1e-9 and _zoom_rate(start, end, t_arr) <= ZOOM_RATE_MAX + 1e-9:
            arrive_rel = max(0.05, min(0.90, t_arr / dur))
            z_arr = min(z_cap, end[2] * (1.0 + min(0.02, HOLD_PUSH_PCT)))
            arr = clamp(end[0], end[1], z_arr)
            if rbox is not None and not VC.box_inside_frame(rbox, *arr)[0]:
                arr = end
            return [_key(0.0, start, TRAVEL_EASE), _key(arrive_rel, arr, "linear"), _key(1.0, end, "linear")]
        if fitted and from_ref not in (None, "whole", "previous") and from_ref in regs:
            if _travel_speed_fw(start, end, dur) <= MAX_TRAVEL_SPEED and _zoom_rate(start, end, dur) <= ZOOM_RATE_MAX:
                return [_key(0.0, start, "inout_sine"), _key(1.0, end, "linear")]
        gentle_start = clamp(end[0], end[1], min(z_cap, end[2] * 1.08))
        if rbox is not None and VC.box_inside_frame(rbox, *gentle_start)[0]:
            return [_key(0.0, gentle_start, "inout_sine"), _key(1.0, end, "linear")]
        return push_on_end(HOLD_PUSH_PCT, "inout_sine")

    if tid == "CAM-04":
        if from_ref is not None:
            return travel_to_end(resolve_from(from_ref), "inout_sine")
        if reg is None:
            bw, bh = pbox[2] - pbox[0], pbox[3] - pbox[1]
            z = max(whole[2], min(z_cap, z_cov))
            hw = 1920.0 / (2.0 * z)
            hh = 1080.0 / (2.0 * z)
            if bh > 2.0 * hh + 40.0:
                y_bot = min(pbox[3] - hh, pbox[1] + bh * 0.72)
                y_top = max(pbox[1] + hh, pbox[1] + bh * 0.28)
                max_dy = MAX_TRAVEL_SPEED * dur * (1920.0 / z)
                if y_bot - y_top > max_dy:
                    mid = 0.5 * (y_bot + y_top)
                    y_bot, y_top = mid + 0.5 * max_dy, mid - 0.5 * max_dy
                cx_mid = 0.5 * (pbox[0] + pbox[2])
                return [_key(0.0, clamp(cx_mid, y_bot, z), "inout_sine"),
                        _key(1.0, clamp(cx_mid, y_top, z), "linear")]
            if bw > 2.0 * hw + 40.0:
                x_left = max(pbox[0] + hw, pbox[0] + bw * 0.28)
                x_right = min(pbox[2] - hw, pbox[0] + bw * 0.72)
                max_dx = MAX_TRAVEL_SPEED * dur * (1920.0 / z)
                if x_right - x_left > max_dx:
                    mid = 0.5 * (x_left + x_right)
                    x_left, x_right = mid - 0.5 * max_dx, mid + 0.5 * max_dx
                cy_mid = 0.5 * (pbox[1] + pbox[3])
                return [_key(0.0, clamp(x_left, cy_mid, z), "inout_sine"),
                        _key(1.0, clamp(x_right, cy_mid, z), "linear")]
            return push_on_end(SAME_REGION_PUSH_PCT, "inout_sine")
        # Vertical upward glide along a detail region, arriving on `end` by `t_arr` and holding with gentle push.
        rh = (rbox[3] - rbox[1]) if rbox is not None else 0.0
        dy = min(0.25 * rh, 0.30 * (1080.0 / end[2]))
        if dy >= 20.0 and t_arr >= MIN_TRAVEL_S:
            start = clamp(end[0], end[1] + dy, max(z_floor, end[2] / (1.0 + HOLD_PUSH_PCT)))
            if _dist_fw(start, end) / t_arr <= MAX_TRAVEL_SPEED + 1e-9 and _zoom_rate(start, end, t_arr) <= ZOOM_RATE_MAX + 1e-9:
                arrive_rel = max(0.05, min(0.90, t_arr / dur))
                z_arr = max(z_floor, end[2] / (1.0 + HOLD_PUSH_PCT))
                arr = ensure_rbox(clamp(end[0], end[1], z_arr), end)
                return [_key(0.0, start, "inout_sine"), _key(arrive_rel, arr, "linear"), _key(1.0, end, "linear")]
        return push_on_end(SAME_REGION_PUSH_PCT, "inout_sine")

    # Default (`CAM-05` Zoom and shift): travel from `from_ref` (default "previous", else filling default) -> `end`.
    eff_from = from_ref or "previous"
    return travel_to_end(resolve_from(eff_from), TRAVEL_EASE)


_UNSET_REGION = object()


def _pose(key) -> tuple[float, float, float]:
    return (float(key["cx"]), float(key["cy"]), float(key["zoom"]))


def edge_speed(a: tuple[float, float, float], b: tuple[float, float, float], seconds: float) -> float:
    """How fast the frame edges move (px/s at 1080p) going from pose `a` to pose `b` in `seconds`: the push plus the pan."""
    if seconds <= 1e-6:
        return math.inf
    push = 960.0 * abs(math.log(b[2] / max(1e-9, a[2])))
    pan = math.hypot(b[0] - a[0], b[1] - a[1]) * min(a[2], b[2])
    return (push + pan) / seconds


def drift_ratio(seconds: float) -> float:
    """The zoom ratio of a drift over `seconds` whose frame edges move `DRIFT_MIN_PX_S`, at most 1 + `DRIFT_MAX_PCT`."""
    return min(1.0 + DRIFT_MAX_PCT, math.exp(DRIFT_MIN_PX_S * max(0.0, seconds) / 960.0))


def _along(a: tuple[float, float, float], b: tuple[float, float, float], s: float) -> tuple[float, float, float]:
    """The pose a share `s` of the way from `a` to `b`, as the engine moves: centre in a line, zoom in log space."""
    return (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s, math.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * s))


def _edge_bulge(half: float, z0: float, z1: float) -> float:
    """How far a frame edge held fixed at both ends of a zoom from `z0` to `z1` swings inward on the way (zoom moves
    in log space, so the edge does not stay put): the extra end offset outward that keeps it from crossing back."""
    a0, a1 = half / z0, half / z1
    worst = 0.0
    for i in range(1, 100):
        s = i / 100.0
        inward = (1.0 - s) * a0 + s * a1 - half / math.exp(math.log(z0) + (math.log(z1) - math.log(z0)) * s)
        worst = max(worst, inward / s)
    return worst + 0.01


def drift_candidates(pose, ratio: float, fit):
    """Other ends of a drift from `pose`: a push by `ratio` and a pull about the centre, else with one edge or corner
    of the frame fixed (pushes first; each also with the fixed edge set out by its mid-zoom swing, `_edge_bulge`), each
    passed through `fit(cx, cy, z)`. An end whose zoom `fit` had to change is no drift (it would be a pan) and is
    skipped."""
    anchors = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
    order = [(ratio, (0, 0)), (1.0 / ratio, (0, 0))] + [(r, a) for r in (ratio, 1.0 / ratio) for a in anchors]
    for r, (ax, ay) in order:
        z1 = pose[2] * r
        dw = 960.0 / pose[2] - 960.0 / z1
        dh = 540.0 / pose[2] - 540.0 / z1
        for bulge in ((False, True) if ax or ay else (False,)):
            ex = math.copysign(_edge_bulge(960.0, pose[2], z1), dw) if ax and bulge else 0.0
            ey = math.copysign(_edge_bulge(540.0, pose[2], z1), dh) if ay and bulge else 0.0
            cand = fit(pose[0] + ax * (dw + ex), pose[1] + ay * (dh + ey), z1)
            if abs(math.log(cand[2] / z1)) <= 1e-4:
                yield cand


def _path_ok(a, b, ref, accept, steps: int = 12) -> bool:
    """Every pose on the way from `a` to `b` (ends included) passes `accept(ref, pose)`."""
    return all(accept(ref, _along(a, b, i / steps)) for i in range(steps + 1))


def keep_alive(keys: list[dict], dur: float, accept, fit) -> list[dict]:
    """A held end of a shot (its last two keys show the same view, or as good as) drifts so it never reads as a freeze:
    its edges move at least `DRIFT_MIN_PX_S`, scaled with the held time (`drift_ratio`). After an arrival the designed
    view is kept as the end and the arrival lands a little wider (or tighter) to push (pull) into it; a hold from the
    shot's first key (which may continue the shot before) keeps its start and drifts out from it instead. Every pose on
    the way must pass `accept(view, pose)`, `view` being the held view. A single key becomes a held pair first. Keys
    are returned unchanged when no drift is accepted, the hold is under a second, or the end already moves."""
    if not keys:
        return keys
    if len(keys) == 1:
        keys = [dict(keys[0], at={"rel": 0.0}, ease="linear"), dict(keys[0], at={"rel": 1.0}, ease="linear")]
    a, b = keys[-2], keys[-1]
    held = (float(b["at"]["rel"]) - float(a["at"]["rel"])) * dur
    if held < 1.0:
        return keys
    start, end = _pose(a), _pose(b)
    if edge_speed(start, end, held) >= DRIFT_HELD_PX_S:
        return keys                     # a designed move, not a hold
    keep_end = len(keys) > 2 and float(a["at"]["rel"]) > 0.0
    view = end if keep_end else start
    ratio = drift_ratio(held)
    # after an arrival that zoomed out the drift pulls on out; otherwise it pushes in (pulls only where it cannot)
    pull_on = keep_end and float(a["zoom"]) < float(keys[-3]["zoom"]) * 0.999
    for tries in (ratio, math.sqrt(ratio)):
        for cand in drift_candidates(view, (tries if pull_on else 1.0 / tries) if keep_end else tries, fit):
            p0, p1 = (cand, view) if keep_end else (view, cand)
            if edge_speed(p0, p1, held) >= DRIFT_MIN_PX_S * 0.5 and _path_ok(p0, p1, view, accept):
                if keep_end:
                    return keys[:-2] + [_key(a["at"]["rel"], cand, a["ease"]), dict(b)]
                return keys[:-1] + [_key(b["at"]["rel"], cand, b["ease"])]
    return keys


def ease_into_drift(keys: list[dict], dur: float) -> list[dict]:
    """No stop-then-restart at an arrival: where an eased move ends at rest and a linear drift goes on from it, the drift
    speeds up from rest (in_quad) and joins its constant speed with no jump, along the same path."""
    out = [dict(keys[0])] if keys else []
    for i in range(1, len(keys)):
        k = dict(keys[i])
        if (i < len(keys) - 1 and keys[i - 1].get("ease") in ENDS_AT_REST and k.get("ease") == "linear"):
            a, b = _pose(k), _pose(keys[i + 1])
            seg = (float(keys[i + 1]["at"]["rel"]) - float(k["at"]["rel"])) * dur
            ramp = min(ARRIVAL_RAMP_MAX_S, ARRIVAL_RAMP_SHARE * seg)
            if a != b and ramp >= 0.2:
                f = ramp / (2.0 * seg - ramp)       # the in_quad part covers this share of the path: its end speed is the drift's
                mid = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, math.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * f))
                k["ease"] = "in_quad"
                out.append(k)
                out.append(_key(float(k["at"]["rel"]) + ramp / dur, mid, "linear"))
                continue
        out.append(k)
    return out


def _people_args(region_name, asset, box, heads, person, keep):
    """The heads a view must never cut and the boxes it keeps, as `_build_main_camera` decides them."""
    w = float(asset.get("width") or 1920.0)
    h = float(asset.get("height") or 1080.0)
    pbox = box if (isinstance(box, (list, tuple)) and len(box) == 4 and box[2] > box[0] and box[3] > box[1]) else (0.0, 0.0, w, h)
    regs = asset.get("regions") or {}
    reg = regs.get(region_name) if isinstance(region_name, str) else None
    rbox = VC.region_point_box(reg)
    rbox_in = VC._clamp_rbox_to_pbox(rbox, pbox) if rbox is not None else None
    found = VC.find_head_region(region_name, reg, regs) if reg is not None else None
    found_box = VC._clamp_rbox_to_pbox(found[1], pbox) if found else None
    known = [tuple(b) for b in heads] if heads is not None else ([tuple(found_box)] if found_box else [])
    is_person = bool(person) if person is not None else found_box is not None
    wanted = [tuple(b) for b in keep] if keep is not None else heads_in_region(known, rbox_in)
    if is_person and found_box and tuple(found_box) not in wanted:
        wanted.append(tuple(found_box))
    return known, wanted, pbox, rbox_in, is_person


def settled_view(region_name: str | None, asset: dict, box, *, heads=None, person: bool | None = None, keep=None,
                 fit_pct: float = VC.WHOLE_FIT_PCT, frame_fill: float | None = None,
                 sharp_zoom: float | None = None) -> tuple[float, float, float]:
    """What a moment on `region_name` (None: the whole painting) shows once the camera has settled, with no view before
    it: the pose `build_main_camera` holds or arrives at. The composer and the validation compare these to keep a view."""
    keys = _build_main_camera("STATIC-01", region_name, None, asset, box, None, 0.0, 6.0, fit_pct=fit_pct,
                              frame_fill=frame_fill, sharp_zoom=sharp_zoom, heads=heads, person=person, keep=keep)
    last = keys[-1]
    return (last["cx"], last["cy"], last["zoom"])


def build_main_camera(tid: str, region_name: str | None, from_ref: str | None, asset: dict, box,
                      prev_frame: tuple[float, float, float] | None, t0: float, t1: float,
                      overlays: list | None = None, tm: Timing | None = None, *,
                      fit_pct: float = VC.WHOLE_FIT_PCT, frame_fill: float | None = None,
                      sharp_zoom: float | None = None, prev_region=_UNSET_REGION,
                      heads=None, person: bool | None = None, keep=None, points=None,
                      fit_region: bool = False, point_zoom_limits=None) -> list[dict]:
    """Camera keys for a main-painting shot, continuing from `prev_frame` (the previous shot's last pose) when given.

    `heads`: the boxes of the people's heads on the painting (from the cast), which no view may cut; None lets the head
    finder find the head of a figure region. `person`: whether the region is a person's figure (None: the head finder
    decides). `keep`: boxes the view keeps whole (default: the heads mostly inside the region). `points`: `(region, t)`
    pointer targets with their word times, in any order. `fit_region` fills the frame at named endpoints, including
    the starting region of a pull, and keeps the region and point targets whole whenever they fit.
    `point_zoom_limits` gives the largest zoom at which each region can still carry a mark."""
    keys = _continued_camera(tid, region_name, from_ref, asset, box, prev_frame, t0, t1, overlays, tm,
                             fit_pct=fit_pct, frame_fill=frame_fill, sharp_zoom=sharp_zoom, prev_region=prev_region,
                             heads=heads, person=person, keep=keep, points=points, fit_region=fit_region,
                             point_zoom_limits=point_zoom_limits)
    if not keys:
        return keys
    w = float(asset.get("width") or 1920.0)
    h = float(asset.get("height") or 1080.0)
    regs = asset.get("regions") or {}
    known, wanted, pbox, rbox_in, _ = _people_args(region_name, asset, box, heads, person, keep)
    z_cap = max(VC.sharp_limit(w, h, sharp_zoom=sharp_zoom), max(float(k["zoom"]) for k in keys))
    inside = [b for b in [rbox_in] + [VC.region_point_box(regs.get(p[0])) for p in points or []
                                      if isinstance(p, (list, tuple)) and len(p) == 2] if b]
    accept = drift_accepts(known, wanted, inside, pbox)

    def fit(cx, cy, z):
        return VC.fit_frame_to_box(cx, cy, z, w, h, pbox, fit_pct=fit_pct, z_cap=z_cap)

    dur = max(0.2, float(t1) - float(t0))
    return ease_into_drift(keep_alive(keys, dur, accept, fit), dur)


def drift_accepts(heads, keep, inside, pbox):
    """`accept(view, pose)` for `keep_alive`: a pose on the drift cuts no head the held view does not cut, keeps whole
    what the view keeps whole, and keeps each box of `inside` within the frame along every axis on which the view
    holds it (within a screen pixel); a view that shows only painting never drifts past the painting."""
    def spans(pose):
        hw, hh = 960.0 / pose[2], 540.0 / pose[2]
        return ((pose[0] - hw, pose[0] + hw), (pose[1] - hh, pose[1] + hh))

    def held(b, pose, tol):
        (fx0, fx1), (fy0, fy1) = spans(pose)
        t = tol / pose[2]
        return (fx0 - t <= b[0] and b[2] <= fx1 + t, fy0 - t <= b[1] and b[3] <= fy1 + t)

    def accept(view, pose) -> bool:
        if _share_inside(_pose_rect(view), pbox) >= 1.0 - 1e-9 and _share_inside(_pose_rect(pose), pbox) < 1.0 - 1e-6:
            return False
        if any(head_cut(hb, pose) and not head_cut(hb, view) for hb in heads):
            return False
        room_v, room_p = HEAD_ROOM * 1080.0 / view[2], HEAD_ROOM * 1080.0 / pose[2]
        if any(_keeps(b, view, room_v if b in heads else 0.0, pbox[1]) and not _keeps(b, pose, room_p if b in heads else 0.0, pbox[1])
               for b in keep):
            return False
        for b in inside:
            was, now = held(b, view, 0.5), held(b, pose, 1.0)
            if (was[0] and not now[0]) or (was[1] and not now[1]):
                return False
        return True
    return accept


def _continued_camera(tid, region_name, from_ref, asset, box, prev_frame, t0, t1, overlays, tm, *, fit_pct,
                      frame_fill, sharp_zoom, prev_region, heads, person, keep, points, fit_region,
                      point_zoom_limits) -> list[dict]:
    """`_build_main_camera`'s keys, continuing from `prev_frame` (holding it, or starting from it) where that fits."""
    if prev_frame is not None and prev_region is not _UNSET_REGION and from_ref is not None and from_ref == prev_region:
        from_ref = "previous"       # the region the camera already shows: start from where it actually is
    keys = _build_main_camera(tid, region_name, from_ref, asset, box, prev_frame, t0, t1,
                              overlays, tm, fit_pct=fit_pct, frame_fill=frame_fill, sharp_zoom=sharp_zoom,
                              heads=heads, person=person, keep=keep, points=points, fit_region=fit_region,
                              point_zoom_limits=point_zoom_limits)
    if prev_frame is None or not keys:
        return keys

    w = float(asset.get("width") or 1920.0)
    h = float(asset.get("height") or 1080.0)
    regs = asset.get("regions") or {}
    reg = regs.get(region_name) if isinstance(region_name, str) else None
    known, wanted, pbox, rbox_in, is_person = _people_args(region_name, asset, box, heads, person, keep)
    z_cov = VC.cover_zoom(w, h, pbox)
    z_cap = VC.sharp_limit(w, h, sharp_zoom=sharp_zoom)
    can_fill = z_cov <= z_cap + 1e-9
    is_oversized = bool(reg is not None and VC.region_oversized_axis(reg, w, h, pbox, sharp_zoom=sharp_zoom) is not None)
    p_area = max(1.0, (pbox[2] - pbox[0]) * (pbox[3] - pbox[1]))
    big = bool(rbox_in and not is_person
               and (is_oversized or (rbox_in[2] - rbox_in[0]) * (rbox_in[3] - rbox_in[1]) / p_area >= LARGE_REGION_SHARE))
    point_boxes = [VC.region_point_box(regs.get(p[0])) for p in points or [] if isinstance(p, (list, tuple)) and len(p) == 2]

    def frame(key):
        return (key["cx"], key["cy"], key["zoom"])

    def close(a, b, limit):
        return _dist_fw(a, b) <= limit and abs(b[2] / max(1e-6, a[2]) - 1.0) <= limit

    # The view before may be kept only when it cuts no head and keeps what this shot must keep whole.
    room = HEAD_ROOM * 1080.0 / max(1e-6, prev_frame[2])
    prev_ok = (not any(head_cut(hb, prev_frame) for hb in known)
               and all(_keeps(b, prev_frame, room, pbox[1]) for b in wanted)
               and all(b and VC.box_inside_frame(b, *prev_frame, tol=0)[0] for b in point_boxes))
    may_hold_previous = not (fit_region and (rbox_in or from_ref in regs)) or prev_frame == frame(keys[-1])
    if (may_hold_previous and prev_region is not _UNSET_REGION and prev_region == region_name and prev_ok
            and not (big and prev_frame[2] > z_cov * 1.02)):
        return [_key(0.0, prev_frame), _key(1.0, prev_frame)]
    if (may_hold_previous and prev_ok and close(prev_frame, frame(keys[-1]), 0.03)
            and not (is_oversized and any(not close(frame(k), frame(keys[-1]), 0.05) for k in keys))):
        return [_key(0.0, prev_frame), _key(1.0, prev_frame)]
    fixed_start = fit_region and (from_ref in regs or tid == "STATIC-01" and rbox_in is not None)
    if (prev_ok and not fixed_start and close(prev_frame, frame(keys[0]), 0.12)
            and (reg is None or (not fit_region and not can_fill) or prev_frame[2] >= z_cov)):
        snapped = [dict(k, at=dict(k["at"])) for k in keys]
        snapped[0].update(cx=prev_frame[0], cy=prev_frame[1], zoom=prev_frame[2])
        if not turned_back(snapped):
            return snapped
    return keys
