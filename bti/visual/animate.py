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
from typing import Callable, Iterable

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
# Style 1: archival_print (100% English antique newspaper / broadside with crimson ink sweep)
# ---------------------------------------------------------------------------------------------
def _render_archival_print(spec: dict, duration_s: float, out_path: Path) -> Path:
    PW, PH = 2200, 1400
    img = Image.fromarray(_make_paper(PW, PH, seed=11, grain_std=3.0)).convert("RGBA")
    d = ImageDraw.Draw(img)

    title = _clean_text(spec.get("title"), "Historical Record")
    subtitle = _clean_text(spec.get("subtitle"), "Archival Account")
    scene = _clean_text(spec.get("scene"), "")
    raw_lines = [_clean_text(x) for x in (spec.get("lines") or []) if _clean_text(x)]
    if not raw_lines:
        raw_lines = [scene] if scene else [f"{title}.", f"Recorded in {subtitle}."]
    raw_lines = raw_lines[:3]
    highlight_phrase = _clean_text(spec.get("highlight"), "")

    # Fonts (EB Garamond only)
    f_mast = _font("med", 82 if len(title) <= 26 else 64 if len(title) <= 38 else 52)
    f_sub = _font("reg", 29)
    f_head = _font("med", 48)
    f_deck = _font("ital", 34)
    f_body = _font("reg", 30)
    f_label = _font("med", 24)
    f_small = _font("ital", 25)

    # Outer antique double border
    m = 72
    d.rectangle([m, m, PW - m, PH - m], outline=(*INK, 195), width=3)
    d.rectangle([m + 10, m + 10, PW - m - 10, PH - m - 10], outline=(*INK, 115), width=1)

    # Masthead (100% English!)
    mast_text = title.upper()
    track = 9 if len(mast_text) <= 24 else 5 if len(mast_text) <= 36 else 2
    _centered_tracked(d, mast_text, f_mast, PW / 2.0, 108, (*INK, 242), track=track)

    d.line([(m + 42, 224), (PW - m - 42, 224)], fill=(*INK, 215), width=3)
    d.line([(m + 42, 232), (PW - m - 42, 232)], fill=(*INK, 120), width=1)
    d.text((m + 54, 244), subtitle.upper(), font=f_sub, fill=(*INK_LIGHT, 235))
    right_lbl = "ARCHIVE EDITION"
    rw = d.textlength(right_lbl, font=f_sub)
    d.text((PW - m - 54 - rw, 244), right_lbl, font=f_sub, fill=(*INK_LIGHT, 235))
    d.line([(m + 42, 292), (PW - m - 42, 292)], fill=(*INK, 200), width=2)

    # Two-column balanced editorial broadside + right summary panel
    col_top = 336
    col_bot = PH - m - 44
    left_x, left_w = m + 56, 1180
    right_x, right_w = left_x + left_w + 74, PW - (m + 56) - (left_x + left_w + 74)
    d.line([(left_x + left_w + 37, col_top), (left_x + left_w + 37, col_bot)], fill=(*INK, 115), width=1)

    # Headline & deck across left column
    head_lines = _wrap_text(d, title, f_head, left_w - 20)[:2]
    y = col_top + 12
    headline_boxes: list[tuple[int, int, int, int]] = []
    for hl in head_lines:
        tw = d.textlength(hl, font=f_head)
        d.text((left_x, y), hl, font=f_head, fill=(*INK, 245))
        headline_boxes.append((int(left_x - 6), int(y - 2), int(left_x + tw + 10), int(y + 60)))
        y += 64

    deck_lines = _wrap_text(d, subtitle, f_deck, left_w - 20)[:2]
    y += 6
    for dl in deck_lines:
        d.text((left_x, y), dl, font=f_deck, fill=(*INK_MID, 225))
        y += 46
    y += 12
    d.line([(left_x, y), (left_x + left_w, y)], fill=(*INK, 145), width=2)
    y += 38

    # Main English body lines (record highlight target boxes accurately)
    line_boxes: list[tuple[int, int, int, int]] = []
    highlight_boxes: list[tuple[int, int, int, int]] = []
    hp_low = highlight_phrase.casefold() if highlight_phrase else ""

    for idx, sentence in enumerate(raw_lines):
        wrapped = _wrap_text(d, sentence, f_body, left_w - 16)
        for wl in wrapped:
            if y > col_bot - 60:
                break
            tw = d.textlength(wl, font=f_body)
            d.text((left_x, y), wl, font=f_body, fill=(*INK, 232))
            box = (int(left_x - 6), int(y - 3), int(left_x + tw + 8), int(y + 40))
            line_boxes.append(box)
            if hp_low:
                wl_low = wl.casefold()
                pos = wl_low.find(hp_low)
                if pos >= 0:
                    px0 = left_x + d.textlength(wl[:pos], font=f_body)
                    px1 = left_x + d.textlength(wl[:pos + len(highlight_phrase)], font=f_body)
                    highlight_boxes.append((int(px0 - 5), int(y - 3), int(px1 + 7), int(y + 40)))
            y += 48
        y += 30

    # Right column: Historical Dispatch context + crimson framed summary callout
    ry = col_top + 16
    d.text((right_x, ry), "HISTORICAL RECORD", font=f_label, fill=(*CRIMSON, 235))
    ry += 40
    d.line([(right_x, ry), (right_x + 210, ry)], fill=(*CRIMSON, 190), width=2)
    ry += 28
    note_text = scene if scene and scene != raw_lines[0] else subtitle
    for nl in _wrap_text(d, note_text, f_small, right_w - 16)[:6]:
        d.text((right_x, ry), nl, font=f_small, fill=(*INK_MID, 225))
        ry += 38

    # Callout box in lower-right column
    call_text = highlight_phrase or raw_lines[0]
    call_lines = _wrap_text(d, call_text, f_deck, right_w - 58)[:4]
    box_y0 = max(ry + 36, col_top + 230)
    box_h = 110 + len(call_lines) * 46
    box_y1 = min(col_bot - 16, box_y0 + box_h)
    box_rect = (int(right_x), int(box_y0), int(right_x + right_w - 8), int(box_y1))
    d.text((right_x + 26, box_y0 + 24), "KEY EXCERPT", font=f_label, fill=(*CRIMSON, 230))
    cy_txt = box_y0 + 70
    for cl in call_lines:
        if cy_txt > box_y1 - 36:
            break
        d.text((right_x + 26, cy_txt), cl, font=f_deck, fill=(*INK, 240))
        cy_txt += 44

    # Delicate rule at footer
    d.line([(left_x, col_bot - 18), (left_x + left_w, col_bot - 18)], fill=(*INK, 90), width=1)
    d.text((left_x, col_bot - 10), "Primary Historical Text", font=_font("ital", 20), fill=(*INK_LIGHT, 200))

    sheet_np = np.asarray(img.convert("RGB"), dtype=np.float32)

    # Targets to sweep with crimson ink highlighter
    sweep_targets: list[tuple[tuple[int, int, int, int], float, float, float]] = []
    if headline_boxes:
        sweep_targets.append((headline_boxes[0], 0.14, 0.28, 0.14))
    if highlight_boxes:
        for i, hb in enumerate(highlight_boxes[:3]):
            a = 0.32 + i * 0.14
            sweep_targets.append((hb, a, min(0.84, a + 0.16), 0.24))
    elif line_boxes:
        picks = [line_boxes[0]]
        if len(line_boxes) >= 3:
            picks.append(line_boxes[len(line_boxes) // 2])
        if len(line_boxes) >= 5:
            picks.append(line_boxes[-1])
        for i, lb in enumerate(picks):
            a = 0.32 + i * 0.16
            sweep_targets.append((lb, a, min(0.84, a + 0.16), 0.22))

    # Precompute dark museum desk backdrop + vignette
    desk = np.full((H, W, 3), (38, 32, 27), dtype=np.float32)
    vig = _vignette(strength=0.34, floor=0.55)
    paper_mask_full = np.full((PH, PW), 255, dtype=np.uint8)
    tint_c = np.array(CRIMSON, dtype=np.float32)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        page = sheet_np.copy()
        for box, a, b, alpha in sweep_targets:
            p = _ss01(u, a, b)
            if p <= 0.0:
                continue
            x0, y0, x1, y1 = box
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(PW, x1), min(PH, y1)
            xe = int(x0 + (x1 - x0) * p)
            if xe > x0 and y1 > y0:
                page[y0:y1, x0:xe] = page[y0:y1, x0:xe] * (1.0 - alpha) + tint_c * alpha
                uy0 = max(0, y1 - 4)
                page[uy0:y1, x0:xe] = page[uy0:y1, x0:xe] * 0.15 + tint_c * 0.85

        # Animated crimson ink border tracing around the key excerpt callout box
        p_box = _ss01(u, 0.62, 0.86)
        if p_box > 0.0:
            bx0, by0, bx1, by1 = box_rect
            page_u8 = np.clip(page, 0, 255).astype(np.uint8)
            segs = [((bx0, by0), (bx1, by0)), ((bx1, by0), (bx1, by1)), ((bx1, by1), (bx0, by1)), ((bx0, by1), (bx0, by0))]
            seg_p = p_box * 4.0
            for idx, (p0, p1) in enumerate(segs):
                sp = min(1.0, max(0.0, seg_p - idx))
                if sp > 0.0:
                    ex = int(p0[0] + (p1[0] - p0[0]) * sp)
                    ey = int(p0[1] + (p1[1] - p0[1]) * sp)
                    cv2.line(page_u8, p0, (ex, ey), CRIMSON, 4, cv2.LINE_AA)
            page = page_u8.astype(np.float32)

        enter = _ss01(u, 0.0, 0.18)
        move = _ss01(u, 0.06, 0.96)
        cx = 1100.0
        cy = 678.0 - 24.0 * move + (1.0 - enter) * 110.0
        zoom = 0.74 + 0.07 * move
        angle_deg = -1.6 * (1.0 - move) + 0.25 * move

        M = cv2.getRotationMatrix2D((cx, cy), angle_deg, zoom)
        M[0, 2] += W / 2.0 - cx
        M[1, 2] += H / 2.0 - cy
        warped = cv2.warpAffine(np.clip(page, 0, 255).astype(np.uint8), M, (W, H),
                                flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(38, 32, 27))
        mask = cv2.warpAffine(paper_mask_full, M, (W, H),
                              flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

        sh = cv2.GaussianBlur(np.roll(mask, 16, axis=0), (31, 31), 12).astype(np.float32) / 255.0
        bg = desk * (1.0 - 0.55 * sh[..., None])
        am = (mask.astype(np.float32) / 255.0)[..., None]
        frame = (bg * (1.0 - am) + warped.astype(np.float32) * am) * vig
        fade = _ss01(t, 0.0, min(0.45, duration_s * 0.15)) * (1.0 - _ss01(t, duration_s - min(0.45, duration_s * 0.15), duration_s))
        return np.clip(frame * fade, 0, 255).astype(np.uint8)

    return _write_frames(out_path, duration_s, frame_fn)


# ---------------------------------------------------------------------------------------------
# Style 2: etching_cutout (2.5D Museum Etching Cutout Stage — agy Cách A + procedural fallback)
# ---------------------------------------------------------------------------------------------
def _extract_white_bg_sprite(rgb: np.ndarray, target_w: int) -> np.ndarray:
    """Flood-fill outer near-white background cleanly, tint warmly to parchment, return RGBA uint8."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    near_white = (gray >= 238).astype(np.uint8) * 255
    ff = near_white.copy()
    mask = np.zeros((h + 2, w + 2), np.uint8)
    for sx, sy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)):
        if ff[sy, sx] == 255:
            cv2.floodFill(ff, mask, (sx, sy), 128)
    fg_mask = 255 - (ff == 128).astype(np.uint8) * 255
    alpha = cv2.GaussianBlur(fg_mask.astype(np.float32), (3, 3), 0.9)
    alpha = np.clip((alpha - 26.0) * (255.0 / 229.0), 0, 255).astype(np.uint8)
    ys, xs = np.where(alpha > 12)
    if len(ys) < 10 or len(xs) < 10:
        alpha = np.full((h, w), 255, dtype=np.uint8)
        y0, y1, x0, x1 = 0, h, 0, w
    else:
        pad = 8
        y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad)
        x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad)
    rgba = np.dstack([rgb[y0:y1, x0:x1], alpha[y0:y1, x0:x1]])
    rf = rgba[..., :3].astype(np.float32)
    rf[..., 0] *= 0.99
    rf[..., 1] *= 0.96
    rf[..., 2] *= 0.90
    rgba[..., :3] = np.clip(rf, 0, 255).astype(np.uint8)
    scale = target_w / max(1, rgba.shape[1])
    th = max(2, int(round(rgba.shape[0] * scale)))
    return cv2.resize(rgba, (target_w, th), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC)


def _try_generate_agy_etching_plates(spec: dict, work_dir: Path, *, timeout_s: int = 90) -> list[Path]:
    """Best-effort single bounded agy call to generate 2–3 layered etching plates (Cách A)."""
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
        f"Generate 3 image files inside {plates_dir} named bg.png (landscape sky/backdrop, 16:9), "
        f"mid.png (main subject isolated on pure white #FFFFFF background), and fg.png (secondary "
        f"foreground figure/element isolated on pure white #FFFFFF background). "
        f"Scene: {scene_desc}. "
        f"Strict style for ALL 3 plates: {FIXED_STYLE_BLOCK}"
    )
    try:
        subprocess.run(
            [agy_bin, "-p", prompt],
            cwd=str(work_dir),
            timeout=timeout_s,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception as exc:
        logger.warning("etching_cutout agy plate generation skipped: %s", exc)
        return []
    found: list[Path] = []
    for name in ("bg", "mid", "fg"):
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = plates_dir / f"{name}{ext}"
            if cand.is_file() and cand.stat().st_size > 4096:
                found.append(cand)
                break
    return found if len(found) >= 2 else []


def _make_cutout_plate_rgba(rgb: np.ndarray, target_w: int, target_h: int, *, seed: int = 23) -> np.ndarray:
    """Turn an artwork crop into a soft-deckled copperplate etching plate with alpha & ink border."""
    crop = _cover_resize(rgb, target_w, target_h, focus_x=0.5, focus_y=0.45)
    sketch = _make_copperplate_sketch(crop, seed=seed, crosshatch=True, slate_wash=0.14)
    # Soft parchment mat border + fine sepia ink engraving rule
    pad = 16
    tw, th = target_w + 2 * pad, target_h + 2 * pad
    plate = _make_paper(tw, th, seed=seed + 3, grain_std=2.4).astype(np.float32)
    plate[pad:pad + target_h, pad:pad + target_w] = sketch
    pu8 = np.clip(plate, 0, 255).astype(np.uint8)
    cv2.rectangle(pu8, (pad, pad), (pad + target_w - 1, pad + target_h - 1), INK, 2, cv2.LINE_AA)
    cv2.rectangle(pu8, (pad - 6, pad - 6), (pad + target_w + 5, pad + target_h + 5), INK_MID, 1, cv2.LINE_AA)

    # Organic deckled alpha mask along outer edge
    mask = np.full((th, tw), 255, dtype=np.uint8)
    rng = np.random.default_rng(seed + 11)
    edge_noise = cv2.resize(rng.integers(-3, 4, (max(4, th // 16), max(4, tw // 16))).astype(np.float32), (tw, th))
    yy, xx = np.mgrid[0:th, 0:tw]
    margin = 3.0 + edge_noise
    inside = (xx >= margin) & (xx < tw - margin) & (yy >= margin) & (yy < th - margin)
    mask[~inside] = 0
    mask = cv2.GaussianBlur(mask, (5, 5), 1.0)
    return np.dstack([pu8, mask])


def _paste_rgba(canvas: np.ndarray, sprite: np.ndarray, cx: float, cy: float, angle_deg: float, scale: float = 1.0, shadow_alpha: float = 0.22) -> None:
    sh, sw = sprite.shape[:2]
    M = cv2.getRotationMatrix2D((sw / 2.0, sh / 2.0), angle_deg, scale)
    M[0, 2] += cx - sw / 2.0
    M[1, 2] += cy - sh / 2.0
    warped = cv2.warpAffine(sprite, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    a = warped[..., 3:4].astype(np.float32) / 255.0
    if shadow_alpha > 0.0:
        sh_a = cv2.GaussianBlur(np.roll(warped[..., 3], 10, axis=0), (19, 19), 6).astype(np.float32) / 255.0
        canvas *= (1.0 - shadow_alpha * sh_a[..., None])
    canvas[:] = canvas * (1.0 - a) + warped[..., :3].astype(np.float32) * a


def _draw_wave_strip(canvas: np.ndarray, base_y: float, phase: float, amp: float, freq: float, color: tuple[int, int, int], alpha: float) -> None:
    xs = np.arange(0, W + 8, 8, dtype=np.float32)
    ys = (
        base_y
        + amp * np.sin(xs * freq + phase)
        + (amp * 0.42) * np.sin(xs * freq * 2.1 - phase * 1.35)
        + (amp * 0.22) * np.cos(xs * freq * 0.58 + phase * 0.65)
    )
    pts = np.vstack([np.column_stack([xs, ys]), np.array([[W, H], [0, H]], dtype=np.float32)]).astype(np.int32)
    mask = np.zeros((H, W), dtype=np.uint8)
    cv2.fillPoly(mask, [pts], 255)
    yy = np.arange(H, dtype=np.float32)[:, None]
    grad = np.clip((yy - (base_y - amp)) / max(1.0, H - base_y + amp), 0.0, 1.0)
    col = np.array(color, dtype=np.float32)[None, None, :] * (1.0 - 0.14 * grad[..., None])
    mf = (mask.astype(np.float32) / 255.0)[..., None] * alpha
    canvas[:] = canvas * (1.0 - mf) + col * mf
    tmp = np.clip(canvas, 0, 255).astype(np.uint8)
    crest = np.column_stack([xs, ys]).astype(np.int32).reshape(-1, 1, 2)
    cv2.polylines(tmp, [crest], False, INK, 2, cv2.LINE_AA)
    crest2 = np.column_stack([xs, ys + 12.0 + 2.5 * np.sin(xs * freq * 1.6 + phase)]).astype(np.int32).reshape(-1, 1, 2)
    cv2.polylines(tmp, [crest2], False, (84, 98, 96), 1, cv2.LINE_AA)
    canvas[:] = tmp.astype(np.float32)


def _render_etching_cutout(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None,
    pool_images: list[Path] | None,
    use_real_models: bool,
) -> Path:
    agy_plates: list[Path] = []
    td_obj = tempfile.TemporaryDirectory(prefix="bti-etch-")
    try:
        if use_real_models:
            agy_plates = _try_generate_agy_etching_plates(spec, Path(td_obj.name))

        BGW, BGH = 2160, 1215
        if len(agy_plates) >= 2:
            bg_rgb = _load_rgb(agy_plates[0])
            bg_full = _cover_resize(bg_rgb, BGW, BGH).astype(np.float32) if bg_rgb is not None else _make_paper(BGW, BGH, seed=41).astype(np.float32)
            sprites = []
            widths = (680, 620)
            for idx, p in enumerate(agy_plates[1:3]):
                srgb = _load_rgb(p)
                if srgb is not None:
                    sprites.append(_extract_white_bg_sprite(srgb, widths[idx]))
            use_agy_sprites = bool(sprites)
        else:
            use_agy_sprites = False
            srcs = _resolve_artwork_sources(spec, main_image, pool_images, min_count=2, max_count=3)
            bg_crop = _cover_resize(srcs[0][0], BGW, BGH)
            bg_sketch = _make_copperplate_sketch(bg_crop, seed=41, crosshatch=False, slate_wash=0.22)
            # Soften backdrop for aerial perspective
            bg_full = cv2.GaussianBlur(bg_sketch, (17, 17), 4.0) * 0.68 + PAPER_F[None, None, :] * 0.32
            sprites = []
            if len(srcs) >= 1:
                sprites.append(_make_cutout_plate_rgba(srcs[0][0], 660, 480, seed=53))
            if len(srcs) >= 2:
                sprites.append(_make_cutout_plate_rgba(srcs[1][0], 560, 430, seed=67))
    finally:
        td_obj.cleanup()

    vig = _vignette(strength=0.26, floor=0.65)
    title = _clean_text(spec.get("title"), "")
    subtitle = _clean_text(spec.get("subtitle"), "")

    # Pre-render delicate museum engraving border & subtle corner header plate
    border_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border_img)
    bd.rectangle([28, 28, W - 28, H - 28], outline=(*INK, 150), width=2)
    bd.rectangle([38, 38, W - 38, H - 38], outline=(*INK, 90), width=1)
    if title:
        ft = _font("ital", 28)
        fs = _font("reg", 19)
        tw = max(bd.textlength(title, font=ft), bd.textlength(subtitle, font=fs) if subtitle else 0) + 56
        bh = 82 if subtitle else 54
        bx0, by0 = 60, 52
        bd.rectangle([bx0, by0, bx0 + tw, by0 + bh], fill=(*PAPER, 232), outline=(*INK, 145), width=1)
        bd.line([(bx0 + 18, by0 + 48), (bx0 + 82, by0 + 48)], fill=(*CRIMSON, 210), width=2)
        bd.text((bx0 + 18, by0 + 10), title, font=ft, fill=(*INK, 240))
        if subtitle:
            bd.text((bx0 + 18, by0 + 54), subtitle, font=fs, fill=(*INK_MID, 225))
    border_np = np.asarray(border_img, dtype=np.float32)
    border_a = border_np[..., 3:4] / 255.0
    border_rgb = border_np[..., :3]

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        # Far plane: slow parallax pan
        bx = int(round(30 + 190 * _ss01(u, 0.0, 1.0)))
        by = int(round(25 + 65 * _ss01(u, 0.0, 1.0)))
        frame = bg_full[by:by + H, bx:bx + W].copy()

        # Midground atmospheric wash band
        _draw_wave_strip(frame, base_y=842, phase=t * 0.95, amp=11.0, freq=0.0046, color=SLATE_LIGHT, alpha=0.52)

        # Midground & foreground 2.5D cutout parallax layers
        drift = _ss01(u, 0.0, 1.0)
        if len(sprites) >= 1:
            if use_agy_sprites:
                cx1 = 620.0 - 95.0 * drift + 8.0 * math.sin(t * 1.1)
                cy1 = 665.0 + 10.0 * math.sin(t * 1.5 + 0.4)
                ang1 = 1.6 * math.sin(t * 1.2)
            else:
                cx1 = 610.0 - 70.0 * drift + 6.0 * math.sin(t * 0.85)
                cy1 = 505.0 + 9.0 * math.sin(t * 1.15)
                ang1 = -2.1 + 0.8 * math.sin(t * 0.7)
            _paste_rgba(frame, sprites[0], cx1, cy1, ang1, scale=1.0 + 0.03 * drift, shadow_alpha=0.22)

        if len(sprites) >= 2:
            if use_agy_sprites:
                cx2 = 1280.0 + 135.0 * drift + 10.0 * math.sin(t * 1.3 + 1.1)
                cy2 = 715.0 + 9.0 * math.sin(t * 1.7 + 1.3)
                ang2 = -1.4 * math.sin(t * 1.35 + 0.6)
            else:
                cx2 = 1295.0 + 65.0 * drift + 7.0 * math.cos(t * 0.95)
                cy2 = 570.0 + 10.0 * math.sin(t * 1.25 + 1.2)
                ang2 = 1.8 - 0.7 * math.sin(t * 0.8 + 0.5)
            _paste_rgba(frame, sprites[1], cx2, cy2, ang2, scale=1.0 + 0.05 * drift, shadow_alpha=0.25)

        # Foreground paper-cut slate-teal atmospheric mist/wave strips
        _draw_wave_strip(frame, base_y=902, phase=-t * 1.25 + 1.2, amp=13.0, freq=0.0041, color=(150, 178, 176), alpha=0.72)
        _draw_wave_strip(frame, base_y=965, phase=t * 1.65 + 2.5, amp=15.0, freq=0.0036, color=SLATE_DARK, alpha=0.86)

        frame = frame * (1.0 - border_a) + border_rgb * border_a
        frame *= vig
        fade = _ss01(t, 0.0, min(0.45, duration_s * 0.15)) * (1.0 - _ss01(t, duration_s - min(0.45, duration_s * 0.15), duration_s))
        return np.clip(frame * fade, 0, 255).astype(np.uint8)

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
) -> Path:
    srcs = _resolve_artwork_sources(spec, main_image, pool_images, min_count=1, max_count=1)
    CW, CH = 2120, 1192
    oil = _cover_resize(srcs[0][0], CW, CH, focus_x=0.5, focus_y=0.38).astype(np.float32)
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
    scene = _clean_folio_text(spec.get("scene"))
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
        _draw_minimal_text_page(l2, subtitle or title, "", extra_lines[1] if len(extra_lines) > 1 else scene)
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
    use_real_models: bool = False,
    min_duration_s: float = MIN_DURATION_S,
) -> Path:
    """Render one bespoke 1080p @ 30fps H.264 animation clip for the given visual-script spec."""
    _ = project_dir  # reserved for caching / future asset lookups
    style = str(spec.get("style") or "").strip()
    dur = clamp_duration(duration_s, min_duration_s=min_duration_s, max_duration_s=MAX_DURATION_S)
    out_path = Path(out_path)

    if style == "archival_print":
        return _render_archival_print(spec, dur, out_path)
    if style == "etching_cutout":
        return _render_etching_cutout(
            spec, dur, out_path,
            main_image=main_image, pool_images=pool_images, use_real_models=use_real_models,
        )
    if style == "gallery_wall":
        return _render_gallery_wall(spec, dur, out_path, main_image=main_image, pool_images=pool_images)
    if style == "ink_to_oil":
        return _render_ink_to_oil(spec, dur, out_path, main_image=main_image, pool_images=pool_images)
    if style == "sketchbook_folio":
        return _render_sketchbook_folio(spec, dur, out_path, main_image=main_image, pool_images=pool_images)
    raise ValueError(f"Unsupported animation style: {style!r} (expected one of {', '.join(SUPPORTED_STYLES)})")
