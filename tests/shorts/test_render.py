from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from bti.shorts.plan import ShortError, load_resources
from bti.shorts.render import (
    HEIGHT,
    HOOK_HEADLINE_BOX,
    SAFE,
    WIDTH,
    CTA_BOX,
    CAPTION_BOX,
    ShortRenderer,
    affine_point,
    check_head_clipping,
    chunk_words,
    crop_for_viewport,
    draw_caption,
    draw_pointer,
    mux_video_audio,
    render_picture,
    verify_video,
)

NEED_FFMPEG = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg/ffprobe unavailable")


def _sample_words(plan: dict, shot_dur: float = 2.0) -> tuple[list[dict], list[dict]]:
    words = []
    timings = []
    t = 0.0
    fps = 30
    frame = 0
    for idx, shot in enumerate(plan["shots"]):
        f0 = frame
        n_frames = int(round(shot_dur * fps))
        for bid in shot["beats"]:
            b = next(x for x in plan["beats"] if x["id"] == bid)
            toks = b["text"].split()
            dt = (shot_dur / max(1, len(shot["beats"]))) / max(1, len(toks))
            for tok in toks:
                words.append({"w": tok, "s": round(t, 4), "e": round(t + dt * 0.9, 4), "beat": bid})
                t += dt
        frame += n_frames
        timings.append({
            "index": idx,
            "layout": shot["layout"],
            "beats": list(shot["beats"]),
            "start_frame": f0,
            "end_frame": frame,
            "start_s": f0 / fps,
            "end_s": frame / fps,
            "duration_s": n_frames / fps,
        })
    return words, timings


def test_safe_zone_bounds_and_all_five_layouts_plus_hook_variants(short_project, option_a):
    res = load_resources(short_project)
    words, timings = _sample_words(option_a, shot_dur=2.0)

    for variant in ("hook_scan", "hook_pan", "hook_reveal"):
        p = copy.deepcopy(option_a)
        p["shots"][0]["variant"] = variant
        renderer = ShortRenderer(p, timings, words, res, alt_animation_layout=(variant == "hook_reveal"))
        try:
            # Check text glyph bounds stay inside SAFE = (90, 270, 890, 1248)
            for bounds in (renderer.hook_bounds, renderer.cta_bounds):
                assert bounds[0] >= SAFE[0] - 4
                assert bounds[1] >= SAFE[1] - 4
                assert bounds[2] <= SAFE[2] + 4
                assert bounds[3] <= SAFE[3] + 4

            # Render representative frame from every shot (covers all 5 layouts)
            for si, st in enumerate(timings):
                mid = (st["start_frame"] + st["end_frame"]) // 2
                frame = renderer.render_shot_frame(si, mid)
                assert frame.shape == (HEIGHT, WIDTH, 3)
                assert frame.dtype == np.uint8
                assert frame.mean() > 5.0  # never black frame
                # First frame of hook shows painting immediately (no black intro)
                if si == 0:
                    f_zero = renderer.render_shot_frame(0, 0)
                    assert f_zero.mean() > 20.0
        finally:
            renderer.close()


def test_caption_bounds_and_chunking():
    words = [{"w": w, "s": i * 0.3, "e": i * 0.3 + 0.25, "beat": "s01"} for i, w in enumerate(["Look", "at", "the", "three", "hunters", "walking", "downhill."])]
    chunks = chunk_words(words)
    assert all(len(c) <= 6 for c in chunks)
    canvas = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    gb = draw_caption(canvas, chunks[0], 1)
    assert gb[0] >= CAPTION_BOX[0]
    assert gb[1] >= CAPTION_BOX[1]
    assert gb[2] <= CAPTION_BOX[2]
    assert gb[3] <= CAPTION_BOX[3]


def test_pointer_follows_camera_affine_transform():
    vp = (0, 0, WIDTH, HEIGHT)
    src = (3840, 2733)
    norm_box = (0.18, 0.42, 0.25, 0.50)
    crop1 = crop_for_viewport((0.08, 0.35, 0.34, 0.88), src, vp, zoom=1.0)
    crop2 = crop_for_viewport((0.08, 0.35, 0.34, 0.88), src, vp, zoom=1.10)

    canvas = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    sb1 = draw_pointer(canvas, "circle", norm_box, src, crop1, vp, t_in_shot=0.8, shot_dur=3.0)
    sb2 = draw_pointer(canvas, "highlight", norm_box, src, crop2, vp, t_in_shot=0.8, shot_dur=3.0)
    assert sb1 is not None and sb2 is not None
    # Zoomed box must match exact affine transform of source corners
    exp_x0, exp_y0 = affine_point(norm_box[0] * src[0], norm_box[1] * src[1], crop2, vp)
    exp_x1, exp_y1 = affine_point(norm_box[2] * src[0], norm_box[3] * src[1], crop2, vp)
    assert sb2 == pytest.approx((exp_x0, exp_y0, exp_x1, exp_y1))
    assert (sb2[2] - sb2[0]) >= (sb1[2] - sb1[0])  # zoomed in -> wider pointer


def test_upscale_guard_and_head_clipping_detection():
    src = (3840, 2733)
    vp = (0, 0, 1080, 1920)
    # Very tiny target box must widen crop so upscale stays <= 1.35x
    crop = crop_for_viewport((0.5, 0.5, 0.51, 0.51), src, vp, max_upscale=1.35)
    cw, ch = crop[2] - crop[0], crop[3] - crop[1]
    assert vp[2] / cw <= 1.36
    assert vp[3] / ch <= 1.36

    heads = {"H1": (0.20, 0.20, 0.30, 0.30)}
    # Crop cutting straight through H1
    clipped = check_head_clipping((0.25 * src[0], 0.0, src[0], src[1]), src, heads)
    assert clipped == ["H1"]
    # Crop fully containing H1
    assert check_head_clipping((0.0, 0.0, src[0], src[1]), src, heads) == []


@NEED_FFMPEG
def test_render_mux_and_verify_real_ffmpeg(short_project, option_a, tmp_path):
    res = load_resources(short_project)
    # Fast 1-second smoke render for picture stream + mux + verify_video
    words, timings = _sample_words(option_a, shot_dur=0.2)
    pic = tmp_path / "picture.mp4"
    rep = render_picture(option_a, timings, words, res, pic)
    assert pic.is_file() and pic.stat().st_size > 0
    assert rep["frames"] == timings[-1]["end_frame"]

    # Create a matching stereo AAC audio track mastered to -14 LUFS
    from bti.shorts.audio import mix_short_audio
    tone = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={rep['duration']:.3f}", str(tone)],
        check=True,
    )
    m4a = tmp_path / "mix.m4a"
    mix_short_audio(["ffmpeg"], tone, m4a, rep["duration"], workdir=tmp_path)

    final_mp4 = tmp_path / "short.mp4"
    mux_video_audio(pic, m4a, final_mp4)
    qc = verify_video(final_mp4, min_duration_s=1.0, max_duration_s=5.0)
    assert qc["ok"] is True
    assert qc["width"] == 1080 and qc["height"] == 1920
    assert abs(qc["lufs"] + 14.0) <= 0.5
    assert qc["true_peak"] <= -1.0

    # Reject wrong duration range
    with pytest.raises(ShortError) as ei:
        verify_video(final_mp4, min_duration_s=35.0, max_duration_s=55.0)
    assert ei.value.code == "short_qc_failed"
