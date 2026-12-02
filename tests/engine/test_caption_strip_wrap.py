import numpy as np
from PIL import Image, ImageDraw
import pytest

import bti.engine.api  # noqa: F401
from bti.engine import registry, vfx
from bti.engine.scene import Ctx
from bti.engine.techniques.camera import MatteShot
from bti.engine.techniques.labels import LabelStrip


def _draw():
    return ImageDraw.Draw(Image.new("RGBA", (1, 1)))


def test_long_caption_wraps_without_midword_cut_or_fade_overlap(tmp_path):
    title = "Gilded mirror frame with a small round mirror at its centre".upper()
    lay = vfx.layout_label_strip(
        title, None,
        y0=0.794, h=int(round((93.3 - 79.4) * 1080 / 100.0)),
        x_text=0.07, w=1920, hh=1080, fade_frac=0.20, size=58, sub_size=32,
    )
    assert len(lay["title_lines"]) == 2
    assert lay["title_truncated"] is False
    assert " ".join(lay["title_lines"]) == title
    assert lay["strip_h"] > int(round((93.3 - 79.4) * 1080 / 100.0))
    assert 0 <= lay["y0_px"] and lay["y0_px"] + lay["strip_h"] <= 1080

    d = _draw()
    ft = vfx.font("reg", lay["title_size"])
    for ln in lay["title_lines"]:
        assert vfx._tracked_width(d, ln, ft, tracking=2) <= lay["max_w"] + 1e-6

    # Render X-ANN-02 directly and verify no bright white text pixels enter the right fade zone.
    bundle = registry.load_bundle("gae")
    ctx = Ctx(tmp_path, {}, None, bundle)
    ov = {
        "id": "o1",
        "technique": "X-ANN-02",
        "start": {"t": 0.0},
        "dur": 4.0,
        "_t0": 0.0,
        "_t1": 4.0,
        "params": {
            "title": "Gilded mirror frame with a small round mirror at its centre",
            "artist_year": "",
            "second_line_scale": 0.55,
            "strip_y_top_pct": 79.4,
            "strip_y_bottom_pct": 93.3,
            "strip_opacity": 0.8,
            "text_x_pct": 7.0,
            "size_px": 58,
            "right_fade_pct": 20,
            "pop_in_s": 0.0,
            "fade_out_s": 0.0,
            "case": "upper",
        },
    }
    renderer = LabelStrip("X-ANN-02", ov, None, ctx)
    frame = np.zeros((1080, 1920, 3), np.float32)
    out = renderer.apply(frame, 1.0, None)
    fade_start_x = 1920 - int(1920 * 0.20)
    # Text is drawn at full white (255); strip background is <= 8.
    bright_in_fade = (out[:, fade_start_x:, :].max(axis=2) > 40.0).any()
    assert not bright_in_fade
    assert (out[lay["y0_px"]:lay["y0_px"] + lay["strip_h"], lay["x0"]:fade_start_x, :].max(axis=2) > 150.0).any()


def test_very_long_caption_steps_down_size_before_truncating():
    text = (
        "ANNUNCIATION DIPTYCH WITH ARCHBISHOP DONOR AND SAINT JOHN "
        "THE EVANGELIST IN AN ARCHITECTURAL INTERIOR"
    )
    lay = vfx.layout_label_strip(
        text, None,
        y0=0.794, h=150, x_text=0.07, w=1920, hh=1080, fade_frac=0.20, size=58, sub_size=32,
    )
    assert len(lay["title_lines"]) == 2
    assert 32 <= lay["title_size"] < 58
    assert lay["title_truncated"] is False
    assert " ".join(lay["title_lines"]) == text


def test_extreme_caption_truncates_at_whole_word_with_ellipsis():
    text = " ".join(["ORNAMENTAL"] * 28)
    lay = vfx.layout_label_strip(
        text, None,
        y0=0.794, h=150, x_text=0.07, w=1920, hh=1080, fade_frac=0.20, size=58, sub_size=32,
    )
    assert len(lay["title_lines"]) == 2
    assert lay["title_truncated"] is True
    assert lay["title_lines"][-1].endswith("...")
    # No mid-word cut: every word before "..." is a complete token from the original text.
    body = " ".join(lay["title_lines"])[:-3].strip()
    assert all(tok == "ORNAMENTAL" for tok in body.split())
    d = _draw()
    ft = vfx.font("reg", lay["title_size"])
    for ln in lay["title_lines"]:
        assert vfx._tracked_width(d, ln, ft, tracking=2) <= lay["max_w"] + 1e-6


def test_short_caption_keeps_single_line_and_legacy_height():
    lay = vfx.layout_label_strip(
        "PORTRAIT OF A MAN", "JAN VAN EYCK, 1433",
        y0=0.794, h=150, x_text=0.07, w=1920, hh=1080, fade_frac=0.20, size=58, sub_size=32,
    )
    assert lay["title_lines"] == ["PORTRAIT OF A MAN"]
    assert lay["title_size"] == 58
    assert lay["sub_lines"] == ["JAN VAN EYCK, 1433"]
    assert lay["strip_h"] == 150
    assert lay["y0_px"] == int(0.794 * 1080)


def test_xlay01_fills_height_on_narrow_tall_still_and_frames_region():
    bundle = registry.load_bundle("gae")
    spec = bundle.spec("X-LAY-01")
    # Tall panel (like Van Eyck's Annunciation 1920x5065): fills frame height instead of 94%.
    tall = MatteShot.default_params("X-LAY-01", spec, {"asset": {"w": 1920, "h": 5065}}, bundle)["camera"]
    assert tall[0]["zoom"] == pytest.approx(1080.0 / 5065.0, rel=1e-4)
    assert tall[1]["zoom"] > tall[0]["zoom"]

    # Tall panel with content_box: fills content_box height.
    cbox_cam = MatteShot.default_params(
        "X-LAY-01", spec,
        {"asset": {"w": 338, "h": 1386, "content_box": {"x0": 48, "y0": 43, "x1": 295, "y1": 1386, "how": "found"}}},
        bundle,
    )["camera"]
    assert cbox_cam[0]["zoom"] == pytest.approx(1080.0 / (1386 - 43), rel=1e-4)

    # Tall panel with a named region frames that region larger while staying within sharp_limit.
    reg_cam = MatteShot.default_params(
        "X-LAY-01", spec,
        {
            "asset": {
                "w": 1920,
                "h": 5065,
                "regions": {"VIRGIN_ROBE": {"x": 1150, "y": 3200, "rx": 480, "ry": 700}},
            },
            "region": "VIRGIN_ROBE",
        },
        bundle,
    )["camera"]
    assert reg_cam[0]["zoom"] > 1080.0 / 5065.0
    assert reg_cam[0]["zoom"] <= 2.0 and reg_cam[1]["zoom"] <= 2.0

    # Normal wide/standard asset preserves the 94% fit.
    wide = MatteShot.default_params("X-LAY-01", spec, {"asset": {"w": 3000, "h": 2000}}, bundle)["camera"]
    assert wide[0]["zoom"] == pytest.approx(0.94 * 1080.0 / 2000.0, rel=1e-4)


def test_cross_cut_xann01_chain_passes_text_too_brief(tmp_path):
    from bti.engine import viewchecks as V
    from bti.engine.timing import Timing

    bundle = registry.load_bundle("gae")
    asset = {"width": 1920, "height": 1080, "regions": {"THING": {"x": 960, "y": 540, "rx": 80, "ry": 80}}}
    sb = {
        "assets": {"A": asset},
        "shots": [
            {
                "id": "s1",
                "start": {"t": 0.0},
                "technique": "CAM-01",
                "slots": {"image": {"asset": "A"}},
                "params": {"camera": [{"at": {"rel": 0}, "cx": 960, "cy": 540, "zoom": 1.0}, {"at": {"rel": 1}, "cx": 960, "cy": 540, "zoom": 1.0}]},
                "overlays": [{
                    "id": "o1", "technique": "X-ANN-01", "start": {"t": 3.0}, "dur": 1.0,
                    "params": {"text": "Virgin Mary", "sub": "in Van Eyck's Annunciation, 1434", "pop_in_s": 0.0, "fade_out_s": 0.0},
                }],
            },
            {
                "id": "s2",
                "start": {"t": 4.0},
                "technique": "CAM-01",
                "slots": {"image": {"asset": "A"}},
                "params": {"camera": [{"at": {"rel": 0}, "cx": 960, "cy": 540, "zoom": 1.0}, {"at": {"rel": 1}, "cx": 960, "cy": 540, "zoom": 1.0}]},
                "overlays": [{
                    "id": "o1", "technique": "X-ANN-01", "start": {"t": 4.0}, "dur": 1.4,
                    "params": {"text": "Virgin Mary", "sub": "in Van Eyck's Annunciation, 1434", "pop_in_s": 0.0, "fade_out_s": 0.0},
                }],
            },
        ],
    }
    c = V._Ctx(sb, Timing({"duration": 8.0, "words": [], "beats": []}), bundle, tmp_path, [0.0, 4.0], 8.0, lambda *_: None)
    assert V._text_too_brief(c) == []
