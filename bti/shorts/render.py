"""Clean 1080x1920 Format A (`bti.short/2`) silent painting story renderer, muxer, and QC verifier."""
from __future__ import annotations

import functools
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bti.export.render import Tools
from bti.export.settings import load_settings

from .plan import ShortError

WIDTH = 1080
HEIGHT = 1920
FPS = 30
BG_RGB = (0, 0, 0)
TEXT_RGB = (255, 255, 255)
STROKE_RGB = (0, 0, 0)
STROKE_PX = 4
HAIRLINE_RGB = (34, 34, 34)  # #222222 subtle edge for ultra-dark panels on jet black
MAX_UPSCALE = 3.8
GALLERY_TOP_BAND = 560
GALLERY_BOTTOM_SAFE = 1520
TEXT_MAX_W = 840
PUSH_IN_ZOOM = 1.035

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BUNDLED_FONT = _REPO_ROOT / "style" / "shorts" / "fonts" / "Inter-Bold.ttf"
_FONT_FALLBACKS = (
    _BUNDLED_FONT,
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)
_CANDIDATE_Y_FRACS = (0.24, 0.34, 0.46)


@functools.lru_cache(maxsize=32)
def load_short_font(size: int) -> ImageFont.FreeTypeFont:
    """Load bundled Inter-Bold font with cross-platform bold sans-serif fallbacks."""
    for candidate in _FONT_FALLBACKS:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=int(size))
            except OSError:
                continue
    return ImageFont.load_default()


def load_rgb_image(path: Path) -> np.ndarray:
    """Decode painting image once into RGB uint8 ndarray."""
    p = Path(path)
    if not p.is_file():
        raise ShortError("short_media_missing", f"Main painting not found: {p}")
    with Image.open(p) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def _crop_to_content_box(src_rgb: np.ndarray, content_box: tuple[float, float, float, float] | None) -> np.ndarray:
    if content_box is None:
        return src_rgb
    sh, sw = src_rgb.shape[:2]
    x0 = max(0, min(sw - 1, int(round(content_box[0]))))
    y0 = max(0, min(sh - 1, int(round(content_box[1]))))
    x1 = max(x0 + 1, min(sw, int(round(content_box[2]))))
    y1 = max(y0 + 1, min(sh, int(round(content_box[3]))))
    return src_rgb[y0:y1, x0:x1]


def compute_gallery_rect(img_w: int, img_h: int) -> tuple[int, int, int, int]:
    """Fit painting cleanly inside `(1080, 960)` centered at `X=540` inside `[560, 1520]`."""
    max_w = WIDTH
    max_h = GALLERY_BOTTOM_SAFE - GALLERY_TOP_BAND  # 960
    scale = min(max_w / max(1, img_w), max_h / max(1, img_h))
    rw = max(1, min(max_w, int(round(img_w * scale))))
    rh = max(1, min(max_h, int(round(img_h * scale))))
    x0 = (WIDTH - rw) // 2
    y0 = GALLERY_TOP_BAND + (max_h - rh) // 2
    return (x0, y0, x0 + rw, y0 + rh)


def _box_to_px(box: tuple[float, float, float, float], sw: int, sh: int) -> tuple[float, float, float, float]:
    return (box[0] * sw, box[1] * sh, box[2] * sw, box[3] * sh)


def _clamp_in_bounds(
    cx0: float,
    cy0: float,
    cw: float,
    ch: float,
    bounds: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    bx0, by0, bx1, by1 = bounds
    bw, bh = bx1 - bx0, by1 - by0
    cw = min(cw, bw)
    ch = min(ch, bh)
    cx0 = max(bx0, min(bx1 - cw, cx0))
    cy0 = max(by0, min(by1 - ch, cy0))
    return (cx0, cy0, cx0 + cw, cy0 + ch)


def _region_inside_crop(
    crop: tuple[float, float, float, float],
    region_px: tuple[float, float, float, float],
    bounds: tuple[float, float, float, float] | None = None,
    *,
    min_vis: float = 0.95,
) -> bool:
    """Return True iff at least `min_vis` of `region_px`'s width and height lie inside `crop`.

    If `region_px` exceeds `crop` on an axis, require that `crop` stays centered over it.
    """
    rx0, ry0, rx1, ry1 = region_px
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        rx0 = max(bx0, min(bx1, rx0))
        rx1 = max(rx0, min(bx1, rx1))
        ry0 = max(by0, min(by1, ry0))
        ry1 = max(ry0, min(by1, ry1))
    rw = max(1e-6, rx1 - rx0)
    rh = max(1e-6, ry1 - ry0)
    cx0, cy0, cx1, cy1 = crop
    cw = max(1e-6, cx1 - cx0)
    ch = max(1e-6, cy1 - cy0)

    if rw <= cw:
        vis_w = max(0.0, min(cx1, rx1) - max(cx0, rx0))
        if vis_w / rw < min_vis:
            return False
    else:
        if abs(0.5 * (cx0 + cx1) - 0.5 * (rx0 + rx1)) > 0.05 * rw:
            return False

    if rh <= ch:
        vis_h = max(0.0, min(cy1, ry1) - max(cy0, ry0))
        if vis_h / rh < min_vis:
            return False
    else:
        if abs(0.5 * (cy0 + cy1) - 0.5 * (ry0 + ry1)) > 0.05 * rh:
            return False

    return True


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return a[2] > b[0] and a[0] < b[2] and a[3] > b[1] and a[1] < b[3]


def compute_detail_crop(
    region_box: tuple[float, float, float, float],
    source_size: tuple[int, int],
    *,
    heads: dict[str, tuple[float, float, float, float]] | None = None,
    content_box: tuple[float, float, float, float] | None = None,
    zoom: float = 1.0,
) -> tuple[float, float, float, float]:
    """Compute a full-bleed `9:16` float crop `(cx0, cy0, cx1, cy1)` inside `content_box`/source bounds."""
    sw, sh = int(source_size[0]), int(source_size[1])
    bounds = (
        (
            max(0.0, float(content_box[0])),
            max(0.0, float(content_box[1])),
            min(float(sw), float(content_box[2])),
            min(float(sh), float(content_box[3])),
        )
        if content_box is not None
        else (0.0, 0.0, float(sw), float(sh))
    )
    bound_w = max(1.0, bounds[2] - bounds[0])
    bound_h = max(1.0, bounds[3] - bounds[1])
    ar = WIDTH / HEIGHT  # 0.5625

    rx0, ry0, rx1, ry1 = _box_to_px(region_box, sw, sh)
    region_px = (rx0, ry0, rx1, ry1)
    rw = max(1.0, rx1 - rx0)
    rh = max(1.0, ry1 - ry0)
    fcx = 0.5 * (rx0 + rx1)
    fcy = 0.5 * (ry0 + ry1)

    # Target focal fill: fill_x=0.84 (8% horizontal margins), fill_y=0.50 so upper safe band stays calm for text
    cw = max(rw / 0.84, (rh / 0.50) * ar)
    ch = cw / ar

    # Upscale ceiling
    min_cw = min(bound_w, max(270.0, WIDTH / MAX_UPSCALE))
    min_ch = min_cw / ar
    if cw < min_cw:
        cw, ch = min_cw, min_ch

    # Subtle push-in zoom respecting upscale ceiling
    if zoom > 1.0:
        cand_w = cw / zoom
        if cand_w >= min_cw:
            cw = cand_w
            ch = cw / ar

    # Fit inside bounds preserving 9:16 aspect ratio
    if cw > bound_w or ch > bound_h:
        fit = min(bound_w / max(cw, 1e-6), bound_h / max(ch, 1e-6))
        cw *= fit
        ch *= fit

    # Focal center slightly below vertical midpoint (0.55) leaving top safe band clear
    cx0 = fcx - cw * 0.5
    cy0 = fcy - ch * 0.55
    cx0, cy0, cx1, cy1 = _clamp_in_bounds(cx0, cy0, cw, ch, bounds)

    # Subject-retaining head-safe nudge: avoid slicing annotated heads across crop boundaries
    # without ever pushing the target region out of frame.
    if heads:
        for _name, hbox in heads.items():
            hx0, hy0, hx1, hy1 = _box_to_px(hbox, sw, sh)
            hpx = (hx0, hy0, hx1, hy1)
            if hx1 <= cx0 or hx0 >= cx1 or hy1 <= cy0 or hy0 >= cy1:
                continue
            pad_x = max(4.0, 0.10 * (hx1 - hx0))
            pad_y = max(4.0, 0.12 * (hy1 - hy0))
            can_fit_x = (hx1 - hx0) + 2.0 * pad_x <= cw
            can_fit_y = (hy1 - hy0) + 2.0 * pad_y <= ch

            raw_candidates: list[tuple[str, tuple[float, float, float, float]]] = []
            if hy0 < cy0 < hy1:
                raw_candidates.append(("exclude", _clamp_in_bounds(cx0, hy1 + pad_y, cw, ch, bounds)))
                if can_fit_y:
                    raw_candidates.append(("include", _clamp_in_bounds(cx0, hy0 - pad_y, cw, ch, bounds)))
            elif hy0 < cy1 < hy1:
                raw_candidates.append(("exclude", _clamp_in_bounds(cx0, hy0 - pad_y - ch, cw, ch, bounds)))
                if can_fit_y:
                    raw_candidates.append(("include", _clamp_in_bounds(cx0, hy1 + pad_y - ch, cw, ch, bounds)))

            if hx0 < cx0 < hx1:
                raw_candidates.append(("exclude", _clamp_in_bounds(hx1 + pad_x, cy0, cw, ch, bounds)))
                if can_fit_x:
                    raw_candidates.append(("include", _clamp_in_bounds(hx0 - pad_x, cy0, cw, ch, bounds)))
            elif hx0 < cx1 < hx1:
                raw_candidates.append(("exclude", _clamp_in_bounds(hx0 - pad_x - cw, cy0, cw, ch, bounds)))
                if can_fit_x:
                    raw_candidates.append(("include", _clamp_in_bounds(hx1 + pad_x - cw, cy0, cw, ch, bounds)))

            if not raw_candidates:
                continue

            cur_crop = (cx0, cy0, cx1, cy1)
            cur_clips = len(check_head_clipping(cur_crop, source_size, heads))
            cur_cx = 0.5 * (cx0 + cx1)
            cur_cy = 0.5 * (cy0 + cy1)
            overlaps_target = _boxes_overlap(hpx, region_px)

            valid: list[tuple[tuple[float, ...], tuple[float, float, float, float]]] = []
            for kind, cand in raw_candidates:
                if not _region_inside_crop(cand, region_px, bounds):
                    continue
                cand_clips = len(check_head_clipping(cand, source_size, heads))
                if cand_clips > cur_clips:
                    continue
                shift = math.hypot(0.5 * (cand[0] + cand[2]) - cur_cx, 0.5 * (cand[1] + cand[3]) - cur_cy)
                if overlaps_target:
                    rank = (cand_clips, 0 if kind == "include" else 1, shift)
                else:
                    rank = (cand_clips, shift)
                valid.append((rank, cand))

            if valid:
                valid.sort(key=lambda item: item[0])
                cx0, cy0, cx1, cy1 = valid[0][1]

    return (cx0, cy0, cx1, cy1)


def inward_zoom_crop(
    start_crop: tuple[float, float, float, float],
    zoom: float,
) -> tuple[float, float, float, float]:
    """Shrink `start_crop` strictly symmetrically around its exact center by `zoom`."""
    cx0, cy0, cx1, cy1 = (float(v) for v in start_crop)
    if zoom <= 1.0:
        return (cx0, cy0, cx1, cy1)
    sw = max(0.0, cx1 - cx0)
    sh = max(0.0, cy1 - cy0)
    cx = 0.5 * (cx0 + cx1)
    cy = 0.5 * (cy0 + cy1)
    ew = sw / float(zoom)
    eh = sh / float(zoom)
    return (cx - 0.5 * ew, cy - 0.5 * eh, cx + 0.5 * ew, cy + 0.5 * eh)


def _safe_push_in_crop(
    crop0: tuple[float, float, float, float],
    source_size: tuple[int, int],
    heads: dict[str, tuple[float, float, float, float]] | None,
    zoom: float,
    *,
    content_box: tuple[float, float, float, float] | None = None,
    target_px: tuple[float, float, float, float] | None = None,
) -> tuple[float, float, float, float]:
    """Apply centered `inward_zoom_crop` respecting upscale ceiling, heads, and target visibility."""
    if zoom <= 1.0:
        return crop0
    sw = float(source_size[0])
    sh = float(source_size[1])
    bounds = (
        (
            max(0.0, float(content_box[0])),
            max(0.0, float(content_box[1])),
            min(sw, float(content_box[2])),
            min(sh, float(content_box[3])),
        )
        if content_box is not None
        else (0.0, 0.0, sw, sh)
    )
    bound_w = max(1.0, bounds[2] - bounds[0])
    min_cw = min(bound_w, max(270.0, WIDTH / MAX_UPSCALE))
    crop0_w = max(0.0, crop0[2] - crop0[0])
    eff_zoom = min(float(zoom), crop0_w / max(min_cw, 1e-6))
    if eff_zoom <= 1.0:
        return crop0
    cand = inward_zoom_crop(crop0, eff_zoom)
    clipped_start = set(check_head_clipping(crop0, source_size, heads))
    clipped_end = set(check_head_clipping(cand, source_size, heads))
    if clipped_end - clipped_start:
        return crop0
    if (
        target_px is not None
        and _region_inside_crop(crop0, target_px, bounds)
        and not _region_inside_crop(cand, target_px, bounds)
    ):
        return crop0
    return cand


def check_head_clipping(
    crop: tuple[float, float, float, float],
    source_size: tuple[int, int],
    heads: dict[str, tuple[float, float, float, float]] | None,
    *,
    tol_px: float = 4.0,
) -> list[str]:
    """Return names of annotated head boxes partially cut by `crop`."""
    if not heads:
        return []
    sw, sh = int(source_size[0]), int(source_size[1])
    cx0, cy0, cx1, cy1 = crop
    clipped: list[str] = []
    for name, hbox in heads.items():
        hx0, hy0, hx1, hy1 = _box_to_px(hbox, sw, sh)
        if hx1 <= cx0 + tol_px or hx0 >= cx1 - tol_px or hy1 <= cy0 + tol_px or hy0 >= cy1 - tol_px:
            continue
        inside = hx0 >= cx0 - tol_px and hx1 <= cx1 + tol_px and hy0 >= cy0 - tol_px and hy1 <= cy1 + tol_px
        if not inside:
            clipped.append(name)
    return clipped


def _project_box(
    norm_box: tuple[float, float, float, float],
    source_size: tuple[int, int],
    crop: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    sw, sh = source_size
    bx0, by0, bx1, by1 = _box_to_px(norm_box, sw, sh)
    cx0, cy0, cx1, cy1 = crop
    sx = WIDTH / max(cx1 - cx0, 1e-6)
    sy = HEIGHT / max(cy1 - cy0, 1e-6)
    return ((bx0 - cx0) * sx, (by0 - cy0) * sy, (bx1 - cx0) * sx, (by1 - cy0) * sy)


def _balanced_splits(words: list[str], k: int) -> list[list[str]]:
    """Generate candidate ways to split `words` into exactly `k` non-empty contiguous lines."""
    n = len(words)
    if k == 1:
        return [[" ".join(words)]]
    if k > n:
        return []
    out: list[list[str]] = []
    if k == 2:
        for i in range(1, n):
            out.append([" ".join(words[:i]), " ".join(words[i:])])
    elif k == 3:
        for i in range(1, n - 1):
            for j in range(i + 1, n):
                out.append([" ".join(words[:i]), " ".join(words[i:j]), " ".join(words[j:])])
    return out


def wrap_balanced_lines(
    text: str,
    font_loader: Callable[[int], Any] = load_short_font,
    *,
    max_w: int = TEXT_MAX_W,
    min_size: int = 54,
    max_size: int = 68,
    max_lines: int = 3,
) -> tuple[list[str], int]:
    """Choose crisp font size (68->54) and balanced 1..3-line wrap avoiding orphan last words."""
    words = text.strip().split()
    if not words:
        return ([""], max_size)
    scratch = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    for sz in range(max_size, min_size - 1, -2):
        fnt = font_loader(sz)
        best_lines: list[str] | None = None
        best_cost = float("inf")
        for k in range(1, min(max_lines, len(words)) + 1):
            for cand in _balanced_splits(words, k):
                widths = [float(scratch.textlength(ln, font=fnt)) for ln in cand]
                if max(widths) > max_w:
                    continue
                mean_w = sum(widths) / len(widths)
                variance = sum((w - mean_w) ** 2 for w in widths) / max(1, len(widths))
                orphan_pen = 200_000.0 if (k >= 2 and len(cand[-1].split()) == 1) else 0.0
                line_pen = (k - 1) * 18_000.0 if k >= 3 else 0.0
                cost = variance + orphan_pen + line_pen
                if cost < best_cost:
                    best_cost = cost
                    best_lines = cand
            # Prefer fewer clean balanced lines if size fits cleanly in 2 lines without orphan
            if best_lines is not None and k == 2 and best_cost < 150_000.0:
                break
        if best_lines is not None:
            return (best_lines, sz)

    # Greedy fallback at min_size
    fnt = font_loader(min_size)
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        if not cur or scratch.textlength(cand, font=fnt) <= max_w:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return (lines[:max_lines], min_size)


def _rect_overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def choose_text_y(
    mode: str,
    lines_h: int,
    *,
    gallery_rect: tuple[int, int, int, int] | None = None,
    focal_vp_box: tuple[float, float, float, float] | None = None,
    head_vp_boxes: list[tuple[float, float, float, float]] | None = None,
) -> int:
    """Select phone-safe vertical center `Y` for text overlay."""
    half = lines_h / 2.0
    if mode == "full_on_black":
        g_top = gallery_rect[1] if gallery_rect is not None else GALLERY_TOP_BAND
        min_center = 190.0 + half
        max_center = max(min_center, g_top - 54.0 - half)
        ideal = min(max(395.0, min_center), max_center)
        return int(round(ideal))

    text_x0 = (WIDTH - TEXT_MAX_W) / 2.0
    text_x1 = text_x0 + TEXT_MAX_W
    best_y = int(round(_CANDIDATE_Y_FRACS[0] * HEIGHT))
    best_score = float("inf")
    for idx, frac in enumerate(_CANDIDATE_Y_FRACS):
        cy = frac * HEIGHT
        tbox = (text_x0, cy - half - 16.0, text_x1, cy + half + 16.0)
        overlap = 0.0
        if focal_vp_box is not None:
            overlap += _rect_overlap_area(tbox, focal_vp_box) * 0.5
        if head_vp_boxes:
            for hb in head_vp_boxes:
                overlap += _rect_overlap_area(tbox, hb) * 3.0
        # Slight tie-break preference for 0.24 so eye position stays calm across cuts
        score = overlap + idx * 1200.0
        if score < best_score:
            best_score = score
            best_y = int(round(cy))
    return best_y


def _lines_total_height(lines: list[str], font_size: int) -> int:
    line_h = int(round(font_size * 1.18))
    return max(font_size, line_h * len(lines))


def render_text_overlay(lines: list[str], font_size: int, center_y: int) -> Image.Image:
    """Render crisp white stroked text with soft drop shadow once per card onto a 1080x1920 RGBA layer."""
    fnt = load_short_font(font_size)
    line_h = int(round(font_size * 1.18))
    total_h = line_h * len(lines)
    top_y = center_y - total_h / 2.0

    # Soft shadow layer
    shadow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    for i, ln in enumerate(lines):
        w = sdraw.textlength(ln, font=fnt)
        tx = (WIDTH - w) / 2.0
        ty = top_y + i * line_h + 3.0
        sdraw.text((tx, ty), ln, font=fnt, fill=(0, 0, 0, 130), stroke_width=STROKE_PX, stroke_fill=(0, 0, 0, 130))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=3))

    # Crisp foreground text layer
    fg = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(fg)
    for i, ln in enumerate(lines):
        w = fdraw.textlength(ln, font=fnt)
        tx = (WIDTH - w) / 2.0
        ty = top_y + i * line_h
        fdraw.text(
            (tx, ty),
            ln,
            font=fnt,
            fill=(*TEXT_RGB, 255),
            stroke_width=STROKE_PX,
            stroke_fill=(*STROKE_RGB, 255),
        )
    return Image.alpha_composite(shadow, fg)


def _overlay_band(overlay: Image.Image) -> tuple[int, int, np.ndarray, np.ndarray] | None:
    """Extract only the non-empty vertical strip of an RGBA overlay for fast per-frame blending."""
    arr = np.asarray(overlay, dtype=np.uint8)
    rows = np.any(arr[..., 3] > 0, axis=1)
    if not np.any(rows):
        return None
    ys = np.flatnonzero(rows)
    y0, y1 = int(ys[0]), int(ys[-1]) + 1
    strip = arr[y0:y1]
    alpha = strip[..., 3:4].astype(np.float32) / 255.0
    rgb = strip[..., :3].astype(np.float32) * alpha
    return (y0, y1, rgb, 1.0 - alpha)


def _blend_band(frame_rgb: np.ndarray, band: tuple[int, int, np.ndarray, np.ndarray] | None) -> np.ndarray:
    if band is None:
        return frame_rgb
    y0, y1, premul_rgb, inv_alpha = band
    dst = frame_rgb[y0:y1].astype(np.float32)
    frame_rgb[y0:y1] = np.clip(dst * inv_alpha + premul_rgb, 0, 255).astype(np.uint8)
    return frame_rgb


def _warp_crop(src_rgb: np.ndarray, crop: tuple[float, float, float, float]) -> np.ndarray:
    """Subpixel Lanczos-4 warp from float source crop `(cx0, cy0, cx1, cy1)` to `(1920, 1080, 3)` RGB."""
    cx0, cy0, cx1, cy1 = crop
    cw = max(1e-3, cx1 - cx0)
    ch = max(1e-3, cy1 - cy0)
    sx = WIDTH / cw
    sy = HEIGHT / ch
    M = np.array([[sx, 0.0, -cx0 * sx], [0.0, sy, -cy0 * sy]], dtype=np.float64)
    return cv2.warpAffine(src_rgb, M, (WIDTH, HEIGHT), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)


def _border_mean_luma(patch_rgb: np.ndarray) -> float:
    h, w = patch_rgb.shape[:2]
    edges = np.concatenate([
        patch_rgb[0, :, :],
        patch_rgb[h - 1, :, :],
        patch_rgb[:, 0, :],
        patch_rgb[:, w - 1, :],
    ], axis=0).astype(np.float32)
    luma = 0.2126 * edges[:, 0] + 0.7152 * edges[:, 1] + 0.0722 * edges[:, 2]
    return float(np.mean(luma))


def _prepare_gallery_plate(src_rgb: np.ndarray, content_box: tuple[float, float, float, float] | None) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    cropped = _crop_to_content_box(src_rgb, content_box)
    ch, cw = cropped.shape[:2]
    rect = compute_gallery_rect(cw, ch)
    x0, y0, x1, y1 = rect
    rw, rh = x1 - x0, y1 - y0
    resized = cv2.resize(cropped, (rw, rh), interpolation=cv2.INTER_AREA if (rw < cw or rh < ch) else cv2.INTER_LANCZOS4)

    canvas = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    canvas[y0:y1, x0:x1] = resized
    if _border_mean_luma(resized) < 15.0:
        cv2.rectangle(canvas, (x0, y0), (x1 - 1, y1 - 1), HAIRLINE_RGB, 1)
    return canvas, rect


def _resolve_tools(tools: Tools | None) -> Tools:
    return tools if tools is not None else Tools.from_settings(load_settings())


def render_picture(
    plan: dict[str, Any],
    timeline: list[dict[str, Any]],
    resources: dict[str, Any],
    out_mp4: Path,
    *,
    tools: Tools | None = None,
    ctx=None,
    progress_cb: Callable[[float, str], None] | None = None,
    fps: int = FPS,
) -> dict[str, Any]:
    """Render `bti.short/2` silent painting story to H.264 1080x1920 yuv420p (bt709, CRF 16)."""
    t = _resolve_tools(tools)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    partial = out_mp4.with_name(out_mp4.stem + ".partial.mp4")
    partial.unlink(missing_ok=True)

    total_frames = int(timeline[-1]["end_frame"]) if timeline else 0
    if total_frames <= 0:
        raise ShortError("short_render_failed", "No frames to render")

    src_rgb = load_rgb_image(Path(resources["full_image"]))
    src_size = (src_rgb.shape[1], src_rgb.shape[0])
    regions = resources.get("regions") or {}
    heads = resources.get("heads") or {}
    content_box = resources.get("content_box")
    cards_by_id = {c["id"]: c for c in (plan.get("cards") or []) if isinstance(c, dict) and "id" in c}
    warnings: list[dict[str, Any]] = []

    cmd = [
        *t.ffmpeg, "-y", "-v", "error", "-nostdin",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "fast", "-crf", "16",
        "-g", "60", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-an", "-movflags", "+faststart",
        str(partial),
    ]

    gallery_cache: tuple[np.ndarray, tuple[int, int, int, int]] | None = None
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    written = 0
    try:
        for entry in timeline:
            cid = str(entry["id"])
            card = cards_by_id.get(cid, entry)
            mode = str(entry.get("mode") or card.get("mode") or "detail_crop")
            motion = str(entry.get("motion") or card.get("motion") or ("hold" if mode == "full_on_black" else "push_in"))
            n_frames = int(entry["end_frame"]) - int(entry["start_frame"])
            text = str(card.get("text") or entry.get("text") or "")
            lines, font_size = wrap_balanced_lines(text)
            lines_h = _lines_total_height(lines, font_size)

            if mode == "full_on_black":
                if gallery_cache is None:
                    gallery_cache = _prepare_gallery_plate(src_rgb, content_box)
                plate, grect = gallery_cache
                cy = choose_text_y("full_on_black", lines_h, gallery_rect=grect)
                overlay = render_text_overlay(lines, font_size, cy)
                band = _overlay_band(overlay)
                frame_bytes = _blend_band(plate.copy(), band).tobytes()
                for i in range(n_frames):
                    if ctx is not None and ctx.cancelled():
                        raise ShortError("short_render_failed", "Short render cancelled", retry="later")
                    proc.stdin.write(frame_bytes)
                    written += 1
                    if progress_cb is not None and (written % 15 == 0 or written == total_frames):
                        progress_cb(written / total_frames, f"frame {written}/{total_frames}")
            else:
                rname = str(card.get("region") or entry.get("region") or "")
                if rname not in regions:
                    raise ShortError("short_region_missing", f"Unknown region {rname!r} for card {cid}")
                rbox = regions[rname]
                crop0 = compute_detail_crop(rbox, src_size, heads=heads, content_box=content_box, zoom=1.0)
                end_zoom = PUSH_IN_ZOOM if motion == "push_in" else 1.0
                target_px = _box_to_px(rbox, src_size[0], src_size[1])
                crop1 = _safe_push_in_crop(
                    crop0, src_size, heads, end_zoom, content_box=content_box, target_px=target_px
                )
                card_motion = "push_in" if crop1 != crop0 else "hold"

                clipped_start = check_head_clipping(crop0, src_size, heads)
                clipped_end = check_head_clipping(crop1, src_size, heads)
                clipped = sorted(set(clipped_start) | set(clipped_end))
                if clipped:
                    warnings.append({"card": cid, "region": rname, "clipped_heads": clipped})

                focal_vp = _project_box(rbox, src_size, crop0)
                head_vps = [_project_box(hb, src_size, crop0) for hb in heads.values()]
                cy = choose_text_y("detail_crop", lines_h, focal_vp_box=focal_vp, head_vp_boxes=head_vps)
                overlay = render_text_overlay(lines, font_size, cy)
                band = _overlay_band(overlay)

                for i in range(n_frames):
                    if ctx is not None and ctx.cancelled():
                        raise ShortError("short_render_failed", "Short render cancelled", retry="later")
                    u = i / max(1, n_frames - 1) if card_motion == "push_in" and n_frames > 1 else 0.0
                    s = u * u * (3.0 - 2.0 * u)
                    crop = (
                        crop0[0] + (crop1[0] - crop0[0]) * s,
                        crop0[1] + (crop1[1] - crop0[1]) * s,
                        crop0[2] + (crop1[2] - crop0[2]) * s,
                        crop0[3] + (crop1[3] - crop0[3]) * s,
                    )
                    frame = _warp_crop(src_rgb, crop)
                    frame = _blend_band(frame, band)
                    proc.stdin.write(frame.tobytes())
                    written += 1
                    if progress_cb is not None and (written % 15 == 0 or written == total_frames):
                        progress_cb(written / total_frames, f"frame {written}/{total_frames}")

        proc.stdin.close()
        stderr = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")
        rc = proc.wait()
        if rc != 0:
            partial.unlink(missing_ok=True)
            raise ShortError("short_render_failed", f"ffmpeg picture encode failed (exit {rc}): {stderr[-500:]}")
        partial.replace(out_mp4)
        return {
            "path": str(out_mp4),
            "frames": total_frames,
            "duration": total_frames / fps,
            "width": WIDTH,
            "height": HEIGHT,
            "warnings": warnings,
        }
    except ShortError:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            proc.kill()
            proc.wait()
        except OSError:
            pass
        partial.unlink(missing_ok=True)
        raise
    except BaseException as exc:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            proc.kill()
            proc.wait()
        except OSError:
            pass
        partial.unlink(missing_ok=True)
        raise ShortError("short_render_failed", f"Render failed: {exc}") from exc


def mux_video_audio(
    picture_mp4: Path,
    mix_m4a: Path,
    out_mp4: Path,
    *,
    tools: Tools | None = None,
) -> Path:
    """Copy-mux picture.mp4 + mix.m4a without re-encoding either stream."""
    t = _resolve_tools(tools)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        *t.ffmpeg, "-y", "-v", "error", "-nostdin",
        "-i", str(picture_mp4), "-i", str(mix_m4a),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy", "-c:a", "copy",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        out_mp4.unlink(missing_ok=True)
        raise ShortError("short_render_failed", f"Mux failed (exit {res.returncode}): {res.stderr[-400:]}")
    return out_mp4


def verify_video(
    video_path: Path,
    *,
    tools: Tools | None = None,
    min_duration_s: float = 24.0,
    max_duration_s: float = 42.0,
    target_lufs: float = -14.0,
    tol_lufs: float = 0.5,
    max_tp: float = -1.0,
) -> dict[str, Any]:
    """QC verify a finished Short MP4 for streams, frame rate, duration, loudness, and true peak."""
    t = _resolve_tools(tools)
    p = Path(video_path)
    if not p.is_file() or p.stat().st_size <= 0:
        raise ShortError("short_qc_failed", f"Short video file is missing or empty: {p}")

    probe_res = subprocess.run(
        [*t.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(p)],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe_res.returncode != 0:
        raise ShortError("short_qc_failed", f"ffprobe failed: {probe_res.stderr[-300:]}")
    info = json.loads(probe_res.stdout)
    streams = info.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), None)
    aus = next((s for s in streams if s.get("codec_type") == "audio"), None)
    issues: list[str] = []

    if vs is None:
        issues.append("missing video stream")
    else:
        w, h = vs.get("width"), vs.get("height")
        if (w, h) != (WIDTH, HEIGHT):
            issues.append(f"resolution {w}x{h} != {WIDTH}x{HEIGHT}")
        sar = str(vs.get("sample_aspect_ratio") or "")
        if sar and sar not in ("1:1", "0:1", "N/A"):
            issues.append(f"SAR {sar} != 1:1")
        if vs.get("codec_name") != "h264":
            issues.append(f"video codec {vs.get('codec_name')} != h264")
        if vs.get("pix_fmt") != "yuv420p":
            issues.append(f"pix_fmt {vs.get('pix_fmt')} != yuv420p")
        rate_str = str(vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "0/1")
        num, _, den = rate_str.partition("/")
        fps_val = float(num) / max(float(den or 1.0), 1e-6)
        if not (29.5 <= fps_val <= 30.5):
            issues.append(f"fps {fps_val:.2f} outside [29.5, 30.5]")

    if aus is None:
        issues.append("missing audio stream")
    else:
        if aus.get("codec_name") != "aac":
            issues.append(f"audio codec {aus.get('codec_name')} != aac")
        sr = int(aus.get("sample_rate") or 0)
        if sr != 48000:
            issues.append(f"audio sample rate {sr} != 48000")
        ch = int(aus.get("channels") or 0)
        if ch != 2:
            issues.append(f"audio channels {ch} != 2")

    dur = float((info.get("format") or {}).get("duration") or 0.0)
    if not (min_duration_s <= dur <= max_duration_s):
        issues.append(f"duration {dur:.2f}s outside [{min_duration_s}, {max_duration_s}]s")

    ebur_res = subprocess.run(
        [*t.ffmpeg, "-hide_banner", "-nostdin", "-i", str(p), "-map", "0:a:0", "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if ebur_res.returncode != 0:
        issues.append("ffmpeg loudness measurement failed")
        lufs, tp = None, None
    else:
        loud_m = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", ebur_res.stderr)
        peak_m = re.findall(r"\bPeak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", ebur_res.stderr)
        lufs = float(loud_m[-1]) if loud_m else None
        tp = float(peak_m[-1]) if peak_m else None
        if lufs is None or abs(lufs - target_lufs) > tol_lufs:
            issues.append(f"loudness {lufs} LUFS outside {target_lufs} ± {tol_lufs}")
        if tp is None or tp > max_tp:
            issues.append(f"true peak {tp} dBTP exceeds {max_tp}")

    if issues:
        raise ShortError("short_qc_failed", "; ".join(issues))

    return {
        "ok": True,
        "width": WIDTH,
        "height": HEIGHT,
        "duration": round(dur, 4),
        "lufs": lufs,
        "true_peak": tp,
    }


def main(argv: list[str] | None = None) -> int:
    """Worker entrypoint: `python -m bti.shorts.render <render_plan.json>`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m bti.shorts.render <render_plan.json>", file=sys.stderr)
        return 2
    payload = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    res = render_picture(
        payload["plan"],
        payload["timeline"],
        payload["resources"],
        Path(payload["out_mp4"]),
        fps=int(payload.get("fps", FPS)),
    )
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
