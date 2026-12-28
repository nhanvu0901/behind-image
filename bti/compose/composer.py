"""Turn resolved visual moments into storyboard documents."""
from __future__ import annotations

from copy import deepcopy
import math
from bisect import bisect_right
import re

from bti import identity
from bti.identity import end_screen
from bti.identity.apply import opening_label_end, opening_strip_floor
from bti.identity.artwork import project_artwork, write_artwork
from bti.style_defaults import DEFAULT_STYLE, POINTER_SHOWN_MIN_S
from bti.engine.camera_motion import frame_rect, turned_back
from bti.draft.camera import (
    LARGE_REGION_SHARE,
    build_main_camera,
    ease_into_drift,
    ensure_no_one_sided_edge,
    edge_speed,
    keep_alive,
    head_cut,
    head_safe_pose,
    region_view_pose,
    strict_inside_or_matte,
)
from bti.draft.inputs import canon_hash, normalize_timing
from bti.draft import zones, assetmerge
from bti.engine import registry
from bti.engine import techniques  # noqa: F401 - registers renderers
from bti.engine.techniques.explain_over import min_read_seconds
from bti.engine.techniques.labels import plain_caption_box
from bti.compose.text_guard import has_vietnamese, text_fields
from bti.picks.doc import caption_parts, caption_value_valid, picture_caption_value
from bti.engine.viewchecks import (
    region_point_box, box_inside_frame, fit_frame_to_box, camera_at, cover_zoom,
    sharp_limit, region_oversized_axis, whole_painting_frame, EARLY_S,
    mark_band, screen_box, usable_picture_title, visible_mark_box,
)
from bti.media.contentbox import box_of
from bti.engine.timing import AnchorError, Timing
from bti.engine.vfx import H, W, layout_label_strip
from bti.visual.helpers import (
    EXPLAINER_SHOWS, EXPLAINER_TECHNIQUES, NUMBER_LAST_ROW_S, NUMBER_ROW_GAP_S, NUMBER_ROWS_MIN_S, OFF_PAINTING_SHOWS,
    OFF_PAINTING_TECHNIQUES, borrowed_show, explainer_show, closing_lines, lines_in_role, number_rows,
    opening_bridge_start, point_is_person, resolve_animation, resolve_want, sentence_for_word, thing_repeated_later,
    thing_shown, timing_with_chapter_roles,
)
from bti.visual.views import (
    annotated_heads, cast_heads, cuts_in_pose, framing_region, heads_of, keep_view_runs, near_whole, needed_boxes,
    painted_frame, person_figure, program_spans, region_bounds, region_fit, region_view_fits, region_zoom_limit,
    required_subject_heads, settled_head_cuts, view_heads, visible_area,
)
from bti.visual.schema import PART_REGION_PREFIX, PART_VIEW_KINDS
from bti.visual.validate import SUBTITLE_MAX_WORDS, label_exceeds_word_limit
from bti.scorecard.targets import load_targets

from . import detail, teaser
from .schedule import schedule
from .pointer import POINTER_SLOT_MIN_S, clamp_dim_ramp, classify, dim_contains_box, dim_ramp, ring_hits_box, ring_times, box_inside_box, window

OPENING_STRIP_CONTINUATION_S = 1.5
IDENTITY_HEDGES = re.compile(
    r"\b(?:probably|possibly|perhaps|maybe|likely|presumably|supposedly|thought to be|said to be|believed to be)\b",
    re.IGNORECASE,
)


def _mark_is_person(name, cast, regions):
    """Protect cast people and targets mostly overlapping a cast person's region."""
    return point_is_person(name, cast, regions)


def _label_word_indices(labels_spec, w0_bound: int, w1_bound: int, words: list[dict]) -> list[int | None]:
    """Return per-label valid word indices inside `[w0_bound, w1_bound)` from explicit `word` fields."""
    out: list[int | None] = []
    for row in labels_spec:
        wi = row.get("word")
        if isinstance(wi, int) and not isinstance(wi, bool) and w0_bound <= wi < w1_bound and 0 <= wi < len(words):
            out.append(wi)
        else:
            out.append(None)
    return out


def _screen_y_extrema(y, cy0, z0, cy1, z1, *, midpoint=H / 2):
    """Exact projected bounds along one axis of a monotone camera segment."""
    delta = cy1 - cy0
    log_ratio = math.log(z1 / z0)
    points = [0.0, 1.0]
    if abs(delta) > 1e-12 and abs(log_ratio) > 1e-12:
        critical = (y - cy0 - delta / log_ratio) / delta
        if 0.0 < critical < 1.0:
            points.append(critical)
    values = [midpoint + (y - cy0 - delta * t) * z0 * math.exp(log_ratio * t) for t in points]
    return min(values), max(values)


def _box_visible_during(box, camera, start, end, min_share):
    if not box or not camera:
        return False
    times = sorted({start, end, *(k[0] for k in camera if start < k[0] < end)})
    poses = [camera_at(camera, t) for t in times]
    if any(visible_mark_box(screen_box(box, *pose), min_share) is None for pose in poses):
        return False
    segments = list(zip(poses, poses[1:]))
    while segments:
        a, b = segments.pop()
        x0, y0, z0 = a
        x1, y1, z1 = b
        # Bound how much can be clipped on each side anywhere along this segment.
        left = max(0, -_screen_y_extrema(box[0], x0, z0, x1, z1, midpoint=W / 2)[0])
        right = max(0, _screen_y_extrema(box[2], x0, z0, x1, z1, midpoint=W / 2)[1] - W)
        top = max(0, -_screen_y_extrema(box[1], y0, z0, y1, z1)[0])
        bottom = max(0, _screen_y_extrema(box[3], y0, z0, y1, z1)[1] - H)
        if min_share == 1:  # Enclosure for rings keeps its existing edge precision.
            if max(left, right, top, bottom) > 1e-6:
                return False
            continue
        width, height = ((box[2] - box[0]) * min(z0, z1), (box[3] - box[1]) * min(z0, z1))
        if visible_mark_box((0, 0, width, height), min_share, (left, top, width - right, height - bottom)):
            continue
        mid = ((x0 + x1) / 2, (y0 + y1) / 2, math.sqrt(z0 * z1))
        if visible_mark_box(screen_box(box, *mid), min_share) is None:
            return False
        if not all(math.isclose(left, right, rel_tol=0.0, abs_tol=1e-9) for left, right in zip(a, b)):
            segments.extend(((a, mid), (mid, b)))
    return True


def _labels_fit_segment(boxes, a, b, painting, margin=detail.LABEL_MARGIN):
    for axis, span in enumerate((W, H)):
        def extent(edge):
            return _screen_y_extrema(edge, a[axis], a[2], b[axis], b[2], midpoint=span / 2)

        for box in boxes:
            # If the frame reaches the painted edge, the available margin is
            # capped there. Otherwise the full requested share must fit.
            if extent(box[axis])[0] < margin * span - 1e-6 and extent(painting[axis])[1] > 1e-6:
                return False
            if extent(box[axis+2])[1] > (1 - margin) * span + 1e-6 and extent(painting[axis+2])[0] < span - 1e-6:
                return False
    return True


def _mark_view_candidates(boxes, pose, painting, whole_zoom):
    """Try the closest held crop that fits the union, then wider crops for text."""
    left, top = (min(b[0] for b in boxes), min(b[1] for b in boxes))
    right, bottom = (max(b[2] for b in boxes), max(b[3] for b in boxes))
    zoom = min(pose[2], (W - 2) / max(1, right - left), (H - 2) / max(1, bottom - top))
    for scale in (1, 0.95, 0.90, 0.82, 0.70, 0.55, 0.40, 0):
        z = round(max(min(whole_zoom, zoom), zoom * scale), 5)
        if z <= 0:
            break
        hw, hh = W / (2 * z), H / (2 * z)
        cx = min(max(pose[0], right - hw), left + hw)
        cy = min(max(pose[1], bottom - hh), top + hh)
        for x, y in dict.fromkeys(((cx, cy), ((left + right) / 2, (top + bottom) / 2))):
            yield strict_inside_or_matte(x, y, z, painting)
        if z <= whole_zoom:
            break


def _number_room(rbox, pose, w_px: float = 1920.0, h_px: float = 1080.0):
    """Return (inside_frame, size_share, left_avail, right_avail, top_avail, bot_avail) for a counted region."""
    inside = box_inside_frame(rbox, *pose, tol=0)[0]
    cx, cy, z = pose
    bw = max(1.0, float(rbox[2] - rbox[0]))
    bh = max(1.0, float(rbox[3] - rbox[1]))
    scale_s = max(bw, bh) * z / h_px
    scx = w_px / 2.0 + (0.5 * (rbox[0] + rbox[2]) - cx) * z
    scy = h_px / 2.0 + (0.5 * (rbox[1] + rbox[3]) - cy) * z
    hx = max(bw * 0.5 * z * 1.15, 0.006 * h_px)
    hy = max(bh * 0.5 * z * 1.15, 0.006 * h_px)
    gap = 0.025 * h_px
    min_mx = 0.035 * w_px
    min_my = 0.04 * h_px
    left_avail = (scx - hx - gap) - min_mx
    right_avail = (w_px - min_mx) - (scx + hx + gap)
    top_avail = (scy - hy - gap) - min_my
    bot_avail = (h_px - min_my) - (scy + hy + gap)
    return inside, scale_s, left_avail, right_avail, top_avail, bot_avail


def _number_has_room_outside(rbox, pose) -> bool:
    """True when `rbox` is inside `pose` and leaves room on a side or above/below for NUM-01."""
    inside, _, left_a, right_a, top_a, bot_a = _number_room(rbox, pose)
    return inside and (max(left_a, right_a) >= 0.14 * 1920.0 or max(top_a, bot_a) >= 0.22 * 1080.0)


def _number_fills_view(rbox, pose, config):
    visible = visible_mark_box(screen_box(rbox, *pose), 0)
    return visible and ((visible[2] - visible[0]) * (visible[3] - visible[1])
                        >= config["pointer_fills"] * 1920 * 1080)


def _picture_names_subject(show, moment, subject):
    return (show in subject.get("shown_by", [])
            or (moment.get("about") == subject["id"] and not moment.get("about_not_shown")
                and moment.get("_original_show", moment["show"]) == show))


EXPLAINER_MIN_ITEMS = {"dates": 3, "relations": 3}


def _settle_explainer(show, moment_id, notes):
    """Drop dates or people whose screen text is Vietnamese (the video's text is English; an empty label is not allowed), with
    the ties of a dropped person; fewer than three left uses the recorded fallback view."""
    from bti.compose.text_guard import has_vietnamese
    kind = explainer_show(show)
    show = deepcopy(show)
    if kind == "dates":
        kept = [item for item in show["dates"]["items"] if not has_vietnamese(item["label"])]
        dropped = len(show["dates"]["items"]) - len(kept)
        show["dates"]["items"] = kept
        count = len({item["date"] for item in kept})
    else:
        people = [p for p in show["relations"]["people"] if not has_vietnamese(p["name"])]
        ids = {p["id"] for p in people}
        dropped = len(show["relations"]["people"]) - len(people)
        for person in people:
            if has_vietnamese(person.get("sub", "")):
                person["sub"] = ""
        ties = [dict(t, label="" if has_vietnamese(t.get("label", "")) else t.get("label", "")) for t in show["relations"]["ties"]
                if t["from"] in ids and t["to"] in ids and t["from"] != t["to"]]
        show["relations"] = {"people": people, "ties": ties}
        count = len(people) if ties else 0
    if dropped:
        notes.append({"moment": moment_id, "rule": "C8", "what": "%d Vietnamese %s omitted" % (dropped, "date labels" if kind == "dates" else "names")})
    if count < EXPLAINER_MIN_ITEMS[kind]:
        notes.append({"moment": moment_id, "rule": "C7", "what": "%s has fewer than three entries to show; used the recorded fallback" % kind})
        return deepcopy(show["else"])
    return show


def _explainer_min_s(show, config) -> float:
    """About one second per date or name plus three (the techniques' own usage rule), between the device floor and nine seconds."""
    kind = explainer_show(show)
    n = len(show["dates"]["items"]) if kind == "dates" else len(show["relations"]["people"])
    return max(config["device_min_s"], min(9.0, 3.0 + n))


def _explainer_params(show, words, start, end):
    """TIME-01 or TREE-01 params from a `dates` or `relations` show: each entry appears on its word (seconds from the shot's start)."""
    span = max(0.1, end - start)

    def at(word, floor=0.0):
        t = float(words[word]["s"]) - start if isinstance(word, int) and 0 <= word < len(words) else floor
        return round(min(max(floor, t), max(0.0, span - 1.0)), 3)

    if "dates" in show:
        items = [{"date": int(item["date"]), "label": item["label"], "side": "auto", "at": at(item["word"]), "accent": bool(item.get("accent"))}
                 for item in show["dates"]["items"]]
        accents = [item["at"] for item in items if item["accent"]]
        focus = round(min(span - 0.5, max(max(i["at"] for i in items) + 0.8, accents[0] + 0.8)), 3) if accents else round(max(0.0, span - 0.5), 3)
        return {"items": items, "from": "", "to": "", "tick_every": 0, "focus_s": max(0.0, focus)}
    nodes = [{"id": person["id"], "name": person["name"], "sub": person.get("sub", ""), "row": -1, "col": -1,
              "at": at(person["word"]), "strong": bool(person.get("strong"))} for person in show["relations"]["people"]]
    node_at = {node["id"]: node["at"] for node in nodes}
    edges = []
    for tie in show["relations"]["ties"]:
        drawn = max(node_at[tie["from"]], node_at[tie["to"]]) + 0.2
        edges.append({"from": tie["from"], "to": tie["to"], "kind": tie["kind"], "label": tie.get("label", ""),
                      "at": at(tie.get("word"), drawn) if "word" in tie else round(min(drawn, max(0.0, span - 1.0)), 3)})
        if edges[-1]["at"] < drawn - 0.2:
            edges[-1]["at"] = round(min(drawn, max(0.0, span - 1.0)), 3)
    return {"nodes": nodes, "edges": edges}


def _entry_shows_subject(entry, subject, main_regions, members_fn) -> bool:
    """True when `entry` shows `subject` (via its resolved show, its `about` field, or a framing region)."""
    show = entry.get("show") or {}
    if "map" in show or "dates" in show:
        return False
    if "relations" in show:
        names = {person["name"].casefold() for person in show["relations"]["people"]}
        return subject.get("kind") == "person" and any(n.casefold() in names for n in [subject.get("name", ""), *(subject.get("also") or [])])
    shown = subject.get("shown_by") or []
    if "pair" in show:
        return any(part in shown for part in show["pair"])
    if show in shown:
        return True
    if "picture" in show:
        return any(_picture_names_subject(show, m, subject) for m in members_fn(entry))
    sub_id = subject.get("id")
    if any(m.get("about") == sub_id and not m.get("about_not_shown") for m in members_fn(entry)):
        return True
    if show.get("whole") is True:
        return any(isinstance(w, dict) and w.get("region") in main_regions for w in shown)
    sreg = show.get("region")
    if sreg in main_regions:
        sbox = region_point_box(main_regions.get(sreg))
        if sbox:
            for w in shown:
                wreg = w.get("region") if isinstance(w, dict) else None
                if wreg in main_regions:
                    wbox = region_point_box(main_regions.get(wreg))
                    if wbox and box_inside_box(wbox, sbox):
                        return True
    return False


def _xann01_chain_dur(shots_list: list[dict], idx: int, ov: dict, tm_obj: Timing) -> float:
    """Total abutting duration of a seamless `X-ANN-01` strip across adjacent shots."""
    p = ov.get("params") or {}
    key = (p.get("text", ""), p.get("sub", ""))
    try:
        t0 = float(tm_obj.resolve(ov["start"]))
    except (AnchorError, KeyError, TypeError, ValueError):
        return float(ov.get("dur") or 0.0)
    total = float(ov.get("dur") or 0.0)
    t1 = t0 + total

    def _find_match(shot_obj, match_fn):
        for cand in shot_obj.get("overlays") or []:
            if cand.get("technique") != "X-ANN-01":
                continue
            cp = cand.get("params") or {}
            if (cp.get("text", ""), cp.get("sub", "")) != key:
                continue
            try:
                ct0 = float(tm_obj.resolve(cand["start"]))
            except (AnchorError, KeyError, TypeError, ValueError):
                continue
            cdur = float(cand.get("dur") or 0.0)
            if match_fn(cand, cp, ct0, ct0 + cdur):
                return cand, cp, ct0, ct0 + cdur, cdur
        return None

    cur_t0, cur_in = t0, float(p.get("pop_in_s", 0.0) or 0.0)
    k = idx - 1
    while k >= 0 and cur_in <= 1e-6:
        hit = _find_match(
            shots_list[k],
            lambda _c, cp, _ct0, ct1: abs(ct1 - cur_t0) <= 0.01 and float(cp.get("fade_out_s", 0.0) or 0.0) <= 1e-6,
        )
        if not hit:
            break
        _, cp, ct0, _, cdur = hit
        total += cdur
        cur_t0 = ct0
        cur_in = float(cp.get("pop_in_s", 0.0) or 0.0)
        k -= 1

    cur_t1, cur_out = t1, float(p.get("fade_out_s", 0.0) or 0.0)
    k = idx + 1
    while k < len(shots_list) and cur_out <= 1e-6:
        hit = _find_match(
            shots_list[k],
            lambda _c, cp, ct0, _ct1: abs(ct0 - cur_t1) <= 0.01 and float(cp.get("pop_in_s", 0.0) or 0.0) <= 1e-6,
        )
        if not hit:
            break
        _, cp, _, ct1, cdur = hit
        total += cdur
        cur_t1 = ct1
        cur_out = float(cp.get("fade_out_s", 0.0) or 0.0)
        k += 1

    return total


def _free_intervals(lo, hi, blockers):
    spans = [(lo, hi)]
    for b0, b1 in blockers:
        remaining = []
        for s0, s1 in spans:
            if b1 <= s0 + 1e-6 or b0 >= s1 - 1e-6:
                remaining.append((s0, s1))
            else:
                if b0 > s0 + 1e-6:
                    remaining.append((s0, b0))
                if b1 < s1 - 1e-6:
                    remaining.append((b1, s1))
        spans = remaining
    return spans


def _match_asset_region(asset_regions: dict, subject_terms: list[str]) -> str | None:
    """Find a region on a borrowed picture matching any subject name/id/alias token set."""
    if not isinstance(asset_regions, dict) or not asset_regions:
        return None
    norm = lambda s: re.findall(r"[^\W_]+", str(s or "").casefold(), re.UNICODE)
    term_tokens = [toks for toks in (norm(t) for t in subject_terms) if toks]
    if not term_tokens:
        return None
    for rname, reg in asset_regions.items():
        rtoks = norm(rname)
        ltoks = norm(reg.get("label")) if isinstance(reg, dict) else []
        for ttoks in term_tokens:
            if rtoks == ttoks or ltoks == ttoks:
                return rname
    for rname, reg in asset_regions.items():
        rset = set(norm(rname)) | (set(norm(reg.get("label"))) if isinstance(reg, dict) else set())
        for ttoks in term_tokens:
            if ttoks and set(ttoks).issubset(rset):
                return rname
    return None


def _strip_box(overlay, bundle):
    """Screen box of the actual strip, including space added for wrapped text."""
    technique = overlay["technique"]
    p = {**bundle.param_defaults(technique), **overlay["params"]}
    title, sub = (p["text"], p["sub"]) if technique == "X-ANN-01" else (p["title"], p["artist_year"])
    if technique == "X-ANN-02" and p["look"] == "plain":
        return plain_caption_box(title, sub, p, W, H)
    if p["case"] == "upper":
        title, sub = title.upper(), (sub or "").upper()
    top, bottom = p["strip_y_top_pct"], p["strip_y_bottom_pct"]
    height = round((bottom - top) * H / 100)
    if height < 1:
        return (0, 0, 0, 0)
    size = int(p["size_px"])
    layout = layout_label_strip(title, sub, y0=top / 100, h=height, x_text=p["text_x_pct"] / 100,
                                size=size, sub_size=round(size * (p.get("second_line_scale") or 0.55)),
                                fade_frac=p["right_fade_pct"] / 100)
    y = layout["y0_px"]
    return (0, y, W, min(H, y + layout["strip_h"]))


def _drop_overlapping_captions(shot, tm, bundle, notes):
    """Give name cards priority over captions sharing screen space and time."""
    strips = {}
    for overlay in shot["overlays"]:
        if overlay["technique"] in ("X-ANN-01", "X-ANN-02"):
            start = tm.resolve(overlay["start"])
            strips[overlay["id"]] = (start, start + overlay["dur"], _strip_box(overlay, bundle))
    cards = [strips[o["id"]] for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    kept = []
    for overlay in shot["overlays"]:
        if overlay["technique"] == "X-ANN-02":
            start, end, (left, top, right, bottom) = strips[overlay["id"]]
            if any(min(end, stop) - max(start, at) > 1e-6
                   and max(left, x0) < min(right, x1) and max(top, y0) < min(bottom, y1)
                   for at, stop, (x0, y0, x1, y1) in cards):
                notes.append({"moment": shot.get("moment", "program"), "rule": "C8",
                              "what": "caption omitted because its screen box overlaps a name card"})
                continue
        kept.append(overlay)
    shot["overlays"] = kept


PICTURE_PUSH = 0.06     # a borrowed picture's push when its plan has none (X-LAY-01's own default)


def _fit_picture_above_strips(params, asset, strips, bundle, part_box=None):
    """Fit a borrowed picture and its optional wanted region above the caption."""
    w, h = asset.get("width"), asset.get("height")
    if not w or not h or (not strips and part_box is None):
        return
    def clear_top(overlay):
        top = _strip_box(overlay, bundle)[1]
        if overlay["params"].get("look") == "plain":
            top -= bundle.sv("caption", "clear_above_pct", 0) * H / 100
        return top

    strip_top = min((clear_top(o) for o in strips), default=H)
    if strip_top <= 4:
        return
    # Keep the image edge clear of the strip and pixel rounding at export.
    cap = min(1916 / w, (strip_top - 4) / h, sharp_limit(w, h))
    keys = params.get("camera") or []
    if not keys:
        return
    if part_box is not None:
        x0, y0, x1, y1 = part_box
        available_h = strip_top - 4
        # Use the same 75% framing as X-LAY-01's existing region view.
        z_end = max(cap, min(sharp_limit(w, h), 0.75 * W / (x1 - x0),
                             0.75 * available_h / (y1 - y0)))
        def centre(target, size, span):
            return size / 2 if span >= size else max(span / 2, min(size - span / 2, target))

        cx = centre((x0 + x1) / 2, w, W / z_end)
        cy = centre((y0 + y1) / 2, h, available_h / z_end)
        first = {**keys[0], "cx": w / 2, "cy": round(h / 2 + (H - strip_top) / 2 / cap, 2),
                 "zoom": round(cap, 5)}
        final = {**keys[-1], "cx": round(cx, 2), "cy": round(cy + (H - strip_top) / 2 / z_end, 2),
                 "zoom": round(z_end, 5)}
        # Keep the borrowed picture's linear ease and the engine's log-space zoom.
        # At each intermediate key, interpolate the screen position with the
        # change in scale, then convert back to the camera's pixel coordinates.
        # This approximates a straight screen path for the part without sliding
        # the whole picture across the matte before the zoom begins.
        start_zoom, end_zoom = first["zoom"], final["zoom"]
        middle = []
        for rel in (0.25, 0.5, 0.75):
            zoom = round(start_zoom * (end_zoom / start_zoom) ** rel, 5)
            progress = (zoom - start_zoom) / (end_zoom - start_zoom) if end_zoom != start_zoom else rel
            middle.append({
                **first, "at": {"rel": rel}, "zoom": zoom,
                "cx": round(((1 - progress) * first["cx"] * start_zoom
                             + progress * final["cx"] * end_zoom) / zoom, 2),
                "cy": round(((1 - progress) * first["cy"] * start_zoom
                             + progress * final["cy"] * end_zoom) / zoom, 2),
            })
        keys[:] = [first, *middle, final]
        return
    # The picture keeps its gentle push: it ends at the largest zoom that fits (at most the planned one) and starts
    # below it by the planned push (else PICTURE_PUSH), every key centred in the space above the strip.
    z_max = max(float(k["zoom"]) for k in keys)
    z_min = min(float(k["zoom"]) for k in keys)
    z_end = min(z_max, cap)
    if len(keys) == 1:          # a held picture (a pair fallback) stays held
        zoom = round(z_end, 5)
        keys[0].update(cx=w / 2, cy=round(h / 2 + (540 - strip_top / 2) / zoom, 2), zoom=zoom)
        return
    planned = z_max / z_min if z_min > 0 and z_max / z_min > 1.0 + 1e-4 else 0.0
    for idx, key in enumerate(keys):
        if planned:
            zoom = z_end * float(key["zoom"]) / z_max
        else:
            zoom = z_end / (1.0 + PICTURE_PUSH) ** (1.0 - idx / (len(keys) - 1))
        zoom = round(zoom, 5)
        key.update(cx=w / 2, cy=round(h / 2 + (540 - strip_top / 2) / zoom, 2), zoom=zoom)


def _usable_caption(record, override, key):
    for value in (picture_caption_value(record, override), picture_caption_value(record)):
        if value and usable_picture_title({"caption": value}, key) and not has_vietnamese(value):
            return value
    return ""


def picture_caption(key, records, captions):
    """Return the on-screen title and credit for a picture or footage asset."""
    return caption_parts(_usable_caption(records.get(key, {}), captions.get(key), key))


def plain_caption_params(style):
    """X-ANN-02 geometry for a strip-less caption at the frame's left margin."""
    return {**{name: style[name] for name in ("x_pct", "bottom_pct", "title_cap_pct", "second_cap_pct", "shadow")},
            "look": "plain"}


def compose(visual, timing, picks, style, current=None, *, project_dir=None, closing_line_ids=None, facts=None, view_trace=None):
    """Compose a storyboard and its notes from in-memory documents."""
    style_id = style.get("id", "gae") if isinstance(style, dict) else style
    bundle = registry.load_bundle(style_id)
    config = dict(bundle.style.get("compose", {}))
    if isinstance(style, dict):
        config.update(style.get("compose", {}))
    targets = load_targets(style_id)
    if isinstance(style, dict):
        targets.update(style.get("quality") or {})
    words = timing["words"]
    wanted = {w["id"]: w for w in visual.get("wanted", [])}
    animations = {a["id"]: a for a in visual.get("animations", [])}
    anim_keys = {a["picture"] for a in animations.values() if a.get("picture")}
    cast = {c["id"]: c for c in visual.get("cast", [])}
    captions = visual.get("captions") or {}
    original_shows = {m["id"]: m["show"] for m in visual["moments"]}
    caption_style = {**bundle.style.get("caption", {}), **(style.get("caption", {}) if isinstance(style, dict) else {})}
    clip_style = {**bundle.style.get("clip", {}), **(style.get("clip", {}) if isinstance(style, dict) else {})}
    from bti.picks import reproductions
    from bti.visual.closing import closing_pose, subject_pose

    main = picks["main_asset"]
    assets = assetmerge.merged_assets(picks["assets"], (current or {}).get("assets"), edit=False)
    for asset in assets.values():
        asset.setdefault("kind", "image")

    pool = reproductions.mark_pool({"main_asset": main, "assets": assets}, project_dir)
    caption_records = {**assets, **picks["assets"]}

    def plain_picture_caption(key):
        # A saved one-string caption keeps its original framing and typography.
        return caption_style.get("look") == "plain" and isinstance(
            _usable_caption(caption_records.get(key, {}), captions.get(key), key), dict
        )

    main_box = box_of(assets[main], project_dir)
    main_asset = assets[main]
    if "heads" in visual:
        main_asset["heads"] = list(visual["heads"])
    painting_box = main_box or (0, 0, main_asset.get("width") or W, main_asset.get("height") or H)
    painting_regions = main_asset.get("regions") or {}
    role_timing = timing_with_chapter_roles(timing, project_dir) if project_dir is not None else timing
    if closing_line_ids is None:
        closing_line_ids = closing_lines(role_timing)
    outro_line_ids = lines_in_role(role_timing, "outro")
    timing_hash = canon_hash(timing)
    manage_end_screen = bool(outro_line_ids) and view_trace is None
    screen_config = (end_screen.settings((current or {}).get("end_screen",
                                         style.get("end_screen") if isinstance(style, dict) else None))
                     if manage_end_screen else None)
    if screen_config and screen_config["enabled"]:
        # The existing voice mix includes a silent tail. The storyboard owns the card length.
        timing = {**timing, "duration": end_screen.narration_end(Timing(timing))}
    marked_close_lines = lines_in_role(role_timing, "closing")
    close_pose = None
    close_show = None
    if marked_close_lines:
        closing = next((m for m in visual["moments"] if m["line"] in marked_close_lines), None)
        if closing:
            close_show = closing["show"]
            close_pose = closing_pose(close_show.get("region"), main_asset, painting_box,
                                      minimum_area=config["closing_region_min_area"])
            if close_pose and cuts_in_pose(close_pose, main_asset, [close_show.get("region")], painting_box,
                                          required=required_subject_heads(cast.get(closing.get("about")), main_asset,
                                                                         close_show)):
                close_pose = None
            if close_pose is None:
                close_show = {"whole": True}
                subject = cast.get(closing.get("about"), {})
                close_pose = subject_pose(main_asset, painting_box,
                                          cast_heads([subject], main_asset, main_box))
    cold_line_ids = lines_in_role(role_timing, "cold_open")
    bridge_start = opening_bridge_start(role_timing)
    outro_start = next((b["w0"] for b in timing.get("beats", []) if b["id"] in outro_line_ids), None)
    hold_times = [float(words[index]["s"]) for index in (bridge_start, outro_start) if index is not None]
    chapters = timing.get("chapters") or []
    opening = zones.opening_span(chapters, words)
    cfg = identity.read(bundle.style)
    selected = identity.chosen_style(current, bundle.style) or cfg.default_style
    label_end = opening_label_end(cfg.style(selected))
    first_sentence_end = sentence_for_word(timing, 0)[1] if words else 0
    first_lead = (chapters[0].get("lead") or {}) if chapters else {}
    has_opening = opening or first_lead.get("kind") == "plain"
    label_until = opening_strip_floor(cfg.style(selected), bundle.param_defaults) if has_opening else None
    if label_until is not None and not any(
        cast.get(intent.get("intro"), {}).get("strip") and intent["word"] < first_sentence_end
        for m in visual["moments"] if m["w0"] < first_sentence_end for intent in m.get("say", [])
    ):
        label_until = None
    entries = []
    initial_notes = []
    moments = []
    for original in visual["moments"]:
        m = original
        held = m["line"] in outro_line_ids or (bridge_start is not None and m["line"] in cold_line_ids
                                                 and m["w0"] >= bridge_start)
        if held and moments:
            m = {**m, "show": moments[-1]["show"], "move": "hold", "from": "previous", "about": None, "say": []}
        if close_pose and m["line"] in closing_line_ids:
            m = {**m, "show": close_show, "move": "hold", "from": "previous"}
        moments.append(m)
        show = deepcopy(m["show"])
        left, right = sentence_for_word(timing, m["w0"])
        spoken = " ".join(word["w"] for word in words[left:right])

        def resolve_picture(part):
            if "animation" in part:
                resolved = resolve_animation(part, animations)
                key = resolved.get("picture")
                if key and key in assets:
                    return resolved
                if key and key not in assets:
                    initial_notes.append({"moment": m["id"], "rule": "C1", "what": "animation asset missing; used its recorded fallback"})
                return deepcopy(part.get("else") or {"whole": True})
            resolved = resolve_want(part, wanted)
            key = resolved.get("picture")
            if not key or not reproductions.blocked(key, pool, spoken):
                return resolved
            initial_notes.append({"moment": m["id"], "rule": "C1",
                                  "what": "used the painting view in place of a disallowed borrowed picture"})
            subject = cast.get(m.get("about"), {})
            views = [view for view in subject.get("shown_by", []) if view.get("region") in painting_regions]
            if subject.get("kind") == "person" and "heads" in main_asset:
                # A conventional reproduction is replaced by the person's usable
                # portrait framing, rather than a near-whole view of the work.
                portraits = [view for view in views
                             if heads_of(view["region"], painting_regions, main_asset)
                             and closing_pose(view["region"], main_asset, painting_box, minimum_area=0)]
                if portraits:
                    return part.get("else") or max(portraits, key=lambda v: region_fit(
                        region_point_box(painting_regions[v["region"]])))
            return part.get("else") or next(iter(views), {"whole": True})
        for part in show.get("pair", [show]):
            if "want" in part and part["want"] not in wanted:
                initial_notes.append({"moment": m["id"], "rule": "C1", "what": "unknown wanted picture; used its recorded fallback"})
        pair_fallback = False
        if "pair" in show:
            views = [resolve_picture(part) for part in show["pair"]]
            pictures = [view for view in views if "picture" in view]
            views = pictures or views[:1]
            clip = next((v for v in views if assets.get(v.get("picture"), {}).get("kind") == "video"), None)
            if clip:
                show = clip
                initial_notes.append({"moment": m["id"], "rule": "C7", "what": "used the clip as a single view"})
            elif len(views) == 2:
                show = {"pair": views}
            else:
                show = views[0]
                pair_fallback = True
                choice = "held the remaining picture" if "picture" in show else "used the first recorded fallback"
                initial_notes.append({"moment": m["id"], "rule": "C7",
                                      "what": "LAY-01 does not support the painting fallback. The composer " + choice})
        else:
            show = resolve_picture(show)
        if "map" in show:
            map_key = show["map"].get("picture")
            record = picks["assets"].get(map_key, {})
            script_names = [name.split(",", 1)[0].strip() for name in show["map"].get("places", [])]
            places = []
            for place in deepcopy(record.get("places") or (record.get("map") or {}).get("places") or []):
                match = re.fullmatch(r"p(\d+)", str(place.get("id", "")))
                index = int(match.group(1)) - 1 if match else next((i for i, name in enumerate(script_names) if name.casefold() == str(place.get("name", "")).casefold()), -1)
                if 0 <= index < len(script_names) and not has_vietnamese(script_names[index]):
                    place["name"] = script_names[index]
                    places.append(place)
                else:
                    initial_notes.append({"moment": m["id"], "rule": "C7", "what": "map label omitted: Vietnamese or not a script place"})
            if len(places) < 2:
                fallback = show.get("else")
                if not fallback:
                    # Legacy conversions did not always record an else; reuse an
                    # actual view in the script rather than inventing a picture.
                    fallback = next((e["show"] for e in reversed(entries) if "region" in e["show"] or "whole" in e["show"]), None)
                    if not fallback:
                        fallback = next((other["show"] for other in visual["moments"] if "region" in other["show"] or "whole" in other["show"]), None)
                    if not fallback and map_key in assets:
                        fallback = {"picture": map_key}
                    if not fallback:
                        raise ValueError("unresolved legacy map has no recorded fallback or reusable view")
                initial_notes.append({"moment": m["id"], "rule": "C7", "what": "map has no resolved place coordinates; used a recorded fallback"})
                show = deepcopy(fallback)
            else:
                show["map"]["resolved_places"] = places
                for missing in record.get("map_missing", []):
                    initial_notes.append({"moment": m["id"], "rule": "C7", "what": "map place not found: " + missing})
        if explainer_show(show):
            show = _settle_explainer(show, m["id"], initial_notes)
        if (m["line"] not in cold_line_ids and m["w0"] >= first_sentence_end
                and (m["line"] not in closing_line_ids or not close_pose)):
            target = detail.locator_target({**m, "show": show}, painting_regions, painting_box)
            if target and not detail.enough_pixels(region_point_box(painting_regions[target])):
                context = detail.containing_detail(target, painting_regions, painting_box)
                if context:
                    show = {"region": context}
                    m = {**m, "move": "hold", "_detail_context": target}
                    initial_notes.append({"moment": m["id"], "rule": "C8",
                                          "what": f"marked {target} in {context}; insufficient pixels for the magnifier"})
        sentence_start, sentence_end = left, right
        intro_end = 0.0
        intro_start = None
        for intent in m.get("say", []):
            if (show.get("picture", main) == main and "intro" in intent
                    and cast.get(intent["intro"], {}).get("strip")):
                subject = cast[intent["intro"]]
                words_per_line = max(len(subject.get("name", "").split()), len(subject.get("sub", "").split()))
                required = min(config["strip_max_s"], config["strip_line_min_s"] + config["strip_extra_word_s"] * max(0, words_per_line - config["strip_base_words"]))
                word_s = words[intent["word"]]["s"]
                intro_start = word_s if intro_start is None else min(intro_start, word_s)
                if label_until is None or intent["word"] >= first_sentence_end:
                    intro_end = max(intro_end, word_s + required)
        entries.append({**deepcopy(m), "show": show, "_pair_fallback": pair_fallback,
                        "move": "hold" if pair_fallback else m.get("move"),
                        "start": words[m["w0"]]["s"], "orig_start": words[m["w0"]]["s"],
                        "sentence_start": words[sentence_start]["s"], "sentence_end": words[sentence_end - 1]["e"],
                        "intro_start": intro_start, "intro_end": intro_end,
                        "min_duration": (_explainer_min_s(show, config) if explainer_show(show)
                                         else max(config["device_min_s"], NUMBER_ROWS_MIN_S)
                                         if any(len(number_rows(it.get("number"))) >= 2 for it in m.get("say", []))
                                         else config["device_min_s"] if any("read" in it or "number" in it for it in m.get("say", []))
                                         else config["shot_min_s"])})
    if entries:
        entries[0]["start"] = opening["dur"] if opening else 0.0
    normalized = normalize_timing(timing)
    placement = zones.place(normalized["chapters"], words, zones.brand_length(cfg, cfg.default_style))
    mark_spans = program_spans(timing, bundle.style)     # the same marks the validation groups moments by
    for item in entries:
        for left, right in mark_spans:
            if left <= item["start"] < right:
                item["start"] = right
                initial_notes.append({"moment": item["id"], "rule": "C1", "what": "start moved after a chapter mark"})
    # Schedule a distinct closing view independently, even when the preceding shot
    # needs extra reading time or is visually close enough for C3 to reuse.
    boundaries = {left for left, _ in mark_spans}
    for previous, item in zip(entries, entries[1:]):
        if (item["line"] in closing_line_ids and previous["line"] not in closing_line_ids
                and (close_pose or item["show"] != previous["show"]) and ("region" in item["show"] or "whole" in item["show"])):
            boundaries.add(item["start"])
    barriers = sorted(boundaries)
    groups = {}
    for item in entries:
        groups.setdefault(bisect_right(barriers, item["start"]), []).append(item)
    entries, notes = [], []
    for group_index, group in groups.items():
        boundary = barriers[group_index] if group_index < len(barriers) else timing["duration"]
        # Keep the view (C3): a moment whose settled view shows mostly what the view before it shows takes that view's
        # `show`, so the schedule joins it into the same shot and its words, pointers and cards ride on the first view.
        for item, kept in zip(group, keep_view_runs(group, assets[main], main_box, cast)):
            if kept is not None and not item.get("_detail_context") and item["show"] != next(g["show"] for g in group if g["id"] == kept):
                item["_original_show"] = deepcopy(item["show"])
                item["show"] = deepcopy(next(g["show"] for g in group if g["id"] == kept))
                initial_notes.append({"moment": item["id"], "rule": "C3", "what": "kept the view of " + kept})
            show = item["show"]
            outside_opening = (item["line"] not in cold_line_ids and item["w0"] >= first_sentence_end
                               and item["start"] >= label_end)
            if (outside_opening and item["line"] not in outro_line_ids and ("whole" in show or "region" in show)
                    and not (close_pose and item["line"] in closing_line_ids)):
                focus = region_point_box(painting_regions.get(show.get("region")))
                if detail.small_region(focus, painting_box, detail.CLOSE_REGION_AREA_SHARE):
                    item["_close_hold_s"] = detail.CLOSE_HOLD_S
                    item["_close_not_before"] = label_end
                target = detail.locator_target(item, painting_regions, painting_box)
                if (target and detail.enough_pixels(region_point_box(painting_regions[target]))
                        and not _mark_is_person(target, cast.values(), painting_regions)):
                    # Only reserve a separate magnifier slot when the planned view is wide
                    # enough that the detail could actually fall within MAGNIFY_MAX_FRAME_SPAN.
                    tbox = region_point_box(painting_regions[target])
                    w_m, h_m = main_asset.get("width"), main_asset.get("height")
                    if show.get("whole") or not (focus and w_m and h_m):
                        plausible = True
                    else:
                        est = region_view_pose(focus, painting_box, sharp_limit(w_m, h_m),
                                               cover_zoom(w_m, h_m, painting_box))
                        plausible = detail.wide_for_detail(tbox, (est[0], est[1], est[2] * 0.90))
                    if plausible:
                        item["_locator"] = target
            item["_last_word_end"] = words[item["w1"] - 1]["e"]
        scheduled, segment_notes = schedule(group, boundary, floor=config["shot_min_s"],
                                            borrowed_floor=config["borrowed_min_s"],
                                            borrow_max=config.get("shot_borrow_s", config.get("pointer_early_s", 0.7)))
        if scheduled:
            scheduled[-1]["_segment_end"] = boundary
        entries.extend(scheduled)
        notes.extend(segment_notes)
    notes[:0] = initial_notes
    def members(item):
        stack = [item]
        while stack:
            member = stack.pop()
            yield member
            stack.extend(reversed(member.get("joined", [])))

    # Reserve space for each point group or KEY-01 labels by moving the
    # following cut only within the next shot's floor and program segment.
    mark_height_cap = targets["mark_max_height_pct"]
    ring_defaults = bundle.param_defaults("AN-01")
    list_member_s = POINTER_SHOWN_MIN_S + float(ring_defaults.get("draw_s", 0.5)) + float(ring_defaults.get("fade_s", 0.4))
    # Leave room for rounding against the scorecard's word timing limit.
    pointer_word_slack = max(0.0, config["pointer_word_tolerance_s"] - 0.05)
    mark_visible_share = config["mark_visible_area_share"]
    pointer_early_s = min(1.0, pointer_word_slack)
    pointer_config = {**config, "pointer_min_s": POINTER_SLOT_MIN_S, "pointer_early_s": pointer_early_s}
    main_regions_early = assets[main].get("regions", {})
    label_max_words = int(config.get("label_max_words", DEFAULT_STYLE["compose"]["label_max_words"]))
    for i, entry in enumerate(entries):
        if i + 1 >= len(entries):
            continue
        boundary = entry.get("_segment_end", timing["duration"])
        end_now = min(entries[i + 1]["start"], boundary)
        if end_now >= boundary:
            continue
        after = entries[i + 2]["start"] if i + 2 < len(entries) else timing["duration"]
        next_entry = entries[i + 1]
        next_floor = max(config["shot_min_s"], next_entry.get("min_duration", 0),
                         config["borrowed_min_s"] if any(k in next_entry["show"] for k in OFF_PAINTING_SHOWS) else 0)
        hard_end = min(boundary, next_entry.get("_segment_end", after), after - next_floor)
        for member in members(entry):
            for intent in member.get("say", []):
                points = intent.get("point") or []
                if points:
                    times = [words[p["word"]]["s"] for p in points]
                    _, sentence_end = sentence_for_word(timing, points[0]["word"])
                    sent_end_t = float(words[sentence_end - 1]["e"])
                    span = window(
                        times, entry["start"], end_now, sent_end_t, hard_end, pointer_config,
                        list_member_s=list_member_s if len(points) > 1 else None,
                    )
                    if span and span[1] > end_now + 1e-9:
                        entries[i + 1]["start"] = span[1]
                        end_now = span[1]
                        msg = (
                            "following cut moved later past sentence so last ring holds %.1fs" % POINTER_SHOWN_MIN_S
                            if len(points) > 1 and span[1] > sent_end_t + 1e-6
                            else "following cut moved later for pointer group"
                        )
                        notes.append({"moment": member["id"], "rule": "C6", "what": msg})
                labels_spec = intent.get("labels") or []
                if labels_spec:
                    kept_spec = [
                        row for row in labels_spec
                        if row.get("region") in main_regions_early and not label_exceeds_word_limit(row.get("text", ""), label_max_words)
                    ]
                    word_idxs = _label_word_indices(kept_spec, member["w0"], member["w1"], words) if kept_spec else []
                    pairs = [(idx, wi) for idx, wi in enumerate(word_idxs) if wi is not None]
                    if pairs:
                        last_idx, last_wi = max(pairs, key=lambda pair: (pair[1], pair[0]))
                        _, sent_end_idx = sentence_for_word(timing, last_wi)
                        sent_end_t = float(words[sent_end_idx - 1]["e"])
                        needed_end = max(sent_end_t, float(words[last_wi]["s"]) + min_read_seconds(kept_spec[last_idx].get("text", "")) + 0.8)
                        if needed_end > end_now + 1e-9 and hard_end > end_now + 1e-9:
                            new_end = min(hard_end, needed_end)
                            entries[i + 1]["start"] = new_end
                            end_now = new_end
                            notes.append({"moment": member["id"], "rule": "C7", "what": "following cut moved later for labels"})

    def safe_sub(subject, moment_id, *, remove_hedges=True):
        sub = subject.get("sub", "")
        if remove_hedges:
            parts = [part.strip() for part in re.split(r"[;,]", sub)]
            kept = [part for part in parts if part != "?" and not IDENTITY_HEDGES.search(part)]
            if kept != parts:
                notes.append({"moment": moment_id, "rule": "C4", "what": "subtitle hedge removed"})
            sub = ", ".join(part for part in kept if part)
        aliases = [subject.get("name", ""), *subject.get("also", [])]
        if len(sub.split()) > SUBTITLE_MAX_WORDS or any(a and re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", sub, re.IGNORECASE) for a in aliases):
            notes.append({"moment": moment_id, "rule": "C4", "what": f"subtitle omitted because it repeats the name or exceeds {SUBTITLE_MAX_WORDS} words"})
            return ""
        return sub

    def intro_minimum(text, sub):
        extra = max(0, max(len(text.split()), len(sub.split())) - config["strip_base_words"])
        return min(config["strip_max_s"], config["strip_line_min_s"] + config["strip_extra_word_s"] * extra)

    def intro_intents(entry):
        if entry["show"].get("picture", main) != main:
            return []
        return sorted(((intent["word"], member, intent) for member in members(entry)
                       for intent in member.get("say", []) if "intro" in intent
                       and cast.get(intent["intro"], {}).get("strip")), key=lambda row: row[0])

    # Joined introductions spend their reading time in speaking order. Extend the final card
    # into the available slack before other shot timings and devices are drawn.
    for i, entry in enumerate(entries[:-1]):
        next_entry = entries[i + 1]
        cut = next_entry["start"]
        if cut >= entry.get("_segment_end", timing["duration"]) or "pair" in entry["show"]:
            continue
        intents = [(wi, cast[intent["intro"]]) for wi, _, intent in intro_intents(entry)
                   if _entry_shows_subject(entry, cast[intent["intro"]], main_regions_early, members)]
        opening_names = label_until is not None and any(wi < first_sentence_end for wi, _ in intents)
        if len(intents) < 2 and not opening_names:
            continue
        ready = entry["start"]
        for wi, subject in intents:
            if opening_names and wi < first_sentence_end:
                ready = max(ready, label_until, words[0]["s"])
            else:
                ready = max(ready, words[wi]["s"])
            ready += intro_minimum(subject["name"], subject.get("sub", ""))
        after = entries[i + 2]["start"] if i + 2 < len(entries) else timing["duration"]
        floor = max(next_entry["min_duration"], config["borrowed_min_s"] if any(
            kind in next_entry["show"] for kind in OFF_PAINTING_SHOWS) else config["shot_min_s"])
        limit = min(after, next_entry.get("_segment_end", after)) - floor
        if next_entry.get("intro_start") is not None:
            limit = min(limit, next_entry["intro_start"])
        if opening_names:
            limit = min(limit, words[next_entry["w0"]]["s"])
        cut_later = min(ready, limit)
        if cut_later > cut + 1e-6:
            next_entry["start"] = cut_later
            what = "following cut moved later within the pause for the opening name" if opening_names else "following cut moved later for consecutive introductions"
            notes.append({"moment": entry["id"], "rule": "C4", "what": what})

    tm = Timing(timing)
    cast = {c["id"]: c for c in visual.get("cast", [])}
    main_regions_all = assets[main].get("regions", {})

    def _toks(text):
        return re.findall(r"[^\W_]+", str(text or "").casefold(), re.UNICODE)

    def _find_cast_word(member, m_item):
        w0_idx, w1_idx = m_item["w0"], m_item["w1"]
        if bridge_start is not None and m_item["line"] in cold_line_ids:
            w1_idx = min(w1_idx, bridge_start)
        span_toks = [_toks(words[k].get("w", "")) for k in range(w0_idx, w1_idx)]
        flat = [(k, t) for k, ts in enumerate(span_toks, start=w0_idx) for t in ts]
        for alias in [member.get("name", ""), *(member.get("also") or [])]:
            ptoks = _toks(alias)
            if not ptoks:
                continue
            for idx in range(len(flat) - len(ptoks) + 1):
                if [t for _, t in flat[idx:idx + len(ptoks)]] == ptoks:
                    return flat[idx][0]
        return None

    named_events = []
    for m_item in moments:
        if m_item["line"] in outro_line_ids:
            continue
        for it in m_item.get("say", []):
            for pt in (*it.get("point", []), *it.get("labels", [])):
                if pt.get("region") in main_regions_all and 0 <= pt.get("word", -1) < len(words):
                    named_events.append((pt["region"], float(words[pt["word"]]["s"]), m_item["id"]))
        m_show = m_item.get("show") or {}
        if isinstance(m_show, dict) and m_show.get("region") in main_regions_all:
            about_member = cast.get(m_item.get("about"))
            wi = _find_cast_word(about_member, m_item) if about_member else None
            if wi is not None:
                named_events.append((m_show["region"], float(words[wi]["s"]), m_item["id"]))
        for member in cast.values():
            if member.get("kind") not in ("person", "place", "work", "thing"):
                continue
            wi = _find_cast_word(member, m_item)
            if wi is None:
                continue
            for where in member.get("shown_by") or []:
                rname = where.get("region") if isinstance(where, dict) else None
                if rname in main_regions_all:
                    named_events.append((rname, float(words[wi]["s"]), m_item["id"]))

    named_events.sort(key=lambda event: event[1])
    shots = []
    prev, prev_region = None, None
    prior_thing_view = None
    ring_counts = {}
    # Owner-locked shots survive recomposition, so their marks consume the
    # same per-region budget as new marks.
    timing_lines = {b.get("id") for b in (timing.get("beats") or []) if isinstance(b, dict) and isinstance(b.get("id"), str)}
    for previous in (current or {}).get("shots") or []:
        if not previous.get("locked"):
            continue
        if timing_lines and isinstance(previous.get("beat"), str) and previous["beat"] and previous["beat"] not in timing_lines:
            continue
        try:
            old_start = tm.resolve(previous["start"])
        except (AnchorError, KeyError, TypeError, ValueError):
            continue
        if old_start < 0 or old_start >= timing["duration"]:
            continue
        for ov in previous.get("overlays") or []:
            if not isinstance(ov, dict) or ov.get("technique") not in ("AN-01", "HI-01", "X-HI-01"):
                continue
            name = (ov.get("params") or {}).get("at")
            try:
                tm.resolve(ov["start"])
            except (AnchorError, KeyError, TypeError, ValueError):
                continue
            if isinstance(name, str):
                ring_counts[name] = ring_counts.get(name, 0) + 1
    caption_introduced = set()
    pending_intro_continuations: dict[int, list[tuple[dict, float, float, dict, float]]] = {}
    pending_readings = []
    reading_minimum = bundle.spec("DOC-01")["timing"]["min_s"]
    beat_facts = {b["id"]: b.get("facts", []) for b in timing.get("beats", [])}
    if facts and project_dir is not None:
        from bti.script.store import load_narration
        narration = load_narration(project_dir)
        if narration:
            beat_facts.update((b.id, b.facts) for c in narration.chapters for b in c.beats)
    prev_foot_asset: str | None = None
    prev_foot_run_start: float = 0.0
    for i, moment in enumerate(entries):
        head_regions, required_heads, pbox_edge = [], (), painting_box
        camera_before_clearance = None
        continues_view = False
        previous_thing_view, prior_thing_view = prior_thing_view, None
        start = moment["start"]
        end = min(entries[i + 1]["start"] if i + 1 < len(entries) else timing["duration"],
                  moment.get("_segment_end", timing["duration"]))

        def resolve_camera(keys):
            return [(tm.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear")
                    for k in keys]

        if explainer_show(moment["show"]) and (start < EARLY_S - 1e-6 or moment["line"] in closing_line_ids
                                               or moment["line"] in outro_line_ids):
            # Never a time axis or a tree as the viewer arrives, in the closing view or under the outro (validator V13).
            moment["show"] = deepcopy(moment["show"]["else"])
            notes.append({"moment": moment["id"], "rule": "C7", "what": "explainer placed in the opening, closing or outro; used the recorded fallback"})
        show = moment["show"]
        region = show.get("region")
        key = show.get("picture", main)
        close_push = (moment.get("_close_hold_s") and region and start >= label_end and
                      all(m["show"] == show and m["w0"] >= first_sentence_end and m["line"] not in cold_line_ids
                          for m in members(moment)) and
                      (moment.get("move") == "hold" or moment.get("from") in (None, "previous", region)))
        if "map" in show:
            tid, slots = "MAP-01", {}
        elif explainer_show(show):
            tid = EXPLAINER_TECHNIQUES[explainer_show(show)]
            ground = config.get("explainer_ground", "dark")
            slots = {"image": {"asset": main}} if ground == "painting" else {}
        elif "pair" in show:
            tid = "LAY-01"
            slots = {"left": {"asset": show["pair"][0]["picture"]},
                     "right": {"asset": show["pair"][1]["picture"]}}
        elif "picture" in show and assets[key].get("kind") == "video":
            tid, slots = "FOOT-01", {"footage": {"asset": key}}
        else:
            tid = "X-LAY-01" if "picture" in show else {"hold": "STATIC-01", "push": "CAM-01", "travel": "CAM-05", "pull": "CAM-03"}.get(moment.get("move"), "STATIC-01")
            if close_push:
                tid = "CAM-01"
            slots = {"image": {"asset": key}}
            if region:
                slots["image"]["region"] = region
        asset = assets[key]
        cutouts = {}
        if (teaser.TEASER_CUTOUTS_ENABLED and bundle.available(teaser.TEASER_TECHNIQUE)
                and show.get("whole") is True and asset.get("width") and asset.get("height")):
            for word, region_name, mid in teaser.take_cues(members(moment), cold_line_ids, asset.get("regions", {}), words, start, end):
                if region_name in cutouts:
                    continue
                if len(cutouts) < teaser.MAX_CUTOUTS:
                    cutouts[region_name] = word
                else:
                    notes.append({"moment": mid, "rule": "B3", "region": region_name, "what": "teaser omitted: three cut-outs already shown"})
        context = {
            "asset": {
                "key": key,
                "w": asset.get("width"),
                "h": asset.get("height"),
                "regions": asset.get("regions", {}),
                "content_box": asset.get("content_box"),
            }
        }
        part_box = None
        if tid == "X-LAY-01":
            asset_regs = asset.get("regions") or {}
            borrowed_region = region if (region and region in asset_regs) else None
            # Preserve the chooser's exact want-to-region link across scheduling.
            part_region = None
            if key != main and not moment["_pair_fallback"]:
                for item in members(moment):
                    want = wanted.get(original_shows[item["id"]].get("want"), {})
                    if (want.get("kind") in PART_VIEW_KINDS and want.get("must_show")
                            and want.get("picture") == key and want.get("status") == "found"
                            and want.get("part_region") in asset_regs):
                        part_region = want["part_region"]
                        break
            if part_region:
                box = region_point_box(asset_regs[part_region])
                w, h = asset.get("width"), asset.get("height")
                if box and w and h:
                    # Pixel centre/radius arithmetic can round a boundary a hair outside.
                    box = (max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3]))
                    area = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
                    if 0 <= area <= 0.60 + 1e-9:
                        if detail.enough_pixels(box):
                            part_box = box
                            borrowed_region = part_region
                        else:
                            notes.append({"moment": moment["id"], "rule": "C3", "region": part_region,
                                          "reason": "detail_insufficient_pixels",
                                          "what": "borrowed picture detail has insufficient pixels; used the whole picture"})
            if not part_region and not borrowed_region and asset_regs:
                terms: list[str] = []
                for m_part in members(moment):
                    ab = m_part.get("about")
                    if isinstance(ab, str) and ab:
                        terms.append(ab)
                        cm = cast.get(ab)
                        if cm:
                            terms.extend([cm.get("name", ""), *(cm.get("also") or [])])
                    for it_part in m_part.get("say", []):
                        iid = it_part.get("intro")
                        if isinstance(iid, str) and iid:
                            terms.append(iid)
                            cm = cast.get(iid)
                            if cm:
                                terms.extend([cm.get("name", ""), *(cm.get("also") or [])])
                borrowed_region = _match_asset_region({n: r for n, r in asset_regs.items()
                                                       if not n.startswith(PART_REGION_PREFIX)}, terms)
            if borrowed_region:
                slots["image"]["region"] = borrowed_region
                if part_box is None:
                    context["region"] = borrowed_region
                notes.append({"moment": moment["id"], "rule": "C3", "what": "framed region %s on borrowed picture %s" % (borrowed_region, key)})
        if tid == "LAY-01":
            right = assets[slots["right"]["asset"]]
            context["asset"] = {"w": assets[slots["left"]["asset"]].get("width"), "h": assets[slots["left"]["asset"]].get("height")}
            context["asset_right"] = {"w": right.get("width"), "h": right.get("height")}
        entry = registry.RENDERERS.get(tid)
        params = deepcopy(entry[0].default_params(tid, bundle.spec(tid), context, bundle) if entry else bundle.param_defaults(tid))
        all_shot_members = list(members(moment))
        borrowed_shot = key != main and tid in ("X-LAY-01", "FOOT-01")
        asset_credit = asset.get("credit") if isinstance(asset, dict) else None
        is_animation_shot = borrowed_shot and (
            key in anim_keys
            or (isinstance(asset_credit, dict) and asset_credit.get("source") in ("animation", "generated_animation"))
            or (isinstance(asset, dict) and asset.get("origin") == "animation")
            or any(
                isinstance(orig := original_shows.get(item["id"]), dict)
                and "animation" in orig
                and animations.get(orig["animation"], {}).get("picture") == key
                for item in all_shot_members
            )
        )
        is_stock_broll_clip = (
            (tid == "FOOT-01")
            and (not is_animation_shot)
            and isinstance(asset_credit, dict)
            and str(asset_credit.get("source") or "").strip().lower() in ("pexels", "pixabay")
        )
        if tid == "FOOT-01":
            if prev_foot_asset == key:
                cont_in = max(0.0, start - prev_foot_run_start)
                asset_dur = asset.get("duration")
                if isinstance(asset_dur, (int, float)) and asset_dur > 0.2:
                    cont_in = min(cont_in, float(asset_dur) - 0.1)
                source_in_s = round(cont_in, 3)
            else:
                prev_foot_asset = key
                prev_foot_run_start = start
                source_in_s = 0
            params.update(fit=clip_style.get("fit", "cover"), contain_pct=clip_style.get("contain_pct", params["contain_pct"]),
                          contain_bg="matte", source_in_s=source_in_s, end_behavior="hold",
                          push_zoom=1.0 if is_animation_shot else (1 + PICTURE_PUSH if moment.get("move") == "push" else 1.0))
        else:
            prev_foot_asset = None
        if tid == "X-LAY-01" and moment["_pair_fallback"] and params.get("camera"):
            params["camera"] = params["camera"][:1]
        if tid == "LAY-01":
            params["entrance"] = "together"
            for side in ("left", "right"):
                picture = slots[side]["asset"]
                text, sub = picture_caption(picture, caption_records, captions)
                look = "plain" if text and plain_picture_caption(picture) else "center"
                for item in members(moment):
                    for intent in item.get("say", []):
                        subject = cast.get(intent.get("intro"), {})
                        eligible = subject.get("kind") in ("person", "place", "work")
                        if subject.get("strip") and eligible and {"picture": picture} in subject.get("shown_by", []):
                            name, description = subject["name"], safe_sub(subject, item["id"], remove_hedges=False)
                            text, sub = name, description
                            look = "center"
                params["caption_" + side + "_look"] = look
                params["caption_" + side], params["caption_" + side + "_sub"] = text, sub
                if not text:
                    notes.append({"moment": moment["id"], "rule": "C5", "what": "pair picture has no caption"})
        if tid == "MAP-01":
            places = deepcopy(show["map"]["resolved_places"])
            dur = max(0.5, end - start)
            dwell_s = min(1.4, max(0.75, dur * 0.22))
            if dur >= 1.6:
                dwell_s = min(dwell_s, dur - 0.8)
            else:
                dwell_s = max(0.2, min(dwell_s, dur * 0.35))
            usable_end = max(0.0, dur - dwell_s)
            push_s = round(max(0.8 if dur >= 1.0 else 0.0, min(dur * 0.70, usable_end)), 2)
            label_deadline = max(0.0, dur - max(0.6, dwell_s * 0.7) - 0.3)
            first_cap = min(0.35, dur * 0.12)
            tokens = [re.findall(r"\w+", str(w.get("w", "")).casefold()) for w in words]
            tokens = [parts[0] if parts else "" for parts in tokens]
            spoken_times = []
            for place in places:
                phrase = re.findall(r"\w+", place["name"].casefold())
                spoken_times.append(next((words[k]["s"] - start for k in range(moment["w0"], moment["w1"] - len(phrase) + 1)
                                          if phrase and tokens[k:k + len(phrase)] == phrase and start <= words[k]["s"] < end), None))
            last_at = 0.0
            n_places = len(places)
            for j, place in enumerate(places):
                spoken = spoken_times[j]
                later = [t for t in spoken_times[j + 1:] if t is not None]
                max_here = label_deadline
                if later:
                    max_here = min(max_here, min(later))
                if spoken is None or spoken < last_at or spoken > max_here:
                    if n_places <= 1 or j == 0:
                        at = min(first_cap, max_here)
                    else:
                        span_hi = max(last_at, label_deadline)
                        base_lo = min(first_cap, span_hi)
                        frac = j / max(1, n_places - 1)
                        at = max(last_at, base_lo + (span_hi - base_lo) * frac)
                    at = min(at, max_here)
                    if spoken is not None and (spoken < last_at or (later and spoken > min(later))):
                        notes.append({"moment": moment["id"], "rule": "C7", "what": "map label spread to preserve journey order"})
                else:
                    at = spoken
                place["at"] = round(max(0.0, at), 3)
                last_at = place["at"]
            raw_via = show["map"].get("via")
            custom_via = ""
            if isinstance(raw_via, str):
                custom_via = raw_via.strip()
            elif isinstance(raw_via, (list, tuple)):
                parts_via = []
                for pt in raw_via:
                    if isinstance(pt, (list, tuple)) and len(pt) == 2:
                        parts_via.append("%s, %s" % (pt[0], pt[1]))
                    elif isinstance(pt, str) and pt.strip():
                        parts_via.append(pt.strip())
                custom_via = "; ".join(parts_via)
            max_route_end = max(0.0, dur - 0.48)
            def _make_leg(a, b, via_str=""):
                r_start = round(max(0.0, min(a["at"] + 0.15, max(a["at"], b["at"] - 0.6))), 3)
                raw_end = max(b["at"], r_start + 0.6)
                target_end = min(raw_end, max_route_end) if max_route_end >= r_start + 0.2 else max(r_start + 0.2, min(dur, raw_end))
                leg = {"from": a["id"], "to": b["id"], "at": r_start, "draw_s": round(max(0.2, target_end - r_start), 3)}
                if via_str:
                    leg["via"] = via_str
                return leg
            route = []
            for idx_r, (a, b) in enumerate(zip(places[:3], places[1:4])):
                v_str = custom_via if (custom_via and len(places) <= 4 and idx_r == min(len(places) - 2, 2)) else ""
                route.append(_make_leg(a, b, v_str))
            if len(places) > 4:
                via_pts = "; ".join("%s, %s" % tuple(p["lonlat"]) for p in places[4:-1])
                route.append(_make_leg(places[3], places[-1], via_pts))
            params.update(places=places, route=route, push_s=push_s, region_iso=[], region_label="", sea_names=False)
        if tid in EXPLAINER_TECHNIQUES.values():
            params.update(_explainer_params(show, words, start, end))
            if slots:
                params["ground"] = "painting"      # the whole painting, dimmed, under the axis or tree (the renderer fits it)
            notes.append({"moment": moment["id"], "rule": "C7", "what": "%s drawn from the script's %s" % (tid, explainer_show(show))})
        if key == main and tid not in OFF_PAINTING_TECHNIQUES:
            all_members = list(members(moment))
            regions = asset.get("regions", {})
            point_names = list(dict.fromkeys(
                point["region"] for item in all_members
                for intent in item.get("say", []) for point in intent.get("point", [])
                if point.get("region") in regions
            ))
            point_zoom_limits = {}
            for name in point_names:
                box = region_point_box(regions[name])
                if box and not (close_push and name == region) and not _mark_is_person(name, cast.values(), regions):
                    area = (box[2] - box[0]) * (box[3] - box[1])
                    if area > 0:
                        limit = H * config["pointer_fills"] / math.sqrt(area)
                        # The ladder treats equality as filling. Stay below it after key rounding.
                        point_zoom_limits[name] = (math.ceil(limit * 1e5) - 1) / 1e5
            show_regions = list(dict.fromkeys(
                item["show"]["region"] for item in all_members
                if isinstance(item.get("show"), dict) and item["show"].get("region") in regions
            ))
            point_word_times = {}
            for item in all_members:
                for intent in item.get("say", []):
                    for pt in intent.get("point", []):
                        rname = pt.get("region")
                        if rname in regions:
                            wt = max(start, min(end, float(words[pt["word"]]["s"])))
                            point_word_times.setdefault(rname, []).append(wt)

            def _naming_hints(target_reg):
                if not target_reg:
                    return None
                if target_reg == "_compose_union" or len(all_members) > 1 or target_reg in show_regions:
                    times = [t for rname in point_names for t in point_word_times.get(rname, [])]
                    times += [words[label["word"]]["s"] for item in all_members for intent in item.get("say", [])
                              for label in intent.get("labels", []) if label.get("word") is not None]
                else:
                    times = list(point_word_times.get(target_reg, []))
                if not times:
                    return None
                return [{"technique": "AN-01", "params": {"at": target_reg}, "start": {"t": min(times)}}]

            shot_cast = {subject: cast[subject] for item in all_members if (subject := item.get("about")) in cast}
            shot_heads = cast_heads(shot_cast, asset, main_box)

            def _people(cam_region):
                keep_boxes = []
                for item in all_members:
                    own = dict(item, show=item.get("_original_show", item.get("show")))
                    for options in needed_boxes(own, cast, asset, shot_heads):
                        if len(options) == 1 and tuple(options[0]) not in keep_boxes:
                            keep_boxes.append(tuple(options[0]))
                figure = bool(cam_region) and cam_region != "_compose_union" and person_figure(cam_region, shot_cast, asset, shot_heads)
                return {"heads": shot_heads, "keep": [b for b in keep_boxes if b in shot_heads] or None,
                        "person": figure, "points": [(n, t) for n in point_names for t in point_word_times.get(n, [])],
                        "fit_region": True, "point_zoom_limits": point_zoom_limits}

            def _camera_holds_regions(cam_keys, target_regions, check_times):
                if not cam_keys:
                    return False
                resolved_keys = resolve_camera(cam_keys)
                for rname in target_regions:
                    rbox = region_point_box(regions.get(rname))
                    if not rbox:
                        return False
                    for t_chk in check_times.get(rname, [(start + end) / 2.0]):
                        if not box_inside_frame(rbox, *camera_at(resolved_keys, t_chk), tol=0)[0]:
                            return False
                return True

            label_names = list(dict.fromkeys(
                lb["region"]
                for item in all_members
                for intent in item.get("say", [])
                for lb in intent.get("labels", [])
                if lb.get("region") in regions and not label_exceeds_word_limit(lb.get("text", ""), label_max_words)
            ))
            number_names = list(dict.fromkeys(
                item.get("_original_show", item["show"])["region"]
                for item in all_members
                if any("number" in it for it in item.get("say", []))
                and isinstance(item.get("_original_show", item.get("show")), dict)
                and item.get("_original_show", item["show"]).get("region") in regions
            ))

            def _enforce_number_region_frame(cam_keys):
                if not number_names or not cam_keys or not asset.get("width") or not asset.get("height"):
                    return cam_keys
                w, h = float(asset["width"]), float(asset["height"])
                pbox = main_box or (0.0, 0.0, w, h)
                n_boxes = [(rn, region_point_box(regions[rn])) for rn in number_names]
                n_boxes = [(rn, b) for rn, b in n_boxes if b]
                if not n_boxes:
                    return cam_keys
                min_s = float(config.get("label_part_min_size", 0.06))
                z_cap = sharp_limit(w, h)
                fill_zoom = max(1920.0 / max(1.0, pbox[2] - pbox[0]), 1080.0 / max(1.0, pbox[3] - pbox[1]))
                ux0 = min(b[0] for _, b in n_boxes)
                uy0 = min(b[1] for _, b in n_boxes)
                ux1 = max(b[2] for _, b in n_boxes)
                uy1 = max(b[3] for _, b in n_boxes)
                ubw, ubh = max(1.0, ux1 - ux0), max(1.0, uy1 - uy0)
                end_pose = (float(cam_keys[-1]["cx"]), float(cam_keys[-1]["cy"]), float(cam_keys[-1]["zoom"]))
                end_z = end_pose[2]
                min_side = min(max(b[2] - b[0], b[3] - b[1]) for _, b in n_boxes)
                s_min = min_side * end_z / 1080.0
                if s_min < min_s - 1e-6:
                    z_need = min_s * 1080.0 / max(1.0, min_side)
                    z_fit = max(0.68 * 1920.0 / ubw, 0.68 * 1080.0 / ubh)
                    z_target = min(z_cap, max(z_fit, z_need) if ubw * z_need <= 0.72 * 1920.0 or ubh * z_need <= 0.72 * 1080.0 else z_need)
                    if z_target > end_z + 1e-4:
                        pose_new = fit_frame_to_box(0.5 * (ux0 + ux1), 0.5 * (uy0 + uy1), z_target, w, h, pbox, z_cap=z_cap)
                        if all(_number_has_room_outside(b, pose_new) for _, b in n_boxes):
                            cam_keys = deepcopy(cam_keys)
                            if len(cam_keys) >= 2 and float(cam_keys[0]["zoom"]) * min_side / 1080.0 < min_s - 1e-6:
                                s_pose = fit_frame_to_box(pose_new[0], pose_new[1], max(float(cam_keys[0]["zoom"]), pose_new[2] / 1.06), w, h, pbox, z_cap=z_cap)
                                if all(_number_has_room_outside(b, s_pose) for _, b in n_boxes):
                                    cam_keys[0].update(cx=s_pose[0], cy=s_pose[1], zoom=s_pose[2])
                            cam_keys[-1].update(cx=pose_new[0], cy=pose_new[1], zoom=pose_new[2])
                            notes.append({"moment": moment["id"], "rule": "C3", "what": "raised zoom to %.4f so counted region stays legible for number" % pose_new[2]})
                elif not all(_number_has_room_outside(b, end_pose) for _, b in n_boxes):
                    z_room_h = 0.68 * 1920.0 / ubw
                    z_room_v = 0.68 * 1080.0 / ubh
                    z_room = max(fill_zoom, min(end_z, max(z_room_h, z_room_v)))
                    if z_room < end_z - 1e-4 and min_side * z_room / 1080.0 >= min_s - 1e-6:
                        pose_r = fit_frame_to_box(0.5 * (ux0 + ux1), 0.5 * (uy0 + uy1), z_room, w, h, pbox, z_cap=z_cap)
                        if all(_number_has_room_outside(b, pose_r) for _, b in n_boxes):
                            cam_keys = deepcopy(cam_keys)
                            cam_keys[-1].update(cx=pose_r[0], cy=pose_r[1], zoom=pose_r[2])
                            if len(cam_keys) >= 2 and not all(_number_has_room_outside(b, (float(cam_keys[0]["cx"]), float(cam_keys[0]["cy"]), float(cam_keys[0]["zoom"]))) for _, b in n_boxes):
                                s_pose = fit_frame_to_box(pose_r[0], pose_r[1], min(float(cam_keys[0]["zoom"]), z_room), w, h, pbox, z_cap=z_cap)
                                if all(_number_has_room_outside(b, s_pose) for _, b in n_boxes):
                                    cam_keys[0].update(cx=s_pose[0], cy=s_pose[1], zoom=s_pose[2])
                            notes.append({"moment": moment["id"], "rule": "C3", "what": "widened frame to %.4f so number fits outside counted region" % pose_r[2]})
                return cam_keys

            def _enforce_label_part_size(cam_keys):
                if not label_names or not cam_keys or not asset.get("width") or not asset.get("height"):
                    return cam_keys
                w, h = float(asset["width"]), float(asset["height"])
                pbox = main_box or (0.0, 0.0, w, h)
                l_boxes = [region_point_box(regions[rn]) for rn in label_names]
                l_boxes = [b for b in l_boxes if b]
                if not l_boxes:
                    return cam_keys
                min_side = min(max(b[2] - b[0], b[3] - b[1]) for b in l_boxes)
                min_s = float(config.get("label_part_min_size", 0.06))
                end_z = float(cam_keys[-1]["zoom"])
                s_min = min_side * end_z / 1080.0
                if s_min >= min_s - 1e-6:
                    return cam_keys
                ux0 = min(b[0] for b in l_boxes)
                uy0 = min(b[1] for b in l_boxes)
                ux1 = max(b[2] for b in l_boxes)
                uy1 = max(b[3] for b in l_boxes)
                z_cap = sharp_limit(w, h)
                z_need = min_s * 1080.0 / max(1.0, min_side)
                z_fit = min(0.84 * 1920.0 / max(1.0, ux1 - ux0), 0.84 * 1080.0 / max(1.0, uy1 - uy0))
                z_target = min(z_cap, z_fit, z_need)
                if z_target > end_z + 1e-4:
                    pose_new = fit_frame_to_box(0.5 * (ux0 + ux1), 0.5 * (uy0 + uy1), z_target, w, h, pbox, z_cap=z_cap)
                    if all(box_inside_frame(b, *pose_new, tol=0)[0] for b in l_boxes):
                        cam_keys = deepcopy(cam_keys)
                        if len(cam_keys) >= 3:
                            arr_pose = fit_frame_to_box(pose_new[0], pose_new[1], max(end_z, pose_new[2] / 1.04), w, h, pbox, z_cap=z_cap)
                            if all(box_inside_frame(b, *arr_pose, tol=0)[0] for b in l_boxes):
                                cam_keys[1].update(cx=arr_pose[0], cy=arr_pose[1], zoom=arr_pose[2])
                        elif len(cam_keys) == 2 and float(cam_keys[0]["zoom"]) < pose_new[2] / 1.10:
                            start_pose = fit_frame_to_box(pose_new[0], pose_new[1], max(float(cam_keys[0]["zoom"]), pose_new[2] / 1.08), w, h, pbox, z_cap=z_cap)
                            if all(box_inside_frame(b, *start_pose, tol=0)[0] for b in l_boxes):
                                cam_keys[0].update(cx=start_pose[0], cy=start_pose[1], zoom=start_pose[2])
                        cam_keys[-1].update(cx=pose_new[0], cy=pose_new[1], zoom=pose_new[2])
                        notes.append({"moment": moment["id"], "rule": "C3", "what": "raised zoom to %.4f so labelled parts stay legible (>= %.0f%% height)" % (pose_new[2], min_s * 100.0)})
                        s_min = min_side * pose_new[2] / 1080.0
                if s_min < min_s - 1e-4:
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "smallest labelled part is %.1f%% of frame height within union and zoom limits" % (s_min * 100.0)})
                return cam_keys

            chosen_region = region

            def _big(rname):
                """A region taller or wider than a covering frame, or covering most of the painting: held, not fitted."""
                reg_b = regions.get(rname)
                b = region_point_box(reg_b)
                if not b or not asset.get("width") or not asset.get("height"):
                    return False
                w_b, h_b = float(asset["width"]), float(asset["height"])
                pb = main_box or (0.0, 0.0, w_b, h_b)
                if region_oversized_axis(reg_b, w_b, h_b, pb) is not None:
                    return True
                area = max(0.0, min(b[2], pb[2]) - max(b[0], pb[0])) * max(0.0, min(b[3], pb[3]) - max(b[1], pb[1]))
                return area >= LARGE_REGION_SHARE * (pb[2] - pb[0]) * (pb[3] - pb[1])

            if len(all_members) > 1:
                big_shown = [r for r in show_regions if _big(r)]
                needed = list(dict.fromkeys(r for r in show_regions + point_names + label_names if r in regions and not _big(r)))
                check_times = {}
                for item in all_members:
                    m_s = max(start, float(words[item["w0"]]["s"]))
                    m_e = min(end, float(words[item["w1"] - 1]["e"]))
                    m_mid = (m_s + m_e) / 2.0 if m_e >= m_s else (start + end) / 2.0
                    sreg = item.get("show", {}).get("region") if isinstance(item.get("show"), dict) else None
                    if sreg in regions:
                        check_times.setdefault(sreg, []).extend([m_mid, max(start, m_e)])
                    for intent in item.get("say", []):
                        for pt in intent.get("point", []):
                            if pt.get("region") in regions:
                                wt = max(start, min(end, float(words[pt["word"]]["s"])))
                                check_times.setdefault(pt["region"], []).append(wt)
                        for lb in intent.get("labels", []):
                            if lb.get("region") in regions:
                                check_times.setdefault(lb["region"], []).extend([m_mid, max(start, m_e)])
                member_ids = ", ".join(m["id"] for m in all_members)
                single_show_box = (region_point_box(regions.get(show_regions[0]))
                                   if len(show_regions) == 1 and not any("whole" in item.get("show", {}) for item in all_members)
                                   else None)
                contained_in_show = bool(single_show_box and needed and all(
                    (b := region_point_box(regions.get(rn))) and box_inside_box(b, single_show_box)
                    for rn in needed))
                if big_shown:
                    # A held big view: the camera itself keeps the joined moments' pointers and heads in it.
                    cam_reg = big_shown[0]
                    if cam_reg != region:
                        slots["image"]["region"] = cam_reg
                    cam_keys = build_main_camera(tid, cam_reg, moment.get("from"), asset, main_box, prev, start, end, overlays=_naming_hints(cam_reg), tm=tm, prev_region=prev_region, **_people(cam_reg))
                    params["camera"] = cam_keys
                    chosen_region = cam_reg
                elif len(needed) > 1 and not contained_in_show:
                    boxes = [regions[name] for name in needed]
                    x0 = min(r["x"] - r.get("rx", 0) for r in boxes)
                    x1 = max(r["x"] + r.get("rx", 0) for r in boxes)
                    y0 = min(r["y"] - r.get("ry", 0) for r in boxes)
                    y1 = max(r["y"] + r.get("ry", 0) for r in boxes)
                    union_asset = deepcopy(asset)
                    union_asset.setdefault("regions", {})["_compose_union"] = {
                        "x": (x0 + x1) / 2, "y": (y0 + y1) / 2,
                        "rx": max(1, (x1 - x0) / 2), "ry": max(1, (y1 - y0) / 2),
                    }
                    cam_ok = False
                    for try_prev in (prev, None):
                        cand_keys = build_main_camera(tid, "_compose_union", None, union_asset, main_box, try_prev, start, end, overlays=_naming_hints("_compose_union"), tm=tm, prev_region=None, **_people("_compose_union"))
                        if _camera_holds_regions(cand_keys, needed, check_times):
                            params["camera"] = cand_keys
                            chosen_region = None
                            notes.append({"moment": moment["id"], "rule": "C3", "what": f"framed the union of joined moments ({member_ids})"})
                            cam_ok = True
                            break
                    if not cam_ok:
                        def _area(rname):
                            b = region_point_box(regions.get(rname))
                            return ((b[2] - b[0]) * (b[3] - b[1])) if b else float("inf")
                        union_box = (x0, y0, x1, y1)
                        candidates = sorted(
                            (rn for rn in regions if rn not in needed
                             and (rb := region_point_box(regions[rn]))
                             and rb[0] <= union_box[0] + 1e-6 and rb[1] <= union_box[1] + 1e-6
                             and rb[2] >= union_box[2] - 1e-6 and rb[3] >= union_box[3] - 1e-6),
                            key=_area,
                        )
                        for cand in candidates:
                            for try_prev in (prev, None):
                                cand_keys = build_main_camera(tid, cand, None, asset, main_box, try_prev, start, end, overlays=_naming_hints(cand), tm=tm, prev_region=prev_region if try_prev is not None else None, **_people(cand))
                                if _camera_holds_regions(cand_keys, needed, check_times):
                                    params["camera"] = cand_keys
                                    chosen_region = cand
                                    slots["image"]["region"] = cand
                                    notes.append({"moment": moment["id"], "rule": "C3", "what": f"used wider recorded view {cand} to keep joined moments visible ({member_ids})"})
                                    cam_ok = True
                                    break
                            if cam_ok:
                                break
                    if not cam_ok:
                        # Retain the real previous region so its crop is not mistaken for a whole view.
                        params["camera"] = build_main_camera(tid, None, None, asset, main_box, prev, start, end, tm=tm, prev_region=prev_region)
                        chosen_region = None
                        slots["image"].pop("region", None)
                        notes.append({"moment": moment["id"], "rule": "C3", "what": f"used whole painting view because joined moments' union could not be framed legibly ({member_ids})"})
                elif any("whole" in item.get("show", {}) for item in all_members) and region:
                    params["camera"] = build_main_camera(tid, None, None, asset, main_box, prev, start, end, tm=tm, prev_region=prev_region)
                    chosen_region = None
                    slots["image"].pop("region", None)
                    notes.append({"moment": moment["id"], "rule": "C3", "what": f"used whole painting view for joined moments ({member_ids})"})
                else:
                    cam_reg = show_regions[0] if show_regions else None
                    if cam_reg and cam_reg != region:
                        slots["image"]["region"] = cam_reg
                    cam_keys = build_main_camera(tid, cam_reg, None if close_push else moment.get("from"),
                                                 asset, main_box, None if close_push else prev, start, end,
                                                 overlays=_naming_hints(cam_reg), tm=tm,
                                                 prev_region=None if close_push else prev_region, **_people(cam_reg))
                    params["camera"] = cam_keys
                    chosen_region = cam_reg
            else:
                camera_asset, camera_region, camera_from = asset, region, moment.get("from")
                union_targets = list(dict.fromkeys(point_names + label_names))
                if len(union_targets) > 1 and all(name in regions for name in union_targets):
                    if region in regions and region not in union_targets:
                        union_targets.append(region)
                    boxes = [regions[name] for name in union_targets]
                    x0 = min(r["x"] - r.get("rx", 0) for r in boxes)
                    x1 = max(r["x"] + r.get("rx", 0) for r in boxes)
                    y0 = min(r["y"] - r.get("ry", 0) for r in boxes)
                    y1 = max(r["y"] + r.get("ry", 0) for r in boxes)
                    camera_asset = deepcopy(asset)
                    camera_asset.setdefault("regions", {})["_compose_union"] = {"x": (x0+x1)/2, "y": (y0+y1)/2,
                                                                                 "rx": max(1, (x1-x0)/2), "ry": max(1, (y1-y0)/2)}
                    camera_region = "_compose_union"
                    if tid != "CAM-03" and point_names:
                        camera_from = None
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "framed the union of labelled parts" if label_names else "framed the union of listed point targets"})
                stay_close = close_push and camera_region == region
                cam_keys = build_main_camera(tid, camera_region, None if stay_close else camera_from,
                                             camera_asset, main_box, None if stay_close else prev, start, end,
                                             overlays=_naming_hints(camera_region), tm=tm,
                                             prev_region=None if stay_close else prev_region, **_people(camera_region))
                params["camera"] = cam_keys
                chosen_region = region

            def _cut_count(cam_keys):
                return sum(head_cut(hb, (k["cx"], k["cy"], k["zoom"])) for k in cam_keys for hb in shot_heads)

            for names, fit in ((label_names, _enforce_label_part_size), (number_names, _enforce_number_region_frame)):
                if names:
                    params["camera"] = fit(deepcopy(params["camera"]))

            focus_box = region_point_box(regions.get(slots["image"].get("region")))

            def _one_way_path(cam_keys, pbox_e):
                """A path the fits made turn back becomes one way (C3): follow it to where it turns and hold there, else hold
                its end, else go straight from its start to its end, else hold its start; the first that still keeps the
                pointer and label targets at their words, cuts no more heads and keeps labels legible wins."""
                def at(rel, k):
                    return dict(k, at={"rel": rel})
                j = len(cam_keys)
                while j > 2 and turned_back(cam_keys[:j]):
                    j -= 1
                options = [("held its end view", [at(0.0, cam_keys[-1]), at(1.0, cam_keys[-1])]),
                           ("went straight from its start to its end", [cam_keys[0], at(1.0, cam_keys[-1])])]
                if not focus_box:
                    options.insert(0, ("held where the path turned", cam_keys[:j] + [at(1.0, cam_keys[j - 1])]))
                    options.append(("held its start view", [at(0.0, cam_keys[0]), at(1.0, cam_keys[0])]))
                # A pointer's target stays in view from its word for as long as the pointer is fully shown.
                checks = {name: [t for at in point_word_times.get(name) or [(start + end) / 2.0]
                                 for t in (at, min(end - 0.01, at + POINTER_SHOWN_MIN_S))] for name in point_names}
                for name in label_names:
                    checks.setdefault(name, [(start + end) / 2.0, end])
                min_size = float(config.get("label_part_min_size", 0.06))

                def faults(keys):
                    n = 0 if not checks or _camera_holds_regions(keys, list(checks), checks) else 1
                    n += max(0, _cut_count(keys) - _cut_count(cam_keys))
                    for name in label_names:
                        b = region_point_box(regions.get(name))
                        if b and max(b[2] - b[0], b[3] - b[1]) * keys[-1]["zoom"] / 1080.0 < min_size - 1e-6 <= max(b[2] - b[0], b[3] - b[1]) * cam_keys[-1]["zoom"] / 1080.0:
                            n += 1
                    return n
                scored = []
                for how, keys in options:
                    keys, _ = ensure_no_one_sided_edge(keys, pbox_e)
                    if not turned_back(keys):
                        scored.append((faults(keys), len(scored), how, keys))
                best = min(scored)
                notes.append({"moment": moment["id"], "rule": "C3", "what": "camera path turned back after the fits; " + best[2]
                              + ("" if not best[0] else " (some pointer, label or head could not be kept)")})
                return best[3]

            w, h = float(asset.get("width") or 1920), float(asset.get("height") or 1080)
            pbox_edge = main_box or (0.0, 0.0, w, h)
            region_floor = cover_zoom(w, h, pbox_edge) if focus_box else 0.0
            if params.get("camera") and asset.get("width") and asset.get("height"):
                cam_clean, edge_fixed = ensure_no_one_sided_edge(params["camera"], pbox_edge)
                if edge_fixed:
                    params["camera"] = cam_clean
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "adjusted camera path to keep every frame inside the painting or symmetrically on the matte"})
            if params.get("camera") and turned_back(params["camera"]):
                params["camera"] = _one_way_path(params["camera"], pbox_edge)
            if shot_heads and asset.get("heads") is None:
                # Older plans retain their cast-based pose cleanup. With a head
                # inventory the region fit below owns the order of repairs.
                before = params["camera"]
                candidate = deepcopy(before)
                own = [region_point_box(regions.get(name)) for name in [chosen_region, *show_regions]]
                people_kept = _people(chosen_region)["keep"]
                device_boxes = {name: region_point_box(regions.get(name))
                                for name in dict.fromkeys(point_names + label_names + number_names)}
                min_size = float(config.get("label_part_min_size", 0.06))
                mark_checks = {name: [t for word_t in point_word_times.get(name, [])
                                       for t in (word_t, min(end - 0.01, word_t + POINTER_SHOWN_MIN_S))]
                                for name in point_names}
                for member in all_members:
                    for intent in member.get("say", []):
                        for label in intent.get("labels", []):
                            wi = label.get("word")
                            at = words[wi]["s"] if isinstance(wi, int) and 0 <= wi < len(words) else start
                            mark_checks.setdefault(label["region"], []).extend([max(start, at), end])
                mark_checks = {name: ts for name, ts in mark_checks.items()
                               if ts and _camera_holds_regions(before, [name], {name: ts})}
                settled = range(len(before)) if tid in ("STATIC-01", "CAM-05") or len(before) == 1 else range(1, len(before))
                corrected = blocked = False

                for index in settled:
                    k = before[index]
                    pose = (k["cx"], k["cy"], k["zoom"])
                    keep = list(dict.fromkeys(b for b in [*own, *(people_kept or []), *device_boxes.values()]
                                             if b and box_inside_frame(b, *pose, tol=0.02)[0]))

                    def keeps_devices(test_pose):
                        if index != len(before) - 1:
                            return True
                        for name in label_names + number_names:
                            box = device_boxes[name]
                            if not box:
                                continue
                            side = max(box[2] - box[0], box[3] - box[1])
                            if side * test_pose[2] / 1080 < min_size - 1e-6 <= side * pose[2] / 1080:
                                return False
                            if name in number_names and _number_has_room_outside(box, pose) and not _number_has_room_outside(box, test_pose):
                                return False
                        return True

                    center = None
                    if (tid == "STATIC-01" or index == len(before) - 1) and focus_box and box_inside_frame(focus_box, *pose, tol=0.02)[0]:
                        x0, y0, x1, y1 = focus_box
                        center = ((x0 + x1) / 2, (y0 + y1) / 2)
                    safe = head_safe_pose(pose, pbox_edge, shot_heads, keep, accept=keeps_devices, center=center,
                                          min_zoom=region_floor)
                    if safe is None:
                        blocked = True
                    elif safe != pose:
                        candidate[index].update(cx=safe[0], cy=safe[1], zoom=safe[2])
                        corrected = True
                if corrected:
                    def valid_path(keys):
                        if turned_back(keys) or (mark_checks and not _camera_holds_regions(keys, list(mark_checks), mark_checks)):
                            return False
                        if number_names:
                            def middle(poses):
                                resolved = [(tm.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear")
                                            for k in poses]
                                return camera_at(resolved, (start + end) / 2)
                            old_mid, new_mid = middle(before), middle(keys)
                            for name in number_names:
                                box = device_boxes.get(name)
                                if box and _number_has_room_outside(box, old_mid):
                                    size = max(box[2] - box[0], box[3] - box[1])
                                    if (not _number_has_room_outside(box, new_mid)
                                            or size * new_mid[2] / 1080 < min_size - 1e-6 <= size * old_mid[2] / 1080):
                                        return False
                        return True

                    paths = [candidate]
                    if len(candidate) > 2 and turned_back(candidate):
                        if tid in ("CAM-01", "CAM-03"):
                            # A small drift that reverses direction after the adjustment
                            # can hold the safe end view for the remainder of the shot.
                            last_pose = {key: candidate[-1][key] for key in ("cx", "cy", "zoom")}
                            paths.append([candidate[0], *(dict(k, **last_pose) for k in candidate[1:])])
                        else:
                            paths.append([candidate[0], candidate[-1]])
                    for path in paths:
                        clean, _ = ensure_no_one_sided_edge(path, pbox_edge)
                        if valid_path(clean):
                            params["camera"] = clean
                            notes.append({"moment": moment["id"], "rule": "C3", "what": "adjusted settled camera poses to keep heads whole or outside the frame"})
                            break
                    else:
                        blocked = True
                if blocked:
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "head clearance could not keep the region, devices or one-way camera path; kept the fitted pose"})

            point_windows = []
            for member in all_members:
                for intent in member.get("say", []):
                    group = intent.get("point") or []
                    if not group:
                        continue
                    group_times = [float(words[p["word"]]["s"]) for p in group]
                    for point in group:
                        name = point["region"]
                        box = region_point_box(regions.get(name))
                        if not box or box[0] == box[2] or box[1] == box[3] or _mark_is_person(name, cast.values(), regions):
                            continue
                        word = point["word"]
                        at = max(start, float(words[word]["s"]))
                        if at >= end:
                            continue
                        _, sent_end = sentence_for_word(timing, word)
                        stop = min(at + config["pointer_max_s"],
                                   max(float(words[sent_end - 1]["e"]), at + pointer_config["pointer_min_s"]))
                        if len(group_times) > 1:
                            stop = max(stop, max(group_times) + list_member_s)
                        # A word just before a cut can need some of the hold before it.
                        first = max(start, at - pointer_early_s, min(at, end - pointer_config["pointer_min_s"]))
                        point_windows.append((box, at, first, min(end, stop)))

            def held_mark_views(mark_boxes, keys):
                """Keep the recorded view and required devices in the fallback crop."""
                settled = keys[-1]
                pose = (settled["cx"], settled["cy"], settled["zoom"])
                context_boxes = [region_point_box(regions.get(name)) for name in show_regions]
                context_boxes.extend(_people(chosen_region)["keep"] or [])
                number_boxes = [box for name in number_names if (box := region_point_box(regions.get(name)))
                                and _number_has_room_outside(box, pose)]
                boxes = [*mark_boxes, *number_boxes, *(box for box in context_boxes if box)]
                if not boxes or not all(box_inside_box(box, pbox_edge) for box in mark_boxes):
                    return
                whole_zoom = whole_painting_frame(w, h, pbox_edge)[2]
                for alternative in _mark_view_candidates(boxes, pose, pbox_edge, whole_zoom):
                    if (all(box_inside_frame(box, *alternative, tol=0)[0] for box in boxes)
                            and not any(head_cut(box, alternative) for box in shot_heads)
                            and all(_number_has_room_outside(box, alternative) for box in number_boxes)):
                        cx, cy, zoom = alternative
                        yield {"cx": cx, "cy": cy, "zoom": zoom, "at": {"rel": 0.0}, "ease": "linear"}

            def _held_drift(pose_key, boxes, seconds, extra_accept=lambda pose: True):
                """The held frame drifts as any held view does, keeping the pointer regions and number room."""
                number_boxes = [box for name in number_names if (box := region_point_box(regions.get(name)))]

                def on_painting(pose):
                    hw, hh = 960.0 / pose[2], 540.0 / pose[2]
                    x0, y0, x1, y1 = pbox_edge
                    return x0 - 1e-6 <= pose[0] - hw and pose[0] + hw <= x1 + 1e-6 and y0 - 1e-6 <= pose[1] - hh and pose[1] + hh <= y1 + 1e-6

                def accept(view, pose):
                    return (extra_accept(pose) and (on_painting(pose) or not on_painting(view))
                            and all(box_inside_frame(box, *pose, tol=0)[0] for box in boxes)
                            and not any(head_cut(box, pose) for box in shot_heads)
                            and all(_number_has_room_outside(box, pose) for box in number_boxes
                                    if _number_has_room_outside(box, view)))
                cap = max(sharp_limit(w, h), float(pose_key["zoom"]))
                return ease_into_drift(keep_alive([pose_key], seconds, accept,
                                                  lambda cx, cy, z: fit_frame_to_box(cx, cy, z, w, h, pbox_edge, z_cap=cap)), seconds)

            resolved_marks = resolve_camera(params["camera"])
            if any(not _box_visible_during(box, resolved_marks, first, stop,
                                           1 if mark_band(screen_box(box, *camera_at(resolved_marks, at)),
                                                          config, pointer_word=True) == "small" else mark_visible_share)
                   for box, at, first, stop in point_windows):
                boxes = list(dict.fromkeys(box for box, _, _, _ in point_windows))
                alternate = next(held_mark_views(boxes, params["camera"]), None)
                if alternate:
                    params["camera"] = _held_drift(alternate, boxes, end - start)
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "held a frame that keeps the requested pointer regions visible"})
            fixed_close = close_pose and moment["line"] in closing_line_ids
            head_regions = [chosen_region, *show_regions]
            known_heads = set(annotated_heads(asset).values())
            subject_heads = {}
            for item in all_members:
                shown = item["show"]
                subject_heads.setdefault(shown.get("region"), set()).update(known_heads.intersection(
                    required_subject_heads(cast.get(item.get("about")), asset, shown, cast=cast.values())))
            required_heads = set().union(*subject_heads.values())
            focus = [framing_region(name, box, asset, pbox_edge, subject_heads.get(name, ()))
                     for name, box in region_bounds(asset, show_regions or [chosen_region], pbox_edge).items()]

            def fits_focus(pose):
                return all(region_view_fits(box, pose, share) for box, share in focus)

            if fixed_close:
                params["camera"] = [{"cx": close_pose[0], "cy": close_pose[1], "zoom": close_pose[2],
                                     "at": {"rel": 0.0}, "ease": "linear"}]
            if cutouts:
                pose, cutout_boxes = teaser.layout(w, h, len(cutouts))
                params["camera"] = [pose]
                slots["image"].pop("region", None)
                chosen_region = None
            elif not fixed_close:
                def camera_key(pose, rel=0.0):
                    return {"cx": pose[0], "cy": pose[1], "zoom": pose[2], "at": {"rel": rel}, "ease": "linear"}

                def head_safe(keys):
                    return not settled_head_cuts(resolve_camera(keys), start, end, asset, head_regions,
                                                 pbox_edge, required=required_heads)

                camera = params["camera"]
                camera_before_clearance = camera
                poses = resolve_camera(camera)
                desired = poses[-1][1:4]
                cap = min((region_zoom_limit(box, share) for box, share in focus), default=float("inf"))
                # A declared inventory gives the modern region views a consistent fit.
                # For older scripts, also use the same fit when correcting a head cut.
                clipped = asset.get("heads") is not None and (
                    any(key["zoom"] > cap for key in camera) or not fits_focus(desired))
                region_only = bool(focus) and not any(item["show"].get("whole") for item in all_members)
                too_wide = region_only and near_whole(painted_frame(desired, pbox_edge), pbox_edge)
                repaired = False
                unsafe = not head_safe(camera)
                readings = [intent["read"]["region"] for item in all_members for intent in item["say"] if "read" in intent]
                devices = list(region_bounds(asset, [*point_names, *label_names, *number_names, *readings], pbox_edge).values())
                numbers = [box for name in number_names if (box := region_point_box(regions.get(name)))]
                points = list(dict.fromkeys(box for box, _, _, _ in point_windows))
                min_number_size = float(config.get("label_part_min_size", 0.06))

                def device_score(pose):
                    drawable = sum(classify(box, pose, False, config)[0] in ("ring", "dim")
                                   for box in points)
                    outside = 0
                    for box in numbers:
                        inside, size, *_ = _number_room(box, pose)
                        drawable += size >= min_number_size - 1e-6 and (
                            inside or bool(_number_fills_view(box, pose, config)))
                        outside += _number_has_room_outside(box, pose)
                    return drawable, outside

                def devices_fit_path(keys, settled):
                    return (
                        (not (points or numbers) or all(device_score(k[1:4]) >= device_score(settled) for k in keys))
                        and all(_box_visible_during(b, keys, lo, hi, 1) for b, _, lo, hi in point_windows)
                        and all(_box_visible_during(b, keys, start, end, 1) for b in numbers)
                    )

                view = None if show.get("whole") else region_point_box(regions.get(region))
                thing = None
                if (view and not required_heads and len(label_names) <= 1 and not number_names
                        and all(item["show"] == show and item["w0"] >= first_sentence_end
                                and item["line"] not in cold_line_ids | closing_line_ids | outro_line_ids
                                and not item.get("_detail_context") for item in all_members)
                        and start >= label_end):
                    subjects = {detail.subject_thing(item, view, regions, cast) for item in all_members}
                    if (label_names or readings) and any(subjects):
                        subjects.discard(None)
                    if len(subjects) == 1:
                        thing = next(iter(subjects))
                thing_box = (region_point_box(regions[thing])
                             if thing and thing not in annotated_heads(asset) else None)
                subject_protect = (thing_box if thing_box and thing != region and thing_box not in devices
                                   else None)
                thing_clipped = bool(subject_protect and not box_inside_frame(subject_protect, *desired, tol=0)[0])

                if clipped or (asset.get("heads") is not None and too_wide) or unsafe or thing_clipped:
                    score_devices = device_score if points or numbers else None
                    base_pose = detail.reframe_region(desired, asset, pbox_edge, focus, devices, required_heads,
                                                      device_score=score_devices)
                    pose = (detail.reframe_region(desired, asset, pbox_edge, focus, [*devices, subject_protect],
                                                  required_heads, device_score=score_devices)
                            if subject_protect else None)
                    if pose is None or (base_pose is not None and not near_whole(painted_frame(base_pose, pbox_edge), pbox_edge)
                                        and near_whole(painted_frame(pose, pbox_edge), pbox_edge)):
                        pose = base_pose
                    if pose and (pose != desired or unsafe):
                        end_key = dict(camera[-1], cx=pose[0], cy=pose[1], zoom=pose[2])
                        path = [*camera[:-1], end_key]
                        resolved_path = resolve_camera(path)
                        if (len(path) > 1 and all(k["zoom"] <= cap for k in path) and not turned_back(path)
                                and head_safe(path) and devices_fit_path(resolved_path, pose)):
                            camera = path
                        else:
                            camera = [camera_key(pose)]
                        repaired = True
                        notes.append({"moment": moment["id"], "rule": "C3",
                                      "what": "reframed to favor the subject with intact heads"})
                # A single thing can need a tighter crop of the planned view
                # when a nearby head dominates the settled frame.
                label_boxes = list(region_bounds(asset, label_names, pbox_edge).values())
                region_before_thing = chosen_region
                if thing_box and moment.get("move") != "pull":
                    locator = (moment.get("_locator") == thing and all(item.get("_locator") == thing for item in all_members)
                               and end - start >= (reading_minimum if readings else bundle.spec(detail.MAGNIFIER)["timing"]["min_s"]) - 1e-6
                               and any(all(detail.wide_for_detail(thing_box, k[1:4]) for k in resolve_camera(keys))
                                       for keys in (camera, camera_before_clearance)))
                    if not locator:
                        signature = (region, thing)
                        settled = resolve_camera(camera)[-1][1:4]
                        # When the planned view is wider than the pointed thing, keep the
                        # pointer drawable. When the view is the thing itself, filling the
                        # frame cleanly is preferred over retreating onto the matte.
                        score_points = device_score if points and thing != region else None
                        reuse_prev = (previous_thing_view and previous_thing_view[0] == signature
                                      and i and "_segment_end" not in entries[i - 1]
                                      and detail.labels_fit(label_boxes, previous_thing_view[1], pbox_edge)
                                      and all(box_inside_frame(b, *previous_thing_view[1], tol=0)[0] for b in devices)
                                      and (score_points is None or score_points(previous_thing_view[1]) >= score_points(settled)))
                        pose = (previous_thing_view[1] if reuse_prev
                                else detail.reframe_thing(settled, asset, pbox_edge, view, thing_box,
                                                          labels=label_boxes,
                                                          zoom_cap=point_zoom_limits.get(thing) if score_points else None,
                                                          device_score=score_points))
                        if pose:
                            camera = [camera_key(pose)]
                            prior_thing_view = (signature, pose)
                            slots["image"]["region"] = thing
                            chosen_region = thing
                            notes.append({"moment": moment["id"], "rule": "C3",
                                          "what": "framed the thing in a head-free view; the planned view is shown in part"})
                # Keep labelled parts whole and heads intact before trying
                # to maximize their clearance from the edges.
                label_margin = detail.LABEL_MARGIN
                label_head_limit = len(known_heads)

                def extra_heads(pose):
                    return sum(box_inside_frame(head, *pose, tol=1)[0] for head in known_heads - required_heads)

                def labels_fit_path(keys):
                    poses = [k[1:4] for k in resolve_camera(keys)]
                    return (all(detail.labels_fit(label_boxes, p, pbox_edge, label_margin)
                                and extra_heads(p) <= label_head_limit for p in poses)
                            and all(_labels_fit_segment(label_boxes, a, b, pbox_edge, label_margin)
                                    for a, b in zip(poses, poses[1:])))

                if label_boxes and (not labels_fit_path(camera) or not head_safe(camera)
                                    or any(extra_heads(k[1:4]) for k in resolve_camera(camera))):
                    settled = resolve_camera(camera)[-1][1:4]
                    devices = list(region_bounds(asset, [*point_names, *number_names, *readings], pbox_edge).values())
                    pose = detail.reframe_labels(settled, asset, pbox_edge, focus, devices, required_heads, label_boxes)
                    if pose:
                        camera = [camera_key(pose)]
                        repaired = True
                        prior_thing_view = None
                        label_head_limit = extra_heads(pose)
                        label_margin = max(0, detail.label_margin(label_boxes, pose, pbox_edge))
                        if not fits_focus(pose):
                            slots["image"].pop("region", None)
                            chosen_region = None
                        elif chosen_region != region_before_thing:
                            chosen_region = region_before_thing
                            if chosen_region:
                                slots["image"]["region"] = chosen_region
                            else:
                                slots["image"].pop("region", None)
                        if label_margin < detail.LABEL_MARGIN - 1e-6:
                            room = "the available head-free space" if known_heads and label_head_limit == 0 else "the available space"
                            message = "framed labelled parts with %.2f percent margin in %s" % (100 * label_margin, room)
                        else:
                            frame = frame_rect(pose)
                            capped = any((box[axis] - frame[axis]) * pose[2] < detail.LABEL_MARGIN * span - 1e-6
                                         or (frame[axis+2] - box[axis+2]) * pose[2] < detail.LABEL_MARGIN * span - 1e-6
                                         for box in label_boxes for axis, span in enumerate((W, H)))
                            message = "framed labelled parts with a five percent margin"
                            if capped:
                                message += " where possible, capped at the painted edge"
                        notes.append({"moment": moment["id"], "rule": "C3", "what": message})
                    else:
                        message = "could not fit all labelled parts whole within the available view"
                        if known_heads:
                            message += " with intact heads"
                        notes.append({"moment": moment["id"], "rule": "C3", "what": message})
                elif label_boxes:
                    label_head_limit = max(extra_heads(k[1:4]) for k in resolve_camera(camera))
                # C1 may leave two shots on the same planned view (for
                # example when only one has a locator intent). A hold begins
                # at the previous shot's actual end, not at a new push's start.
                settled_now = resolve_camera(camera)[-1][1:4]
                devices_ok_in_prev = (
                    prev is not None
                    and all(box_inside_frame(box, *prev, tol=0)[0] for box in devices)
                    and (not (points or numbers) or device_score(prev) >= device_score(settled_now))
                    and all(detail.box_margin(box, prev, pbox_edge)
                            >= min(detail.LABEL_MARGIN, detail.box_margin(box, settled_now, pbox_edge)) - 1e-6
                            for box in points)
                )
                if (prev is not None and i and shots and moment.get("move") == "hold"
                        and "_segment_end" not in entries[i - 1]
                        and entries[i - 1]["show"] == show
                        and original_shows[max(members(entries[i - 1]), key=lambda item: item["w0"])["id"]]
                        == original_shows[moment["id"]]
                        and detail.labels_fit(label_boxes, prev, pbox_edge, label_margin)
                        and devices_ok_in_prev
                        and extra_heads(prev) <= label_head_limit
                        and all(box_inside_frame(head, *prev, tol=0)[0] for head in required_heads)
                        and (prior_thing_view is None or previous_thing_view == prior_thing_view)):
                    camera = [camera_key(prev)]
                    repaired = False
                    continues_view = True
                    if previous_thing_view:
                        prior_thing_view = previous_thing_view
                        chosen_region = previous_thing_view[0][1]
                        slots["image"]["region"] = chosen_region
                    notes.append({"moment": moment["id"], "rule": "C3",
                                  "what": "continued the preceding view from its last pose"})
                def continues_direction(pose):
                    if not continues_view:
                        return True
                    before = shots[-1]["params"]["camera"]
                    axes = ("cx", "cy", "zoom")
                    # Ignore repeated keys at the end of a preceding move.
                    last_move = next((k for k in reversed(before[:-1])
                                      if any(abs(k[key] - prev[axis]) > 1e-9 for axis, key in enumerate(axes))), before[-1])
                    return all((prev[axis] - last_move[key]) * (pose[axis] - prev[axis]) >= -1e-9
                               for axis, key in enumerate(axes))

                poses = resolve_camera(camera)
                held_seconds = end - start
                if prior_thing_view is not None and held_seconds >= detail.CLOSE_HOLD_S:
                    subject = region_point_box(regions[prior_thing_view[0][1]])
                    origin = resolve_camera(camera)[0][1:4]
                    origin_devices = device_score(origin) if points else None
                    # A drift must preserve the annotated parts the search
                    # managed to keep whole in its selected crop.
                    protected = [subject]
                    protected.extend(b for r in regions.values() if (b := region_point_box(r))
                                     and b != subject and view and box_inside_box(b, view)
                                     and box_inside_frame(b, *origin, tol=0)[0])

                    def keeps_thing(pose):
                        # Screen extrema bound the whole interpolated drift,
                        # including the slight bow caused by logarithmic zoom.
                        def extent(edge, axis):
                            return _screen_y_extrema(edge, origin[axis], origin[2], pose[axis], pose[2],
                                                     midpoint=(W, H)[axis] / 2)

                        if origin_devices is not None and device_score(pose) < origin_devices:
                            return False
                        for axis, span in enumerate((W, H)):
                            middle = (subject[axis] + subject[axis+2]) / 2
                            low, high = extent(middle, axis)
                            start_centre = span / 2 + (middle - origin[axis]) * origin[2]
                            if .1 * span < start_centre < .9 * span and (low <= .1 * span or high >= .9 * span):
                                return False
                            if any(extent(b[axis], axis)[0] < -1e-6 or extent(b[axis+2], axis)[1] > span + 1e-6
                                   for b in protected):
                                return False
                            if extent(pbox_edge[axis], axis)[1] > 1e-6 or extent(pbox_edge[axis+2], axis)[0] < span - 1e-6:
                                return False
                        return continues_direction(pose) and _labels_fit_segment(label_boxes, origin, pose, pbox_edge, label_margin) and all(any(extent(head[axis+2], axis)[1] <= 1e-6
                                       or extent(head[axis], axis)[0] >= span - 1e-6
                                       for axis, span in enumerate((W, H))) for head in known_heads)
                    camera = _held_drift(camera[0], protected, held_seconds, keeps_thing)
                    last = camera[-1]
                    prior_thing_view = (prior_thing_view[0], (last["cx"], last["cy"], last["zoom"]))
                elif prior_thing_view is None and all(edge_speed(a[1:4], b[1:4], b[0] - a[0]) < 1 for a, b in zip(poses, poses[1:])):
                    held = poses[-1][1:4]
                    if repaired:
                        camera = [camera_key(held)]
                    if repaired and held_seconds >= detail.CLOSE_HOLD_S:
                        # Start just wider when the settled crop is already at its fit
                        # (or tighten gently when widening is blocked or the moment pulls out).
                        whole = whole_painting_frame(w, h, pbox_edge)
                        speed = config.get("reframe_drift_px_s", DEFAULT_STYLE["compose"]["reframe_drift_px_s"])
                        max_ratio = config.get("reframe_drift_max_ratio", DEFAULT_STYLE["compose"]["reframe_drift_max_ratio"])
                        minimum = 1.012
                        base_wanted = max(minimum, min(max_ratio, 1 + speed * held_seconds / (W / 2)))
                        zoom_cap_drift = min(sharp_limit(w, h), cap)
                        excluded_heads = [box for box in known_heads if not visible_area(box, frame_rect(held))]
                        protected_devices = [box for box in devices if box_inside_frame(box, *held, tol=0)[0]]
                        protected_subject = (subject_protect if subject_protect
                                             and box_inside_frame(subject_protect, *held, tol=0)[0] else None)
                        is_pull = moment.get("move") == "pull"

                        def keeps_excluded_heads(other):
                            return all(any(
                                _screen_y_extrema(box[axis+2], other[axis], other[2], held[axis], held[2],
                                                  midpoint=span / 2)[1] <= 1e-6
                                or _screen_y_extrema(box[axis], other[axis], other[2], held[axis], held[2],
                                                     midpoint=span / 2)[0] >= span - 1e-6
                                for axis, span in enumerate((W, H))) for box in excluded_heads)

                        def drift_at(ratio, anchor_x, anchor_y, *, tighten=False):
                            if tighten:
                                zoom = min(zoom_cap_drift, held[2] * ratio)
                                if zoom / held[2] < minimum - 1e-9:
                                    return None
                                dx = W / 2 * (1 / held[2] - 1 / zoom)
                                dy = H / 2 * (1 / held[2] - 1 / zoom)
                            else:
                                zoom = max(whole[2], held[2] / ratio)
                                if held[2] / zoom < minimum - 1e-9:
                                    return None
                                dx = W / 2 * (1 / zoom - 1 / held[2])
                                dy = H / 2 * (1 / zoom - 1 / held[2])
                            other = strict_inside_or_matte(held[0] + anchor_x * dx, held[1] + anchor_y * dy, zoom, pbox_edge)
                            drift = ([camera_key(other), camera_key(held, 1.0)] if (not tighten or is_pull)
                                     else [camera_key(held), camera_key(other, 1.0)])
                            clean, fixed = ensure_no_one_sided_edge(drift, pbox_edge)
                            resolved_clean = resolve_camera(clean)
                            if (other != held and not fixed and head_safe(clean)
                                    and not any(head_cut(box, other, sliver=0) for box in known_heads)
                                    and keeps_excluded_heads(other)
                                    and fits_focus(other)
                                    and labels_fit_path(clean)
                                    and (near_whole(painted_frame(held, pbox_edge), pbox_edge)
                                         or not near_whole(painted_frame(other, pbox_edge), pbox_edge))
                                    and (protected_subject is None
                                         or box_inside_frame(protected_subject, *other, tol=0)[0])
                                    and all(_box_visible_during(box, resolved_clean, start, end, 1)
                                            for box in protected_devices)
                                    and devices_fit_path(resolved_clean, held)):
                                return clean
                            return None

                        anchors = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))

                        def search_drift(*, tighten=False):
                            limit_ratio = (zoom_cap_drift / held[2]) if tighten else (held[2] / whole[2])
                            wanted_ratio = min(base_wanted, limit_ratio)
                            if wanted_ratio < minimum - 1e-9:
                                return None
                            for anchor in anchors:
                                candidate = drift_at(wanted_ratio, *anchor, tighten=tighten)
                                if candidate:
                                    return candidate
                            best_ratio, found = 1.0, None
                            for anchor in anchors:
                                upper = wanted_ratio
                                for lower in (1.045, 1.025, minimum):
                                    if lower >= upper:
                                        continue
                                    candidate = drift_at(lower, *anchor, tighten=tighten)
                                    if candidate:
                                        break
                                    upper = lower
                                else:
                                    continue
                                while upper - lower > .0025:
                                    middle = (upper + lower) / 2
                                    trial = drift_at(middle, *anchor, tighten=tighten)
                                    if trial:
                                        lower, candidate = middle, trial
                                    else:
                                        upper = middle
                                ratio = (max(candidate[0]["zoom"], candidate[-1]["zoom"])
                                         / min(candidate[0]["zoom"], candidate[-1]["zoom"]))
                                if ratio > best_ratio:
                                    best_ratio, found = ratio, candidate
                            return found

                        for tighten in ((True, False) if is_pull else (False, True)):
                            candidate = search_drift(tighten=tighten)
                            if candidate:
                                camera = candidate
                                break
                    elif not repaired and held_seconds > targets["painting_hold_max_s"]:
                        protected = view_heads(asset, head_regions, pbox_edge, held)
                        boxes = [box for name in [chosen_region, *show_regions, *label_names, *point_names, *number_names]
                                 if (box := region_point_box(regions.get(name))) and box_inside_frame(box, *held, tol=0)[0]]
                        boxes.extend(box for box in protected.values() if box_inside_frame(box, *held, tol=0)[0])
                        candidate = _held_drift(camera[0], boxes, held_seconds,
                                                lambda pose: continues_direction(pose) and detail.labels_fit(label_boxes, pose, pbox_edge, label_margin))
                        if all(k["zoom"] <= cap for k in candidate) and head_safe(candidate) and labels_fit_path(candidate):
                            camera = candidate
                params["camera"] = camera
            last = params["camera"][-1]
            for name in number_names:
                box = region_point_box(regions.get(name))
                pose = (last['cx'], last['cy'], last['zoom'])
                if box and not _number_has_room_outside(box, pose):
                    notes.append({'moment': moment['id'], 'rule': 'C3', 'what': 'number region has no clear space in the final camera view: ' + name})
            prev = (last["cx"], last["cy"], last["zoom"])
            prev_region = chosen_region
        else:
            prev, prev_region = None, None
        shot = {"id": "s_" + moment["id"], "moment": moment["id"], "start": {"t": start},
                "technique": tid, "slots": slots, "params": params, "intent": "point_at", "transition_in": None,
                "overlays": [], "locked": False, "source": "agent", "note": ""}
        # C8: the settled camera and all its joined intents have the final say.
        target = moment.get("_locator")
        if (target and not cutouts and start >= label_end and tid in detail.PAINTING_CAMERAS
                and not pending_intro_continuations.get(i)):
            all_members = list(members(moment))
            if all(item.get("_locator") == target for item in all_members):
                reads = [(item, intent["read"]) for item in all_members for intent in item.get("say", []) if "read" in intent]
                box = region_point_box(painting_regions[target])
                # A camera repair does not cancel an already eligible detail insert.
                camera = resolve_camera(params["camera"])
                prior_camera = resolve_camera(camera_before_clearance) if camera_before_clearance else camera
                min_time = reading_minimum if reads else bundle.spec(detail.MAGNIFIER)["timing"]["min_s"]
                if (len(reads) <= 1 and end - start >= min_time - 1e-6 and
                        any(all(detail.wide_for_detail(box, k[1:4]) for k in keys) for keys in (camera, prior_camera))):
                    reading = ""
                    if reads:
                        item, read = reads[0]
                        claims = [(facts or {}).get(fid, "") for fid in beat_facts.get(item["line"], [])]
                        reading = detail.reading_line(read, claims)
                    shot.update(technique=detail.MAGNIFIER, slots={"image": {"asset": main, "region": target}},
                                params={"at": target, "reading": reading})
                    shots.append(shot)
                    for item in all_members:
                        notes.append({"moment": item["id"], "rule": "C8", "what": "magnified"})
                    prev, prev_region = None, None
                    continue
        def overlay(tid, params, at, duration, *, allow_short=False):
            spec = bundle.spec(tid)
            min_duration = (spec.get("timing") or {}).get("min_s") or 0
            if not allow_short and tid not in ("AN-01", "X-HI-01") and duration + 1e-6 < min_duration:
                notes.append({"moment": moment["id"], "rule": "C8", "what": tid + " omitted because its minimum duration does not fit"})
                return False
            params = deepcopy(params)
            if tid == "KEY-01":
                original = params.get("labels", [])
                params["labels"] = [row for row in original if not has_vietnamese(row.get("text", ""))]
                if len(params["labels"]) != len(original):
                    notes.append({"moment": moment["id"], "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                if not params["labels"]:
                    return False
            if tid == "NUM-01" and any(has_vietnamese(row.get("value", "")) for row in params.get("rows", [])):
                notes.append({"moment": moment["id"], "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                return False
            for target, field in text_fields(tid, params):
                if has_vietnamese(target[field]):
                    target[field] = ""
                    notes.append({"moment": moment["id"], "rule": "C8", "what": "Vietnamese on-screen text omitted"})
            if (tid == "X-ANN-01" and not str(params.get("text") or "").strip()) or (tid == "X-ANN-02" and not str(params.get("title") or "").strip()):
                notes.append({"moment": moment["id"], "rule": "C8", "what": "empty on-screen text omitted"})
                return False
            values = deepcopy(bundle.param_defaults(tid))
            values.update(params)
            if tid in ("X-ANN-01", "X-ANN-02"):
                # Measured strip fades (style label_strip); an explicit 0 marks a seam a strip continues across.
                if "pop_in_s" not in params:
                    values["pop_in_s"] = float(bundle.sv("label_strip", "pop_in_s", values.get("pop_in_s", 0.1)))
                if "fade_out_s" not in params:
                    values["fade_out_s"] = float(bundle.sv("label_strip", "fade_out_s", values.get("fade_out_s", 0.2)))
            shot["overlays"].append({"id": "o%d" % (len(shot["overlays"]) + 1),
                                     "technique": tid, "intent": spec["intents"][0],
                                     "slots": {}, "params": values, "start": {"t": at},
                                     "dur": round(duration, 6 if tid in ("X-ANN-01", "X-ANN-02", "KEY-01", "DOC-01", teaser.TEASER_TECHNIQUE) else 3), "locked": False, "source": "agent", "note": ""})
            return True

        if cutouts:
            for (region_name, word), box in zip(cutouts.items(), cutout_boxes):
                at = float(words[word]["s"])
                if round(end - at, 6) > 0:
                    overlay(teaser.TEASER_TECHNIQUE, {"at": region_name, "box": box}, at, end - at)

        placed_cards = []
        for cont_params, cont_at, cont_dur, subject, minimum_end in pending_intro_continuations.pop(i, []):
            if not borrowed_shot and overlay("X-ANN-01", cont_params, cont_at, cont_dur, allow_short=True):
                placed_cards.append((shot["overlays"][-1], subject, minimum_end))

        intro_cards = []
        raw_labels = []
        first_word = min(item["w0"] for item in all_shot_members)
        main_view = key == main and tid not in (*OFF_PAINTING_TECHNIQUES, *EXPLAINER_TECHNIQUES.values())
        for item in all_shot_members:
            later_moment = item["w0"] > first_word
            cue = max(start, float(words[item["w0"]]["s"])) if later_moment else start
            intents = list(item.get("say", []))
            for intent in intents:
                if tid in EXPLAINER_TECHNIQUES.values():
                    notes.append({"moment": item["id"], "rule": "C7", "what": "intent omitted: the time axis or tree fills the screen and carries its own names"})
                    continue
                if "intro" in intent:
                    if borrowed_shot:
                        if is_animation_shot:
                            notes.append({"moment": item["id"], "rule": "C4",
                                          "what": f"intro {intent['intro']} not drawn on animation shot"})
                        else:
                            caption_introduced.add(intent["intro"])
                            notes.append({"moment": item["id"], "rule": "C4",
                                          "what": f"intro {intent['intro']} not drawn: the picture's caption names it"})
                        continue
                    if intent["intro"] in caption_introduced and tid != "LAY-01":
                        continue
                    subject = cast.get(intent["intro"])
                    if not subject:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro omitted because its cast member is missing"})
                        continue
                    if subject.get('kind') == 'thing':
                        if not thing_repeated_later(subject, item['line'], timing):
                            notes.append({'moment': item['id'], 'rule': 'C4', 'what': 'intro %s omitted: thing is not named again in a later chapter' % intent['intro']})
                            continue
                        if not thing_shown(item.get('_original_show', show), subject, assets[main].get('regions', {})):
                            notes.append({'moment': item['id'], 'rule': 'C4', 'what': 'intro %s omitted: the whole thing is not shown' % intent['intro']})
                            continue
                        cameras = shot.get('params', {}).get('camera') or []
                        boxes = [region_point_box(assets[main].get('regions', {}).get(where.get('region'))) for where in subject.get('shown_by', []) if where.get('region')]
                        if cameras and not any(box and all(box_inside_frame(box, cam['cx'], cam['cy'], cam['zoom'])[0] for cam in cameras) for box in boxes):
                            notes.append({'moment': item['id'], 'rule': 'C4', 'what': 'intro %s omitted: the whole thing is outside the camera frame' % intent['intro']})
                            continue
                    if subject.get('kind') in ('place', 'work') and not borrowed_show(show, visual.get('wanted', []), main):
                        notes.append({'moment': item['id'], 'rule': 'C4', 'what': 'intro %s omitted: place or work is on the main painting' % intent['intro']})
                        continue
                    spoken_at = words[intent["word"]]["s"]
                    if spoken_at < start - 1e-6:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro omitted because its spoken word precedes the shot"})
                        continue
                    shown = subject.get("shown_by", [])
                    matches = show in shown or ("pair" in show and any(part in shown for part in show["pair"]))
                    if not matches and key == main and tid not in OFF_PAINTING_TECHNIQUES:
                        last = shot["params"]["camera"][-1]
                        for where in shown:
                            box = region_point_box(assets[main].get("regions", {}).get(where.get("region")))
                            if box and box_inside_frame(box, last["cx"], last["cy"], last["zoom"])[0]:
                                matches = True
                                break
                            # A person is shown when the view keeps their head whole (a tall figure is never wholly in view).
                            heads = (heads_of(where.get("region"), regions, asset, main_box)
                                     if subject.get("kind") == "person" and where.get("region") in regions else [])
                            if any(box_inside_frame(hb, last["cx"], last["cy"], last["zoom"], tol=1.0)[0] for hb in heads):
                                matches = True
                                break
                    eligible = subject.get("strip") and subject.get("kind") not in ("idea", "text")
                    if not eligible:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro %s omitted: cast member has no strip" % intent["intro"]})
                        continue
                    if not matches:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro %s omitted: subject is not shown in this shot" % intent["intro"]})
                        continue
                    if tid == "LAY-01":
                        continue
                    text, sub = subject["name"], safe_sub(subject, item["id"])
                    required = intro_minimum(text, sub)
                    sent_w0, _ = sentence_for_word(timing, intent["word"])
                    first_name = label_until is not None and intent["word"] < first_sentence_end
                    intro_cards.append((spoken_at, float(words[sent_w0]["s"]), required, text, sub, item["id"], subject, first_name))
                elif "point" in intent:
                    continue
                elif "read" in intent and main_view:
                    data = intent["read"]
                    if data["region"] not in main_regions_all:
                        notes.append({"moment": item["id"], "rule": "C7", "what": "reading omitted: region " + data["region"] + " is missing"})
                        continue
                    pending_readings.append((i, item["id"], max(start, float(words[item["w0"]]["s"])), data))
                elif "labels" in intent and key == main and tid not in OFF_PAINTING_TECHNIQUES:
                    for row in intent["labels"]:
                        wi = row.get("word")
                        timed = isinstance(wi, int) and 0 <= wi < len(words)
                        at = max(cue, float(words[wi]["s"])) if timed else cue
                        raw_labels.append((at, row, item["id"], timed))
                elif "number" in intent:
                    data = intent["number"]
                    rows = number_rows(data)
                    if any(len(r["text"]) > 16 or len(r["of"]) > 60 for r in rows):
                        notes.append({"moment": item["id"], "rule": "C7", "what": "number omitted: text exceeds the engine limit"})
                        continue
                    # Each compared row comes on the word that states it, never sooner than the marks of the row before have run out.
                    num_rows, row_at = [], 0.0
                    latest_row = max(0.0, end - cue - NUMBER_LAST_ROW_S)
                    for r in rows:
                        wi = r.get("word")
                        at = float(words[wi]["s"]) - cue if isinstance(wi, int) and 0 <= wi < len(words) else 0.0
                        at = max(0.0, at, row_at + NUMBER_ROW_GAP_S if num_rows else 0.0)
                        if not later_moment:
                            at = min(at, latest_row)
                        num_rows.append({"value": r["text"], "label": r["of"], "units": "", "count": 0, "at": round(at, 3)})
                        row_at = at
                    if later_moment and (end - cue + 1e-6 < bundle.spec("NUM-01")["timing"]["min_s"]
                                         or row_at > latest_row + 1e-6):
                        notes.append({"moment": item["id"], "rule": "C7", "what": "number omitted: minimum time does not fit after its cue"})
                        continue
                    if len(num_rows) >= 2:
                        notes.append({"moment": item["id"], "rule": "C7", "what": "number compares %d rows, each on its word" % len(num_rows)})
                    if key == main and tid not in OFF_PAINTING_TECHNIQUES:
                        main_regs_num = assets[main].get("regions", {})
                        num_reg = item.get("_original_show", item["show"]).get("region")
                        num_box = region_point_box(main_regs_num.get(num_reg)) if num_reg else None
                        cam_num = shot["params"].get("camera", [])
                        if not num_reg or not num_box or not cam_num:
                            notes.append({"moment": item["id"], "rule": "C7", "what": "number omitted: counted region is missing or not shown legibly"})
                            continue
                        res_num = [(tm.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear") for k in cam_num]
                        min_s = float(config.get("label_part_min_size", 0.06))
                        pose_mid = camera_at(res_num, 0.5 * (cue + end))
                        pose_end = camera_at(res_num, end)
                        in_mid, s_mid, left_a, right_a, _, _ = _number_room(num_box, pose_mid)
                        in_end, s_end, _, _, _, _ = _number_room(num_box, pose_end)
                        if (min(s_mid, s_end) < min_s - 1e-6
                                or not (in_mid or _number_fills_view(num_box, pose_mid, config))
                                or not (in_end or _number_fills_view(num_box, pose_end, config))):
                            notes.append({"moment": item["id"], "rule": "C7", "what": "number omitted: counted region %s cannot be shown legibly" % num_reg})
                            continue
                        align_num = "left" if left_a >= right_a else "right"
                        edge_num = not all(_number_has_room_outside(num_box, pose) for pose in (pose_mid, pose_end))
                        made_num = overlay("NUM-01", {"rows": num_rows,
                                                      "caption": "", "source": "", "align": align_num, "highlight_regions": [num_reg],
                                                      **({"frame_edge": True} if edge_num else {})}, cue, end - cue)
                        if made_num:
                            if edge_num:
                                notes.append({"moment": item["id"], "rule": "C7", "region": num_reg, "reason": "edge",
                                              "what": "number placed at the frame edge for counted region " + num_reg})
                            else:
                                notes.append({"moment": item["id"], "rule": "C7", "what": "number keeps counted region %s bright and sits outside it (%s)" % (num_reg, align_num)})
                    else:
                        overlay("NUM-01", {"rows": num_rows,
                                           "caption": "", "source": ""}, cue, end - cue)
                else:
                    notes.append({"moment": item["id"], "rule": "C7", "what": "intent omitted because this picture cannot show it"})

        intro_cards.sort(key=lambda row: row[0])
        card_end = max((o["start"]["t"] + o["dur"] for o in shot["overlays"] if o["technique"] == "X-ANN-01"), default=start)
        for j, (spoken, sentence, required, text, sub, mid, subject, first_name) in enumerate(intro_cards):
            earliest = max(start, sentence, card_end)
            if label_until is not None:
                earliest = max(earliest, label_until)
            at = max(spoken, earliest)
            last_card = j == len(intro_cards) - 1
            stop = end if last_card else min(end, max(intro_cards[j + 1][0], at + required))
            next_entry = entries[i + 1] if i + 1 < len(entries) else None
            same_next = (last_card and next_entry is not None and abs(end - next_entry["start"]) < 1e-6
                         and end < moment.get("_segment_end", timing["duration"]) - 1e-6)
            if same_next and ("pair" in next_entry["show"] or next_entry["show"].get("picture", main) != main):
                same_next = False
            if first_name and same_next:
                next_show = next_entry["show"]
                same_next = not any(k in next_show for k in ("pair", "map", *EXPLAINER_SHOWS)) and next_show.get("picture", main) == key
            elif same_next:
                same_next = _entry_shows_subject(next_entry, subject, main_regions_all, members)
            next_end = end
            if same_next:
                following = entries[i + 2]["start"] if i + 2 < len(entries) else timing["duration"]
                next_end = min(following, next_entry.get("_segment_end", following))
                next_names = intro_intents(next_entry)
                if first_name:
                    next_end = min(next_end, end + OPENING_STRIP_CONTINUATION_S)
                    if next_names:
                        next_end = min(next_end, words[next_names[0][0]]["s"])
                elif next_names:
                    next_end = min(next_end, max(words[next_names[0][0]]["s"], at + required))

            # A solo card may fill its own sentence as before. Once another card
            # has preceded it, keep the name's cue unless the reading time needs an earlier start.
            preferred = max(required, config["strip_main_s"]) if len(intro_cards) == 1 and j == 0 and card_end == start else required
            if first_name:
                if not last_card:
                    stop = min(stop, intro_cards[j + 1][0])
                if stop - earliest + 1e-6 < required and same_next:
                    stop = min(next_end, earliest + required)
                at = max(earliest, min(at, stop - required))
            elif stop - at + 1e-6 < preferred:
                if same_next and at < end and next_end - at + 1e-6 >= required and stop - at + 1e-6 < required:
                    at, stop = (earliest if len(intro_cards) == 1 and card_end == start else at), next_end
                elif stop - earliest + 1e-6 >= preferred:
                    at = earliest
                elif stop - at + 1e-6 < required and same_next and next_end - earliest + 1e-6 >= required:
                    at, stop = earliest, next_end
                elif stop - at + 1e-6 < required:
                    at = earliest
            if stop - at + 1e-6 < required or at >= end:
                notes.append({"moment": mid, "rule": "C4", "what": f"intro {subject['id']} omitted: reading minimum does not fit in this sentence or the next matching shot"})
                continue
            if at < spoken - 1e-6:
                notes.append({"moment": mid, "rule": "C4", "what": f"intro {subject['id']} started earlier in the sentence to fit its minimum time"})
            continuation = stop > end + 1e-6
            strip = {"text": text, "sub": sub, **({"fade_out_s": 0.0} if continuation else {})}
            if overlay("X-ANN-01", strip, at, min(stop, end) - at, allow_short=continuation):
                card = shot["overlays"][-1]
                card_end = card["start"]["t"] + card["dur"]
                placed_cards.append((card, subject, at + required))
                if continuation:
                    pending_intro_continuations.setdefault(i + 1, []).append(
                        ({"text": text, "sub": sub, "pop_in_s": 0.0}, end, stop - end, subject, at + required))
                    notes.append({"moment": mid, "rule": "C4", "what": f"intro {subject['id']} continued into next shot {next_entry['id']} to fit its minimum time"})

        read_regions = set()
        if main_view and pending_readings:
            camera = resolve_camera(shot["params"].get("camera", []))
            deferred = []
            for origin, mid, cue, data in sorted(pending_readings, key=lambda reading: reading[2]):
                region_name = data["region"]
                other_cards = [(card, minimum_end) for card, subject, minimum_end in placed_cards
                               if {"region": region_name} not in subject.get("shown_by", [])]
                # The card's minimum blocks the reading. Its optional tail can end at the reading cue.
                blockers = [(card["start"]["t"], min(card["start"]["t"] + card["dur"], minimum_end))
                            for card, minimum_end in other_cards]
                blockers.extend((ov["start"]["t"], ov["start"]["t"] + ov["dur"])
                                for ov in shot["overlays"] if ov["technique"] == "DOC-01")
                box = region_point_box(main_regions_all.get(region_name))
                span = next(((at, stop) for at, stop in _free_intervals(max(start, cue), end, blockers)
                             if stop - at + 1e-6 >= reading_minimum
                             and (origin == i or (box and camera and _box_visible_during(box, camera, at, stop, 1)))), None)
                if span is None:
                    deferred.append((origin, mid, cue, data))
                    continue
                at, stop = span
                overlay("DOC-01", {"lit": [{"ref": region_name, "box": "", "at": 0, "hold_s": 0}],
                                   "reading": data.get("translation", data["text"]),
                                   "original": data["text"] if data.get("translation") else "", "reading_at": 0}, at, stop - at)
                read_regions.add(region_name)
                for card, _ in other_cards:
                    card_start = card["start"]["t"]
                    if card_start < at < card_start + card["dur"]:
                        card["dur"] = round(at - card_start, 6)
                if origin != i:
                    notes.append({"moment": mid, "rule": "C7", "what": "reading moved to matching shot " + moment["id"] + " to fit its minimum time"})
                elif at > cue + 1e-6:
                    notes.append({"moment": mid, "rule": "C7", "what": "reading delayed until the name card reached its minimum time"})
            pending_readings = deferred

        if raw_labels:
            main_regs_lbl = assets[main].get("regions", {})
            labels = []
            seen_labels = set()
            label_moments = {}
            label_words = {}
            untimed_labels = False
            times = []

            for at, label, mid, timed in sorted(raw_labels, key=lambda row: row[0]):
                name, text = label["region"], label["text"]
                signature = name, text
                if signature in seen_labels:
                    continue
                if len(text) > 60 or len(labels) >= 12:
                    problem = "text or label count exceeds the engine limit"
                elif name not in main_regs_lbl:
                    problem = "region " + name + " is missing"
                elif label_exceeds_word_limit(text, label_max_words):
                    problem = f"longer than {label_max_words} words (label_too_long)"
                elif at >= end:
                    problem = "the word is after the cut"
                else:
                    seen_labels.add(signature)
                    label_moments[signature] = mid
                    label_words[signature] = label["word"] if timed else None
                    untimed_labels |= not timed
                    times.append(max(start, at))
                    labels.append({"text": text, "ref": name, "side": "auto", "style": "italic"})
                    continue
                notes.append({"moment": mid, "rule": "C7", "region": name, "what": "label omitted: " + problem})
            if labels:
                if untimed_labels:
                    notes.append({"moment": moment["id"], "rule": "C7", "what": "labels without word entries appear together at the start of their moment"})
                ov_start, ov_end = min(times), end
                last_label = labels[-1]
                signature = last_label["ref"], last_label["text"]
                closing_member = next((m for m in all_shot_members
                                       if m["id"] == label_moments[signature] and m["line"] in marked_close_lines), None)
                release_at_sentence = closing_member is not None
                if closing_member:
                    label_word = label_words[signature]
                    _, sentence_end = sentence_for_word(timing, label_word if label_word is not None else closing_member["w1"] - 1)
                    ov_end = min(end, float(words[sentence_end - 1]["e"]))
                    # The key can start transparent ahead of the first cue if the last
                    # sentence leaves less than the technique's minimum display span.
                    min_key = bundle.spec("KEY-01")["timing"]["min_s"]
                    ov_start = max(start, min(ov_start, ov_end - min_key))
                    if ov_end - ov_start < min_key - 1e-6:
                        ov_end = min(end, ov_start + min_key)
                for row, at in zip(labels, times):
                    row["at"] = round(at - ov_start, 6)
                label_reg_set = {row["ref"] for row in labels}
                l_boxes = [region_point_box(main_regs_lbl[rn]) for rn in label_reg_set if region_point_box(main_regs_lbl.get(rn))]
                ux0 = min((b[0] for b in l_boxes), default=0.0)
                uy0 = min((b[1] for b in l_boxes), default=0.0)
                ux1 = max((b[2] for b in l_boxes), default=0.0)
                uy1 = max((b[3] for b in l_boxes), default=0.0)
                avoid_candidates = []
                for m_item in all_shot_members:
                    m_show = m_item.get("show")
                    if isinstance(m_show, dict) and isinstance(m_show.get("region"), str):
                        avoid_candidates.append(m_show["region"])
                    ab_cast = cast.get(m_item.get("about"))
                    if ab_cast:
                        for w_item in ab_cast.get("shown_by") or []:
                            if isinstance(w_item, dict) and isinstance(w_item.get("region"), str):
                                avoid_candidates.append(w_item["region"])
                    for member_c in cast.values():
                        if member_c.get("kind") in ("person", "place", "work", "thing") and _find_cast_word(member_c, m_item) is not None:
                            for w_item in member_c.get("shown_by") or []:
                                if isinstance(w_item, dict) and isinstance(w_item.get("region"), str):
                                    avoid_candidates.append(w_item["region"])
                    for it_m in m_item.get("say", []):
                        for pt_m in it_m.get("point", []):
                            if isinstance(pt_m.get("region"), str):
                                avoid_candidates.append(pt_m["region"])
                        if isinstance(it_m.get("read"), dict) and isinstance(it_m["read"].get("region"), str):
                            avoid_candidates.append(it_m["read"]["region"])
                cam_for_key = shot["params"].get("camera", [])
                end_z_key = float(cam_for_key[-1]["zoom"]) if cam_for_key else 1.0
                span_u = max(1.0, ux1 - ux0, uy1 - uy0)
                pad_u = 0.20 * span_u
                for rn, r_obj in main_regs_lbl.items():
                    rb = region_point_box(r_obj)
                    if not (rb and rb[2] > ux0 and rb[0] < ux1 and rb[3] > uy0 and rb[1] < uy1):
                        continue
                    rw_px, rh_px = (rb[2] - rb[0]) * end_z_key, (rb[3] - rb[1]) * end_z_key
                    if rw_px >= 0.72 * 1920.0 or (rw_px >= 0.80 * 1920.0 and rh_px >= 0.80 * 1080.0):
                        continue
                    if (rb[2] - rb[0]) > 2.5 * span_u or (rb[3] - rb[1]) > 2.5 * span_u:
                        continue
                    covers_union = rb[0] <= ux0 + pad_u and rb[2] >= ux1 - pad_u and rb[1] <= uy0 + pad_u and rb[3] >= uy1 - pad_u
                    inside_union = rb[0] >= ux0 - pad_u and rb[2] <= ux1 + pad_u and rb[1] >= uy0 - pad_u and rb[3] <= uy1 + pad_u
                    if covers_union or inside_union:
                        avoid_candidates.append(rn)
                avoid_list = []
                for rn in avoid_candidates:
                    if rn in main_regs_lbl and rn not in label_reg_set and rn not in avoid_list:
                        avoid_list.append(rn)
                    if len(avoid_list) >= 24:
                        break
                from bti.engine.techniques.explain_over import key_label_layout, key_layout_inputs, key_strip_box
                strips = [(o["start"]["t"], o["start"]["t"] + o["dur"], key_strip_box(bundle, o))
                          for o in shot["overlays"] if o["technique"] in ("X-ANN-01", "X-ANN-02")]

                def label_layout(camera, rows=None, first=None, last=None, *, try_inside=True, edge=None, beside=None):
                    """Check the same label positions and strip clearance that the renderer uses."""
                    rows = labels if rows is None else rows
                    first = ov_start if first is None else first
                    last = ov_end if last is None else last
                    resolved = resolve_camera(camera)
                    boxes = [region_point_box(main_regs_lbl.get(row["ref"])) for row in rows]
                    outside = {i for i, (box, row) in enumerate(zip(boxes, rows))
                               if not _box_visible_during(box, resolved, first + row["at"], last, mark_visible_share)}
                    missing = set(outside)
                    far = set()
                    times = sorted({last, *(first + row["at"] for row in rows),
                                    *(t for lo, hi, _ in strips for t in (lo, hi) if first <= t < last),
                                    *(k[0] for k in resolved if first < k[0] < last)})
                    samples = sorted([*times, *((a + b) / 2 for a, b in zip(times, times[1:]))])
                    layouts = {}
                    for t in samples:
                        pose = camera_at(resolved, t)
                        if pose not in layouts:
                            layouts[pose] = key_layout_inputs(rows, assets[main], pose, bundle,
                                                              last - first, avoid_list, project_dir)
                        positions, far_side = key_label_layout(
                            *layouts[pose][:-1], t - first + 1e-6, min_share=mark_visible_share, try_inside=try_inside,
                            obstacles=[box for lo, hi, box in strips if lo <= t < hi],
                            edge_style=bundle.style.get("frame_edge") if edge is not None else None, edge=edge, beside=beside)
                        missing.update(i for i, row in enumerate(rows)
                                       if row["at"] <= t - first + 1e-6 and i not in positions)
                        far.update(far_side)
                    return missing, outside, far

                key_defaults = bundle.param_defaults("KEY-01")
                key_fade = float(key_defaults["fade_s"])
                key_leave = float(key_defaults["leave_s"])
                key_min = bundle.spec("KEY-01")["timing"]["min_s"]

                def staged_labels(camera):
                    """Labels spoken over a long view (often moments joined by C1/C3) that do not all fit at once are shown as
                    consecutive keys: each key holds two or more labels, ends when the next key's first label is spoken, and
                    leaves its last label its reading time. The fewest keys that fit, or None when no such split exists."""
                    count = len(labels)
                    if count < 4:
                        return None
                    at_abs = [ov_start + row["at"] for row in labels]
                    fits = {}

                    def fit(lo, hi):
                        if (lo, hi) not in fits:
                            stop = ov_end if hi == count else at_abs[hi]
                            rendered_stop = stop if hi == count else min(stop + key_leave, ov_end)
                            rows = [dict(row, at=round(at_abs[k] - at_abs[lo], 6)) for k, row in enumerate(labels[lo:hi], lo)]
                            fits[lo, hi] = None
                            if rendered_stop - at_abs[lo] + 1e-6 < key_min:
                                return None
                            if hi == count or rendered_stop - key_leave - at_abs[hi - 1] - key_fade + 1e-6 >= min_read_seconds(labels[hi - 1]["text"]):
                                missing_s, _, far_s = label_layout(camera, rows, at_abs[lo], rendered_stop)
                                if not missing_s:
                                    fits[lo, hi] = (rows, at_abs[lo], stop, far_s)
                        return fits[lo, hi]

                    best = {0: []}
                    for hi in range(2, count + 1):
                        options = [best[lo] + [(lo, hi)] for lo in range(0, hi - 1)
                                   if lo in best and fit(lo, hi) is not None]
                        if options:
                            best[hi] = min(options, key=len)
                    parts = best.get(count)
                    if not parts or len(parts) < 2:
                        return None
                    return [fit(lo, hi) for lo, hi in parts]

                stages = None
                edge_labels = set()
                while labels:
                    edge_labels.clear()
                    missing, outside, far_labels = label_layout(cam_for_key, try_inside=False)
                    if missing and not continues_view and prior_thing_view is None and not (close_pose and moment["line"] in closing_line_ids):
                        boxes = [region_point_box(main_regs_lbl[row["ref"]]) for row in labels]
                        boxes.extend(box for box, _, _, _ in point_windows)
                        chosen = None
                        for candidate in held_mark_views([box for box in boxes if box], cam_for_key):
                            pose = (candidate["cx"], candidate["cy"], candidate["zoom"])
                            if (not detail.labels_fit(label_boxes, pose, pbox_edge, label_margin)
                                    or extra_heads(pose) > label_head_limit
                                    or cuts_in_pose(pose, asset, head_regions, pbox_edge, required=required_heads)
                                    or (asset.get("heads") is not None and not fits_focus(pose))):
                                continue
                            remaining, offscreen, far = label_layout([candidate], try_inside=False)
                            if len(remaining) < len(missing):
                                chosen = candidate
                                missing, outside, far_labels = remaining, offscreen, far
                            if not missing:
                                break
                        if chosen:
                            cam_for_key = shot["params"]["camera"] = [chosen]
                            prev = (chosen["cx"], chosen["cy"], chosen["zoom"])
                            notes.append({"moment": moment["id"], "rule": "C7", "what": "held a frame with room for the requested labels"})
                    if missing:
                        missing, outside, far_labels = label_layout(cam_for_key)
                    if not missing:
                        break
                    if not outside:
                        # Keep consecutive keys when they give each label room beside its part.
                        stages = staged_labels(cam_for_key)
                        if stages:
                            notes.append({"moment": moment["id"], "rule": "C7",
                                          "what": "labels shown in %d consecutive keys so each has room" % len(stages)})
                            break
                        missing, outside, far_labels = label_layout(cam_for_key, edge=edge_labels)
                        if not missing:
                            break
                    # Remove invisible parts first; their geometry may have crowded the others.
                    missing = outside or {min(missing)}
                    for i in sorted(missing):
                        reason = "outside_frame" if i in outside else "no_space"
                        notes.append({"moment": label_moments[labels[i]["ref"], labels[i]["text"]], "rule": "C7", "region": labels[i]["ref"], "reason": reason,
                                      "what": "label %s omitted: %s" % (labels[i]["text"], "part outside frame" if reason == "outside_frame" else "no space inside frame")})
                    labels = [row for i, row in enumerate(labels) if i not in missing]
                if labels:
                    for idx in sorted(edge_labels):
                        ref, text = labels[idx]["ref"], labels[idx]["text"]
                        notes.append({"moment": label_moments[ref, text], "rule": "C7", "region": ref,
                                      "reason": "edge", "what": "label %s placed at the frame edge" % text})
                    if not stages:
                        stages = [(labels, ov_start, ov_end, far_labels)]
                    key_dim_floor = float(bundle.sv("spotlight", "surround_floor_benchmark_final", 0.2))
                    for n_stage, (stage_rows, stage_start, stage_end, stage_far) in enumerate(stages):
                        # A key followed by another fades out over leave_s from the moment the next one starts, so its last
                        # label keeps its reading time and the two cross over instead of stacking to the end of the shot.
                        follows = n_stage + 1 < len(stages)
                        if follows:
                            stage_end = min(stage_end + key_leave, ov_end)
                        for idx in sorted(stage_far):
                            notes.append({"moment": moment["id"], "rule": "C7", "region": stage_rows[idx]["ref"], "reason": "far_side", "what": "label %s placed on far side because the near side and vertical sides had no safe space" % stage_rows[idx]["text"]})
                        beside = set()
                        label_layout(cam_for_key, stage_rows, stage_start, stage_end, beside=beside)
                        for idx in sorted(beside):
                            notes.append({"moment": moment["id"], "rule": "C7", "region": stage_rows[idx]["ref"],
                                          "what": "label placed beside its part without a long leader"})
                        overlay("KEY-01", {
                            "labels": stage_rows,
                            "leader": "hairline",
                            "inside_fallback": True,
                            "spoken_timing": True,
                            "highlight_parts": True,
                            "avoid_regions": avoid_list,
                            "dim_picture_to": key_dim_floor,
                            **({"spoken_leave": True} if follows or release_at_sentence else {}),
                        }, stage_start, stage_end - stage_start, allow_short=True)

        # C6: classify pointer intents, sequence across moments or mixed/overlapping devices,
        # and end dims/rings before any other named visible thing is spoken.
        text_blockers = sorted(
            (float(o["start"]["t"]), float(o["start"]["t"]) + float(o["dur"]))
            for o in shot["overlays"] if o["technique"] in ("KEY-01", "NUM-01", "DOC-01")
        )
        main_regs = assets[main].get("regions", {})
        keys = shot["params"].get("camera", []) if key == main and tid not in OFF_PAINTING_TECHNIQUES else []
        resolved = resolve_camera(keys)
        pending_counts = {}
        valid_groups = []
        group_seq = 0
        for item in all_shot_members:
            target = item.get("_detail_context")
            if target and resolved:
                cue = next((point["word"] for intent in item.get("say", []) for point in intent.get("point", [])
                            if point["region"] == target), None)
                if cue is not None:
                    at = max(start, min(float(words[cue]["s"]), end - POINTER_SLOT_MIN_S))
                    duration = min(end - at, config["pointer_max_s"])
                    box = region_point_box(main_regs.get(target))
                    if duration >= POINTER_SLOT_MIN_S - 1e-6 and box and _box_visible_during(box, resolved, at, at + duration, 1):
                        zoom = camera_at(resolved, at)[2]
                        radius = max(config["ring_min_frame_width"] * W / zoom,
                                     config["pointer_ring_margin"] * math.hypot(box[2] - box[0], box[3] - box[1]) / 2)
                        defaults = bundle.param_defaults("AN-01")
                        draw, fade, hold = ring_times(duration, defaults["draw_s"], defaults["fade_s"], keep_min=True)
                        overlay("AN-01", {"at": target, "radius": radius, "draw_s": draw, "fade_s": fade, "hold_s": hold},
                                at, duration)
            for intent in item.get("say", []):
                points = [point for point in intent.get("point", []) if point["region"] != target]
                if not points:
                    continue
                group_seq += 1
                group_items = []
                group_failed = False
                local_counts = dict(pending_counts)
                for point in points:
                    name = point["region"]
                    if name in read_regions:
                        notes.append({"moment": item["id"], "rule": "C6", "what": "point " + name + " omitted: reading box identifies the region", "region": name, "reason": "read"})
                        group_failed = True
                        continue
                    if not resolved:
                        notes.append({"moment": item["id"], "rule": "C6", "what": "point " + name + " omitted: outside main painting frame", "region": name, "reason": "outside"})
                        group_failed = True
                        continue
                    word_s = float(words[point["word"]]["s"])
                    pose = camera_at(resolved, word_s)
                    box = region_point_box(main_regs.get(name, {}))
                    on_person = _mark_is_person(name, list(cast.values()), main_regs)
                    form, size = classify(box, pose, on_person, config)
                    if form in ("outside", "person", "fills"):
                        notes.append({"moment": item["id"], "rule": "C6", "what": "point " + name + " omitted: " + form, "region": name, "reason": form, "size": size})
                        group_failed = True
                        continue
                    if ring_counts.get(name, 0) + local_counts.get(name, 0) >= config["ring_region_max"]:
                        notes.append({"moment": item["id"], "rule": "C6", "what": "point " + name + " omitted: region already pointed to twice", "region": name, "reason": "repeat"})
                        group_failed = True
                        continue
                    local_counts[name] = local_counts.get(name, 0) + 1
                    _, sent_end_idx = sentence_for_word(timing, point["word"])
                    cx = (box[0] + box[2]) / 2.0
                    cy = (box[1] + box[3]) / 2.0
                    rx = (box[2] - box[0]) / 2.0
                    ry = (box[3] - box[1]) / 2.0
                    item_info = {
                        "moment_id": item["id"], "group_id": group_seq, "region": name,
                        "cue_floor": float(words[item["w0"]]["s"]) if item["w0"] > first_word else start,
                        "word_s": word_s, "sent_end": float(words[sent_end_idx - 1]["e"]),
                        "box": box, "center": (cx, cy), "form": form,
                    }
                    if form == "ring":
                        item_info["radius"] = max(5.0, config["ring_min_frame_width"] * 1920.0 / pose[2], config["pointer_ring_margin"] * math.hypot(rx, ry))
                    else:
                        item_info["dim_rx"] = max(5.0, rx * config["pointer_dim_margin"])
                        item_info["dim_ry"] = max(5.0, ry * config["pointer_dim_margin"])
                        item_info["shape"] = "rect" if max(rx, ry) > config["pointer_dim_aspect"] * min(rx, ry) else "ellipse"
                    group_items.append(item_info)
                if group_failed:
                    for p in group_items:
                        notes.append({"moment": item["id"], "rule": "C6", "what": "point " + p["region"] + " omitted: another group member could not be drawn", "region": p["region"], "reason": "group"})
                elif group_items:
                    pending_counts = local_counts
                    valid_groups.append(group_items)

        steps = []
        for g_items in valid_groups:
            ordered = sorted(g_items, key=lambda p: p["word_s"])
            for position, point in enumerate(ordered):
                point["list_short"] = len(ordered) > 1 and position < len(ordered) - 1
            can_share = len(g_items) > 1 and all(p["form"] == "ring" for p in g_items)
            if can_share:
                for ia, pa in enumerate(g_items):
                    for ib, pb in enumerate(g_items):
                        if ia != ib and ring_hits_box(pa["center"], pa["radius"], pb["box"]) and not box_inside_box(pb["box"], pa["box"]):
                            can_share = False
                            break
                    if not can_share:
                        break
            if can_share:
                steps.append(sorted(g_items, key=lambda p: p["word_s"]))
            else:
                for p in g_items:
                    steps.append([p])
        steps.sort(key=lambda st: min(p["word_s"] for p in st))

        def next_ring_name(point, limit):
            for region_name, when, _ in named_events:
                if region_name == point["region"] or not point["word_s"] + 1e-6 < when < limit - 1e-6:
                    continue
                box = region_point_box(main_regs.get(region_name))
                if box and resolved and box_inside_frame(box, *camera_at(resolved, when), tol=0)[0]:
                    return when, region_name
            return limit, None

        min_s = POINTER_SLOT_MIN_S
        max_s = config["pointer_max_s"]
        seq_min_s = 0.5
        cursor = start
        for idx, step in enumerate(steps):
            w0 = min(p["word_s"] for p in step)
            w_last = max(p["word_s"] for p in step)
            sent_end = max(p["sent_end"] for p in step)
            cue_floor = max(p["cue_floor"] for p in step)
            lower = max(cursor, start, cue_floor, w0 - pointer_early_s)
            req_min = seq_min_s if len(step) == 1 and step[0]["list_short"] else min_s
            if resolved and any(visible_mark_box(screen_box(p["box"], *camera_at(resolved, lower)),
                                                 1 if p["form"] == "ring" else mark_visible_share) is None
                                for p in step):
                lower = max(cursor, start, cue_floor, w0)
            if len(step) > 1:
                upper = min(end, max(min(sent_end, w0 + max_s), w_last + list_member_s))
            else:
                upper = min(end, max(sent_end, lower + req_min), w0 + max_s)
            if idx + 1 < len(steps):
                next_w0 = min(p["word_s"] for p in steps[idx + 1])
                upper = min(upper, max(next_w0, lower + req_min))
            truncated_for = None
            own_regions = {p["region"] for p in step}
            own_moments = {p["moment_id"] for p in step}
            for ev_reg, ev_t, ev_mom in named_events:
                if ev_reg in own_regions or ev_reg not in main_regs or ev_t <= w0 + 1e-6 or ev_t >= upper - 1e-6:
                    continue
                ev_box = region_point_box(main_regs[ev_reg])
                if not ev_box or not resolved:
                    continue
                if ev_mom in own_moments and any(box_inside_box(p["box"], ev_box) for p in step):
                    continue
                if not box_inside_frame(ev_box, *camera_at(resolved, ev_t), tol=0)[0]:
                    continue
                conflict = False
                for p in step:
                    if p["form"] == "dim":
                        if not dim_contains_box(p["center"], p["dim_rx"], p["dim_ry"], p["shape"], ev_box):
                            conflict = True
                            break
                    elif ring_hits_box(p["center"], p["radius"], ev_box) and not box_inside_box(ev_box, p["box"]):
                        conflict = True
                        break
                if conflict:
                    upper = min(upper, max(ev_t, lower + req_min))
                    truncated_for = ev_reg
            ring_stop, ring_other = (next_ring_name(step[0], upper)
                                     if len(step) == 1 and step[0]["form"] == "ring" else (upper, None))
            if ring_other:
                upper = ring_stop
                req_min = min(req_min, 0.2)
            latest_start = max(cursor, w0 + pointer_word_slack)
            if upper - lower < req_min - 1e-9 or lower > latest_start + 1e-9 or (len(step) > 1 and upper < w_last + 0.1 - 1e-9):
                for p in step:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: hold does not fit", "region": p["region"], "reason": "hold"})
                continue
            free = _free_intervals(lower, upper, text_blockers)
            chosen_span = None
            for fl, fu in free:
                if fl > latest_start + 1e-9:
                    continue
                if fu - fl < req_min - 1e-9:
                    continue
                if len(step) > 1 and fu < w_last + 0.1 - 1e-9:
                    continue
                chosen_span = (fl, fu)
                break
            if chosen_span is None:
                for p in step:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: device overlap", "region": p["region"], "reason": "device_overlap"})
                continue
            fl, fu = chosen_span
            if fu - max(fl, w0) >= req_min - 1e-9:
                step_start = max(fl, w0)
            else:
                step_start = max(fl, fu - req_min)
            if step_start > latest_start + 1e-9:
                step_start = latest_start
            if fu - step_start < req_min - 1e-9:
                for p in step:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: timing does not fit", "region": p["region"], "reason": "timing"})
                continue
            prev_at = None
            base_floor = float(bundle.sv("spotlight", "surround_floor_benchmark_final", 0.2))
            for p in step:
                at = round(step_start if p["word_s"] == w0 else max(step_start, p["word_s"]), 6)
                if len(step) > 1 and p["form"] == "ring" and fu - at < min_s + 0.2 - 1e-9:
                    min_allowed = step_start if prev_at is None else max(step_start, prev_at + 0.05)
                    shifted = max(min_allowed, p["word_s"] - pointer_early_s, fu - (min_s + 0.5))
                    if shifted < at - 1e-6:
                        at = round(shifted, 6)
                        notes.append({"moment": p["moment_id"], "rule": "C6", "what": "ring %s started %.2fs early so it holds %.1fs" % (p["region"], p["word_s"] - at, min_s)})
                at = max(at, p["word_s"] - pointer_early_s)
                prev_at = at
                mark_end, next_name = (next_ring_name(p, fu) if p["form"] == "ring" else (fu, None))
                next_name = next_name or ring_other
                dur = round(mark_end - at, 6)
                if next_name and 0 < dur:
                    dur = math.floor((dur + 1e-9) * 1000) / 1000
                if dur <= 0 or (not next_name and p is step[-1] and not p["list_short"] and dur < POINTER_SLOT_MIN_S - 1e-9):
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: hold does not fit", "region": p["region"], "reason": "hold"})
                    continue
                minimum = 1 if p["form"] == "ring" else mark_visible_share
                if not _box_visible_during(p["box"], resolved, at, at + dur, minimum):
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: outside during its hold", "region": p["region"], "reason": "outside"})
                    continue
                under_strip = False
                for strip in shot["overlays"]:
                    if strip["technique"] not in ("X-ANN-01", "X-ANN-02"):
                        continue
                    lo = max(at, float(strip["start"]["t"]))
                    hi = min(mark_end, float(strip["start"]["t"]) + float(strip["dur"]))
                    if hi <= lo:
                        continue
                    top = float(strip["params"]["strip_y_top_pct"]) * 10.8 - 12
                    bottom = float(strip["params"]["strip_y_bottom_pct"]) * 10.8 + 12
                    times = sorted({lo, hi, *(k[0] for k in resolved if lo < k[0] < hi)})
                    for ta, tb in zip(times, times[1:]):
                        _, cy0, z0 = camera_at(resolved, ta)
                        _, cy1, z1 = camera_at(resolved, tb)
                        top_min, _ = _screen_y_extrema(p["box"][1], cy0, z0, cy1, z1)
                        _, bottom_max = _screen_y_extrema(p["box"][3], cy0, z0, cy1, z1)
                        if bottom_max >= top and top_min <= bottom:
                            under_strip = True
                            break
                    if under_strip:
                        break
                if under_strip:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: under strip", "region": p["region"], "reason": "under_strip"})
                    continue
                peak_zoom = max(camera_at(resolved, at)[2], camera_at(resolved, mark_end)[2],
                                *(k[3] for k in resolved if at < k[0] < mark_end))
                max_ry = H / 2 * mark_height_cap / peak_zoom
                ring_too_large = p["form"] == "ring" and p["radius"] > max_ry
                spotlight_fills_frame = p["form"] == "dim" and mark_band(
                    (0, 0, (p["box"][2] - p["box"][0]) * peak_zoom,
                     (p["box"][3] - p["box"][1]) * peak_zoom), config) == "fills"
                if ring_too_large or spotlight_fills_frame:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: fills",
                                  "region": p["region"], "reason": "fills"})
                    continue
                if p["form"] == "ring":
                    defaults = bundle.param_defaults("AN-01")
                    draw, fade, hold = ring_times(dur, float(defaults["draw_s"]), float(defaults["fade_s"]), keep_min=len(step) > 1 or not p["list_short"])
                    made = overlay("AN-01", {"at": p["region"], "radius": p["radius"], "draw_s": draw, "fade_s": fade, "hold_s": hold}, at, dur)
                else:
                    rin = dim_ramp(dur, short=p["list_short"])
                    rout = rin
                    # A spotlight can indicate the centre of a long detail.
                    # Rings must keep their radius so they still enclose the box.
                    made = overlay("X-HI-01", {"at": p["region"], "rx": p["dim_rx"], "ry": min(p["dim_ry"], max_ry), "shape": p["shape"],
                                               "surround_floor": base_floor,
                                               **({"clip_region": True} if not _box_visible_during(
                                                   p["box"], resolved, at, at + dur, 1) else {}),
                                               "ramp_in_s": rin, "ramp_out_s": rout, "hold_s": None}, at, dur)
                if made:
                    shown = hold if p["form"] == "ring" else dur - rin - rout
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "pointer %s shown %.2fs; started %.2fs before word, ended %.2fs" % (p["region"], shown, p["word_s"] - at, fu)})
                    if next_name or truncated_for:
                        notes.append({"moment": p["moment_id"], "rule": "C6", "what": "pointer %s ended at %.2fs near named %s" % (p["region"], mark_end, next_name or truncated_for)})
                    ring_counts[p["region"]] = ring_counts.get(p["region"], 0) + 1
                    if len(steps) > 1:
                        notes.append({"moment": p["moment_id"], "rule": "C6", "what": "pointer " + p["region"] + " sequenced (%.2fs-%.2fs)" % (at, fu)})
            if len(step) > 1 and fu > sent_end + 1e-6:
                notes.append({"moment": step[-1]["moment_id"], "rule": "C6", "what": "list pointer group held past sentence to %.2fs so the last ring holds %.1fs" % (fu, POINTER_SHOWN_MIN_S)})
            cursor = max(cursor, fu)
        if borrowed_shot and not is_animation_shot:
            strips = []
            title, by = picture_caption(key, caption_records, captions)
            record = caption_records.get(key, {})
            if is_stock_broll_clip:
                title, by = "", ""
                for item in all_shot_members:
                    subject = cast.get(item.get("about"), {})
                    if subject.get("kind") != "place":
                        continue
                    orig = original_shows.get(item["id"])
                    want = wanted.get(orig.get("want"), {}) if isinstance(orig, dict) else {}
                    if not (subject["id"] in record.get("shows", [])
                            or {"picture": key} in subject.get("shown_by", [])
                            or (want.get("subject") == subject["id"] and want.get("picture") == key)):
                        continue
                    place_name = str(subject.get("name") or "").strip()
                    if not (place_name and not has_vietnamese(place_name) and caption_value_valid(place_name, key)):
                        continue
                    title = place_name
                    candidate = safe_sub(subject, item["id"])
                    if candidate and not has_vietnamese(candidate) and caption_value_valid({"title": title, "by": candidate}, key):
                        by = candidate
                    notes.append({"moment": item["id"], "rule": "C5",
                                  "what": "stock place clip caption normalized to cast place name"})
                    break
                if not title:
                    notes.append({"moment": moment["id"], "rule": "C5",
                                  "what": "generic stock B-roll clip; caption overlay omitted"})
            elif title and not by:
                for item in all_shot_members:
                    subject = cast.get(item.get("about"), {})
                    if subject.get("kind") not in ("person", "place"):
                        continue
                    want = wanted.get(original_shows[item["id"]].get("want"), {})
                    if not (subject["id"] in record.get("shows", [])
                            or {"picture": key} in subject.get("shown_by", [])
                            or (want.get("subject") == subject["id"] and want.get("picture") == key)):
                        continue
                    candidate = safe_sub(subject, item["id"])
                    if candidate and not has_vietnamese(candidate) and caption_value_valid({"title": title, "by": candidate}, key):
                        by = candidate
                        notes.append({"moment": item["id"], "rule": "C5", "what": "caption second line taken from the cast"})
                        break
            if title:
                caption_params = {"title": title, "artist_year": by, "pop_in_s": 0.0, "fade_out_s": 0.0}
                if not by:
                    caption_params["strip_y_top_pct"] = 82.0
                if plain_picture_caption(key) or (is_stock_broll_clip and caption_style.get("look") == "plain"):
                    caption_params.update(plain_caption_params(caption_style))
                if overlay("X-ANN-02", caption_params, start, end - start, allow_short=True):
                    strips.append(shot["overlays"][-1])
            elif not is_stock_broll_clip:
                notes.append({"moment": moment["id"], "rule": "C5", "what": "picture has no caption"})
            if tid == "X-LAY-01":
                _fit_picture_above_strips(params, asset, strips, bundle, part_box)
        elif borrowed_shot and is_animation_shot:
            notes.append({"moment": moment["id"], "rule": "C5",
                          "what": "animation carries its own title; caption overlay omitted"})
        # Composed strips are painted last, above any dimming overlay.
        shot["overlays"].sort(key=lambda o: o["technique"] in ("X-ANN-01", "X-ANN-02"))
        if view_trace is not None:
            view_trace[shot["id"]] = [item["id"] for item in all_shot_members]
        shots.append(shot)
    for _, mid, _, data in pending_readings:
        notes.append({"moment": mid, "rule": "C7", "region": data["region"], "reason": "reading_minimum",
                      "what": "reading omitted: minimum time does not fit after its cue and competing name cards in this shot or any later matching shot"})
    for chapter, placed in zip(normalized["chapters"], placement["chapters"]):
        for role, tid in (("title", "X-CARD-02"), ("card", "X-CARD-01")):
            span = placed.get(role)
            if not span:
                continue
            entry = registry.RENDERERS.get(tid)
            ctx = {"title": chapter["name"], "asset": {"key": main, "w": assets[main].get("width"), "h": assets[main].get("height"), "regions": assets[main].get("regions", {})}}
            params = deepcopy(entry[0].default_params(tid, bundle.spec(tid), ctx, bundle) if entry else bundle.param_defaults(tid))
            slots = {"background": {"asset": main}} if role == "title" else {}
            if role == "title":
                params.update(title=str((current or {}).get("title") or assets[main].get("title") or ""),
                              artist=str(assets[main].get("artist") or ""), year=str(assets[main].get("year") or ""))
            shots.append({"id": "program_%s_%s" % (chapter["id"], role), "start": {"t": span["start"]},
                          "technique": tid, "slots": slots, "params": params, "intent": "structure", "transition_in": None,
                          "overlays": [], "locked": False, "source": "agent", "note": "chapter " + role})
    shots.sort(key=lambda s: tm.resolve(s["start"]))
    for i, shot in enumerate(shots[:-1]):
        bound = tm.resolve(shots[i + 1]["start"])
        kept = []
        for ov in shot.get("overlays", []):
            at = tm.resolve(ov["start"])
            if at >= bound:
                notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "overlay removed at chapter boundary"})
            else:
                clipped = ov["dur"] > bound - at + 1e-6
                ov["dur"] = min(ov["dur"], max(0.0, bound - at))
                if ov["technique"] == "AN-01":
                    op = ov.setdefault("params", {})
                    if clipped and ov["dur"] - float(op.get("draw_s", 0)) - float(op.get("fade_s", 0)) < POINTER_SHOWN_MIN_S - 1e-6:
                        notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "AN-01 removed at chapter boundary because it no longer fits"})
                        continue
                    if clipped:
                        op["draw_s"], op["fade_s"], op["hold_s"] = ring_times(ov["dur"], float(op.get("draw_s", 0.5)), float(op.get("fade_s", 0.4)), keep_min=ov["dur"] >= POINTER_SLOT_MIN_S)
                elif ov["technique"] == "X-HI-01":
                    op = ov.setdefault("params", {})
                    if clipped and ov["dur"] - float(op.get("ramp_in_s", 0)) - float(op.get("ramp_out_s", 0)) < POINTER_SHOWN_MIN_S - 1e-6:
                        notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "X-HI-01 removed at chapter boundary because it no longer fits"})
                        continue
                    op["ramp_in_s"] = clamp_dim_ramp(op.get("ramp_in_s", 0.5), ov["dur"])
                    op["ramp_out_s"] = clamp_dim_ramp(op.get("ramp_out_s", 0.5), ov["dur"])
                required = ((bundle.spec(ov["technique"]) or {}).get("timing") or {}).get("min_s") or 0
                eff_dur = _xann01_chain_dur(shots, i, ov, tm) if ov["technique"] == "X-ANN-01" else ov["dur"]
                if ov["technique"] not in ("AN-01", "X-HI-01", "X-ANN-02") and eff_dur + 1e-6 < required:
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": ov["technique"] + " removed at chapter boundary because it no longer fits"})
                else:
                    kept.append(ov)
        shot["overlays"] = kept
    if opening:
        shot = zones.opening_shot(main, assets[main], {"w": 1920, "h": 1080},
                                  identity.read(bundle.style).fit_pct, bundle.param_defaults("CAM-01"))
        shots.insert(0, shot)
    if isinstance(current, dict):
        old = current.get("shots") or []
        timing_lines = {b.get("id") for b in (timing.get("beats") or []) if isinstance(b, dict) and isinstance(b.get("id"), str)}
        spans = []
        for index, previous in enumerate(old):
            if previous.get("locked"):
                if timing_lines and isinstance(previous.get("beat"), str) and previous["beat"] and previous["beat"] not in timing_lines:
                    notes.append({"moment": previous.get("moment", "program"), "rule": "C8", "what": "locked shot from an old narration line was not kept"})
                    continue
                try:
                    left = float(tm.resolve(previous["start"]))
                except (AnchorError, KeyError, TypeError, ValueError):
                    notes.append({"moment": previous.get("moment", "program"), "rule": "C8", "what": "locked shot with an anchor outside the current timing was not kept"})
                    continue
                if left < 0 or left >= float(timing["duration"]):
                    notes.append({"moment": previous.get("moment", "program"), "rule": "C8", "what": "locked shot with an anchor outside the current timing was not kept"})
                    continue
                try:
                    right = float(tm.resolve(old[index + 1]["start"]) if index + 1 < len(old) else tm.resolve(current.get("end", {"t": timing["duration"]})))
                except (AnchorError, KeyError, TypeError, ValueError):
                    right = float(timing["duration"])
                right = max(left, min(float(timing["duration"]), right))
                spoken = " ".join(word["w"] for word in words if left <= word["s"] < right)
                if any(reproductions.blocked(slot.get("asset"), pool, spoken)
                       for slot in (previous.get("slots") or {}).values()
                       if isinstance(slot, dict) and slot.get("asset") not in (None, main)):
                    notes.append({"moment": previous.get("moment", "program"), "rule": "C1",
                                  "what": "replaced a locked cutaway showing a reproduction of the main painting"})
                    continue
                kept_shot = deepcopy(previous)
                kept_overlays = []
                for ov in kept_shot.get("overlays") or []:
                    if not isinstance(ov, dict):
                        continue
                    try:
                        tm.resolve(ov["start"])
                    except (AnchorError, KeyError, TypeError, ValueError):
                        notes.append({"moment": kept_shot.get("moment", "program"), "rule": "C8", "what": "overlay with a stale timing anchor on locked shot was omitted"})
                        continue
                    kept_overlays.append(ov)
                kept_shot["overlays"] = kept_overlays
                spans.append((left, right, kept_shot))
        kept = []
        for shot in shots:
            at = tm.resolve(shot["start"])
            occupied = next(((a, b) for a, b, _ in spans if a <= at < b), None)
            if occupied:
                notes.append({"moment": shot.get("moment", "opening"), "rule": "C8", "what": "covered by an owner-locked shot"})
            else:
                kept.append(shot)
        locked_ids = {s.get("id") for _, _, s in spans}
        for shot in kept:
            if shot.get("id") in locked_ids:
                shot["id"] += "_new"
                notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "assigned a new id because the old id belongs to a locked shot"})
        shots = sorted(kept + [s for _, _, s in spans], key=lambda s: tm.resolve(s["start"]))
        i = 1
        while i < len(shots):
            left, right = shots[i - 1], shots[i]
            if (right.get("locked") and not left.get("locked") and i > 1
                    and tm.resolve(right["start"]) - tm.resolve(left["start"]) < config["shot_min_s"]):
                notes.append({"moment": left.get("moment", "program"), "rule": "C8", "what": "joined into previous view before a locked shot"})
                del shots[i - 1]
                i -= 1
            else:
                i += 1
        for left, right in zip(shots, shots[1:]):
            if left.get("locked"):
                continue
            boundary = tm.resolve(right["start"])
            kept_overlays = []
            for ov in left.get("overlays", []):
                at = tm.resolve(ov["start"])
                remaining = max(0.0, boundary - at)
                if ov.get("dur", 0) > remaining:
                    required = ((bundle.spec(ov["technique"]) or {}).get("timing") or {}).get("min_s") or 0
                    notes.append({"moment": left.get("moment", "program"), "rule": "C8", "what": "overlay shortened or omitted at a locked boundary"})
                    op = ov.get("params", {})
                    fades = (float(op.get("draw_s", 0)) + float(op.get("fade_s", 0)) if ov["technique"] == "AN-01" else float(op.get("ramp_in_s", 0)) + float(op.get("ramp_out_s", 0)))
                    if (remaining <= 0 or (ov["technique"] != "X-ANN-02" and remaining + 1e-6 < required)
                            or (ov["technique"] in ("AN-01", "X-HI-01") and remaining - fades < POINTER_SHOWN_MIN_S - 1e-6)):
                        continue
                    ov["dur"] = remaining
                    if ov["technique"] == "AN-01":
                        op = ov.setdefault("params", {})
                        op["draw_s"], op["fade_s"], op["hold_s"] = ring_times(remaining, float(op.get("draw_s", 0.5)), float(op.get("fade_s", 0.4)), keep_min=remaining >= POINTER_SLOT_MIN_S)
                    elif ov["technique"] == "X-HI-01":
                        op = ov.setdefault("params", {})
                        op["ramp_in_s"] = clamp_dim_ramp(op.get("ramp_in_s", 0.5), remaining)
                        op["ramp_out_s"] = clamp_dim_ramp(op.get("ramp_out_s", 0.5), remaining)
                kept_overlays.append(ov)
            left["overlays"] = kept_overlays
    if (opening and len(shots) > 1 and shots[0]["id"] == zones.OPENING_ID and not shots[0].get("locked")
            and any(ov["technique"] == teaser.TEASER_TECHNIQUE for ov in shots[1].get("overlays", []))):
        # Start on the same whole painting before the first word, with room already reserved.
        shots[0]["params"]["camera"] = deepcopy(shots[1]["params"]["camera"])
    doc = {"schema": "bti.storyboard/1", "style": style_id, "canvas": {"w": 1920, "h": 1080, "fps": 30},
           "assets": assets, "shots": shots, "end": {"t": timing["duration"]}, "compose_notes": notes,
           "made_from": {"visual": canon_hash(visual), "timing": timing_hash, "style": canon_hash(config)}}
    if isinstance(current, dict):
        for field in ("project", "title", "audio", "timing", "approvals", "identity", "meta"):
            if field in current:
                doc[field] = deepcopy(current[field])
    write_artwork(doc, project_artwork(project_dir))
    if cfg:
        doc, _ = identity.apply_identity(doc, selected, bundle.style, tm,
                                         {"main_asset": main, "picks": picks, "visual": visual,
                                          "opening_strip_floor": label_until}, defaults=bundle.param_defaults)
    story_moments = {m["id"] for m in moments if m["w0"] >= first_sentence_end and m["line"] not in cold_line_ids
                     and words[m["w0"]]["s"] >= label_end}
    cold_moments = {m["id"] for m in moments if m["line"] in cold_line_ids}

    def is_program_card_or_title(shot):
        sid = str(shot.get("id") or "")
        return sid.endswith("_card") or sid.endswith("_title")

    def uses_main_painting(shot, techs):
        return (shot.get("technique") in techs
                and (shot.get("slots", {}).get("image") or {}).get("asset") == main
                and not is_program_card_or_title(shot))

    def eligible_pair(previous, shot, techs=detail.PAINTING_CAMERAS):
        if not (uses_main_painting(previous, techs) and uses_main_painting(shot, techs)):
            return False
        pm, sm = previous.get("moment"), shot.get("moment")
        if not pm or not sm:
            return False
        return (pm in story_moments and sm in story_moments) or (pm in cold_moments and sm in cold_moments)

    def opening_handoff(previous, shot):
        return (previous.get("id") == zones.OPENING_ID
                and uses_main_painting(previous, detail.PAINTING_CAMERAS)
                and uses_main_painting(shot, detail.PAINTING_CAMERAS)
                and shot.get("moment") in cold_moments)

    def direct_cold_to_story(previous, shot):
        techs = (*detail.PAINTING_CAMERAS, detail.MAGNIFIER)
        return (uses_main_painting(previous, techs)
                and uses_main_painting(shot, techs)
                and previous.get("moment") in cold_moments
                and shot.get("moment") in story_moments)

    def _valid_pose(pose):
        if (len(pose) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in pose)):
            return False
        cx, cy, zoom = (float(v) for v in pose)
        if zoom <= 0:
            return False
        w_m, h_m = main_asset.get("width") or W, main_asset.get("height") or H
        if zoom > sharp_limit(w_m, h_m) + 1e-4:
            return False
        clamped = strict_inside_or_matte(cx, cy, zoom, painting_box)
        return (abs(clamped[0] - cx) <= 0.1 and abs(clamped[1] - cy) <= 0.1
                and abs(clamped[2] - zoom) <= 1e-4)

    def _safe_handoff_camera(shot, prev_pose, cur_cam, moment, at, until):
        if (len(cur_cam) < 2 or until <= at
                or moment.get("move") not in ("push", "pull", "travel")
                or moment.get("from") not in ("previous", "whole")
                or not _valid_pose(prev_pose)):
            return None
        candidate = deepcopy(cur_cam)
        candidate[0]["cx"] = prev_pose[0]
        candidate[0]["cy"] = prev_pose[1]
        candidate[0]["zoom"] = prev_pose[2]
        if turned_back(candidate) and not turned_back(cur_cam):
            return None
        if not all(_valid_pose((k["cx"], k["cy"], k["zoom"])) for k in candidate):
            return None
        keys = [(tm.resolve(k["at"], at, until), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear")
                for k in candidate]
        image = shot.get("slots", {}).get("image") or {}
        region = image.get("region")
        region_names = [region] if region else []
        heads = required_subject_heads(cast.get(moment.get("about")), main_asset,
                                       {"region": region} if region else {"whole": True},
                                       cast=cast.values())
        if (cuts_in_pose(prev_pose, main_asset, region_names, painting_box, required=heads)
                or settled_head_cuts(keys, at, until, main_asset, region_names, painting_box, required=heads)):
            return None
        return candidate

    moment_by_id = {moment["id"]: moment for moment in moments}
    for index, shot in enumerate(doc["shots"]):
        if ("heads" in visual and str(shot.get("id", "")).endswith("_card") and not shot.get("locked")
                and shot.get("slots", {}).get("image", {}).get("asset") == main
                and (camera := shot.get("params", {}).get("camera"))):
            following = next((s for s in doc["shots"][index + 1:] if s.get("moment")), {})
            image = following.get("slots", {}).get("image") or {}
            next_keys = following.get("params", {}).get("camera") or []
            bounds = region_bounds(main_asset, [image.get("region")], painting_box) if image.get("asset") == main else {}
            at = tm.resolve(shot["start"])
            until = tm.resolve(doc["shots"][index + 1]["start"]) if index + 1 < len(doc["shots"]) else timing["duration"]
            keys = [(tm.resolve(k["at"], at, until), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear")
                    for k in camera]
            names = list(bounds)
            next_moment = moment_by_id.get(following.get("moment"), {})
            heads = required_subject_heads(cast.get(next_moment.get("about")), main_asset,
                                           {"region": image.get("region")}, cast=cast.values())
            focus = [framing_region(name, box, main_asset, painting_box, heads) for name, box in bounds.items()]
            cuts = settled_head_cuts(keys, at, until, main_asset, names, painting_box, required=heads)
            crops = any(not region_view_fits(box, key[1:4], share) for box, share in focus for key in keys)
            if focus and next_keys:
                final = next_keys[-1]
                final_pose = final["cx"], final["cy"], final["zoom"]
                crops |= any(near_whole(painted_frame(key[1:4], painting_box), painting_box)
                             for key in keys) and not near_whole(painted_frame(final_pose, painting_box), painting_box)
            if cuts or crops:
                # A screen-filling card can clip a region that the story camera fits on the matte.
                # When the story travels in from elsewhere, use its settled frame.
                pose = None
                if bounds:
                    for key in reversed(next_keys):
                        candidate = key["cx"], key["cy"], key["zoom"]
                        if (all(region_view_fits(box, candidate, share) for box, share in focus)
                                and not cuts_in_pose(candidate, main_asset, names, painting_box, required=heads)):
                            pose = candidate
                            break
                cx, cy, zoom = pose or subject_pose(main_asset, painting_box)
                shot["params"]["camera"] = [{"cx": cx, "cy": cy, "zoom": zoom, "at": {"rel": 0.0}, "ease": "linear"}]
        if hold_times and not shot.get("locked") and (camera := shot.get("params", {}).get("camera")):
            at = tm.resolve(shot["start"])
            until = tm.resolve(doc["shots"][index + 1]["start"]) if index + 1 < len(doc["shots"]) else timing["duration"]
            hold_at = next((t for t in hold_times if at <= t < until), None)
            if hold_at is not None:
                # Finish the move at the invitation, then hold the settled frame.
                if hold_at == at:
                    camera[:] = camera[-1:]
                elif until > at:
                    for key in camera:
                        relative = (tm.resolve(key["at"], at, until) - at) / (until - at)
                        key["at"] = {"rel": round(relative * (hold_at - at) / (until - at), 6)}
        if index and not shot.get("locked") and not shot.get("transition_in"):
            previous = doc["shots"][index - 1]
            prev_cam = (previous.get("params") or {}).get("camera") or []
            cur_cam = (shot.get("params") or {}).get("camera") or []
            seamless = (previous.get("technique") in detail.PAINTING_CAMERAS
                        and shot.get("technique") in detail.PAINTING_CAMERAS
                        and bool(prev_cam and cur_cam)
                        and abs(float(prev_cam[-1]["cx"]) - float(cur_cam[0]["cx"])) <= 0.1
                        and abs(float(prev_cam[-1]["cy"]) - float(cur_cam[0]["cy"])) <= 0.1
                        and abs(float(prev_cam[-1]["zoom"]) - float(cur_cam[0]["zoom"])) <= 1e-4)
            at = tm.resolve(shot["start"])
            until = tm.resolve(doc["shots"][index + 1]["start"]) if index + 1 < len(doc["shots"]) else timing["duration"]
            if (not seamless and prev_cam and cur_cam
                    and eligible_pair(previous, shot, detail.PAINTING_CAMERAS)
                    and previous.get("moment") in cold_moments and shot.get("moment") in cold_moments):
                prev_pose = (float(prev_cam[-1]["cx"]), float(prev_cam[-1]["cy"]), float(prev_cam[-1]["zoom"]))
                moment_meta = moment_by_id.get(shot.get("moment"), {})
                candidate = _safe_handoff_camera(shot, prev_pose, cur_cam, moment_meta, at, until)
                if candidate is not None:
                    shot["params"]["camera"] = candidate
                    cur_cam = candidate
                    seamless = True
                    notes.append({"moment": shot.get("moment", "cold_open"), "rule": "C8",
                                  "what": "cold_open camera handoff matched previous end pose"})
            if (shot["technique"] == detail.MAGNIFIER
                    or (not seamless and (
                        eligible_pair(previous, shot, (*detail.PAINTING_CAMERAS, detail.MAGNIFIER))
                        or opening_handoff(previous, shot)
                        or direct_cold_to_story(previous, shot)))):
                if until - at + 1e-6 >= detail.PAINTING_DISSOLVE_S:
                    shot["transition_in"] = {"technique": "TR-01", "dur": detail.PAINTING_DISSOLVE_S, "params": {}}
        if shot.get("technique") == "MAP-01" and any(has_vietnamese(place.get("name", "")) for place in shot.get("params", {}).get("places", [])):
            # An owner-locked map can predate the visual script. Do not replace
            # a required name with an invalid empty string; use the painting.
            at = tm.resolve(shot["start"])
            until = tm.resolve(doc["shots"][index + 1]["start"]) if index + 1 < len(doc["shots"]) else timing["duration"]
            fallback_params = deepcopy(bundle.param_defaults("STATIC-01"))
            fallback_params["camera"] = build_main_camera("STATIC-01", None, None, assets[main], main_box, None, at, until, tm=tm, prev_region=None)
            shot.update(technique="STATIC-01", slots={"image": {"asset": main}}, params=fallback_params, overlays=[])
            notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese map label omitted; used painting"})
        retained = []
        for item in shot.get("overlays", []):
            tid, params = item.get("technique"), item.get("params") or {}
            if tid == "KEY-01":
                old = params.get("labels", [])
                params["labels"] = [row for row in old if str(row.get("text") or "").strip() and not has_vietnamese(row.get("text", ""))]
                if len(old) != len(params["labels"]):
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                if not params["labels"]:
                    continue
            if (tid == "NUM-01" and (not params.get("rows") or any(not str(row.get("value") or "").strip() or has_vietnamese(row.get("value", "")) for row in params.get("rows", [])))) or (tid == "X-ANN-01" and (not str(params.get("text") or "").strip() or has_vietnamese(params.get("text", "")))) or (tid == "X-ANN-02" and (not str(params.get("title") or "").strip() or has_vietnamese(params.get("title", "")))):
                notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                continue
            retained.append(item)
        shot["overlays"] = retained
        for item in [shot, *retained]:
            for target, field in text_fields(item.get("technique", ""), item.get("params")):
                if has_vietnamese(target[field]):
                    target[field] = ""
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
        _drop_overlapping_captions(shot, tm, bundle, notes)
        if shot.get("technique") == "LAY-01":
            for side in ("left", "right"):
                if not str(shot["params"].get("caption_" + side) or "").strip():
                    shot["params"]["caption_" + side + "_sub"] = ""
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "empty pair caption omitted"})
    if manage_end_screen:
        doc["end_screen"] = screen_config
        end_screen.append(doc, bundle, tm)
    doc["compose_notes"] = notes
    return doc, notes
