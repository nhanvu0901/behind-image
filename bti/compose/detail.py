"""Policy for close painting views and the automatic locator."""
from __future__ import annotations

import re
from itertools import combinations, product

from bti.engine.camera_motion import frame_rect
from bti.visual.helpers import point_is_person

from bti.draft.camera import head_cut, heads_in_region, strict_inside_or_matte
from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID as MAGNIFIER, LocatorMagnifier
from bti.engine.viewchecks import HI_MARGIN, box_inside_frame, region_point_box, sharp_limit, whole_painting_frame
from bti.engine.vfx import H, W
from bti.visual.views import (
    annotated_heads, near_whole, painted_frame, region_fit, region_view_fits, region_zoom_limit, visible_area, visible_share,
)

CLOSE_REGION_AREA_SHARE = 0.15
CLOSE_HOLD_S = 4.0
PAINTING_DISSOLVE_S = 0.5
MAGNIFY_REGION_AREA_SHARE = 0.02  # 0 leaves tiny details to the pointer and DOC-01 rules.
MAGNIFY_MAX_FRAME_SPAN = 0.16  # The detail spans at most this fraction of either frame axis.
PAINTING_CAMERAS = ("STATIC-01", "CAM-01", "CAM-03", "CAM-05")


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def small_region(box, painting, fraction):
    return bool(box and 0 < _area(box) < _area(painting) * fraction)


def reframe_region(pose, asset, painting, focus, devices, required_heads, *, device_score=None):
    """Score translations and zooms of the requested view within the visibility constraints."""
    heads = list(annotated_heads(asset).values())
    width = asset.get("width") or painting[2]
    height = asset.get("height") or painting[3]
    whole_zoom = min(pose[2], whole_painting_frame(width, height, painting)[2])
    required = [*devices, *required_heads, *(box for box, share in focus if share == 1)]
    allowed = [region_zoom_limit(box, share) for box, share in focus]
    max_zoom = min(sharp_limit(width, height), *allowed) if allowed else pose[2]
    if required:
        union = (min(b[0] for b in required), min(b[1] for b in required),
                 max(b[2] for b in required), max(b[3] for b in required))
        max_zoom = min(max_zoom, region_fit(union))
    max_zoom = max(whole_zoom, max_zoom)

    # Include the requested and limiting zooms and sample the space between.
    zooms = {whole_zoom, max_zoom, min(pose[2], max_zoom)}
    zoom = max_zoom
    while zoom > whole_zoom:
        zooms.add(zoom)
        zoom /= 1.04
    zooms.update(z for box, _ in focus if whole_zoom <= (z := region_fit(box)) <= max_zoom)

    # A person occupying much more of a prop shot than the prop can dominate
    # even with a complete head. Estimate their visible upper body from the
    # head, and charge only for the excess over the subject's screen area.
    people = [(l - .45 * (r - l), t, r + .45 * (r - l), b + 1.5 * (b - t))
              for l, t, r, b in heads]
    prop = not required_heads and any(share < 1 for _, share in focus)
    reference = [box for box, _ in focus] or required
    center_x = sum((b[0] + b[2]) / 2 for b in reference) / len(reference) if reference else pose[0]
    center_y = sum((b[1] + b[3]) / 2 for b in reference) / len(reference) if reference else pose[1]
    best = None
    for z in sorted(zooms, reverse=True):
        hw, hh = W / (2 * z), H / (2 * z)
        xs, ys = {pose[0]}, {pose[1]}
        for left, top, right, bottom in reference:
            xs.add((left + right) / 2)
            ys.add((top + bottom) / 2)
        for left, top, right, bottom in required + reference + heads:
            xs.update((right - hw + .05, left + hw - .05))
            ys.update((bottom - hh + .05, top + hh - .05))
        for left, top, right, bottom in heads:
            xs.update((left - hw - .05, right + hw + .05))
            ys.update((top - hh - .05, bottom + hh + .05))
        candidates = {strict_inside_or_matte(x, y, z, painting) for x in xs for y in ys}
        for candidate in candidates:
            if (any(not box_inside_frame(box, *candidate, tol=0)[0] for box in devices)
                    or any(not box_inside_frame(box, *candidate, tol=1)[0] for box in required_heads)
                    or any(not region_view_fits(box, candidate, share) for box, share in focus)
                    or any(head_cut(box, candidate, sliver=0) for box in heads)):
                continue
            frame = painted_frame(candidate, painting)
            visible = sum(visible_area(box, frame) for box in reference)
            cost = 0.0
            if prop:
                competing = max((visible_area(body, frame) for head, body in zip(heads, people)
                                 if box_inside_frame(head, *candidate, tol=1)[0]), default=0.0)
                cost = max(0.0, competing - 1.5 * visible) * .4
            # A compact outline loses more when cropped than the same area
            # along an elongated region such as a garment.
            weight = min((visible_share(box, frame)**1.2 for box, share in focus if share < 1
                          and .65 <= (box[2] - box[0]) / (box[3] - box[1]) <= 1.5), default=1.0)
            screen_share = (visible * weight - cost) * z**2 / (W * H)
            center_distance = ((candidate[0] - center_x) / W)**2 + ((candidate[1] - center_y) / H)**2 if prop else 0
            distance = ((candidate[0] - pose[0]) / W)**2 + ((candidate[1] - pose[1]) / H)**2
            score = (not near_whole(frame, painting), device_score(candidate) if device_score else (),
                     round(screen_share, 6), -center_distance, -distance, candidate)
            if best is None or score > best:
                best = score
    return best[-1] if best else None


def _contains(outer, inner):
    return (outer[0] <= inner[0] < inner[2] <= outer[2]
            and outer[1] <= inner[1] < inner[3] <= outer[3])


LABEL_MARGIN = .05


def label_edges(labels, painting, axis):
    """Labelled edges and their nominal shares of frame margin."""
    lows = [(box[axis], 0 if box[axis] <= painting[axis] else LABEL_MARGIN) for box in labels]
    highs = [(box[axis+2], 0 if box[axis+2] >= painting[axis+2] else LABEL_MARGIN) for box in labels]
    return lows, highs


def label_zoom_limit(labels, painting):
    limits = []
    for axis, span in enumerate((W, H)):
        lows, highs = label_edges(labels, painting, axis)
        limits.extend(span * (1 - low[1] - high[1]) / (high[0] - low[0])
                      for low in lows for high in highs if high[0] > low[0])
    return min(limits, default=float("inf"))


def label_center_bounds(labels, painting, axis, half, margin=LABEL_MARGIN):
    return (max(min(painting[axis+2], box[axis+2] + 2 * half * margin) - half for box in labels),
            min(max(painting[axis], box[axis] - 2 * half * margin) + half for box in labels))


def labels_fit(labels, pose, painting, margin=LABEL_MARGIN):
    return all(lo - 1e-6 <= pose[axis] <= hi + 1e-6
               for axis, span in enumerate((W, H)) if labels
               for lo, hi in [label_center_bounds(labels, painting, axis, span / (2 * pose[2]), margin)])


def label_margin(labels, pose, painting):
    """Smallest clearance as a frame share, treating the painted edge as the cap."""
    frame = frame_rect(pose)
    room = [LABEL_MARGIN]
    for axis, span in enumerate((W, H)):
        for box in labels:
            if frame[axis] > painting[axis] + 1e-6:
                room.append((box[axis] - frame[axis]) * pose[2] / span)
            if frame[axis+2] < painting[axis+2] - 1e-6:
                room.append((frame[axis+2] - box[axis+2]) * pose[2] / span)
    return min(room)


def _head_spaces(painting, heads, required):
    """Enumerate rectangles avoiding excluded heads, with whole included heads required."""
    states = {(painting, tuple(required), 0)}
    for head in heads:
        if head in required:
            continue
        next_states = set()
        for space, boxes, count in states:
            if not visible_area(head, space):
                next_states.add((space, boxes, count))
                continue
            if _contains(space, head):
                next_states.add((space, (*boxes, head), count + 1))
            l, t, r, b = space
            for part in ((l, t, min(r, head[0]), b), (max(l, head[2]), t, r, b),
                         (l, t, r, min(b, head[1])), (l, max(t, head[3]), r, b)):
                if all(_contains(part, box) for box in boxes):
                    next_states.add((part, boxes, count))
        states = next_states
    return states


def _label_zoom_range(space, painting, boxes, labels, anchors, matte, margin, cap, whole_zoom):
    """Feasible inverse zoom interval from linear centre bounds on both axes.

    An anchored frame edge can use all the available room up to the painted
    edge. Other edges must leave the requested share of the frame free.
    """
    lo, hi = 1 / cap, 1 / whole_zoom
    bounds = []
    for axis, span in enumerate((W, H)):
        if matte[axis]:
            lo = max(lo, (painting[axis+2] - painting[axis]) / span)
            center = (painting[axis] + painting[axis+2]) / 2
            bounds.append(([(center, 0)], [(center, 0)]))
            continue
        half = span / 2
        left, right = min(b[axis] for b in boxes), max(b[axis+2] for b in boxes)
        label_left, label_right = min(b[axis] for b in labels), max(b[axis+2] for b in labels)
        lower = [(space[axis], half), (right, -half)]
        upper = [(space[axis+2], -half), (left, half)]
        if anchors[axis]:
            upper.append((painting[axis], half))
        else:
            upper.append((label_left, half - margin * span))
        if anchors[axis+2]:
            lower.append((painting[axis+2], -half))
        else:
            lower.append((label_right, -half + margin * span))
        for a, slope_a in lower:
            for b, slope_b in upper:
                slope = slope_a - slope_b
                if slope > 0:
                    hi = min(hi, (b - a) / slope)
                elif slope < 0:
                    lo = max(lo, (b - a) / slope)
                elif a > b:
                    return None
        bounds.append((lower, upper))
    return (lo, hi, bounds) if lo <= hi else None


def reframe_labels(pose, asset, painting, focus, devices, required_heads, labels):
    """Keep labels whole and heads intact; minimize extra heads before maximizing margin."""
    heads = list(annotated_heads(asset).values())
    required = tuple(dict.fromkeys([*labels, *devices, *sorted(required_heads)]))
    width = asset.get("width") or painting[2]
    height = asset.get("height") or painting[3]
    cap = sharp_limit(width, height)
    whole_zoom = min(pose[2], whole_painting_frame(width, height, painting)[2])
    best = None
    for space, boxes, extra_heads in sorted(_head_spaces(painting, heads, required), key=lambda state: state[2]):
        if best and extra_heads > -best[0]:
            break
        # Each axis can stay on the painting, anchor to an available edge,
        # or use symmetrical matte if the complete painted axis fits.
        modes = []
        for axis in (0, 1):
            left = (False, True) if space[axis] == painting[axis] else (False,)
            right = (False, True) if space[axis+2] == painting[axis+2] else (False,)
            choices = [(a, b, False) for a, b in product(left, right)]
            if True in left and True in right:
                choices.append((False, False, True))
            modes.append(choices)
        for horizontal, vertical in product(*modes):
            anchors = (horizontal[0], vertical[0], horizontal[1], vertical[1])
            matte = (horizontal[2], vertical[2])

            def feasible(margin):
                return _label_zoom_range(space, painting, boxes, labels, anchors, matte, margin, cap, whole_zoom)

            margin = LABEL_MARGIN
            interval = feasible(margin)
            if interval is None:
                interval = feasible(0)
                if interval is None:
                    continue
                low, high = 0., LABEL_MARGIN
                for _ in range(24):
                    mid = (low + high) / 2
                    if feasible(mid):
                        low = mid
                    else:
                        high = mid
                margin = low
                interval = feasible(margin)
            low, high, bounds = interval
            zooms = {1 / low, 1 / high, min(max(pose[2], 1 / high), 1 / low)}
            zooms.update(z for box, share in focus if 1 / high <= (z := region_zoom_limit(box, share)) <= 1 / low)
            zoom = 1 / low
            while zoom > 1 / high:
                zooms.add(zoom)
                zoom /= 1.04
            for zoom in sorted(zooms):
                centers = []
                for axis, (lower, upper) in enumerate(bounds):
                    l = max(a + slope / zoom for a, slope in lower)
                    r = min(a + slope / zoom for a, slope in upper)
                    if l > r + 1e-6:
                        break
                    choices = {l, r, min(max(pose[axis], l), r)}
                    half = (W, H)[axis] / (2 * zoom)
                    for box, _ in focus:
                        choices.update(min(max(c, l), r) for c in ((box[axis] + box[axis+2]) / 2,
                                                                     box[axis] + half, box[axis+2] - half))
                    centers.append(choices)
                if len(centers) != 2:
                    continue
                for x, y in product(*centers):
                    candidate = (x, y, zoom)
                    frame = frame_rect(candidate)
                    if not labels_fit(labels, candidate, painting, margin):
                        continue
                    fits = all(region_view_fits(b, candidate, share) for b, share in focus)
                    reference = [box for box, _ in focus] if focus and fits else labels
                    visible = sum(visible_area(box, frame) for box in reference)
                    distance = ((x - pose[0]) / W)**2 + ((y - pose[1]) / H)**2
                    score = (-extra_heads, round(margin, 7), fits, not near_whole(painted_frame(candidate, painting), painting),
                             round(visible * zoom**2 / (W * H), 6), -distance, candidate)
                    if best is None or score > best:
                        best = score
    return best[-1] if best else None


def box_margin(box, pose, painting):
    """Smallest clearance of `box` from frame edges as a frame share, exempting painted edges."""
    frame = frame_rect(pose)
    room = [1.0]
    for axis, span in enumerate((W, H)):
        if box[axis] > painting[axis] + 1e-6:
            room.append((box[axis] - frame[axis]) * pose[2] / span)
        if box[axis+2] < painting[axis+2] - 1e-6:
            room.append((frame[axis+2] - box[axis+2]) * pose[2] / span)
    return min(room)


def centre_at_edge(subject, pose):
    return any(abs((subject[axis] + subject[axis+2]) / 2 - pose[axis]) * pose[2] / span >= .4
               for axis, span in enumerate((W, H)))


def subject_thing(moment, view, regions, cast):
    """The single marked thing, or the smallest own thing region in the view."""
    points = {p["region"] for intent in moment.get("say", [])
              for p in [*intent.get("point", []), *intent.get("labels", []),
                        *([intent["read"]] if "read" in intent else [])]}
    if points:
        if len(points) != 1:
            return None
        name = next(iter(points))
        box = region_point_box(regions.get(name))
        if box and _area(box) > 0 and not point_is_person(name, cast.values(), regions):
            return name
        return None
    member = cast.get(moment.get("about"), {})
    if member.get("kind") != "thing":
        return None
    choices = []
    for where in member.get("shown_by", []):
        name = where.get("region")
        box = region_point_box(regions.get(name))
        if box and _contains(view, box):
            choices.append((_area(box), name))
    return min(choices)[1] if choices else None


def reframe_thing(pose, asset, painting, view, subject, *, labels=(), zoom_cap=None, device_score=None):
    """Find a painted, head-free crop keeping the thing and as much context as possible."""
    heads = list(annotated_heads(asset).values())
    sx, sy = (subject[0] + subject[2]) / 2, (subject[1] + subject[3]) / 2

    def distance(candidate):
        x, y, z = candidate
        return ((x - sx) * z / W)**2 + ((y - sy) * z / H)**2

    def centre_clear(candidate):
        x, y, z = candidate
        return (abs(sx - x) * z / W <= .5 - HI_MARGIN + 1e-6
                and abs(sy - y) * z / H <= .5 - HI_MARGIN + 1e-6)

    has_head = any(box_inside_frame(head, *pose, tol=1)[0] for head in heads)
    at_edge = centre_at_edge(subject, pose)
    if not has_head and not at_edge and labels_fit(labels, pose, painting):
        return None
    old_margin = box_margin(subject, pose, painting)
    min_margin = min(LABEL_MARGIN, old_margin)
    old_devices = device_score(pose) if device_score else None
    old_centre_clear = centre_clear(pose)
    # A planned view that intentionally includes painted heads (such as a bust
    # showing who wears a garment) should not be gutted to dodge those heads.
    min_view_share = .5 if heads_in_region(heads, view) else 0.0

    # Every head-free frame lies on at least one side of each head. Keep
    # only the available rectangles that can still contain the subject.
    spaces = {painting}
    for head in heads:
        next_spaces = set()
        for l, t, r, b in spaces:
            if not visible_area(head, (l, t, r, b)):
                next_spaces.add((l, t, r, b))
                continue
            for space in ((l, t, min(r, head[0] - .05), b), (max(l, head[2] + .05), t, r, b),
                          (l, t, r, min(b, head[1] - .05)), (l, max(t, head[3] + .05), r, b)):
                if _contains(space, subject):
                    next_spaces.add(space)
        spaces = {space for space in next_spaces
                  if not any(other != space and _contains(other, space) for other in next_spaces)}
    others = {box for reg in asset.get("regions", {}).values()
              if (box := region_point_box(reg)) and box not in (view, subject) and _contains(view, box)}
    max_zoom = min(sharp_limit(asset["width"], asset["height"]), region_fit(subject))
    if zoom_cap is not None:
        max_zoom = min(max_zoom, zoom_cap)
    best = None
    for space in spaces:
        min_zoom = max(W / (space[2] - space[0]), H / (space[3] - space[1]))
        if min_zoom > max_zoom:
            continue
        # Visibility and slicing change at region edges. Include the zooms
        # where two such edges can coincide with opposite frame edges.
        local_regions = [box for box in others if visible_area(box, space)]
        boxes = [space, view, subject, *local_regions]
        edges = [sorted({edge for box in boxes for edge in (box[axis], box[axis+2])
                         if space[axis] <= edge <= space[axis+2]}) for axis in (0, 1)]
        zooms = {min_zoom, max_zoom}
        margin_zoom = label_zoom_limit(labels, painting)
        if min_zoom <= margin_zoom <= max_zoom:
            zooms.add(margin_zoom)
        # Include the zooms where the subject reaches its nominal edge margin
        # against the head-free boundary.
        if min_margin > 1e-6:
            for axis, span in enumerate((W, H)):
                for gap in (subject[axis] - space[axis], space[axis+2] - subject[axis+2]):
                    if gap > 1e-6:
                        z = span * min_margin / gap
                        if min_zoom <= z <= max_zoom:
                            zooms.add(z)
                            zooms.add(min(max_zoom, z * (1 + 1e-7)))
        # The centre crossing the tenth of the frame is another critical
        # alignment, independently of the edges of the annotated boxes.
        for axis, span, center in ((0, W, sx), (1, H, sy)):
            for edge in edges[axis]:
                gap = abs(center - edge)
                if gap:
                    for share in (.1, .9):
                        z = span * share / gap
                        if min_zoom <= z <= max_zoom:
                            zooms.add(z)
                            zooms.add(min(max_zoom, z * (1 + 1e-7)))
                            zooms.add(max(min_zoom, z * (1 - 1e-7)))
        for axis, span in enumerate((W, H)):
            zooms.update(z for a, b in combinations(edges[axis], 2)
                         if min_zoom <= (z := span / (b - a)) <= max_zoom)
        for z in sorted(zooms):
            centers = []
            for axis, half, center in ((0, W / (2*z), sx), (1, H / (2*z), sy)):
                lo = max(space[axis] + half, subject[axis+2] - half)
                hi = min(space[axis+2] - half, subject[axis] + half)
                if lo > hi + 1e-6:
                    break
                if labels:
                    label_lo, label_hi = label_center_bounds(labels, painting, axis, half)
                    lo, hi = max(lo, label_lo), min(hi, label_hi)
                    if lo > hi + 1e-6:
                        break
                choices = {lo, hi, min(max(center, lo), hi)}
                choices.update(c for c in (center - .799999 * half, center + .799999 * half) if lo <= c <= hi)
                choices.update(value for edge in edges[axis] for value in (edge - half, edge + half)
                               if lo <= value <= hi)
                centers.append(choices)
            if len(centers) != 2:
                continue
            for x in centers[0]:
                for y in centers[1]:
                    candidate = (x, y, z)
                    if not labels_fit(labels, candidate, painting):
                        continue
                    if device_score is not None:
                        if device_score(candidate) < old_devices:
                            continue
                        if old_centre_clear and not centre_clear(candidate):
                            continue
                    if box_margin(subject, candidate, painting) < min_margin - 1e-6:
                        continue
                    crop = frame_rect(candidate)
                    if min_view_share and visible_share(view, crop) < min_view_share - 1e-6:
                        continue
                    sliced = sum(1e-6 < visible_share(box, crop) < 1 - 1e-6 for box in local_regions)
                    score = (not centre_at_edge(subject, candidate), -sliced, round(visible_area(view, crop), 6), -distance(candidate), candidate)
                    if best is None or score > best:
                        best = score
    if best and (has_head or best[0] or not labels_fit(labels, pose, painting)):
        return best[-1]
    return None


def locator_target(moment, regions, painting):
    """A locator serves one detail. Introductions, label sets, and numbers keep their view."""
    intents = moment.get("say", [])
    if any("intro" in i or "labels" in i or "number" in i for i in intents):
        return None
    reads = [i["read"] for i in intents if "read" in i]
    points = [p for i in intents for p in i.get("point", [])]
    names = {row["region"] for row in reads + points}
    if len(names) != 1 or len(reads) > 1:
        return None
    name = names.pop()
    if moment["show"].get("region") == name:
        return None
    box = region_point_box(regions.get(name))
    if not small_region(box, painting, MAGNIFY_REGION_AREA_SHARE):
        return None
    if not (painting[0] <= box[0] < box[2] <= painting[2] and painting[1] <= box[1] < box[3] <= painting[3]):
        return None
    return name


def enough_pixels(box):
    return bool(box and _area(box) > 0 and LocatorMagnifier.has_detail_pixels(box, W, H))


def containing_detail(name, regions, painting):
    target = region_point_box(regions.get(name))
    if target is None:
        return None
    choices = []
    for other, reg in regions.items():
        box = region_point_box(reg)
        if (other != name and enough_pixels(box)
                and box[0] <= target[0] <= target[2] <= box[2]
                and box[1] <= target[1] <= target[3] <= box[3]
                and not near_whole(box, painting)):
            choices.append((_area(box), other))
    return min(choices)[1] if choices else None


def wide_for_detail(box, pose):
    zoom = pose[2]
    return max((box[2] - box[0]) * zoom / W, (box[3] - box[1]) * zoom / H) <= MAGNIFY_MAX_FRAME_SPAN


# Facts have free-text claims. Only use an explicit translation paired with the original quotation.
_QUOTED = r'["“]([^"“”]+)["”]'
_TRANSLATED = re.compile(_QUOTED + r'\s*[,;(]?\s*(?:which\s+)?(?:means|meaning|translates (?:as|to)|(?:is )?translated as)\s*[:,]?\s*' + _QUOTED,
                         re.IGNORECASE)


def reading_line(read, claims=()):
    if read.get("translation"):
        return read["translation"]
    def normalized(text):
        return " ".join(text.casefold().strip(' "“”.!?,').split())

    original = normalized(read["text"])
    translations = {translated for claim in claims for source, translated in _TRANSLATED.findall(claim)
                    if normalized(source) == original}
    return translations.pop() if len(translations) == 1 else read["text"]
