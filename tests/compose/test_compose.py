import json
from pathlib import Path

import pytest

from bti.compose import compose
from bti.engine import registry
from bti.engine import storyboard
from bti.engine.timing import Timing


def fixture(name):
    root = Path(__file__).parents[1] / "visual" / "fixtures" / name
    return tuple(json.loads((root / (part + ".json")).read_text(encoding="utf-8"))
                 for part in ("visual", "timing", "picks"))


def extend_first_shot(visual, timing):
    for word in timing["words"][visual["moments"][0]["w1"]:]:
        word["s"] += 4.0
        word["e"] += 4.0
    timing["duration"] += 4.0


def test_landscape_is_deterministic_and_engine_valid():
    visual, timing, picks = fixture("landscape")
    first, notes = compose(visual, timing, picks, {"id": "gae"})
    second, other_notes = compose(visual, timing, picks, {"id": "gae"})
    assert first == second and notes == other_notes
    assert json.dumps(first, ensure_ascii=False).encode() == json.dumps(second, ensure_ascii=False).encode()
    issues = storyboard.validate(first, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"]
    assert all(shot.get("moment") for shot in first["shots"])


def test_intro_and_picture_caption_are_only_sourced_from_script_and_pool():
    visual, timing, picks = fixture("landscape")
    visual["moments"] = visual["moments"][:2]
    timing["duration"] = 9.0
    for word in timing["words"][5:]:
        word["s"] += 1.5
        word["e"] += 1.5
    visual["cast"][0].update(kind="person", name="Village", strip=True, sub="by the water")
    visual["moments"][0]["say"] = [{"intro": "village", "word": 1}]
    picks["assets"]["B"] = {"kind": "image", "file": "b.png", "width": 400, "height": 300, "caption": "A river view"}
    visual["moments"][1]["show"] = {"picture": "B"}
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert sb["shots"][0]["overlays"][0]["params"]["text"] == "Village"
    # name strips fade as measured (style label_strip): 0.1 s in, 0.2 s out
    assert sb["shots"][0]["overlays"][0]["params"]["pop_in_s"] == pytest.approx(0.1)
    assert sb["shots"][0]["overlays"][0]["params"]["fade_out_s"] == pytest.approx(0.2)
    assert sb["shots"][1]["overlays"][0]["params"]["title"] == "A river view"
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"]


def test_unneeded_thing_and_place_on_painting_have_no_namecard():
    for kind, reason in [('thing', 'later chapter'), ('place', 'main painting')]:
        visual, timing, picks = fixture('landscape')
        visual['cast'][0].update(kind=kind, name='Village', strip=True, term=True)
        visual['moments'][0]['say'] = [{'intro': 'village', 'word': 1}]
        sb, notes = compose(visual, timing, picks, {'id': 'gae'})
        assert not any(o['technique'] == 'X-ANN-01' for s in sb['shots'] for o in s['overlays'])
        assert any(n['rule'] == 'C4' and reason in n['what'] for n in notes)


def test_unresolved_map_uses_declared_fallback_and_notes():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0]["show"] = {"map": {"places": ["A", "B"]}, "else": {"region": "VILLAGE"}}
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert sb["shots"][0]["slots"]["image"]["region"] == "VILLAGE"
    assert any(n["moment"] == "m0001" and n["rule"] == "C7" for n in notes)


def test_points_only_mark_small_non_person_targets():
    visual, timing, picks = fixture("landscape")
    extend_first_shot(visual, timing)
    visual["moments"][0]["show"] = {"whole": True}
    visual["moments"][0]["say"] = [{"point": [{"region": "VILLAGE", "word": 0}]}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert sb["shots"][0]["overlays"][0]["technique"] == "AN-01"
    visual["cast"][0]["kind"] = "person"
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] in ("HI-01", "AN-01") for o in sb["shots"][0]["overlays"])
    assert any(n["rule"] == "C6" for n in notes)


def test_devices_follow_intent_without_sample_data():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0]["say"] = [{"read": {"region": "VILLAGE", "text": "a written phrase"}},
                                    {"number": {"text": "12", "of": "houses"}}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    overlays = {ov["technique"]: ov for ov in sb["shots"][0]["overlays"]}
    assert overlays["DOC-01"]["params"]["reading"] == "a written phrase"
    assert overlays["DOC-01"]["params"]["original"] == ""
    assert overlays["NUM-01"]["params"]["rows"][0]["value"] == "12"
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"]


def _joined_reading_case(intro_word, *, trailing_view=False):
    visual, timing, picks = fixture("landscape")
    count = 4 if trailing_view else 2
    visual["moments"] = visual["moments"][:count]
    timing["words"] = timing["words"][:count * 5]
    timing["beats"] = timing["beats"][:count]
    timing["chapters"][0]["w1"] = count * 5
    timing["duration"] = count * 2.5
    visual["cast"][0].update(kind="person", name="Mira", strip=True, shown_by=[{"whole": True}])
    timing["words"][intro_word]["w"] = "Mira"
    visual["moments"][0].update(show={"whole": True}, say=[{"intro": "village", "word": intro_word}])
    visual["moments"][1].update(show={"whole": True}, say=[{"read": {"region": "RIVER", "text": "Written words"}}])
    if trailing_view:
        picks["assets"]["B"] = {"kind": "image", "file": "other.png", "width": 400, "height": 300}
        visual["moments"][2].update(show={"picture": "B"})
        visual["moments"][3].update(show={"whole": True})
        timing["duration"] += 2
    return visual, timing, picks


@pytest.mark.parametrize(("intro_word", "cue"), [(1, 2.5), (4, 3.5)])
def test_joined_reading_starts_on_its_word_after_unrelated_name_card(intro_word, cue):
    visual, timing, picks = _joined_reading_case(intro_word)
    timing["duration"] = 8
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert any(n["moment"] == "m0002" and n["rule"] == "C1" and "joined" in n["what"] for n in notes)
    shot = sb["shots"][0]
    overlays = {o["technique"]: o for o in shot["overlays"]}
    card, reading = overlays["X-ANN-01"], overlays["DOC-01"]
    assert card["dur"] >= 1.5
    assert card["start"]["t"] + card["dur"] == pytest.approx(cue)
    assert reading["start"]["t"] == pytest.approx(cue)
    assert reading["params"]["lit"][0]["at"] == reading["params"]["reading_at"] == 0
    assert reading["params"]["ramp_s"] > 0
    assert reading["dur"] >= 3.0
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"]


@pytest.mark.parametrize("trailing_view", [False, True])
def test_joined_reading_without_room_moves_to_matching_view_or_has_c7_note(trailing_view):
    visual, timing, picks = _joined_reading_case(4, trailing_view=trailing_view)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    readings = [(s["moment"], o) for s in sb["shots"] for o in s["overlays"] if o["technique"] == "DOC-01"]
    if trailing_view:
        assert [mid for mid, _ in readings] == ["m0004"]
        assert readings[0][1]["dur"] >= 3.0
        assert any(n["moment"] == "m0002" and n["rule"] == "C7" and "moved" in n["what"] for n in notes)
    else:
        assert readings == []
        assert any(n["moment"] == "m0002" and n["rule"] == "C7" and n.get("reason") == "reading_minimum" for n in notes)


def test_joined_reading_does_not_wait_for_its_own_subjects_card():
    visual, timing, picks = _joined_reading_case(4)
    visual["cast"][0]["shown_by"].append({"region": "RIVER"})
    timing["duration"] = 8
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    overlays = {o["technique"]: o for o in sb["shots"][0]["overlays"]}
    card, reading = overlays["X-ANN-01"], overlays["DOC-01"]
    assert reading["start"]["t"] == pytest.approx(timing["words"][5]["s"])
    assert card["start"]["t"] + card["dur"] > reading["start"]["t"]


@pytest.mark.parametrize(("intent", "technique"), [
    ({"point": [{"region": "RIVER", "word": 5}]}, "AN-01"),
    ({"labels": [{"region": "RIVER", "text": "Waterway"}]}, "KEY-01"),
    ({"number": {"text": "12", "of": "boats"}}, "NUM-01"),
])
def test_joined_later_devices_start_at_or_after_their_own_moment(intent, technique):
    visual, timing, picks = _joined_reading_case(1)
    timing["duration"] = 8
    visual["moments"][0].update(show={"region": "RIVER"}, say=[])
    visual["moments"][1].update(show={"region": "RIVER"}, say=[intent])
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert len(sb["shots"]) == 1
    overlay = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == technique)
    assert overlay["start"]["t"] == pytest.approx(timing["words"][5]["s"])


def test_joined_pointer_cannot_borrow_time_before_its_moment():
    visual, timing, picks = _joined_reading_case(1)
    visual["moments"][0]["say"] = []
    visual["moments"][1]["say"] = [{"point": [{"region": "RIVER", "word": 5}]}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] in ("AN-01", "X-HI-01") for o in sb["shots"][0]["overlays"])
    assert any(n["moment"] == "m0002" and n["rule"] == "C6" and n.get("reason") == "hold" for n in notes)


def _distinct_views(picks, factor=10):
    """The landscape fixture is 400 x 300 px: every region frame shows the whole picture, so its moments are one view and
    are joined (camcalm, genuinely). Ten times larger, its regions are distinct views again, as these tests need."""
    asset = picks["assets"][picks["main_asset"]]
    asset["width"] *= factor
    asset["height"] *= factor
    for region in asset["regions"].values():
        for axis in ("x", "y", "rx", "ry"):
            if axis in region:
                region[axis] *= factor


def test_recompose_preserves_locked_shot_exactly():
    visual, timing, picks = fixture("landscape")
    _distinct_views(picks)
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    locked = sb["shots"][1]
    locked["locked"] = True
    locked["note"] = "owner edit"
    again, _ = compose(visual, timing, picks, {"id": "gae"}, sb)
    assert next(s for s in again["shots"] if s.get("moment") == locked["moment"]) == locked


def test_identity_is_applied_without_changing_locked_shots():
    visual, timing, picks = fixture("landscape")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert sb.get("identity", {}).get("style")
    sb["shots"][0]["locked"] = True
    kept = sb["shots"][0].copy()
    recomposed, _ = compose(visual, timing, picks, {"id": "gae"}, sb)
    assert recomposed["shots"][0] == kept


def test_opening_uses_entire_painting_when_voice_has_lead():
    visual, timing, picks = fixture("landscape")
    for word in timing["words"]:
        word["s"] += 3
        word["e"] += 3
    timing["duration"] += 3
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert sb["shots"][0]["id"] == "s0000"
    assert sb["shots"][0]["start"] == {"t": 0.0}
    assert sb["shots"][1]["start"]["t"] < timing["words"][0]["s"]


def test_new_storyboard_uses_the_artwork_record_for_the_opening(tmp_path):
    visual, timing, picks = fixture("landscape")
    for word in timing["words"]:
        word["s"] += 3
        word["e"] += 3
    timing["duration"] += 3
    timing["chapters"][0]["lead"] = {"kind": "plain", "start": 0, "end": 3}
    artwork = {"title": "Chalk Cliffs on Rügen", "artist": "Caspar David Friedrich", "year": "c. 1818"}
    (tmp_path / "project.json").write_text(json.dumps(artwork), encoding="utf-8")
    picks["assets"][picks["main_asset"]].update(
        title="Caspar David Friedrich - Kreidefelsen auf Rügen (1818)", artist="Caspar David Friedrich", year="1818")

    sb, _ = compose(visual, timing, picks, "gae", project_dir=tmp_path)
    assert sb["title"] == artwork["title"]
    assert sb["meta"] == artwork
    label = next(o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "ID-LABEL-01")
    assert label["params"]["title"] == artwork["title"]
    assert label["params"]["artist_year"] == "Caspar David Friedrich, c. 1818"


def test_chapter_lead_becomes_identity_mark():
    visual, timing, picks = fixture("landscape")
    for word in timing["words"][25:]:
        word["s"] += 3
        word["e"] += 3
    timing["duration"] += 3
    for beat in timing["beats"]:
        beat["chapter"] = "c1" if beat["w0"] < 25 else "c2"
    timing["chapters"] = [{"id": "c1", "name": "One"},
                          {"id": "c2", "name": "Two", "lead": {"kind": "card", "start": 12.5, "end": 15.5}}]
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert any(shot["technique"].startswith("ID-MARK-") for shot in sb["shots"])


def test_generated_shape_valid_forms_have_no_engine_errors():
    import random
    rng = random.Random(42)
    forms = ["whole", "region", "picture", "pair", "map", "number", "point", "read", "labels"]
    for run in range(45):
        visual, timing, picks = fixture("landscape")
        for key in ("B", "C"):
            picks["assets"][key] = {"file": key + ".png", "kind": "image", "width": 400,
                                     "height": 300, "caption": "Recorded artwork"}
        for moment in visual["moments"]:
            form = rng.choice(forms)
            if form == "whole":
                moment["show"] = {"whole": True}
            elif form == "picture":
                moment["show"] = {"picture": "B"}
            elif form == "pair":
                moment["show"] = {"pair": [{"picture": "B"}, {"picture": "C"}]}
            elif form == "map":
                moment["show"] = {"map": {"places": ["A", "B"]}, "else": {"whole": True}}
            elif form == "number":
                moment["say"] = [{"number": {"text": "12", "of": "houses"}}]
            elif form == "point":
                moment["say"] = [{"point": [{"region": "VILLAGE", "word": moment["w0"]}]}]
            elif form == "read":
                moment["say"] = [{"read": {"region": "VILLAGE", "text": "Written words"}}]
            elif form == "labels":
                moment["say"] = [{"labels": [{"region": name, "text": name.title()} for name in ("VILLAGE", "RIVER", "BRIDGE")]}]
        sb, _ = compose(visual, timing, picks, {"id": "gae"})
        issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
        assert not [issue for issue in issues if issue["level"] == "error"], (run, issues)


def test_map_uses_osm_pool_record_coordinates():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["map"] = {"file": "map.png", "kind": "image", "width": 400, "height": 300,
                               "title": "Map of Oslo", "credit": {"source": "osm", "source_url": "https://www.openstreetmap.org/#map=12/59.9133/10.7390"}}
    visual["moments"][0]["show"] = {"map": {"places": ["Oslo", "Bergen"], "picture": "map"}, "else": {"whole": True}}
    timing["words"][5]["s"] = 3.1
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    map_shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert map_shot["technique"] != "MAP-01"
    assert any(n["rule"] == "C7" for n in notes)


def test_module_cli_writes_requested_output(tmp_path):
    import subprocess
    import sys
    fixture_dir = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    output = tmp_path / "storyboard.json"
    run = subprocess.run([sys.executable, "-m", "bti.compose", str(fixture_dir), "--out", str(output)],
                         capture_output=True, text=True, check=True)
    assert not run.stdout
    assert json.loads(output.read_text(encoding="utf-8"))["schema"] == "bti.storyboard/1"


def test_missing_label_region_is_noted_without_engine_error():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0]["say"] = [{"labels": [{"region": region, "text": region} for region in ("MISSING", "RIVER", "BRIDGE")]}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert any(n["rule"] == "C7" and "MISSING" in n["what"] for n in notes)
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [i for i in issues if i["level"] == "error"]


def test_strip_omits_repeated_name_from_subtitle_with_note():
    visual, timing, picks = fixture("landscape")
    subject = visual["cast"][0]
    subject.update(kind="person", name="Village", sub="the village by the river", strip=True)
    visual["moments"][0]["say"] = [{"intro": "village", "word": 0}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    strip = next(o for o in sb["shots"][0]["overlays"] if o["technique"] == "X-ANN-01")
    assert "village" not in strip["params"]["sub"].lower()
    assert any(n["rule"] == "C4" for n in notes)


def test_single_short_program_omits_device_with_note_and_validates():
    visual, timing, picks = fixture("landscape")
    visual["moments"] = visual["moments"][:1]
    visual["moments"][0]["say"] = [{"number": {"text": "12", "of": "houses"}}]
    timing["duration"] = 2.5
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert any(n["rule"] == "C8" and "NUM-01" in n["what"] for n in notes)
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [i for i in issues if i["level"] == "error"]


def test_still_life_fixture_is_engine_valid_and_repeatable():
    visual, timing, picks = fixture("still_life")
    first, notes = compose(visual, timing, picks, {"id": "gae"})
    assert (first, notes) == compose(visual, timing, picks, {"id": "gae"})
    issues = storyboard.validate(first, Timing(timing), registry.load_bundle("gae"))
    assert not [i for i in issues if i["level"] == "error"]


def test_late_name_gets_room_without_repeating_it_early():
    visual, timing, picks = fixture("landscape")
    _distinct_views(picks)
    member = visual["cast"][0]
    member.update(kind="person", name="A Person", strip=True, sub="")
    visual["moments"][0]["say"] = [{"intro": member["id"], "word": 4}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    strip = next(o for o in shot["overlays"] if o["technique"] == "X-ANN-01")
    assert strip["start"]["t"] == timing["words"][4]["s"]
    assert strip["dur"] >= 1.5
    assert sum(o["technique"] == "X-ANN-01" for s in sb["shots"] for o in s.get("overlays", [])) == 1
    assert any(n["rule"] == "C4" for n in notes)


def test_locked_start_near_cut_does_not_create_a_flash():
    visual, timing, picks = fixture("landscape")
    _distinct_views(picks)
    first, _ = compose(visual, timing, picks, {"id": "gae"})
    first["shots"][1]["start"] = {"t": 2.9}
    first["shots"][1]["locked"] = True
    locked = first["shots"][1].copy()
    result, notes = compose(visual, timing, picks, {"id": "gae"}, first)
    assert locked in result["shots"]
    spans = [Timing(timing).resolve(s["start"]) for s in result["shots"]] + [timing["duration"]]
    assert all(b - a >= 2.5 - 1e-6 for a, b in zip(spans, spans[1:]) if b != 5.0)
    assert any(n["rule"] == "C8" for n in notes)


def test_caption_comes_from_pool_after_recompose():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["B"] = {"kind": "image", "file": "b.png", "width": 400, "height": 300, "caption": "Pool caption"}
    visual["moments"][1]["show"] = {"picture": "B"}
    visual["moments"][2]["show"] = {"picture": "B"}
    first, _ = compose(visual, timing, picks, {"id": "gae"})
    first["assets"]["B"].pop("caption", None)
    second, _ = compose(visual, timing, picks, {"id": "gae"}, first)
    picture = next(s for s in second["shots"] if s.get("moment") == "m0002")
    assert any(o["technique"] == "X-ANN-02" and o["params"]["title"] == "Pool caption" for o in picture["overlays"])


def test_low_resolution_region_frames_use_the_minimum_filling_zoom():
    from bti.engine.viewchecks import cover_zoom

    visual, timing, picks = fixture("landscape")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    region_shots = [shot for shot in sb["shots"] if shot["slots"].get("image", {}).get("region")]
    assert region_shots
    assert all(key["zoom"] == cover_zoom(400, 300) for shot in region_shots for key in shot["params"]["camera"])


def test_small_point_inside_person_box_is_allowed_unless_listed_on_the_cast():
    visual, timing, picks = fixture("landscape")
    extend_first_shot(visual, timing)
    regions = picks["assets"]["A"]["regions"]
    regions["FIGURE"] = {"x": 200, "y": 150, "rx": 170, "ry": 125}
    regions["BOOK"] = {"x": 200, "y": 150, "rx": 5, "ry": 5}
    visual["cast"].append({"id": "person", "kind": "person", "name": "A person", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "FIGURE"}]})
    visual["moments"][0]["show"] = {"whole": True}
    visual["moments"][0]["say"] = [{"point": [{"region": "BOOK", "word": 0}]}]
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert any(o["technique"] == "AN-01" for o in sb["shots"][0]["overlays"])
    visual["cast"][-1]["shown_by"].append({"region": "BOOK"})
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] in ("AN-01", "X-HI-01", "HI-01") for o in sb["shots"][0]["overlays"])


def test_point_partially_overlapping_person_is_not_assumed_person():
    visual, timing, picks = fixture("landscape")
    extend_first_shot(visual, timing)
    regions = picks["assets"]["A"]["regions"]
    regions["HEAD"] = {"x": 150, "y": 150, "rx": 12, "ry": 12}
    regions["BAND"] = {"x": 170, "y": 150, "rx": 12, "ry": 12}
    visual["cast"].append({"id": "p", "kind": "person", "name": "A person", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "HEAD"}]})
    visual["moments"][0]["show"] = {"whole": True}
    visual["moments"][0]["say"] = [{"point": [{"region": "BAND", "word": 0}]}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert any(o["technique"] == "AN-01" for o in sb["shots"][0]["overlays"])


def test_pair_uses_simultaneous_panels_and_captions():
    visual, timing, picks = fixture("landscape")
    for key in ("B", "C"):
        picks["assets"][key] = {"file": key + ".png", "kind": "image", "width": 400, "height": 300, "caption": key + " caption"}
    visual["moments"][0]["show"] = {"pair": [{"picture": "B"}, {"picture": "C"}]}
    visual["moments"][1]["show"] = visual["moments"][0]["show"]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["params"]["entrance"] == "together"
    assert shot["params"]["caption_left"] == "B caption"
    assert shot["params"]["caption_right"] == "C caption"


def test_pair_resolves_found_want_to_picture_slot():
    visual, timing, picks = fixture("landscape")
    for key in ("B", "C"):
        picks["assets"][key] = {"file": key + ".png", "kind": "image", "width": 400, "height": 300, "caption": key + " caption"}
    visual["wanted"] = [{"id": "w1", "status": "found", "picture": "B"}]
    visual["moments"][0]["show"] = {"pair": [{"want": "w1", "else": {"region": "VILLAGE"}}, {"picture": "C"}]}
    visual["moments"][1]["show"] = visual["moments"][0]["show"]

    sb, _ = compose(visual, timing, picks, {"id": "gae"})

    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] == "LAY-01"
    assert shot["slots"] == {"left": {"asset": "B"}, "right": {"asset": "C"}}
    assert shot["params"]["caption_left"] == "B caption"
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]


@pytest.mark.parametrize(("fallback", "want_first"), [({"region": "VILLAGE"}, True), ({"whole": True}, False)],
                         ids=["region", "whole"])
def test_pair_holds_remaining_picture_when_want_not_found(fallback, want_first):
    visual, timing, picks = fixture("landscape")
    picks["assets"]["B"] = {"file": "B.png", "kind": "image", "width": 400, "height": 300, "caption": "B caption"}
    visual["wanted"] = [{"id": "w1", "status": "none", "picture": None}]
    want, picture = {"want": "w1", "else": fallback}, {"picture": "B"}
    visual["moments"][0]["show"] = {"pair": [want, picture] if want_first else [picture, want]}
    visual["moments"][1]["show"] = visual["moments"][0]["show"]

    sb, notes = compose(visual, timing, picks, {"id": "gae"})

    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] == "X-LAY-01"
    assert shot["slots"] == {"image": {"asset": "B"}}
    assert len({(key["cx"], key["cy"], key["zoom"]) for key in shot["params"]["camera"]}) == 1
    assert any(n["moment"] == "m0001" and "LAY-01" in n["what"] and "fallback" in n["what"] for n in notes)
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]


def test_scorecard_recognizes_found_wanted_subject_in_pair():
    from bti.scorecard.visual import moments_subject_not_shown

    visual, timing, _ = fixture("landscape")
    visual["moments"] = visual["moments"][:1]
    visual["cast"][0]["shown_by"] = []
    visual["wanted"] = [{"id": "w1", "subject": "village", "status": "found", "picture": "B"}]
    visual["moments"][0].update(about="village", show={"pair": [
        {"picture": "C"}, {"want": "w1", "else": {"whole": True}},
    ]})

    assert moments_subject_not_shown(visual, timing) == []


def test_pair_uses_first_painting_fallback_when_both_wants_are_missing():
    visual, timing, picks = fixture("landscape")
    _distinct_views(picks)
    visual["wanted"] = [{"id": key, "status": "none", "picture": None} for key in ("w1", "w2")]
    visual["moments"][0].update(move="push", show={"pair": [
        {"want": "w1", "else": {"region": "VILLAGE"}},
        {"want": "w2", "else": {"whole": True}},
    ]})

    sb, notes = compose(visual, timing, picks, {"id": "gae"})

    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] == "STATIC-01"
    assert shot["slots"] == {"image": {"asset": "A", "region": "VILLAGE"}}
    assert any(n["moment"] == "m0001" and "first recorded fallback" in n["what"] for n in notes)


def test_caption_remains_fully_visible_through_borrowed_shot():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["B"] = {"kind": "image", "file": "b.png", "width": 400, "height": 300, "caption": "A caption"}
    visual["moments"][1]["show"] = {"picture": "B"}
    visual["moments"][2]["show"] = {"picture": "B"}
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0002")
    caption = next(o for o in shot["overlays"] if o["technique"] == "X-ANN-02")
    assert caption["params"]["pop_in_s"] == 0
    assert caption["params"]["fade_out_s"] == 0


def test_similar_small_fixture_views_are_kept():
    visual, timing, picks = fixture("landscape")
    visual["moments"][-1].update(show={"whole": True}, about=None, say=[])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert [s["slots"]["image"].get("region") for s in sb["shots"]] == ["VILLAGE", "CLOUD", None]
    assert any(n["rule"] == "C3" and "kept the view" in n["what"] for n in notes)



def test_closing_view_starts_on_time_when_its_mark_needs_a_longer_shot():
    visual, timing, picks = fixture("landscape")
    visual["moments"][-2].update(show={"whole": True}, about=None, say=[])
    closing = visual["moments"][-1]
    closing.update(show={"region": "WINDOW"}, about=None, say=[{"number": {"text": "1", "of": "window"}}])
    picks["assets"]["A"]["regions"]["WINDOW"].update(rx=85, ry=55)

    sb, _ = compose(visual, timing, picks, {"id": "gae"})

    assert sb["shots"][-1]["slots"]["image"]["region"] == "WINDOW"
    assert sb["shots"][-1]["start"] == {"t": timing["words"][closing["w0"]]["s"]}


def test_filled_fixture_cameras_still_target_distinct_regions():
    visual, timing, picks = fixture("landscape")
    _distinct_views(picks)
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    village = next(s for s in sb['shots'] if s.get('moment') == 'm0001')
    hill = next(s for s in sb['shots'] if s.get('moment') == 'm0006')
    assert village['params']['camera'][-1]['cy'] != hill['params']['camera'][-1]['cy']

def test_borrowed_picture_before_chapter_mark_keeps_its_floor():
    visual, timing, picks = fixture("landscape")
    for word in timing["words"][25:]:
        word["s"] += 3
        word["e"] += 3
    timing["duration"] += 3
    for beat in timing["beats"]:
        beat["chapter"] = "c1" if beat["w0"] < 25 else "c2"
    timing["chapters"] = [{"id": "c1", "name": "One"}, {"id": "c2", "name": "Two", "lead": {"kind": "card", "start": 12.5, "end": 15.5}}]
    picks["assets"]["B"] = {"file": "b.png", "kind": "image", "width": 400, "height": 300, "caption": "A painting"}
    visual["moments"][4]["show"] = {"picture": "B"}
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    tm = Timing(timing)
    times = [tm.resolve(s["start"]) for s in sb["shots"]] + [timing["duration"]]
    picture_index = next(i for i,s in enumerate(sb["shots"]) if s.get("slots", {}).get("image", {}).get("asset") == "B")
    assert times[picture_index + 1] - times[picture_index] >= 3.0 - 1e-6


def test_hand_and_plain_region_names_with_same_box_are_treated_the_same():
    for region_name in ('woman_hand', 'FINGERS_REST'):
        visual, timing, picks = fixture('landscape')
        picks['assets']['A']['regions'][region_name] = {'x': 200, 'y': 150, 'rx': 5, 'ry': 5}
        visual['moments'][0]['show'] = {'whole': True}
        visual['moments'][0]['say'] = [{'point': [{'region': region_name, 'word': 0}]}]
        sb, _ = compose(visual, timing, picks, {'id': 'gae'})
        assert any(o['technique'] == 'AN-01' for o in sb['shots'][0]['overlays'])


def test_composed_storyboard_skips_legacy_view_checks(monkeypatch):
    visual, timing, picks = fixture("landscape")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    calls = []
    def record(*args, **kwargs):
        calls.append(True)
        return []
    monkeypatch.setattr(storyboard.VC, "check", record)
    storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert calls == []


def test_shown_thing_without_point_does_not_invent_rings():
    visual, timing, picks = fixture("landscape")
    region = picks["assets"]["A"]["regions"]["VILLAGE"]
    region.update(x=200, y=150, rx=5, ry=5)
    for moment in visual["moments"][:3]:
        moment.update(about="village", show={"region": "VILLAGE"}, move="hold", say=[])
    for word in timing["words"]:
        word["s"] *= 1.5
        word["e"] *= 1.5
    timing["duration"] *= 1.5
    for i in (1, 6, 11):
        timing["words"][i]["w"] = "village"
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    rings = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "AN-01" and o["params"]["at"] == "VILLAGE"]
    assert rings == []


def test_point_mostly_overlapping_face_is_not_marked():
    visual, timing, picks = fixture("landscape")
    regions = picks["assets"]["A"]["regions"]
    regions["FACE"] = {"x": 200, "y": 150, "rx": 12, "ry": 12}
    regions["OBJECT"] = {"x": 208, "y": 150, "rx": 7, "ry": 7}
    visual["cast"].append({"id": "p", "kind": "person", "name": "Person", "shown_by": [{"region": "FACE"}]})
    visual["moments"][0].update(show={"whole": True}, say=[{"point": [{"region": "OBJECT", "word": 0}]}])
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] == "AN-01" for o in sb["shots"][0]["overlays"])


def test_shown_text_without_point_does_not_get_a_capped_ring():
    visual, timing, picks = fixture("landscape")
    visual["cast"][0].update(kind="text", name="signature")
    picks["assets"]["A"]["regions"]["VILLAGE"].update(x=200, y=150, rx=5, ry=44)
    visual["moments"][0].update(about="village", show={"region": "VILLAGE"}, say=[])
    timing["words"][0]["w"] = "signature"
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] == "AN-01" for o in sb["shots"][0]["overlays"])


def test_recompose_drops_locked_shot_with_stale_narration_beat_or_anchor():
    visual, timing, picks = fixture("landscape")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    stale_locked = {
        "id": "s_old", "moment": "m_old", "beat": "b0130",
        "start": {"beat": "b0130", "at": 0}, "technique": "STATIC-01",
        "slots": {"image": {"asset": "A"}}, "params": {}, "intent": "point_at",
        "transition_in": None, "overlays": [], "locked": True, "source": "human", "note": "old",
    }
    sb["shots"].insert(0, stale_locked)
    recomposed, notes = compose(visual, timing, picks, {"id": "gae"}, sb)
    assert all(s.get("id") != "s_old" for s in recomposed["shots"])
    assert any("old narration line" in n["what"] or "outside the current timing" in n["what"] for n in notes)


def test_map_uses_resolved_script_places_and_route():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["map"] = {"file": "map.png", "kind": "image", "width": 400, "height": 300,
        "title": "Bản đồ Brugge", "places": [{"id": "p1", "name": "Lucca", "lonlat": [10.5, 43.8]},
                                                   {"id": "p2", "name": "Bruges", "lonlat": [3.2, 51.2]}]}
    visual["moments"][0]["show"] = {"map": {"places": ["Lucca, Italy", "Bruges, Belgium"], "picture": "map"}, "else": {"whole": True}}
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert [p["name"] for p in shot["params"]["places"]] == ["Lucca", "Bruges"]
    assert shot["params"]["route"]


def test_vietnamese_intro_is_omitted_with_note():
    visual, timing, picks = fixture("landscape")
    visual["cast"][0].update(kind="person", name="Bản đồ", strip=True, sub="")
    visual["moments"][0]["say"] = [{"intro": "village", "word": 1}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] == "X-ANN-01" for o in sb["shots"][0]["overlays"])
    assert any("Vietnamese" in n["what"] for n in notes)


def test_map_place_appears_when_spoken():
    visual, timing, picks = fixture('landscape')
    timing['words'][1]['w'] = 'Lucca'
    timing['words'][3]['w'] = 'Bruges'
    picks['assets']['map'] = {'file': 'map.png', 'kind': 'image', 'width': 400, 'height': 300,
        'places': [{'id': 'p1', 'name': 'Lucca', 'lonlat': [10.5, 43.8]},
                   {'id': 'p2', 'name': 'Bruges', 'lonlat': [3.2, 51.2]}]}
    visual['moments'][0]['show'] = {'map': {'places': ['Lucca, Italy', 'Bruges, Belgium'], 'picture': 'map'}, 'else': {'whole': True}}
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    shot = next(s for s in sb['shots'] if s.get('moment') == 'm0001')
    assert [p['at'] for p in shot['params']['places']] == [round(timing['words'][i]['s'] - shot['start']['t'], 3) for i in (1, 3)]


def test_map_labels_follow_route_when_speech_mentions_origin_last():
    visual, timing, picks = fixture('landscape')
    timing['words'][1]['w'], timing['words'][3]['w'] = 'England', 'Bruges'
    picks['assets']['map'] = {'file': 'map.png', 'kind': 'image', 'width': 400, 'height': 300,
        'places': [{'id': 'p1', 'name': 'Bruges', 'lonlat': [3.2, 51.2]},
                   {'id': 'p2', 'name': 'England', 'lonlat': [-1.2, 52.5]}]}
    visual['moments'][0]['show'] = {'map': {'places': ['Bruges', 'England'], 'picture': 'map'}, 'else': {'whole': True}}
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    shot = next(s for s in sb['shots'] if s.get('moment') == 'm0001')
    assert shot['params']['places'][0]['at'] <= shot['params']['places'][1]['at']
    assert any('journey order' in n['what'] for n in notes)


def test_vietnamese_key_label_is_removed_without_invalidating_remaining_labels():
    visual, timing, picks = fixture('landscape')
    visual['moments'][0]['say'] = [{'labels': [{'region': 'VILLAGE', 'text': 'Người làng'},
                                                 {'region': 'RIVER', 'text': 'River'}]}]
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    ov = next(o for o in sb['shots'][0]['overlays'] if o['technique'] == 'KEY-01')
    assert [row['text'] for row in ov['params']['labels']] == ['River']
    assert any('Vietnamese' in n['what'] for n in notes)
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle('gae')) if i['level'] == 'error']


def test_long_map_route_connects_every_place_with_engine_limit():
    visual, timing, picks = fixture('landscape')
    names = ['Place%d' % n for n in range(6)]
    picks['assets']['map'] = {'file': 'map.png', 'kind': 'image', 'width': 400, 'height': 300,
        'places': [{'id': 'p%d' % (i + 1), 'name': name, 'lonlat': [i, 45]} for i, name in enumerate(names)]}
    visual['moments'][0]['show'] = {'map': {'places': names, 'picture': 'map'}, 'else': {'whole': True}}
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    shot = next(s for s in sb['shots'] if s.get('moment') == 'm0001')
    route = shot['params']['route']
    assert len(route) == 4 and route[-1]['from'] == 'p4' and route[-1]['to'] == 'p6'
    assert route[-1]['via'] == '4, 45'


def test_locked_map_with_vietnamese_label_uses_valid_fallback():
    visual, timing, picks = fixture('landscape')
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    shot = sb['shots'][0]
    shot['locked'] = True
    shot['technique'] = 'MAP-01'
    shot['slots'] = {}
    shot['params'] = {'places': [{'id': 'p1', 'name': 'Bản đồ', 'lonlat': [3, 51]}], 'route': []}
    result, notes = compose(visual, timing, picks, {'id': 'gae'}, sb)
    kept = next(s for s in result['shots'] if s['id'] == shot['id'])
    assert kept['technique'] == 'STATIC-01'
    assert any('Vietnamese map label' in n['what'] for n in result['compose_notes'])
    assert not [i for i in storyboard.validate(result, Timing(timing), registry.load_bundle('gae')) if i['level'] == 'error']


def test_pointer_is_never_invented_for_shown_thing():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0].update(about="village", show={"region": "VILLAGE"}, say=[])
    visual["cast"][0]["kind"] = "thing"
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert not any(o["technique"] in ("AN-01", "HI-01", "X-HI-01") for o in sb["shots"][0]["overlays"])


def test_reading_replaces_pointer_to_same_region():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0]["show"] = {"whole": True}
    visual["moments"][0]["say"] = [{"point": [{"region": "VILLAGE", "word": 0}]},
                                      {"read": {"region": "VILLAGE", "text": "A phrase"}}]
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    overlays = sb["shots"][0]["overlays"]
    assert any(o["technique"] == "DOC-01" for o in overlays)
    assert not any(o["technique"] in ("AN-01", "HI-01", "X-HI-01") for o in overlays)



def test_pointer_uses_camera_at_spoken_word(monkeypatch):
    import importlib
    module = importlib.import_module("bti.compose.composer")
    visual, timing, picks = fixture("landscape")
    extend_first_shot(visual, timing)
    visual["moments"][0].update(show={"whole": True}, say=[{"point": [{"region": "VILLAGE", "word": 0}]}])
    picks["assets"]["A"]["regions"]["VILLAGE"].update(x=200, y=150, rx=20, ry=20)
    def camera(*args, **kwargs):
        return [{"at": {"rel": 0}, "cx": 200, "cy": 150, "zoom": 1, "ease": "linear"},
                {"at": {"rel": 1}, "cx": 200, "cy": 150, "zoom": 8, "ease": "linear"}]
    monkeypatch.setattr(module, "build_main_camera", camera)
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert any(o["technique"] == "AN-01" for o in sb["shots"][0]["overlays"])


def test_pointer_does_not_overlap_reading_for_another_region():
    visual, timing, picks = fixture("landscape")
    visual["moments"][0].update(show={"whole": True}, say=[
        {"point": [{"region": "VILLAGE", "word": 0}]},
        {"read": {"region": "RIVER", "text": "A phrase"}},
    ])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    overlays = sb["shots"][0]["overlays"]
    assert any(o["technique"] == "DOC-01" for o in overlays)
    assert not any(o["technique"] in ("AN-01", "HI-01", "X-HI-01") for o in overlays)
    assert any(n.get("reason") == "device_overlap" for n in notes)


def test_explicit_point_on_same_region_is_drawn_at_most_twice():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["A"]["regions"]["VILLAGE"].update(x=200, y=150, rx=5, ry=5)
    for word in timing["words"]:
        word["s"] *= 1.5
        word["e"] *= 1.5
    timing["duration"] *= 1.5
    for moment, wi in zip(visual["moments"][:3], (1, 6, 11)):
        moment.update(show={"region": "VILLAGE"}, move="hold", say=[{"point": [{"region": "VILLAGE", "word": wi}]}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    pointers = [o for s in sb["shots"] for o in s.get("overlays", []) if o["technique"] in ("AN-01", "X-HI-01") and o["params"]["at"] == "VILLAGE"]
    assert len(pointers) == 2
    assert any(n.get("reason") == "repeat" and n.get("region") == "VILLAGE" for n in notes)


def test_locked_shots_count_toward_two_pointers_per_region():
    visual, timing, picks = fixture("landscape")
    picks["assets"]["A"]["regions"]["VILLAGE"].update(x=200, y=150, rx=5, ry=5)
    for moment, wi in zip(visual["moments"][:2], (0, 5)):
        moment.update(show={"whole": True}, say=[{"point": [{"region": "VILLAGE", "word": wi}]}])
    current, _ = compose(visual, timing, picks, {"id": "gae"})
    locked = current["shots"][-1]
    locked["locked"] = True
    locked["overlays"] = [{"id": "locked%d" % i, "technique": "AN-01", "params": {"at": "VILLAGE"}, "start": {"t": 23 + i}, "dur": 1} for i in range(2)]
    sb, notes = compose(visual, timing, picks, {"id": "gae"}, current)
    pointers = [o for shot in sb["shots"] for o in shot.get("overlays", []) if o.get("technique") in ("AN-01", "HI-01", "X-HI-01") and o.get("params", {}).get("at") == "VILLAGE"]
    assert len(pointers) <= 2
    assert any(n.get("reason") == "repeat" for n in notes)


def test_person_intro_on_whole_painting_draws_name_strip():
    visual, timing, picks = fixture('landscape')
    visual['cast'][0].update(kind='person', name='Village', strip=True, sub='')
    visual['moments'][0].update(show={'whole': True}, say=[{'intro': 'village', 'word': 1}])
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    assert any(o['technique'] == 'X-ANN-01' and o['params']['text'] == 'Village'
               for s in sb['shots'] for o in s.get('overlays', []))


def _late_word_fixture(*, next_show, same_subject_about=None):
    visual, timing, picks = fixture("landscape")
    words = []
    # Two sentences in b0001..b0003:
    # Sentence 0: words 0..6 (0.0..5.0s); Sentence 1: words 6..12 (5.0..10.0s);
    # Sentence 2: words 12..18 (10.0..15.0s).
    for idx in range(18):
        s = round(idx * (15.0 / 18.0), 4)
        e = round((idx + 1) * (15.0 / 18.0), 4)
        w = "word." if idx in (5, 11, 17) else "word"
        words.append({"w": w, "s": s, "e": e})
    timing["words"] = words
    timing["duration"] = 15.0
    timing["beats"] = [
        {"id": "b1", "w0": 0, "w1": 6, "start": 0.0, "end": 5.0},
        {"id": "b2", "w0": 6, "w1": 12, "start": 5.0, "end": 10.0},
        {"id": "b3", "w0": 12, "w1": 18, "start": 10.0, "end": 15.0},
    ]
    visual["cast"] = [
        {
            "id": "subject",
            "kind": "person",
            "name": "Subject",
            "also": [],
            "strip": True,
            "sub": "a textile merchant",
            "shown_by": [{"picture": "EXT"}],
        }
    ]
    picks["assets"]["EXT"] = {"kind": "image", "file": "ext.jpg", "width": 1920, "height": 5065, "regions": {}}
    picks["assets"]["OTHER"] = {"kind": "image", "file": "other.jpg", "width": 2000, "height": 1500, "regions": {}}
    visual["moments"] = [
        {"id": "m1", "line": "b1", "w0": 0, "w1": 6, "about": None, "show": {"whole": True}, "move": "hold", "from": "whole", "say": [], "why": "open"},
        {"id": "m2", "line": "b2", "w0": 6, "w1": 12, "about": "subject", "show": {"picture": "EXT"}, "move": "push", "from": "previous", "say": [{"intro": "subject", "word": 11}], "why": "subject"},
        {"id": "m3", "line": "b3", "w0": 12, "w1": 18, "about": same_subject_about, "show": next_show, "move": "hold", "from": "previous", "say": [], "why": "next"},
    ]
    return visual, timing, picks


def _main_intro(visual, picks):
    _distinct_views(picks)
    visual["cast"][0]["shown_by"] = [{"region": "VILLAGE"}]
    visual["moments"][1]["show"] = {"region": "VILLAGE"}


def test_late_intro_float_boundary_still_places_overlay():
    visual, timing, picks = _late_word_fixture(next_show={"region": "RIVER"})
    _main_intro(visual, picks)
    # Make word 11 start at 168.3261 and m3 start at 170.2013 so schedule extends m2 to 170.4261
    # (170.4261 - 168.3261 == 2.0999999999999943 in IEEE-754 float, just under 2.1).
    for idx, w in enumerate(timing["words"]):
        w["s"] += 159.1594
        w["e"] += 159.1594
    timing["words"][0]["s"] = 0.0
    timing["words"][11]["s"] = 168.3261
    timing["words"][11]["e"] = 169.0
    timing["words"][12]["s"] = 170.2013
    timing["words"][12]["e"] = 171.0
    timing["words"][17]["e"] = 175.0
    timing["duration"] = 175.0
    timing["beats"][0].update(start=0.0, end=164.0)
    timing["beats"][1].update(start=164.0, end=170.2013)
    timing["beats"][2].update(start=170.2013, end=175.0)
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m2")
    strips = [o for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    assert len(strips) == 1
    assert strips[0]["start"]["t"] == pytest.approx(164.1594)
    assert strips[0]["dur"] >= 2.099


def test_late_intro_starts_earlier_in_sentence_when_next_shot_is_different_and_pinned():
    visual, timing, picks = _late_word_fixture(next_show={"picture": "OTHER"})
    _main_intro(visual, picks)
    # Pin m3 (borrowed picture OTHER, different subject) at its 3.0s floor (12.0..15.0)
    # so schedule cannot extend m2 past 12.0s; word 11 starts at 11.3s, sentence starts at 5.0s.
    for idx in range(6, 12):
        timing["words"][idx]["s"] = 5.0 + (idx - 6) * 0.5 if idx < 11 else 11.3
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.4
    timing["words"][11]["e"] = 11.9
    for idx in range(12, 18):
        timing["words"][idx]["s"] = 12.0 + (idx - 12) * 0.4
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.35
    timing["words"][17]["e"] = 15.0
    timing["beats"][1]["end"] = 12.0
    timing["beats"][2].update(start=12.0, end=15.0)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m2")
    strips = [o for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    assert len(strips) == 1
    assert 5.0 - 1e-6 <= strips[0]["start"]["t"] < 11.3
    assert strips[0]["start"]["t"] + strips[0]["dur"] == pytest.approx(12.0, abs=1e-3)
    assert any(n["rule"] == "C4" and n["moment"] == "m2" and "started earlier" in n["what"] for n in notes)


def test_late_intro_never_starts_before_picture_on_screen():
    visual, timing, picks = _late_word_fixture(next_show={"picture": "OTHER"})
    _distinct_views(picks)
    # Make m2 share the sentence of m1 (one sentence spanning 0..12), and make m2 start at 7.0..12.0
    # with word 11 at 11.3s? Actually make m2 9.5..12.0 (main region) so sentence starts at 0.0s,
    # before m2's shot start 9.5s: intro must clamp to >= shot_start (9.5s), never 0.0s.
    visual["cast"][0]["shown_by"] = [{"region": "VILLAGE"}]
    visual["moments"][0]["w1"] = 8
    visual["moments"][1].update(w0=8, w1=12, show={"region": "VILLAGE"})
    for idx in range(12):
        timing["words"][idx]["w"] = "word." if idx == 11 else "word"
        timing["words"][idx]["s"] = idx * 0.8
        timing["words"][idx]["e"] = idx * 0.8 + 0.6
    timing["words"][8]["s"] = 9.5
    timing["words"][9]["s"] = 10.0
    timing["words"][10]["s"] = 10.5
    timing["words"][11]["s"] = 11.3
    timing["words"][11]["e"] = 11.9
    for idx in range(12, 18):
        timing["words"][idx]["s"] = 12.0 + (idx - 12) * 0.4
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.35
    timing["words"][17]["e"] = 15.0
    timing["beats"][0].update(w1=8, start=0.0, end=9.5)
    timing["beats"][1].update(w0=8, w1=12, start=9.5, end=12.0)
    timing["beats"][2].update(start=12.0, end=15.0)
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m2")
    strips = [o for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    assert len(strips) == 1
    assert strips[0]["start"]["t"] >= shot["start"]["t"] - 1e-6


def test_late_intro_ends_at_cut_to_borrowed_picture():
    visual, timing, picks = _late_word_fixture(next_show={"picture": "EXT"}, same_subject_about="subject")
    _distinct_views(picks)
    # m2 shows main-painting region VILLAGE and m3 shows borrowed picture EXT (both depict subject),
    # with m3 pinned at its 3.0s borrowed floor (12.0..15.0) and word 11 at 11.3s (0.7s before cut).
    visual["cast"][0]["shown_by"] = [{"region": "VILLAGE"}, {"picture": "EXT"}]
    visual["moments"][1]["show"] = {"region": "VILLAGE"}
    for idx in range(6, 12):
        timing["words"][idx]["s"] = 5.0 + (idx - 6) * 0.5 if idx < 11 else 11.3
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.4
    timing["words"][11]["e"] = 11.9
    for idx in range(12, 18):
        timing["words"][idx]["s"] = 12.0 + (idx - 12) * 0.4
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.35
    timing["words"][17]["e"] = 15.0
    timing["beats"][1]["end"] = 12.0
    timing["beats"][2].update(start=12.0, end=15.0)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    s2 = next(s for s in sb["shots"] if s.get("moment") == "m2")
    s3 = next(s for s in sb["shots"] if s.get("moment") == "m3")
    o2 = next(o for o in s2["overlays"] if o["technique"] == "X-ANN-01")
    assert not any(o["technique"] == "X-ANN-01" for o in s3["overlays"])
    assert o2["start"]["t"] + o2["dur"] == pytest.approx(s3["start"]["t"])
    assert o2["params"]["fade_out_s"] == pytest.approx(0.2)
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [i for i in issues if i["level"] == "error"]


def test_late_intro_dropped_when_neither_fits_has_explicit_c4_note():
    visual, timing, picks = _late_word_fixture(next_show={"picture": "OTHER"})
    _main_intro(visual, picks)
    # Make sentence 1 start at word 10 (11.0s) while m2 is 8.5..12.0 and m3 (OTHER) is pinned 12.0..15.0.
    # Only 1.0s from sentence start to cut, and required is 2.1s -> must drop with explicit C4 note.
    timing["words"][9]["w"] = "end."
    for idx in range(6, 12):
        timing["words"][idx]["s"] = 8.5 + (idx - 6) * 0.4 if idx < 10 else 11.0 + (idx - 10) * 0.4
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.35
    timing["words"][11]["e"] = 11.9
    for idx in range(12, 18):
        timing["words"][idx]["s"] = 12.0 + (idx - 12) * 0.4
        timing["words"][idx]["e"] = timing["words"][idx]["s"] + 0.35
    timing["words"][17]["e"] = 15.0
    timing["beats"][1].update(start=8.5, end=12.0)
    timing["beats"][2].update(start=12.0, end=15.0)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m2")
    assert not [o for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    assert any(n["rule"] == "C4" and n["moment"] == "m2" and "omitted" in n["what"] for n in notes)


def test_compose_frames_narrow_borrowed_picture_and_matching_region():
    visual, timing, picks = _late_word_fixture(next_show={"region": "RIVER"})
    visual["moments"][1]["say"] = []
    sb_tall, _ = compose(visual, timing, picks, {"id": "gae"})
    shot_tall = next(s for s in sb_tall["shots"] if s.get("moment") == "m2")
    assert shot_tall["technique"] == "X-LAY-01"
    assert shot_tall["params"]["camera"][0]["zoom"] >= 1080.0 / 5065.0 - 1e-5

    # When the borrowed picture carries a region matching the subject, compose frames that part.
    picks["assets"]["EXT"]["regions"] = {"SUBJECT": {"x": 1100, "y": 3100, "rx": 460, "ry": 650}}
    sb_reg, notes = compose(visual, timing, picks, {"id": "gae"})
    shot_reg = next(s for s in sb_reg["shots"] if s.get("moment") == "m2")
    assert shot_reg["slots"]["image"].get("region") == "SUBJECT"
    assert shot_reg["params"]["camera"][0]["zoom"] > 1080.0 / 5065.0
    assert any(n["rule"] == "C3" and "SUBJECT" in n["what"] for n in notes)


def test_main_picture_intro_holds_to_end_of_shot():
    visual, timing, picks = fixture('landscape')
    extend_first_shot(visual, timing)
    _distinct_views(picks)
    visual['cast'][0].update(kind='person', name='Village', strip=True, sub='')
    visual['moments'][0].update(show={'whole': True}, say=[{'intro': 'village', 'word': 1}])
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    shot, following = sb['shots'][:2]
    strip = next(o for o in shot['overlays'] if o['technique'] == 'X-ANN-01')
    assert strip['start']['t'] + strip['dur'] == pytest.approx(following['start']['t'], abs=0.001)


def test_pointer_can_share_strip_when_above_it(monkeypatch):
    import importlib
    module = importlib.import_module('bti.compose.composer')
    visual, timing, picks = fixture('landscape')
    extend_first_shot(visual, timing)
    visual['cast'][0].update(kind='person', name='Village', strip=True, sub='', shown_by=[{'whole': True}])
    picks['assets']['A']['regions']['VILLAGE'].update(x=200, y=100, rx=5, ry=5)
    visual['moments'][0].update(show={'whole': True}, say=[{'intro': 'village', 'word': 0}, {'point': [{'region': 'VILLAGE', 'word': 1}]}])
    monkeypatch.setattr(module, 'ensure_no_one_sided_edge', lambda keys, box: (keys, False))
    monkeypatch.setattr(module, 'build_main_camera', lambda *a, **k: [{'at': {'rel': 0}, 'cx': 200, 'cy': 150, 'zoom': 1, 'ease': 'linear'}, {'at': {'rel': 1}, 'cx': 200, 'cy': 150, 'zoom': 1, 'ease': 'linear'}])
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    overlays = sb['shots'][0]['overlays']
    assert any(o['technique'] == 'X-ANN-01' for o in overlays)
    assert any(o['technique'] == 'AN-01' for o in overlays)
    assert not any(n.get('reason') == 'under_strip' for n in notes)


def test_pointer_under_strip_is_omitted_with_reason(monkeypatch):
    import importlib
    module = importlib.import_module('bti.compose.composer')
    visual, timing, picks = fixture('landscape')
    extend_first_shot(visual, timing)
    visual['cast'][0].update(kind='person', name='Village', strip=True, sub='', shown_by=[{'whole': True}])
    picks['assets']['A']['regions']['VILLAGE'].update(x=200, y=100, rx=5, ry=5)
    visual['moments'][0].update(show={'whole': True}, say=[{'intro': 'village', 'word': 0}, {'point': [{'region': 'VILLAGE', 'word': 1}]}])
    monkeypatch.setattr(module, 'ensure_no_one_sided_edge', lambda keys, box: (keys, False))
    monkeypatch.setattr(module, 'build_main_camera', lambda *a, **k: [{'at': {'rel': 0}, 'cx': 200, 'cy': -250, 'zoom': 1, 'ease': 'linear'}, {'at': {'rel': 1}, 'cx': 200, 'cy': -250, 'zoom': 1, 'ease': 'linear'}])
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert any(o['technique'] == 'X-ANN-01' for o in sb['shots'][0]['overlays'])
    assert not any(o['technique'] in ('AN-01', 'X-HI-01') for o in sb['shots'][0]['overlays'])
    assert any(n.get('reason') == 'under_strip' for n in notes)


def test_intro_ends_at_cut_even_when_sentence_start_is_under_three_seconds():
    visual, timing, picks = _late_word_fixture(next_show={'picture': 'EXT'}, same_subject_about='subject')
    _distinct_views(picks)
    visual['cast'][0]['shown_by'] = [{'region': 'VILLAGE'}, {'picture': 'EXT'}]
    visual['moments'][1]['show'] = {'region': 'VILLAGE'}
    for idx in range(6, 12):
        timing['words'][idx]['s'] = 5.0 + (idx - 6) * 0.5
        timing['words'][idx]['e'] = timing['words'][idx]['s'] + 0.4
    timing['words'][9]['w'] = 'word.'
    timing['words'][10].update(s=9.5, e=9.9)
    timing['words'][11].update(s=11.3, e=11.9)
    for idx in range(12, 18):
        timing['words'][idx].update(s=12.0 + (idx - 12) * 0.4, e=12.35 + (idx - 12) * 0.4)
    timing['words'][17]['e'] = 15.0
    timing['beats'][1]['end'] = 12.0
    timing['beats'][2].update(start=12.0, end=15.0)
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    s2 = next(s for s in sb['shots'] if s.get('moment') == 'm2')
    s3 = next(s for s in sb['shots'] if s.get('moment') == 'm3')
    a = next(o for o in s2['overlays'] if o['technique'] == 'X-ANN-01')
    assert not any(o['technique'] == 'X-ANN-01' for o in s3['overlays'])
    assert a['start']['t'] + a['dur'] == pytest.approx(s3['start']['t'])


def test_strip_overlap_checks_the_continuous_camera_path():
    from bti.compose.composer import _screen_y_extrema
    low, high = _screen_y_extrema(1000.0, 0.0, 1.0, 500.0, 2.0)
    assert low == pytest.approx(1540.0)
    assert high > 1595.0


def test_far_side_layout_adds_a_composer_note(monkeypatch):
    from types import SimpleNamespace
    from bti.engine.techniques import explain_over
    visual, timing, picks = fixture('landscape')
    extend_first_shot(visual, timing)
    visual['moments'][0].update(show={'whole': True}, say=[{'labels': [{'region': 'VILLAGE', 'text': 'Village'}]}])
    def layout_inputs(labels, asset, pose, bundle, duration, avoid_regions, project_dir=None):
        art = SimpleNamespace(width=100, cap=26, below=7)
        anchors = {0: (1300, 540, 20, 20)}
        return (labels, [art], [0], {0: 'e'}, anchors, (1280, 520, 1320, 560),
                [(300, 510, 1700, 570), (1320, 500, 1600, 580)], duration)
    monkeypatch.setattr(explain_over, 'key_layout_inputs', layout_inputs)
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    assert any(o['technique'] == 'KEY-01' for o in sb['shots'][0]['overlays'])
    assert any(n.get('reason') == 'far_side' and n.get('region') == 'VILLAGE' for n in notes)


def test_pair_caption_guard_drops_empty_text_and_keeps_other_caption():
    visual, timing, picks = fixture("landscape")
    for key, caption in (("B", "Chú thích"), ("C", "Woven tapestry")):
        picks["assets"][key] = {"file": key + ".png", "kind": "image", "width": 400, "height": 300, "caption": caption}
    visual["moments"][0]["show"] = {"pair": [{"picture": "B"}, {"picture": "C"}]}
    visual["moments"][1]["show"] = visual["moments"][0]["show"]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["params"]["caption_left"] == ""
    assert shot["params"]["caption_right"] == "Woven tapestry"
    assert any("omitted" in n["what"] for n in notes)


def test_locked_empty_strip_is_omitted_with_note():
    visual, timing, picks = fixture("landscape")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = sb["shots"][0]
    shot["locked"] = True
    shot["overlays"] = [{"id": "empty", "technique": "X-ANN-02", "params": {"title": "", "artist_year": ""}, "start": {"t": 0}, "dur": 3}]
    result, notes = compose(visual, timing, picks, {"id": "gae"}, sb)
    assert not any(o.get("id") == "empty" for s in result["shots"] for o in s.get("overlays", []))
    assert any("omitted" in n["what"] for n in notes)


def test_joined_intro_cards_handoff_at_names_and_use_slack_after_the_cut():
    visual, timing, picks = _late_word_fixture(next_show={"picture": "OTHER"})
    visual["cast"] = [
        {"id": "gio", "kind": "person", "name": "Giovanni Arnolfini", "strip": True,
         "sub": "Probably the merchant shown here", "shown_by": [{"whole": True}]},
        {"id": "cos", "kind": "person", "name": "Costanza Trenta", "strip": True,
         "sub": "Probably his first wife", "shown_by": [{"whole": True}]},
    ]
    start_times = [0, 57.33, 58.12, 59.1, 60.08, 60.88, 61.78, 62.3, 63.12, 63.78, 64.2, 65.02,
                   66.13, 66.6, 67.0, 67.5, 68.0, 68.7]
    for j, (word, start) in enumerate(zip(timing["words"], start_times)):
        word.update(w="sentence." if j in (0, 11, 17) else "word", s=start, e=start + 0.25)
    timing["duration"] = 71.0
    for beat, (lo, hi) in zip(timing["beats"], [(0, 6), (6, 12), (12, 18)]):
        beat.update(start=start_times[lo], end=start_times[hi] if hi < 18 else 71.0)
    visual["moments"][0].update(show={"whole": True}, about="gio", say=[{"intro": "gio", "word": 4}])
    visual["moments"][1].update(show={"whole": True}, about="cos", say=[{"intro": "cos", "word": 10}])
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m1")
    cards = [o for o in shot["overlays"] if o["technique"] == "X-ANN-01"]
    assert [o["params"]["text"] for o in cards] == ["Giovanni Arnolfini", "Costanza Trenta"]
    assert cards[0]["start"]["t"] == pytest.approx(60.08)
    assert cards[0]["start"]["t"] + cards[0]["dur"] == pytest.approx(64.2, abs=0.001)
    assert cards[1]["start"]["t"] == pytest.approx(64.2)
    assert cards[1]["dur"] >= 1.8


@pytest.mark.parametrize("planned", [False, True])
def test_visual_caption_replaces_the_picture_records_caption(tmp_path, planned):
    from bti.scorecard.metrics import _ctx_for, _metric_borrowed_pictures
    from bti.scorecard.targets import load_targets

    visual, timing, picks = fixture("landscape")
    visual["moments"] = visual["moments"][:2]
    timing["duration"] = 9.0
    extend_first_shot(visual, timing)
    picks["assets"]["B"] = {"kind": "image", "file": "b.png", "width": 400, "height": 300, "caption": "A river view"}
    visual["moments"][1]["show"] = {"picture": "B"}
    visual["captions"] = {"B": "The Old Bridge, Bruges"} if planned else {}
    sb, _ = compose(visual, timing, picks, "gae")
    caption = next(o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "X-ANN-02")
    assert caption["params"]["title"] == ("The Old Bridge, Bruges" if planned else "A river view")
    ctx = _ctx_for(tmp_path, sb, timing, registry.load_bundle("gae"))
    assert _metric_borrowed_pictures(ctx, picks["main_asset"], load_targets("gae"))["value"]["unnamed_count"] == 0


@pytest.mark.parametrize("opening_cut", [7.4816, 6.6])
def test_opening_label_has_three_fully_visible_seconds_before_painter(opening_cut):
    visual, timing, picks = fixture("landscape")
    main = picks["main_asset"]
    picks["assets"][main].update(title="The Arnolfini Portrait", artist="Jan van Eyck", year="1434")
    narration = "This is The Arnolfini Portrait, painted by Jan van Eyck in 1434. A rich merchant stands here."
    starts = [2, 2.43, 2.81, 2.99, 3.69, 4.21, 4.79, 5.07, 5.37, 5.59, 5.95, 6.17, 7.4816, 7.9, 8.2, 9, 10]
    starts[12] = opening_cut
    timing = {"words": [{"w": word, "s": at, "e": at + .18} for word, at in zip(narration.split(), starts)],
              "duration": 13, "beats": [{"id": "b1", "w0": 0, "w1": len(starts), "chapter": "c01"}],
              "chapters": [{"id": "c01", "name": "COLD OPEN", "start": 0, "end": 13, "card": False,
                            "lead": {"kind": "plain", "start": 0, "end": 2}}]}
    visual["cast"] = [{"id": "jan", "kind": "person", "name": "Jan van Eyck", "also": [], "strip": True,
                       "sub": "About 1390 to 1441, court painter in Bruges", "shown_by": [{"whole": True}]}]
    visual["moments"] = [{"id": "m01", "line": "b1", "w0": 0, "w1": 12, "show": {"whole": True}, "move": "hold",
                          "say": [{"intro": "jan", "word": 7}]},
                         {"id": "m02", "line": "b1", "w0": 12, "w1": len(starts), "show": {"region": "RIVER"},
                          "move": "hold", "say": []}]
    sb, _ = compose(visual, timing, picks, "gae")
    tm = Timing(timing)
    labels = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "ID-LABEL-01"]
    strip, *continued = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "X-ANN-01"]
    begin = tm.resolve(labels[0]["start"])
    end = tm.resolve(labels[-1]["start"]) + labels[-1]["dur"]
    assert end - begin - labels[0]["params"]["fade_in_s"] - labels[-1]["params"]["fade_out_s"] >= 3 - .001
    assert end == pytest.approx(tm.resolve(strip["start"]), abs=.001)
    assert tm.resolve(strip["start"]) <= starts[7]
    assert strip["params"]["sub"] == visual["cast"][0]["sub"]
    assert strip["dur"] + sum(o["dur"] for o in continued) >= 3 - .000001
    assert tm.resolve(strip["start"]) + strip["dur"] == pytest.approx(opening_cut)
    if opening_cut < 7:
        continuation, = continued
        assert tm.resolve(continuation["start"]) == pytest.approx(opening_cut)
        assert 0 < continuation["dur"] <= 1.5
    else:
        assert not continued


def test_outro_keeps_the_closing_view_without_new_overlays():
    visual, timing, picks = fixture("landscape")
    close, outro = visual["moments"][-2:]
    close.update(show={"whole": True}, move="hold", about=None, say=[])
    outro.update(show={"region": "CLOUD"}, move="push", say=[{"number": {"text": "1", "of": "Cloud"}}])
    for role, moment in (("closing", close), ("outro", outro)):
        line = next(b for b in timing["beats"] if b["id"] == moment["line"])
        line["chapter"] = role
        timing["chapters"].append({"id": role, "role": role, "start": timing["words"][moment["w0"]]["s"]})
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    assert sb["shots"][-1]["slots"]["image"] == {"asset": picks["main_asset"]}
    assert sb["shots"][-1].get("moment") != outro["id"]
    keys = sb["shots"][-1]["params"]["camera"]
    assert keys == [keys[0]]
    assert not sb["shots"][-1]["overlays"]
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]


def test_closing_key_restores_light_at_the_last_label_sentence():
    visual, timing, picks = fixture("landscape")
    for moment, beat in zip(visual["moments"][-4:], timing["beats"][-4:]):
        beat["chapter"] = "outro" if moment == visual["moments"][-1] else "close"
        moment.update(show={"whole": True}, about=None, move="hold", say=[])
    timing["chapters"] = [{"id": "c01", "w0": 0, "w1": 30},
                          {"id": "close", "role": "closing", "w0": 30, "w1": 45},
                          {"id": "outro", "role": "outro", "w0": 45, "w1": 50}]
    visual["moments"][-4]["say"] = [{"labels": [{"region": "ROAD", "text": "Road", "word": 31}]}]
    visual["moments"][-3]["say"] = [{"labels": [{"region": "FIELDS", "text": "Fields", "word": 36}]}]
    sb, _ = compose(visual, timing, picks, "gae")
    key, = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "KEY-01"]
    assert key["params"]["spoken_leave"] and key["params"]["highlight_parts"]
    assert [key["start"]["t"] + label["at"] for label in key["params"]["labels"]] == pytest.approx(
        [timing["words"][w]["s"] for w in (31, 36)]
    )
    assert key["start"]["t"] + key["dur"] == pytest.approx(timing["words"][39]["e"])


def test_compared_numbers_make_one_overlay_with_each_row_on_its_word():
    visual, timing, picks = fixture("landscape")
    extend_first_shot(visual, timing)
    w1 = visual["moments"][0]["w1"]
    visual["moments"][0]["say"] = [{"number": {"rows": [{"text": "12", "of": "houses", "word": 0},
                                                         {"text": "3", "of": "boats", "word": w1 - 1}]}}]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    overlays = [ov for ov in sb["shots"][0]["overlays"] if ov["technique"] == "NUM-01"]
    assert len(overlays) == 1
    rows = overlays[0]["params"]["rows"]
    assert [row["value"] for row in rows] == ["12", "3"]
    assert rows[1]["at"] >= rows[0]["at"] + 1.2 - 1e-9
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"]


def _explainer_case(show, words_from=40.0):
    visual, timing, picks = fixture("landscape")
    for word in timing["words"]:
        word["s"] += words_from
        word["e"] += words_from
    timing["duration"] += words_from
    extend_first_shot(visual, timing)
    first = visual["moments"][0]
    first["show"] = show(first["w0"], first["w1"])
    first["say"] = []
    return visual, timing, picks


def test_dates_show_composes_a_time_axis_with_each_date_on_its_word():
    def show(w0, w1):
        return {"dates": {"items": [{"date": 1415, "label": "born", "word": w0},
                                    {"date": 1444, "label": "citizen", "word": w0 + 1, "accent": True},
                                    {"date": 1462, "label": "guild", "word": w1 - 1}]}, "else": {"region": "VILLAGE"}}
    visual, timing, picks = _explainer_case(show)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] == "TIME-01" and shot["slots"] == {}
    items = shot["params"]["items"]
    assert [i["date"] for i in items] == [1415, 1444, 1462] and items[1]["accent"] is True
    assert items[0]["at"] <= items[1]["at"] <= items[2]["at"]
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"], issues


def test_relations_show_composes_a_tree_and_vietnamese_names_fall_back():
    def show(w0, w1):
        people = [{"id": "a", "name": "Ada", "word": w0}, {"id": "b", "name": "Bo", "word": w0 + 1}, {"id": "c", "name": "Cy", "word": w1 - 1}]
        ties = [{"from": "a", "to": "b", "kind": "marriage"}, {"from": "a", "to": "c", "kind": "descent", "label": "son"}]
        return {"relations": {"people": people, "ties": ties}, "else": {"region": "VILLAGE"}}
    visual, timing, picks = _explainer_case(show)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] == "TREE-01"
    assert [n["name"] for n in shot["params"]["nodes"]] == ["Ada", "Bo", "Cy"]
    assert all(e["at"] >= 0 for e in shot["params"]["edges"])
    issues = storyboard.validate(sb, Timing(timing), registry.load_bundle("gae"))
    assert not [issue for issue in issues if issue["level"] == "error"], issues
    visual["moments"][0]["show"]["relations"]["people"][2]["name"] = "Người con"
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] != "TREE-01" and shot["slots"]["image"]["region"] == "VILLAGE"


def test_explainer_in_the_first_half_minute_uses_its_fallback():
    def show(w0, w1):
        return {"dates": {"items": [{"date": 1415, "label": "born", "word": w0}, {"date": 1444, "label": "citizen", "word": w0 + 1},
                                    {"date": 1462, "label": "guild", "word": w1 - 1}]}, "else": {"region": "VILLAGE"}}
    visual, timing, picks = _explainer_case(show, words_from=0.0)
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
    assert shot["technique"] != "TIME-01" and shot["slots"]["image"]["region"] == "VILLAGE"
    assert any("recorded fallback" in n["what"] for n in notes if n["moment"] == "m0001")


def test_explainer_over_the_painting_takes_the_main_picture_and_adds_no_issue(monkeypatch):
    def show(w0, w1):
        return {"dates": {"items": [{"date": 1415, "label": "born", "word": w0}, {"date": 1444, "label": "citizen", "word": w0 + 1},
                                    {"date": 1462, "label": "guild", "word": w1 - 1}]}, "else": {"region": "VILLAGE"}}
    bundle = registry.load_bundle("gae")
    seen = {}
    for ground in ("dark", "painting"):
        visual, timing, picks = _explainer_case(show)
        monkeypatch.setitem(bundle.style, "compose", {**bundle.style.get("compose", {}), "explainer_ground": ground})
        sb, notes = compose(visual, timing, picks, {"id": "gae"})
        shot = next(s for s in sb["shots"] if s.get("moment") == "m0001")
        seen[ground] = (shot, {(i["code"], i["level"]) for i in storyboard.validate(sb, Timing(timing), bundle)})
    dark, painted = seen["dark"][0], seen["painting"][0]
    assert dark["slots"] == {} and dark["params"].get("ground", "dark") == "dark"
    assert painted["technique"] == "TIME-01" and painted["params"]["ground"] == "painting" and list(painted["slots"]) == ["image"]
    assert seen["painting"][1] == seen["dark"][1], "the painting under the axis changes no check"


@pytest.mark.parametrize("style_id", ["raking", "dim"])
def test_end_screen_holds_final_view_and_excludes_its_duration(tmp_path, style_id):
    from bti.identity import end_screen
    from bti.scorecard.metrics import compute_metrics
    from bti.engine.scene import Scene
    from bti.draft import retime
    import numpy as np

    visual, timing, picks = fixture("landscape")
    close, outro = visual["moments"][-2:]
    close.update(show={"whole": True}, move="hold", about=None, say=[])
    for role, moment in (("closing", close), ("outro", outro)):
        line = next(b for b in timing["beats"] if b["id"] == moment["line"])
        line["chapter"] = role
        timing["chapters"].append({"id": role, "role": role, "start": timing["words"][moment["w0"]]["s"]})
    # The real voice assembler already has a silent tail after the final word.
    timing["duration"] = timing["words"][-1]["e"] + 8
    current = {"identity": {"style": style_id}}
    # The planning preview still takes the pre-end-screen composition path.
    # Its output for this fixture was checked against main (a464c9b).
    trace = {}
    old, _ = compose(visual, timing, picks, "gae", current, view_trace=trace)
    on, _ = compose(visual, timing, picks, "gae", current)
    off, _ = compose(visual, timing, picks, "gae", {**current, "end_screen": {"enabled": False}})
    last, previous = on["shots"][-1], on["shots"][-2]
    assert {k: v for k, v in off.items() if k != "end_screen"} == old
    assert old["end"]["t"] == off["end"]["t"] == pytest.approx(32.95)
    assert on["end"]["t"] == pytest.approx(31.95)
    assert last["id"] == end_screen.SHOT_ID
    assert last["start"]["t"] == timing["words"][-1]["e"] == pytest.approx(24.95)
    assert on["end"]["t"] - last["start"]["t"] == pytest.approx(7)
    assert on["shots"][:-1] == off["shots"]
    assert last["slots"] == previous["slots"]
    assert last["params"]["camera"][0] == previous["params"]["camera"][-1]
    assert not last["overlays"]
    bundle = registry.load_bundle("gae")
    old_close = storyboard.resolve(old, Timing(timing), bundle)["shots"][-1]
    off_close = storyboard.resolve(off, Timing(timing), bundle)["shots"][-1]
    assert off_close == old_close
    assert (off_close["_t0"], off_close["_t1"]) == pytest.approx((20.0, 32.95))
    assert off_close["_t1"] - last["start"]["t"] == pytest.approx(8)
    assert not retime.off_voice(on, timing, bundle.style)
    assert not retime.off_voice(off, timing, bundle.style)
    from copy import deepcopy
    shifted = deepcopy(timing)
    shifted["words"][-1]["e"] += 0.25
    shifted["duration"] += 0.25
    assert retime.off_voice(on, shifted, bundle.style)
    fitted, report = retime.retime(on, shifted, bundle.style, defaults=bundle.param_defaults)
    assert not report["left"]
    assert fitted["shots"][-1]["start"]["t"] == shifted["words"][-1]["e"]
    assert fitted["end"]["t"] - fitted["shots"][-1]["start"]["t"] == pytest.approx(7)
    fitted_off, report = retime.retime(off, shifted, bundle.style, defaults=bundle.param_defaults)
    fitted_old, old_report = retime.retime(old, shifted, bundle.style, defaults=bundle.param_defaults)
    assert not report["left"]
    assert report == old_report
    assert {k: v for k, v in fitted_off.items() if k != "end_screen"} == fitted_old
    assert not [i for i in storyboard.validate(on, Timing(timing), bundle) if i["level"] == "error"]
    metric_on = compute_metrics(tmp_path, sb=on, picks=picks, timing=timing, visual=visual)
    metric_off = compute_metrics(tmp_path, sb=off, picks=picks, timing=timing, visual=visual)
    metric_old = compute_metrics(tmp_path, sb=old, picks=picks, timing=timing, visual=visual)
    assert {k: v for k, v in metric_off.items() if k != "storyboard_rev"} == {
        k: v for k, v in metric_old.items() if k != "storyboard_rev"}
    content = end_screen.without_shot(on)
    metric_content = compute_metrics(tmp_path, sb=content, picks=picks, timing=timing, visual=visual)
    assert metric_on["metrics"] == metric_content["metrics"]
    assert metric_on["excluded_seconds"] == 7
    assert metric_off["excluded_seconds"] == 0
    assert metric_off["duration_s"] - metric_on["duration_s"] == pytest.approx(8)
    from bti.export.describe import build_description
    assert build_description(off, timing, {}, duration=off["end"]["t"], titles={}) == build_description(
        old, timing, {}, duration=old["end"]["t"], titles={})
    assert build_description(on, timing, {}, duration=on["end"]["t"], titles={}) == build_description(
        content, timing, {}, duration=content["end"]["t"], titles={})
    # Planning previews and the viewer's model workspaces contain no end screen.
    from types import SimpleNamespace
    from bti.visual.review import _rows
    assert old["shots"][-1]["id"] != end_screen.SHOT_ID
    resolved = storyboard.resolve(on, Timing(timing), bundle)
    rows = _rows(SimpleNamespace(timing=lambda: timing, resolve=lambda: resolved), visual)
    assert [row["id"] for row in rows] == [shot["id"] for shot in off["shots"]]

    # The real renderer holds the name above the middle band until the last frame.
    fixture_dir = Path(__file__).parents[1] / "visual" / "fixtures" / "landscape"
    scene = Scene(fixture_dir, storyboard.resolve(on, Timing(timing), bundle), Timing(timing), bundle)
    at = last["start"]["t"]
    frame = scene.frame_float(at + 5)
    assert np.array_equal(frame, scene.frame_float(at + 6.9))
    initial = scene.frame_float(at)
    assert frame[360:].mean() < initial[360:].mean() * 0.5
    assert frame[:360].max() > frame[360:].max()

    resized, _ = compose(visual, timing, picks, "gae", {**on, "end_screen": {"duration_s": 20}})
    assert resized["end"]["t"] - resized["shots"][-1]["start"]["t"] == pytest.approx(20)
    assert not any(i["code"] == "end_after_audio" for i in storyboard.validate(resized, Timing(timing), bundle))
    assert len([s for s in resized["shots"] if s["id"] == end_screen.SHOT_ID]) == 1


@pytest.mark.parametrize("value", [4.9, 20.1, True, float("inf")])
def test_end_screen_duration_range(value):
    from bti.identity.end_screen import settings
    with pytest.raises(ValueError):
        settings({"duration_s": value})
