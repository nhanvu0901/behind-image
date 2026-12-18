"""The program's final, silent channel card on the settled closing view."""
from __future__ import annotations

from copy import deepcopy
import math

SHOT_ID = "program_end_screen"
DEFAULT_SECONDS = 7.0
NAME_Y_PCT = 20.0


def settings(value=None):
    value = value if isinstance(value, dict) else {}
    enabled = value.get("enabled", True)
    seconds = value.get("duration_s", DEFAULT_SECONDS)
    if not isinstance(enabled, bool):
        raise ValueError("end_screen.enabled must be a boolean")
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds) or not 5 <= seconds <= 20):
        raise ValueError("end_screen.duration_s must be between 5 and 20")
    return {"enabled": enabled, "duration_s": float(seconds)}


def narration_end(timing):
    """The aligned final word, before the voice assembler's trailing silence."""
    if not timing.words:
        return timing.duration
    end = timing.words[-1].get("e")
    if not isinstance(end, (int, float)) or not math.isfinite(end) or end <= timing.words[-1]["s"]:
        return timing.duration
    return min(timing.duration, float(end))


def is_enabled(board):
    return "end_screen" in board and settings(board["end_screen"])["enabled"]


def shot_of(board):
    shots = board.get("shots") or []
    if shots and isinstance(shots[-1], dict) and shots[-1].get("id") == SHOT_ID:
        return shots[-1]
    return None


def without_shot(board):
    """A view of the narration timeline, for scoring and identity application."""
    shot = shot_of(board)
    if shot is None:
        return board
    return {**board, "shots": board["shots"][:-1], "end": deepcopy(shot["start"])}


def append(board, bundle, timing):
    """Append after composition/identity, using the actual channel card's look and final camera."""
    from bti.identity import chosen_style, read
    from bti.engine.viewchecks import camera_at

    config = settings(board.get("end_screen"))
    board["end_screen"] = config
    if not config["enabled"] or not board.get("shots"):
        return
    close = board["shots"][-1]
    image = close.get("slots", {}).get("image")
    keys = close.get("params", {}).get("camera")
    cfg = read(bundle.style)
    if not image or not keys or cfg is None:
        return
    start = timing.resolve(close["start"])
    end = timing.resolve(board["end"])
    pose = camera_at([(timing.resolve(k["at"], start, end), k["cx"], k["cy"], k["zoom"],
                       k.get("ease", "linear")) for k in keys], end)
    brand = next((s for s in board["shots"] if cfg.is_family(s.get("technique"), "brand")), None)
    if brand is None:
        style = cfg.style(chosen_style(board, bundle.style) or cfg.default_style)
        tid = style.brand
        params = {**bundle.param_defaults(tid), **style.brand_params, "text": cfg.channel_name}
    else:
        tid = brand["technique"]
        params = {**bundle.param_defaults(tid), **deepcopy(brand.get("params") or {})}
    params["camera"] = [{"at": {"rel": 0.0}, "cx": pose[0], "cy": pose[1], "zoom": pose[2], "ease": "linear"}]
    params["shadow"] = close.get("params", {}).get("shadow", True)
    for name in ("title", "subtitle"):
        if name in params:
            params[name] = ""
    for name in ("y_pct", "y_alone_pct"):
        if name in params:
            params[name] = NAME_Y_PCT
    params["cap_pct"] = min(params["cap_pct"], 8.0)
    if "sweep_s" in params:
        params.update(dim_s=0.6, sweep_delay_s=0.4, sweep_s=1.6)
    if "fade_out_s" in params:
        params.update(ramp_in_s=0.6, text_in_delay_s=0.4, fade_in_s=0.8, fade_out_s=0.0)
    board["shots"].append({"id": SHOT_ID, "start": {"t": end}, "technique": tid,
                           "slots": {"image": deepcopy(image)}, "params": params,
                           "intent": "establish", "source": "identity", "locked": False,
                           "transition_in": None, "overlays": [], "note": "end screen"})
    board["end"] = {"t": round(end + config["duration_s"], 6), "fade_s": 0.0}
