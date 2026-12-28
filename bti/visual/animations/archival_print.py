"""Style 1: archival_print — antique 19th-century illustrated broadsheet newspaper."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .common import (
    AnimationContext,
    H,
    W,
    _clean_text,
    _font,
    _head_safe_cover_resize,
    _load_rgb,
    _normalize_head_boxes,
    render_clip,
)

_AP_SHEET_W, _AP_SHEET_H = 2480, 1760
_AP_TABLE_W, _AP_TABLE_H = 3960, 2640

_AP_INK_DARK = (32, 24, 18)        # Deep sepia-black letterpress ink
_AP_INK_HEAD = (26, 19, 14)        # Rich masthead / headline ink
_AP_INK_WOOD = (40, 31, 23)        # Engraving woodcut sepia-black ink
_AP_INK_SEC = (78, 66, 54)         # Softer antique secondary filler column ink
_AP_INK_CAPTION = (56, 45, 35)     # Caption & italic kicker ink
_AP_INK_RULE = (59, 47, 38)        # Rule lines (#3B2F26)
_AP_CRIMSON_RGB = (140, 47, 35)    # Translucent crimson highlighter (#8C2F23)
_AP_CRIMSON_NIB = (122, 33, 24)    # Fountain-pen nib underline ink


def _ease_out_cubic(x: float) -> float:
    x = 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)
    return 1.0 - (1.0 - x) ** 3


def _eval_pchip_track(t: float, keys: list[tuple[float, float]]) -> float:
    """Monotone cubic Hermite interpolation (Fritsch-Carlson) for smooth camera glides."""
    n = len(keys)
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    xs = [k[0] for k in keys]
    ys = [k[1] for k in keys]
    hs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    deltas = [(ys[i + 1] - ys[i]) / hs[i] for i in range(n - 1)]
    m = [0.0] * n
    m[0] = deltas[0]
    m[-1] = deltas[-1]
    for i in range(1, n - 1):
        if deltas[i - 1] * deltas[i] > 0:
            w1 = 2.0 * hs[i] + hs[i - 1]
            w2 = hs[i] + 2.0 * hs[i - 1]
            m[i] = (w1 + w2) / (w1 / deltas[i - 1] + w2 / deltas[i])
    for i in range(n - 1):
        if xs[i] <= t <= xs[i + 1]:
            s = (t - xs[i]) / hs[i]
            s2 = s * s
            s3 = s2 * s
            h00 = 2 * s3 - 3 * s2 + 1
            h10 = s3 - 2 * s2 + s
            h01 = -2 * s3 + 3 * s2
            h11 = s3 - s2
            return h00 * ys[i] + h10 * hs[i] * m[i] + h01 * ys[i + 1] + h11 * hs[i] * m[i + 1]
    return keys[-1][1]


def _fbm_noise(h: int, w: int, octaves: list[tuple[int, float]], seed: int = 42) -> np.ndarray:
    """Fast multi-scale smooth noise in [0, 1] using cv2 bicubic upsampling."""
    rng = np.random.default_rng(seed)
    acc = np.zeros((h, w), dtype=np.float32)
    weight_sum = 0.0
    for scale, weight in octaves:
        sh = max(2, h // scale)
        sw = max(2, w // scale)
        low = rng.standard_normal((sh, sw)).astype(np.float32)
        up = cv2.resize(low, (w, h), interpolation=cv2.INTER_CUBIC)
        acc += up * weight
        weight_sum += weight
    acc /= max(weight_sum, 1e-6)
    acc -= acc.min()
    mx = float(acc.max())
    if mx > 1e-6:
        acc /= mx
    return acc


def _build_walnut_desk(w: int, h: int) -> np.ndarray:
    """Rich dark warm walnut/mahogany tabletop with wood grain & plank seams."""
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    warp = _fbm_noise(h, w, [(340, 1.0), (140, 0.45), (54, 0.20)], seed=101)
    y_warped = yy * 16.0 + warp * 2.1 + np.sin(xx * 3.14 * 1.4 + warp * 1.3) * 0.25
    rings = (0.5 + 0.5 * np.sin(y_warped * 2.0 * math.pi)) ** 1.35

    rng = np.random.default_rng(202)
    pore_row = rng.standard_normal((h, max(2, w // 36))).astype(np.float32)
    pores = cv2.resize(pore_row, (w, h), interpolation=cv2.INTER_LINEAR)
    pores = cv2.GaussianBlur(pores, (0, 0), sigmaX=11.0, sigmaY=0.65)
    pores = (pores - pores.mean()) / (pores.std() + 1e-5)

    clouds = _fbm_noise(h, w, [(420, 1.0), (180, 0.5)], seed=303)

    seam_mask = np.zeros((h, w), dtype=np.float32)
    for py in (int(h * 0.24), int(h * 0.78)):
        seam_mask[max(0, py - 2):min(h, py + 2), :] = 1.0
    seam_mask = cv2.GaussianBlur(seam_mask, (0, 0), sigmaX=1.0, sigmaY=1.8)

    tone = np.clip(0.28 * rings + 0.48 * clouds + 0.24 * np.clip(pores * 0.16 + 0.5, 0.0, 1.0), 0.0, 1.0)
    r = 21.0 + tone * 26.0
    g = 13.5 + tone * 16.5
    b = 9.0 + tone * 10.5

    row_idx = np.arange(h)[:, None]
    plank_shift = np.where(row_idx < int(h * 0.23), -2.5, np.where(row_idx > int(h * 0.77), -1.8, 1.5))
    r = (r + plank_shift) * (1.0 - seam_mask * 0.38)
    g = (g + plank_shift * 0.65) * (1.0 - seam_mask * 0.40)
    b = (b + plank_shift * 0.40) * (1.0 - seam_mask * 0.40)

    dx = (xx - 0.48) * 1.15
    dy = (yy - 0.46) * 1.15
    vig = np.clip(1.0 - 0.38 * (dx * dx + dy * dy), 0.55, 1.05)
    return np.clip(np.stack([r * vig, g * vig, b * vig], axis=-1), 0, 255).astype(np.uint8)


def _build_laid_paper_sheet(w: int, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build tactile laid newsprint sheet with horizontal wire grain, chain lines, fibers, folds & deckled edge."""
    rng = np.random.default_rng(1816)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    mottle = _fbm_noise(h, w, [(360, 1.0), (160, 0.55), (72, 0.32), (24, 0.16)], seed=11)
    micro = _fbm_noise(h, w, [(10, 0.7), (4, 0.4)], seed=22)

    edge_dist = np.minimum(np.minimum(xx, 1.0 - xx) * 1.35, np.minimum(yy, 1.0 - yy))
    edge_age = np.clip(1.0 - edge_dist / 0.18, 0.0, 1.0) ** 1.75

    # Warm laid newsprint cream (#EFE5D0 center -> #DFCFAF edges)
    r = 0.938 - mottle * 0.042 - edge_age * 0.088 - (micro - 0.5) * 0.018
    g = 0.898 - mottle * 0.052 - edge_age * 0.106 - (micro - 0.5) * 0.020
    b = 0.808 - mottle * 0.068 - edge_age * 0.132 - (micro - 0.5) * 0.024

    y_px = np.arange(h, dtype=np.float32)[:, None]
    x_px = np.arange(w, dtype=np.float32)[None, :]
    laid_wobble = (_fbm_noise(h, w, [(220, 1.0)], seed=33) - 0.5) * 1.4
    laid = np.sin((y_px + laid_wobble) * (2.0 * math.pi / 4.2))
    laid_mod = 1.0 + laid * 0.0145

    chain_phase = np.abs(((x_px + 18.0) % 64.0) - 32.0) / 32.0
    chain_groove = np.exp(-((1.0 - chain_phase) / 0.048) ** 2)
    laid_mod -= chain_groove * 0.018

    r *= laid_mod
    g *= laid_mod
    b *= laid_mod

    # Organic cotton-rag fibers
    fiber_layer = np.zeros((h, w), dtype=np.float32)
    num_fibers = 5200
    fx = rng.uniform(0, w, num_fibers)
    fy = rng.uniform(0, h, num_fibers)
    fang = rng.uniform(0, math.pi, num_fibers)
    flen = rng.uniform(5.0, 22.0, num_fibers)
    fval = rng.choice([-1.0, 1.0], num_fibers, p=[0.62, 0.38]) * rng.uniform(0.35, 1.0, num_fibers)
    for i in range(num_fibers):
        x0 = int(fx[i])
        y0 = int(fy[i])
        x1 = int(x0 + math.cos(fang[i]) * flen[i])
        y1 = int(y0 + math.sin(fang[i]) * flen[i])
        cv2.line(fiber_layer, (x0, y0), (x1, y1), float(fval[i]), 1, lineType=cv2.LINE_AA)
    fiber_layer = cv2.GaussianBlur(fiber_layer, (0, 0), 0.55)
    r += fiber_layer * 0.022
    g += fiber_layer * 0.020
    b += fiber_layer * 0.018

    # Subtle foxing specks biased near margins
    fox_layer = np.zeros((h, w), dtype=np.float32)
    for _ in range(160):
        if rng.random() < 0.72:
            side = int(rng.integers(0, 4))
            if side == 0:
                px, py = rng.uniform(0, w * 0.16), rng.uniform(0, h)
            elif side == 1:
                px, py = rng.uniform(w * 0.84, w), rng.uniform(0, h)
            elif side == 2:
                px, py = rng.uniform(0, w), rng.uniform(0, h * 0.15)
            else:
                px, py = rng.uniform(0, w), rng.uniform(h * 0.85, h)
        else:
            px, py = rng.uniform(0, w), rng.uniform(0, h)
        cv2.circle(fox_layer, (int(px), int(py)), int(rng.uniform(2, 11)), float(rng.uniform(0.18, 0.55)), -1, lineType=cv2.LINE_AA)
    fox_layer = np.clip(cv2.GaussianBlur(fox_layer, (0, 0), 4.5), 0.0, 0.42)
    r -= fox_layer * 0.09
    g -= fox_layer * 0.17
    b -= fox_layer * 0.24

    # Tiny pulp flecks
    for _ in range(480):
        px = int(rng.uniform(8, w - 8))
        py = int(rng.uniform(8, h - 8))
        rad = 1 if rng.random() < 0.82 else 2
        val = float(rng.uniform(0.06, 0.18))
        r[py - rad:py + rad + 1, px - rad:px + rad + 1] -= val * 0.80
        g[py - rad:py + rad + 1, px - rad:px + rad + 1] -= val * 0.92
        b[py - rad:py + rad + 1, px - rad:px + rad + 1] -= val * 1.05

    tooth = rng.standard_normal((h, w)).astype(np.float32) * 0.0085
    paper_rgb = np.clip(np.stack([r + tooth, g + tooth, b + tooth], axis=-1), 0.0, 1.0).astype(np.float32)

    # Physical folded-newspaper creases (vertical center fold + horizontal cross-fold)
    fold_y_wobble = np.sin(yy * 7.5 + 0.4) * 1.4 + np.sin(yy * 19.0) * 0.6
    d_vert = x_px - (w * 0.50 + fold_y_wobble)
    vert_shadow = -0.105 * np.exp(-((d_vert + 11.0) / 17.0) ** 2)
    vert_valley = -0.095 * np.exp(-(d_vert / 2.9) ** 2)
    vert_ridge = 0.068 * np.exp(-((d_vert - 10.5) / 13.5) ** 2)
    vert_buckle = -0.022 * np.exp(-((d_vert + 115.0) / 130.0) ** 2) + 0.018 * np.exp(-((d_vert - 130.0) / 145.0) ** 2)

    fold_x_wobble = np.sin(xx * 6.8 + 1.2) * 1.3 + np.sin(xx * 16.5) * 0.5
    d_horiz = y_px - (h * 0.525 + fold_x_wobble)
    horiz_shadow = -0.056 * np.exp(-((d_horiz + 9.0) / 15.0) ** 2)
    horiz_valley = -0.052 * np.exp(-(d_horiz / 2.6) ** 2)
    horiz_ridge = 0.042 * np.exp(-((d_horiz - 8.5) / 12.0) ** 2)
    cross_wear = -0.032 * np.exp(-(d_vert / 22.0) ** 2 - (d_horiz / 22.0) ** 2)

    fold_shade = np.clip(
        1.0 + vert_shadow + vert_valley + vert_ridge + vert_buckle + horiz_shadow + horiz_valley + horiz_ridge + cross_wear,
        0.72, 1.12,
    ).astype(np.float32)

    crease_wear = np.clip(np.exp(-(d_vert / 4.2) ** 2) * 0.55 + np.exp(-(d_horiz / 3.8) ** 2) * 0.28, 0.0, 0.7)
    paper_rgb[:, :, 0] -= crease_wear * 0.035
    paper_rgb[:, :, 1] -= crease_wear * 0.048
    paper_rgb[:, :, 2] -= crease_wear * 0.068
    paper_rgb = np.clip(paper_rgb, 0.0, 1.0)

    def _edge_noise_1d(n: int, seed_val: int) -> np.ndarray:
        rr = np.random.default_rng(seed_val)
        acc = np.zeros(n, dtype=np.float32)
        for freq, amp in ((9, 2.6), (29, 1.4), (83, 0.75), (211, 0.4)):
            pts = rr.standard_normal(freq).astype(np.float32)
            acc += np.interp(np.linspace(0, freq - 1, n), np.arange(freq), pts) * amp
        return acc

    inset_base = 8.0
    left_edge = inset_base + _edge_noise_1d(h, 401)
    right_edge = (w - inset_base) + _edge_noise_1d(h, 402)
    top_edge = inset_base + _edge_noise_1d(w, 403)
    bot_edge = (h - inset_base) + _edge_noise_1d(w, 404)

    min_dist = np.minimum(
        np.minimum(x_px - left_edge[:, None], right_edge[:, None] - x_px),
        np.minimum(y_px - top_edge[None, :], bot_edge[None, :] - y_px),
    )

    corner_r = 16.0
    corner_dist = np.full((h, w), 999.0, dtype=np.float32)
    for cx_c, cy_c in (
        (inset_base + corner_r, inset_base + corner_r),
        (w - inset_base - corner_r, inset_base + corner_r),
        (inset_base + corner_r, h - inset_base - corner_r),
        (w - inset_base - corner_r, h - inset_base - corner_r),
    ):
        in_corner = (
            ((x_px < inset_base + corner_r) if cx_c < w / 2 else (x_px > w - inset_base - corner_r))
            & ((y_px < inset_base + corner_r) if cy_c < h / 2 else (y_px > h - inset_base - corner_r))
        )
        cd = corner_r - np.sqrt((x_px - cx_c) ** 2 + (y_px - cy_c) ** 2)
        corner_dist = np.where(in_corner, np.minimum(corner_dist, cd), corner_dist)
    min_dist = np.minimum(min_dist, corner_dist)

    alpha_mask = np.clip((min_dist + 0.8) / 2.2, 0.0, 1.0).astype(np.float32)
    rim_age = np.clip(1.0 - min_dist / 14.0, 0.0, 1.0) ** 2.0
    paper_rgb[:, :, 0] -= rim_age * 0.09
    paper_rgb[:, :, 1] -= rim_age * 0.11
    paper_rgb[:, :, 2] -= rim_age * 0.13
    return np.clip(paper_rgb, 0.0, 1.0), fold_shade, alpha_mask


def _detail_crop_for_head(
    head: tuple[float, float, float, float],
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    *,
    pad: float = 0.35,
) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    """Compute a normalized crop rect matching target aspect around a primary head, plus remapped head bbox."""
    hx0, hy0, hx1, hy1 = head
    hcx = 0.5 * (hx0 + hx1) * src_w
    hcy = 0.5 * (hy0 + hy1) * src_h
    hw_px = max(1.0, (hx1 - hx0) * src_w)
    hh_px = max(1.0, (hy1 - hy0) * src_h)
    want_w = max(hw_px * (1.0 + 2.0 * pad), src_w * 0.22)
    want_h = max(hh_px * (1.0 + 2.0 * pad), src_h * 0.16)
    target_aspect = max(0.1, target_w / max(1.0, target_h))
    if want_w / want_h < target_aspect:
        box_h = want_h
        box_w = box_h * target_aspect
    else:
        box_w = want_w
        box_h = box_w / target_aspect
    if box_w > src_w:
        scale = src_w / box_w
        box_w *= scale
        box_h *= scale
    if box_h > src_h:
        scale = src_h / box_h
        box_w *= scale
        box_h *= scale
    x0 = max(0.0, min(src_w - box_w, hcx - box_w * 0.5))
    y0 = max(0.0, min(src_h - box_h, hcy - box_h * 0.5))
    x1 = min(float(src_w), x0 + box_w)
    y1 = min(float(src_h), y0 + box_h)
    crop_norm = (x0 / src_w, y0 / src_h, x1 / src_w, y1 / src_h)
    cw = max(1.0, x1 - x0)
    ch = max(1.0, y1 - y0)
    remapped = (
        max(0.0, min(1.0, (hx0 * src_w - x0) / cw)),
        max(0.0, min(1.0, (hy0 * src_h - y0) / ch)),
        max(0.0, min(1.0, (hx1 * src_w - x0) / cw)),
        max(0.0, min(1.0, (hy1 * src_h - y0) / ch)),
    )
    return crop_norm, remapped


def _make_woodcut_engraving(
    src_rgb: np.ndarray,
    out_w: int,
    out_h: int,
    *,
    crop_norm: tuple[float, float, float, float] | None = None,
    heads: Sequence[tuple[float, float, float, float]] | None = None,
    default_focus_y: float = 0.42,
    portrait_focus_y: float = 0.18,
    line_period: float = 4.3,
    is_inset: bool = False,
) -> np.ndarray:
    """Convert any artwork RGB image into a crisp, legible 19th-century sepia woodcut engraving map [0..1]."""
    sh, sw = src_rgb.shape[:2]
    adj_heads = _normalize_head_boxes(heads)
    if crop_norm is not None:
        x0 = max(0, min(sw - 1, int(round(crop_norm[0] * sw))))
        y0 = max(0, min(sh - 1, int(round(crop_norm[1] * sh))))
        x1 = max(x0 + 1, min(sw, int(round(crop_norm[2] * sw))))
        y1 = max(y0 + 1, min(sh, int(round(crop_norm[3] * sh))))
        crop = src_rgb[y0:y1, x0:x1]
        if adj_heads:
            cw_f = float(max(1, x1 - x0))
            ch_f = float(max(1, y1 - y0))
            remapped: list[tuple[float, float, float, float]] = []
            for hx0, hy0, hx1, hy1 in adj_heads:
                rx0 = max(0.0, min(1.0, (hx0 * sw - x0) / cw_f))
                ry0 = max(0.0, min(1.0, (hy0 * sh - y0) / ch_f))
                rx1 = max(0.0, min(1.0, (hx1 * sw - x0) / cw_f))
                ry1 = max(0.0, min(1.0, (hy1 * sh - y0) / ch_f))
                if rx1 > rx0 and ry1 > ry0:
                    remapped.append((rx0, ry0, rx1, ry1))
            adj_heads = remapped
    else:
        crop = src_rgb

    resized = _head_safe_cover_resize(
        crop, out_w, out_h,
        heads=adj_heads if adj_heads else None,
        focus_x=0.5,
        default_focus_y=default_focus_y,
        portrait_focus_y=portrait_focus_y,
    ).astype(np.float32) / 255.0

    r, g, b = resized[..., 0], resized[..., 1], resized[..., 2]
    lum = np.clip(0.34 * r + 0.54 * g + 0.12 * b, 0.0, 1.0)

    # Lift deep oil-painting shadows gently (e.g. Van Eyck / Rembrandt) before local contrast
    lum = np.power(lum, 0.80)
    lum_u8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
    clahe = cv2.createCLAHE(clipLimit=2.0 if not is_inset else 2.2, tileGridSize=(8, 8))
    lum_eq = clahe.apply(lum_u8).astype(np.float32) / 255.0
    lum = 0.62 * lum + 0.38 * lum_eq

    # Mild unsharp mask so eyes, facial features, hands, and interior details stay crisp
    blur_s = cv2.GaussianBlur(lum, (0, 0), sigmaX=1.15)
    lum = np.clip(lum + (lum - blur_s) * 0.72, 0.0, 1.0)
    lum = np.clip(0.03 + 0.97 * np.power(lum, 0.88), 0.0, 1.0)
    dark = 1.0 - lum

    wobble = _fbm_noise(out_h, out_w, [(110, 1.0), (42, 0.4)], seed=77 if not is_inset else 88)
    y_grid, x_grid = np.mgrid[0:out_h, 0:out_w].astype(np.float32)

    phase_h = (y_grid + (wobble - 0.5) * 2.2 + np.sin(x_grid * 0.011) * 0.85) * (2.0 * math.pi / line_period)
    wave_h = 0.5 + 0.5 * np.sin(phase_h)
    engr_h = np.clip((np.clip((dark - 0.22) * 1.38, 0.0, 1.0) - wave_h + 0.09) / 0.18, 0.0, 1.0)

    # Reserve diagonal cross-hatching for firmer shadows and deep folds so skin/face midtones stay clear
    u_d1 = x_grid * math.cos(math.radians(39)) + y_grid * math.sin(math.radians(39))
    wave_d1 = 0.5 + 0.5 * np.sin((u_d1 + (wobble - 0.5) * 1.8) * (2.0 * math.pi / (line_period * 1.12)))
    engr_d1 = np.clip((np.clip((dark - 0.56) * 2.0, 0.0, 1.0) - wave_d1 + 0.09) / 0.18, 0.0, 1.0)

    u_d2 = x_grid * math.cos(math.radians(-37)) + y_grid * math.sin(math.radians(-37))
    wave_d2 = 0.5 + 0.5 * np.sin((u_d2 + (wobble - 0.5) * 1.5) * (2.0 * math.pi / (line_period * 1.25)))
    engr_d2 = np.clip((np.clip((dark - 0.76) * 2.6, 0.0, 1.0) - wave_d2 + 0.09) / 0.18, 0.0, 1.0)

    hatching = np.maximum(engr_h, np.maximum(engr_d1 * 0.86, engr_d2 * 0.80))
    base_tone = np.clip((dark - 0.36) * 0.78, 0.0, 0.48)

    g_smooth = cv2.GaussianBlur(dark, (0, 0), 0.7)
    gx = cv2.Sobel(g_smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g_smooth, cv2.CV_32F, 0, 1, ksize=3)
    edge_ink = np.clip((np.sqrt(gx * gx + gy * gy) - 0.07) * 1.55, 0.0, 0.88)

    ink = np.clip(0.58 * hatching + 0.38 * base_tone + 0.32 * edge_ink, 0.0, 0.90)
    bright_cut = np.clip((lum - 0.72) / 0.22, 0.0, 1.0)
    ink *= (1.0 - 0.72 * bright_cut)

    rng = np.random.default_rng(505 if not is_inset else 606)
    speck = cv2.GaussianBlur(rng.standard_normal((out_h, out_w)).astype(np.float32), (0, 0), 0.55)
    return np.clip(ink * (0.95 + speck * 0.045), 0.0, 0.90).astype(np.float32)


def _make_decorative_cartouche_ink(out_w: int, out_h: int) -> np.ndarray:
    """Clean neutral engraved crest/cartouche ink-density map when NO image exists at all."""
    canvas = Image.new("L", (out_w, out_h), 0)
    d = ImageDraw.Draw(canvas)
    cx, cy = out_w / 2.0, out_h / 2.0
    # Radial burin engraving lines
    n_rays = 96
    max_r = math.hypot(out_w, out_h) * 0.46
    for i in range(n_rays):
        ang = (2.0 * math.pi * i) / n_rays
        r0 = min(out_w, out_h) * 0.23
        x0, y0 = cx + math.cos(ang) * r0, cy + math.sin(ang) * r0
        x1, y1 = cx + math.cos(ang) * max_r, cy + math.sin(ang) * max_r
        d.line([(x0, y0), (x1, y1)], fill=72 if i % 2 == 0 else 42, width=2)
    # Fine horizontal engraving background rule texture
    for y in range(28, out_h - 28, 7):
        d.line([(28, y), (out_w - 28, y)], fill=28, width=1)
    # Classic nested engraved oval cartouche medallion
    for pad, w_px, val in (
        (0, 5, 225), (14, 2, 185), (28, 1, 130),
    ):
        d.ellipse([cx - 320 + pad, cy - 230 + pad, cx + 320 - pad, cy + 230 - pad], outline=val, width=w_px)
    # Inner decorative diamond & fleur-like compass star
    pts_outer = []
    for i in range(16):
        ang = (2.0 * math.pi * i) / 16 - math.pi / 2.0
        rad = 152.0 if i % 2 == 0 else 58.0
        pts_outer.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    d.polygon(pts_outer, outline=210, width=3)
    pts_inner = []
    for i in range(8):
        ang = (2.0 * math.pi * i) / 8 - math.pi / 2.0
        rad = 84.0 if i % 2 == 0 else 28.0
        pts_inner.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    d.polygon(pts_inner, fill=195)
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=25)
    # Subtle corner scrollwork frames
    for sx, sy in ((44, 44), (out_w - 44, 44), (44, out_h - 44), (out_w - 44, out_h - 44)):
        d.ellipse([sx - 18, sy - 18, sx + 18, sy + 18], outline=165, width=2)
        d.ellipse([sx - 6, sy - 6, sx + 6, sy + 6], fill=145)
    return (np.asarray(canvas, dtype=np.float32) / 255.0) * 0.88


def _draw_tracked_text_ap(
    draw: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    tracking: float = 0.0,
    align: str = "left",
    stroke_width: int = 0,
) -> float:
    if not text:
        return 0.0
    widths = [font.getlength(ch) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x, y = pos
    if align == "center":
        x -= total_w / 2.0
    elif align == "right":
        x -= total_w
    cx = x
    for ch, cw in zip(text, widths):
        draw.text((cx, y), ch, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=fill)
        cx += cw + tracking
    return total_w


def _draw_justified_paragraph_ap(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    line_h: float,
    fill: tuple[int, int, int, int],
    first_indent: float = 0.0,
    max_y: float | None = None,
) -> float:
    words = text.split()
    lines: list[tuple[list[str], float]] = []
    cur_words: list[str] = []
    line_idx = 0
    while words:
        avail = w - (first_indent if line_idx == 0 else 0.0)
        wd = words[0]
        test = " ".join(cur_words + [wd])
        if font.getlength(test) <= avail or not cur_words:
            cur_words.append(words.pop(0))
        else:
            lines.append((cur_words, avail))
            cur_words = []
            line_idx += 1
    if cur_words:
        lines.append((cur_words, w - (first_indent if line_idx == 0 else 0.0)))

    cy = y
    for i, (lwords, avail) in enumerate(lines):
        if max_y is not None and cy + line_h > max_y:
            break
        lx = x + (first_indent if i == 0 else 0.0)
        is_last = i == len(lines) - 1
        if is_last or len(lwords) == 1:
            draw.text((lx, cy), " ".join(lwords), font=font, fill=fill)
        else:
            raw_w = sum(font.getlength(wd) for wd in lwords)
            gap = (avail - raw_w) / (len(lwords) - 1)
            if gap > font.getlength(" ") * 2.8:
                draw.text((lx, cy), " ".join(lwords), font=font, fill=fill)
            else:
                cx = lx
                for wd in lwords:
                    draw.text((cx, cy), wd, font=font, fill=fill)
                    cx += font.getlength(wd) + gap
        cy += line_h
    return cy


def _draw_ornament_rule_ap(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    half_len: float,
    color: tuple[int, int, int, int],
    thickness: int = 2,
) -> None:
    gap = 12
    draw.line([(cx - half_len, cy), (cx - gap, cy)], fill=color, width=thickness)
    draw.line([(cx + gap, cy), (cx + half_len, cy)], fill=color, width=thickness)
    d = 5.5
    draw.polygon([(cx, cy - d), (cx + d * 1.15, cy), (cx, cy + d), (cx - d * 1.15, cy)], fill=color)


def _draw_ornate_dropcap_ap(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    size: int,
    letter: str,
    ink_rgba: tuple[int, int, int, int],
    rule_rgba: tuple[int, int, int, int],
) -> None:
    draw.rectangle([x, y, x + size, y + size], outline=ink_rgba, width=3)
    draw.rectangle([x + 6, y + 6, x + size - 6, y + size - 6], outline=rule_rgba, width=1)
    for k in range(10, 26, 5):
        faint = (rule_rgba[0], rule_rgba[1], rule_rgba[2], 70)
        draw.line([(x + 7, y + k), (x + k, y + 7)], fill=faint, width=1)
        draw.line([(x + size - 7, y + k), (x + size - k, y + 7)], fill=faint, width=1)
        draw.line([(x + 7, y + size - k), (x + k, y + size - 7)], fill=faint, width=1)
        draw.line([(x + size - 7, y + size - k), (x + size - k, y + size - 7)], fill=faint, width=1)
    for px, py in ((x + 11, y + 11), (x + size - 11, y + 11), (x + 11, y + size - 11), (x + size - 11, y + size - 11)):
        draw.ellipse([px - 2, py - 2, px + 2, py + 2], fill=rule_rgba)
    f_cap = _font("med", int(size * 0.96))
    bb = f_cap.getbbox(letter)
    lw = bb[2] - bb[0]
    lh = bb[3] - bb[1]
    lx = x + (size - lw) / 2.0 - bb[0]
    ly = y + (size - lh) / 2.0 - bb[1] - 1
    draw.text((lx, ly), letter, font=f_cap, fill=ink_rgba, stroke_width=1, stroke_fill=ink_rgba)


def _build_highlighter_stroke_mask(
    bbox: tuple[float, float, float, float],
    pad_x: int = 10,
    pad_y: int = 8,
    seed: int = 17,
) -> tuple[int, int, np.ndarray]:
    x0, y0, x1, y1 = bbox
    ox = int(math.floor(x0 - pad_x))
    oy = int(math.floor(y0 - pad_y))
    w = max(8, int(math.ceil(x1 - x0 + 2 * pad_x)))
    h = max(8, int(math.ceil(y1 - y0 + 2 * pad_y)))

    rng = np.random.default_rng(seed)
    xs = np.arange(w, dtype=np.float32)
    ys = np.arange(h, dtype=np.float32)[:, None]

    tilt = np.linspace(1.2, -1.2, w, dtype=np.float32)
    top_edge = (pad_y + 1.0) + tilt + np.sin(xs * 0.055 + seed) * 1.45 + np.sin(xs * 0.14) * 0.65
    bot_edge = (h - pad_y - 1.0) + tilt + np.sin(xs * 0.048 + seed * 2.1) * 1.65 + np.sin(xs * 0.13 + 0.7) * 0.75
    left_edge = pad_x + (ys - h * 0.5) * 0.16 + rng.uniform(-0.8, 0.8)
    right_edge = (w - pad_x) + (ys - h * 0.5) * 0.18 + rng.uniform(-0.8, 0.8)

    in_y = np.clip((ys - top_edge[None, :] + 1.5) / 2.6, 0.0, 1.0) * np.clip((bot_edge[None, :] - ys + 1.5) / 2.6, 0.0, 1.0)
    in_x = np.clip((xs[None, :] - left_edge + 2.0) / 4.2, 0.0, 1.0) * np.clip((right_edge - xs[None, :] + 2.0) / 5.0, 0.0, 1.0)
    edge_pool = (
        np.exp(-((ys - top_edge[None, :]) / 3.8) ** 2) * 0.22
        + np.exp(-((bot_edge[None, :] - ys) / 3.8) ** 2) * 0.26
    )
    end_pool = np.exp(-((xs[None, :] - pad_x - 6.0) / 14.0) ** 2) * 0.16
    grain = cv2.GaussianBlur(rng.standard_normal((h, w)).astype(np.float32), (0, 0), 1.4)
    mask = np.clip(in_x * in_y * (0.86 + edge_pool + end_pool + grain * 0.055), 0.0, 1.0)
    return ox, oy, cv2.GaussianBlur(mask, (0, 0), 0.7)


def _draw_organic_nib_line(
    canvas: np.ndarray,
    x0: float,
    x1: float,
    y_base: float,
    progress: float,
    thickness: float = 2.8,
    seed: int = 10,
) -> None:
    p = 0.0 if progress < 0.0 else (1.0 if progress > 1.0 else progress)
    if p <= 0.0 or x1 <= x0:
        return
    x_end = x0 + (x1 - x0) * p
    steps = max(2, int((x_end - x0) / 3.0))
    pts = []
    for i in range(steps + 1):
        u = i / max(steps, 1)
        x = x0 + (x_end - x0) * u
        tg = (x - x0) / max(x1 - x0, 1.0)
        dy = math.sin(tg * 11.5 + seed) * 1.15 + math.sin(tg * 27.0 + seed * 1.7) * 0.45 - tg * 1.1
        pts.append((int(round(x)), int(round(y_base + dy))))
    for i in range(len(pts) - 1):
        u = i / max(len(pts) - 1, 1)
        taper = min(1.0, u / 0.08 + 0.45) * min(1.0, (1.0 - u) / 0.07 + 0.55)
        lw = max(1, int(round(thickness * taper)))
        val = float(0.84 + 0.14 * math.sin(u * 18.0 + seed))
        cv2.line(canvas, pts[i], pts[i + 1], val, lw, lineType=cv2.LINE_AA)


def _wrap_lead_with_dropcap(
    text: str,
    font: ImageFont.FreeTypeFont,
    full_w: float,
    first_w: float,
    drop_lines: int = 2,
) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    while words:
        avail = first_w if len(lines) < drop_lines else full_w
        wd = words[0]
        cand = wd if not cur else f"{cur} {wd}"
        if font.getlength(cand) <= avail or not cur:
            cur = cand
            words.pop(0)
        else:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return lines


def _resolve_archival_sources(
    main_image: Path | None,
    pool_images: list[Path] | None,
) -> list[tuple[np.ndarray, bool]]:
    """Load up to 2 archival print source images, tracking whether each is `main_image`."""
    loaded_sources: list[tuple[np.ndarray, bool]] = []
    main_resolved: str | None = None
    if main_image is not None:
        try:
            main_resolved = str(Path(main_image).resolve())
        except OSError:
            main_resolved = str(main_image)
    for p in list(pool_images or []):
        rgb = _load_rgb(p)
        if rgb is not None:
            try:
                is_m = main_resolved is not None and str(Path(p).resolve()) == main_resolved
            except OSError:
                is_m = False
            loaded_sources.append((rgb, is_m))
            if len(loaded_sources) >= 2:
                break
    if main_image is not None and len(loaded_sources) < 2:
        mrgb = _load_rgb(main_image)
        if mrgb is not None and not any(is_m for _, is_m in loaded_sources):
            loaded_sources.append((mrgb, True))
    return loaded_sources


def _build_archival_print_layout(
    spec: dict,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[tuple[tuple[int, int, int, int], float, float, float]], tuple[int, int, int, int] | None, dict]:
    """Build the 2480x1760 adaptive 19th-century illustrated broadsheet WITHOUT ever reading `spec['scene']`."""
    paper_rgb, fold_shade, alpha_mask = _build_laid_paper_sheet(_AP_SHEET_W, _AP_SHEET_H)
    loaded_sources = _resolve_archival_sources(main_image, pool_images)
    norm_main_heads = _normalize_head_boxes(main_heads)

    is_portrait_hero = False
    if loaded_sources:
        sh0, sw0 = loaded_sources[0][0].shape[:2]
        if sh0 > 0 and sw0 > 0 and (sw0 / sh0) < 0.92:
            is_portrait_hero = True

    ink_img = Image.new("RGBA", (_AP_SHEET_W, _AP_SHEET_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ink_img)

    title = _clean_text(spec.get("title"), "The Daily Dispatch")
    subtitle = _clean_text(spec.get("subtitle"), "")
    raw_lines = [_clean_text(x) for x in (spec.get("lines") or []) if _clean_text(x)][:4]
    highlight_phrase = _clean_text(spec.get("highlight"), "")

    mast_text = title.upper()
    mast_track = 8.5 if len(mast_text) <= 22 else (5.0 if len(mast_text) <= 34 else 2.2)
    mast_size = 122 if len(mast_text) <= 22 else (92 if len(mast_text) <= 34 else (68 if len(mast_text) <= 46 else 52))
    # Ensure masthead fits neatly between side filigree blocks
    f_mast = _font("med", mast_size)
    max_mast_w = 1580.0
    while mast_size > 40:
        f_mast = _font("med", mast_size)
        tw = sum(f_mast.getlength(c) for c in mast_text) + mast_track * max(0, len(mast_text) - 1)
        if tw <= max_mast_w:
            break
        mast_size -= 4
        mast_track = max(1.0, mast_track * 0.88)

    f_date = _font("reg", 24)
    f_date_mid = _font("ital", 21)
    f_lead = _font("med", 40)
    f_sec_head = _font("med", 24)
    f_sec_ita = _font("ital", 20)
    f_sec_body = _font("reg", 20)
    f_pull = _font("ital", 29)
    f_footer = _font("ital", 19)
    f_mini_head = _font("med", 19)
    f_mini_body = _font("reg", 18)

    ink_head = (*_AP_INK_HEAD, 245)
    ink_dark = (*_AP_INK_DARK, 240)
    ink_sec = (*_AP_INK_SEC, 186)   # gently lower-contrast faded antique filler ink
    ink_cap = (*_AP_INK_CAPTION, 232)
    ink_rule_strong = (*_AP_INK_RULE, 195)
    ink_rule_col = (*_AP_INK_RULE, 120)
    ink_rule_soft = (*_AP_INK_RULE, 145)

    M_L, M_R = 108, 108
    GUTTER = 46
    INNER_W = _AP_SHEET_W - M_L - M_R
    COL_W = (INNER_W - 2 * GUTTER) // 3
    COL1_X = M_L
    COL2_X = M_L + COL_W + GUTTER
    COL3_X = M_L + 2 * (COL_W + GUTTER)
    RULE1_X = COL1_X + COL_W + GUTTER // 2
    RULE2_X = COL2_X + COL_W + GUTTER // 2

    # 1. Masthead & classic thick-over-thin double rules
    draw.line([(M_L, 74), (_AP_SHEET_W - M_R, 74)], fill=ink_rule_strong, width=5)
    draw.line([(M_L, 84), (_AP_SHEET_W - M_R, 84)], fill=ink_rule_strong, width=2)

    _draw_ornament_rule_ap(draw, M_L + 150, 156, 126, ink_rule_soft, thickness=2)
    _draw_ornament_rule_ap(draw, _AP_SHEET_W - M_R - 150, 156, 126, ink_rule_soft, thickness=2)
    _draw_tracked_text_ap(draw, (M_L + 150, 124), "MORNING EDITION", f_mini_body, ink_sec, tracking=3.0, align="center")
    _draw_tracked_text_ap(draw, (M_L + 150, 170), "NO. 4,812", f_mini_body, ink_sec, tracking=2.6, align="center")
    _draw_tracked_text_ap(draw, (_AP_SHEET_W - M_R - 150, 124), "PUBLISHED DAILY", f_mini_body, ink_sec, tracking=2.6, align="center")
    _draw_tracked_text_ap(draw, (_AP_SHEET_W - M_R - 150, 170), "FOLIO EDITION", f_mini_body, ink_sec, tracking=2.6, align="center")

    mast_bb = f_mast.getbbox(mast_text)
    mast_y = 152 - (mast_bb[3] + mast_bb[1]) / 2.0
    _draw_tracked_text_ap(draw, (_AP_SHEET_W / 2.0, mast_y), mast_text, f_mast, ink_head, tracking=mast_track, align="center", stroke_width=1)

    draw.line([(M_L, 224), (_AP_SHEET_W - M_R, 224)], fill=ink_rule_strong, width=2)
    left_dateline = subtitle.upper()[:42] if subtitle else "SPECIAL DISPATCH"
    _draw_tracked_text_ap(draw, (M_L + 6, 234), left_dateline, f_date, ink_dark, tracking=2.8, align="left")
    _draw_tracked_text_ap(draw, (_AP_SHEET_W / 2.0, 236), "Public Affairs, Letters, and Intelligence", f_date_mid, ink_cap, tracking=1.4, align="center")
    _draw_tracked_text_ap(draw, (_AP_SHEET_W - M_R - 6, 234), "BROADSHEET", f_date, ink_dark, tracking=3.0, align="right")

    draw.line([(M_L, 272), (_AP_SHEET_W - M_R, 272)], fill=ink_rule_strong, width=5)
    draw.line([(M_L, 282), (_AP_SHEET_W - M_R, 282)], fill=ink_rule_strong, width=2)

    draw.line([(RULE1_X, 302), (RULE1_X, 1656)], fill=ink_rule_col, width=2)
    draw.line([(RULE2_X, 302 if is_portrait_hero else 1244), (RULE2_X, 1656)], fill=ink_rule_col, width=2)

    # 2. Left Column — Featured Lead Story (Drop-Cap + crisp wrapped spec["lines"])
    c1_pad = 14
    tx = COL1_X + c1_pad
    tw = COL_W - 2 * c1_pad
    c1_cx = COL1_X + COL_W / 2.0

    y_sec = 1068
    line_boxes: list[tuple[int, int, int, int]] = []
    highlight_boxes: list[tuple[int, int, int, int]] = []
    hp_low = highlight_phrase.casefold() if highlight_phrase else ""

    if raw_lines:
        _draw_ornament_rule_ap(draw, c1_cx, 328, 175, ink_rule_soft, thickness=2)
        cy = 362.0
        lead_lh = 54.0
        max_lead_y = y_sec - 62.0

        # Scale lead typography so short 2–3 line accounts fill the upper column with authentic authority
        total_chars = sum(len(s) for s in raw_lines)
        para_gap = 22.0
        drop_size = 102
        if total_chars > 240:
            f_lead = _font("med", 30)
            lead_lh = 41.0
            drop_size = 84
        elif total_chars > 185:
            f_lead = _font("med", 34)
            lead_lh = 46.0
            drop_size = 88
        elif len(raw_lines) <= 3 and total_chars <= 185:
            f_lead = _font("med", 45)
            lead_lh = 64.0
            para_gap = 42.0
            drop_size = 114
            cy = 396.0

        for p_idx, sentence in enumerate(raw_lines):
            if cy >= max_lead_y:
                break
            if p_idx == 0 and len(sentence) >= 2 and sentence[0].isalpha():
                drop_ch = sentence[0].upper()
                rest_txt = sentence[1:]
                _draw_ornate_dropcap_ap(draw, tx + 2, cy + 4, drop_size, drop_ch, ink_head, ink_rule_strong)
                indent = drop_size + 14
                wrapped = _wrap_lead_with_dropcap(rest_txt, f_lead, tw - 4, tw - indent - 4, drop_lines=2)
                for l_idx, wl in enumerate(wrapped):
                    if cy + lead_lh > max_lead_y:
                        break
                    lx = tx + 2 + (indent if l_idx < 2 else 0)
                    draw.text((lx, cy), wl, font=f_lead, fill=ink_dark)
                    tw_l = f_lead.getlength(wl)
                    bb = f_lead.getbbox(wl) if wl else (0, 0, 0, int(lead_lh * 0.72))
                    box = (int(lx - 4), int(cy + bb[1] - 2), int(lx + tw_l + 6), int(cy + bb[3] + 4))
                    line_boxes.append(box)
                    if hp_low:
                        full_wl = (drop_ch + wl) if l_idx == 0 else wl
                        pos_full = full_wl.casefold().find(hp_low)
                        pos_wl = wl.casefold().find(hp_low)
                        if pos_wl >= 0:
                            px0 = lx + f_lead.getlength(wl[:pos_wl])
                            px1 = lx + f_lead.getlength(wl[:pos_wl + len(highlight_phrase)])
                            highlight_boxes.append((int(px0 - 5), int(cy + bb[1] - 3), int(px1 + 6), int(cy + bb[3] + 5)))
                        elif l_idx == 0 and pos_full == 0:
                            px1 = lx + f_lead.getlength(wl[:len(highlight_phrase) - 1])
                            highlight_boxes.append((int(tx + 2), int(cy + bb[1] - 3), int(px1 + 6), int(cy + bb[3] + 5)))
                    cy += lead_lh
                if cy < max_lead_y and p_idx == 0 and len(wrapped) < 2:
                    cy = max(cy, 362.0 + drop_size + 14)
            else:
                if p_idx > 0:
                    cy += para_gap
                    if cy + lead_lh > max_lead_y:
                        break
                    _draw_ornament_rule_ap(draw, c1_cx, cy - para_gap * 0.5, 68, (*_AP_INK_RULE, 110), thickness=1)
                wrapped = _wrap_lead_with_dropcap(sentence, f_lead, tw - 4, tw - 4, drop_lines=0)
                for wl in wrapped:
                    if cy + lead_lh > max_lead_y:
                        break
                    lx = tx + 2
                    draw.text((lx, cy), wl, font=f_lead, fill=ink_dark)
                    tw_l = f_lead.getlength(wl)
                    bb = f_lead.getbbox(wl) if wl else (0, 0, 0, int(lead_lh * 0.72))
                    box = (int(lx - 4), int(cy + bb[1] - 2), int(lx + tw_l + 6), int(cy + bb[3] + 4))
                    line_boxes.append(box)
                    if hp_low:
                        pos_wl = wl.casefold().find(hp_low)
                        if pos_wl >= 0:
                            px0 = lx + f_lead.getlength(wl[:pos_wl])
                            px1 = lx + f_lead.getlength(wl[:pos_wl + len(highlight_phrase)])
                            highlight_boxes.append((int(px0 - 5), int(cy + bb[1] - 3), int(px1 + 6), int(cy + bb[3] + 5)))
                    cy += lead_lh
    else:
        # Clean quiet lead space when lines is empty (masthead + subtitle + ornament only, zero fallback to scene!)
        _draw_ornament_rule_ap(draw, c1_cx, 480, 140, ink_rule_soft, thickness=2)
        if subtitle:
            sub_wrapped = _wrap_lead_with_dropcap(subtitle, _font("ital", 32), tw - 40, tw - 40, drop_lines=0)[:3]
            f_sub_lead = _font("ital", 32)
            sy_l = 528.0
            for swl in sub_wrapped:
                _draw_tracked_text_ap(draw, (c1_cx, sy_l), swl, f_sub_lead, ink_cap, tracking=0.4, align="center")
                sy_l += 46.0
            _draw_ornament_rule_ap(draw, c1_cx, sy_l + 24, 140, ink_rule_soft, thickness=2)

    # 3. Left Column — Lower Dense Neutral Historical Filler (ZERO painting-specific claims!)
    draw.line([(tx, y_sec), (tx + tw, y_sec)], fill=ink_rule_strong, width=3)
    draw.line([(tx, y_sec + 5), (tx + tw, y_sec + 5)], fill=ink_rule_soft, width=1)
    y_s = y_sec + 18
    _draw_tracked_text_ap(draw, (c1_cx, y_s), "PUBLIC & POSTAL NOTICES", f_sec_head, ink_sec, tracking=2.0, align="center")
    y_s += 34
    draw.text((tx + 2, y_s), "General Intelligence Column", font=f_sec_ita, fill=ink_sec)
    y_s += 28

    col_mid_gap = 28
    sub_w = (tw - col_mid_gap) / 2.0
    sc1_x, sc2_x = tx, tx + sub_w + col_mid_gap
    draw.line([(tx + sub_w + col_mid_gap / 2.0, y_s + 2), (tx + sub_w + col_mid_gap / 2.0, 1650)], fill=(*_AP_INK_RULE, 76), width=1)

    y_a = _draw_justified_paragraph_ap(
        draw, sc1_x, y_s, sub_w,
        "Mails from the western and northern districts arrived this morning with steady easterly winds. Post-riders report dry roads along the principal highways, and inland carriers keep their accustomed hours at the exchange.",
        f_sec_body, 26, ink_sec, first_indent=20, max_y=1648,
    )
    y_a = _draw_justified_paragraph_ap(
        draw, sc1_x, y_a + 12, sub_w,
        "Subscribers residing beyond the town gates are respectfully reminded that quarterly sheets are sealed prior to noon for dispatch by the afternoon coach.",
        f_sec_body, 26, ink_sec, first_indent=20, max_y=1648,
    )
    y_a += 18
    draw.line([(sc1_x + 30, y_a), (sc1_x + sub_w - 30, y_a)], fill=ink_rule_soft, width=1)
    y_a += 12
    _draw_tracked_text_ap(draw, (sc1_x + sub_w / 2.0, y_a), "MARKET REGISTER", f_mini_head, ink_sec, tracking=1.8, align="center")
    y_a += 28
    for ent in (
        "PAPER — Rag folio sheets steady; fine laid stock in fair supply.",
        "GRAIN — Winter wheat and oats quiet at the morning hall.",
        "TIMBER — Seasoned oak and deal planks arriving from the yards.",
        "CANDLES — Tallow and wax stores entered at customary rates.",
    ):
        y_a = _draw_justified_paragraph_ap(draw, sc1_x, y_a, sub_w, ent, f_mini_body, 23, ink_sec, max_y=1648)
        y_a += 7

    y_b = y_s
    _draw_tracked_text_ap(draw, (sc2_x + sub_w / 2.0, y_b), "WEATHER OBSERVATIONS", f_mini_head, ink_sec, tracking=1.4, align="center")
    y_b += 28
    y_b = _draw_justified_paragraph_ap(
        draw, sc2_x, y_b, sub_w,
        "At sunrise the sky stood partly clouded with light haze over the river meadows. By mid-day the breeze shifted northward, leaving a clear horizon and steady glass through the evening watch.",
        f_sec_body, 26, ink_sec, first_indent=20, max_y=1648,
    )
    y_b = _draw_justified_paragraph_ap(
        draw, sc2_x, y_b + 12, sub_w,
        "Barometer observed at thirty inches, rising gradually after dusk. Almanac tables mark full twilight near the close of the seventh hour.",
        f_sec_body, 26, ink_sec, first_indent=20, max_y=1648,
    )
    y_b += 18
    draw.line([(sc2_x + 30, y_b), (sc2_x + sub_w - 30, y_b)], fill=ink_rule_soft, width=1)
    y_b += 12
    _draw_tracked_text_ap(draw, (sc2_x + sub_w / 2.0, y_b), "EXCHANGE & POST", f_mini_head, ink_sec, tracking=1.6, align="center")
    y_b += 28
    _draw_justified_paragraph_ap(
        draw, sc2_x, y_b, sub_w,
        "Commercial bills and correspondence are received daily at the lower office between eight in the morning and five.",
        f_sec_body, 25, ink_sec, first_indent=18, max_y=1648,
    )

    c2_x = COL2_X + 12
    c2_w = COL_W - 24
    c2_cx = COL2_X + COL_W / 2.0
    c3_x = COL3_X + 12
    c3_w = COL_W - 24
    c3_cx = COL3_X + COL_W / 2.0
    box_rect: tuple[int, int, int, int] | None = None

    if is_portrait_hero:
        # 4A. Portrait Broadsheet Plate in Column 2 (aspect ~0.722:1 matches classic portrait paintings)
        hero_box_x0 = COL2_X
        hero_box_x1 = COL2_X + COL_W
        hero_box_y0 = 304
        hero_box_y1 = 1298
        draw.rectangle([hero_box_x0, hero_box_y0, hero_box_x1, hero_box_y1], outline=ink_rule_strong, width=3)
        draw.rectangle([hero_box_x0 + 8, hero_box_y0 + 8, hero_box_x1 - 8, hero_box_y1 - 8], outline=ink_dark, width=1)

        cap_text = subtitle if subtitle else title
        if len(cap_text) > 58:
            cap_text = cap_text[:55].rsplit(" ", 1)[0].rstrip(" ,;:-—–") + "…"
        _draw_tracked_text_ap(draw, (c2_cx, 1312), cap_text, _font("ital", 22), ink_cap, tracking=0.5, align="center")
        _draw_ornament_rule_ap(draw, c2_cx, 1350, 150, ink_rule_soft, thickness=1)

        y_c2 = 1368
        if highlight_phrase:
            pq_lines = _wrap_lead_with_dropcap(f"\u201c{highlight_phrase}\u201d", _font("ital", 26), c2_w - 48, c2_w - 48, drop_lines=0)[:2]
            pq_y0 = y_c2
            draw.line([(c2_x + 14, pq_y0), (c2_x + c2_w - 14, pq_y0)], fill=ink_rule_strong, width=2)
            draw.line([(c2_x + 14, pq_y0 + 5), (c2_x + c2_w - 14, pq_y0 + 5)], fill=ink_rule_soft, width=1)
            pq_cy = pq_y0 + 16
            f_pq_s = _font("ital", 26)
            for pl in pq_lines:
                _draw_tracked_text_ap(draw, (c2_cx, pq_cy), pl, f_pq_s, ink_dark, tracking=0.2, align="center")
                pq_cy += 34
            pq_y1 = pq_cy + 10
            draw.line([(c2_x + 14, pq_y1), (c2_x + c2_w - 14, pq_y1)], fill=ink_rule_strong, width=2)
            box_rect = (int(c2_x + 8), int(pq_y0 - 4), int(c2_x + c2_w - 8), int(pq_y1 + 4))
            y_c2 = pq_y1 + 18

        _draw_justified_paragraph_ap(
            draw, c2_x, y_c2, c2_w,
            "From the folio record deposited with the public gallery. Enquiries concerning copies, framing, and descriptive catalogues may be addressed to the keeper during morning hours at the north reading room, where bound registers remain open to subscribers.",
            f_sec_body, 25, ink_sec, first_indent=22, max_y=1648,
        )

        # 5A. Column 3 Upper — Clean Historical Editorial Copy (y=304..1260)
        _draw_ornament_rule_ap(draw, c3_cx, 326, 175, ink_rule_soft, thickness=2)
        y_e = 350
        _draw_tracked_text_ap(draw, (c3_cx, y_e), "CHRONICLE & NOTES", f_sec_head, ink_sec, tracking=2.2, align="center")
        y_e += 34
        _draw_tracked_text_ap(draw, (c3_cx, y_e), "General Correspondence", f_sec_ita, ink_sec, tracking=0.6, align="center")
        y_e += 32
        draw.line([(c3_x + 16, y_e), (c3_x + c3_w - 16, y_e)], fill=ink_rule_soft, width=1)
        y_e += 18

        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e, c3_w,
            "Correspondence received from the provincial capitals confirms that public assemblies, guild registers, and mercantile exchanges continue upon their customary footing. Packet-boats departing at the turn of the tide carry both private letters and official dispatches for the coastal offices.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=760,
        )
        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e + 16, c3_w,
            "In the workshops along the canal, engravers and printers remain steadily occupied with octavo editions, town plans, and architectural elevations commissioned for the autumn lists. Suppliers report fair stocks of linen rag paper and tempered lampblack.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=820,
        )
        y_e += 22
        draw.line([(c3_x + 48, y_e), (c3_x + c3_w - 48, y_e)], fill=ink_rule_soft, width=1)
        y_e += 18
        _draw_tracked_text_ap(draw, (c3_cx, y_e), "LITERARY & ARTS NOTICES", f_sec_head, ink_sec, tracking=1.9, align="center")
        y_e += 38
        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e, c3_w,
            "Booksellers announce several new octavo volumes on natural history, architecture, and ancient topography, together with engraved folio maps prepared from recent coastal and inland surveys.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=1080,
        )
        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e + 16, c3_w,
            "Lectures on perspective, drafting, and printmaking continue each Tuesday and Friday at the public hall. Catalogues and subscription lists remain open at the clerk's desk until the close of the month.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=1220,
        )
        y_e += 22
        draw.line([(c3_x + 48, y_e), (c3_x + c3_w - 48, y_e)], fill=ink_rule_soft, width=1)
        y_e += 18
        _draw_tracked_text_ap(draw, (c3_cx, y_e), "GALLERY & STUDIO NOTES", f_sec_head, ink_sec, tracking=1.9, align="center")
        y_e += 38
        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e, c3_w,
            "Cabinet-makers, gilders, and panel joiners in the older quarter report brisk seasonal trade in seasoned oak boards prepared for archival mounting and framed cabinet works. Fine varnish gums and prepared grounds are entered weekly at the quay.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=1225,
        )
        y_e = _draw_justified_paragraph_ap(
            draw, c3_x, y_e + 16, c3_w,
            "Collectors and keepers wishing to deposit descriptive inventories or inspect earlier engraved folios may apply to the secretary each Wednesday morning between nine and twelve. Bound sale catalogues and ledger extracts remain open for reference throughout the season.",
            f_sec_body, 28, ink_sec, first_indent=24, max_y=1228,
        )
        draw.line([(c3_x, 1242), (c3_x + c3_w, 1242)], fill=ink_rule_strong, width=2)
        draw.line([(c3_x, 1247), (c3_x + c3_w, 1247)], fill=ink_rule_soft, width=1)
        _draw_tracked_text_ap(draw, (c3_cx, 1256), "FOREIGN CORRESPONDENCE", f_sec_head, ink_sec, tracking=1.9, align="center")
        vig_x0, vig_y0 = c3_x, 1292
        vig_w, vig_h = 336, 206
    else:
        # 4B. Cols 2 + 3 Landscape / Near-Square Hero Woodcut Engraving Frame
        hero_box_x0 = COL2_X
        hero_box_x1 = COL3_X + COL_W
        hero_box_y0 = 304
        hero_box_y1 = 1170
        draw.rectangle([hero_box_x0, hero_box_y0, hero_box_x1, hero_box_y1], outline=ink_rule_strong, width=3)
        draw.rectangle([hero_box_x0 + 8, hero_box_y0 + 8, hero_box_x1 - 8, hero_box_y1 - 8], outline=ink_dark, width=1)
        _draw_ornament_rule_ap(draw, (hero_box_x0 + hero_box_x1) / 2.0, 1198, 280, ink_rule_soft, thickness=1)
        draw.line([(COL2_X, 1228), (COL3_X + COL_W, 1228)], fill=ink_rule_strong, width=2)

        # 5B. Col 2 — Lower: Ruled Pull-Quote + neutral filler
        y_c2 = 1252
        if highlight_phrase:
            pq_lines = _wrap_lead_with_dropcap(f"\u201c{highlight_phrase}\u201d", f_pull, c2_w - 56, c2_w - 56, drop_lines=0)[:3]
            pq_y0 = y_c2
            draw.line([(c2_x + 14, pq_y0), (c2_x + c2_w - 14, pq_y0)], fill=ink_rule_strong, width=2)
            draw.line([(c2_x + 14, pq_y0 + 5), (c2_x + c2_w - 14, pq_y0 + 5)], fill=ink_rule_soft, width=1)
            pq_cy = pq_y0 + 20
            for pl in pq_lines:
                _draw_tracked_text_ap(draw, (c2_cx, pq_cy), pl, f_pull, ink_dark, tracking=0.2, align="center")
                pq_cy += 38
            pq_y1 = pq_cy + 14
            draw.line([(c2_x + 14, pq_y1), (c2_x + c2_w - 14, pq_y1)], fill=ink_rule_strong, width=2)
            box_rect = (int(c2_x + 8), int(pq_y0 - 4), int(c2_x + c2_w - 8), int(pq_y1 + 4))
            y_c2 = pq_y1 + 22

        _draw_tracked_text_ap(draw, (c2_cx, y_c2), "LITERARY & ARTS NOTICES", f_sec_head, ink_sec, tracking=1.9, align="center")
        y_c2 += 34
        y_c2 = _draw_justified_paragraph_ap(
            draw, c2_x, y_c2, c2_w,
            "Booksellers announce several new octavo volumes on natural history, architecture, and ancient topography, together with engraved folio maps prepared from recent coastal and inland surveys.",
            f_sec_body, 26, ink_sec, first_indent=24, max_y=1652,
        )
        _draw_justified_paragraph_ap(
            draw, c2_x, y_c2 + 12, c2_w,
            "Lectures on perspective, drafting, and printmaking continue each Tuesday and Friday at the public hall. Catalogues and subscription lists remain open at the clerk's desk until the end of the month.",
            f_sec_body, 26, ink_sec, first_indent=24, max_y=1652,
        )

        # 6B. Col 3 — Lower: Secondary Engraved Vignette + Neutral Broadsheet Filler
        _draw_tracked_text_ap(draw, (c3_cx, 1252), "FOREIGN CORRESPONDENCE", f_sec_head, ink_sec, tracking=1.9, align="center")
        vig_x0, vig_y0 = c3_x, 1292
        vig_w, vig_h = 336, 206

    draw.rectangle([vig_x0, vig_y0, vig_x0 + vig_w, vig_y0 + vig_h], outline=ink_rule_strong, width=2)
    draw.rectangle([vig_x0 + 5, vig_y0 + 5, vig_x0 + vig_w - 5, vig_y0 + vig_h - 5], outline=ink_dark, width=1)

    side_x = vig_x0 + vig_w + 22
    side_w = c3_w - vig_w - 22
    _draw_justified_paragraph_ap(
        draw, side_x, vig_y0 - 4, side_w,
        "Packet letters received from the southern ports note tranquil seas and regular arrival of the courier brigs. Warehouses report steady consignments of linens, spice, and timber.",
        f_sec_body, 26, ink_sec, first_indent=18, max_y=vig_y0 + vig_h + 18,
    )
    _draw_justified_paragraph_ap(
        draw, c3_x, vig_y0 + vig_h + 24, c3_w,
        "Correspondents in the northern provinces advise that municipal works, bridges, and paving repairs proceed rapidly under fine seasonal weather. Public markets remain well attended, and civic ordinances regarding weights, measures, and road tolls have been posted for general inspection.",
        f_sec_body, 26, ink_sec, first_indent=24, max_y=1652,
    )

    draw.line([(M_L, 1668), (_AP_SHEET_W - M_R, 1668)], fill=ink_rule_soft, width=2)
    _draw_tracked_text_ap(draw, (_AP_SHEET_W / 2.0, 1682), "Broadsheet Folio  ·  Published Daily", f_footer, ink_sec, tracking=2.4, align="center")

    # Organic letterpress ink density variation multiplied directly onto laid paper
    ink_arr = np.asarray(ink_img, dtype=np.float32) / 255.0
    ink_a = np.clip(0.84 * ink_arr[:, :, 3] + 0.16 * cv2.GaussianBlur(ink_arr[:, :, 3], (0, 0), 0.42), 0.0, 1.0)
    ink_a *= (0.90 + _fbm_noise(_AP_SHEET_H, _AP_SHEET_W, [(90, 0.6), (26, 0.4)], seed=909) * 0.12)
    sheet = paper_rgb * (1.0 - ink_a[:, :, None] * (1.0 - ink_arr[:, :, :3]))

    wood_col = np.array(_AP_INK_WOOD, dtype=np.float32) / 255.0
    hx0, hy0, hx1, hy1 = hero_box_x0 + 11, hero_box_y0 + 11, hero_box_x1 - 11, hero_box_y1 - 11
    vx0, vy0, vx1, vy1 = vig_x0 + 8, vig_y0 + 8, vig_x0 + vig_w - 8, vig_y0 + vig_h - 8

    if loaded_sources:
        hero_rgb, hero_is_main = loaded_sources[0]
        hero_heads = norm_main_heads if hero_is_main else None
        hero_crop_norm = None if is_portrait_hero else (0.005, 0.0, 0.995, 0.99)
        hero_ink = _make_woodcut_engraving(
            hero_rgb, hx1 - hx0, hy1 - hy0,
            crop_norm=hero_crop_norm,
            heads=hero_heads,
            default_focus_y=0.42,
            portrait_focus_y=0.18,
            line_period=4.35,
            is_inset=False,
        )
        if len(loaded_sources) >= 2:
            inset_rgb, inset_is_main = loaded_sources[1]
            inset_heads = norm_main_heads if inset_is_main else None
            inset_ink = _make_woodcut_engraving(
                inset_rgb, vx1 - vx0, vy1 - vy0,
                crop_norm=(0.02, 0.0, 0.98, 0.98),
                heads=inset_heads,
                default_focus_y=0.42,
                portrait_focus_y=0.18,
                line_period=3.75,
                is_inset=True,
            )
        else:
            if hero_heads:
                ish, isw = hero_rgb.shape[:2]
                detail_crop, remapped_head = _detail_crop_for_head(
                    hero_heads[0], isw, ish, vx1 - vx0, vy1 - vy0, pad=0.35,
                )
                inset_ink = _make_woodcut_engraving(
                    hero_rgb, vx1 - vx0, vy1 - vy0,
                    crop_norm=detail_crop,
                    heads=[remapped_head],
                    portrait_focus_y=0.18,
                    line_period=3.75,
                    is_inset=True,
                )
            else:
                inset_ink = _make_woodcut_engraving(
                    hero_rgb, vx1 - vx0, vy1 - vy0,
                    crop_norm=(0.22, 0.06, 0.78, 0.56),
                    heads=None,
                    portrait_focus_y=0.20,
                    line_period=3.75,
                    is_inset=True,
                )
    else:
        hero_ink = _make_decorative_cartouche_ink(hx1 - hx0, hy1 - hy0)
        inset_ink = cv2.resize(_make_decorative_cartouche_ink(420, 260), (vx1 - vx0, vy1 - vy0), interpolation=cv2.INTER_AREA)

    sheet[hy0:hy1, hx0:hx1, :] *= (1.0 - hero_ink[:, :, None] * (1.0 - wood_col[None, None, :])) * 0.985
    sheet[vy0:vy1, vx0:vx1, :] *= (1.0 - inset_ink[:, :, None] * (1.0 - wood_col[None, None, :]))

    # Apply physical fold creases ACROSS paper, typography, and woodcut engravings!
    sheet = np.clip(sheet * fold_shade[:, :, None], 0.0, 1.0)
    sheet_u8 = (sheet * 255.0).astype(np.uint8)

    sweep_targets: list[tuple[tuple[int, int, int, int], float, float, float]] = []
    if highlight_boxes:
        for i, hb in enumerate(highlight_boxes[:3]):
            a = 0.24 + i * 0.14
            sweep_targets.append((hb, a, min(0.82, a + 0.18), 0.34))
    elif line_boxes:
        picks = [line_boxes[0]]
        if len(line_boxes) >= 3:
            picks.append(line_boxes[len(line_boxes) // 2])
        if len(line_boxes) >= 5:
            picks.append(line_boxes[-1])
        for i, lb in enumerate(picks):
            a = 0.24 + i * 0.16
            sweep_targets.append((lb, a, min(0.82, a + 0.16), 0.28))

    meta = {
        "is_portrait_hero": is_portrait_hero,
        "hero_box": (hx0, hy0, hx1, hy1),
        "vig_box": (vx0, vy0, vx1, vy1),
    }
    return sheet_u8, alpha_mask, sweep_targets, box_rect, meta


def _build_archival_print_assets(
    spec: dict,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[tuple[tuple[int, int, int, int], float, float, float]], tuple[int, int, int, int] | None]:
    """Build the 2480x1760 authentic 19th-century illustrated broadsheet WITHOUT ever reading `spec['scene']`."""
    sheet_u8, alpha_mask, sweep_targets, box_rect, _meta = _build_archival_print_layout(
        spec, main_image=main_image, pool_images=pool_images, main_heads=main_heads,
    )
    return sheet_u8, alpha_mask, sweep_targets, box_rect


def _build_archival_print_sheet(
    spec: dict,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
) -> tuple[np.ndarray, list[tuple[tuple[int, int, int, int], float, float, float]], tuple[int, int, int, int] | None]:
    """Build the broadsheet image, highlight sweep targets, and optional pull-quote bbox (never reads `spec['scene']`)."""
    sheet_u8, _alpha_mask, sweep_targets, box_rect = _build_archival_print_assets(
        spec, main_image=main_image, pool_images=pool_images, main_heads=main_heads,
    )
    return sheet_u8.astype(np.float32), sweep_targets, box_rect


def _archival_print_camera_keys(
    is_portrait_hero: bool,
) -> tuple[
    list[tuple[float, float]],
    list[tuple[float, float]],
    list[tuple[float, float]],
    list[tuple[float, float]],
]:
    """Return PCHIP camera tracks (cx, cy, vw, angle_deg) that keep the masthead & top rule inside 1080p."""
    if is_portrait_hero:
        cx_keys = [(0.0, 1240.0), (0.20, 1236.0), (0.42, 1214.0), (0.58, 1204.0), (0.72, 1199.0), (1.0, 1195.0)]
        cy_keys = [(0.0, 880.0),  (0.20, 845.0),  (0.42, 774.0),  (0.58, 752.0),  (0.72, 742.0),  (1.0, 735.0)]
        vw_keys = [(0.0, 3440.0), (0.20, 3180.0), (0.42, 2660.0), (0.58, 2540.0), (0.72, 2490.0), (1.0, 2460.0)]
    else:
        cx_keys = [(0.0, 1240.0), (0.20, 1240.0), (0.42, 1238.0), (0.58, 1237.0), (0.72, 1236.0), (1.0, 1236.0)]
        cy_keys = [(0.0, 880.0),  (0.20, 842.0),  (0.42, 756.0),  (0.58, 728.0),  (0.72, 715.0),  (1.0, 708.0)]
        vw_keys = [(0.0, 3440.0), (0.20, 3120.0), (0.42, 2580.0), (0.58, 2440.0), (0.72, 2390.0), (1.0, 2360.0)]
    ang_keys = [(0.0, -1.90), (0.20, -1.32),  (0.46, -0.55),  (0.72, -0.22),  (1.0, -0.06)]
    return cx_keys, cy_keys, vw_keys, ang_keys


def render_archival_print(ctx: AnimationContext) -> Path:
    """Render the archival_print broadsheet animation clip."""
    spec = ctx.spec
    main_image = ctx.main_image
    pool_images = ctx.pool_images
    main_heads = ctx.main_heads
    table_rgb = _build_walnut_desk(_AP_TABLE_W, _AP_TABLE_H)
    sheet_base, sheet_alpha, sweep_targets, _box_rect, layout_meta = _build_archival_print_layout(
        spec, main_image=main_image, pool_images=pool_images, main_heads=main_heads,
    )
    sheet_base_f = sheet_base.astype(np.float32)

    # Precompute realistic contact AO + directional drop shadow
    sh_pad = 64
    sh_base = np.zeros((_AP_SHEET_H + 2 * sh_pad, _AP_SHEET_W + 2 * sh_pad), dtype=np.float32)
    sh_base[sh_pad:sh_pad + _AP_SHEET_H, sh_pad:sh_pad + _AP_SHEET_W] = sheet_alpha
    sh_tight = cv2.GaussianBlur(sh_base, (0, 0), sigmaX=7.5, sigmaY=7.5)
    sh_soft = cv2.GaussianBlur(sh_base, (0, 0), sigmaX=28.0, sigmaY=28.0)

    # Precompute highlighter stroke masks & overlay ROI covering the left lead story column
    roi_x0, roi_y0, roi_x1, roi_y1 = 76, 330, 868, 1066
    roi_w, roi_h = roi_x1 - roi_x0, roi_y1 - roi_y0
    sheet_roi_orig = sheet_base_f[roi_y0:roi_y1, roi_x0:roi_x1, :].copy()
    prepared_sweeps = []
    for idx, (box, a, b, alpha) in enumerate(sweep_targets):
        clamped_box = (
            max(roi_x0 + 12, box[0]),
            max(roi_y0 + 10, box[1]),
            min(roi_x1 - 12, box[2]),
            min(roi_y1 - 14, box[3]),
        )
        if clamped_box[2] > clamped_box[0] + 6 and clamped_box[3] > clamped_box[1] + 6:
            ox, oy, hmask = _build_highlighter_stroke_mask(clamped_box, pad_x=10, pad_y=8, seed=17 + idx * 7)
            prepared_sweeps.append((clamped_box, a, b, alpha, ox, oy, hmask))

    crimson_f = np.array(_AP_CRIMSON_RGB, dtype=np.float32) / 255.0
    nib_f = np.array(_AP_CRIMSON_NIB, dtype=np.float32) / 255.0

    # Screen-space warm raking lamp light gradient (upper-left warm pool -> soft dark vignette)
    yy_s = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    xx_s = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]
    d_lamp = np.sqrt(((xx_s - 0.19) * 1.12) ** 2 + ((yy_s - 0.14) * 1.25) ** 2)
    lamp_pool = np.exp(-(d_lamp / 0.92) ** 1.85)
    dx_v = (xx_s - 0.46) * 1.18
    dy_v = (yy_s - 0.44) * 1.22
    vig = np.clip(1.0 - 0.28 * (dx_v * dx_v + dy_v * dy_v), 0.62, 1.04)
    lamp_gain = np.stack([
        (0.88 + 0.19 * lamp_pool) * vig,
        (0.86 + 0.15 * lamp_pool) * vig,
        (0.82 + 0.08 * lamp_pool) * vig,
    ], axis=-1).astype(np.float32)

    # Smooth PCHIP camera choreography scaled cleanly to [0.0..1.0] normalized time u:
    #   0 -> 20%: slightly angled unfolded newspaper resting on dark walnut desk
    #   20% -> 72%: push in across woodcut engraving to readable lead story + engraving
    #   72% -> 100%: gentle steady hold with subtle drift
    cx_keys, cy_keys, vw_keys, ang_keys = _archival_print_camera_keys(bool(layout_meta.get("is_portrait_hero")))

    sheet_work = sheet_base_f.copy()
    sheet_center = (_AP_SHEET_W * 0.5, _AP_SHEET_H * 0.5)
    table_center = (_AP_TABLE_W * 0.5, _AP_TABLE_H * 0.5)
    rng_grain = np.random.default_rng(2026)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        roi = sheet_roi_orig.copy()
        if prepared_sweeps:
            nib_layer = np.zeros((roi_h, roi_w), dtype=np.float32)
            for idx, (box, a, b, alpha, ox, oy, hmask) in enumerate(prepared_sweeps):
                p_hl = _ease_out_cubic((u - a) / max(1e-4, b - a))
                if p_hl <= 0.0:
                    continue
                mh, mw = hmask.shape
                hx0 = max(0, ox - roi_x0)
                hy0 = max(0, oy - roi_y0)
                hx1 = min(roi_w, hx0 + mw)
                hy1 = min(roi_h, hy0 + mh)
                if hx1 > hx0 and hy1 > hy0:
                    sub_m = hmask[:hy1 - hy0, :hx1 - hx0]
                    xs_m = np.arange(hx1 - hx0, dtype=np.float32)[None, :]
                    edge_soft = np.clip((p_hl * mw - xs_m + 6.0) / 12.0, 0.0, 1.0)
                    a_hl = sub_m * edge_soft * alpha
                    roi[hy0:hy1, hx0:hx1, :] *= (1.0 - a_hl[:, :, None] * (1.0 - crimson_f[None, None, :]))
                p_u = _ease_out_cubic((u - (a + 0.02)) / max(1e-4, b - a))
                _draw_organic_nib_line(
                    nib_layer, box[0] - roi_x0 + 2, box[2] - roi_x0 - 2, box[3] - roi_y0 + 3,
                    p_u, thickness=2.6, seed=11 + idx * 9,
                )
            roi *= (1.0 - (nib_layer * 0.80)[:, :, None] * (1.0 - nib_f[None, None, :]))
        sheet_work[roi_y0:roi_y1, roi_x0:roi_x1, :] = roi

        cx = _eval_pchip_track(u, cx_keys)
        cy = _eval_pchip_track(u, cy_keys)
        view_w = _eval_pchip_track(u, vw_keys)
        angle_deg = _eval_pchip_track(u, ang_keys)
        scale = W / view_w

        rad = math.radians(angle_deg)
        ca, sa = math.cos(rad) * scale, math.sin(rad) * scale
        M_sheet = np.array([
            [ca, -sa, W * 0.5 - (ca * cx - sa * cy)],
            [sa,  ca, H * 0.5 - (sa * cx + ca * cy)],
        ], dtype=np.float32)

        desk_scale = scale * 0.935
        desk_cx = table_center[0] + (cx - sheet_center[0]) * 0.72
        desk_cy = table_center[1] + (cy - sheet_center[1]) * 0.72
        M_desk = np.array([
            [desk_scale, 0.0, W * 0.5 - desk_scale * desk_cx],
            [0.0, desk_scale, H * 0.5 - desk_scale * desk_cy],
        ], dtype=np.float32)

        frame = cv2.warpAffine(table_rgb, M_desk, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)

        M_sh_soft = np.array([
            [ca, -sa, W * 0.5 - (ca * (cx + sh_pad - 24.0) - sa * (cy + sh_pad - 30.0))],
            [sa,  ca, H * 0.5 - (sa * (cx + sh_pad - 24.0) + ca * (cy + sh_pad - 30.0))],
        ], dtype=np.float32)
        M_sh_tight = np.array([
            [ca, -sa, W * 0.5 - (ca * (cx + sh_pad - 8.0) - sa * (cy + sh_pad - 10.0))],
            [sa,  ca, H * 0.5 - (sa * (cx + sh_pad - 8.0) + ca * (cy + sh_pad - 10.0))],
        ], dtype=np.float32)
        w_soft = cv2.warpAffine(sh_soft, M_sh_soft, (W, H), flags=cv2.INTER_LINEAR, borderValue=0.0)
        w_tight = cv2.warpAffine(sh_tight, M_sh_tight, (W, H), flags=cv2.INTER_LINEAR, borderValue=0.0)
        frame *= np.clip(1.0 - 0.52 * w_soft - 0.36 * w_tight, 0.22, 1.0)[:, :, None]

        w_sheet = cv2.warpAffine(sheet_work, M_sheet, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        w_alpha = cv2.warpAffine(sheet_alpha, M_sheet, (W, H), flags=cv2.INTER_LINEAR, borderValue=0.0)
        frame = frame * (1.0 - w_alpha[:, :, None]) + w_sheet * w_alpha[:, :, None]

        frame *= lamp_gain
        frame += rng_grain.uniform(-0.85, 0.85, size=(H, W, 1)).astype(np.float32)
        return frame

    return render_clip(ctx, frame_fn, vignette=None, fade_max_s=0.42, fade_share=0.14)



def _render_archival_print(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
    project_dir: Path | None = None,
) -> Path:
    return render_archival_print(
        AnimationContext(
            spec=spec,
            duration_s=duration_s,
            out_path=Path(out_path),
            project_dir=Path(project_dir) if project_dir is not None else Path(out_path).parent,
            main_image=main_image,
            pool_images=pool_images,
            main_heads=main_heads,
        )
    )
