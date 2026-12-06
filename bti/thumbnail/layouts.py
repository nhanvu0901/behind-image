"""The three headline compositions and their shared placement rules."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import ceil, floor, sqrt

from PIL import Image, ImageChops

from .caption import WORD, phrase_breaks, split_text, words
from .crop import (
    ASPECT, MAX_DETAIL_AREA, SIZE, STAMP, Box, Crop, _nude_area, _preserve_heads,
)
from .lettering import (
    INK, PAPER, Lettering, accent_choice, face, glyph_luminance, ink_options, line_mask, mark,
)

TEXT_VARIANTS = ("split", "headline", "accent")
DURATION = Box(*STAMP, 1, 1)
PREVIEW = (640, 360)
MIN_KEY_SCALE = 1.2
HEADLINE_TOP = .045


def split_crop(size):
    w, h = size
    if w > h:
        height = min(.50, ASPECT * h / w)
        width = height * w / h / ASPECT
        placement = Box((1 - width) / 2, 1 - height, (1 + width) / 2, 1)
    else:
        width = w / h / ASPECT
        placement = Box(1 - width, 0, 1, 1)
    return Crop(Box(0, 0, w, h), "split", placement=placement)


def text_crops(size, detail, subjects, heads, regions, kind, head_top):
    w, h = size
    head_boxes = [head.box for head in heads]
    nudes = [item.box for item in regions if item.nude]
    initial = detail.box if detail else None
    max_h = min(h, w / ASPECT, sqrt(MAX_DETAIL_AREA * w * h / ASPECT))
    options = {}
    for priority, subject in enumerate(subjects):
        focus = subject.box
        focus_x, focus_y = focus.center
        min_h = max(SIZE[1] / 1.6, focus.width / ASPECT / .92 if kind == "accent" else 0)
        if min_h > max_h:
            continue
        head_fit = focus.height / (.96 - head_top)
        preferred_h = initial.height if initial else focus.height / .45
        heights = {min_h, max_h, min(max_h, max(min_h, preferred_h))}
        if subject.face and min_h <= head_fit <= max_h:
            heights.add(head_fit)
        heights.update(min_h + (max_h - min_h) * i / 24 for i in range(1, 24))
        for ch in heights:
            cw = ASPECT * ch
            if kind == "accent":
                # Put the main object or face in the right 55% of the frame.
                x0 = max(0, focus.x1 - .96 * cw, focus_x - .86 * cw)
                x1 = min(w - cw, focus.x0 - .04 * cw, focus_x - .55 * cw)
                y0 = max(0, focus.y1 - .96 * ch)
                y1 = min(h - ch, focus.y0 - .04 * ch)
                desired_x, desired_y = focus_x - .74 * cw, focus_y - .39 * ch
            else:
                # Leave room for the headline. Keep the center of the
                # original detail visible even if its region is broad.
                x0, x1 = max(0, focus_x - .90 * cw), min(w - cw, focus_x - .10 * cw)
                y0 = max(0, focus_y - .87 * ch)
                y1 = min(h - ch, focus_y - head_top * ch)
                desired_x, desired_y = focus_x - .50 * cw, focus_y - .54 * ch
            if x0 > x1 + 1e-8 or y0 > y1 + 1e-8:
                continue
            domains = _preserve_heads(Box(x0, y0, x1, y1), head_boxes, cw, ch, top=head_top)
            for domain in domains:
                tx = min(max(desired_x, domain.x0), domain.x1)
                ty = min(max(desired_y, domain.y0), domain.y1)
                for x in {domain.x0, domain.x1, tx, (domain.x0 + domain.x1) / 2}:
                    for y in {domain.y0, domain.y1, ty, (domain.y0 + domain.y1) / 2}:
                        # Keep Pillow's sample box within the source even
                        # when computing a maximal crop incurs roundoff.
                        box = Box(max(0, x), max(0, y), min(w, x + cw), min(h, y + ch))
                        if nudes and _nude_area(box, nudes) > box.area / 2:
                            continue
                        if kind == "headline" and box.overlap_area(focus) < .70 * focus.area:
                            continue
                        if kind == "headline":
                            omitted = sum(initial.contains(head) and not box.contains(head)
                                          for head in head_boxes) if initial else 0
                            reference_x, reference_y = (initial.x0, initial.y0) if initial else (desired_x, desired_y)
                            rank = (omitted, priority, -box.overlap_area(focus) / focus.area,
                                    abs(ch - preferred_h) / h + abs(x - reference_x) / w + abs(y - reference_y) / h)
                        else:
                            share = focus.height / ch
                            rank = (priority, abs(share - .45) + abs(x - desired_x) / cw + abs(y - desired_y) / ch)
                        previous = options.get(box)
                        if previous is None or rank < previous[0]:
                            options[box] = rank, Crop(box, region=subject)
    return [crop for _, crop in sorted(options.values(), key=lambda item: (*item[0], item[1].box.coords()))]


@dataclass(frozen=True)
class Style:
    caps: tuple[float, ...]
    line_break: int | None


@dataclass(frozen=True)
class Line:
    text: str
    mask: Image.Image
    top: int
    cap: int
    key_layer: tuple[Image.Image, int, int] | None = None


@lru_cache(maxsize=512)
def _line(text, cap_share, height, key):
    typeface = face(cap_share * height)
    mask, (left, top) = line_mask(text, typeface)
    key_layer = None
    if key:
        match = next((match for match in WORD.finditer(text) if words(match[0]) == [key]), None)
        if match:
            # Cut the key from the already kerned full line, preserving the
            # glyph placement at its neighbors and excluding trailing punctuation.
            start = round(typeface.getlength(text[:match.start()])) - left
            end = round(typeface.getlength(text[:match.end()])) - left
            x0, x1 = max(0, start), min(mask.width, end)
            key_layer = (mask.crop((x0, 0, x1, mask.height)), x0, 0)
    return Line(text, mask, top, -typeface.getbbox("H", anchor="ls")[1], key_layer)


def styles_for(kind, caption, wrapped=False):
    text = caption["text"]
    smaller_caps = (92, 91, 90) if kind == "headline" else (90,)
    caps = (*range(159, 90, -5), *smaller_caps)
    if kind == "headline" and not wrapped:
        return [Style((cap / 1000,), None) for cap in caps]
    breaks = list(dict.fromkeys([caption["break"], *phrase_breaks(text)]))
    if kind != "accent":
        return [Style((cap / 1000,) * 2, i) for i in breaks for cap in caps]
    styles = []
    for scale, minimum_cap in ((1.42, 129), (1.22, 111), (MIN_KEY_SCALE, 109)):
        for i in breaks:
            key_on_first = caption["key"] in words(split_text(text, i)[0])
            for cap in range(159, minimum_cap - 1, -2):
                primary = cap / 1000
                secondary = primary / scale
                caps = (primary, secondary) if key_on_first else (secondary, primary)
                styles.append(Style(caps, i))
    return styles


def typeset(kind, caption, style, size):
    text = caption["text"]
    lines = split_text(text, style.line_break) if style.line_break else (text,)
    layers = []
    key = caption["key"] if kind == "accent" else None
    for text, cap in zip(lines, style.caps):
        layer = _line(text, cap, size[1], key)
        layers.append(layer)
        if layer.key_layer:
            key = None
    smallest, largest = min(line.cap for line in layers), max(line.cap for line in layers)
    if smallest / size[1] < .09 or largest / size[1] > .16:
        return layers, ()
    if kind == "accent" and not MIN_KEY_SCALE <= largest / smallest <= 1.80:
        return layers, ()
    if len(layers) == 1:
        return layers, (0,)
    first, second = layers
    leading = round(1.40 * max(first.cap, second.cap))
    offset = leading + second.top - first.top
    return layers, (0, offset)


def _separated(layers, origins, gap):
    if len(layers) < 2:
        return True
    (x0, y0), (x1, y1) = origins
    first, second = (line.mask for line in layers)
    overlap = min(y0 + first.height + gap, y1 + second.height) - y1
    if overlap <= 0:
        return True
    legible = second.crop((0, 0, second.width, overlap))
    for dy in range(gap + 1):
        start = y1 - y0 - dy
        above = first.crop((x1 - x0, start, x1 - x0 + second.width, start + overlap))
        if ImageChops.multiply(above, legible).getbbox():
            return False
    return True


def _headline_bottom(heads, limit):
    return min(limit, min((head.y0 for head in heads), default=1))


def _positions(kind, size, layers, offsets, frame, heads, obstacles=()):
    w, h = size
    width = max(line.mask.width for line in layers)
    height = offsets[-1] + layers[-1].mask.height
    if kind == "split":
        side = frame.height == 1
        right, bottom = (frame.x0 + .03, .96) if side else (.94, frame.y0 - .03)
        if width <= round((right - .06) * w) + 3 and height <= round((bottom - .10) * h):
            yield round(.06 * w), round((bottom * h - height) / 2 + .04 * h)
    elif kind == "headline":
        bottom = _headline_bottom(heads, frame.y1)
        if width <= round(.86 * w) and height <= round((bottom - HEADLINE_TOP) * h):
            first = min((head.x0 for head in heads), default=.07)
            centered = (w - width) / 2
            aligned = min(max(first, .07), .93 - width / w) * w
            for y in (.091, .072, .057, HEADLINE_TOP, .112, .134):
                if round(y * h) + height <= bottom * h + 1e-8:
                    for x in dict.fromkeys([round(centered), round(aligned)]):
                        yield x, round(y * h)
    else:
        if width <= round(.61 * w):
            targets = (.50, .48, .52, .46, .54, .44, .56, .42, .58, .40, .60, .38, .62,
                       .36, .64, .34, .66, .32, .68, .30, .70, .28, .72, .26, .74, .24, .76,
                       .22, .78, .20, .80, .18, .82, .16, .84, .14, .86)
            x = round(.05 * w)
            # Include positions next to obstacle edges. A narrow space
            # between a head and the answer can fall between grid steps.
            edges = set()
            for line, offset in zip(layers, offsets):
                for obstacle in obstacles:
                    if x < obstacle.x1 * w and x + line.mask.width > obstacle.x0 * w:
                        edges.add(floor(obstacle.y0 * h) - offset - line.mask.height - 1)
                        edges.add(ceil(obstacle.y1 * h) - offset + 1)
            edges.update((ceil(.05 * h), floor(.95 * h) - height))
            rows = dict.fromkeys([*(round(center * h - height / 2) for center in targets),
                                  *sorted(edges, key=lambda y: (abs(y + height / 2 - h / 2), y))])
            for y in rows:
                if y >= .05 * h and y + height <= .95 * h:
                    yield x, y


def _scrim(canvas, ink, box, *, horizontal):
    # A neutral wash at up to 18% that feathers into the surrounding art.
    extent = canvas.height if horizontal else canvas.width
    end = box.y1 if horizontal else box.x1
    feather = round(.035 * canvas.width)
    edge = round(end * extent)
    alpha = Image.new("L", (extent, 1))
    alpha.putdata([round(255 * .18 * min(1, max(0, (edge + feather - i) / feather))) for i in range(extent)])
    wash = alpha.transpose(Image.Transpose.TRANSPOSE) if horizontal else alpha
    canvas.paste((0, 0, 0) if ink == PAPER else (255, 255, 255), (0, 0, *canvas.size),
                 wash.resize(canvas.size, Image.Resampling.NEAREST))


@dataclass(frozen=True)
class Position:
    style: Style
    origins: tuple[tuple[float, float], ...]
    base: tuple[int, int, int]
    scrim: Box | None = None


def _layout_mark(kind, canvas, obstacles, inks=None):
    corner = "bottom_left" if kind == "headline" else None
    logo = mark(canvas, obstacles, preferred=corner, inks=inks)
    return logo or (mark(canvas, obstacles, inks=inks) if corner else None)


def _positions_for(kind, crop, canvas, heads, answer, styles, band, checks, scrim=False):
    w, h = canvas.size
    obstacles = [*heads, DURATION]
    if kind == "accent" and answer and crop.box.overlaps(answer):
        obstacles.append(crop.project(answer).grow(.03))
    wash = Box(0, 0, .66, band.y1) if scrim else None
    backdrops = [(None, canvas)]
    if wash:
        backdrops = []
        for ink in (PAPER, INK):
            backdrop = canvas.copy()
            _scrim(backdrop, ink, wash, horizontal=kind == "headline")
            backdrops.append((ink, backdrop))
    for style, layers, offsets in styles:
        if not offsets or sum(line.mask.width * line.mask.height for line in layers) > .24 * w * h:
            continue
        for x, y in _positions(kind, canvas.size, layers, offsets, band, heads, obstacles):
            xs = [x + (max(line.mask.width for line in layers) - line.mask.width) // 2
                  if kind == "headline" else x for line in layers]
            yx = [(left, y + top) for left, top in zip(xs, offsets)]
            boxes = [Box(left / w, top / h, (left + line.mask.width) / w, (top + line.mask.height) / h)
                     for line, (left, top) in zip(layers, yx)]
            if any(box.overlaps(obstacle) for box in boxes for obstacle in obstacles):
                continue
            if not _separated(layers, yx, max(1, round(h / 180))):
                continue
            checks["geometry"] += 1
            for ink, backdrop in backdrops:
                readable = set((PAPER, INK) if ink is None else (ink,))
                for line, xy in zip(layers, yx):
                    readable.intersection_update(ink_options(glyph_luminance(backdrop, line.mask, xy)))
                    if not readable:
                        break
                if not readable:
                    continue
                checks["contrast"] += 1
                if _layout_mark(kind, backdrop, [*heads, *boxes]):
                    checks["preview"] += 1
                    origins = tuple((.06 if kind == "split" else .05 if kind == "accent" else left / w,
                                     top / h) for left, top in yx)
                    yield Position(style, origins, PAPER if PAPER in readable else INK, wash)


def positions_for(kind, crop, canvas, heads, answer, styles, head_top, checks):
    band = Box(0, 0, 1, head_top) if kind == "headline" else crop.frame
    yield from _positions_for(kind, crop, canvas, heads, answer, styles, band, checks)
    if kind != "split":
        yield from _positions_for(kind, crop, canvas, heads, answer, styles, band, checks, scrim=True)


def apply_position(kind, crop, canvas, position, caption, heads, crop_palette=(), whole_palette=(), answer=None):
    layers, offsets = typeset(kind, caption, position.style, canvas.size)
    if not offsets:
        return None
    w, h = canvas.size
    lettering = [Lettering(line.mask, (round(x * w), round(y * h)), position.base, kind)
                 for line, (x, y) in zip(layers, position.origins)]
    boxes = [line.box(canvas.size) for line in lettering]
    if sum(box.area for box in boxes) > .24:
        return None
    if kind == "headline":
        bottom = _headline_bottom(heads, .31 if len(layers) == 2 else .24)
        if any(box.x0 < .07 - 1 / w or box.x1 > .93 + 1 / w or box.y1 > bottom for box in boxes):
            return None
    if kind == "accent" and any(box.x1 > .66 + 1 / w or box.y0 < .05 - 1 / h or box.y1 > .95 + 1 / h
                                for box in boxes):
        return None
    obstacles = [*heads, DURATION]
    if answer and crop.box.overlaps(answer):
        obstacles.append(crop.project(answer).grow(.03))
    if any(box.overlaps(obstacle) for box in boxes for obstacle in obstacles):
        return None
    if kind == "split" and crop.frame.height == 1 and max(box.x1 for box in boxes) > crop.frame.x0 + .03 + 1 / w:
        return None
    if not _separated(layers, [line.xy for line in lettering], max(1, round(h / 180))):
        return None
    plain = canvas
    if position.scrim:
        plain = canvas.copy()
        _scrim(plain, position.base, position.scrim, horizontal=kind == "headline")
    if not all(position.base in ink_options(glyph_luminance(plain, line.mask, line.xy)) for line in lettering):
        return None
    accents = []
    accent_check = None
    if kind == "accent":
        for spec, line in zip(layers, lettering):
            if spec.key_layer:
                mask, dx, dy = spec.key_layer
                xy = (line.xy[0] + dx, line.xy[1] + dy)
                accent, accent_check = accent_choice(crop_palette, whole_palette, glyph_luminance(plain, mask, xy),
                                                    position.base)
                accents.append(Lettering(mask, xy, accent, kind))
    mark_inks = {position.base, *(letter.ink for letter in accents)}
    keep_clear = [*heads, *boxes]
    logo = _layout_mark(kind, plain, keep_clear, inks=mark_inks) or _layout_mark(kind, plain, keep_clear)
    if logo is None:
        return None
    if logo.ink not in mark_inks and len(mark_inks) == 2:
        accents = []
        accent_check["reason"] = "mark_fill_limit"
    for line in [*lettering, *accents, logo]:
        line.paint(plain)
    metadata = {"text_lines": [line.text for line in layers], "text_boxes": [box.coords() for box in boxes],
                "cap_heights": [round(line.cap / h, 4) for line in layers],
                "break": position.style.line_break, "fill": position.base,
                "accent": next((line.ink for line in accents if line.ink != position.base), None),
                "scrim": .18 if position.scrim else 0}
    if kind == "accent":
        metadata["accent_check"] = accent_check or {"reason": "key_mask_empty", "palettes": {}}
        cap_heights = [line.cap for line in layers]
        metadata["key_scale"] = round(max(cap_heights) / min(cap_heights), 3)
    return plain, logo, metadata
