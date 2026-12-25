"""Comprehensive Adversarial Stress Test Suite across all 5 visual redesign features:
  1. Title Card (ID-BRAND-04 Gallery Paper Plate & ID-MARK-01 separation)
  2. Upgraded Cartographic Map (MAP-01 geometry, coordinates, via, timing, sea routes, compass)
  3. 2-Tier Visual Reviewer (tier1.py & review.py shots.json round-trip)
  4. Search & Clip Discovery (compact_clip_query, _preview_windows, run_web budget, _normalize_wider, CLIPS_PER_VIDEO)
  5. 6-Style Artistic Animation Pipeline (all 5 renderers, FOOT-01 playback, continuous source_in_s, error fallback)
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from bti.compose import compose
from bti.engine import geo, registry as R
from bti.engine.api import open_project
from bti.engine.base import Ctx
from bti.engine.limits import CANVAS_H as H, CANVAS_W as W
from bti.engine.techniques import footage as FOOT, identity as ID, maps as MAPS
from bti.identity.end_screen import SHOT_ID as END_SCREEN_ID
from bti.picks.auto import clips as auto_clips, search as auto_search
from bti.visual import animate, job, projection, review, schema, tier1, validate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "picks"))
from auto_helpers import make_auto_project  # noqa: E402

CAM_FULL = [
    {"at": {"rel": 0.0}, "cx": 960, "cy": 540, "zoom": 1.0, "ease": "linear"},
    {"at": {"rel": 1.0}, "cx": 960, "cy": 540, "zoom": 1.0, "ease": "linear"},
]


def shot(i, start, tech, extra=None, overlays=None, transition=None, camera=CAM_FULL):
    return {
        "id": f"s{i}", "start": {"t": start}, "technique": tech, "intent": "structure",
        "slots": {"image": {"asset": "G"}},
        "params": dict({"camera": camera}, **(extra or {})),
        "transition_in": transition, "overlays": overlays or [],
        "locked": False, "source": "agent", "note": "",
    }


def make_lab(root, shots, level=128, name="lab", end=40.0, image=None):
    d = Path(root) / name
    (d / "media").mkdir(parents=True, exist_ok=True)
    img = image if image is not None else np.full((H, W, 3), level, np.uint8)
    cv2.imwrite(str(d / "media" / "g.png"), img)
    asset = {
        "file": "media/g.png", "kind": "image", "title": "Grey Field", "artist": "Nobody",
        "year": "1999", "width": img.shape[1], "height": img.shape[0],
        "credit": {"source": "test", "source_url": "", "author": "x", "licence": "PD", "licence_url": ""},
    }
    words = [{"w": f"w{i}", "s": i * 0.5, "e": (i + 1) * 0.5} for i in range(120)]
    (d / "timing.json").write_text(json.dumps({"duration": 60.0, "words": words, "beats": [], "chapters": []}), encoding="utf-8")
    sb = {
        "schema": "bti.storyboard/1", "project": name, "title": name, "style": "gae",
        "canvas": {"w": W, "h": H, "fps": 30}, "timing": "timing.json", "audio": None,
        "assets": {"G": asset}, "shots": shots, "end": {"t": end, "fade_s": 0},
        "approvals": {"storyboard": None},
    }
    (d / "storyboard.json").write_text(json.dumps(sb, indent=1), encoding="utf-8")
    p = open_project(d)
    assert [i for i in p.validate() if i["level"] == "error"] == [], p.validate()
    return p


def renderer(p, t, overlay=None):
    c = p._scene().shot_at(t)
    return c.base if overlay is None else dict(c.overlays)[overlay]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_rgb_image(path: Path, arr: np.ndarray, *, mode: str = "RGB") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, mode=mode).save(path)
    return path


def _make_textured_painting(w: int = 800, h: int = 600, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    pat = (
        120.0
        + 40.0 * np.sin(xx / 28.0 + 0.3 * np.cos(yy / 21.0))
        + 30.0 * np.cos(yy / 19.0 - 0.25 * np.sin(xx / 31.0))
        + rng.normal(0.0, 6.0, (h, w))
    )
    rgb = np.stack([pat * 1.05, pat * 0.94, pat * 0.80], axis=-1)
    cv2.circle(rgb, (w // 2, h // 2), min(w, h) // 5, (195, 165, 118), -1)
    return np.clip(rgb, 10, 245).astype(np.uint8)


def _assert_valid_rgb_frame(frame: np.ndarray, *, w: int = W, h: int = H) -> None:
    assert frame is not None
    assert frame.shape == (h, w, 3), f"unexpected shape {frame.shape}"
    assert np.isfinite(frame).all(), "frame contains NaN or Inf"


def _make_map_ctx(tmp_path: Path) -> Ctx:
    bundle = R.load_bundle()
    return Ctx(tmp_path, {"assets": {}}, {"words": []}, bundle)


def _build_map_renderer(tmp_path: Path, places: list[dict], route: list[dict] | None = None, *,
                        dur: float = 8.0, extra_params: dict | None = None) -> MAPS.AtlasMap:
    ctx = _make_map_ctx(tmp_path)
    defaults = ctx.bundle.param_defaults("MAP-01")
    params = dict(defaults)
    params.update(
        places=places,
        route=route or [],
        push_s=min(4.0, dur * 0.6),
        region_iso=[],
        region_label="",
        sea_names=False,
    )
    if extra_params:
        params.update(extra_params)
    s = {"id": "m_stress", "start": {"t": 0.0}, "_t0": 0.0, "_t1": dur, "technique": "MAP-01", "slots": {}, "params": params}
    return MAPS.AtlasMap("MAP-01", s, ctx)


def _base_visual_docs(n_sentences: int = 4, seg_dur: float = 7.0):
    words, beats, chapters, moments = [], [], [], []
    chapters = [
        {"id": "c0", "name": "OPEN", "role": "cold_open"},
        {"id": "c1", "name": "MID", "role": "step"},
        {"id": "c2", "name": "CLOSE", "role": "closing"},
    ]
    for i in range(n_sentences):
        start = i * seg_dur
        end = (i + 1) * seg_dur
        cid = "c0" if i == 0 else ("c2" if i == n_sentences - 1 else "c1")
        toks = f"Sentence {i} discusses history and composition clearly.".split()
        w0 = len(words)
        dt = (end - start) / len(toks)
        words.extend({"w": t, "s": start + j * dt, "e": start + (j + 1) * dt} for j, t in enumerate(toks))
        bid = f"b{i:04d}"
        beats.append({"id": bid, "chapter": cid, "w0": w0, "w1": len(words)})
        moments.append({
            "id": f"m{i:04d}",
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
    timing = {"duration": n_sentences * seg_dur, "chapters": chapters, "beats": beats, "words": words}
    visual = {
        "schema": "bti.visual/1",
        "made_from": {"narration": "h1", "timing": "h2"},
        "cast": [],
        "wanted": [],
        "moments": moments,
    }
    picks = {
        "main_asset": "main",
        "assets": {
            "main": {
                "file": "media/main.png",
                "kind": "image",
                "width": 800,
                "height": 600,
                "regions": {
                    "HERO": {"x": 400, "y": 300, "rx": 180, "ry": 140, "label": "hero"},
                },
            },
        },
    }
    return visual, timing, picks


# ===========================================================================
# 1. TITLE CARD (ID-BRAND-04 Gallery Paper Plate)
# ===========================================================================
class TestTitleCardStress:
    def test_ultra_long_95char_title_and_accented_subtitles(self, tmp_path: Path):
        long_title = (
            "The Extraordinary Wreck of the French Naval Frigate Medusa Across the Banc d'Arguin in 1816!"
        )
        assert len(long_title) >= 90
        for sub in ("Théodore Géricault · 1818–1819", "Émilie Flöge"):
            img = _make_textured_painting(1200, 900)
            params = {
                "variant": "B",
                "text": "BEHIND THE IMAGE",
                "title": long_title,
                "subtitle": sub,
                "face_regions": [],
            }
            p = make_lab(tmp_path, [shot(1, 0.0, "ID-BRAND-04", params)], image=img, name=f"long_{len(sub)}", end=9.1)
            brand = renderer(p, 6.5)
            frame = p.frame_at(6.5, W)
            _assert_valid_rgb_frame(frame)
            px0, py0, px1, py1 = brand.plate_rect
            assert 0 <= px0 < px1 <= W
            assert 0 <= py0 < py1 <= H
            assert brand.unfitted_text == []
            assert 1 <= len(brand.title_lines) <= 2

            # Every rendered text layer must stay strictly inside the plate with no clipping
            for layer in (brand.name_cut, brand.title_layer, brand.sub_layer):
                assert layer is not None
                assert layer.a.size > 0
                assert float(layer.a.max()) > 0.5
                assert np.isfinite(layer.a).all()
                assert px0 <= layer.x0 and layer.x0 + layer.a.shape[1] <= px1, (
                    f"layer horizontal overflow: plate=[{px0},{px1}] layer=[{layer.x0},{layer.x0 + layer.a.shape[1]}]"
                )
                assert py0 <= layer.y0 and layer.y0 + layer.a.shape[0] <= py1, (
                    f"layer vertical overflow: plate=[{py0},{py1}] layer=[{layer.y0},{layer.y0 + layer.a.shape[0]}]"
                )
            # Check crisp black ink on bright harmonized cotton paper plate
            tl = brand.title_layer
            crop = frame[tl.y0:tl.y0 + tl.a.shape[0], tl.x0:tl.x0 + tl.a.shape[1]]
            assert int(crop.min()) <= 35
            paper_px = frame[(py0 + py1) // 2, px0 + 60].astype(np.float32)
            paper_lum = 0.114 * paper_px[0] + 0.587 * paper_px[1] + 0.299 * paper_px[2]
            assert paper_lum >= 218.0

    @pytest.mark.parametrize(("title", "subtitle"), [
        ("", "Théodore Géricault · 1819"),
        ("The Raft of the Medusa", ""),
        ("", ""),
    ])
    def test_empty_title_and_subtitle_combinations(self, tmp_path: Path, title: str, subtitle: str):
        img = _make_textured_painting(1200, 900)
        params = {"variant": "B", "text": "BEHIND THE IMAGE", "title": title, "subtitle": subtitle}
        tag = f"t{len(title)}_s{len(subtitle)}"
        p = make_lab(tmp_path, [shot(1, 0.0, "ID-BRAND-04", params)], image=img, name=tag, end=9.1)
        brand = renderer(p, 6.5)
        frame = p.frame_at(6.5, W)
        _assert_valid_rgb_frame(frame)
        px0, py0, px1, py1 = brand.plate_rect
        assert 0 < px0 < px1 < W and 0 < py0 < py1 < H
        assert (px1 - px0) >= 0.38 * W and (py1 - py0) >= 0.20 * H
        assert brand.name_cut is not None
        if not title and not subtitle:
            assert brand.title_layer is None and brand.sub_layer is None
        paper_px = frame[(py0 + py1) // 2, px0 + 60].astype(np.float32)
        paper_lum = 0.114 * paper_px[0] + 0.587 * paper_px[1] + 0.299 * paper_px[2]
        assert paper_lum >= 218.0

    @pytest.mark.parametrize(("label", "img_arr", "expect_dark_margin"), [
        ("tall_portrait", _make_textured_painting(400, 1000, seed=2), True),
        ("wide_panorama", _make_textured_painting(1600, 400, seed=3), True),
        ("solid_black", np.zeros((900, 1200, 3), dtype=np.uint8), False),
        ("solid_white", np.full((900, 1200, 3), 255, dtype=np.uint8), False),
    ])
    def test_extreme_aspect_and_brightness_paintings(self, tmp_path: Path, label: str, img_arr: np.ndarray, expect_dark_margin: bool):
        h_im, w_im = img_arr.shape[:2]
        z_fit = min(W / w_im, H / h_im)
        cam = [{"at": {"rel": 0.0}, "cx": w_im / 2.0, "cy": h_im / 2.0, "zoom": z_fit, "ease": "linear"},
               {"at": {"rel": 1.0}, "cx": w_im / 2.0, "cy": h_im / 2.0, "zoom": z_fit * 1.02, "ease": "linear"}]
        params = {"variant": "B", "text": "BEHIND THE IMAGE", "title": "Contrast Study", "subtitle": "Émilie Flöge · 1902"}
        p = make_lab(tmp_path, [shot(1, 0.0, "ID-BRAND-04", params, camera=cam)], image=img_arr, name=label, end=9.1)
        brand = renderer(p, 6.5)
        frame = p.frame_at(6.5, W)
        _assert_valid_rgb_frame(frame)
        px0, py0, px1, py1 = brand.plate_rect
        # Contrast inside plate: dark ink <= 35 vs light #F3EBD9 background >= 200
        tl = brand.title_layer
        crop = frame[tl.y0:tl.y0 + tl.a.shape[0], tl.x0:tl.x0 + tl.a.shape[1]]
        assert int(crop.min()) <= 35 and int(crop.max()) >= 200
        if expect_dark_margin:
            # Corner pixel sits in matte margin outside the painting -> must remain dark/dimmed
            corner = frame[10, 10] if label == "tall_portrait" else frame[10, W // 2]
            assert float(corner.mean()) < 60.0

    @pytest.mark.parametrize("variant", ("A", "B", "C"))
    def test_variants_t0_mid_end_exact_cam01_equality(self, tmp_path: Path, variant: str):
        img = _make_textured_painting(1200, 900, seed=5)
        cam = [{"at": {"rel": 0.0}, "cx": 600, "cy": 450, "zoom": 1.2, "ease": "linear"},
               {"at": {"rel": 1.0}, "cx": 600, "cy": 450, "zoom": 1.26, "ease": "linear"}]
        params = {"variant": variant, "text": "BEHIND THE IMAGE", "title": "The Night Watch", "subtitle": "Rembrandt · 1642"}
        p_id = make_lab(tmp_path, [shot(1, 0.0, "ID-BRAND-04", params, camera=cam)], image=img, name=f"id_{variant}", end=9.1)
        p_cam = make_lab(tmp_path, [shot(1, 0.0, "CAM-01", camera=cam)], image=img, name=f"cam_{variant}", end=9.1)
        for t in (0.0, 6.5, 9.095):
            fr = p_id.frame_at(t, 640)
            _assert_valid_rgb_frame(fr, w=640, h=360)
        # u >= 0.999 MUST equal CAM-01 exactly
        assert np.array_equal(p_id.frame_at(9.095, 640), p_cam.frame_at(9.095, 640))

    def test_program_end_screen_steady_hold(self, tmp_path: Path):
        img = _make_textured_painting(1200, 900, seed=7)
        cam = [{"at": {"rel": 0.0}, "cx": 600, "cy": 450, "zoom": 1.2, "ease": "linear"},
               {"at": {"rel": 1.0}, "cx": 600, "cy": 450, "zoom": 1.2, "ease": "linear"}]
        end_shot = shot(1, 0.0, "ID-BRAND-04", {"variant": "B", "text": "BEHIND THE IMAGE", "title": "", "subtitle": ""}, camera=cam)
        end_shot["id"] = END_SCREEN_ID
        p = make_lab(tmp_path, [end_shot], image=img, name="end_screen", end=8.0)
        f1 = p.frame_at(2.5, 640)
        f2 = p.frame_at(6.9, 640)
        _assert_valid_rgb_frame(f1, w=640, h=360)
        _assert_valid_rgb_frame(f2, w=640, h=360)
        assert np.array_equal(f1, f2), "program_end_screen must hold steady between t=2.5 and t=6.9"

    def test_id_mark_01_has_no_paper_plate(self, tmp_path: Path):
        img = np.full((900, 1200, 3), 40, dtype=np.uint8)
        p = make_lab(tmp_path, [shot(1, 0.0, "ID-MARK-01", {"title": "2. The Storm"})], image=img, name="mark01", end=3.2)
        mr = renderer(p, 1.6)
        assert not hasattr(mr, "plate_rect")
        fr = p.frame_at(1.6, 640)
        _assert_valid_rgb_frame(fr, w=640, h=360)
        # No #F3EBD9 paper rectangle anywhere near center background
        paper_match = (np.abs(fr.astype(np.float32) - np.array((217, 235, 243))).max(axis=-1) < 12).mean()
        assert paper_match < 0.005, f"unexpected paper plate pixels in ID-MARK-01: {paper_match:.4f}"


# ===========================================================================
# 2. UPGRADED CARTOGRAPHIC MAP (MAP-01)
# ===========================================================================
class TestCartographicMapStress:
    def test_two_point_curve_bends_away_from_chord(self):
        pts = [(2.35, 48.85), (16.37, 48.20)]
        curve = MAPS.RoutePath(pts, "curve")
        straight = MAPS.RoutePath(pts, "straight")
        mid_x, mid_y = curve.at(curve.length * 0.5)
        chord_mid = (straight.pts[0] + straight.pts[1]) * 0.5
        dist = math.hypot(float(mid_x) - float(chord_mid[0]), float(mid_y) - float(chord_mid[1]))
        assert curve.length > straight.length * 1.01
        assert dist > 0.005

    @pytest.mark.parametrize(("name", "lonlat_a", "lonlat_b"), [
        ("identical", (2.35, 48.85), (2.35, 48.85)),
        ("ultra_close", (2.35, 48.85), (2.351, 48.85)),
        ("antimeridian", (172.0, 35.0), (-172.0, 35.0)),
        ("pure_vertical", (0.0, 50.0), (0.0, 10.0)),
        ("pure_horizontal", (-10.0, 40.0), (20.0, 40.0)),
        ("high_latitude", (10.0, 74.0), (25.0, 72.0)),
    ])
    def test_edge_case_coordinates_render_cleanly(self, tmp_path: Path, name: str, lonlat_a: tuple, lonlat_b: tuple):
        places = [
            {"id": "a", "name": "Point A", "lonlat": list(lonlat_a), "at": 0.2},
            {"id": "b", "name": "Point B", "lonlat": list(lonlat_b), "at": 1.2},
        ]
        route = [{"from": "a", "to": "b", "at": 0.4, "draw_s": 2.0, "shape": "curve", "head": "dot"}]
        mp = _build_map_renderer(tmp_path, places, route, dur=6.0)
        for t in (0.0, 1.5, 5.5):
            fr = mp.render(t)
            _assert_valid_rgb_frame(fr)
            assert float(fr.std()) > 1.0

    @pytest.mark.parametrize("via_val", [
        "",
        "5.5, 48.8; 7.6, 46.0",
        "abc,def; 999,999",
        [[5.5, 48.8], [7.6, 46.0]],
        "; ".join(f"{i * 1.0}, {40.0 + i * 0.5}" for i in range(15)),  # >12 waypoints
    ])
    def test_via_sanitization_graceful(self, tmp_path: Path, via_val):
        # AtlasMap directly must never crash on any via string/list (bad/non-string ignored by parse_pairs)
        places = [
            {"id": "a", "name": "Paris", "lonlat": [2.35, 48.85], "at": 0.2},
            {"id": "b", "name": "Rome", "lonlat": [12.49, 41.90], "at": 1.5},
        ]
        route = [{"from": "a", "to": "b", "at": 0.4, "draw_s": 2.0, "via": via_val}]
        mp = _build_map_renderer(tmp_path, places, route, dur=6.0)
        fr = mp.render(2.0)
        _assert_valid_rgb_frame(fr)
        # Verify check_params reports bad via / >12 waypoints properly (string forms)
        if via_val == "abc,def; 999,999" or (isinstance(via_val, str) and via_val.count(";") >= 12):
            errs = MAPS.AtlasMap.check_params(mp.p)
            assert any(e[1] == "map_bad_via" for e in errs)

    def test_sea_vs_landlocked_route_detection(self, tmp_path: Path):
        land_places = [
            {"id": "a", "name": "Paris", "lonlat": [2.35, 48.85], "at": 0.2},
            {"id": "b", "name": "Vienna", "lonlat": [16.37, 48.20], "at": 1.5},
        ]
        mp_land = _build_map_renderer(tmp_path, land_places, [{"from": "a", "to": "b", "at": 0.3, "draw_s": 2.0}], dur=6.0)
        assert mp_land.routes[0]["is_sea"] is False
        assert mp_land.ship_sprite is None
        _assert_valid_rgb_frame(mp_land.render(1.5))

        sea_places = [
            {"id": "a", "name": "Plymouth", "lonlat": [-4.14, 50.37], "at": 0.2},
            {"id": "b", "name": "Saint-Louis", "lonlat": [-16.5, 16.03], "at": 1.5},
        ]
        sea_route = [{"from": "a", "to": "b", "at": 0.3, "draw_s": 2.0, "via": "-11.0, 43.8; -19.0, 32.6"}]
        mp_sea = _build_map_renderer(tmp_path, sea_places, sea_route, dur=6.0)
        assert mp_sea.routes[0]["is_sea"] is True
        assert mp_sea.ship_sprite is not None
        _assert_valid_rgb_frame(mp_sea.render(1.5))

    @pytest.mark.parametrize("dur", (2.2, 3.0, 4.0, 8.0, 20.0))
    @pytest.mark.parametrize("n_places", (2, 3, 4, 6))
    def test_composer_map_timing_never_clips(self, dur: float, n_places: int):
        all_places = [
            {"id": f"p{i + 1}", "name": f"City{i}", "lonlat": [-4.0 + i * 3.5, 48.0 - i * 2.0]}
            for i in range(n_places)
        ]
        visual, timing, picks = _base_visual_docs(n_sentences=3, seg_dur=dur)
        picks["assets"]["map_img"] = {"file": "map.png", "kind": "image", "width": 400, "height": 300, "places": all_places}
        visual["moments"][1]["show"] = {
            "map": {"places": [p["name"] for p in all_places], "picture": "map_img"},
            "else": {"whole": True},
        }
        sb, _ = compose(visual, timing, picks, {"id": "gae"})
        map_shots = [s for s in sb["shots"] if s["technique"] == "MAP-01"]
        assert len(map_shots) == 1
        mshot = map_shots[0]
        idx = sb["shots"].index(mshot)
        actual_end = sb["shots"][idx + 1]["start"]["t"] if idx + 1 < len(sb["shots"]) else sb["end"]["t"]
        actual_dur = actual_end - mshot["start"]["t"]
        if dur >= 3.0:
            clips = [f for f in tier1.run_tier1_checks(sb) if f["code"] == "map_timing_clipped"]
            assert clips == [], f"dur={dur}, n_places={n_places}: {clips}"
        else:
            # Even at 2.2s, composer must emit finite monotonic place times inside the actual shot span and positive draw_s
            places_out = mshot["params"]["places"]
            ats = [pl["at"] for pl in places_out]
            assert ats == sorted(ats)
            assert all(0.0 <= a < actual_dur for a in ats)
            for rt in mshot["params"]["route"]:
                assert rt["draw_s"] >= 0.2

    def test_compass_rose_collision_avoidance_bottom_left(self, tmp_path: Path):
        # Place pin right in the bottom-left compass corner of a wide frame
        places = [
            {"id": "a", "name": "Southwest Port", "lonlat": [-12.0, 32.0], "at": 0.2},
            {"id": "b", "name": "Northeast City", "lonlat": [22.0, 56.0], "at": 1.0},
        ]
        # Manual start/end view putting Southwest Port near (COMPASS_CX, COMPASS_CY)
        mp_hit = _build_map_renderer(
            tmp_path, places, [], dur=5.0,
            extra_params={"view_end_mode": "manual", "view_end_center": "5.0, 44.0", "view_end_width_km": 3200.0,
                          "view_start_center": "5.0, 44.0", "view_start_width_km": 3200.0, "push_s": 0.0},
        )
        # Put pin directly at the compass pixel coordinate
        cx_lon, cy_lat = mp_hit.end.to_lonlat(MAPS.COMPASS_CX, MAPS.COMPASS_CY)
        places_hit = [
            {"id": "a", "name": "Corner", "lonlat": [float(cx_lon), float(cy_lat)], "at": 0.2},
            {"id": "b", "name": "Far", "lonlat": [float(cx_lon) + 12.0, float(cy_lat) + 8.0], "at": 1.0},
        ]
        mp_avoid = _build_map_renderer(
            tmp_path, places_hit, [], dur=5.0,
            extra_params={"view_end_mode": "manual", "view_end_center": "5.0, 44.0", "view_end_width_km": 3200.0,
                          "view_start_center": "5.0, 44.0", "view_start_width_km": 3200.0, "push_s": 0.0},
        )
        assert mp_avoid.compass_sprite is None, "compass rose must hide when a place pin occupies bottom-left corner"


# ===========================================================================
# 3. 2-TIER VISUAL REVIEWER
# ===========================================================================
class TestTier1AndReviewStress:
    def test_deliberate_medusa_map_clipped(self):
        sb = {
            "end": {"t": 3.0},
            "shots": [{
                "id": "medusa_map", "technique": "MAP-01", "start": {"t": 0.0}, "_t0": 0.0, "_t1": 3.0,
                "params": {
                    "push_s": 6.0, "fade_s": 0.3,
                    "places": [{"id": "p1", "name": "Rochefort", "at": 0.2}, {"id": "p2", "name": "Senegal", "at": 2.75}],
                    "route": [{"from": "p1", "to": "p2", "at": 2.2, "draw_s": 0.25}],
                },
            }],
        }
        findings = tier1.run_tier1_checks(sb)
        assert any(f["code"] == "map_timing_clipped" and f["shot"] == "medusa_map" and f["tier"] == 1 for f in findings)

    def test_key_label_far_and_well_placed(self):
        assets = {"main": {"width": 1920, "height": 1080, "regions": {"r": {"x": 960, "y": 950, "rx": 30, "ry": 30}}}}
        far_sb = {
            "assets": assets,
            "shots": [{
                "id": "s_far", "technique": "STATIC-01", "_t0": 0.0, "_t1": 5.0,
                "slots": {"image": {"asset": "main"}},
                "overlays": [{"technique": "KEY-01", "params": {"labels": [
                    {"text": "Mast", "ref": "r", "target_box": [0.45, 0.85, 0.55, 0.95], "label_box": [0.45, 0.04, 0.55, 0.10]},
                ]}}],
            }],
        }
        assert any(f["code"] == "key_label_far" for f in tier1.run_tier1_checks(far_sb))

        ok_sb = {
            "assets": assets,
            "shots": [{
                "id": "s_ok", "technique": "STATIC-01", "_t0": 0.0, "_t1": 5.0,
                "slots": {"image": {"asset": "main"}},
                "overlays": [{"technique": "KEY-01", "params": {"labels": [
                    {"text": "Mast", "ref": "r", "target_box": [0.45, 0.50, 0.55, 0.60], "label_box": [0.58, 0.50, 0.72, 0.56]},
                ]}}],
            }],
        }
        assert [f for f in tier1.run_tier1_checks(ok_sb) if f["code"] == "key_label_far"] == []

    def test_camera_turn_back_detection(self):
        sb = {
            "shots": [{
                "id": "s_tb", "technique": "CAM-01", "_t0": 0.0, "_t1": 8.0,
                "params": {"camera": [
                    {"cx": 1920, "cy": 2100, "zoom": 0.5},
                    {"cx": 1920, "cy": 1000, "zoom": 0.5},
                    {"cx": 1920, "cy": 3200, "zoom": 0.5},
                ]},
            }],
        }
        findings = tier1.run_tier1_checks(sb)
        assert any(f["code"] == "camera_restless_det" and f["shot"] == "s_tb" for f in findings)

    def test_main_painting_gap_cleared_by_foot01(self):
        picks = {"main_asset": "main"}
        long_sb = {
            "shots": [
                {"id": "s1", "technique": "CAM-01", "_t0": 0.0, "_t1": 55.0, "slots": {"image": {"asset": "main"}}},
                {"id": "s2", "technique": "CAM-01", "_t0": 55.0, "_t1": 110.0, "slots": {"image": {"asset": "main"}}},
            ],
        }
        assert any(f["code"] == "main_painting_long_gap" for f in tier1.run_tier1_checks(long_sb, picks=picks))

        cleared_sb = {
            "shots": [
                {"id": "s1", "technique": "CAM-01", "_t0": 0.0, "_t1": 55.0, "slots": {"image": {"asset": "main"}}},
                {"id": "a1", "technique": "FOOT-01", "_t0": 55.0, "_t1": 65.0, "slots": {"footage": {"asset": "anim1"}}},
                {"id": "s2", "technique": "CAM-01", "_t0": 65.0, "_t1": 120.0, "slots": {"image": {"asset": "main"}}},
            ],
        }
        assert tier1.run_tier1_checks(cleared_sb, picks=picks) == []

    def test_strategy_registry_and_clip_shorter_than_shot(self):
        assert tier1.check_clip_duration in tier1.TIER1_STRATEGIES
        assets = {"anim2": {"kind": "video", "duration": 28.5}}
        medusa_sb = {
            "assets": assets,
            "shots": [{
                "id": "s_m030", "technique": "FOOT-01", "_t0": 247.0, "_t1": 281.33,
                "slots": {"footage": {"asset": "anim2"}},
                "params": {"source_in_s": 0.0, "speed": 1.0, "end_behavior": "hold"},
            }],
        }
        findings = tier1.run_tier1_checks(medusa_sb, strategies=(tier1.check_clip_duration,))
        assert len(findings) == 1
        f = findings[0]
        assert f["shot"] == "s_m030"
        assert f["code"] == "clip_shorter_than_shot"
        assert f["tier"] == 1
        assert "28.5s" in f["detail"] and "34.3s" in f["detail"]
        assert "clip_shorter_than_shot" in review.VISUAL_ISSUE_CODES
        assert "clip_shorter_than_shot" in review.TIER1_WARN_CODES

        # Exact fit or within +0.5s tolerance passes cleanly
        ok_sb = {
            "assets": {"anim2": {"kind": "video", "duration": 34.0}},
            "shots": [{
                "id": "s_ok", "technique": "FOOT-01", "_t0": 247.0, "_t1": 281.33,
                "slots": {"footage": {"asset": "anim2"}},
                "params": {"source_in_s": 0.0, "speed": 1.0},
            }],
        }
        assert tier1.run_tier1_checks(ok_sb, strategies=(tier1.check_clip_duration,)) == []

        # source_in_s reduces available duration; speed < 1.0 stretches it
        in_sb = {
            "assets": {"anim2": {"kind": "video", "duration": 35.0}},
            "shots": [{
                "id": "s_in", "technique": "FOOT-01", "_t0": 0.0, "_t1": 26.0,
                "slots": {"footage": {"asset": "anim2"}},
                "params": {"source_in_s": 10.0, "speed": 1.0},
            }],
        }
        in_hits = tier1.run_tier1_checks(in_sb, strategies=(tier1.check_clip_duration,))
        assert len(in_hits) == 1 and "25.0s" in in_hits[0]["detail"]

        slow_sb = {
            "assets": {"anim2": {"kind": "video", "duration": 20.0}},
            "shots": [{
                "id": "s_slow", "technique": "FOOT-01", "_t0": 0.0, "_t1": 35.0,
                "slots": {"footage": {"asset": "anim2"}},
                "params": {"source_in_s": 0.0, "speed": 0.5},
            }],
        }
        assert tier1.run_tier1_checks(slow_sb, strategies=(tier1.check_clip_duration,)) == []

    def test_malformed_empty_storyboard_and_shots_json_roundtrip(self, tmp_path: Path):
        assert tier1.run_tier1_checks(None) == []
        assert tier1.run_tier1_checks({}) == []
        assert tier1.run_tier1_checks({"shots": [None, "bad", {"id": "x"}]}) == []
        # Missing / corrupted numeric params inside MAP-01 & KEY-01 should not crash
        malformed_sb = {
            "assets": None,
            "shots": [
                {"id": "m_bad", "technique": "MAP-01", "_t0": 0.0, "_t1": 4.0,
                 "params": {"fade_s": None, "push_s": True, "places": [None, {"name": "X", "at": "oops"}],
                            "route": [{"from": "a", "to": "b", "at": 0.5, "draw_s": True}]}},
                {"id": "k_bad", "technique": "STATIC-01", "_t0": 4.0, "_t1": 8.0, "slots": [],
                 "overlays": [{"technique": "KEY-01", "params": {"cap_pct": None, "labels": [None, {"ref": "missing"}]}}]},
            ],
        }
        res = tier1.run_tier1_checks(malformed_sb)
        assert isinstance(res, list)

        # Round-trip JSON validity of prepare_sheets output containing map & tier1_checks
        shot_m = {
            "id": "m1", "technique": "MAP-01", "moment": "m0001", "_t0": 0.0, "_t1": 3.0,
            "params": {
                "fade_s": 0.3, "push_s": 6.0,
                "places": [{"id": "p1", "name": "Paris", "at": 0.2}, {"id": "p2", "name": "Senegal", "at": 2.7}],
                "route": [{"from": "p1", "to": "p2", "at": 2.0, "draw_s": 0.9, "via": "-11.0, 43.8"}],
            },
        }

        class FakeProject:
            dir = tmp_path
            def timing(self): return {"words": [{"w": "Paris", "s": 0.2, "e": 0.6}]}
            def resolve(self): return {"shots": [shot_m]}
            def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)

        rows, _ = review.prepare_sheets(FakeProject(), {"moments": [{"id": "m0001"}]}, {"shots": [shot_m]}, tmp_path)
        payload = json.loads(json.dumps({"shots": rows}))
        assert payload["shots"][0]["map"]["push_s"] == 6.0
        assert payload["shots"][0]["tier1_checks"][0]["code"] == "map_timing_clipped"


# ===========================================================================
# 4. SEARCH & CLIP DISCOVERY
# ===========================================================================
class TestSearchAndClipDiscoveryStress:
    @pytest.mark.parametrize("query", [
        "",
        "   \t\n  ",
        ".,;:()[]\"'?!---",
        "19th century historical museum 1819",
        "1816 1818 1819",
        "Théodore Géricault Émilie Flöge sketch",
        "A remarkably detailed nineteenth century French historical oil painting documentary footage of wooden raft sailing",
        "shipwreck",
        "painting portrait engraving drawing sketch",
        "french italian dutch spanish german english",
        "copperplate etching workshop press ink paper proof restoration gallery",
        "museum archive collection exhibition catalog folio",
    ])
    def test_compact_clip_query_adversarial(self, query: str):
        out = auto_search.compact_clip_query(query)
        assert isinstance(out, str)
        assert len(out.split()) <= 4
        if not query.strip(".,;:()[]\"'?!- \t\n"):
            assert out == ""
        elif query == "shipwreck":
            assert out == "shipwreck"

    @pytest.mark.parametrize("duration", (0, -5, 3.5, 4.0, 12.0, 44.9, 45.0, 90.0, 3600.0))
    def test_preview_windows_bounds(self, duration: float):
        wins = auto_clips._preview_windows({"duration": duration}, [])
        if duration < auto_clips.MIN_SPAN:
            assert wins == []
            return
        assert len(wins) >= 1
        if duration >= 45.0:
            assert len(wins) == 2
            assert wins[0][0] == int(duration * 0.25)
            assert wins[1][0] == int(duration * 0.55)
        for s, e in wins:
            assert 0 <= s < e <= duration + 1e-9
            assert (e - s) <= auto_clips.PREVIEW_SECONDS + 1e-9

    def test_preview_windows_malformed_and_oob_moments(self):
        moments = [
            {"start": 500.0, "end": 520.0},   # start > duration
            {"start": 20.0, "end": 5.0},      # end < start
            {"start": -10.0, "end": -2.0},    # negative start
            None,
            {"start": "bad", "end": 10.0},
            {"start": float("nan"), "end": 10.0},
        ]
        wins = auto_clips._preview_windows({"duration": 60.0}, moments)
        assert len(wins) >= 1
        for s, e in wins:
            assert 0 <= s < e <= 60.0 + 1e-9
            assert (e - s) <= auto_clips.PREVIEW_SECONDS + 1e-9

    @pytest.mark.parametrize("max_budget", (0, 1, 2, 4, 6, 10, 80))
    @pytest.mark.parametrize("mode", ("both", "images_only", "clips_only", "boom"))
    def test_run_web_budget_reservation_and_finally_restore(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, max_budget: int, mode: str):
        from bti.draft.guard import Guard
        from bti.longjob import LongJobManager
        from bti.media import clips as media_clips
        from bti.picks import context
        from bti.picks.auto import session, webround

        root = tmp_path / "projects"
        root.mkdir()
        pdir = make_auto_project(root)
        view = context.narration_view(pdir)
        words, beats = [], []
        for chapter in view["chapters"]:
            for line in chapter["beats"]:
                start = len(words)
                for word in line["text"].split():
                    i = len(words)
                    words.append({"w": word, "s": i * 0.8, "e": (i + 1) * 0.8})
                beats.append({"id": line["id"], "w0": start, "w1": len(words)})
        (pdir / "timing.json").write_text(json.dumps({"words": words, "beats": beats}), encoding="utf-8")

        wanted = []
        if mode in ("both", "images_only", "boom"):
            wanted.append({"id": "w_img", "subject": "s1", "kind": "work", "search": "foundry", "alt": [], "period": "then",
                           "status": "open", "picture": None, "tried": []})
        if mode in ("both", "clips_only", "boom"):
            wanted.append({"id": "w_clip", "subject": "s1", "kind": "clip", "search": "casting metal", "alt": [], "period": None,
                           "status": "open", "picture": None, "tried": []})

        def fake_session(ws, **kwargs):
            ctx = json.loads((ws / "inputs/context.json").read_text())
            if ctx["mode"] == "plan":
                moments = [{"id": f"m{i:04}", "line": b["id"], "w0": b["w0"], "w1": b["w1"], "about": None,
                            "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": "Toàn cảnh."}
                           for i, b in enumerate(beats)]
                for idx, w in enumerate(wanted):
                    moments[min(idx + 1, len(moments) - 1)]["show"] = {"want": w["id"], "else": {"whole": True}}
                visual = {
                    "schema": "bti.visual/1", "made_from": ctx["made_from"], "heads": [],
                    "cast": [{"id": "s1", "kind": "work", "name": "Foundry", "also": [], "strip": False, "sub": "", "shown_by": []}],
                    "wanted": wanted, "moments": moments,
                }
                (ws / "out/visual.json").write_text(json.dumps(visual))
            else:
                (ws / "out/choice.json").write_text(json.dumps({w["id"]: {"pick": None} for w in wanted}))
            return SimpleNamespace(status="ok", retry_after_seconds=None)

        observed = {}

        def fake_img_r2(pdir, requests, found, first, *, web, **kw):
            observed["img_max"] = web.max
            if mode == "boom":
                raise RuntimeError("injected webround boom")
            found.setdefault("round2", {"searched": False, "wants": [], "map": {}, "budget": []})["searched"] = True
            return found

        def fake_clip_r2(pdir, requests, found, first, *, web, time_left, **kw):
            observed["clip_max"] = web.max

        monkeypatch.setattr(session, "check_installed", lambda model: None)
        monkeypatch.setattr(session, "run_session", fake_session)
        monkeypatch.setattr(webround, "search_round_two", fake_img_r2)
        monkeypatch.setattr(media_clips, "tool_status", lambda: {"available": True})
        monkeypatch.setattr(auto_clips, "search_round_two", fake_clip_r2)

        captured_webs = []
        orig_web_cls = auto_search.Web

        class TrackingWeb(orig_web_cls):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                captured_webs.append(self)

        monkeypatch.setattr(auto_search, "Web", TrackingWeb)
        web_dict = {"on": True, "max": max_budget, "search": lambda *a, **kw: {"items": []}}
        manager = LongJobManager()
        manager.configure(projects_root=root)
        rec = job.start(
            pdir.name, pdir, manager=manager, web=web_dict,
            guard_factory=lambda d: Guard(d, extra=lambda: None, repo_root=d.parent),
            python=sys.executable, search=lambda *a, **kw: {"items": []}, wiki_search=lambda *a, **kw: {"items": []},
        )
        res = manager.wait(rec["id"], 60)
        if mode == "boom":
            assert res["state"] == "error"
            assert captured_webs and captured_webs[0].max == max_budget
            return
        assert res["state"] == "done", res
        expected_reserve = 2 if (mode == "both" and max_budget > 4) else 0
        assert observed["img_max"] == max_budget - expected_reserve
        assert observed["clip_max"] == max_budget
        assert captured_webs and captured_webs[0].max == max_budget

    def test_normalize_wider_adversarial(self):
        base = {"kind": "work", "period": "then", "search": "The Raft of Medusa", "alt": ["Medusa painting", "Gericault raft"]}
        # None -> synthesizes fallback excluding search & alt[0]
        res_none = job._normalize_wider({**base, "wider": None}, "Raft of the Medusa")
        assert len(res_none) <= 2
        assert all(x["search"].casefold() not in {"the raft of medusa", "medusa painting"} for x in res_none)
        # Empty list -> stays empty
        assert job._normalize_wider({**base, "wider": []}, "Raft") == []
        # Strings, dicts, duplicates of search/alt, non-string garbage, >2 items
        messy = [
            "The Raft of Medusa",                 # duplicate of search
            "Medusa painting",                    # duplicate of alt[0]
            12345,                                # non-string garbage
            None,
            {"search": ["not", "a", "str"]},      # non-string search inside dict
            {"search": "French Romanticism", "step": "bad"},  # malformed step
            "Louvre museum gallery",
            "Extra ignored third item",
        ]
        res = job._normalize_wider({**base, "wider": messy}, "Raft")
        assert len(res) <= 2
        qs = [x["search"].casefold() for x in res]
        assert "the raft of medusa" not in qs, f"explicit wider leaked duplicate search: {res}"
        assert "medusa painting" not in qs, f"explicit wider leaked duplicate alt: {res}"
        assert "12345" not in qs
        assert "['not', 'a', 'str']" not in qs
        assert "french romanticism" in qs

    @pytest.mark.parametrize(("n_clips", "expect_code"), [
        (1, "clips_too_few"),
        (2, None),
        (6, None),
        (7, "clips_too_many"),
    ])
    def test_clips_per_video_boundaries(self, n_clips: int, expect_code: str | None):
        assert validate.CLIPS_PER_VIDEO == (2, 6)
        visual, timing, picks = _base_visual_docs(n_sentences=22, seg_dur=8.0)
        visual["cast"] = [{"id": "s1", "kind": "idea", "name": "Craft", "also": [], "strip": False, "sub": "", "shown_by": []}]
        for i in range(n_clips):
            wid = f"wc{i}"
            visual["wanted"].append({
                "id": wid, "subject": "s1", "kind": "clip", "search": f"craft {i}", "alt": [],
                "period": "today", "status": "open", "picture": None, "tried": [],
            })
            # Space clips apart so clips_in_a_row doesn't trigger
            visual["moments"][1 + i * 2]["show"] = {"want": wid, "else": {"whole": True}}
        issues = validate.validate(visual, timing, picks)
        clip_codes = {i.get("code") for i in issues if i.get("code") in ("clips_too_few", "clips_too_many")}
        if expect_code is None:
            assert clip_codes == set()
        else:
            assert expect_code in clip_codes


# ===========================================================================
# 5. 6-STYLE ARTISTIC ANIMATION PIPELINE
# ===========================================================================
class TestAnimationPipelineStress:
    @pytest.fixture(autouse=True)
    def _need_ffmpeg(self):
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg required")

    def _assert_mp4_ok(self, mp4: Path, *, min_frames: int = 30) -> tuple[int, np.ndarray]:
        assert mp4.is_file() and mp4.stat().st_size > 2_000
        cap = cv2.VideoCapture(str(mp4))
        try:
            assert int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) == 1920
            assert int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) == 1080
            n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            assert n >= min_frames
            cap.set(cv2.CAP_PROP_POS_FRAMES, n // 2)
            ok, frame = cap.read()
            assert ok and frame is not None
            _assert_valid_rgb_frame(frame)
            return n, frame
        finally:
            cap.release()

    def test_archival_print_edge_cases_and_duration_clamping(self, tmp_path: Path):
        assert animate.clamp_duration(1.0) == 6.0
        assert animate.clamp_duration(120.0) == 60.0
        spec = {
            "id": "ap1",
            "style": "archival_print",
            "title": "X" * 35 + " — Extraordinary Maritime Testimony & Official Inquiry",
            "subtitle": "Édition Spéciale · 1816–1819",
            "lines": [
                "First long archival line mentioning (1816) [sic] $500? and survivors adrift." for _ in range(8)
            ],
            "highlight": "(1816) [sic] $500?",
        }
        out = animate.render_animation(spec, 1.5, tmp_path / "ap_regex.mp4", project_dir=tmp_path, min_duration_s=1.5)
        self._assert_mp4_ok(out)

        # Empty lines + absent highlight
        spec_empty = {"id": "ap2", "style": "archival_print", "title": "", "subtitle": "", "lines": [], "highlight": "NOT PRESENT"}
        out2 = animate.render_animation(spec_empty, 1.5, tmp_path / "ap_empty.mp4", project_dir=tmp_path, min_duration_s=1.5)
        self._assert_mp4_ok(out2)

        # Full clamp test: duration 1.0s clamps to 6.0s (180 frames)
        out_clamped = animate.render_animation(spec_empty, 1.0, tmp_path / "ap_clamped.mp4", project_dir=tmp_path)
        n_clamped, _ = self._assert_mp4_ok(out_clamped, min_frames=170)
        assert 175 <= n_clamped <= 185

    def test_etching_cutout_edge_cases_and_agy_failure_fallback(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        spec = {"id": "ec", "style": "etching_cutout", "title": "Storm at Sea", "subtitle": "1816"}
        # Missing plates with use_real_models=False MUST raise cleanly (no fake postcard fallback!)
        with pytest.raises(RuntimeError, match="at least 2 generated plates"):
            animate.render_animation(spec, 1.5, tmp_path / "ec_none.mp4", project_dir=tmp_path,
                                     main_image=None, pool_images=[], min_duration_s=1.5)

        # Varied valid 2-plate and 3-plate shapes/modes (grayscale, RGBA, tiny, wide on white)
        bg = _make_rgb_image(tmp_path / "bg.png", _make_textured_painting(640, 360, seed=1))
        gray_mid = _make_rgb_image(tmp_path / "gray_mid.png", np.pad(np.full((120, 180), 90, dtype=np.uint8), 30, constant_values=255), mode="L")
        rgba_mid = _make_rgb_image(tmp_path / "rgba_mid.png", np.pad(np.full((120, 180, 4), (160, 110, 80, 255), dtype=np.uint8), ((30, 30), (30, 30), (0, 0)), constant_values=255), mode="RGBA")
        tiny_bg = _make_rgb_image(tmp_path / "tiny_bg.png", _make_textured_painting(80, 60, seed=2))
        wide_fg = _make_rgb_image(tmp_path / "wide_fg.png", np.pad(np.full((120, 1600, 3), (90, 118, 128), dtype=np.uint8), ((40, 0), (0, 0), (0, 0)), constant_values=255))
        for idx, plate_set in enumerate(([bg, gray_mid], [bg, rgba_mid, wide_fg], [tiny_bg, rgba_mid, wide_fg])):
            out = animate.render_animation(spec, 1.5, tmp_path / f"ec_{idx}.mp4", project_dir=tmp_path,
                                           plates=plate_set, min_duration_s=1.5)
            self._assert_mp4_ok(out)

        # Mocked failing/timing-out agy with use_real_models=True -> MUST raise cleanly & job falls back to status='none'
        monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
        from bti.draft.providers import agy as agy_mod
        monkeypatch.setattr(agy_mod, "find_agy", lambda: "/usr/bin/false")
        def boom_run(*a, **kw):
            raise subprocess.TimeoutExpired(cmd="agy", timeout=270)
        monkeypatch.setattr(animate.subprocess, "run", boom_run)
        with pytest.raises(RuntimeError, match="at least 2 generated plates"):
            animate.render_animation(spec, 1.5, tmp_path / "ec_agy_fb.mp4", project_dir=tmp_path,
                                     main_image=tiny_bg, pool_images=[], use_real_models=True, min_duration_s=1.5)

        from bti.picks import doc as picks_doc
        from bti.picks.auto import write as picks_write
        visual, timing, picks = _base_visual_docs(n_sentences=3, seg_dur=7.0)
        visual["animations"] = [{"id": "ec_fail", "style": "etching_cutout", "title": "Storm", "status": "open", "picture": None}]
        visual["moments"][1]["show"] = {"animation": "ec_fail", "else": {"whole": True}}
        picks_doc.save(tmp_path, picks)
        writer = picks_write.Writer(tmp_path, "agent:stress", redo=True)
        updated = job.render_planned_animations(tmp_path, visual, timing, "main", writer, use_real_models=True)
        assert updated["animations"][0]["status"] == "none"
        assert updated["animations"][0]["picture"] is None

    def test_gallery_wall_edge_cases_and_clean_placards(self, tmp_path: Path):
        # Ugly noisy filename must clean cleanly without "thumb" or numeric ID junk
        cleaned = animate._human_title_from_path(Path("commons_thumb_12345_raw.jpg"), "Study Plate")
        assert "12345" not in cleaned
        assert "thumb" not in cleaned.lower()
        assert "raw" not in cleaned.lower()
        assert "commons" not in cleaned.lower()

        spec = {"id": "gw", "style": "gallery_wall", "title": "Paris Salon", "subtitle": "1819"}
        # 0 images at all
        self._assert_mp4_ok(animate.render_animation(spec, 1.5, tmp_path / "gw0.mp4", project_dir=tmp_path,
                                                     main_image=None, pool_images=[], min_duration_s=1.5))
        # Only main_image
        main = _make_rgb_image(tmp_path / "main.png", _make_textured_painting(600, 800))
        self._assert_mp4_ok(animate.render_animation(spec, 1.5, tmp_path / "gw1.mp4", project_dir=tmp_path,
                                                     main_image=main, pool_images=[], min_duration_s=1.5))
        # 6 mixed portrait/landscape images
        pool = []
        for i in range(6):
            sz = (360, 540) if i % 2 == 0 else (640, 380)
            pool.append(_make_rgb_image(tmp_path / f"commons_thumb_{12345 + i}_raw.jpg", _make_textured_painting(*sz, seed=i + 1)))
        self._assert_mp4_ok(animate.render_animation(spec, 1.5, tmp_path / "gw6.mp4", project_dir=tmp_path,
                                                     main_image=main, pool_images=pool, min_duration_s=1.5))

    def test_ink_to_oil_extreme_images(self, tmp_path: Path):
        spec = {"id": "io", "style": "ink_to_oil", "title": "Underdrawing"}
        black = _make_rgb_image(tmp_path / "black.png", np.zeros((400, 600, 3), dtype=np.uint8))
        white = _make_rgb_image(tmp_path / "white.png", np.full((400, 600, 3), 255, dtype=np.uint8))
        rgba = _make_rgb_image(tmp_path / "rgba.png", np.full((400, 600, 4), (150, 120, 80, 180), dtype=np.uint8), mode="RGBA")
        # Direct copperplate check on solid white: must NOT produce uint8 wrap-around black void!
        white_sketch = animate._make_copperplate_sketch(np.full((400, 600, 3), 255, dtype=np.uint8), crosshatch=False)
        assert float(white_sketch.mean()) > 200.0, f"solid white sketch collapsed to {white_sketch.mean():.1f} (uint8 overflow bug!)"
        for name, img in (("black", black), ("white", white), ("rgba", rgba), ("none", None)):
            self._assert_mp4_ok(animate.render_animation(spec, 1.5, tmp_path / f"io_{name}.mp4", project_dir=tmp_path,
                                                         main_image=img, pool_images=[], min_duration_s=1.5))

    def test_sketchbook_folio_bait_cleaning_and_image_counts(self, tmp_path: Path):
        bait_cases = [
            "Fig. 1: Study",
            "Figure 2",
            "STUDY PLATE IV",
            "FOLIO XV",
            "Plate 3",
        ]
        for raw in bait_cases:
            c = animate._clean_folio_text(raw)
            for bad in ("fig.", "figure", "study plate", "folio", "plate"):
                assert bad not in c.lower(), f"bait leaked from {raw!r} -> {c!r}"
        spec = {
            "id": "sf",
            "style": "sketchbook_folio",
            "title": "Fig. 1: Study — Naval Notebook",
            "subtitle": "STUDY PLATE IV · FOLIO XV",
            "lines": ["Figure 2 — Early ink wash", "Plate 3 — Horizon draft"],
        }
        imgs = [_make_rgb_image(tmp_path / f"sf_{i}.png", _make_textured_painting(480, 360, seed=i + 9)) for i in range(5)]
        for count in (0, 1, 5):
            self._assert_mp4_ok(animate.render_animation(spec, 1.5, tmp_path / f"sf_{count}.mp4", project_dir=tmp_path,
                                                         main_image=imgs[0] if count else None,
                                                         pool_images=imgs[:count], min_duration_s=1.5))

    def test_real_engine_foot01_playback(self, tmp_path: Path):
        img = _make_rgb_image(tmp_path / "p.png", _make_textured_painting(640, 480))
        mp4 = animate.render_animation(
            {"id": "pb", "style": "ink_to_oil", "title": "Playback"},
            2.0, tmp_path / "pb.mp4", project_dir=tmp_path, main_image=img, min_duration_s=2.0,
        )
        bundle = R.load_bundle()
        assets = {"anim_vid": {"file": mp4.name, "kind": "video", "width": 1920, "height": 1080, "duration": 2.0}}
        ctx = Ctx(tmp_path, {"assets": assets}, {"words": []}, bundle)
        params = dict(bundle.param_defaults("FOOT-01"))
        params.update(source_in_s=0.0, speed=1.0, end_behavior="hold", fit="cover")
        s = {"id": "f1", "start": {"t": 0.0}, "_t0": 0.0, "_t1": 4.0, "technique": "FOOT-01",
             "slots": {"footage": {"asset": "anim_vid"}}, "params": params}
        r = FOOT.MaterialFootage("FOOT-01", s, ctx)
        for t in (0.0, 1.0, 3.8):  # past end with end_behavior="hold"
            fr = r.render(t)
            _assert_valid_rgb_frame(fr)

    def test_continuous_multi_moment_foot01_clamping_and_reset(self):
        # 4 consecutive unmerged moments totaling 24s > asset duration 10s, then a second animation resets to 0.0
        visual, timing, picks = _base_visual_docs(n_sentences=7, seg_dur=6.0)
        visual["animations"] = [
            {"id": "a1", "style": "ink_to_oil", "title": "First", "status": "ready", "picture": "v1"},
            {"id": "a2", "style": "gallery_wall", "title": "Second", "status": "ready", "picture": "v2"},
        ]
        picks["assets"]["v1"] = {"file": "media/v1.mp4", "kind": "video", "width": 1920, "height": 1080, "duration": 10.0}
        picks["assets"]["v2"] = {"file": "media/v2.mp4", "kind": "video", "width": 1920, "height": 1080, "duration": 12.0}
        # Split chapters with card leads so moments stay unmerged
        timing["chapters"] = [
            {"id": "c0", "name": "C0", "role": "cold_open"},
            {"id": "c1", "name": "C1", "role": "step"},
            {"id": "c2", "name": "C2", "role": "step", "lead": {"start": 11.5, "end": 12.5, "kind": "card"}},
            {"id": "c3", "name": "C3", "role": "step", "lead": {"start": 17.5, "end": 18.5, "kind": "card"}},
            {"id": "c4", "name": "C4", "role": "step", "lead": {"start": 23.5, "end": 24.5, "kind": "card"}},
            {"id": "c5", "name": "C5", "role": "step", "lead": {"start": 29.5, "end": 30.5, "kind": "card"}},
            {"id": "c6", "name": "C6", "role": "closing"},
        ]
        for i in range(7):
            timing["beats"][i]["chapter"] = f"c{i}"
        for i in (1, 2, 3, 4):
            visual["moments"][i]["show"] = {"animation": "a1", "else": {"whole": True}}
        visual["moments"][5]["show"] = {"animation": "a2", "else": {"whole": True}}
        sb, _ = compose(visual, timing, picks, {"id": "gae"})
        v1_shots = [s for s in sb["shots"] if s["technique"] == "FOOT-01" and s["slots"]["footage"]["asset"] == "v1"]
        v2_shots = [s for s in sb["shots"] if s["technique"] == "FOOT-01" and s["slots"]["footage"]["asset"] == "v2"]
        assert len(v1_shots) == 4
        assert len(v2_shots) == 1
        ins = [s["params"]["source_in_s"] for s in v1_shots]
        assert ins[0] == 0
        assert ins == sorted(ins)
        assert all(x <= 10.0 - 0.1 + 1e-6 for x in ins)
        assert ins[-1] == pytest.approx(9.9, abs=1e-3)
        assert v2_shots[0]["params"]["source_in_s"] == 0

    def test_render_planned_animations_error_resilience(self, tmp_path: Path):
        from bti.picks import doc as picks_doc
        from bti.picks.auto import write as picks_write

        visual, timing, picks = _base_visual_docs(n_sentences=3, seg_dur=7.0)
        visual["animations"] = [{"id": "a_fail", "style": "ink_to_oil", "title": "Fail", "status": "open", "picture": None}]
        visual["moments"][1]["show"] = {"animation": "a_fail", "else": {"whole": True}}
        picks_doc.save(tmp_path, picks)
        writer = picks_write.Writer(tmp_path, "agent:stress", redo=True)

        def boom(*a, **kw):
            raise RuntimeError("catastrophic render failure")

        updated = job.render_planned_animations(tmp_path, visual, timing, "main", writer, renderer=boom)
        assert updated["animations"][0]["status"] == "none"
        assert updated["animations"][0]["picture"] is None
        proj = projection.project(updated, timing, "main")
        assert proj["lines"][1]["items"] == [{"asset": "main", "region": None, "role": "main"}]
        sb, _ = compose(updated, timing, picks, {"id": "gae"})
        assert all(s["technique"] != "FOOT-01" for s in sb["shots"])
