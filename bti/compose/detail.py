"""Policy for close painting views and the automatic locator."""
from __future__ import annotations

import re

from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID as MAGNIFIER
from bti.engine.viewchecks import region_point_box
from bti.engine.vfx import H, W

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
