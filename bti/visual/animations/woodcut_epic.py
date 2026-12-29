"""Style: woodcut_epic — 100% general 19th-century woodcut engraving & Verlet tension physics engine."""
from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import tempfile
import zlib

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .common import (
    AnimationContext,
    FPS,
    H,
    INK,
    PAPER,
    W,
    _clean_text,
    _cover_resize,
    _font,
    _load_rgb,
    _make_paper,
    _ss01,
    _vignette,
    clamp_duration,
    logger,
    render_clip,
)
from .story_plates import extract_image_paths, run_agy_image_prompt

# Color Palette (RGB) — Aged parchment to stormy slate woodcut
SKY_TOP = np.array([232, 223, 200], dtype=np.float32)     # #E8DFC8
SKY_MID = np.array([158, 170, 176], dtype=np.float32)     # #9EAAB0
SKY_HORIZ = np.array([82, 100, 112], dtype=np.float32)

SEA_INK = np.array([20, 30, 38], dtype=np.float32)        # Deep Prussian woodcut ink
FOAM_LIGHT = np.array([241, 235, 219], dtype=np.float32)  # Warm engraved parchment foam
FOAM_SHADE = np.array([176, 191, 198], dtype=np.float32)  # Cool mist spray

WAVE_PALETTE = [
    # (fill_top_rgb, fill_bot_rgb, ink_rgb, hatch_strength, base_y, amp, speed, freq_scale, phase)
    (np.array([112, 129, 139], np.float32), np.array([78, 97, 110], np.float32),  np.array([34, 46, 56], np.float32), 0.19, 32.0, 19.0, 0.95, 0.0046, 0.4),
    (np.array([84, 104, 118], np.float32),  np.array([50, 68, 81], np.float32),   np.array([24, 34, 43], np.float32), 0.27, 140.0, 29.0, 1.32, 0.0040, 1.8),
    (np.array([58, 79, 94], np.float32),    np.array([31, 47, 60], np.float32),   np.array([16, 24, 32], np.float32), 0.34, 316.0, 36.0, 1.76, 0.0036, 3.2),
    (np.array([37, 54, 67], np.float32),    np.array([18, 28, 37], np.float32),   np.array([10, 16, 22], np.float32), 0.38, 456.0, 44.0, 2.32, 0.0031, 5.0),
]

DISTANT_BASE_W = 480.0
HERO_BASE_W = 600.0
DEPART_BASE_W = 530.0
SNAP_U = 0.5275  # Mid-Act II dramatic break point

_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _truncate_words(text: str, max_chars: int = 56) -> str:
    s = _clean_text(text)
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars + 1].rsplit(" ", 1)[0].rstrip(" ,;:-—–")
    return cut if len(cut) >= max(8, max_chars // 2) else s[:max_chars].rstrip()


def _stable_seed(spec: dict) -> int:
    key = _clean_text(spec.get("title") or spec.get("scene") or "woodcut_epic")
    return int(zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF) or 1816


def _smoothstep_arr(edge0: float, edge1: float, x: np.ndarray | float) -> np.ndarray:
    t = np.clip((np.asarray(x, dtype=np.float32) - edge0) / (edge1 - edge0 + 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


# ---------------------------------------------------------------------------
# White-Background Woodcut Extraction (border flood-fill + decontamination)
# ---------------------------------------------------------------------------
def _extract_woodcut_rgba(img_rgb: np.ndarray, *, remove_enclosed_pockets: bool = True) -> np.ndarray:
    """Extract a dark 19th-century woodcut engraving on pure #FFFFFF white into straight RGBA uint8."""
    rgb = img_rgb.astype(np.float32)
    h, w, _ = rgb.shape
    min_c = rgb.min(axis=2)
    max_c = rgb.max(axis=2)
    sat = max_c - min_c

    passable = ((min_c >= 238.0) & (sat <= 14.0)).astype(np.uint8)
    _n, labels, _stats, _ = cv2.connectedComponentsWithStats(passable, connectivity=4)
    border_labels = set()
    border_labels.update(np.unique(labels[0, :]).tolist())
    border_labels.update(np.unique(labels[-1, :]).tolist())
    border_labels.update(np.unique(labels[:, 0]).tolist())
    border_labels.update(np.unique(labels[:, -1]).tolist())
    border_labels.discard(0)
    bg_mask = np.isin(labels, list(border_labels)).astype(np.uint8) if border_labels else np.zeros((h, w), dtype=np.uint8)

    if remove_enclosed_pockets:
        pocket_pass = ((min_c >= 242.0) & (sat <= 10.0)).astype(np.uint8)
        pn, plabels, pstats, _ = cv2.connectedComponentsWithStats(pocket_pass, connectivity=4)
        pocket_max_y = int(round(h * 0.78))
        remove_ids = []
        for i in range(1, pn):
            area = pstats[i, cv2.CC_STAT_AREA]
            if area < 28 or (pstats[i, cv2.CC_STAT_TOP] + pstats[i, cv2.CC_STAT_HEIGHT]) > pocket_max_y:
                continue
            m = plabels == i
            if float(rgb[m].mean()) >= 247.0 and float(sat[m].mean()) <= 6.0:
                remove_ids.append(i)
        if remove_ids:
            bg_mask = np.maximum(bg_mask, np.isin(plabels, remove_ids).astype(np.uint8))

    dist_white = np.maximum(255.0 - min_c, sat * 2.2)
    k_band = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    near_bg = cv2.dilate(bg_mask, k_band, iterations=1).astype(bool)

    alpha = np.ones((h, w), dtype=np.float32)
    alpha[bg_mask > 0] = 0.0
    edge_zone = near_bg & (bg_mask == 0)
    edge_alpha = _smoothstep_arr(8.0, 50.0, dist_white)
    adj_1px = (cv2.dilate(bg_mask, cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3)), iterations=1) > 0) & (bg_mask == 0)
    alpha[edge_zone] = np.where(
        adj_1px[edge_zone],
        np.minimum(edge_alpha[edge_zone], _smoothstep_arr(12.0, 58.0, dist_white[edge_zone])),
        np.maximum(edge_alpha[edge_zone], 0.35 * (dist_white[edge_zone] > 20.0)),
    )
    alpha[adj_1px & (min_c >= 230.0) & (sat <= 14.0)] = 0.0

    # Soften boundary gently and decontaminate white halos inward
    alpha_blur = cv2.GaussianBlur(alpha, (0, 0), 0.45)
    alpha = np.where(near_bg, np.minimum(alpha, 0.25 * alpha + 0.75 * alpha_blur), 1.0)
    alpha = np.where(bg_mask > 0, np.where(alpha_blur > 0.08, alpha_blur * 0.4, 0.0), alpha)

    solid = (alpha >= 0.90).astype(np.float32)
    w_blur = cv2.GaussianBlur(solid, (0, 0), 2.4)
    n_blur = cv2.GaussianBlur(rgb * solid[..., None], (0, 0), 2.4)
    inpaint_rgb = n_blur / np.maximum(w_blur[..., None], 1e-4)
    a_safe = np.maximum(alpha[..., None], 0.16)
    unmixed = np.clip((rgb - (1.0 - a_safe) * 255.0) / a_safe, 0.0, 255.0)
    target_edge = 0.45 * unmixed + 0.55 * np.minimum(inpaint_rgb, unmixed + 16.0)
    mix = np.where(((alpha < 0.98) & near_bg)[..., None], np.clip((1.0 - alpha) * 1.7, 0.0, 1.0)[..., None], 0.0)
    rgb_clean = np.clip(rgb * (1.0 - mix) + target_edge * mix, 0.0, 255.0)

    return np.dstack([rgb_clean, np.clip(alpha, 0.0, 1.0) * 255.0]).astype(np.uint8)


def _trim_rgba(rgba: np.ndarray, pad: int = 8) -> np.ndarray:
    ys, xs = np.where(rgba[..., 3] > 20)
    if ys.size < 16 or xs.size < 16:
        return rgba
    h, w = rgba.shape[:2]
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + 1 + pad)
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + 1 + pad)
    return rgba[y0:y1, x0:x1].copy()


def _split_sprite_sheet_2x2(sheet_rgb: np.ndarray) -> list[np.ndarray]:
    """Split a 1:1 2x2 woodcut sprite sheet along the cleanest white dividing rows/columns."""
    h, w = sheet_rgb.shape[:2]
    gray = cv2.cvtColor(sheet_rgb, cv2.COLOR_RGB2GRAY)

    # Pick purest white row/col inside [42%, 58%] center band
    ry0, ry1 = int(h * 0.42), int(h * 0.58)
    rx0, rx1 = int(w * 0.42), int(w * 0.58)
    mid_y = ry0 + int(np.argmax(gray[ry0:ry1, :].mean(axis=1)))
    mid_x = rx0 + int(np.argmax(gray[:, rx0:rx1].mean(axis=0)))

    margin = max(2, int(min(h, w) * 0.012))
    quads = [
        sheet_rgb[margin:max(margin + 16, mid_y - margin), margin:max(margin + 16, mid_x - margin)],
        sheet_rgb[margin:max(margin + 16, mid_y - margin), min(w - margin - 16, mid_x + margin):w - margin],
        sheet_rgb[min(h - margin - 16, mid_y + margin):h - margin, margin:max(margin + 16, mid_x - margin)],
        sheet_rgb[min(h - margin - 16, mid_y + margin):h - margin, min(w - margin - 16, mid_x + margin):w - margin],
    ]
    out = []
    for idx, q in enumerate(quads):
        rgba = _extract_woodcut_rgba(q, remove_enclosed_pockets=(idx < 3))
        out.append(_trim_rgba(rgba, pad=10))
    return out


def _estimate_anchors(rgba: np.ndarray, role: str) -> tuple[float, tuple[float, float], list[tuple[float, float]]]:
    """Estimate waterline Y, tow-line anchor, and oar splash points directly from sprite alpha."""
    h, w = rgba.shape[:2]
    mask = rgba[..., 3] > 80
    ys, xs = np.where(mask)
    if ys.size < 16:
        return (0.78, (0.90, 0.64), [(0.6, 0.85), (0.75, 0.80), (0.9, 0.72)])

    if role == "distant":
        waterline = float(np.percentile(ys, 90)) / h
        return (max(0.60, min(0.92, waterline)), (0.5, 0.5), [])

    if role == "hero":
        waterline = float(np.percentile(ys, 88)) / h
        # Rightmost hull/bow column inside lower-mid body
        band = mask & ((np.arange(h)[:, None] >= int(h * 0.45)) & (np.arange(h)[:, None] <= int(h * 0.82)))
        bys, bxs = np.where(band)
        if bxs.size >= 8:
            ax = float(np.percentile(bxs, 97)) / w
            right_pts = bys[bxs >= np.percentile(bxs, 90)]
            ay = float(np.median(right_pts)) / h
        else:
            ax, ay = 0.905, 0.635
        return (max(0.60, min(0.90, waterline)), (min(0.96, ax), max(0.35, min(0.78, ay))), [])

    # role == "depart"
    waterline = float(np.percentile(ys, 84)) / h
    band = mask & ((np.arange(h)[:, None] >= int(h * 0.28)) & (np.arange(h)[:, None] <= int(h * 0.70)))
    bys, bxs = np.where(band)
    if bxs.size >= 8:
        ax = float(np.percentile(bxs, 3)) / w
        left_pts = bys[bxs <= np.percentile(bxs, 12)]
        ay = float(np.median(left_pts)) / h
    else:
        ax, ay = 0.048, 0.425

    # Sample 4–5 splash points along lower-right edge
    oars: list[tuple[float, float]] = []
    for fx in (0.58, 0.69, 0.79, 0.88, 0.95):
        col = min(w - 1, max(0, int(round(fx * w))))
        c_ys = np.where(mask[:, col])[0]
        fy = float(c_ys.max()) / h if c_ys.size > 0 else waterline + 0.08
        oars.append((fx, min(0.96, max(0.55, fy))))
    return (max(0.55, min(0.86, waterline)), (max(0.02, ax), max(0.28, min(0.68, ay))), oars)


# ---------------------------------------------------------------------------
# AI Sprite Sheet Generation via `agy` (when use_real_models=True)
# ---------------------------------------------------------------------------
def _try_generate_woodcut_sheet(spec: dict, work_dir: Path, *, timeout_s: int = 240) -> Path | None:
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return None
    try:
        from bti.draft.providers.agy import find_agy
        agy_bin = find_agy()
    except Exception:
        return None
    if not agy_bin:
        return None

    sheet_path = work_dir / "woodcut_sheet.png"
    scene_desc = _clean_text(spec.get("scene") or spec.get("title"), "19th-century dramatic historical maritime scene")
    beats_raw = spec.get("beats") or []
    beats_txt = " | ".join(
        _clean_text(b.get("label") or b.get("text") if isinstance(b, dict) else b)
        for b in beats_raw[:4]
    )
    beat_clause = f" Story beats: {beats_txt}." if beats_txt else ""
    prompt = (
        f"Invoke your `image-generator` subagent to generate ONE 1:1 square image saved directly to `{sheet_path}`.\n"
        f"It must be a CLEAN 2x2 SPRITE SHEET of four isolated 19th-century historical woodcut engraving elements "
        f"(Gustave Doré / Thomas Bewick burin linework, Prussian-black ink and muted sepia-slate washes) "
        f"on a PURE SOLID FLAT WHITE (#FFFFFF) background with generous empty white margins separating all 4 quadrants:\n"
        f"- Top-left quadrant: a distant landmark or listing background vessel seen slightly from the side.\n"
        f"- Top-right quadrant: the central hero vessel/raft/group facing RIGHT with a clear bow edge for a tow line.\n"
        f"- Bottom-left quadrant: the departing or opposing smaller vessel/boat facing RIGHT with oars/rigging.\n"
        f"- Bottom-right quadrant: one dramatic horizontal bank of engraved storm clouds.\n"
        f"Scene context: {scene_desc}.{beat_clause}\n"
        f"CRITICAL: NO ocean water or ground under the vessels, NO grid lines, NO borders, NO dividing rules, "
        f"NO text, NO labels, NO numbers, pure flat #FFFFFF white background everywhere outside the 4 elements. "
        f"Print the exact absolute path of the saved image."
    )
    try:
        returncode, stdout_text, stderr_text = run_agy_image_prompt(prompt, work_dir, timeout_s=timeout_s)
    except Exception as exc:
        logger.warning("woodcut_epic agy sprite-sheet generation failed: %s", exc)
        return None

    candidates: list[Path] = []
    try:
        if sheet_path.is_file():
            candidates.append(sheet_path)
    except OSError:
        pass
    candidates.extend(extract_image_paths(stdout_text))
    try:
        for p in sorted(work_dir.rglob("*")):
            try:
                if p.is_file() and p.suffix.lower() in _EXTS:
                    candidates.append(p)
            except OSError:
                continue
    except OSError:
        pass
    for c in candidates:
        try:
            if c.is_file() and c.suffix.lower() in _EXTS and c.stat().st_size > 4096:
                return c
        except OSError:
            continue
    logger.warning(
        "woodcut_epic agy returned no usable sprite sheet (rc=%s). stderr_tail=%r stdout_tail=%r",
        returncode, stderr_text[-300:], stdout_text[-300:],
    )
    return None


# ---------------------------------------------------------------------------
# Fast Deterministic Procedural 19th-Century Woodcut Silhouettes (Offline)
# ---------------------------------------------------------------------------
def _apply_woodcut_grain(rgba: np.ndarray, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    h, w = rgba.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    hatch = (((xx + yy * 2) % 7) == 0).astype(np.float32) * 0.22
    grain = rng.normal(0.0, 6.0, (h, w, 1)).astype(np.float32)
    out = rgba.astype(np.float32)
    out[..., :3] = np.clip(out[..., :3] * (1.0 - hatch[..., None]) + grain, 12.0, 248.0)
    return out.astype(np.uint8)


def _make_procedural_distant_vessel(seed: int = 11) -> np.ndarray:
    w, h = 520, 380
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (28, 34, 40, 255)
    hull = (46, 52, 58, 255)
    sail = (218, 210, 190, 255)
    sail_sh = (166, 170, 170, 255)
    # Hull slightly listing left
    d.polygon([(72, 266), (430, 274), (392, 326), (118, 324)], fill=hull, outline=ink, width=4)
    d.line([(60, 278), (442, 286)], fill=(195, 188, 170, 220), width=3)
    # Bowsprit
    d.line([(416, 272), (500, 224)], fill=ink, width=5)
    # Three tall masts + spars + wind-curved sails
    for mx, mh in ((170, 200), (265, 232), (355, 186)):
        top_y = 268 - mh
        d.line([(mx, 270), (mx - 6, top_y)], fill=ink, width=5)
        for fy, sw_f in ((0.35, 58), (0.68, 72)):
            sy = int(268 - mh * fy)
            d.polygon([
                (mx - sw_f // 2, sy - 26), (mx + sw_f // 2, sy - 26),
                (mx + sw_f // 2 + 12, sy + 18), (mx - sw_f // 2 + 8, sy + 18),
            ], fill=sail, outline=ink, width=2)
            d.polygon([
                (mx + 6, sy - 25), (mx + sw_f // 2, sy - 25),
                (mx + sw_f // 2 + 11, sy + 17), (mx + 10, sy + 17),
            ], fill=sail_sh)
            d.line([(mx - sw_f // 2 - 6, sy - 26), (mx + sw_f // 2 + 6, sy - 26)], fill=ink, width=3)
        # Rigging lines
        d.line([(mx - 6, top_y + 12), (mx - 48, 268)], fill=ink, width=1)
        d.line([(mx - 6, top_y + 12), (mx + 44, 268)], fill=ink, width=1)
    return _apply_woodcut_grain(np.asarray(im, dtype=np.uint8), seed)


def _make_procedural_hero_raft(seed: int = 22) -> np.ndarray:
    w, h = 620, 360
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (26, 26, 28, 255)
    wood_d = (78, 62, 46, 255)
    wood_l = (132, 108, 82, 255)
    sail = (224, 212, 186, 255)
    # Crossed timber logs & deck platform
    for i in range(6):
        y = 226 + i * 11
        d.polygon([(52 + i * 6, y), (566 - i * 2, y + 6), (558 - i * 2, y + 17), (46 + i * 6, y + 11)],
                  fill=wood_l if i % 2 == 0 else wood_d, outline=ink, width=2)
    # Side lashed beam & stern crates
    d.rectangle([82, 206, 134, 232], fill=(96, 76, 56, 255), outline=ink, width=2)
    d.rectangle([136, 212, 178, 234], fill=(116, 94, 70, 255), outline=ink, width=2)
    # Improvised mast + yard + billowing woodcut sail
    d.line([(312, 230), (304, 48)], fill=ink, width=8)
    d.line([(304, 74), (206, 224)], fill=ink, width=2)
    d.line([(304, 74), (424, 226)], fill=ink, width=2)
    d.polygon([(224, 78), (392, 66), (428, 178), (242, 194)], fill=sail, outline=ink, width=3)
    d.line([(222, 76), (398, 64)], fill=ink, width=5)
    # Crew silhouettes huddled on the raft
    for (fx, fy, fh, lean) in ((208, 226, 52, -4), (242, 226, 58, 2), (278, 226, 54, 4), (344, 226, 50, -3), (386, 226, 62, 7), (434, 228, 56, 10), (478, 230, 52, 12)):
        d.line([(fx, fy), (fx + lean, fy - fh + 14)], fill=ink, width=10)
        d.ellipse([fx + lean - 7, fy - fh, fx + lean + 7, fy - fh + 14], fill=ink)
    # Raised bow bollard for clean rope attachment
    d.rectangle([546, 216, 564, 240], fill=wood_d, outline=ink, width=2)
    return _apply_woodcut_grain(np.asarray(im, dtype=np.uint8), seed)


def _make_procedural_depart_boat(seed: int = 33) -> np.ndarray:
    w, h = 540, 320
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (22, 26, 30, 255)
    wood = (88, 72, 56, 255)
    wood_hi = (146, 124, 96, 255)
    # Rowing longboat hull facing right
    d.polygon([(26, 134), (496, 128), (456, 218), (68, 214)], fill=wood, outline=ink, width=4)
    d.polygon([(30, 134), (494, 128), (484, 152), (42, 156)], fill=wood_hi, outline=ink, width=2)
    # Crew rowers + small stern officer
    for rx in (110, 168, 228, 290, 352, 412):
        d.line([(rx, 136), (rx - 4, 88)], fill=ink, width=11)
        d.ellipse([rx - 11, 72, rx + 5, 88], fill=ink)
    # Extended oars dipping down-right into swells
    for ox, oy in ((285, 146), (336, 144), (386, 142), (434, 140), (476, 138)):
        d.line([(ox, oy), (ox + 42, oy + 122)], fill=ink, width=4)
        d.polygon([(ox + 38, oy + 114), (ox + 49, oy + 118), (ox + 46, oy + 138), (ox + 35, oy + 134)], fill=wood_hi, outline=ink, width=2)
    return _apply_woodcut_grain(np.asarray(im, dtype=np.uint8), seed)


def _make_procedural_cloud(seed: int = 44) -> np.ndarray:
    w, h = 640, 220
    rng = np.random.default_rng(seed)
    mask = np.zeros((h, w), dtype=np.float32)
    for _ in range(18):
        cx = float(rng.uniform(w * 0.14, w * 0.86))
        cy = float(rng.uniform(h * 0.36, h * 0.72))
        rx = float(rng.uniform(44, 118))
        ry = float(rng.uniform(22, 54))
        cv2.ellipse(mask, (int(cx), int(cy)), (int(rx), int(ry)), 0, 0, 360, float(rng.uniform(0.55, 1.0)), -1, cv2.LINE_AA)
    mask = cv2.GaussianBlur(mask, (0, 0), 10.0)
    # Flat horizontal bottom storm-cloud underside
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    mask *= np.clip((0.92 - yy) / 0.25, 0.0, 1.0)
    alpha = np.clip(mask * 0.88, 0.0, 0.90)
    # Engraved woodcut slate shading (lighter tops, darker hatched bellies)
    yy_n = yy[..., None]
    col = np.array([224, 218, 204], dtype=np.float32) * (1.0 - yy_n * 0.8) + np.array([82, 94, 104], dtype=np.float32) * (yy_n * 0.8)
    hatch = ((np.arange(h)[:, None] % 5) == 0).astype(np.float32)[..., None] * 0.14 * yy_n
    col = np.broadcast_to(np.clip(col * (1.0 - hatch), 40.0, 240.0), (h, w, 3))
    return np.dstack([col, alpha * 255.0]).astype(np.uint8)


def _convert_image_to_woodcut_wash(rgb: np.ndarray) -> np.ndarray:
    """Convert an optional main artwork image into a subtle engraved sky wash."""
    resized = _cover_resize(rgb, W, H, focus_x=0.5, focus_y=0.45)
    gray = cv2.cvtColor(resized, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    yy, xx = np.mgrid[0:H, 0:W]
    hatch = (((yy + (xx // 3)) % 6) == 0).astype(np.float32) * (1.0 - gray) * 0.32
    tone = np.clip(gray - hatch, 0.0, 1.0)
    dark = np.array([58, 72, 82], dtype=np.float32)
    light = np.array([228, 220, 202], dtype=np.float32)
    return (dark[None, None, :] * (1.0 - tone[..., None]) + light[None, None, :] * tone[..., None]).astype(np.float32)


def _load_rgba_plate(path: Path, *, remove_enclosed_pockets: bool = True) -> np.ndarray:
    with Image.open(path) as im:
        has_alpha = im.mode in ("RGBA", "LA")
        arr = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    if has_alpha and float((arr[..., 3] < 20).mean()) > 0.05:
        return _trim_rgba(arr, pad=10)
    return _trim_rgba(_extract_woodcut_rgba(arr[..., :3], remove_enclosed_pockets=remove_enclosed_pockets), pad=10)


def _resolve_sprites(ctx: AnimationContext, td: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    seed = _stable_seed(ctx.spec)
    plates: list[Path] = []
    for p in (ctx.plates or []):
        if p is None:
            continue
        cp = Path(p)
        try:
            if cp.is_file():
                plates.append(cp)
        except OSError:
            continue

    if plates:
        if len(plates) == 1:
            sheet_rgb = _load_rgb(plates[0])
            if sheet_rgb is None:
                raise RuntimeError("woodcut_epic could not read supplied sprite sheet")
            q = _split_sprite_sheet_2x2(sheet_rgb)
            return q[0], q[1], q[2], q[3]
        loaded = [_load_rgba_plate(p, remove_enclosed_pockets=(i < 3)) for i, p in enumerate(plates[:4])]
        while len(loaded) < 4:
            idx = len(loaded)
            if idx == 1:
                loaded.append(_make_procedural_hero_raft(seed + 2))
            elif idx == 2:
                loaded.append(_make_procedural_depart_boat(seed + 3))
            else:
                loaded.append(_make_procedural_cloud(seed + 4))
        return loaded[0], loaded[1], loaded[2], loaded[3]

    if ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
        sheet_path = _try_generate_woodcut_sheet(ctx.spec, td)
        if sheet_path is None:
            raise RuntimeError("woodcut_epic failed to generate 2x2 woodcut sprite sheet via agy")
        sheet_rgb = _load_rgb(sheet_path)
        if sheet_rgb is None:
            raise RuntimeError("woodcut_epic could not decode generated woodcut sprite sheet")
        q = _split_sprite_sheet_2x2(sheet_rgb)
        for idx, sp in enumerate(q):
            if float((sp[..., 3] > 64).mean()) < 0.01:
                raise RuntimeError(f"woodcut_epic generated empty quadrant {idx}")
        return q[0], q[1], q[2], q[3]

    # Deterministic fast offline procedural silhouettes
    return (
        _make_procedural_distant_vessel(seed + 1),
        _make_procedural_hero_raft(seed + 2),
        _make_procedural_depart_boat(seed + 3),
        _make_procedural_cloud(seed + 4),
    )


# ---------------------------------------------------------------------------
# Sprite Compositing & Procedural Trochoid Ocean Physics
# ---------------------------------------------------------------------------
def _sprite_anchor_world(sw: float, sh: float, cx: float, cy: float, ang: float, scale: float, fx: float, fy: float) -> tuple[float, float]:
    lx = (fx - 0.5) * sw * scale
    ly = (fy - 0.5) * sh * scale
    ca, sa = math.cos(ang), math.sin(ang)
    return (cx + lx * ca - ly * sa, cy + lx * sa + ly * ca)


def _composite_sprite(
    canvas: np.ndarray,
    rgba: np.ndarray,
    cx_w: float,
    cy_w: float,
    base_w: float,
    scale: float,
    angle_rad: float,
    cam_x: float,
    cam_y: float,
    zoom: float,
    *,
    opacity: float = 1.0,
    mist_rgb: np.ndarray | None = None,
    mist_amt: float = 0.0,
    darken: float = 1.0,
) -> None:
    if opacity <= 0.005:
        return
    sh, sw = rgba.shape[:2]
    total_scale = (base_w / max(1.0, sw)) * scale * zoom
    if total_scale <= 0.01:
        return

    sx_c = W * 0.5 + (cx_w - cam_x) * zoom
    sy_c = H * 0.5 + (cy_w - cam_y) * zoom
    rad = math.hypot(sw * 0.5, sh * 0.5) * total_scale + 4.0
    x0, x1 = max(0, int(math.floor(sx_c - rad))), min(W, int(math.ceil(sx_c + rad)))
    y0, y1 = max(0, int(math.floor(sy_c - rad))), min(H, int(math.ceil(sy_c + rad)))
    if x1 <= x0 or y1 <= y0:
        return

    ca, sa = math.cos(angle_rad) * total_scale, math.sin(angle_rad) * total_scale
    tx = (sx_c - x0) - (ca * (sw * 0.5) - sa * (sh * 0.5))
    ty = (sy_c - y0) - (sa * (sw * 0.5) + ca * (sh * 0.5))
    M = np.array([[ca, -sa, tx], [sa, ca, ty]], dtype=np.float32)

    src_f = rgba.astype(np.float32)
    a_src = src_f[..., 3:4] / 255.0
    premul = np.dstack([src_f[..., :3] * a_src, a_src])
    warped = cv2.warpAffine(
        premul, M, (x1 - x0, y1 - y0),
        flags=(cv2.INTER_AREA if total_scale < 0.65 else cv2.INTER_LINEAR),
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0.0, 0.0, 0.0, 0.0),
    )
    wa = warped[..., 3:4]
    if float(wa.max()) < 0.002:
        return
    wrgb = warped[..., :3] * np.where(wa > 1e-4, 1.0 / np.maximum(wa, 1e-4), 0.0)
    if mist_rgb is not None and mist_amt > 0.0:
        wrgb = wrgb * (1.0 - mist_amt) + mist_rgb[None, None, :] * mist_amt
    if darken != 1.0:
        wrgb = wrgb * darken
    eff_a = np.clip(wa * opacity, 0.0, 1.0)
    canvas[y0:y1, x0:x1] = canvas[y0:y1, x0:x1] * (1.0 - eff_a) + wrgb * eff_a


def _wave_height(x: np.ndarray | float, t: float, u_norm: float, layer_idx: int) -> np.ndarray | float:
    _, _, _, _, base_y, amp, spd, fq, ph = WAVE_PALETTE[layer_idx]
    a = amp * (1.0 + 0.30 * _ss01(u_norm, 0.275, 0.675))
    p1 = x * fq - t * spd * 1.15 + ph
    p2 = x * fq * 1.93 - t * spd * 1.84 + ph * 2.1 + 1.2
    p3 = x * fq * 3.27 + t * spd * 0.94 + ph * 0.7
    p4 = x * fq * 5.25 - t * spd * 2.75 + ph * 1.4
    w1 = np.sin(p1 + 0.24 * np.sin(p1))
    crest_sharp = -0.34 * np.abs(w1) + 0.17
    return base_y - a * (0.56 * w1 + 0.24 * np.sin(p2) + 0.14 * np.sin(p3) + 0.06 * np.sin(p4) + crest_sharp)


def _sample_hull_pose(x_center: float, span_w: float, t: float, u_norm: float, layer_idx: int, *, pitch_gain: float = 0.85, heave_gain: float = 0.88) -> tuple[float, float]:
    yL = float(_wave_height(x_center - span_w * 0.5, t, u_norm, layer_idx))
    yR = float(_wave_height(x_center + span_w * 0.5, t, u_norm, layer_idx))
    yM = float(_wave_height(x_center, t, u_norm, layer_idx))
    base_y = WAVE_PALETTE[layer_idx][4]
    heave_y = base_y + ((0.5 * (yL + yR) * 0.65 + yM * 0.35) - base_y) * heave_gain
    return heave_y, math.atan2(yR - yL, max(1.0, span_w)) * pitch_gain


# ---------------------------------------------------------------------------
# Proportional 3-Act Choreography & Verlet 28-Node Tow Line
# ---------------------------------------------------------------------------
def _build_scene_states(
    duration_s: float,
    distant_meta: tuple[float, float],
    hero_meta: tuple[float, float, tuple[float, float]],
    depart_meta: tuple[float, float, tuple[float, float], list[tuple[float, float]]],
) -> tuple[list[dict], int, float]:
    n_frames = max(2, int(round(duration_s * FPS)))
    snap_t = duration_s * SNAP_U
    snap_frame = min(n_frames - 2, max(2, int(round(snap_t * FPS))))
    dist_aspect, dist_wl = distant_meta
    hero_aspect, hero_wl, hero_anchor_loc = hero_meta
    dep_aspect, dep_wl, dep_anchor_loc, dep_oars_loc = depart_meta
    hero_h = HERO_BASE_W * hero_aspect
    dep_h = DEPART_BASE_W * dep_aspect
    dist_h = DISTANT_BASE_W * dist_aspect

    oar_period = min(1.1, max(0.75, duration_s / 10.0))
    states: list[dict] = []
    for fi in range(n_frames):
        t = fi / FPS
        u = fi / max(1, n_frames - 1)
        oar_phase = ((t - 0.15) % oar_period) / oar_period
        oar_bite = math.exp(-((oar_phase - 0.28) / 0.14) ** 2)
        oar_active = _ss01(u, 0.08, 0.15) * (1.0 - 0.55 * _ss01(u, 0.75, 0.95))
        oar_surge = oar_bite * oar_active

        # Distant vessel nested behind Layer 1
        fx = -695.0 - 20.0 * _ss01(u, 0.0, 1.0) - 25.0 * _ss01(u, 0.65, 1.0)
        fy_s, fang_s = _sample_hull_pose(fx, DISTANT_BASE_W * 0.68, t, u, 1, pitch_gain=0.55, heave_gain=0.58)
        f_ang = fang_s * 0.65 + 0.055 + 0.022 * math.sin(t * 0.85)
        f_cy = fy_s + (0.5 - dist_wl) * dist_h * 0.96 + 34.0

        # Hero vessel
        hx_tow = -220.0 + 110.0 * _ss01(u, 0.135, 0.31) + 28.0 * _ss01(u, 0.31, SNAP_U)
        if fi < snap_frame:
            hx_tow += 3.0 * math.sin(t * 2.0 * math.pi / oar_period - 0.7) * _ss01(u, 0.15, 0.25)
        post_t = max(0.0, t - snap_t)
        hx = hx_tow - 26.0 * (1.0 - math.exp(-post_t * 2.4)) - 115.0 * _ss01(u, SNAP_U + 0.032, 1.0)
        h_wy, h_wang = _sample_hull_pose(hx, HERO_BASE_W * 0.74, t, u, 2, pitch_gain=0.82, heave_gain=0.68)
        wild_roll = _ss01(u, 0.59, 0.69) * (1.0 - 0.30 * _ss01(u, 0.875, 1.0))
        h_ang = h_wang + wild_roll * (0.085 * math.sin(t * 2.15) + 0.045 * math.cos(t * 3.4)) - 0.015
        tow_clear = _ss01(u, 0.25, 0.375) * (1.0 - _ss01(u, 0.575, 0.65))
        h_cy = h_wy + (0.5 - hero_wl) * hero_h + 4.0 - 18.0 * tow_clear + wild_roll * 18.0 * (0.5 + 0.5 * math.sin(t * 1.9 + 0.6))

        # Departing vessel
        bx_base = 520.0 + 175.0 * _ss01(u, 0.135, 0.31) + 58.0 * _ss01(u, 0.31, SNAP_U)
        if fi < snap_frame:
            bx_base += 4.5 * math.sin(t * 2.0 * math.pi / oar_period) * _ss01(u, 0.13, 0.225)
        b_recoil = 24.0 * (1.0 - math.exp(-post_t * 3.2))
        esc_u = _ss01(u, 0.575, 1.0)
        bx = bx_base + b_recoil + 790.0 * (esc_u ** 1.25)
        b_scale = 1.0 - 0.72 * (_ss01(u, 0.63, 1.0) ** 1.08)
        b_depth = _ss01(u, 0.63, 0.98)
        b_wy_n, b_ang_n = _sample_hull_pose(bx, DEPART_BASE_W * 0.78 * b_scale, t, u, 2, pitch_gain=0.78, heave_gain=0.68)
        b_wy_f, b_ang_f = _sample_hull_pose(bx, DEPART_BASE_W * 0.78 * b_scale, t, u, 1, pitch_gain=0.55, heave_gain=0.55)
        b_wy = b_wy_n * (1.0 - b_depth) + b_wy_f * b_depth
        b_ang = (b_ang_n * (1.0 - b_depth) + b_ang_f * b_depth) - 0.025 * oar_surge
        b_cy = b_wy + (0.5 - dep_wl) * dep_h * b_scale + 4.0 * (1.0 - b_depth) - 18.0 * tow_clear + 14.0 * b_depth

        hero_anchor = _sprite_anchor_world(HERO_BASE_W, hero_h, hx, h_cy, h_ang, 1.0, *hero_anchor_loc)
        dep_anchor = _sprite_anchor_world(DEPART_BASE_W, dep_h, bx, b_cy, b_ang, b_scale, *dep_anchor_loc)
        oar_world = [_sprite_anchor_world(DEPART_BASE_W, dep_h, bx, b_cy, b_ang, b_scale, fx_o, fy_o) for (fx_o, fy_o) in dep_oars_loc]

        # 3-Act Camera Choreography: Act I wide -> Act II close-up on tension line -> Act III lonely pullback
        mid_x, mid_y = 0.5 * (hero_anchor[0] + dep_anchor[0]), 0.5 * (hero_anchor[1] + dep_anchor[1])
        cam1_x, cam1_y, zoom1 = -80.0 + 185.0 * _ss01(u, 0.0, 0.30), 70.0 + 20.0 * _ss01(u, 0.0, 0.30), 0.87 + 0.14 * _ss01(u, 0.0, 0.30)
        cu_push, cu_creep, cu_rel = _ss01(u, 0.30, 0.415), _ss01(u, 0.415, SNAP_U), _ss01(u, 0.55, 0.592)
        cam_x = cam1_x * (1.0 - cu_push) + (mid_x + 12.0 * math.sin(t * 0.7) * cu_push) * cu_push
        cam_y = cam1_y * (1.0 - cu_push) + (mid_y + 12.0 - 6.0 * cu_creep) * cu_push
        zoom = zoom1 * (1.0 - cu_push) + (2.38 + 0.22 * cu_creep - 0.48 * cu_rel) * cu_push

        pb = _ss01(u, 0.58, 0.66)
        cam_x, cam_y, zoom = cam_x * (1.0 - pb) + 180.0 * pb, cam_y * (1.0 - pb) + 88.0 * pb, zoom * (1.0 - pb) + 0.94 * pb
        epic_pb = _ss01(u, 0.76, 1.0)
        cam_x, cam_y, zoom = cam_x * (1.0 - epic_pb) + 330.0 * epic_pb, cam_y * (1.0 - epic_pb) + 70.0 * epic_pb, zoom * (1.0 - epic_pb) + 0.56 * epic_pb

        cam_x += 3.2 * math.sin(t * 1.1) + 1.8 * math.cos(t * 2.3)
        cam_y += 3.6 * math.sin(t * 0.9 + 0.5)
        if fi >= snap_frame:
            decay = math.exp(-post_t * 8.5)
            cam_x += (7.0 * decay * math.sin(post_t * 72.0)) / max(0.3, zoom)
            cam_y += (5.5 * decay * math.cos(post_t * 58.0 + 0.4)) / max(0.3, zoom)

        sweep_amt, sweep_pos = 0.0, 0.0
        if 0.422 <= u <= SNAP_U:
            s1 = math.exp(-((u - 0.4475) / 0.015) ** 2)
            s2 = math.exp(-((u - 0.4975) / 0.015) ** 2)
            sweep_amt = max(s1, s2) * 0.42
            sweep_pos = (u - 0.4275) / 0.04 if abs(u - 0.4475) <= abs(u - 0.4975) else (u - 0.4775) / 0.04

        tension = 0.0 if fi >= snap_frame else (_ss01(u, 0.125, 0.21) * 0.65 + _ss01(u, 0.29, 0.44) * 0.35)
        states.append({
            "t": t, "u": u,
            "dist": (fx, f_cy, f_ang, 0.96),
            "hero": (hx, h_cy, h_ang, 1.0),
            "dep": (bx, b_cy, b_ang, b_scale, b_depth),
            "hero_anchor": hero_anchor, "dep_anchor": dep_anchor,
            "oar_world": oar_world, "oar_period": oar_period,
            "cam": (cam_x, cam_y, zoom),
            "sweep": (sweep_amt, sweep_pos),
            "tension": tension, "wild_roll": wild_roll,
        })
    return states, snap_frame, snap_t


def _simulate_verlet_rope(states: list[dict], snap_frame: int, snap_t: float, n_nodes: int = 28) -> tuple[np.ndarray, list[tuple[float, float, float, float]]]:
    mid_L, mid_R = n_nodes // 2 - 1, n_nodes // 2
    p0, p1 = np.array(states[0]["hero_anchor"], dtype=np.float64), np.array(states[0]["dep_anchor"], dtype=np.float64)
    pos = np.array([p0 + (p1 - p0) * (i / (n_nodes - 1)) for i in range(n_nodes)], dtype=np.float64)
    for i in range(n_nodes):
        uu = i / (n_nodes - 1)
        pos[i, 1] += 36.0 * 4.0 * uu * (1.0 - uu)
    prev = pos.copy()
    hist = np.zeros((len(states), n_nodes, 2), dtype=np.float32)
    dt = 1.0 / FPS
    slack_rest_len = (float(np.linalg.norm(p1 - p0)) * 1.06) / (n_nodes - 1)
    left_splashed = right_splashed = False
    splash_events: list[tuple[float, float, float, float]] = []

    for fi, st in enumerate(states):
        t, u = st["t"], st["u"]
        aL, aR = np.array(st["hero_anchor"], dtype=np.float64), np.array(st["dep_anchor"], dtype=np.float64)
        snapped = fi >= snap_frame
        gravity = 1580.0 if snapped else (720.0 * (1.0 - 0.90 * _ss01(u, 0.14, 0.31)))
        damping = 0.980 if snapped else 0.962

        if not snapped:
            cur_dist = float(np.linalg.norm(aR - aL))
            taut_len = cur_dist / (n_nodes - 1)
            mix = _ss01(u, 0.11, 0.22)
            link_len = slack_rest_len * (1.0 - mix) + taut_len * mix
            if u >= 0.23:
                link_len = min(link_len, taut_len * 1.0005)
        else:
            link_len = 13.0

        if fi == snap_frame:
            dv = aR - aL
            du = dv / max(1e-4, float(np.linalg.norm(dv)))
            for i in range(n_nodes):
                if i <= mid_L:
                    prev[i] = pos[i] - (-du * 400.0 + np.array([0.0, -135.0])) * ((i / mid_L) ** 1.35) * dt
                else:
                    prev[i] = pos[i] - (du * 430.0 + np.array([0.0, -145.0])) * (((n_nodes - 1 - i) / max(1, n_nodes - 1 - mid_R)) ** 1.35) * dt

        vel = (pos - prev) * damping
        prev = pos.copy()
        acc = np.zeros_like(pos)
        acc[:, 1] += gravity

        if not snapped and u >= 0.29:
            tremor = _ss01(u, 0.29, 0.49) * (1.0 + 0.45 * _ss01(u, 0.47, SNAP_U))
            for i in range(1, n_nodes - 1):
                env = math.sin((i / (n_nodes - 1)) * math.pi)
                acc[i, 1] += env * (math.sin(t * 60.0 + i * 0.9) + 0.6 * math.cos(t * 92.0 - i * 1.4)) * tremor * 2400.0
                acc[i, 0] += env * math.sin(t * 47.0 + i) * tremor * 320.0

        if snapped:
            bd = st["dep"][4]
            for i in range(n_nodes):
                wy = float(_wave_height(pos[i, 0], t, u, 2)) if i <= mid_L else (
                    float(_wave_height(pos[i, 0], t, u, 2)) * (1.0 - bd) + float(_wave_height(pos[i, 0], t, u, 1)) * bd
                )
                if pos[i, 1] >= wy:
                    acc[i, 1] -= 1360.0 + (pos[i, 1] - wy) * 95.0
                    vel[i, 0] *= 0.84
                    vel[i, 1] *= 0.64
                    if i == mid_L and not left_splashed and fi > snap_frame + 3:
                        left_splashed = True
                        splash_events.append((t, float(pos[i, 0]), wy, 1.25))
                    if i == mid_R and not right_splashed and fi > snap_frame + 3:
                        right_splashed = True
                        splash_events.append((t, float(pos[i, 0]), wy, 1.32))

        pos = pos + vel + acc * (dt * dt)
        for _ in range(22):
            pos[0], pos[-1] = aL, aR
            for i in range(n_nodes - 1):
                if snapped and i == mid_L:
                    continue
                d = pos[i + 1] - pos[i]
                dist = float(math.hypot(d[0], d[1]))
                if dist < 1e-6:
                    continue
                diff = (dist - link_len) / dist
                if i == 0:
                    pos[i + 1] -= d * diff
                elif i + 1 == n_nodes - 1:
                    pos[i] += d * diff
                else:
                    pos[i] += d * (0.5 * diff)
                    pos[i + 1] -= d * (0.5 * diff)

        if not snapped and u >= 0.21:
            taut_w = _ss01(u, 0.21, 0.31)
            tr_amp = _ss01(u, 0.29, 0.51) * (2.6 + 2.4 * _ss01(u, 0.45, SNAP_U))
            for i in range(1, n_nodes - 1):
                uu = i / (n_nodes - 1)
                pos[i] = pos[i] * (1.0 - taut_w) + (aL + (aR - aL) * uu) * taut_w
                pos[i, 1] += math.sin(uu * math.pi) * (-4.0 * taut_w + math.sin(t * 76.0 + i * 1.15) * tr_amp * 0.42)
        if snapped:
            bd = st["dep"][4]
            for i in range(1, n_nodes - 1):
                wy = float(_wave_height(pos[i, 0], t, u, 2)) if i <= mid_L else (
                    float(_wave_height(pos[i, 0], t, u, 2)) * (1.0 - bd) + float(_wave_height(pos[i, 0], t, u, 1)) * bd
                )
                if pos[i, 1] > wy + 20.0:
                    pos[i, 1] = wy + 20.0
        hist[fi] = pos.astype(np.float32)

    if not left_splashed:
        idx = min(snap_frame + 9, len(states) - 1)
        x_l = float(hist[idx, mid_L, 0])
        splash_events.append((snap_t + 0.28, x_l, float(_wave_height(x_l, snap_t + 0.28, states[idx]["u"], 2)), 1.25))
    if not right_splashed:
        idx = min(snap_frame + 9, len(states) - 1)
        x_r = float(hist[idx, mid_R, 0])
        splash_events.append((snap_t + 0.29, x_r, float(_wave_height(x_r, snap_t + 0.29, states[idx]["u"], 2)), 1.32))
    return hist, splash_events


# ---------------------------------------------------------------------------
# Woodcut Splash Plumes, Waves, Rope & Border Renderers
# ---------------------------------------------------------------------------
def _build_spray_events(states: list[dict], rope_splashes: list[tuple[float, float, float, float]], duration_s: float, seed: int) -> list[dict]:
    rng = np.random.default_rng(seed + 42)
    events: list[dict] = []
    oar_p = states[0]["oar_period"]
    t_oar = min(0.38, oar_p * 0.4)
    while t_oar < duration_s * 0.96:
        st = states[min(len(states) - 1, int(round(t_oar * FPS)))]
        b_sc = st["dep"][3]
        if b_sc > 0.25:
            for (ox, oy) in st["oar_world"]:
                events.append({"kind": "oar", "t0": t_oar + float(rng.uniform(-0.04, 0.04)), "life": 0.68, "x": ox, "y": oy - 4.0 * b_sc, "scale": b_sc * 0.90, "seed": int(rng.integers(0, 999999))})
        t_oar += oar_p
    for (ts, sx, sy, strength) in rope_splashes:
        events.append({"kind": "snap_splash", "t0": ts, "life": 1.38, "x": sx, "y": sy, "scale": strength, "seed": int(rng.integers(0, 999999))})
    t_sp = 0.5
    while t_sp < duration_s * 0.98:
        st = states[min(len(states) - 1, int(round(t_sp * FPS)))]
        px = st["hero"][0] + (-1.0 if rng.random() < 0.5 else 1.0) * float(rng.uniform(170.0, 290.0))
        events.append({"kind": "raft_spray", "t0": t_sp, "life": 0.90, "x": px, "y": float(_wave_height(px, t_sp, st["u"], 2)), "scale": 0.72 + 0.62 * st["wild_roll"], "seed": int(rng.integers(0, 999999))})
        t_sp += float(rng.uniform(0.45, 0.82)) if st["wild_roll"] < 0.3 else float(rng.uniform(0.24, 0.45))
    return events


def _draw_tapered_blade(canvas: np.ndarray, x0, y0, x1, y1, curve, base_w, fill_c, shade_c, ink_c, ink_w: int) -> None:
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy)
    if L < 2.0:
        return
    nx, ny = -dy / L, dx / L
    left_pts, right_pts = [], []
    for i in range(9):
        f = i / 8.0
        arch = math.sin(f * math.pi) * curve
        sx, sy = x0 + dx * f + nx * arch, y0 + dy * f + ny * arch
        hw = base_w * 0.5 * ((1.0 - f) ** 1.35)
        left_pts.append([sx + nx * hw, sy + ny * hw])
        right_pts.append([sx - nx * hw, sy - ny * hw])
    poly = np.array(left_pts + right_pts[::-1], dtype=np.int32)
    cv2.fillPoly(canvas, [poly], fill_c, cv2.LINE_AA)
    if base_w >= 6.0:
        mid_pts = [[0.5 * (left_pts[i][0] + right_pts[i][0]), 0.5 * (left_pts[i][1] + right_pts[i][1])] for i in range(9)]
        cv2.fillPoly(canvas, [np.array(mid_pts + right_pts[::-1], dtype=np.int32)], shade_c, cv2.LINE_AA)
    cv2.polylines(canvas, [poly], True, ink_c, ink_w, cv2.LINE_AA)


def _draw_splash_burst(canvas: np.ndarray, ev: dict, t: float, cam_x: float, cam_y: float, zoom: float, darken: float) -> None:
    age, life = t - ev["t0"], ev["life"]
    if age < 0.0 or age > life:
        return
    u = age / life
    fade = (1.0 - _ss01(u, 0.42, 1.0)) * _ss01(u, 0.0, 0.07)
    if fade <= 0.03:
        return
    kind, sc = ev["kind"], ev["scale"]
    rng = np.random.default_rng(ev["seed"])
    n_blades, n_streaks, base_speed, plume_h = (
        (11, 26, 235.0 * sc, 105.0 * sc) if kind == "snap_splash"
        else (4, 8, 86.0 * sc, 28.0 * sc) if kind == "oar"
        else (5, 10, 115.0 * sc, 46.0 * sc)
    )
    foam_c = tuple(float(c) for c in (FOAM_LIGHT * darken))
    shade_c = tuple(float(c) for c in (FOAM_SHADE * darken))
    ink_c = tuple(float(c) for c in (SEA_INK * darken))
    ox, oy = W * 0.5 + (ev["x"] - cam_x) * zoom, H * 0.5 + (ev["y"] - cam_y) * zoom
    max_r = int((plume_h + base_speed * 0.7) * zoom) + 30
    if ox + max_r < 0 or ox - max_r > W or oy + max_r < 0 or oy - max_r > H:
        return

    if kind == "snap_splash":
        x0, x1 = max(0, int(ox - 170 * sc * zoom)), min(W, int(ox + 170 * sc * zoom))
        y0, y1 = max(0, int(oy - 150 * sc * zoom)), min(H, int(oy + 25 * sc * zoom))
        if x1 > x0 and y1 > y0:
            yy_m, xx_m = np.mgrid[y0:y1, x0:x1].astype(np.float32)
            r_ell = np.hypot((xx_m - ox) / max(1.0, 115.0 * sc * zoom * (0.65 + 0.6 * u)),
                             (yy_m - (oy - 38.0 * sc * zoom * (0.4 + 0.5 * u))) / max(1.0, 72.0 * sc * zoom * (0.6 + 0.5 * u)))
            mist_a = np.clip((1.0 - r_ell) * 0.42 * fade, 0.0, 0.42)[..., None]
            canvas[y0:y1, x0:x1] = canvas[y0:y1, x0:x1] * (1.0 - mist_a) + (FOAM_LIGHT * darken)[None, None, :] * mist_a

    ink_w = max(1, int(round(1.3 * min(1.5, max(0.7, zoom)))))
    for pi in range(n_blades):
        spread = (pi / max(1, n_blades - 1) - 0.5) * 2.0 + float(rng.uniform(-0.14, 0.14))
        ang = -math.pi * 0.5 + spread * 0.96
        len_max = plume_h * float(rng.uniform(0.65, 1.25)) * (1.0 - 0.25 * abs(spread))
        rise = u * (1.0 - 0.45 * u) * 1.95
        bx_w, by_w = ev["x"] + spread * (16.0 if kind == "snap_splash" else 7.0) * sc, ev["y"] + 4.0 * sc
        _draw_tapered_blade(
            canvas,
            W * 0.5 + (bx_w - cam_x) * zoom, H * 0.5 + (by_w - cam_y) * zoom,
            W * 0.5 + (bx_w + math.cos(ang) * len_max * rise - cam_x) * zoom,
            H * 0.5 + (by_w + math.sin(ang) * len_max * rise + 38.0 * sc * u * u - cam_y) * zoom,
            spread * 18.0 * sc * zoom,
            (12.0 if kind == "snap_splash" else 5.5) * sc * zoom * fade * float(rng.uniform(0.75, 1.25)),
            foam_c, shade_c, ink_c, ink_w,
        )
    for _ in range(n_streaks):
        ang = float(rng.uniform(-math.pi * 0.88, -math.pi * 0.12))
        spd = base_speed * float(rng.uniform(0.45, 1.40))
        vx, vy = math.cos(ang) * spd, math.sin(ang) * spd + 350.0 * sc * age
        px = W * 0.5 + (ev["x"] + math.cos(ang) * spd * age - cam_x) * zoom
        py = H * 0.5 + (ev["y"] + math.sin(ang) * spd * age + 0.5 * 350.0 * sc * age * age - cam_y) * zoom
        if -14 <= px <= W + 14 and -14 <= py <= H + 14:
            vm = max(1e-3, math.hypot(vx, vy))
            slen = float(rng.uniform(5.0, 14.0 if kind == "snap_splash" else 7.0)) * sc * zoom * (1.0 - 0.35 * u)
            cv2.line(canvas, (int(px), int(py)), (int(px - vx / vm * slen), int(py - vy / vm * slen)), foam_c, max(1, int(round(float(rng.uniform(1.1, 2.5)) * sc * zoom * fade))), cv2.LINE_AA)


def _draw_ocean_wave_band(canvas: np.ndarray, layer_idx: int, t: float, u_norm: float, cam_x: float, cam_y: float, zoom: float, darken: float) -> None:
    col_top, col_bot, col_ink, hatch_str, base_y, amp, spd, fq, ph = WAVE_PALETTE[layer_idx]
    col_top_d, col_bot_d, col_ink_d, foam_c = col_top * darken, col_bot * darken, col_ink * darken, FOAM_LIGHT * darken

    sxs = np.arange(-24, W + 25, 6, dtype=np.float32)
    wys = _wave_height(cam_x + (sxs - W * 0.5) / zoom, t, u_norm, layer_idx)
    sys_px = H * 0.5 + (wys - cam_y) * zoom
    y_min = max(0, int(np.floor(sys_px.min())))
    if y_min >= H:
        return

    poly = np.vstack([np.column_stack([sxs, sys_px]), np.array([[sxs[-1], H + 20.0], [sxs[0], H + 20.0]], dtype=np.float32)]).astype(np.int32)
    mask = np.zeros((H - y_min, W), dtype=np.uint8)
    poly_shift = poly.copy()
    poly_shift[:, 1] -= y_min
    cv2.fillPoly(mask, [poly_shift], 255)

    rel_y = np.linspace(0.0, 1.0, H - y_min, dtype=np.float32)[:, None]
    grad = col_top_d[None, None, :] * (1.0 - rel_y[..., None]) + col_bot_d[None, None, :] * rel_y[..., None]
    yy_abs = (np.arange(y_min, H, dtype=np.float32)[:, None] - H * 0.5) / zoom + cam_y
    xx_abs = (np.arange(0, W, dtype=np.float32)[None, :] - W * 0.5) / zoom + cam_x
    flow_x = xx_abs - t * spd * 34.0
    swell_curve = 18.0 * np.sin(flow_x * fq * 1.15 + ph) + 8.0 * np.sin(flow_x * fq * 2.5 - ph)
    burin1 = np.exp(-((np.sin((yy_abs - base_y + swell_curve) / 9.8 * math.pi)) ** 2) / 0.085)
    trough = np.clip((yy_abs - base_y) / (amp * 1.8 + 20.0), 0.0, 1.0)
    diag = np.exp(-((np.sin((xx_abs * 0.082 + yy_abs * 0.118 - t * spd * 1.15) * math.pi)) ** 2) / 0.095)
    hatch = np.clip(burin1 * (0.48 + 0.52 * trough) + diag * trough * 0.68, 0.0, 1.0) * hatch_str
    band_rgb = grad * (1.0 - hatch[..., None]) + col_ink_d[None, None, :] * hatch[..., None]

    crest_y_full = np.interp(np.arange(W, dtype=np.float32), sxs, sys_px)[None, :]
    sheen = np.exp(-np.clip(np.arange(y_min, H, dtype=np.float32)[:, None] - crest_y_full, 0.0, 200.0) / max(8.0, 18.0 * zoom)) * (0.20 if layer_idx >= 1 else 0.10)
    band_rgb = band_rgb * (1.0 - sheen[..., None]) + foam_c[None, None, :] * sheen[..., None]
    m_bool = mask > 0
    canvas[y_min:H][m_bool] = band_rgb[m_bool]

    crest_pts = np.column_stack([sxs, sys_px]).astype(np.int32)
    if layer_idx >= 1:
        y_rel = (base_y - wys) / max(1.0, amp)
        crest_amt = np.clip((y_rel - 0.18) / 0.65, 0.0, 1.0) * np.clip(0.55 + np.abs(np.gradient(sys_px, sxs)) * 3.2, 0.0, 1.25)
        max_rib = (4.8 + layer_idx * 2.2) * min(1.8, max(0.65, zoom))
        in_seg, s_idx = False, 0
        for idx in range(len(sxs)):
            active = crest_amt[idx] > 0.16
            if active and not in_seg:
                in_seg, s_idx = True, idx
            elif (not active or idx == len(sxs) - 1) and in_seg:
                in_seg = False
                if idx - s_idx >= 3:
                    top_p = [[sxs[k], sys_px[k] + 0.5] for k in range(s_idx, idx)]
                    bot_p = [[sxs[k], sys_px[k] + 1.2 + max_rib * crest_amt[k] * math.sin(((k - s_idx) / max(1, idx - s_idx - 1)) * math.pi)] for k in range(s_idx, idx)]
                    cv2.fillPoly(canvas, [np.array(top_p + bot_p[::-1], dtype=np.int32)], tuple(float(c) for c in foam_c), cv2.LINE_AA)
    cv2.polylines(canvas, [crest_pts], False, tuple(float(c) for c in col_ink_d), max(2, int(round((2.4 + layer_idx * 0.9) * min(1.8, max(0.7, zoom))))), cv2.LINE_AA)


def _draw_crest_spray_particles(canvas: np.ndarray, layer_idx: int, t: float, u_norm: float, cam_x: float, cam_y: float, zoom: float, darken: float) -> None:
    if layer_idx < 1:
        return
    rng_base = 700 + layer_idx * 137
    foam_c = tuple(float(c) for c in (FOAM_LIGHT * darken))
    for i in range(32 if layer_idx == 2 else 20):
        seed = rng_base + i * 31
        cycle = 1.4 + (seed % 9) * 0.14
        age = (t + (seed % 17) * 0.21) % cycle
        uu = age / cycle
        base_wx = -1500.0 + ((seed * 193) % 3400) + math.sin(seed + math.floor((t + (seed % 17) * 0.21) / cycle) * 2.1) * 140.0
        wy0 = float(_wave_height(base_wx, t - age, u_norm, layer_idx))
        sx = W * 0.5 + (base_wx + (-42.0 - (seed % 38)) * age - cam_x) * zoom
        sy = H * 0.5 + (wy0 + (-56.0 - (seed % 44)) * age + 120.0 * age * age - cam_y) * zoom
        if -10 <= sx <= W + 10 and -10 <= sy <= H + 10 and uu < 0.80:
            z_c = min(1.5, max(0.65, zoom))
            cv2.line(canvas, (int(sx), int(sy)), (int(sx + 4.5 * z_c), int(sy + 2.0 * z_c)), foam_c, max(1, int(round(1.5 * zoom * (1.0 - 0.4 * uu)))), cv2.LINE_AA)


def _draw_twisted_hemp_rope(canvas: np.ndarray, nodes_w: np.ndarray, t: float, cam_x: float, cam_y: float, zoom: float, *, snapped: bool, tension: float, darken: float, draw_right_half: bool, right_scale: float) -> None:
    mid_L = len(nodes_w) // 2 - 1
    halves = [(0, nodes_w[:mid_L + 1])] if snapped else [(0, nodes_w)]
    if snapped and draw_right_half and right_scale > 0.25:
        halves.append((1, nodes_w[mid_L + 1:]))

    dark_ink = tuple(float(c) for c in (np.array([26, 20, 16], np.float32) * darken))
    hemp_mid = tuple(float(c) for c in (np.array([108, 84, 58], np.float32) * darken))
    hemp_hi = tuple(float(c) for c in (np.array([196, 170, 126], np.float32) * darken))
    fiber_c = tuple(float(c) for c in (np.array([222, 202, 160], np.float32) * darken))

    for h_idx, part in halves:
        if len(part) < 2:
            continue
        loc_z = zoom * (right_scale if (snapped and h_idx == 1) else 1.0)
        core_w = max(2, int(round(6.6 * min(2.9, max(0.45, loc_z)))))
        sx = W * 0.5 + (part[:, 0] - cam_x) * zoom
        sy = H * 0.5 + (part[:, 1] - cam_y) * zoom
        pts = np.column_stack([sx, sy]).astype(np.int32)
        cv2.polylines(canvas, [pts], False, dark_ink, core_w + max(2, int(round(2.4 * min(2.2, max(0.55, loc_z))))), cv2.LINE_AA)
        cv2.polylines(canvas, [pts], False, hemp_mid, core_w, cv2.LINE_AA)
        hi_pts = pts.copy()
        hi_pts[:, 1] -= max(1, int(round(core_w * 0.24)))
        cv2.polylines(canvas, [hi_pts], False, hemp_hi, max(1, core_w // 4), cv2.LINE_AA)

        for i in range(len(part) - 1):
            p0, p1 = np.array([sx[i], sy[i]], dtype=np.float32), np.array([sx[i + 1], sy[i + 1]], dtype=np.float32)
            d = p1 - p0
            seg_len = float(np.hypot(d[0], d[1]))
            if seg_len < 3.0:
                continue
            tang = d / seg_len
            norm = np.array([-tang[1], tang[0]], dtype=np.float32)
            n_tw = max(1, int(seg_len / max(4.5, core_w * 1.1)))
            for k in range(n_tw):
                c_pt = p0 + d * ((k + 0.5) / n_tw)
                a_pt = c_pt - norm * (core_w * 0.44) - tang * (core_w * 0.28)
                b_pt = c_pt + norm * (core_w * 0.44) + tang * (core_w * 0.28)
                cv2.line(canvas, (int(a_pt[0]), int(a_pt[1])), (int(b_pt[0]), int(b_pt[1])), dark_ink, max(1, int(round(loc_z * 0.9))), cv2.LINE_AA)

        knot = pts[0] if h_idx == 0 else pts[-1]
        cv2.circle(canvas, (int(knot[0]), int(knot[1])), max(3, int(round(core_w * 0.85))), dark_ink, -1, cv2.LINE_AA)
        cv2.circle(canvas, (int(knot[0]), int(knot[1])), max(2, int(round(core_w * 0.55))), hemp_hi, -1, cv2.LINE_AA)
        if not snapped:
            cv2.circle(canvas, (int(pts[-1][0]), int(pts[-1][1])), max(3, int(round(core_w * 0.85))), dark_ink, -1, cv2.LINE_AA)
            cv2.circle(canvas, (int(pts[-1][0]), int(pts[-1][1])), max(2, int(round(core_w * 0.55))), hemp_hi, -1, cv2.LINE_AA)
        else:
            tip, prev_p = (part[-1], part[-2]) if h_idx == 0 else (part[0], part[1])
            td = tip - prev_p
            t_len = float(math.hypot(td[0], td[1]))
            if t_len > 1e-4:
                tu = td / t_len
                nu = np.array([-tu[1], tu[0]], dtype=np.float32)
                tx, ty = W * 0.5 + (tip[0] - cam_x) * zoom, H * 0.5 + (tip[1] - cam_y) * zoom
                for fi_w in range(6):
                    sp = (fi_w - 2.5) * 0.30
                    fl = (14.0 + (fi_w % 3) * 5.0) * loc_z
                    ex = tx + (tu[0] * math.cos(sp) - nu[0] * math.sin(sp)) * fl
                    ey = ty + (tu[1] * math.cos(sp) - nu[1] * math.sin(sp)) * fl
                    cv2.line(canvas, (int(tx), int(ty)), (int(ex), int(ey)), dark_ink, max(2, int(loc_z * 1.2)), cv2.LINE_AA)
                    cv2.line(canvas, (int(tx), int(ty)), (int(ex), int(ey)), fiber_c, max(1, int(loc_z * 0.7)), cv2.LINE_AA)

    if not snapped and tension > 0.55:
        stress = _ss01(tension, 0.55, 1.0)
        mid_pt = 0.5 * (nodes_w[mid_L] + nodes_w[mid_L + 1])
        mx, my = W * 0.5 + (mid_pt[0] - cam_x) * zoom, H * 0.5 + (mid_pt[1] - cam_y) * zoom
        rng = np.random.default_rng(9104)
        for k in range(int(round(6 + 10 * stress))):
            ang = float(rng.uniform(-math.pi * 0.92, math.pi * 0.92)) + math.sin(t * (24.0 + k * 2.9) + k) * 0.28
            fl = float(rng.uniform(9.0, 22.0)) * (0.65 + 0.50 * stress) * zoom
            px0, py0 = mx + float(rng.uniform(-20.0, 20.0)) * zoom, my + float(rng.uniform(-2.0, 2.0)) * zoom
            ex, ey = px0 + math.cos(ang) * fl, py0 + math.sin(ang) * fl
            cv2.line(canvas, (int(px0), int(py0)), (int(ex), int(ey)), dark_ink, max(1, int(zoom * 1.15)), cv2.LINE_AA)
            cv2.line(canvas, (int(px0), int(py0)), (int(ex), int(ey)), fiber_c, max(1, int(zoom * 0.65)), cv2.LINE_AA)


def _draw_snap_flash_rings(canvas: np.ndarray, t: float, snap_t: float, mid_w: np.ndarray, cam_x: float, cam_y: float, zoom: float) -> None:
    age = t - snap_t
    if age < 0.0 or age > 0.34:
        return
    uu = age / 0.34
    mx, my = W * 0.5 + (mid_w[0] - cam_x) * zoom, H * 0.5 + (mid_w[1] - cam_y) * zoom
    foam_c, ink_c = tuple(float(c) for c in FOAM_LIGHT), tuple(float(c) for c in SEA_INK)
    for i in range(12):
        ang = (i / 12.0) * math.tau + 0.18
        r0, r1 = (12.0 + 34.0 * uu) * zoom, (26.0 + 82.0 * uu) * zoom * (0.72 + 0.38 * ((i * 7) % 3) / 2.0)
        p0 = (int(mx + math.cos(ang) * r0), int(my + math.sin(ang) * r0))
        p1 = (int(mx + math.cos(ang) * r1), int(my + math.sin(ang) * r1))
        th = max(1, int(round((3.2 - 2.4 * uu) * zoom)))
        cv2.line(canvas, p0, p1, ink_c, th + 2, cv2.LINE_AA)
        cv2.line(canvas, p0, p1, foam_c, th, cv2.LINE_AA)


def _draw_engraved_frame_border(canvas: np.ndarray, amount: float) -> None:
    if amount <= 0.01:
        return
    pad = int(round(36.0 * (1.2 - 0.2 * amount)))
    dark = np.array([22, 27, 32], dtype=np.float32)
    alpha = 0.88 * amount
    canvas[:pad] = canvas[:pad] * (1.0 - alpha) + dark * alpha
    canvas[H - pad:] = canvas[H - pad:] * (1.0 - alpha) + dark * alpha
    canvas[pad:H - pad, :pad] = canvas[pad:H - pad, :pad] * (1.0 - alpha) + dark * alpha
    canvas[pad:H - pad, W - pad:] = canvas[pad:H - pad, W - pad:] * (1.0 - alpha) + dark * alpha
    if amount > 0.15:
        cv2.rectangle(canvas, (pad, pad), (W - pad, H - pad), (28.0, 26.0, 22.0), 3, cv2.LINE_AA)
        cv2.rectangle(canvas, (pad + 9, pad + 9), (W - pad - 9, H - pad - 9), tuple(float(c) for c in (np.array([220, 210, 186], np.float32) * amount)), 1, cv2.LINE_AA)


def _make_title_overlay(title: str, subtitle: str) -> np.ndarray | None:
    if not title and not subtitle:
        return None
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    size = 34
    f_main = _font("ital", size)
    while size > 20 and dr.textlength(title, font=f_main) > 1360:
        size -= 2
        f_main = _font("ital", size)
    y_main = 56
    if title:
        x_main = W * 0.5 - dr.textlength(title, font=f_main) * 0.5
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            dr.text((x_main + dx, y_main + dy), title, font=f_main, fill=(232, 223, 200, 120))
        dr.text((x_main, y_main), title, font=f_main, fill=(INK[0], INK[1], INK[2], 215))
    if subtitle:
        f_sub = _font("reg", 19)
        if title:
            dr.line([(W * 0.5 - 110, y_main + 48), (W * 0.5 + 110, y_main + 48)], fill=(INK[0], INK[1], INK[2], 145), width=1)
        sy = y_main + (55 if title else 12)
        dr.text((W * 0.5 - dr.textlength(subtitle, font=f_sub) * 0.5, sy), subtitle, font=f_sub, fill=(INK[0], INK[1], INK[2], 185))
    return np.asarray(im, dtype=np.uint8)


def _build_sky_and_grain(seed: int, main_image: Path | None) -> tuple[np.ndarray, np.ndarray]:
    ys = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    top_m = np.clip(ys / 0.50, 0.0, 1.0)
    bot_m = np.clip((ys - 0.45) / 0.55, 0.0, 1.0)
    upper = SKY_TOP[None, None, :] * (1.0 - top_m[..., None]) + SKY_MID[None, None, :] * top_m[..., None]
    lower = SKY_MID[None, None, :] * (1.0 - bot_m[..., None]) + SKY_HORIZ[None, None, :] * bot_m[..., None]
    blend = np.clip((ys - 0.38) / 0.20, 0.0, 1.0)[..., None]
    sky = upper * (1.0 - blend) + lower * blend

    # Optional subtle engraved mood texture derived from ctx.main_image in offline mode
    main_rgb = _load_rgb(main_image)
    if main_rgb is not None:
        wash = _convert_image_to_woodcut_wash(main_rgb)
        sky = sky * 0.84 + wash * 0.16

    yy, xx = np.mgrid[0:H, 0:W]
    sky_hatch = ((yy % 7) == 0).astype(np.float32) * (0.045 + 0.055 * (yy / float(H))) * (0.72 + 0.28 * np.sin(xx * 0.014 + yy * 0.06))
    sky = sky * (1.0 - sky_hatch[..., None]) + np.array([58, 66, 72], np.float32)[None, None, :] * sky_hatch[..., None]

    paper_raw = _make_paper(W, H, seed=seed, grain_std=3.4).astype(np.float32)
    return np.clip(sky, 0, 255).astype(np.float32), paper_raw - np.array(PAPER, dtype=np.float32)[None, None, :]


# ---------------------------------------------------------------------------
# Public Strategy Entry Point
# ---------------------------------------------------------------------------
def render_woodcut_epic(ctx: AnimationContext) -> Path:
    """Render a 19th-century historical woodcut engraving clip with Verlet tow-line physics."""
    duration_s = clamp_duration(ctx.duration_s)
    seed = _stable_seed(ctx.spec)

    with tempfile.TemporaryDirectory(prefix="bti-woodcut-", ignore_cleanup_errors=True) as td_name:
        dist_rgba, hero_rgba, dep_rgba, cloud_rgba = _resolve_sprites(ctx, Path(td_name))

    dist_wl, _, _ = _estimate_anchors(dist_rgba, "distant")
    hero_wl, hero_anchor_loc, _ = _estimate_anchors(hero_rgba, "hero")
    dep_wl, dep_anchor_loc, dep_oars_loc = _estimate_anchors(dep_rgba, "depart")

    states, snap_frame, snap_t = _build_scene_states(
        duration_s,
        (dist_rgba.shape[0] / max(1.0, dist_rgba.shape[1]), dist_wl),
        (hero_rgba.shape[0] / max(1.0, hero_rgba.shape[1]), hero_wl, hero_anchor_loc),
        (dep_rgba.shape[0] / max(1.0, dep_rgba.shape[1]), dep_wl, dep_anchor_loc, dep_oars_loc),
    )
    rope_hist, rope_splashes = _simulate_verlet_rope(states, snap_frame, snap_t, n_nodes=28)
    spray_events = _build_spray_events(states, rope_splashes, duration_s, seed)
    snap_mid_origin = 0.5 * (rope_hist[max(0, snap_frame - 1), 13] + rope_hist[max(0, snap_frame - 1), 14])

    sky_base, paper_delta = _build_sky_and_grain(seed, None if ctx.plates or ctx.use_real_models else ctx.main_image)
    vig = _vignette(W, H, strength=0.22, floor=0.72)

    title_text = _truncate_words(ctx.spec.get("title") or "", max_chars=56)
    sub_text = _truncate_words(ctx.spec.get("subtitle") or "", max_chars=36)
    title_rgba = _make_title_overlay(title_text, sub_text)
    title_a = (title_rgba[..., 3:4].astype(np.float32) / 255.0) if title_rgba is not None else None
    title_rgb = (title_rgba[..., :3].astype(np.float32)) if title_rgba is not None else None

    clouds = [
        (-1020.0, -340.0, 960.0, -14.0, 0.22, 0.86),
        (-160.0,  -310.0, 1080.0, -19.0, 0.28, 0.90),
        (780.0,   -355.0, 980.0, -16.0, 0.24, 0.88),
        (1620.0,  -305.0, 1040.0, -21.0, 0.30, 0.84),
        (-580.0,  -205.0, 740.0, -29.0, 0.42, 0.72),
        (420.0,   -215.0, 820.0, -32.0, 0.46, 0.74),
        (1320.0,  -200.0, 760.0, -27.0, 0.40, 0.70),
    ]
    yy_g, xx_g = np.mgrid[0:H, 0:W].astype(np.float32)
    diag_u = (xx_g / W) * 0.82 + (yy_g / H) * 0.18
    mist_sky = np.array([124, 138, 146], dtype=np.float32)
    mist_sea = np.array([96, 114, 126], dtype=np.float32)

    def frame_fn(t: float, u: float, fi: int) -> np.ndarray:
        st = states[min(fi, len(states) - 1)]
        u_n = st["u"]
        cam_x, cam_y, zoom = st["cam"]
        sweep_amt, sweep_pos = st["sweep"]
        global_dark = 1.0 - 0.16 * sweep_amt

        canvas = sky_base * global_dark
        for (bx, by, bw, dspd, par, op) in clouds:
            _composite_sprite(
                canvas, cloud_rgba, bx + t * dspd, by, bw, 1.0, 0.0,
                cam_x * par, cam_y * (par * 0.7), 0.85 + 0.15 * zoom,
                opacity=op, darken=global_dark * 0.96,
            )

        _draw_ocean_wave_band(canvas, 0, t, u_n, cam_x, cam_y, zoom, global_dark)
        fx, fy, fang, fsc = st["dist"]
        _composite_sprite(canvas, dist_rgba, fx, fy, DISTANT_BASE_W, fsc, fang, cam_x, cam_y, zoom, mist_rgb=mist_sky, mist_amt=0.18, darken=global_dark)

        bx, by, bang, bsc, b_depth = st["dep"]
        if b_depth > 0.52:
            _composite_sprite(
                canvas, dep_rgba, bx, by, DEPART_BASE_W, bsc, bang, cam_x, cam_y, zoom,
                opacity=max(0.76, 1.0 - 0.24 * _ss01(b_depth, 0.55, 1.0)),
                mist_rgb=mist_sea, mist_amt=0.08 + 0.24 * _ss01(b_depth, 0.52, 1.0), darken=global_dark,
            )

        _draw_ocean_wave_band(canvas, 1, t, u_n, cam_x, cam_y, zoom, global_dark)
        _draw_crest_spray_particles(canvas, 1, t, u_n, cam_x, cam_y, zoom, global_dark)

        rx, ry, rang, rsc = st["hero"]
        _composite_sprite(canvas, hero_rgba, rx, ry, HERO_BASE_W, rsc, rang, cam_x, cam_y, zoom, mist_rgb=mist_sea, mist_amt=0.04, darken=global_dark)
        if b_depth <= 0.52:
            _composite_sprite(
                canvas, dep_rgba, bx, by, DEPART_BASE_W, bsc, bang, cam_x, cam_y, zoom,
                mist_rgb=mist_sea, mist_amt=0.04 + 0.12 * _ss01(b_depth, 0.2, 0.52), darken=global_dark,
            )

        _draw_twisted_hemp_rope(
            canvas, rope_hist[min(fi, len(rope_hist) - 1)], t, cam_x, cam_y, zoom,
            snapped=(fi >= snap_frame), tension=st["tension"], darken=global_dark,
            draw_right_half=(b_depth <= 0.45), right_scale=bsc,
        )
        _draw_snap_flash_rings(canvas, t, snap_t, snap_mid_origin, cam_x, cam_y, zoom)

        _draw_ocean_wave_band(canvas, 2, t, u_n, cam_x, cam_y, zoom, global_dark)
        _draw_crest_spray_particles(canvas, 2, t, u_n, cam_x, cam_y, zoom, global_dark)
        for ev in spray_events:
            _draw_splash_burst(canvas, ev, t, cam_x, cam_y, zoom, global_dark)
        _draw_ocean_wave_band(canvas, 3, t, u_n, cam_x, cam_y, zoom, global_dark)

        if sweep_amt > 0.01:
            band = np.exp(-((diag_u - sweep_pos) / 0.36) ** 2)
            canvas *= (1.0 - (sweep_amt * 0.56 * band)[..., None])

        canvas += paper_delta * 0.65
        canvas *= vig

        if title_a is not None and title_rgb is not None and 0.012 <= u_n <= 0.165:
            ta = _ss01(u_n, 0.012, 0.045) * (1.0 - _ss01(u_n, 0.112, 0.155))
            if ta > 0.01:
                eff_ta = title_a * ta
                canvas = canvas * (1.0 - eff_ta) + title_rgb * eff_ta

        _draw_engraved_frame_border(canvas, _ss01(u_n, 0.825, 0.965))
        return canvas

    out_ctx = AnimationContext(
        spec=ctx.spec,
        duration_s=duration_s,
        out_path=ctx.out_path,
        project_dir=ctx.project_dir,
        main_image=ctx.main_image,
        pool_images=ctx.pool_images,
        main_heads=ctx.main_heads,
        use_real_models=ctx.use_real_models,
        plates=ctx.plates,
    )
    return render_clip(out_ctx, frame_fn, vignette=None, fade_max_s=0.55, fade_share=0.14)
