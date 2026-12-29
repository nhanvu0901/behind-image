"""Unified 3-act cinematic story-sequence engine for all 5 narrative animation styles.

Nano Banana illustrates 3 complete, coherent 16:9 scenes (one per narrative beat).
Python owns the visual direction, restrained camera motion, style-authentic reveals,
transitions, lighting, texture, exact word-synced act timing, and high-contrast
museum caption rail.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import tempfile

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .common import (
    AnimationContext,
    H,
    INK,
    PAPER,
    W,
    _clean_text,
    _cover_resize,
    _font,
    _head_safe_cover_resize,
    _make_paper,
    _resolve_artwork_sources,
    _ss01,
    logger,
    render_clip,
)
from .story_plates import (
    act_plates_cache_dir,
    beats_of,
    generate_act_plates,
    validate_act_plates,
)

# Viewport + museum caption rail geometry (1920 x 1080)
VIEW_H = 904
RAIL_Y = VIEW_H
RAIL_H = H - VIEW_H  # 176 px

# Palette constants (RGB)
RAIL_DARK_BG = (29, 22, 17)         # #1D1611 obsidian
RAIL_LIGHT_BG = PAPER               # #F3EBD9 warm cotton parchment
RAIL_DARK_TEXT = PAPER              # #F3EBD9 ivory
RAIL_LIGHT_TEXT = INK               # #3B2F26 iron-gall sepia
RAIL_DARK_SUB = (206, 188, 152)     # muted warm brass/parchment
RAIL_LIGHT_SUB = (114, 96, 76)      # muted iron-gall sepia
BRASS_RULE = (161, 138, 89)         # #A18A59 aged brass
BRASS_BRIGHT = (212, 181, 112)
BRASS_DIM_DARK = (92, 76, 52)
BRASS_DIM_LIGHT = (196, 180, 152)

TRANSITION_S = 0.35
CAPTION_FADE_S = 0.22
OVERSCAN_W = 2048
OVERSCAN_H = 964


@dataclass(frozen=True)
class StyleTreatment:
    """Visual, typographic, framing, and motion treatment for one narrative style."""

    style: str
    style_direction: str
    rail_dark: bool
    border_mode: str    # "theatre_proscenium" | "manuscript_gold" | "clockwork_brass" | "shadow_velvet" | "woodcut_press"
    reveal_mode: str    # "curtain_stage" | "ink_watercolor" | "engraving_wash" | "amber_shadow" | "woodcut_hatch"
    # 3 tuples: (zoom0, zoom1, pan_x_frac, pan_y_frac) per act; restrained 3-5% motion.
    camera_moves: tuple[tuple[float, float, float, float], tuple[float, float, float, float], tuple[float, float, float, float]]


# ─────────────────────────────────────────────────────────────────────────────
# Text & Caption Rail
# ─────────────────────────────────────────────────────────────────────────────

def _trim_cue_fallback(text: str, max_words: int = 8) -> str:
    clean = _clean_text(text)
    if not clean:
        return ""
    first_clause = clean.split(".", 1)[0].split(";", 1)[0].strip()
    words = first_clause.split()
    if len(words) <= max_words:
        return first_clause
    return " ".join(words[:max_words]).rstrip(",:-—– ") + "…"


def _resolve_cue_labels(spec: dict) -> tuple[str, str, str]:
    raw_cues = spec.get("cues")
    if isinstance(raw_cues, list) and len(raw_cues) == 3:
        labels = [_clean_text(c.get("label") if isinstance(c, dict) else "") for c in raw_cues]
        if all(labels):
            return (labels[0], labels[1], labels[2])
    beats = beats_of(spec)
    while len(beats) < 3:
        beats.append(beats[-1] if beats else _clean_text(spec.get("title"), "Historical Study"))
    return (
        _trim_cue_fallback(beats[0]),
        _trim_cue_fallback(beats[1]),
        _trim_cue_fallback(beats[2]),
    )


def _draw_tracked_left(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    x: float,
    y: float,
    color: tuple[int, int, int],
    track: float = 1.6,
) -> None:
    cur_x = x
    for ch in text:
        draw.text((cur_x, y), ch, font=font, fill=color)
        cur_x += draw.textlength(ch, font=font) + track


def _tracked_width(draw: ImageDraw.ImageDraw, text: str, font, track: float = 1.6) -> float:
    if not text:
        return 0.0
    return sum(draw.textlength(ch, font=font) for ch in text) + track * max(0, len(text) - 1)


def _fit_cue_font(draw: ImageDraw.ImageDraw, text: str, max_w: float, start_size: int = 54, min_size: int = 36):
    size = start_size
    while size > min_size:
        f = _font("med", size)
        if draw.textlength(text, font=f) <= max_w:
            return f, text
        size -= 2
    f = _font("med", min_size)
    if draw.textlength(text, font=f) <= max_w:
        return f, text
    words = text.split()
    while len(words) > 1:
        words.pop()
        cand = " ".join(words).rstrip(",:-—– ") + "…"
        if draw.textlength(cand, font=f) <= max_w:
            return f, cand
    return f, text[:40] + "…"


def _build_caption_rails(
    spec: dict,
    treatment: StyleTreatment,
    cue_labels: tuple[str, str, str],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pre-render 3 crisp, solid, high-contrast museum caption rails (176 x 1920 x 3 float32)."""
    bg = RAIL_DARK_BG if treatment.rail_dark else RAIL_LIGHT_BG
    fg = RAIL_DARK_TEXT if treatment.rail_dark else RAIL_LIGHT_TEXT
    sub_col = RAIL_DARK_SUB if treatment.rail_dark else RAIL_LIGHT_SUB
    pip_dim = BRASS_DIM_DARK if treatment.rail_dark else BRASS_DIM_LIGHT
    pip_done = BRASS_RULE
    pip_active = BRASS_BRIGHT if treatment.rail_dark else (138, 108, 48)

    title = _clean_text(spec.get("title"), "Historical Study").upper()
    subtitle = _clean_text(spec.get("subtitle"))
    margin_x = 96
    max_header_w = 1520.0
    max_cue_w = 1480.0  # leaves generous breathing room before right-hand I · II · III pips

    f_sub = _font("reg", 27)
    probe = ImageDraw.Draw(Image.new("RGB", (16, 16)))
    header = title
    if subtitle:
        cand = f"{title}  ·  {subtitle.upper()}"
        if _tracked_width(probe, cand, f_sub, track=1.8) <= max_header_w:
            header = cand
    while _tracked_width(probe, header, f_sub, track=1.4) > max_header_w and len(header) > 18:
        header = header.rsplit(" ", 1)[0].rstrip(" ·,:-") + "…"

    rails: list[np.ndarray] = []
    for active_idx in range(3):
        im = Image.new("RGB", (W, RAIL_H), bg)
        d = ImageDraw.Draw(im)

        # Top 2px aged-brass hairline divider + subtle 1px inner accent
        d.line([(0, 0), (W, 0)], fill=BRASS_RULE, width=2)
        d.line([(margin_x, 7), (W - margin_x, 7)], fill=pip_dim, width=1)

        # Upper tracked title / context line
        _draw_tracked_left(d, header, f_sub, margin_x, 30, sub_col, track=1.5)

        # Main beat cue line (auto-shrinking 54px -> 36px, never overflows)
        cue_text = cue_labels[active_idx]
        f_cue, fitted_cue = _fit_cue_font(d, cue_text, max_cue_w, start_size=54, min_size=36)
        bb = f_cue.getbbox(fitted_cue)
        cue_h = bb[3] - bb[1]
        cue_y = int(round(108 - cue_h / 2.0 - bb[1]))
        d.text((margin_x, cue_y), fitted_cue, font=f_cue, fill=fg)

        # Subtle 3-pip progress indicator on right margin (I · II · III)
        f_roman = _font("reg", 19)
        romans = ("I", "II", "III")
        slot_x = W - margin_x - 168
        bar_y = 104
        for j, num in enumerate(romans):
            bar_w = 42 if j == active_idx else 32
            col = pip_active if j == active_idx else (pip_done if j < active_idx else pip_dim)
            bar_h = 3 if j == active_idx else 2
            d.rectangle([slot_x, bar_y, slot_x + bar_w, bar_y + bar_h], fill=col)
            rw = d.textlength(num, font=f_roman)
            d.text((slot_x + (bar_w - rw) / 2.0, bar_y - 30), num, font=f_roman, fill=col)
            slot_x += bar_w + 18

        rails.append(np.asarray(im, dtype=np.float32))
    return (rails[0], rails[1], rails[2])


# ─────────────────────────────────────────────────────────────────────────────
# Plate Loading & Offline Synthesis
# ─────────────────────────────────────────────────────────────────────────────

def _synthesize_offline_plates(ctx: AnimationContext, treatment: StyleTreatment) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Synthesize 3 clean, visually distinct plates for offline/test mode."""
    sources = _resolve_artwork_sources(ctx.spec, ctx.main_image, ctx.pool_images, min_count=3, max_count=3)
    plates: list[np.ndarray] = []
    focus_stops = ((0.35, 0.36), (0.50, 0.42), (0.65, 0.38))
    tint_shifts = (
        np.array([0.96, 0.94, 0.90], dtype=np.float32),
        np.array([1.02, 0.99, 0.95], dtype=np.float32),
        np.array([1.04, 0.97, 0.88], dtype=np.float32),
    )
    for idx in range(3):
        src = sources[idx][0]
        fx, fy = focus_stops[idx]
        plate = _head_safe_cover_resize(
            src,
            OVERSCAN_W,
            OVERSCAN_H,
            heads=ctx.main_heads if idx == 0 else None,
            focus_x=fx,
            default_focus_y=fy,
        ).astype(np.float32)
        if treatment.reveal_mode == "amber_shadow":
            gray = cv2.cvtColor(plate.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
            amber_bg = np.array([224.0, 152.0, 62.0], dtype=np.float32)
            charcoal = np.array([26.0, 19.0, 14.0], dtype=np.float32)
            sil = np.clip((gray - 0.16) / 0.72, 0.0, 1.0)[..., None]
            plate = charcoal * (1.0 - sil) + amber_bg * sil
        elif treatment.reveal_mode == "woodcut_hatch":
            gray = cv2.cvtColor(plate.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
            tone = np.clip((gray - 0.08) / 0.84, 0.0, 1.0)[..., None]
            ink = np.array([28.0, 26.0, 24.0], dtype=np.float32)
            paper = np.array([232.0, 224.0, 206.0], dtype=np.float32)
            plate = ink * (1.0 - tone) + paper * tone
        else:
            plate = np.clip(plate * tint_shifts[idx][None, None, :], 0.0, 255.0)
        plates.append(plate.astype(np.uint8))
    return (plates[0], plates[1], plates[2])


def _load_plates(ctx: AnimationContext, treatment: StyleTreatment) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Load 3 validated act plates from `ctx.plates`, cache/`agy`, or offline synthesis."""
    # 1. Explicit caller-supplied plates (filter out None cleanly)
    if ctx.plates is not None:
        supplied = [Path(p) for p in ctx.plates if p is not None]
        if supplied:
            validated = validate_act_plates(supplied)
            if validated is not None:
                return validated
            logger.warning("%s supplied plates failed strict 3-plate validation (%d file(s))", treatment.style, len(supplied))
            if ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
                raise RuntimeError(f"{treatment.style} supplied plates failed strict 3-plate validation")

    # 2. Real model mode (unless disabled via BTI_NO_REAL_MODELS=1)
    if ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
        cache_dir = act_plates_cache_dir(ctx.project_dir, ctx.spec, treatment.style)
        with tempfile.TemporaryDirectory(prefix=f"bti-{treatment.style}-") as td:
            generated = generate_act_plates(
                ctx.spec,
                treatment.style,
                treatment.style_direction,
                Path(td),
                cache_dir=cache_dir,
            )
        if generated is None:
            raise RuntimeError(f"{treatment.style} could not generate 3 distinct act plates")
        return generated

    # 3. Deterministic offline / test fallback
    return _synthesize_offline_plates(ctx, treatment)


# ─────────────────────────────────────────────────────────────────────────────
# Style-Authentic Textures, Ink Layers, Borders & Motes
# ─────────────────────────────────────────────────────────────────────────────

def _make_ink_line_rgb(rgb: np.ndarray, *, sepia: tuple[float, float, float] = (54.0, 40.0, 28.0)) -> np.ndarray:
    """Fast iron-gall / copperplate line-art layer matching the parchment tone."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    g1 = cv2.GaussianBlur(gray, (3, 3), 0.7)
    g2 = cv2.GaussianBlur(gray, (11, 11), 2.3)
    edge = np.clip((g2 - g1) * 0.085, 0.0, 1.0)
    tone = np.clip((195.0 - gray) / 160.0, 0.0, 1.0)
    ink = np.clip(edge * 1.1 + tone * 0.42, 0.0, 0.92)
    paper = np.array(PAPER, dtype=np.float32)[None, None, :]
    ink_col = np.array(sepia, dtype=np.float32)[None, None, :]
    return np.clip(paper * (1.0 - ink[..., None]) + ink_col * ink[..., None], 0.0, 255.0).astype(np.float32)


def _make_woodcut_hatch_rgb(rgb: np.ndarray) -> np.ndarray:
    """Directional carved Prussian-black cross-hatch plate on aged press paper."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    yy, xx = np.mgrid[0:h, 0:w]
    h1 = (((xx + yy * 2) % 8) < 2).astype(np.float32)
    h2 = (((xx - yy) % 11) < 1).astype(np.float32)
    g1 = cv2.GaussianBlur(gray, (3, 3), 0.7)
    g2 = cv2.GaussianBlur(gray, (9, 9), 2.0)
    edge = np.clip((g2 - g1) * 4.5, 0.0, 1.0)
    dark = np.clip((0.68 - gray) / 0.45, 0.0, 1.0)
    deep = np.clip((0.36 - gray) / 0.25, 0.0, 1.0)
    ink = np.clip(edge * 0.9 + h1 * dark * 0.65 + h2 * deep * 0.55, 0.0, 0.96)
    press_paper = np.array((232.0, 224.0, 206.0), dtype=np.float32)[None, None, :]
    prussian_black = np.array((22.0, 21.0, 20.0), dtype=np.float32)[None, None, :]
    return np.clip(press_paper * (1.0 - ink[..., None]) + prussian_black * ink[..., None], 0.0, 255.0).astype(np.float32)


def _build_viewport_border_overlay(mode: str) -> np.ndarray:
    """Build a crisp RGBA overlay strictly around the outer edges of the artwork viewport (VIEW_H x W)."""
    ov = Image.new("RGBA", (W, VIEW_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov, "RGBA")

    if mode == "theatre_proscenium":
        # Warm walnut & gold-trimmed paper-theatre side wings + subtle top valance
        wing_w = 46
        walnut = (54, 36, 24, 248)
        walnut_hi = (88, 60, 38, 255)
        gold = (*BRASS_RULE, 245)
        d.rectangle([0, 0, wing_w, VIEW_H], fill=walnut)
        d.rectangle([W - wing_w, 0, W, VIEW_H], fill=walnut)
        d.rectangle([0, 0, W, 24], fill=walnut)
        # Layered inner trim
        d.line([(wing_w, 24), (wing_w, VIEW_H)], fill=gold, width=3)
        d.line([(W - wing_w, 24), (W - wing_w, VIEW_H)], fill=gold, width=3)
        d.line([(wing_w, 24), (W - wing_w, 24)], fill=gold, width=3)
        d.line([(wing_w - 8, 16), (wing_w - 8, VIEW_H)], fill=walnut_hi, width=2)
        d.line([(W - wing_w + 8, 16), (W - wing_w + 8, VIEW_H)], fill=walnut_hi, width=2)
        # Soft drop-shadow edge onto stage
        for i in range(1, 22):
            a = int(68 * (1.0 - i / 22.0) ** 1.6)
            d.line([(wing_w + i, 24), (wing_w + i, VIEW_H)], fill=(18, 12, 8, a), width=1)
            d.line([(W - wing_w - i, 24), (W - wing_w - i, VIEW_H)], fill=(18, 12, 8, a), width=1)
            d.line([(wing_w, 24 + i), (W - wing_w, 24 + i)], fill=(18, 12, 8, a), width=1)

    elif mode == "manuscript_gold":
        # Warm aged cotton surround + delicate double-ruled antique gold manuscript border
        pad = 22
        d.rectangle([0, 0, W, pad], fill=(*PAPER, 255))
        d.rectangle([0, VIEW_H - pad, W, VIEW_H], fill=(*PAPER, 255))
        d.rectangle([0, 0, pad, VIEW_H], fill=(*PAPER, 255))
        d.rectangle([W - pad, 0, W, VIEW_H], fill=(*PAPER, 255))
        gold = (*BRASS_BRIGHT, 255)
        ink = (*INK, 235)
        d.rectangle([pad - 10, pad - 10, W - pad + 10, VIEW_H - pad + 10], outline=ink, width=2)
        d.rectangle([pad - 2, pad - 2, W - pad + 2, VIEW_H - pad + 2], outline=gold, width=3)
        d.rectangle([pad + 5, pad + 5, W - pad - 5, VIEW_H - pad - 5], outline=ink, width=1)
        for cx, cy in ((pad - 2, pad - 2), (W - pad + 2, pad - 2), (pad - 2, VIEW_H - pad + 2), (W - pad + 2, VIEW_H - pad + 2)):
            d.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], fill=gold, outline=ink, width=2)

    elif mode == "clockwork_brass":
        # Refined walnut & brushed-brass technical exhibition frame with corner rivets outside artwork
        pad = 26
        walnut = (62, 46, 33, 255)
        brass = (*BRASS_RULE, 255)
        brass_hi = (*BRASS_BRIGHT, 255)
        d.rectangle([0, 0, W, pad], fill=walnut)
        d.rectangle([0, VIEW_H - pad, W, VIEW_H], fill=walnut)
        d.rectangle([0, 0, pad, VIEW_H], fill=walnut)
        d.rectangle([W - pad, 0, W, VIEW_H], fill=walnut)
        d.rectangle([pad - 12, pad - 12, W - pad + 12, VIEW_H - pad + 12], outline=brass, width=2)
        d.rectangle([pad - 3, pad - 3, W - pad + 3, VIEW_H - pad + 3], outline=brass_hi, width=2)
        # Graduated hairline ticks strictly on the top/bottom frame bars
        for x in range(pad + 40, W - pad - 30, 48):
            tick_h = 7 if ((x - pad) // 48) % 4 == 0 else 4
            d.line([(x, pad - 12), (x, pad - 12 + tick_h)], fill=brass, width=1)
            d.line([(x, VIEW_H - pad + 12 - tick_h), (x, VIEW_H - pad + 12)], fill=brass, width=1)
        # Tiny corner rivets
        for cx, cy in ((pad - 12, pad - 12), (W - pad + 12, pad - 12), (pad - 12, VIEW_H - pad + 12), (W - pad + 12, VIEW_H - pad + 12)):
            d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=brass_hi, outline=(36, 26, 18, 255), width=2)

    elif mode == "shadow_velvet":
        # Plush pleated dark velvet proscenium curtains along far left/right
        curt_w = 64
        for x in range(curt_w):
            pleat = 0.5 + 0.5 * math.sin(x * 0.28)
            r = int(20 + 22 * pleat)
            g = int(14 + 14 * pleat)
            b = int(12 + 12 * pleat)
            d.line([(x, 0), (x, VIEW_H)], fill=(r, g, b, 248), width=1)
            d.line([(W - 1 - x, 0), (W - 1 - x, VIEW_H)], fill=(r, g, b, 248), width=1)
        # Inner velvet fringe edge + soft shadow feather
        d.line([(curt_w, 0), (curt_w, VIEW_H)], fill=(78, 56, 36, 210), width=2)
        d.line([(W - curt_w - 1, 0), (W - curt_w - 1, VIEW_H)], fill=(78, 56, 36, 210), width=2)
        for i in range(1, 30):
            a = int(85 * (1.0 - i / 30.0) ** 1.7)
            d.line([(curt_w + i, 0), (curt_w + i, VIEW_H)], fill=(12, 8, 6, a), width=1)
            d.line([(W - curt_w - 1 - i, 0), (W - curt_w - 1 - i, VIEW_H)], fill=(12, 8, 6, a), width=1)

    elif mode == "woodcut_press":
        # Aged press-paper margin + bold double-ruled dark Prussian-black woodcut border
        pad = 24
        press = (232, 224, 206, 255)
        black = (24, 23, 21, 255)
        d.rectangle([0, 0, W, pad], fill=press)
        d.rectangle([0, VIEW_H - pad, W, VIEW_H], fill=press)
        d.rectangle([0, 0, pad, VIEW_H], fill=press)
        d.rectangle([W - pad, 0, W, VIEW_H], fill=press)
        d.rectangle([pad - 12, pad - 12, W - pad + 12, VIEW_H - pad + 12], outline=black, width=5)
        d.rectangle([pad - 3, pad - 3, W - pad + 3, VIEW_H - pad + 3], outline=black, width=2)

    return np.asarray(ov, dtype=np.float32)


def _viewport_vignette(strength: float = 0.22, floor: float = 0.72) -> np.ndarray:
    yy, xx = np.mgrid[0:VIEW_H, 0:W].astype(np.float32)
    rad = np.hypot((xx - W / 2.0) / (W * 0.62), (yy - VIEW_H / 2.0) / (VIEW_H * 0.62))
    return np.clip(1.0 - strength * (rad * rad), floor, 1.0)[..., None].astype(np.float32)


def _build_dust_motes(count: int = 26, seed: int = 13) -> list[tuple[float, float, float, float, float]]:
    rng = np.random.default_rng(seed)
    return [
        (
            float(rng.uniform(80.0, W - 80.0)),
            float(rng.uniform(50.0, VIEW_H - 60.0)),
            float(rng.uniform(6.0, 16.0)),
            float(rng.uniform(1.4, 3.0)),
            float(rng.uniform(0.0, math.tau)),
        )
        for _ in range(count)
    ]


def _draw_dust_motes(
    view: np.ndarray,
    motes: list[tuple[float, float, float, float, float]],
    t: float,
    color: tuple[float, float, float],
    intensity: float = 0.28,
) -> None:
    if intensity <= 0.005:
        return
    for x0, y0, speed, radius, phase in motes:
        x = x0 + math.sin(t * 0.42 + phase) * 26.0
        y = (y0 - t * speed) % (VIEW_H - 40) + 20.0
        alpha = intensity * (0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 1.1 + phase * 1.7)))
        ix, iy = int(round(x)), int(round(y))
        r = max(1, int(round(radius)))
        x0r, x1r = max(0, ix - r * 2), min(W, ix + r * 2 + 1)
        y0r, y1r = max(0, iy - r * 2), min(VIEW_H, iy + r * 2 + 1)
        if x1r <= x0r or y1r <= y0r:
            continue
        yy, xx = np.mgrid[y0r:y1r, x0r:x1r].astype(np.float32)
        d2 = ((xx - x) ** 2 + (yy - y) ** 2) / max(1.0, (r * 1.8) ** 2)
        w_m = (np.clip(1.0 - d2, 0.0, 1.0) ** 2) * alpha
        col = np.array(color, dtype=np.float32)[None, None, :]
        view[y0r:y1r, x0r:x1r] = np.clip(view[y0r:y1r, x0r:x1r] + col * w_m[..., None], 0.0, 255.0)


def _sample_camera(plate: np.ndarray, progress: float, move: tuple[float, float, float, float]) -> np.ndarray:
    """Apply restrained smooth camera dolly/pan over an overscanned plate into (VIEW_H, W, 3)."""
    zoom0, zoom1, pan_x, pan_y = move
    e = _ss01(progress, 0.0, 1.0)
    zoom = zoom0 + (zoom1 - zoom0) * e
    sh, sw = plate.shape[:2]
    # Keep overscan coverage guaranteed so border never replicates or exposes gaps
    base_scale = max(W / sw, VIEW_H / sh)
    scale = base_scale * max(1.0, zoom)
    max_dx = max(0.0, (sw * scale - W) * 0.45)
    max_dy = max(0.0, (sh * scale - VIEW_H) * 0.45)
    cx = sw * 0.5 + pan_x * max_dx * (2.0 * e - 1.0) / max(1e-3, scale)
    cy = sh * 0.48 + pan_y * max_dy * (2.0 * e - 1.0) / max(1e-3, scale)
    M = np.array(
        [
            [scale, 0.0, W * 0.5 - cx * scale],
            [0.0, scale, VIEW_H * 0.5 - cy * scale],
        ],
        dtype=np.float32,
    )
    return cv2.warpAffine(
        plate,
        M,
        (W, VIEW_H),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    ).astype(np.float32)


def _blend_reveal(
    colored: np.ndarray,
    line_layer: np.ndarray | None,
    act_t: float,
    mode: str,
    *,
    is_first_act: bool,
    is_last_act: bool,
    act_dur: float,
) -> np.ndarray:
    """Apply style-authentic progressive plate reveal cleanly within the opening second of each act."""
    if mode == "ink_watercolor" and line_layer is not None:
        # Crisp iron-gall outline (0.0-0.28s) blooming into full watercolor color (0.25-0.95s)
        if act_t < 0.98:
            p_color = _ss01(act_t, 0.22, 0.95)
            out = line_layer * (1.0 - p_color) + colored * p_color
        else:
            out = colored.copy()
        # Restrained warm diagonal gold-glint sweep on Act III
        if is_last_act and act_dur > 1.2:
            glint_p = _ss01(act_t, min(1.0, act_dur * 0.35), min(act_dur * 0.78, act_dur - 0.1))
            if 0.02 < glint_p < 0.98:
                xx = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]
                yy = np.linspace(0.0, 1.0, VIEW_H, dtype=np.float32)[:, None]
                diag = (xx * 0.8 + yy * 0.2)
                center = -0.15 + 1.3 * glint_p
                band = np.exp(-((diag - center) / 0.075) ** 2) * math.sin(glint_p * math.pi)
                out = np.clip(out + band[..., None] * np.array([28.0, 22.0, 10.0], dtype=np.float32), 0.0, 255.0)
        return out

    if mode == "engraving_wash" and line_layer is not None:
        if act_t < 0.88:
            p_color = _ss01(act_t, 0.18, 0.85)
            return line_layer * (1.0 - p_color) + colored * p_color
        return colored.copy()

    if mode == "woodcut_hatch" and line_layer is not None:
        if act_t < 0.72:
            p_color = _ss01(act_t, 0.10, 0.70)
            return line_layer * (1.0 - p_color) + colored * p_color
        return colored.copy()

    if mode == "amber_shadow":
        out = colored.copy()
        if is_first_act and act_t < 0.65:
            glow = 0.65 + 0.35 * _ss01(act_t, 0.0, 0.65)
            out *= glow
        return out

    return colored.copy()


def _blend_transition(
    prev_view: np.ndarray,
    curr_view: np.ndarray,
    p: float,
    mode: str,
) -> np.ndarray:
    """Smooth 0.35s style-authentic transition between two consecutive acts."""
    e = _ss01(p, 0.0, 1.0)
    if e <= 0.001:
        return prev_view
    if e >= 0.999:
        return curr_view

    if mode == "curtain_stage":
        # Theatrical horizontal backdrop cross-slide with subtle crossfade
        shift = int(round((1.0 - e) * W * 0.18))
        out = np.empty_like(curr_view)
        sl_curr = np.roll(curr_view, shift, axis=1)
        sl_prev = np.roll(prev_view, -int(round(e * W * 0.12)), axis=1)
        out[:] = sl_prev * (1.0 - e) + sl_curr * e
        return out

    if mode == "engraving_wash":
        # Clean horizontal drafting-plate slide
        split_x = int(round(W * e))
        out = prev_view.copy()
        if split_x > 0:
            out[:, :split_x] = curr_view[:, :split_x]
        # Crisp narrow brass wipe seam
        sx0, sx1 = max(0, split_x - 3), min(W, split_x + 3)
        if sx1 > sx0:
            out[:, sx0:sx1] = out[:, sx0:sx1] * 0.35 + np.array(BRASS_BRIGHT, dtype=np.float32) * 0.65
        return out

    if mode == "amber_shadow":
        # Smooth dark shadow-curtain sweep
        xx = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :, None]
        edge = e * 1.18 - 0.09
        mask = np.clip((edge - xx) / 0.14, 0.0, 1.0)
        shadow_band = np.exp(-((xx - edge) / 0.08) ** 2) * 0.55
        out = prev_view * (1.0 - mask) + curr_view * mask
        return out * (1.0 - shadow_band)

    if mode == "woodcut_hatch":
        # Forceful press-sheet diagonal wipe
        yy = np.linspace(0.0, 1.0, VIEW_H, dtype=np.float32)[:, None, None]
        xx = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :, None]
        coord = 0.72 * xx + 0.28 * yy
        mask = np.clip((e * 1.15 - coord) / 0.10, 0.0, 1.0)
        return prev_view * (1.0 - mask) + curr_view * mask

    # Default / ink_watercolor: silky crossfade
    return prev_view * (1.0 - e) + curr_view * e


def _apply_act1_curtain_parting(view: np.ndarray, t: float) -> None:
    """Subtle paper-theatre curtain parting during Act I opening (0.0 - 0.8s)."""
    if t >= 0.82:
        return
    open_e = _ss01(t, 0.0, 0.80)
    curt_w = int(round((1.0 - open_e) * (W * 0.52)))
    if curt_w <= 2:
        return
    col = np.array((44.0, 26.0, 20.0), dtype=np.float32)
    trim = np.array(BRASS_RULE, dtype=np.float32)
    view[:, :curt_w] = col
    view[:, W - curt_w:] = col
    tx0, tx1 = max(0, curt_w - 6), min(W, curt_w)
    view[:, tx0:tx1] = trim
    view[:, W - tx1:W - tx0] = trim


# ─────────────────────────────────────────────────────────────────────────────
# Main Entry Point
# ─────────────────────────────────────────────────────────────────────────────

def render_story_sequence(ctx: AnimationContext, treatment: StyleTreatment) -> Path:
    """Render any of the 5 narrative styles using the unified 3-act museum engine."""
    raw_plates = _load_plates(ctx, treatment)
    plates = tuple(
        _cover_resize(rgb, OVERSCAN_W, OVERSCAN_H, focus_x=0.5, focus_y=0.45)
        for rgb in raw_plates
    )

    line_layers: tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]
    if treatment.reveal_mode in ("ink_watercolor", "engraving_wash"):
        line_layers = tuple(_make_ink_line_rgb(p) for p in plates)  # type: ignore[assignment]
    elif treatment.reveal_mode == "woodcut_hatch":
        line_layers = tuple(_make_woodcut_hatch_rgb(p) for p in plates)  # type: ignore[assignment]
    else:
        line_layers = (None, None, None)

    cue_labels = _resolve_cue_labels(ctx.spec)
    rails = _build_caption_rails(ctx.spec, treatment, cue_labels)
    border_rgba = _build_viewport_border_overlay(treatment.border_mode)
    border_a = border_rgba[..., 3:4] / 255.0
    border_rgb = border_rgba[..., :3]

    # Exact word-synced timeline (or balanced thirds fallback)
    if ctx.timeline is not None:
        content_s = max(0.5, float(ctx.timeline.content_s))
        s0, s1, s2 = ctx.timeline.act_starts_s
        act_starts = (0.0, max(0.1, float(s1)), max(0.2, float(s2)))
    else:
        content_s = max(0.5, float(ctx.duration_s))
        act_starts = (0.0, content_s / 3.0, 2.0 * content_s / 3.0)
    act_ends = (act_starts[1], act_starts[2], content_s)
    act_durs = (
        max(0.2, act_ends[0] - act_starts[0]),
        max(0.2, act_ends[1] - act_starts[1]),
        max(0.2, act_ends[2] - act_starts[2]),
    )

    vig_strength = 0.28 if treatment.rail_dark else 0.14
    vig = _viewport_vignette(strength=vig_strength, floor=0.66 if treatment.rail_dark else 0.84)
    grain_seed = sum(ord(ch) for ch in treatment.style) % 97 + 7
    grain_base = _make_paper(W, VIEW_H, seed=grain_seed, grain_std=2.4).astype(np.float32) - np.array(PAPER, dtype=np.float32)
    motes = _build_dust_motes(26 if treatment.border_mode in ("theatre_proscenium", "shadow_velvet") else 0, seed=grain_seed)
    mote_color = (255.0, 218.0, 148.0) if treatment.border_mode == "shadow_velvet" else (246.0, 224.0, 178.0)

    def _act_index_at(ts: float) -> int:
        if ts >= act_starts[2]:
            return 2
        if ts >= act_starts[1]:
            return 1
        return 0

    def _render_act_view(act_i: int, ts: float) -> np.ndarray:
        local_t = max(0.0, ts - act_starts[act_i])
        prog = min(1.0, local_t / act_durs[act_i])
        col = _sample_camera(plates[act_i], prog, treatment.camera_moves[act_i])
        line_p = None
        if line_layers[act_i] is not None:
            line_p = _sample_camera(line_layers[act_i], prog, treatment.camera_moves[act_i])
        return _blend_reveal(
            col,
            line_p,
            local_t,
            treatment.reveal_mode,
            is_first_act=(act_i == 0),
            is_last_act=(act_i == 2),
            act_dur=act_durs[act_i],
        )

    def raw_frame_fn(t: float, _u: float, _fi: int) -> np.ndarray:
        # Hold the settled Act III final frame during the end safety cushion
        t_story = min(max(0.0, t), content_s)
        act_i = _act_index_at(t_story)
        local_t = t_story - act_starts[act_i]

        view = _render_act_view(act_i, t_story)
        if act_i > 0 and local_t < TRANSITION_S:
            prev_view = _render_act_view(act_i - 1, act_starts[act_i])
            view = _blend_transition(prev_view, view, local_t / TRANSITION_S, treatment.reveal_mode)

        # Subtle style-authentic environmental polish on the artwork ONLY
        if treatment.border_mode == "theatre_proscenium":
            lantern = 0.96 + 0.04 * math.sin(t_story * 1.15)
            view *= lantern
            _apply_act1_curtain_parting(view, t_story)
        elif treatment.border_mode == "shadow_velvet":
            flicker = 0.965 + 0.035 * math.sin(t_story * 1.65 + 0.4)
            view *= flicker

        if motes:
            _draw_dust_motes(view, motes, t_story, mote_color, intensity=0.22 if treatment.border_mode == "shadow_velvet" else 0.16)

        # Subtle archival paper/press grain + viewport vignette
        view = np.clip(view + grain_base * (0.55 if treatment.reveal_mode == "woodcut_hatch" else 0.35), 0.0, 255.0)
        view *= vig

        # Style-authentic outer frame strictly OUTSIDE content
        view = view * (1.0 - border_a) + border_rgb * border_a

        # High-contrast Museum Caption Rail rendered AFTER all vignette/lighting/grain!
        rail = rails[act_i]
        if act_i > 0 and local_t < CAPTION_FADE_S:
            ce = _ss01(local_t, 0.0, CAPTION_FADE_S)
            rail = rails[act_i - 1] * (1.0 - ce) + rail * ce

        frame = np.empty((H, W, 3), dtype=np.float32)
        frame[:RAIL_Y] = view
        frame[RAIL_Y:] = rail
        return frame

    return render_clip(ctx, raw_frame_fn, vignette=None, fade_max_s=0.38, fade_share=0.10)
