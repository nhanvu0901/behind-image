"""ID-BRAND-04: the raking light sweep ident (variants A, B, C).

Tests registration, non-interference with existing style defaults, frame rendering across variants and painting layouts
(textured, flat, portrait, landscape, top/middle/bottom regions), relief modulation vs relief=0, return to plain picture
at end, and purity as a function of time.
"""
from __future__ import annotations

import numpy as np
import pytest

from bti.engine import base, registry as R
from bti.engine.techniques import identity as ID
from test_identity import CAM_FULL, H, W, make_lab, ov, renderer, shot

TID = "ID-BRAND-04"
VARIANTS = ("A", "B", "C")


def _textured_painting(w=1200, h=1600):
    """Synthetic oil-painting-like texture with impasto ridges and tonal variation (no external file)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    pat = (
        115.0
        + 38.0 * np.sin(xx / 19.0 + 0.4 * np.cos(yy / 17.0))
        + 26.0 * np.cos(yy / 13.0 - 0.3 * np.sin(xx / 23.0))
        + 14.0 * np.sin((xx + yy) / 7.5)
    )
    bgr = np.stack([pat * 0.85, pat * 0.96, pat * 1.05], axis=-1)
    return np.clip(bgr, 15, 240).astype(np.uint8)


def _make_lab_regions(tmp_path, shots, regions, *, image, name, end):
    p = make_lab(tmp_path, shots, image=image, name=name, end=end)
    sb = p.storyboard()
    sb["assets"]["G"]["regions"] = regions
    for s in sb["shots"]:
        if s["technique"] == TID and s["params"].get("_pending_region"):
            s["params"]["region"] = s["params"].pop("_pending_region")
    p.save(sb)
    assert [i for i in p.validate() if i["level"] == "error"] == []
    return p


@pytest.mark.parametrize("variant", VARIANTS)
def test_variants_render_start_middle_rest_and_end(tmp_path, variant):
    img = _textured_painting()
    cam = [{"at": {"rel": 0.0}, "cx": 600, "cy": 800, "zoom": 0.62, "ease": "linear"},
           {"at": {"rel": 1.0}, "cx": 600, "cy": 800, "zoom": 0.66, "ease": "linear"}]
    p = _make_lab_regions(
        tmp_path,
        [shot(1, 0.0, TID, {"variant": variant, "_pending_region": "DETAIL", "title": "A Question About the Surface", "subtitle": "Untitled Study · Painter, 1650"}, camera=cam),
         shot(2, 8.0, "CAM-01", camera=cam)],
        {"DETAIL": {"x": 620, "y": 720, "rx": 120, "ry": 110}},
        image=img, name=f"tex_{variant}", end=12.0,
    )

    for t in (0.6, 2.0, 5.2, 7.99):
        fr = p.frame_at(t, 640)
        assert fr.shape == (360, 640, 3) and fr.dtype == np.uint8

    # End state returns cleanly to the plain CAM-01 painting (same shot timing so camera matches).
    plain = make_lab(tmp_path, [shot(1, 0.0, "CAM-01", camera=cam), shot(2, 8.0, "CAM-01", camera=cam)], image=img, name=f"plain_{variant}", end=12.0)
    assert np.array_equal(p.frame_at(7.999, 640), plain.frame_at(7.999, 640))


def test_channel_title_and_subtitle_move_independently_of_the_channel_name(tmp_path):
    """Long title wraps cleanly inside the centered Gallery Paper Plate with black ink on archival paper #F3EBD9."""
    params = {"variant": "B", "face_regions": [],
              "title": "Caspar David Friedrich - Kreidefelsen auf Rügen (1818)",
              "subtitle": "Caspar David Friedrich, 1818"}
    p = _make_lab_regions(
        tmp_path, [shot(1, 0.0, TID, params)],
        {"FACE": {"x": 960, "y": 728, "rx": 600, "ry": 207}},
        image=np.full((H, W, 3), 90, np.uint8), name="blocked", end=9.1,
    )
    doc = p.storyboard()
    doc["shots"][0]["params"]["face_regions"] = ["FACE"]
    p.use_draft(doc)
    brand = renderer(p, 6.5)
    frame = p.frame_at(6.5, W)
    px0, py0, px1, py1 = brand.plate_rect
    assert 0.56 * W <= px1 - px0 <= 0.88 * W
    assert 0.34 * H <= py1 - py0 <= 0.60 * H
    assert abs(((px0 + px1) / 2.0) - W / 2.0) <= 2.0
    assert abs(((py0 + py1) / 2.0) - H / 2.0) <= 2.0
    assert brand.unfitted_text == []
    assert 1 <= len(brand.title_lines) <= 2
    for layer in (brand.name_cut, brand.title_layer, brand.sub_layer):
        assert layer is not None
        assert px0 < layer.x0 and layer.x0 + layer.a.shape[1] < px1
        assert py0 < layer.y0 and layer.y0 + layer.a.shape[0] < py1
    # Title pixels render as crisp dark charcoal/black ink on light archival paper (#F3EBD9).
    tl = brand.title_layer
    title_crop = frame[tl.y0:tl.y0 + tl.a.shape[0], tl.x0:tl.x0 + tl.a.shape[1]]
    assert int(title_crop.min()) <= 35
    # Clean cotton paper inside plate (away from corner flourishes & centered text) keeps high luminance >= 222.
    mid_y = (py0 + py1) // 2
    paper = frame[mid_y, px0 + 60].astype(np.float32)
    paper_lum = 0.114 * paper[0] + 0.587 * paper[1] + 0.299 * paper[2]
    assert paper_lum >= 222.0 and paper[2] > paper[1] > paper[0]


@pytest.mark.parametrize("tid", ["ID-LABEL-01", "ID-MARK-01", "ID-MARK-02"])
def test_wide_identity_text_fits_inside_the_frame(tmp_path, tid):
    short, long = {"title": "Wide"}, {"title": "W" * 40 + " Wide"}
    if tid == "ID-LABEL-01":
        shots = [shot(1, 0, "CAM-01", overlays=[ov(1, tid, 0, 4.5, short)]),
                 shot(2, 5, "CAM-01", overlays=[ov(2, tid, 5, 4.5, long)])]
        layer_at = lambda p, t: renderer(p, t, 0).layers[0]
    else:
        shots = [shot(1, 0, tid, short), shot(2, 5, tid, long)]
        layer_at = lambda p, t: renderer(p, t).layer
    p = make_lab(tmp_path, shots, end=10)
    normal, fitted = (ID._brand_ink_bounds(layer_at(p, t)) for t in (1, 6))
    assert 0 < fitted[0] < fitted[2] < W
    assert fitted[3] - fitted[1] < normal[3] - normal[1]


@pytest.mark.parametrize("variant", VARIANTS)
def test_relief_modulates_textured_surface_during_grazing_light(tmp_path, variant):
    img = _textured_painting()
    cam = [{"at": {"rel": 0.0}, "cx": 600, "cy": 800, "zoom": 0.65, "ease": "linear"},
           {"at": {"rel": 1.0}, "cx": 600, "cy": 800, "zoom": 0.65, "ease": "linear"}]
    common = {"variant": variant, "_pending_region": "DETAIL", "title": "Surface Study", "subtitle": "Work · Artist, 1500"}
    regs = {"DETAIL": {"x": 600, "y": 760, "rx": 130, "ry": 120}}
    p_rel = _make_lab_regions(tmp_path, [shot(1, 0.0, TID, dict(common, relief=1.2), camera=cam)], regs, image=img, name=f"rel_{variant}", end=9.0)
    p_off = _make_lab_regions(tmp_path, [shot(1, 0.0, TID, dict(common, relief=0.0), camera=cam)], regs, image=img, name=f"off_{variant}", end=9.0)

    t_probe = {"A": 2.2, "B": 1.6, "C": 1.2}[variant]
    a = p_rel.frame_at(t_probe, 640).astype(np.int16)
    b = p_off.frame_at(t_probe, 640).astype(np.int16)
    assert np.abs(a - b).mean() > 0.5, f"variant {variant} showed negligible relief modulation"


@pytest.mark.parametrize("variant", VARIANTS)
def test_flat_image_and_landscape_region_positions_render_cleanly(tmp_path, variant):
    flat = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": variant, "title": "Title", "subtitle": "Sub"})], name=f"flat_{variant}", end=9.0)
    assert flat.frame_at(2.0, 480).shape == (270, 480, 3)

    land = _textured_painting(1920, 1080)
    for tag, ry in (("top", 160), ("bottom", 860)):
        p = _make_lab_regions(
            tmp_path,
            [shot(1, 0.0, TID, {"variant": variant, "_pending_region": "R", "title": "Landscape Check", "subtitle": "Canvas · Artist, 1700"}, camera=CAM_FULL)],
            {"R": {"x": 960, "y": ry, "rx": 160, "ry": 110}},
            image=land, name=f"{variant}_{tag}", end=9.0,
        )
        assert p.frame_at(5.0, 640).shape == (360, 640, 3)


def test_pure_function_of_time_and_defaults_and_style_unchanged(tmp_path):
    b = R.load_bundle("gae")
    from bti.engine import techniques  # noqa: F401

    assert R.check_registry(b) == []
    spec = b.spec(TID)
    assert spec and b.available(TID)
    assert spec["offered"] is False and spec["hidden_reason"]["code"] == "program"
    assert R.RENDERERS[TID] == (ID.BrandRakingSweep, "base")

    # Default raking style now points to ID-BRAND-04 variant B, keeping earlier ID-BRAND-01 and ID-BRAND-03.
    idn = b.style["identity"]
    assert idn["default_style"] == "raking"
    assert idn["styles"]["raking"]["brand"] == TID
    assert idn["styles"]["raking"]["brand_params"] == {"variant": "B"}
    assert idn["styles"]["raking"]["earlier"] == {"brand": ["ID-BRAND-01", "ID-BRAND-03"]}
    assert idn["styles"]["dim"]["brand"] == "ID-BRAND-02"
    assert spec["timing"]["default_s"] == 9.1 and spec["timing"]["min_s"] == 1.5
    assert next(p for p in spec["params"] if p["name"] == "variant")["default"] == "B"

    p = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "Purity", "subtitle": "Work · Artist, 1600"})], end=9.1)
    assert [i for i in R.validate_params(spec, p.default_params(TID, {"asset": "G"}), TID) if i["level"] == "error"] == []
    assert [i for i in R.validate_params(spec, p.default_params(TID, {}), TID) if i["level"] == "error"] == []

    times = [0.7, 2.1, 5.4, 7.6]
    first = {t: p.frame_at(t, 480) for t in times}
    base.LAYERS.clear()
    base.IMAGES.clear()
    base.MISC.clear()
    for t in reversed(times):
        assert np.array_equal(p.frame_at(t, 480), first[t]), t


@pytest.mark.parametrize("shape_tag,w,h,region,reg_box", [
    ("tall", 800, 1600, "SPOT", {"x": 400, "y": 320, "rx": 90, "ry": 90, "tight": True}),
    ("wide", 1920, 800, "SPOT", {"x": 960, "y": 620, "rx": 130, "ry": 90, "tight": True}),
    ("square", 1200, 1200, None, None),
    ("upper_spot", 1000, 1400, "SPOT", {"x": 500, "y": 430, "rx": 40, "ry": 40, "tight": True}),
])
def test_texts_clear_of_rest_region_across_painting_shapes(tmp_path, shape_tag, w, h, region, reg_box):
    """Across painting shapes the centered Gallery Paper Plate holds all three dark-ink lines with crisp contrast."""
    from bti.engine.techniques.camera import fit_zoom
    img = np.full((h, w, 3), 90, np.uint8)
    img[h // 3:2 * h // 3, w // 3:2 * w // 3] = (125, 118, 108)
    z0 = min(round(fit_zoom(h), 5), round(0.96 * 1920 / w, 5))
    cam = [{"at": {"rel": 0.0}, "cx": w / 2, "cy": h / 2, "zoom": z0, "ease": "linear"},
           {"at": {"rel": 1.0}, "cx": w / 2, "cy": h / 2, "zoom": round(z0 * 1.03, 5), "ease": "linear"}]
    p = _make_lab_regions(
        tmp_path,
        [shot(1, 0.0, TID, {"variant": "B", "_pending_region": region, "title": "Shape Check", "subtitle": "Work · Artist, 1500"}, camera=cam)],
        ({region: reg_box} if region and reg_box else {}),
        image=img, name=f"shape_{shape_tag}", end=9.1,
    )
    rend = p._scene().shots[0].base
    assert rend.fade_name_at_rest is False
    px0, py0, px1, py1 = rend.plate_rect
    assert 0.56 * W <= px1 - px0 <= 0.88 * W, shape_tag
    assert 0.34 * H <= py1 - py0 <= 0.60 * H, shape_tag
    assert rend.name_y_pct < rend.title_y_pct < rend.sub_y_pct, shape_tag
    assert rend.unfitted_text == [], shape_tag
    rest = p.frame_at(6.5, 640)
    assert rest.shape == (360, 640, 3)
    # Channel name (`RAKING LIGHT`) must show deep black ink on light archival paper inside the plate.
    ny = int(round(rend.name_y_pct / 100.0 * 360))
    band = rest[max(0, ny - 12):min(360, ny + 12), 180:460, :]
    assert int(band.min()) <= 45 and int(band.max()) >= 225, (shape_tag, int(band.min()), int(band.max()))


def test_bright_painting_text_remains_legible_with_halo(tmp_path):
    """On a bright (240/255) canvas the archival paper plate keeps black ink (#141414), crimson rule, and sepia borders crisp."""
    bright = np.full((900, 1400, 3), 240, np.uint8)
    p = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "wake": 0.85, "title": "Light Study", "subtitle": "White Ground · Painter, 1800"})],
                 image=bright, end=9.1)
    rend = p._scene().shots[0].base
    frame = p.frame_at(6.5, W)
    px0, py0, px1, py1 = rend.plate_rect
    # Clear cotton paper inside plate keeps high luminance >= 222; double hairline border is crisply darker than paper.
    mid_y = (py0 + py1) // 2
    paper = frame[mid_y, px0 + 60].astype(np.float32)
    paper_lum = 0.114 * paper[0] + 0.587 * paper[1] + 0.299 * paper[2]
    assert paper_lum >= 222.0
    inner_strip = frame[py0 + 10:py0 + 48, (px0 + px1) // 2].astype(np.float32)
    inner_min_lum = float((0.114 * inner_strip[:, 0] + 0.587 * inner_strip[:, 1] + 0.299 * inner_strip[:, 2]).min())
    assert inner_min_lum < paper_lum - 40
    # Text lines render deep black ink (#141414) on bright cotton paper.
    for layer in (rend.name_cut, rend.title_layer, rend.sub_layer):
        crop = frame[layer.y0:layer.y0 + layer.a.shape[0], layer.x0:layer.x0 + layer.a.shape[1]]
        assert int(crop.min()) <= 35 and int(crop.max()) >= 220
    # Solid white ground falls back to crimson accent (#8C2F23) on the ornamental diamond divider.
    rule = rend._plate["rule"]
    rmask = rule.a > 0.7
    rcrop = frame[rule.y0:rule.y0 + rule.a.shape[0], rule.x0:rule.x0 + rule.a.shape[1]][rmask].mean(axis=0)
    assert rcrop[2] > rcrop[1] + 55 and rcrop[2] > rcrop[0] + 55


def test_variant_b_light_stays_on_painted_surface_and_matte_margins_stay_dark(tmp_path):
    """When a narrow upright painting is shown with black matte margins, painting lighting never leaks into the matte outside the plate."""
    img = _textured_painting(800, 1600)
    z = 0.955 * 1080.0 / 1600.0
    cam = [{"at": {"rel": 0.0}, "cx": 400.0, "cy": 800.0, "zoom": z, "ease": "linear"},
           {"at": {"rel": 1.0}, "cx": 400.0, "cy": 800.0, "zoom": z, "ease": "linear"}]
    p = _make_lab_regions(
        tmp_path,
        [shot(1, 0.0, TID, {"variant": "B", "_pending_region": "R", "text": "", "title": "Margin Check", "subtitle": "Work · Artist, 1500"}, camera=cam)],
        {"R": {"x": 400, "y": 800, "rx": 30, "ry": 30}},
        image=img, name="matte_check", end=9.1,
    )
    # At 960x540, painting occupies x in [345, 615] -> left margin x < 300, right margin x > 660.
    # Above/below the centered paper plate, matte margins stay strictly dark.
    for t in (0.6, 1.5, 2.7, 6.5):
        fr = p.frame_at(t, 960)
        assert int(fr[:110, :300, :].max()) <= 8, (t, int(fr[:110, :300, :].max()))
        assert int(fr[430:, 660:, :].max()) <= 8, (t, int(fr[430:, 660:, :].max()))
    # Inside the visible painted surface above the plate, the painting is warmly illuminated.
    f_hold = p.frame_at(6.5, 960)
    assert int(f_hold[20:100, 380:580, :].mean()) >= 45


@pytest.mark.parametrize("variant", VARIANTS)
def test_tiny_rest_region_enforces_phone_readable_spot_floor(tmp_path, variant):
    """Gallery paper plate renders consistently across A/B/C with soft drop shadow and exact end release."""
    img = np.full((1600, 1200, 3), 170, np.uint8)
    cam = [{"at": {"rel": 0.0}, "cx": 600.0, "cy": 800.0, "zoom": 1.6, "ease": "linear"},
           {"at": {"rel": 1.0}, "cx": 600.0, "cy": 800.0, "zoom": 1.6, "ease": "linear"}]
    p = _make_lab_regions(
        tmp_path,
        [shot(1, 0.0, TID, {"variant": variant, "_pending_region": "TINY", "title": "Tiny Spot", "subtitle": "Work · Artist, 1500"}, camera=cam)],
        {"TINY": {"x": 600, "y": 800, "rx": 5, "ry": 5}},
        image=img, name=f"tiny_{variant}", end=9.1,
    )
    rend = p._scene().shots[0].base
    fr = p.frame_at(6.5, W)
    px0, py0, px1, py1 = rend.plate_rect
    # Clear cotton paper interior keeps high luminance >= 222; shadow below plate edge is darker than distant painting.
    mid_y = (py0 + py1) // 2
    paper = fr[mid_y, px0 + 60].astype(np.float32)
    paper_lum = 0.114 * paper[0] + 0.587 * paper[1] + 0.299 * paper[2]
    assert paper_lum >= 222.0, variant
    shadow_edge = fr[py1 + 4, (px0 + px1) // 2].mean()
    far_bg = fr[py1 + 120, (px0 + px1) // 2].mean()
    assert shadow_edge < far_bg - 15.0, (variant, shadow_edge, far_bg)
    # Early frame before plate reveal is clean painting.
    f0 = p.frame_at(0.0, W)
    assert f0[mid_y, px0 + 60].mean() < 200


def test_long_title_wraps_cleanly_and_end_screen_renders_compact_plate(tmp_path):
    """Very long YouTube titles wrap up to 2 balanced lines with zero clipping; end screen renders compact brand plate."""
    long_title = "The Secret Code Hidden Inside Vermeer's Most Famous Pearl Portrait"
    p = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": long_title, "subtitle": "Johannes Vermeer, 1665"})],
                 image=_textured_painting(1920, 1080), name="long_wrap", end=9.1)
    rend = p._scene().shots[0].base
    assert rend.unfitted_text == []
    assert len(rend.title_lines) == 2
    px0, py0, px1, py1 = rend.plate_rect
    assert px1 - px0 <= 0.88 * W and py1 - py0 <= 0.60 * H
    tl = rend.title_layer
    assert px0 < tl.x0 and tl.x0 + tl.a.shape[1] < px1
    assert py0 < tl.y0 and tl.y0 + tl.a.shape[0] < py1

    # End screen uses compact plate holding RAKING LIGHT + crimson rule, fading in cleanly (0.4s -> 1.6s) and holding steady.
    end_shot = shot(1, 0.0, TID, {"variant": "B", "text": "RAKING LIGHT", "title": "", "subtitle": ""})
    end_shot["id"] = "program_end_screen"
    pe = make_lab(tmp_path, [end_shot], image=_textured_painting(1920, 1080), name="end_plate", end=7.0)
    re = pe._scene().shots[0].base
    assert re.is_end_screen is True and re.title_layer is None and re.sub_layer is None
    ex0, ey0, ex1, ey1 = re.plate_rect
    assert ex1 - ex0 < 0.72 * W and ey1 - ey0 < 0.34 * H and ey1 <= 360
    end_mid_y = (ey0 + ey1) // 2
    f_pre = pe.frame_at(0.2, W)
    assert f_pre[end_mid_y, ex0 + 60].mean() < 190
    f_mid = pe.frame_at(3.5, W)
    ep = f_mid[end_mid_y, ex0 + 60].astype(np.float32)
    assert (0.114 * ep[0] + 0.587 * ep[1] + 0.299 * ep[2]) >= 220.0
    f_end = pe.frame_at(6.95, W)
    assert np.array_equal(f_mid, f_end)


def test_plaque_auto_color_harmonization_and_animated_reveal(tmp_path):
    """Master plaque adapts accent/engraving colors to the painting while keeping bright paper & animated flame-trace reveal."""
    # Emerald-green canvas vs crimson canvas vs flat neutral gray fallback
    green = np.full((900, 1400, 3), (65, 132, 46), np.uint8)
    crimson = np.full((900, 1400, 3), (42, 46, 152), np.uint8)
    gray = np.full((900, 1400, 3), 110, np.uint8)

    pg = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "Green Study", "subtitle": "Painter, 1500"})], image=green, name="harm_g", end=9.1)
    pr = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "Crimson Study", "subtitle": "Painter, 1500"})], image=crimson, name="harm_r", end=9.1)
    pn = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "Gray Study", "subtitle": "Painter, 1500"})], image=gray, name="harm_n", end=9.1)

    rg, rr, rn = pg._scene().shots[0].base, pr._scene().shots[0].base, pn._scene().shots[0].base
    # Green painting -> green-dominant accent; crimson -> red-dominant; flat gray -> #8C2F23 fallback
    ga = rg.palette["dominant_accent_rgb"]
    ra = rr.palette["dominant_accent_rgb"]
    assert ga[1] > ga[0] and ga[1] > ga[2]
    assert ra[0] > ra[1] and ra[0] > ra[2]
    assert rn.palette["dominant_accent_rgb"] == (0x8C, 0x2F, 0x23)

    # Both harmonized plaques keep high-luminance cotton paper (>= 222) so black #141414 text stays sharp.
    for p_item, r_item in ((pg, rg), (pr, rr)):
        px0, py0, px1, py1 = r_item.plate_rect
        fr_hold = p_item.frame_at(6.5, W)
        paper = fr_hold[(py0 + py1) // 2, px0 + 60].astype(np.float32)
        assert (0.114 * paper[0] + 0.587 * paper[1] + 0.299 * paper[2]) >= 222.0

    # Two-act choreography on a dark painting:
    dark = _textured_painting(1920, 1080)
    dark = (dark.astype(np.float32) * 0.45).astype(np.uint8)
    pa = make_lab(tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "The Raft of the Medusa", "subtitle": "Théodore Géricault, 1818–1819"})],
                  image=dark, name="anim_check", end=9.1)
    ra_s = pa._scene().shots[0].base
    px0, py0, px1, py1 = ra_s.plate_rect
    mid_x, mid_y = (px0 + px1) // 2, (py0 + py1) // 2

    # Act 1 (u = 0.16, t = 1.45s): ONLY the classic raking light sweep on the darkened painting — NO plaque yet!
    from unittest.mock import patch
    with patch.object(ra_s, "_draw_plate_animated", wraps=ra_s._draw_plate_animated) as draw_spy:
        f0 = pa.frame_at(1.45, W)
        assert draw_spy.call_count == 0
    assert f0[mid_y, mid_x].mean() < 150.0
    # Dramatic darkened canvas (floor ~ 0.10) vs bright sweeping raking beam crest
    assert float(f0[120, 120].mean()) < 25.0
    assert float(f0[py0:py0 + 28, px0 + 80:px1 - 80].max()) > 100.0
    assert abs(float(f0[mid_y, 960].mean()) - float(f0[120, 120].mean())) > 12.0

    # Act 2 Phase 1 (u = 0.38, t = 3.5s): ornate frame traced with warm golden flame glow; center remains transparent.
    f1 = pa.frame_at(3.5, W)
    assert f1[mid_y, mid_x].mean() < 110.0
    top_strip = f1[py0:py0 + 28, px0 + 80:px1 - 80].astype(np.float32)
    assert top_strip.max() >= 180.0
    hot = top_strip[top_strip.mean(axis=2) > 150.0]
    assert len(hot) > 0 and float(hot[:, 2].mean()) >= float(hot[:, 0].mean())

    # Act 2 Phase 2 (u = 0.47, t = 4.3s): cotton paper unfurls left-to-right inside the frame.
    f2 = pa.frame_at(4.3, W)
    left_paper = f2[mid_y, px0 + 120].mean()
    right_interior = f2[mid_y, px1 - 120].mean()
    assert left_paper >= 210.0 and right_interior < left_paper - 80.0

    # Act 2 Phase 4 (u = 0.71, t = 6.5s): full card hold + crisp black ink typography.
    f3 = pa.frame_at(6.5, W)
    assert f3[mid_y, px0 + 120].mean() >= 215.0 and f3[mid_y, px1 - 120].mean() >= 215.0
    tl = ra_s.title_layer
    assert int(f3[tl.y0:tl.y0 + tl.a.shape[0], tl.x0:tl.x0 + tl.a.shape[1]].min()) <= 35

    # Clean procedural fallback if plaque_master.png is missing in a custom style root
    from bti.engine import registry as _reg
    assert ID._plate_load_master() is not None
    orig_root = _reg.STYLE_ROOT
    try:
        _reg.STYLE_ROOT = tmp_path / "missing_style"
        assert ID._plate_load_master() is None
        pl_fb, fr_fb = ID._plate_build_surfaces(px0, py0, px1, py1, W, H, ID._plate_default_palette())
        assert pl_fb.a.shape == (py1 - py0, px1 - px0) and fr_fb.a.shape == (py1 - py0, px1 - px0)
    finally:
        _reg.STYLE_ROOT = orig_root


# --------------------------------------------------------------------------------------------- BRIEF-1 C.3: the channel name is never lost
def _fortune_teller_card(tmp_path, face_regions=None):
    import json
    from pathlib import Path

    card = json.loads((Path(__file__).parent / "fixtures/brief1/fortune_teller_card.json").read_text(encoding="utf-8"))
    params = dict(card["params"])
    region = params.pop("region")
    faces = params.pop("face_regions") if face_regions is None else face_regions
    params.pop("face_regions", None)
    first = dict(shot(1, 0.0, TID, params, camera=params.pop("camera")))
    p = _make_lab_regions(tmp_path, [first], card["regions"], image=np.full((card["height"], card["width"], 3), 90, np.uint8),
                          name="fortune_teller", end=9.1)
    doc = p.storyboard()
    doc["shots"][0]["params"].update({"region": region, "face_regions": faces})
    p.use_draft(doc)
    return p


def test_fortune_teller_card_keeps_its_three_lines_with_whole_figures_in_the_face_list(tmp_path):
    p = _fortune_teller_card(tmp_path)
    brand = renderer(p, 5.0)
    assert brand.unfitted_text == []
    assert brand.name_cut is not None and brand.title_layer is not None and brand.sub_layer is not None
    assert p.identity_text_warnings(p.storyboard()) == []


def test_head_boxes_leave_out_figures_and_groups_that_hold_a_head():
    import json
    from pathlib import Path
    from bti.engine.viewchecks import head_boxes, region_point_box

    card = json.loads((Path(__file__).parent / "fixtures/brief1/fortune_teller_card.json").read_text(encoding="utf-8"))
    boxes = {name: region_point_box(card["regions"][name]) for name in card["params"]["face_regions"]}
    # BEAUTY_FIGURE misses BEAUTY_HEAD by 2 px at the top: still held. BEAUTY_HEAD and BEAUTY_CHIN overlap but are of one size: both stay.
    assert list(head_boxes(boxes)) == ["YOUTH_HEAD", "BEAUTY_HEAD", "BEAUTY_CHIN", "OLDWOMAN_HEAD", "GIRLS_LEFT_HEADS"]
    # a tall face-named box with no head inside keeps only its top third when other heads give a measure
    tall = head_boxes({"A": (0, 0, 100, 100), "B": (300, 0, 400, 110), "FIGURE": (600, 0, 800, 900)})
    assert tall["FIGURE"] == (600, 0, 800, 300) and tall["A"] == (0, 0, 100, 100)
    assert head_boxes({"ONLY": (0, 0, 10, 900)}) == {"ONLY": (0, 0, 10, 900)}


def test_channel_name_is_drawn_even_when_faces_cover_the_whole_picture(tmp_path):
    params = {"variant": "B", "face_regions": [], "title": "A Title", "subtitle": "Sub, 1600"}
    p = _make_lab_regions(tmp_path, [shot(1, 0.0, TID, params)], {"FACE": {"x": 960, "y": 540, "rx": 960, "ry": 540}},
                          image=np.zeros((H, W, 3), np.uint8), name="all_face", end=9.1)
    doc = p.storyboard()
    doc["shots"][0]["params"]["face_regions"] = ["FACE"]
    p.use_draft(doc)
    brand = renderer(p, 5.0)
    assert brand.name_cut is not None and brand.title_layer is not None and brand.sub_layer is not None
    assert brand.unfitted_text == []
    assert p.identity_text_issues(doc) == []


def test_least_cover_offset_prefers_the_place_with_least_face_and_then_the_nearest():
    from bti.engine.techniques.identity import _brand_least_cover_offset

    line = [(800, 500, 1100, 580)]
    assert _brand_least_cover_offset(line, [(0, 0, 1920, 1080)], 1080) == 0
    # a face over the middle: the nearest move that clears it wins
    assert _brand_least_cover_offset(line, [(700, 400, 1200, 700)], 1080) == -180


def test_complete_channel_card_placement_survives_a_nested_head_box(tmp_path):
    regions = {"FIGURE": {"x": 960, "y": 190, "rx": 500, "ry": 100},
               "HEAD": {"x": 600, "y": 160, "rx": 23, "ry": 20}}
    p = _make_lab_regions(
        tmp_path, [shot(1, 0.0, TID, {"variant": "B", "title": "A Title", "subtitle": "Painter, 1600"})],
        regions, image=np.full((H, W, 3), 90, np.uint8), name="placed_card", end=9.1,
    )

    def placement(faces):
        doc = p.storyboard()
        doc["shots"][0]["params"]["face_regions"] = faces
        p.use_draft(doc)
        brand = renderer(p, 5.0)
        assert not brand.unfitted_text
        return brand.plate_rect, brand.name_y_pct, brand.title_y_pct, brand.sub_y_pct

    assert placement(["FIGURE", "HEAD"]) == placement(["FIGURE"]) == placement(["HEAD"])
