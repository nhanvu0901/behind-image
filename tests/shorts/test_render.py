from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from bti.shorts import audio, plan as sp, render
from tests.shorts.conftest import make_music_library, make_painting, resolve_test_tools


def test_gallery_rect_landscape_square_and_portrait():
    # Wide landscape (Hunters 3840x2733)
    lx0, ly0, lx1, ly1 = render.compute_gallery_rect(3840, 2733)
    assert (lx1 - lx0) == 1080
    assert 765 <= (ly1 - ly0) <= 772
    assert ly0 >= render.GALLERY_TOP_BAND and ly1 <= render.GALLERY_BOTTOM_SAFE

    # Square
    sx0, sy0, sx1, sy1 = render.compute_gallery_rect(2000, 2000)
    assert (sx1 - sx0) == 960 and (sy1 - sy0) == 960
    assert sx0 == 60 and sy0 == render.GALLERY_TOP_BAND and sy1 == render.GALLERY_BOTTOM_SAFE

    # Tall portrait (Arnolfini-style 2000x2800)
    px0, py0, px1, py1 = render.compute_gallery_rect(2000, 2800)
    assert (py1 - py0) == 960
    assert 680 <= (px1 - px0) <= 690
    assert px0 == (render.WIDTH - (px1 - px0)) // 2
    assert py0 == render.GALLERY_TOP_BAND and py1 == render.GALLERY_BOTTOM_SAFE


def test_gallery_plate_dark_hairline_and_content_box(tmp_path: Path):
    bright_path = tmp_path / "bright.jpg"
    dark_path = tmp_path / "dark.jpg"
    make_painting(bright_path, 2000, 2800, dark=False)
    make_painting(dark_path, 2000, 2800, dark=True)

    bright_rgb = render.load_rgb_image(bright_path)
    plate_b, rect_b = render._prepare_gallery_plate(bright_rgb, (100, 100, 1900, 2700))
    assert plate_b.shape == (1920, 1080, 3)
    # Corners stay pure jet black
    assert tuple(plate_b[0, 0]) == (0, 0, 0)
    assert tuple(plate_b[1919, 1079]) == (0, 0, 0)
    # Bright portrait has no #222222 hairline drawn over edge
    bx0, by0, bx1, by1 = rect_b
    assert not (tuple(plate_b[by0, bx0 + 10]) == render.HAIRLINE_RGB)

    dark_rgb = render.load_rgb_image(dark_path)
    plate_d, rect_d = render._prepare_gallery_plate(dark_rgb, None)
    dx0, dy0, dx1, dy1 = rect_d
    assert tuple(plate_d[dy0, dx0 + 10]) == render.HAIRLINE_RGB
    assert tuple(plate_d[dy1 - 1, dx1 - 10]) == render.HAIRLINE_RGB


def test_detail_crop_respects_content_box_upscale_and_heads():
    cb = (200.0, 150.0, 3640.0, 2580.0)
    tiny_region = (0.08, 0.72, 0.12, 0.78)
    c0 = render.compute_detail_crop(tiny_region, (3840, 2733), content_box=cb, zoom=1.0)
    c1 = render.compute_detail_crop(tiny_region, (3840, 2733), content_box=cb, zoom=render.PUSH_IN_ZOOM)
    assert c0[0] >= cb[0] and c0[1] >= cb[1] and c0[2] <= cb[2] and c0[3] <= cb[3]
    assert c1[0] >= cb[0] and c1[1] >= cb[1] and c1[2] <= cb[2] and c1[3] <= cb[3]
    min_cw = max(270.0, render.WIDTH / render.MAX_UPSCALE)
    assert (c0[2] - c0[0]) >= min_cw - 0.5
    assert (c1[2] - c1[0]) >= min_cw - 0.5

    # Head-safe nudge keeps nearby head unclipped
    heads = {"HEAD": (0.24, 0.40, 0.28, 0.48)}
    near_region = (0.22, 0.42, 0.35, 0.72)
    hc = render.compute_detail_crop(near_region, (3840, 2733), heads=heads, zoom=1.0)
    assert render.check_head_clipping(hc, (3840, 2733), heads) == []


def test_wrap_balanced_and_text_overlay_and_choose_y():
    font = render.load_short_font(64)
    assert font is not None

    lines, sz = render.wrap_balanced_lines("Three men and a whole pack of dogs come back...")
    assert 1 <= len(lines) <= 3
    assert 54 <= sz <= 68
    if len(lines) >= 2:
        assert len(lines[-1].split()) >= 2  # avoids single-word orphan

    grect = render.compute_gallery_rect(3840, 2733)
    gy = render.choose_text_y("full_on_black", 140, gallery_rect=grect)
    assert 190 <= gy - 70 and gy + 70 <= grect[1] - 54

    # Detail crop shifts text away when focal box covers top band
    top_focal = (150.0, 260.0, 930.0, 620.0)
    dy = render.choose_text_y("detail_crop", 140, focal_vp_box=top_focal)
    assert dy >= int(round(0.34 * render.HEIGHT)) - 2

    ov = render.render_text_overlay(lines, sz, gy)
    assert ov.size == (render.WIDTH, render.HEIGHT)
    assert ov.mode == "RGBA"
    alpha = np.asarray(ov)[..., 3]
    assert int(alpha.max()) == 255


def test_render_mux_and_verify_real_ffmpeg(short_project: Path, hunters_v2_a: dict, tmp_path: Path):
    tools = resolve_test_tools()
    res = sp.load_resources(short_project)
    norm, frames = sp.validate_plan(hunters_v2_a, short_project, resources=res)
    # Render a fast 3-card real slice (full_on_black -> detail_crop push_in -> full_on_black)
    sub_plan, full_tl = sp.compile_timeline(norm, frames)
    mini_tl = [
        {**full_tl[0], "start_frame": 0, "end_frame": 12},
        {**full_tl[5], "start_frame": 12, "end_frame": 27},
        {**full_tl[-1], "start_frame": 27, "end_frame": 39},
    ]

    pic_mp4 = tmp_path / "picture.mp4"
    rep = render.render_picture(sub_plan, mini_tl, res, pic_mp4, tools=tools, fps=30)
    assert pic_mp4.is_file()
    assert rep["frames"] == 39
    assert rep["width"] == 1080 and rep["height"] == 1920

    # Master a matching 1.3s music clip using real ffmpeg and verify mux + QC
    mdir = make_music_library(tmp_path / "music")
    sel = {
        "row": {"id": "swell01", "title": "Swelling Adagio", "composer": "W. A. Mozart"},
        "path": mdir / "swell_adagio.wav",
        "start_s": 30.0,
        "peak_s": 0.9,
        "lift_db": 3.0,
    }
    mix_m4a = tmp_path / "mix.m4a"
    audio.master_short_music(sel, mix_m4a, 39 / 30.0, tools=tools, scratch_dir=tmp_path)

    final_mp4 = tmp_path / "short.mp4"
    render.mux_video_audio(pic_mp4, mix_m4a, final_mp4, tools=tools)
    qc = render.verify_video(final_mp4, tools=tools, min_duration_s=1.0, max_duration_s=2.0)
    assert qc["ok"] is True
    assert qc["width"] == 1080 and qc["height"] == 1920
    assert abs(qc["lufs"] - (-14.0)) <= 0.5
    assert qc["true_peak"] <= -1.0

    # Verify bt709 tags via ffprobe
    probe = subprocess.run(
        [*tools.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space,pix_fmt,codec_name", "-of", "json", str(final_mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    vs = json.loads(probe.stdout)["streams"][0]
    assert vs["codec_name"] == "h264"
    assert vs["pix_fmt"] == "yuv420p"
    assert vs["color_space"] == "bt709"


def test_inward_zoom_crop_preserves_exact_center_and_avoids_head_drift(tmp_path: Path, monkeypatch):
    start_crop = (400.0, 200.0, 1300.0, 1800.0)
    end_crop = render.inward_zoom_crop(start_crop, render.PUSH_IN_ZOOM)

    start_cx = 0.5 * (start_crop[0] + start_crop[2])
    start_cy = 0.5 * (start_crop[1] + start_crop[3])
    end_cx = 0.5 * (end_crop[0] + end_crop[2])
    end_cy = 0.5 * (end_crop[1] + end_crop[3])
    assert abs(end_cx - start_cx) < 1e-6
    assert abs(end_cy - start_cy) < 1e-6
    assert end_crop[0] >= start_crop[0] and end_crop[1] >= start_crop[1]
    assert end_crop[2] <= start_crop[2] and end_crop[3] <= start_crop[3]
    assert abs((end_crop[2] - end_crop[0]) / (end_crop[3] - end_crop[1]) - render.WIDTH / render.HEIGHT) < 1e-6

    # If zooming 3.5% inward would clip a head fully inside start_crop, hold at start_crop instead of panning.
    src_size = (3000, 3000)
    head_near_edge = {"EDGE_HEAD": ((start_crop[0] + 2.0) / 3000.0, 1000.0 / 3000.0, (start_crop[0] + 80.0) / 3000.0, 1120.0 / 3000.0)}
    assert render.check_head_clipping(start_crop, src_size, head_near_edge) == []
    assert render.check_head_clipping(end_crop, src_size, head_near_edge) == ["EDGE_HEAD"]
    held = render._safe_push_in_crop(start_crop, src_size, head_near_edge, render.PUSH_IN_ZOOM)
    assert held == start_crop

    # End-to-end check inside render_picture: even with a head positioned where independent zoom calls diverge,
    # every frame stays strictly centered on crop0's exact center with zero sideways drift.
    img_path = tmp_path / "arnolfini_like.jpg"
    make_painting(img_path, 3000, 4000)
    recorded_crops: list[tuple[float, float, float, float]] = []
    real_warp = render._warp_crop

    def _spy_warp(src_rgb, crop):
        recorded_crops.append(crop)
        return real_warp(src_rgb, crop)

    monkeypatch.setattr(render, "_warp_crop", _spy_warp)

    region = (0.35, 0.30, 0.65, 0.65)
    c0 = render.compute_detail_crop(region, (3000, 4000), heads={}, zoom=1.0)
    # Place a head right across the boundary where zoom=1.035 would trigger a sideways nudge
    edge_x0 = c0[0] + 0.01 * (c0[2] - c0[0])
    heads = {"SIDE_HEAD": (edge_x0 / 3000.0, 0.42, (edge_x0 + 90.0) / 3000.0, 0.49)}
    plan = {"cards": [{"id": "s03", "mode": "detail_crop", "region": "REG", "motion": "push_in", "text": "Look closely."}]}
    tl = [{"id": "s03", "mode": "detail_crop", "region": "REG", "motion": "push_in", "start_frame": 0, "end_frame": 12}]
    resources = {"full_image": str(img_path), "regions": {"REG": region}, "heads": heads, "content_box": None}

    tools = resolve_test_tools()
    render.render_picture(plan, tl, resources, tmp_path / "s03.mp4", tools=tools, fps=30)
    assert len(recorded_crops) == 12
    cxs = [0.5 * (c[0] + c[2]) for c in recorded_crops]
    cys = [0.5 * (c[1] + c[3]) for c in recorded_crops]
    assert max(cxs) - min(cxs) < 1e-6
    assert max(cys) - min(cys) < 1e-6
