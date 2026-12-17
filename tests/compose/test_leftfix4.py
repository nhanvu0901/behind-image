"""Arnolfini review regressions using the paintings' recorded geometry and captions."""

import pytest

from bti.compose import compose
from bti.engine.viewchecks import box_inside_frame, region_point_box, sharp_limit


ROGIER = "rogier_van_der"
BELLINI = "gentile_bellini_madonna"
ANNUNCIATION = "Rogier van der Weyden, The Annunciation"
MADONNA = "Enthroned Madonna and Child above an oriental carpet"


@pytest.fixture
def arnolfini():
    regions = {
        "MAN_HEAD": {"x": 1091, "y": 943, "rx": 438, "ry": 372},
        "WOMAN_HEAD": {"x": 3032, "y": 1266, "rx": 342, "ry": 365},
        "RUG_CLOSE": {"x": 2131, "y": 3730, "rx": 326, "ry": 447},
        "RUG": {"x": 2034, "y": 3690, "rx": 186, "ry": 432, "tight": True},
        "CHERRY_TREE": {"x": 315, "y": 1378, "rx": 24, "ry": 108, "tight": True},
    }
    picks = {
        "main_asset": "arnolfini",
        "assets": {
            "arnolfini": {"file": "arnolfini.jpg", "width": 3840, "height": 5253, "regions": regions},
            ROGIER: {"file": "annunciation.jpg", "width": 500, "height": 472},
            BELLINI: {"file": "madonna.jpg", "width": 500, "height": 733, "caption": MADONNA},
        },
    }
    cast = [
        {"id": name, "kind": kind, "shown_by": [{"region": region}]}
        for name, kind, region in (
            ("giovanni", "person", "MAN_HEAD"), ("costanza", "person", "WOMAN_HEAD"),
            ("rug", "thing", "RUG_CLOSE"), ("cherry_tree", "thing", "CHERRY_TREE"),
        )
    ]
    return {"cast": cast, "captions": {ROGIER: ANNUNCIATION}, "moments": []}, picks


def compose_moments(arnolfini, *moments, spacing=5.0):
    visual, picks = arnolfini
    words, beats = [], []
    for i, moment in enumerate(moments):
        w0 = len(words)
        start = i * spacing
        words.extend({"w": token, "s": start + j * spacing / 4, "e": start + (j + 0.9) * spacing / 4}
                     for j, token in enumerate(("Look", "at", "this", "detail.")))
        w1 = len(words)
        mid = moment["id"]
        beats.append({"id": mid, "w0": w0, "w1": w1})
        visual["moments"].append({"move": "hold", "from": "previous", "say": [], "line": mid,
                                  "w0": w0, "w1": w1, **moment})
    timing = {"words": words, "beats": beats, "duration": len(moments) * spacing}
    doc, notes = compose(visual, timing, picks, {"id": "gae"})
    return {shot["moment"]: shot for shot in doc["shots"]}, notes


def artwork_caption(shot):
    return next(ov for ov in shot["overlays"] if ov["technique"] == "X-ANN-02")


def test_borrowed_hold_uses_visual_caption_for_joined_moments(arnolfini):
    shots, notes = compose_moments(arnolfini, {"id": "m60", "show": {"picture": ROGIER}},
                                   {"id": "next", "show": {"picture": ROGIER}})
    assert set(shots) == {"m60"}
    assert any(n["moment"] == "next" and n["what"] == "joined into m60" for n in notes)
    caption = artwork_caption(shots["m60"])
    assert caption["params"]["title"] == ANNUNCIATION
    assert caption["start"] == shots["m60"]["start"]
    assert caption["dur"] == 10.0


def test_pair_uses_visual_caption_before_record_and_keeps_fallback(arnolfini):
    _, picks = arnolfini
    picks["assets"][ROGIER]["caption"] = "Old record caption"
    shots, _ = compose_moments(arnolfini, {"id": "pair", "show": {"pair": [
        {"picture": ROGIER}, {"picture": BELLINI},
    ]}})
    assert shots["pair"]["params"]["caption_left"] == ANNUNCIATION
    assert shots["pair"]["params"]["caption_right"] == MADONNA


def test_joining_a_short_picture_into_main_time_keeps_its_caption(arnolfini):
    shots, notes = compose_moments(arnolfini, {"id": "main", "show": {"whole": True}},
                                   {"id": "m60", "show": {"picture": ROGIER}}, spacing=2.5)
    assert set(shots) == {"m60"}
    assert any(n["moment"] == "main" and "to keep the picture" in n["what"] for n in notes)
    assert artwork_caption(shots["m60"])["params"]["title"] == ANNUNCIATION


def test_picture_stays_named_even_when_the_whole_segment_is_short(arnolfini):
    shots, _ = compose_moments(arnolfini, {"id": "m60", "show": {"picture": ROGIER}}, spacing=1.25)
    assert artwork_caption(shots["m60"])["dur"] == 1.25


@pytest.mark.parametrize('named_by', ['about', 'shown_by'])
def test_record_caption_names_a_joined_borrowed_view(arnolfini, named_by):
    visual, _ = arnolfini
    visual["cast"].append({"id": "display_bed", "kind": "work", "name": "Recorded work",
                           "sub": "Description", "strip": True,
                           "shown_by": [{"picture": ROGIER}] if named_by == 'shown_by' else []})
    shots, _ = compose_moments(arnolfini, {"id": "m60", "show": {"picture": ROGIER},
                                          "about": "display_bed" if named_by == 'about' else None,
                                          "say": [{"intro": "display_bed", "word": 1}]},
                               {"id": "next", "show": {"picture": ROGIER}})
    assert set(shots) == {"m60"}
    shot = shots["m60"]
    (intro,) = [ov for ov in shot["overlays"] if ov["technique"] in ("X-ANN-01", "X-ANN-02")]
    assert intro["technique"] == "X-ANN-02"
    assert intro["params"]["title"] == ANNUNCIATION
    assert intro["params"]["artist_year"] == ""
    assert intro["start"] == shot["start"]
    assert intro["start"]["t"] + intro["dur"] == 10.0


@pytest.mark.parametrize('start,top,dropped', [(1, 85, True), (3, 85, False), (1, 94, False)])
def test_composer_drops_caption_only_when_its_box_and_time_overlap_a_card(start, top, dropped):
    from bti.compose.composer import _drop_overlapping_captions
    from bti.engine.registry import load_bundle
    from bti.engine.timing import Timing

    card = {"id": "card", "technique": "X-ANN-01", "start": {"t": 0}, "dur": 3,
            "params": {"text": "Saint Margaret", "sub": "watched over women in childbirth",
                       "strip_y_top_pct": 79, "strip_y_bottom_pct": 93}}
    caption = {"id": "caption", "technique": "X-ANN-02", "start": {"t": start}, "dur": 2,
               "params": {"title": "Saint Margaret of Antioch", "strip_y_top_pct": top, "strip_y_bottom_pct": 100}}
    shot, notes = {"moment": "m62", "overlays": [card, caption]}, []
    _drop_overlapping_captions(shot, Timing({"words": [], "duration": 5}), load_bundle('gae'), notes)
    assert shot["overlays"] == ([card] if dropped else [card, caption])
    assert any("overlaps a name card" in note["what"] for note in notes) is dropped


def test_bellini_frame_keeps_the_whole_picture_above_its_caption(arnolfini):
    shots, _ = compose_moments(arnolfini, {"id": "m34", "show": {"picture": BELLINI}})
    shot = shots["m34"]
    caption = artwork_caption(shot)
    assert caption["params"]["title"] == MADONNA
    strip_top = caption["params"]["strip_y_top_pct"] * 10.8
    for key in shot["params"]["camera"]:
        left = 960 - key["cx"] * key["zoom"]
        right = 960 + (500 - key["cx"]) * key["zoom"]
        top = 540 - key["cy"] * key["zoom"]
        bottom = 540 + (733 - key["cy"]) * key["zoom"]
        assert 0 <= left < right <= 1920
        assert 0 <= top < bottom < strip_top


def test_rug_push_fills_more_of_the_frame(arnolfini):
    _, picks = arnolfini
    shots, _ = compose_moments(arnolfini, {"id": "m33", "move": "push", "show": {"region": "RUG_CLOSE"},
                                          "about": "rug", "say": [{"point": [{"region": "RUG", "word": 1}]}]})
    shot = shots["m33"]
    end = shot["params"]["camera"][-1]
    assert (end["cx"], end["cy"]) == (2131, 3730)
    assert end["zoom"] > 1.0
    regions = picks["assets"]["arnolfini"]["regions"]
    for name in ("RUG_CLOSE", "RUG"):
        assert box_inside_frame(region_point_box(regions[name]), end["cx"], end["cy"], end["zoom"], tol=0)[0]


def test_cherry_hold_gives_the_tree_its_own_sharp_edge_view(arnolfini):
    _, picks = arnolfini
    previous = {"id": "couple", "show": {"region": "MAN_HEAD"}, "about": "giovanni"}
    cherry = {"id": "m40", "show": {"region": "CHERRY_TREE"}, "about": "cherry_tree",
              "say": [{"point": [{"region": "CHERRY_TREE", "word": 5}]}]}
    shots, _ = compose_moments(arnolfini, previous, cherry)
    shot = shots["m40"]
    asset = picks["assets"]["arnolfini"]
    cap = sharp_limit(asset["width"], asset["height"])
    for key in shot["params"]["camera"]:
        assert key["cx"] == pytest.approx(960 / key["zoom"], abs=0.02)
        assert key["cy"] == 1378
        assert 0.97 * cap <= key["zoom"] <= cap
    assert shot["params"]["camera"][-1]["zoom"] == cap
    assert any(o["technique"] in ("AN-01", "X-HI-01") and o["params"]["at"] == "CHERRY_TREE" for o in shot["overlays"])


def test_nearby_hold_does_not_absorb_the_pointed_detail_view(arnolfini):
    visual, picks = arnolfini
    visual["cast"] = [c for c in visual["cast"] if c["kind"] == "thing"]
    picks["assets"]["arnolfini"]["regions"]["WINDOW"] = {"x": 440, "y": 1460, "rx": 120, "ry": 160}
    shots, notes = compose_moments(arnolfini, {"id": "window", "show": {"region": "WINDOW"}},
                                   {"id": "m40", "show": {"region": "CHERRY_TREE"}, "about": "cherry_tree",
                                    "say": [{"point": [{"region": "CHERRY_TREE", "word": 5}]}]})
    assert not any(n["moment"] == "m40" and "kept the view" in n["what"] for n in notes)
    assert shots["m40"]["slots"]["image"]["region"] == "CHERRY_TREE"


def test_legacy_caption_composes_identically_to_the_base(arnolfini):
    import hashlib
    import json

    shots, notes = compose_moments(arnolfini, {"id": "single", "show": {"picture": ROGIER}},
                                   {"id": "pair", "show": {"pair": [{"picture": ROGIER}, {"picture": BELLINI}]}})
    caption = artwork_caption(shots["single"])["params"]
    assert caption.pop("look") == "strip"
    assert caption["artist_year"] == ""
    for field in ("x_pct", "bottom_pct", "title_cap_pct", "second_cap_pct", "shadow"):
        caption.pop(field)
    for side in ("left", "right"):
        assert shots["pair"]["params"].pop(f"caption_{side}_look") == "center"
        assert shots["pair"]["params"][f"caption_{side}_sub"] == ""

    # Recorded by running these same fixtures at a7a3f2c, before the new spec keys.
    digest = hashlib.sha256(json.dumps([shots, notes], sort_keys=True).encode()).hexdigest()
    assert digest == "47697c62116f852e112a61f6be7aa7e73bceb6775bfef67d8f4a443f85db7bd0"


def test_two_line_picture_caption_and_one_line_panel_use_plain_look(arnolfini):
    from bti.compose.composer import _strip_box
    from bti.engine.registry import load_bundle
    from bti.engine.vfx import H

    visual, picks = arnolfini
    picks["assets"][ROGIER].update(caption=ANNUNCIATION, caption_by="Netherlands, about 1435")
    visual["captions"][BELLINI] = {"title": MADONNA, "by": ""}
    shots, _ = compose_moments(arnolfini, {"id": "single", "show": {"picture": ROGIER}},
                               {"id": "pair", "show": {"pair": [{"picture": ROGIER}, {"picture": BELLINI}]}})
    shot = shots["single"]
    caption = artwork_caption(shot)
    p = caption["params"]
    assert (p["look"], p["title"], p["artist_year"]) == ("plain", ANNUNCIATION, "Netherlands, about 1435")
    bundle = load_bundle("gae")
    _, top, _, bottom = _strip_box(caption, bundle)
    last = shot["params"]["camera"][-1]
    picture_bottom = H / 2 + (picks["assets"][ROGIER]["height"] - last["cy"]) * last["zoom"]
    assert picture_bottom < top < bottom
    one_line = {**caption, "params": {**p, "artist_year": ""}}
    _, one_top, _, _ = _strip_box(one_line, bundle)
    assert one_top > top

    params = shots["pair"]["params"]
    assert params["caption_left_look"] == params["caption_right_look"] == "plain"
    assert params["caption_left_sub"] == "Netherlands, about 1435"
    assert params["caption_right_sub"] == ""


def test_name_card_still_replaces_both_lines_of_panel_caption(arnolfini):
    visual, _ = arnolfini
    visual["captions"][ROGIER] = {"title": ANNUNCIATION, "by": "Netherlands, about 1435"}
    visual["cast"].append({"id": "angel", "kind": "person", "name": "Gabriel", "sub": "",
                           "strip": True, "shown_by": [{"picture": ROGIER}]})
    shots, _ = compose_moments(arnolfini, {"id": "pair", "show": {"pair": [{"picture": ROGIER}, {"picture": BELLINI}]},
                                          "say": [{"intro": "angel", "word": 1}]})
    params = shots["pair"]["params"]
    assert (params["caption_left"], params["caption_left_sub"], params["caption_left_look"]) == ("Gabriel", "", "center")
