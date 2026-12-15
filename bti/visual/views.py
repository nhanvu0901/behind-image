"""Which neighbouring moments keep one view (worker camcalm).

The composer and visual-script validation share the same view runs. A moment can keep an identical region view,
or an overlapping view at covering zoom, when everything it needs on screen lies inside. Its words then ride
on the earlier view and the run counts as one view for the region-repeat rule.
"""
from __future__ import annotations

from bisect import bisect_right

HEAD_SIZE_SHARE = 0.25      # a person's region no bigger than this share of a covering frame is their head or bust
NEAR_WHOLE_AREA = 0.75
FULL_WIDTH_SHARE = 0.995    # allow for camera-key rounding
FULL_WIDTH_MIN_HEIGHT = 0.70


def _box(regions, name):
    from bti.engine.viewchecks import region_point_box
    return region_point_box(regions.get(name)) if isinstance(name, str) else None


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


def annotated_heads(asset) -> dict[str, tuple]:
    from bti.engine.viewchecks import region_point_box

    heads = {}
    for name, region in (asset.get("regions") or {}).items():
        if not {"head", "heads", "face", "faces"}.intersection(name.lower().split("_")):
            continue
        box = region_point_box(region)
        if not box or box[0] >= box[2] or box[1] >= box[3]:
            continue
        heads[name] = box
    return heads


def painted_frame(pose, painting):
    """The part of the camera frame occupied by the actual painting, in painting coordinates."""
    from bti.engine.camera_motion import frame_rect

    left, top, right, bottom = frame_rect(pose)
    x0, y0, x1, y1 = painting
    return max(left, x0), max(top, y0), min(right, x1), min(bottom, y1)


def near_whole(frame, painting):
    left, top, right, bottom = frame
    width = max(0, right - left) / (painting[2] - painting[0])
    height = max(0, bottom - top) / (painting[3] - painting[1])
    return width * height >= NEAR_WHOLE_AREA or (width >= FULL_WIDTH_SHARE and height >= FULL_WIDTH_MIN_HEIGHT)


def view_heads(asset, region_names, painting, pose, *, heads=None):
    """A near-whole view is responsible for every annotated head it touches."""
    from bti.draft.camera import heads_in_region

    heads = annotated_heads(asset) if heads is None else heads
    if near_whole(painted_frame(pose, painting), painting):
        return heads
    regions = asset.get("regions") or {}
    targets = [_box(regions, name) for name in region_names]
    return {name: box for name, box in heads.items() if any(heads_in_region([box], target) for target in targets)}


def settled_segments(keys, start, end):
    """Holds and slow drift, including the implicit holds before and after explicit keys."""
    from bti.draft.camera import DRIFT_MIN_PX_S, edge_speed

    if not keys:
        return
    stamps = [(start, keys[0][1:4]), *((key[0], key[1:4]) for key in keys), (end, keys[-1][1:4])]
    for (at, first), (stop, last) in zip(stamps, stamps[1:]):
        if stop - at >= 0.25 and edge_speed(first, last, stop - at) <= 2 * DRIFT_MIN_PX_S:
            yield at, stop, first, last


def settled_head_cuts(keys, start, end, asset, region_names, painting):
    """Report cut heads in holds or slow drift, using the actual pose's scope."""
    from bti.draft.camera import CUT_SLIVER, head_cut
    from bti.engine.viewchecks import camera_at

    heads = annotated_heads(asset)
    cuts = {}
    if heads:
        for at, stop, first, last in settled_segments(keys, start, end):
            mid = (at + stop) / 2
            for when, pose in ((at, first), (mid, camera_at(keys, mid)), (stop, last)):
                sliver = 0 if near_whole(painted_frame(pose, painting), painting) else CUT_SLIVER
                for name, head in view_heads(asset, region_names, painting, pose, heads=heads).items():
                    if head_cut(head, pose, sliver=sliver):
                        cuts.setdefault(name, when)
    return cuts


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


def keep_view_runs(items, asset, box, cast, *, closing_line_ids=()) -> list:
    """For each item (a moment with a resolved `show`, in order, all within one stretch between program marks), the id of
    the earlier moment whose view it keeps, or None when it starts a view of its own."""
    from bti.draft.camera import region_view_pose
    from bti.engine.camera_motion import same_view
    from bti.engine.viewchecks import box_inside_frame, cover_zoom, sharp_limit
    regions = asset.get("regions") or {}
    w, h = asset.get("width"), asset.get("height")
    pbox = box or (0, 0, w, h)
    cover = cover_zoom(w, h, pbox) if w and h else 0.0
    members = cast if isinstance(cast, dict) else {m.get("id"): m for m in cast or [] if isinstance(m, dict)}
    out, first = [], None            # first: (id, show, pose, in_closing)
    for item in items:
        show = item.get("show") or {}
        in_closing = item.get("line") in closing_line_ids
        on_main = show.get("region") in regions or show.get("whole") is True
        if not on_main:
            first = None
            out.append(None)
            continue
        if first is not None and show == first[1]:
            out.append(first[0])
            continue
        if first is not None and in_closing and not first[3]:
            first = None  # A distinct closing view belongs to the subject of the video.
        pose = None
        target = _box(regions, show.get("region"))
        if target and w and h:
            heads = cast_heads([members.get(item.get("about"))], asset, box)
            pose = region_view_pose(target, pbox, sharp_limit(w, h), cover, heads)
        if first is not None and pose is not None and first[2] is not None:
            # A distinct close view should reach its own region. Wide views can
            # share a shot when the earlier framing also serves the later words.
            wide = pose[2] == first[2][2] == cover
            contains_region = box_inside_frame(target, *first[2], tol=0.02)[0]
            needs_crop = not box_inside_frame(target, *pose, tol=0.02)[0]
            if pose == first[2] or (wide and (contains_region or (needs_crop and same_view(first[2], pose, w, h)[0]))):
                needs = needed_boxes(item, cast, asset, heads)
                if all(any(box_inside_frame(b, *first[2], tol=1.0)[0] for b in options) for options in needs):
                    out.append(first[0])
                    continue
        first = (item.get("id"), show, pose, in_closing)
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
