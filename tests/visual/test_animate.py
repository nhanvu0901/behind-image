"""Comprehensive tests for Pillar 4: 6-Style Artistic Animation Pipeline."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from bti.compose import compose
from bti.editor.hints import HINTS
from bti.picks import doc as picks_doc
from bti.picks.auto import write as picks_write
from bti.visual import animate, job, projection, schema, validate


def _make_sample_image(path: Path, color: tuple[int, int, int] = (140, 100, 68), seed: int = 1) -> Path:
    rng = np.random.default_rng(seed)
    h, w = 480, 640
    arr = np.full((h, w, 3), color, dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    arr[..., 0] += 45.0 * np.sin(xx / 65.0)
    arr[..., 1] += 38.0 * np.cos(yy / 58.0)
    arr[..., 2] += 32.0 * np.sin((xx + yy) / 90.0)
    arr += rng.normal(0.0, 8.0, (h, w, 3)).astype(np.float32)
    cv2.circle(arr, (w // 2, h // 2), 110, (210, 178, 120), -1)
    cv2.rectangle(arr, (90, 90), (220, 260), (65, 92, 95), -1)
    img_u8 = np.clip(arr, 0, 255).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), cv2.cvtColor(img_u8, cv2.COLOR_RGB2BGR))
    return path


def _base_docs():
    sentences = [
        ("Opening sentence here.", 0.0, 6.0, "c0", "cold_open"),
        ("First history sentence plays now.", 6.0, 13.0, "c1", "step"),
        ("Second history sentence continues.", 13.0, 20.0, "c1", "step"),
        ("Closing sentence settles calmly.", 20.0, 27.0, "c2", "closing"),
    ]
    words, beats, chapters, moments = [], [], [], []
    seen_ch = set()
    for i, (text, start, end, cid, role) in enumerate(sentences):
        if cid not in seen_ch:
            seen_ch.add(cid)
            chapters.append({"id": cid, "name": cid.upper(), "role": role})
        w0 = len(words)
        toks = text.split()
        step = (end - start) / len(toks)
        words.extend({"w": w, "s": start + j * step, "e": start + (j + 1) * step} for j, w in enumerate(toks))
        bid = f"b{i:04d}"
        beats.append({"id": bid, "chapter": cid, "w0": w0, "w1": len(words)})
        moments.append({
            "id": f"m{i}",
            "line": bid,
            "w0": w0,
            "w1": len(words),
            "about": None,
            "show": {"whole": True},
            "move": "hold",
            "from": "whole" if i == 0 else "previous",
            "say": [],
            "why": "Minh họa.",
        })
    timing = {"duration": 27.0, "chapters": chapters, "beats": beats, "words": words}
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "h1", "timing": "h2"},
        "cast": [],
        "wanted": [],
        "visual_signature": ["gallery_wall", "cartographic_map"],
        "animations": [{
            "id": "anim1",
            "style": "gallery_wall",
            "title": "Early Studio Works",
            "subtitle": "Oil studies, 1433–1438",
            "status": "open",
            "picture": None,
        }],
        "moments": moments,
    }
    visual["moments"][1]["show"] = {"animation": "anim1", "else": {"whole": True}}
    visual["moments"][2]["show"] = {"animation": "anim1", "else": {"whole": True}}
    visual["moments"][3]["show"] = {"region": "SUBJECT"}
    picks = {
        "main_asset": "main",
        "assets": {
            "main": {
                "file": "media/main.png",
                "kind": "image",
                "width": 640,
                "height": 480,
                "regions": {
                    "FACE": {"x": 320, "y": 240, "rx": 90, "ry": 90, "label": "face"},
                    "SUBJECT": {"x": 320, "y": 240, "rx": 210, "ry": 160, "label": "subject"},
                },
            },
        },
    }
    return visual, timing, picks


def test_schema_and_validation_for_animations_signature_and_map_via():
    visual, timing, picks = _base_docs()
    issues = validate.validate(visual, timing, picks)
    errors = [i for i in issues if i.get("level") not in ("review", "warning")]
    assert errors == [], errors

    # map.via supports both coordinate pairs and string
    visual_map = json.loads(json.dumps(visual))
    visual_map["moments"][1]["show"] = {
        "map": {"places": ["Paris, France", "Rome, Italy"], "via": [[2.35, 48.85], [7.26, 43.70]]},
        "else": {"whole": True},
    }
    visual_map["moments"][2]["show"] = {
        "map": {"places": ["Rome, Italy", "Naples, Italy"], "via": "13.0, 41.2"},
        "else": {"whole": True},
    }
    map_shape_errors = [e for e in schema.VALIDATOR.iter_errors(visual_map)]
    assert map_shape_errors == []

    # Signature accepts up to MAX_ANIMATIONS_PER_VIDEO (7) valid styles; rejects >7 or unknown style
    assert schema.MAX_ANIMATIONS_PER_VIDEO == 7
    assert len(schema.ANIMATION_STYLES) == 10
    assert len(schema.SIGNATURE_STYLES) == 11

    good_sig = json.loads(json.dumps(visual))
    good_sig["visual_signature"] = [
        "gallery_wall", "ink_to_oil", "archival_print", "sketchbook_folio",
        "illuminated_theatre", "living_manuscript", "cartographic_map",
    ]
    assert list(schema.VALIDATOR.iter_errors(good_sig)) == []

    bad_sig = json.loads(json.dumps(visual))
    bad_sig["visual_signature"] = [
        "gallery_wall", "ink_to_oil", "archival_print", "sketchbook_folio",
        "illuminated_theatre", "living_manuscript", "clockwork_explainer", "cartographic_map",
    ]
    assert list(schema.VALIDATOR.iter_errors(bad_sig))

    bad_sig2 = json.loads(json.dumps(visual))
    bad_sig2["visual_signature"] = ["not_a_style"]
    assert list(schema.VALIDATOR.iter_errors(bad_sig2))

    # Unknown animation id
    bad_ref = json.loads(json.dumps(visual))
    bad_ref["moments"][1]["show"] = {"animation": "missing_anim", "else": {"whole": True}}
    codes = {i.get("code") for i in validate.validate(bad_ref, timing, picks)}
    assert "animation_unknown" in codes

    # Unused animation warning
    unused = json.loads(json.dumps(visual))
    unused["moments"][1]["show"] = {"whole": True}
    unused["moments"][2]["show"] = {"whole": True}
    unused_issues = validate.validate(unused, timing, picks)
    assert any(i.get("code") == "animation_unused" and i.get("level") == "warning" for i in unused_issues)

    # Disallowed in cold open and closing chapter
    in_open = json.loads(json.dumps(visual))
    in_open["moments"][0]["show"] = {"animation": "anim1", "else": {"whole": True}}
    open_codes = {i.get("code") for i in validate.validate(in_open, timing, picks)}
    assert "animation_in_opening" in open_codes

    in_close = json.loads(json.dumps(visual))
    in_close["moments"][3]["show"] = {"animation": "anim1", "else": {"whole": True}}
    close_codes = {i.get("code") for i in validate.validate(in_close, timing, picks)}
    assert "animation_in_close" in close_codes

    # Max 7 animations per video (optional beats field accepted)
    seven_anims = json.loads(json.dumps(visual))
    seven_anims["animations"] = [
        {
            "id": f"a{i}",
            "style": schema.ANIMATION_STYLES[i],
            "title": f"T{i}",
            "beats": ["opening beat", "resolution beat"],
            "status": "open",
            "picture": None,
        }
        for i in range(7)
    ]
    assert list(schema.VALIDATOR.iter_errors(seven_anims)) == []
    seven_codes = {i.get("code") for i in validate.validate(seven_anims, timing, picks)}
    assert "animations_too_many" not in seven_codes

    too_many = json.loads(json.dumps(visual))
    too_many["animations"] = [
        {"id": f"a{i}", "style": "gallery_wall", "title": f"T{i}", "status": "open", "picture": None}
        for i in range(8)
    ]
    assert list(schema.VALIDATOR.iter_errors(too_many))
    shape_issues = validate.validate(too_many, timing, picks)
    assert any(i.get("rule") == "shape" and i.get("path") == "animations" and "too long" in i.get("message", "") for i in shape_issues)
    # Also verify V4 rule directly (beyond the JSON Schema short-circuit)
    _, cfg, limits = validate._load_style_limits(None)
    ctx_many = validate.ValidationContext.build(
        too_many, timing, picks,
        style=None, style_id=validate.DEFAULT_STYLE, cfg=cfg, limits=limits,
        facts=None, sources="", mark_scope=None, block_repeats=False, require_heads=False, issues=[],
    )
    validate.check_cast_and_wanted_v4(ctx_many)
    assert any(
        i.get("code") == "animations_too_many" and "at most 7" in i.get("message", "")
        for i in ctx_many.issues
    )

    # Hints updated four -> six
    assert "six" in HINTS["clips_too_few"]["fix"].lower() or "2 to 6" in HINTS["clips_too_few"]["fix"]
    assert "six" in HINTS["clips_too_many"]["fix"].lower()


def test_clamp_duration_and_clean_folio_labels():
    assert animate.clamp_duration(1.2) == 6.0
    assert animate.clamp_duration(15.5) == 15.5
    assert animate.clamp_duration(99.0) == 60.0
    assert animate.clamp_duration(float("nan")) == 6.0

    # Zero forbidden AI-document stamps allowed in sketchbook_folio
    assert animate._clean_folio_text("Fig. 1 — Survivors on the raft") == "Survivors on the raft"
    assert animate._clean_folio_text("STUDY PLATE II · INK & WASH") == "INK & WASH"
    assert animate._clean_folio_text("FOLIO XV — Naval Testimony") == "Naval Testimony"
    assert "Fig." not in animate._clean_folio_text("Fig. 2 - The Launch")
    assert "STUDY PLATE" not in animate._clean_folio_text("STUDY PLATE I")

    # Verify etching FIXED_STYLE_BLOCK is locked
    assert "#F3EBD9" in animate.FIXED_STYLE_BLOCK
    assert "#3B2F26" in animate.FIXED_STYLE_BLOCK
    assert "#8C2F23" in animate.FIXED_STYLE_BLOCK
    assert "NO text" in animate.FIXED_STYLE_BLOCK


def _make_etching_plates(base_dir: Path) -> list[Path]:
    """Create 3 synthetic copperplate etching plates (bg, mid on #FFFFFF, fg band on #FFFFFF)."""
    base_dir.mkdir(parents=True, exist_ok=True)
    # bg: moody slate sky backdrop
    yy, xx = np.mgrid[0:720, 0:1280].astype(np.float32)
    bg = np.zeros((720, 1280, 3), dtype=np.float32)
    bg[..., 0] = 75.0 + 95.0 * (yy / 720.0) + 18.0 * np.sin(xx / 90.0)
    bg[..., 1] = 88.0 + 92.0 * (yy / 720.0) + 16.0 * np.cos(xx / 110.0)
    bg[..., 2] = 98.0 + 82.0 * (yy / 720.0)
    cv2.circle(bg, (560, 180), 90, (225, 218, 200), -1)
    bg_path = base_dir / "bg.png"
    cv2.imwrite(str(bg_path), cv2.cvtColor(np.clip(bg, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR))

    # mid: isolated subject on pure #FFFFFF
    mid = np.full((720, 960, 3), 255, dtype=np.uint8)
    cv2.rectangle(mid, (260, 380), (700, 520), (88, 66, 48), -1)
    cv2.line(mid, (480, 130), (480, 400), (62, 46, 36), 14)
    cv2.fillPoly(mid, [np.array([[480, 145], [640, 260], [480, 340]], np.int32)], (220, 206, 178))
    cv2.fillPoly(mid, [np.array([[640, 355], [705, 325], [695, 380]], np.int32)], (146, 44, 34))
    mid_path = base_dir / "mid.png"
    cv2.imwrite(str(mid_path), cv2.cvtColor(mid, cv2.COLOR_RGB2BGR))

    # fg: wide lower wave/framing band on pure #FFFFFF
    fg = np.full((420, 1280, 3), 255, dtype=np.uint8)
    xs = np.arange(0, 1280, 8, dtype=np.float32)
    ys = 180.0 + 42.0 * np.sin(xs * 0.015) + 18.0 * np.cos(xs * 0.032)
    pts = np.vstack([np.column_stack([xs, ys]), np.array([[1279, 419], [0, 419]], dtype=np.float32)]).astype(np.int32)
    cv2.fillPoly(fg, [pts], (92, 118, 128))
    fg_path = base_dir / "fg.png"
    cv2.imwrite(str(fg_path), cv2.cvtColor(fg, cv2.COLOR_RGB2BGR))
    return [bg_path, mid_path, fg_path]


@pytest.mark.parametrize("style", [
    "archival_print",
    "etching_cutout",
    "gallery_wall",
    "ink_to_oil",
    "sketchbook_folio",
])
def test_render_all_five_animation_styles_1080p(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style: str):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    main_img = _make_sample_image(tmp_path / "main.png", (128, 92, 62), seed=10)
    pool_img = _make_sample_image(tmp_path / "study_one.png", (84, 112, 114), seed=20)
    plates = _make_etching_plates(tmp_path / "plates") if style == "etching_cutout" else None
    spec = {
        "id": "anim1",
        "style": style,
        "title": "The Shipwreck Account",
        "subtitle": "London Gazette, September 1816",
        "scene": "A wooden raft adrift beneath muted storm clouds.",
        "lines": [
            "Survivors reached the coast after thirteen days at sea.",
            "Their account contradicted the official naval report.",
        ],
        "highlight": "thirteen days at sea",
        "status": "open",
        "picture": None,
    }
    out_mp4 = tmp_path / f"{style}.mp4"
    res = animate.render_animation(
        spec,
        2.0,
        out_mp4,
        project_dir=tmp_path,
        main_image=main_img,
        pool_images=[pool_img],
        use_real_models=False,
        plates=plates,
        min_duration_s=2.0,
    )
    assert res == out_mp4 and out_mp4.is_file() and out_mp4.stat().st_size > 10_000

    cap = cv2.VideoCapture(str(out_mp4))
    try:
        assert int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) == 1920
        assert int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) == 1080
        assert round(cap.get(cv2.CAP_PROP_FPS)) == 30
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        assert n_frames >= 55
        cap.set(cv2.CAP_PROP_POS_FRAMES, n_frames // 2)
        ok, frame = cap.read()
        assert ok and frame is not None
        assert frame.std() > 15.0  # non-blank frame

        if style == "gallery_wall":
            # Verify bright architectural plaster wall & non-flat wainscot/molding variance
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            upper_plaster = rgb[120:260, 120:360]
            lower_wainscot = rgb[900:1030, 120:360]
            assert upper_plaster.mean() > 140.0  # bright architectural plaster, NOT flat dark brown
            assert upper_plaster.mean() - lower_wainscot.mean() > 45.0  # clear wainscot contrast
            assert rgb.std() > 35.0

        # Final frame must NOT fade to pitch black (even if FOOT-01 holds past clip end).
        cap.set(cv2.CAP_PROP_POS_FRAMES, n_frames - 1)
        ok_last, last_frame = cap.read()
        assert ok_last and last_frame is not None
        assert float(last_frame.mean()) > 30.0, f"{style} final frame faded dark: mean={last_frame.mean():.2f}"
    finally:
        cap.release()


def test_animation_duration_includes_inter_moment_pauses_and_cushion():
    words = [
        {"w": "intro", "s": 0.0, "e": 4.0},
        # Contiguous run m030..m032 with silence gaps between every moment
        {"w": "a", "s": 247.0, "e": 255.0},   # 8.0s spoken, 2.0s pause -> next 257.0
        {"w": "b", "s": 257.0, "e": 265.0},   # 8.0s spoken, 3.0s pause -> next 268.0
        {"w": "c", "s": 268.0, "e": 280.5},   # 12.5s spoken, 0.83s pause -> next 281.33
        # Next moment after the animation
        {"w": "after", "s": 281.33, "e": 286.0},
        # Second non-contiguous run at the very end of the video
        {"w": "late", "s": 300.0, "e": 304.0},
    ]
    visual = {
        "moments": [
            {"id": "m029", "w0": 0, "w1": 1, "show": {"whole": True}},
            {"id": "m030", "w0": 1, "w1": 2, "show": {"animation": "anim2"}},
            {"id": "m031", "w0": 2, "w1": 3, "show": {"animation": "anim2"}},
            {"id": "m032", "w0": 3, "w1": 4, "show": {"animation": "anim2"}},
            {"id": "m033", "w0": 4, "w1": 5, "show": {"whole": True}},
        ]
    }
    timing = {"words": words, "chapters": []}
    # True span: 281.33 - 247.0 = 34.33s (vs old 28.5s sum of spoken spans!) + 0.6s cushion = 34.93s
    assert job.animation_duration(visual, timing, "anim2") == pytest.approx(34.93, abs=1e-3)
    assert job.animation_duration(visual, timing, "missing") == 0.0

    # Non-contiguous runs sum their true spans + one cushion; last moment ends at words[-1]["e"]
    visual_split = {
        "moments": [
            *visual["moments"],
            {"id": "m034", "w0": 5, "w1": 6, "show": {"animation": "anim2"}},
        ]
    }
    # (281.33 - 247.0) + (304.0 - 300.0) + 0.6 = 38.93s
    assert job.animation_duration(visual_split, timing, "anim2") == pytest.approx(38.93, abs=1e-3)

    # Chapter lead card between speech_end and next moment caps the slot_end cleanly
    timing_lead = {"words": words, "chapters": [{"id": "c3", "lead": {"start": 280.9, "end": 281.33}}]}
    assert job.animation_duration(visual, timing_lead, "anim2") == pytest.approx(280.9 - 247.0 + 0.6, abs=1e-3)


def test_projection_and_composer_continuous_foot01_and_fallback():
    visual, timing, picks = _base_docs()
    picks["assets"]["anim_vid"] = {
        "file": "media/anim_vid.mp4",
        "kind": "video",
        "width": 1920,
        "height": 1080,
        "duration": 18.0,
        "title": "Early Studio Works",
        "caption": "Early Studio Works",
        "caption_by": "Oil studies, 1433-1438",
    }

    # Case 1: ready animation projects to context/outside and composes as FOOT-01 across consecutive moments
    ready = json.loads(json.dumps(visual))
    ready["animations"][0].update(status="ready", picture="anim_vid")
    proj = projection.project(ready, timing, "main")
    assert proj["lines"][1]["items"] == [{"asset": "anim_vid", "region": None, "role": "context"}]
    assert "outside" in proj["lines"][1]["kinds"]

    board, _ = compose(ready, timing, picks, {"id": "gae"})
    foot_shots = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    assert len(foot_shots) == 1  # schedule joins consecutive identical animation moments
    assert foot_shots[0]["slots"] == {"footage": {"asset": "anim_vid"}}
    assert foot_shots[0]["params"]["source_in_s"] == 0
    assert not any(o["technique"] == "X-ANN-02" for o in foot_shots[0]["overlays"])  # NO redundant white bottom-left caption on animations
    from bti.engine.viewchecks import is_borrowed_shot
    assert is_borrowed_shot(foot_shots[0], picks["main_asset"]) is True  # still counts for visual variety

    # Case 2: unmerged consecutive FOOT-01 shots (e.g. separated by a chapter mark) advance source_in_s continuously!
    split_timing = json.loads(json.dumps(timing))
    split_timing["chapters"] = [
        {"id": "c0", "name": "C0", "role": "cold_open"},
        {"id": "c1", "name": "C1", "role": "step"},
        {"id": "c1b", "name": "C1B", "role": "step", "lead": {"start": 12.0, "end": 14.0, "kind": "card"}},
        {"id": "c2", "name": "C2", "role": "closing"},
    ]
    split_timing["beats"][2]["chapter"] = "c1b"
    board_split, _ = compose(ready, split_timing, picks, {"id": "gae"})
    split_foot = [s for s in board_split["shots"] if s["technique"] == "FOOT-01"]
    assert len(split_foot) == 2
    assert split_foot[0]["params"]["source_in_s"] == 0
    assert split_foot[1]["params"]["source_in_s"] > 0.0
    assert split_foot[1]["params"]["source_in_s"] == pytest.approx(
        split_foot[1]["start"]["t"] - split_foot[0]["start"]["t"], abs=0.05
    )

    # Case 3: status == "none" falls back cleanly to show["else"]
    none_vis = json.loads(json.dumps(visual))
    none_vis["animations"][0].update(status="none", picture=None)
    none_proj = projection.project(none_vis, timing, "main")
    assert none_proj["lines"][1]["items"] == [{"asset": "main", "region": None, "role": "main"}]
    none_board, _ = compose(none_vis, timing, picks, {"id": "gae"})
    assert all(s["technique"] != "FOOT-01" for s in none_board["shots"])


def test_render_planned_animations_end_to_end_and_error_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    main_img = _make_sample_image(media / "main.png", (120, 88, 60), seed=3)
    visual, timing, picks = _base_docs()
    visual["animations"].append({
        "id": "anim_unused",
        "style": "ink_to_oil",
        "title": "Unused Study",
        "status": "open",
        "picture": None,
    })
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)

    # Fast synthetic renderer seam producing a valid tiny MP4 so test completes in <1s
    def fake_renderer(spec, dur, out_path, **kwargs):
        assert spec["id"] == "anim1"
        assert dur == pytest.approx(14.6, abs=0.05)
        assert kwargs["main_image"] == main_img
        assert kwargs["use_real_models"] is False
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    logs = []
    updated = job.render_planned_animations(
        tmp_path, visual, timing, "main", writer,
        log=logs.append, renderer=fake_renderer,
    )
    a1, a_unused = updated["animations"]
    assert a1["status"] == "ready"
    assert a1["picture"]
    assert a_unused["status"] == "open" and a_unused["picture"] is None

    saved_picks = picks_doc.load_or_new(tmp_path)
    asset = saved_picks["assets"][a1["picture"]]
    assert asset["kind"] == "video"
    assert asset["caption"] == "Early Studio Works"
    assert asset["credit"]["source"] == "animation"
    assert asset["credit"]["by"] == "Oil studies, 1433–1438"
    assert (tmp_path / asset["file"]).is_file()

    # On renderer error, gracefully mark status='none' and never raise
    def failing_renderer(*args, **kwargs):
        raise RuntimeError("boom")

    err_logs = []
    fallback_vis = job.render_planned_animations(
        tmp_path, visual, timing, "main", writer,
        log=err_logs.append, renderer=failing_renderer,
    )
    assert fallback_vis["animations"][0]["status"] == "none"
    assert fallback_vis["animations"][0]["picture"] is None
    assert any("anim1" in msg for msg in err_logs)


def test_etching_cutout_missing_plates_raises_and_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    spec = {"id": "ec_miss", "style": "etching_cutout", "title": "Storm", "scene": "Stormy sea"}
    with pytest.raises(RuntimeError, match="at least 2 generated plates"):
        animate.render_animation(
            spec, 2.0, tmp_path / "ec_no_plates.mp4",
            project_dir=tmp_path, use_real_models=False, min_duration_s=2.0,
        )

    # Mocked failing agy call with use_real_models=True also raises cleanly (ZERO fake fallback!)
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    from bti.draft.providers import agy as agy_mod
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/false")

    class FakeProc:
        returncode = 1
        stdout = "no plates created"
        stderr = "subagent failed"

    monkeypatch.setattr(animate.subprocess, "run", lambda *a, **kw: FakeProc())
    with pytest.raises(RuntimeError, match="at least 2 generated plates"):
        animate.render_animation(
            spec, 2.0, tmp_path / "ec_agy_fail.mp4",
            project_dir=tmp_path, use_real_models=True, min_duration_s=2.0,
        )

    # Verify render_planned_animations catches the error and falls back cleanly to status='none'
    visual, timing, picks = _base_docs()
    visual["animations"] = [{"id": "anim1", "style": "etching_cutout", "title": "Storm", "status": "open", "picture": None}]
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)
    updated = job.render_planned_animations(
        tmp_path, visual, timing, "main", writer, use_real_models=False,
    )
    assert updated["animations"][0]["status"] == "none"
    assert updated["animations"][0]["picture"] is None
    proj = projection.project(updated, timing, "main")
    assert proj["lines"][1]["items"] == [{"asset": "main", "region": None, "role": "main"}]


def test_try_generate_agy_etching_plates_timestamped_and_stdout_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    from bti.draft.providers import agy as agy_mod
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")

    external_dir = tmp_path / "brain_out"
    external_dir.mkdir()
    fg_ext = external_dir / "fg_1798053099.jpg"

    def fake_run(cmd, **kwargs):
        assert "--dangerously-skip-permissions" in cmd
        assert "--disable-slash-commands" in cmd
        assert "--add-dir" in cmd
        assert "--print-timeout" in cmd
        plates_dir = tmp_path / "plates"
        (plates_dir / "bg_1798053073.jpg").write_bytes(b"x" * 6000)
        (tmp_path / "mid_1798053074.png").write_bytes(b"y" * 6000)
        fg_ext.write_bytes(b"z" * 6000)
        return type("P", (), {"returncode": 0, "stdout": f"Saved fg plate at {fg_ext}\n", "stderr": ""})()

    monkeypatch.setattr(animate.subprocess, "run", fake_run)
    found = animate._try_generate_agy_etching_plates({"scene": "Stormy harbor"}, tmp_path)
    assert len(found) == 3
    assert found[0].name.startswith("bg_")
    assert found[1].name.startswith("mid_")
    assert found[2] == fg_ext


def test_archival_print_never_renders_scene_prompt():
    leaked_scene = "An unfolding fifteenth-century parchment register illuminated by candlelight."
    for highlight in ("thirteen days at sea", ""):
        for lines in (["Survivors reached the coast after thirteen days at sea."], []):
            with_scene, targets_a, box_a = animate._build_archival_print_sheet({
                "title": "The Shipwreck Account",
                "subtitle": "London Gazette, September 1816",
                "scene": leaked_scene,
                "lines": lines,
                "highlight": highlight,
            })
            without_scene, targets_b, box_b = animate._build_archival_print_sheet({
                "title": "The Shipwreck Account",
                "subtitle": "London Gazette, September 1816",
                "scene": "",
                "lines": lines,
                "highlight": highlight,
            })
            assert np.array_equal(with_scene, without_scene), "spec['scene'] must never affect rendered archival_print pixels"
            assert targets_a == targets_b
            assert box_a == box_b
            if highlight:
                assert box_a is not None
            else:
                assert box_a is None


def test_animation_no_caption_overlay_and_fallback_keeps_caption():
    from bti.engine.viewchecks import is_borrowed_shot

    visual, timing, picks = _base_docs()
    picks["assets"]["anim_vid"] = {
        "file": "media/anim_vid.mp4",
        "kind": "video",
        "width": 1920,
        "height": 1080,
        "duration": 18.0,
        "title": "Early Studio Works",
        "caption": "Early Studio Works",
        "caption_by": "Oil studies, 1433-1438",
        "credit": {"source": "animation", "title": "Early Studio Works", "by": "Oil studies, 1433-1438"},
    }
    picks["assets"]["fallback_img"] = {
        "file": "media/fallback.jpg",
        "kind": "image",
        "width": 1200,
        "height": 900,
        "caption": "Archive Photograph",
        "caption_by": "Paris, 1900",
    }

    # Ready animation -> FOOT-01, NO X-ANN-02 caption overlay, still recognized as borrowed variety
    ready = json.loads(json.dumps(visual))
    ready["animations"][0].update(status="ready", picture="anim_vid")
    board, notes = compose(ready, timing, picks, {"id": "gae"})
    foot_shots = [s for s in board["shots"] if s["technique"] == "FOOT-01"]
    assert len(foot_shots) == 1
    assert not any(o["technique"] == "X-ANN-02" for o in foot_shots[0]["overlays"])
    assert is_borrowed_shot(foot_shots[0], picks["main_asset"]) is True
    assert any("animation carries its own title" in n.get("what", "") for n in notes)

    # Also verify asset credit alone suppresses X-ANN-02 even if anim_keys doesn't list it
    no_anim_list = json.loads(json.dumps(ready))
    no_anim_list["animations"] = []
    no_anim_list["moments"][1]["show"] = {"picture": "anim_vid"}
    no_anim_list["moments"][2]["show"] = {"picture": "anim_vid"}
    board_credit, _ = compose(no_anim_list, timing, picks, {"id": "gae"})
    foot_credit = [s for s in board_credit["shots"] if s["technique"] == "FOOT-01"]
    assert len(foot_credit) == 1
    assert not any(o["technique"] == "X-ANN-02" for o in foot_credit[0]["overlays"])

    # Failed animation falling back to a real borrowed picture -> fallback MUST keep its caption overlay
    failed = json.loads(json.dumps(visual))
    failed["animations"][0].update(status="none", picture=None)
    failed["moments"][1]["show"] = {"animation": "anim1", "else": {"picture": "fallback_img"}}
    failed["moments"][2]["show"] = {"animation": "anim1", "else": {"picture": "fallback_img"}}
    board_fb, _ = compose(failed, timing, picks, {"id": "gae"})
    fb_shot = next(s for s in board_fb["shots"] if s["technique"] == "X-LAY-01")
    assert any(o["technique"] == "X-ANN-02" for o in fb_shot["overlays"])


def _make_portrait_with_head_markers(w: int = 384, h: int = 525) -> tuple[np.ndarray, list[tuple[float, float, float, float]]]:
    """Build an Arnolfini-proportioned portrait with distinct bright head markers at y=0.11..0.34."""
    img = np.full((h, w, 3), (38, 30, 24), dtype=np.uint8)
    # Giovanni head: y=573..1333 / 5253 -> 0.109..0.254, left-center
    g_box = (0.28, 573.0 / 5253.0, 0.44, 1333.0 / 5253.0)
    # Costanza head: y=901..1799 / 5253 -> 0.172..0.342, right-center
    c_box = (0.56, 901.0 / 5253.0, 0.72, 1799.0 / 5253.0)
    for (x0, y0, x1, y1), col in ((g_box, (255, 220, 40)), (c_box, (40, 245, 220))):
        cv2.rectangle(img, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), col, -1)
    # Distinct dark lower interior
    cv2.rectangle(img, (0, int(0.65 * h)), (w, h), (22, 18, 15), -1)
    return img, [g_box, c_box]


def test_head_safe_cover_resize_preserves_portrait_heads_and_fallbacks():
    img, heads = _make_portrait_with_head_markers(384, 525)

    # 1. Landscape 1.74:1 crop with explicit heads keeps BOTH Giovanni (yellow) and Costanza (cyan)
    land = animate._head_safe_cover_resize(img, 348, 200, heads=heads)
    assert land.shape == (200, 348, 3)
    yellow_px = ((land[..., 0] > 200) & (land[..., 1] > 180) & (land[..., 2] < 100)).sum()
    cyan_px = ((land[..., 0] < 100) & (land[..., 1] > 200) & (land[..., 2] > 180)).sum()
    assert yellow_px > 1200, f"Giovanni head clipped in landscape crop (yellow_px={yellow_px})"
    assert cyan_px > 1400, f"Costanza head clipped in landscape crop (cyan_px={cyan_px})"
    # Verify headroom above top of Giovanni's head (top row must NOT be inside the yellow marker)
    top_row_yellow = ((land[0, :, 0] > 200) & (land[0, :, 1] > 180) & (land[0, :, 2] < 100)).sum()
    assert top_row_yellow == 0, "head pressed flush against top border with zero headroom"

    # 2. Portrait 0.72:1 crop keeps practically the entire portrait and both heads cleanly
    port = animate._head_safe_cover_resize(img, 180, 250, heads=heads)
    assert port.shape == (250, 180, 3)
    assert ((port[..., 0] > 200) & (port[..., 1] > 180) & (port[..., 2] < 100)).sum() > 800
    assert ((port[..., 0] < 100) & (port[..., 1] > 200) & (port[..., 2] > 180)).sum() > 900

    # 3. No heads annotated on portrait -> portrait_focus_y=0.18 still preserves upper-third head markers
    land_no_heads = animate._head_safe_cover_resize(img, 348, 200, heads=None, portrait_focus_y=0.18)
    assert ((land_no_heads[..., 0] > 200) & (land_no_heads[..., 1] > 180) & (land_no_heads[..., 2] < 100)).sum() > 1000
    assert ((land_no_heads[..., 0] < 100) & (land_no_heads[..., 1] > 200) & (land_no_heads[..., 2] > 180)).sum() > 1200

    # 4. Horizontal centering when target is narrower than source (landscape -> portrait)
    wide = np.full((300, 900, 3), (30, 30, 30), dtype=np.uint8)
    head_right = (0.78, 0.15, 0.90, 0.45)
    cv2.rectangle(wide, (int(0.78 * 900), int(0.15 * 300)), (int(0.90 * 900), int(0.45 * 300)), (255, 60, 60), -1)
    narrow = animate._head_safe_cover_resize(wide, 200, 300, heads=[head_right])
    red_px = ((narrow[..., 0] > 200) & (narrow[..., 1] < 120) & (narrow[..., 2] < 120)).sum()
    assert red_px > 5000, f"horizontal head-safe crop missed right-side head (red_px={red_px})"


def test_archival_print_adaptive_portrait_and_landscape_layouts(tmp_path: Path):
    spec = {
        "id": "ap_adapt",
        "style": "archival_print",
        "title": "The Bruges Ledger",
        "subtitle": "Bruges, 1434",
        "lines": [
            "Two figures stand inside a shadowed room lit by one window.",
            "The broadsheet engraves the entire panel clearly.",
        ],
        "highlight": "shadowed room",
    }

    # Portrait hero (Arnolfini proportions 384x525, aspect 0.731 < 0.92)
    port_img, heads = _make_portrait_with_head_markers(384, 525)
    port_path = tmp_path / "arnolfini.png"
    cv2.imwrite(str(port_path), cv2.cvtColor(port_img, cv2.COLOR_RGB2BGR))

    p_sheet, _pa, _psweep, _pbox, p_meta = animate._build_archival_print_layout(
        spec, main_image=port_path, main_heads=heads,
    )
    assert p_meta["is_portrait_hero"] is True
    hx0, hy0, hx1, hy1 = p_meta["hero_box"]
    # Column 2 stately portrait frame (width ~702, height ~972, aspect ~0.72)
    assert 878 <= hx0 < hx1 <= 1602
    assert 304 <= hy0 < hy1 <= 1298
    assert 0.68 <= (hx1 - hx0) / (hy1 - hy0) <= 0.76
    # Bright head markers must remain clearly lighter than the dark interior in the engraving
    hero_roi = p_sheet[hy0:hy1, hx0:hx1].mean(axis=2)
    g_y0, g_y1 = int(heads[0][1] * (hy1 - hy0)), int(heads[0][3] * (hy1 - hy0))
    c_y0, c_y1 = int(heads[1][1] * (hy1 - hy0)), int(heads[1][3] * (hy1 - hy0))
    g_x0, g_x1 = int(heads[0][0] * (hx1 - hx0)), int(heads[0][2] * (hx1 - hx0))
    c_x0, c_x1 = int(heads[1][0] * (hx1 - hx0)), int(heads[1][2] * (hx1 - hx0))
    dark_ref = float(hero_roi[int(0.70 * (hy1 - hy0)):int(0.85 * (hy1 - hy0)), 80:200].mean())
    assert float(hero_roi[g_y0:g_y1, g_x0:g_x1].mean()) > dark_ref + 45.0
    assert float(hero_roi[c_y0:c_y1, c_x0:c_x1].mean()) > dark_ref + 45.0
    # Secondary vignette (single source) must frame the bright primary head medallion inside the inset
    vx0, vy0, vx1, vy1 = p_meta["vig_box"]
    vig_roi = p_sheet[vy0:vy1, vx0:vx1].mean(axis=2)
    vh, vw = vig_roi.shape
    vig_center = float(vig_roi[vh // 4:(3 * vh) // 4, vw // 3:(2 * vw) // 3].mean())
    vig_corner = float(vig_roi[:vh // 5, :vw // 5].mean())
    assert vig_center > 180.0, f"primary head medallion missing from inset center ({vig_center:.1f})"
    assert vig_center - vig_corner > 55.0, f"inset lacks head-vs-surround contrast ({vig_center:.1f} vs {vig_corner:.1f})"

    # Landscape hero (640x400, aspect 1.60 >= 0.92) keeps classic 2-column wide frame
    land_path = _make_sample_image(tmp_path / "landscape.png", (120, 90, 68), seed=4)
    l_sheet, _la, _lsweep, _lbox, l_meta = animate._build_archival_print_layout(
        spec, main_image=land_path, main_heads=None,
    )
    assert l_meta["is_portrait_hero"] is False
    lx0, ly0, lx1, ly1 = l_meta["hero_box"]
    assert 878 <= lx0 < lx1 <= 2372
    assert (lx1 - lx0) > 1400
    assert 304 <= ly0 < ly1 <= 1170
    assert l_sheet.shape == p_sheet.shape == (animate._AP_SHEET_H, animate._AP_SHEET_W, 3)

    # Render full portrait MP4 to verify camera choreography runs cleanly
    if shutil.which("ffmpeg") is not None:
        out_mp4 = tmp_path / "ap_portrait.mp4"
        animate.render_animation(
            spec, 2.0, out_mp4,
            project_dir=tmp_path, main_image=port_path, main_heads=heads, min_duration_s=2.0,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 10_000


def test_woodcut_engraving_lifts_dark_oil_painting_detail():
    # Simulated dark oil interior (Van Eyck / Rembrandt) with subtle face tones
    dark_oil = np.full((520, 380, 3), (28, 22, 18), dtype=np.uint8)
    cv2.ellipse(dark_oil, (190, 140), (48, 62), 0, 0, 360, (118, 92, 72), -1)
    cv2.circle(dark_oil, (174, 130), 6, (35, 25, 20), -1)
    cv2.circle(dark_oil, (206, 130), 6, (35, 25, 20), -1)
    engr = animate._make_woodcut_engraving(dark_oil, 380, 520, line_period=4.0)
    # Ink density: lower means clearer/brighter paper; face must be markedly clearer than dark robe/bg
    face_ink = float(engr[110:170, 160:220].mean())
    bg_ink = float(engr[320:420, 40:120].mean())
    assert face_ink < 0.45, f"dark oil face got crushed into heavy ink ({face_ink:.3f})"
    assert bg_ink - face_ink > 0.15, f"insufficient figure/ground contrast ({bg_ink:.3f} vs {face_ink:.3f})"


def test_render_planned_animations_extracts_and_forwards_main_heads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    port_img, _ = _make_portrait_with_head_markers(384, 525)
    cv2.imwrite(str(media / "main.png"), cv2.cvtColor(port_img, cv2.COLOR_RGB2BGR))

    visual, timing, picks = _base_docs()
    visual["heads"] = ["GIOVANNI_HEAD", "BAD_REGION", "MISSING_HEAD"]
    picks["assets"]["main"].update(
        width=384,
        height=525,
        regions={
            "GIOVANNI_HEAD": {"x": 140, "y": 95, "rx": 30, "ry": 38, "label": "Giovanni"},
            "BAD_REGION": {"x": "oops", "y": 100, "rx": 50, "ry": 50},
            "COSTANZA_HEAD": {"x": 240, "y": 135, "rx": 30, "ry": 45, "label": "Costanza"},
        },
    )
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)

    seen_heads = []

    def spy_renderer(spec, dur, out_path, **kwargs):
        seen_heads.append(kwargs.get("main_heads"))
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    job.render_planned_animations(tmp_path, visual, timing, "main", writer, renderer=spy_renderer)
    assert len(seen_heads) == 1
    assert len(seen_heads[0]) == 1
    hx0, hy0, hx1, hy1 = seen_heads[0][0]
    assert hx0 == pytest.approx(110 / 384, abs=1e-4)
    assert hy0 == pytest.approx(57 / 525, abs=1e-4)
    assert hx1 == pytest.approx(170 / 384, abs=1e-4)
    assert hy1 == pytest.approx(133 / 525, abs=1e-4)

    # Fallback: omit visual["heads"] and omit width/height on picks asset -> uses annotated_heads + PIL size
    visual_fb = json.loads(json.dumps(visual))
    visual_fb.pop("heads", None)
    main_asset_fb = {"file": "media/main.png", "kind": "image", "regions": {
        "MAN_HEAD": {"x": 140, "y": 95, "rx": 30, "ry": 38, "label": "head"},
    }}
    fb_heads = job._extract_main_heads(visual_fb, main_asset_fb, media / "main.png")
    assert len(fb_heads) == 1
    assert fb_heads[0][1] == pytest.approx(57 / 525, abs=1e-3)
    assert fb_heads[0][3] == pytest.approx(133 / 525, abs=1e-3)


def test_ink_to_oil_preserves_portrait_head_markers(tmp_path: Path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    port_img, heads = _make_portrait_with_head_markers(384, 525)
    port_path = tmp_path / "port_main.png"
    cv2.imwrite(str(port_path), cv2.cvtColor(port_img, cv2.COLOR_RGB2BGR))

    out_mp4 = tmp_path / "io_portrait.mp4"
    animate.render_animation(
        {"id": "io_p", "style": "ink_to_oil", "title": "Portrait Underdrawing"},
        2.0, out_mp4,
        project_dir=tmp_path, main_image=port_path, main_heads=heads, min_duration_s=2.0,
    )
    cap = cv2.VideoCapture(str(out_mp4))
    try:
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(n_frames * 0.85))
        ok, frame_bgr = cap.read()
        assert ok and frame_bgr is not None
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        yellow_px = ((rgb[..., 0] > 170) & (rgb[..., 1] > 150) & (rgb[..., 2] < 100)).sum()
        cyan_px = ((rgb[..., 0] < 110) & (rgb[..., 1] > 160) & (rgb[..., 2] > 150)).sum()
        assert yellow_px > 5000, f"ink_to_oil clipped Giovanni head (yellow_px={yellow_px})"
        assert cyan_px > 6000, f"ink_to_oil clipped Costanza head (cyan_px={cyan_px})"
    finally:
        cap.release()


def test_style_renderers_registry_and_custom_di(tmp_path: Path):
    assert tuple(animate.STYLE_RENDERERS) == animate.SUPPORTED_STYLES
    assert set(animate.SUPPORTED_STYLES) == {
        "archival_print",
        "etching_cutout",
        "gallery_wall",
        "ink_to_oil",
        "sketchbook_folio",
        "illuminated_theatre",
        "living_manuscript",
        "clockwork_explainer",
        "shadow_play_noir",
        "woodcut_epic",
    }
    for renderer in animate.STYLE_RENDERERS.values():
        assert callable(renderer)

    seen_ctx: list[animate.AnimationContext] = []

    def fake_renderer(ctx: animate.AnimationContext) -> Path:
        seen_ctx.append(ctx)
        ctx.out_path.write_bytes(b"ok")
        return ctx.out_path

    out = animate.render_animation(
        {"style": "custom_style", "title": "DI Check"},
        1.5,
        tmp_path / "custom.mp4",
        project_dir=tmp_path,
        renderers={"custom_style": fake_renderer},
    )
    assert out == tmp_path / "custom.mp4"
    assert len(seen_ctx) == 1
    assert isinstance(seen_ctx[0], animate.AnimationContext)
    assert seen_ctx[0].duration_s == animate.MIN_DURATION_S
    assert seen_ctx[0].spec["style"] == "custom_style"

    with pytest.raises(ValueError, match="custom_style"):
        animate.render_animation(
            {"style": "missing_style"},
            6.0,
            tmp_path / "miss.mp4",
            project_dir=tmp_path,
            renderers={"custom_style": fake_renderer},
        )


def test_render_clip_applies_vignette_fade_and_keeps_final_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured: list[tuple[float, np.ndarray]] = []

    def fake_write_frames(out_path: Path, duration_s: float, frame_fn):
        for fi, t in enumerate((0.0, 0.2, duration_s)):
            u = t / duration_s
            captured.append((t, frame_fn(t, u, fi)))
        return Path(out_path)

    from bti.visual.animations import common as anim_common

    monkeypatch.setattr(anim_common, "_write_frames", fake_write_frames)

    ctx = animate.AnimationContext(
        spec={"style": "test"},
        duration_s=6.0,
        out_path=tmp_path / "clip.mp4",
        project_dir=tmp_path,
    )
    vig = np.full((2, 2, 1), 0.5, dtype=np.float32)

    res = animate.render_clip(
        ctx,
        lambda _t, _u, _fi: np.full((2, 2, 3), 260.0, dtype=np.float32),
        vignette=vig,
        fade_max_s=0.4,
        fade_share=0.15,
    )
    assert res == tmp_path / "clip.mp4"
    # t=0 fades from black
    assert int(captured[0][1].max()) == 0
    # t=0.2 is midpoint of 0.4s smoothstep fade-in with 0.5 vignette -> 260 * 0.5 * 0.5 = 65
    assert captured[1][1].dtype == np.uint8
    assert int(captured[1][1].mean()) == 65
    # final frame keeps full brightness (260 * 0.5 * 1.0 = 130, no fade-to-black)
    assert int(captured[2][1].mean()) == 130


def test_archival_print_landscape_camera_keeps_masthead_and_rule_inside_frame():
    import math
    from bti.visual.animations import archival_print as ap
    from bti.visual.animations.common import H, W, _font

    for is_portrait in (False, True):
        cx_keys, cy_keys, vw_keys, ang_keys = ap._archival_print_camera_keys(is_portrait)
        for title in ("THE DISPATCH", "1594 Archducal Inventory", "The Great Chronicle of Antwerp 1594"):
            mast_text = title.upper()
            mast_track = 8.5 if len(mast_text) <= 22 else (5.0 if len(mast_text) <= 34 else 2.2)
            mast_size = 122 if len(mast_text) <= 22 else (92 if len(mast_text) <= 34 else (68 if len(mast_text) <= 46 else 52))
            f_mast = _font("med", mast_size)
            while mast_size > 40:
                f_mast = _font("med", mast_size)
                tw = sum(f_mast.getlength(c) for c in mast_text) + mast_track * max(0, len(mast_text) - 1)
                if tw <= 1580.0:
                    break
                mast_size -= 4
                mast_track = max(1.0, mast_track * 0.88)
            bb = f_mast.getbbox(mast_text)
            m_top = 152 - (bb[3] + bb[1]) / 2.0 + bb[1]
            m_x0 = ap._AP_SHEET_W / 2.0 - tw / 2.0
            m_x1 = ap._AP_SHEET_W / 2.0 + tw / 2.0

            for step in range(51):
                u = step * 0.02
                cx = ap._eval_pchip_track(u, cx_keys)
                cy = ap._eval_pchip_track(u, cy_keys)
                vw = ap._eval_pchip_track(u, vw_keys)
                ang = ap._eval_pchip_track(u, ang_keys)
                scale = W / vw
                rad = math.radians(ang)
                ca, sa = math.cos(rad) * scale, math.sin(rad) * scale

                def proj(px: float, py: float) -> tuple[float, float]:
                    return (
                        W * 0.5 + ca * (px - cx) - sa * (py - cy),
                        H * 0.5 + sa * (px - cx) + ca * (py - cy),
                    )

                for rx in (108.0, ap._AP_SHEET_W * 0.5, ap._AP_SHEET_W - 108.0):
                    _, ry = proj(rx, 74.0)
                    assert ry >= 16.0, f"top rule clipped (portrait={is_portrait}, u={u:.2f}, y={ry:.1f})"
                for mx in (m_x0, ap._AP_SHEET_W * 0.5, m_x1):
                    px_s, py_s = proj(mx, m_top)
                    assert py_s >= 42.0, f"masthead clipped (portrait={is_portrait}, {title!r}, u={u:.2f}, y={py_s:.1f})"
                    assert 0.0 <= px_s <= W, f"masthead x out of frame ({px_s:.1f}) at u={u:.2f}"


def test_gallery_wall_plaque_preserves_full_title_and_truncates_on_word_boundary():
    from PIL import Image, ImageDraw
    from bti.visual.animations import gallery_wall as gw

    d = ImageDraw.Draw(Image.new("RGB", (64, 64)))
    title = "The Months in Jongelinck's Dining Room"
    fitted, font, size = gw._fit_plaque_text(
        d, title, kind="ital", start_size=25, min_size=18, max_chars=52, max_text_w=450.0,
    )
    assert fitted == title
    assert size == 25
    assert d.textlength(fitted, font=font) <= 450.0

    # Longer title shrinks smoothly without cutting mid-word
    medium = "The Hunters in the Snow (December-January)"
    med_fitted, med_font, med_size = gw._fit_plaque_text(
        d, medium, kind="ital", start_size=25, min_size=18, max_chars=52, max_text_w=450.0,
    )
    assert med_fitted == medium
    assert 18 <= med_size <= 25
    assert d.textlength(med_fitted, font=med_font) <= 450.0

    # Overly long title & subtitle truncate strictly at word boundaries with ellipsis
    long_title = "A Remarkable Winter Landscape Painted for Nicolaes Jongelinck's Dining Hall in Antwerp"
    lt_fitted, lt_font, _ = gw._fit_plaque_text(
        d, long_title, kind="ital", start_size=25, min_size=18, max_chars=52, max_text_w=450.0,
    )
    assert lt_fitted.endswith("…")
    assert d.textlength(lt_fitted, font=lt_font) <= 450.0
    stem = lt_fitted[:-1]
    assert long_title.startswith(stem)
    assert long_title[len(stem)].isspace()

    long_sub = "Kunsthistorisches Museum Vienna, Northern Renaissance Gallery Room Nine"
    ls_fitted, ls_font, _ = gw._fit_plaque_text(
        d, long_sub, kind="reg", start_size=19, min_size=15, max_chars=56, max_text_w=450.0,
    )
    assert ls_fitted.endswith("…")
    assert d.textlength(ls_fitted, font=ls_font) <= 450.0
    sub_stem = ls_fitted[:-1]
    assert long_sub.startswith(sub_stem)
    assert long_sub[len(sub_stem)].isspace()

    # End-to-end wall render with wide landscape plates
    wide = np.full((360, 640, 3), (120, 100, 82), dtype=np.uint8)
    wall, centers = gw._build_architectural_gallery_wall(
        [(wide, title), (wide, medium), (wide, long_title)],
        "Antwerp, 1565 · Oil on oak panel",
    )
    assert wall.ndim == 3 and len(centers) == 3


def test_story_plates_matting_splitting_and_beats():
    from bti.visual.animations import story_plates as sp

    assert sp.beats_of({"title": "Guild Charter", "scene": "Workshop interior"}) == [
        "Guild Charter",
        "Workshop interior",
    ]
    assert sp.beats_of({"title": "T", "beats": ["First beat", "   ", "Second beat"]}) == [
        "First beat",
        "Second beat",
    ]

    sheet = np.full((512, 512, 3), 255, dtype=np.uint8)
    cv2.circle(sheet, (130, 130), 68, (60, 45, 35), -1)
    cv2.circle(sheet, (130, 130), 22, (255, 255, 255), -1)  # interior highlight must stay opaque
    cv2.rectangle(sheet, (300, 70), (440, 210), (140, 47, 35), -1)
    cv2.circle(sheet, (130, 380), 64, (111, 151, 150), -1)
    cv2.rectangle(sheet, (300, 310), (435, 445), (196, 154, 66), -1)

    rgba = sp.extract_clean_rgba(sheet)
    assert int(rgba[0, 0, 3]) == 0
    assert int(rgba[130, 130, 3]) == 255
    sprites = sp.split_sprite_sheet(sheet, max_sprites=4)
    assert len(sprites) == 4
    rev = sp.ink_reveal_rgba(sprites[0], 0.5)
    assert rev.shape == sprites[0].shape


@pytest.mark.parametrize("style", [
    "illuminated_theatre",
    "living_manuscript",
    "clockwork_explainer",
    "shadow_play_noir",
    "woodcut_epic",
])
def test_render_new_five_story_explainer_styles_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style: str):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    main_img = _make_sample_image(tmp_path / "main.png", (128, 92, 62), seed=15)
    spec = {
        "id": f"new_{style}",
        "style": style,
        "title": "The Guild Balance",
        "scene": "A quiet northern workshop illuminated by hearth light.",
        "beats": ["Doors open wide", "Weight meets gold", "Verdict sealed"],
        "status": "open",
        "picture": None,
    }
    out_mp4 = tmp_path / f"{style}.mp4"
    res = animate.render_animation(
        spec,
        1.0,
        out_mp4,
        project_dir=tmp_path,
        main_image=main_img,
        use_real_models=False,
        min_duration_s=1.0,
    )
    assert res == out_mp4 and out_mp4.is_file() and out_mp4.stat().st_size > 10_000
    cap = cv2.VideoCapture(str(out_mp4))
    try:
        assert int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) == 1920
        assert int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) == 1080
        assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) >= 28
    finally:
        cap.release()


@pytest.mark.parametrize("style", [
    "illuminated_theatre",
    "living_manuscript",
    "clockwork_explainer",
    "shadow_play_noir",
    "woodcut_epic",
])
def test_new_styles_raise_when_real_models_return_no_plates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style: str):
    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/false")

    class FakeProc:
        returncode = 1
        stdout = ""
        stderr = "no plates"

    monkeypatch.setattr(sp.subprocess, "run", lambda *a, **kw: FakeProc())
    spec = {
        "id": f"fail_{style}",
        "style": style,
        "title": "Test Story",
        "scene": "Test scene",
        "beats": ["Beat 1", "Beat 2", "Beat 3"],
    }
    with pytest.raises(RuntimeError, match="3 distinct act plates"):
        animate.render_animation(
            spec,
            1.0,
            tmp_path / f"{style}_fail.mp4",
            project_dir=tmp_path,
            use_real_models=True,
            min_duration_s=1.0,
        )


def test_job_animation_cache_signature_changes_with_beats_and_scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    _make_sample_image(media / "main.png", (120, 88, 60), seed=9)
    visual, timing, picks = _base_docs()
    visual["animations"][0]["scene"] = "Original scene"
    visual["animations"][0]["beats"] = ["Beat A", "Beat B"]
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)

    def fast_mp4(spec, dur, out_path, **kwargs):
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    up1 = job.render_planned_animations(tmp_path, visual, timing, "main", writer, renderer=fast_mp4)
    p1 = picks_doc.load_or_new(tmp_path)["assets"][up1["animations"][0]["picture"]]

    visual2 = json.loads(json.dumps(visual))
    visual2["animations"][0]["beats"] = ["Beat A", "Beat CHANGED"]
    up2 = job.render_planned_animations(tmp_path, visual2, timing, "main", writer, renderer=fast_mp4)
    p2 = picks_doc.load_or_new(tmp_path)["assets"][up2["animations"][0]["picture"]]

    assert p1["credit"]["source"] == "animation" and p2["credit"]["source"] == "animation"
    assert p1["file"] != p2["file"], "editing animation beats must produce a new cache clip identity"


def test_extract_image_paths_cross_platform_and_dedupe():
    from bti.visual.animations import story_plates as sp

    raw = "\n".join([
        r"Saved bg plate at C:\Users\My User\Plates (v1)\bg.png.",
        r'Duplicate: "C:\Users\My User\Plates (v1)\bg.png"',
        "Forward slash: `C:/Users/My User/out/sheet, final (2).png`",
        "URI: [bg](file:///C:/Users/My%20User/uri%20dir/bg%20plate.png)",
        "Unix URI: file:///tmp/My%20Folder/unix_plate.webp",
        "Plain Unix: '/tmp/my dir/extra (1).jpg'; ignored https://example.com/not_local.png",
        "Two unquoted: /tmp/a/one.png and /tmp/b/two.png",
    ])
    paths = [str(p) for p in sp.extract_image_paths(raw)]
    assert r"C:\Users\My User\Plates (v1)\bg.png" in paths
    assert "C:/Users/My User/out/sheet, final (2).png" in paths
    assert "C:/Users/My User/uri dir/bg plate.png" in paths
    assert "/tmp/My Folder/unix_plate.webp" in paths
    assert "/tmp/my dir/extra (1).jpg" in paths
    assert "/tmp/a/one.png" in paths
    assert "/tmp/b/two.png" in paths
    assert all("example.com" not in p for p in paths)
    assert len(paths) == 7  # duplicate Windows path removed


def test_collect_role_files_scans_nested_subfolders_and_guards_oserror(tmp_path: Path):
    from bti.visual.animations import story_plates as sp

    plates_dir = tmp_path / "plates"
    nested = plates_dir / "sub" / "deep"
    nested.mkdir(parents=True)
    bg_file = nested / "bg_001.png"
    bg_file.write_bytes(b"a" * 2048)

    work_nested = tmp_path / "out" / "nested"
    work_nested.mkdir(parents=True)
    sheet_file = work_nested / "sheet_002.png"
    sheet_file.write_bytes(b"b" * 2048)

    found = sp._collect_role_files(
        plates_dir,
        tmp_path,
        f"Saved at {bg_file.as_uri()}",
        ["bg", "sheet"],
    )
    assert found["bg"].resolve() == bg_file.resolve()
    assert found["sheet"].resolve() == sheet_file.resolve()


def test_run_agy_image_prompt_uses_stream_json_utf8_and_decodes_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        ndjson = json.dumps({
            "event": "result",
            "result": {"status": "SUCCESS", "response": r"Saved at C:\Users\My User\bg.png"},
        })
        return type("P", (), {"returncode": 0, "stdout": ndjson + "\n", "stderr": ""})()

    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    rc, out, err = sp.run_agy_image_prompt("Line 1\nLine 2 — Tiếng Việt", tmp_path, timeout_s=180)
    assert rc == 0
    assert err == ""
    assert out == r"Saved at C:\Users\My User\bg.png"

    cmd = captured["cmd"]
    assert "-p" not in cmd
    assert "--input-format" in cmd and "stream-json" in cmd
    assert "--output-format" in cmd
    assert cmd[cmd.index("--print-timeout") + 1] == "150s"

    kw = captured["kwargs"]
    assert kw["encoding"] == "utf-8"
    assert kw["errors"] == "replace"
    assert "env" in kw and isinstance(kw["env"], dict)
    payload = json.loads(kw["input"])
    assert payload["event"] == "user"
    assert "Tiếng Việt" in payload["message"]["content"]
    assert kw["input"].isascii()


def test_bti_no_real_models_and_none_plates_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.visual.animations import (
        common as anim_common,
        story_plates as sp,
        story_sequence as ss,
    )

    def fail_if_called(*_a, **_kw):
        raise AssertionError("generate_act_plates / agy must not be called when BTI_NO_REAL_MODELS=1")

    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    monkeypatch.setattr(ss, "generate_act_plates", fail_if_called)
    monkeypatch.setattr(sp, "run_agy_image_prompt", fail_if_called)
    assert sp.logger is anim_common.logger

    # BTI_NO_REAL_MODELS=1 overrides use_real_models=True and plates=[None] is handled cleanly
    for style in schema.NARRATIVE_STYLES:
        ctx = animate.AnimationContext(
            spec={"id": f"guard_{style}", "style": style, "title": "Guard", "beats": ["A", "B", "C"]},
            duration_s=1.0,
            out_path=tmp_path / f"{style}.mp4",
            project_dir=tmp_path,
            use_real_models=True,
            plates=[None],
        )
        treatment = ss.StyleTreatment(
            style=style,
            style_direction="Test",
            rail_dark=True,
            border_mode="theatre_proscenium",
            reveal_mode="curtain_stage",
            camera_moves=((1.0, 1.03, 0.0, 0.0), (1.0, 1.03, 0.0, 0.0), (1.0, 1.03, 0.0, 0.0)),
        )
        plates = ss._load_plates(ctx, treatment)
        assert len(plates) == 3 and all(p.ndim == 3 for p in plates)


def test_generate_act_plates_rejects_duplicates_and_caches_valid_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")

    spec = {
        "id": "a1",
        "style": "illuminated_theatre",
        "title": "Eligius and King Dagobert",
        "subtitle": "Goldsmith Legend",
        "scene": "A royal workshop in warm lantern light.",
        "beats": ["Gold for one throne", "Two finished thrones", "King appoints Eligius"],
    }

    # 1. Duplicate plate 1 saved as act_2 / act_3 MUST be rejected strictly
    def fake_duplicate_agy(_prompt, work_dir: Path, timeout_s: int = 0):
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        img = np.zeros((420, 720, 3), dtype=np.uint8)
        cv2.circle(img, (360, 210), 110, (190, 140, 80), -1)
        cv2.rectangle(img, (80, 60), (220, 340), (60, 90, 120), -1)
        paths = []
        for role in ("act_1", "act_2", "act_3"):
            p = pdir / f"{role}.jpg"
            cv2.imwrite(str(p), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
            paths.append(str(p))
        return 0, "\n".join(paths), ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_duplicate_agy)
    with tempfile.TemporaryDirectory() as td:
        assert sp.generate_act_plates(spec, "illuminated_theatre", "Medium", Path(td)) is None

    # 2. Missing act_3 MUST NOT be guessed or filled from act_1
    def fake_missing_agy(_prompt, work_dir: Path, timeout_s: int = 0):
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        for idx, col in enumerate(((180, 80, 60), (60, 140, 180)), 1):
            img = np.full((420, 720, 3), col, dtype=np.uint8)
            cv2.circle(img, (200 * idx, 210), 90, (230, 210, 170), -1)
            cv2.imwrite(str(pdir / f"act_{idx}.jpg"), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        return 0, "done", ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_missing_agy)
    with tempfile.TemporaryDirectory() as td:
        assert sp.generate_act_plates(spec, "illuminated_theatre", "Medium", Path(td)) is None

    # 3. Valid distinct 3 plates load before tempdir cleanup, write cache, and next call hits cache without agy
    calls = {"n": 0}
    def fake_valid_agy(prompt, work_dir: Path, timeout_s: int = 0):
        calls["n"] += 1
        assert "CONTEXT: Goldsmith Legend" in prompt
        assert "lower 18%" in prompt
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        cols = ((175, 82, 58), (58, 132, 165), (92, 148, 76))
        out_paths = []
        for idx, col in enumerate(cols, 1):
            img = np.full((420, 720, 3), col, dtype=np.uint8)
            cv2.circle(img, (150 + idx * 140, 210), 95, (235, 220, 185), -1)
            cv2.rectangle(img, (40, 40), (140, 360), (35, 28, 22), -1)
            p = pdir / f"act_{idx}.jpg"
            cv2.imwrite(str(p), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
            out_paths.append(str(p))
        return 0, "\n".join(out_paths), ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_valid_agy)
    cache_dir = sp.act_plates_cache_dir(tmp_path, spec, "illuminated_theatre")
    with tempfile.TemporaryDirectory() as td:
        res1 = sp.generate_act_plates(spec, "illuminated_theatre", "Medium", Path(td), cache_dir=cache_dir)
    assert res1 is not None and len(res1) == 3 and calls["n"] == 1
    assert all((cache_dir / f"act_{i}.jpg").is_file() for i in (1, 2, 3))

    # Second call hits cache — agy must NOT be called again
    monkeypatch.setattr(sp, "run_agy_image_prompt", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should hit cache")))
    with tempfile.TemporaryDirectory() as td:
        res2 = sp.generate_act_plates(spec, "illuminated_theatre", "Medium", Path(td), cache_dir=cache_dir)
    assert res2 is not None and len(res2) == 3


def test_animation_cues_schema_and_validation():
    visual, timing, picks = _base_docs()
    m1 = visual["moments"][1]
    m2 = visual["moments"][2]
    first_w0, last_w1 = m1["w0"], m2["w1"]
    anim = visual["animations"][0]
    anim["style"] = "illuminated_theatre"
    anim["beats"] = ["One throne ordered", "Two thrones made", "Eligius appointed"]
    anim["cues"] = [
        {"word": first_w0, "label": "Gold for ONE throne"},
        {"word": first_w0 + 2, "label": "Eligius made TWO"},
        {"word": m2["w0"] + 1, "label": "Master of the Mint"},
    ]
    assert validate.validate(visual, timing, picks) == [] or all(
        i.get("code") not in ("animation_cues_invalid", "animation_beats_invalid", "animation_missing_cues")
        for i in validate.validate(visual, timing, picks)
    )

    # Wrong start word
    bad_start = json.loads(json.dumps(visual))
    bad_start["animations"][0]["cues"][0]["word"] = first_w0 + 1
    issues = validate.validate(bad_start, timing, picks)
    assert any(i.get("code") == "animation_cues_invalid" for i in issues)

    # Non-increasing cue words
    bad_order = json.loads(json.dumps(visual))
    bad_order["animations"][0]["cues"][2]["word"] = bad_order["animations"][0]["cues"][1]["word"]
    issues = validate.validate(bad_order, timing, picks)
    assert any(i.get("code") == "animation_cues_invalid" for i in issues)

    # Out-of-range cue word
    bad_range = json.loads(json.dumps(visual))
    bad_range["animations"][0]["cues"][2]["word"] = last_w1
    issues = validate.validate(bad_range, timing, picks)
    assert any(i.get("code") == "animation_cues_invalid" for i in issues)

    # Narrative style with != 3 beats -> error
    bad_beats = json.loads(json.dumps(visual))
    bad_beats["animations"][0]["beats"] = ["Only one", "And two"]
    issues = validate.validate(bad_beats, timing, picks)
    assert any(i.get("code") == "animation_beats_invalid" for i in issues)

    # Open narrative style missing cues -> warning (not error)
    no_cues = json.loads(json.dumps(visual))
    del no_cues["animations"][0]["cues"]
    issues = validate.validate(no_cues, timing, picks)
    warn = [i for i in issues if i.get("code") == "animation_missing_cues"]
    assert warn and all(i.get("level") == "warning" for i in warn)

    # Long cue label -> warning
    long_cue = json.loads(json.dumps(visual))
    long_cue["animations"][0]["cues"][0]["label"] = "A" * 70
    issues = validate.validate(long_cue, timing, picks)
    assert any(i.get("code") == "animation_cue_too_long" and i.get("level") == "warning" for i in issues)


def test_job_animation_timeline_and_cues_cache_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    _make_sample_image(media / "main.png", (120, 88, 60), seed=9)
    visual, timing, picks = _base_docs()
    m1, m2 = visual["moments"][1], visual["moments"][2]
    start_s = timing["words"][m1["w0"]]["s"]
    c1_w = m1["w0"] + 2
    c2_w = m2["w0"] + 1

    # Fallback thirds when cues omitted
    tl_default = job.animation_timeline(visual, timing, "anim1")
    assert tl_default is not None
    assert tl_default.content_s == pytest.approx(14.0, abs=0.05)
    assert tl_default.act_starts_s == pytest.approx((0.0, 14.0 / 3.0, 28.0 / 3.0), abs=0.05)
    assert job.animation_duration(visual, timing, "anim1") == pytest.approx(tl_default.content_s + job.ANIMATION_DURATION_CUSHION_S, abs=0.01)

    # Exact word-synced act starts with cues
    visual["animations"][0]["cues"] = [
        {"word": m1["w0"], "label": "Setup"},
        {"word": c1_w, "label": "Turn"},
        {"word": c2_w, "label": "Payoff"},
    ]
    tl_cued = job.animation_timeline(visual, timing, "anim1")
    assert tl_cued is not None
    assert tl_cued.act_starts_s[0] == 0.0
    assert tl_cued.act_starts_s[1] == pytest.approx(timing["words"][c1_w]["s"] - start_s, abs=0.01)
    assert tl_cued.act_starts_s[2] == pytest.approx(timing["words"][c2_w]["s"] - start_s, abs=0.01)

    # Cache signature changes when cues change + renderer receiving timeline gets AnimationTimeline
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)
    seen_timelines = []

    def fast_mp4_tl(spec, dur, out_path, timeline=None, **kwargs):
        seen_timelines.append(timeline)
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    up1 = job.render_planned_animations(tmp_path, visual, timing, "main", writer, renderer=fast_mp4_tl)
    p1 = picks_doc.load_or_new(tmp_path)["assets"][up1["animations"][0]["picture"]]
    assert seen_timelines[0] == tl_cued

    visual2 = json.loads(json.dumps(visual))
    visual2["animations"][0]["cues"][1]["label"] = "Turn CHANGED"
    up2 = job.render_planned_animations(tmp_path, visual2, timing, "main", writer, renderer=fast_mp4_tl)
    p2 = picks_doc.load_or_new(tmp_path)["assets"][up2["animations"][0]["picture"]]
    assert p1["file"] != p2["file"], "editing animation cues must produce a new cache clip identity"

    # Legacy renderer signature without timeline parameter still works without TypeError
    def legacy_mp4(spec, dur, out_path, project_dir=None, main_image=None, pool_images=None, main_heads=None, use_real_models=False):
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    up3 = job.render_planned_animations(tmp_path, visual, timing, "main", writer, renderer=legacy_mp4)
    assert up3["animations"][0]["status"] == "ready"


def test_story_sequence_renders_high_contrast_caption_rail_with_plates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.visual.animations import common as anim_common, story_sequence as ss

    plates = []
    for idx, col in enumerate(((165, 92, 62), (62, 128, 165), (96, 148, 80)), 1):
        img = np.full((540, 960, 3), col, dtype=np.uint8)
        cv2.circle(img, (200 + idx * 180, 240), 110, (238, 224, 192), -1)
        p = tmp_path / f"act_{idx}.jpg"
        cv2.imwrite(str(p), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        plates.append(p)

    captured: list[tuple[float, np.ndarray]] = []
    def fake_write(out_path, duration_s, frame_fn):
        for fi, t in enumerate((0.5, 2.5, 5.2, 6.2)):
            captured.append((t, frame_fn(t, t / duration_s, fi)))
        return Path(out_path)

    monkeypatch.setattr(anim_common, "_write_frames", fake_write)
    tl = anim_common.AnimationTimeline(content_s=6.0, act_starts_s=(0.0, 2.0, 4.0))
    spec = {
        "id": "seq_test",
        "style": "illuminated_theatre",
        "title": "Eligius and King Dagobert",
        "subtitle": "Goldsmith Legend",
        "beats": ["Gold for one throne", "Two finished thrones", "Appointed minister"],
        "cues": [
            {"word": 0, "label": "Gold for ONE throne"},
            {"word": 5, "label": "Eligius made TWO"},
            {"word": 10, "label": "Master of the Mint"},
        ],
    }
    animate.render_animation(
        spec, 6.6, tmp_path / "seq.mp4",
        project_dir=tmp_path, plates=plates, timeline=tl, use_real_models=False,
    )
    assert len(captured) == 4
    # Solid dark obsidian rail (#1D1611) along bottom strip y=904..1080 with crisp ivory text pixels
    rail_sample = captured[0][1][ss.RAIL_Y + 40:ss.RAIL_Y + 150, 96:1000]
    assert np.median(rail_sample[:, :, 0]) < 45  # dark obsidian background
    assert np.max(rail_sample[:, :, 0]) > 200     # bright ivory caption text (high contrast)
    # Cushion frame (t=6.2 > content_s=6.0) holds the settled Act III final frame identically
    assert captured[3][1].shape == (1080, 1920, 3)


@pytest.mark.parametrize("rail_dark", [True, False])
def test_caption_rails_have_no_right_hand_roman_numeral_pips(rail_dark: bool):
    from bti.visual.animations import story_sequence as ss

    treatment = ss.StyleTreatment(
        style="test_rail",
        style_direction="Test",
        rail_dark=rail_dark,
        border_mode="theatre_proscenium",
        reveal_mode="curtain_stage",
        camera_moves=(
            (1.0, 1.0, 0.0, 0.0),
            (1.0, 1.0, 0.0, 0.0),
            (1.0, 1.0, 0.0, 0.0),
        ),
    )
    spec = {
        "title": "Short Title",
        "subtitle": "Brief Note",
    }
    cues = ("First short beat", "Second short beat", "Third short beat")
    rails = ss._build_caption_rails(spec, treatment, cues)
    assert len(rails) == 3

    expected_bg = np.array(ss.RAIL_DARK_BG if rail_dark else ss.RAIL_LIGHT_BG, dtype=np.float32)
    x0, x1 = ss.W - 96 - 200, ss.W - 96
    for idx, rail in enumerate(rails):
        assert rail.shape == (ss.RAIL_H, ss.W, 3)
        right_margin = rail[40:140, x0:x1]
        assert np.array_equal(right_margin, np.broadcast_to(expected_bg, right_margin.shape)), (
            f"rail {idx} (rail_dark={rail_dark}) drew unexpected pixels in right margin"
        )


def test_etching_cutout_outlier_island_filter_and_maritime_detection():
    from bti.visual.animations import etching_cutout as ec

    rgba = np.zeros((400, 600, 4), dtype=np.float32)
    # Small floating outlier island near the top (area << 1.5%)
    rgba[20:45, 50:80, :3] = 1.0
    rgba[20:45, 50:80, 3] = 1.0
    # Substantial foreground band touching the lower half
    rgba[260:390, 80:520, :3] = 0.4
    rgba[260:390, 80:520, 3] = 1.0

    filtered = ec._filter_fg_islands(rgba, min_area_frac=0.015, lower_half_frac=0.45)
    assert filtered is not None
    assert float(filtered[30, 65, 3]) == 0.0
    assert float(filtered[320, 300, 3]) == 1.0

    # Only outlier islands -> returns None cleanly so renderer omits fg
    only_outliers = np.zeros((400, 600, 4), dtype=np.float32)
    only_outliers[20:45, 50:80, :3] = 1.0
    only_outliers[20:45, 50:80, 3] = 1.0
    assert ec._filter_fg_islands(only_outliers, min_area_frac=0.015, lower_half_frac=0.45) is None

    # Maritime keyword detection
    assert ec._is_maritime_spec({"scene": "The Raft of the Medusa adrift in a storm."}) is True
    assert ec._is_maritime_spec({"scene": "An interior Flemish banquet hall with oak tables."}) is False


def test_render_planned_animations_only_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    _make_sample_image(media / "main.png", (120, 88, 60), seed=5)
    visual, timing, picks = _base_docs()
    visual["animations"].append({
        "id": "anim2",
        "style": "ink_to_oil",
        "title": "Second Study",
        "status": "open",
        "picture": None,
    })
    visual["moments"][2]["show"] = {"animation": "anim2", "else": {"whole": True}}
    picks_doc.save(tmp_path, picks)
    writer = picks_write.Writer(tmp_path, "agent:test", redo=True)

    rendered = []

    def fake_renderer(spec, dur, out_path, **kwargs):
        rendered.append(spec["id"])
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0xF3EBD9:s=320x180:r=30:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_path),
        ], check=True)
        return out_path

    updated = job.render_planned_animations(
        tmp_path, visual, timing, "main", writer,
        renderer=fake_renderer, only_ids={"anim2"},
    )
    assert rendered == ["anim2"]
    anims = {a["id"]: a for a in updated["animations"]}
    assert anims["anim1"]["status"] == "open"
    assert anims["anim1"]["picture"] is None
    assert anims["anim2"]["status"] == "ready"
    assert anims["anim2"]["picture"]


def test_generate_act_plates_partial_cache_and_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")

    spec = {
        "id": "a_resume",
        "style": "woodcut_epic",
        "title": "Treaty of Bruges",
        "subtitle": "Archival Account",
        "scene": "A wood-paneled council room lit by tall windows.",
        "beats": ["Envoys arrive", "Seal is struck", "Scroll leaves by courier"],
    }
    cache_dir = sp.act_plates_cache_dir(tmp_path, spec, "woodcut_epic")

    def make_plate(path: Path, color: tuple[int, int, int], cx: int) -> None:
        img = np.full((420, 720, 3), color, dtype=np.uint8)
        cv2.circle(img, (cx, 210), 95, (235, 220, 185), -1)
        cv2.rectangle(img, (40, 40), (140, 360), (35, 28, 22), -1)
        cv2.imwrite(str(path), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))

    # First call produces only act_1 and act_2 (missing act_3) -> returns None and persists act_1/act_2
    seen_calls: list[tuple[str, int]] = []

    def fake_partial_agy(prompt: str, work_dir: Path, timeout_s: int = 0):
        seen_calls.append((prompt, timeout_s))
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        make_plate(pdir / "act_1.jpg", (175, 82, 58), 240)
        make_plate(pdir / "act_2.jpg", (58, 132, 165), 420)
        return 0, f"{pdir / 'act_1.jpg'}\n{pdir / 'act_2.jpg'}", ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_partial_agy)
    with tempfile.TemporaryDirectory() as td:
        res1 = sp.generate_act_plates(spec, "woodcut_epic", "Woodcut", Path(td), cache_dir=cache_dir)
    assert res1 is None
    assert len(seen_calls) == 1
    assert seen_calls[0][1] == 780
    assert (cache_dir / "act_1.jpg").is_file()
    assert (cache_dir / "act_2.jpg").is_file()
    assert not (cache_dir / "act_3.jpg").exists()

    # Second call restores act_1/act_2 as references, asks only for act_3, and completes the 3-plate set
    def fake_resume_agy(prompt: str, work_dir: Path, timeout_s: int = 0):
        seen_calls.append((prompt, timeout_s))
        pdir = work_dir / "plates"
        assert (pdir / "act_1.jpg").is_file()
        assert (pdir / "act_2.jpg").is_file()
        assert "act_1.jpg" in prompt and "act_2.jpg" in prompt
        assert "Existing reference plate(s)" in prompt
        assert "ONLY the missing file(s)" in prompt
        assert "act_3.jpg — Scroll leaves by courier" in prompt
        assert "act_1.jpg — Envoys arrive" not in prompt
        assert "act_2.jpg — Seal is struck" not in prompt
        make_plate(pdir / "act_3.jpg", (92, 148, 76), 540)
        return 0, str(pdir / "act_3.jpg"), ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_resume_agy)
    with tempfile.TemporaryDirectory() as td:
        res2 = sp.generate_act_plates(spec, "woodcut_epic", "Woodcut", Path(td), cache_dir=cache_dir)
    assert res2 is not None and len(res2) == 3
    assert len(seen_calls) == 2
    assert all((cache_dir / f"act_{i}.jpg").is_file() for i in (1, 2, 3))


def test_validate_act_plates_localized_change_and_duplicate_rejection(tmp_path: Path):
    from bti.visual.animations import story_plates as sp

    # Build a clockwork_explainer-style base diagram: ivory paper + walnut border + snowy slope
    h, w = 420, 720
    base = np.full((h, w, 3), (242, 234, 216), dtype=np.uint8)
    cv2.rectangle(base, (18, 18), (w - 19, h - 19), (74, 52, 36), 10)
    slope = np.array([[28, 300], [340, 225], [692, 285], [692, 392], [28, 392]], dtype=np.int32)
    cv2.fillPoly(base, [slope], (228, 226, 220))
    cv2.polylines(base, [slope], False, (125, 114, 102), 2)

    # act_1: distinct opening plate with dark diagram overlay
    act1 = base.copy()
    cv2.rectangle(act1, (90, 70), (630, 250), (64, 56, 48), -1)

    # act_2: empty snow slope
    act2 = base.copy()

    # act_3: ~94% identical background + localized subject covering ~6% of pixels
    # with moderate sepia contrast so whole-frame mean_diff < 3.0 while localized change is clear
    act3 = base.copy()
    cv2.rectangle(act3, (300, 175), (470, 285), (202, 194, 178), -1)  # ~18,700 / 302,400 = 6.2%

    p1 = tmp_path / "act_1.png"
    p2 = tmp_path / "act_2.png"
    p3 = tmp_path / "act_3.png"
    for p, arr in ((p1, act1), (p2, act2), (p3, act3)):
        cv2.imwrite(str(p), cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))

    t2 = cv2.resize(act2, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
    t3 = cv2.resize(act3, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
    mean_diff, local_frac, p95 = sp._plate_pair_metrics(t2, t3)
    assert mean_diff < sp.ACT_MIN_PAIR_DIFF, f"expected mean_diff < 3.0, got {mean_diff:.2f}"
    assert local_frac >= sp.ACT_MIN_LOCAL_CHANGED_FRAC
    assert p95 >= sp.ACT_MIN_LOCAL_P95

    # Localized subject change MUST PASS default validation
    res = sp.validate_act_plates({"act_1": p1, "act_2": p2, "act_3": p3})
    assert res is not None and len(res) == 3

    # Explicit strict min_pair_diff override MUST STILL REJECT
    assert sp.validate_act_plates({"act_1": p1, "act_2": p2, "act_3": p3}, min_pair_diff=10.0) is None

    # Identical duplicate MUST FAIL
    p3_dup = tmp_path / "act_3_dup.png"
    cv2.imwrite(str(p3_dup), cv2.cvtColor(act2, cv2.COLOR_RGB2BGR))
    assert sp.validate_act_plates({"act_1": p1, "act_2": p2, "act_3": p3_dup}) is None

    # JPEG-recompressed copy MUST FAIL
    p3_jpg = tmp_path / "act_3_recomp.jpg"
    cv2.imwrite(str(p3_jpg), cv2.cvtColor(act2, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 75])
    assert sp.validate_act_plates({"act_1": p1, "act_2": p2, "act_3": p3_jpg}) is None

    # Slight uniform brightness + noise jitter (±2..3) MUST FAIL
    rng = np.random.default_rng(42)
    jitter = np.clip(act2.astype(np.float32) + 2.0 + rng.uniform(-2.0, 2.0, act2.shape), 0, 255).astype(np.uint8)
    p3_jit = tmp_path / "act_3_jitter.png"
    cv2.imwrite(str(p3_jit), cv2.cvtColor(jitter, cv2.COLOR_RGB2BGR))
    assert sp.validate_act_plates({"act_1": p1, "act_2": p2, "act_3": p3_jit}) is None


def test_generate_act_plates_targeted_retry_on_duplicate_act3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")

    spec = {
        "id": "a_retry_ok",
        "style": "clockwork_explainer",
        "title": "Beneath the Winter Paint",
        "subtitle": "Technical Layer Study",
        "scene": "An archival conservation diagram on warm ivory paper.",
        "beats": ["Chalk underdrawing", "Empty snow slope", "Foreground hunter added"],
    }
    cache_dir = sp.act_plates_cache_dir(tmp_path, spec, "clockwork_explainer")

    def make_plate(path: Path, color: tuple[int, int, int], cx: int) -> None:
        img = np.full((420, 720, 3), color, dtype=np.uint8)
        cv2.circle(img, (cx, 210), 95, (235, 220, 185), -1)
        cv2.rectangle(img, (40, 40), (140, 360), (35, 28, 22), -1)
        cv2.imwrite(str(path), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))

    prompts_seen: list[str] = []

    def fake_agy(prompt: str, work_dir: Path, timeout_s: int = 0):
        prompts_seen.append(prompt)
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        if len(prompts_seen) == 1:
            make_plate(pdir / "act_1.jpg", (175, 82, 58), 220)
            make_plate(pdir / "act_2.jpg", (58, 132, 165), 400)
            # Duplicate act_2 as act_3 on attempt 1
            make_plate(pdir / "act_3.jpg", (58, 132, 165), 400)
            return 0, "\n".join(str(pdir / f"act_{i}.jpg") for i in (1, 2, 3)), ""
        # Attempt 2: act_1 and act_2 kept as references, old act_3 removed, prompt asks ONLY for act_3
        assert (pdir / "act_1.jpg").is_file()
        assert (pdir / "act_2.jpg").is_file()
        assert not (pdir / "act_3.jpg").exists()
        assert "RETRY REQUIREMENT" in prompt
        assert "act_3.jpg — Foreground hunter added" in prompt
        assert "act_1.jpg — Chalk underdrawing" not in prompt
        assert "act_2.jpg — Empty snow slope" not in prompt
        make_plate(pdir / "act_3.jpg", (92, 148, 76), 540)
        return 0, str(pdir / "act_3.jpg"), ""

    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_agy)
    with tempfile.TemporaryDirectory() as td:
        res = sp.generate_act_plates(spec, "clockwork_explainer", "Archival diagram", Path(td), cache_dir=cache_dir)
    assert res is not None and len(res) == 3
    assert len(prompts_seen) == 2
    assert all((cache_dir / f"act_{i}.jpg").is_file() for i in (1, 2, 3))


def test_generate_act_plates_returns_none_and_logs_reason_when_retry_still_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from bti.draft.providers import agy as agy_mod
    from bti.visual.animations import story_plates as sp

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/agy")

    spec = {
        "id": "a_retry_fail",
        "style": "clockwork_explainer",
        "title": "Beneath the Winter Paint",
        "subtitle": "Technical Layer Study",
        "scene": "An archival conservation diagram.",
        "beats": ["Beat 1", "Beat 2", "Beat 3"],
    }

    def make_plate(path: Path, color: tuple[int, int, int], cx: int) -> None:
        img = np.full((420, 720, 3), color, dtype=np.uint8)
        cv2.circle(img, (cx, 210), 95, (235, 220, 185), -1)
        cv2.rectangle(img, (40, 40), (140, 360), (35, 28, 22), -1)
        cv2.imwrite(str(path), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))

    calls = {"n": 0}

    def fake_always_dup_act3(_prompt: str, work_dir: Path, timeout_s: int = 0):
        calls["n"] += 1
        pdir = work_dir / "plates"
        pdir.mkdir(parents=True, exist_ok=True)
        if calls["n"] == 1:
            make_plate(pdir / "act_1.jpg", (175, 82, 58), 220)
            make_plate(pdir / "act_2.jpg", (58, 132, 165), 400)
        make_plate(pdir / "act_3.jpg", (58, 132, 165), 400)
        return 0, str(pdir / "act_3.jpg"), ""

    warnings: list[str] = []
    monkeypatch.setattr(sp.logger, "warning", lambda msg, *args: warnings.append(msg % args if args else str(msg)))
    monkeypatch.setattr(sp, "run_agy_image_prompt", fake_always_dup_act3)

    with tempfile.TemporaryDirectory() as td:
        res = sp.generate_act_plates(spec, "clockwork_explainer", "Archival diagram", Path(td))
    assert res is None
    assert calls["n"] == 2
    assert any("act_2 vs act_3" in w and "mean_diff=" in w for w in warnings), warnings


