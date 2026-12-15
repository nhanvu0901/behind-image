"""Audit visual-script pointer requests against the actual storyboard."""
from __future__ import annotations

import math
from bti.engine.timing import Timing
from bti.engine.viewchecks import region_point_box, camera_at
from bti.engine.registry import load_bundle
from bti.compose.pointer import classify
from bti.compose.composer import _mark_is_person

REASONS = {
    "outside": "Vùng nằm ngoài khung hình.", "person": "Vùng là người.",
    "fills": "Vùng chiếm khung hình; camera đã chỉ vào vùng này.",
    "read": "Hộp đọc đã chỉ vào vùng này.", "repeat": "Vùng đã được chỉ hai lần.",
    "outside_frame": "Nhãn nằm ngoài khung hình.", "no_space": "Không có chỗ đặt nhãn.",
    "timing": "Không đủ thời gian trong ranh giới cảnh.", "group": "Một vùng khác trong cùng danh sách không thể hiện.",
    "under_strip": "Vùng cần chỉ nằm dưới dải chữ.",
    "device_overlap": "Dấu chỉ trùng thời gian với một thiết bị khác.",
    "group_mixed_devices": "Danh sách cần nhiều loại dấu chỉ cùng lúc.",
    "unknown": "Không tìm thấy dấu chỉ hoặc lý do bỏ qua.",
}


def pointer_metrics(sb, visual, timing, picks):
    words = timing.get("words") or []
    requests = []
    for moment in visual.get("moments") or []:
        for intent in moment.get("say") or []:
            for kind, points in (("C6", intent.get("point", [])), ("C7", intent.get("labels", []))):
                for point in points:
                    wi = point.get("word")
                    if isinstance(wi, int) and 0 <= wi < len(words):
                        requests.append({"moment": moment.get("id"), "region": point.get("region"), "word": wi,
                                         "time": float(words[wi]["s"]), "rule": kind})
    requested_regions = {req["region"] for req in requests}
    tm = Timing(timing)
    config = load_bundle(sb.get("style", "gae")).style["compose"]
    tolerance = config["pointer_word_tolerance_s"]
    marks = []
    readings = []
    shots = sb.get("shots") or []
    for i, shot in enumerate(shots):
        try:
            left = tm.resolve(shot.get("start", {"t": 0}))
            right = tm.resolve(shots[i + 1]["start"]) if i + 1 < len(shots) else float(timing.get("duration", left + 1))
        except (ValueError, KeyError, TypeError):
            continue
        for ov in shot.get("overlays") or []:
            if ov.get("technique") not in ("AN-01", "HI-01", "X-HI-01", "DOC-01", "KEY-01"):
                continue
            try:
                at = tm.resolve(ov.get("start", {"t": left}), left, right)
            except (ValueError, KeyError, TypeError):
                continue
            if ov.get("technique") == "DOC-01":
                for lit in (ov.get("params") or {}).get("lit") or []:
                    if isinstance(lit, dict) and isinstance(lit.get("ref"), str):
                        readings.append((lit["ref"], at, min(right, at + float(ov.get("dur") or 0))))
                continue
            if ov["technique"] == "KEY-01":
                from bti.engine.techniques.explain_over import plan_label_times
                params = ov.get("params") or {}
                stop = min(right, at + float(ov.get("dur") or right - at))
                labels = params.get("labels") or []
                starts = plan_label_times(labels, at, stop - at, params.get("fade_s", 0.3),
                                          params.get("leave_s", 0.5), spoken_timing=params.get("spoken_timing", False))
                marks.extend({"shot": shot.get("id"), "region": label["ref"], "time": at + rel,
                              "end": stop, "overlay": ov, "used": False, "span": (left, right), "moment": shot.get("moment")}
                             for label, rel in zip(labels, starts) if isinstance(label.get("ref"), str) and label["ref"] in requested_regions)
                continue
            marks.append({"shot": shot.get("id"), "region": (ov.get("params") or {}).get("at"), "time": at, "overlay": ov, "used": False,
                          "span": (left, right), "moment": shot.get("moment")})
    # A manually positioned ring can still be audited against the script's
    # nearest request at that word, including an offset circle centre.
    for mark in marks:
        if isinstance(mark["region"], (list, tuple)) and len(mark["region"]) == 2:
            choices = [r for r in requests if abs(r["time"] - mark["time"]) <= tolerance]
            if choices:
                mark["region"] = min(choices, key=lambda r: abs(r["time"] - mark["time"]))["region"]
    bad_ring = []
    main_key = picks.get("main_asset")
    main = (sb.get("assets") or {}).get(main_key)
    if not isinstance(main, dict):
        main = (picks.get("assets") or {}).get(main_key, {})
    regions = main.get("regions") or {}

    def current_ladder(req):
        # Re-measure rather than trusting notes left before a manual camera or
        # asset edit. A missing camera cannot prove a permitted omission.
        for index, shot in enumerate(shots):
            try:
                left = tm.resolve(shot["start"])
                right = tm.resolve(shots[index + 1]["start"]) if index + 1 < len(shots) else float(timing.get("duration", left))
                if not left <= req["time"] < right:
                    continue
                if ((shot.get("slots") or {}).get("image") or {}).get("asset") != main_key:
                    return None
                raw = (shot.get("params") or {}).get("camera") or []
                keys = [(tm.resolve(k["at"], left, right), float(k["cx"]), float(k["cy"]), float(k["zoom"]), k.get("ease") or "linear") for k in raw]
                if not keys:
                    return None
                pose = camera_at(keys, req["time"])
                person = _mark_is_person(req["region"], visual.get("cast") or [], regions)
                return classify(region_point_box(regions.get(req["region"])), pose, person, config)[0]
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                return None
        return None
    for mark in marks:
        ov = mark["overlay"]
        if ov.get("technique") != "AN-01":
            continue
        box = region_point_box(regions.get(mark["region"])) if isinstance(mark["region"], str) else None
        radius = (ov.get("params") or {}).get("radius")
        raw_center = (ov.get("params") or {}).get("at")
        if box and isinstance(radius, (int, float)):
            cx, cy = ((float(raw_center[0]), float(raw_center[1])) if isinstance(raw_center, (list, tuple)) and len(raw_center) == 2
                      else ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
            required = max(math.hypot(x - cx, y - cy) for x in (box[0], box[2]) for y in (box[1], box[3]))
        else:
            required = 0
        if box and isinstance(radius, (int, float)) and radius + 1e-6 < required:
            bad_ring.append({"shot": mark["shot"], "region": mark["region"], "time": mark["time"], "message": "Vòng tròn chưa bao hết vùng được chỉ."})
    off, omitted = [], []
    drawn = 0
    shown_by_camera = 0
    notes = sb.get("compose_notes") or []
    # BRIEF-1 C.5: a request pairs only with a mark of its own moment, or of the shot whose time span holds the spoken word. Pairing a
    # request with a mark of the same region anywhere in the video called a mark drawn five minutes later "off the word" (Eligius v2,
    # m39 COIN_STACK at 256.4 s took the mark of s_m74 at 545.7 s). The nearest pairs are taken first, so two requests on one region
    # in one moment cannot swap their marks.
    def mark_belongs(mark, req):
        if mark["region"] != req["region"]:
            return False
        if mark.get("moment") is not None and mark.get("moment") == req["moment"]:
            return True
        span = mark.get("span")
        return span is not None and span[0] - 1e-6 <= req["time"] < span[1]

    pairs = sorted(((abs(m["time"] - req["time"]), ri, mi) for ri, req in enumerate(requests) for mi, m in enumerate(marks)
                    if mark_belongs(m, req)), key=lambda x: x[0])
    paired: dict[int, dict] = {}
    for _, ri, mi in pairs:
        if ri in paired or marks[mi]["used"]:
            continue
        marks[mi]["used"] = True
        paired[ri] = marks[mi]
    for ri, req in enumerate(requests):
        rule = req["rule"]
        req = {key: value for key, value in req.items() if key != "rule"}
        m = paired.get(ri)
        if m is not None:
            drawn += 1
            if abs(m["time"] - req["time"]) > tolerance + 1e-6:
                off.append({**req, "shot": m["shot"], "drawn_time": m["time"], "message": "Dấu chỉ lệch quá 0,8 giây so với từ được đọc."})
            continue
        if any(m["region"] == req["region"] and m["time"] <= req["time"] < m.get("end", m["time"]) for m in marks):
            drawn += 1
            continue
        # An edge placement is counted through the KEY-01 row, like other drawn labels.
        candidates = [n for n in notes if n.get("moment") == req["moment"] and n.get("region") == req["region"]
                      and n.get("rule", rule) == rule and n.get("reason") and n["reason"] != "edge"]
        reason = candidates[0]["reason"] if candidates else "unknown"
        if reason == "read" and any(region == req["region"] and left <= req["time"] < right for region, left, right in readings):
            drawn += 1
            continue
        if reason == "read":
            reason = "unknown"
        if rule == "C6" and reason in ("person", "fills") and current_ladder(req) != reason:
            reason = "unknown"
        if reason == "fills":
            shown_by_camera += 1
        omitted.append({**req, "reason": reason, "message": REASONS.get(reason, REASONS["unknown"]), "acceptable": reason in ("person", "fills")})
    for m in marks:
        if not m["used"]:
            off.append({"shot": m["shot"], "region": m["region"], "time": m["time"], "message": "Dấu chỉ không có từ tương ứng trong kịch bản."})
    counted_reasons = {"outside", "outside_frame", "no_space", "timing", "group", "device_overlap", "group_mixed_devices", "under_strip"}
    split = {reason: sum(item["reason"] == reason for item in omitted) for reason in sorted(counted_reasons)}
    failures = sum(split.values())
    return [
        {"key": "pointer_not_enclosing", "value": len(bad_ring), "target": 0, "ok": not bad_ring, "items": bad_ring},
        {"key": "pointer_off_word", "value": len(off), "target": 0, "ok": not off, "items": off},
        {"key": "pointers_asked_vs_drawn", "value": failures, "target": 0, "asked": len(requests),
         "drawn": drawn, "shown_by_camera": shown_by_camera, "split": split, "ok": failures == 0, "items": omitted},
    ]
