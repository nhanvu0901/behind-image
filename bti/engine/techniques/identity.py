"""Channel identity "Raking Light" (family ID): the opening, the channel-name beat and the chapter marks, in two styles.

Style `raking` ("Vệt sáng quét"): a soft band of light sweeps over the dimmed picture and writes the text.
    ID-OPEN-01   overlay  raking reveal of the shot under it (the opening)
    ID-LABEL-01  overlay  two-line artwork label without a strip
    ID-BRAND-01  base     channel name written by the band
    ID-BRAND-03  base     channel name written by the band, then a second sweep writes the video's title and a small line under it
    ID-MARK-01   base     chapter mark written by the band
Style `dim` ("Tối lại, hiện tên"): the picture dims and a line of text fades in.
    ID-OPEN-02   overlay  dim and name (the opening)
    ID-BRAND-02  base     channel name on the dimmed picture
    ID-MARK-02   base     chapter mark on the dimmed picture
Design and numbers: docs/design/2026-11-18-identity-raking-light.md (sections 2 to 4); moving mock-ups: docs/design/2026-11-18-d13-identity-mock.html.

Rules shared by all eight (the ids are not consecutive: ID-BRAND-03 came later, beside ID-BRAND-01, which it leaves as it was):
  * Times in the params are NOMINAL seconds from the start of the element (the overlay, or the shot for a base technique). When the
    element is shorter than its nominal length every time is scaled by (actual length / nominal length); a longer element keeps the
    nominal times and holds its last state (the brand beats), or ends plain (opening, marks). An element is meant to be >= 1.5 s.
  * The picture of a base technique is drawn exactly as CAM-01 draws it (the class derives from `MatteShot`), so `view()` returns the
    camera and overlays work on top of it. The light and the text are applied after the picture.
  * Light is brightness: the frame is multiplied by a gain (see `vfx.Band`); nothing is ever drawn as a box, strip or flat ground.
  * Text sizes are CAP HEIGHTS in percent of the frame height; the font size comes from the real metrics of the bundled EB Garamond
    (`vfx.cap_ratio`). A line wider than `max_width_pct` is made smaller until it fits (one line, always).
  * "Revealed by the band": the opacity of the text at a pixel is the largest value the band's mask has had there so far; for a band
    that moves in one direction at constant speed that is `Band.reveal` (1 behind the centre line, the band's own shoulder ahead of
    it), so a frame is a pure function of time and frames can be drawn in any order.
"""
from __future__ import annotations

import math
import os
import struct
import threading
from typing import NamedTuple

import cv2
import numpy as np
from PIL import Image, ImageDraw

from bti.media import contentbox as CB
from bti.identity.end_screen import SHOT_ID, NAME_Y_PCT

from .. import vfx
from ..base import OverlayRenderer
from ..registry import technique
from ..vfx import Band, composite_layer_masked
from .camera import MatteShot, fit_zoom

INK = (244, 239, 228)            # the video ink of the mock-up, #f4efe4 (RGB)
SHADOW_ALPHA = 0.6               # soft shadow behind every line of text (mock-up: 0 0 .9cqw rgba(0,0,0,.6))
SHADOW_SIGMA = 0.0045            # Gaussian sigma of that shadow, as a fraction of the canvas width (0.9cqw blur radius / 2)
MAX_LINE_W_PCT = 88.0            # a line of text is never wider than this share of the frame: it is made smaller instead (never wrapped)
TITLE_CAP_FLOOR = 1.8           # percent of canvas height
SUB_CAP_FLOOR = 1.5
TITLE_MAX_W_PCT = 84.0           # ID-BRAND-03: the title and the small line under it keep a margin of 8 % of the width on each side (a longer line is made smaller)


# ----------------------------------------------------------------------------- timeline helpers
def ramp01(x, a, d):
    """Linear progress of `x` over [a, a + d], clamped to 0..1 (a step at `a` when d <= 0)."""
    if d <= 0:
        return 1.0 if x >= a else 0.0
    return min(max((x - a) / d, 0.0), 1.0)


def ss01(x, a, d):
    """The same with a smoothstep curve (the mock-up's `kf(..., smooth)`)."""
    s = ramp01(x, a, d)
    return s * s * (3.0 - 2.0 * s)


def time_scale(actual, nominal):
    """Factor applied to every nominal time: actual / nominal when the element is shorter than its nominal length, else 1."""
    if nominal > 0 and actual > 0:
        return min(1.0, actual / nominal)
    return 1.0


def fade_window(tau, t_in, d_in, t_out, d_out):
    """Text opacity 0..1..0 with the appear ease (vfx.APPEAR_EASE): in over [t_in, t_in + d_in], out over [t_out, t_out + d_out]."""
    return vfx.appear(tau, t_in, d_in) * (1.0 - vfx.appear(tau, t_out, d_out))


# ----------------------------------------------------------------------------- pair kerning (ID-BRAND-03's title)
# The bundled faces keep their kerning in the GPOS table; Pillow's basic layout (the only one on the server: no libraqm) reads only the old
# `kern` table, so "Wa" in the italic face came out with a gap. `_Kerning` reads the pair adjustments of the face's `kern` feature with the
# standard library; a face that cannot be read simply gets no kerning (never an error).
_U16, _I16, _U32 = struct.Struct(">H"), struct.Struct(">h"), struct.Struct(">I")


def _u16(d, o):
    return _U16.unpack_from(d, o)[0]


def _i16(d, o):
    return _I16.unpack_from(d, o)[0]


def _u32(d, o):
    return _U32.unpack_from(d, o)[0]


class _Kerning:
    """Horizontal pair adjustments of a TrueType face (GPOS pair adjustment lookups of the `kern` feature, formats 1 and 2, also behind an
    extension lookup). `pair(a, b)` is the adjustment between two characters in font units (negative: closer), 0 for anything unknown."""

    def __init__(self, d):
        self.d = d
        n = _u16(d, 4)
        tb = {d[12 + 16 * i:16 + 16 * i].decode("latin-1"): _u32(d, 20 + 16 * i) for i in range(n)}
        self.upem = _u16(d, tb["head"] + 18)
        self._cmap = self._read_cmap(tb["cmap"])
        self._glyphs = {}
        self._sets = {}
        self.lookups = self._read_lookups(tb["GPOS"])

    def _read_cmap(self, off):
        d = self.d
        best = None
        for want in ((3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0)):
            for i in range(_u16(d, off + 2)):
                if (_u16(d, off + 4 + 8 * i), _u16(d, off + 6 + 8 * i)) == want:
                    best = off + _u32(d, off + 8 + 8 * i)
                    break
            if best is not None:
                break
        if best is None:
            raise ValueError("no usable cmap")
        fmt = _u16(d, best)
        if fmt == 4:
            segx2 = _u16(d, best + 6)
            ends = best + 14
            starts = ends + segx2 + 2
            deltas = starts + segx2
            ranges = deltas + segx2
            return (4, [(_u16(d, ends + 2 * i), _u16(d, starts + 2 * i), _i16(d, deltas + 2 * i), _u16(d, ranges + 2 * i), ranges + 2 * i)
                        for i in range(segx2 // 2)])
        if fmt == 12:
            return (12, [(_u32(d, best + 16 + 12 * i), _u32(d, best + 20 + 12 * i), _u32(d, best + 24 + 12 * i)) for i in range(_u32(d, best + 12))])
        raise ValueError("cmap format %d" % fmt)

    def glyph(self, ch):
        c = ord(ch)
        if c in self._glyphs:
            return self._glyphs[c]
        d, g = self.d, 0
        fmt, segs = self._cmap
        if fmt == 4:
            for e, st, dl, ro, rpos in segs:
                if st <= c <= e:
                    if ro == 0:
                        g = (c + dl) & 0xFFFF
                    else:
                        g = _u16(d, rpos + ro + 2 * (c - st))
                        g = (g + dl) & 0xFFFF if g else 0
                    break
        else:
            for st, e, g0 in segs:
                if st <= c <= e:
                    g = g0 + c - st
                    break
        self._glyphs[c] = g
        return g

    def _coverage(self, o):
        d = self.d
        out = {}
        if _u16(d, o) == 1:
            for i in range(_u16(d, o + 2)):
                out[_u16(d, o + 4 + 2 * i)] = i
        else:
            for i in range(_u16(d, o + 2)):
                st, e, si = _u16(d, o + 4 + 6 * i), _u16(d, o + 6 + 6 * i), _u16(d, o + 8 + 6 * i)
                for g in range(st, e + 1):
                    out[g] = si + g - st
        return out

    def _classdef(self, o):
        d = self.d
        out = {}
        if _u16(d, o) == 1:
            first = _u16(d, o + 2)
            for i in range(_u16(d, o + 4)):
                out[first + i] = _u16(d, o + 6 + 2 * i)
        else:
            for i in range(_u16(d, o + 2)):
                st, e, c = _u16(d, o + 4 + 6 * i), _u16(d, o + 6 + 6 * i), _u16(d, o + 8 + 6 * i)
                for g in range(st, e + 1):
                    out[g] = c
        return out

    def _read_lookups(self, g):
        d = self.d
        feature_list, lookup_list = g + _u16(d, g + 6), g + _u16(d, g + 8)
        wanted = []
        for i in range(_u16(d, feature_list)):
            if d[feature_list + 2 + 6 * i:feature_list + 6 + 6 * i] == b"kern":
                fo = feature_list + _u16(d, feature_list + 6 + 6 * i)
                wanted += [_u16(d, fo + 4 + 2 * k) for k in range(_u16(d, fo + 2))]
        out = []
        for idx in sorted(set(wanted)):
            lo = lookup_list + _u16(d, lookup_list + 2 + 2 * idx)
            ltype, subs = _u16(d, lo), []
            for k in range(_u16(d, lo + 4)):
                so = lo + _u16(d, lo + 6 + 2 * k)
                t = ltype
                if ltype == 9:                                       # an extension lookup: the real subtable is behind a 32-bit offset
                    t, so = _u16(d, so + 2), so + _u32(d, so + 4)
                if t != 2:
                    continue
                fmt, v1, v2 = _u16(d, so), _u16(d, so + 4), _u16(d, so + 6)
                cov = self._coverage(so + _u16(d, so + 2))
                if fmt == 1:
                    subs.append((1, cov, v1, v2, so, None, None, 0))
                elif fmt == 2:
                    subs.append((2, cov, v1, v2, so, self._classdef(so + _u16(d, so + 8)), self._classdef(so + _u16(d, so + 10)), _u16(d, so + 14)))
            if subs:
                out.append(subs)
        return out

    @staticmethod
    def _size(fmt):
        return 2 * bin(fmt & 0xFF).count("1")

    def _xadvance(self, o, fmt):
        """XAdvance of the value record at `o` (0 when the value format has none)."""
        return _i16(self.d, o + 2 * bin(fmt & 3).count("1")) if fmt & 4 else 0

    def _value(self, sub, g1, g2):
        fmt, cov, v1, v2, so, cd1, cd2, c2n = sub
        if g1 not in cov:
            return None
        d = self.d
        rec = self._size(v1) + self._size(v2)
        if fmt == 1:
            key = (so, g1)
            if key not in self._sets:
                ps = so + _u16(d, so + 10 + 2 * cov[g1])
                self._sets[key] = {_u16(d, ps + 2 + (2 + rec) * i): ps + 2 + (2 + rec) * i + 2 for i in range(_u16(d, ps))}
            at = self._sets[key].get(g2)
            return None if at is None else self._xadvance(at, v1)
        return self._xadvance(so + 16 + (cd1.get(g1, 0) * c2n + cd2.get(g2, 0)) * rec, v1)

    def pair(self, a, b):
        g1, g2 = self.glyph(a), self.glyph(b)
        if not g1 or not g2:
            return 0
        total = 0
        for subs in self.lookups:
            for sub in subs:
                v = self._value(sub, g1, g2)
                if v is not None:                                    # the first subtable of a lookup that knows the pair decides
                    total += v
                    break
        return total


_KERNING = {}
_KERNING_LOCK = threading.Lock()


def _kerning(kind):
    """The `_Kerning` of a bundled face, or None when the face has none or cannot be read (read once per file, then kept)."""
    try:
        path = vfx.bundled_font_path(kind)
    except KeyError:                                                     # not a bundled face
        return None
    key = (kind, str(path))
    with _KERNING_LOCK:
        if key not in _KERNING:
            try:
                _KERNING[key] = _Kerning(path.read_bytes())
            except Exception:                                            # noqa: BLE001 - a face that cannot be read is set without kerning
                _KERNING[key] = None
        return _KERNING[key]


# ----------------------------------------------------------------------------- text
def _build_ink(W, H, text, kind, cap_pct, tracking_pct, baseline_pct, centre_pct, x_pct, align, max_w_pct, shadow, kern, min_cap_pct, strong_shadow=False):
    """One line of text (ink and a soft shadow) as a canvas-positioned `vfx.Layer`. `kern`: a sentence (no tracking) is set glyph by glyph with
    the pair kerning of its face."""
    fit = _measure_glyph_line(text, kind, cap_pct, tracking_pct, max_w_pct, W, H, kern=kern, min_cap_pct=min_cap_pct)
    if fit is None:
        return None
    ft, trk, adv, width, size, ratio = fit
    asc, desc = ft.getmetrics()
    sigma = SHADOW_SIGMA * W
    m = int(4 * sigma) + 3                           # room for the shadow around the ink
    pad_x = m + int(size * 0.15)                     # and for the overhang of italic letters
    img = Image.new("L", (int(math.ceil(width)) + 2 * pad_x, asc + desc + 2 * m), 0)
    d = ImageDraw.Draw(img)
    base_y = m + asc
    if adv is None:
        d.text((pad_x, base_y), text, font=ft, fill=255, anchor="ls")
    else:
        x = float(pad_x)
        for c, a in zip(text, adv):
            d.text((x, base_y), c, font=ft, fill=255, anchor="ls")
            x += a + trk
    a = np.asarray(img, np.float32) / 255.0
    if shadow:
        sh = _two_tier_glyph_shadow(a, W) if strong_shadow else cv2.GaussianBlur(a, (0, 0), sigma) * SHADOW_ALPHA
    else:
        sh = np.zeros_like(a)
    out_a = a + sh * (1.0 - a)
    ratio_a = np.divide(a, out_a, out=np.zeros_like(a), where=out_a > 1e-6)
    rgba = np.empty(a.shape + (4,), np.uint8)
    for i, c in enumerate(INK):
        rgba[:, :, i] = np.clip(c * ratio_a + 0.5, 0, 255)
    rgba[:, :, 3] = np.clip(out_a * 255.0 + 0.5, 0, 255)
    cap_actual = size * ratio
    baseline = baseline_pct / 100.0 * H if centre_pct is None else centre_pct / 100.0 * H + cap_actual / 2.0
    left = x_pct / 100.0 * W - (width / 2.0 if align == "center" else 0.0)
    return vfx.Layer(rgba, int(round(left)) - pad_x, int(round(baseline)) - base_y)


def ink_layer(ctx, text, kind, cap_pct, tracking_pct=0.0, *, baseline_pct=None, centre_pct=None, x_pct=50.0, align="center",
              max_w_pct=MAX_LINE_W_PCT, shadow=True, kern=False, min_cap_pct=None, strong_shadow=False):
    """Cached one-line layer. A line that cannot fit at `min_cap_pct` returns None, as does an empty line.
    The cap height is `cap_pct` % of the frame height; the line
    is centred (or left aligned) at `x_pct` % of the width and sits with the middle of its capitals at `centre_pct` % of the height
    (or its baseline at `baseline_pct`). `kern` sets a sentence glyph by glyph with its face's pair kerning (off for every older technique). The cache
    key holds every input."""
    if not isinstance(text, str) or not text.strip():
        return None
    key = ("idtext", text, kind, float(cap_pct), float(tracking_pct), baseline_pct, centre_pct, float(x_pct), align, float(max_w_pct), bool(shadow), bool(kern), min_cap_pct, bool(strong_shadow))
    return ctx.layer(key, lambda: _build_ink(ctx.w, ctx.h, text, kind, float(cap_pct), float(tracking_pct), baseline_pct, centre_pct,
                                             float(x_pct), align, float(max_w_pct), bool(shadow), bool(kern), min_cap_pct, bool(strong_shadow)))


def _measure_glyph_line(text, kind, cap_pct, tracking_pct, max_w_pct, W, H, *, kern=True, min_cap_pct=None):
    """Measure at the largest fitting size, or return None if the requested floor still overflows."""
    ratio = vfx.cap_ratio(kind)
    size = max(6, int(round(cap_pct / 100.0 * H / ratio)))
    max_w = max_w_pct / 100.0 * W

    def measure(sz):
        ft = vfx.font(kind, sz)
        trk = tracking_pct / 100.0 * sz
        if trk > 0:
            adv = [ft.getlength(c) for c in text]
            return ft, trk, adv, sum(adv) + trk * (len(text) - 1)
        if kern:
            k = _kerning(kind)
            if k is not None:
                adv = [ft.getlength(c) for c in text]
                for i in range(len(text) - 1):
                    adv[i] += k.pair(text[i], text[i + 1]) * sz / k.upem
                return ft, 0.0, adv, sum(adv)
        return ft, 0.0, None, ft.getlength(text)

    floor = min(size, max(6, int(round((min_cap_pct or 0.0) / 100.0 * H / ratio))))
    ft, trk, adv, width = measure(size)
    if width > max_w > 0:
        size = max(floor, min(size - 1, int(size * max_w / width)))
        ft, trk, adv, width = measure(size)
        while width > max_w and size > floor:
            size -= 1
            ft, trk, adv, width = measure(size)
    if min_cap_pct is not None and width > max_w:
        return None
    return ft, trk, adv, width, size, ratio


def _two_tier_glyph_shadow(a: np.ndarray, W: int) -> np.ndarray:
    """Two-tier dark glyph halo + soft drop shadow keeping #F1EADB legible over bright (~240/255) paintings without any box or strip."""
    s_tight = max(1.0, 0.0014 * W)
    s_wide = max(2.0, 0.0042 * W)
    dy = max(1, int(round(0.0011 * W)))
    a_drop = np.zeros_like(a)
    a_drop[dy:, :] = a[:-dy, :]
    sh1 = cv2.GaussianBlur(a, (0, 0), s_tight) * 0.78
    sh2 = cv2.GaussianBlur(a_drop, (0, 0), s_wide) * 0.62
    return np.clip(1.0 - (1.0 - sh1) * (1.0 - sh2), 0.0, 0.90).astype(np.float32)


def _build_raking_ink(W, H, text, kind, cap_pct, tracking_pct, centre_pct, x_pct, max_w_pct, shadow, kern, min_cap_pct):
    """Build a static one-line raking title/subtitle `vfx.Layer` with boosted glyph-hugging optical contrast."""
    fit = _measure_glyph_line(text, kind, cap_pct, tracking_pct, max_w_pct, W, H, kern=kern, min_cap_pct=min_cap_pct)
    if fit is None:
        return None
    ft, trk, adv, width, size, ratio = fit
    asc, desc = ft.getmetrics()
    sigma = max(2.0, 0.0042 * W)
    m = int(4 * sigma) + 4
    pad_x = m + int(size * 0.15)
    img = Image.new("L", (int(math.ceil(width)) + 2 * pad_x, asc + desc + 2 * m), 0)
    d = ImageDraw.Draw(img)
    base_y = m + asc
    if adv is None:
        d.text((pad_x, base_y), text, font=ft, fill=255, anchor="ls")
    else:
        x = float(pad_x)
        for c, a in zip(text, adv):
            d.text((x, base_y), c, font=ft, fill=255, anchor="ls")
            x += a + trk
    a = np.asarray(img, np.float32) / 255.0
    sh = _two_tier_glyph_shadow(a, W) if shadow else np.zeros_like(a)
    out_a = a + sh * (1.0 - a)
    ratio_a = np.divide(a, out_a, out=np.zeros_like(a), where=out_a > 1e-6)
    rgba = np.empty(a.shape + (4,), np.uint8)
    for i, c in enumerate(INK):
        rgba[:, :, i] = np.clip(c * ratio_a + 0.5, 0, 255)
    rgba[:, :, 3] = np.clip(out_a * 255.0 + 0.5, 0, 255)
    cap_actual = size * ratio
    baseline = centre_pct / 100.0 * H + cap_actual / 2.0
    left = x_pct / 100.0 * W - width / 2.0
    return vfx.Layer(rgba, int(round(left)) - pad_x, int(round(baseline)) - base_y)


def _raking_ink_layer(ctx, text, kind, cap_pct, tracking_pct, centre_pct, x_pct=50.0, max_w_pct=TITLE_MAX_W_PCT, shadow=True, kern=True, min_cap_pct=None):
    if not isinstance(text, str) or not text.strip():
        return None
    key = ("idraketext", text, kind, float(cap_pct), float(tracking_pct), float(centre_pct), float(x_pct), float(max_w_pct), bool(shadow), bool(kern), min_cap_pct)
    return ctx.layer(key, lambda: _build_raking_ink(ctx.w, ctx.h, text, kind, float(cap_pct), float(tracking_pct),
                                                    float(centre_pct), float(x_pct), float(max_w_pct), bool(shadow), bool(kern), min_cap_pct))


def _unfitted_lines(params, fields, layers):
    return [field for field, layer in zip(fields, layers)
            if layer is None and isinstance(params[field], str) and params[field].strip()]


def _asset_texts(context):
    from bti.identity.artwork import asset_title

    a = context.get("asset") or {}
    artist, year = context.get("artist") or a.get("artist"), context.get("year") or a.get("year")
    title = context.get("title") or asset_title(a, artist=str(artist or ""), year=str(year or ""))
    return title, artist, (str(year) if year else None)


def _camera_default(context):
    """Whole picture at the fitted size with a 3 % push over the element (the applier writes its own keys; this is for a hand pick)."""
    a = context.get("asset") or {}
    if not a.get("w") or not a.get("h"):
        return None
    w, h = float(a["w"]), float(a["h"])
    cur = context.get("camera") or {}
    z0 = float(cur.get("zoom") or fit_zoom(h))
    cx, cy = float(cur.get("cx", w / 2.0)), float(cur.get("cy", h / 2.0))
    key = lambda rel, z: {"at": {"rel": rel}, "cx": round(cx, 2), "cy": round(cy, 2), "zoom": round(z, 5), "ease": "linear"}
    return [key(0.0, z0), key(1.0, z0 * 1.03)]


# ----------------------------------------------------------------------------- overlays
@technique("ID-OPEN-01", "overlay")
class OpenRaking(OverlayRenderer):
    """The opening, style raking: black, the picture rises to `floor`, a band of light travels across and leaves the picture at `wake`
    behind it, then the whole picture rises to 100 %. The camera of the shot is not touched; this overlay only changes light.

    Nominal timeline (s from the overlay start): black until black_s, rise to `floor` over rise_s, band from sweep_start_s for sweep_s,
    release over release_s from the end of the sweep. Nominal length = sweep_start_s + sweep_s + release_s (9.0 by default); a shorter
    overlay scales every time. Before the overlay starts and after it ends the picture is plain."""

    def __init__(self, tid, ov, shot_r, ctx):
        super().__init__(tid, ov, shot_r, ctx)
        p = self.p
        self.band = Band(ctx.w, ctx.h, p["band_width_pct"], p["feather"], p["angle_deg"], p["direction"])
        self.nominal = float(p["sweep_start_s"]) + float(p["sweep_s"]) + float(p["release_s"])
        self.k = time_scale(self.t1 - self.t0, self.nominal)

    def state(self, t):
        """(nominal time, sweep progress q, brightness ahead of the band, brightness behind it) at video time t."""
        p = self.p
        tau = (t - self.t0) / self.k
        rs = float(p["sweep_start_s"]) + float(p["sweep_s"])
        rel = ss01(tau, rs, float(p["release_s"]))
        floor, wake = float(p["floor"]), float(p["wake"])
        ahead = floor * ss01(tau, float(p["black_s"]), float(p["rise_s"])) + (1.0 - floor) * rel
        behind = max(wake + (1.0 - wake) * rel, ahead)
        return tau, ramp01(tau, float(p["sweep_start_s"]), float(p["sweep_s"])), ahead, behind

    def apply(self, f, t, view):
        if t < self.t0 - 1e-9:
            return f
        _, q, ahead, behind = self.state(t)
        return self.band.light(f, q, ahead, behind, float(self.p["warm"]))

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        return {p["name"]: p["default"] for p in spec["params"]}


@technique("ID-LABEL-01", "overlay")
class LabelPlain(OverlayRenderer):
    """Two-line artwork label bottom left, no strip: the title in italic, then "Artist, year". The second line's baseline is at
    `bottom_pct`, the first line's baseline two cap heights of the second line above it. Fades in over fade_in_s from the overlay
    start and out over fade_out_s ending at the overlay end (nominal length `nominal_s`, 4.5 s: a shorter overlay scales the fades)."""

    def __init__(self, tid, ov, shot_r, ctx):
        super().__init__(tid, ov, shot_r, ctx)
        p = self.p
        self.k = time_scale(self.t1 - self.t0, float(p["nominal_s"]))
        base2 = float(p["bottom_pct"])
        base1 = base2 - 2.0 * float(p["second_cap_pct"])
        room = 100.0 - float(p["x_pct"]) - 4.0
        common = dict(x_pct=float(p["x_pct"]), align="left", max_w_pct=max(room, 10.0), shadow=bool(p["shadow"]))
        layers = (
            ink_layer(ctx, p["title"], "eb_italic", float(p["title_cap_pct"]), baseline_pct=base1,
                      min_cap_pct=TITLE_CAP_FLOOR, **common),
            ink_layer(ctx, p["artist_year"], "eb_regular", float(p["second_cap_pct"]), baseline_pct=base2,
                      min_cap_pct=SUB_CAP_FLOOR, **common),
        )
        self.layers = [layer for layer in layers if layer is not None]
        self.unfitted_text = _unfitted_lines(p, ("title", "artist_year"), layers)

    def envelope(self, t):
        p = self.p
        k = self.k
        return vfx.appear_window(t, self.t0, self.t1, float(p["fade_in_s"]) * k, float(p["fade_out_s"]) * k)

    def apply(self, f, t, view):
        e = self.envelope(t)
        for layer in self.layers:
            f = composite_layer_masked(f, layer, None, e)
        return f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = {p["name"]: p["default"] for p in spec["params"]}
        title, artist, year = _asset_texts(context)
        d["title"] = title or d["title"]
        ay = context.get("artist_year") or ", ".join(x for x in (artist, year) if x)
        d["artist_year"] = ay or d["artist_year"]
        return d


@technique("ID-OPEN-02", "overlay")
class OpenDim(OverlayRenderer):
    """The opening, style dim: the frame dims to `dim` over ramp_in_s, the title (italic) fades in and ends its fade when the dim ramp
    ends, `sub_delay_s` after the title starts "ARTIST · YEAR" (capitals, tracked) fades in; both text lines and the brightness
    return over the last ramp_out_s of the overlay. Nominal length `nominal_s` (5.0 s); a shorter overlay scales every time."""

    def __init__(self, tid, ov, shot_r, ctx):
        super().__init__(tid, ov, shot_r, ctx)
        p = self.p
        self.k = time_scale(self.t1 - self.t0, float(p["nominal_s"]))
        self.dur = (self.t1 - self.t0) / self.k                  # the overlay's length in nominal seconds
        self.title = ink_layer(ctx, p["title"], "eb_italic", float(p["title_cap_pct"]), centre_pct=float(p["title_y_pct"]),
                               min_cap_pct=TITLE_CAP_FLOOR)
        sub = p["sub"].upper() if isinstance(p["sub"], str) else ""
        self.sub = ink_layer(ctx, sub, "eb_regular", float(p["sub_cap_pct"]), float(p["sub_tracking_pct"]),
                             centre_pct=float(p["sub_y_pct"]), min_cap_pct=SUB_CAP_FLOOR)
        self.unfitted_text = _unfitted_lines(p, ("title", "sub"), (self.title, self.sub))

    def state(self, t):
        """(nominal time, brightness gain, title opacity, sub-line opacity) at video time t."""
        p = self.p
        tau = (t - self.t0) / self.k
        out_at, d_out = self.dur - float(p["ramp_out_s"]), float(p["ramp_out_s"])
        dim = 1.0 - (1.0 - float(p["dim"])) * ss01(tau, 0.0, float(p["ramp_in_s"])) * (1.0 - ss01(tau, out_at, d_out))
        t_start = max(0.0, float(p["ramp_in_s"]) - float(p["title_fade_in_s"]))
        e_title = fade_window(tau, t_start, float(p["title_fade_in_s"]), out_at, d_out)
        e_sub = float(p["sub_opacity"]) * fade_window(tau, t_start + float(p["sub_delay_s"]), float(p["sub_fade_in_s"]), out_at, d_out)
        return tau, dim, e_title, e_sub

    def apply(self, f, t, view):
        if t < self.t0 - 1e-9:
            return f
        _, dim, e_title, e_sub = self.state(t)
        f = vfx.gain_in_place(f, dim)
        if self.title is not None:
            f = composite_layer_masked(f, self.title, None, e_title)
        if self.sub is not None:
            f = composite_layer_masked(f, self.sub, None, e_sub)
        return f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = {p["name"]: p["default"] for p in spec["params"]}
        title, artist, year = _asset_texts(context)
        d["title"] = title or d["title"]
        sub = " · ".join(x for x in (artist, year) if x)
        d["sub"] = sub or d["sub"]
        return d


# ----------------------------------------------------------------------------- base techniques (the picture is CAM-01's)
class _IdBase(MatteShot):
    """The picture of CAM-01 (same `camera` keys, same slot `image`, same `view()`), then light and text."""

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        self.nominal = self.nominal_s()
        self.k = time_scale(self.t1 - self.t0, self.nominal)

    def nominal_s(self):
        return float(self.p["nominal_s"])

    def render(self, t):
        return self.finish(super().render(t), t)

    def finish(self, f, t):
        raise NotImplementedError

    def tau(self, t):
        return (t - self.t0) / self.k

    @classmethod
    def _defaults(cls, tid, spec, context, bundle):
        d = {p["name"]: p["default"] for p in spec["params"]}
        cam = _camera_default(context)
        if cam is not None:
            d["camera"] = cam
        return d


class _BandBase(_IdBase):
    """Base technique whose light and text are driven by a band."""

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        self.band = Band(ctx.w, ctx.h, p["band_width_pct"], p["feather"], p["angle_deg"], p["direction"])

    def finish(self, f, t):
        _, q, ahead, behind, e_text, layer = self.state(t)
        f = self.band.light(f, q, ahead, behind, float(self.p["warm"]))
        if layer is not None and q > 0.0 and e_text > 0.0:
            composite_layer_masked(f, layer, lambda x0, y0, x1, y1: self.band.reveal_box(q, x0, y0, x1, y1), e_text)
        return f


@technique("ID-BRAND-01", "base")
class BrandRaking(_BandBase):
    """The channel name, style raking (its own shot, nominal 5.0 s, hard cut at the end): the picture dims from 100 % to `floor` over
    dim_s, a band sweeps from sweep_delay_s for sweep_s, the name (capitals, tracked) is revealed along the band's path and stays,
    the picture behind the band settles at `wake`. After the sweep the shot holds that state until its end."""

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        text = p["text"].upper() if isinstance(p["text"], str) else ""
        self.layer = ink_layer(ctx, text, "eb_medium", float(p["cap_pct"]), float(p["tracking_pct"]), centre_pct=float(p["y_pct"]))

    def state(self, t):
        """(nominal time, sweep progress q, brightness ahead of the band, behind it, text opacity, text layer)."""
        p = self.p
        tau = self.tau(t)
        ahead = 1.0 - (1.0 - float(p["floor"])) * ss01(tau, 0.0, float(p["dim_s"]))
        return tau, ramp01(tau, float(p["sweep_delay_s"]), float(p["sweep_s"])), ahead, max(float(p["wake"]), ahead), 1.0, self.layer

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        name = bundle.sv("identity", "channel_name", None)
        if isinstance(name, str) and name.strip():
            d["text"] = name
        return d


@technique("ID-MARK-01", "base")
class MarkRaking(_BandBase):
    """The chapter mark, style raking (its own shot, nominal 3.2 s): the first picture of the chapter at `floor`, a band sweeps from
    sweep_delay_s for sweep_s and writes the line "N. Title", the picture behind it is at `wake`; from release_at_s the picture rises
    to 100 % over release_s and the text fades out over text_fade_out_s. Nominal length = release_at_s + release_s."""

    def nominal_s(self):
        return float(self.p["release_at_s"]) + float(self.p["release_s"])

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        self.layer = ink_layer(ctx, p["title"], "eb_regular", float(p["cap_pct"]), centre_pct=float(p["y_pct"]),
                               min_cap_pct=TITLE_CAP_FLOOR)
        self.unfitted_text = _unfitted_lines(p, ("title",), (self.layer,))

    def state(self, t):
        p = self.p
        tau = self.tau(t)
        rel = ss01(tau, float(p["release_at_s"]), float(p["release_s"]))
        floor, wake = float(p["floor"]), float(p["wake"])
        ahead = floor + (1.0 - floor) * rel
        behind = max(wake + (1.0 - wake) * rel, ahead)
        e_text = 1.0 - vfx.appear(tau, float(p["release_at_s"]), float(p["text_fade_out_s"]))
        return tau, ramp01(tau, float(p["sweep_delay_s"]), float(p["sweep_s"])), ahead, behind, e_text, self.layer

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        txt = context.get("title") or context.get("text")
        if isinstance(txt, str) and txt.strip():
            d["title"] = txt
        return d


@technique("ID-BRAND-02", "base")
class BrandDim(_IdBase):
    """The channel name, style dim (its own shot, nominal 4.0 s, hard cut at the end): the picture dims to `dim` over ramp_in_s, the name
    fades in over fade_in_s from text_in_delay_s, holds, and fades out over the last fade_out_s of the shot."""

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        text = p["text"].upper() if isinstance(p["text"], str) else ""
        self.layer = ink_layer(ctx, text, "eb_medium", float(p["cap_pct"]), float(p["tracking_pct"]), centre_pct=float(p["y_pct"]))
        self.dur = (self.t1 - self.t0) / self.k

    def state(self, t):
        """(nominal time, brightness gain, text opacity)."""
        p = self.p
        tau = self.tau(t)
        dim = 1.0 - (1.0 - float(p["dim"])) * ss01(tau, 0.0, float(p["ramp_in_s"]))
        e = fade_window(tau, float(p["text_in_delay_s"]), float(p["fade_in_s"]), self.dur - float(p["fade_out_s"]), float(p["fade_out_s"]))
        return tau, dim, e

    def finish(self, f, t):
        _, dim, e = self.state(t)
        f = vfx.gain_in_place(f, dim)
        return composite_layer_masked(f, self.layer, None, e) if self.layer is not None else f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        name = bundle.sv("identity", "channel_name", None)
        if isinstance(name, str) and name.strip():
            d["text"] = name
        return d


@technique("ID-MARK-02", "base")
class MarkDim(_IdBase):
    """The chapter mark, style dim (its own shot, nominal 3.0 s, normally entered by a 0.75 s dissolve): the picture dims to `dim` over
    ramp_in_s; "N. Title" fades in over text_fade_in_s from text_in_delay_s; from text_out_at_s the text fades out over text_fade_out_s
    and the picture returns to 100 % over release_s. Nominal length = text_out_at_s + release_s."""

    def nominal_s(self):
        return float(self.p["text_out_at_s"]) + float(self.p["release_s"])

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        self.layer = ink_layer(ctx, p["title"], "eb_regular", float(p["cap_pct"]), centre_pct=float(p["y_pct"]),
                               min_cap_pct=TITLE_CAP_FLOOR)
        self.unfitted_text = _unfitted_lines(p, ("title",), (self.layer,))

    def state(self, t):
        p = self.p
        tau = self.tau(t)
        dim = 1.0 - (1.0 - float(p["dim"])) * ss01(tau, 0.0, float(p["ramp_in_s"])) * (1.0 - ss01(tau, float(p["text_out_at_s"]), float(p["release_s"])))
        e = fade_window(tau, float(p["text_in_delay_s"]), float(p["text_fade_in_s"]), float(p["text_out_at_s"]), float(p["text_fade_out_s"]))
        return tau, dim, e

    def finish(self, f, t):
        _, dim, e = self.state(t)
        f = vfx.gain_in_place(f, dim)
        return composite_layer_masked(f, self.layer, None, e) if self.layer is not None else f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        txt = context.get("title") or context.get("text")
        if isinstance(txt, str) and txt.strip():
            d["title"] = txt
        return d


# ----------------------------------------------------------------------------- ID-BRAND-03: the channel name, then the video's title
class BeatState(NamedTuple):
    """The state of the ID-BRAND-03 beat at one instant (every time in nominal seconds)."""
    tau: float            # nominal time from the start of the shot
    q_name: float         # progress 0..1 of the first sweep (writes the channel name)
    q_title: float        # progress 0..1 of the second sweep (writes the title and the small line); 0 when the beat has no second sweep
    q_light: float        # progress of the band that is lighting the picture now (the first sweep, then the second)
    ahead: float          # brightness of the picture ahead of that band
    behind: float         # brightness of the picture behind it


@technique("ID-BRAND-03", "base")
class BrandTitle(_BandBase):
    """The channel name, then the video's title (its own shot, nominal 9.1 s, hard cut at the end). Style raking.

    Nominal timeline (s from the start of the shot): the picture dims from 100 % to `floor` over dim_s; from sweep_delay_s a band crosses the
    frame for sweep_s and writes the channel name (capitals, tracked) along its path, the picture behind the band sits at `wake`; for
    name_hold_s nothing moves; then the band crosses a second time, in the same direction, for title_sweep_s and writes the title (italic, as
    given) and, under it, the small line (capitals, tracked); the name stays and does not move, and the picture stays at `wake` before and
    behind this second band; for title_hold_s everything is held until the shot ends.

    Nominal length = sweep_delay_s + sweep_s + name_hold_s + title_sweep_s + title_hold_s. With no `title` and no `subtitle` there is no
    second sweep: nominal length = sweep_delay_s + sweep_s + name_hold_s and the name sits at y_alone_pct instead of y_pct. With only one of
    the two lines the second sweep writes that line, at its own place (title_y_pct or sub_y_pct). A shorter shot scales every time; a longer
    one keeps the nominal times and holds the last state. A line wider than TITLE_MAX_W_PCT of the frame is made smaller until it fits."""

    @staticmethod
    def _line(p, name):
        v = p.get(name)
        return v.strip() if isinstance(v, str) else ""

    def nominal_s(self):
        p = self.p
        n = float(p["sweep_delay_s"]) + float(p["sweep_s"]) + float(p["name_hold_s"])
        if self._line(p, "title") or self._line(p, "subtitle"):
            n += float(p["title_sweep_s"]) + float(p["title_hold_s"])
        return n

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        title, sub = self._line(p, "title"), self._line(p, "subtitle").upper()
        self.has_lines = bool(title or sub)
        self.t_name = float(p["sweep_delay_s"])                                                      # nominal start of the first sweep
        self.t_title = self.t_name + float(p["sweep_s"]) + float(p["name_hold_s"])                   # nominal start of the second sweep
        y_name = float(p["y_pct"]) if self.has_lines else float(p["y_alone_pct"])
        name = p["text"].upper() if isinstance(p["text"], str) else ""
        self.name_layer = ink_layer(ctx, name, "eb_medium", float(p["cap_pct"]), float(p["tracking_pct"]), centre_pct=y_name, shadow=bool(p["shadow"]))
        self.title_layer = ink_layer(ctx, title, "eb_italic", float(p["title_cap_pct"]), 0.0, centre_pct=float(p["title_y_pct"]),
                                     max_w_pct=TITLE_MAX_W_PCT, shadow=bool(p["shadow"]), kern=True)
        self.sub_layer = ink_layer(ctx, sub, "eb_regular", float(p["sub_cap_pct"]), float(p["sub_tracking_pct"]), centre_pct=float(p["sub_y_pct"]),
                                   max_w_pct=TITLE_MAX_W_PCT, shadow=bool(p["shadow"]))

    def state(self, t):
        """The BeatState at video time t. Light: the picture dims, the first band leaves it at `wake` behind it, and during the second
        sweep it sits at `wake` on both sides of the band (the band is the only light that moves)."""
        p = self.p
        tau = self.tau(t)
        ahead = 1.0 - (1.0 - float(p["floor"])) * ss01(tau, 0.0, float(p["dim_s"]))
        wake = max(float(p["wake"]), ahead)
        q_name = ramp01(tau, self.t_name, float(p["sweep_s"]))
        q_title = ramp01(tau, self.t_title, float(p["title_sweep_s"])) if self.has_lines else 0.0
        if self.has_lines and tau >= self.t_title:
            return BeatState(tau, q_name, q_title, q_title, wake, wake)
        return BeatState(tau, q_name, q_title, q_name, ahead, wake)

    def _write(self, f, layer, q):
        """Draw a line of text revealed by the band at progress q (nothing before the band starts, all of it once the band has left)."""
        if layer is None or q <= 0.0:
            return
        mask = None if q >= 1.0 else (lambda x0, y0, x1, y1: self.band.reveal_box(q, x0, y0, x1, y1))
        composite_layer_masked(f, layer, mask, 1.0)

    def finish(self, f, t):
        s = self.state(t)
        f = self.band.light(f, s.q_light, s.ahead, s.behind, float(self.p["warm"]))
        self._write(f, self.name_layer, s.q_name)
        self._write(f, self.title_layer, s.q_title)
        self._write(f, self.sub_layer, s.q_title)
        return f

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        name = bundle.sv("identity", "channel_name", None)
        if isinstance(name, str) and name.strip():
            d["text"] = name
        return d


# ----------------------------------------------------------------------------- ID-BRAND-04: the raking light sweep (variants A, B, C)
def _ss_sine(p):
    """Smooth 0 -> 1 sinusoidal ease."""
    p = min(max(float(p), 0.0), 1.0)
    return 0.5 * (1.0 - math.cos(math.pi * p))


def _smootherstep(x):
    """Quintic smootherstep 0 -> 1 with zero velocity and acceleration at both ends."""
    x = min(max(float(x), 0.0), 1.0)
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)


def _smootherstep_arr(x):
    """Vectorized quintic smootherstep 0 -> 1."""
    x = np.clip(x, 0.0, 1.0)
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)


def _relief_gradients(ctx, key, img, level_idx):
    """Cached normalized height-map gradients (H_lv x W_lv x 2, float32) from the painting's own luminance pyramid.

    Two-scale difference-of-Gaussians height map suppresses JPEG/sensor grain while extracting physical paint ridges,
    brushstrokes, drapery folds and cracks. Returns zeros cleanly on flat synthetic images.
    """
    path = ctx.asset_path(key)
    try:
        mt = os.stat(path).st_mtime_ns
    except OSError:
        mt = id(img)

    def build():
        lv = img.levels[level_idx]
        bgr = lv.astype(np.float32) * (1.0 / 255.0)
        lum = 0.0722 * bgr[:, :, 0] + 0.7152 * bgr[:, :, 1] + 0.2126 * bgr[:, :, 2]
        with vfx.unlimited():
            b0 = cv2.GaussianBlur(lum, (0, 0), 0.9, borderType=cv2.BORDER_REPLICATE)
            b1 = cv2.GaussianBlur(lum, (0, 0), 2.8, borderType=cv2.BORDER_REPLICATE)
            b2 = cv2.GaussianBlur(lum, (0, 0), 9.5, borderType=cv2.BORDER_REPLICATE)
            hmap = 0.62 * (b0 - b1) + 0.38 * (b1 - b2)
            gx = cv2.Scharr(hmap, cv2.CV_32F, 1, 0, borderType=cv2.BORDER_REPLICATE)
            gy = cv2.Scharr(hmap, cv2.CV_32F, 0, 1, borderType=cv2.BORDER_REPLICATE)
        mag = np.hypot(gx, gy)
        scale = float(np.percentile(mag, 90))
        if scale < 1e-4:
            return np.zeros((lv.shape[0], lv.shape[1], 2), np.float32)
        atten = (1.0 / scale) / (1.0 + 0.25 * (mag / scale))
        return np.dstack([gx * atten, gy * atten]).astype(np.float32)

    return ctx.cached(("id_relief_grad", path, mt, int(level_idx)), build)


def _warp_relief_roi(img, k, grad2, cx, cy, zoom, ow, oh, ix0, iy0, ix1, iy1, paint_rect=None):
    """Warp the cached gradient map into the painting's screen ROI and return (gx, gy, paint_mask)."""
    rw, rh = ix1 - ix0, iy1 - iy0
    m_roi = img._level_transform(k, cx, cy, zoom, ow, oh)
    m_roi[:, 2] -= (ix0, iy0)
    warped = cv2.warpAffine(grad2, m_roi, (rw, rh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0.0, 0.0))
    x0, y0, x1, y1 = paint_rect if paint_rect is not None else img.rect(cx, cy, zoom, ow, oh)
    xs = np.arange(ix0, ix1, dtype=np.float32) + 0.5
    ys = np.arange(iy0, iy1, dtype=np.float32) + 0.5
    # 3-px inward feather inside the painting border prevents any bright rim halo at the frame edge.
    ax = np.clip((np.minimum(xs - x0, x1 - xs) - 1.5) / 3.0, 0.0, 1.0)
    ay = np.clip((np.minimum(ys - y0, y1 - ys) - 1.5) / 3.0, 0.0, 1.0)
    paint_mask = (ay[:, None] * ax[None, :]).astype(np.float32)
    return warped[:, :, 0], warped[:, :, 1], paint_mask


def _tilted_pool(xs, ys, cx, cy, rx, ry, angle_deg, feather):
    """Soft elliptical lamp pool tilted by `angle_deg`, evaluated on 1-D coordinate vectors (xs, ys)."""
    a = math.radians(float(angle_deg))
    ca, sa = math.cos(a), math.sin(a)
    dx = xs[None, :] - float(cx)
    dy = ys[:, None] - float(cy)
    xr = dx * ca + dy * sa
    yr = -dx * sa + dy * ca
    d = np.sqrt((xr / max(float(rx), 1.0)) ** 2 + (yr / max(float(ry), 1.0)) ** 2)
    fth = min(max(float(feather), 0.05), 0.95)
    return (1.0 - vfx.smoothstep((d - (1.0 - fth)) / fth)).astype(np.float32)


class _CutInk:
    """Pre-rendered text layer with contour normals for directional cut-letter bevel highlights."""

    def __init__(self, x0, y0, a, sh, ex, ey):
        self.x0, self.y0 = int(x0), int(y0)
        self.a = a
        self.sh = sh
        self.ex = ex
        self.ey = ey
        self.rgb = np.empty(a.shape + (3,), np.float32)
        self.rgb[:, :, 0] = INK[2]
        self.rgb[:, :, 1] = INK[1]
        self.rgb[:, :, 2] = INK[0]


def _build_cut_ink(W, H, text, kind, cap_pct, tracking_pct, centre_pct, x_pct, max_w_pct, shadow):
    ratio = vfx.cap_ratio(kind)
    size = max(6, int(round(cap_pct / 100.0 * H / ratio)))
    max_w = max_w_pct / 100.0 * W

    def measure(sz):
        ft = vfx.font(kind, sz)
        trk = tracking_pct / 100.0 * sz
        if trk > 0:
            adv = [ft.getlength(c) for c in text]
            return ft, trk, adv, sum(adv) + trk * (len(text) - 1)
        return ft, 0.0, None, ft.getlength(text)

    ft, trk, adv, width = measure(size)
    if width > max_w > 0:
        size = max(6, min(size - 1, int(size * max_w / width)))
        ft, trk, adv, width = measure(size)
        while width > max_w and size > 6:
            size -= 1
            ft, trk, adv, width = measure(size)
    asc, desc = ft.getmetrics()
    sigma = max(2.0, 0.0042 * W)
    m = int(4 * sigma) + 4
    pad_x = m + int(size * 0.15)
    img = Image.new("L", (int(math.ceil(width)) + 2 * pad_x, asc + desc + 2 * m), 0)
    d = ImageDraw.Draw(img)
    base_y = m + asc
    if adv is None:
        d.text((pad_x, base_y), text, font=ft, fill=255, anchor="ls")
    else:
        x = float(pad_x)
        for c, a in zip(text, adv):
            d.text((x, base_y), c, font=ft, fill=255, anchor="ls")
            x += a + trk
    a = np.asarray(img, np.float32) / 255.0
    sh = _two_tier_glyph_shadow(a, W) if shadow else np.zeros_like(a)
    # Smooth contour normals pointing outward from letterforms, used for crisp directional edge catch.
    soft_a = cv2.GaussianBlur(a, (0, 0), 0.65)
    gx = cv2.Sobel(soft_a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(soft_a, cv2.CV_32F, 0, 1, ksize=3)
    gn = np.hypot(gx, gy)
    ex = np.divide(gx, np.maximum(gn, 1e-4)) * np.clip(gn * 1.4, 0.0, 1.0)
    ey = np.divide(gy, np.maximum(gn, 1e-4)) * np.clip(gn * 1.4, 0.0, 1.0)
    cap_actual = size * ratio
    baseline = centre_pct / 100.0 * H + cap_actual / 2.0
    left = x_pct / 100.0 * W - width / 2.0
    return _CutInk(int(round(left)) - pad_x, int(round(baseline)) - base_y, a, sh, ex, ey)


def _cut_ink_layer(ctx, text, kind, cap_pct, tracking_pct, centre_pct, x_pct=50.0, max_w_pct=MAX_LINE_W_PCT, shadow=True):
    if not isinstance(text, str) or not text.strip():
        return None
    key = ("idcutink", text, kind, float(cap_pct), float(tracking_pct), float(centre_pct), float(x_pct), float(max_w_pct), bool(shadow))
    return ctx.cached(key, lambda: _build_cut_ink(ctx.w, ctx.h, text, kind, float(cap_pct), float(tracking_pct),
                                                   float(centre_pct), float(x_pct), float(max_w_pct), bool(shadow)),
                      sizeof=lambda c: c.a.nbytes * 6 + 200)


def _composite_cut_ink(frame, cut, reveal_fn, beam_fn, lx, ly, face_env=1.0, bevel_env=1.0):
    """Draw static cut letters that catch the moving/grazing lamp along their leading contours."""
    if cut is None or (face_env <= 0.001 and bevel_env <= 0.001):
        return frame
    lh, lw = cut.a.shape
    fx0, fy0 = max(cut.x0, 0), max(cut.y0, 0)
    fx1, fy1 = min(cut.x0 + lw, frame.shape[1]), min(cut.y0 + lh, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0:
        return frame
    sx0, sy0, sx1, sy1 = fx0 - cut.x0, fy0 - cut.y0, fx1 - cut.x0, fy1 - cut.y0
    rev = reveal_fn(fx0, fy0, fx1, fy1) if reveal_fn is not None else np.ones((fy1 - fy0, fx1 - fx0), np.float32)
    cols = np.nonzero(rev.max(axis=0) > 0.001)[0]
    if not cols.size:
        return frame
    c0, c1 = int(cols[0]), int(cols[-1]) + 1
    fx0_c, fx1_c = fx0 + c0, fx0 + c1
    sx0_c, sx1_c = sx0 + c0, sx0 + c1
    rev = rev[:, c0:c1]
    a = cut.a[sy0:sy1, sx0_c:sx1_c]
    sh = cut.sh[sy0:sy1, sx0_c:sx1_c]
    ex = cut.ex[sy0:sy1, sx0_c:sx1_c]
    ey = cut.ey[sy0:sy1, sx0_c:sx1_c]
    bm = beam_fn(fx0_c, fy0, fx1_c, fy1) if beam_fn is not None else np.ones_like(rev)

    reg = frame[fy0:fy1, fx0_c:fx1_c]
    sh_a = (sh * rev * max(face_env, bevel_env * 0.45) * (1.0 - a * face_env))[:, :, None]
    reg *= (1.0 - sh_a)

    # Directional bevel along stroke contours facing the lamp.
    bevel = -(ex * float(lx) + ey * float(ly))
    edge_band = np.clip(np.hypot(ex, ey), 0.0, 1.0)
    bw = bevel_env * (0.25 + 0.75 * bm)
    catch = np.maximum(bevel, 0.0) * (72.0 * bw)
    carve = np.maximum(-bevel, 0.0) * (36.0 * bw)

    ink_bgr = np.empty((fy1 - fy0, fx1_c - fx0_c, 3), np.float32)
    ink_bgr[:, :, 0] = np.clip(INK[2] + bm * 6.0 + catch * 0.72 - carve, 0.0, 255.0)
    ink_bgr[:, :, 1] = np.clip(INK[1] + bm * 10.0 + catch * 0.90 - carve, 0.0, 255.0)
    ink_bgr[:, :, 2] = np.clip(INK[0] + bm * 11.0 + catch * 1.00 - carve, 0.0, 255.0)

    directional = np.clip(0.25 + 0.75 * np.maximum(bevel, 0.0), 0.0, 1.0)
    alpha = np.clip(a * face_env + edge_band * directional * (1.0 - a) * 0.84 * bevel_env, 0.0, 1.0) * rev
    alpha3 = alpha[:, :, None]
    reg[...] = reg * (1.0 - alpha3) + ink_bgr * alpha3
    return frame


def _composite_slide_up(frame, layer, progress, fade_out=1.0, travel_px=22.0):
    """Slide a museum-label layer cleanly up into its resting baseline, clipping softly below the line."""
    if layer is None or progress <= 0.001 or fade_out <= 0.001:
        return frame
    p = min(max(float(progress), 0.0), 1.0)
    u = 1.0 - (1.0 - p) ** 3
    dy = int(round((1.0 - u) * travel_px))
    env = min(1.0, p / 0.72) * float(fade_out)
    lh, lw = layer.a.shape[:2]
    x0, y0 = layer.x0, layer.y0 + dy
    fx0, fy0 = max(x0, 0), max(y0, 0)
    fx1, fy1 = min(x0 + lw, frame.shape[1]), min(y0 + lh, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0:
        return frame
    # Soft baseline clip at the resting bottom of the layer so the label emerges cleanly out of nothing.
    y_rest_bottom = layer.y0 + lh - int(round(4.0 * SHADOW_SIGMA * frame.shape[1])) + 2
    ys = np.arange(fy0, fy1, dtype=np.float32)
    clip_y = np.clip((y_rest_bottom - ys) / 6.0, 0.0, 1.0)[:, None, None]
    sl = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
    a = layer.a[sl] * env * clip_y
    reg = frame[fy0:fy1, fx0:fx1]
    reg -= (reg - layer.rgb[sl]) * a
    return frame


REST_MIN_RY_PCT = 12.0   # phone-readable rest-spot vertical radius floor (% H; yields ~11% H visible half-light radius)
REST_MIN_RX_PCT = 10.5   # paired horizontal radius floor (% W; preserves oval lamp pool)

def _brand_text_clear(line, boxes, shift):
    x0, y0, x1, y1 = line
    return not any(x0 < bx1 and bx0 < x1 and y0 + shift < by1 and by0 < y1 + shift
                   for bx0, by0, bx1, by1 in boxes)


def _brand_text_offset(lines, boxes, height):
    """Keep the designed block, or find the nearest safe move below, then above."""
    if not lines:
        return 0
    lo = math.ceil(0.05 * height - min(r[1] for r in lines))
    hi = math.floor(0.95 * height - max(r[3] for r in lines))
    for candidates in (range(max(lo, 0), hi + 1), range(min(hi, -1), lo - 1, -1)):
        for shift in candidates:
            if all(_brand_text_clear(rect, boxes, shift) for rect in lines):
                return shift
    return None


def _brand_least_cover_offset(lines, boxes, height):
    """The move that leaves the least face area under the lines, the nearest one on a tie (the channel name is never dropped)."""
    if not lines:
        return 0
    lo = math.ceil(0.05 * height - min(r[1] for r in lines))
    hi = math.floor(0.95 * height - max(r[3] for r in lines))
    if hi < lo:
        return 0

    def covered(shift):
        total = 0.0
        for x0, y0, x1, y1 in lines:
            for bx0, by0, bx1, by1 in boxes:
                total += max(0.0, min(x1, bx1) - max(x0, bx0)) * max(0.0, min(y1 + shift, by1) - max(y0 + shift, by0))
        return total

    return min(range(lo, hi + 1), key=lambda shift: (covered(shift), abs(shift)))


def _brand_ink_bounds(layer):
    if layer is None:
        return None
    rows, cols = np.nonzero(layer.a.reshape(layer.a.shape[:2]) > 0)
    if len(rows):
        return (layer.x0 + cols.min(), layer.y0 + rows.min(), layer.x0 + cols.max() + 1, layer.y0 + rows.max() + 1)
    return None


def _brand_region_radii(rx, ry, scale, feather):
    """An elliptical beam covers the subject's corners at half light or brighter."""
    radius = math.sqrt(2.0) * max(1.0, scale) / (1.0 - feather / 2.0)
    return rx * radius, ry * radius


_PLATE_PAPER_BGR = (217, 235, 243)       # #F3EBD9 archival paper fallback (RGB 243, 235, 217)
_PLATE_PAPER_ALPHA = 0.985
_PLATE_SHADOW_ALPHA = 0.48
_PLATE_INK_BGR = (20, 20, 20)            # #141414 pure black / deep charcoal
_PLATE_SUB_BGR = (30, 36, 42)            # #2A241E deep warm charcoal
_PLATE_RULE_BGR = (35, 47, 140)          # #8C2F23 crimson hairline fallback
_PLATE_BORDER_BGR = (38, 47, 59)         # #3B2F26 dark sepia hairline fallback
_PLATE_OUTER_BORDER_ALPHA = 0.25
_PLATE_INNER_BORDER_ALPHA = 0.45
_PLAQUE_CORNER_SLICE = 118               # px at master 1068x503 resolution covering entire corner acanthus flourish
_PLAQUE_FLAME_BGR = (128.0, 206.0, 255.0)  # warm golden-amber candlelight/flame glow RGB(255, 206, 128)
_PLAQUE_MASTER_CACHE = {}
_PLAQUE_MASTER_LOCK = threading.Lock()


class _PlateLayer:
    """Lightweight BGR+alpha canvas-positioned layer for the ID-BRAND-04 museum plaque."""

    def __init__(self, x0, y0, a, bgr):
        self.x0, self.y0 = int(x0), int(y0)
        self.a = a                                    # float32 (H_l, W_l) in [0, 1]
        self.bgr = bgr                                # 3-tuple or float32 (H_l, W_l, 3)


def _plate_load_master():
    """Load bundled Nano Banana museum plaque PNG (`style/gae/plaque_master.png`) as float32 BGR, or None if missing."""
    from .. import registry as _registry
    path = _registry.STYLE_ROOT / "gae" / "plaque_master.png"
    try:
        mt = os.stat(path).st_mtime_ns
    except OSError:
        return None
    key = (str(path), mt)
    with _PLAQUE_MASTER_LOCK:
        if key not in _PLAQUE_MASTER_CACHE:
            try:
                rgb = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32)
                _PLAQUE_MASTER_CACHE[key] = (rgb[:, :, ::-1].copy(), mt)
            except Exception:  # noqa: BLE001 - fall back to procedural plate if custom asset cannot be read
                _PLAQUE_MASTER_CACHE[key] = None
        return _PLAQUE_MASTER_CACHE[key]


def _plate_hsv_to_rgb_f(h, s, v):
    """Scalar HSV [0..1] -> RGB float32 [0..255]."""
    h = float(h) % 1.0
    s = min(max(float(s), 0.0), 1.0)
    v = min(max(float(v), 0.0), 1.0)
    i = int(h * 6.0)
    f = h * 6.0 - i
    p, q, t = v * (1.0 - s), v * (1.0 - f * s), v * (1.0 - (1.0 - f) * s)
    r, g, b = ((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))[i % 6]
    return np.array([r * 255.0, g * 255.0, b * 255.0], dtype=np.float32)


def _plate_default_palette():
    """Warm #8C2F23 crimson-sepia museum fallback palette for solid black/white/flat canvases."""
    return {
        "dominant_accent_rgb": (0x8C, 0x2F, 0x23),
        "dominant_accent_bgr": (0x23, 0x2F, 0x8C),
        "engraving_ink_rgb": (0x4A, 0x33, 0x28),
        "paper_tint_rgb": (244, 232, 212),
        "bevel_tint_rgb": (188, 166, 138),
    }


def _plate_extract_palette(img, content_box=None):
    """Extract dominant museum jewel/earth accent & engraving palette once from the painting's painted surface."""
    if img is None or not img.levels:
        return _plate_default_palette()
    lv = img.levels[-1]
    lh, lw = lv.shape[:2]
    if content_box is not None:
        sx = lw / max(float(img.w), 1.0)
        sy = lh / max(float(img.h), 1.0)
        x0 = max(0, min(lw - 1, int(round(content_box[0] * sx))))
        y0 = max(0, min(lh - 1, int(round(content_box[1] * sy))))
        x1 = max(x0 + 1, min(lw, int(round(content_box[2] * sx))))
        y1 = max(y0 + 1, min(lh, int(round(content_box[3] * sy))))
        lv = lv[y0:y1, x0:x1]
    sh, sw = lv.shape[:2]
    max_dim = max(sh, sw)
    if max_dim > 280:
        scale = 280.0 / max_dim
        lv = cv2.resize(lv, (max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))), interpolation=cv2.INTER_AREA)

    # BGR -> RGB float32 [0, 1]
    rgb = lv[:, :, ::-1].astype(np.float32) * (1.0 / 255.0)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin
    v = cmax
    s = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)

    valid = (v >= 0.14) & (v <= 0.90) & (s >= 0.18)
    if int(np.count_nonzero(valid)) < 200:
        valid = (v >= 0.10) & (v <= 0.94) & (s >= 0.10)
    if int(np.count_nonzero(valid)) < 200:
        return _plate_default_palette()

    h = np.zeros_like(cmax)
    nz = delta > 1e-6
    rm = nz & (cmax == r)
    gm = nz & (cmax == g)
    bm = nz & (cmax == b)
    h[rm] = ((g[rm] - b[rm]) / delta[rm]) % 6.0
    h[gm] = ((b[gm] - r[gm]) / delta[gm]) + 2.0
    h[bm] = ((r[bm] - g[bm]) / delta[bm]) + 4.0
    h = (h / 6.0) % 1.0

    hv, sv, vv = h[valid], s[valid], v[valid]
    mid_pref = np.clip(1.0 - np.abs(vv - 0.46) * 1.15, 0.15, 1.0)
    weights = (sv ** 1.25) * mid_pref

    nbins = 72
    hist, _ = np.histogram(hv, bins=nbins, range=(0.0, 1.0), weights=weights)
    kernel = np.array([0.1, 0.2, 0.4, 0.2, 0.1], dtype=np.float64)
    padded = np.concatenate([hist[-2:], hist, hist[:2]])
    smooth = np.convolve(padded, kernel, mode="valid")
    peak_hue = (int(np.argmax(smooth)) + 0.5) / nbins

    dist = np.abs(hv - peak_hue)
    dist = np.minimum(dist, 1.0 - dist)
    near = dist <= (20.0 / 360.0)
    if int(np.count_nonzero(near)) < 20:
        near = dist <= (35.0 / 360.0)

    w_near = weights[near]
    w_sum = float(np.sum(w_near))
    if w_sum <= 1e-6:
        return _plate_default_palette()
    ang = hv[near] * 2.0 * np.pi
    dom_h = (float(np.arctan2(np.sum(np.sin(ang) * w_near), np.sum(np.cos(ang) * w_near))) / (2.0 * np.pi)) % 1.0
    dom_s = float(np.sum(sv[near] * w_near) / w_sum)
    dom_v = float(np.sum(vv[near] * w_near) / w_sum)

    accent_s = float(np.clip(dom_s * 0.96, 0.42, 0.64))
    accent_v = float(np.clip(dom_v * 1.02, 0.42, 0.56))
    accent_rgb_f = _plate_hsv_to_rgb_f(dom_h, accent_s, accent_v)
    accent_rgb = tuple(int(round(c)) for c in accent_rgb_f)

    sepia_ink = np.array([0x2B, 0x22, 0x1B], dtype=np.float32)
    dark_accent = _plate_hsv_to_rgb_f(dom_h, min(0.60, accent_s * 1.02), min(0.40, accent_v * 0.78))
    engraving_rgb = tuple(int(round(c)) for c in (0.78 * dark_accent + 0.22 * sepia_ink))
    paper_tint_rgb = tuple(int(round(c)) for c in _plate_hsv_to_rgb_f(dom_h, min(0.50, max(0.32, dom_s * 0.78)), 0.97))
    bevel_tint_rgb = tuple(int(round(c)) for c in _plate_hsv_to_rgb_f(dom_h, min(0.48, accent_s * 0.85), 0.72))

    return {
        "dominant_accent_rgb": accent_rgb,
        "dominant_accent_bgr": (accent_rgb[2], accent_rgb[1], accent_rgb[0]),
        "engraving_ink_rgb": engraving_rgb,
        "paper_tint_rgb": paper_tint_rgb,
        "bevel_tint_rgb": bevel_tint_rgb,
    }


def _plate_harmonize_master(master_bgr, palette, paper_blend=0.13):
    """Harmonize master plaque cotton paper + engraved border/flourishes and extract transparent-center frame mask.

    Returns `(harmonized_bgr, frame_bgr, frame_alpha)` at master resolution.
    """
    rgb = master_bgr[:, :, ::-1]
    mh, mw, _ = rgb.shape
    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]

    c_lum = lum[int(mh * 0.24):int(mh * 0.76), int(mw * 0.24):int(mw * 0.76)]
    c_rgb = rgb[int(mh * 0.24):int(mh * 0.76), int(mw * 0.24):int(mw * 0.76)]
    base_paper_lum = float(np.median(c_lum))
    base_paper_rgb = np.median(c_rgb.reshape(-1, 3), axis=0).astype(np.float32)

    paper_tint_f = np.asarray(palette["paper_tint_rgb"], dtype=np.float32)
    engraving_f = np.asarray(palette["engraving_ink_rgb"], dtype=np.float32)
    bevel_f = np.asarray(palette["bevel_tint_rgb"], dtype=np.float32)

    neutral_ivory = np.array([base_paper_lum * 1.01, base_paper_lum * 1.005, base_paper_lum * 0.99], dtype=np.float32)
    harmonized_base = (
        base_paper_rgb * (1.0 - paper_blend - 0.14)
        + neutral_ivory * 0.14
        + paper_tint_f * paper_blend
    )
    h_base_lum = float(0.299 * harmonized_base[0] + 0.587 * harmonized_base[1] + 0.114 * harmonized_base[2])
    # Keep paper high-luminance (>= 228 base -> >= 222 after fibers) so #141414 black text stays razor-sharp.
    if h_base_lum < 228.0:
        harmonized_base *= 232.0 / max(h_base_lum, 1.0)
    harmonized_base = np.clip(harmonized_base, 0.0, 250.0)

    fiber_ratio = np.clip(lum / max(base_paper_lum, 1.0), 0.0, 1.08)
    paper_field = harmonized_base[None, None, :] * fiber_ratio[:, :, None]

    grain_noise = max(8.0, base_paper_lum - float(np.percentile(c_lum, 0.5)))
    dead_zone = grain_noise + 6.0
    rel_dark = np.clip((base_paper_lum - dead_zone - lum) / max(base_paper_lum * 0.50, 1.0), 0.0, 1.0)
    ink_strength = np.power(rel_dark, 0.82)

    yy, xx = np.mgrid[0:mh, 0:mw]
    edge_dist = np.minimum(np.minimum(xx, mw - 1 - xx), np.minimum(yy, mh - 1 - yy)).astype(np.float32)
    bevel_zone = np.clip(1.0 - (edge_dist - 2.0) / 14.0, 0.0, 1.0)

    ink_shade = np.clip(lum / max(base_paper_lum, 1.0), 0.12, 1.0)[:, :, None]
    ink_target = engraving_f[None, None, :] * (0.68 + 0.44 * ink_shade)
    bevel_target = (0.54 * bevel_f[None, None, :] + 0.46 * engraving_f[None, None, :]) * (0.56 + 0.56 * ink_shade)
    stroke_color = ink_target * (1.0 - bevel_zone[:, :, None] * 0.55) + bevel_target * (bevel_zone[:, :, None] * 0.55)

    blend_alpha = np.clip(ink_strength * 1.18, 0.0, 1.0)[:, :, None]
    out_rgb = np.clip(paper_field * (1.0 - blend_alpha) + stroke_color * blend_alpha, 0.0, 255.0)

    # Frame layer: outer beveled rim + double hairline rules + 4 acanthus corner flourishes (transparent interior).
    rim_mask = np.clip(1.0 - (edge_dist - 4.0) / 4.0, 0.0, 1.0)
    ink_mask = np.clip((ink_strength - 0.04) / 0.24, 0.0, 1.0)
    frame_alpha = np.clip(np.maximum(rim_mask * 0.92, np.power(ink_mask, 0.85)), 0.0, 1.0).astype(np.float32)

    # Give the traced engraved strokes a luminous antique parchment-gold sheen so they read clearly over dark canvases.
    warm_gilt = np.array([234.0, 212.0, 174.0], dtype=np.float32)
    frame_rgb = np.clip(
        out_rgb * 0.42 + (0.62 * warm_gilt[None, None, :] + 0.38 * bevel_f[None, None, :]) * 0.58,
        0.0, 255.0,
    )
    # Keep outer bevel crisp bright ivory-tinted rim.
    rim_boost = (rim_mask * 0.55)[:, :, None]
    frame_rgb = np.clip(frame_rgb * (1.0 - rim_boost) + np.clip(out_rgb * 1.04, 0.0, 255.0) * rim_boost, 0.0, 255.0)

    return out_rgb[:, :, ::-1].astype(np.float32), frame_rgb[:, :, ::-1].astype(np.float32), frame_alpha


def _plate_nine_slice(arr, out_w, out_h, canvas_w):
    """9-slice resize preserving exact 1:1 corner flourishes & straight border thickness across all aspect ratios."""
    mh, mw = arr.shape[:2]
    s = min(_PLAQUE_CORNER_SLICE, mh // 3, mw // 3)
    ref_scale = (0.635 * float(canvas_w)) / max(float(mw), 1.0)
    c_scale = min(ref_scale, (0.42 * float(out_h)) / max(float(s), 1.0), (0.42 * float(out_w)) / max(float(s), 1.0))
    cs = max(6, int(round(s * c_scale)))
    cs = min(cs, max(1, (out_w - 2) // 2), max(1, (out_h - 2) // 2))
    mid_w = max(1, out_w - 2 * cs)
    mid_h = max(1, out_h - 2 * cs)

    def rs(patch, tw, th):
        ph_p, pw_p = patch.shape[:2]
        interp = cv2.INTER_AREA if (tw < pw_p or th < ph_p) else cv2.INTER_CUBIC
        return cv2.resize(patch, (tw, th), interpolation=interp)

    out_shape = (out_h, out_w) + arr.shape[2:]
    out = np.empty(out_shape, dtype=np.float32)

    # 4 corners (exact square cs x cs -> zero flourish stretch)
    out[:cs, :cs] = rs(arr[:s, :s], cs, cs)
    out[:cs, cs + mid_w:] = rs(arr[:s, mw - s:], cs, cs)
    out[cs + mid_h:, :cs] = rs(arr[mh - s:, :s], cs, cs)
    out[cs + mid_h:, cs + mid_w:] = rs(arr[mh - s:, mw - s:], cs, cs)

    # 4 edges (stretched along straight axis only)
    out[:cs, cs:cs + mid_w] = rs(arr[:s, s:mw - s], mid_w, cs)
    out[cs + mid_h:, cs:cs + mid_w] = rs(arr[mh - s:, s:mw - s], mid_w, cs)
    out[cs:cs + mid_h, :cs] = rs(arr[s:mh - s, :s], cs, mid_h)
    out[cs:cs + mid_h, cs + mid_w:] = rs(arr[s:mh - s, mw - s:], cs, mid_h)

    # Interior cotton-rag paper center
    out[cs:cs + mid_h, cs:cs + mid_w] = rs(arr[s:mh - s, s:mw - s], mid_w, mid_h)
    return out


def _plate_rounded_mask(pw, ph, H):
    scale = 4
    rad = max(2, int(round(4.0 * H / 1080.0)))
    hi = Image.new("L", (pw * scale, ph * scale), 0)
    ImageDraw.Draw(hi).rounded_rectangle([0, 0, pw * scale - 1, ph * scale - 1], radius=rad * scale, fill=255)
    return np.asarray(hi.resize((pw, ph), Image.Resampling.LANCZOS), dtype=np.float32) * (1.0 / 255.0)


def _plate_slanted_axis(pw, ph, slant=0.09):
    """Normalized [0, 1] left-to-right slanted coordinate grid matching raking light sweep direction."""
    xs = np.linspace(0.0, 1.0, pw, dtype=np.float32)[None, :]
    ys = np.linspace(-0.5, 0.5, ph, dtype=np.float32)[:, None]
    s = xs + ys * float(slant)
    lo, hi = float(s.min()), float(s.max())
    return (s - lo) / max(hi - lo, 1e-6)


def _plate_soft_wipe_mask(layer, progress, feather=0.35):
    """Soft horizontal left-to-right feathered reveal mask using quintic smootherstep."""
    p = min(max(float(progress), 0.0), 1.0)
    if layer is None or p >= 0.999:
        return None
    w = layer.a.shape[1]
    if p <= 0.0:
        return np.zeros((1, w), dtype=np.float32)
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    fth = max(float(feather), 0.05)
    frontier = -fth * 0.5 + (1.0 + fth) * p
    return _smootherstep_arr((frontier - xs) / fth + 0.5)


def _shift_mask_y(a, dy_f):
    """Subpixel vertical shift of a 2D float32 mask by `dy_f` pixels (positive = down)."""
    i0 = int(math.floor(dy_f))
    frac = dy_f - i0
    if frac < 1e-3:
        return a, i0
    if frac > 1.0 - 1e-3:
        return a, i0 + 1
    out = np.zeros((a.shape[0] + 1, a.shape[1]), dtype=np.float32)
    out[:-1] += a * (1.0 - frac)
    out[1:] += a * frac
    return out, i0


def _composite_plate_layer(frame, layer, alpha=1.0, dy=0, mask=None):
    if layer is None or alpha <= 0.001:
        return frame
    src_a = layer.a
    is_solid = not isinstance(layer.bgr, np.ndarray)
    if is_solid and isinstance(dy, float) and abs(dy) > 1e-3:
        src_a, dy_i = _shift_mask_y(src_a, dy)
    else:
        dy_i = int(round(dy))
    lh, lw = src_a.shape[:2]
    x0, y0 = layer.x0, layer.y0 + dy_i
    fx0, fy0 = max(x0, 0), max(y0, 0)
    fx1, fy1 = min(x0 + lw, frame.shape[1]), min(y0 + lh, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0:
        return frame
    sl = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
    a_raw = src_a[sl] * float(alpha)
    if mask is not None:
        m_sl = mask[sl] if mask.shape[0] == lh else mask[:, fx0 - x0:fx1 - x0]
        a_raw = a_raw * m_sl
    a = np.clip(a_raw, 0.0, 1.0)[:, :, None]
    reg = frame[fy0:fy1, fx0:fx1]
    src = layer.bgr[sl] if not is_solid else np.asarray(layer.bgr, dtype=np.float32)
    reg[...] = reg * (1.0 - a) + src * a
    return frame


def _composite_plate_shadow(frame, layer, alpha=1.0, dy=0, wipe_x=None, feather_px=24.0):
    if layer is None or alpha <= 0.001:
        return frame
    lh, lw = layer.a.shape[:2]
    x0, y0 = layer.x0, layer.y0 + int(dy)
    fx0, fy0 = max(x0, 0), max(y0, 0)
    fx1, fy1 = min(x0 + lw, frame.shape[1]), min(y0 + lh, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0:
        return frame
    sl = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
    sh = layer.a[sl] * float(alpha)
    if wipe_x is not None:
        xs = np.arange(fx0, fx1, dtype=np.float32)[None, :]
        wmask = np.clip((float(wipe_x) - xs) / max(float(feather_px), 1.0) + 0.5, 0.0, 1.0)
        sh = sh * (wmask * wmask * (3.0 - 2.0 * wmask))
    frame[fy0:fy1, fx0:fx1] *= (1.0 - sh[:, :, None])
    return frame


def _composite_plate_screen(frame, x0, y0, bgr_add, dy=0):
    """Add soft warm golden flame/raking glow using screen-like blend (never clips harshly)."""
    lh, lw = bgr_add.shape[:2]
    y0_s = int(y0) + int(dy)
    fx0, fy0 = max(int(x0), 0), max(y0_s, 0)
    fx1, fy1 = min(int(x0) + lw, frame.shape[1]), min(y0_s + lh, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0:
        return frame
    sl = (slice(fy0 - y0_s, fy1 - y0_s), slice(fx0 - int(x0), fx1 - int(x0)))
    reg = frame[fy0:fy1, fx0:fx1]
    glow = bgr_add[sl]
    # Screen blend keeps highlights silky golden instead of blowing out to flat white.
    reg[...] = reg + glow * (1.0 - np.clip(reg * (1.0 / 255.0), 0.0, 1.0)) * 0.85 + glow * 0.22
    return frame


def _plate_measure(text, kind, size, tracking_pct, *, kern=True):
    ft = vfx.font(kind, size)
    trk = tracking_pct / 100.0 * size
    if trk > 0:
        adv = [ft.getlength(c) for c in text]
        return ft, trk, adv, sum(adv) + trk * max(0, len(text) - 1)
    if kern:
        k = _kerning(kind)
        if k is not None:
            adv = [ft.getlength(c) for c in text]
            for i in range(len(text) - 1):
                adv[i] += k.pair(text[i], text[i + 1]) * size / k.upem
            return ft, 0.0, adv, sum(adv)
    return ft, 0.0, None, ft.getlength(text)


def _plate_fit_line(text, kind, cap_pct, tracking_pct, max_w, H, *, kern=True, floor_px=6):
    if not text:
        return None
    ratio = vfx.cap_ratio(kind)
    size = max(floor_px, int(round(cap_pct / 100.0 * H / ratio)))
    ft, trk, adv, width = _plate_measure(text, kind, size, tracking_pct, kern=kern)
    if width > max_w > 0:
        size = max(floor_px, min(size - 1, int(size * max_w / width)))
        ft, trk, adv, width = _plate_measure(text, kind, size, tracking_pct, kern=kern)
        while width > max_w and size > floor_px:
            size -= 1
            ft, trk, adv, width = _plate_measure(text, kind, size, tracking_pct, kern=kern)
    return (text, ft, trk, adv, float(width), size, ratio, size * ratio)


def _plate_fit_title(title, kind, cap_pct, max_w, H, *, kern=True, floor_px=6):
    """Fit the title on 1 line when comfortable, or cleanly wrap into 2 balanced lines with auto-shrink so it never overflows."""
    if not title:
        return []
    ratio = vfx.cap_ratio(kind)
    size = max(floor_px, int(round(cap_pct / 100.0 * H / ratio)))
    ft, trk, adv, width = _plate_measure(title, kind, size, 0.0, kern=kern)
    if width <= max_w:
        return [(title, ft, trk, adv, float(width), size, ratio, size * ratio)]
    words = title.split()
    if len(words) < 2:
        one = _plate_fit_line(title, kind, cap_pct, 0.0, max_w, H, kern=kern, floor_px=floor_px)
        return [one] if one is not None else []
    best_split = None
    best_score = None
    for i in range(1, len(words)):
        l1, l2 = " ".join(words[:i]), " ".join(words[i:])
        w1 = _plate_measure(l1, kind, size, 0.0, kern=kern)[3]
        w2 = _plate_measure(l2, kind, size, 0.0, kern=kern)[3]
        score = (max(w1, w2), abs(w1 - w2))
        if best_score is None or score < best_score:
            best_score = score
            best_split = (l1, l2)
    l1, l2 = best_split
    m1 = _plate_measure(l1, kind, size, 0.0, kern=kern)
    m2 = _plate_measure(l2, kind, size, 0.0, kern=kern)
    max_lw = max(m1[3], m2[3])
    if max_lw > max_w > 0:
        size = max(floor_px, min(size - 1, int(size * max_w / max_lw)))
        m1 = _plate_measure(l1, kind, size, 0.0, kern=kern)
        m2 = _plate_measure(l2, kind, size, 0.0, kern=kern)
        while max(m1[3], m2[3]) > max_w and size > floor_px:
            size -= 1
            m1 = _plate_measure(l1, kind, size, 0.0, kern=kern)
            m2 = _plate_measure(l2, kind, size, 0.0, kern=kern)
    return [
        (l1, m1[0], m1[1], m1[2], float(m1[3]), size, ratio, size * ratio),
        (l2, m2[0], m2[1], m2[2], float(m2[3]), size, ratio, size * ratio),
    ]


def _plate_render_text(W, fitted_lines, bgr_color, line_centres_y):
    """Render 1 or 2 horizontally centered crisp ink lines (no shadow halo) into a single `_PlateLayer`."""
    if not fitted_lines:
        return None
    pad_x = max(6, int(max(item[5] for item in fitted_lines) * 0.22))
    max_w = max(item[4] for item in fitted_lines)
    cw = int(math.ceil(max_w)) + 2 * pad_x
    x0 = int(round(W / 2.0 - cw / 2.0))

    spans = []
    for (txt, ft, trk, adv, w, sz, _ratio, cap_px), cy in zip(fitted_lines, line_centres_y):
        asc, desc = ft.getmetrics()
        baseline = int(round(cy + cap_px / 2.0))
        spans.append((txt, ft, trk, adv, w, baseline, baseline - asc - 3, baseline + desc + 3))
    y0 = min(s[6] for s in spans)
    y1 = max(s[7] for s in spans)
    ch = max(1, y1 - y0)
    img = Image.new("L", (cw, ch), 0)
    d = ImageDraw.Draw(img)
    for txt, ft, trk, adv, w, baseline, _t, _b in spans:
        by = baseline - y0
        left = cw / 2.0 - w / 2.0
        if adv is None:
            d.text((left, by), txt, font=ft, fill=255, anchor="ls")
        else:
            x = float(left)
            for c, a in zip(txt, adv):
                d.text((x, by), c, font=ft, fill=255, anchor="ls")
                x += a + trk
    a = np.asarray(img, np.float32) / 255.0
    return _PlateLayer(x0, y0, a, bgr_color)


def _plate_build_shadow(px0, py0, px1, py1, H):
    pw, ph = px1 - px0, py1 - py0
    sigma_wide = max(5.0, 0.022 * H)
    sigma_tight = max(2.0, 0.007 * H)
    m = int(math.ceil(3.2 * sigma_wide)) + 2
    dy_wide = max(2, int(round(0.015 * H)))
    dy_tight = max(1, int(round(0.005 * H)))
    mask_wide = np.zeros((ph + 2 * m, pw + 2 * m), np.float32)
    mask_tight = np.zeros((ph + 2 * m, pw + 2 * m), np.float32)
    y_dw = min(m + dy_wide, mask_wide.shape[0] - ph)
    y_dt = min(m + dy_tight, mask_tight.shape[0] - ph)
    mask_wide[y_dw:y_dw + ph, m:m + pw] = 1.0
    mask_tight[y_dt:y_dt + ph, m:m + pw] = 1.0
    sh_wide = cv2.GaussianBlur(mask_wide, (0, 0), sigma_wide) * 0.42
    sh_tight = cv2.GaussianBlur(mask_tight, (0, 0), sigma_tight) * 0.34
    blur = np.clip(1.0 - (1.0 - sh_wide) * (1.0 - sh_tight), 0.0, 0.68).astype(np.float32)
    return _PlateLayer(px0 - m, py0 - m, blur, (0.0, 0.0, 0.0))


def _plate_build_procedural_card(px0, py0, px1, py1, H, palette):
    """Graceful procedural cotton-rag fallback when `style/gae/plaque_master.png` is missing in custom styles."""
    pw, ph = px1 - px0, py1 - py0
    scale = H / 1080.0
    base_rgb = np.array([243.0, 235.0, 217.0], dtype=np.float32)
    tint_rgb = np.asarray(palette["paper_tint_rgb"], dtype=np.float32)
    paper_rgb = base_rgb * 0.87 + tint_rgb * 0.13
    lum = 0.299 * paper_rgb[0] + 0.587 * paper_rgb[1] + 0.114 * paper_rgb[2]
    if lum < 228.0:
        paper_rgb = np.clip(paper_rgb * (232.0 / max(lum, 1.0)), 0.0, 250.0)
    paper_bgr = paper_rgb[::-1]
    eng_bgr = np.asarray(palette["engraving_ink_rgb"], dtype=np.float32)[::-1]

    bgr = np.broadcast_to(paper_bgr[None, None, :], (ph, pw, 3)).copy()
    frame_a = np.zeros((ph, pw), np.float32)

    def draw_hairline(inset, thickness, alpha):
        x0, y0 = inset, inset
        x1, y1 = pw - inset, ph - inset
        if x1 - x0 <= 2 * thickness or y1 - y0 <= 2 * thickness:
            return
        t = thickness
        for sl in (
            (slice(y0, y0 + t), slice(x0, x1)),
            (slice(y1 - t, y1), slice(x0, x1)),
            (slice(y0 + t, y1 - t), slice(x0, x0 + t)),
            (slice(y0 + t, y1 - t), slice(x1 - t, x1)),
        ):
            bgr[sl] = bgr[sl] * (1.0 - alpha) + eng_bgr * alpha
            frame_a[sl] = np.maximum(frame_a[sl], alpha)

    outer_t = max(1, int(round(1.6 * scale)))
    inner_t = max(1, int(round(1.6 * scale)))
    inset = max(4, int(round(14.0 * scale)))
    draw_hairline(0, outer_t, 0.55)
    draw_hairline(inset, inner_t, 0.78)
    rmask = _plate_rounded_mask(pw, ph, H)
    paper_layer = _PlateLayer(px0, py0, rmask * _PLATE_PAPER_ALPHA, bgr)
    frame_layer = _PlateLayer(px0, py0, frame_a * rmask, np.broadcast_to(eng_bgr[None, None, :], (ph, pw, 3)).copy())
    return paper_layer, frame_layer


def _plate_build_surfaces(px0, py0, px1, py1, W, H, palette):
    """Build harmonized 9-sliced `paper_layer` and transparent-center `frame_layer` from bundled master plaque."""
    pw, ph = px1 - px0, py1 - py0
    master = _plate_load_master()
    if master is None:
        return _plate_build_procedural_card(px0, py0, px1, py1, H, palette)

    master_bgr, _mt = master
    harm_bgr, frame_bgr, frame_alpha_m = _plate_harmonize_master(master_bgr, palette, paper_blend=0.13)
    sliced_paper = _plate_nine_slice(harm_bgr, pw, ph, W)
    sliced_frame_bgr = _plate_nine_slice(frame_bgr, pw, ph, W)
    sliced_frame_a = np.clip(_plate_nine_slice(frame_alpha_m, pw, ph, W), 0.0, 1.0)
    rmask = _plate_rounded_mask(pw, ph, H)
    paper_layer = _PlateLayer(px0, py0, rmask * _PLATE_PAPER_ALPHA, np.clip(sliced_paper, 0.0, 255.0))
    frame_layer = _PlateLayer(px0, py0, sliced_frame_a * rmask, np.clip(sliced_frame_bgr, 0.0, 255.0))
    return paper_layer, frame_layer


def _plate_build_rule(W, H, plate_w, cy_px, accent_bgr):
    """2x supersampled ornamental horizontal divider rule with flanking dots & central diamond in dominant_accent."""
    scale = H / 1080.0
    half_line = max(24.0, 0.112 * plate_w)
    d_r = max(2.2, 5.4 * scale)
    gap_d = max(4.0, 12.0 * scale)
    dot_r = max(0.9, 1.8 * scale)
    line_w = max(1.0, 1.7 * scale)

    ss = 2
    rw = int(math.ceil((half_line + dot_r + 3.0) * 2.0))
    rh = max(4, int(math.ceil((d_r + 2.5) * 2.0)))
    hi = Image.new("L", (rw * ss, rh * ss), 0)
    td = ImageDraw.Draw(hi)
    cx = (rw * ss) / 2.0
    cy = (rh * ss) / 2.0
    hl = half_line * ss
    dr = d_r * ss
    gd = gap_d * ss
    tr = dot_r * ss
    lw = max(2, int(round(line_w * ss)))

    td.line([(cx - hl, cy), (cx - dr - gd, cy)], fill=255, width=lw)
    td.line([(cx + dr + gd, cy), (cx + hl, cy)], fill=255, width=lw)
    td.ellipse([cx - hl - tr, cy - tr, cx - hl + tr, cy + tr], fill=255)
    td.ellipse([cx + hl - tr, cy - tr, cx + hl + tr, cy + tr], fill=255)
    td.polygon([(cx, cy - dr), (cx + dr, cy), (cx, cy + dr), (cx - dr, cy)], fill=255)

    mask = np.asarray(hi.resize((rw, rh), Image.Resampling.LANCZOS), dtype=np.float32) * (1.0 / 255.0)
    x0 = int(round(W / 2.0 - rw / 2.0))
    y0 = int(round(cy_px - rh / 2.0))
    return _PlateLayer(x0, y0, mask, accent_bgr)


def _plate_flame_halo(frame_layer, frontier, width, dy, intensity):
    """Build luminous warm golden-amber candlelight/flame halo riding along the active frame-trace frontier."""
    if intensity <= 0.005 or frame_layer is None:
        return None
    fh, fw = frame_layer.a.shape[:2]
    axis = _plate_slanted_axis(fw, fh, slant=0.09)
    # Sharp leading spark right along the traced frontier + broader soft warm raking halo
    d = axis - float(frontier)
    tight = np.exp(-(d * d) / max(2.0 * (width * 0.42) ** 2, 1e-5))
    broad = np.exp(-(d * d) / max(2.0 * (width * 1.45) ** 2, 1e-5))
    # Concentrate glow warmly onto the border/corners so the interior stays crisp & clear over the painting
    sigma = max(4.0, 0.018 * max(fw, fh))
    edge_aura = cv2.GaussianBlur(frame_layer.a, (0, 0), sigma)
    edge_weight = np.clip(frame_layer.a * 1.35 + edge_aura * 1.65, 0.0, 1.4)
    halo = np.clip((tight * 1.15 + broad * 0.52) * edge_weight * float(intensity), 0.0, 1.35)
    if float(halo.max()) < 0.005:
        return None
    flame = np.asarray(_PLAQUE_FLAME_BGR, dtype=np.float32)[None, None, :]
    # Slightly whiter-hot core along the leading spark edge
    core = np.clip(tight * frame_layer.a * float(intensity) * 0.55, 0.0, 0.65)[:, :, None]
    glow = halo[:, :, None] * flame + core * np.array([210.0, 240.0, 255.0], dtype=np.float32)[None, None, :]
    return np.clip(glow, 0.0, 255.0).astype(np.float32)


def _build_plate_layout(ctx, p, palette, *, compact=False):
    """Build the approved Nano Banana Ornate Museum Plaque layers & geometry, cached per frame size/text/palette."""
    W, H = ctx.w, ctx.h
    brand_text = p["text"].upper() if isinstance(p.get("text"), str) else ""
    title_text = p["title"].strip() if (not compact and isinstance(p.get("title"), str)) else ""
    sub_text = p["subtitle"].strip().upper() if (not compact and isinstance(p.get("subtitle"), str)) else ""
    is_compact = compact or not (title_text or sub_text)

    max_plate_w = int(round(0.86 * W))
    min_plate_w = int(round((0.46 if is_compact else 0.62) * W))
    max_plate_h = int(round((0.24 if compact else (0.34 if is_compact else 0.52)) * H))
    min_plate_h = int(round((0.20 if is_compact else 0.40) * H))
    pad_x = (0.072 if is_compact else 0.088) * W
    max_text_w = max(20.0, max_plate_w - 2.0 * pad_x)

    brand_cap = min(float(p["cap_pct"]), 4.6 if is_compact else 5.2)
    brand_fit = _plate_fit_line(brand_text, "eb_medium", brand_cap, float(p["tracking_pct"]), max_text_w, H, kern=False)
    title_fits = _plate_fit_title(title_text, "eb_italic", float(p["title_cap_pct"]), max_text_w, H, kern=True)
    sub_fit = _plate_fit_line(sub_text, "eb_regular", float(p["sub_cap_pct"]), float(p["sub_tracking_pct"]), max_text_w, H, kern=False)

    widths = []
    if brand_fit is not None:
        widths.append(brand_fit[4])
    widths.extend(item[4] for item in title_fits)
    if sub_fit is not None:
        widths.append(sub_fit[4])
    content_w = max(widths) if widths else 0.30 * W
    plate_w = int(round(min(max_plate_w, max(min_plate_w, content_w + 2.0 * pad_x))))
    px0 = (W - plate_w) // 2
    px1 = px0 + plate_w

    scale = H / 1080.0
    rule_h = max(6.0, round(13.0 * scale))
    gap_br = (0.024 if is_compact else 0.030) * H
    gap_rt = 0.035 * H
    gap_ts = (0.040 if len(title_fits) == 2 else 0.034) * H
    title_line_gap = (0.50 * title_fits[0][7]) if len(title_fits) == 2 else 0.0

    content_h = 0.0
    if brand_fit is not None:
        content_h += brand_fit[7]
        if is_compact or title_fits or sub_fit is not None:
            content_h += gap_br + rule_h
        if title_fits or sub_fit is not None:
            content_h += gap_rt
    if title_fits:
        content_h += sum(item[7] for item in title_fits) + title_line_gap
        if sub_fit is not None:
            content_h += gap_ts
    if sub_fit is not None:
        content_h += sub_fit[7]

    pad_y = (0.056 if is_compact else (0.068 if len(title_fits) == 2 else 0.082)) * H
    plate_h = int(round(min(max_plate_h, max(min_plate_h, content_h + 2.0 * pad_y))))
    if compact:
        cy_plate = NAME_Y_PCT / 100.0 * H
        py0 = max(int(round(0.05 * H)), int(round(cy_plate - plate_h / 2.0)))
    else:
        py0 = (H - plate_h) // 2
    py1 = py0 + plate_h

    if content_h > plate_h - 0.09 * H:
        fixed_h = (
            (brand_fit[7] if brand_fit else 0.0)
            + sum(item[7] for item in title_fits)
            + (sub_fit[7] if sub_fit else 0.0)
            + rule_h
        )
        scale_g = max(0.35, (plate_h - 0.09 * H - fixed_h) / max(1.0, gap_br + gap_rt + gap_ts + title_line_gap))
        gap_br *= scale_g
        gap_rt *= scale_g
        gap_ts *= scale_g
        title_line_gap *= scale_g
        content_h = (
            (brand_fit[7] + gap_br + rule_h if brand_fit is not None else 0.0)
            + (gap_rt if brand_fit is not None and (title_fits or sub_fit is not None) else 0.0)
            + (sum(item[7] for item in title_fits) + title_line_gap if title_fits else 0.0)
            + (gap_ts if title_fits and sub_fit is not None else 0.0)
            + (sub_fit[7] if sub_fit is not None else 0.0)
        )

    cur_y = (py0 + py1) / 2.0 - content_h / 2.0
    name_layer = rule_layer = title_layer = sub_layer = None
    name_y_pct = title_y_pct = sub_y_pct = 50.0
    accent_bgr = palette["dominant_accent_bgr"]

    if brand_fit is not None:
        brand_cy = cur_y + brand_fit[7] / 2.0
        name_layer = _plate_render_text(W, [brand_fit], _PLATE_INK_BGR, [brand_cy])
        name_y_pct = 100.0 * brand_cy / H
        cur_y += brand_fit[7]
        if is_compact or title_fits or sub_fit is not None:
            cur_y += gap_br
            rule_cy = cur_y + rule_h / 2.0
            rule_layer = _plate_build_rule(W, H, plate_w, rule_cy, accent_bgr)
            cur_y += rule_h
        if title_fits or sub_fit is not None:
            cur_y += gap_rt

    if title_fits:
        t_centres = []
        for idx, item in enumerate(title_fits):
            if idx > 0:
                cur_y += title_line_gap
            t_centres.append(cur_y + item[7] / 2.0)
            cur_y += item[7]
        title_layer = _plate_render_text(W, title_fits, _PLATE_INK_BGR, t_centres)
        title_y_pct = 100.0 * (sum(t_centres) / len(t_centres)) / H
        if sub_fit is not None:
            cur_y += gap_ts

    if sub_fit is not None:
        sub_cy = cur_y + sub_fit[7] / 2.0
        sub_layer = _plate_render_text(W, [sub_fit], _PLATE_SUB_BGR, [sub_cy])
        sub_y_pct = 100.0 * sub_cy / H

    shadow_layer = _plate_build_shadow(px0, py0, px1, py1, H)
    paper_layer, frame_layer = _plate_build_surfaces(px0, py0, px1, py1, W, H, palette)
    axis = _plate_slanted_axis(plate_w, plate_h, slant=0.09)
    return {
        "rect": (px0, py0, px1, py1),
        "shadow": shadow_layer,
        "card": paper_layer,
        "frame": frame_layer,
        "axis": axis,
        "rule": rule_layer,
        "name": name_layer,
        "title": title_layer,
        "sub": sub_layer,
        "palette": palette,
        "title_lines": [item[0] for item in title_fits],
        "name_y_pct": name_y_pct,
        "title_y_pct": title_y_pct,
        "sub_y_pct": sub_y_pct,
        "unfitted": _unfitted_lines(p, ("text", "title", "subtitle") if not compact else ("text",),
                                    (name_layer, title_layer, sub_layer) if not compact else (name_layer,)),
    }


@technique("ID-BRAND-04", "base")
class BrandRakingSweep(_IdBase):
    """The channel ident (Nano Banana Ornate Museum Plaque + painting-color harmonization) over grazing-relief painting.

    Extracts the painting's dominant museum accent once to harmonize the bundled 9-sliced cotton-rag plaque
    (`style/gae/plaque_master.png`), engraved double border, corner acanthus flourishes, and diamond divider rule.
    Animation traces the ornate frame with warm golden candlelight glow, unfurls the full archival card behind it,
    reveals staggered crisp black typography (`#141414` / `#2A241E`), holds with a whisper-subtle warm shimmer, and
    fades out cleanly to the exact unoccluded `CAM-01` painting frame.
    """

    def nominal_s(self):
        return float(self.p["nominal_s"])

    def _paint_rect_raw(self, view):
        """Painted surface rectangle `(x0, y0, x1, y1)` in canvas px (respects `content_box` when present)."""
        asset = self.ctx.asset(self.key) or {}
        cb = CB.clean(asset.get("content_box"), view.img.w, view.img.h)
        if cb is not None:
            x0, y0 = view.to_screen(cb[0], cb[1])
            x1, y1 = view.to_screen(cb[2], cb[3])
            return (float(x0), float(y0), float(x1), float(y1))
        return tuple(float(v) for v in view.img.rect(view.cx, view.cy, view.z, self.ctx.w, self.ctx.h))

    def _paint_rect_visible(self, view):
        """Painted surface rectangle clipped to the visible canvas `[0, W] x [0, H]`."""
        W, H = float(self.ctx.w), float(self.ctx.h)
        x0, y0, x1, y1 = self._paint_rect_raw(view)
        vx0 = min(max(x0, 0.0), W - 1.0)
        vy0 = min(max(y0, 0.0), H - 1.0)
        vx1 = max(vx0 + 1.0, min(W, x1))
        vy1 = max(vy0 + 1.0, min(H, y1))
        return vx0, vy0, vx1, vy1

    def _resolve_region(self, img):
        reg = self.p.get("region")
        if reg is None or reg == "":
            cb = CB.clean((self.ctx.asset(self.key) or {}).get("content_box"), img.w, img.h)
            if cb is not None:
                return (cb[0] + cb[2]) / 2.0, (cb[1] + cb[3]) / 2.0, 0.11 * (cb[2] - cb[0]), 0.11 * (cb[3] - cb[1])
            return img.w / 2.0, img.h / 2.0, 0.11 * img.w, 0.11 * img.h
        if isinstance(reg, str):
            r = (self.ctx.asset(self.key).get("regions") or {}).get(reg)
            if r is None:
                rx_src, ry_src = self.ctx.point(reg, self.key)
                return rx_src, ry_src, 0.11 * img.w, 0.11 * img.h
            return float(r["x"]), float(r["y"]), float(r.get("rx") or 0.11 * img.w), float(r.get("ry") or 0.11 * img.h)
        return float(reg[0]), float(reg[1]), 0.11 * img.w, 0.11 * img.h

    def _region_screen(self, view):
        rx_src, ry_src, rrx, rry = self._resolve_region(view.img)
        sx, sy = view.to_screen(rx_src, ry_src)
        if self.whole_painting:
            return sx, sy, rrx * view.z, rry * view.z
        W, H = self.ctx.w, self.ctx.h
        vx0, vy0, vx1, vy1 = self._paint_rect_visible(view)
        lo_x, hi_x = max(vx0, 0.10 * W), min(vx1, 0.90 * W)
        sx = min(max(sx, lo_x), hi_x) if lo_x <= hi_x else min(max(sx, vx0), vx1)
        lo_y, hi_y = max(vy0, 0.14 * H), min(vy1, 0.86 * H)
        sy = min(max(sy, lo_y), hi_y) if lo_y <= hi_y else min(max(sy, vy0), vy1)
        scale = float(self.p["spot_scale"])
        min_rx = (REST_MIN_RX_PCT / 100.0) * W
        min_ry = (REST_MIN_RY_PCT / 100.0) * H
        srx = min(max(rrx * view.z * 1.45 * scale, min_rx), 0.25 * W)
        sry = min(max(rry * view.z * 1.55 * scale, min_ry), 0.185 * H)
        return sx, sy, srx, sry

    def __init__(self, tid, shot, ctx):
        super().__init__(tid, shot, ctx)
        p = self.p
        self.variant = str(p.get("variant") or "B")
        self.whole_painting = p.get("face_regions") is not None
        self.band = Band(ctx.w, ctx.h, p["band_width_pct"], p["feather"], p["angle_deg"], p["direction"])
        self.is_end_screen = shot.get("id") == SHOT_ID

        self.base_img = ctx.image(self.key)
        asset_path = ctx.asset_path(self.key)
        try:
            asset_mt = os.stat(asset_path).st_mtime_ns
        except OSError:
            asset_mt = id(self.base_img)
        cb = CB.clean((ctx.asset(self.key) or {}).get("content_box"), self.base_img.w, self.base_img.h)
        pal_key = ("idplaque_pal", asset_path, asset_mt, cb)
        self.palette = ctx.cached(pal_key, lambda: _plate_extract_palette(self.base_img, content_box=cb), sizeof=lambda _: 256)

        master = _plate_load_master()
        master_mt = master[1] if master is not None else None
        layout_key = (
            "idplaque_v2", ctx.w, ctx.h, self.is_end_screen, master_mt,
            self.palette["dominant_accent_rgb"], self.palette["engraving_ink_rgb"],
            self.palette["paper_tint_rgb"], self.palette["bevel_tint_rgb"],
            str(p.get("text") or ""), str(p.get("title") or ""), str(p.get("subtitle") or ""),
            float(p["cap_pct"]), float(p["tracking_pct"]),
            float(p["title_cap_pct"]), float(p["sub_cap_pct"]), float(p["sub_tracking_pct"]),
        )
        plate = ctx.cached(
            layout_key,
            lambda: _build_plate_layout(ctx, p, self.palette, compact=self.is_end_screen),
            sizeof=lambda d: sum(
                l.a.nbytes * (4 if isinstance(l.bgr, np.ndarray) else 1)
                for l in (d["shadow"], d["card"], d["frame"], d["rule"], d["name"], d["title"], d["sub"])
                if l is not None
            ) + d["axis"].nbytes + 256,
        )
        self._plate = plate
        self.plate_rect = plate["rect"]
        self.title_lines = plate["title_lines"]
        self.name_cut = plate["name"]
        self.title_layer = plate["title"]
        self.sub_layer = plate["sub"]
        self.name_y_pct = plate["name_y_pct"]
        self.title_y_pct = plate["title_y_pct"]
        self.sub_y_pct = plate["sub_y_pct"]
        self.unfitted_text = plate["unfitted"]
        self.fade_name_at_rest = False

        if self.is_end_screen:
            self.rest_box_pct = (100.0 * self.plate_rect[1] / ctx.h, 100.0 * self.plate_rect[3] / ctx.h)
            return

        t_rest = self.t0 + 0.62 * max(self.t1 - self.t0, 0.1)
        v_rest = self.view(t_rest)
        _, ry_rest, _, sry_rest = self._region_screen(v_rest)
        ry_pct = 100.0 * ry_rest / ctx.h
        sry_pct = 100.0 * sry_rest / ctx.h
        self.rest_box_pct = (ry_pct - sry_pct, ry_pct + sry_pct)

    def _apply_surface(self, f, view, gain_q, warm_q, rel_q, az_rad, el_rad, matte_gain=None):
        """Apply lamp gain, warm tint, and grazing surface relief inside the painted surface only, keeping the matte neutral."""
        W, H = self.ctx.w, self.ctx.h
        p = self.p
        strength = float(p["relief"])
        gain_full = cv2.resize(gain_q, (W, H), interpolation=cv2.INTER_LINEAR)

        x0, y0, x1, y1 = self._paint_rect_raw(view)
        ix0, ix1 = max(0, int(math.floor(x0)) - 1), min(W, int(math.ceil(x1)) + 1)
        iy0, iy1 = max(0, int(math.floor(y0)) - 1), min(H, int(math.ceil(y1)) + 1)

        if matte_gain is None or (x0 <= 0.0 and y0 <= 0.0 and x1 >= W and y1 >= H):
            f *= gain_full[:, :, None]
            if ix1 <= ix0 or iy1 <= iy0:
                return f
            xs_r = np.arange(ix0, ix1, dtype=np.float32) + 0.5
            ys_r = np.arange(iy0, iy1, dtype=np.float32) + 0.5
            ax_r = np.clip(np.minimum(xs_r - x0, x1 - xs_r), 0.0, 1.0)
            ay_r = np.clip(np.minimum(ys_r - y0, y1 - ys_r), 0.0, 1.0)
            rect_mask = (ay_r[:, None] * ax_r[None, :]).astype(np.float32)
            reg = f[iy0:iy1, ix0:ix1]
            roi_gain = gain_full[iy0:iy1, ix0:ix1]
        else:
            mg = float(matte_gain)
            if ix1 <= ix0 or iy1 <= iy0:
                f *= mg
                return f
            if iy0 > 0:
                f[:iy0, :] *= mg
            if iy1 < H:
                f[iy1:, :] *= mg
            if ix0 > 0:
                f[iy0:iy1, :ix0] *= mg
            if ix1 < W:
                f[iy0:iy1, ix1:] *= mg
            xs_r = np.arange(ix0, ix1, dtype=np.float32) + 0.5
            ys_r = np.arange(iy0, iy1, dtype=np.float32) + 0.5
            ax_r = np.clip(np.minimum(xs_r - x0, x1 - xs_r), 0.0, 1.0)
            ay_r = np.clip(np.minimum(ys_r - y0, y1 - ys_r), 0.0, 1.0)
            rect_mask = (ay_r[:, None] * ax_r[None, :]).astype(np.float32)
            roi_gain = mg + (gain_full[iy0:iy1, ix0:ix1] - mg) * rect_mask
            reg = f[iy0:iy1, ix0:ix1]
            reg *= roi_gain[:, :, None]

        # Warm lamp tint is confined to the painting surface (never turns the surrounding gallery matte brown).
        warm_full = cv2.resize(warm_q, (W, H), interpolation=cv2.INTER_LINEAR)
        a = (warm_full[iy0:iy1, ix0:ix1] * rect_mask)[:, :, None]
        if float(a.max()) > 1e-4:
            reg *= (1.0 - a * vfx._WARM_BGR)
            reg += (255.0 * a) * vfx._WARM_BGR

        if strength <= 1e-4 or float(rel_q.max()) <= 1e-4:
            return f

        k = int(round(math.log2(1.0 / view.z))) if view.z < 1.0 else 0
        k = max(0, min(k, len(view.img.levels) - 1))
        grad2 = _relief_gradients(self.ctx, self.key, view.img, k)
        gx, gy, pmask = _warp_relief_roi(view.img, k, grad2, view.cx, view.cy, view.z, W, H, ix0, iy0, ix1, iy1, paint_rect=(x0, y0, x1, y1))
        rel_full = cv2.resize(rel_q, (W, H), interpolation=cv2.INTER_LINEAR)
        rw = rel_full[iy0:iy1, ix0:ix1] * pmask

        cot_el = math.cos(el_rad) / max(math.sin(el_rad), 0.27)
        lx, ly = math.cos(az_rad), math.sin(az_rad)
        u = -(gx * lx + gy * ly) * (strength * 0.22 * cot_el)
        pos = np.maximum(u, 0.0)
        neg = np.maximum(-u, 0.0)
        delta = 0.65 * np.tanh(pos / 0.65) - 0.50 * np.tanh(neg / 0.50)
        shade = 1.0 + delta * rw
        reg *= shade[:, :, None]

        crest = np.maximum(pos - 0.28, 0.0)
        sheen = (0.11 * np.tanh(crest / 0.65) * rw)[:, :, None]
        if float(sheen.max()) > 1e-4:
            reg += sheen * roi_gain[:, :, None] * (vfx._WARM_BGR * 255.0)
        return f

    def _draw_plate_animated(
        self, f, *, p_trace, flame_env, p_unfurl, a_brand, a_rule, a_title, a_sub, fade_out, dy,
        dy_brand=0.0, dy_title=0.0, dy_sub=0.0, brand_wipe=None, title_wipe=None,
        shimmer_pos=None, shimmer_env=0.0,
    ):
        """Composite animated ornate plaque: frame-trace + warm golden flame-glow -> paper unfurl -> silky staggered ink."""
        pl = self._plate
        if fade_out <= 0.001:
            return f
        px0, py0, px1, py1 = pl["rect"]
        pw = max(1, px1 - px0)
        axis = pl["axis"]

        # 1. Paper unfurl wipe + soft museum drop shadow (Phase 2 -> Hold)
        if p_unfurl > 0.001:
            if p_unfurl >= 0.999:
                paper_mask = None
                _composite_plate_shadow(f, pl["shadow"], fade_out, dy)
            else:
                frontier_p = -0.14 + 1.28 * float(p_unfurl)
                t_p = np.clip((frontier_p - axis) / 0.20 + 0.5, 0.0, 1.0)
                paper_mask = _smootherstep_arr(t_p)
                wipe_x = px0 + frontier_p * pw
                _composite_plate_shadow(f, pl["shadow"], fade_out, dy, wipe_x=wipe_x, feather_px=max(16.0, 0.14 * pw))
            _composite_plate_layer(f, pl["card"], fade_out, dy, mask=paper_mask)

            # Soft leading warm-gold light sheen along the unfurling paper frontier.
            if 0.01 < p_unfurl < 0.99:
                frontier_p = -0.14 + 1.28 * float(p_unfurl)
                dp = axis - frontier_p
                edge_sheen = np.exp(-(dp * dp) / (2.0 * 0.065 * 0.065)) * pl["card"].a * float(fade_out) * 0.32
                if float(edge_sheen.max()) > 0.003:
                    flame = np.asarray(_PLAQUE_FLAME_BGR, dtype=np.float32)[None, None, :]
                    _composite_plate_screen(f, px0, py0, edge_sheen[:, :, None] * flame, dy=dy)

            # Whisper-subtle warm raking shimmer drifting gently across the cotton paper during hold (under crisp ink).
            if shimmer_env > 0.002 and shimmer_pos is not None:
                ds = axis - float(shimmer_pos)
                sh_band = np.exp(-(ds * ds) / (2.0 * 0.16 * 0.16)) * pl["card"].a * float(shimmer_env) * float(fade_out)
                if float(sh_band.max()) > 0.002:
                    sh_tint = np.array([225.0, 240.0, 255.0], dtype=np.float32)[None, None, :]
                    y0_s = int(py0) + int(dy)
                    fx0, fy0 = max(px0, 0), max(y0_s, 0)
                    fx1, fy1 = min(px1, f.shape[1]), min(y0_s + pl["card"].a.shape[0], f.shape[0])
                    if fx1 > fx0 and fy1 > fy0:
                        sl = (slice(fy0 - y0_s, fy1 - y0_s), slice(fx0 - px0, fx1 - px0))
                        reg = f[fy0:fy1, fx0:fx1]
                        reg[...] = np.clip(reg + sh_band[sl][:, :, None] * 0.055 * sh_tint, 0.0, 255.0)

        # 2. Ornate engraved frame + beveled rim trace (Phase 1, seamlessly locked with paper card)
        if p_trace > 0.001 and p_unfurl < 0.999:
            frame_vis = (1.0 - float(p_unfurl)) if p_unfurl > 0.001 else 1.0
            # Keep frame solidly visible until paper completely covers it (no dip during handoff).
            frame_alpha = float(fade_out) * min(1.0, max(frame_vis, 1.0 - max(0.0, p_unfurl - 0.72) / 0.28))
            if p_trace >= 0.999:
                frame_mask = None
            else:
                frontier_f = -0.10 + 1.20 * float(p_trace)
                t_f = np.clip((frontier_f - axis) / 0.16 + 0.5, 0.0, 1.0)
                frame_mask = _smootherstep_arr(t_f)
            _composite_plate_layer(f, pl["frame"], frame_alpha, dy, mask=frame_mask)

            if flame_env > 0.005:
                frontier_f = -0.10 + 1.20 * float(p_trace)
                glow = _plate_flame_halo(pl["frame"], frontier_f, width=0.105, dy=dy, intensity=float(flame_env) * float(fade_out))
                if glow is not None:
                    _composite_plate_screen(f, px0, py0, glow, dy=dy)

        # 3. Silky staggered crisp typography + center-outward diamond divider (drawn above paper/shimmer)
        if a_brand > 0.001 and pl["name"] is not None:
            bmask = _plate_soft_wipe_mask(pl["name"], brand_wipe, feather=0.35) if brand_wipe is not None else None
            _composite_plate_layer(f, pl["name"], a_brand * fade_out, dy + dy_brand, mask=bmask)
        if a_rule > 0.001 and pl["rule"] is not None:
            rl = pl["rule"]
            if a_rule >= 0.999:
                rmask = None
            else:
                rw_l = rl.a.shape[1]
                cx_norm = np.abs(np.linspace(-1.0, 1.0, rw_l, dtype=np.float32))[None, :]
                rmask = _smootherstep_arr((float(a_rule) * 1.28 - cx_norm) / 0.28)
            _composite_plate_layer(f, rl, float(a_rule) * fade_out, dy, mask=rmask)
        if a_title > 0.001 and pl["title"] is not None:
            tmask = _plate_soft_wipe_mask(pl["title"], title_wipe, feather=0.35) if title_wipe is not None else None
            _composite_plate_layer(f, pl["title"], a_title * fade_out, dy + dy_title, mask=tmask)
        if a_sub > 0.001 and pl["sub"] is not None:
            _composite_plate_layer(f, pl["sub"], a_sub * fade_out, dy + dy_sub)
        return f

    def finish(self, f, t):
        W, H = self.ctx.w, self.ctx.h
        p = self.p
        scale = H / 1080.0
        settle_px = 8.0 * scale

        if self.is_end_screen:
            elapsed = max(0.0, t - self.t0)
            p_dim = ss01(elapsed, 0.0, 0.6)
            gain = 1.0 - (1.0 - float(p["wake"])) * p_dim
            f = vfx.gain_in_place(f, gain)
            # Trace frame + unfurl compact plaque over 0.4s -> 1.6s, then hold 100% pixel-steady for elapsed >= 1.6s.
            p_trace = _ss_sine(ramp01(elapsed, 0.4, 0.65))
            flame_env = math.sin(math.pi * ramp01(elapsed, 0.4, 0.80)) if elapsed < 1.2 else 0.0
            p_unfurl = ss01(elapsed, 0.65, 0.70)
            a_brand = ss01(elapsed, 0.90, 0.70)
            a_rule = ss01(elapsed, 0.95, 0.65)
            dy = int(round((1.0 - ss01(elapsed, 0.4, 1.2)) * settle_px))
            return self._draw_plate_animated(
                f,
                p_trace=p_trace,
                flame_env=flame_env * 0.92,
                p_unfurl=p_unfurl,
                a_brand=a_brand,
                a_rule=a_rule,
                a_title=0.0,
                a_sub=0.0,
                fade_out=1.0,
                dy=dy,
            )

        u = min(max(self.tau(t) / max(self.nominal, 0.1), 0.0), 1.0)
        if u >= 0.999:
            return f

        floor = float(p["floor"])
        wake = float(p["wake"])
        warm = float(p["warm"])
        angle_deg = float(p["angle_deg"])
        feather = float(p["feather"])
        view = self.view(t)
        rx_s, ry_s, srx, sry = self._region_screen(view)

        qres = 4
        gw, gh = W // qres, H // qres
        xs = (np.arange(gw, dtype=np.float32) + 0.5) * qres
        ys = (np.arange(gh, dtype=np.float32) + 0.5) * qres

        # Act 1 (u: 0.00 -> 0.32): classic dramatic dark-to-lit raking-light sweep (no plaque yet).
        # Act 2 (u: 0.31 -> 0.95): canvas settles into a warm lit gallery glow behind the ornate plaque,
        #                          then opens smoothly to 1.0 full unoccluded painting by u >= 0.999.
        p_settle = _smootherstep(ramp01(u, 0.28, 0.14))
        p_open = _smootherstep(ramp01(u, 0.84, 0.13))
        amb_lvl = min(max(wake + 0.34, 0.58), 0.70)
        peak_lvl = min(max(amb_lvl + 0.18, 0.78), 0.90)
        matte_gain = floor + (1.0 - floor) * p_open

        if self.variant == "A":
            q_band = _ss_sine(ramp01(u, 0.02, 0.30))
            s = self.band.s_grid(q_band, xs, ys)
            b_band = self.band.profile(s)
            r_band = vfx.smoothstep(-s / self.band.half)
            p_rest = ss01(u, 0.28, 0.16)
            pool_x, pool_y = _brand_region_radii(srx, sry, p["spot_scale"], 0.55) if self.whole_painting else (srx * 1.15, sry * 1.25)
            pool = _tilted_pool(xs, ys, rx_s, ry_s, pool_x, pool_y, 0.0 if self.whole_painting else angle_deg, 0.55)
            beam = np.maximum(b_band, p_rest * pool)
            bg_sweep = floor + (wake - floor) * r_band
            gain_sweep = bg_sweep + (1.0 - bg_sweep) * beam
            gain_hold = amb_lvl + (peak_lvl - amb_lvl) * beam
            gain_q = gain_sweep + (gain_hold - gain_sweep) * p_settle
            gain_q = (gain_q + (1.0 - gain_q) * p_open).astype(np.float32)
            warm_sweep = warm * beam
            warm_hold = warm * 0.55 * (0.28 + 0.72 * beam)
            warm_q = ((warm_sweep + (warm_hold - warm_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            rel_sweep = np.clip(0.32 * r_band + 0.95 * beam, 0.0, 1.0)
            rel_hold = np.clip(0.32 + 0.68 * beam, 0.0, 1.0)
            rel_q = ((rel_sweep + (rel_hold - rel_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            az_rad = math.radians(angle_deg) + (math.pi if self.band.sign < 0 else 0.0)
            el_deg = 14.0 + 76.0 * p_open
        elif self.variant == "B":
            vx0, vy0, vx1, vy1 = self._paint_rect_visible(view)
            vw, vh = vx1 - vx0, vy1 - vy0
            x_left, x_right = vx0 + 0.02 * vw, vx1 - 0.02 * vw
            x_start, x_mid = (x_right, x_left) if self.band.sign < 0 else (x_left, x_right)
            by1 = vy0 + 0.44 * vh
            beam_feather = max(feather, 0.52)
            brx1, bry1 = min(0.18 * W, 0.38 * vw), min(0.26 * H, 0.44 * vh)
            rest_rx, rest_ry = _brand_region_radii(srx, sry, p["spot_scale"], beam_feather) if self.whole_painting else (srx * 1.25, sry * 1.35)
            az0 = math.radians(angle_deg) + (math.pi if self.band.sign < 0 else 0.0)
            p1 = _ss_sine(ramp01(u, 0.02, 0.30))
            p2 = ss01(u, 0.32, 0.20)
            p_beam_in = ss01(u, 0.01, 0.05)
            q_reveal = _ss_sine(ramp01(u, 0.02, 0.30))
            wake_q = self.band.reveal(self.band.s_grid(q_reveal, xs, ys))
            if u < 0.32:
                bx, by = x_start + (x_mid - x_start) * p1, by1
                brx, bry = brx1, bry1
                az_rad = az0
            else:
                arc = min(0.05 * H, 0.08 * vh) * math.sin(math.pi * p2)
                bx = min(max(x_mid + (rx_s - x_mid) * p2, vx0), vx1)
                by = min(max(by1 + (ry_s - by1) * p2 + arc, vy0), vy1)
                brx, bry = brx1 + (rest_rx - brx1) * p2, bry1 + (rest_ry - bry1) * p2
                az_rad = az0 * (1.0 - p2) + math.atan2(ry_s - by1, rx_s - x_mid) * p2
            beam_angle = angle_deg * (1.0 - p2) if self.whole_painting else angle_deg
            beam_q = _tilted_pool(xs, ys, bx, by, brx, bry, beam_angle, beam_feather) * p_beam_in
            bg_sweep = floor + (wake - floor) * wake_q * 0.85
            gain_sweep = bg_sweep + (1.0 - bg_sweep) * beam_q
            gain_hold = amb_lvl + (peak_lvl - amb_lvl) * beam_q
            gain_q = gain_sweep + (gain_hold - gain_sweep) * p_settle
            gain_q = (gain_q + (1.0 - gain_q) * p_open).astype(np.float32)
            warm_sweep = warm * beam_q
            warm_hold = warm * 0.55 * (0.28 + 0.72 * beam_q)
            warm_q = ((warm_sweep + (warm_hold - warm_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            rel_sweep = np.clip(0.18 * wake_q + 0.92 * beam_q, 0.0, 1.0)
            rel_hold = np.clip(0.32 + 0.68 * beam_q, 0.0, 1.0)
            rel_q = ((rel_sweep + (rel_hold - rel_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            el_deg = 14.0 + 76.0 * p_open
        else:
            p_mid = _ss_sine(ramp01(u, 0.02, 0.30))
            p_hold = ramp01(u, 0.32, 0.52)
            p_rest = ss01(u, 0.28, 0.20)
            el_deg = 10.0 + 11.0 * p_mid + 8.0 * p_hold + 61.0 * p_open
            el_rad = math.radians(min(el_deg, 90.0))
            nx = (xs[None, :] / W - 0.5) * 0.55 + (ys[:, None] / H - 0.5) * 0.25
            falloff = np.clip(1.0 - nx * (0.34 * math.cos(el_rad)), 0.74, 1.22)
            pool_x, pool_y = _brand_region_radii(srx, sry, p["spot_scale"], 0.58) if self.whole_painting else (srx * 1.25, sry * 1.35)
            pool = _tilted_pool(xs, ys, rx_s, ry_s, pool_x, pool_y, 0.0 if self.whole_painting else angle_deg, 0.58)
            base_lvl = max(floor, 0.11) + 0.12 * p_mid + 0.05 * p_hold
            gain_sweep = np.clip(base_lvl * falloff, 0.0, 1.0)
            gain_sweep = gain_sweep + (1.0 - gain_sweep) * (p_rest * pool * 0.96)
            gain_hold = np.clip(amb_lvl * falloff, 0.0, 1.0)
            gain_hold = gain_hold + (peak_lvl - gain_hold) * (p_rest * pool * 0.90)
            gain_q = gain_sweep + (gain_hold - gain_sweep) * p_settle
            gain_q = (gain_q + (1.0 - gain_q) * p_open).astype(np.float32)
            warm_sweep = warm * (0.28 + 0.72 * p_rest * pool)
            warm_hold = warm * 0.55 * (0.30 + 0.70 * p_rest * pool)
            warm_q = ((warm_sweep + (warm_hold - warm_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            rel_sweep = 0.70 + 0.30 * p_rest * pool
            rel_hold = 0.65 + 0.35 * p_rest * pool
            rel_q = ((rel_sweep + (rel_hold - rel_sweep) * p_settle) * (1.0 - p_open)).astype(np.float32)
            az_rad = math.radians(angle_deg - 18.0)

        f = self._apply_surface(f, view, gain_q, warm_q, rel_q, az_rad, math.radians(min(el_deg, 90.0)), matte_gain=matte_gain)

        # Phase 1 (0.31 -> 0.45): golden candlelight/flame-glow traces ornate frame & 4 acanthus corner flourishes (transparent center)
        p_trace = _ss_sine(ramp01(u, 0.31, 0.14))
        flame_in = _smootherstep(ramp01(u, 0.31, 0.03))
        flame_out = 1.0 - _smootherstep(ramp01(u, 0.42, 0.08))
        flame_env = flame_in * flame_out * 1.05

        # Phase 2 (0.41 -> 0.53): feathered cotton-rag archival paper & drop shadow unfurl smoothly left-to-right
        p_unfurl = _smootherstep(ramp01(u, 0.41, 0.12))

        # Phase 3 (0.43 -> 0.69): generous overlapping silky reveals (~1.2-1.3s each) via quintic smootherstep
        p_brand = ramp01(u, 0.43, 0.14)
        a_brand = _smootherstep(p_brand)
        a_rule = _smootherstep(ramp01(u, 0.48, 0.13))
        p_title = ramp01(u, 0.51, 0.14)
        a_title = _smootherstep(p_title)
        a_sub = _smootherstep(ramp01(u, 0.56, 0.13))

        if max(p_trace, p_unfurl, a_brand, a_rule, a_title, a_sub) <= 0.001:
            return f

        # Phase 4 (0.69 -> 0.84): calm full-card hold with whisper-subtle warm shimmer
        shimmer_u = ramp01(u, 0.69, 0.15)
        shimmer_env = math.sin(math.pi * shimmer_u) if (0.69 < u < 0.84) else 0.0
        shimmer_pos = -0.25 + 1.50 * shimmer_u

        # Phase 5 (0.84 -> 0.95): graceful ~1.0s smootherstep dissolve back to unoccluded painting (u >= 0.999 == f)
        fade_out = 1.0 - _smootherstep(ramp01(u, 0.84, 0.11))

        dy = int(round((1.0 - _smootherstep(ramp01(u, 0.31, 0.24))) * settle_px))
        dy_brand = (1.0 - a_brand) * 5.0 * scale
        dy_title = (1.0 - a_title) * 6.0 * scale
        dy_sub = (1.0 - a_sub) * 4.0 * scale

        return self._draw_plate_animated(
            f,
            p_trace=p_trace,
            flame_env=flame_env,
            p_unfurl=p_unfurl,
            a_brand=a_brand,
            a_rule=a_rule,
            a_title=a_title,
            a_sub=a_sub,
            fade_out=fade_out,
            dy=dy,
            dy_brand=dy_brand,
            dy_title=dy_title,
            dy_sub=dy_sub,
            brand_wipe=a_brand,
            title_wipe=a_title,
            shimmer_pos=shimmer_pos,
            shimmer_env=shimmer_env,
        )

    @classmethod
    def default_params(cls, tid, spec, context, bundle):
        d = cls._defaults(tid, spec, context, bundle)
        name = bundle.sv("identity", "channel_name", None)
        if isinstance(name, str) and name.strip():
            d["text"] = name
        reg = context.get("region") or context.get("focus")
        if reg is not None:
            d["region"] = reg
        return d
