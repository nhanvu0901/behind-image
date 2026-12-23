"""Comprehensive tests for Pillar 4: 6-Style Artistic Animation Pipeline."""
from __future__ import annotations

import json
import shutil
import subprocess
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

    # Invalid signature (>2 items or unknown style)
    bad_sig = json.loads(json.dumps(visual))
    bad_sig["visual_signature"] = ["gallery_wall", "ink_to_oil", "archival_print"]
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

    # Max 2 animations per video
    too_many = json.loads(json.dumps(visual))
    too_many["animations"] = [
        {"id": f"a{i}", "style": "gallery_wall", "title": f"T{i}", "status": "open", "picture": None}
        for i in range(3)
    ]
    assert list(schema.VALIDATOR.iter_errors(too_many))

    # Hints updated four -> six
    assert "six" in HINTS["clips_too_few"]["fix"].lower() or "2 to 6" in HINTS["clips_too_few"]["fix"]
    assert "six" in HINTS["clips_too_many"]["fix"].lower()


def test_clamp_duration_and_clean_folio_labels():
    assert animate.clamp_duration(1.2) == 6.0
    assert animate.clamp_duration(15.5) == 15.5
    assert animate.clamp_duration(99.0) == 35.0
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


@pytest.mark.parametrize("style", animate.SUPPORTED_STYLES)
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
    finally:
        cap.release()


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
        assert dur == pytest.approx(14.0, abs=0.05)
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

