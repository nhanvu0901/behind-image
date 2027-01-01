"""Native 1080x1920 vertical renderer, streaming ffmpeg encoder, muxer, and QC verifier for Shorts."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw

from bti.export.render import Tools
from bti.export.settings import load_settings
from bti.visual.animations import common as anim_common
from bti.visual.animations import story_sequence

from .plan import ShortError

WIDTH = 1080
HEIGHT = 1920
FPS = 30

# Safe zone [x0, y0, x1, y1) centered at x=490
SAFE = (90, 270, 890, 1248)
SAFE_X0, SAFE_Y0, SAFE_X1, SAFE_Y1 = SAFE
CENTER_X = 490
SAFE_W = SAFE_X1 - SAFE_X0  # 800 px

# Locked palette (RGB)
IVORY = tuple(int(c) for c in anim_common.PAPER)              # (243, 235, 217)
GOLD = tuple(int(c) for c in story_sequence.BRASS_BRIGHT)     # (212, 181, 112)
INK = (25, 21, 18)

# Layout geometry [x0, y0, x1, y1)
HOOK_HEADLINE_BOX = (90, 270, 890, 470)
HOOK_EVIDENCE_BOX = (90, 470, 890, 980)
CAPTION_BOX = (90, 1000, 890, 1200)
CTA_BOX = (90, 1080, 890, 1240)
SPLIT_A_VP = (0, 0, 1080, 630)
SPLIT_DIVIDER_Y0 = 630
SPLIT_DIVIDER_Y1 = 634
SPLIT_B_VP = (0, 634, 1080, 1460)
ANIM_REF_VP = (90, 270, 890, 620)
ANIM_VID_VP = (0, 656, 1080, 1264)
ANIM_ALT_REF_VP = (90, 270, 890, 376)
ANIM_ALT_VID_VP = (0, 392, 1080, 1000)
FULL_BLEED_FOCAL = (490, 720)

MAX_UPSCALE = 1.35
POINTER_ENTER_S = 0.28
POINTER_EXIT_S = 0.18
CAPTION_FONT_MAX = 76
CAPTION_FONT_MIN = 58
CAPTION_STROKE_PX = 3


def _ss01(t: float, a: float, b: float) -> float:
    return anim_common._ss01(t, a, b)


def _font(kind: str, size: int):
    return anim_common._font(kind, size)


def load_rgb_image(path: Path) -> np.ndarray:
    """Decode a high-resolution RGB uint8 image once."""
    p = Path(path)
    if not p.is_file():
        raise ShortError("short_media_missing", f"Main painting not found: {p}")
    with Image.open(p) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def resolve_box(region: str | list[float] | tuple[float, ...], regions_map: dict[str, tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    """Resolve a region name or normalized box to `(x0, y0, x1, y1)` in `[0, 1]`."""
    if isinstance(region, str):
        if region not in regions_map:
            raise ShortError("short_region_missing", f"Unknown region {region!r}")
        b = regions_map[region]
        return (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    if isinstance(region, (list, tuple)) and len(region) == 4:
        return (float(region[0]), float(region[1]), float(region[2]), float(region[3]))
    raise ShortError("short_region_missing", f"Invalid region spec: {region!r}")


def _box_to_px(box: tuple[float, float, float, float], sw: int, sh: int) -> tuple[float, float, float, float]:
    return (box[0] * sw, box[1] * sh, box[2] * sw, box[3] * sh)


def _clamp_crop(cx0: float, cy0: float, cw: float, ch: float, sw: int, sh: int) -> tuple[float, float, float, float]:
    cw = min(cw, float(sw))
    ch = min(ch, float(sh))
    cx0 = max(0.0, min(float(sw) - cw, cx0))
    cy0 = max(0.0, min(float(sh) - ch, cy0))
    return (cx0, cy0, cx0 + cw, cy0 + ch)


def crop_for_viewport(
    box: tuple[float, float, float, float],
    source_size: tuple[int, int],
    viewport: tuple[int, int, int, int],
    *,
    max_upscale: float = MAX_UPSCALE,
    heads: dict[str, tuple[float, float, float, float]] | None = None,
    zoom: float = 1.0,
    focal: tuple[float, float] | None = None,
) -> tuple[float, float, float, float]:
    """Compute an aspect-correct source pixel crop `(sx0, sy0, sx1, sy1)` clamped to source bounds.

    Enforces `max_upscale` relative to source pixels, optionally places the box center at `focal`
    inside the viewport, and nudges away from cutting through annotated head boxes.
    """
    sw, sh = int(source_size[0]), int(source_size[1])
    vx0, vy0, vx1, vy1 = viewport
    vw = max(1, vx1 - vx0)
    vh = max(1, vy1 - vy0)
    ar = vw / vh

    bx0, by0, bx1, by1 = _box_to_px(box, sw, sh)
    bw = max(1.0, bx1 - bx0)
    bh = max(1.0, by1 - by0)
    fcx = 0.5 * (bx0 + bx1)
    fcy = 0.5 * (by0 + by1)

    # Expand box to match viewport aspect ratio
    if bw / bh > ar:
        cw = bw
        ch = bw / ar
    else:
        ch = bh
        cw = bh * ar

    # Enforce max upscale ceiling (do not crop tighter than vw / max_upscale unless source is smaller)
    min_cw = min(float(sw), vw / max(1.0, float(max_upscale)))
    min_ch = min(float(sh), vh / max(1.0, float(max_upscale)))
    if cw < min_cw or ch < min_ch:
        scale_up = max(min_cw / max(cw, 1e-6), min_ch / max(ch, 1e-6))
        cw *= scale_up
        ch *= scale_up

    # Apply subtle motion zoom (still respecting max_upscale ceiling)
    if zoom > 1.0:
        cand_w = cw / zoom
        cand_h = ch / zoom
        if cand_w >= min_cw and cand_h >= min_ch:
            cw, ch = cand_w, cand_h

    # Ensure crop fits inside source image preserving aspect ratio
    if cw > sw or ch > sh:
        fit = min(sw / max(cw, 1e-6), sh / max(ch, 1e-6))
        cw *= fit
        ch *= fit

    if focal is not None:
        fx_frac = max(0.15, min(0.85, (focal[0] - vx0) / vw))
        fy_frac = max(0.15, min(0.85, (focal[1] - vy0) / vh))
    else:
        fx_frac, fy_frac = 0.5, 0.5

    cx0 = fcx - cw * fx_frac
    cy0 = fcy - ch * fy_frac
    cx0, cy0, cx1, cy1 = _clamp_crop(cx0, cy0, cw, ch, sw, sh)

    # Head-safe nudge: avoid slicing annotated heads across crop edge when shifting fits them
    if heads:
        for _name, hbox in heads.items():
            hx0, hy0, hx1, hy1 = _box_to_px(hbox, sw, sh)
            h_cy = 0.5 * (hy0 + hy1)
            h_cx = 0.5 * (hx0 + hx1)
            # Only protect heads meaningfully near the crop
            if hx1 < cx0 or hx0 > cx1 or hy1 < cy0 or hy0 > cy1:
                continue
            pad_y = max(4.0, 0.12 * (hy1 - hy0))
            if hy0 < cy0 < hy1 and (hy1 - hy0) + 2 * pad_y <= ch and (h_cy - cy0) >= 0:
                cy0 = max(0.0, hy0 - pad_y)
            elif hy0 < cy1 < hy1 and (hy1 - hy0) + 2 * pad_y <= ch:
                cy0 = min(float(sh) - ch, hy1 + pad_y - ch)
            pad_x = max(4.0, 0.10 * (hx1 - hx0))
            if hx0 < cx0 < hx1 and (hx1 - hx0) + 2 * pad_x <= cw and (h_cx - cx0) >= 0:
                cx0 = max(0.0, hx0 - pad_x)
            elif hx0 < cx1 < hx1 and (hx1 - hx0) + 2 * pad_x <= cw:
                cx0 = min(float(sw) - cw, hx1 + pad_x - cw)
            cx0, cy0, cx1, cy1 = _clamp_crop(cx0, cy0, cw, ch, sw, sh)

    return (cx0, cy0, cx1, cy1)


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


def affine_point(
    px: float,
    py: float,
    crop: tuple[float, float, float, float],
    viewport: tuple[int, int, int, int],
) -> tuple[float, float]:
    """Transform a source pixel `(px, py)` into viewport pixel coordinates using the exact crop transform."""
    cx0, cy0, cx1, cy1 = crop
    vx0, vy0, vx1, vy1 = viewport
    sx = (vx1 - vx0) / max(cx1 - cx0, 1e-6)
    sy = (vy1 - vy0) / max(cy1 - cy0, 1e-6)
    return (vx0 + (px - cx0) * sx, vy0 + (py - cy0) * sy)


def _render_crop(src_rgb: np.ndarray, crop: tuple[float, float, float, float], vw: int, vh: int) -> np.ndarray:
    """Sub-pixel accurate crop into `(vh, vw, 3)` RGB uint8 using INTER_AREA (down) or INTER_LANCZOS4 (up)."""
    sh, sw = src_rgb.shape[:2]
    cx0, cy0, cx1, cy1 = crop
    cw = max(1e-3, cx1 - cx0)
    ch = max(1e-3, cy1 - cy0)
    ix0 = max(0, int(math.floor(cx0)))
    iy0 = max(0, int(math.floor(cy0)))
    ix1 = min(sw, max(ix0 + 1, int(math.ceil(cx1))))
    iy1 = min(sh, max(iy0 + 1, int(math.ceil(cy1))))
    sub = src_rgb[iy0:iy1, ix0:ix1]
    scale = max(vw / cw, vh / ch)
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LANCZOS4
    if abs(cx0 - ix0) < 1e-3 and abs(cy0 - iy0) < 1e-3 and abs((ix1 - ix0) - cw) < 1e-3 and abs((iy1 - iy0) - ch) < 1e-3:
        return cv2.resize(sub, (vw, vh), interpolation=interp)
    M = np.array([
        [vw / cw, 0.0, -(cx0 - ix0) * (vw / cw)],
        [0.0, vh / ch, -(cy0 - iy0) * (vh / ch)],
    ], dtype=np.float64)
    return cv2.warpAffine(sub, M, (vw, vh), flags=interp, borderMode=cv2.BORDER_REPLICATE)


def _paste_viewport(canvas: np.ndarray, patch: np.ndarray, viewport: tuple[int, int, int, int]) -> None:
    vx0, vy0, vx1, vy1 = viewport
    canvas[vy0:vy1, vx0:vx1] = patch


def _make_dark_bg(src_rgb: np.ndarray, alpha: float = 0.28) -> np.ndarray:
    """Create a darkened, softly blurred vertical texture from the painting itself."""
    sh, sw = src_rgb.shape[:2]
    crop = crop_for_viewport((0.0, 0.0, 1.0, 1.0), (sw, sh), (0, 0, WIDTH, HEIGHT), max_upscale=4.0)
    bg = _render_crop(src_rgb, crop, WIDTH, HEIGHT)
    bg = cv2.GaussianBlur(bg, (0, 0), sigmaX=18.0, sigmaY=18.0)
    out = np.clip(bg.astype(np.float32) * alpha, 0, 255).astype(np.uint8)
    return out


def _blend_rgba_layer(canvas_rgb: np.ndarray, layer_rgba: np.ndarray, x0: int = 0, y0: int = 0, opacity: float = 1.0) -> None:
    if opacity <= 0.001:
        return
    lh, lw = layer_rgba.shape[:2]
    fx0, fy0 = max(0, x0), max(0, y0)
    fx1, fy1 = min(canvas_rgb.shape[1], x0 + lw), min(canvas_rgb.shape[0], y0 + lh)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    sl_l = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
    sl_c = (slice(fy0, fy1), slice(fx0, fx1))
    alpha = (layer_rgba[sl_l][..., 3:4].astype(np.float32) / 255.0) * float(opacity)
    rgb = layer_rgba[sl_l][..., :3].astype(np.float32)
    dst = canvas_rgb[sl_c].astype(np.float32)
    canvas_rgb[sl_c] = np.clip(dst * (1.0 - alpha) + rgb * alpha, 0, 255).astype(np.uint8)


def _pointer_envelope(t_in_shot: float, shot_dur: float, *, delay: float = 0.0) -> float:
    t0 = delay
    if t_in_shot < t0 or shot_dur <= t0:
        return 0.0
    fin = _ss01(t_in_shot, t0, t0 + POINTER_ENTER_S)
    fout = 1.0 - _ss01(t_in_shot, max(t0 + POINTER_ENTER_S, shot_dur - POINTER_EXIT_S), shot_dur)
    return min(fin, fout)


def draw_pointer(
    frame_rgb: np.ndarray,
    kind: str,
    norm_box: tuple[float, float, float, float],
    source_size: tuple[int, int],
    crop: tuple[float, float, float, float],
    viewport: tuple[int, int, int, int],
    t_in_shot: float,
    shot_dur: float,
    *,
    delay: float = 0.0,
) -> tuple[float, float, float, float] | None:
    """Draw a camera-locked pointer (`circle` or `highlight`) onto `frame_rgb`.

    Returns the transformed screen box `(sx0, sy0, sx1, sy1)` or None when invisible.
    """
    env = _pointer_envelope(t_in_shot, shot_dur, delay=delay)
    if env <= 0.01:
        return None
    bx0, by0, bx1, by1 = _box_to_px(norm_box, source_size[0], source_size[1])
    sx0, sy0 = affine_point(bx0, by0, crop, viewport)
    sx1, sy1 = affine_point(bx1, by1, crop, viewport)
    # Clamp drawing box to viewport bounds
    vx0, vy0, vx1, vy1 = viewport
    if sx1 < vx0 or sx0 > vx1 or sy1 < vy0 or sy0 > vy1:
        return None

    cx, cy = 0.5 * (sx0 + sx1), 0.5 * (sy0 + sy1)
    rx = max(24.0, 0.5 * (sx1 - sx0) * 1.18)
    ry = max(24.0, 0.5 * (sy1 - sy0) * 1.18)
    pad = 28.0
    lx0 = max(vx0, int(math.floor(cx - rx - pad)))
    ly0 = max(vy0, int(math.floor(cy - ry - pad)))
    lx1 = min(vx1, int(math.ceil(cx + rx + pad)))
    ly1 = min(vy1, int(math.ceil(cy + ry + pad)))
    if lx1 <= lx0 or ly1 <= ly0:
        return None

    pw, ph = lx1 - lx0, ly1 - ly0
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    ex0, ey0 = cx - rx - lx0, cy - ry - ly0
    ex1, ey1 = cx + rx - lx0, cy + ry - ly0

    if kind == "circle":
        # Subtle dark backing under 5px gold stroke for legibility over bright snow/highlights
        draw.ellipse((ex0, ey0, ex1, ey1), outline=(*INK, 140), width=9)
        draw.ellipse((ex0, ey0, ex1, ey1), outline=(*GOLD, 255), width=5)
        arr = np.asarray(overlay, dtype=np.uint8)
    else:
        # 15% opacity gold highlight with feathered edge
        draw.ellipse((ex0, ey0, ex1, ey1), fill=(*GOLD, int(round(255 * 0.15))))
        arr = np.asarray(overlay, dtype=np.uint8)
        alpha = cv2.GaussianBlur(arr[..., 3], (0, 0), sigmaX=10.0, sigmaY=10.0)
        arr = arr.copy()
        arr[..., 3] = alpha

    _blend_rgba_layer(frame_rgb, arr, lx0, ly0, opacity=env)
    return (sx0, sy0, sx1, sy1)


def _render_text_block_layer(
    text: str,
    box: tuple[int, int, int, int],
    *,
    font_kind: str = "med",
    max_size: int = 72,
    min_size: int = 44,
    fill: tuple[int, int, int] = IVORY,
    stroke_fill: tuple[int, int, int] = INK,
    stroke_width: int = 3,
    max_lines: int = 2,
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Pre-render centered tracked text strictly bounded inside `box` `(x0, y0, x1, y1)`."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    scratch = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    chosen_size = min_size
    chosen_lines = [text]
    for sz in range(max_size, min_size - 1, -2):
        fnt = _font(font_kind, sz)
        lines = anim_common._wrap_text(scratch, text, fnt, bw - 24)
        line_h = int(round(sz * 1.18))
        total_h = line_h * len(lines)
        if len(lines) <= max_lines and total_h <= bh - 12:
            chosen_size = sz
            chosen_lines = lines
            break
    else:
        fnt = _font(font_kind, min_size)
        chosen_lines = anim_common._wrap_text(scratch, text, fnt, bw - 24)[:max_lines]

    fnt = _font(font_kind, chosen_size)
    layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    line_h = int(round(chosen_size * 1.18))
    total_h = line_h * len(chosen_lines)
    cur_y = max(4, (bh - total_h) // 2)
    min_gx, min_gy, max_gx, max_gy = bw, bh, 0, 0
    for ln in chosen_lines:
        w = draw.textlength(ln, font=fnt)
        tx = (bw - w) / 2.0
        draw.text(
            (tx, cur_y),
            ln,
            font=fnt,
            fill=(*fill, 255),
            stroke_width=stroke_width,
            stroke_fill=(*stroke_fill, 235),
        )
        bb = draw.textbbox((tx, cur_y), ln, font=fnt, stroke_width=stroke_width)
        min_gx = min(min_gx, int(bb[0]))
        min_gy = min(min_gy, int(bb[1]))
        max_gx = max(max_gx, int(bb[2]))
        max_gy = max(max_gy, int(bb[3]))
        cur_y += line_h
    glyph_bounds = (x0 + min_gx, y0 + min_gy, x0 + max_gx, y0 + max_gy)
    return np.asarray(layer, dtype=np.uint8), glyph_bounds


# ---------------------------------------------------------------- captions
def chunk_words(
    words: list[dict[str, Any]],
    *,
    min_chunk: int = 3,
    max_chunk: int = 6,
) -> list[list[dict[str, Any]]]:
    """Group Whisper words into 3-6 word caption chunks preferring punctuation boundaries."""
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in words:
        token = str(w.get("w") or "").strip()
        if not token:
            continue
        cur.append(w)
        ends_strong = token.endswith((".", "!", "?", ";", ":"))
        ends_soft = token.endswith(",")
        if len(cur) >= max_chunk or (ends_strong and len(cur) >= 2) or (ends_soft and len(cur) >= min_chunk):
            chunks.append(cur)
            cur = []
    if cur:
        if len(cur) < min_chunk and chunks and len(chunks[-1]) + len(cur) <= max_chunk:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)
    return chunks


def layout_caption_chunk(
    chunk: list[dict[str, Any]],
    *,
    max_w: int = SAFE_W - 24,
    max_h: int = (CAPTION_BOX[3] - CAPTION_BOX[1]) - 8,
    max_lines: int = 2,
    size_max: int = CAPTION_FONT_MAX,
    size_min: int = CAPTION_FONT_MIN,
) -> dict[str, Any]:
    """Choose the largest EB Garamond Medium size in `[58, 76]` fitting `chunk` in <= 2 lines and `max_h`."""
    scratch = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    tokens = [str(w["w"]).strip() for w in chunk]
    for sz in range(size_max, size_min - 1, -2):
        fnt = _font("med", sz)
        lines: list[list[int]] = []
        cur_idx: list[int] = []
        for idx, tok in enumerate(tokens):
            cand = " ".join(tokens[i] for i in cur_idx + [idx])
            if not cur_idx or scratch.textlength(cand, font=fnt) <= max_w:
                cur_idx.append(idx)
            else:
                lines.append(cur_idx)
                cur_idx = [idx]
        if cur_idx:
            lines.append(cur_idx)
        if len(lines) <= max_lines:
            line_h = int(round(sz * 1.15))
            top_pad = 0
            bot_pad = 0
            for li, line_idxs in enumerate(lines):
                sample = " ".join(tokens[i] for i in line_idxs)
                bb = scratch.textbbox((0, li * line_h), sample, font=fnt, stroke_width=CAPTION_STROKE_PX)
                top_pad = min(top_pad, int(bb[1]))
                bot_pad = max(bot_pad, int(bb[3]))
            if (bot_pad - top_pad) <= max_h:
                return {"size": sz, "lines": lines, "tokens": tokens, "line_h": line_h, "top_off": top_pad, "glyph_h": bot_pad - top_pad}
    # Fallback at min font size keeping at most 2 lines
    half = max(1, len(tokens) // 2)
    lines = [list(range(0, half)), list(range(half, len(tokens)))] if len(tokens) > 1 else [list(range(len(tokens)))]
    line_h = int(round(size_min * 1.15))
    fnt = _font("med", size_min)
    top_pad, bot_pad = 0, 0
    for li, line_idxs in enumerate(lines):
        sample = " ".join(tokens[i] for i in line_idxs)
        bb = scratch.textbbox((0, li * line_h), sample, font=fnt, stroke_width=CAPTION_STROKE_PX)
        top_pad = min(top_pad, int(bb[1]))
        bot_pad = max(bot_pad, int(bb[3]))
    return {"size": size_min, "lines": lines, "tokens": tokens, "line_h": line_h, "top_off": top_pad, "glyph_h": bot_pad - top_pad}


def _caption_gradient_layer(box: tuple[int, int, int, int] = CAPTION_BOX) -> np.ndarray:
    x0, y0, x1, y1 = box
    bh = y1 - y0
    yy = np.linspace(-1.0, 1.0, bh, dtype=np.float32)
    alpha = (1.0 - np.clip(np.abs(yy), 0.0, 1.0) ** 1.8) * 145.0
    grad = np.zeros((bh, WIDTH, 4), dtype=np.uint8)
    grad[..., :3] = INK
    grad[..., 3] = np.clip(alpha[:, None], 0, 255).astype(np.uint8)
    return grad


_CAPTION_GRAD_CACHE: np.ndarray | None = None


def draw_caption(
    frame_rgb: np.ndarray,
    chunk: list[dict[str, Any]],
    active_idx: int,
    *,
    box: tuple[int, int, int, int] = CAPTION_BOX,
    layout_info: dict[str, Any] | None = None,
) -> tuple[int, int, int, int]:
    """Draw a word-synced caption chunk onto `frame_rgb`, returning its canvas glyph bounds."""
    global _CAPTION_GRAD_CACHE
    if _CAPTION_GRAD_CACHE is None:
        _CAPTION_GRAD_CACHE = _caption_gradient_layer(CAPTION_BOX)
    _blend_rgba_layer(frame_rgb, _CAPTION_GRAD_CACHE, 0, box[1])

    info = layout_info or layout_caption_chunk(chunk, max_w=(box[2] - box[0]) - 24, max_h=(box[3] - box[1]) - 8)
    sz = info["size"]
    fnt = _font("med", sz)
    tokens = info["tokens"]
    lines = info["lines"]

    bx0, by0, bx1, by1 = box
    bw, bh = bx1 - bx0, by1 - by0
    layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    space_w = draw.textlength(" ", font=fnt)
    line_h = int(info.get("line_h") or round(sz * 1.15))
    glyph_h = int(info.get("glyph_h") or (line_h * len(lines)))
    top_off = int(info.get("top_off") or 0)
    cur_y = max(4, (bh - glyph_h) // 2 - top_off)

    min_gx, min_gy, max_gx, max_gy = bw, bh, 0, 0
    for line_idxs in lines:
        widths = [draw.textlength(tokens[i], font=fnt) for i in line_idxs]
        line_w = sum(widths) + space_w * max(0, len(line_idxs) - 1)
        cur_x = (bw - line_w) / 2.0
        for i, ww in zip(line_idxs, widths):
            color = GOLD if i == active_idx else IVORY
            draw.text(
                (cur_x, cur_y),
                tokens[i],
                font=fnt,
                fill=(*color, 255),
                stroke_width=CAPTION_STROKE_PX,
                stroke_fill=(*INK, 240),
            )
            bb = draw.textbbox((cur_x, cur_y), tokens[i], font=fnt, stroke_width=CAPTION_STROKE_PX)
            min_gx = min(min_gx, int(bb[0]))
            min_gy = min(min_gy, int(bb[1]))
            max_gx = max(max_gx, int(bb[2]))
            max_gy = max(max_gy, int(bb[3]))
            cur_x += ww + space_w
        cur_y += line_h

    _blend_rgba_layer(frame_rgb, np.asarray(layer, dtype=np.uint8), bx0, by0)
    return (bx0 + min_gx, by0 + min_gy, bx0 + max_gx, by0 + max_gy)


# ---------------------------------------------------------------- scan beam / spotlight helpers
def _apply_scan_beam(frame: np.ndarray, q: float) -> np.ndarray:
    """Subtle bronze emphasis sweep across the painting (never a fake X-ray layer)."""
    if q <= 0.0 or q >= 1.0:
        return frame
    h, w = frame.shape[:2]
    beam_y = q * (h + 260.0) - 130.0
    yy = np.arange(h, dtype=np.float32)
    dist = np.abs(yy - beam_y)
    band = np.clip(1.0 - dist / 120.0, 0.0, 1.0)
    band = band * band * (3.0 - 2.0 * band)
    core = np.clip(1.0 - dist / 18.0, 0.0, 1.0)
    out = frame.astype(np.float32)
    gold_f = np.array(GOLD, dtype=np.float32)
    out += band[:, None, None] * (gold_f[None, None, :] - out) * 0.16
    out += core[:, None, None] * gold_f[None, None, :] * 0.22
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_spotlight(frame: np.ndarray, cx: float, cy: float, rx: float, ry: float, floor: float = 0.28) -> np.ndarray:
    h, w = frame.shape[:2]
    q = 4
    yy, xx = np.mgrid[0:h // q, 0:w // q].astype(np.float32)
    d = np.hypot((xx * q - cx) / max(rx, 1.0), (yy * q - cy) / max(ry, 1.0))
    m = np.clip((d - 0.65) / 0.55, 0.0, 1.0)
    m = m * m * (3.0 - 2.0 * m)
    m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)[..., None]
    gain = 1.0 - (1.0 - floor) * m
    return np.clip(frame.astype(np.float32) * gain, 0, 255).astype(np.uint8)


def _read_video_frame_rgb(cap: cv2.VideoCapture, target_w: int, target_h: int) -> np.ndarray | None:
    ok, bgr = cap.read()
    if not ok or bgr is None:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    sh, sw = rgb.shape[:2]
    if sw == target_w and sh == target_h:
        return rgb
    # Preserve native aspect ratio cleanly (cover without distortion)
    scale = max(target_w / sw, target_h / sh)
    nw, nh = max(target_w, int(round(sw * scale))), max(target_h, int(round(sh * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LANCZOS4
    resized = cv2.resize(rgb, (nw, nh), interpolation=interp)
    x0 = (nw - target_w) // 2
    y0 = (nh - target_h) // 2
    return resized[y0:y0 + target_h, x0:x0 + target_w]


# ---------------------------------------------------------------- shot renderer
class ShortRenderer:
    """Stateful renderer decoding the main painting once and streaming 1080x1920 RGB frames."""

    def __init__(
        self,
        plan: dict[str, Any],
        shot_timings: list[dict[str, Any]],
        words: list[dict[str, Any]],
        resources: dict[str, Any],
        *,
        fps: int = FPS,
        alt_animation_layout: bool = False,
    ):
        self.plan = plan
        self.shot_timings = shot_timings
        self.words = words
        self.resources = resources
        self.fps = fps
        self.alt_animation_layout = alt_animation_layout

        self.src_rgb = load_rgb_image(Path(resources["full_image"]))
        self.src_size = (self.src_rgb.shape[1], self.src_rgb.shape[0])
        self.regions = resources.get("regions") or {}
        self.heads = resources.get("heads") or {}
        self.videos = resources.get("videos") or {}
        self.dark_bg = _make_dark_bg(self.src_rgb, alpha=0.26)

        # Pre-render static text layers
        self.hook_layer, self.hook_bounds = _render_text_block_layer(
            str(plan["hook_text"]),
            HOOK_HEADLINE_BOX,
            font_kind="med",
            max_size=76,
            min_size=50,
            fill=IVORY,
            stroke_fill=INK,
            stroke_width=3,
            max_lines=2,
        )
        self.cta_layer, self.cta_bounds = _render_text_block_layer(
            str(plan["cta_text"]),
            CTA_BOX,
            font_kind="med",
            max_size=72,
            min_size=48,
            fill=GOLD,
            stroke_fill=INK,
            stroke_width=3,
            max_lines=2,
        )

        # Exclude CTA beat words from captions so captions never overlap the CTA card
        cta_beats = set(plan["shots"][-1]["beats"]) if plan["shots"] and plan["shots"][-1]["layout"] == "cta_handoff" else set()
        caption_words = [w for w in words if w.get("beat") not in cta_beats]
        self.chunks = chunk_words(caption_words)
        self.chunk_layouts = [layout_caption_chunk(ch) for ch in self.chunks]
        self.chunk_spans = [(float(ch[0]["s"]), float(ch[-1]["e"])) for ch in self.chunks]
        self.head_warnings: list[dict[str, Any]] = []
        self._caps: dict[int, cv2.VideoCapture] = {}

    def close(self) -> None:
        for cap in self._caps.values():
            cap.release()
        self._caps.clear()

    def _open_video_for_shot(self, shot_idx: int, shot: dict[str, Any]) -> cv2.VideoCapture:
        if shot_idx in self._caps:
            return self._caps[shot_idx]
        media_key = shot.get("media")
        vinfo = self.videos.get(media_key)
        if not vinfo or not vinfo.get("path"):
            raise ShortError("short_media_missing", f"Video asset {media_key!r} is missing")
        cap = cv2.VideoCapture(str(vinfo["path"]))
        if not cap.isOpened():
            raise ShortError("short_media_missing", f"Could not open video asset {media_key!r}")
        media_in = float(shot.get("media_in") or 0.0)
        if media_in > 0.0:
            cap.set(cv2.CAP_PROP_POS_MSEC, media_in * 1000.0)
        self._caps[shot_idx] = cap
        return cap

    def _active_caption(self, t: float) -> tuple[int, int] | None:
        for ci, (s0, s1) in enumerate(self.chunk_spans):
            if s0 - 0.05 <= t <= s1 + 0.12:
                ch = self.chunks[ci]
                active = -1
                for wi, w in enumerate(ch):
                    if float(w["s"]) <= t <= float(w["e"]):
                        active = wi
                        break
                    if float(w["s"]) <= t:
                        active = wi
                return ci, active
        return None

    def _render_hook(self, shot: dict[str, Any], t: float, dur: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
        vp = (0, 0, WIDTH, HEIGHT)
        variant = shot.get("variant") or "hook_scan"
        box_a = resolve_box(shot["region"], self.regions)
        scale_t = min(dur, 5.0) / 5.0

        if variant == "hook_pan":
            if "region_b" in shot and shot["region_b"] is not None:
                box_b = resolve_box(shot["region_b"], self.regions)
            elif shot.get("pointer"):
                box_b = resolve_box(shot["pointer"]["region"], self.regions)
            else:
                dx = min(0.06, box_a[0])
                box_b = (max(0.0, box_a[0] - dx), box_a[1], max(0.05, box_a[2] - dx), box_a[3])
            p = _ss01(t, 0.7 * scale_t, 3.5 * scale_t)
            interp_box = tuple(box_a[i] + (box_b[i] - box_a[i]) * p for i in range(4))
            crop = crop_for_viewport(interp_box, self.src_size, vp, heads=self.heads, focal=FULL_BLEED_FOCAL)  # type: ignore[arg-type]
            frame = _render_crop(self.src_rgb, crop, WIDTH, HEIGHT)
        elif variant == "hook_reveal":
            crop = crop_for_viewport(box_a, self.src_size, vp, heads=self.heads, focal=FULL_BLEED_FOCAL)
            frame = _render_crop(self.src_rgb, crop, WIDTH, HEIGHT)
            px_cx = 0.5 * (box_a[0] + box_a[2]) * self.src_size[0]
            px_cy = 0.5 * (box_a[1] + box_a[3]) * self.src_size[1]
            sx, sy = affine_point(px_cx, px_cy, crop, vp)
            p = _ss01(t, 0.5 * scale_t, 2.5 * scale_t)
            rx = 220.0 + p * 980.0
            ry = 220.0 + p * 1200.0
            if p < 0.99:
                frame = _apply_spotlight(frame, sx, sy, rx, ry, floor=0.28)
        else:
            # hook_scan: clear detail at frame 0 -> subtle sweep -> pointer -> push-in
            push_p = _ss01(t, 3.2 * scale_t, 5.0 * scale_t)
            crop = crop_for_viewport(box_a, self.src_size, vp, heads=self.heads, zoom=1.0 + 0.05 * push_p, focal=FULL_BLEED_FOCAL)
            frame = _render_crop(self.src_rgb, crop, WIDTH, HEIGHT)
            if 0.4 * scale_t <= t <= 2.0 * scale_t:
                q = (t - 0.4 * scale_t) / max(1e-3, 1.6 * scale_t)
                frame = _apply_scan_beam(frame, q)

        if shot.get("pointer"):
            delay = 2.0 * scale_t if variant == "hook_scan" else 0.3 * scale_t
            pbox = resolve_box(shot["pointer"]["region"], self.regions)
            draw_pointer(frame, shot["pointer"]["kind"], pbox, self.src_size, crop, vp, t, dur, delay=delay)

        # Gentle top legibility scrim for hook headline
        scrim = np.zeros((260, WIDTH, 4), dtype=np.uint8)
        scrim[..., :3] = INK
        scrim[..., 3] = (np.linspace(140.0, 0.0, 260, dtype=np.float32)[:, None]).astype(np.uint8)
        _blend_rgba_layer(frame, scrim, 0, HOOK_HEADLINE_BOX[1] - 40)
        _blend_rgba_layer(frame, self.hook_layer, HOOK_HEADLINE_BOX[0], HOOK_HEADLINE_BOX[1])
        return frame, crop

    def _render_full_bleed(self, shot: dict[str, Any], t: float, dur: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
        vp = (0, 0, WIDTH, HEIGHT)
        box = resolve_box(shot["region"], self.regions)
        p = _ss01(t, 0.0, dur)
        zoom = 1.00 + 0.06 * p
        crop = crop_for_viewport(box, self.src_size, vp, heads=self.heads, zoom=zoom, focal=FULL_BLEED_FOCAL)
        frame = _render_crop(self.src_rgb, crop, WIDTH, HEIGHT)
        if shot.get("pointer"):
            pbox = resolve_box(shot["pointer"]["region"], self.regions)
            draw_pointer(frame, shot["pointer"]["kind"], pbox, self.src_size, crop, vp, t, dur)
        return frame, crop

    def _render_evidence_split(self, shot: dict[str, Any], t: float, dur: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
        frame = self.dark_bg.copy()
        p = _ss01(t, 0.0, dur)
        box_a = resolve_box(shot["region"], self.regions)
        box_b = resolve_box(shot["region_b"], self.regions)
        crop_a = crop_for_viewport(box_a, self.src_size, SPLIT_A_VP, heads=self.heads, zoom=1.00 + 0.035 * p)
        crop_b = crop_for_viewport(box_b, self.src_size, SPLIT_B_VP, heads=self.heads, zoom=1.035 - 0.035 * p)
        patch_a = _render_crop(self.src_rgb, crop_a, SPLIT_A_VP[2] - SPLIT_A_VP[0], SPLIT_A_VP[3] - SPLIT_A_VP[1])
        patch_b = _render_crop(self.src_rgb, crop_b, SPLIT_B_VP[2] - SPLIT_B_VP[0], SPLIT_B_VP[3] - SPLIT_B_VP[1])
        _paste_viewport(frame, patch_a, SPLIT_A_VP)
        frame[SPLIT_DIVIDER_Y0:SPLIT_DIVIDER_Y1, :] = GOLD
        _paste_viewport(frame, patch_b, SPLIT_B_VP)
        if shot.get("pointer"):
            pbox = resolve_box(shot["pointer"]["region"], self.regions)
            draw_pointer(frame, shot["pointer"]["kind"], pbox, self.src_size, crop_b, SPLIT_B_VP, t, dur)
        return frame, crop_b

    def _render_animation_showcase(self, shot_idx: int, shot: dict[str, Any], t: float, dur: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
        frame = self.dark_bg.copy()
        ref_vp = ANIM_ALT_REF_VP if self.alt_animation_layout else ANIM_REF_VP
        vid_vp = ANIM_ALT_VID_VP if self.alt_animation_layout else ANIM_VID_VP

        box = resolve_box(shot["region"], self.regions)
        crop = crop_for_viewport(box, self.src_size, ref_vp, heads=self.heads, zoom=1.0 + 0.03 * _ss01(t, 0.0, dur))
        ref_patch = _render_crop(self.src_rgb, crop, ref_vp[2] - ref_vp[0], ref_vp[3] - ref_vp[1])
        _paste_viewport(frame, ref_patch, ref_vp)
        cv2.rectangle(frame, (ref_vp[0], ref_vp[1]), (ref_vp[2] - 1, ref_vp[3] - 1), GOLD, 2)

        cap = self._open_video_for_shot(shot_idx, shot)
        vw, vh = vid_vp[2] - vid_vp[0], vid_vp[3] - vid_vp[1]
        vframe = _read_video_frame_rgb(cap, vw, vh)
        if vframe is None:
            # Hold last valid frame position rather than crashing on 1-frame rounding drift
            pos = max(0, int(cap.get(cv2.CAP_PROP_POS_FRAMES)) - 2)
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            vframe = _read_video_frame_rgb(cap, vw, vh)
            if vframe is None:
                vframe = np.zeros((vh, vw, 3), dtype=np.uint8)
        _paste_viewport(frame, vframe, vid_vp)
        cv2.line(frame, (0, vid_vp[1]), (WIDTH, vid_vp[1]), GOLD, 2)
        cv2.line(frame, (0, vid_vp[3] - 1), (WIDTH, vid_vp[3] - 1), GOLD, 2)
        return frame, crop

    def _render_cta(self, shot: dict[str, Any], t: float, dur: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
        vp = (0, 0, WIDTH, HEIGHT)
        box = resolve_box(shot["region"], self.regions)
        p = _ss01(t, 0.0, dur)
        zoom = 1.05 - 0.05 * p
        crop = crop_for_viewport(box, self.src_size, vp, heads=self.heads, zoom=zoom, focal=FULL_BLEED_FOCAL)
        frame = _render_crop(self.src_rgb, crop, WIDTH, HEIGHT)
        # Darken 35% per spec section 5.2
        frame = np.clip(frame.astype(np.float32) * 0.65, 0, 255).astype(np.uint8)
        _blend_rgba_layer(frame, self.cta_layer, CTA_BOX[0], CTA_BOX[1])
        return frame, crop

    def render_shot_frame(self, shot_idx: int, frame_idx: int) -> np.ndarray:
        """Render one 1080x1920 RGB uint8 frame for `shot_idx` at global `frame_idx`."""
        shot = self.plan["shots"][shot_idx]
        timing = self.shot_timings[shot_idx]
        t_global = frame_idx / self.fps
        t_local = max(0.0, (frame_idx - timing["start_frame"]) / self.fps)
        dur = max(1.0 / self.fps, float(timing["duration_s"]))
        layout = shot["layout"]

        if layout == "hook":
            frame, crop = self._render_hook(shot, t_local, dur)
        elif layout == "full_bleed":
            frame, crop = self._render_full_bleed(shot, t_local, dur)
        elif layout == "evidence_split":
            frame, crop = self._render_evidence_split(shot, t_local, dur)
        elif layout == "animation_showcase":
            frame, crop = self._render_animation_showcase(shot_idx, shot, t_local, dur)
        elif layout == "cta_handoff":
            frame, crop = self._render_cta(shot, t_local, dur)
        else:
            raise ShortError("short_render_failed", f"Unknown layout {layout!r}")

        if frame_idx == timing["start_frame"]:
            clipped = check_head_clipping(crop, self.src_size, self.heads)
            if clipped:
                self.head_warnings.append({"shot": shot_idx, "layout": layout, "clipped_heads": clipped})

        # Word-synced captions (skipped on CTA handoff shot)
        if layout != "cta_handoff":
            act = self._active_caption(t_global)
            if act is not None:
                ci, wi = act
                draw_caption(frame, self.chunks[ci], wi, layout_info=self.chunk_layouts[ci])

        return frame


def _resolve_tools(tools: Tools | None) -> Tools:
    if tools is not None:
        return tools
    return Tools.from_settings(load_settings())


def render_picture(
    plan: dict[str, Any],
    shot_timings: list[dict[str, Any]],
    words: list[dict[str, Any]],
    resources: dict[str, Any],
    out_mp4: Path,
    *,
    tools: Tools | None = None,
    ctx=None,
    progress_cb: Callable[[float, str], None] | None = None,
    fps: int = FPS,
    alt_animation_layout: bool = False,
) -> dict[str, Any]:
    """Stream 1080x1920 RGB24 frames directly into ffmpeg (`libx264 -preset fast -crf 18 -pix_fmt yuv420p`)."""
    t = _resolve_tools(tools)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    partial = out_mp4.with_name(out_mp4.stem + ".partial.mp4")
    partial.unlink(missing_ok=True)

    total_frames = shot_timings[-1]["end_frame"] if shot_timings else 0
    if total_frames <= 0:
        raise ShortError("short_render_failed", "No frames to render")

    cmd = [
        *t.ffmpeg, "-y", "-v", "error", "-nostdin",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an",
        "-movflags", "+faststart",
        str(partial),
    ]

    renderer = ShortRenderer(plan, shot_timings, words, resources, fps=fps, alt_animation_layout=alt_animation_layout)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for si, st in enumerate(shot_timings):
            for fi in range(st["start_frame"], st["end_frame"]):
                if ctx is not None and ctx.cancelled():
                    proc.stdin.close()
                    proc.kill()
                    proc.wait()
                    partial.unlink(missing_ok=True)
                    raise ShortError("short_render_failed", "Short render cancelled", retry="later")
                frame = renderer.render_shot_frame(si, fi)
                proc.stdin.write(frame.tobytes())
                if progress_cb is not None and (fi % 15 == 0 or fi == total_frames - 1):
                    progress_cb((fi + 1) / total_frames, f"frame {fi + 1}/{total_frames}")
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
            "head_warnings": renderer.head_warnings,
        }
    except ShortError:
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
    finally:
        renderer.close()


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
    min_duration_s: float = 35.0,
    max_duration_s: float = 55.0,
    target_lufs: float = -14.0,
    tol_lufs: float = 0.5,
    max_tp: float = -1.0,
) -> dict[str, Any]:
    """QC verify a finished Short MP4 against section 5.1 & section 12 acceptance criteria."""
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
    """Worker entrypoint: `python -m bti.shorts.render <plan_json>`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m bti.shorts.render <render_plan.json>", file=sys.stderr)
        return 2
    payload = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    res = render_picture(
        payload["plan"],
        payload["shot_timings"],
        payload["words"],
        payload["resources"],
        Path(payload["out_mp4"]),
        fps=int(payload.get("fps", FPS)),
        alt_animation_layout=bool(payload.get("alt_animation_layout", False)),
    )
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
