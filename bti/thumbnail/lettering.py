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


def swatches(im):
    sample = im.resize((320, 180), Image.Resampling.LANCZOS).convert("RGB")
    quantized = sample.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette()
    return [(tuple(palette[i * 3:i * 3 + 3]), count / (320 * 180))
            for count, i in quantized.getcolors()]


def dark_field(im):
    luma = lambda color: .299 * color[0] + .587 * color[1] + .114 * color[2]
    swatch = min((color for color, share in swatches(im) if share >= .02), key=luma)
    scale = min(1, 45 / max(1, luma(swatch)))
    return tuple(int(channel * scale) for channel in swatch)
