"""Camera family over the designed matte: CAM-01, 03, 04, 05, STATIC-01 (matte hold) and X-LAY-01 (context still).

All of them are one renderer: a keyframed virtual camera (param `camera`) looking at the shot's image on the
backdrop with a soft shadow.  The ids differ in their *default camera* (see `default_params`) and in intent.
Lifted from build_v2.py `painting_shot` / `still_shot` and vfx.Cam / compose_matte.
"""
from __future__ import annotations

from ..base import BaseRenderer, View
from ..limits import MAX_DETAIL_ZOOM
from ..registry import technique
from ..vfx import Cam, compose_matte

CANVAS_W, CANVAS_H = 1920, 1080
NARROW_STILL_MIN_WIDTH_SHARE = 0.33


def camera_keys(shot: dict, ctx, name="camera"):
    """[(t, cx, cy, zoom, ease)] in absolute seconds from the shot's camera param (anchors already resolved)."""
    keys = (shot.get("params") or {}).get(name)
    if not keys:
        return None
    out = []
    for k in keys:
        out.append((ctx.t(k["at"], shot), float(k["cx"]), float(k["cy"]), min(float(k["zoom"]), MAX_DETAIL_ZOOM), k.get("ease", "linear")))
    return out


def fit_zoom(h: float, pct: float = 95.5, canvas_h: int = CANVAS_H) -> float:
    """Zoom at which the whole asset height is `pct` % of the frame (STATIC-01 painting_height_pct)."""
    return pct / 100.0 * canvas_h / h


def _focus_point(context: dict, asset: dict):
    f = context.get("focus")
    if isinstance(f, str):
        r = (asset.get("regions") or {}).get(f)
        if r:
            return float(r["x"]), float(r["y"])
    elif isinstance(f, (list, tuple)) and len(f) == 2:
        return float(f[0]), float(f[1])
    return asset["w"] / 2.0, asset["h"] / 2.0


def _key(rel, cx, cy, z, ease="linear"):
    return {"at": {"rel": rel}, "cx": round(cx, 2), "cy": round(cy, 2), "zoom": round(z, 5), "ease": ease}


@technique("STATIC-01", "base")
@technique("CAM-01", "base")
@technique("CAM-03", "base")
@technique("CAM-04", "base")
@technique("CAM-05", "base")
@technique("X-LAY-01", "base")
class MatteShot(BaseRenderer):
    """Image on the matte with a keyframed camera. params: camera (list of keys), shadow (bool)."""

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        self.key = self.slot_asset("image")
        keys = camera_keys(shot, ctx)
        if keys is None:                               # no camera given: static, whole image fitted
            w, h = ctx.asset_size(self.key)
            keys = [(self.t0, w / 2.0, h / 2.0, fit_zoom(h), "linear")]
        self.cam = Cam(keys)

    def view(self, t):
        cx, cy, z = self.cam.at(t)
        return View(cx, cy, z, self.ctx.image(self.key), self.key)

    def render(self, t, *, allow_u8=False):
        v = self.view(t)
        return compose_matte(v.img, v.cx, v.cy, v.z, self.ctx.w, self.ctx.h, shadow=bool(self.p["shadow"]),
                             allow_u8=allow_u8)

    def render_at_camera(self, t, camera_time):
        return self.render(camera_time)

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        asset = context.get("asset") or {}
        if not asset.get("w") or not asset.get("h"):
            return {p["name"]: p["default"] for p in spec["params"]}
        w, h = float(asset["w"]), float(asset["h"])
        pct = 95.5
        for p in (bundle.by_id.get("STATIC-01") or {}).get("params", []):
            if p["name"] == "painting_height_pct":
                pct = p["default"]
        fit = fit_zoom(h, pct)
        cx0, cy0 = _focus_point(context, asset)
        cur = context.get("camera") or {}
        z_now = cur.get("zoom")
        pre = lambda name, field, d: ((bundle.sv("camera_presets", name) or {}).get(field, d))
        if tid == "X-LAY-01":                          # context still: fill height on narrow tall stills, frame a named region when provided
            from .. import viewchecks as VC
            from bti.media import contentbox as CB
            pbox = CB.clean(asset.get("content_box"), w, h) or (0.0, 0.0, w, h)
            bw = max(1.0, pbox[2] - pbox[0])
            bh = max(1.0, pbox[3] - pbox[1])
            bcx, bcy = 0.5 * (pbox[0] + pbox[2]), 0.5 * (pbox[1] + pbox[3])
            z_cap = VC.sharp_limit(w, h)
            z_height = CANVAS_H / bh
            reg_name = context.get("region") or (context.get("focus") if isinstance(context.get("focus"), str) else None)
            reg = (asset.get("regions") or {}).get(reg_name) if isinstance(reg_name, str) else None
            rbox = VC.region_point_box(reg) if isinstance(reg, dict) else None
            if rbox is not None:
                rx0, ry0, rx1, ry1 = max(rbox[0], pbox[0]), max(rbox[1], pbox[1]), min(rbox[2], pbox[2]), min(rbox[3], pbox[3])
                if rx1 <= rx0 or ry1 <= ry0:
                    rx0, ry0, rx1, ry1 = rbox
                rw, rh = max(1.0, rx1 - rx0), max(1.0, ry1 - ry0)
                rcx, rcy = 0.5 * (rx0 + rx1), 0.5 * (ry0 + ry1)
                z_reg = min(0.75 * CANVAS_W / rw, 0.75 * CANVAS_H / rh) if (reg.get("rx") or reg.get("ry")) else max(z_height, VC.cover_zoom(w, h, pbox))
                z0 = max(min(z_cap, z_height), min(z_cap, z_reg))
                cx0, cy0, z0 = VC.fit_frame_to_box(rcx, rcy, z0, w, h, pbox, z_cap=z_cap)
                cx1, cy1, z1 = VC.fit_frame_to_box(rcx, rcy, min(z_cap, z0 * 1.06), w, h, pbox, z_cap=z_cap)
                keys = [_key(0.0, cx0, cy0, z0), _key(1.0, cx1, cy1, z1)]
            else:
                z_94 = 0.94 * CANVAS_H / bh
                width_share = (bw * z_94) / CANVAS_W
                if width_share < NARROW_STILL_MIN_WIDTH_SHARE:
                    z0 = min(z_cap, z_height)
                    z1 = min(z_cap, z0 * 1.06)
                    keys = [_key(0.0, bcx, bcy, z0), _key(1.0, bcx, bcy, z1)]
                else:
                    keys = [_key(0.0, bcx, bcy, z_94), _key(1.0, bcx, bcy, z_94 * 1.06)]
        elif tid == "CAM-01":                          # push in
            z0 = z_now or fit
            keys = [_key(0.0, cx0, cy0, z0), _key(1.0, cx0, cy0, z0 * pre("excerpt_push_in", "zoom_in_ratio", 1.142))]
        elif tid == "CAM-03":                          # pull back
            r = pre("excerpt_pull_back", "zoom_out_ratio", 1.312)
            keys = [_key(0.0, cx0, cy0, (z_now or fit * r), "in_quad"), _key(1.0, w / 2, h / 2, fit)]
        elif tid == "CAM-04":                          # pan up
            z = max(fit, 1920.0 / w)
            ext = pre("excerpt_pan_up", "extent_pct_height", 16.6) / 100.0 * CANVAS_H / z
            keys = [_key(0.0, cx0, cy0 + ext / 2, z), _key(1.0, cx0, cy0 - ext / 2, z)]
        elif tid == "CAM-05":              # zoom and shift
            z0 = z_now or fit
            r = pre("excerpt_zoom_shift", "zoom_in_ratio", 1.51)
            z1 = z0 * r
            if context.get("focus") is not None:
                ex, ey = cx0, cy0
            else:
                ex = w / 2 + pre("excerpt_zoom_shift", "shift_pct_width", 15) / 100.0 * CANVAS_W / z1
                ey = h / 2 + pre("excerpt_zoom_shift", "shift_pct_height", 14) / 100.0 * CANVAS_H / z1
            keys = [_key(0.0, w / 2, h / 2, z0), _key(1.0, ex, ey, z1)]
        else:                                          # STATIC-01: matte hold with a slow drift
            keys = [_key(0.0, w / 2, h / 2, fit * 0.97), _key(1.0, w / 2, h / 2, fit * 1.04)]
        return {"camera": keys, "shadow": True}
