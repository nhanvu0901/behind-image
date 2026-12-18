"""Informational word-to-screen audit of a composed storyboard."""
from __future__ import annotations

from bti.engine.timing import Timing, norm
from bti.engine.viewchecks import camera_at, region_point_box
from bti.engine.techniques.layout import LOCATOR_MAGNIFIER_ID, LocatorMagnifier
from bti.engine.vfx import H, W
from bti.picks.doc import subject_places, subject_view


def _match(words, phrases, lo, hi):
    tokens = [norm(w.get("w", "")) for w in words]
    for i in range(max(0, lo), min(hi, len(words))):
        for phrase in phrases:
            needle = [norm(w) for w in str(phrase).split()]
            if needle and i + len(needle) <= hi and tokens[i:i + len(needle)] == needle:
                return i, phrase
    return None


def _requests(timing, picks, visual, regions):
    words = timing.get("words") or []
    requests, skipped = [], 0
    if visual is not None:
        cast = {s.get("id"): s for s in visual.get("cast") or []}
        for moment in visual.get("moments") or []:
            subject = cast.get(moment.get("about"))
            if subject:
                regs = [p.get("region") for p in subject.get("shown_by") or [] if p.get("region") in regions]
                if subject.get("kind") in ("thing", "text", "person") and regs:
                    lo, hi = moment.get("w0", 0), moment.get("w1", 0)
                    match = _match(words, [subject.get("name", "")] + (subject.get("also") or []), lo, hi)
                    if match is None and isinstance(lo, int) and 0 <= lo < len(words):
                        match = (lo, words[lo].get("w", ""))
                    if match:
                        requests.append((match[0], match[1], subject.get("name") or subject.get("id"), subject.get("kind"), regs))
                else:
                    skipped += 1
            for intent in moment.get("say") or []:
                for point in (*intent.get("point", []), *intent.get("labels", [])):
                    reg, wi = point.get("region"), point.get("word")
                    if reg in regions and isinstance(wi, int) and 0 <= wi < len(words):
                        person = any(s.get("kind") == "person" and any(p.get("region") == reg for p in s.get("shown_by") or []) for s in cast.values())
                        requests.append((wi, words[wi].get("w", ""), reg, "person" if person else "thing", [reg]))
                    else:
                        skipped += 1
    else:
        subjects, about = subject_view(picks)
        subjects = {s.get("id"): s for s in subjects}
        beats = {b.get("id"): b for b in timing.get("beats") or []}
        for bid, mentions in about.items():
            beat = beats.get(bid) or {}
            for mention in mentions:
                subject = subjects.get(mention.get("id")) or {}
                regs = [p.get("region") for p in subject_places(subject) if p.get("region") in regions]
                lo, hi = beat.get("w0"), beat.get("w1")
                if not isinstance(lo, int) or not isinstance(hi, int):
                    indices = [i for i, word in enumerate(words) if beat.get("start", 0) <= word.get("s", -1) < beat.get("end", 0)]
                    lo, hi = (indices[0], indices[-1] + 1) if indices else (0, 0)
                match = _match(words, [mention.get("words", "")], lo, hi) if beat else None
                if match and regs and subject.get("kind") in ("thing", "text", "person"):
                    requests.append((match[0], match[1], subject.get("name"), subject.get("kind"), regs))
                else:
                    skipped += 1
    return requests, skipped


def _spans(sb, timing):
    tm, spans = Timing(timing), []
    shots = sb.get("shots") or []
    for i, shot in enumerate(shots):
        try:
            start = tm.resolve(shot["start"])
            end = tm.resolve(shots[i + 1]["start"]) if i + 1 < len(shots) else tm.resolve(sb["end"]) if sb.get("end") else float(timing.get("duration", 0))
            keys = [(tm.resolve(k["at"], start, end), float(k["cx"]), float(k["cy"]), float(k["zoom"]), k.get("ease") or "linear") for k in (shot.get("params") or {}).get("camera") or []]
            spans.append((start, end, shot, keys))
        except (ValueError, KeyError, TypeError):
            continue
    return tm, spans


def _visible(box, pose):
    cx, cy, z = pose
    return box[2] >= cx - 960 / z and box[0] <= cx + 960 / z and box[3] >= cy - 540 / z and box[1] <= cy + 540 / z


def _magnified_size(shot, regions, names, start, end, t):
    target = (shot.get("params") or {}).get("at")
    if not isinstance(target, str) or target not in names:
        return None
    box = region_point_box(regions.get(target))
    if not box or box[2] <= box[0] or box[3] <= box[1] or end <= start:
        return None
    if t < start + float((shot.get("transition_in") or {}).get("dur") or 0):
        return None       # The outgoing shot still contributes to the screen measurement.
    zoom = LocatorMagnifier.detail_zoom(box, W, H, (t - start) / (end - start))
    return round(max(box[2] - box[0], box[3] - box[1]) * zoom / H, 4)


def screen_audit(sb, timing, picks, visual=None):
    """Measure named subjects without a pass/fail threshold or gate effect."""
    main = picks.get("main_asset")
    asset = (sb.get("assets") or {}).get(main) or (picks.get("assets") or {}).get(main) or {}
    regions = asset.get("regions") or picks.get("regions") or {}
    requests, skipped = _requests(timing, picks, visual, regions)
    tm, spans = _spans(sb, timing)
    words = timing.get("words") or []
    counts = {k: 0 for k in ("off_screen", "borrowed", "darkened", "pointer_elsewhere", "late")}
    counts["too_small"] = None  # No threshold has been calibrated.
    items, sizes, seen = [], [], set()
    unmeasured = 0
    for wi, phrase, name, kind, regs in requests:
        signature = (wi, tuple(regs))
        if signature in seen or not 0 <= wi < len(words):
            continue
        seen.add(signature)
        t = float(words[wi]["s"])
        row = next((x for x in spans if x[0] <= t < x[1]), None)
        if not row:
            unmeasured += 1
            continue
        start, end, shot, keys = row
        base = {"time": round(t, 2), "words": phrase, "thing": name, "shot": shot.get("id")}
        def emit(category, value=None):
            counts[category] += 1
            items.append({**base, "kind": category, "value": value})
        primary = ((shot.get("slots") or {}).get("image") or {}).get("asset")
        boxes = [region_point_box(regions.get(r)) for r in regs]
        boxes = [b for b in boxes if b]
        if not boxes:
            unmeasured += 1
            continue
        borrowed = primary != main
        if borrowed:
            emit("borrowed", primary)
            visible_now = False
        elif shot.get("technique") == LOCATOR_MAGNIFIER_ID:
            size = _magnified_size(shot, regions, regs, start, end, t)
            if size is None:
                unmeasured += 1
            elif kind != "person":
                sizes.append({**base, "kind": "too_small", "value": size})
            continue
        elif not keys:
            unmeasured += 1
            continue
        else:
            pose = camera_at(keys, t)
            visible_now = any(_visible(b, pose) for b in boxes)
            if not visible_now:
                emit("off_screen")
        if not visible_now and kind != "person":
            # Follow later shots as well as the current camera move. The
            # 50 ms sampling interval bounds the reported arrival precision.
            arrival = None
            for left, right, future, future_keys in spans:
                if right <= t or not future_keys:
                    continue
                image = ((future.get("slots") or {}).get("image") or {}).get("asset")
                if image != main:
                    continue
                begin = max(t, left)
                steps = max(1, int((right - begin) / .05))
                for i in range(steps):
                    sample = begin + (right - begin) * i / steps
                    if sample > t and any(_visible(b, camera_at(future_keys, sample)) for b in boxes):
                        arrival = sample
                        break
                if arrival is not None:
                    break
            if arrival is not None and arrival - t > 1:
                emit("late", round(arrival - t, 2))
        if borrowed:
            continue
        if kind == "person":
            continue
        cx, cy, zoom = pose
        def visible_size(b):
            width = max(0.0, min(b[2], cx + 960 / zoom) - max(b[0], cx - 960 / zoom))
            height = max(0.0, min(b[3], cy + 540 / zoom) - max(b[1], cy - 540 / zoom))
            return max(width, height) * zoom / 1080 if width and height else 0.0
        sized_boxes = [b for b in boxes if b[2] > b[0] and b[3] > b[1]]
        if sized_boxes:
            sizes.append({**base, "kind": "too_small", "value": round(max(map(visible_size, sized_boxes)), 4)})
        for ov in shot.get("overlays") or []:
            tech = ov.get("technique")
            if tech not in ("AN-01", "HI-01", "X-HI-01"):
                continue
            try:
                at = tm.resolve(ov.get("start", {"t": start}), start, end)
                until = tm.resolve(ov["end"], start, end) if isinstance(ov.get("end"), dict) else at + float(ov.get("dur") or end - at)
                if not at <= t < min(end, until):
                    continue
                p = ov.get("params") or {}
                target = p.get("at")
                b = region_point_box(regions.get(target)) if isinstance(target, str) else None
                center = ((b[0]+b[2])/2, (b[1]+b[3])/2) if b else target if isinstance(target, (list, tuple)) and len(target) == 2 else None
                rx, ry = float(p.get("rx") or p.get("radius") or 0), float(p.get("ry") or p.get("radius") or 0)
                if center is None or rx <= 0 or ry <= 0:
                    continue
                def inside(b):
                    dx = abs(max(b[0], min(center[0], b[2])) - center[0]) / rx
                    dy = abs(max(b[1], min(center[1], b[3])) - center[1]) / ry
                    return max(dx, dy) <= 1 if p.get("shape") == "rect" else dx * dx + dy * dy <= 1
                overlaps = any(inside(b) for b in boxes)
                if not overlaps:
                    emit("pointer_elsewhere", target)
                    if tech in ("HI-01", "X-HI-01"):
                        emit("darkened", target)
            except (ValueError, TypeError, KeyError):
                continue
    return {"named": len(seen), "skipped": skipped, "unmeasured": unmeasured, "counts": counts, "items": items, "sizes": sizes}


def frame_spans(sb, timing):
    """What measure_frame reads from the storyboard: work it out once for many frames and pass it as `spans`."""
    return _spans(sb, timing)


def measure_frame(sb, timing, main, regions, region_names, t, *, spans=None, include_position=False):
    """Screen facts at the exact review frame; optionally locate a single region."""
    tm, spans = spans if spans is not None else _spans(sb, timing)
    row = next((x for x in spans if x[0] <= t < x[1]), None)
    result = {"size_frame_height": None, "in_frame": None, "darkened": None}
    if include_position:
        result.update(centre_x=None, centre_y=None, at_edge=None)
    boxes = [region_point_box(regions.get(name)) for name in region_names]
    boxes = [box for box in boxes if box and box[2] > box[0] and box[3] > box[1]]
    if not row or not boxes:
        return result
    start, end, shot, keys = row
    if not main or ((shot.get("slots") or {}).get("image") or {}).get("asset") != main:
        return result  # The main-painting region does not describe a borrowed picture.
    if shot.get("technique") == LOCATOR_MAGNIFIER_ID:
        size = _magnified_size(shot, regions, region_names, start, end, t)
        if size is not None:
            result.update(size_frame_height=size, in_frame=True, darkened=False)
        return result
    if not keys:
        return result
    cx, cy, z = camera_at(keys, t)
    frame_w, frame_h = W / z, H / z
    left, right = cx - frame_w / 2, cx + frame_w / 2
    top, bottom = cy - frame_h / 2, cy + frame_h / 2

    def visible_size(box):
        width = max(0.0, min(box[2], right) - max(box[0], left))
        height = max(0.0, min(box[3], bottom) - max(box[1], top))
        return max(width, height) * z / 1080 if width and height else 0.0
    result.update(size_frame_height=round(max(map(visible_size, boxes)), 4),
                  in_frame=any(_visible(box, (cx, cy, z)) for box in boxes), darkened=False)
    if include_position and len(boxes) == 1:
        x0, y0, x1, y1 = boxes[0]
        x = ((x0 + x1) / 2 - left) / frame_w
        y = ((y0 + y1) / 2 - top) / frame_h
        result.update(centre_x=round(x, 4), centre_y=round(y, 4),
                      at_edge=x <= 0.1 or x >= 0.9 or y <= 0.1 or y >= 0.9
                      or x0 <= left or x1 >= right or y0 <= top or y1 >= bottom)
    for ov in shot.get("overlays") or []:
        if ov.get("technique") not in ("HI-01", "X-HI-01", "KEY-01"):
            continue
        try:
            at = tm.resolve(ov.get("start", {"t": start}), start, end)
            until = tm.resolve(ov["end"], start, end) if isinstance(ov.get("end"), dict) else at + float(ov.get("dur") or end - at)
            if not at <= t < min(end, until):
                continue
            params = ov.get("params") or {}
            if ov["technique"] == "KEY-01":
                from bti.engine.techniques.explain_over import plan_label_times
                labels = params.get("labels") or []
                spoken = params.get("spoken_timing", False)
                starts = plan_label_times(labels, at, min(end, until) - at, params.get("fade_s", 0.3),
                                          params.get("leave_s", 0.5), spoken_timing=spoken)
                active = {label.get("ref") for label, cue in zip(labels, starts)
                          if isinstance(label.get("ref"), str) and at + cue <= t + 1e-6}
                dim_starts = at + min(starts, default=0.0) - (0.0 if spoken else 0.4)
                if t > dim_starts and float(params.get("dim_picture_to", 0.78)) < 1:
                    result["darkened"] |= not params.get("highlight_parts") or not active.intersection(region_names)
                continue
            target = params.get("at")
            box = region_point_box(regions.get(target)) if isinstance(target, str) else None
            center = ((box[0]+box[2])/2, (box[1]+box[3])/2) if box else target if isinstance(target, (list, tuple)) and len(target) == 2 else None
            rx, ry = float(params.get("rx") or params.get("radius") or 0), float(params.get("ry") or params.get("radius") or 0)
            if center is None or rx <= 0 or ry <= 0:
                result["darkened"] = None
                continue
            def inside(b):
                dx = abs(max(b[0], min(center[0], b[2])) - center[0]) / rx
                dy = abs(max(b[1], min(center[1], b[3])) - center[1]) / ry
                return max(dx, dy) <= 1 if params.get("shape") == "rect" else dx * dx + dy * dy <= 1
            if not any(inside(b) for b in boxes):
                result["darkened"] = True
        except (ValueError, TypeError, KeyError):
            result["darkened"] = None
    return result
