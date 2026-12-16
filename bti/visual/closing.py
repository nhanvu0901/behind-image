"""A closing view holds on the subject inside the painting."""
from __future__ import annotations

from bti.draft.camera import head_safe_pose, strict_inside_or_matte
from bti.engine.limits import MAX_DETAIL_ZOOM
from bti.engine.viewchecks import region_point_box, sharp_limit
from bti.engine.vfx import H, W
from bti.visual.views import annotated_heads, cuts_in_pose, near_whole, painted_frame


def _fit(box, painting, limit):
    x0, y0, x1, y1 = box
    z = min(limit, .94 * min(W / max(1, x1 - x0), H / max(1, y1 - y0)))
    return strict_inside_or_matte((x0 + x1) / 2, (y0 + y1) / 2, z, painting)


def closing_pose(region, asset, painting, *, minimum_area=0.10):
    box = region_point_box(asset.get("regions", {}).get(region))
    if not box or near_whole(box, painting) or box[2] <= box[0] or box[3] <= box[1]:
        return None
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area < minimum_area * (painting[2] - painting[0]) * (painting[3] - painting[1]) - 1e-8:
        return None
    desired = _fit(box, painting, MAX_DETAIL_ZOOM)
    if near_whole(painted_frame(desired, painting), painting):
        return None
    return desired


def subject_pose(asset, painting, preferred=()):
    """Fit the largest people or, on paintings without people, the central subject area."""
    limit = sharp_limit(asset["width"], asset["height"])
    heads = list(annotated_heads(asset).values())
    tallest = max((b[3] - b[1] for b in heads), default=0)
    major = [b for b in heads if b[3] - b[1] >= .45 * tallest]
    group = list(preferred) or major
    x0, y0, x1, y1 = painting
    if group:
        box = (max(x0, min(b[0] for b in group) - .15 * tallest),
               max(y0, min(b[1] for b in group) - .13 * tallest),
               min(x1, max(b[2] for b in group) + .15 * tallest),
               min(y1, max(b[3] for b in group) + .45 * tallest))
    else:
        box = (x0 + .20 * (x1-x0), y0 + .23 * (y1-y0), x1 - .20 * (x1-x0), y1 - .23 * (y1-y0))
    desired = _fit(box, painting, limit)

    def acceptable(pose):
        return (not near_whole(painted_frame(pose, painting), painting)
                and not cuts_in_pose(pose, asset, [], painting, required=group))

    if acceptable(desired):
        return desired
    safe = head_safe_pose(desired, painting, heads, group, accept=acceptable)
    if safe and acceptable(safe):
        return safe
    # A group spread over the full painting cannot share a close. Try the
    # largest individual subject, then leave the conflict visible to checks.
    if len(group) > 1:
        return subject_pose(asset, painting, [max(group, key=lambda b: b[3] - b[1])])
    return desired
