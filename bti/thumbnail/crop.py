"""Crop and placement geometry in source pixels, with frame fractions at the edges."""
from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

ASPECT = 16 / 9
SIZE = (1920, 1080)
STAMP = (.71, .73)
MARK_X, MARK_Y = .04, .045
MAX_DETAIL_AREA = .45
INFERRED_HEAD_HEIGHT = .22


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.y1 - self.y0

    @property
    def area(self):
        return self.width * self.height

    @property
    def center(self):
        return (self.x0 + self.width / 2, self.y0 + self.height / 2)

    def coords(self):
        return self.x0, self.y0, self.x1, self.y1

    def contains(self, other):
        tolerance = 1e-8
        return (self.x0 - tolerance <= other.x0 <= other.x1 <= self.x1 + tolerance
                and self.y0 - tolerance <= other.y0 <= other.y1 <= self.y1 + tolerance)

    def overlaps(self, other):
        return self.overlap_area(other) > 1e-12

    def overlap_area(self, other):
        return (max(0, min(self.x1, other.x1) - max(self.x0, other.x0))
                * max(0, min(self.y1, other.y1) - max(self.y0, other.y0)))

    def grow(self, margin):
        return Box(self.x0 - margin, self.y0 - margin, self.x1 + margin, self.y1 + margin)


FRAME = Box(0, 0, 1, 1)


@dataclass(frozen=True)
class Region:
    name: str
    box: Box
    person: bool = False
    face: bool = False
    nude: bool = False
    subject: bool = False
    words: str = ""
    inferred_head: bool = False
    group: bool = False


def head_regions(regions):
    """Keep annotated heads and infer the top 22% for people without one."""
    annotated = [region for region in regions if region.face]
    inferred = []
    for region in regions:
        if not region.person or region.face:
            continue
        body = region.box
        upper = Box(body.x0, body.y0, body.x1, body.y0 + .45 * body.height)
        if any(upper.x0 <= head.box.center[0] <= upper.x1
               and upper.y0 <= head.box.center[1] <= upper.y1
               and body.overlap_area(head.box) >= .60 * head.box.area for head in annotated):
            continue
        head = Box(body.x0, body.y0, body.x1, body.y0 + INFERRED_HEAD_HEIGHT * body.height)
        inferred.append(Region(region.name, head, person=True, face=True, nude=region.nude,
                               words=region.words, inferred_head=True))
    return annotated + inferred


def _estimated_head_clearance(crop, bands):
    # Prefer a clean break around an estimated head, where the supplied
    # person box can include more hair or headwear than the estimate.
    total = 0
    for band in bands:
        visible = crop.overlap_area(band) / band.area
        total += min(visible, 1 - visible)
    return total


@dataclass(frozen=True)
class Crop:
    box: Box
    mode: str = "cover"
    region: Region | None = None
    notes: tuple[str, ...] = ()
    head_edge_overlap: float = 0
    placement: Box | None = None

    @property
    def frame(self):
        if self.placement is not None:
            return self.placement
        if self.mode == "cover":
            return FRAME
        aspect = self.box.width / self.box.height
        w, h = min(1, aspect / ASPECT), min(1, ASPECT / aspect)
        return Box((1 - w) / 2, (1 - h) / 2, (1 + w) / 2, (1 + h) / 2)

    def project(self, box):
        f, p = self.frame, self.box
        return Box(f.x0 + (box.x0 - p.x0) * f.width / p.width, f.y0 + (box.y0 - p.y0) * f.height / p.height,
                   f.x0 + (box.x1 - p.x0) * f.width / p.width, f.y0 + (box.y1 - p.y0) * f.height / p.height)

    def upscale(self, size):
        return max(size[0] * self.frame.width / self.box.width, size[1] * self.frame.height / self.box.height)


def _clamp(value, low, high):
    return min(max(value, low), high)


def _union(boxes):
    return Box(min(r.x0 for r in boxes), min(r.y0 for r in boxes),
               max(r.x1 for r in boxes), max(r.y1 for r in boxes))


def _nude_area(box, nudes):
    # Sweep the clipped rectangles so overlapping annotations are counted once.
    clipped = [Box(max(box.x0, n.x0), max(box.y0, n.y0), min(box.x1, n.x1), min(box.y1, n.y1))
               for n in nudes if box.overlaps(n)]
    xs = sorted({x for r in clipped for x in (r.x0, r.x1)})
    area = 0
    for left, right in zip(xs, xs[1:]):
        bottom = 0
        height = 0
        for top, end in sorted((r.y0, r.y1) for r in clipped if r.x0 <= left < r.x1):
            height += max(0, end - max(bottom, top))
            bottom = max(bottom, end)
        area += (right - left) * height
    return area


def whole_crop(size, regions):
    w, h = size
    full = Box(0, 0, w, h)
    if not 1.45 <= w / h <= 2.2:
        notes = ("whole_nude_contained",) if any(r.nude for r in regions) else ()
        return Crop(full, "contain", notes=notes)
    ch = min(h, w / ASPECT)
    cw = ch * ASPECT
    people = [r.box for r in regions if r.person]
    subjects = people + [r.box for r in regions if r.subject]
    focus = _union(subjects) if subjects else full
    cx, cy = focus.center
    limits = Box(0, 0, max(0, w - cw), max(0, h - ch))
    if people:
        person = _union(people)
        limits = Box(max(0, person.x1 - cw), max(0, person.y1 - ch),
                     min(limits.x1, person.x0), min(limits.y1, person.y0))
    if limits.width < -1e-8 or limits.height < -1e-8:
        notes = ("whole_preserved_people",)
        if any(r.nude for r in regions):
            notes += ("whole_nude_contained",)
        return Crop(full, "contain", notes=notes)
    x, y = _clamp(cx - cw / 2, limits.x0, limits.x1), _clamp(cy - ch / 2, limits.y0, limits.y1)
    box = Box(x, y, x + cw, y + ch)
    nudes = [r.box for r in regions if r.nude]
    if _nude_area(box, nudes) > box.area / 2:
        return Crop(full, "contain", notes=("whole_nude_contained",))
    return Crop(box)


def mark_boxes(mark_size):
    w, h = mark_size
    return (Box(MARK_X, MARK_Y, MARK_X + w, MARK_Y + h),
            Box(1 - MARK_X - w, MARK_Y, 1 - MARK_X, MARK_Y + h))


def _outside(region, obstacle, cw, ch):
    # Limits on the crop origin for each way the focal box can miss an obstacle.
    return ((0, region.x1 - obstacle.x0 * cw), (1, region.y1 - obstacle.y0 * ch),
            (2, region.x0 - obstacle.x1 * cw), (3, region.y0 - obstacle.y1 * ch))


def _inset_origins(region, cw, ch, *, top=.04):
    """Origins that keep the region inside the inset and below the top band."""
    return Box(region.x1 - .96 * cw, region.y1 - .96 * ch,
               region.x0 - .04 * cw, region.y0 - top * ch)


def _intersect(a, b):
    box = Box(max(a.x0, b.x0), max(a.y0, b.y0), min(a.x1, b.x1), min(a.y1, b.y1))
    return box if box.width >= -1e-8 and box.height >= -1e-8 else None


def _required_heads(focus, heads):
    # A head intersecting the required area cannot be left outside the crop.
    required = focus
    while True:
        expanded = _union([required, *(head for head in heads if required.overlaps(head))])
        if expanded == required:
            return required
        required = expanded


def _preserve_heads(bounds, heads, cw, ch, *, top=.04):
    """Partition the allowed origins so every head is inset or outside."""
    domains = {bounds}
    for head in heads:
        remaining = set()
        for domain in domains:
            envelope = Box(domain.x0, domain.y0, domain.x1 + cw, domain.y1 + ch)
            if not envelope.overlaps(head):
                remaining.add(domain)
                continue
            left, right = head.x0 - cw, head.x1
            # Separate the four outside cases by horizontal position so
            # their interiors never overlap.
            allowed = (
                Box(domain.x0, domain.y0, left, domain.y1),
                Box(right, domain.y0, domain.x1, domain.y1),
                Box(left, domain.y0, right, head.y0 - ch),
                Box(left, head.y1, right, domain.y1),
                _inset_origins(head, cw, ch, top=top),
            )
            remaining.update(area for choice in allowed if (area := _intersect(domain, choice)) is not None)
        domains = remaining
        if not domains:
            break
    return domains


def _origins(size, region, required, heads, cw, ch, mark_size, nudes):
    w, h = size
    focal = region.box
    cx, cy = focal.center
    x_target = cx - cw / 2
    # Use the upper third of the annotated face box as an eye-line estimate.
    y_target = focal.y0 + .35 * focal.height - .38 * ch if region.face else cy - ch / 2
    base = _intersect(_inset_origins(required, cw, ch),
                      Box(0, max(0, cy - .65 * ch), w - cw, min(h - ch, cy - .35 * ch)))
    if base is None:
        return
    stamp = Box(*STAMP, 1, 1)
    options = set()
    for domain in _preserve_heads(base, heads, cw, ch):
        for mark in mark_boxes(mark_size):
            for stamp_side in _outside(focal, stamp, cw, ch)[:2]:
                for mark_side in _outside(focal, mark, cw, ch):
                    limits = list(domain.coords())
                    for index, edge in (stamp_side, mark_side):
                        limits[index] = (max if index < 2 else min)(limits[index], edge)
                    x0, y0, x1, y1 = limits
                    if x0 > x1 + 1e-8 or y0 > y1 + 1e-8:
                        continue
                    xs = [_clamp(x_target, x0, x1), x0, x1]
                    ys = [_clamp(y_target, y0, y1), y0, y1]
                    for nude in nudes:
                        xs.extend(_clamp(edge, x0, x1) for edge in (nude.x0 - cw, nude.x1))
                        ys.extend(_clamp(edge, y0, y1) for edge in (nude.y0 - ch, nude.y1))
                    options.update((x, y) for x in xs for y in ys)
    for x, y in sorted(options, key=lambda xy: (abs((xy[0] - x_target) / cw) + abs((xy[1] - y_target) / ch), xy)):
        yield Box(x, y, x + cw, y + ch)


def detail_crops(size, region, regions, mark_size):
    """Yield 16:9 candidates with intact heads and bounded painting coverage."""
    r = region.box
    annotations = head_regions(regions)
    heads = [item.box for item in annotations]
    inferred = {item.name for item in annotations if item.inferred_head}
    bands = [Box(item.box.x0, item.box.y0, item.box.x1,
                 item.box.y0 + 2 * INFERRED_HEAD_HEIGHT * item.box.height)
             for item in regions if not item.face and item.name in inferred]
    required = _required_heads(r, heads)
    others = [head for head in heads if not required.contains(head)]
    h_min = max(SIZE[1] / 1.6, r.height / .65, required.width / (ASPECT * .92), required.height / .92)
    cy = r.center[1]
    area_limit = sqrt(MAX_DETAIL_AREA * size[0] * size[1] / ASPECT)
    available = min(size[1], size[0] / ASPECT, cy / .35, (size[1] - cy) / .35, area_limit)
    if h_min > available:
        return
    target = r.height / .50
    min_share = .22 if region.face else .35
    preferred = _clamp(r.height / min_share, h_min, available)
    heights = {h_min, preferred, available, _clamp(target, h_min, available)}
    for low, high in ((h_min, preferred), (preferred, available)):
        heights.update(low + (high - low) * i / 32 for i in range(1, 32))
    nudes = [item.box for item in regions if item.nude]
    alternatives = []
    for h in sorted(heights, key=lambda length: (abs(length - target), length)):
        for box in _origins(size, region, required, others, h * ASPECT, h, mark_size, nudes):
            dominated = _nude_area(box, nudes) > box.area / 2
            if dominated and not (region.face and box.y1 <= r.y1 + r.height * .5):
                continue
            notes = []
            if region.inferred_head:
                notes.append("detail_inferred_head")
            if r.height / h < min_share - 1e-8:
                notes.append("detail_widened")
            if nudes:
                notes.append("detail_nude_face" if region.face else "detail_avoids_nude")
            crop = Crop(box, region=region, notes=tuple(notes), head_edge_overlap=_estimated_head_clearance(box, bands))
            if bands:
                alternatives.append(crop)
            else:
                yield crop
    yield from sorted(alternatives, key=lambda crop: crop.head_edge_overlap)


def detail_crop(size, region, regions, mark_size):
    return next(detail_crops(size, region, regions, mark_size), None)
