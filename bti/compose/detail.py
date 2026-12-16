"""Policy for close painting views and the automatic locator."""
from __future__ import annotations

import re

from bti.draft.camera import strict_inside_or_matte
from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID as MAGNIFIER, LocatorMagnifier
from bti.engine.viewchecks import box_inside_frame, region_point_box, sharp_limit, whole_painting_frame
from bti.engine.vfx import H, W
from bti.visual.views import annotated_heads, cuts_in_pose, near_whole, painted_frame, region_fit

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


def reframe_region(pose, asset, painting, regions, focus, devices, required_heads):
    """Shift at the given zoom, then widen with the cut heads in frame."""
    heads = annotated_heads(asset)
    required = [*focus, *devices, *required_heads]
    width = asset.get("width") or painting[2]
    height = asset.get("height") or painting[3]
    whole_zoom = min(pose[2], whole_painting_frame(width, height, painting)[2])
    # Leave a source-pixel margin for rounded camera keys at the tightest fit.
    cap = min((region_fit((a - 1, b - 1, c + 1, d + 1)) for a, b, c, d in required),
              default=pose[2])
    original_cuts = cuts_in_pose(pose, asset, regions, painting, required=required_heads)

    def at_zoom(z, boxes):
        hw, hh = W / (2 * z), H / (2 * z)
        if boxes:
            left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
            right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
            if right - left > 2 * hw or bottom - top > 2 * hh:
                return None
            xs = {min(max(pose[0], right - hw), left + hw), right - hw + .05, left + hw - .05}
            ys = {min(max(pose[1], bottom - hh), top + hh), bottom - hh + .05, top + hh - .05}
        else:
            xs, ys = {pose[0]}, {pose[1]}
        # A legal centre can start at a kept edge or at an edge that puts a head just outside.
        for left, top, right, bottom in heads.values():
            xs.update((left - hw - .05, right + hw + .05, right - hw + .05, left + hw - .05))
            ys.update((top - hh - .05, bottom + hh + .05, bottom - hh + .05, top + hh - .05))
        candidates = {strict_inside_or_matte(x, y, z, painting) for x in xs for y in ys}
        ordered = sorted(candidates, key=lambda c: (((c[0] - pose[0]) / W) ** 2 + ((c[1] - pose[1]) / H) ** 2, c))
        return next((c for c in ordered if all(box_inside_frame(box, *c, tol=1)[0] for box in boxes)
                     and not cuts_in_pose(c, asset, regions, painting, required=required_heads)), None)

    shifted = at_zoom(min(pose[2], cap), required)
    if shifted:
        return shifted

    # Try the tightest fit of the union first. Widen only as far as necessary
    # when a second head meets the edge or the matte requires recentering.
    keep = [*required, *(heads[name] for name in original_cuts)]
    if keep:
        union = (min(b[0] for b in keep), min(b[1] for b in keep),
                 max(b[2] for b in keep), max(b[3] for b in keep))
        cap = min(cap, region_fit((union[0] - 1, union[1] - 1, union[2] + 1, union[3] + 1)))
    z = max(whole_zoom, min(pose[2], cap))
    wider = at_zoom(z, keep)
    previous = z
    while wider is None and z > whole_zoom:
        previous, z = z, max(whole_zoom, z * .95)
        wider = at_zoom(z, keep)
    if wider and previous > z:
        for _ in range(8):
            middle = (z + previous) / 2
            candidate = at_zoom(middle, keep)
            if candidate:
                z, wider = middle, candidate
            else:
                previous = middle

    # A genuinely small thing can use a tighter view within its fit when
    # widening would otherwise show almost the entire painting.
    if (len(focus) == 1 and small_region(focus[0], painting, CLOSE_REGION_AREA_SHARE) and not required_heads
            and max((focus[0][2] - focus[0][0]) / (painting[2] - painting[0]),
                    (focus[0][3] - focus[0][1]) / (painting[3] - painting[1])) < .5
            and (wider is None or near_whole(painted_frame(wider, painting), painting))):
        limit = min(region_fit(focus[0]), sharp_limit(width, height))
        for factor in (.95, 1.0):
            if limit * factor > pose[2]:
                tighter = at_zoom(limit * factor, required)
                if tighter and not near_whole(painted_frame(tighter, painting), painting):
                    return tighter
    return wider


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
