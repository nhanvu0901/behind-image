"""Tests for Tier 1 deterministic visual checks, MAP-01 upgrades, and review wiring."""
from __future__ import annotations

import numpy as np

from bti.compose.composer import compose
from bti.engine.techniques import maps
from bti.visual.review import VISUAL_ISSUE_CODES, prepare_sheets, review_and_repair
from bti.visual.tier1 import run_tier1_checks


def test_map_halo_constants_not_overwritten():
    assert maps.HALO_A == 0.85
    assert maps.HEAD_HALO_A == 0.22


def test_two_point_curve_route_arcs_smoothly():
    pts = [(2.0, 48.0), (10.0, 48.0)]
    curve = maps.RoutePath(pts, "curve")
    straight = maps.RoutePath(pts, "straight")
    assert len(curve.pts) > 10
    assert curve.length > straight.length
    mid_x, mid_y = curve.at(curve.length * 0.5)
    # In Mercator, midpoint y arches northward above the flat chord
    assert float(mid_y) > float(straight.pts[0, 1]) + 1e-4


def test_tier1_map_timing_clipped():
    clean_sb = {
        "end": {"t": 10.0},
        "shots": [{
            "id": "m1", "technique": "MAP-01", "start": {"t": 0.0}, "_t0": 0.0, "_t1": 8.0,
            "params": {
                "fade_s": 0.3, "push_s": 5.5,
                "places": [{"id": "a", "name": "Bruges", "at": 0.3}, {"id": "b", "name": "Lucca", "at": 5.0}],
                "route": [{"from": "a", "to": "b", "at": 0.5, "draw_s": 4.5}],
            },
        }],
    }
    assert run_tier1_checks(clean_sb) == []

    clipped_sb = {
        "end": {"t": 3.0},
        "shots": [{
            "id": "m1", "technique": "MAP-01", "start": {"t": 0.0}, "_t0": 0.0, "_t1": 3.0,
            "params": {
                "fade_s": 0.3, "push_s": 6.0,
                "places": [{"id": "a", "name": "Bruges", "at": 0.2}, {"id": "b", "name": "Lucca", "at": 2.6}],
                "route": [{"from": "a", "to": "b", "at": 2.0, "draw_s": 1.0}],
            },
        }],
    }
    findings = run_tier1_checks(clipped_sb)
    assert len(findings) == 1
    f = findings[0]
    assert f["shot"] == "m1" and f["code"] == "map_timing_clipped" and f["tier"] == 1
    assert "Lucca" in f["detail"] and "push_s" in f["detail"] and "Bruges" not in f["detail"]


def test_tier1_key_label_far():
    sb = {
        "assets": {"main": {"width": 1920, "height": 1080, "regions": {"r1": {"x": 960, "y": 900, "rx": 30, "ry": 30}}}},
        "shots": [{
            "id": "s1", "technique": "STATIC-01", "_t0": 0.0, "_t1": 5.0,
            "slots": {"image": {"asset": "main"}},
            "overlays": [{
                "technique": "KEY-01",
                "params": {"labels": [
                    {"text": "Far", "ref": "r1", "target_box": [0.45, 0.80, 0.55, 0.90], "label_box": [0.45, 0.05, 0.55, 0.12]},
                ]},
            }],
        }],
    }
    findings = run_tier1_checks(sb)
    assert len(findings) == 1
    assert findings[0]["code"] == "key_label_far" and findings[0]["shot"] == "s1" and findings[0]["tier"] == 1

    near_sb = {
        "assets": sb["assets"],
        "shots": [{
            "id": "s1", "technique": "STATIC-01", "_t0": 0.0, "_t1": 5.0,
            "slots": {"image": {"asset": "main"}},
            "overlays": [{
                "technique": "KEY-01",
                "params": {"labels": [
                    {"text": "Near", "ref": "r1", "target_box": [0.45, 0.50, 0.55, 0.60], "label_box": [0.58, 0.50, 0.70, 0.56]},
                ]},
            }],
        }],
    }
    assert run_tier1_checks(near_sb) == []


def test_tier1_camera_restless_det():
    sb = {
        "shots": [
            {
                "id": "s_calm", "technique": "STATIC-01", "_t0": 0.0, "_t1": 5.0,
                "params": {"camera": [{"cx": 1000, "cy": 1000, "zoom": 0.5}, {"cx": 1000, "cy": 1000, "zoom": 0.6}]},
            },
            {
                "id": "s_turn", "technique": "STATIC-01", "_t0": 5.0, "_t1": 10.0,
                "params": {"camera": [{"cx": 1920, "cy": 2167, "zoom": 0.5}, {"cx": 1920, "cy": 1093, "zoom": 0.5}, {"cx": 1920, "cy": 3240, "zoom": 0.5}]},
            },
        ],
    }
    findings = run_tier1_checks(sb)
    assert len(findings) == 1
    assert findings[0]["shot"] == "s_turn" and findings[0]["code"] == "camera_restless_det" and findings[0]["tier"] == 1


def test_tier1_main_painting_long_gap():
    picks = {"main_asset": "main"}
    long_sb = {
        "shots": [
            {"id": "s1", "technique": "STATIC-01", "_t0": 0.0, "_t1": 50.0, "slots": {"image": {"asset": "main"}}},
            {"id": "s2", "technique": "STATIC-01", "_t0": 50.0, "_t1": 100.0, "slots": {"image": {"asset": "main"}}},
        ],
    }
    findings = run_tier1_checks(long_sb, picks=picks)
    assert len(findings) == 1
    assert findings[0]["code"] == "main_painting_long_gap" and findings[0]["shot"] == "s1"

    broken_sb = {
        "shots": [
            {"id": "s1", "technique": "STATIC-01", "_t0": 0.0, "_t1": 60.0, "slots": {"image": {"asset": "main"}}},
            {"id": "m1", "technique": "MAP-01", "_t0": 60.0, "_t1": 66.0, "slots": {}},
            {"id": "s2", "technique": "STATIC-01", "_t0": 66.0, "_t1": 126.0, "slots": {"image": {"asset": "main"}}},
        ],
    }
    assert run_tier1_checks(broken_sb, picks=picks) == []


def test_prepare_sheets_enriches_map_and_tier1_and_review_merges_warnings(tmp_path):
    shot = {
        "id": "m1", "technique": "MAP-01", "moment": "m0001", "_t0": 0.0, "_t1": 3.0,
        "params": {
            "fade_s": 0.3, "push_s": 6.0,
            "places": [{"id": "p1", "name": "Bruges", "at": 0.2}, {"id": "p2", "name": "Lucca", "at": 2.6}],
            "route": [{"from": "p1", "to": "p2", "at": 2.0, "draw_s": 1.0, "via": "5.5, 48.8"}],
        },
    }

    class Project:
        def timing(self): return {"words": [{"w": "Bruges", "s": 0.2, "e": 0.6}]}
        def resolve(self): return {"shots": [shot]}
        def frame_at(self, t, width): return np.zeros((360, 640, 3), dtype=np.uint8)

    rows, _ = prepare_sheets(Project(), {"moments": [{"id": "m0001"}]}, {"shots": [shot]}, tmp_path)
    assert rows[0]["map"]["places"] == [{"id": "p1", "name": "Bruges", "at": 0.2}, {"id": "p2", "name": "Lucca", "at": 2.6}]
    assert rows[0]["map"]["routes"] == [{"from": "p1", "to": "p2", "at": 2.0, "draw_s": 1.0, "via": "5.5, 48.8"}]
    assert rows[0]["map"]["push_s"] == 6.0 and rows[0]["map"]["dur"] == 3.0
    assert rows[0]["tier1_checks"][0]["code"] == "map_timing_clipped"

    t1 = rows[0]["tier1_checks"]
    result = review_and_repair(
        lambda: [{"id": "m1", "moment": "m0001", "words": "Bruges"}],
        lambda ids: {"shots": [{"id": "m1", "problems": []}]},
        lambda *a: {"changed": []},
        tier1_findings=t1,
    )
    assert result["tier1_findings"] == t1
    assert any(w["code"] == VISUAL_ISSUE_CODES["map_timing_clipped"] for w in result["warnings"])


def test_compose_map_timing_and_via():
    from tests.compose.test_compose import fixture
    visual, timing, picks = fixture("landscape")
    picks["assets"]["map"] = {
        "file": "map.png", "kind": "image", "width": 400, "height": 300,
        "places": [{"id": "p1", "name": "Plymouth", "lonlat": [-4.14, 50.37]},
                   {"id": "p2", "name": "Saint-Louis", "lonlat": [-16.5, 16.03]}],
    }
    visual["moments"][0]["show"] = {
        "map": {"places": ["Plymouth", "Saint-Louis"], "picture": "map", "via": [[-11.0, 43.8], [-19.0, 32.6]]},
        "else": {"whole": True},
    }
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    dur = sb["shots"][1]["start"]["t"] - shot["start"]["t"] if len(sb["shots"]) > 1 else sb["end"]["t"] - shot["start"]["t"]
    assert shot["params"]["push_s"] <= dur + 0.01
    assert shot["params"]["places"][0]["at"] <= 0.35
    assert shot["params"]["route"][0]["via"] == "-11.0, 43.8; -19.0, 32.6"
    assert shot["params"]["route"][0]["draw_s"] >= 0.6
    # And the composed MAP-01 shot must pass Tier 1 timing check cleanly
    assert [f for f in run_tier1_checks(sb) if f["code"] == "map_timing_clipped"] == []


def test_tier1_painting_cut_jump_and_review_transition_in(tmp_path):
    picks = {"main_asset": "main"}
    base_shots = [
        {
            "id": "s_m1", "technique": "STATIC-01", "moment": "m1", "_t0": 0.0, "_t1": 4.0,
            "slots": {"image": {"asset": "main"}},
            "params": {"camera": [{"cx": 1500.0, "cy": 825.0, "zoom": 0.61}, {"cx": 1500.0, "cy": 825.0, "zoom": 0.63}]},
        },
        {
            "id": "s_m2", "technique": "CAM-01", "moment": "m2", "_t0": 4.0, "_t1": 8.0,
            "slots": {"image": {"asset": "main"}},
            "params": {"camera": [{"cx": 1400.0, "cy": 825.0, "zoom": 0.75}, {"cx": 1400.0, "cy": 825.0, "zoom": 0.85}]},
        },
    ]
    # Hard cut without transition -> flagged as camera_restless
    findings = run_tier1_checks({"shots": base_shots}, picks=picks)
    assert len(findings) == 1
    assert findings[0]["shot"] == "s_m2" and findings[0]["code"] == "camera_restless" and findings[0]["tier"] == 1

    # Merged into review_and_repair warnings as review_camera_restless
    result = review_and_repair(
        lambda: [{"id": "s_m1", "moment": "m1", "words": "a"}, {"id": "s_m2", "moment": "m2", "words": "b"}],
        lambda ids: {"shots": [{"id": sid, "problems": []} for sid in ids]},
        lambda *a: {"changed": []},
        tier1_findings=findings,
    )
    assert any(w["code"] == VISUAL_ISSUE_CODES["camera_restless"] and w["shot"] == "s_m2" for w in result["warnings"])

    # Seamless endpoints -> pass
    seamless_shots = [
        base_shots[0],
        {**base_shots[1], "params": {"camera": [{"cx": 1500.5, "cy": 825.4, "zoom": 0.635}, {"cx": 1400.0, "cy": 825.0, "zoom": 0.85}]}},
    ]
    assert run_tier1_checks({"shots": seamless_shots}, picks=picks) == []

    # With TR-01 transition -> pass
    tr_shots = [
        base_shots[0],
        {**base_shots[1], "transition_in": {"technique": "TR-01", "dur": 0.5, "params": {}}},
    ]
    assert run_tier1_checks({"shots": tr_shots}, picks=picks) == []

    # Program card/title boundary -> ignored
    card_shots = [
        base_shots[0],
        {
            "id": "program_c02_card", "technique": "STATIC-01", "_t0": 4.0, "_t1": 6.0,
            "slots": {"image": {"asset": "main"}},
            "params": {"camera": [{"cx": 900.0, "cy": 500.0, "zoom": 0.9}]},
        },
    ]
    assert run_tier1_checks({"shots": card_shots}, picks=picks) == []

    # prepare_sheets exposes transition_in on every row (None when absent, {technique, dur} when present)
    class Project:
        def timing(self):
            return {"words": [{"w": "One", "s": 0.5, "e": 1.0}, {"w": "Two", "s": 4.5, "e": 5.0}]}

        def resolve(self):
            return {"shots": tr_shots}

        def frame_at(self, t, width):
            return np.zeros((360, 640, 3), dtype=np.uint8)

    rows, _ = prepare_sheets(
        Project(),
        {"moments": [{"id": "m1"}, {"id": "m2"}]},
        {"shots": tr_shots},
        tmp_path,
    )
    assert rows[0]["transition_in"] is None
    assert rows[1]["transition_in"] == {"technique": "TR-01", "dur": 0.5}
