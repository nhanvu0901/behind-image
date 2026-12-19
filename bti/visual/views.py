"""Which neighbouring moments keep one view (worker camcalm).

The composer and visual-script validation share the same view runs. A moment can keep an identical region view,
or an overlapping view at covering zoom, when everything it needs on screen lies inside. Its words then ride
on the earlier view and the run counts as one view for the region-repeat rule.
"""
from __future__ import annotations

from bisect import bisect_right
from math import ceil

LARGE_HEAD_FRAME_SHARE = 0.20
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
    from bti.draft.camera import heads_in_region
    from bti.engine import viewchecks as VC
    reg = regions.get(region_name) if isinstance(region_name, str) else None
    rbox = VC.region_point_box(reg)
    if not rbox:
        return []
    explicit = [head for name, head in annotated_heads(asset).items()
                if name in (asset.get("heads") or ()) and (name == region_name or
                    heads_in_region([head], rbox))]
    if asset.get("heads") is not None:
        return explicit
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


def required_subject_heads(member, asset, show, *, cast=()):
    """Keep the individual's head(s) when the view is of the person."""
    from bti.draft.camera import heads_in_region

    regions = asset.get("regions") or {}
    name = show.get("region")
    figure = _is_figure_region(name, asset)
    bounds = _box(regions, name)
    width, height = asset.get("width"), asset.get("height")
    includes_setting = bounds and width and height and near_whole(bounds, (0, 0, width, height))
    people = [person for person in cast if person.get("kind") == "person"
              and name and {"region": name} in person.get("shown_by", [])
              and (figure or not includes_setting)]
    if member and member.get("kind") == "person" and member not in people:
        people.append(member)
    required = []
    for person in people:
        names = [view["region"] for view in person.get("shown_by", []) if view.get("region") in regions]
        by_region = {name: heads_of(name, regions, asset) for name in names}
        primary = min((boxes for boxes in by_region.values() if boxes), key=len, default=[])
        if show.get("whole") or name in by_region:
            required.extend(primary or by_region.get(name, ()))
        else:
            required.extend(heads_in_region(primary, _box(regions, name)))
    # A named group can hold more heads than its cast member’s usual portrait.
    if figure:
        required.extend(heads_of(name, regions, asset))
    return list(dict.fromkeys(required))


REGION_FIT_TOLERANCE = 0.02  # Allow rounding near the limiting frame edge.
THING_VISIBLE_SHARE = 0.75
SMALL_REGION_FRAME_SHARE = 0.25
FIGURE_HEIGHT_SHARE = 0.60
FIGURE_TRIM_MIN_HEADS = 4.5  # Only full-length standing figures (4.5+ head heights) may trim legs/hem; half-length/counter regions keep hands and props.
LARGE_THING_SPAN = 0.75


def region_bounds(asset, names, painting):
    """The painted part of each named region, excluding points and empty boxes."""
    regions = asset.get("regions") or {}
    result = {}
    for name in names:
        box = _box(regions, name)
        if box:
            left, top, right, bottom = box
            bounded = (max(left, painting[0]), max(top, painting[1]),
                       min(right, painting[2]), min(bottom, painting[3]))
            if bounded[0] < bounded[2] and bounded[1] < bounded[3]:
                result[name] = bounded
    return result


def region_fit(box):
    from bti.engine.limits import CANVAS_H, CANVAS_W

    return min(CANVAS_W / (box[2] - box[0]), CANVAS_H / (box[3] - box[1]))


def _is_figure_region(name, asset):
    if not isinstance(name, str):
        return False
    words = set(name.lower().split("_"))
    return bool(words & {"figure", "figures"} or
                words & {"group", "couple"} and heads_of(name, asset.get("regions") or {}, asset))


def framing_region(name, box, asset, painting, heads):
    """The protected part of a region and the minimum visible share of that part."""
    left, top, right, bottom = box
    if heads:
        from bti.draft.camera import heads_in_region

        own = heads_in_region(heads, box)
        tall_figure = (own and _is_figure_region(name, asset)
                       and max(h[3] for h in own) < top + .85 * (bottom - top)
                       and bottom - min(h[1] for h in own) >= FIGURE_TRIM_MIN_HEADS * max(h[3] - h[1] for h in own))
        if tall_figure:
            # Trim only the lower hem/legs of a full-length figure. Half-length
            # and person-with-prop regions (e.g. a counter or hands) keep the full box.
            body = max(h[3] + (h[3] - h[1]) for h in own)
            bottom = min(bottom, max(body, top + FIGURE_HEIGHT_SHARE * (bottom - top)))
            return (left, top, right, bottom), 1.0
        return box, 1.0
    if name in annotated_heads(asset) or max((right - left) / (painting[2] - painting[0]),
                                            (bottom - top) / (painting[3] - painting[1])) >= LARGE_THING_SPAN:
        return box, 1.0
    return box, THING_VISIBLE_SHARE


def visible_area(box, frame):
    return (max(0, min(box[2], frame[2]) - max(box[0], frame[0]))
            * max(0, min(box[3], frame[3]) - max(box[1], frame[1])))


def visible_share(box, frame):
    return visible_area(box, frame) / ((box[2] - box[0]) * (box[3] - box[1]))


def region_zoom_limit(box, share):
    return region_fit(box) * (1 + REGION_FIT_TOLERANCE) / share


def region_view_fits(box, pose, share=1.0):
    from bti.engine.camera_motion import frame_rect
    from bti.engine.viewchecks import box_inside_frame

    if pose[2] > region_zoom_limit(box, share):
        return False
    if share == 1:
        return box_inside_frame(box, *pose, tol=1)[0]
    return visible_share(box, frame_rect(pose)) >= share - 1e-5


def annotated_heads(asset) -> dict[str, tuple]:
    from bti.engine.viewchecks import region_point_box

    explicit = set(asset.get("heads") or ())
    heads = {}
    for name, region in (asset.get("regions") or {}).items():
        if name not in explicit and (asset.get("heads") is not None or
                                    not {"head", "heads", "face", "faces"}.intersection(name.lower().split("_"))):
            continue
        box = region_point_box(region)
        if not box or box[0] >= box[2] or box[1] >= box[3]:
            continue
        heads[name] = box
    if asset.get("heads") is None:
        from bti.engine.viewchecks import head_boxes
        return head_boxes(heads)
    return heads


def cuts_in_pose(pose, asset, region_names, painting, *, required=()):
    from bti.draft.camera import CUT_SLIVER, head_cut
    from bti.engine.viewchecks import box_inside_frame
    from bti.engine.vfx import H

    selected = view_heads(asset, region_names, painting, pose)
    legacy = asset.get("heads") is None
    if legacy:
        from bti.draft.camera import HOLD_DRIFT_PCT

        frame = painted_frame(pose, painting)
        sliver = 0 if near_whole(frame, painting) else CUT_SLIVER
        result = {name: box for name, box in selected.items() if head_cut(box, pose, sliver=sliver)}
        if (frame[2] - frame[0]) / (painting[2] - painting[0]) >= FULL_WIDTH_SHARE / (1 + HOLD_DRIFT_PCT):
            band = {name: box for name, box in annotated_heads(asset).items() if head_cut(box, pose, sliver=0)}
            if len(band) >= 2:
                result.update(band)
        return result
    result = {}
    for name, box in annotated_heads(asset).items():
        if box in required and not box_inside_frame(box, *pose, tol=1)[0]:
            result[name] = box
        elif (name in selected or max(box[2] - box[0], box[3] - box[1]) * pose[2] >= LARGE_HEAD_FRAME_SHARE * H
              ) and head_cut(box, pose, sliver=0):
            result[name] = box
    return result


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


def _camera_segments(keys, start, end):
    if not keys:
        return
    stamps = [(start, keys[0][1:4]), *((key[0], key[1:4]) for key in keys), (end, keys[-1][1:4])]
    for (at, first), (stop, last) in zip(stamps, stamps[1:]):
        if stop - at >= 0.25:
            yield at, stop, first, last


def settled_segments(keys, start, end):
    """Holds and slow drift, including the implicit holds before and after explicit keys."""
    from bti.draft.camera import DRIFT_MIN_PX_S, edge_speed

    for at, stop, first, last in _camera_segments(keys, start, end):
        if edge_speed(first, last, stop - at) <= 2 * DRIFT_MIN_PX_S:
            yield at, stop, first, last


def settled_head_cuts(keys, start, end, asset, region_names, painting, *, required=()):
    """Check holds and camera travel with the same head geometry."""
    from bti.engine.viewchecks import camera_at

    heads = annotated_heads(asset)
    if not heads or not keys:
        return {}
    cuts = {}
    segments = list(_camera_segments(keys, start, end))
    samples = ({start, end, *(key[0] for key in keys)} if asset.get("heads") is not None
               else {when for at, stop, _, _ in settled_segments(keys, start, end) for when in (at, stop)})
    for at, stop, first, last in segments:
        if first == last:
            continue
        if asset.get("heads") is not None:
            count = max(4, ceil((stop - at) * 8))
            samples.update(at + (stop - at) * i / count for i in range(1, count))
        elif frame_iou(painted_frame(first, painting), painted_frame(last, painting)) >= SETTLED_FRAME_IOU:
            width = painting[2] - painting[0]
            if max(painted_frame(first, painting)[2] - painted_frame(first, painting)[0],
                   painted_frame(last, painting)[2] - painted_frame(last, painting)[0]) > .97 * width:
                samples.update((at, (at + stop) / 2, stop))
    for when in sorted(samples):
        for name in cuts_in_pose(camera_at(keys, when), asset, region_names, painting, required=required):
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


SETTLED_FRAME_IOU = 0.80
OUT_AND_BACK_MAX_S = 12.0


def frame_iou(first, second):
    """Intersection over union of two visible painting rectangles."""
    def area(box):
        return max(0, box[2] - box[0]) * max(0, box[3] - box[1])

    overlap = area((max(first[0], second[0]), max(first[1], second[1]),
                    min(first[2], second[2]), min(first[3], second[3])))
    union = area(first) + area(second) - overlap
    return overlap / union if union else 0.0


def _path_stays_in_view(keys, start, end, pose, painting):
    """Movement within the same visible crop doesn't interrupt a visit."""
    from bti.engine.viewchecks import camera_at

    frame = painted_frame(pose, painting)
    poses = [camera_at(keys, start), *(key[1:4] for key in keys if start < key[0] < end),
             camera_at(keys, end)]
    return all(frame_iou(frame, painted_frame(other, painting)) >= SETTLED_FRAME_IOU for other in poses)


def settled_poses(keys, start, end, painting):
    """Sample each hold, or a gentle move that remains inside one view."""
    from bti.engine.viewchecks import camera_at

    if not keys:
        return
    segments = list(settled_segments(keys, start, end))
    if segments:
        # Adjacent slow segments represent one hold if their endpoints still
        # show the same area. Small easing keys should not pick another pose.
        runs = []
        for at, stop, first, last in segments:
            if (runs and at == runs[-1][1]
                    and frame_iou(painted_frame(runs[-1][2], painting), painted_frame(last, painting)) >= SETTLED_FRAME_IOU):
                runs[-1] = runs[-1][0], stop, runs[-1][2]
            else:
                runs.append((at, stop, first))
    else:
        if not _path_stays_in_view(keys, start, end, keys[0][1:4], painting):
            return
        runs = [(start, end, keys[0][1:4])]
    for at, stop, _ in runs:
        when = (at + stop) / 2
        yield at, stop, when, camera_at(keys, when)


def painting_frames(ctx, main, painting, timing, visual, trace=None, *, include_teasers=False):
    """Observe each settled view in order. None breaks consecutive visits."""
    from bti.compose.detail import PAINTING_CAMERAS
    from bti.engine.viewchecks import is_program_shot
    from bti.visual.helpers import closing_lines, lines_in_role, resolve_want, visible_pair_parts

    moments = {m["id"]: m for m in visual.get("moments", [])}
    wants = {w["id"]: w for w in visual.get("wanted", [])}
    opening = lines_in_role(timing, "cold_open")
    closing = closing_lines(timing)
    first = next(iter(moments), None)
    words = timing.get("words", [])
    beats = [b for b in timing.get("beats", []) if 0 <= b.get("w0", -1) < b.get("w1", -1) <= len(words)]
    opening_end = max((words[b["w1"] - 1]["e"] for b in beats if b["id"] in opening), default=0)
    closing_start = min((words[b["w0"]]["s"] for b in beats if b["id"] in closing), default=float("inf"))
    for i, shot in enumerate(ctx.shots):
        span = ctx.spans[i]
        image = (shot.get("slots") or {}).get("image") or {}
        if (not span or image.get("asset") != main or shot.get("technique") not in PAINTING_CAMERAS
                    or is_program_shot(shot, ctx.specs[i], ctx.bundle.style)):
            yield None
            continue
        teaser = any(o.get("technique") == "AN-TEASE-01" for o in shot.get("overlays") or [])
        if teaser and not include_teasers:
            yield None
            continue
        keys = ctx.keys_of(i, span)
        samples = list(settled_poses(keys, *span, painting))
        if not samples:
            yield None
            continue
        ids = (trace or {}).get(ctx.sid(i), [shot.get("moment")])
        regions = {image["region"]} if image.get("region") else set()
        for mid in ids:
            show = moments.get(mid, {}).get("show", {})
            parts = [visible for _, visible in visible_pair_parts(show["pair"], wants)] if "pair" in show else [resolve_want(show, wants)]
            regions.update(part["region"] for part in parts if "region" in part)
        lines = {moments[mid]["line"] for mid in ids if mid in moments}
        prior_end = span[0]
        for at, stop, when, pose in samples:
            if at > prior_end + 1e-6 and not _path_stays_in_view(keys, prior_end, at, pose, painting):
                yield None
            frame = painted_frame(pose, painting)
            yield {"shot": ctx.sid(i), "time": round(when, 2), "start": round(span[0], 2), "moments": ids,
                   "regions": sorted(regions), "frame": frame, "pose": pose, "whole": near_whole(frame, painting),
                   "teaser": teaser,
                   "boundary": (bool(lines and (lines <= opening or lines <= closing)) or first in ids
                                or at < opening_end or at >= closing_start)}
            prior_end = stop
        if prior_end < span[1] - 1e-6 and not _path_stays_in_view(keys, prior_end, span[1], pose, painting):
            yield None


def painting_visits(frames):
    """Group by visible pixels and join uninterrupted visits to the same view."""
    whole = {"whole": True, "visits": [], "regions": set()}
    details = []
    previous = None
    for row in frames:
        if row is None or row.get("teaser") or (row["whole"] and row["boundary"]):
            previous = None
            continue
        if row["whole"]:
            group = whole
        else:
            overlaps = [(frame_iou(row["frame"], group["frame"]), i) for i, group in enumerate(details)]
            share, index = max(overlaps, default=(0, -1))
            if share >= SETTLED_FRAME_IOU:
                group = details[index]
            else:
                group = {"whole": False, "frame": row["frame"], "visits": [], "regions": set()}
                details.append(group)
        if previous is not group:
            group["visits"].append([])
        group["visits"][-1].append(row)
        group["regions"].update(row["regions"])
        previous = group
    return [whole, *details]


def view_out_and_back(ctx, main, painting, trace, doc=None, asset=None, wants=None):
    """Find short diversions to a wider frame between visits to the same region view."""
    from bti.compose.detail import PAINTING_CAMERAS
    from bti.draft.camera import region_view_pose
    from bti.engine.viewchecks import cover_zoom, sharp_limit
    from bti.visual.helpers import resolve_want

    moments = {m["id"]: m for m in (doc or {}).get("moments", [])}
    members = {m["id"]: m for m in (doc or {}).get("cast", [])}
    planned_wants = {w["id"]: w for w in (wants if wants is not None else (doc or {}).get("wanted", []))}
    regions = (asset or {}).get("regions") or {}
    w, h = (asset or {}).get("width"), (asset or {}).get("height")
    cover = cover_zoom(w, h, painting) if w and h else 0.0
    sharp = sharp_limit(w, h) if w and h else 0.0

    def planned_frame(shot, keys, ids):
        image = (shot.get("slots") or {}).get("image") or {}
        region = image.get("region")
        # Identity rewrites the shot before the channel card to hand off to the
        # whole painting; recover the moment's planned region frame so the plan
        # check still sees an out-and-back return before the card.
        if shot.get("source") == "identity" and w and h:
            moment = moments.get(ids[0])
            show = moment.get("show") if moment else None
            if isinstance(show, dict) and "pair" not in show:
                resolved = resolve_want(show, planned_wants)
                planned_region = resolved.get("region")
                target = _box(regions, planned_region) if planned_region else None
                if target:
                    heads = cast_heads([members.get(moment.get("about"))], asset, painting)
                    pose = region_view_pose(target, painting, sharp, cover, heads)
                    return painted_frame(pose, painting), planned_region
        return painted_frame(keys[-1][1:4], painting), region

    runs = []
    for i, shot in enumerate(ctx.shots):
        span = ctx.spans[i]
        image = (shot.get("slots") or {}).get("image") or {}
        ids = trace.get(ctx.sid(i))
        if (not span or not ids or image.get("asset") != main
                or shot.get("technique") not in PAINTING_CAMERAS
                or (ctx.specs[i] or {}).get("kind") == "card"):
            runs.clear()
            continue
        keys = ctx.keys_of(i, span)
        if not keys:
            runs.clear()
            continue
        # The destination is the proposed view, including a push or pull
        # that spends the shot travelling to that frame.
        frame, region = planned_frame(shot, keys, ids)
        if not visible_area(painting, frame):
            runs.clear()
            continue
        if runs and frame_iou(runs[-1]["frame"], frame) >= SETTLED_FRAME_IOU:
            runs[-1]["end"] = span[1]
            continue
        runs.append({"frame": frame, "region": region, "start": span[0], "end": span[1]})
        if len(runs) < 3:
            continue
        first, wider, last = runs[-3:]
        if (first["region"] and wider["end"] - wider["start"] < OUT_AND_BACK_MAX_S - 1e-6
                and frame_iou(first["frame"], last["frame"]) >= SETTLED_FRAME_IOU
                and visible_share(first["frame"], wider["frame"]) >= 1 - 1e-6):
            yield ids[0], first["region"]
        runs.pop(0)


def predict_painting_visits(doc, timing, picks, style, facts, *, head_findings=None, framing_findings=None,
                            near_whole_findings=None, small_region_findings=None, out_and_back_findings=None):
    """Run the composer's own framing in memory before writing a storyboard."""
    from pathlib import Path

    from bti.compose import compose
    from bti.engine.registry import load_bundle
    from bti.media.contentbox import box_of
    from bti.scorecard.metrics import _ctx_for, _metric_head_cut_views, _metric_region_framing

    main = picks["main_asset"]
    assets = dict(picks["assets"])
    asset = assets[main]
    paint = box_of(asset) or (0, 0, asset["width"], asset["height"])
    # Pending wants reserve a cutaway during planning. After search, the same
    # path sees the real pictures or the recorded fallback for each missing one.
    wants = []
    for index, want in enumerate(doc["wanted"]):
        if want["status"] == "open":
            key = f"planned_picture_{index}"
            while key in assets:
                key += "_"
            assets[key] = {"kind": "image", "width": 1920, "height": 1080, "caption": "Planned picture"}
            want = dict(want, status="found", picture=key)
        wants.append(want)
    trace = {}
    preview = dict(doc, wanted=wants)
    board, _ = compose(preview, timing, dict(picks, assets=assets), style, facts=facts, view_trace=trace)
    ctx = _ctx_for(Path("."), board, timing, load_bundle(board["style"]))
    if out_and_back_findings is not None:
        asset_with_heads = {**asset, "heads": doc["heads"]} if "heads" in doc else asset
        out_and_back_findings.extend(view_out_and_back(ctx, main, paint, trace, doc, asset_with_heads, wants))
    if head_findings is not None and "heads" in doc:
        for row in _metric_head_cut_views(ctx, main, doc, trace=trace)["items"]:
            head_findings.append((row["shot"].removeprefix("s_"), row["heads"]))
    if framing_findings is not None and "heads" in doc:
        for row in _metric_region_framing(ctx, main, doc, trace=trace)["items"]:
            framing_findings.append((row["shot"].removeprefix("s_"), row["region"]))
    if near_whole_findings is not None or small_region_findings is not None:
        from bti.compose.detail import PAINTING_CAMERAS
        from bti.engine.viewchecks import is_program_shot
        from bti.visual.helpers import closing_lines, lines_in_role, resolve_want, visible_pair_parts

        planned_wants = {want["id"]: want for want in wants}
        moments = {moment["id"]: moment for moment in doc["moments"]}
        cast = {member["id"]: member for member in doc["cast"]}
        boundary_lines = lines_in_role(timing, "cold_open") | closing_lines(timing)
        first = next(iter(moments), None)
        if "heads" in doc:
            asset = {**asset, "heads": doc["heads"]}
        for i, shot in enumerate(ctx.shots):
            span = ctx.spans[i]
            image = shot.get("slots", {}).get("image") or {}
            if not span or image.get("asset") != main:
                continue
            keys = ctx.keys_of(i, span)
            if not keys:
                continue
            pose = keys[-1][1:4]
            frame = painted_frame(pose, paint)
            whole = near_whole(frame, paint)
            frame_area = visible_area(paint, frame)
            for mid in trace.get(ctx.sid(i), []):
                moment = moments.get(mid)
                if moment is None:
                    continue
                show = moment["show"]
                parts = ([visible for _, visible in visible_pair_parts(show["pair"], planned_wants)]
                         if "pair" in show else [resolve_want(show, planned_wants)])
                if whole and near_whole_findings is not None:
                    near_whole_findings.extend((mid, part["region"]) for part in parts if "region" in part)
                member = cast.get(moment.get("about"))
                if (small_region_findings is None or whole or not frame_area or mid == first
                        or moment["line"] in boundary_lines or moment["say"]
                        or not member or member["kind"] != "thing"
                        or shot.get("technique") not in PAINTING_CAMERAS
                        or is_program_shot(shot, ctx.specs[i], ctx.bundle.style)):
                    continue
                for name, box in region_bounds(asset, [part.get("region") for part in parts], paint).items():
                    if required_subject_heads(member, asset, {"region": name}, cast=cast.values()):
                        continue
                    # Cropped regions have their own finding. Judge the visible
                    # part of a sufficiently intact thing against the painted frame.
                    target, share = framing_region(name, box, asset, paint, [])
                    if (not region_view_fits(target, pose, share)
                            or any(key[3] > region_zoom_limit(target, share) for key in keys)):
                        continue
                    fraction = visible_area(box, frame) / frame_area
                    if fraction < SMALL_REGION_FRAME_SHARE:
                        small_region_findings.append((mid, name, round(fraction * 100),
                                                      round(box[2] - box[0]), round(box[3] - box[1])))
    return painting_visits(painting_frames(ctx, main, paint, timing, preview, trace))
