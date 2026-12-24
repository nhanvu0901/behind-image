"""Five bespoke 1080p museum-grade animation renderers for the Raking Light visual pipeline.

Styles (cartographic_map runs via upgraded MAP-01):
  1. archival_print   — English antique newspaper/broadside unfold & crimson ink highlight sweep
  2. etching_cutout   — 2.5D copperplate etching cutout stage (optional agy plates + procedural fallback)
  3. gallery_wall     — Bright architectural museum gallery wall with molding, wainscot & dolly glide
  4. ink_to_oil       — Sepia copperplate underdrawing blooming organically into rich oil color
  5. sketchbook_folio — Minimalist open cloth-bound sketchbook with smooth 3D page turns

Locked Raking Light Style Bible:
  Parchment #F3EBD9 | Sepia Ink #3B2F26 | Slate-Teal #AFC6C4 / #6F9796 | Crimson #8C2F23
  Typeface: bundled EB Garamond (style/gae/fonts/)
"""
from __future__ import annotations

import logging
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Callable, Iterable, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bti.engine.vfx import bundled_font_path

logger = logging.getLogger(__name__)

W, H = 1920, 1080
FPS = 30
MIN_DURATION_S = 6.0
MAX_DURATION_S = 35.0

# Locked Raking Light Style Bible palette (RGB)
PAPER = (243, 235, 217)       # #F3EBD9
PAPER_F = np.array(PAPER, dtype=np.float32)
INK = (59, 47, 38)            # #3B2F26
INK_F = np.array(INK, dtype=np.float32)
INK_MID = (104, 90, 76)
INK_LIGHT = (126, 112, 97)
SLATE_LIGHT = (175, 198, 196) # #AFC6C4
SLATE_DARK = (111, 151, 150)  # #6F9796
CRIMSON = (140, 47, 35)       # #8C2F23

# Architectural Gallery Wall palette (bright European museum plaster + warm walnut wainscot)
WALL_BASE = (228, 218, 199)       # warm limestone/Venetian plaster (#E4DAC7)
WALL_PANEL_IN = (219, 208, 187)   # recessed panel interior (#DBD0BB)
WALL_BEVEL_HI = (242, 235, 221)   # upper/left molding highlight
WALL_BEVEL_LO = (182, 169, 148)   # lower/right molding shadow
WAINSCOT_WOOD = (92, 72, 55)      # rich warm timber dado
WAINSCOT_DARK = (66, 51, 38)      # recessed dado panel & baseboard
CORNICE_LIGHT = (238, 231, 216)
CORNICE_MID = (202, 191, 172)

FIXED_STYLE_BLOCK = (
    "19th-century European museum copperplate ink etching with delicate translucent watercolor wash "
    "on warm archival parchment paper (#F3EBD9), sepia brown-black linework (#3B2F26), muted "
    "slate-blue wash (#AFC6C4 / #6F9796), restrained crimson accent (#8C2F23), museum engraving "
    "aesthetic, NO text, NO modern objects, NO cartoon outlines."
)

# Forbidden AI-document stamp patterns stripped from sketchbook_folio captions
_FORBIDDEN_FOLIO_LABELS = re.compile(
    r"\b(?:fig\.?\s*\d+|figure\s+\d+|study\s+plate\s*[ivxlcdm\d]*|plate\s+[ivxlcdm\d]+|folio\s+[ivxlcdm\d]+)\b",
    re.IGNORECASE,
)

SUPPORTED_STYLES = (
    "archival_print",
    "etching_cutout",
    "gallery_wall",
    "ink_to_oil",
    "sketchbook_folio",
)


def clamp_duration(duration_s: float, *, min_duration_s: float = MIN_DURATION_S, max_duration_s: float = MAX_DURATION_S) -> float:
    """Clamp animation duration safely inside [min_duration_s, max_duration_s]."""
    try:
        d = float(duration_s)
    except (TypeError, ValueError):
        d = min_duration_s
    if not math.isfinite(d):
        d = min_duration_s
    lo = max(0.5, float(min_duration_s))
    hi = max(lo, float(max_duration_s))
    return max(lo, min(hi, d))


def _ss01(t: float, a: float, b: float) -> float:
    """Smoothstep eased 0..1 interpolation."""
    if b <= a:
        return 1.0 if t >= b else 0.0
    if t <= a:
        return 0.0
    if t >= b:
        return 1.0
    x = (t - a) / (b - a)
    return x * x * (3.0 - 2.0 * x)


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    key = {"reg": "eb_regular", "regular": "eb_regular", "ital": "eb_italic", "italic": "eb_italic", "med": "eb_medium", "medium": "eb_medium"}.get(kind, "eb_regular")
    return ImageFont.truetype(str(bundled_font_path(key)), max(8, int(size)))


def _clean_text(text: object, fallback: str = "") -> str:
    s = " ".join(str(text or "").split()).strip()
    return s if s else fallback


def _clean_folio_text(text: object) -> str:
    """Strip any accidental 'Fig. 1', 'STUDY PLATE', or 'FOLIO' label tokens from sketchbook text."""
    s = _clean_text(text)
    if not s:
        return ""
    s = _FORBIDDEN_FOLIO_LABELS.sub("", s)
    s = re.sub(r"^[\s—–\-·:.,]+|[\s—–\-·:.,]+$", "", s)
    s = " ".join(s.split())
    return s


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _centered_tracked(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, cx: float, y: float, color, track: float = 0.0) -> None:
    if not text:
        return
    if track <= 0.0:
        w = draw.textlength(text, font=font)
        draw.text((cx - w / 2.0, y), text, font=font, fill=color)
        return
    ws = [draw.textlength(ch, font=font) for ch in text]
    total = sum(ws) + track * max(0, len(text) - 1)
    x = cx - total / 2.0
    for ch, cw in zip(text, ws):
        draw.text((x, y), ch, font=font, fill=color)
        x += cw + track


def _make_paper(w: int, h: int, seed: int = 7, grain_std: float = 2.8) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), PAPER, dtype=np.float32)
    fine = rng.normal(0.0, grain_std, (h, w, 1)).astype(np.float32)
    coarse_h, coarse_w = max(2, h // 10), max(2, w // 10)
    coarse = cv2.resize(
        rng.normal(0.0, grain_std * 1.45, (coarse_h, coarse_w, 1)).astype(np.float32),
        (w, h),
        interpolation=cv2.INTER_LINEAR,
    )
    if coarse.ndim == 2:
        coarse = coarse[..., None]
    return np.clip(base + fine + coarse, 0, 255).astype(np.uint8)


def _vignette(w: int = W, h: int = H, strength: float = 0.24, floor: float = 0.68) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rad = np.hypot((xx - w / 2.0) / (w * 0.65), (yy - h / 2.0) / (h * 0.65))
    return np.clip(1.0 - strength * (rad * rad), floor, 1.0)[..., None].astype(np.float32)


def _load_rgb(path: Path | None) -> np.ndarray | None:
    if path is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        with Image.open(p) as im:
            return np.asarray(im.convert("RGB"), dtype=np.uint8)
    except Exception:
        bgr = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _cover_resize(rgb: np.ndarray, tw: int, th: int, *, focus_x: float = 0.5, focus_y: float = 0.45) -> np.ndarray:
    sh, sw = rgb.shape[:2]
    if sh < 1 or sw < 1:
        return np.full((th, tw, 3), PAPER, dtype=np.uint8)
    scale = max(tw / sw, th / sh)
    nw, nh = max(tw, int(round(sw * scale))), max(th, int(round(sh * scale)))
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC)
    x0 = int(round((nw - tw) * max(0.0, min(1.0, focus_x))))
    y0 = int(round((nh - th) * max(0.0, min(1.0, focus_y))))
    x0 = max(0, min(nw - tw, x0))
    y0 = max(0, min(nh - th, y0))
    return resized[y0:y0 + th, x0:x0 + tw]


def _make_varied_crops(rgb: np.ndarray, count: int) -> list[np.ndarray]:
    """Generate distinct balanced gallery/study crops from a single main artwork."""
    h, w = rgb.shape[:2]
    if count <= 1:
        return [rgb]
    specs = [
        (0.00, 0.00, 0.62, 0.80),   # left-upper composition
        (0.00, 0.00, 1.00, 1.00),   # full work (hero center)
        (0.38, 0.06, 1.00, 0.86),   # right-hand counterpoint
        (0.18, 0.16, 0.82, 0.78),   # intimate center detail
    ]
    if count == 2:
        chosen = [specs[1], specs[3]]
    elif count == 3:
        chosen = [specs[0], specs[1], specs[2]]
    else:
        chosen = specs[:count]
    out = []
    for fx0, fy0, fx1, fy1 in chosen:
        x0, y0 = int(w * fx0), int(h * fy0)
        x1, y1 = max(x0 + 8, int(w * fx1)), max(y0 + 8, int(h * fy1))
        out.append(rgb[y0:y1, x0:x1].copy())
    return out


def _human_title_from_path(path: Path | None, fallback: str) -> str:
    if path is None:
        return fallback
    stem = path.stem
    stem = re.sub(r"[_-]+", " ", stem)
    stem = re.sub(r"\b(?:[0-9a-f]{6,}|\d+|commons|wikimedia|wiki|thumb|thumbnail|resized|scaled|img|photo|raw|crop|copy|final)\b", "", stem, flags=re.IGNORECASE)
    stem = " ".join(stem.split()).strip()
    if not stem or stem.isdigit() or len(stem) < 3:
        return fallback
    words = stem.split()[:5]
    return " ".join(w.capitalize() if not w.isupper() else w for w in words)


def _resolve_artwork_sources(
    spec: dict,
    main_image: Path | None,
    pool_images: list[Path] | None,
    *,
    min_count: int = 1,
    max_count: int = 4,
) -> list[tuple[np.ndarray, str]]:
    """Load distinct RGB images and quiet English labels, padding from main_image crops if needed."""
    items: list[tuple[np.ndarray, str]] = []
    seen: set[str] = set()
    main_rgb = _load_rgb(main_image)
    base_title = _clean_folio_text(spec.get("title")) or "Study"

    for p in list(pool_images or []):
        pp = Path(p)
        key = str(pp.resolve()) if pp.exists() else str(pp)
        if key in seen:
            continue
        rgb = _load_rgb(pp)
        if rgb is not None:
            seen.add(key)
            label = _human_title_from_path(pp, base_title)
            items.append((rgb, label))
            if len(items) >= max_count:
                break

    if main_rgb is not None and not items:
        crops = _make_varied_crops(main_rgb, min_count)
        for idx, crop in enumerate(crops):
            lbl = base_title if idx == 0 else f"{base_title} (Detail)" if len(crops) == 2 else (
                f"Left Detail" if idx == 0 else base_title if idx == 1 else "Right Detail" if idx == 2 else "Center Detail"
            )
            items.append((crop, lbl))
    elif main_rgb is not None and len(items) < min_count:
        extra_crops = _make_varied_crops(main_rgb, min_count)
        main_key = str(Path(main_image).resolve()) if main_image and Path(main_image).exists() else ""
        if main_key not in seen:
            items.insert(len(items) // 2, (main_rgb, base_title))
        idx = 0
        while len(items) < min_count and idx < len(extra_crops):
            crop = extra_crops[idx]
            if crop.shape != main_rgb.shape:
                items.append((crop, "Detail Study"))
            idx += 1

    if not items:
        # Serene parchment procedural canvas fallback so rendering never crashes
        for i in range(max(1, min_count)):
            canvas = _make_paper(960, 720, seed=31 + i * 7, grain_std=3.6).astype(np.float32)
            yy, xx = np.mgrid[0:720, 0:960].astype(np.float32)
            hz = 390.0 + 18.0 * i
            sky = np.clip((hz - yy) / hz, 0.0, 1.0)
            canvas *= (1.0 - 0.08 * sky[..., None])
            sea = (yy >= hz).astype(np.float32)[..., None]
            tint = np.array(SLATE_LIGHT if i % 2 == 0 else SLATE_DARK, dtype=np.float32)[None, None, :]
            canvas = canvas * (1.0 - 0.42 * sea) + tint * (0.42 * sea)
            cv2.line(canvas, (0, int(hz)), (960, int(hz)), tuple(float(c) for c in INK), 2, cv2.LINE_AA)
            items.append((np.clip(canvas, 0, 255).astype(np.uint8), base_title))
    return items[:max_count]


def _make_copperplate_sketch(rgb: np.ndarray, *, seed: int = 19, crosshatch: bool = True, slate_wash: float = 0.0) -> np.ndarray:
    """Convert RGB artwork into sepia copperplate line-art underdrawing on #F3EBD9 parchment."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # Pencil-dodge soft contours (float32 avoids uint8 wrap-around on solid white and mixed-dtype cv2.divide errors)
    gray_f = gray.astype(np.float32)
    inv = 255.0 - gray_f
    blur = cv2.GaussianBlur(inv, (25, 25), 0)
    dodge = np.clip((gray_f * (256.0 / np.maximum(1.0, 256.0 - blur))) / 255.0, 0.0, 1.0)
    dodge = dodge ** 1.65

    # Multi-scale Difference-of-Gaussians fine engraved linework
    g1 = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0.7)
    g2 = cv2.GaussianBlur(gray.astype(np.float32), (11, 11), 2.3)
    edge = np.clip(1.0 - np.maximum(0.0, g2 - g1) * 0.048, 0.0, 1.0)

    tone = gray.astype(np.float32) / 255.0
    ink_strength = np.clip(1.0 - (dodge * 0.70 + tone * 0.30) * edge, 0.0, 1.0)

    # Subtle diagonal copperplate cross-hatching in mid-dark tones (vectorized)
    if crosshatch:
        yy, xx = np.mgrid[0:h, 0:w]
        hatch1 = (((xx + yy) % 9) < 1).astype(np.float32)
        hatch2 = (((xx - yy) % 13) < 1).astype(np.float32)
        shadow_mid = np.clip((0.58 - tone) / 0.35, 0.0, 1.0)
        shadow_deep = np.clip((0.32 - tone) / 0.25, 0.0, 1.0)
        ink_strength = np.clip(ink_strength + hatch1 * shadow_mid * 0.12 + hatch2 * shadow_deep * 0.14, 0.0, 0.94)
    else:
        ink_strength = np.clip((ink_strength ** 0.92) * 1.12, 0.0, 0.92)

    paper = _make_paper(w, h, seed=seed, grain_std=2.8).astype(np.float32)
    if slate_wash > 0.0:
        # Translucent museum watercolor wash tint in midtones
        mid = np.clip(1.0 - np.abs(tone - 0.55) * 1.8, 0.0, 1.0)[..., None]
        slate = np.array(SLATE_LIGHT, dtype=np.float32)[None, None, :]
        paper = paper * (1.0 - slate_wash * mid) + slate * (slate_wash * mid)

    out = paper * (1.0 - ink_strength[..., None]) + INK_F[None, None, :] * ink_strength[..., None]
    return np.clip(out, 0, 255).astype(np.float32)


def _open_ffmpeg(out_path: Path, fps: int = FPS) -> subprocess.Popen:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
        str(out_path),
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def _write_frames(out_path: Path, duration_s: float, frame_fn: Callable[[float, float, int], np.ndarray]) -> Path:
    n_frames = max(2, int(round(duration_s * FPS)))
    proc = _open_ffmpeg(out_path, FPS)
    assert proc.stdin is not None
    try:
        for fi in range(n_frames):
            t = fi / FPS
            u = fi / max(1, n_frames - 1)
            frame = frame_fn(t, u, fi)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {ret}")
    except BaseException:
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()
        raise
    return Path(out_path)


# ---------------------------------------------------------------------------------------------
# Style 1: archival_print (Authentic 19th-century illustrated broadsheet newspaper v2)
# ---------------------------------------------------------------------------------------------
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


def _normalize_head_boxes(
    heads: Sequence[tuple[float, float, float, float]] | None,
) -> list[tuple[float, float, float, float]]:
    if not heads:
        return []
    out: list[tuple[float, float, float, float]] = []
    for h in heads:
        if not isinstance(h, (tuple, list)) or len(h) != 4:
            continue
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in h):
            continue
        x0, y0, x1, y1 = float(h[0]), float(h[1]), float(h[2]), float(h[3])
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            continue
        x0 = max(0.0, min(1.0, x0))
        y0 = max(0.0, min(1.0, y0))
        x1 = max(0.0, min(1.0, x1))
        y1 = max(0.0, min(1.0, y1))
        if x1 > x0 and y1 > y0:
            out.append((x0, y0, x1, y1))
    return out


def _head_safe_cover_resize(
    rgb: np.ndarray,
    tw: int,
    th: int,
    *,
    heads: Sequence[tuple[float, float, float, float]] | None = None,
    focus_x: float = 0.5,
    default_focus_y: float = 0.42,
    portrait_focus_y: float = 0.18,
) -> np.ndarray:
    """Cover-resize RGB image to (tw, th) while keeping annotated heads inside frame with headroom."""
    sh, sw = rgb.shape[:2]
    if sh < 1 or sw < 1 or tw < 1 or th < 1:
        return np.full((max(1, th), max(1, tw), 3), PAPER, dtype=np.uint8)
    scale = max(tw / sw, th / sh)
    nw, nh = max(tw, int(round(sw * scale))), max(th, int(round(sh * scale)))
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC)

    valid_heads = _normalize_head_boxes(heads)
    if valid_heads:
        top_y = min(h[1] for h in valid_heads)
        bot_y = max(h[3] for h in valid_heads)
        pad = max(0.05, 0.25 * max(0.05, bot_y - top_y))
        want_top_px = int(round(max(0.0, top_y - pad) * nh))
        head_top_px = int(round(top_y * nh))
        head_bot_px = int(round(bot_y * nh))
        if head_bot_px - head_top_px <= th:
            # Prefer slight headroom above top_y while keeping every head inside [y0, y0 + th]
            y0 = max(want_top_px, head_bot_px - th)
            y0 = min(y0, head_top_px)
        else:
            y0 = want_top_px
        y0 = max(0, min(nh - th, y0))

        if nw > tw:
            min_x = min(h[0] for h in valid_heads)
            max_x = max(h[2] for h in valid_heads)
            cx_px = 0.5 * (min_x + max_x) * nw
            x0 = int(round(cx_px - tw * 0.5))
            x0 = max(0, min(nw - tw, x0))
        else:
            x0 = 0
    else:
        is_taller = (sh / sw) > (th / tw) * 1.15
        fy = portrait_focus_y if is_taller else default_focus_y
        x0 = int(round((nw - tw) * max(0.0, min(1.0, focus_x))))
        y0 = int(round((nh - th) * max(0.0, min(1.0, fy))))
        x0 = max(0, min(nw - tw, x0))
        y0 = max(0, min(nh - th, y0))

    return resized[y0:y0 + th, x0:x0 + tw]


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


def _render_archival_print(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
) -> Path:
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
    if layout_meta.get("is_portrait_hero"):
        cx_keys = [(0.0, 1240.0), (0.20, 1236.0), (0.42, 1214.0), (0.58, 1204.0), (0.72, 1199.0), (1.0, 1195.0)]
        cy_keys = [(0.0, 880.0),  (0.20, 845.0),  (0.42, 774.0),  (0.58, 752.0),  (0.72, 742.0),  (1.0, 735.0)]
        vw_keys = [(0.0, 3440.0), (0.20, 3180.0), (0.42, 2660.0), (0.58, 2540.0), (0.72, 2490.0), (1.0, 2460.0)]
    else:
        cx_keys = [(0.0, 1240.0), (0.20, 1245.0), (0.42, 1168.0), (0.58, 1112.0), (0.72, 1086.0), (1.0, 1068.0)]
        cy_keys = [(0.0, 880.0),  (0.20, 856.0),  (0.42, 768.0),  (0.58, 738.0),  (0.72, 728.0),  (1.0, 720.0)]
        vw_keys = [(0.0, 3440.0), (0.20, 3060.0), (0.42, 2280.0), (0.58, 2080.0), (0.72, 2036.0), (1.0, 1984.0)]
    ang_keys = [(0.0, -1.90), (0.20, -1.32),  (0.46, -0.55),  (0.72, -0.22),  (1.0, -0.06)]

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
        fade = _ss01(t, 0.0, min(0.42, duration_s * 0.14)) * (1.0 - _ss01(t, duration_s - min(0.42, duration_s * 0.14), duration_s))
        return np.clip(frame * fade, 0.0, 255.0).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Style 2: etching_cutout (Nano Banana 3-Plate 2.5D Museum Etching Engine — ZERO ugly fallback)
# ---------------------------------------------------------------------------------------------
_ETCHING_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_ETCHING_PATH_RE = re.compile(r"([A-Za-z]:\\[^\s\"'<>(),;]+?\.(?:png|jpe?g|webp)|/[^\s\"'<>(),;]+?\.(?:png|jpe?g|webp))", re.IGNORECASE)


def _match_etching_role(path: Path) -> str | None:
    stem = path.stem.lower()
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stem) if tok]
    for role in ("bg", "mid", "fg"):
        if stem == role or stem.startswith(f"{role}_") or stem.startswith(f"{role}-") or role in tokens:
            return role
    if any(k in stem for k in ("backdrop", "horizon", "sky")):
        return "bg"
    if any(k in stem for k in ("foreground", "wave", "swell")):
        return "fg"
    if any(k in stem for k in ("cutout", "subject", "hero")):
        return "mid"
    return None


def _collect_etching_plates(plates_dir: Path, work_dir: Path, stdout_text: str) -> list[Path]:
    """Find generated bg/mid/fg plates across plates_dir, work_dir, and absolute paths printed in stdout."""
    candidates: list[Path] = []
    if plates_dir.is_dir():
        candidates.extend(sorted(p for p in plates_dir.iterdir() if p.is_file()))
    if work_dir.is_dir():
        for p in sorted(work_dir.iterdir()):
            if p.is_file():
                candidates.append(p)
            elif p.is_dir() and p != plates_dir:
                candidates.extend(sorted(c for c in p.iterdir() if c.is_file()))
    for raw in _ETCHING_PATH_RE.findall(stdout_text or ""):
        candidates.append(Path(raw.rstrip(".,;:")))

    chosen: dict[str, Path] = {}
    seen: set[str] = set()
    for cand in candidates:
        if cand.suffix.lower() not in _ETCHING_EXTS:
            continue
        try:
            if not cand.is_file() or cand.stat().st_size <= 4096:
                continue
            key = str(cand.resolve())
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        role = _match_etching_role(cand)
        if role and role not in chosen:
            chosen[role] = cand

    ordered = [chosen[r] for r in ("bg", "mid", "fg") if r in chosen]
    return ordered


def _try_generate_agy_etching_plates(spec: dict, work_dir: Path, *, timeout_s: int = 270) -> list[Path]:
    """Call `agy` to invoke its `image-generator` subagent in parallel for 3 copperplate etching plates."""
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return []
    try:
        from bti.draft.providers.agy import find_agy
        agy_bin = find_agy()
    except Exception:
        return []
    if not agy_bin:
        return []

    plates_dir = work_dir / "plates"
    plates_dir.mkdir(parents=True, exist_ok=True)
    scene_desc = _clean_text(spec.get("scene") or spec.get("title"), "Historical museum scene")
    prompt = (
        f"Invoke your `image-generator` subagent IN PARALLEL to generate 3 separate museum etching image files "
        f"saved directly inside {plates_dir}:\n"
        f"1. `{plates_dir / 'bg.jpg'}` — 16:9 widescreen atmospheric backdrop (sky, horizon, clouds, or architecture only; "
        f"NO main subject, NO people, NO text, NO borders).\n"
        f"2. `{plates_dir / 'mid.jpg'}` — the main historical subject isolated cleanly on a PURE SOLID FLAT WHITE (#FFFFFF) "
        f"background with generous white margin all around (NO sky, NO ground shadow, NO text, NO borders).\n"
        f"3. `{plates_dir / 'fg.jpg'}` — a wide foreground atmospheric/framing element (e.g. ocean swells, mist, foliage, "
        f"or architectural foreground) spanning the lower band on a PURE SOLID FLAT WHITE (#FFFFFF) background "
        f"(NO main subject, NO text, NO borders).\n"
        f"Scene description: {scene_desc}.\n"
        f"Strict style block for ALL 3 plates: {FIXED_STYLE_BLOCK}\n"
        f"After generating all 3 files, print the exact absolute file path of each saved image (bg, mid, fg)."
    )
    stdout_text = ""
    stderr_text = ""
    returncode: int | None = None
    try:
        proc = subprocess.run(
            [
                agy_bin,
                "-p", prompt,
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--add-dir", str(work_dir),
                "--print-timeout", "240s",
            ],
            cwd=str(work_dir),
            timeout=timeout_s,
            capture_output=True,
            text=True,
            check=False,
        )
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
        returncode = proc.returncode
    except Exception as exc:
        logger.warning("etching_cutout agy plate generation failed: %s", exc)
        return []

    found = _collect_etching_plates(plates_dir, work_dir, stdout_text)
    if len(found) < 2:
        logger.warning(
            "etching_cutout found only %d plate(s) (rc=%s). stderr_tail=%r stdout_tail=%r",
            len(found), returncode, stderr_text[-350:], stdout_text[-350:],
        )
        return []
    return found


def _smoothstep_arr(edge0: float, edge1: float, x: np.ndarray | float) -> np.ndarray:
    t = np.clip((np.asarray(x, dtype=np.float32) - edge0) / (edge1 - edge0 + 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _extract_etching_rgba(
    img_bgr: np.ndarray,
    *,
    flood_min_rgb: float = 242.0,
    flood_max_sat: float = 10.0,
    remove_enclosed_pockets: bool = False,
    pocket_max_y_frac: float = 0.72,
    pocket_min_area: int = 30,
    defringe_dist_low: float = 7.0,
    defringe_dist_high: float = 48.0,
    edge_band_px: int = 3,
    soften_alpha_sigma: float = 0.45,
) -> np.ndarray:
    """Extract a museum etching on pure white (#FFFFFF) to straight RGBA float32 [0..1] with de-fringing."""
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
    h, w, _ = rgb.shape
    min_c = rgb.min(axis=2)
    max_c = rgb.max(axis=2)
    sat = max_c - min_c

    passable = ((min_c >= flood_min_rgb) & (sat <= flood_max_sat)).astype(np.uint8)
    _n_cc, labels, _stats, _ = cv2.connectedComponentsWithStats(passable, connectivity=4)
    border_labels = set()
    border_labels.update(np.unique(labels[0, :]).tolist())
    border_labels.update(np.unique(labels[-1, :]).tolist())
    border_labels.update(np.unique(labels[:, 0]).tolist())
    border_labels.update(np.unique(labels[:, -1]).tolist())
    border_labels.discard(0)
    bg_mask = np.isin(labels, list(border_labels)).astype(np.uint8) if border_labels else np.zeros((h, w), dtype=np.uint8)

    if remove_enclosed_pockets:
        pocket_pass = ((min_c >= 244.0) & (sat <= 8.0)).astype(np.uint8)
        pn, plabels, pstats, _ = cv2.connectedComponentsWithStats(pocket_pass, connectivity=4)
        pocket_max_y = int(round(h * pocket_max_y_frac))
        remove_ids = []
        for i in range(1, pn):
            area = pstats[i, cv2.CC_STAT_AREA]
            y_top = pstats[i, cv2.CC_STAT_TOP]
            bh = pstats[i, cv2.CC_STAT_HEIGHT]
            if area < pocket_min_area or (y_top + bh) > pocket_max_y:
                continue
            m = plabels == i
            if float(rgb[m].mean()) >= 248.5 and float(sat[m].mean()) <= 5.0:
                remove_ids.append(i)
        if remove_ids:
            bg_mask = np.maximum(bg_mask, np.isin(plabels, remove_ids).astype(np.uint8))

    dist_white = np.maximum(255.0 - min_c, sat * 2.35)
    k_band = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge_band_px * 2 + 1, edge_band_px * 2 + 1))
    near_bg = cv2.dilate(bg_mask, k_band, iterations=1).astype(bool)

    alpha = np.ones((h, w), dtype=np.float32)
    alpha[bg_mask > 0] = 0.0

    edge_zone = near_bg & (bg_mask == 0)
    edge_alpha = _smoothstep_arr(defringe_dist_low, defringe_dist_high, dist_white)
    k_1px = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    adj_1px = (cv2.dilate(bg_mask, k_1px, iterations=1) > 0) & (bg_mask == 0)
    alpha[edge_zone] = np.where(
        adj_1px[edge_zone],
        np.minimum(edge_alpha[edge_zone], _smoothstep_arr(defringe_dist_low + 4.0, defringe_dist_high + 10.0, dist_white[edge_zone])),
        np.maximum(edge_alpha[edge_zone], 0.35 * (dist_white[edge_zone] > 20.0)),
    )
    alpha[adj_1px & (min_c >= 232.0) & (sat <= 12.0)] = 0.0

    if soften_alpha_sigma > 0:
        alpha_blur = cv2.GaussianBlur(alpha, (0, 0), soften_alpha_sigma)
        alpha = np.where(near_bg, np.minimum(alpha, 0.25 * alpha + 0.75 * alpha_blur), 1.0)
        alpha = np.where(bg_mask > 0, np.where(alpha_blur > 0.08, alpha_blur * 0.4, 0.0), alpha)

    rgb_clean = rgb.copy()
    solid = (alpha >= 0.92).astype(np.float32)
    w_blur = cv2.GaussianBlur(solid, (0, 0), 2.2)
    num_blur = cv2.GaussianBlur(rgb * solid[..., None], (0, 0), 2.2)
    inpaint_rgb = num_blur / np.maximum(w_blur[..., None], 1e-4)

    a_safe = np.maximum(alpha[..., None], 0.16)
    unmixed = np.clip((rgb - (1.0 - a_safe) * 255.0) / a_safe, 0.0, 255.0)

    bleed_mask = ((alpha < 0.98) & near_bg)[..., None]
    edge_weight = np.clip((1.0 - alpha) * 1.65, 0.0, 1.0)[..., None]
    target_edge = 0.55 * unmixed + 0.45 * np.minimum(inpaint_rgb, unmixed + 18.0)
    lum_t = target_edge.mean(axis=2, keepdims=True)
    is_neutral = (target_edge.max(axis=2, keepdims=True) - target_edge.min(axis=2, keepdims=True)) < 22.0
    target_edge = np.clip(target_edge * np.where(is_neutral & (lum_t > 165.0), 0.72, 1.0), 0.0, 255.0)

    mix = np.where(bleed_mask, edge_weight, 0.0)
    rgb_clean = rgb_clean * (1.0 - mix) + target_edge * mix

    bg_fill = alpha < 0.02
    if np.any(bg_fill):
        w_b2 = cv2.GaussianBlur(solid, (0, 0), 4.0)
        n_b2 = cv2.GaussianBlur(rgb_clean * solid[..., None], (0, 0), 4.0)
        fill_col = np.where(w_b2[..., None] > 1e-3, n_b2 / np.maximum(w_b2[..., None], 1e-3), np.array([75.0, 82.0, 86.0], dtype=np.float32))
        rgb_clean[bg_fill] = fill_col[bg_fill]

    return np.dstack([rgb_clean / 255.0, np.clip(alpha, 0.0, 1.0)]).astype(np.float32)


def _build_panoramic_strip(fg_rgba: np.ndarray, *, overlap_px: int = 220, mirror_first: bool = False, repeats: int = 3) -> np.ndarray:
    """Build a wide seamless foreground strip using raised-cosine horizontal crossfade (no mirror symmetry)."""
    base = fg_rgba[:, ::-1, :].copy() if mirror_first else fg_rgba.copy()
    h, tw, _ = base.shape
    ov = max(1, min(overlap_px, max(1, tw // 3)))
    total_w = tw * repeats - ov * (repeats - 1)
    canvas = np.zeros((h, total_w, 4), dtype=np.float32)

    ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, ov, dtype=np.float32))
    ramp_2d = ramp[None, :, None]
    canvas[:, :tw, :] = base
    cur_x = tw - ov
    for _ in range(1, repeats):
        old_sl = canvas[:, cur_x:cur_x + ov, :]
        new_sl = base[:, :ov, :]
        old_a = old_sl[..., 3:4] * (1.0 - ramp_2d)
        new_a = new_sl[..., 3:4] * ramp_2d
        sum_a = np.maximum(old_a + new_a, 1e-5)
        canvas[:, cur_x:cur_x + ov, :3] = (old_sl[..., :3] * old_a + new_sl[..., :3] * new_a) / sum_a
        canvas[:, cur_x:cur_x + ov, 3:4] = old_sl[..., 3:4] * (1.0 - ramp_2d) + new_sl[..., 3:4] * ramp_2d
        canvas[:, cur_x + ov:cur_x + tw, :] = base[:, ov:, :]
        cur_x += tw - ov
    return canvas


def _grade_etching_backdrop(bg_bgr: np.ndarray, out_w: int = 2360, out_h: int = 1328) -> tuple[np.ndarray, np.ndarray]:
    bh, bw = bg_bgr.shape[:2]
    pad_y = min(14, max(0, (bh - 16) // 8))
    pad_x = min(14, max(0, (bw - 16) // 8))
    crop = bg_bgr[pad_y:bh - pad_y or bh, pad_x:bw - pad_x or bw]
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
    cool_tint = np.array([0.84, 0.92, 0.98], dtype=np.float32)
    warm_tint = np.array([1.03, 0.99, 0.93], dtype=np.float32)
    tone_mix = _smoothstep_arr(0.25, 0.85, lum)
    graded = np.clip((rgb * (cool_tint * (1.0 - tone_mix) + warm_tint * tone_mix) - 0.45) * 1.13 + 0.40, 0.0, 1.0)
    yy = np.linspace(0.0, 1.0, graded.shape[0], dtype=np.float32)[:, None, None]
    graded = np.clip(graded * (0.86 + 0.14 * _smoothstep_arr(0.0, 0.38, yy)), 0.0, 1.0)

    # Cover-resize cleanly so aspect ratios of any generated bg plate fill the parallax canvas seamlessly
    sky_placed = _cover_resize(np.clip(graded * 255.0, 0, 255).astype(np.uint8), out_w, out_h, focus_x=0.5, focus_y=0.45).astype(np.float32) / 255.0

    gy, gx = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    gx /= out_w
    gy /= out_h
    glow_core = np.exp(-(((gx - 0.45) / 0.15) ** 2 + ((gy - 0.20) / 0.16) ** 2))
    dx, dy = gx - 0.45, gy - 0.20
    angle = np.arctan2(dy, dx)
    dist = np.sqrt((dx * 1.15) ** 2 + dy * dy)
    fan = np.exp(-((angle - 0.92) / 0.45) ** 2) * (dy > -0.02)
    rays = fan * (0.6 + 0.4 * np.sin((angle - 0.92) * 24.0)) * np.exp(-dist * 2.15) * (1.0 - _smoothstep_arr(0.55, 0.75, gy))
    moon_mask = np.clip(0.80 * glow_core + 0.55 * rays, 0.0, 1.0).astype(np.float32)
    return np.clip(sky_placed, 0.0, 1.0), moon_mask


def _grade_etching_subject(mid_rgba: np.ndarray) -> np.ndarray:
    rgb = mid_rgba[..., :3].copy()
    a = mid_rgba[..., 3:4].copy()
    h, w, _ = rgb.shape
    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
    red_mask = _smoothstep_arr(0.11, 0.28, rgb[..., 0] - np.maximum(rgb[..., 1], rgb[..., 2]))[..., None]

    shadow_tint = np.array([0.74, 0.80, 0.86], dtype=np.float32)
    mid_tint = np.array([0.89, 0.90, 0.90], dtype=np.float32)
    hi_tint = np.array([1.05, 1.02, 0.95], dtype=np.float32)
    low_m = _smoothstep_arr(0.12, 0.50, lum)
    hi_m = _smoothstep_arr(0.52, 0.90, lum)
    tint = (shadow_tint * (1.0 - low_m) + mid_tint * low_m) * (1.0 - hi_m) + hi_tint * hi_m
    graded = np.clip((rgb * tint - 0.42) * 1.12 + 0.37, 0.0, 1.0)

    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :, None]
    upper_lit = (1.0 - _smoothstep_arr(0.10, 0.62, yy)) * (1.0 - 0.35 * _smoothstep_arr(0.55, 1.0, xx))
    graded = np.clip(graded + upper_lit * lum * np.array([0.07, 0.075, 0.08], dtype=np.float32), 0.0, 1.0)
    graded *= (1.0 - 0.28 * _smoothstep_arr(0.68, 1.0, yy))
    mist_col = np.array([0.20, 0.27, 0.31], dtype=np.float32)
    wet_mix = 0.22 * _smoothstep_arr(0.76, 1.0, yy)
    graded = graded * (1.0 - wet_mix) + mist_col * wet_mix

    crimson_boost = np.clip(rgb * np.array([1.14, 0.86, 0.84], dtype=np.float32), 0.0, 1.0)
    graded = graded * (1.0 - red_mask * 0.85) + crimson_boost * (red_mask * 0.85)
    return np.dstack([np.clip(graded, 0.0, 1.0), np.clip(a, 0.0, 1.0)]).astype(np.float32)


def _grade_etching_fg(fg_rgba: np.ndarray, *, is_back: bool = False) -> np.ndarray:
    rgb = fg_rgba[..., :3].copy()
    a = fg_rgba[..., 3:4].copy()
    h = rgb.shape[0]
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]

    if is_back:
        graded = rgb * np.array([0.62, 0.72, 0.79], dtype=np.float32) * 0.81
        haze = np.array([0.44, 0.51, 0.55], dtype=np.float32)
        haze_amt = 0.24 * (1.0 - _smoothstep_arr(0.35, 0.85, yy)) + 0.09
        graded = cv2.GaussianBlur(graded * (1.0 - haze_amt) + haze * haze_amt, (0, 0), 0.90)
        a = a * 0.88
    else:
        hi_m = _smoothstep_arr(0.55, 0.92, lum)
        tint = np.array([0.74, 0.83, 0.89], dtype=np.float32) * (1.0 - hi_m) + np.array([0.96, 0.97, 0.96], dtype=np.float32) * hi_m
        graded = np.clip((rgb * tint - 0.44) * 1.15 + 0.39, 0.0, 1.0)
        graded *= (1.0 - 0.36 * _smoothstep_arr(0.62, 1.0, yy))
        foam_glint = _smoothstep_arr(0.70, 0.95, lum) * (1.0 - _smoothstep_arr(0.45, 0.78, yy))
        graded = np.clip(graded + foam_glint * np.array([0.05, 0.06, 0.065], dtype=np.float32), 0.0, 1.0)
    return np.dstack([np.clip(graded, 0.0, 1.0), np.clip(a, 0.0, 1.0)]).astype(np.float32)


def _make_seamless_mist_texture(w: int = 1280, h: int = 420, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    acc = np.zeros((h, w), dtype=np.float32)
    for freq, amp in ((8, 0.42), (16, 0.28), (32, 0.18), (64, 0.12)):
        small = rng.random((max(2, freq // 2), freq), dtype=np.float32)
        small_wrap = np.hstack([small, small[:, :1]])
        acc += cv2.resize(small_wrap, (w + max(1, int(w / freq)), h), interpolation=cv2.INTER_CUBIC)[:, :w] * amp
    acc = (acc - acc.min()) / max(float(acc.max() - acc.min()), 1e-5)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    env = np.maximum(np.sin(math.pi * yy), 0.0) ** 1.35
    return np.clip(_smoothstep_arr(0.38, 0.85, acc) * env, 0.0, 1.0).astype(np.float32)


def _make_grain_bank(w: int, h: int, n: int = 12, seed: int = 7) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    gh, gw = max(2, h // 2), max(2, w // 2)
    bank = []
    for _ in range(n):
        g = cv2.GaussianBlur(rng.normal(0.0, 1.0, (gh, gw)).astype(np.float32), (0, 0), 0.55)
        bank.append((cv2.resize(g, (w, h), interpolation=cv2.INTER_LINEAR) * 0.011)[..., None].astype(np.float32))
    return bank


def _composite_over(dst_rgb: np.ndarray, src_rgba: np.ndarray) -> None:
    a = src_rgba[..., 3:4]
    dst_rgb[:] = dst_rgb * (1.0 - a) + src_rgba[..., :3] * a


def _composite_subrect(dst_rgb: np.ndarray, src_rgba: np.ndarray, x0: int, y0: int, opacity: float = 1.0) -> None:
    sh, sw, _ = src_rgba.shape
    dh, dw, _ = dst_rgb.shape
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(dw, x0 + sw), min(dh, y0 + sh)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    s = src_rgba[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0]
    a = s[..., 3:4] * opacity
    dst_rgb[dy0:dy1, dx0:dx1] = dst_rgb[dy0:dy1, dx0:dx1] * (1.0 - a) + s[..., :3] * a


def _render_etching_cutout(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None,
    pool_images: list[Path] | None,
    use_real_models: bool,
    plates: list[Path] | None = None,
) -> Path:
    _ = (main_image, pool_images)  # NEVER synthesize fake postcard cutouts from paintings
    td_obj = tempfile.TemporaryDirectory(prefix="bti-etch-")
    try:
        if plates is not None:
            resolved_plates = [Path(p) for p in plates if Path(p).is_file()]
        elif use_real_models:
            resolved_plates = _try_generate_agy_etching_plates(spec, Path(td_obj.name))
        else:
            resolved_plates = []

        if len(resolved_plates) < 2:
            raise RuntimeError("etching_cutout requires at least 2 generated plates")

        bg_bgr = cv2.imread(str(resolved_plates[0]), cv2.IMREAD_COLOR)
        mid_bgr = cv2.imread(str(resolved_plates[1]), cv2.IMREAD_COLOR)
        fg_bgr = cv2.imread(str(resolved_plates[2]), cv2.IMREAD_COLOR) if len(resolved_plates) >= 3 else None
        if bg_bgr is None or mid_bgr is None:
            raise RuntimeError("etching_cutout requires at least 2 generated plates")

        # Layer 1: Sky / atmospheric backdrop
        bg_w, bg_h = 2360, 1328
        sky_plate, moon_mask = _grade_etching_backdrop(bg_bgr, out_w=bg_w, out_h=bg_h)

        # Layer 3: Hero subject isolated on pure #FFFFFF
        mid_rgba_raw = _extract_etching_rgba(
            mid_bgr,
            flood_min_rgb=242.0, flood_max_sat=10.0,
            remove_enclosed_pockets=True, pocket_max_y_frac=0.72, pocket_min_area=30,
            defringe_dist_low=7.0, defringe_dist_high=48.0, edge_band_px=3, soften_alpha_sigma=0.45,
        )
        ys, xs = np.where(mid_rgba_raw[..., 3] > 0.05)
        if ys.size >= 16 and xs.size >= 16:
            pad = 14
            rx0, rx1 = max(0, int(xs.min()) - pad), min(mid_rgba_raw.shape[1], int(xs.max()) + pad)
            ry0, ry1 = max(0, int(ys.min()) - pad), min(mid_rgba_raw.shape[0], int(ys.max()) + pad)
            mid_crop = mid_rgba_raw[ry0:ry1, rx0:rx1]
        else:
            mid_crop = mid_rgba_raw

        mid_graded = _grade_etching_subject(mid_crop)
        hero_base_w = 1140
        hero_scale0 = hero_base_w / max(1, mid_graded.shape[1])
        hero_base_h = max(32, min(860, int(round(mid_graded.shape[0] * hero_scale0))))
        if mid_graded.shape[0] * hero_scale0 > 860:
            hero_scale0 = 860.0 / max(1, mid_graded.shape[0])
            hero_base_w = max(32, int(round(mid_graded.shape[1] * hero_scale0)))
            hero_base_h = 860
        mid_hero = cv2.resize(mid_graded, (hero_base_w, hero_base_h), interpolation=cv2.INTER_LANCZOS4)
        mid_hero[..., 3] = np.clip(mid_hero[..., 3], 0.0, 1.0)

        # Contact shadow ellipse beneath hero subject
        sh_w, sh_h = hero_base_w + 140, 220
        sy, sx = np.mgrid[0:sh_h, 0:sh_w].astype(np.float32)
        sr = np.sqrt(((sx - sh_w * 0.5) / (sh_w * 0.41)) ** 2 + ((sy - sh_h * 0.52) / (sh_h * 0.34)) ** 2)
        hull_shadow = np.zeros((sh_h, sh_w, 4), dtype=np.float32)
        hull_shadow[..., :3] = np.array([0.05, 0.08, 0.10], dtype=np.float32)
        hull_shadow[..., 3] = np.clip(np.exp(-sr * sr * 2.1) * 0.52, 0.0, 1.0)

        # Layer 2 & 4: Optional foreground framing strip (3-tile raised-cosine panoramic parallax)
        fg_back = None
        fg_front = None
        if fg_bgr is not None:
            fg_rgba_raw = _extract_etching_rgba(
                fg_bgr,
                flood_min_rgb=242.0, flood_max_sat=10.0,
                remove_enclosed_pockets=False,
                defringe_dist_low=6.0, defringe_dist_high=42.0, edge_band_px=3, soften_alpha_sigma=0.40,
            )
            wys, _ = np.where(fg_rgba_raw[..., 3] > 0.05)
            wy0 = max(0, int(wys.min()) - 20) if wys.size >= 16 else 0
            fg_crop = fg_rgba_raw[wy0:, :]
            # Ensure wide band fills 1920px comfortably after 3-tile panoramic stitching
            min_tile_w = 1040
            if fg_crop.shape[1] < min_tile_w:
                s_up = min_tile_w / max(1, fg_crop.shape[1])
                fg_crop = cv2.resize(
                    fg_crop,
                    (min_tile_w, max(64, int(round(fg_crop.shape[0] * s_up)))),
                    interpolation=cv2.INTER_CUBIC,
                )

            fg_back_tile = _grade_etching_fg(
                _build_panoramic_strip(fg_crop, overlap_px=240, mirror_first=True, repeats=3), is_back=True,
            )
            fg_front_tile = _grade_etching_fg(
                _build_panoramic_strip(fg_crop, overlap_px=220, mirror_first=False, repeats=3), is_back=False,
            )
            target_bh = max(240, min(520, int(round(fg_back_tile.shape[0] * 0.99))))
            target_fh = max(220, min(460, int(round(fg_front_tile.shape[0] * 1.04))))
            bw_s = max(W + 400, int(round(fg_back_tile.shape[1] * (target_bh / max(1, fg_back_tile.shape[0])))))
            fw_s = max(W + 900, int(round(fg_front_tile.shape[1] * (target_fh / max(1, fg_front_tile.shape[0])))))
            fg_back = cv2.resize(fg_back_tile, (bw_s, target_bh), interpolation=cv2.INTER_LANCZOS4)
            fg_front = cv2.resize(fg_front_tile, (fw_s, target_fh), interpolation=cv2.INTER_LANCZOS4)
    finally:
        td_obj.cleanup()

    mist_tex_1 = _make_seamless_mist_texture(1280, 380, seed=42)
    mist_tex_2 = _make_seamless_mist_texture(1280, 290, seed=99)
    mist_col_1 = np.array([0.74, 0.80, 0.83], dtype=np.float32)
    mist_col_2 = np.array([0.82, 0.86, 0.86], dtype=np.float32)
    moon_tint = np.array([0.14, 0.135, 0.115], dtype=np.float32)

    yy_v, xx_v = np.mgrid[0:H, 0:W].astype(np.float32)
    r_v = np.sqrt((((xx_v / W - 0.5) * 2.0) * 0.92) ** 2 + (((yy_v / H - 0.46) * 2.0) * 1.05) ** 2)
    vignette = (1.0 - 0.44 * _smoothstep_arr(0.68, 1.38, r_v))[..., None].astype(np.float32)
    grain_bank = _make_grain_bank(W, H, n=12, seed=7)

    w1 = 2.0 * math.pi / 5.4
    w2 = 2.0 * math.pi / 3.1

    def frame_fn(t: float, u: float, fi: int) -> np.ndarray:
        ue = 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, u)))

        # Layer 1: Atmospheric sky/backdrop with gentle push & drift
        sky_zoom = 1.00 + 0.072 * ue
        cx = bg_w * 0.495 + (-80.0 + 165.0 * ue)
        cy = bg_h * 0.456 + (-18.0 + 26.0 * ue)
        M_sky = np.array([
            [sky_zoom, 0.0, W * 0.5 - cx * sky_zoom],
            [0.0, sky_zoom, H * 0.5 - cy * sky_zoom],
        ], dtype=np.float32)
        frame = cv2.warpAffine(sky_plate, M_sky, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

        moon_pulse = 0.62 + 0.38 * (0.5 + 0.5 * math.sin(2.0 * math.pi * t / 4.8 + 0.4))
        moon_frame = cv2.warpAffine(moon_mask, M_sky, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[..., None]
        frame = np.clip(frame + moon_frame * moon_pulse * moon_tint, 0.0, 1.0)

        # Layer 2: Mirrored mid-back foreground swell behind hero subject
        if fg_back is not None:
            wb_w = fg_back.shape[1]
            wb_speed = 28.0
            wb_heave = 8.5 * math.sin(w1 * t + 1.1) + 3.2 * math.sin(w2 * t - 0.5)
            wb_y = int(round(max(H - fg_back.shape[0] - 40, 646) + wb_heave))
            wb_src_x = max(0, min(wb_w - W, int(round(wb_w * 0.30 - wb_speed * t))))
            _composite_subrect(frame, fg_back[:, wb_src_x:wb_src_x + W, :], 0, wb_y, opacity=0.90)

        # Layer 3: Hero subject with smooth dual-frequency organic heave, pitch, drift & push-in
        mid_zoom = 1.00 + 0.082 * ue
        roll_deg = 1.85 * math.sin(w1 * t + 0.35) + 0.80 * math.sin(w2 * t + 1.55)
        heave_y = 15.0 * math.sin(w1 * t - 0.55) + 4.8 * math.sin(w2 * t + 0.85)
        surge_x = 6.5 * math.sin(w1 * t + 0.1) + (-34.0 + 72.0 * ue)
        mid_cx = 928.0 + surge_x
        mid_cy = 562.0 + heave_y

        _composite_subrect(
            frame, hull_shadow,
            int(round(mid_cx - sh_w * 0.5)),
            int(round(mid_cy + hero_base_h * 0.25 * mid_zoom - sh_h * 0.45)),
            opacity=0.95,
        )
        piv_x, piv_y = hero_base_w * 0.49, hero_base_h * 0.62
        M_mid = cv2.getRotationMatrix2D((piv_x, piv_y), -roll_deg, mid_zoom)
        M_mid[0, 2] += mid_cx - piv_x
        M_mid[1, 2] += mid_cy + (piv_y - hero_base_h * 0.5) * mid_zoom - piv_y
        mid_warped = cv2.warpAffine(mid_hero, M_mid, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0.0, 0.0, 0.0, 0.0))
        _composite_over(frame, mid_warped)

        # Drifting translucent mid-layer mist ribbon
        m1_roll = np.roll(mist_tex_1, int(round((t * 105.0) % mist_tex_1.shape[1])), axis=1)
        m1_a = (cv2.resize(m1_roll, (W, 380), interpolation=cv2.INTER_LINEAR) * (0.14 + 0.04 * math.sin(t * 0.9)))[..., None]
        frame[560:940] = frame[560:940] * (1.0 - m1_a) + mist_col_1 * m1_a

        # Layer 4: Foreground framing strip (~2.4x faster parallax than back swell)
        if fg_front is not None:
            wf_w, wf_h = fg_front.shape[1], fg_front.shape[0]
            wf_speed = 68.0
            wf_heave = 15.5 * math.sin(w1 * t + 2.55) + 5.5 * math.sin(w2 * t - 1.15)
            wf_y = int(round(max(H - wf_h - 30, 758) + wf_heave))
            wf_start_x = min(wf_w - W, max(0, int(round((wf_w - W) * 0.52))))
            wf_src_x = max(0, min(wf_w - W, int(round(wf_start_x - wf_speed * t))))
            wf_slice = fg_front[:, wf_src_x:wf_src_x + W, :]
            _composite_subrect(frame, wf_slice, 0, wf_y, opacity=1.0)
            wf_bottom = wf_y + wf_h
            if wf_bottom < H:
                deep_row = wf_slice[-1:, :, :3] * 0.78
                frame[wf_bottom:H] = np.repeat(deep_row, H - wf_bottom, axis=0)

        # Foreground drifting mist wisps
        m2_roll = np.roll(mist_tex_2, int(round((t * 190.0) % mist_tex_2.shape[1])), axis=1)
        m2_a = (cv2.resize(m2_roll, (W, 290), interpolation=cv2.INTER_LINEAR) * 0.11)[..., None]
        frame[695:985] = frame[695:985] * (1.0 - m2_a) + mist_col_2 * m2_a

        # Archival rag-paper grain + vignette + smooth fades (ZERO text boxes, ZERO vector waves!)
        frame = frame * vignette + grain_bank[fi % len(grain_bank)]
        fade = _ss01(t, 0.0, min(0.42, duration_s * 0.14)) * (1.0 - _ss01(t, duration_s - min(0.42, duration_s * 0.14), duration_s))
        return np.clip(frame * fade * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Style 3: gallery_wall (Rich Architectural Museum Gallery Wall — User Refinement!)
# ---------------------------------------------------------------------------------------------
def _build_architectural_gallery_wall(items: list[tuple[np.ndarray, str]], subtitle: str) -> tuple[np.ndarray, list[float]]:
    n = len(items)
    spacing = 1220
    margin_x = 920
    WW = margin_x * 2 + spacing * max(1, n - 1)
    WH = 1240

    # 1. Warm bright museum Venetian plaster wall (#E4DAC7) with subtle limestone texture
    rng = np.random.default_rng(42)
    wall = np.full((WH, WW, 3), WALL_BASE, dtype=np.float32)
    fine = rng.normal(0.0, 2.0, (WH, WW, 1)).astype(np.float32)
    plaster_lo = cv2.resize(
        rng.normal(0.0, 5.2, (WH // 24, WW // 24, 1)).astype(np.float32),
        (WW, WH),
        interpolation=cv2.INTER_CUBIC,
    )
    if plaster_lo.ndim == 2:
        plaster_lo = plaster_lo[..., None]
    plaster_md = cv2.resize(
        rng.normal(0.0, 3.0, (WH // 8, WW // 8, 1)).astype(np.float32),
        (WW, WH),
        interpolation=cv2.INTER_LINEAR,
    )
    if plaster_md.ndim == 2:
        plaster_md = plaster_md[..., None]
    # Gentle vertical daylight bounce (warmer upper wall, softly shaded lower wall)
    yy_norm = np.linspace(0.0, 1.0, WH, dtype=np.float32)[:, None, None]
    grad = 1.03 - 0.11 * yy_norm
    wall = np.clip((wall + fine + plaster_lo + plaster_md) * grad, 0, 255)

    # 2. Architectural crown cornice along top
    cornice_h = 84
    wall[0:22, :] = np.array(CORNICE_LIGHT, dtype=np.float32) * 0.92
    wall[22:36, :] = np.array(CORNICE_MID, dtype=np.float32)
    wall[36:50, :] = np.array(CORNICE_LIGHT, dtype=np.float32)
    wall[50:62, :] = np.array(WALL_BEVEL_LO, dtype=np.float32)
    for y in range(62, cornice_h + 26):
        k = 0.80 + 0.20 * ((y - 62) / float(cornice_h + 26 - 62))
        wall[y, :] *= k

    # 3. Dark warm timber wainscot / dado rail along lower wall
    dado_y = WH - 275
    wall[dado_y - 12:dado_y - 4, :] = np.array(CORNICE_LIGHT, dtype=np.float32) * 0.96
    wall[dado_y - 4:dado_y + 10, :] = np.array(WAINSCOT_WOOD, dtype=np.float32) * 1.12
    wall[dado_y + 10:dado_y + 22, :] = np.array(WAINSCOT_DARK, dtype=np.float32) * 0.82
    wall[dado_y + 22:WH - 44, :] = np.array(WAINSCOT_WOOD, dtype=np.float32)
    # Subtle wood grain texture inside wainscot
    wood_grain = cv2.resize(
        rng.normal(0.0, 3.2, (max(4, (WH - dado_y) // 4), max(8, WW // 48), 1)).astype(np.float32),
        (WW, WH - dado_y - 22),
        interpolation=cv2.INTER_LINEAR,
    )
    if wood_grain.ndim == 2:
        wood_grain = wood_grain[..., None]
    wall[dado_y + 22:WH, :] = np.clip(wall[dado_y + 22:WH, :] + wood_grain, 0, 255)
    # Baseboard along bottom
    wall[WH - 44:WH - 36, :] = np.array(WAINSCOT_WOOD, dtype=np.float32) * 1.18
    wall[WH - 36:WH, :] = np.array(WAINSCOT_DARK, dtype=np.float32) * 0.78

    img = Image.fromarray(np.clip(wall, 0, 255).astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(img)

    # 4. Classical recessed wall-panel boiserie moldings framing every artwork bay
    work_xs = [margin_x + i * spacing for i in range(n)]
    panel_top, panel_bot = 152, dado_y - 54
    for cx in work_xs:
        px0, px1 = cx - 525, cx + 525
        # Recessed upper wall bay interior
        d.rectangle([px0, panel_top, px1, panel_bot], fill=(*WALL_PANEL_IN, 105))
        # Outer molding shadow/highlight bevel
        d.line([(px0, panel_top), (px1, panel_top)], fill=(*WALL_BEVEL_LO, 235), width=4)
        d.line([(px0, panel_top), (px0, panel_bot)], fill=(*WALL_BEVEL_LO, 225), width=4)
        d.line([(px0, panel_bot), (px1, panel_bot)], fill=(*WALL_BEVEL_HI, 240), width=4)
        d.line([(px1, panel_top), (px1, panel_bot)], fill=(*WALL_BEVEL_HI, 235), width=4)
        # Inner crisp boiserie bead line
        ip = 18
        d.rectangle([px0 + ip, panel_top + ip, px1 - ip, panel_bot - ip], outline=(*WALL_BEVEL_LO, 155), width=2)
        d.rectangle([px0 + ip + 3, panel_top + ip + 3, px1 - ip - 3, panel_bot - ip - 3], outline=(*WALL_BEVEL_HI, 155), width=1)

        # Corresponding recessed lower timber wainscot panel
        wx0, wx1 = cx - 470, cx + 470
        wy0, wy1 = dado_y + 42, WH - 68
        d.rectangle([wx0, wy0, wx1, wy1], fill=(*WAINSCOT_DARK, 150))
        d.line([(wx0, wy0), (wx1, wy0)], fill=(38, 28, 20, 220), width=3)
        d.line([(wx0, wy0), (wx0, wy1)], fill=(38, 28, 20, 210), width=3)
        d.line([(wx0, wy1), (wx1, wy1)], fill=(128, 102, 79, 200), width=2)
        d.line([(wx1, wy0), (wx1, wy1)], fill=(128, 102, 79, 195), width=2)

    # Overhead subtle bronze gallery track bar
    d.rectangle([0, 96, WW, 105], fill=(64, 54, 44, 230))
    d.rectangle([0, 105, WW, 108], fill=(138, 118, 86, 175))
    for cx in work_xs:
        d.rectangle([cx - 26, 98, cx + 26, 126], fill=(54, 45, 36, 245))
        d.ellipse([cx - 18, 119, cx + 18, 134], fill=(252, 236, 198, 220))

    f_t = _font("ital", 25)
    f_s = _font("reg", 19)
    cy_mid = 520
    centers: list[float] = []

    for i, (rgb, label) in enumerate(items):
        cx = work_xs[i]
        ih, iw = rgb.shape[:2]
        is_hero = (n >= 3 and i == n // 2) or (n == 2 and i == 1)
        max_h = 560 if is_hero else 510
        max_w = 720 if is_hero else 640
        scale = min(max_w / max(1, iw), max_h / max(1, ih))
        pw, ph = max(80, int(round(iw * scale))), max(80, int(round(ih * scale)))
        pic = Image.fromarray(rgb).resize((pw, ph), Image.Resampling.LANCZOS)

        # Cream museum mat (#F3EBD9) + mitered antique bronze/gilt/ebony frame
        mat_x, mat_y = 44, 42
        fw = 28
        fx0 = cx - (pw + 2 * mat_x) // 2 - fw
        fy0 = cy_mid - (ph + 2 * mat_y) // 2 - fw
        fx1 = fx0 + pw + 2 * mat_x + 2 * fw
        fy1 = fy0 + ph + 2 * mat_y + 2 * fw

        # Soft multi-layered architectural drop shadow
        sh = Image.new("RGBA", (WW, WH), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle([fx0 + 18, fy0 + 24, fx1 + 18, fy1 + 24], fill=(38, 28, 18, 130))
        sh = sh.filter(ImageFilter.GaussianBlur(22))
        img = Image.alpha_composite(img, sh)

        d = ImageDraw.Draw(img)
        # Outer ebony/bronze frame body
        d.rectangle([fx0, fy0, fx1, fy1], fill=(36, 28, 22, 255))
        # Subtle mitered corner lines
        for a, b in (
            ((fx0, fy0), (fx0 + fw, fy0 + fw)),
            ((fx1, fy0), (fx1 - fw, fy0 + fw)),
            ((fx0, fy1), (fx0 + fw, fy1 - fw)),
            ((fx1, fy1), (fx1 - fw, fy1 - fw)),
        ):
            d.line([a, b], fill=(74, 58, 42, 200), width=1)
        # Antique gilt inner molding lip
        d.rectangle([fx0 + 5, fy0 + 5, fx1 - 5, fy1 - 5], outline=(98, 78, 52, 255), width=2)
        d.rectangle([fx0 + fw - 8, fy0 + fw - 8, fx1 - fw + 8, fy1 - fw + 8], outline=(186, 152, 92, 245), width=5)
        d.rectangle([fx0 + fw - 2, fy0 + fw - 2, fx1 - fw + 2, fy1 - fw + 2], outline=(24, 18, 14, 255), width=2)

        # Cream archival museum mat
        mx0, my0, mx1, my1 = fx0 + fw, fy0 + fw, fx1 - fw, fy1 - fw
        d.rectangle([mx0, my0, mx1, my1], fill=(*PAPER, 255))
        # Crisp beveled inner mat window border
        ax0, ay0 = mx0 + mat_x, my0 + mat_y
        d.rectangle([ax0 - 2, ay0 - 2, ax0 + pw + 1, ay0 + ph + 1], outline=(176, 164, 142, 255), width=2)
        img.paste(pic, (ax0, ay0))

        # Crisp English museum wall placard beside lower-right edge of frame
        px0 = fx1 + 26
        py0 = fy1 - 96
        pl_title = _clean_text(label, "Untitled Study")[:32]
        pl_sub = _clean_text(subtitle, "")[:34]
        plw = max(210, int(max(d.textlength(pl_title, font=f_t), d.textlength(pl_sub, font=f_s) if pl_sub else 0)) + 40)
        plh = 84 if pl_sub else 56
        if px0 + plw > cx + 505:
            # Place below frame right edge if artwork is very wide
            px0 = fx1 - plw
            py0 = fy1 + 20
        sh2 = Image.new("RGBA", (WW, WH), (0, 0, 0, 0))
        ImageDraw.Draw(sh2).rectangle([px0 + 4, py0 + 5, px0 + plw + 4, py0 + plh + 5], fill=(40, 30, 20, 88))
        sh2 = sh2.filter(ImageFilter.GaussianBlur(6))
        img = Image.alpha_composite(img, sh2)
        d = ImageDraw.Draw(img)
        d.rectangle([px0, py0, px0 + plw, py0 + plh], fill=(*PAPER, 248))
        d.rectangle([px0 + 4, py0 + 4, px0 + plw - 4, py0 + plh - 4], outline=(188, 176, 152, 210), width=1)
        d.line([(px0 + 18, py0 + 43), (px0 + 68, py0 + 43)], fill=(*CRIMSON, 215), width=2)
        d.text((px0 + 18, py0 + 11), pl_title, font=f_t, fill=(*INK, 248))
        if pl_sub:
            d.text((px0 + 18, py0 + 50), pl_sub, font=f_s, fill=(*INK_MID, 232))

        centers.append(float(cx + 36))

    # 5. Warm overhead gallery track-light cone illumination gradients
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    yy, xx = np.mgrid[0:WH, 0:WW].astype(np.float32)
    light = np.full((WH, WW), 0.72, dtype=np.float32)
    for cx in work_xs:
        dx = (xx - cx) / 530.0
        dy = (yy - 410.0) / 720.0
        # Conical beam widens slightly downward from overhead fixture
        beam_w = 0.65 + 0.55 * np.clip((yy - 110.0) / 800.0, 0.0, 1.0)
        cone = np.exp(-0.5 * ((dx / beam_w) ** 2 + dy * dy))
        light = np.maximum(light, 0.72 + 0.36 * cone)
    # Gentle warm tungsten tint inside spotlight cones
    warm = np.stack([light * 1.02, light * 0.995, light * 0.95], axis=-1)
    arr = np.clip(arr * warm, 0, 255).astype(np.uint8)
    return arr, centers


def _render_gallery_wall(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None,
    pool_images: list[Path] | None,
) -> Path:
    items = _resolve_artwork_sources(spec, main_image, pool_images, min_count=3, max_count=4)
    subtitle = _clean_text(spec.get("subtitle"), "")
    wall, centers = _build_architectural_gallery_wall(items, subtitle)
    vig = _vignette(strength=0.18, floor=0.78)
    n = len(centers)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        # Smooth lingering dolly glide from painting 0 -> 1 -> ... -> n-1
        if n <= 1:
            cam_x = centers[0]
        else:
            seg_u = u * (n - 1)
            idx = min(n - 2, int(seg_u))
            local = seg_u - idx
            # Linger briefly at each framed bay, glide smoothly between bays
            eased = _ss01(local, 0.14, 0.86)
            cam_x = centers[idx] + (centers[idx + 1] - centers[idx]) * eased
        cam_y = 590.0 - 16.0 * math.sin(math.pi * u)
        zoom = 0.98 + 0.03 * math.sin(math.pi * u)

        M = np.array([[zoom, 0.0, W / 2.0 - cam_x * zoom], [0.0, zoom, H / 2.0 - cam_y * zoom]], dtype=np.float32)
        frame = cv2.warpAffine(wall, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        frame *= vig
        fade = _ss01(t, 0.0, min(0.45, duration_s * 0.15)) * (1.0 - _ss01(t, duration_s - min(0.45, duration_s * 0.15), duration_s))
        return np.clip(frame * fade, 0, 255).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Style 4: ink_to_oil (Sepia Copperplate Underdrawing -> Organic Oil Wash Reveal)
# ---------------------------------------------------------------------------------------------
def _render_ink_to_oil(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None,
    pool_images: list[Path] | None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
) -> Path:
    srcs = _resolve_artwork_sources(spec, main_image, pool_images, min_count=1, max_count=1)
    is_main = False
    if pool_images:
        main_resolved = None
        if main_image is not None:
            try:
                main_resolved = str(Path(main_image).resolve())
            except OSError:
                main_resolved = str(main_image)
        for p in pool_images:
            if _load_rgb(p) is not None:
                try:
                    is_main = main_resolved is not None and str(Path(p).resolve()) == main_resolved
                except OSError:
                    is_main = False
                break
        else:
            is_main = main_image is not None and _load_rgb(main_image) is not None
    elif main_image is not None:
        is_main = _load_rgb(main_image) is not None

    CW, CH = 2120, 1192
    oil = _head_safe_cover_resize(
        srcs[0][0], CW, CH,
        heads=main_heads if is_main else None,
        focus_x=0.5,
        default_focus_y=0.38,
        portrait_focus_y=0.18,
    ).astype(np.float32)
    sketch = _make_copperplate_sketch(oil, seed=19, crosshatch=True)

    # Organic diagonal brush-wash field with multi-frequency paper noise
    yy, xx = np.mgrid[0:CH, 0:CW].astype(np.float32)
    diag = (xx / CW) * 0.72 + (yy / CH) * 0.28
    rng = np.random.default_rng(77)
    n_low = cv2.resize(rng.uniform(-0.09, 0.09, (CH // 48, CW // 48)).astype(np.float32), (CW, CH), interpolation=cv2.INTER_CUBIC)
    n_mid = cv2.resize(rng.uniform(-0.04, 0.04, (CH // 16, CW // 16)).astype(np.float32), (CW, CH), interpolation=cv2.INTER_LINEAR)
    field = diag + n_low + n_mid
    vig = _vignette(strength=0.22, floor=0.72)
    glow_rgb = np.array([28.0, 18.0, 4.0], dtype=np.float32)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        sweep = -0.22 + 1.48 * _ss01(u, 0.14, 0.78)
        m = np.clip((sweep - field) / 0.22, 0.0, 1.0)
        m = m * m * (3.0 - 2.0 * m)
        glow = 4.0 * m * (1.0 - m)
        blended = sketch * (1.0 - m[..., None]) + oil * m[..., None] + glow[..., None] * glow_rgb

        p_cam = _ss01(u, 0.0, 1.0)
        zoom = 0.91 + 0.09 * p_cam
        cx = CW / 2.0 + 18.0 * p_cam
        cy = CH / 2.0 - 12.0 * p_cam
        M = np.array([[zoom, 0.0, W / 2.0 - cx * zoom], [0.0, zoom, H / 2.0 - cy * zoom]], dtype=np.float32)
        frame = cv2.warpAffine(np.clip(blended, 0, 255).astype(np.uint8), M, (W, H),
                               flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        frame *= vig
        fade = _ss01(t, 0.0, min(0.45, duration_s * 0.15)) * (1.0 - _ss01(t, duration_s - min(0.45, duration_s * 0.15), duration_s))
        return np.clip(frame * fade, 0, 255).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Style 5: sketchbook_folio (Minimalist Open Book — ZERO AI-document labels! User Refinement!)
# ---------------------------------------------------------------------------------------------
def _make_book_page(pw: int, ph: int, seed: int, side: str) -> Image.Image:
    arr = _make_paper(pw, ph, seed=seed, grain_std=2.6).astype(np.float32)
    xs = np.linspace(0.0, 1.0, pw, dtype=np.float32)
    if side == "left":
        gutter = np.clip(1.0 - 0.30 * np.exp(-((1.0 - xs) / 0.085) ** 1.4), 0.65, 1.0)
    else:
        gutter = np.clip(1.0 - 0.30 * np.exp(-(xs / 0.085) ** 1.4), 0.65, 1.0)
    arr *= gutter[None, :, None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGB")


def _mount_minimal_artwork_page(page: Image.Image, rgb: np.ndarray, caption: str, *, as_sketch: bool = False, seed: int = 101) -> None:
    """Mount an artwork or sepia ink study cleanly — NO 'Fig. 1', NO 'STUDY PLATE', NO corner stamps."""
    pw, ph = page.size
    d = ImageDraw.Draw(page)
    if as_sketch:
        shown = np.clip(_make_copperplate_sketch(rgb, seed=seed, crosshatch=True), 0, 255).astype(np.uint8)
    else:
        arr = rgb.astype(np.float32)
        arr[..., 0] *= 0.98
        arr[..., 1] *= 0.955
        arr[..., 2] *= 0.90
        shown = np.clip(arr, 0, 255).astype(np.uint8)

    im = Image.fromarray(shown)
    max_w = pw - 150
    max_h = ph - 250
    scale = min(max_w / max(1, im.width), max_h / max(1, im.height))
    mw, mh = max(60, int(round(im.width * scale))), max(60, int(round(im.height * scale)))
    im = im.resize((mw, mh), Image.Resampling.LANCZOS)

    x0 = (pw - mw) // 2
    y0 = (ph - mh) // 2 - 22
    # Quiet paper shadow & delicate single sepia hairline frame (minimalist art-book feel)
    d.rectangle([x0 + 4, y0 + 5, x0 + mw + 4, y0 + mh + 5], fill=(198, 187, 168))
    page.paste(im, (x0, y0))
    d.rectangle([x0, y0, x0 + mw, y0 + mh], outline=(98, 84, 70), width=1)

    clean_cap = _clean_folio_text(caption)
    if clean_cap:
        f_cap = _font("ital", 24)
        cap_lines = _wrap_text(d, clean_cap, f_cap, max_w)[:2]
        cy = y0 + mh + 26
        for cl in cap_lines:
            tw = d.textlength(cl, font=f_cap)
            d.text(((pw - tw) / 2.0, cy), cl, font=f_cap, fill=INK_MID)
            cy += 32


def _draw_minimal_text_page(page: Image.Image, heading: str, subtitle: str, body: str) -> None:
    """Clean, generous minimalist book text page — NO folio numbers, NO archive stamps."""
    pw, ph = page.size
    d = ImageDraw.Draw(page)
    h_txt = _clean_folio_text(heading)
    s_txt = _clean_folio_text(subtitle)
    b_txt = _clean_folio_text(body)

    f_head = _font("med", 42)
    f_sub = _font("ital", 27)
    f_body = _font("reg", 26)

    x0 = 104
    y = 240
    if h_txt:
        for hl in _wrap_text(d, h_txt, f_head, pw - 208)[:3]:
            d.text((x0, y), hl, font=f_head, fill=INK)
            y += 54
        y += 14
        d.line([(x0, y), (x0 + 130, y)], fill=CRIMSON, width=2)
        y += 26
    if s_txt:
        for sl in _wrap_text(d, s_txt, f_sub, pw - 208)[:2]:
            d.text((x0, y), sl, font=f_sub, fill=INK_MID)
            y += 38
        y += 28
    if b_txt:
        for bl in _wrap_text(d, b_txt, f_body, pw - 208)[:6]:
            d.text((x0, y), bl, font=f_body, fill=INK)
            y += 42


def _render_sketchbook_folio(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None,
    pool_images: list[Path] | None,
) -> Path:
    n_spreads = 3 if duration_s >= 18.0 else 2
    srcs = _resolve_artwork_sources(spec, main_image, pool_images, min_count=n_spreads, max_count=4)

    PW, PH = 740, 848
    BX0 = (W - 2 * PW) // 2
    BY0 = (H - PH) // 2
    SPINE_X = W // 2

    title = _clean_folio_text(spec.get("title"))
    subtitle = _clean_folio_text(spec.get("subtitle"))
    extra_lines = [_clean_folio_text(x) for x in (spec.get("lines") or []) if _clean_folio_text(x)]

    spreads: list[tuple[np.ndarray, np.ndarray]] = []
    # Spread 0: clean title/context left + hero sepia sketch right
    l0 = _make_book_page(PW, PH, seed=101, side="left")
    _draw_minimal_text_page(l0, title, subtitle, extra_lines[0] if extra_lines else "")
    r0 = _make_book_page(PW, PH, seed=102, side="right")
    _mount_minimal_artwork_page(r0, srcs[0][0], srcs[0][1] if srcs[0][1] != title else (subtitle or title), as_sketch=True, seed=102)
    spreads.append((np.asarray(l0, np.float32), np.asarray(r0, np.float32)))

    # Spread 1: ink study left + full warm artwork right
    src1 = srcs[1 % len(srcs)]
    l1 = _make_book_page(PW, PH, seed=103, side="left")
    _mount_minimal_artwork_page(l1, srcs[0][0], title, as_sketch=False, seed=103)
    r1 = _make_book_page(PW, PH, seed=104, side="right")
    _mount_minimal_artwork_page(r1, src1[0], src1[1] if src1[1] != title else subtitle, as_sketch=True, seed=104)
    spreads.append((np.asarray(l1, np.float32), np.asarray(r1, np.float32)))

    # Optional Spread 2 for longer narration spans
    if n_spreads == 3:
        src2 = srcs[2 % len(srcs)]
        l2 = _make_book_page(PW, PH, seed=105, side="left")
        _draw_minimal_text_page(l2, subtitle or title, "", extra_lines[1] if len(extra_lines) > 1 else "")
        r2 = _make_book_page(PW, PH, seed=106, side="right")
        _mount_minimal_artwork_page(r2, src2[0], src2[1], as_sketch=False, seed=106)
        spreads.append((np.asarray(l2, np.float32), np.asarray(r2, np.float32)))

    # Warm dark walnut studio desk + antique cloth-bound cover
    rng = np.random.default_rng(55)
    desk = np.full((H, W, 3), (42, 33, 26), dtype=np.float32)
    grain_x = cv2.resize(rng.normal(0.0, 2.8, (H // 6, max(4, W // 64), 1)).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    if grain_x.ndim == 2:
        grain_x = grain_x[..., None]
    desk = np.clip(desk + grain_x + rng.normal(0.0, 1.5, (H, W, 1)).astype(np.float32), 0, 255)
    pad = 24
    cv2.rectangle(desk, (BX0 - pad + 14, BY0 - pad + 18), (BX0 + 2 * PW + pad + 14, BY0 + PH + pad + 18), (12, 9, 7), -1)
    desk = cv2.GaussianBlur(desk, (31, 31), 12)
    # Cloth-bound cover
    cv2.rectangle(desk, (BX0 - pad, BY0 - pad), (BX0 + 2 * PW + pad, BY0 + PH + pad), (74, 56, 44), -1)
    cv2.rectangle(desk, (BX0 - pad + 5, BY0 - pad + 5), (BX0 + 2 * PW + pad - 5, BY0 + PH + pad - 5), (102, 79, 62), 2)
    # Fanned cream page edges beneath the open book
    for k in range(4, 0, -1):
        c = 212 - k * 9
        cv2.rectangle(desk, (BX0 - k * 3, BY0 + k * 2), (BX0 + 2 * PW + k * 3, BY0 + PH + k * 2), (c, c - 10, c - 26), 1)

    vig = _vignette(strength=0.28, floor=0.66)
    leaf_mask_full = np.full((PH, PW), 255, dtype=np.uint8)
    turn_windows = [(0.36, 0.58)] if n_spreads == 2 else [(0.26, 0.41), (0.61, 0.76)]

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        frame = desk.copy()
        cur_idx = 0
        active_turn: tuple[int, float] | None = None
        for idx, (a, b) in enumerate(turn_windows):
            if u >= b:
                cur_idx = idx + 1
            elif u > a:
                active_turn = (idx, _ss01(u, a, b))
                cur_idx = idx
                break

        if active_turn is None:
            left_p, right_p = spreads[cur_idx]
            frame[BY0:BY0 + PH, BX0:SPINE_X] = left_p
            frame[BY0:BY0 + PH, SPINE_X:SPINE_X + PW] = right_p
        else:
            s_idx, turn = active_turn
            l_cur, r_cur = spreads[s_idx]
            l_nxt, r_nxt = spreads[s_idx + 1]
            frame[BY0:BY0 + PH, BX0:SPINE_X] = l_cur
            frame[BY0:BY0 + PH, SPINE_X:SPINE_X + PW] = r_nxt

            ang = turn * math.pi
            cos_a = math.cos(ang)
            lift = math.sin(ang)
            if turn <= 0.5:
                w_cur = max(2, int(round(PW * cos_a)))
                src_pts = np.float32([[0, 0], [PW, 0], [PW, PH], [0, PH]])
                dst_pts = np.float32([
                    [SPINE_X, BY0],
                    [SPINE_X + w_cur, BY0 - int(48 * lift)],
                    [SPINE_X + w_cur, BY0 + PH + int(22 * lift)],
                    [SPINE_X, BY0 + PH],
                ])
                leaf_src = r_cur * (1.0 - 0.14 * lift)
                sh_w = int(115 * lift)
                if sh_w > 2:
                    sx0 = SPINE_X + w_cur
                    sx1 = min(SPINE_X + PW, sx0 + sh_w)
                    if sx1 > sx0:
                        frame[BY0:BY0 + PH, sx0:sx1] *= np.linspace(0.58, 1.0, sx1 - sx0, dtype=np.float32)[None, :, None]
            else:
                w_cur = max(2, int(round(PW * (-cos_a))))
                src_pts = np.float32([[0, 0], [PW, 0], [PW, PH], [0, PH]])
                dst_pts = np.float32([
                    [SPINE_X - w_cur, BY0 - int(48 * lift)],
                    [SPINE_X, BY0],
                    [SPINE_X, BY0 + PH],
                    [SPINE_X - w_cur, BY0 + PH + int(22 * lift)],
                ])
                leaf_src = l_nxt * (1.0 - 0.14 * lift)
                sh_w = int(115 * lift)
                if sh_w > 2:
                    sx1 = SPINE_X - w_cur
                    sx0 = max(BX0, sx1 - sh_w)
                    if sx1 > sx0:
                        frame[BY0:BY0 + PH, sx0:sx1] *= np.linspace(1.0, 0.58, sx1 - sx0, dtype=np.float32)[None, :, None]

            Hmat = cv2.getPerspectiveTransform(src_pts, dst_pts)
            warped = cv2.warpPerspective(leaf_src, Hmat, (W, H), flags=cv2.INTER_LINEAR)
            mask = cv2.warpPerspective(leaf_mask_full, Hmat, (W, H), flags=cv2.INTER_LINEAR)
            am = (mask.astype(np.float32) / 255.0)[..., None]
            frame = frame * (1.0 - am) + warped * am

        # Center spine crease hairline
        frame[BY0:BY0 + PH, SPINE_X - 1:SPINE_X + 2] *= 0.65

        # Gentle slow push-in
        zoom = 0.99 + 0.045 * _ss01(u, 0.0, 1.0)
        M = cv2.getRotationMatrix2D((W / 2.0, H / 2.0), 0.0, zoom)
        frame = cv2.warpAffine(frame, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        frame *= vig
        fade = _ss01(t, 0.0, min(0.45, duration_s * 0.15)) * (1.0 - _ss01(t, duration_s - min(0.45, duration_s * 0.15), duration_s))
        return np.clip(frame * fade, 0, 255).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------------------------
def render_animation(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    project_dir: Path,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
    use_real_models: bool = False,
    plates: list[Path] | None = None,
    min_duration_s: float = MIN_DURATION_S,
) -> Path:
    """Render one bespoke 1080p @ 30fps H.264 animation clip for the given visual-script spec."""
    _ = project_dir  # reserved for caching / future asset lookups
    style = str(spec.get("style") or "").strip()
    dur = clamp_duration(duration_s, min_duration_s=min_duration_s, max_duration_s=MAX_DURATION_S)
    out_path = Path(out_path)

    if style == "archival_print":
        return _render_archival_print(
            spec, dur, out_path,
            main_image=main_image, pool_images=pool_images, main_heads=main_heads,
        )
    if style == "etching_cutout":
        return _render_etching_cutout(
            spec, dur, out_path,
            main_image=main_image, pool_images=pool_images,
            use_real_models=use_real_models, plates=plates,
        )
    if style == "gallery_wall":
        return _render_gallery_wall(spec, dur, out_path, main_image=main_image, pool_images=pool_images)
    if style == "ink_to_oil":
        return _render_ink_to_oil(
            spec, dur, out_path,
            main_image=main_image, pool_images=pool_images, main_heads=main_heads,
        )
    if style == "sketchbook_folio":
        return _render_sketchbook_folio(spec, dur, out_path, main_image=main_image, pool_images=pool_images)
    raise ValueError(f"Unsupported animation style: {style!r} (expected one of {', '.join(SUPPORTED_STYLES)})")
