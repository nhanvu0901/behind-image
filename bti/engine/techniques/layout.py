"""Two-panel comparison (LAY-01) with a slide-in of the right panel and synchronised camera moves.

Lifted from build_v2.py split_shot.  Panels are `panel_w_px` x `panel_h_px` at `panel_y_px`; the left panel is matted
(`compose_matte`), the right one covers its panel.  Each side has its own camera (params camera_left / camera_right, keys in
source pixels of its own image).  The right panel slides in from the right edge over slide_s seconds starting
slide_delay_s (+0.05 s) after the shot start; the left caption appears at slide_delay_s, the right one 0.75 s later.
"""
from __future__ import annotations

from weakref import ref

import cv2
import numpy as np

from bti.media.contentbox import box_of
from ..base import BaseRenderer, View
from ..limits import CANVAS_H, MAX_DETAIL_ZOOM
from ..registry import technique
from ..vfx import Cam, backdrop, compose_matte, ease, font, put, ramp, ring, smoothstep, text_layer
from ..viewchecks import region_point_box
from .camera import _key, camera_keys, fit_zoom
from .labels import PlainCaption


@technique("LAY-01", "base")
class TwoPanel(BaseRenderer):
    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        self.kl, self.kr = self.slot_asset("left"), self.slot_asset("right")
        self.pw, self.ph, self.py = int(p["panel_w_px"]), int(p["panel_h_px"]), int(p["panel_y_px"])
        self.xl, self.xr = int(p["left_x_px"]), int(p["right_x_px"])
        wl, hl = ctx.asset_size(self.kl)
        wr, hr = ctx.asset_size(self.kr)
        kl = camera_keys(shot, ctx, "camera_left") or [(self.t0, wl / 2, hl / 2, 0.94 * self.ph / hl, "linear")]
        kr = camera_keys(shot, ctx, "camera_right") or [(self.t0, wr / 2, hr / 2, max(self.pw / wr, self.ph / hr), "linear")]
        self.camL, self.camR = Cam(kl), Cam(kr)
        W = ctx.w
        style = ctx.style.get("caption", {})

        def caption(side, panel_x, picture_x):
            title = p[f"caption_{side}"]
            by = p[f"caption_{side}_sub"]
            if p[f"caption_{side}_look"] == "plain":
                spec = ctx.bundle.param_defaults("X-ANN-02")
                geometry = {
                    "x_pct": min((panel_x + self.pw / 2) / W * 100, max(style.get("x_pct", spec["x_pct"]), picture_x / W * 100)),
                    "bottom_pct": style.get("bottom_pct", spec["bottom_pct"]),
                    "title_cap_pct": style.get("pair_title_cap_pct", spec["title_cap_pct"]),
                    "second_cap_pct": style.get("pair_second_cap_pct", spec["second_cap_pct"]),
                    "shadow": style.get("shadow", spec["shadow"]),
                }
                return PlainCaption(ctx, title, by, geometry, right_pct=(panel_x + self.pw) / W * 100)
            x, y = panel_x + self.pw // 2, self.py + self.ph + 52
            key = ("lay01cap", title, by, x, y, 30)
            return ctx.layer(key, lambda: text_layer(title, x, y, 30, "reg", 2, sub=by or None, subsize=26, w=W, h=ctx.h))

        cx, _, zoom = self.camL.at(self.t1)
        self.capL = caption("left", self.xl, self.xl + max(0, self.pw / 2 - cx * zoom))
        self.capR = caption("right", self.xr, self.xr)

    def view(self, t):
        cx, cy, z = self.camL.at(t)
        return View(cx, cy, z, self.ctx.image(self.kl), self.kl)

    def render(self, t):
        W, H, p = self.ctx.w, self.ctx.h, self.p
        pw, ph, py, xl, xr = self.pw, self.ph, self.py, self.xl, self.xr
        f = backdrop(W, H).copy()
        cx, cy, z = self.camL.at(t)
        put(f, xl, py, compose_matte(self.ctx.image(self.kl), cx, cy, z, pw, ph))
        t_slide = self.t0 + float(p["slide_delay_s"])
        together = p.get("entrance", "slide") == "together"
        sl = 1.0 if together else ease("out_cubic", (t - t_slide - .05) / float(p["slide_s"]))
        x = int(round(W + 10 - (W + 10 - xr) * sl))
        cx, cy, z = self.camR.at(t)
        right = self.ctx.image(self.kr).view(cx, cy, z, pw, ph)[0].astype(np.float32)
        put(f, x, py, right)
        self.capL.apply(f, 1.0 if together else ramp(t, t_slide, .2))
        self.capR.apply(f, 1.0 if together else ramp(t, t_slide + .75, .25))
        return f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = {p["name"]: p["default"] for p in spec["params"]}
        a, b = context.get("asset") or {}, context.get("asset_right") or {}
        ph = d["panel_h_px"]
        if a.get("w"):
            z = 0.94 * ph / a["h"]
            d["camera_left"] = [_key(0.0, a["w"] / 2, a["h"] / 2, z), _key(1.0, a["w"] / 2, a["h"] / 2, z)]
            d["caption_left"] = (a.get("title") or "").upper()
            d["caption_left_sub"] = ", ".join(x for x in (a.get("artist"), a.get("year")) if x).upper()
        if b.get("w"):
            z = max(d["panel_w_px"] / b["w"], ph / b["h"])
            d["camera_right"] = [_key(0.0, b["w"] / 2, b["h"] / 2, z), _key(1.0, b["w"] / 2, b["h"] / 2, z)]
            d["caption_right"] = (b.get("title") or "").upper()
            d["caption_right_sub"] = ", ".join(x for x in (b.get("artist"), b.get("year")) if x).upper()
        return d


LOCATOR_MAGNIFIER_ID = "X-LAY-02"


@technique(LOCATOR_MAGNIFIER_ID, "base")
class LocatorMagnifier(BaseRenderer):
    """A framed whole painting and a soft-edged, slowly enlarging detail."""

    DETAIL_PUSH = 0.06
    LOCATOR_BRIGHTNESS = 0.53
    DETAIL_WIDTH_SHARE = 0.50
    DETAIL_HEIGHT_SHARE = 0.66
    DETAIL_PADDING = 1.48

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        self.key = self.slot_asset()
        asset = ctx.asset(self.key)
        w, h = ctx.asset_size(self.key)
        self.painting = box_of(asset) or (0, 0, w, h)
        target = self.p["at"]
        self.target = region_point_box((asset.get("regions") or {}).get(target)) if isinstance(target, str) else None
        if isinstance(target, (list, tuple)):
            x, y = target
            self.target = (x, y, x, y)
        if self.target and (self.target[0] == self.target[2] or self.target[1] == self.target[3]):
            x, y = self.target[:2]
            radius = min(w, h) * 0.02
            self.target = (x - radius, y - radius, x + radius, y + radius)
        self.caption = " ".join(self.p["reading"].split())

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        return {"at": context.get("region"), "reading": ""}

    def _locator(self, img):
        W, H = self.ctx.w, self.ctx.h
        f = backdrop(W, H).copy()
        x0, y0, x1, y1 = self.painting
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        zoom = min(W * 0.39 / (x1 - x0), H * 0.78 / (y1 - y0))
        sx, sy = round(W * 0.225), H // 2
        pw, ph = max(1, round((x1 - x0) * zoom)), max(1, round((y1 - y0) * zoom))
        px, py = sx - pw // 2, sy - ph // 2
        cv2.rectangle(f, (px - 5, py - 5), (px + pw + 4, py + ph + 4), (37, 43, 53), -1)
        cv2.rectangle(f, (px - 5, py - 5), (px + pw + 4, py + ph + 4), (76, 88, 105), 1)
        picture = img.view(cx, cy, zoom, pw, ph)[0]
        put(f, px, py, picture * np.float32(self.LOCATOR_BRIGHTNESS))
        x0, y0, x1, y1 = self.target
        mx, my = img.to_screen((x0 + x1) / 2, (y0 + y1) / 2, cx, cy, zoom, pw, ph)
        radius = max(H * 0.009, 0.58 * max(x1 - x0, y1 - y0) * zoom)
        ring(f, px + mx, py + my, radius, 1, thick=2, color=(180, 214, 248))
        return f

    def _detail_geometry(self):
        W, H = self.ctx.w, self.ctx.h
        x0, y0, x1, y1 = self.target
        rw, rh = x1 - x0, y1 - y0
        max_w, max_h = W * self.DETAIL_WIDTH_SHARE, H * self.DETAIL_HEIGHT_SHARE
        zoom = self.detail_zoom(self.target, W, H)
        dw = round(min(max_w, max(max_w * 0.42, rw * zoom * self.DETAIL_PADDING)))
        dh = round(min(max_h, max(max_h * 0.40, rh * zoom * self.DETAIL_PADDING)))
        return dw, dh, (x0 + x1) / 2, (y0 + y1) / 2

    @classmethod
    def detail_zoom(cls, box, w, h, progress=0.0):
        rw, rh = box[2] - box[0], box[3] - box[1]
        fit = min(w * cls.DETAIL_WIDTH_SHARE / rw, h * cls.DETAIL_HEIGHT_SHARE / rh)
        return fit / cls.DETAIL_PADDING * (1 + cls.DETAIL_PUSH * ease("inout_sine", progress))

    @classmethod
    def has_detail_pixels(cls, box, w, h):
        return cls.detail_zoom(box, w, h, 1.0) <= MAX_DETAIL_ZOOM * h / CANVAS_H

    def render(self, t):
        W, H = self.ctx.w, self.ctx.h
        img = self.ctx.image(self.key)
        if not self.target or not self.has_detail_pixels(self.target, W, H):
            x0, y0, x1, y1 = self.painting
            return compose_matte(img, (x0 + x1) / 2, (y0 + y1) / 2,
                                 0.955 * min(W / (x1 - x0), H / (y1 - y0)), W, H)
        f = self.ctx.cached(("locator", ref(img), self.painting, self.target), lambda: self._locator(img)).copy()
        dw, dh, cx, cy = self._detail_geometry()
        zoom = self.detail_zoom(self.target, W, H, (t - self.t0) / (self.t1 - self.t0))
        detail, source_alpha, _ = img.view(cx, cy, zoom, dw, dh)

        def vignette():
            yy, xx = np.ogrid[-1:1:complex(0, dh), -1:1:complex(0, dw)]
            radius = np.sqrt(xx ** 4 + yy ** 4)
            return smoothstep((1 - radius) / 0.42).astype(np.float32)

        feather = self.ctx.cached(("locator-vignette", dw, dh), vignette)
        dx = round(W * 0.715 - dw / 2)
        dy = round(H * (0.46 if self.caption else 0.50) - dh / 2)
        put(f, dx, dy, detail, source_alpha * feather[:, :, None])
        if self.caption:
            size = round(H * 0.045)
            width = font("eb_italic", size).getlength(self.caption)
            size = max(1, min(size, int(size * W * 0.49 / max(1, width))))
            x, y = dx + dw // 2, dy + dh + round(H * 0.048)
            key = ("locator-reading", self.caption, x, y, size, W, H)
            layer = self.ctx.layer(key, lambda: text_layer(self.caption, x, y, size, "eb_italic", 0, w=W, h=H))
            layer.apply(f)
        return f
