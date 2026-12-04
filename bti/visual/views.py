"""Which neighbouring moments keep one view (worker camcalm).

One rule for the composer and the visual-script validation: a moment on the main painting whose settled view shows mostly
what the view before it shows (`bti.engine.camera_motion.same_view`) keeps that view, as long as everything the moment
needs on screen (its pointers, labels, reading box, the person or thing it introduces, the heads in its region) lies
inside it. Its words then ride on the first view and the run counts as one view for the region-repeat rule.
"""
from __future__ import annotations

from bisect import bisect_right

HEAD_SIZE_SHARE = 0.25      # a person's region no bigger than this share of a covering frame is their head or bust
DETAIL_FRAME_FILL = 0.90


def _box(regions, name):
    from bti.engine.viewchecks import region_point_box
    return region_point_box(regions.get(name)) if isinstance(name, str) else None


def fitted_push_pose(item, asset, box) -> tuple[float, float, float] | None:
    """The centred pose of a push that can fit its whole region in one frame."""
    from bti.engine.viewchecks import box_inside_frame, region_frame
    if item.get("move") != "push":
        return None
    regions = asset.get("regions") or {}
    name = (item.get("show") or {}).get("region")
    target = _box(regions, name)
    w, h = asset.get("width"), asset.get("height")
    if target and w and h:
        pose = region_frame(regions[name], w, h, box)
        if box_inside_frame(target, *pose, tol=0.02)[0]:
            return pose
    return None


def pointed_detail(item, asset, box, cast) -> tuple[str, tuple[float, float, float]] | None:
    """A close view of a named thing whose single measured point and requested region both fit."""
    from bti.engine.viewchecks import box_inside_frame, region_frame
    from bti.visual.helpers import point_is_person

    if item.get("move") not in ("hold", "push") or cast.get(item.get("about"), {}).get("kind") != "thing":
        return None
    points = [point.get("region") for intent in item.get("say", []) for point in intent.get("point", [])]
    if len(points) != 1:
        return None
    regions = asset.get("regions") or {}
    name = points[0]
    detail = regions.get(name) or {}
    detail_box = _box(regions, name)
    region = (item.get("show") or {}).get("region")
    target = _box(regions, region)
    w, h = asset.get("width"), asset.get("height")
    if (not detail_box or not detail.get("tight") or not target or not w or not h
            or not (target[0] <= detail["x"] <= target[2] and target[1] <= detail["y"] <= target[3])
            or point_is_person(name, cast.values(), regions)):
        return None
    pose = region_frame(regions[region], w, h, box, frame_fill=DETAIL_FRAME_FILL)
    if all(box_inside_frame(bounds, *pose, tol=0)[0] for bounds in (target, detail_box)):
        return name, pose
    return None


def heads_of(region_name, regions, asset, box=None) -> list[tuple]:
    """The head boxes of a person shown by `region_name`: the region itself when it is head-sized (no bigger than a quarter
    of a covering frame: a head with its hat or headdress, a face, a bust), and the head the head finder finds inside it."""
    from bti.engine import viewchecks as VC
    reg = regions.get(region_name) if isinstance(region_name, str) else None
    rbox = VC.region_point_box(reg)
    if not rbox:
        return []
    out = []
    found = VC.find_head_region(region_name, reg, regions)
    # A cast region may also include the person's shoulders or torso. When the
    # head finder locates a head well above its lower edge, protect that head.
    extends_below_head = found and rbox[3] - found[1][3] > 0.35 * (found[1][3] - found[1][1])
    w, h = float(asset.get("width") or 0), float(asset.get("height") or 0)
    if w > 0 and h > 0 and not extends_below_head:
        z_cov = VC.cover_zoom(w, h, box)
        if (rbox[2] - rbox[0]) * (rbox[3] - rbox[1]) <= HEAD_SIZE_SHARE * (1920.0 / z_cov) * (1080.0 / z_cov):
            out.append(tuple(rbox))
    if found and tuple(found[1]) not in out:
        out.append(tuple(found[1]))
    return out


def cast_heads(cast, asset, box=None) -> list[tuple]:
    """The heads of the cast's people on the main painting (each person's regions, through the head finder)."""
    regions = asset.get("regions") or {}
    members = cast.values() if isinstance(cast, dict) else cast or []
    heads = []
    for member in members:
        if not isinstance(member, dict) or member.get("kind") != "person":
            continue
        for where in member.get("shown_by") or []:
            name = where.get("region") if isinstance(where, dict) else None
            for head in heads_of(name, regions, asset, box) if name in regions else []:
                if head not in heads:
                    heads.append(head)
    return heads


def person_figure(region_name, cast, asset, heads) -> bool:
    """A region is a person's figure when the cast shows a person by it, or the head finder finds a cast head in it."""
    from bti.engine import viewchecks as VC
    regions = asset.get("regions") or {}
    members = cast.values() if isinstance(cast, dict) else cast or []
    if any(isinstance(m, dict) and m.get("kind") == "person" and {"region": region_name} in (m.get("shown_by") or [])
           for m in members):
        return True
    reg = regions.get(region_name) if isinstance(region_name, str) else None
    found = VC.find_head_region(region_name, reg, regions) if reg is not None else None
    return bool(found and tuple(found[1]) in {tuple(h) for h in heads or []})


def needed_boxes(item, cast, asset, heads) -> list:
    """What a moment needs inside the view: pointed, labelled and read regions, the head of a person it introduces, the
    whole of a thing it introduces (one of its regions), and the heads in its own region. A list of box alternatives."""
    from bti.draft.camera import heads_in_region
    regions = asset.get("regions") or {}
    members = cast if isinstance(cast, dict) else {m.get("id"): m for m in cast or [] if isinstance(m, dict)}
    need = []
    for intent in item.get("say") or []:
        names = [p.get("region") for p in intent.get("point") or []]
        names += [lb.get("region") for lb in intent.get("labels") or []]
        if isinstance(intent.get("read"), dict):
            names.append(intent["read"].get("region"))
        need += [[b] for b in (_box(regions, n) for n in names) if b]
        subject = members.get(intent.get("intro")) if intent.get("intro") else None
        if subject and subject.get("kind") in ("person", "thing"):
            options = []
            for where in subject.get("shown_by") or []:
                name = where.get("region") if isinstance(where, dict) else None
                if name not in regions:
                    continue
                if subject["kind"] == "person":
                    options += heads_of(name, regions, asset)
                elif _box(regions, name):
                    options.append(_box(regions, name))
            if options:
                need.append(options)
    show = item.get("show") or {}
    if show.get("region") in regions:
        if any("number" in intent for intent in item.get("say") or []):
            need.append([_box(regions, show["region"])])         # the counted region stays in view
        need += [[h] for h in heads_in_region(heads, _box(regions, show["region"]))]
    return need


def keep_view_runs(items, asset, box, cast) -> list:
    """For each item (a moment with a resolved `show`, in order, all within one stretch between program marks), the id of
    the earlier moment whose view it keeps, or None when it starts a view of its own."""
    from bti.draft.camera import settled_view
    from bti.engine.camera_motion import same_view
    from bti.engine.viewchecks import box_inside_frame
    regions = asset.get("regions") or {}
    w, h = asset.get("width"), asset.get("height")
    heads = cast_heads(cast, asset, box) if w and h else []
    out, first = [], None            # first: (id, show, pose)
    for item in items:
        show = item.get("show") or {}
        on_main = show.get("region") in regions or show.get("whole") is True
        if not on_main:
            first = None
            out.append(None)
            continue
        if first is not None and show == first[1]:
            out.append(first[0])
            continue
        # A fitted push or a pointed detail keeps its framing even if a neighbouring view overlaps it.
        push_pose = fitted_push_pose(item, asset, box)
        detail = pointed_detail(item, asset, box, cast)
        focus_pose = detail[1] if detail else push_pose
        pose = focus_pose
        if pose is None and w and h:
            region = show.get("region") if show.get("region") in regions else None
            pose = settled_view(region, asset, box, heads=heads,
                                person=person_figure(region, cast, asset, heads) if region else None)
        if focus_pose is None and first is not None and pose is not None and first[2] is not None and same_view(first[2], pose, w, h)[0]:
            needs = needed_boxes(item, cast, asset, heads)
            if all(any(box_inside_frame(b, *first[2], tol=1.0)[0] for b in options) for options in needs):
                out.append(first[0])
                continue
        first = (item.get("id"), show, pose)
        out.append(None)
    return out


def program_spans(timing, style) -> list[tuple[float, float]]:
    """The chapter titles and cards the program places, as `(start, end)` spans: no view runs across them."""
    from bti import identity
    from bti.draft import zones
    from bti.draft.inputs import normalize_timing
    normalized = normalize_timing(timing)
    cfg = identity.read(style)
    placement = zones.place(normalized["chapters"], timing["words"], zones.brand_length(cfg, cfg.default_style))
    return sorted((span["start"], span["start"] + span["dur"])
                  for chapter in placement["chapters"] for span in (chapter.get("title"), chapter.get("card")) if span)


def group_of(start: float, spans) -> int:
    """The stretch between program marks a moment starting at `start` belongs to (a start inside a mark moves after it)."""
    for left, right in spans:
        if left <= start < right:
            start = right
    return bisect_right([left for left, _ in spans], start)
