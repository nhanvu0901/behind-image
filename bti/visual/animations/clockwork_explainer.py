"""Architectural clockwork explainer animation renderer (shutters, RK4 balance scale, convex mirror)."""
from __future__ import annotations

import logging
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
    W,
    _clean_text,
    _cover_resize,
    _font,
    _load_rgb,
    _make_paper,
    _ss01,
    _vignette,
    clamp_duration,
    render_clip,
)
from .story_plates import (
    beats_of,
    ease_in_out_cubic,
    ease_out_back,
    ease_out_cubic,
    generate_story_plates,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Small Procedural Texture & Asset Builders (4× supersampled)
# ─────────────────────────────────────────────────────────────────────────────

def _wood_texture(
    w: int,
    h: int,
    *,
    seed: int = 11,
    vertical: bool = True,
    base_rgb=(104, 77, 54),
    dark_rgb=(58, 40, 27),
    light_rgb=(140, 108, 76),
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rw, rh = (w, h) if vertical else (h, w)
    _, xx = np.mgrid[0:rh, 0:rw].astype(np.float32)
    n_lo = cv2.resize(rng.normal(0.0, 1.0, (max(4, rh // 48), max(4, rw // 18))).astype(np.float32), (rw, rh), interpolation=cv2.INTER_CUBIC)
    n_mid = cv2.resize(rng.normal(0.0, 1.0, (max(4, rh // 18), max(4, rw // 6))).astype(np.float32), (rw, rh), interpolation=cv2.INTER_CUBIC)
    n_fine = cv2.resize(rng.normal(0.0, 1.0, (max(4, rh // 4), max(4, rw // 2))).astype(np.float32), (rw, rh), interpolation=cv2.INTER_LINEAR)

    rings = 0.5 + 0.5 * np.sin((xx * 0.14 + n_lo * 2.4 + n_mid * 0.85) * 2.1)
    fibers = np.clip(0.5 + 0.5 * np.sin(xx * 0.85 + n_mid * 1.4 + n_fine * 0.35), 0.0, 1.0)
    wash = np.clip(0.5 + 0.25 * n_lo + 0.12 * n_mid, 0.0, 1.0)
    if not vertical:
        rings, fibers, wash = rings.T, fibers.T, wash.T

    base = np.array(base_rgb, dtype=np.float32)
    dark = np.array(dark_rgb, dtype=np.float32)
    light = np.array(light_rgb, dtype=np.float32)
    img = base[None, None, :] * (0.76 + 0.24 * wash[..., None])
    img = img * (1.0 - 0.30 * (rings ** 2.2)[..., None]) + dark[None, None, :] * (0.30 * (rings ** 2.2)[..., None])
    img = img * (1.0 - 0.18 * (fibers ** 3.0)[..., None]) + light[None, None, :] * (0.18 * (fibers ** 3.0)[..., None])
    hatch = np.clip((rings > 0.90).astype(np.float32) * 0.28 + (fibers < 0.08).astype(np.float32) * 0.12, 0.0, 0.42)
    ink = np.array((46, 33, 24), dtype=np.float32)
    img = img * (1.0 - hatch[..., None]) + ink[None, None, :] * hatch[..., None]
    return np.clip(img, 0.0, 255.0).astype(np.uint8)


def _draw_iron_strap_hinge(d: ImageDraw.ImageDraw, x0: int, x1: int, cy: int, h: int, *, side: str, ss: int) -> None:
    iron_dark, iron_mid, iron_hi, outline = (43, 36, 32, 255), (66, 56, 49, 255), (118, 102, 86, 255), (28, 22, 18, 255)
    y_top, y_bot = cy - h // 2, cy + h // 2
    if side == "left":
        pts = [(x0, y_top), (x1 - h, y_top), (x1, cy), (x1 - h, y_bot), (x0, y_bot)]
        d.polygon([(p[0] + 2 * ss, p[1] + 2 * ss) for p in pts], fill=(22, 15, 10, 110))
        d.polygon(pts, fill=iron_mid, outline=outline)
        kn_w = int(h * 0.72)
        d.rounded_rectangle([x0 - kn_w // 3, y_top - h // 4, x0 + kn_w, y_bot + h // 4], radius=3 * ss, fill=iron_dark, outline=outline, width=max(1, ss))
        d.line([(x0 + kn_w, y_top + ss * 2), (x1 - h - ss, y_top + ss * 2)], fill=iron_hi, width=max(1, ss))
        rivet_xs = [x0 + int((x1 - x0) * f) for f in (0.20, 0.48, 0.76)]
    else:
        pts = [(x1, y_top), (x0 + h, y_top), (x0, cy), (x0 + h, y_bot), (x1, y_bot)]
        d.polygon([(p[0] + 2 * ss, p[1] + 2 * ss) for p in pts], fill=(22, 15, 10, 110))
        d.polygon(pts, fill=iron_mid, outline=outline)
        kn_w = int(h * 0.72)
        d.rounded_rectangle([x1 - kn_w, y_top - h // 4, x1 + kn_w // 3, y_bot + h // 4], radius=3 * ss, fill=iron_dark, outline=outline, width=max(1, ss))
        d.line([(x0 + h + ss, y_top + ss * 2), (x1 - kn_w, y_top + ss * 2)], fill=iron_hi, width=max(1, ss))
        rivet_xs = [x1 - int((x1 - x0) * f) for f in (0.20, 0.48, 0.76)]

    rr = max(2, int(h * 0.24))
    for rx in rivet_xs:
        d.ellipse([rx - rr, cy - rr, rx + rr, cy + rr], fill=iron_dark, outline=outline, width=max(1, ss // 2))
        d.ellipse([rx - rr // 2, cy - rr // 2, rx + rr // 4, cy + rr // 4], fill=iron_hi)


def _make_shutter_textures(leaf_w: float, leaf_h: float, win_w: float, flap_h: float, ss: int = 3) -> dict[str, np.ndarray]:
    lw, lh = max(24, int(round(leaf_w * ss))), max(24, int(round(leaf_h * ss)))
    fw, fh = max(24, int(round(win_w * ss))), max(16, int(round(flap_h * ss)))
    out: dict[str, np.ndarray] = {}

    for side_idx, side in enumerate(("left", "right")):
        tex = _wood_texture(lw, lh, seed=21 + side_idx * 17, vertical=True, base_rgb=(132, 98, 69), dark_rgb=(70, 49, 32), light_rgb=(172, 134, 96))
        im = Image.fromarray(tex).convert("RGBA")
        n_planks = 4
        pw = lw / n_planks
        arr = np.asarray(im, dtype=np.float32)
        yy, xx = np.mgrid[0:lh, 0:lw].astype(np.float32)
        arr[..., :3] = np.clip(arr[..., :3] * (1.07 - 0.14 * (yy / lh) - 0.06 * (xx / lw))[..., None], 0.0, 255.0)
        im = Image.fromarray(arr.astype(np.uint8), "RGBA")
        d = ImageDraw.Draw(im, "RGBA")
        for p in range(1, n_planks):
            sx = int(round(p * pw))
            d.line([(sx, 0), (sx, lh)], fill=(38, 27, 19, 255), width=max(2, ss))

        rail_h = max(10, int(lh * 0.09))
        rail_tex = _wood_texture(lw, rail_h, seed=61 + side_idx * 13, vertical=False, base_rgb=(118, 86, 60), dark_rgb=(64, 44, 29), light_rgb=(156, 122, 86))
        for ry in (0, lh - rail_h):
            im.paste(Image.fromarray(rail_tex).convert("RGBA"), (0, ry))
            d.rectangle([0, ry, lw - 1, ry + rail_h - 1], outline=(40, 28, 19, 255), width=max(2, ss))

        strap_len = int(lw * 0.62)
        strap_h = max(6, int(lh * 0.06))
        for hy in (int(lh * 0.24), int(lh * 0.76)):
            if side == "left":
                _draw_iron_strap_hinge(d, 0, strap_len, hy, strap_h, side="left", ss=ss)
            else:
                _draw_iron_strap_hinge(d, lw - strap_len, lw, hy, strap_h, side="right", ss=ss)
        d.rectangle([0, 0, lw - 1, lh - 1], outline=(38, 27, 19, 255), width=max(2, ss + 1))
        out[f"{side}_outer"] = np.asarray(im, dtype=np.uint8)

        # Inner face with diagonal Z-brace.
        itex = _wood_texture(lw, lh, seed=91 + side_idx * 19, vertical=True, base_rgb=(112, 82, 57), dark_rgb=(58, 40, 26), light_rgb=(148, 112, 79))
        iim = Image.fromarray(itex).convert("RGBA")
        idraw = ImageDraw.Draw(iim, "RGBA")
        for p in range(1, n_planks):
            sx = int(round(p * pw))
            idraw.line([(sx, 0), (sx, lh)], fill=(38, 27, 19, 255), width=max(2, ss))
        bh = max(10, int(lh * 0.10))
        bt0, bb0 = int(lh * 0.07), lh - int(lh * 0.07) - bh
        dh = int(bh * 0.45)
        if side == "left":
            z_poly = [(int(lw * 0.06), bb0), (int(lw * 0.06) + dh * 2, bb0), (lw - int(lw * 0.06), bt0 + bh), (lw - int(lw * 0.06) - dh * 2, bt0 + bh)]
        else:
            z_poly = [(lw - int(lw * 0.06) - dh * 2, bb0), (lw - int(lw * 0.06), bb0), (int(lw * 0.06) + dh * 2, bt0 + bh), (int(lw * 0.06), bt0 + bh)]
        idraw.polygon(z_poly, fill=(122, 90, 62, 255), outline=(40, 28, 19, 255), width=max(2, ss))
        btex = _wood_texture(lw - 12 * ss, bh, seed=131 + side_idx * 7, vertical=False, base_rgb=(128, 95, 66), dark_rgb=(66, 46, 30), light_rgb=(166, 130, 94))
        for by in (bt0, bb0):
            iim.paste(Image.fromarray(btex).convert("RGBA"), (6 * ss, by))
            idraw.rectangle([6 * ss, by, lw - 6 * ss, by + bh], outline=(40, 28, 19, 255), width=max(2, ss))
        idraw.rectangle([0, 0, lw - 1, lh - 1], outline=(38, 27, 19, 255), width=max(2, ss + 1))
        out[f"{side}_inner"] = np.asarray(iim, dtype=np.uint8)

    for key, seed, rgb_set in (
        ("flap_outer", 201, ((138, 104, 73), (74, 52, 34), (178, 142, 104))),
        ("flap_inner", 223, ((142, 108, 74), (82, 58, 38), (188, 152, 110))),
    ):
        ftex = _wood_texture(fw, fh, seed=seed, vertical=False, base_rgb=rgb_set[0], dark_rgb=rgb_set[1], light_rgb=rgb_set[2])
        fim = Image.fromarray(ftex).convert("RGBA")
        fd = ImageDraw.Draw(fim, "RGBA")
        for i in (1, 2):
            sy = int(round(fh * i / 3.0))
            fd.line([(0, sy), (fw, sy)], fill=(42, 30, 21, 240), width=max(2, ss))
        fd.rectangle([0, 0, fw - 1, fh - 1], outline=(38, 27, 19, 255), width=max(2, ss + 1))
        out[key] = np.asarray(fim, dtype=np.uint8)
    return out


def _make_latch_sprites(ss: int = 4) -> tuple[np.ndarray, np.ndarray]:
    kw, kh = 46 * ss, 92 * ss
    kim = Image.new("RGBA", (kw, kh), (0, 0, 0, 0))
    kd = ImageDraw.Draw(kim, "RGBA")
    kd.rounded_rectangle([6 * ss, 8 * ss, kw - 6 * ss, kh - 8 * ss], radius=6 * ss, fill=(52, 43, 37, 255), outline=(26, 20, 16, 255), width=2 * ss)
    for sy in (22 * ss, kh - 30 * ss):
        kd.rounded_rectangle([10 * ss, sy, kw - 10 * ss, sy + 9 * ss], radius=3 * ss, fill=(168, 130, 62, 255), outline=(66, 46, 22, 255), width=ss)
    bw, bh = 38 * ss, 86 * ss
    bim = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bim, "RGBA")
    bcx = bw // 2
    bd.rounded_rectangle([bcx - 4 * ss, 8 * ss, bcx + 4 * ss, 62 * ss], radius=2 * ss, fill=(196, 152, 72, 255), outline=(72, 50, 22, 255), width=ss)
    bd.rounded_rectangle([bcx - 10 * ss, 20 * ss, bcx + 10 * ss, 26 * ss], radius=3 * ss, fill=(214, 172, 86, 255), outline=(70, 48, 20, 255), width=ss)
    bd.arc([bcx - 6 * ss, 55 * ss, bcx + 6 * ss, 70 * ss], start=180, end=0, fill=(166, 128, 58, 255), width=2 * ss)
    bd.rounded_rectangle([bcx - 9 * ss, 63 * ss, bcx + 9 * ss, 79 * ss], radius=4 * ss, fill=(190, 146, 66, 255), outline=(68, 46, 20, 255), width=ss)
    return np.asarray(kim, dtype=np.uint8), np.asarray(bim, dtype=np.uint8)


def _make_scale_sprites(half_beam: float, ss: int = 4) -> dict[str, object]:
    """Build 4× supersampled aged-brass balance stand, beam, pans, ruby ring, and cup weights."""
    outline_ink = (42, 30, 18, 255)
    brass_outline = (64, 44, 20, 255)

    # Stand
    ww, wh = 160, 232
    cw, ch = ww * ss, wh * ss
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im, "RGBA")
    cx, base_y = cw * 0.5, (wh - 14) * ss
    pivot_y = base_y - 173 * ss
    for hw, th, y_off, col in (
        (50 * ss, 8 * ss, 0, (74, 52, 34)),
        (44 * ss, 5 * ss, 8 * ss, (98, 70, 46)),
        (36 * ss, 7 * ss, 13 * ss, (80, 56, 36)),
        (26 * ss, 4 * ss, 20 * ss, (112, 82, 54)),
    ):
        d.rounded_rectangle([cx - hw, base_y - y_off - th, cx + hw, base_y - y_off], radius=2 * ss, fill=(*col, 255), outline=outline_ink, width=max(1, ss))
    col_rgba = np.zeros((ch, cw, 4), dtype=np.uint8)
    col_bot, col_top = int(base_y - 24 * ss), int(pivot_y + 20 * ss)
    ys = np.arange(col_top, col_bot + 1)
    u = (col_bot - ys) / max(1.0, col_bot - col_top)
    rs = (11.2 * np.exp(-((u - 0.03) / 0.07) ** 2) + 7.6 * np.exp(-((u - 0.22) / 0.14) ** 2) + 4.8 * np.exp(-((u - 0.44) / 0.05) ** 2) + 6.8 * np.exp(-((u - 0.65) / 0.13) ** 2) + 4.6 * np.exp(-((u - 0.88) / 0.06) ** 2) + 3.8) * ss
    for yi, ri in zip(ys, rs):
        x0, x1 = max(0, int(round(cx - ri))), min(cw - 1, int(round(cx + ri)))
        xs_loc = np.linspace(0.0, 1.0, max(1, x1 - x0 + 1))
        spec = np.exp(-((xs_loc - 0.30) / 0.18) ** 2)
        col_rgba[yi, x0:x1 + 1, 0] = np.clip(112 + 130 * spec - 28 * xs_loc, 52, 252).astype(np.uint8)
        col_rgba[yi, x0:x1 + 1, 1] = np.clip(84 + 112 * spec - 24 * xs_loc, 38, 224).astype(np.uint8)
        col_rgba[yi, x0:x1 + 1, 2] = np.clip(36 + 70 * spec - 14 * xs_loc, 14, 152).astype(np.uint8)
        col_rgba[yi, x0:x1 + 1, 3] = 255
    im = Image.alpha_composite(im, Image.fromarray(col_rgba, "RGBA"))
    d = ImageDraw.Draw(im, "RGBA")
    d.arc([cx - 12 * ss, pivot_y - 44 * ss, cx + 12 * ss, pivot_y + 24 * ss], start=180, end=0, fill=(198, 154, 70, 255), width=int(2.6 * ss))
    d.polygon([(cx - 7 * ss, pivot_y + 16 * ss), (cx + 7 * ss, pivot_y + 16 * ss), (cx, pivot_y - 3 * ss)], fill=(184, 140, 62, 255), outline=brass_outline, width=max(1, ss))
    stand_rgba = np.asarray(im, dtype=np.uint8)

    # Beam
    bww, bwh = int(half_beam * 2 + 24), 104
    bcw, bch = bww * ss, bwh * ss
    bim = Image.new("RGBA", (bcw, bch), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bim, "RGBA")
    bcx, bcy = bcw * 0.5, bch * 0.58
    L = half_beam * ss
    top_pts, bot_pts = [], []
    for i in range(61):
        fu = -1.0 + 2.0 * i / 60.0
        au = abs(fu)
        x = bcx + fu * L
        ht = (5.8 * math.exp(-(au / 0.17) ** 2) + 3.4 * (1.0 - 0.52 * au) + 1.8 * math.exp(-((au - 0.96) / 0.05) ** 2)) * ss
        hb = (4.8 * math.exp(-(au / 0.16) ** 2) + 2.8 * (1.0 - 0.48 * au) + 1.5 * math.exp(-((au - 0.96) / 0.05) ** 2)) * ss
        yo = -1.6 * ss * math.sin(au * math.pi)
        top_pts.append((x, bcy - ht + yo))
        bot_pts.append((x, bcy + hb + yo))
    bd.polygon(top_pts + list(reversed(bot_pts)), fill=(192, 148, 66, 255), outline=brass_outline, width=max(1, ss))
    bd.polygon([(bcx - 2.6 * ss, bcy - 2 * ss), (bcx + 2.6 * ss, bcy - 2 * ss), (bcx, bcy - 42 * ss)], fill=(214, 172, 82, 255), outline=brass_outline, width=max(1, ss // 2))
    for tx in (bcx - L, bcx + L):
        bd.ellipse([tx - 3.8 * ss, bcy - 3.8 * ss, tx + 3.8 * ss, bcy + 3.8 * ss], fill=(224, 180, 88, 255), outline=brass_outline, width=max(1, ss))
    bd.ellipse([bcx - 6.8 * ss, bcy - 6.8 * ss, bcx + 6.8 * ss, bcy + 6.8 * ss], fill=(216, 172, 80, 255), outline=brass_outline, width=max(1, ss))
    beam_rgba = np.asarray(bim, dtype=np.uint8)

    # Pans
    pw, ph = 76 * ss, 36 * ss
    pcx, prim_y = pw * 0.5, 10 * ss
    rx, ry, depth = 31 * ss, 8.5 * ss, 14 * ss
    pback = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    pbd = ImageDraw.Draw(pback, "RGBA")
    pbd.ellipse([pcx - rx, prim_y - ry, pcx + rx, prim_y + ry], fill=(108, 78, 34, 255), outline=brass_outline, width=max(1, ss))
    pbd.ellipse([pcx - rx * 0.80, prim_y - ry * 0.65, pcx + rx * 0.80, prim_y + ry * 0.82], fill=(154, 114, 52, 255))
    pfront = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    pfd = ImageDraw.Draw(pfront, "RGBA")
    pts = [(pcx + rx * math.cos(math.pi * (1.0 - i / 40.0)), prim_y + ry * math.sin(math.pi * (1.0 - i / 40.0))) for i in range(41)]
    pts += [(pcx + rx * math.cos(math.pi * (i / 40.0)), prim_y + (depth + ry * 0.45) * math.sin(math.pi * (i / 40.0))) for i in range(41)]
    pfd.polygon(pts, fill=(182, 138, 60, 255), outline=brass_outline, width=max(1, ss))
    pfd.line([(pcx + rx * math.cos(math.pi * i / 40.0), prim_y + ry * math.sin(math.pi * i / 40.0)) for i in range(41)], fill=(248, 224, 148, 245), width=max(1, int(ss * 1.3)))

    # Ring + crimson jewel + brass cup weights
    rsz = 34 * ss
    rim = Image.new("RGBA", (rsz, rsz), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim, "RGBA")
    rcx, rcy = rsz * 0.5, rsz * 0.58
    rd.ellipse([rcx - 10.5 * ss, rcy - 8.5 * ss, rcx + 10.5 * ss, rcy + 9.5 * ss], outline=(228, 184, 72, 255), width=int(3.6 * ss))
    rd.ellipse([rcx - 4.0 * ss, rcy - 13.5 * ss, rcx + 4.0 * ss, rcy - 6.0 * ss], fill=(156, 32, 30, 255), outline=(66, 16, 14, 255), width=max(1, ss // 2))

    def _weight(rad_w: float, h_w: float) -> np.ndarray:
        wcw, wch = int(round((rad_w * 2 + 6) * ss)), int(round((h_w + 10) * ss))
        wim = Image.new("RGBA", (wcw, wch), (0, 0, 0, 0))
        wd = ImageDraw.Draw(wim, "RGBA")
        wcx, ty, by = wcw * 0.5, 4.5 * ss, (4.5 + h_w) * ss
        wrx, wry = rad_w * ss, rad_w * 0.34 * ss
        wd.polygon([(wcx - wrx, ty), (wcx + wrx, ty), (wcx + wrx * 0.84, by), (wcx - wrx * 0.84, by)], fill=(184, 140, 62, 255), outline=brass_outline, width=max(1, ss))
        wd.ellipse([wcx - wrx, ty - wry, wcx + wrx, ty + wry], fill=(226, 184, 92, 255), outline=brass_outline, width=max(1, ss))
        return np.asarray(wim, dtype=np.uint8)

    return {
        "stand": stand_rgba,
        "stand_cx": cx,
        "stand_base_y": base_y,
        "beam": beam_rgba,
        "pan_back": np.asarray(pback, dtype=np.uint8),
        "pan_front": np.asarray(pfront, dtype=np.uint8),
        "pan_cx": pcx,
        "pan_rim_y": prim_y,
        "ring": np.asarray(rim, dtype=np.uint8),
        "w1": _weight(9.8, 13.5),
        "w2": _weight(7.8, 10.5),
    }


def _make_convex_mirror(radius: float, main_rgb: np.ndarray | None, ss: int = 4) -> np.ndarray:
    R = int(round(radius * ss))
    pad = int(14 * ss)
    sz = (R + pad) * 2
    cx = cy = sz * 0.5
    im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    d = ImageDraw.Draw(im, "RGBA")
    for rr, col in ((R + 9 * ss, (74, 52, 26)), (R + 7.5 * ss, (186, 144, 64)), (R + 4.5 * ss, (232, 194, 104)), (R + 1.5 * ss, (118, 86, 36))):
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(*col, 255))

    inner_r = int(R - 1.5 * ss)
    gw = inner_r * 2
    if main_rgb is not None:
        scene = _cover_resize(main_rgb, gw, gw, focus_x=0.5, focus_y=0.45).astype(np.float32)
    else:
        sc_im = Image.new("RGB", (gw, gw), (186, 204, 202))
        sd = ImageDraw.Draw(sc_im)
        hz = int(gw * 0.62)
        sd.rectangle([0, hz, gw, gw], fill=(176, 158, 134))
        for fx0, fx1, ftop, col in ((0.0, 0.30, 0.28, (166, 110, 86)), (0.28, 0.54, 0.22, (194, 152, 112)), (0.50, 0.78, 0.26, (150, 96, 76)), (0.74, 1.0, 0.23, (184, 134, 98))):
            sd.rectangle([int(gw * fx0), int(gw * ftop), int(gw * fx1), hz], fill=col, outline=(72, 50, 38), width=max(1, ss // 2))
        scene = np.asarray(sc_im, dtype=np.float32)

    yy, xx = np.mgrid[0:gw, 0:gw].astype(np.float32)
    dx, dy = (xx - inner_r) / inner_r, (yy - inner_r) / inner_r
    rad = np.hypot(dx, dy)
    rad_src = np.sin(np.clip(rad, 0.0, 1.0) * math.pi * 0.46) * 0.88
    ang = np.arctan2(dy, dx)
    warped = cv2.remap(
        scene,
        (inner_r + inner_r * rad_src * np.cos(ang)).astype(np.float32),
        (inner_r + inner_r * rad_src * np.sin(ang)).astype(np.float32),
        interpolation=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REFLECT,
    )
    fresnel = np.clip(1.0 - 0.56 * (rad ** 3.2), 0.36, 1.0)[..., None]
    warped *= fresnel
    spec = np.exp(-(((dx + 0.34) / 0.24) ** 2 + ((dy + 0.36) / 0.16) ** 2)) * 0.52
    gl = np.clip(spec, 0.0, 0.65)[..., None]
    warped = np.clip(warped * (1.0 - gl) + np.array((252, 246, 228), dtype=np.float32) * gl, 0.0, 255.0).astype(np.uint8)
    circle_alpha = (np.clip((1.0 - rad) * inner_r * 0.75, 0.0, 1.0) * 255).astype(np.uint8)
    glass_full = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    glass_full.paste(Image.fromarray(np.dstack([warped, circle_alpha]), "RGBA"), (int(round(cx - inner_r)), int(round(cy - inner_r))))
    return np.asarray(Image.alpha_composite(im, glass_full), dtype=np.uint8)


# ─────────────────────────────────────────────────────────────────────────────
# Elevation Loading, Opening Detection & RK4 Balance Physics
# ─────────────────────────────────────────────────────────────────────────────

def _build_parchment_elevation(main_rgb: np.ndarray | None) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Create a straight-on architectural walnut window elevation on warm parchment."""
    canvas = _make_paper(W, H, seed=37, grain_std=3.0).astype(np.float32)
    win_l, win_r, win_t, win_b = 694.0, 1226.0, 390.0, 689.0

    im = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(im, "RGBA")
    # Subtle architectural facade elevation masonry/wainscot lines.
    d.rectangle([280, 180, W - 280, 860], fill=(226, 214, 191, 255), outline=(88, 70, 52, 220), width=4)
    d.rectangle([300, 200, W - 300, 840], outline=(146, 124, 96, 160), width=2)
    d.line([(240, 860), (W - 240, 860)], fill=(72, 54, 38, 230), width=6)
    for my in range(250, 840, 62):
        d.line([(300, my), (int(win_l) - 34, my)], fill=(176, 158, 132, 95), width=2)
        d.line([(int(win_r) + 34, my), (W - 300, my)], fill=(176, 158, 132, 95), width=2)
    # Recessed walnut architectural window frame.
    d.rectangle([int(win_l) - 34, int(win_t) - 34, int(win_r) + 34, int(win_b) + 34], fill=(92, 66, 44, 255), outline=(44, 30, 20, 255), width=4)
    d.rectangle([int(win_l) - 18, int(win_t) - 18, int(win_r) + 18, int(win_b) + 18], fill=(66, 46, 30, 255), outline=(36, 24, 16, 255), width=3)

    if main_rgb is not None:
        inner = _cover_resize(main_rgb, int(win_r - win_l), int(win_b - win_t), focus_x=0.5, focus_y=0.45)
        inner = (inner.astype(np.float32) * 0.72 + np.array([28.0, 20.0, 14.0], dtype=np.float32) * 0.28).astype(np.uint8)
        im.paste(Image.fromarray(inner, "RGB"), (int(win_l), int(win_t)))
    else:
        d.rectangle([int(win_l), int(win_t), int(win_r), int(win_b)], fill=(64, 48, 36, 255))

    return np.asarray(im, dtype=np.float32), (win_l, win_r, win_t, win_b)


def _detect_central_opening(world_rgb: np.ndarray) -> tuple[float, float, float, float]:
    """Detect a clean central rectangular opening on an architectural elevation, safely bounded."""
    gray = cv2.cvtColor(np.clip(world_rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    h, w = gray.shape
    cx, cy = w * 0.5, h * 0.5
    # Scan inside the central region for a dark recessed opening.
    roi = gray[int(h * 0.24):int(h * 0.76), int(w * 0.24):int(w * 0.76)]
    p25 = float(np.percentile(roi, 25))
    mask = (roi <= min(125.0, p25 + 18.0)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    best = None
    best_score = 0.0
    for lbl in range(1, n_lbl):
        area = float(stats[lbl, cv2.CC_STAT_AREA])
        bw = float(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = float(stats[lbl, cv2.CC_STAT_HEIGHT])
        if area < roi.size * 0.14 or bw < w * 0.18 or bh < h * 0.18:
            continue
        bx = stats[lbl, cv2.CC_STAT_LEFT] + int(w * 0.24)
        by = stats[lbl, cv2.CC_STAT_TOP] + int(h * 0.24)
        dist = math.hypot((bx + bw * 0.5 - cx) / w, (by + bh * 0.5 - cy) / h)
        score = area * (1.0 - min(0.8, dist))
        if score > best_score:
            best_score = score
            best = (float(bx), float(bx + bw), float(by), float(by + bh))
    if best is None:
        return (694.0, 1226.0, 390.0, 689.0)
    wl, wr, wt, wb = best
    # Clamp sensible proportions so shutters never collapse or clip.
    if (wr - wl) > w * 0.52 or (wb - wt) > h * 0.48:
        return (694.0, 1226.0, 390.0, 689.0)
    return wl, wr, wt, wb


def _simulate_balance_physics(duration_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Simulate real damped-oscillation torque physics via RK4 scaled to ``duration_s``."""
    dt = 1.0 / 300.0
    n_steps = max(2, int(round(duration_s / dt)) + 1)
    ts = np.arange(n_steps) * dt
    thetas = np.zeros(n_steps, dtype=np.float64)

    t_ring = 0.54 * duration_s
    t_w1 = 0.60 * duration_s
    t_w2 = 0.64 * duration_s

    k_grav, c_damp, tau_unit = 62.0, 5.4, 18.6
    theta = omega = 0.0
    applied_ring = applied_w1 = applied_w2 = False

    for i in range(n_steps):
        t = ts[i]
        if not applied_ring and t >= t_ring:
            omega -= 1.18
            applied_ring = True
        if not applied_w1 and t >= t_w1:
            omega += 1.35
            applied_w1 = True
        if not applied_w2 and t >= t_w2:
            omega += 1.56
            applied_w2 = True

        m_left = 1.0 if t >= t_ring else 0.0
        m_right = (0.56 if t >= t_w1 else 0.0) + (0.44 if t >= t_w2 else 0.0)
        c_eff = c_damp if t < t_w2 else 4.65

        def deriv(th: float, om: float) -> tuple[float, float]:
            return om, (m_right - m_left) * tau_unit * math.cos(th) - c_eff * om - k_grav * math.sin(th)

        k1_t, k1_w = deriv(theta, omega)
        k2_t, k2_w = deriv(theta + 0.5 * dt * k1_t, omega + 0.5 * dt * k1_w)
        k3_t, k3_w = deriv(theta + 0.5 * dt * k2_t, omega + 0.5 * dt * k2_w)
        k4_t, k4_w = deriv(theta + dt * k3_t, omega + dt * k3_w)
        theta += (dt / 6.0) * (k1_t + 2 * k2_t + 2 * k3_t + k4_t)
        omega += (dt / 6.0) * (k1_w + 2 * k2_w + 2 * k3_w + k4_w)
        thetas[i] = theta
    return ts, thetas


def _blit_rgba(dst_rgb: np.ndarray, src_rgba: np.ndarray, cx: float, cy: float, *, scale: float = 1.0, alpha_mul: float = 1.0, angle_deg: float = 0.0) -> None:
    if alpha_mul <= 0.001 or scale <= 0.001:
        return
    sh, sw = src_rgba.shape[:2]
    nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    spr = cv2.resize(src_rgba, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC) if (nw != sw or nh != sh) else src_rgba
    if abs(angle_deg) > 0.01:
        M = cv2.getRotationMatrix2D((nw * 0.5, nh * 0.5), angle_deg, 1.0)
        ca, sa = abs(M[0, 0]), abs(M[0, 1])
        bw, bh = int(math.ceil(nh * sa + nw * ca)), int(math.ceil(nh * ca + nw * sa))
        M[0, 2] += bw * 0.5 - nw * 0.5
        M[1, 2] += bh * 0.5 - nh * 0.5
        spr = cv2.warpAffine(spr, M, (bw, bh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        nh, nw = spr.shape[:2]
    x0, y0 = int(round(cx - nw * 0.5)), int(round(cy - nh * 0.5))
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(dst_rgb.shape[1], x0 + nw), min(dst_rgb.shape[0], y0 + nh)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    patch = spr[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0]
    a = (patch[..., 3:4].astype(np.float32) / 255.0) * float(alpha_mul)
    dst_rgb[dy0:dy1, dx0:dx1] = dst_rgb[dy0:dy1, dx0:dx1] * (1.0 - a) + patch[..., :3].astype(np.float32) * a


def _warp_quad_onto(dst_rgb: np.ndarray, src_rgba: np.ndarray, quad_scr: np.ndarray, *, brightness: float = 1.0) -> None:
    sh, sw = src_rgba.shape[:2]
    src_pts = np.array([[0.0, 0.0], [sw - 1.0, 0.0], [sw - 1.0, sh - 1.0], [0.0, sh - 1.0]], dtype=np.float32)
    dst_pts = np.asarray(quad_scr, dtype=np.float32)
    x0, y0 = max(0, int(math.floor(dst_pts[:, 0].min())) - 2), max(0, int(math.floor(dst_pts[:, 1].min())) - 2)
    x1, y1 = min(dst_rgb.shape[1], int(math.ceil(dst_pts[:, 0].max())) + 2), min(dst_rgb.shape[0], int(math.ceil(dst_pts[:, 1].max())) + 2)
    if x1 <= x0 or y1 <= y0:
        return
    H_mat = cv2.getPerspectiveTransform(src_pts, dst_pts - np.array([x0, y0], dtype=np.float32))
    warped = cv2.warpPerspective(src_rgba, H_mat, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    a = warped[..., 3:4].astype(np.float32) / 255.0
    rgb = np.clip(warped[..., :3].astype(np.float32) * float(brightness), 0.0, 255.0)
    dst_rgb[y0:y1, x0:x1] = dst_rgb[y0:y1, x0:x1] * (1.0 - a) + rgb * a


def _draw_line_aa(dst: np.ndarray, p0: tuple[float, float], p1: tuple[float, float], color_rgb: tuple[int, int, int], width_px: float, alpha: float = 1.0) -> None:
    if alpha <= 0.001:
        return
    x0, y0 = max(0, int(min(p0[0], p1[0]) - width_px - 3)), max(0, int(min(p0[1], p1[1]) - width_px - 3))
    x1, y1 = min(W, int(max(p0[0], p1[0]) + width_px + 3)), min(H, int(max(p0[1], p1[1]) + width_px + 3))
    if x1 <= x0 or y1 <= y0:
        return
    m = np.zeros((y1 - y0, x1 - x0), dtype=np.float32)
    sc = 16
    cv2.line(m, (int(round((p0[0] - x0) * sc)), int(round((p0[1] - y0) * sc))), (int(round((p1[0] - x0) * sc)), int(round((p1[1] - y0) * sc))), 1.0, max(1, int(round(width_px))), cv2.LINE_AA, shift=4)
    a = (m * alpha)[..., None]
    dst[y0:y1, x0:x1] = dst[y0:y1, x0:x1] * (1.0 - a) + np.array(color_rgb, dtype=np.float32)[None, None, :] * a


def render_clockwork_explainer(ctx: AnimationContext) -> Path:
    """Render an architectural clockwork explainer with 3D shutters, RK4 balance physics, and convex lens."""
    dur = clamp_duration(ctx.duration_s)
    main_rgb = _load_rgb(ctx.main_image)

    # Load supplied or generated elevation plate, cleanly falling back to framed main_image on parchment.
    elev_rgb: np.ndarray | None = None
    first_plate = Path(ctx.plates[0]) if (ctx.plates and ctx.plates[0] is not None) else None
    try:
        if first_plate is not None and first_plate.is_file():
            elev_rgb = _load_rgb(first_plate)
    except OSError:
        elev_rgb = None
    if elev_rgb is None and ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
        beats_hint = "; ".join(beats_of(ctx.spec)[:4])
        with tempfile.TemporaryDirectory(prefix="bti-clockwork-", ignore_cleanup_errors=True) as td:
            generated = generate_story_plates(
                ctx.spec,
                "clockwork_explainer",
                [
                    (
                        "elevation",
                        "16:9 straight-on architectural copperplate & watercolor elevation on warm archival "
                        "parchment paper (#F3EBD9), featuring a single clean centered dark rectangular workshop "
                        f"window opening matching: {beats_hint}. Crisp sepia ink linework, NO people, NO shutters, "
                        "NO text, NO letters, NO borders.",
                    ),
                ],
                Path(td),
            )
            if generated.get("elevation"):
                elev_rgb = _load_rgb(generated["elevation"])
        if elev_rgb is None:
            logger.warning(
                "clockwork_explainer got no usable elevation plate from agy; falling back to parchment elevation"
            )

    if elev_rgb is not None:
        base_world = _cover_resize(elev_rgb, W, H, focus_x=0.5, focus_y=0.5).astype(np.float32)
        win_l, win_r, win_t, win_b = _detect_central_opening(base_world)
    else:
        base_world, (win_l, win_r, win_t, win_b) = _build_parchment_elevation(main_rgb)

    win_cx, win_w, win_h = 0.5 * (win_l + win_r), win_r - win_l, win_b - win_t
    flap_split_y = win_t + win_h * 0.73
    seam_gap = 3.0
    leaf_w, leaf_h, flap_h = (win_w - seam_gap) * 0.5, flap_split_y - win_t, win_b - flap_split_y

    # Proportional balance geometry anchored on window sill.
    sill_y = win_b - 4.0
    scale_cx = win_cx
    scale_pivot_y = sill_y - 173.0
    half_beam = max(72.0, min(110.0, win_w * 0.195))
    cord_len = 75.0
    pan_rx, pan_ry = 31.0, 8.5
    pad_x = win_cx - half_beam - 38.0
    box_x = win_cx + half_beam + 38.0
    mirror_hinge_x, mirror_hinge_y = win_r + 10.0, win_b - 46.0
    mirror_end_x, mirror_end_y = win_r - 58.0, win_b - 134.0
    mirror_radius = max(44.0, min(60.0, win_h * 0.19))

    strip = np.concatenate([base_world[40:H - 40, 0:24], base_world[40:H - 40, W - 24:W]], axis=1)
    edge_paper = tuple(float(v) for v in np.median(strip.reshape(-1, 3), axis=0))

    textures = _make_shutter_textures(leaf_w, leaf_h, win_w, flap_h, ss=3)
    keeper_rgba, bolt_rgba = _make_latch_sprites(ss=4)
    sc_assets = _make_scale_sprites(half_beam, ss=4)
    mirror_rgba = _make_convex_mirror(mirror_radius, main_rgb, ss=4)

    ts_phys, th_phys = _simulate_balance_physics(dur)
    dt_phys = ts_phys[1] - ts_phys[0]
    vig = _vignette(W, H, strength=0.17, floor=0.76)

    cap_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cap_layer, "RGBA")
    cap_font = _font("ital", 33)
    cap_text = _clean_text(ctx.spec.get("title"), "Architectural Elevation")
    tw = cd.textlength(cap_text, font=cap_font)
    cd.text(((W - tw) * 0.5, 984), cap_text, font=cap_font, fill=(*INK, 232))
    cd.line([((W - tw) * 0.5 - 64, 1003), ((W - tw) * 0.5 - 22, 1003)], fill=(*INK, 118), width=1)
    cd.line([((W + tw) * 0.5 + 22, 1003), ((W + tw) * 0.5 + 64, 1003)], fill=(*INK, 118), width=1)
    cap_rgba = np.asarray(cap_layer, dtype=np.uint8)

    def _cam(u: float) -> tuple[float, float, float]:
        win_cy = 0.5 * (win_t + win_b) + 22.0
        if u < 0.28:
            su = _ss01(u, 0.0, 0.28)
            z = math.exp(math.log(1.0) + (math.log(1.06) - math.log(1.0)) * su)
            cx, cy = 960.0 + (win_cx - 960.0) * su * 0.25, 540.0 + (win_cy - 540.0) * su * 0.25
        elif u < 0.43:
            su = _ss01(u, 0.28, 0.43)
            z = math.exp(math.log(1.06) + (math.log(1.25) - math.log(1.06)) * su)
            cx, cy = 960.0 + (win_cx - 960.0) * (0.25 + 0.75 * su), 540.0 + (win_cy - 540.0) * (0.25 + 0.75 * su)
        elif u < 0.53:
            su = _ss01(u, 0.43, 0.53)
            z = math.exp(math.log(1.25) + (math.log(2.15) - math.log(1.25)) * su)
            cx, cy = win_cx, win_cy + 16.0 * su
        elif u < 0.75:
            z, cx, cy = 2.15, win_cx, win_cy + 16.0
        elif u < 0.85:
            su = _ss01(u, 0.75, 0.85)
            z = math.exp(math.log(2.15) + (math.log(1.48) - math.log(2.15)) * su)
            cx, cy = win_cx, win_cy + 16.0 - 24.0 * su
        else:
            z, cx, cy = 1.48, win_cx, win_cy - 8.0
        hw, hh = W * 0.5 / z, H * 0.5 / z
        return z, max(hw, min(W - hw, cx)), max(hh, min(H - hh, cy))

    def _w2s(wx: float, wy: float, z: float, cx: float, cy: float) -> tuple[float, float]:
        return (wx - cx) * z + W * 0.5, (wy - cy) * z + H * 0.5

    def _p3(x: float, y: float, z3: float) -> tuple[float, float]:
        focal = 1380.0
        s = focal / max(240.0, focal - z3)
        return win_cx + (x - win_cx) * s, (0.5 * (win_t + win_b)) + (y - 0.5 * (win_t + win_b)) * s

    def _glow(dst: np.ndarray, wx: float, wy: float, rx: float, ry: float, z: float, cx: float, cy: float, strength: float) -> None:
        if strength <= 0.002:
            return
        sx, sy = _w2s(wx, wy, z, cx, cy)
        rxs, rys = max(2.0, rx * z), max(2.0, ry * z)
        x0, x1 = max(0, int(sx - rxs * 1.8)), min(W, int(sx + rxs * 1.8))
        y0, y1 = max(0, int(sy - rys * 1.8)), min(H, int(sy + rys * 1.8))
        if x1 <= x0 or y1 <= y0:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        g = np.exp(-(((xx - sx) / rxs) ** 2 + ((yy - sy) / rys) ** 2)) * strength
        dst[y0:y1, x0:x1] = np.clip(dst[y0:y1, x0:x1] + np.array((255.0, 198.0, 108.0), dtype=np.float32) * g[..., None], 0.0, 255.0)

    def _arc(fu: float, p0: tuple[float, float], p1: tuple[float, float], lift_h: float) -> tuple[float, float]:
        eu = ease_in_out_cubic(fu)
        return p0[0] + (p1[0] - p0[0]) * eu, p0[1] + (p1[1] - p0[1]) * eu - lift_h * math.sin(math.pi * eu)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        zoom, cam_cx, cam_cy = _cam(u)
        M = np.array([[zoom, 0.0, W * 0.5 - cam_cx * zoom], [0.0, zoom, H * 0.5 - cam_cy * zoom]], dtype=np.float32)
        frame = cv2.warpAffine(base_world, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=edge_paper)

        flicker = 1.0 + 0.07 * math.sin(t * 7.3) + 0.04 * math.sin(t * 13.1 + 1.2)
        open_prog = ease_in_out_cubic(_ss01(u, 0.31, 0.43))
        if open_prog > 0.001:
            _glow(frame, win_cx - 32.0, sill_y - 120.0, 240.0, 145.0, zoom, cam_cx, cam_cy, 0.22 * open_prog * flicker)

        scale_vis = _ss01(u, 0.37, 0.42)
        if scale_vis > 0.01:
            idx = min(len(th_phys) - 1, max(0, int(round(t / dt_phys))))
            theta = float(th_phys[idx]) if u >= 0.525 else 0.0
            cos_t, sin_t = math.cos(theta), math.sin(theta)
            lx, ly = scale_cx - half_beam * cos_t, scale_pivot_y - half_beam * sin_t
            rx, ry = scale_cx + half_beam * cos_t, scale_pivot_y + half_beam * sin_t
            l_pan_cx, l_pan_y = lx, ly + cord_len
            r_pan_cx, r_pan_y = rx, ry + cord_len
            sc_s = zoom / 4.0

            st_sx, st_sy = _w2s(scale_cx, sill_y, zoom, cam_cx, cam_cy)
            stand_rgba = sc_assets["stand"]
            _blit_rgba(frame, stand_rgba, st_sx + (stand_rgba.shape[1] * 0.5 - sc_assets["stand_cx"]) * sc_s, st_sy + (stand_rgba.shape[0] * 0.5 - sc_assets["stand_base_y"]) * sc_s, scale=sc_s, alpha_mul=scale_vis)

            piv_sx, piv_sy = _w2s(scale_cx, scale_pivot_y, zoom, cam_cx, cam_cy)
            beam_rgba = sc_assets["beam"]
            rot_deg = -math.degrees(theta)
            piv_off = 0.08 * beam_rgba.shape[0] * sc_s
            rad_r = math.radians(-rot_deg)
            _blit_rgba(frame, beam_rgba, piv_sx + piv_off * math.sin(rad_r), piv_sy - piv_off * math.cos(rad_r), scale=sc_s, alpha_mul=scale_vis, angle_deg=rot_deg)

            def _pan(tip_x: float, tip_y: float, pcx_w: float, py_w: float, items: list[tuple[np.ndarray, float, float]]) -> None:
                tsx, tsy = _w2s(tip_x, tip_y, zoom, cam_cx, cam_cy)
                b_eye = _w2s(pcx_w, py_w - pan_ry * 0.80, zoom, cam_cx, cam_cy)
                l_eye = _w2s(pcx_w - pan_rx * 0.90, py_w + pan_ry * 0.36, zoom, cam_cx, cam_cy)
                r_eye = _w2s(pcx_w + pan_rx * 0.90, py_w + pan_ry * 0.36, zoom, cam_cx, cam_cy)
                _draw_line_aa(frame, (tsx, tsy), b_eye, (92, 68, 34), max(1.0, 1.3 * zoom), 0.88 * scale_vis)
                psx, psy = _w2s(pcx_w, py_w, zoom, cam_cx, cam_cy)
                pback, pfront = sc_assets["pan_back"], sc_assets["pan_front"]
                pdx = psx + (pback.shape[1] * 0.5 - sc_assets["pan_cx"]) * sc_s
                pdy = psy + (pback.shape[0] * 0.5 - sc_assets["pan_rim_y"]) * sc_s
                _blit_rgba(frame, pback, pdx, pdy, scale=sc_s, alpha_mul=scale_vis)
                for spr, ix_w, iy_w in items:
                    isx, isy = _w2s(ix_w, iy_w, zoom, cam_cx, cam_cy)
                    _blit_rgba(frame, spr, isx, isy, scale=sc_s, alpha_mul=scale_vis)
                _blit_rgba(frame, pfront, pdx, pdy, scale=sc_s, alpha_mul=scale_vis)
                for eye in (l_eye, r_eye):
                    _draw_line_aa(frame, (tsx, tsy), eye, (66, 46, 22), max(1.2, 1.8 * zoom), 0.92 * scale_vis)
                    _draw_line_aa(frame, (tsx, tsy), eye, (192, 152, 74), max(0.8, 0.9 * zoom), 0.90 * scale_vis)

            ring_in, ring_fly = [], None
            if u < 0.517:
                ring_fly = (pad_x, sill_y - 12.0)
            elif u < 0.54:
                ring_fly = _arc((u - 0.517) / 0.023, (pad_x, sill_y - 12.0), (l_pan_cx, l_pan_y - 3.5), 54.0)
            else:
                ring_in.append((sc_assets["ring"], l_pan_cx, l_pan_y - 3.5))

            right_in, weights_fly = [], []
            for start_u, end_u, spr, off_x, off_y in ((0.58, 0.60, sc_assets["w1"], -8.0, -4.0), (0.62, 0.64, sc_assets["w2"], 10.5, -2.5)):
                rest = (box_x + off_x * 0.6, sill_y - 12.0)
                if u < start_u:
                    weights_fly.append((spr, rest[0], rest[1]))
                elif u < end_u:
                    fx, fy = _arc((u - start_u) / (end_u - start_u), rest, (r_pan_cx + off_x, r_pan_y + off_y), 56.0)
                    weights_fly.append((spr, fx, fy))
                else:
                    right_in.append((spr, r_pan_cx + off_x, r_pan_y + off_y))

            _pan(lx, ly, l_pan_cx, l_pan_y, ring_in)
            _pan(rx, ry, r_pan_cx, r_pan_y, right_in)
            if ring_fly is not None:
                _blit_rgba(frame, sc_assets["ring"], *_w2s(ring_fly[0], ring_fly[1], zoom, cam_cx, cam_cy), scale=sc_s, alpha_mul=scale_vis)
            for spr, wx_f, wy_f in weights_fly:
                _blit_rgba(frame, spr, *_w2s(wx_f, wy_f, zoom, cam_cx, cam_cy), scale=sc_s, alpha_mul=scale_vis)

            if 0.71 <= u <= 0.79:
                _glow(frame, scale_cx, scale_pivot_y - 42.0, 26.0, 26.0, zoom, cam_cx, cam_cy, 0.75 * math.sin(math.pi * _ss01(u, 0.71, 0.79)))

        # Lower hinged oak counter flap.
        flap_deg = 108.0 * ease_in_out_cubic(_ss01(u, 0.31, 0.425))
        flap_rad = math.radians(flap_deg)
        f_tl = _w2s(*_p3(win_l, win_b - flap_h * math.cos(flap_rad), flap_h * math.sin(flap_rad)), zoom, cam_cx, cam_cy)
        f_tr = _w2s(*_p3(win_r, win_b - flap_h * math.cos(flap_rad), flap_h * math.sin(flap_rad)), zoom, cam_cx, cam_cy)
        f_br = _w2s(*_p3(win_r, win_b, 0.0), zoom, cam_cx, cam_cy)
        f_bl = _w2s(*_p3(win_l, win_b, 0.0), zoom, cam_cx, cam_cy)
        if flap_deg < 90.0:
            _warp_quad_onto(frame, textures["flap_outer"], np.array([f_tl, f_tr, f_br, f_bl], dtype=np.float32), brightness=1.0 - 0.14 * math.sin(flap_rad))
        else:
            _warp_quad_onto(frame, textures["flap_inner"], np.array([f_bl, f_br, f_tr, f_tl], dtype=np.float32), brightness=1.02)
            _draw_line_aa(frame, f_tl, f_tr, (58, 40, 26), max(2.2, 6.0 * zoom), 0.96)
            ch_a = _ss01(flap_deg, 82.0, 100.0)
            for jx, fwx in ((win_l + 6, win_l + 28), (win_r - 6, win_r - 28)):
                _draw_line_aa(frame, _w2s(jx, win_b - 54.0, zoom, cam_cx, cam_cy), _w2s(*_p3(fwx, win_b - flap_h * math.cos(flap_rad), flap_h * math.sin(flap_rad)), zoom, cam_cx, cam_cy), (42, 34, 28), max(1.4, 2.2 * zoom), 0.90 * ch_a)

        # Twin upper wooden shutters swinging open 165° in true 3D perspective.
        shut_deg = 165.0 * ease_in_out_cubic(_ss01(u, 0.31, 0.425))
        shut_rad = math.radians(shut_deg)
        if shut_deg < 12.0:
            leak = (0.35 + 0.65 * _ss01(u, 0.11, 0.21)) * (1.0 - _ss01(shut_deg, 0.0, 8.0)) * flicker
            _draw_line_aa(frame, _w2s(win_cx, win_t + 8, zoom, cam_cx, cam_cy), _w2s(win_cx, flap_split_y - 6, zoom, cam_cx, cam_cy), (255, 198, 104), max(2.2, 4.2 * zoom), 0.72 * leak)
            _glow(frame, win_cx, 0.5 * (win_t + flap_split_y), 32.0, 96.0, zoom, cam_cx, cam_cy, 0.28 * leak)

        latch_u = _ss01(u, 0.275, 0.305)
        latch_lift = ease_out_back(latch_u, 1.35) * 26.0 if latch_u > 0.0 else 0.0
        for side in ("left", "right"):
            is_left = side == "left"
            hx = win_l if is_left else win_r
            dir_s = 1.0 if is_left else -1.0
            ox3, oz3 = hx + dir_s * leaf_w * math.cos(shut_rad), leaf_w * math.sin(shut_rad)
            p_ht = _w2s(*_p3(hx, win_t, 0.0), zoom, cam_cx, cam_cy)
            p_hb = _w2s(*_p3(hx, flap_split_y, 0.0), zoom, cam_cx, cam_cy)
            p_ot = _w2s(*_p3(ox3, win_t, oz3), zoom, cam_cx, cam_cy)
            p_ob = _w2s(*_p3(ox3, flap_split_y, oz3), zoom, cam_cx, cam_cy)
            if shut_deg <= 90.0:
                quad = np.array([p_ht, p_ot, p_ob, p_hb] if is_left else [p_ot, p_ht, p_hb, p_ob], dtype=np.float32)
                _warp_quad_onto(frame, textures[f"{side}_outer"], quad, brightness=1.0 - 0.16 * math.sin(shut_rad))
            else:
                quad = np.array([p_ot, p_ht, p_hb, p_ob] if is_left else [p_ht, p_ot, p_ob, p_hb], dtype=np.float32)
                _warp_quad_onto(frame, textures[f"{side}_inner"], quad, brightness=0.90 + 0.10 * abs(math.cos(shut_rad)))
            if is_left and shut_deg < 86.0:
                lx3 = hx + dir_s * (leaf_w * 0.94) * math.cos(shut_rad)
                lz3 = (leaf_w * 0.94) * math.sin(shut_rad) + 2.0
                ly_mid = 0.5 * (win_t + flap_split_y)
                cos_f = max(0.08, math.cos(shut_rad))
                for spr, ly_p in ((keeper_rgba, ly_mid), (bolt_rgba, ly_mid - latch_lift)):
                    sw_s, sh_s = max(1, int(round(spr.shape[1] * (zoom / 4.0) * cos_f))), max(1, int(round(spr.shape[0] * (zoom / 4.0))))
                    _blit_rgba(frame, cv2.resize(spr, (sw_s, sh_s), interpolation=cv2.INTER_AREA), *_w2s(*_p3(lx3, ly_p, lz3), zoom, cam_cx, cam_cy))

        # Act III: brass-framed convex inspection lens/mirror pivots cleanly into view.
        mir_u = ease_out_back(_ss01(u, 0.76, 0.87), overshoot=0.65)
        if mir_u > 0.002:
            m_ang = math.radians(82.0 * (1.0 - min(1.04, mir_u)))
            m_wx = mirror_hinge_x + (mirror_end_x - mirror_hinge_x) * math.cos(m_ang)
            m_wy = mirror_hinge_y + (mirror_end_y - mirror_hinge_y) * (0.45 + 0.55 * min(1.04, mir_u))
            m_sx, m_sy = _w2s(m_wx, m_wy, zoom, cam_cx, cam_cy)
            h_sx, h_sy = _w2s(mirror_hinge_x, mirror_hinge_y, zoom, cam_cx, cam_cy)
            _draw_line_aa(frame, (h_sx, h_sy), (m_sx, m_sy + mirror_radius * zoom * 1.05), (46, 36, 28), max(2.4, 4.8 * zoom), 0.96 * _ss01(u, 0.76, 0.79))
            cv2.circle(frame, (int(round(h_sx)), int(round(h_sy))), max(2, int(round(3.6 * zoom))), (196, 154, 72), -1, cv2.LINE_AA)
            cos_m = max(0.14, math.cos(m_ang * 0.92))
            mw, mh = max(2, int(round(mirror_rgba.shape[1] * (zoom / 4.0) * cos_m))), max(2, int(round(mirror_rgba.shape[0] * (zoom / 4.0))))
            _blit_rgba(frame, cv2.resize(mirror_rgba, (mw, mh), interpolation=cv2.INTER_AREA if (zoom / 4.0) < 1.0 else cv2.INTER_CUBIC), m_sx, m_sy, alpha_mul=_ss01(u, 0.76, 0.79))

        cap_a = _ss01(u, 0.035, 0.08) * (1.0 - _ss01(u, 0.225, 0.265))
        if cap_a > 0.005:
            a = (cap_rgba[..., 3:4].astype(np.float32) / 255.0) * cap_a
            frame = frame * (1.0 - a) + cap_rgba[..., :3].astype(np.float32) * a

        return frame

    return render_clip(ctx, frame_fn, vignette=vig)
