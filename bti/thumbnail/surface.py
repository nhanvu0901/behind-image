"""Isolate the painted surface before composing or resampling a thumbnail."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor

from PIL import Image, ImageStat

from bti.media import contentbox

from .crop import Box

BORDER_LUMA_LIMIT = 18


@dataclass(frozen=True)
class PaintedSurface:
    image: Image.Image
    box: Box
    source_size: tuple[int, int]

    def source_fractions(self, crop):
        """Map a crop measured on the painted surface to the stored photo."""
        w, h = self.source_size
        x, y = self.box.x0, self.box.y0
        return [round((crop.x0 + x) / w, 8), round((crop.y0 + y) / h, 8),
                round((crop.x1 + x) / w, 8), round((crop.y1 + y) / h, 8)]


def _trim_rows(luma, bounds):
    left, top, right, bottom = bounds

    def ground(y):
        stat = ImageStat.Stat(luma.crop((left, y, right, y + 1)))
        return stat.mean[0] < BORDER_LUMA_LIMIT and stat.stddev[0] <= contentbox.SD_GROUND

    while top < bottom and ground(top):
        top += 1
    if top == bottom:
        return None
    while bottom > top + 1 and ground(bottom - 1):
        bottom -= 1
    return left, top, right, bottom


def _detect(image):
    full = (0, 0, *image.size)
    luma = image.convert("L")
    transposed = luma.transpose(Image.Transpose.TRANSPOSE)
    bounds = full
    while True:
        rows = _trim_rows(luma, bounds)
        if rows is None:
            return full  # No observed transition from the ground to paint.
        x0, y0, x1, y1 = rows
        cols = _trim_rows(transposed, (y0, x0, y1, x1))
        if cols is None:
            return full
        y0, x0, y1, x1 = cols
        current = (x0, y0, x1, y1)
        if current == bounds:
            return current
        bounds = current


def painted_surface(image, asset):
    w, h = image.size
    dw, dh = asset.get("width") or w, asset.get("height") or h
    if stored := contentbox.clean(asset.get("content_box"), dw, dh):
        x0, y0, x1, y1 = stored
        # Use whole pixels on the inside of the recorded box so Lanczos never
        # samples the museum backdrop, even when the asset size was reconciled.
        box = (ceil(x0 * w / dw), ceil(y0 * h / dh), floor(x1 * w / dw), floor(y1 * h / dh))
    else:
        box = _detect(image)
    if box[0] >= box[2] or box[1] >= box[3]:
        box = _detect(image)
    surface = image if box == (0, 0, w, h) else image.crop(box)
    return PaintedSurface(surface, Box(*box), (w, h))
