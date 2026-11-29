"""Turn resolved visual moments into storyboard documents."""
from __future__ import annotations

from copy import deepcopy
import math
from bisect import bisect_right
import re

from bti import identity
from bti.draft.camera import build_main_camera
from bti.draft.inputs import canon_hash, normalize_timing
from bti.draft import zones, assetmerge
from bti.engine import registry
from bti.engine import techniques  # noqa: F401 - registers renderers
from bti.engine.viewchecks import region_point_box, box_inside_frame, fit_frame_to_box, camera_at
from bti.media.contentbox import box_of
from bti.engine.timing import AnchorError, Timing
from bti.visual.helpers import sentence_for_word

from .schedule import schedule
from .pointer import classify, window, dim_contains_box, ring_hits_box, box_inside_box


def _mark_is_person(name, cast, regions):
    """Protect named people and targets mostly overlapping a head, face or bust."""
    target = region_point_box(regions.get(name))
    body = re.search(r"(?:^|_)(?:head|face|bust|hand|hands|figure)(?:_|$)", name, re.I)
    named_person = re.search(r"(?:^|_)(?:man|woman|person|human|girl|boy|child|people)(?:_|$)", name, re.I)
    if body and (named_person or name.lower() in ("head", "face", "bust", "hand", "hands", "figure")):
        return True
    for member in cast:
        if member.get("kind") != "person":
            continue
        for where in member.get("shown_by", []):
            person_region = where.get("region")
            if name == person_region:
                return True
            if not person_region:
                continue
            named_body_part = re.search(r"(?:^|_)(?:head|face|bust|hand|hands|figure)(?:_|$)", name, re.I)
            if not named_body_part and not re.search(r"(?:^|_)(?:head|face|bust|hand|hands)(?:_|$)", person_region, re.I):
                continue
            outer = region_point_box(regions.get(person_region))
            if target and outer:
                area = (target[2] - target[0]) * (target[3] - target[1])
                overlap = max(0, min(target[2], outer[2]) - max(target[0], outer[0])) * max(0, min(target[3], outer[3]) - max(target[1], outer[1]))
                if area > 0 and overlap > area / 2:
                    return True
    return False


def compose(visual, timing, picks, style, current=None):
    """Compose a storyboard and its notes from in-memory documents."""
    style_id = style.get("id", "gae") if isinstance(style, dict) else style
    bundle = registry.load_bundle(style_id)
    config = dict(bundle.style.get("compose", {}))
    if isinstance(style, dict):
        config.update(style.get("compose", {}))
    words = timing["words"]
    wanted = {w["id"]: w for w in visual.get("wanted", [])}
    cast = {c["id"]: c for c in visual.get("cast", [])}
    main = picks["main_asset"]
    assets = assetmerge.merged_assets(picks["assets"], (current or {}).get("assets"), edit=False)
    for asset in assets.values():
        asset.setdefault("kind", "image")
    entries = []
    initial_notes = []
    for m in visual["moments"]:
        show = deepcopy(m["show"])
        if "want" in show:
            want = wanted.get(show["want"], {})
            if not want:
                initial_notes.append({"moment": m["id"], "rule": "C1", "what": "unknown wanted picture; used its recorded fallback"})
            show = {"picture": want["picture"]} if want.get("status") == "found" and want.get("picture") else show["else"]
        if "map" in show:
            map_key = show["map"].get("picture")
            record = picks["assets"].get(map_key, {})
            from bti.compose.text_guard import has_vietnamese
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
        sentence_start, sentence_end = sentence_for_word(timing, m["w0"])
        intro_end = 0.0
        intro_start = None
        for intent in m.get("say", []):
            if "intro" in intent and cast.get(intent["intro"], {}).get("strip"):
                subject = cast[intent["intro"]]
                words_per_line = max(len(subject.get("name", "").split()), len(subject.get("sub", "").split()))
                required = min(config["strip_max_s"], config["strip_line_min_s"] + config["strip_extra_word_s"] * max(0, words_per_line - config["strip_base_words"]))
                word_s = words[intent["word"]]["s"]
                intro_start = word_s if intro_start is None else min(intro_start, word_s)
                intro_end = max(intro_end, word_s + required)
        entries.append({**deepcopy(m), "show": show, "start": words[m["w0"]]["s"], "orig_start": words[m["w0"]]["s"],
                        "sentence_start": words[sentence_start]["s"], "sentence_end": words[sentence_end - 1]["e"],
                        "intro_start": intro_start, "intro_end": intro_end,
                        "min_duration": config["device_min_s"] if any("read" in it or "number" in it for it in m.get("say", [])) else config["shot_min_s"]})
    opening = zones.opening_span(timing.get("chapters") or [], words)
    if entries:
        entries[0]["start"] = opening["dur"] if opening else 0.0
    normalized = normalize_timing(timing)
    cfg = identity.read(bundle.style)
    placement = zones.place(normalized["chapters"], words, zones.brand_length(cfg, cfg.default_style))
    program_spans = sorted((span["start"], span["start"] + span["dur"])
                           for chapter in placement["chapters"] for span in (chapter.get("title"), chapter.get("card")) if span)
    for item in entries:
        for left, right in program_spans:
            if left <= item["start"] < right:
                item["start"] = right
                initial_notes.append({"moment": item["id"], "rule": "C1", "what": "start moved after a chapter mark"})
    barriers = [left for left, _ in program_spans]
    groups = {}
    for item in entries:
        groups.setdefault(bisect_right(barriers, item["start"]), []).append(item)
    entries, notes = [], []
    for group_index, group in groups.items():
        boundary = barriers[group_index] if group_index < len(barriers) else timing["duration"]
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

    # Reserve space for each point group by moving the following cut only
    # within the next shot's floor and the surrounding program segment.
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
                         config["borrowed_min_s"] if any(k in next_entry["show"] for k in ("picture", "pair", "map")) else 0)
        hard_end = min(boundary, next_entry.get("_segment_end", after), after - next_floor)
        for member in members(entry):
            for intent in member.get("say", []):
                points = intent.get("point") or []
                if not points:
                    continue
                times = [words[p["word"]]["s"] for p in points]
                _, sentence_end = sentence_for_word(timing, points[0]["word"])
                span = window(times, entry["start"], end_now, words[sentence_end - 1]["e"], hard_end, config)
                if span and span[1] > end_now + 1e-9:
                    entries[i + 1]["start"] = span[1]
                    end_now = span[1]
                    notes.append({"moment": member["id"], "rule": "C6", "what": "following cut moved later for pointer group"})

    def safe_sub(subject, moment_id):
        sub = subject.get("sub", "")
        aliases = [subject.get("name", ""), *subject.get("also", [])]
        if len(sub.split()) > 6 or any(a and re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", sub, re.IGNORECASE) for a in aliases):
            notes.append({"moment": moment_id, "rule": "C4", "what": "subtitle omitted because it repeats the name or exceeds six words"})
            return ""
        return sub

    tm = Timing(timing)
    cast = {c["id"]: c for c in visual.get("cast", [])}
    main_regions_all = assets[main].get("regions", {})

    def _toks(text):
        return re.findall(r"[^\W_]+", str(text or "").casefold(), re.UNICODE)

    def _find_cast_word(member, m_item):
        w0_idx, w1_idx = m_item["w0"], m_item["w1"]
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
    for m_item in visual["moments"]:
        for it in m_item.get("say", []):
            for pt in it.get("point", []):
                if pt.get("region") in main_regions_all and 0 <= pt.get("word", -1) < len(words):
                    named_events.append((pt["region"], float(words[pt["word"]]["s"]), m_item["id"]))
        m_show = m_item.get("show") or {}
        if isinstance(m_show, dict) and m_show.get("region") in main_regions_all:
            about_member = cast.get(m_item.get("about"))
            wi = _find_cast_word(about_member, m_item) if about_member else None
            if wi is None:
                wi = m_item["w0"]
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

    shots = []
    prev, prev_region = None, None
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
    for i, moment in enumerate(entries):
        start = moment["start"]
        end = min(entries[i + 1]["start"] if i + 1 < len(entries) else timing["duration"],
                  moment.get("_segment_end", timing["duration"]))
        show = moment["show"]
        region = show.get("region")
        key = show.get("picture", main)
        if "map" in show:
            tid, slots = "MAP-01", {}
        elif "pair" in show:
            tid = "LAY-01"
            slots = {"left": {"asset": show["pair"][0]["picture"]},
                     "right": {"asset": show["pair"][1]["picture"]}}
        else:
            tid = "X-LAY-01" if "picture" in show else {"hold": "STATIC-01", "push": "CAM-01", "travel": "CAM-05", "pull": "CAM-03"}.get(moment.get("move"), "STATIC-01")
            slots = {"image": {"asset": key}}
            if region:
                slots["image"]["region"] = region
        asset = assets[key]
        context = {"asset": {"key": key, "w": asset.get("width"), "h": asset.get("height"), "regions": asset.get("regions", {})}}
        if tid == "LAY-01":
            right = assets[slots["right"]["asset"]]
            context["asset"] = {"w": assets[slots["left"]["asset"]].get("width"), "h": assets[slots["left"]["asset"]].get("height")}
            context["asset_right"] = {"w": right.get("width"), "h": right.get("height")}
        entry = registry.RENDERERS.get(tid)
        params = deepcopy(entry[0].default_params(tid, bundle.spec(tid), context, bundle) if entry else bundle.param_defaults(tid))
        if tid == "LAY-01":
            params["entrance"] = "together"
            for side in ("left", "right"):
                picture = slots[side]["asset"]
                text, sub = picks["assets"].get(picture, {}).get("caption", ""), ""
                for item in members(moment):
                    for intent in item.get("say", []):
                        subject = cast.get(intent.get("intro"), {})
                        eligible = subject.get("kind") in ("person", "place", "work") or (subject.get("kind") == "thing" and subject.get("term") is True)
                        if subject.get("strip") and eligible and {"picture": picture} in subject.get("shown_by", []):
                            text, sub = subject["name"], safe_sub(subject, item["id"])
                params["caption_" + side], params["caption_" + side + "_sub"] = text, sub
                if not text:
                    notes.append({"moment": moment["id"], "rule": "C5", "what": "pair picture has no caption"})
        if tid == "MAP-01":
            places = deepcopy(show["map"]["resolved_places"])
            tokens = [re.findall(r"\w+", str(w.get("w", "")).casefold()) for w in words]
            tokens = [parts[0] if parts else "" for parts in tokens]
            spoken_times = []
            for place in places:
                phrase = re.findall(r"\w+", place["name"].casefold())
                spoken_times.append(next((words[k]["s"] - start for k in range(moment["w0"], moment["w1"] - len(phrase) + 1)
                                          if phrase and tokens[k:k + len(phrase)] == phrase and start <= words[k]["s"] < end), None))
            last_at = 0.0
            for j, place in enumerate(places):
                spoken = spoken_times[j]
                later = [t for t in spoken_times[j + 1:] if t is not None]
                if spoken is None or spoken < last_at or (later and spoken > min(later)):
                    at = max(last_at, (end - start) * j / max(1, len(places)))
                    if later:
                        at = min(at, min(later))
                    if spoken is not None:
                        notes.append({"moment": moment["id"], "rule": "C7", "what": "map label spread to preserve journey order"})
                else:
                    at = spoken
                place["at"] = round(max(0, at), 3)
                last_at = place["at"]
            route = [{"from": a["id"], "to": b["id"], "at": b["at"], "draw_s": max(0.2, min(1.0, end - start - b["at"]))} for a, b in zip(places[:3], places[1:4])]
            if len(places) > 4:
                last = places[-1]
                route.append({"from": places[3]["id"], "to": last["id"],
                              "via": "; ".join("%s, %s" % tuple(p["lonlat"]) for p in places[4:-1]),
                              "at": last["at"], "draw_s": max(0.2, min(1.0, end - start - last["at"]))})
            params.update(places=places, route=route, region_iso=[], region_label="", sea_names=False)
        if key == main and tid not in ("LAY-01", "MAP-01"):
            all_members = list(members(moment))
            regions = asset.get("regions", {})
            point_names = list(dict.fromkeys(
                point["region"] for item in all_members
                for intent in item.get("say", []) for point in intent.get("point", [])
                if point.get("region") in regions
            ))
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
                else:
                    times = list(point_word_times.get(target_reg, []))
                if not times:
                    return None
                return [{"technique": "AN-01", "params": {"at": target_reg}, "start": {"t": min(times)}}]

            def _apply_fill_raise(cam_keys, cam_asset, cam_region):
                if cam_region and asset.get("width") and asset.get("height"):
                    w, h = float(asset["width"]), float(asset["height"])
                    box = box_of(asset) or (0, 0, w, h)
                    fill_zoom = max(1920 / (box[2] - box[0]), 1080 / (box[3] - box[1]))
                    raised = False
                    for frame in cam_keys:
                        if frame["zoom"] < fill_zoom:
                            target = cam_asset.get("regions", {}).get(cam_region, {})
                            cx, cy, zoom = fit_frame_to_box(target.get("x", frame["cx"]), target.get("y", frame["cy"]), fill_zoom, w, h, box, z_cap=fill_zoom)
                            frame.update(cx=cx, cy=cy, zoom=zoom)
                            raised = True
                    if raised:
                        notes.append({"moment": moment["id"], "rule": "C3", "what": "raised region zoom to fill the frame; a small source may look softer"})
                return cam_keys

            def _camera_holds_regions(cam_keys, target_regions, check_times):
                if not cam_keys:
                    return False
                resolved_keys = [(tm.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear") for k in cam_keys]
                for rname in target_regions:
                    rbox = region_point_box(regions.get(rname))
                    if not rbox:
                        return False
                    for t_chk in check_times.get(rname, [(start + end) / 2.0]):
                        if not box_inside_frame(rbox, *camera_at(resolved_keys, t_chk), tol=0)[0]:
                            return False
                return True

            chosen_region = region
            if len(all_members) > 1:
                needed = list(dict.fromkeys(r for r in show_regions + point_names if r in regions))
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
                member_ids = ", ".join(m["id"] for m in all_members)
                if len(needed) > 1:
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
                        cand_keys = build_main_camera(tid, "_compose_union", None, union_asset, None, try_prev, start, end, overlays=_naming_hints("_compose_union"), tm=tm, prev_region=None)
                        cand_keys = _apply_fill_raise(cand_keys, union_asset, "_compose_union")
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
                            (rn for rn in regions if rn not in needed),
                            key=lambda rn: (
                                0 if (region_point_box(regions[rn]) and region_point_box(regions[rn])[0] <= union_box[0] + 1e-6
                                      and region_point_box(regions[rn])[1] <= union_box[1] + 1e-6
                                      and region_point_box(regions[rn])[2] >= union_box[2] - 1e-6
                                      and region_point_box(regions[rn])[3] >= union_box[3] - 1e-6) else 1,
                                _area(rn),
                            ),
                        )
                        for cand in candidates:
                            for try_prev in (prev, None):
                                cand_keys = build_main_camera(tid, cand, None, asset, None, try_prev, start, end, overlays=_naming_hints(cand), tm=tm, prev_region=prev_region if try_prev is not None else None)
                                cand_keys = _apply_fill_raise(cand_keys, asset, cand)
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
                        params["camera"] = build_main_camera(tid, None, None, asset, None, prev, start, end, tm=tm, prev_region=None)
                        chosen_region = None
                        slots["image"].pop("region", None)
                        notes.append({"moment": moment["id"], "rule": "C3", "what": f"used whole painting view because joined moments' union could not be framed legibly ({member_ids})"})
                elif any("whole" in item.get("show", {}) for item in all_members) and region:
                    params["camera"] = build_main_camera(tid, None, None, asset, None, prev, start, end, tm=tm, prev_region=None)
                    chosen_region = None
                    slots["image"].pop("region", None)
                    notes.append({"moment": moment["id"], "rule": "C3", "what": f"used whole painting view for joined moments ({member_ids})"})
                else:
                    cam_reg = show_regions[0] if show_regions else None
                    if cam_reg and cam_reg != region:
                        slots["image"]["region"] = cam_reg
                    cam_keys = build_main_camera(tid, cam_reg, moment.get("from"), asset, None, prev, start, end, overlays=_naming_hints(cam_reg), tm=tm, prev_region=prev_region)
                    params["camera"] = _apply_fill_raise(cam_keys, asset, cam_reg)
                    chosen_region = cam_reg
            else:
                camera_asset, camera_region, camera_from = asset, region, moment.get("from")
                if len(point_names) > 1 and all(name in regions for name in point_names):
                    boxes = [regions[name] for name in point_names]
                    x0 = min(r["x"] - r.get("rx", 0) for r in boxes)
                    x1 = max(r["x"] + r.get("rx", 0) for r in boxes)
                    y0 = min(r["y"] - r.get("ry", 0) for r in boxes)
                    y1 = max(r["y"] + r.get("ry", 0) for r in boxes)
                    camera_asset = deepcopy(asset)
                    camera_asset.setdefault("regions", {})["_compose_union"] = {"x": (x0+x1)/2, "y": (y0+y1)/2,
                                                                                 "rx": max(1, (x1-x0)/2), "ry": max(1, (y1-y0)/2)}
                    camera_region, camera_from = "_compose_union", None
                    notes.append({"moment": moment["id"], "rule": "C3", "what": "framed the union of listed point targets"})
                cam_keys = build_main_camera(tid, camera_region, camera_from, camera_asset, None, prev, start, end, overlays=_naming_hints(camera_region), tm=tm, prev_region=prev_region)
                params["camera"] = _apply_fill_raise(cam_keys, camera_asset, camera_region)
                chosen_region = region
            last = params["camera"][-1]
            prev = (last["cx"], last["cy"], last["zoom"])
            prev_region = chosen_region
        else:
            prev, prev_region = None, None
        shot = {"id": "s_" + moment["id"], "moment": moment["id"], "start": {"t": start},
                "technique": tid, "slots": slots, "params": params, "intent": "point_at", "transition_in": None,
                "overlays": [], "locked": False, "source": "agent", "note": ""}
        def overlay(tid, params, at, duration):
            spec = bundle.spec(tid)
            min_duration = (spec.get("timing") or {}).get("min_s") or 0
            if tid not in ("AN-01", "X-HI-01") and duration + 1e-6 < min_duration:
                notes.append({"moment": moment["id"], "rule": "C8", "what": tid + " omitted because its minimum duration does not fit"})
                return False
            from bti.compose.text_guard import text_fields, has_vietnamese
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
            if tid == "X-ANN-01" and not params.get("text"):
                return False
            values = deepcopy(bundle.param_defaults(tid))
            values.update(params)
            if tid in ("X-ANN-01", "X-ANN-02"):
                values.update(pop_in_s=config["strip_fade_s"], fade_out_s=config["strip_fade_s"])
            shot["overlays"].append({"id": "o%d" % (len(shot["overlays"]) + 1),
                                     "technique": tid, "intent": spec["intents"][0],
                                     "slots": {}, "params": values, "start": {"t": at},
                                     "dur": round(duration, 3), "locked": False, "source": "agent", "note": ""})
            return True

        read_regions = ({intent["read"]["region"] for member in members(moment)
                         for intent in member.get("say", []) if "read" in intent
                         and intent["read"]["region"] in assets[main].get("regions", {})}
                        if key == main and tid not in ("LAY-01", "MAP-01") else set())
        all_shot_members = list(members(moment))
        for item in all_shot_members:
            intents = list(item.get("say", []))
            for intent in intents:
                if "intro" in intent:
                    subject = cast.get(intent["intro"])
                    if not subject:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro omitted because its cast member is missing"})
                        continue
                    spoken_at = words[intent["word"]]["s"]
                    if spoken_at < start - 1e-6:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro omitted because its spoken word precedes the shot"})
                        continue
                    at = spoken_at
                    text, sub = subject["name"], safe_sub(subject, item["id"])
                    required = min(config["strip_max_s"], config["strip_line_min_s"] + config["strip_extra_word_s"] * max(0, max(len(text.split()), len(sub.split())) - config["strip_base_words"]))
                    duration = end - at if key != main else min(end - at, max(config["strip_main_s"], required))
                    shown = subject.get("shown_by", [])
                    matches = show in shown or ("pair" in show and any(part in shown for part in show["pair"]))
                    if not matches and key == main and tid not in ("MAP-01", "LAY-01"):
                        last = shot["params"]["camera"][-1]
                        for where in shown:
                            box = region_point_box(assets[main].get("regions", {}).get(where.get("region")))
                            if box and box_inside_frame(box, last["cx"], last["cy"], last["zoom"])[0]:
                                matches = True
                                break
                    eligible = subject.get("strip") and (subject.get("kind") not in ("idea", "text", "thing") or (subject.get("kind") == "thing" and subject.get("term") is True))
                    if tid == "LAY-01" and matches and eligible:
                        continue
                    if eligible and matches and duration >= required:
                        overlay("X-ANN-01", {"text": text, "sub": sub}, at, duration)
                    else:
                        notes.append({"moment": item["id"], "rule": "C4", "what": "intro could not fit or its cast member has no strip"})
                elif "point" in intent:
                    continue
                elif "read" in intent and key == main and tid not in ("LAY-01", "MAP-01"):
                    data = intent["read"]
                    if data["region"] not in assets[main].get("regions", {}):
                        notes.append({"moment": item["id"], "rule": "C7", "what": "reading omitted: region " + data["region"] + " is missing"})
                        continue
                    overlay("DOC-01", {"lit": [{"ref": data["region"], "box": "", "at": 0, "hold_s": 0}],
                                       "reading": data["text"], "original": "", "reading_at": 0}, start, end - start)
                elif "labels" in intent and key == main and tid not in ("LAY-01", "MAP-01"):
                    labels = []
                    for label in intent["labels"]:
                        if len(label["text"]) > 60 or len(labels) >= 12:
                            notes.append({"moment": item["id"], "rule": "C7", "what": "label omitted: text or label count exceeds the engine limit"})
                        elif label["region"] not in assets[main].get("regions", {}):
                            notes.append({"moment": item["id"], "rule": "C7", "what": "label omitted: region " + label["region"] + " is missing"})
                        else:
                            labels.append({"text": label["text"], "ref": label["region"], "side": "auto", "at": 0, "style": "italic"})
                    if labels:
                        overlay("KEY-01", {"labels": labels}, start, end - start)
                elif "number" in intent:
                    data = intent["number"]
                    if len(data["text"]) > 16 or len(data["of"]) > 60:
                        notes.append({"moment": item["id"], "rule": "C7", "what": "number omitted: text exceeds the engine limit"})
                        continue
                    overlay("NUM-01", {"rows": [{"value": data["text"], "label": data["of"], "units": "", "count": 0, "at": 0}],
                                       "caption": "", "source": ""}, start, end - start)
                else:
                    notes.append({"moment": item["id"], "rule": "C7", "what": "intent omitted because this picture cannot show it"})

        # C6: classify pointer intents, sequence across moments or mixed/overlapping devices,
        # and end dims/rings before any other named visible thing is spoken.
        text_blockers = sorted(
            (float(o["start"]["t"]), float(o["start"]["t"]) + float(o["dur"]))
            for o in shot["overlays"] if o["technique"] in ("X-ANN-01", "X-ANN-02", "KEY-01", "NUM-01", "DOC-01")
        )
        main_regs = assets[main].get("regions", {})
        keys = shot["params"].get("camera", []) if key == main and tid not in ("LAY-01", "MAP-01") else []
        resolved = ([(tm.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"], k.get("ease") or "linear") for k in keys]
                    if keys else [])
        pending_counts = {}
        valid_groups = []
        group_seq = 0
        for item in all_shot_members:
            for intent in item.get("say", []):
                points = intent.get("point") or []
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

        def _free_intervals(lo, hi, blockers_list):
            spans_out = [(lo, hi)]
            for b0, b1 in blockers_list:
                next_spans = []
                for s0, s1 in spans_out:
                    if b1 <= s0 + 1e-6 or b0 >= s1 - 1e-6:
                        next_spans.append((s0, s1))
                    else:
                        if b0 > s0 + 1e-6:
                            next_spans.append((s0, b0))
                        if b1 < s1 - 1e-6:
                            next_spans.append((b1, s1))
                spans_out = next_spans
            return spans_out

        early = config["pointer_early_s"]
        tol = config["pointer_word_tolerance_s"]
        min_s = config["pointer_min_s"]
        max_s = config["pointer_max_s"]
        seq_min_s = 0.5
        cursor = start
        for idx, step in enumerate(steps):
            w0 = min(p["word_s"] for p in step)
            w_last = max(p["word_s"] for p in step)
            sent_end = max(p["sent_end"] for p in step)
            lower = max(cursor, start, w0 - early)
            upper = min(end, sent_end, w0 + max_s)
            if idx + 1 < len(steps):
                next_w0 = min(p["word_s"] for p in steps[idx + 1])
                if next_w0 - lower >= seq_min_s - 1e-9:
                    cut = next_w0
                else:
                    rem_steps = len(steps) - idx
                    target_dur = max(seq_min_s, min(min_s, (upper - lower) / max(1, rem_steps)))
                    cut = min(upper, next_w0 + tol - 0.05, max(next_w0, lower + target_dur))
                upper = min(upper, cut)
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
                    upper = min(upper, ev_t)
                    truncated_for = ev_reg
            is_sequenced = len(steps) > 1 or truncated_for is not None
            req_min = seq_min_s if is_sequenced else min_s
            latest_start = w0 + tol - 0.05
            if upper - lower < req_min - 1e-9 or lower > latest_start + 1e-9 or (len(step) > 1 and upper < w_last + 0.1 - 1e-9):
                for p in step:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: timing does not fit", "region": p["region"], "reason": "timing"})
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
            if fu - max(fl, w0) >= min_s - 1e-9:
                step_start = max(fl, w0)
            else:
                step_start = max(fl, fu - min_s)
            if step_start > latest_start + 1e-9:
                step_start = latest_start
            if fu - step_start < req_min - 1e-9:
                for p in step:
                    notes.append({"moment": p["moment_id"], "rule": "C6", "what": "point " + p["region"] + " omitted: timing does not fit", "region": p["region"], "reason": "timing"})
                continue
            for p in step:
                at = round(step_start if p["word_s"] == w0 else max(step_start, p["word_s"]), 6)
                dur = round(fu - at, 6)
                if p["form"] == "ring":
                    defaults = bundle.param_defaults("AN-01")
                    draw = round(max(0.1, min(defaults["draw_s"], dur / 3.0)), 3)
                    fade = round(max(0.1, min(defaults["fade_s"], dur / 3.0)), 3)
                    hold = round(max(0.0, min(20.0, dur - draw - fade)), 3)
                    made = overlay("AN-01", {"at": p["region"], "radius": p["radius"], "color": "#ffffff", "draw_s": draw, "fade_s": fade, "hold_s": hold}, at, dur)
                else:
                    rin = round(max(0.1, min(0.5, dur * 0.25)), 3)
                    rout = round(max(0.1, min(0.5, dur * 0.25)), 3)
                    made = overlay("X-HI-01", {"at": p["region"], "rx": p["dim_rx"], "ry": p["dim_ry"], "shape": p["shape"],
                                               "surround_floor": bundle.sv("spotlight", "surround_floor_benchmark_final", 0.2),
                                               "ramp_in_s": rin, "ramp_out_s": rout, "hold_s": None}, at, dur)
                if made:
                    ring_counts[p["region"]] = ring_counts.get(p["region"], 0) + 1
                    if len(steps) > 1:
                        notes.append({"moment": p["moment_id"], "rule": "C6", "what": "pointer " + p["region"] + " sequenced (%.2fs-%.2fs)" % (at, fu)})
                    if truncated_for:
                        notes.append({"moment": p["moment_id"], "rule": "C6", "what": "pointer " + p["region"] + " ended at %.2fs before named %s" % (fu, truncated_for)})
            cursor = max(cursor, fu)
        if key != main and tid == "X-LAY-01" and not any(o["technique"] == "X-ANN-01" for o in shot["overlays"]):
            caption = picks["assets"].get(key, {}).get("caption")
            if caption:
                overlay("X-ANN-02", {"title": caption, "artist_year": ""}, start, end - start)
            else:
                notes.append({"moment": moment["id"], "rule": "C5", "what": "picture has no caption"})
        shots.append(shot)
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
                ov["dur"] = min(ov["dur"], max(0.0, bound - at))
                if ov["technique"] == "AN-01":
                    if ov["dur"] < 0.2:
                        notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "AN-01 removed at chapter boundary because it no longer fits"})
                        continue
                    op = ov.setdefault("params", {})
                    op["draw_s"] = round(max(0.1, min(float(op.get("draw_s", 0.5)), ov["dur"] / 3.0)), 3)
                    op["fade_s"] = round(max(0.1, min(float(op.get("fade_s", 0.4)), ov["dur"] / 3.0)), 3)
                    op["hold_s"] = round(max(0.0, min(20.0, ov["dur"] - op["draw_s"] - op["fade_s"])), 3)
                elif ov["technique"] == "X-HI-01":
                    if ov["dur"] < 0.2:
                        notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "X-HI-01 removed at chapter boundary because it no longer fits"})
                        continue
                    op = ov.setdefault("params", {})
                    op["ramp_in_s"] = round(max(0.1, min(float(op.get("ramp_in_s", 0.5)), ov["dur"] * 0.25)), 3)
                    op["ramp_out_s"] = round(max(0.1, min(float(op.get("ramp_out_s", 0.5)), ov["dur"] * 0.25)), 3)
                required = ((bundle.spec(ov["technique"]) or {}).get("timing") or {}).get("min_s") or 0
                if ov["technique"] not in ("AN-01", "X-HI-01") and ov["dur"] + 1e-6 < required:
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
                    if remaining + 1e-6 < required or (ov["technique"] in ("AN-01", "X-HI-01") and remaining < 0.2):
                        continue
                    ov["dur"] = remaining
                    if ov["technique"] == "AN-01":
                        op = ov.setdefault("params", {})
                        op["draw_s"] = round(max(0.1, min(float(op.get("draw_s", 0.5)), remaining / 3.0)), 3)
                        op["fade_s"] = round(max(0.1, min(float(op.get("fade_s", 0.4)), remaining / 3.0)), 3)
                        op["hold_s"] = round(max(0.0, min(20.0, remaining - op["draw_s"] - op["fade_s"])), 3)
                    elif ov["technique"] == "X-HI-01":
                        op = ov.setdefault("params", {})
                        op["ramp_in_s"] = round(max(0.1, min(float(op.get("ramp_in_s", 0.5)), remaining * 0.25)), 3)
                        op["ramp_out_s"] = round(max(0.1, min(float(op.get("ramp_out_s", 0.5)), remaining * 0.25)), 3)
                kept_overlays.append(ov)
            left["overlays"] = kept_overlays
    doc = {"schema": "bti.storyboard/1", "style": style_id, "canvas": {"w": 1920, "h": 1080, "fps": 30},
           "assets": assets, "shots": shots, "end": {"t": timing["duration"]}, "compose_notes": notes,
           "made_from": {"visual": canon_hash(visual), "timing": canon_hash(timing), "style": canon_hash(config)}}
    if isinstance(current, dict):
        for field in ("project", "title", "audio", "timing", "approvals", "identity"):
            if field in current:
                doc[field] = deepcopy(current[field])
    identity_config = identity.read(bundle.style)
    if identity_config:
        selected = identity.chosen_style(current, bundle.style) or identity_config.default_style
        doc, _ = identity.apply_identity(doc, selected, bundle.style, tm,
                                         {"main_asset": main, "picks": picks, "title": (current or {}).get("title") or assets[main].get("title"), "artist": assets[main].get("artist"), "year": assets[main].get("year")}, defaults=bundle.param_defaults)
    from bti.compose.text_guard import text_fields, has_vietnamese
    for index, shot in enumerate(doc["shots"]):
        if shot.get("technique") == "MAP-01" and any(has_vietnamese(place.get("name", "")) for place in shot.get("params", {}).get("places", [])):
            # An owner-locked map can predate the visual script. Do not replace
            # a required name with an invalid empty string; use the painting.
            at = tm.resolve(shot["start"])
            until = tm.resolve(doc["shots"][index + 1]["start"]) if index + 1 < len(doc["shots"]) else timing["duration"]
            fallback_params = deepcopy(bundle.param_defaults("STATIC-01"))
            fallback_params["camera"] = build_main_camera("STATIC-01", None, None, assets[main], None, None, at, until, tm=tm, prev_region=None)
            shot.update(technique="STATIC-01", slots={"image": {"asset": main}}, params=fallback_params, overlays=[])
            notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese map label omitted; used painting"})
        retained = []
        for item in shot.get("overlays", []):
            tid, params = item.get("technique"), item.get("params") or {}
            if tid == "KEY-01":
                old = params.get("labels", [])
                params["labels"] = [row for row in old if not has_vietnamese(row.get("text", ""))]
                if len(old) != len(params["labels"]):
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                if not params["labels"]:
                    continue
            if (tid == "NUM-01" and any(has_vietnamese(row.get("value", "")) for row in params.get("rows", []))) or (tid == "X-ANN-01" and has_vietnamese(params.get("text", ""))) or (tid == "X-ANN-02" and has_vietnamese(params.get("title", ""))):
                notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
                continue
            retained.append(item)
        shot["overlays"] = retained
        for item in [shot, *retained]:
            for target, field in text_fields(item.get("technique", ""), item.get("params")):
                if has_vietnamese(target[field]):
                    target[field] = ""
                    notes.append({"moment": shot.get("moment", "program"), "rule": "C8", "what": "Vietnamese on-screen text omitted"})
    doc["compose_notes"] = notes
    return doc, notes
