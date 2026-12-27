"""Tier 1 deterministic visual checks run before/alongside AI vision review.

Zero network, zero model calls, fast pure-geometry and timing checks.
Each finding is a dict: {"shot": str, "code": str, "detail": str, "tier": 1}.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable, Sequence

from bti.engine.camera_motion import turn_backs
from bti.engine.limits import CANVAS_H, CANVAS_W
from bti.identity.end_screen import SHOT_ID as END_SCREEN_ID

W, H = float(CANVAS_W), float(CANVAS_H)
MAP_DWELL_MIN_S = 0.45
MAP_PUSH_OVER_S = 0.25
KEY_FAR_SHARE = 0.45
MAIN_GAP_MAX_S = 95.0
CLIP_SHORT_TOLERANCE_S = 0.5

NON_MAIN_TECHNIQUES = frozenset({
    "MAP-01", "TIME-01", "TREE-01", "NUM-01", "DOC-01", "FOOT-01", "LAY-01", "X-LAY-01",
})


@dataclass(frozen=True)
class CheckContext:
    storyboard: dict
    raw_shots: list[dict]
    assets: dict
    picks: dict | None = None
    visual: dict | None = None


Tier1Strategy = Callable[[CheckContext], list[dict]]


def _shot_span(shots: list[dict], idx: int, storyboard: dict) -> tuple[float, float] | None:
    shot = shots[idx]
    t0, t1 = shot.get("_t0"), shot.get("_t1")
    if isinstance(t0, (int, float)) and isinstance(t1, (int, float)):
        return float(t0), float(t1)
    start_obj = shot.get("start")
    s = start_obj.get("t") if isinstance(start_obj, dict) else start_obj
    if not isinstance(s, (int, float)):
        return None
    s = float(s)
    if idx + 1 < len(shots):
        nxt = shots[idx + 1].get("start")
        e = nxt.get("t") if isinstance(nxt, dict) else nxt
        if isinstance(e, (int, float)):
            return s, float(e)
    end_obj = storyboard.get("end")
    e = end_obj.get("t") if isinstance(end_obj, dict) else end_obj
    if isinstance(e, (int, float)):
        return s, float(e)
    return None


def _rel_seconds(value, shot_start: float) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        if isinstance(value.get("_t"), (int, float)):
            return float(value["_t"]) - shot_start
        if isinstance(value.get("t"), (int, float)):
            return float(value["t"])
    return None


def _safe_float(value, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    v = float(value)
    return v if math.isfinite(v) else default


def _check_map_timing(shot: dict, t0: float, t1: float) -> dict | None:
    dur = t1 - t0
    if dur <= 0:
        return None
    raw_params = shot.get("params")
    params = raw_params if isinstance(raw_params, dict) else {}
    fade_s = max(0.0, _safe_float(params.get("fade_s"), 0.3))
    push_s = params.get("push_s", 6.0)
    reasons = []
    for pl in params.get("places") or []:
        if not isinstance(pl, dict):
            continue
        at = _rel_seconds(pl.get("at"), t0)
        if at is not None and at + fade_s > dur - MAP_DWELL_MIN_S:
            name = pl.get("name") or pl.get("id") or "địa điểm"
            reasons.append(f"nhãn '{name}' hiện xong ở {at + fade_s:.2f}s (quá sát cuối cảnh {dur:.2f}s)")
    for rt in params.get("route") or []:
        if not isinstance(rt, dict):
            continue
        at = _rel_seconds(rt.get("at"), t0)
        draw_s = rt.get("draw_s", 3.0)
        if at is not None and isinstance(draw_s, (int, float)) and not isinstance(draw_s, bool) and at + float(draw_s) > dur - MAP_DWELL_MIN_S:
            reasons.append(
                f"đường đi {rt.get('from', '?')}->{rt.get('to', '?')} vẽ xong ở {at + float(draw_s):.2f}s (quá sát cuối cảnh {dur:.2f}s)"
            )
    if isinstance(push_s, (int, float)) and not isinstance(push_s, bool) and float(push_s) > dur + MAP_PUSH_OVER_S:
        reasons.append(f"push_s={float(push_s):.2f}s vượt quá thời lượng cảnh {dur:.2f}s")
    if not reasons:
        return None
    return {"shot": shot.get("id", ""), "code": "map_timing_clipped", "detail": "; ".join(reasons), "tier": 1}


def _to_screen(x: float, y: float, cam: dict | None, aw: float, ah: float) -> tuple[float, float]:
    if cam and all(isinstance(cam.get(k), (int, float)) for k in ("cx", "cy", "zoom")):
        z = max(1e-9, float(cam["zoom"]))
        return W * 0.5 + (x - float(cam["cx"])) * z, H * 0.5 + (y - float(cam["cy"])) * z
    # Fallback full-frame fit
    z = min(W / max(aw, 1.0), H / max(ah, 1.0))
    return W * 0.5 + (x - aw * 0.5) * z, H * 0.5 + (y - ah * 0.5) * z


def _anchor_box(ref, regions: dict, cam: dict | None, aw: float, ah: float) -> tuple[float, float, float, float] | None:
    if isinstance(ref, str) and ref in regions and isinstance(regions[ref], dict):
        reg = regions[ref]
        if all(isinstance(reg.get(k), (int, float)) for k in ("x", "y")):
            sx, sy = _to_screen(float(reg["x"]), float(reg["y"]), cam, aw, ah)
            z = float(cam["zoom"]) if cam and isinstance(cam.get("zoom"), (int, float)) else min(W / max(aw, 1.0), H / max(ah, 1.0))
            rx = float(reg.get("rx") or 0.0) * z
            ry = float(reg.get("ry") or reg.get("rx") or 0.0) * z
            return (sx - rx, sy - ry, sx + rx, sy + ry)
        if all(isinstance(reg.get(k), (int, float)) for k in ("x0", "y0", "x1", "y1")):
            x0, y0, x1, y1 = float(reg["x0"]), float(reg["y0"]), float(reg["x1"]), float(reg["y1"])
            if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.5:
                return (x0 * W, y0 * H, x1 * W, y1 * H)
            p0 = _to_screen(x0, y0, cam, aw, ah)
            p1 = _to_screen(x1, y1, cam, aw, ah)
            return (min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]))
    elif isinstance(ref, (list, tuple)) and len(ref) == 2 and all(isinstance(v, (int, float)) for v in ref):
        x, y = float(ref[0]), float(ref[1])
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and aw > 1.0 and ah > 1.0:
            # Treat normalized ref when asset dims are explicitly tiny/absent vs pixel coords
            sx, sy = x * W, y * H
        else:
            sx, sy = _to_screen(x, y, cam, aw, ah)
        return (sx, sy, sx, sy)
    return None


def _box_center(box: tuple[float, float, float, float]) -> tuple[float, float]:
    return (box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5


def _norm_box(raw) -> tuple[float, float, float, float] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4 and all(isinstance(v, (int, float)) for v in raw):
        x0, y0, x1, y1 = (float(v) for v in raw)
        if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.5:
            return (x0 * W, y0 * H, x1 * W, y1 * H)
        return (x0, y0, x1, y1)
    return None


def _approx_label_placement(side: str, sx: float, sy: float, rx: float, ry: float, text: str, cap_pct: float, object_box=None):
    """Estimate KEY-01 label box center using explain_over.LabelsKey geometry (pure math, no image ctx)."""
    from bti.engine.techniques import explain_over as EO

    cap_px = cap_pct / 100.0 * H
    est_w = max(cap_px * 1.5, len(text) * cap_px * 0.62)
    est_below = cap_px * 0.35

    class _FakeArt:
        width = est_w
        cap = cap_px
        below = est_below

    a = _FakeArt()
    if side == "auto":
        if object_box is not None:
            # Choose side outside object_box with most screen room (mirrors _key_outer_box_for / column fallback)
            ox0, oy0, ox1, oy1 = object_box
            spaces = {"e": W - ox1, "w": ox0, "s": H - oy1, "n": oy0}
            chosen = max(spaces, key=lambda k: spaces[k])
            _, _, box = EO._key_outer_box_for(chosen, a, sx, sy, object_box)
        else:
            chosen = "e" if sx < W * 0.5 else "w"
            _, _, box = EO._key_box_for(chosen, a, sx, sy, rx, ry)
    else:
        _, _, box = EO._key_box_for(side, a, sx, sy, rx, ry)
    m = EO.EDGE_MARGIN * H
    lx0 = min(max(box[0], m), W - m - est_w)
    ly0 = min(max(box[1], m), H - m - cap_px - est_below)
    return (lx0, ly0, lx0 + est_w, ly0 + cap_px + est_below)


def _check_key_labels(shot: dict, assets: dict) -> dict | None:
    overlays = [ov for ov in shot.get("overlays") or [] if isinstance(ov, dict) and ov.get("technique") == "KEY-01"]
    if not overlays:
        return None
    raw_slots = shot.get("slots")
    img_slot = raw_slots.get("image") if isinstance(raw_slots, dict) else None
    asset_key = img_slot.get("asset") if isinstance(img_slot, dict) else None
    asset = assets.get(asset_key) or {}
    aw = _safe_float(asset.get("width"), W)
    ah = _safe_float(asset.get("height"), H)
    regions = asset.get("regions") if isinstance(asset.get("regions"), dict) else {}
    raw_params = shot.get("params")
    cam_keys = raw_params.get("camera") if isinstance(raw_params, dict) and isinstance(raw_params.get("camera"), list) else []
    cam = next((k for k in cam_keys if isinstance(k, dict) and all(isinstance(k.get(a), (int, float)) for a in ("cx", "cy", "zoom"))), None)
    far_items = []
    limit_px = KEY_FAR_SHARE * H

    for ov in overlays:
        ov_params = ov.get("params") if isinstance(ov.get("params"), dict) else {}
        labels = [lb for lb in ov_params.get("labels") or [] if isinstance(lb, dict)]
        if not labels:
            continue
        cap_pct = _safe_float(ov_params.get("cap_pct"), 2.4)
        boxes = []
        for lb in labels:
            tb = _norm_box(lb.get("target_box")) or _anchor_box(lb.get("ref"), regions, cam, aw, ah)
            boxes.append(tb)
        valid_boxes = [b for b in boxes if b is not None]
        object_box = None
        if len(valid_boxes) >= 2:
            object_box = (
                min(b[0] for b in valid_boxes), min(b[1] for b in valid_boxes),
                max(b[2] for b in valid_boxes), max(b[3] for b in valid_boxes),
            )
        for lb, tb in zip(labels, boxes):
            if tb is None:
                continue
            lbox = _norm_box(lb.get("label_box"))
            tx, ty = _box_center(tb)
            if lbox is None:
                rx = max((tb[2] - tb[0]) * 0.5, 0.006 * H)
                ry = max((tb[3] - tb[1]) * 0.5, 0.006 * H)
                lbox = _approx_label_placement(lb.get("side", "auto"), tx, ty, rx, ry, str(lb.get("text") or ""), cap_pct, object_box)
            lx, ly = _box_center(lbox)
            dy = abs(ly - ty)
            dist = math.hypot(lx - tx, ly - ty)
            # Flag when label sits > 45% of frame height away (especially on opposite vertical edge)
            if dy > limit_px or (dist > limit_px and (ly - H * 0.5) * (ty - H * 0.5) < 0):
                far_items.append(f"nhãn '{lb.get('text') or '?'}' cách mục tiêu {dist / H * 100:.0f}% chiều cao khung")
    if not far_items:
        return None
    return {"shot": shot.get("id", ""), "code": "key_label_far", "detail": "; ".join(far_items), "tier": 1}


def _check_camera_restless(shot: dict) -> dict | None:
    keys = (shot.get("params") or {}).get("camera") or []
    if len(keys) < 3:
        return None
    tb = turn_backs(keys)
    parts = [f"{axis} đổi hướng {info['count']} lần ({info['size'] * 100:.0f}%)" for axis, info in tb.items() if info.get("count")]
    if not parts:
        return None
    return {"shot": shot.get("id", ""), "code": "camera_restless_det", "detail": "; ".join(parts), "tier": 1}


def _check_main_painting_gap(shots: list[dict], storyboard: dict, picks: dict | None, visual: dict | None) -> dict | None:
    main = (picks or {}).get("main_asset") or (visual or {}).get("main_asset")
    if not main:
        return None
    best_dur = 0.0
    best_shot = ""
    cur_dur = 0.0
    cur_shot = ""
    for idx, shot in enumerate(shots):
        span = _shot_span(shots, idx, storyboard)
        if span is None:
            continue
        dur = max(0.0, span[1] - span[0])
        tech = shot.get("technique")
        raw_slots = shot.get("slots")
        img_slot = raw_slots.get("image") if isinstance(raw_slots, dict) else None
        img_asset = img_slot.get("asset") if isinstance(img_slot, dict) else None
        is_main_only = tech not in NON_MAIN_TECHNIQUES and img_asset == main
        if is_main_only:
            if not cur_shot:
                cur_shot = shot.get("id", "")
            cur_dur += dur
            if cur_dur > best_dur:
                best_dur = cur_dur
                best_shot = cur_shot
        else:
            cur_dur = 0.0
            cur_shot = ""
    if best_dur <= MAIN_GAP_MAX_S:
        return None
    return {
        "shot": best_shot,
        "code": "main_painting_long_gap",
        "detail": f"giữ nguyên tranh chính liên tục {best_dur:.1f}s (vượt {MAIN_GAP_MAX_S:.0f}s) mà không có hình mượn, clip hay bản đồ",
        "tier": 1,
    }


def check_map_timing(ctx: CheckContext) -> list[dict]:
    findings: list[dict] = []
    for idx, shot in enumerate(ctx.raw_shots):
        if shot.get("technique") != "MAP-01":
            continue
        span = _shot_span(ctx.raw_shots, idx, ctx.storyboard)
        if span is None:
            continue
        hit = _check_map_timing(shot, span[0], span[1])
        if hit:
            findings.append(hit)
    return findings


def check_key_labels(ctx: CheckContext) -> list[dict]:
    findings: list[dict] = []
    for shot in ctx.raw_shots:
        hit = _check_key_labels(shot, ctx.assets)
        if hit:
            findings.append(hit)
    return findings


def check_camera_restless(ctx: CheckContext) -> list[dict]:
    findings: list[dict] = []
    for shot in ctx.raw_shots:
        hit = _check_camera_restless(shot)
        if hit:
            findings.append(hit)
    return findings


def check_main_painting_gap(ctx: CheckContext) -> list[dict]:
    gap = _check_main_painting_gap(ctx.raw_shots, ctx.storyboard, ctx.picks, ctx.visual)
    return [gap] if gap else []


def check_clip_duration(ctx: CheckContext) -> list[dict]:
    findings: list[dict] = []
    for idx, shot in enumerate(ctx.raw_shots):
        if shot.get("technique") != "FOOT-01":
            continue
        raw_slots = shot.get("slots")
        footage = raw_slots.get("footage") if isinstance(raw_slots, dict) else None
        asset_key = footage.get("asset") if isinstance(footage, dict) else None
        asset = ctx.assets.get(asset_key) if isinstance(asset_key, str) else None
        if not isinstance(asset, dict):
            continue
        asset_dur = asset.get("duration")
        if isinstance(asset_dur, bool) or not isinstance(asset_dur, (int, float)):
            continue
        asset_dur_f = float(asset_dur)
        if not math.isfinite(asset_dur_f) or asset_dur_f <= 0.0:
            continue
        span = _shot_span(ctx.raw_shots, idx, ctx.storyboard)
        if span is None:
            continue
        raw_params = shot.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}
        source_in_s = max(0.0, _safe_float(params.get("source_in_s"), 0.0))
        speed = max(0.1, _safe_float(params.get("speed"), 1.0))
        available_s = max(0.0, (asset_dur_f - source_in_s) / speed)
        shot_dur = max(0.0, span[1] - span[0])
        if shot_dur > available_s + CLIP_SHORT_TOLERANCE_S:
            findings.append({
                "shot": shot.get("id", ""),
                "code": "clip_shorter_than_shot",
                "detail": (
                    f"clip/hoạt họa chỉ dài {available_s:.1f}s nhưng cảnh kéo dài "
                    f"{shot_dur:.1f}s (hụt {shot_dur - available_s:.1f}s)"
                ),
                "tier": 1,
            })
    return findings


def _is_program_card_or_title(shot: dict) -> bool:
    sid = str(shot.get("id") or "")
    return sid.endswith("_card") or sid.endswith("_title")


def _pose_tuple(key) -> tuple[float, float, float] | None:
    if not isinstance(key, dict):
        return None
    vals = []
    for axis in ("cx", "cy", "zoom"):
        v = key.get(axis)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            return None
        vals.append(float(v))
    return vals[0], vals[1], vals[2]


def check_painting_cut_jump(ctx: CheckContext) -> list[dict]:
    main = (ctx.picks or {}).get("main_asset") or (ctx.visual or {}).get("main_asset")
    if not main:
        return []
    from bti.compose.detail import PAINTING_CAMERAS

    findings: list[dict] = []
    for previous, shot in zip(ctx.raw_shots, ctx.raw_shots[1:]):
        if _is_program_card_or_title(previous) or _is_program_card_or_title(shot):
            continue
        if previous.get("technique") not in PAINTING_CAMERAS or shot.get("technique") not in PAINTING_CAMERAS:
            continue
        prev_img = (previous.get("slots") or {}).get("image") if isinstance(previous.get("slots"), dict) else None
        cur_img = (shot.get("slots") or {}).get("image") if isinstance(shot.get("slots"), dict) else None
        if not isinstance(prev_img, dict) or not isinstance(cur_img, dict):
            continue
        if prev_img.get("asset") != main or cur_img.get("asset") != main:
            continue
        if shot.get("transition_in"):
            continue
        prev_cam = (previous.get("params") or {}).get("camera") if isinstance(previous.get("params"), dict) else None
        cur_cam = (shot.get("params") or {}).get("camera") if isinstance(shot.get("params"), dict) else None
        if not isinstance(prev_cam, list) or not isinstance(cur_cam, list) or not prev_cam or not cur_cam:
            continue
        prev_end = _pose_tuple(prev_cam[-1])
        cur_start = _pose_tuple(cur_cam[0])
        if prev_end is None or cur_start is None:
            continue
        dcx = abs(prev_end[0] - cur_start[0])
        dcy = abs(prev_end[1] - cur_start[1])
        dzoom = abs(prev_end[2] - cur_start[2])
        if dcx > 1.0 or dcy > 1.0 or dzoom > 0.01:
            prev_id = previous.get("id", "?")
            shot_id = shot.get("id", "?")
            findings.append({
                "shot": shot_id,
                "code": "camera_restless",
                "detail": (
                    f"cắt cứng nhảy khung tranh chính từ {prev_id} sang {shot_id} "
                    f"không có chuyển cảnh (Δcx={dcx:.1f}px, Δcy={dcy:.1f}px, Δzoom={dzoom:.4f})"
                ),
                "tier": 1,
            })
    return findings


TIER1_STRATEGIES: tuple[Tier1Strategy, ...] = (
    check_map_timing,
    check_key_labels,
    check_camera_restless,
    check_painting_cut_jump,
    check_main_painting_gap,
    check_clip_duration,
)


def run_tier1_checks(
    storyboard: dict | None,
    picks: dict | None = None,
    visual: dict | None = None,
    *,
    strategies: Sequence[Tier1Strategy] = TIER1_STRATEGIES,
) -> list[dict]:
    """Run deterministic Tier 1 visual checks on a storyboard.

    Returns a list of finding dicts: {"shot", "code", "detail", "tier": 1}.
    """
    if not isinstance(storyboard, dict):
        return []
    raw_shots = [s for s in storyboard.get("shots") or [] if isinstance(s, dict) and s.get("id") != END_SCREEN_ID]
    if not raw_shots:
        return []
    assets: dict = {}
    if isinstance((picks or {}).get("assets"), dict):
        assets.update(picks["assets"])
    if isinstance(storyboard.get("assets"), dict):
        for k, v in storyboard["assets"].items():
            if isinstance(v, dict):
                assets[k] = {**(assets.get(k) or {}), **v}

    ctx = CheckContext(
        storyboard=storyboard,
        raw_shots=raw_shots,
        assets=assets,
        picks=picks,
        visual=visual,
    )
    return [hit for strategy in strategies for hit in strategy(ctx)]
