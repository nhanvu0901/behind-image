"""Pillow type masks and painting-derived colors for the thumbnail layouts."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

from bti.engine.vfx import cap_ratio, font

from .crop import MARK_X, Box, mark_boxes

PAPER, INK = (244, 239, 228), (23, 22, 18)
TYPE = "eb_medium"


def _linear(value):
    v = value / 255
    return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4


LINEAR = np.array([_linear(i) for i in range(256)])
LUMA = np.array([.2126, .7152, .0722])


@dataclass(frozen=True)
class Lettering:
    mask: Image.Image
    xy: tuple[int, int]
    ink: tuple[int, int, int]
    corner: str

    def box(self, size):
        x, y = self.xy
        w, h = size
        return Box(x / w, y / h, (x + self.mask.width) / w, (y + self.mask.height) / h)

    def paint(self, canvas, opacity=1):
        mask = self.mask if opacity == 1 else self.mask.point(lambda a: round(a * opacity))
        canvas.paste(self.ink, self.xy, mask)


def glyph_luminance(canvas, mask, xy):
    x, y = xy
    image = canvas.crop((x, y, x + mask.width, y + mask.height))
    pixels = np.asarray(image)[np.asarray(mask) >= 128]
    return LINEAR[pixels] @ LUMA


def contrast(ink, background):
    ink_luma = LINEAR[list(ink)] @ LUMA
    return (np.maximum(ink_luma, background) + .05) / (np.minimum(ink_luma, background) + .05)


def ink_options(background):
    if not background.size:
        return []
    choices = [(float(np.mean(contrast(ink, background) >= 4.5)), ink) for ink in (PAPER, INK)]
    return [ink for share, ink in sorted(choices, key=lambda item: -item[0]) if share >= .90]


def choose_ink(canvas, mask, xy):
    return next(iter(ink_options(glyph_luminance(canvas, mask, xy))), None)


def face(cap):
    return font(TYPE, max(1, round(cap / cap_ratio(TYPE))))


def line_mask(text, typeface):
    x0, y0, x1, y1 = typeface.getbbox(text, anchor="ls")
    mask = Image.new("L", (x1 - x0, y1 - y0))
    ImageDraw.Draw(mask).text((-x0, -y0), text, anchor="ls", font=typeface, fill=255)
    if bounds := mask.getbbox():
        return mask.crop(bounds), (x0 + bounds[0], y0 + bounds[1])
    return mask, (x0, y0)


@lru_cache(maxsize=8)
def mark_mask(h):
    # Small capitals echo the channel card's uppercase treatment.
    large, small = (face(h * cap) for cap in (.032, .025))
    mask = Image.new("L", (round(h * .38), round(h * .09)))
    draw, x, baseline = ImageDraw.Draw(mask), 4.0, round(h * .06)
    for word in ("Raking", "Light"):
        for i, ch in enumerate(word):
            typeface = large if i == 0 else small
            draw.text((round(x), baseline), ch.upper(), anchor="ls", font=typeface, fill=255)
            x += typeface.getlength(ch.upper())
        x += large.getlength(" ")
    return mask.crop(mask.getbbox())


def mark(canvas, people, *, preferred=None, inks=None):
    w, h = canvas.size
    mask = mark_mask(h)
    mw, mh = mask.width / w, mask.height / h
    if preferred == "bottom_left":
        specs = [("bottom_left", Box(MARK_X, .96 - mh, MARK_X + mw, .96))]
    else:
        specs = zip(("top_left", "top_right"), mark_boxes((mw, mh)))
    for corner, bounds in specs:
        if preferred and preferred != corner:
            continue
        xy = (round(bounds.x0 * w), round(bounds.y0 * h))
        actual = Box(xy[0] / w, xy[1] / h, (xy[0] + mask.width) / w, (xy[1] + mask.height) / h)
        if any(actual.overlaps(p) for p in people):
            continue
        for color in ink_options(glyph_luminance(canvas, mask, xy)):
            if inks is None or color in inks:
                return Lettering(mask, xy, color, corner)
    return None


def swatches(im, subject=None):
    sample = im.resize((320, 180), Image.Resampling.LANCZOS).convert("RGB")
    quantized = sample.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette()
    local = set()
    if subject:
        coords = [min(limit, max(0, round(val * limit))) for val, limit in zip(subject.coords(), (320, 180, 320, 180))]
        local = {i for _, i in quantized.crop(tuple(coords)).getcolors()} if coords[0] < coords[2] and coords[1] < coords[3] else set()
    return [(tuple(palette[i * 3:i * 3 + 3]), count / (320 * 180), i in local)
            for count, i in quantized.getcolors()]


def dark_field(im):
    luma = lambda color: .299 * color[0] + .587 * color[1] + .114 * color[2]
    swatch = min((color for color, share, _ in swatches(im) if share >= .02), key=luma)
    scale = min(1, 45 / max(1, luma(swatch)))
    return tuple(int(channel * scale) for channel in swatch)


# D65 sRGB matrices. Work in Lab for hue/chroma and in linear RGB for contrast.
_RGB_XYZ = np.array([[.4124564, .3575761, .1804375],
                     [.2126729, .7151522, .0721750],
                     [.0193339, .1191920, .9503041]])
_WHITE = np.array([.95047, 1, 1.08883])
_XYZ_RGB = np.linalg.inv(_RGB_XYZ)
_DELTA = 6 / 29


def _lab(rgb):
    xyz = (_RGB_XYZ @ LINEAR[list(rgb)]) / _WHITE
    x, y, z = np.where(xyz > _DELTA ** 3, np.cbrt(xyz), xyz / (3 * _DELTA ** 2) + 4 / 29)
    return np.array([116 * y - 16, 500 * (x - y), 200 * (y - z)])


def _from_lab(light, a, b):
    y = (light + 16) / 116
    xyz = np.array([y + a / 500, y, y - b / 200])
    linear = _XYZ_RGB @ (_WHITE * np.where(xyz > _DELTA, xyz ** 3, 3 * _DELTA ** 2 * (xyz - 4 / 29)))
    if np.min(linear) < -1e-6 or np.max(linear) > 1.000001:
        return None
    linear = np.clip(linear, 0, 1)
    rgb = np.where(linear > .0031308, 1.055 * linear ** (1 / 2.4) - .055, 12.92 * linear)
    return tuple(np.rint(255 * rgb).astype(int).tolist())


def _palette_choice(palette, background, base, *, extended=False):
    base_lab = _lab(base)
    accepted = None
    closest = None
    limit = 20 if extended else 12
    shifts = (*range(-20, -11), *range(12, 21)) if extended else range(-12, 13)
    for rgb, share, local in palette:
        if not local and share < .02:
            continue
        light, a, b = _lab(rgb)
        if not 18 <= np.hypot(a, b) <= 48:
            continue
        for delta in shifts:
            ink = _from_lab(light + delta, a, b)
            if ink is None:
                continue
            lab = _lab(ink)
            chroma = float(np.hypot(*lab[1:]))
            shift = float(lab[0] - light)
            if not 18 <= chroma <= 48 or abs(shift) > limit or (extended and abs(shift) <= 12):
                continue
            distance = float(np.linalg.norm(lab - base_lab))
            ratios = contrast(ink, background)
            coverage = float(np.mean(ratios >= 4.5))
            tenth = float(np.quantile(ratios, .10))
            measured = {"rgb": ink, "swatch": rgb, "on_subject": local, "chroma": round(chroma, 2),
                        "delta_e76": round(distance, 2), "contrast_p10": round(tenth, 2),
                        "contrast_coverage": round(coverage, 4), "lightness_shift": round(shift, 2)}
            if distance >= 20 and coverage >= .90:
                rank = (chroma if extended else 0, local, tenth, -abs(delta), ink)
                if accepted is None or rank > accepted[0]:
                    accepted = rank, measured
            else:
                rank = (distance >= 20, coverage, tenth, distance)
                if closest is None or rank > closest[0]:
                    closest = rank, measured
    if accepted:
        return {"reason": "applied", **accepted[1]}
    if closest:
        return {"reason": "contrast" if closest[0][0] else "delta_e", **closest[1]}
    return {"reason": "chroma_or_gamut"}


def accent_choice(crop_palette, whole_palette, background, base):
    """Try the current crop first, then the whole painting on the same glyphs."""
    if not background.size:
        return base, {"reason": "key_mask_empty", "palettes": {}}
    sources = (("crop", crop_palette), ("whole", whole_palette))
    palettes = {}
    for source, palette in sources:
        result = _palette_choice(palette, background, base)
        palettes[source] = result
        if result["reason"] == "applied":
            return result["rgb"], {"reason": "applied", "source": source, "palettes": palettes}
    extended = {source: _palette_choice(palette, background, base, extended=True)
                for source, palette in sources}
    passing = [(source, result) for source, result in extended.items() if result["reason"] == "applied"]
    if passing:
        source, result = max(passing, key=lambda item: (np.hypot(*_lab(item[1]["rgb"])[1:]), item[1]["on_subject"],
                                                        item[1]["contrast_p10"]))
        return result["rgb"], {"reason": "applied", "source": source, "lightness_limit": 20,
                               "palettes": palettes, "extended_palettes": extended}
    reason = palettes["whole"]["reason"]
    if reason == "chroma_or_gamut":
        reason = palettes["crop"]["reason"]
    return base, {"reason": reason, "palettes": palettes, "extended_palettes": extended}
