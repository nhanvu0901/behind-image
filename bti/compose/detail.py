"""Policy for close painting views and the automatic locator."""
from __future__ import annotations

import re

from bti.draft.camera import head_cut, strict_inside_or_matte
from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID as MAGNIFIER, LocatorMagnifier
from bti.engine.viewchecks import box_inside_frame, region_point_box, sharp_limit
from bti.engine.vfx import H, W
from bti.visual.views import LARGE_HEAD_FRAME_SHARE, near_whole, painted_frame

CLOSE_REGION_AREA_SHARE = 0.15
CLOSE_HOLD_S = 4.0
PAINTING_DISSOLVE_S = 0.5
MAGNIFY_REGION_AREA_SHARE = 0.02  # 0 leaves tiny details to the pointer and DOC-01 rules.
MAGNIFY_MAX_FRAME_SPAN = 0.16  # The detail spans at most this fraction of either frame axis.
PAINTING_CAMERAS = ("STATIC-01", "CAM-01", "CAM-03", "CAM-05")
DETAIL_WIDTH_SHARE = 0.80


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def small_region(box, painting, fraction):
    return bool(box and 0 < _area(box) < _area(painting) * fraction)


def close_without_cutting_heads(focus, required, heads, pose, painting, width, height):
    """Look for a closer crop centred on the thing, with room for its marks."""
    if not focus or not 0 < _area(focus) < _area(painting):
        return None
    left, top, right, bottom = focus
    middle = ((left + right) / 2, (top + bottom) / 2)
    max_zoom = min(sharp_limit(width, height), W / ((right - left) * DETAIL_WIDTH_SHARE))
    for scale in (1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55):
        z = max_zoom * scale
        if z <= 1.05 * pose[2]:
            break
        candidate = strict_inside_or_matte(*middle, z, painting)
        frame = painted_frame(candidate, painting)
        visible_width = min(right, frame[2]) - max(left, frame[0])
        if (not frame[0] <= middle[0] <= frame[2] or not frame[1] <= middle[1] <= frame[3]
                or visible_width < DETAIL_WIDTH_SHARE * (right - left) - 0.1
                or near_whole(frame, painting)):
            continue
        if any(not box_inside_frame(box, *candidate, tol=0)[0] for box in required):
            continue
        if any(max(box[2] - box[0], box[3] - box[1]) * candidate[2] >= LARGE_HEAD_FRAME_SHARE * H
               and head_cut(box, candidate, sliver=0) for box in heads):
            continue
        return candidate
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
