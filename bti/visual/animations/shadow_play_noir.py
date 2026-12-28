"""Style: shadow_play_noir — 100% general Lotte Reiniger backlit amber paper-cut shadow theater."""
from __future__ import annotations

import math
from pathlib import Path
import re
import zlib

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .common import (
    AnimationContext,
    H,
    W,
    _clean_text,
    _font,
    _load_rgb,
    _ss01,
    _vignette,
    clamp_duration,
    render_clip,
)

FLOOR_Y = 858
SS = 4  # 4x supersampling for razor-sharp Lotte Reiniger paper-cut silhouettes

# Backlit Amber Parchment & Noir Velvet Palette (RGB)
AMBER_CORE = np.array([242, 198, 118], dtype=np.float32)     # #F2C676 luminous center
AMBER_MID = np.array([158, 101, 43], dtype=np.float32)       # #9E652B
VELVET_DARK = np.array([26, 17, 10], dtype=np.float32)       # #1A110A
INK_IRON = (42, 28, 18)                                      # #2A1C12
SILHOUETTE_RGB = np.array([21, 15, 11], dtype=np.float32)    # deep warm cardstock black
SILHOUETTE_MID = np.array([48, 31, 19], dtype=np.float32)    # secondary backlit layer
GHOST_PALE = np.array([246, 224, 174], dtype=np.float32)     # pale un-aged wall rectangle

# Precomputed pixel coordinate grids for fast per-frame lighting & rays
_YY, _XX = np.mgrid[0:H, 0:W].astype(np.float32)

_DAY_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30,
}
_DAYS_RE = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|twenty|thirty)\s+days?\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Cubic Bezier & Math Helpers
# ---------------------------------------------------------------------------
def _cubic_bezier(p0, p1, p2, p3, n: int = 20) -> list[tuple[float, float]]:
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1.0 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _bezier_chain(segments: list[tuple], closed: bool = True, n: int = 18) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for idx, seg in enumerate(segments):
        p0, p1, p2, p3 = seg
        sub = _cubic_bezier(p0, p1, p2, p3, n=n)
        if idx > 0:
            sub = sub[1:]
        pts.extend(sub)
    if closed and pts and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.5:
        pts.pop()
    return pts


def _scale_pts(pts: list[tuple[float, float]], s: float, ox: float = 0.0, oy: float = 0.0) -> list[tuple[float, float]]:
    return [((x + ox) * s, (y + oy) * s) for x, y in pts]


def _xform_pts(
    pts: list[tuple[float, float]],
    tx: float,
    ty: float,
    angle_rad: float = 0.0,
    scale: float = 1.0,
    flip_x: bool = False,
) -> list[tuple[float, float]]:
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    out = []
    for x, y in pts:
        sx = -x * scale if flip_x else x * scale
        sy = y * scale
        out.append((tx + sx * ca - sy * sa, ty + sx * sa + sy * ca))
    return out


def _ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def _ease_in_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * x


def _ease_in_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 4 * x * x * x if x < 0.5 else 1 - ((-2 * x + 2) ** 3) / 2


def _blend_alpha(dst: np.ndarray, src_rgb: np.ndarray, alpha: np.ndarray, x: int = 0, y: int = 0) -> None:
    dh, dw = dst.shape[:2]
    ah, aw = alpha.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dw, x + aw), min(dh, y + ah)
    if x1 <= x0 or y1 <= y0:
        return
    sx0, sy0 = x0 - x, y0 - y
    sx1, sy1 = sx0 + (x1 - x0), sy0 + (y1 - y0)
    a = alpha[sy0:sy1, sx0:sx1, None]
    if src_rgb.ndim == 1:
        dst[y0:y1, x0:x1] = dst[y0:y1, x0:x1] * (1.0 - a) + src_rgb[None, None, :] * a
    else:
        dst[y0:y1, x0:x1] = dst[y0:y1, x0:x1] * (1.0 - a) + src_rgb[sy0:sy1, sx0:sx1] * a


def _blend_shadow(dst: np.ndarray, alpha: np.ndarray, strength: float, tint: tuple[float, float, float] = (18, 10, 5)) -> None:
    if strength <= 1e-4:
        return
    a = np.clip(alpha * strength, 0.0, 1.0)[..., None]
    t_rgb = np.array(tint, dtype=np.float32)[None, None, :]
    dst[:] = dst * (1.0 - a) + t_rgb * a


def _blend_alpha_max(dst: np.ndarray, src: np.ndarray, x: int, y: int) -> None:
    dh, dw = dst.shape[:2]
    sh, sw = src.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dw, x + sw), min(dh, y + sh)
    if x1 <= x0 or y1 <= y0:
        return
    dst[y0:y1, x0:x1] = np.maximum(dst[y0:y1, x0:x1], src[y0 - y:y1 - y, x0 - x:x1 - x])


def _truncate_words(text: str, max_chars: int = 56) -> str:
    s = _clean_text(text)
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars + 1].rsplit(" ", 1)[0].rstrip(" ,;:-—–")
    return cut if len(cut) >= max(8, max_chars // 2) else s[:max_chars].rstrip()


def _stable_seed(spec: dict) -> int:
    key = _clean_text(spec.get("title") or spec.get("scene") or "shadow_play_noir")
    return int(zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF) or 1877


def _derive_calendar_header(spec: dict) -> tuple[str, int]:
    """Extract an honest day-count header only when explicitly mentioned in spec."""
    blobs = [str(spec.get("title") or ""), str(spec.get("subtitle") or ""), str(spec.get("scene") or "")]
    for b in list(spec.get("beats") or []):
        if isinstance(b, dict):
            blobs.append(str(b.get("label") or b.get("text") or ""))
        else:
            blobs.append(str(b))
    joined = " ".join(blobs)
    m = _DAYS_RE.search(joined)
    if m:
        raw = m.group(1).lower()
        n = int(raw) if raw.isdigit() else _DAY_WORDS.get(raw, 12)
        n_clamped = max(1, min(12, n))
        label = f"{m.group(1).capitalize()} {'day' if n == 1 else 'days'}"
        return label, n_clamped
    return "", 12


# ---------------------------------------------------------------------------
# Artwork Panel Loading & Clean Arched Detection
# ---------------------------------------------------------------------------
def _make_classical_silhouette_panel(w: int = 380, h: int = 520) -> tuple[np.ndarray, np.ndarray]:
    """Fallback classical silhouette portrait on warm parchment when no artwork file is provided."""
    im = Image.new("RGB", (w, h), (222, 192, 134))
    d = ImageDraw.Draw(im)
    # Soft arched interior niche shadow
    d.rectangle([0, 0, w, h], fill=(196, 160, 102))
    d.pieslice([18, 18, w - 18, w - 18], 180, 360, fill=(232, 204, 148))
    d.rectangle([18, w // 2, w - 18, h - 18], fill=(232, 204, 148))
    # Classical bust silhouette
    cx = w // 2
    d.ellipse([cx - 58, int(h * 0.24), cx + 58, int(h * 0.50)], fill=(38, 25, 16))
    d.polygon([
        (cx - 118, h - 18), (cx - 102, int(h * 0.62)), (cx - 38, int(h * 0.50)),
        (cx + 38, int(h * 0.50)), (cx + 102, int(h * 0.62)), (cx + 118, h - 18),
    ], fill=(38, 25, 16))
    # Subtle pedestal rim
    d.rectangle([18, h - 38, w - 18, h - 18], fill=(64, 42, 26))
    rgb = np.asarray(im, dtype=np.uint8)
    alpha = np.ones((h, w), dtype=np.float32)
    return rgb, alpha


def _extract_artwork_panel(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, bool]:
    """Prepare real artwork RGB and alpha.

    Cleanly masks pure-black outer top spandrels ONLY when the image is genuinely an
    arched panel (e.g., *Madonna in the Church*), leaving dark rectangular paintings untouched.
    Returns (cropped_rgb, alpha_float32, is_arched).
    """
    h, w = rgb.shape[:2]
    max_ch = rgb.max(axis=2)
    is_black = (max_ch < 18).astype(np.uint8)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    top_seeds = [(0, 0), (w - 1, 0), (0, min(h - 1, 10)), (w - 1, min(h - 1, 10))]
    for sx, sy in top_seeds:
        if is_black[sy, sx]:
            cv2.floodFill(is_black, mask, (sx, sy), 2, flags=8)

    bg = (is_black == 2).astype(np.uint8)
    bg_ratio = float(bg.mean())
    bottom_clean = (bg[h - 1, 0] == 0) and (bg[h - 1, w - 1] == 0)
    top_both = (bg[0, 0] == 1) and (bg[0, w - 1] == 1)
    is_arched = bool(top_both and bottom_clean and (0.015 <= bg_ratio <= 0.28))

    if not is_arched:
        return rgb.copy(), np.ones((h, w), dtype=np.float32), False

    fg = (1 - bg).astype(np.uint8)
    k_small = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, k_small)
    fg = cv2.erode(fg, k_small, iterations=1)
    alpha = cv2.GaussianBlur(fg.astype(np.float32), (5, 5), 1.0)
    ys, xs = np.where(fg > 0)
    if ys.size < 16 or xs.size < 16:
        return rgb.copy(), np.ones((h, w), dtype=np.float32), False
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    return rgb[y0:y1, x0:x1].copy(), alpha[y0:y1, x0:x1].copy(), True


def _load_best_artwork(ctx: AnimationContext) -> tuple[np.ndarray, np.ndarray, bool]:
    candidates: list[Path] = []
    if ctx.pool_images:
        candidates.extend(Path(p) for p in ctx.pool_images if p is not None)
    if ctx.main_image is not None:
        candidates.append(Path(ctx.main_image))
    for p in candidates:
        rgb = _load_rgb(p)
        if rgb is not None and rgb.shape[0] >= 16 and rgb.shape[1] >= 16:
            return _extract_artwork_panel(rgb)
    rgb, alpha = _make_classical_silhouette_panel()
    return rgb, alpha, False


# ---------------------------------------------------------------------------
# Procedural Textures: Translucent Amber Parchment & Conservation Linen Cloth
# ---------------------------------------------------------------------------
def _build_parchment_texture(seed: int = 1877) -> np.ndarray:
    rng = np.random.default_rng(seed)
    cloud = np.zeros((H, W), dtype=np.float32)
    for div, amp in ((120, 0.085), (48, 0.055), (16, 0.035), (4, 0.018)):
        sh, sw = max(2, H // div), max(2, W // div)
        n = rng.normal(0.0, 1.0, (sh, sw)).astype(np.float32)
        cloud += cv2.resize(n, (W, H), interpolation=cv2.INTER_CUBIC) * amp

    grain = rng.normal(0.0, 0.022, (H, W)).astype(np.float32)
    yy = np.arange(H, dtype=np.float32)[:, None]
    xx = np.arange(W, dtype=np.float32)[None, :]
    laid = 0.012 * np.sin(yy * (2.0 * math.pi / 6.0)) + 0.008 * np.exp(-((xx % 48.0 - 24.0) ** 2) / 3.0)

    fiber_img = Image.new("L", (W, H), 128)
    fd = ImageDraw.Draw(fiber_img)
    for _ in range(320):
        fx = float(rng.uniform(0, W))
        fy = float(rng.uniform(0, H))
        ang = float(rng.uniform(0, 2 * math.pi))
        length = float(rng.uniform(22, 95))
        bend = float(rng.uniform(-24, 24))
        p0 = (fx, fy)
        p3 = (fx + math.cos(ang) * length, fy + math.sin(ang) * length)
        nx, ny = -math.sin(ang), math.cos(ang)
        p1 = (fx + math.cos(ang) * length * 0.33 + nx * bend, fy + math.sin(ang) * length * 0.33 + ny * bend)
        p2 = (fx + math.cos(ang) * length * 0.66 - nx * bend * 0.6, fy + math.sin(ang) * length * 0.66 - ny * bend * 0.6)
        pts = _cubic_bezier(p0, p1, p2, p3, n=10)
        fd.line(pts, fill=(104 if rng.random() < 0.62 else 154), width=(1 if rng.random() < 0.8 else 2))
    fibers = cv2.GaussianBlur((np.asarray(fiber_img, dtype=np.float32) - 128.0) / 128.0 * 0.055, (3, 3), 0.7)

    specks = np.zeros((H, W), dtype=np.float32)
    for _ in range(160):
        cv2.circle(
            specks,
            (int(rng.integers(0, W)), int(rng.integers(0, H))),
            int(rng.integers(1, 4)),
            float(rng.uniform(-0.08, -0.02)),
            -1,
            cv2.LINE_AA,
        )
    specks = cv2.GaussianBlur(specks, (5, 5), 1.4)
    return np.clip(1.0 + cloud + grain + laid + fibers + specks, 0.74, 1.24).astype(np.float32)


def _make_backlit_screen(tex: np.ndarray, lx: float, ly: float, intensity: float = 1.0, warmth: float = 0.0) -> np.ndarray:
    dx = (_XX - lx) / (W * 0.56)
    dy = (_YY - ly) / (H * 0.64)
    r = np.sqrt(dx * dx + dy * dy)
    g1 = np.exp(-1.15 * (r ** 1.75))
    g2 = np.clip(1.0 - r * 0.74, 0.0, 1.0) ** 1.45

    col = VELVET_DARK[None, None, :] * (1.0 - g2[..., None]) + AMBER_MID[None, None, :] * g2[..., None]
    core_col = AMBER_CORE + np.array([6.0 * warmth, 2.0 * warmth, -6.0 * warmth], dtype=np.float32)
    col = col * (1.0 - g1[..., None] * 0.88) + core_col[None, None, :] * (g1[..., None] * 0.88)

    foot = np.exp(-((_YY - FLOOR_Y) / 170.0) ** 2) * np.exp(-((_XX - lx) / (W * 0.52)) ** 2)
    col += np.array([28, 16, 4], dtype=np.float32)[None, None, :] * (foot[..., None] * 0.45)
    col *= tex[..., None] * intensity
    return np.clip(col, 0.0, 255.0).astype(np.float32)


def _build_conservation_cloth(seed: int = 99) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rad = np.hypot((_XX - W * 0.5) / (W * 0.48), (_YY - H * 0.45) / (H * 0.52))
    spot = np.exp(-1.65 * (rad ** 1.9))[..., None]
    base_edge = np.array([22, 16, 12], dtype=np.float32)[None, None, :]
    base_mid = np.array([66, 46, 26], dtype=np.float32)[None, None, :]
    base_core = np.array([108, 74, 38], dtype=np.float32)[None, None, :]
    col = base_edge * (1.0 - spot) + base_mid * spot + (base_core - base_mid) * (spot ** 2.2)

    wx = 0.5 + 0.5 * np.sin(_XX * (2.0 * math.pi / 4.0))
    wy = 0.5 + 0.5 * np.sin(_YY * (2.0 * math.pi / 4.0))
    weave = 1.0 + 0.048 * (wx * 0.5 + wy * 0.5 - 0.5)
    noise = rng.normal(0.0, 0.018, (H, W)).astype(np.float32)
    mottle = cv2.resize(rng.normal(0.0, 0.055, (H // 24, W // 24)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
    col *= (weave + noise + mottle)[..., None]
    return np.clip(col, 0.0, 255.0).astype(np.float32)


# ---------------------------------------------------------------------------
# Dust Motes
# ---------------------------------------------------------------------------
def _build_dust_motes(count: int = 56, seed: int = 42) -> list[dict]:
    rng = np.random.default_rng(seed)
    return [
        {
            "x0": float(rng.uniform(80, W - 80)),
            "y0": float(rng.uniform(60, H - 60)),
            "vx": float(rng.uniform(6.0, 18.0)) * (1 if rng.random() < 0.7 else -1),
            "vy": float(rng.uniform(-16.0, -5.0)),
            "amp": float(rng.uniform(10.0, 26.0)),
            "freq": float(rng.uniform(0.35, 0.95)),
            "phase": float(rng.uniform(0, 2 * math.pi)),
            "rad": float(rng.uniform(1.3, 3.6)),
            "alpha": float(rng.uniform(0.18, 0.52)),
        }
        for _ in range(count)
    ]


def _overlay_dust_motes(frame: np.ndarray, motes: list[dict], t: float, lx: float, ly: float, gain: float = 1.0) -> None:
    if gain <= 1e-3:
        return
    overlay = np.zeros((H, W), dtype=np.float32)
    for m in motes:
        x = (m["x0"] + m["vx"] * t + math.sin(t * m["freq"] + m["phase"]) * m["amp"]) % W
        y = (m["y0"] + m["vy"] * t) % H
        dist = math.hypot((x - lx) / 680.0, (y - ly) / 500.0)
        lit = math.exp(-0.9 * dist * dist)
        twinkle = 0.72 + 0.28 * math.sin(t * 1.9 + m["phase"] * 2.0)
        val = m["alpha"] * (0.28 + 0.72 * lit) * twinkle * gain
        cv2.circle(overlay, (int(x), int(y)), max(1, int(round(m["rad"]))), val, -1, cv2.LINE_AA)
    glow = cv2.GaussianBlur(overlay, (0, 0), 1.6)
    mote_rgb = np.array([255, 226, 152], dtype=np.float32)[None, None, :]
    frame[:] = np.clip(frame + mote_rgb * glow[..., None] * 0.75, 0.0, 255.0)


# ---------------------------------------------------------------------------
# Supersampled Classical Museum Colonnade
# ---------------------------------------------------------------------------
def _draw_ionic_column(draw: ImageDraw.ImageDraw, cx: float, top_y: float, bot_y: float, w_base: float, s: float) -> None:
    w_top = w_base * 0.84
    base_h, cap_h = 54.0, 56.0
    shaft_top, shaft_bot = top_y + cap_h, bot_y - base_h

    plinth_h = 22.0
    pw = w_base * 1.38
    draw.rectangle([(cx - pw / 2) * s, (bot_y - plinth_h) * s, (cx + pw / 2) * s, bot_y * s], fill=255)
    t1_w = w_base * 1.24
    draw.rounded_rectangle([(cx - t1_w / 2) * s, (bot_y - plinth_h - 13) * s, (cx + t1_w / 2) * s, (bot_y - plinth_h + 2) * s], radius=6 * s, fill=255)
    sc_w = w_base * 1.06
    draw.rectangle([(cx - sc_w / 2) * s, (bot_y - plinth_h - 24) * s, (cx + sc_w / 2) * s, (bot_y - plinth_h - 11) * s], fill=255)
    t2_w = w_base * 1.16
    draw.rounded_rectangle([(cx - t2_w / 2) * s, (bot_y - plinth_h - 33) * s, (cx + t2_w / 2) * s, (bot_y - plinth_h - 22) * s], radius=5 * s, fill=255)

    shaft_pts = []
    steps = 18
    for i in range(steps + 1):
        u = i / steps
        y = shaft_bot - u * (shaft_bot - shaft_top)
        half_w = (w_base * (1 - u) + w_top * u) * 0.5 + math.sin(u * math.pi) * 2.2
        shaft_pts.append(((cx - half_w) * s, y * s))
    for i in range(steps, -1, -1):
        u = i / steps
        y = shaft_bot - u * (shaft_bot - shaft_top)
        half_w = (w_base * (1 - u) + w_top * u) * 0.5 + math.sin(u * math.pi) * 2.2
        shaft_pts.append(((cx + half_w) * s, y * s))
    draw.polygon(shaft_pts, fill=255)

    nw = w_top * 1.12
    draw.rounded_rectangle([(cx - nw / 2) * s, (shaft_top - 7) * s, (cx + nw / 2) * s, (shaft_top + 4) * s], radius=3 * s, fill=255)
    ew = w_top * 1.24
    draw.rectangle([(cx - ew / 2) * s, (top_y + 18) * s, (cx + ew / 2) * s, (shaft_top - 5) * s], fill=255)
    ab_w = w_top * 1.56
    draw.rectangle([(cx - ab_w / 2) * s, top_y * s, (cx + ab_w / 2) * s, (top_y + 18) * s], fill=255)
    draw.rectangle([(cx - ab_w * 0.54) * s, top_y * s, (cx + ab_w * 0.54) * s, (top_y + 8) * s], fill=255)

    vr = 22.0
    for side in (-1, 1):
        vx, vy = cx + side * (w_top * 0.62), top_y + 32.0
        draw.ellipse([(vx - vr) * s, (vy - vr) * s, (vx + vr) * s, (vy + vr) * s], fill=255)
        sp_pts = []
        for k in range(36):
            th = k * 0.34
            rad = (vr - 4.5) * (1.0 - k / 40.0)
            sp_pts.append(((vx + side * math.cos(th) * rad) * s, (vy + math.sin(th) * rad) * s))
        draw.line(sp_pts, fill=0, width=max(2, int(2.6 * s)))

    flute_top, flute_bot = shaft_top + 22.0, shaft_bot - 18.0
    for idx in range(-2, 3):
        fx_top = cx + idx * (w_top * 0.165)
        fx_bot = cx + idx * (w_base * 0.165)
        fw = 4.2 if abs(idx) <= 1 else 2.9
        poly = [
            ((fx_top - fw * 0.45) * s, (flute_top + 4) * s),
            ((fx_top + fw * 0.45) * s, (flute_top + 4) * s),
            ((fx_bot + fw * 0.55) * s, (flute_bot - 4) * s),
            ((fx_bot - fw * 0.55) * s, (flute_bot - 4) * s),
        ]
        draw.polygon(poly, fill=0)
        draw.ellipse([(fx_top - fw * 0.45) * s, flute_top * s, (fx_top + fw * 0.45) * s, (flute_top + 8) * s], fill=0)
        draw.ellipse([(fx_bot - fw * 0.55) * s, (flute_bot - 8) * s, (fx_bot + fw * 0.55) * s, flute_bot * s], fill=0)


def _draw_arch_border(draw: ImageDraw.ImageDraw, cx: float, spring_y: float, r_inner: float, thickness: float, s: float, fill: int = 255) -> None:
    r_outer = r_inner + thickness
    pts = [((cx + math.cos(math.pi + i * math.pi / 64.0) * r_outer) * s, (spring_y + math.sin(math.pi + i * math.pi / 64.0) * r_outer) * s) for i in range(65)]
    pts += [((cx + math.cos(math.pi + i * math.pi / 64.0) * r_inner) * s, (spring_y + math.sin(math.pi + i * math.pi / 64.0) * r_inner) * s) for i in range(64, -1, -1)]
    draw.polygon(pts, fill=fill)


def _build_museum_layers() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    S = 2
    fg = Image.new("L", (W * S, H * S), 0)
    fd = ImageDraw.Draw(fg)
    mid = Image.new("L", (W * S, H * S), 0)
    md = ImageDraw.Draw(mid)

    md.rectangle([0, 682 * S, W * S, FLOOR_Y * S], fill=145)
    for x0, x1 in ((225, 470), (595, 810), (835, 1085), (1110, 1325), (1450, 1695)):
        md.rectangle([(x0 + 8) * S, 706 * S, (x1 - 8) * S, 830 * S], fill=80)
        md.rectangle([(x0 + 18) * S, 716 * S, (x1 - 18) * S, 820 * S], fill=118)
    md.rectangle([0, 678 * S, W * S, 692 * S], fill=215)
    md.rectangle([0, 842 * S, W * S, FLOOR_Y * S], fill=230)

    for bx in (350.0, 1570.0):
        _draw_arch_border(md, bx, 355.0, 118.0, 18.0, S, fill=190)
        md.rectangle([(bx - 136) * S, 355 * S, (bx - 118) * S, 678 * S], fill=150)
        md.rectangle([(bx + 118) * S, 355 * S, (bx + 136) * S, 678 * S], fill=150)
        md.line([(bx * S, 295 * S), ((bx - 42) * S, 355 * S)], fill=180, width=2 * S)
        md.line([(bx * S, 295 * S), ((bx + 42) * S, 355 * S)], fill=180, width=2 * S)
        md.ellipse([(bx - 3.5) * S, 292 * S, (bx + 3.5) * S, 299 * S], fill=240)
        pw, ph = 132.0, 178.0
        px0, py0 = bx - pw / 2, 354.0
        md.rectangle([px0 * S, py0 * S, (px0 + pw) * S, (py0 + ph) * S], fill=215)
        md.rectangle([(px0 + 13) * S, (py0 + 13) * S, (px0 + pw - 13) * S, (py0 + ph - 13) * S], fill=95)
        if bx < 960:
            md.ellipse([(bx - 24) * S, (py0 + 36) * S, (bx + 24) * S, (py0 + 92) * S], fill=155)
            md.polygon([((bx - 44) * S, (py0 + ph - 14) * S), ((bx - 22) * S, (py0 + 92) * S),
                        ((bx + 22) * S, (py0 + 92) * S), ((bx + 44) * S, (py0 + ph - 14) * S)], fill=155)
        else:
            md.rectangle([(px0 + 14) * S, (py0 + 104) * S, (px0 + pw - 14) * S, (py0 + ph - 14) * S], fill=150)
            md.ellipse([(bx - 16) * S, (py0 + 54) * S, (bx + 16) * S, (py0 + 86) * S], fill=55)

    _draw_arch_border(md, 960.0, 445.0, 326.0, 26.0, S, fill=215)
    for k in range(1, 16):
        ang = math.pi + k * (math.pi / 16.0)
        md.line([((960 + math.cos(ang) * 329) * S, (445 + math.sin(ang) * 329) * S),
                 ((960 + math.cos(ang) * 349) * S, (445 + math.sin(ang) * 349) * S)], fill=40, width=3 * S)
    md.rectangle([(960 - 352) * S, 445 * S, (960 - 326) * S, 678 * S], fill=190)
    md.rectangle([(960 + 326) * S, 445 * S, (960 + 352) * S, 678 * S], fill=190)

    fd.rectangle([0, 0, W * S, 64 * S], fill=255)
    fd.rectangle([0, 64 * S, W * S, 86 * S], fill=255)
    for dx in range(110, W - 100, 30):
        fd.rectangle([dx * S, 68 * S, (dx + 12) * S, 82 * S], fill=0)
    fd.rectangle([0, 56 * S, W * S, 60 * S], fill=0)
    fd.rectangle([0, 86 * S, W * S, 102 * S], fill=255)
    fd.rectangle([0, 102 * S, W * S, 106 * S], fill=0)
    fd.rectangle([0, 106 * S, W * S, 114 * S], fill=255)

    for cx in (165.0, 535.0, 1385.0, 1755.0):
        _draw_ionic_column(fd, cx, top_y=114.0, bot_y=FLOOR_Y, w_base=74.0, s=S)

    fd.rectangle([0, FLOOR_Y * S, W * S, H * S], fill=255)
    fd.rectangle([100 * S, (FLOOR_Y + 26) * S, (W - 100) * S, (FLOOR_Y + 28) * S], fill=22)

    curt = Image.new("L", (W * S, H * S), 0)
    cd = ImageDraw.Draw(curt)
    left_pts = _bezier_chain([
        ((-20, -20), (118, -20), (124, -20), (124, -20)),
        ((124, -20), (122, 165), (96, 365), (76, 540)),
        ((76, 540), (68, 608), (104, 795), (126, H + 20)),
        ((126, H + 20), (50, H + 20), (-20, H + 20), (-20, H + 20)),
        ((-20, H + 20), (-20, 520), (-20, 200), (-20, -20)),
    ], n=24)
    cd.polygon(_scale_pts(left_pts, S), fill=255)
    cd.polygon(_scale_pts([(W - x, y) for (x, y) in left_pts], S), fill=255)

    val_l = _bezier_chain([
        ((-20, -20), (220, -20), (410, -20), (410, -20)),
        ((410, -20), (315, 22), (205, 48), (124, 68)),
        ((124, 68), (58, 86), (-20, 128), (-20, 128)),
        ((-20, 128), (-20, 50), (-20, -20), (-20, -20)),
    ], n=18)
    cd.polygon(_scale_pts(val_l, S), fill=255)
    cd.polygon(_scale_pts([(W - x, y) for (x, y) in val_l], S), fill=255)

    for side in (-1, 1):
        tx = 78 if side < 0 else W - 78
        cd.line([(tx * S, 540 * S), (tx * S, 578 * S)], fill=255, width=3 * S)
        cd.ellipse([(tx - 7) * S, 574 * S, (tx + 7) * S, 596 * S], fill=255)
        cd.polygon([((tx - 9) * S, 616 * S), ((tx + 9) * S, 616 * S), ((tx + 5) * S, 592 * S), ((tx - 5) * S, 592 * S)], fill=255)

    return (
        np.asarray(fg.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0,
        np.asarray(mid.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0,
        np.asarray(curt.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0,
    )


# ---------------------------------------------------------------------------
# Adaptive Ornate Cutout Frame (Gothic for Portrait, Classical for Landscape)
# ---------------------------------------------------------------------------
def _gothic_outer_points(cx: float, base_y: float, half_w: float, spring_y: float, apex_y: float, n: int = 24) -> list[tuple[float, float]]:
    pts = [(cx - half_w, base_y), (cx - half_w, spring_y)]
    pts.extend(_cubic_bezier(
        (cx - half_w, spring_y),
        (cx - half_w * 0.96, spring_y - (spring_y - apex_y) * 0.56),
        (cx - half_w * 0.36, apex_y + (spring_y - apex_y) * 0.16),
        (cx, apex_y),
        n=n,
    )[1:])
    pts.extend(_cubic_bezier(
        (cx, apex_y),
        (cx + half_w * 0.36, apex_y + (spring_y - apex_y) * 0.16),
        (cx + half_w * 0.96, spring_y - (spring_y - apex_y) * 0.56),
        (cx + half_w, spring_y),
        n=n,
    )[1:])
    pts.append((cx + half_w, base_y))
    return pts


def _classical_outer_points(cx: float, top_y: float, base_y: float, half_w: float, crest_h: float = 42.0) -> list[tuple[float, float]]:
    return [
        (cx - half_w, base_y),
        (cx - half_w, top_y),
        (cx - half_w * 0.42, top_y),
        (cx, top_y - crest_h),
        (cx + half_w * 0.42, top_y),
        (cx + half_w, top_y),
        (cx + half_w, base_y),
    ]


def _fit_aspect(orig_w: int, orig_h: int, max_w: int, max_h: int) -> tuple[int, int]:
    aspect = orig_w / max(1.0, float(orig_h))
    if max_w / max(1.0, float(max_h)) > aspect:
        ph = max_h
        pw = max(32, int(round(ph * aspect)))
    else:
        pw = max_w
        ph = max(32, int(round(pw / max(0.05, aspect))))
    return pw, ph


def _draw_dashed_path(dd: ImageDraw.ImageDraw, pts_list: list[tuple[float, float]], dash_len=18.0, gap_len=12.0, width=3, closed=True, scale=2) -> None:
    if len(pts_list) < 2:
        return
    seq = list(pts_list)
    if closed:
        seq.append(pts_list[0])
    dense = []
    for i in range(len(seq) - 1):
        x0, y0 = seq[i]
        x1, y1 = seq[i + 1]
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(dist / 2.0))
        for k in range(steps):
            u = k / steps
            dense.append((x0 + (x1 - x0) * u, y0 + (y1 - y0) * u))
    dense.append(seq[-1])
    acc = 0.0
    drawing = True
    cur_pts = [dense[0]]
    for i in range(1, len(dense)):
        acc += math.hypot(dense[i][0] - dense[i - 1][0], dense[i][1] - dense[i - 1][1])
        limit = dash_len if drawing else gap_len
        if drawing:
            cur_pts.append(dense[i])
        if acc >= limit:
            if drawing and len(cur_pts) >= 2:
                dd.line(_scale_pts(cur_pts, scale), fill=255, width=width * scale)
            acc = 0.0
            drawing = not drawing
            cur_pts = [dense[i]] if drawing else []
    if drawing and len(cur_pts) >= 2:
        dd.line(_scale_pts(cur_pts, scale), fill=255, width=width * scale)


def _build_frame_assets(paint_rgb: np.ndarray, paint_alpha: np.ndarray, is_arched: bool) -> dict:
    ph_orig, pw_orig = paint_rgb.shape[:2]
    aspect = pw_orig / max(1.0, float(ph_orig))
    use_gothic = is_arched or aspect <= 0.85

    # Act I Hero framed artwork inside central Altes Museum bay (between x=535 and x=1385)
    p_w1, p_h1 = _fit_aspect(pw_orig, ph_orig, 476 if not use_gothic else 320, 446 if use_gothic else 360)
    cx1, cy1 = 960, 520 if use_gothic else 506
    px1, py1 = cx1 - p_w1 // 2, cy1 - p_h1 // 2
    p1_rgb = cv2.resize(paint_rgb, (p_w1, p_h1), interpolation=cv2.INTER_AREA).astype(np.float32)
    p1_alpha = cv2.resize(paint_alpha, (p_w1, p_h1), interpolation=cv2.INTER_AREA).astype(np.float32)

    S = 4
    frame_img = Image.new("L", (W * S, H * S), 0)
    fd = ImageDraw.Draw(frame_img)

    half_w = p_w1 / 2.0 + 28.0
    base_y = py1 + p_h1 + 26.0
    if use_gothic:
        spring_y = py1 + min(102.0, p_h1 * 0.24)
        apex_y = py1 - 76.0
        outer_pts = _gothic_outer_points(cx1, base_y, half_w, spring_y, apex_y)
        fd.polygon(_scale_pts(outer_pts, S), fill=255)
        fd.rounded_rectangle([(cx1 - half_w - 14) * S, (base_y - 16) * S, (cx1 + half_w + 14) * S, (base_y + 10) * S], radius=4 * S, fill=255)
        fd.rectangle([(cx1 - half_w - 8) * S, (base_y - 26) * S, (cx1 + half_w + 8) * S, (base_y - 14) * S], fill=255)
        for side in (-1, 1):
            px = cx1 + side * (half_w + 1.0)
            fd.rectangle([(px - 10) * S, (spring_y - 12) * S, (px + 10) * S, (base_y - 16) * S], fill=255)
            spire_top = apex_y + 38.0
            fd.polygon([((px - 11) * S, (spring_y - 12) * S), ((px + 11) * S, (spring_y - 12) * S), (px * S, spire_top * S)], fill=255)
            fd.ellipse([(px - 5) * S, (spire_top - 7) * S, (px + 5) * S, (spire_top + 3) * S], fill=255)
        for k in range(1, 6):
            t_seg = k / 6.0
            mt = 1.0 - t_seg
            for side in (-1, 1):
                p0 = (cx1 + side * half_w, spring_y)
                p1 = (cx1 + side * half_w * 0.96, spring_y - (spring_y - apex_y) * 0.56)
                p2 = (cx1 + side * half_w * 0.36, apex_y + (spring_y - apex_y) * 0.16)
                p3 = (cx1, apex_y)
                gx = mt**3 * p0[0] + 3 * mt**2 * t_seg * p1[0] + 3 * mt * t_seg**2 * p2[0] + t_seg**3 * p3[0]
                gy = mt**3 * p0[1] + 3 * mt**2 * t_seg * p1[1] + 3 * mt * t_seg**2 * p2[1] + t_seg**3 * p3[1]
                fd.polygon([(gx * S, (gy + 4) * S), ((gx + side * 14) * S, (gy - 6) * S), ((gx + side * 9) * S, (gy - 15) * S), ((gx - side * 2) * S, (gy - 8) * S)], fill=255)
        fd.rectangle([(cx1 - 4.0) * S, (apex_y - 24) * S, (cx1 + 4.0) * S, (apex_y + 2) * S], fill=255)
        fd.ellipse([(cx1 - 10) * S, (apex_y - 19) * S, (cx1 + 1) * S, (apex_y - 8) * S], fill=255)
        fd.ellipse([(cx1 - 1) * S, (apex_y - 19) * S, (cx1 + 10) * S, (apex_y - 8) * S], fill=255)
        fd.ellipse([(cx1 - 6) * S, (apex_y - 28) * S, (cx1 + 6) * S, (apex_y - 16) * S], fill=255)
        ty = apex_y + 42.0
        for ox, oy in ((0, -7), (-7, 4), (7, 4)):
            fd.ellipse([(cx1 + ox - 5.5) * S, (ty + oy - 5.5) * S, (cx1 + ox + 5.5) * S, (ty + oy + 5.5) * S], fill=0)
    else:
        top_y = py1 - 28.0
        crest_h = 46.0
        outer_pts = _classical_outer_points(cx1, top_y, base_y, half_w, crest_h=crest_h)
        fd.polygon(_scale_pts(outer_pts, S), fill=255)
        fd.rectangle([(cx1 - half_w - 14) * S, (base_y - 16) * S, (cx1 + half_w + 14) * S, (base_y + 8) * S], fill=255)
        fd.rectangle([(cx1 - half_w - 10) * S, (top_y - 8) * S, (cx1 + half_w + 10) * S, (top_y + 10) * S], fill=255)
        # Fluted side pilasters & finial urn
        for side in (-1, 1):
            px = cx1 + side * (half_w + 4.0)
            fd.rectangle([(px - 8) * S, (top_y - 4) * S, (px + 8) * S, (base_y - 14) * S], fill=255)
            fd.ellipse([(px - 6) * S, (top_y - 20) * S, (px + 6) * S, (top_y - 8) * S], fill=255)
            fd.line([(px * S, (top_y + 16) * S), (px * S, (base_y - 24) * S)], fill=0, width=2 * S)
        # Pierced classical rosette in pediment crest
        fd.ellipse([(cx1 - 9) * S, (top_y - crest_h * 0.42 - 9) * S, (cx1 + 9) * S, (top_y - crest_h * 0.42 + 9) * S], fill=0)
        fd.ellipse([(cx1 - 6) * S, (top_y - crest_h - 14) * S, (cx1 + 6) * S, (top_y - crest_h - 2) * S], fill=255)

    inner_im = Image.fromarray(np.clip(p1_alpha * 255.0, 0, 255).astype(np.uint8), mode="L")
    frame_img.paste(0, (px1 * S, py1 * S), inner_im.resize((p_w1 * S, p_h1 * S), Image.Resampling.BILINEAR))
    frame_mask = np.asarray(frame_img.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0
    k_rim = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    frame_rim = np.clip(cv2.dilate(frame_mask, k_rim, iterations=1) - frame_mask, 0.0, 1.0)
    nail_pos = (cx1, py1 + 14)

    ghost_img = Image.new("L", (W * S, H * S), 0)
    gd = ImageDraw.Draw(ghost_img)
    g_hw, g_top, g_bot = p_w1 / 2.0 + 24.0, py1 - 14.0, py1 + p_h1 + 20.0
    gd.rounded_rectangle([(cx1 - g_hw) * S, g_top * S, (cx1 + g_hw) * S, g_bot * S], radius=8 * S, fill=255)
    ghost_mask = np.asarray(ghost_img.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0
    ghost_edge = np.clip(cv2.GaussianBlur(ghost_mask, (0, 0), 3.0) - ghost_mask * 0.85, 0.0, 1.0)

    # Act III Bare Unframed Panel + Haunted Dashed Outline of the LOST Original Frame
    p_w3, p_h3 = _fit_aspect(pw_orig, ph_orig, 660 if not use_gothic else 380, 526 if use_gothic else 460)
    cx3, cy3 = 960, 492
    p3_rgb = cv2.resize(paint_rgb, (p_w3, p_h3), interpolation=cv2.INTER_AREA).astype(np.float32)
    p3_alpha = cv2.resize(paint_alpha, (p_w3, p_h3), interpolation=cv2.INTER_AREA).astype(np.float32)

    gap_side = 68.0
    gap_bot = 62.0
    g3_hw = p_w3 / 2.0 + gap_side
    g3_base = cy3 + p_h3 / 2.0 + gap_bot

    lost_img = Image.new("L", (W * 2, H * 2), 0)
    ld = ImageDraw.Draw(lost_img)
    dash_img = Image.new("L", (W * 2, H * 2), 0)
    dd = ImageDraw.Draw(dash_img)

    if use_gothic:
        g3_spring = cy3 - p_h3 / 2.0 + min(112.0, p_h3 * 0.24)
        g3_apex = cy3 - p_h3 / 2.0 - 118.0
        outline_pts = _gothic_outer_points(cx3, g3_base, g3_hw, g3_spring, g3_apex, n=32)
        inner_pts = _gothic_outer_points(cx3, g3_base - 18.0, g3_hw - 18.0, g3_spring + 4.0, g3_apex + 22.0, n=32)
        _draw_dashed_path(dd, outline_pts, dash_len=20.0, gap_len=12.0, width=3, closed=True)
        _draw_dashed_path(dd, inner_pts, dash_len=9.0, gap_len=11.0, width=1, closed=True)
        _draw_dashed_path(dd, [(cx3 - g3_hw - 20, g3_base + 14), (cx3 + g3_hw + 20, g3_base + 14)], dash_len=14.0, gap_len=10.0, width=2, closed=False)
        for side in (-1, 1):
            px = cx3 + side * (g3_hw + 12.0)
            _draw_dashed_path(dd, [(px - 9, g3_spring + 24), (px - 9, g3_spring - 10), (px, g3_apex + 92), (px + 9, g3_spring - 10), (px + 9, g3_spring + 24)], dash_len=10.0, gap_len=9.0, width=2, closed=False)
        _draw_dashed_path(dd, [(cx3, g3_apex - 34), (cx3, g3_apex)], dash_len=8.0, gap_len=6.0, width=2, closed=False)
        _draw_dashed_path(dd, [(cx3 - 12, g3_apex - 20), (cx3 + 12, g3_apex - 20)], dash_len=8.0, gap_len=6.0, width=2, closed=False)
    else:
        g3_top = cy3 - p_h3 / 2.0 - 66.0
        outline_pts = _classical_outer_points(cx3, g3_top, g3_base, g3_hw, crest_h=58.0)
        inner_pts = _classical_outer_points(cx3, g3_top + 18.0, g3_base - 18.0, g3_hw - 18.0, crest_h=44.0)
        _draw_dashed_path(dd, outline_pts, dash_len=20.0, gap_len=12.0, width=3, closed=True)
        _draw_dashed_path(dd, inner_pts, dash_len=9.0, gap_len=11.0, width=1, closed=True)
        _draw_dashed_path(dd, [(cx3 - g3_hw - 20, g3_base + 14), (cx3 + g3_hw + 20, g3_base + 14)], dash_len=14.0, gap_len=10.0, width=2, closed=False)
        for sx in (-1, 1):
            px = cx3 + sx * (g3_hw + 12.0)
            _draw_dashed_path(dd, [(px, g3_top), (px, g3_base)], dash_len=12.0, gap_len=10.0, width=2, closed=False)

    ld.polygon(_scale_pts(outline_pts, 2), fill=255)
    p3_im = Image.fromarray(np.clip(p3_alpha * 255.0, 0, 255).astype(np.uint8), mode="L").resize((p_w3 * 2, p_h3 * 2), Image.Resampling.BILINEAR)
    lost_img.paste(0, ((cx3 - p_w3 // 2) * 2, (cy3 - p_h3 // 2) * 2), p3_im)
    lost_gap_mask = np.asarray(lost_img.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0

    for sx in (-1, 1):
        x_in = cx3 + sx * (p_w3 / 2.0 + 10)
        x_out = cx3 + sx * (g3_hw - 8)
        ym = cy3 + min(95, p_h3 * 0.25)
        dd.line([(x_in * 2, ym * 2), (x_out * 2, ym * 2)], fill=150, width=2)
        dd.line([(x_in * 2, (ym - 6) * 2), (x_in * 2, (ym + 6) * 2)], fill=170, width=2)
        dd.line([(x_out * 2, (ym - 6) * 2), (x_out * 2, (ym + 6) * 2)], fill=170, width=2)

    lost_dash_mask = np.asarray(dash_img.resize((W, H), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0
    lost_dash_glow = cv2.GaussianBlur(lost_dash_mask, (0, 0), 5.5)

    return {
        "p1_rgb": p1_rgb,
        "p1_alpha": p1_alpha,
        "p1_pos": (px1, py1),
        "p1_size": (p_w1, p_h1),
        "frame_mask": frame_mask,
        "frame_rim": frame_rim,
        "nail_pos": nail_pos,
        "ghost_mask": ghost_mask,
        "ghost_edge": ghost_edge,
        "p3_rgb": p3_rgb,
        "p3_alpha": p3_alpha,
        "p3_center": (cx3, cy3),
        "p3_size": (p_w3, p_h3),
        "lost_gap_mask": lost_gap_mask,
        "lost_dash_mask": lost_dash_mask,
        "lost_dash_glow": lost_dash_glow,
    }


# ---------------------------------------------------------------------------
# 4x Supersampled Articulated Lotte Reiniger Character Silhouettes
# ---------------------------------------------------------------------------
def _draw_articulated_leg(
    draw: ImageDraw.ImageDraw,
    hip: tuple[float, float],
    thigh_ang: float,
    knee_bend: float,
    foot_ang: float,
    thigh_len: float,
    shin_len: float,
    thigh_w: float,
    shin_w: float,
    scale: float,
    S: int,
    boot_style: str = "oxford",
) -> tuple[float, float]:
    kx = hip[0] + math.sin(thigh_ang) * thigh_len * scale
    ky = hip[1] + math.cos(thigh_ang) * thigh_len * scale
    sa = thigh_ang - knee_bend
    ax = kx + math.sin(sa) * shin_len * scale
    ay = ky + math.cos(sa) * shin_len * scale

    tx, ty = math.cos(thigh_ang), -math.sin(thigh_ang)
    sx, sy = math.cos(sa), -math.sin(sa)
    tw0, tw1 = thigh_w * 0.52 * scale, thigh_w * 0.36 * scale
    sw0, sw1 = shin_w * 0.50 * scale, shin_w * 0.30 * scale

    draw.polygon([
        ((hip[0] - tx * tw0) * S, (hip[1] - ty * tw0) * S),
        ((hip[0] + tx * tw0) * S, (hip[1] + ty * tw0) * S),
        ((kx + tx * tw1) * S, (ky + ty * tw1) * S),
        ((kx - tx * tw1) * S, (ky - ty * tw1) * S),
    ], fill=255)
    kr = tw1 * 1.02
    draw.ellipse([(kx - kr) * S, (ky - kr) * S, (kx + kr) * S, (ky + kr) * S], fill=255)

    mid_x = (kx + ax) * 0.5 - sx * (shin_w * 0.14 * scale)
    mid_y = (ky + ay) * 0.5 - sy * (shin_w * 0.14 * scale)
    shin_pts = _bezier_chain([
        ((kx - sx * sw0, ky - sy * sw0), (mid_x - sx * sw0 * 1.15, mid_y - sy * sw0 * 1.15),
         (ax - sx * sw1 * 1.2, ay - sy * sw1 * 1.2), (ax - sx * sw1, ay - sy * sw1)),
        ((ax - sx * sw1, ay - sy * sw1), (ax, ay), (ax + sx * sw1, ay + sy * sw1), (ax + sx * sw1, ay + sy * sw1)),
        ((ax + sx * sw1, ay + sy * sw1), (mid_x + sx * sw0 * 0.85, mid_y + sy * sw0 * 0.85),
         (kx + sx * sw0, ky + sy * sw0), (kx + sx * sw0, ky + sy * sw0)),
        ((kx + sx * sw0, ky + sy * sw0), (kx, ky), (kx - sx * sw0, ky - sy * sw0), (kx - sx * sw0, ky - sy * sw0)),
    ], n=10)
    draw.polygon(_scale_pts(shin_pts, S), fill=255)

    heel_h = 8.0 if boot_style == "boot" else 6.0
    toe_len = 31.0 if boot_style == "boot" else 33.0
    shoe_local = _bezier_chain([
        ((-10, -4), (-11, 6), (-12, 16), (-11, 18)),
        ((-11, 18), (-4, 18), (0, 18), (0, 12)),
        ((0, 12), (4, 13), (8, 17), (12, 18)),
        ((12, 18), (22, 18), (toe_len, 18 - heel_h * 0.3), (toe_len, 12)),
        ((toe_len, 12), (toe_len - 4, 6), (14, 2), (7, -5)),
        ((7, -5), (1, -10), (-6, -8), (-10, -4)),
    ], n=10)
    draw.polygon(_scale_pts(_xform_pts(shoe_local, ax, ay, angle_rad=foot_ang, scale=scale), S), fill=255)
    return (ax, ay + 18.0 * scale)


def _draw_articulated_arm(
    draw: ImageDraw.ImageDraw,
    sh: tuple[float, float],
    upper_ang: float,
    elbow_bend: float,
    upper_len: float,
    fore_len: float,
    arm_w: float,
    scale: float,
    S: int,
    open_hand: bool = False,
) -> tuple[float, float, float]:
    ex = sh[0] + math.sin(upper_ang) * upper_len * scale
    ey = sh[1] + math.cos(upper_ang) * upper_len * scale
    fa = upper_ang + elbow_bend
    wx = ex + math.sin(fa) * fore_len * scale
    wy = ey + math.cos(fa) * fore_len * scale

    def draw_seg(p0, p1, w0, w1, ang):
        px, py = math.cos(ang), -math.sin(ang)
        draw.polygon([
            ((p0[0] - px * w0) * S, (p0[1] - py * w0) * S),
            ((p0[0] + px * w0) * S, (p0[1] + py * w0) * S),
            ((p1[0] + px * w1) * S, (p1[1] + py * w1) * S),
            ((p1[0] - px * w1) * S, (p1[1] - py * w1) * S),
        ], fill=255)

    draw_seg(sh, (ex, ey), arm_w * 0.56 * scale, arm_w * 0.44 * scale, upper_ang)
    er = arm_w * 0.44 * scale
    draw.ellipse([(ex - er) * S, (ey - er) * S, (ex + er) * S, (ey + er) * S], fill=255)
    draw_seg((ex, ey), (wx, wy), arm_w * 0.44 * scale, arm_w * 0.34 * scale, fa)

    px, py = math.cos(fa), -math.sin(fa)
    cw = arm_w * 0.35 * scale
    draw.line([((wx - px * cw) * S, (wy - py * cw) * S), ((wx + px * cw) * S, (wy + py * cw) * S)], fill=0, width=max(1, int(1.6 * S)))

    if open_hand:
        hand_local = [
            (-5, 0), (-7, 8), (-11, 16), (-9, 17), (-5, 11),
            (-3, 22), (0, 22), (0, 12),
            (3, 24), (6, 23), (5, 12),
            (9, 21), (11, 19), (8, 9),
            (13, 12), (14, 9), (6, 2), (4, 0),
        ]
    else:
        hand_local = _bezier_chain([
            ((-5, 0), (-7, 6), (-5, 12), (0, 14)),
            ((0, 14), (6, 15), (9, 10), (7, 4)),
            ((7, 4), (6, 0), (4, -1), (-5, 0)),
        ], n=8)
    draw.polygon(_scale_pts(_xform_pts(hand_local, wx, wy, angle_rad=-fa, scale=scale), S), fill=255)
    return (wx, wy, fa)


def _render_gentleman_visitor(phase: float, head_tilt: float = 0.0, scale: float = 1.0, cane_swing: float = 0.0) -> np.ndarray:
    CW, CH = 340, 420
    S = SS
    im = Image.new("L", (CW * S, CH * S), 0)
    d = ImageDraw.Draw(im)
    cx, hip_y = 162.0, 242.0 - abs(math.sin(phase)) * 6.5 * scale

    ang1, ang2 = math.sin(phase) * 0.42, math.sin(phase + math.pi) * 0.42
    kb1, kb2 = max(0.0, math.sin(phase + 0.65)) * 0.48, max(0.0, math.sin(phase + math.pi + 0.65)) * 0.48
    _draw_articulated_leg(d, (cx - 4, hip_y), ang2, kb2, -ang2 * 0.35, 74, 70, 26, 20, scale, S, "oxford")
    _draw_articulated_leg(d, (cx + 4, hip_y), ang1, kb1, -ang1 * 0.35, 74, 70, 27, 21, scale, S, "oxford")

    tail_flutter = math.sin(phase * 2.0 - 0.5) * 8.0 * scale
    torso_local = _bezier_chain([
        ((-21, -86), (-26, -54), (-22, -24), (-20, 4)),
        ((-20, 4), (-34, 42), (-46 + tail_flutter, 78), (-56 + tail_flutter, 96)),
        ((-56 + tail_flutter, 96), (-36, 94), (-16, 86), (-4, 52)),
        ((-4, 52), (-2, 26), (4, 14), (16, 10)),
        ((16, 10), (26, -4), (28, -32), (25, -58)),
        ((25, -58), (24, -76), (16, -86), (4, -88)),
        ((4, -88), (-6, -90), (-16, -89), (-21, -86)),
    ], n=14)
    d.polygon(_scale_pts(_xform_pts(torso_local, cx, hip_y, angle_rad=0.04, scale=scale), S), fill=255)
    d.line([((cx + 12 * scale) * S, (hip_y - 76 * scale) * S),
            ((cx + 21 * scale) * S, (hip_y - 54 * scale) * S),
            ((cx + 16 * scale) * S, (hip_y - 48 * scale) * S)], fill=0, width=max(1, int(1.8 * S)))
    d.ellipse([(cx + 10 * scale) * S, (hip_y - 18 * scale) * S, (cx + 13.5 * scale) * S, (hip_y - 14.5 * scale) * S], fill=0)

    neck_x, neck_y = cx + 4 * scale, hip_y - 88 * scale
    head_local = _bezier_chain([
        ((-8, 6), (-12, -8), (-15, -22), (-10, -34)),
        ((-10, -34), (-4, -44), (8, -44), (14, -36)),
        ((14, -36), (17, -30), (16, -24), (22, -19)),
        ((22, -19), (24, -15), (20, -13), (17, -13)),
        ((17, -13), (20, -9), (19, -5), (15, -4)),
        ((15, -4), (17, -1), (15, 3), (10, 4)),
        ((10, 4), (4, 6), (4, 10), (-8, 6)),
    ], n=10)
    hat_local = _bezier_chain([
        ((-26, -32), (-14, -31), (16, -30), (28, -34)),
        ((28, -34), (29, -38), (22, -39), (17, -38)),
        ((17, -38), (16, -58), (17, -76), (19, -92)),
        ((19, -92), (8, -95), (-8, -95), (-19, -91)),
        ((-19, -91), (-17, -74), (-16, -56), (-16, -38)),
        ((-16, -38), (-24, -37), (-28, -36), (-26, -32)),
    ], n=10)
    d.polygon(_scale_pts(_xform_pts(head_local, neck_x, neck_y, angle_rad=-head_tilt, scale=scale), S), fill=255)
    d.polygon(_scale_pts(_xform_pts(hat_local, neck_x, neck_y, angle_rad=-head_tilt, scale=scale), S), fill=255)
    d.line(_scale_pts(_xform_pts([(-16, -42), (17, -42)], neck_x, neck_y, angle_rad=-head_tilt, scale=scale), S), fill=0, width=max(2, int(2.2 * S)))

    sh = (cx + 2 * scale, hip_y - 72 * scale)
    wx, wy, _ = _draw_articulated_arm(d, sh, math.sin(phase + math.pi) * 0.28 + 0.16, -0.45, 42, 40, 17, scale, S)
    cane_ang = 0.28 + cane_swing + math.sin(phase + math.pi) * 0.12
    cane_len = 152.0 * scale
    d.line([(wx * S, wy * S), ((wx + math.sin(cane_ang) * cane_len) * S, (wy + math.cos(cane_ang) * cane_len) * S)], fill=255, width=max(4, int(4.6 * S)))
    crook = _bezier_chain([((wx, wy), (wx - 2, wy - 16), (wx - 16, wy - 20), (wx - 19, wy - 8))], closed=False, n=10)
    d.line(_scale_pts(crook, S), fill=255, width=max(4, int(4.8 * S)))
    return np.asarray(im.resize((CW, CH), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0


def _render_cloaked_figure(t: float, scale: float = 1.0, reach: float = 0.5) -> np.ndarray:
    CW, CH = 440, 480
    S = SS
    im = Image.new("L", (CW * S, CH * S), 0)
    d = ImageDraw.Draw(im)
    cx, hip_y = 225.0, 265.0
    w1, w2, w3 = math.sin(t * 7.2) * 14.0 * scale, math.sin(t * 6.4 + 1.2) * 18.0 * scale, math.sin(t * 8.1 + 2.5) * 11.0 * scale

    cape_local = _bezier_chain([
        ((-12, -108), (-34, -92), (-68, -42), (-96 + w1, 24)),
        ((-96 + w1, 24), (-118 + w2, 84), (-148 + w2, 134), (-162 + w3, 178)),
        ((-162 + w3, 178), (-124 + w1, 166), (-98, 174), (-78 + w2 * 0.5, 192)),
        ((-78 + w2 * 0.5, 192), (-52, 176), (-26, 184), (6, 192)),
        ((6, 192), (32, 184), (58, 176), (72, 188)),
        ((72, 188), (64, 120), (48, 42), (36, -34)),
        ((36, -34), (34, -68), (28, -94), (18, -108)),
        ((18, -108), (4, -100), (-4, -102), (-12, -108)),
    ], n=16)
    d.polygon(_scale_pts(_xform_pts(cape_local, cx, hip_y, scale=scale), S), fill=255)

    hx, hy = cx + 8 * scale, hip_y - 108 * scale
    head_local = _bezier_chain([
        ((-12, 8), (-16, -12), (-14, -30), (-4, -40)),
        ((-4, -40), (8, -42), (18, -32), (20, -20)),
        ((20, -20), (27, -14), (21, -8), (16, -6)),
        ((16, -6), (17, 2), (10, 10), (-12, 8)),
    ], n=10)
    hat_local = _bezier_chain([
        ((-54, -22), (-24, -28), (24, -30), (62, -22)),
        ((62, -22), (42, -36), (26, -38), (22, -40)),
        ((22, -40), (19, -62), (14, -76), (2, -74)),
        ((2, -74), (-14, -78), (-20, -64), (-22, -40)),
        ((-22, -40), (-36, -38), (-48, -32), (-54, -22)),
    ], n=12)
    d.polygon(_scale_pts(_xform_pts(head_local, hx, hy, angle_rad=0.06, scale=scale), S), fill=255)
    d.polygon(_scale_pts(_xform_pts(hat_local, hx, hy, angle_rad=-0.10, scale=scale), S), fill=255)

    _draw_articulated_arm(d, (cx + 22 * scale, hip_y - 78 * scale), 1.65 + reach * 0.48, -0.35 + reach * 0.25, 54, 52, 22, scale, S, open_hand=True)
    return np.asarray(im.resize((CW, CH), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0


def _render_guard(phase: float, head_tilt: float = 0.0, arm_raise: float = 0.0, flip_x: bool = False, scale: float = 1.0) -> np.ndarray:
    CW, CH = 360, 420
    S = SS
    im = Image.new("L", (CW * S, CH * S), 0)
    d = ImageDraw.Draw(im)
    cx, hip_y = 166.0, 240.0 - abs(math.sin(phase)) * 5.5 * scale

    ang1, ang2 = math.sin(phase) * 0.46, math.sin(phase + math.pi) * 0.46
    kb1, kb2 = max(0.0, math.sin(phase + 0.65)) * 0.52, max(0.0, math.sin(phase + math.pi + 0.65)) * 0.52
    _draw_articulated_leg(d, (cx - 4, hip_y), ang2, kb2, -ang2 * 0.3, 75, 71, 27, 22, scale, S, "boot")
    _draw_articulated_leg(d, (cx + 4, hip_y), ang1, kb1, -ang1 * 0.3, 75, 71, 28, 22, scale, S, "boot")

    skirt_flare = math.sin(phase * 2.0) * 6.0 * scale
    tunic_local = _bezier_chain([
        ((-23, -90), (-26, -54), (-22, -22), (-21, 0)),
        ((-21, 0), (-32, 34), (-38 - skirt_flare, 64), (-40 - skirt_flare, 82)),
        ((-40 - skirt_flare, 82), (-14, 84), (16, 84), (36 + skirt_flare * 0.5, 80)),
        ((36 + skirt_flare * 0.5, 80), (32, 46), (26, 20), (22, 0)),
        ((22, 0), (28, -28), (30, -56), (24, -84)),
        ((24, -84), (20, -94), (10, -96), (-10, -96)),
        ((-10, -96), (-18, -95), (-22, -92), (-23, -90)),
    ], n=12)
    d.polygon(_scale_pts(_xform_pts(tunic_local, cx, hip_y, scale=scale), S), fill=255)
    d.rounded_rectangle([(cx - 32 * scale) * S, (hip_y - 92 * scale) * S, (cx + 12 * scale) * S, (hip_y - 78 * scale) * S], radius=6 * S, fill=255)
    d.line([((cx - 21 * scale) * S, (hip_y - 4 * scale) * S), ((cx + 22 * scale) * S, (hip_y - 4 * scale) * S)], fill=0, width=max(2, int(2.6 * S)))
    for by in (-64, -46, -28, 16, 36):
        d.ellipse([(cx + 13 * scale) * S, (hip_y + by * scale) * S, (cx + 17.5 * scale) * S, (hip_y + (by + 4.5) * scale) * S], fill=0)

    nx, ny = cx + 4 * scale, hip_y - 94 * scale
    head_local = _bezier_chain([
        ((-10, 6), (-14, -10), (-14, -24), (-10, -34)),
        ((-10, -34), (-2, -42), (10, -40), (16, -30)),
        ((16, -30), (18, -24), (23, -18), (22, -13)),
        ((22, -13), (18, -11), (18, -6), (14, -4)),
        ((14, -4), (16, 2), (12, 6), (4, 8)),
        ((4, 8), (-4, 8), (-8, 8), (-10, 6)),
    ], n=10)
    cap_local = _bezier_chain([
        ((-18, -31), (-6, -31), (10, -30), (20, -28)),
        ((20, -28), (34, -26), (38, -22), (34, -20)),
        ((34, -20), (26, -22), (20, -24), (18, -26)),
        ((18, -26), (22, -40), (24, -50), (16, -54)),
        ((16, -54), (2, -56), (-16, -52), (-22, -46)),
        ((-22, -46), (-20, -38), (-19, -34), (-18, -31)),
    ], n=10)
    d.polygon(_scale_pts(_xform_pts(head_local, nx, ny, angle_rad=-head_tilt, scale=scale), S), fill=255)
    d.polygon(_scale_pts(_xform_pts(cap_local, nx, ny, angle_rad=-head_tilt, scale=scale), S), fill=255)
    d.line(_scale_pts(_xform_pts([(-17, -34), (18, -32)], nx, ny, angle_rad=-head_tilt, scale=scale), S), fill=0, width=max(2, int(2.2 * S)))

    walk_swing = math.sin(phase + math.pi) * 0.34
    _draw_articulated_arm(
        d, (cx + 4 * scale, hip_y - 74 * scale),
        walk_swing * (1.0 - arm_raise) + 2.38 * arm_raise,
        (-0.28) * (1.0 - arm_raise) + (-0.36) * arm_raise,
        44, 44, 18, scale, S, open_hand=(arm_raise > 0.35),
    )
    arr = np.asarray(im.resize((CW, CH), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0
    return arr[:, ::-1].copy() if flip_x else arr


def _place_silhouette_with_shadow(
    frame: np.ndarray,
    sil: np.ndarray,
    cx: float,
    foot_y: float,
    lx: float,
    ly: float,
    wall_shadow_strength: float = 0.34,
    shadow_scale_boost: float = 1.0,
    extra_blur: float = 10.0,
    draw_figure: bool = True,
) -> None:
    sh, sw = sil.shape[:2]
    x0 = int(round(cx - sw * 0.5))
    y0 = int(round(foot_y - sh * 0.958))

    if wall_shadow_strength > 1e-3:
        dx_lamp = (cx - lx) / 900.0
        shift_x = dx_lamp * 210.0 * shadow_scale_boost
        skew_top = dx_lamp * 140.0 * shadow_scale_boost
        wall_h = sh * (1.18 + 0.35 * shadow_scale_boost)
        wall_w = sw * (1.06 + 0.16 * shadow_scale_boost)
        src_pts = np.float32([[0, 0], [sw, 0], [sw, sh], [0, sh]])
        dst_pts = np.float32([
            [cx - wall_w * 0.5 + shift_x + skew_top, foot_y - wall_h],
            [cx + wall_w * 0.5 + shift_x + skew_top, foot_y - wall_h],
            [cx + wall_w * 0.52 + shift_x * 0.25, foot_y + 18],
            [cx - wall_w * 0.52 + shift_x * 0.25, foot_y + 18],
        ])
        M = cv2.getPerspectiveTransform(src_pts, dst_pts)
        warped = cv2.warpPerspective(sil, M, (W, H), flags=cv2.INTER_LINEAR, borderValue=0.0)
        _blend_shadow(frame, cv2.GaussianBlur(warped, (0, 0), extra_blur), wall_shadow_strength, tint=(24, 14, 7))

    f_ov = np.zeros((H, W), dtype=np.float32)
    cv2.ellipse(f_ov, (int(cx), int(foot_y + 4)), (int(sw * 0.26), 10), 0, 0, 360, 0.55, -1, cv2.LINE_AA)
    _blend_shadow(frame, cv2.GaussianBlur(f_ov, (0, 0), 7.0), 0.58, tint=(14, 8, 4))
    if draw_figure:
        _blend_alpha(frame, SILHOUETTE_RGB, sil, x0, y0)


# ---------------------------------------------------------------------------
# Massive Paneled Dark Museum Doors (3D perspective swing shut)
# ---------------------------------------------------------------------------
def _build_museum_door_leaf(is_right: bool = False, seed: int = 77) -> np.ndarray:
    dw, dh = W // 2, H
    img = np.zeros((dh, dw, 3), dtype=np.float32)
    rng = np.random.default_rng(seed + (11 if is_right else 0))
    yy, xx = np.mgrid[0:dh, 0:dw].astype(np.float32)
    grain = np.sin(xx * 0.42 + np.sin(yy * 0.015) * 4.5) * 3.5 + rng.normal(0, 1.5, (dh, dw)).astype(np.float32)
    img[:] = np.array([34, 23, 15], dtype=np.float32)[None, None, :] + grain[..., None] * np.array([1.0, 0.72, 0.48], dtype=np.float32)[None, None, :]

    for (x0, y0, x1, y1) in ((96, 118, dw - 102, 340), (96, 392, dw - 102, 742), (96, 792, dw - 102, 992)):
        if is_right:
            x0, x1 = dw - x1, dw - x0
        img[y0:y1, x0:x1] *= 0.62
        cv2.rectangle(img, (x0, y0), (x1, y1), (78, 52, 28), 5)
        cv2.rectangle(img, (x0 + 18, y0 + 18), (x1 - 18, y1 - 18), (18, 12, 8), 3)
        cv2.rectangle(img, (x0 + 26, y0 + 26), (x1 - 26, y1 - 26), (62, 42, 22), 2)
        img[y0 + 26:y1 - 26, x0 + 26:x1 - 26] += np.array([9, 6, 3], dtype=np.float32)

    edge_x = 0 if is_right else dw - 1
    for dx in range(18):
        col_x = edge_x + dx if is_right else edge_x - dx
        glow = math.exp(-dx / 6.0) * 52.0
        img[:, col_x] += np.array([glow, glow * 0.66, glow * 0.28], dtype=np.float32)

    hx = 62 if is_right else dw - 62
    hy = 568
    cv2.rectangle(img, (hx - 14, hy - 58), (hx + 14, hy + 58), (14, 9, 6), -1)
    cv2.rectangle(img, (hx - 14, hy - 58), (hx + 14, hy + 58), (128, 86, 40), 2)
    cv2.circle(img, (hx, hy + 4), 22, (16, 10, 6), -1, cv2.LINE_AA)
    cv2.circle(img, (hx, hy + 4), 22, (168, 118, 52), 4, cv2.LINE_AA)
    return np.clip(img, 0, 255).astype(np.float32)


def _composite_closing_doors(frame: np.ndarray, door_l: np.ndarray, door_r: np.ndarray, door_alpha: np.ndarray, close_u: float) -> None:
    if close_u <= 1e-4:
        return
    dw, dh = W // 2, H
    if close_u < 0.88:
        ang = (1.0 - _ease_in_cubic(close_u / 0.88)) * (math.pi * 0.495)
    else:
        b = (close_u - 0.88) / 0.12
        ang = abs(math.sin(b * math.pi)) * (1.0 - b) * 0.045

    cos_a, sin_a = max(0.0, math.cos(ang)), math.sin(ang)
    persp_pad = sin_a * 210.0
    frame[:] *= (0.42 + 0.58 * max(0.0, 1.0 - (1.0 - sin_a) ** 1.2))
    src = np.float32([[0, 0], [dw, 0], [dw, dh], [0, dh]])

    x_in_l = dw * cos_a
    if x_in_l > 2:
        Ml = cv2.getPerspectiveTransform(src, np.float32([[0, 0], [x_in_l, -persp_pad], [x_in_l, dh + persp_pad], [0, dh]]))
        _blend_alpha(frame, cv2.warpPerspective(door_l, Ml, (W, H), flags=cv2.INTER_LINEAR, borderValue=0),
                     cv2.warpPerspective(door_alpha, Ml, (W, H), flags=cv2.INTER_NEAREST, borderValue=0))
    x_in_r = W - dw * cos_a
    if W - x_in_r > 2:
        Mr = cv2.getPerspectiveTransform(src, np.float32([[x_in_r, -persp_pad], [W, 0], [W, dh], [x_in_r, dh + persp_pad]]))
        _blend_alpha(frame, cv2.warpPerspective(door_r, Mr, (W, H), flags=cv2.INTER_LINEAR, borderValue=0),
                     cv2.warpPerspective(door_alpha, Mr, (W, H), flags=cv2.INTER_NEAREST, borderValue=0))

    if close_u > 0.72:
        seam_w = max(2, int(round((1.0 - cos_a) * 65)))
        seam_a = math.sin(min(1.0, (close_u - 0.72) / 0.28) * math.pi * 0.5) * (0.85 if close_u < 0.96 else 0.35)
        sx0, sx1 = W // 2 - seam_w // 2, W // 2 + seam_w // 2 + 1
        if sx1 > sx0 and cos_a < 0.999:
            slit = np.zeros((H, W), dtype=np.float32)
            slit[:, sx0:sx1] = seam_a
            frame[:] = np.clip(frame + np.array([255, 204, 112], dtype=np.float32)[None, None, :] * cv2.GaussianBlur(slit, (0, 0), 3.0)[..., None], 0, 255)


# ---------------------------------------------------------------------------
# Act II: Iron-Gall Ink Calendar Ledger Squares + Golden Sunbeams
# ---------------------------------------------------------------------------
def _build_calendar_squares(count: int = 12, seed: int = 121877) -> list[tuple[np.ndarray, np.ndarray, float]]:
    rng = np.random.default_rng(seed)
    size, pad = 166, 24
    cw = size + pad * 2
    f_num = _font("med", 74)
    f_top = _font("ital", 17)
    squares = []
    for day in range(1, max(1, count) + 1):
        im = Image.new("RGBA", (cw, cw), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        x0, y0, x1, y1 = pad, pad, pad + size, pad + size
        d.rectangle([x0, y0, x1, y1], fill=(241, 214, 158, 240))
        d.rectangle([x0, y0, x1, y1], outline=(42, 28, 18, 255), width=4)
        d.rectangle([x0 + 8, y0 + 8, x1 - 8, y1 - 8], outline=(62, 42, 26, 205), width=2)
        d.line([(x0 + 8, y0 + 36), (x1 - 8, y0 + 36)], fill=(62, 42, 26, 190), width=2)
        for bx in (x0 + 36, x1 - 36):
            d.ellipse([bx - 4, y0 + 18, bx + 4, y0 + 26], fill=(42, 28, 18, 210))
        lw = d.textlength("DAY", font=f_top)
        d.text(((cw - lw) / 2.0, y0 + 11), "DAY", font=f_top, fill=(72, 48, 30, 190))
        txt = str(day)
        tw = d.textlength(txt, font=f_num)
        d.text(((cw - tw) / 2.0, y0 + 52), txt, font=f_num, fill=(38, 24, 15, 255))
        arr = np.asarray(im, dtype=np.float32)
        rgb = np.clip(arr[..., :3] + rng.normal(0.0, 3.2, (cw, cw, 1)).astype(np.float32), 0, 255)
        squares.append((rgb, arr[..., 3] / 255.0, float(rng.uniform(-1.3, 1.3))))
    return squares


def _overlay_sunbeams(frame: np.ndarray, u_norm: float, strength: float) -> None:
    if strength <= 1e-3:
        return
    frame[:] *= (1.0 - 0.18 * strength)
    phase = (u_norm - 0.51) * 23.0
    beams = np.zeros((H, W), dtype=np.float32)
    for k in range(3):
        center_x = ((phase * 920.0 + k * 740.0) % (W + 1000)) - 500.0
        dist = (_XX - center_x - _YY * 0.44) / 130.0
        beams += np.exp(-dist * dist) * (0.45 + 0.55 * (1.0 - _YY / H))
    beams = np.clip(beams * strength * 0.54, 0.0, 0.68)
    frame[:] = np.clip(frame + np.array([255, 220, 134], dtype=np.float32)[None, None, :] * beams[..., None], 0.0, 255.0)


def _place_patch(patch: np.ndarray, cx: int, cy: int) -> np.ndarray:
    canvas = np.zeros((H, W), dtype=np.float32)
    ph, pw = patch.shape[:2]
    x, y = int(round(cx - pw / 2.0)), int(round(cy - ph / 2.0))
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + pw), min(H, y + ph)
    if x1 > x0 and y1 > y0:
        canvas[y0:y1, x0:x1] = patch[y0 - y:y1 - y, x0 - x:x1 - x]
    return canvas


def _render_calendar_overlay(
    frame: np.ndarray,
    squares: list[tuple[np.ndarray, np.ndarray, float]],
    u_norm: float,
    alpha_all: float,
    header_label: str,
) -> None:
    if alpha_all <= 1e-3 or not squares:
        return
    n = len(squares)
    cols = min(6, n)
    rows = max(1, (n + cols - 1) // cols)
    size, gap_x, gap_y = 166, 32, 42
    total_w = cols * size + (cols - 1) * gap_x
    total_h = rows * size + (rows - 1) * gap_y
    ox = (W - total_w) // 2
    oy = (H - total_h) // 2 + 24

    if header_label:
        hdr_a = _ss01(u_norm, 0.509, 0.533) * alpha_all
        if hdr_a > 1e-3:
            _draw_caption(frame, header_label, W * 0.5, 208.0, 46, (38, 24, 14), hdr_a, italic=True, shadow_col=(244, 212, 148, 170))

    u_start = 0.514
    u_step = (0.630 - u_start) / max(1, n)
    for idx, (rgb, a_src, rot_deg) in enumerate(squares):
        u_stamp = u_start + idx * u_step
        if u_norm < u_stamp:
            continue
        du = (u_norm - u_stamp) / max(0.004, min(0.012, u_step))
        pop_u = min(1.0, du)
        sc = 1.28 - 0.28 * _ease_out_cubic(pop_u)
        if pop_u > 0.72:
            sc += math.sin(((pop_u - 0.72) / 0.28) * math.pi) * (-0.025)
        local_a = _ss01(du, 0.0, 0.45) * alpha_all
        row, col = divmod(idx, cols)
        cx = ox + col * (size + gap_x) + size // 2
        cy = oy + row * (size + gap_y) + size // 2
        sh, sw = a_src.shape[:2]
        M = cv2.getRotationMatrix2D((sw / 2.0, sh / 2.0), rot_deg, sc)
        w_rgb = cv2.warpAffine(rgb, M, (sw, sh), flags=cv2.INTER_LINEAR, borderValue=(241, 214, 158))
        w_a = cv2.warpAffine(a_src, M, (sw, sh), flags=cv2.INTER_LINEAR, borderValue=0.0)
        if du < 1.5:
            bleed = cv2.GaussianBlur(w_a, (0, 0), 8.0) * (1.0 - du / 1.5) * 0.45 * alpha_all
            _blend_shadow(frame, _place_patch(bleed, cx, cy), 0.72, tint=(38, 22, 12))
        sh_a = cv2.GaussianBlur(w_a, (0, 0), 5.0) * 0.42 * local_a
        _blend_shadow(frame, _place_patch(sh_a, cx + 4, cy + 7), 0.85, tint=(24, 14, 8))
        _blend_alpha(frame, w_rgb, w_a * local_a, int(round(cx - sw / 2.0)), int(round(cy - sh / 2.0)))


# ---------------------------------------------------------------------------
# Typography Helper (auto-fit & cleanly wrapped)
# ---------------------------------------------------------------------------
def _draw_caption(
    frame: np.ndarray,
    text: str,
    cx: float,
    y: float,
    size: int,
    color,
    alpha: float,
    *,
    italic: bool = True,
    track: float = 0.0,
    max_w: float = 1280.0,
    shadow_col=None,
) -> None:
    if alpha <= 1e-3 or not text:
        return
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    cur_size = max(16, int(size))
    f = _font("ital" if italic else "reg", cur_size)

    def _measure(s: str, font) -> float:
        if track <= 0.0:
            return d.textlength(s, font=font)
        return sum(d.textlength(ch, font=font) for ch in s) + track * max(0, len(s) - 1)

    while cur_size > 20 and _measure(text, f) > max_w:
        cur_size -= 2
        f = _font("ital" if italic else "reg", cur_size)

    # Wrap cleanly onto up to 2 balanced lines if still slightly wider than max_w
    lines = [text]
    if _measure(text, f) > max_w and " " in text:
        words = text.split()
        best_idx, best_diff = 1, 1e9
        for i in range(1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            diff = abs(_measure(l1, f) - _measure(l2, f))
            if diff < best_diff:
                best_diff, best_idx = diff, i
        lines = [" ".join(words[:best_idx]), " ".join(words[best_idx:])]

    line_h = cur_size * 1.18
    for li, line in enumerate(lines):
        ly = y + li * line_h
        if track > 0.0:
            total = _measure(line, f)
            x = cx - total / 2.0
            for ch in line:
                if shadow_col is not None:
                    d.text((x + 1, ly + 2), ch, font=f, fill=(shadow_col[0], shadow_col[1], shadow_col[2], int(shadow_col[3] * alpha)))
                d.text((x, ly), ch, font=f, fill=(color[0], color[1], color[2], int(255 * alpha)))
                x += d.textlength(ch, font=f) + track
        else:
            x = cx - d.textlength(line, font=f) / 2.0
            if shadow_col is not None:
                d.text((x + 1, ly + 2), line, font=f, fill=(shadow_col[0], shadow_col[1], shadow_col[2], int(shadow_col[3] * alpha)))
            d.text((x, ly), line, font=f, fill=(color[0], color[1], color[2], int(255 * alpha)))

    arr = np.asarray(ov, dtype=np.float32)
    _blend_alpha(frame, arr[..., :3], arr[..., 3] / 255.0)


# ---------------------------------------------------------------------------
# Public Strategy Entry Point
# ---------------------------------------------------------------------------
def render_shadow_play_noir(ctx: AnimationContext) -> Path:
    """Render a Lotte Reiniger backlit amber paper-cut shadow theater clip."""
    duration_s = clamp_duration(ctx.duration_s)
    seed = _stable_seed(ctx.spec)

    # Dynamic copy derived purely from ctx.spec (zero hardcoded story text!)
    opening_header = _truncate_words(ctx.spec.get("subtitle") or ctx.spec.get("title") or "", max_chars=48)
    closing_caption = _truncate_words(ctx.spec.get("title") or "", max_chars=56)
    cal_header, cal_count = _derive_calendar_header(ctx.spec)

    paint_rgb, paint_alpha, is_arched = _load_best_artwork(ctx)
    tex = _build_parchment_texture(seed=seed)
    cloth = _build_conservation_cloth(seed=seed + 99)
    fg_col, mid_col, curt_mask = _build_museum_layers()
    assets = _build_frame_assets(paint_rgb, paint_alpha, is_arched)
    door_l = _build_museum_door_leaf(is_right=False, seed=seed % 1000)
    door_r = _build_museum_door_leaf(is_right=True, seed=seed % 1000)
    door_alpha = np.ones((H, W // 2), dtype=np.float32)
    squares = _build_calendar_squares(count=cal_count, seed=seed + 121)
    motes = _build_dust_motes(count=58, seed=seed + 42)
    vig = _vignette(W, H, strength=0.32, floor=0.58)

    # Precompute static velvet proscenium curtain shading
    c_pleat = 0.65 + 0.35 * np.sin(_XX * 0.145)
    c_rgb = np.array([15, 9, 6], dtype=np.float32) + np.array([18, 11, 6], dtype=np.float32) * c_pleat[..., None]
    c_sh = np.clip(cv2.GaussianBlur(curt_mask, (0, 0), 16.0) - curt_mask, 0.0, 1.0)
    fr_sh_static = cv2.GaussianBlur(assets["frame_mask"], (0, 0), 8.0) * 0.42
    rad_act3 = np.hypot((_XX - assets["p3_center"][0]) / 360.0, (_YY - assets["p3_center"][1]) / 420.0)
    act3_glow_base = np.exp(-1.15 * rad_act3 * rad_act3)[..., None] * np.array([42, 26, 10], dtype=np.float32)[None, None, :]

    def _render_museum(t: float, u: float) -> np.ndarray:
        if 0.22 <= u <= 0.33:
            lx = 680.0 + _ss01(u, 0.225, 0.32) * 580.0
        else:
            lx = 960.0 + math.sin(t * 0.45) * 42.0
        ly = 475.0 + math.sin(t * 0.85) * 14.0
        flicker = 0.985 + 0.015 * math.sin(t * 6.3) + 0.008 * math.sin(t * 14.7)
        frame = _make_backlit_screen(tex, lx, ly, intensity=flicker, warmth=0.25 if 0.225 <= u <= 0.325 else 0.0)

        if u >= 0.502:
            _overlay_sunbeams(frame, u, _ss01(u, 0.502, 0.532))

        _blend_alpha(frame, SILHOUETTE_MID, mid_col * 0.62)

        # Central artwork panel OR pale ghostly un-aged wall rectangle + hanging nail
        if u < 0.278:
            px1, py1 = assets["p1_pos"]
            p1_lit = assets["p1_rgb"] * np.array([1.06, 0.99, 0.88], dtype=np.float32) * (0.94 + 0.06 * flicker)
            _blend_shadow(frame, fr_sh_static, 0.72, tint=(24, 14, 7))
            _blend_alpha(frame, p1_lit, assets["p1_alpha"], px1, py1)
            _blend_alpha(frame, SILHOUETTE_RGB, assets["frame_mask"])
            frame[:] = np.clip(frame + np.array([175, 122, 54], dtype=np.float32)[None, None, :] * assets["frame_rim"][..., None] * 0.42, 0, 255)
        else:
            _blend_alpha(frame, GHOST_PALE, assets["ghost_mask"] * 0.68)
            _blend_shadow(frame, assets["ghost_edge"], 0.30, tint=(64, 38, 18))
            nx, ny = assets["nail_pos"]
            cv2.line(frame, (nx, ny), (nx + 7, ny + 11), (118, 82, 42), 2, cv2.LINE_AA)
            cv2.circle(frame, (nx, ny), 4, (28, 19, 13), -1, cv2.LINE_AA)
            cv2.line(frame, (nx, ny), (nx, ny + 9), (28, 19, 13), 2, cv2.LINE_AA)

        # Dynamic opening header inside upper-center arch
        if opening_header and u < 0.505:
            cap_a = _ss01(u, 0.022, 0.078) * (1.0 - _ss01(u, 0.448, 0.478)) * 0.92
            _draw_caption(
                frame, opening_header, 960.0, 140.0, 42, INK_IRON, cap_a,
                italic=True, track=1.6, max_w=600.0, shadow_col=(242, 206, 138, 125),
            )

        # Act I: Articulated Gentleman Visitor
        if 0.112 <= u <= 0.248:
            if u < 0.165:
                gx = 195.0 + _ease_out_cubic((u - 0.112) / 0.053) * 545.0
                g_phase = (u - 0.112) * 142.0
                g_tilt, c_swing = 0.0, 0.0
            elif u < 0.193:
                gx = 740.0 + (u - 0.165) * 110.0
                g_phase = 0.053 * 142.0
                g_tilt = 0.19 * _ss01(u, 0.165, 0.175) * (1.0 - 0.5 * _ss01(u, 0.186, 0.195))
                c_swing = -0.14 * _ss01(u, 0.165, 0.176)
            else:
                gx = 743.0 + _ease_in_cubic((u - 0.193) / 0.055) * 1290.0
                g_phase = 0.053 * 142.0 + (u - 0.193) * 158.0
                g_tilt = 0.10 * (1.0 - _ss01(u, 0.193, 0.205))
                c_swing = 0.0
            g_sil = _render_gentleman_visitor(g_phase, head_tilt=g_tilt, scale=1.0, cane_swing=c_swing)
            _place_silhouette_with_shadow(frame, g_sil, gx, FLOOR_Y, lx, ly, wall_shadow_strength=0.28, extra_blur=9.5)

        # Act I Climax: Cloaked Figure & Giant Looming Shadow sweeping over the frame
        if 0.225 <= u <= 0.328:
            cu = (u - 0.225) / 0.103
            sh_cx = -160.0 + _ease_in_out_cubic(cu) * 2320.0
            sh_env = math.sin(max(0.0, min(1.0, cu)) * math.pi) ** 0.72
            reach = 0.25 + 0.75 * math.sin(max(0.0, min(1.0, cu)) * math.pi)
            cloaked_sil = _render_cloaked_figure(t, scale=1.05, reach=reach)
            sh_big = cv2.resize(cloaked_sil, (0, 0), fx=2.15, fy=2.25, interpolation=cv2.INTER_LINEAR)
            _place_silhouette_with_shadow(
                frame, sh_big, sh_cx, FLOOR_Y + 95.0, lx - 320.0, ly + 140.0,
                wall_shadow_strength=0.82 * sh_env, shadow_scale_boost=1.45, extra_blur=14.0, draw_figure=False,
            )
            fig_cx = -240.0 + _ease_in_out_cubic(cu) * 2520.0
            _blend_alpha(frame, SILHOUETTE_RGB, cloaked_sil, int(round(fig_cx - cloaked_sil.shape[1] * 0.5)), int(round(FLOOR_Y - 395)))

        # Act II: Two Alarmed Museum Guards flanking the empty wall
        if 0.322 <= u <= 0.483:
            if u < 0.371:
                g1x = 180.0 + _ease_out_cubic((u - 0.322) / 0.049) * 560.0
                g1_phase, g1_tilt, g1_raise = (u - 0.322) * 195.0, 0.0, 0.0
            else:
                g1x, g1_phase = 740.0, 0.32
                g1_tilt = 0.24 * _ss01(u, 0.370, 0.381)
                g1_raise = _ss01(u, 0.371, 0.384) * (0.96 + 0.04 * math.sin(t * 9.0))
            _place_silhouette_with_shadow(frame, _render_guard(g1_phase, g1_tilt, g1_raise, flip_x=False), g1x, FLOOR_Y, lx, ly, 0.31, extra_blur=9.0)

            if u >= 0.331:
                if u < 0.375:
                    g2x = 1785.0 - _ease_out_cubic((u - 0.331) / 0.044) * 605.0
                    g2_phase, g2_tilt, g2_raise = (u - 0.331) * 205.0, 0.0, 0.0
                else:
                    g2x, g2_phase = 1180.0, 0.28
                    g2_tilt = 0.22 * _ss01(u, 0.374, 0.384)
                    g2_raise = _ss01(u, 0.375, 0.388) * 0.88
                _place_silhouette_with_shadow(frame, _render_guard(g2_phase, g2_tilt, g2_raise, flip_x=True), g2x, FLOOR_Y, lx, ly, 0.31, extra_blur=9.0)

        _blend_alpha(frame, SILHOUETTE_RGB, fg_col)
        _overlay_dust_motes(frame, motes, t, lx, ly, gain=1.0)
        _blend_shadow(frame, c_sh, 0.45, tint=(18, 10, 5))
        _blend_alpha(frame, c_rgb, curt_mask)

        # Massive 3D-perspective swinging coffered doors
        if 0.450 <= u <= 0.538:
            if u < 0.5025:
                close_u = min(1.0, (u - 0.450) / 0.048)
                _composite_closing_doors(frame, door_l, door_r, door_alpha, close_u)
                if 0.86 <= close_u <= 1.0:
                    sh_amt = int(round(math.sin((close_u - 0.86) * 45.0) * (1.0 - close_u) * 28.0))
                    if sh_amt != 0:
                        frame = np.roll(frame, sh_amt, axis=0)
            else:
                fade_d = 1.0 - _ss01(u, 0.5025, 0.535)
                if fade_d > 1e-3:
                    d_layer = frame.copy()
                    _composite_closing_doors(d_layer, door_l, door_r, door_alpha, 1.0)
                    frame[:] = frame * (1.0 - fade_d) + d_layer * fade_d

        # Act II iron-gall ink calendar ledger
        if u >= 0.507:
            _render_calendar_overlay(frame, squares, u, 1.0 - _ss01(u, 0.668, 0.698), cal_header)

        return frame

    def _render_act3(t: float, u: float) -> np.ndarray:
        frame = cloth.copy()
        cx3, cy3 = assets["p3_center"]
        pw3, ph3 = assets["p3_size"]
        frame += act3_glow_base * (0.96 + 0.04 * math.sin(t * 1.4))

        outline_in = _ss01(u, 0.682, 0.742)
        out_strength = outline_in * (1.0 - 0.56 * _ss01(u, 0.880, 0.992))
        gap_glow = assets["lost_gap_mask"] * (0.28 * outline_in * (1.0 - 0.42 * _ss01(u, 0.880, 0.992)))
        frame[:] = np.clip(frame + np.array([228, 172, 86], dtype=np.float32)[None, None, :] * gap_glow[..., None], 0, 255)

        dash_rgb = np.array([242, 198, 118], dtype=np.float32)[None, None, :]
        frame[:] = np.clip(frame + dash_rgb * (assets["lost_dash_glow"][..., None] * 0.45 * out_strength), 0, 255)
        frame[:] = np.clip(frame + dash_rgb * (assets["lost_dash_mask"][..., None] * 0.92 * out_strength), 0, 255)

        if u >= 0.765:
            pu = _ease_out_cubic((u - 0.765) / 0.098)
            dy = (1.0 - pu) * 118.0
            sc = 0.95 + 0.05 * pu
            p_a = _ss01(u, 0.765, 0.803)
            cur_w, cur_h = max(4, int(round(pw3 * sc))), max(4, int(round(ph3 * sc)))
            cur_rgb = cv2.resize(assets["p3_rgb"], (cur_w, cur_h), interpolation=cv2.INTER_LINEAR)
            cur_al = cv2.resize(assets["p3_alpha"], (cur_w, cur_h), interpolation=cv2.INTER_LINEAR) * p_a
            px, py = int(round(cx3 - cur_w / 2.0)), int(round(cy3 - cur_h / 2.0 + dy))

            sh_canvas = np.zeros((H, W), dtype=np.float32)
            _blend_alpha_max(sh_canvas, cur_al, px + int(round(12 + (1.0 - pu) * 10)), py + int(round(16 + (1.0 - pu) * 20)))
            _blend_shadow(frame, cv2.GaussianBlur(sh_canvas, (0, 0), 10.0 + (1.0 - pu) * 12.0), 0.72, tint=(10, 7, 4))

            lit_rgb = np.clip(cur_rgb * np.array([1.03, 1.00, 0.94], dtype=np.float32), 0, 255)
            k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            rim = np.clip(cv2.dilate(cur_al, k3) - cur_al, 0, 1) * 0.45
            _blend_alpha(frame, np.array([186, 138, 78], dtype=np.float32), rim, px, py)
            _blend_alpha(frame, lit_rgb, cur_al, px, py)

        _overlay_dust_motes(frame, motes, t, cx3, cy3, gain=0.45)

        if closing_caption:
            _draw_caption(
                frame, closing_caption, W * 0.5, 886.0, 40, (236, 214, 174),
                _ss01(u, 0.870, 0.912), italic=True, track=0.6, max_w=1340.0,
                shadow_col=(14, 9, 5, 190),
            )
        return frame

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        if u < 0.675:
            return _render_museum(t, u)
        if u <= 0.752:
            m_scene = _render_museum(t, u)
            a3_scene = _render_act3(t, u)
            mix = _ss01(u, 0.675, 0.752)
            return m_scene * (1.0 - mix) + a3_scene * mix
        return _render_act3(t, u)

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
    return render_clip(out_ctx, frame_fn, vignette=vig, fade_max_s=0.65, fade_share=0.12)
