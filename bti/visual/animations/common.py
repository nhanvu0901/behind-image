"""Shared constants, image/typography helpers, context model, and clip encoding template."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import math
from pathlib import Path
import re
import subprocess
from typing import Callable, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bti.engine.vfx import bundled_font_path

logger = logging.getLogger(__name__)

W, H = 1920, 1080
FPS = 30
MIN_DURATION_S = 6.0
MAX_DURATION_S = 60.0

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


def _fade_in(t: float, duration_s: float, max_fade_s: float = 0.45, share: float = 0.15) -> float:
    """Smooth fade-in at clip start; keeps the final frame at full brightness (no fade-to-black)."""
    return _ss01(t, 0.0, min(max_fade_s, duration_s * share))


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


@dataclass(frozen=True)
class AnimationTimeline:
    """Exact word-synced 3-act timing derived from ``timing.json`` (excluding end cushion)."""

    content_s: float
    act_starts_s: tuple[float, float, float]


@dataclass(frozen=True)
class AnimationContext:
    """Immutable inputs passed to every animation style renderer."""

    spec: dict
    duration_s: float
    out_path: Path
    project_dir: Path
    main_image: Path | None = None
    pool_images: list[Path] | None = None
    main_heads: Sequence[tuple[float, float, float, float]] | None = None
    use_real_models: bool = False
    plates: list[Path] | None = None
    timeline: AnimationTimeline | None = None


StyleRenderer = Callable[[AnimationContext], Path]


def render_clip(
    ctx: AnimationContext,
    raw_frame_fn: Callable[[float, float, int], np.ndarray],
    *,
    vignette: np.ndarray | None = None,
    fade_max_s: float = 0.45,
    fade_share: float = 0.15,
) -> Path:
    """Apply optional vignette, start fade-in, uint8 clipping, and encode MP4 frames."""

    def frame_fn(t: float, u: float, fi: int) -> np.ndarray:
        frame = raw_frame_fn(t, u, fi)
        if vignette is not None:
            frame = frame * vignette
        fade = _fade_in(t, ctx.duration_s, fade_max_s, fade_share)
        return np.clip(frame * fade, 0.0, 255.0).astype(np.uint8)

    return _write_frames(ctx.out_path, ctx.duration_s, frame_fn)
