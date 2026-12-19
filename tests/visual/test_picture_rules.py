from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bti.compose import detail
from bti.picks import reproductions
from bti.visual.closing import closing_pose, subject_pose
from bti.visual.views import near_whole, painted_frame, settled_head_cuts


def region(x, y, rx, ry):
    return dict(x=x, y=y, rx=rx, ry=ry)


def test_magnifier_uses_actual_output_scale_and_smallest_containing_region():
    regions = {"MARK": region(100, 100, 14, 8), "READING": region(300, 300, 16, 30),
               "CONTEXT": region(100, 100, 50, 60), "TABLE": region(180, 180, 180, 180)}
    assert not detail.enough_pixels((86, 92, 114, 108))
    assert detail.enough_pixels((284, 270, 316, 330))
    assert detail.enough_pixels((10, 10, 82, 38))
    assert detail.containing_detail("MARK", regions, (0, 0, 600, 800)) == "CONTEXT"


def test_portrait_band_cannot_cut_one_large_head_with_an_arbitrary_region_name():
    painting = (0, 0, 1920, 2200)
    asset = {"heads": ["CAP"], "regions": {"CAP": region(960, 580, 130, 190)}}
    assert settled_head_cuts([(0, 960, 1200, 1, "linear")], 0, 5, asset, [], painting) == {"CAP": 0}
    assert not settled_head_cuts([(0, 960, 1500, 1, "linear")], 0, 5, asset, [], painting)
    assert settled_head_cuts([(0, 960, 1500, 1, "linear")], 0, 5, asset, [], painting,
                             required=[(830, 390, 1090, 770)]) == {"CAP": 0}


def test_old_main_and_geometrically_matching_crop_are_excluded(tmp_path: Path):
    img = Image.fromarray(np.random.default_rng(19).integers(0, 255, (500, 600), dtype=np.uint8))
    img.save(tmp_path / "main.png")
    img.crop((65, 100, 450, 425)).save(tmp_path / "crop.png")
    picks = {"main_asset": "a", "assets": {"a": {"file": "main.png"}, "b": {"file": "crop.png"}}}
    pool = reproductions.mark_pool(picks, tmp_path)
    assert pool["assets"]["b"]["main_reproduction"] == "partial"
    assert reproductions.blocked("b", pool)
    assert list((tmp_path / "cache" / "reproductions").glob("*.json"))
    technical = {"main_asset": "a", "assets": {"b": {
        "title": "Infrared reflectogram", "main_reproduction": "partial"}}}
    assert not reproductions.blocked("b", technical, "Now look at the infrared image.")
    assert reproductions.blocked("b", technical, "Look at the paint on the surface.")
    reproductions.set_main(picks, "b")
    assert reproductions.blocked("a", picks)


def test_closing_pose_rejects_near_whole_and_keeps_subject_heads():
    painting = (0, 0, 1920, 2200)
    asset = {"width": 1920, "height": 2200, "heads": ["LEFT", "RIGHT"], "regions": {
        "ROOM": region(960, 1100, 940, 1040),
        "LEFT": region(560, 440, 160, 185), "RIGHT": region(1100, 600, 160, 185)}}
    assert closing_pose("ROOM", asset, painting) is None
    pose = subject_pose(asset, painting)
    assert not near_whole(painted_frame(pose, painting), painting)
    assert not settled_head_cuts([(0, *pose, "linear")], 0, 5, asset, [], painting,
                                 required=[(400, 255, 720, 625), (940, 415, 1260, 785)])


def test_plan_and_repair_checks_require_a_head_inventory_and_refuse_full_close(tmp_path):
    import json

    from bti.visual import check, repair
    from test_validation import closing_example

    visual, timing = closing_example()
    picks = {"main_asset": "A", "assets": {"A": {"width": 1920, "height": 2200, "regions": {
        "ROOM": region(960, 1100, 930, 1000),
    }}}}
    for row in visual["moments"][-2:]:
        row["show"] = {"region": "ROOM"}
    for folder in ("inputs", "out"):
        (tmp_path / folder).mkdir()
    for file, content in (("inputs/picks.json", picks), ("inputs/timing.json", timing),
                          ("inputs/context.json", {"require_heads": True}),
                          ("out/visual.json", visual)):
        (tmp_path / file).write_text(json.dumps(content))
    codes = {"heads_required", "closing_view_near_whole"}
    assert codes <= {row.get("code") for row in check.run_check(tmp_path)["issues"]}
    (tmp_path / "out/regions.json").write_text(json.dumps(picks["assets"]["A"]["regions"]))
    _, _, issues = repair.evaluate(tmp_path, visual, timing, picks, facts=None, sources="")
    assert codes <= {row.get("code") for row in issues}



def test_scored_view_can_crop_a_thing_to_leave_a_head_outside():
    from bti.draft.camera import strict_inside_or_matte
    from bti.visual.views import cuts_in_pose, framing_region, region_bounds, region_view_fits

    painting = (0, 0, 1920, 1800)
    asset = {"width": 1920, "height": 1800, "heads": ["CAP"], "regions": {
        "CAP": region(700, 420, 160, 220),
        "COAT": region(880, 1000, 260, 470),
    }}
    box = region_bounds(asset, ["COAT"], painting)["COAT"]
    target = framing_region("COAT", box, asset, painting, [])
    start = strict_inside_or_matte(880, 1000, 1, painting)
    assert cuts_in_pose(start, asset, ["COAT"], painting)
    pose = detail.reframe_region(start, asset, painting, [target], [], [])
    assert region_view_fits(box, pose, target[1])
    assert not region_view_fits(box, pose)
    assert not cuts_in_pose(pose, asset, ["COAT"], painting)
    assert pose[1] - 540 / pose[2] >= 640  # the cap is above the top edge
    assert not near_whole(painted_frame(pose, painting), painting)


def test_scored_figure_keeps_head_and_body_while_trimming_the_hem():
    from bti.visual.views import framing_region, region_bounds, region_view_fits

    painting = (0, 0, 1920, 2200)
    asset = {"width": 1920, "height": 2200, "heads": ["HAT"], "regions": {
        "HAT": region(800, 390, 100, 140),
        "WORKER_FIGURE": region(840, 1140, 360, 900),
    }}
    bounds = region_bounds(asset, asset["regions"], painting)
    box, head = bounds["WORKER_FIGURE"], bounds["HAT"]
    torso, share = framing_region("WORKER_FIGURE", box, asset, painting, [head])
    pose = detail.reframe_region((960, 1140, 1), asset, painting, [(torso, share)], [], [head])
    assert region_view_fits(head, pose)
    assert region_view_fits(torso, pose)
    assert torso[3] - head[3] >= head[3] - head[1]
    assert not region_view_fits(box, pose)
    assert not near_whole(painted_frame(pose, painting), painting)


def test_half_length_person_with_prop_keeps_its_full_region_below_the_chest():
    from bti.visual.views import framing_region, region_bounds, region_view_fits

    painting = (0, 0, 1920, 2206)
    asset = {"width": 1920, "height": 2206, "heads": ["ELIGIUS_HEAD", "FIANCE_HEAD", "WOMAN_HEAD"], "regions": {
        "ELIGIUS_HEAD": region(1108, 909, 154, 197),
        "WOMAN_HEAD": region(281, 516, 259, 268),
        "FIANCE_HEAD": region(753, 385, 264, 202),
        "ELIGIUS_COUNTER": region(1181, 1332, 545, 626),
        "SCALES": region(1112, 1645, 132, 226),
    }}
    bounds = region_bounds(asset, asset["regions"], painting)
    box, head, scales = bounds["ELIGIUS_COUNTER"], bounds["ELIGIUS_HEAD"], bounds["SCALES"]
    target, share = framing_region("ELIGIUS_COUNTER", box, asset, painting, [head])
    assert target == box and share == 1.0
    pose = detail.reframe_region((960, 1332, 0.8), asset, painting, [(target, share)], [], [head])
    assert region_view_fits(head, pose)
    assert region_view_fits(box, pose)
    assert region_view_fits(scales, pose)


def test_large_thing_retains_its_full_region_even_on_matte():
    from bti.visual.views import framing_region, region_bounds, region_view_fits

    painting = (0, 0, 1920, 2200)
    asset = {"width": 1920, "height": 2200, "heads": ["CAP"], "regions": {
        "CAP": region(960, 390, 160, 210),
        "CANOPY": region(1520, 913, 380, 890),
    }}
    box = region_bounds(asset, ["CANOPY"], painting)["CANOPY"]
    target = framing_region("CANOPY", box, asset, painting, [])
    pose = detail.reframe_region((960, 960, 1), asset, painting, [target], [], [])
    assert region_view_fits(box, pose)
    assert pose[0] == 960
    assert near_whole(painted_frame(pose, painting), painting)


def test_figure_requires_its_annotated_head_even_without_a_person_about():
    from bti.visual.views import cuts_in_pose, required_subject_heads

    painting = (0, 0, 1920, 2200)
    asset = {"heads": ["HAT"], "regions": {
        "HAT": region(800, 490, 100, 140),
        "WORKER_FIGURE": region(840, 1080, 360, 740),
        "APRON": region(840, 1380, 260, 350),
    }}
    pose = (960, 1450, 1)
    show = {"region": "WORKER_FIGURE"}
    required = required_subject_heads(None, asset, show)
    assert required == [(700, 350, 900, 630)]
    assert cuts_in_pose(pose, asset, ["WORKER_FIGURE"], painting, required=required)
    assert not required_subject_heads(None, asset, {"region": "APRON"})



def test_small_prop_can_tighten_within_its_fit_if_widening_would_show_the_whole():
    from bti.draft.camera import strict_inside_or_matte
    from bti.visual.views import cuts_in_pose, region_bounds, region_fit, region_view_fits

    painting = (0, 0, 1920, 1080)
    asset = {"width": 1920, "height": 1080, "heads": ["CAP"], "regions": {
        "CAP": region(310, 490, 150, 280),
        "CLASP": region(1835, 690, 45, 55),
    }}
    start = strict_inside_or_matte(1835, 690, 1.3, painting)
    assert cuts_in_pose(start, asset, ["CLASP"], painting)
    focus = region_bounds(asset, ["CLASP"], painting)["CLASP"]
    pose = detail.reframe_region(start, asset, painting, [(focus, 1.0)], [], [])
    assert start[2] < pose[2] <= region_fit(focus)
    assert region_view_fits(focus, pose)
    assert not cuts_in_pose(pose, asset, ["CLASP"], painting)
    assert not near_whole(painted_frame(pose, painting), painting)


@pytest.mark.parametrize(("camera", "code", "level"), [
    ((1400, 1400, 2), "region_out_of_frame", "error"),
    ((960, 1100, .47), "region_view_near_whole", "review"),
])
def test_plan_and_repair_review_the_composed_region(tmp_path, monkeypatch, camera, code, level):
    import json

    import bti.compose as composition
    from bti.visual import check, repair
    from test_validation import closing_example

    visual, timing = closing_example()
    visual["heads"] = []
    timing["duration"] = 16
    regions = {"COUNTER": region(1400, 1260, 360, 460), "SUBJECT": region(960, 690, 520, 480)}
    picks = {"main_asset": "A", "assets": {"A": {"width": 1920, "height": 2200, "regions": regions}}}
    target = visual["moments"][1]
    target["show"] = {"region": "COUNTER"}
    for row in visual["moments"][-2:]:
        row["show"] = {"region": "SUBJECT"}
    original_compose = composition.compose

    def frame_region(*args, **kwargs):
        board, notes = original_compose(*args, **kwargs)
        shot = next(s for s in board["shots"] if s.get("moment") == target["id"])
        cx, cy, zoom = camera
        shot["params"]["camera"] = [{"at": {"rel": 0}, "cx": cx, "cy": cy, "zoom": zoom, "ease": "linear"}]
        shot["slots"]["image"]["region"] = "COUNTER"
        return board, notes

    monkeypatch.setattr(composition, "compose", frame_region)
    for folder in ("inputs", "out"):
        (tmp_path / folder).mkdir()
    for file, content in (("inputs/picks.json", picks), ("inputs/timing.json", timing),
                          ("inputs/context.json", {"require_heads": True}), ("out/visual.json", visual),
                          ("out/regions.json", {"heads": []})):
        (tmp_path / file).write_text(json.dumps(content))
    assert (code, level) in {(row.get("code"), row.get("level", "error")) for row in check.run_check(tmp_path)["issues"]}
    _, _, issues = repair.evaluate(tmp_path, visual, timing, picks, facts=None, sources="")
    assert (code, level) in {(row.get("code"), row.get("level", "error")) for row in issues}


@pytest.mark.parametrize("width,height,frame_height,kind,say,scenario,expected", [
    (466, 2492, 2492 * .76, "thing", [], "middle", 14),
    (466, 2492, 1960, "thing", [], "middle", 13),
    (340, 2020, 2200, "thing", [], "middle", 8),
    (1800, 1600, 1960, "thing", [], "middle", None),  # more than 41% of the frame
    (466, 2492, 1600, "thing", [], "middle", None),  # cropped
    (466, 2492, 6000, "thing", [], "middle", None),  # near whole
    (1000, 1800, 2100, "thing", [], "matte", None),  # 26% of the painted area, 20% of the canvas
    (466, 2492, 1960, "person", [], "middle", None),
    (466, 2492, 1960, "thing", [{"point": [{"region": "PART", "word": 5}]}], "middle", None),
    (466, 2492, 1960, "thing", [{"labels": [{"region": "PART", "text": "part"}]}], "middle", None),
    (466, 2492, 1960, "thing", [{"read": {"region": "PART", "text": "word"}}], "middle", None),
    (466, 2492, 1960, "thing", [{"number": {"text": "2", "of": "parts"}}], "middle", None),
    (466, 2492, 1960, "thing", [{"intro": "part", "word": 5}], "middle", None),
    (466, 2492, 1960, "thing", [], "magnifier", None),
    (466, 2492, 1960, "thing", [], "head", None),
    (466, 2492, 1960, "thing", [], "opening", None),
    (466, 2492, 1960, "thing", [], "closing", None),
])
def test_small_region_plan_and_repair(tmp_path, monkeypatch, width, height, frame_height, kind, say, scenario, expected):
    import json

    import bti.compose as composition
    from bti.visual import check, repair
    from test_validation import closing_example

    visual, timing = closing_example()
    visual["heads"] = []
    timing["duration"] = 16
    visual["cast"] = [{"id": "part", "kind": kind, "name": "part", "also": [], "strip": False,
                       "sub": "", "shown_by": [{"region": "PART"}]}]
    regions = {"PART": region(2500, 3000, width / 2, height / 2),
               "CONTEXT": region(2500, 1200, 1000, 700)}
    if scenario == "head":
        regions["HEAD"] = region(2500, 2300, 100, 100)
        visual["heads"] = ["HEAD"]
        visual["cast"].append({"id": "subject", "kind": "person", "name": "subject", "also": [],
                               "strip": False, "sub": "", "shown_by": [{"region": "PART"}]})
    picks = {"main_asset": "A", "assets": {"A": {"width": 5000, "height": 6000, "regions": regions}}}
    for moment in visual["moments"][-2:]:
        moment["show"] = {"region": "CONTEXT"}
    target_index = {"opening": 0, "closing": 2}.get(scenario, 1)
    target = visual["moments"][target_index]
    target.update(about="part", show={"region": "PART"}, say=say)
    original_compose = composition.compose

    def frame_region(*args, **kwargs):
        board, notes = original_compose(*args, **kwargs)
        shot = next(s for s in board["shots"] if s.get("moment") == target["id"])
        shot["technique"] = detail.MAGNIFIER if scenario == "magnifier" else "STATIC-01"
        shot["params"]["camera"] = [{"at": {"rel": 0}, "cx": 1000 if scenario == "matte" else 2500, "cy": 3000,
                                      "zoom": 1080 / frame_height, "ease": "linear"}]
        shot["slots"]["image"]["region"] = "PART"
        return board, notes

    monkeypatch.setattr(composition, "compose", frame_region)
    for folder in ("inputs", "out"):
        (tmp_path / folder).mkdir()
    for file, content in (("inputs/picks.json", picks), ("inputs/timing.json", timing),
                          ("inputs/context.json", {"require_heads": True}), ("out/visual.json", visual),
                          ("out/regions.json", {"heads": visual["heads"]})):
        (tmp_path / file).write_text(json.dumps(content))
    _, _, repaired = repair.evaluate(tmp_path, visual, timing, picks, facts=None, sources="")
    for issues in (check.run_check(tmp_path)["issues"], repaired):
        small = [row for row in issues if row.get("code") == "region_small_in_frame"]
        if expected is None:
            assert not small
            if scenario == "matte":
                assert not any(row.get("code") == "region_out_of_frame" for row in issues)
        else:
            assert not any(row.get("code") == "region_out_of_frame" for row in issues)
            assert small == [{"rule": "V9", "moment": "m2", "code": "region_small_in_frame",
                              "args": {"region": "PART", "pct": expected, "w": width, "h": height},
                              "message": f"m2: the view of PART is mostly other things: the region fills {expected}% of the frame ({width} x {height} px, too tall or too narrow for it). Show a part of it that fits the frame, with a new region for that part, or a view that holds it together with what the words name.",
                              "fix": "Show a part that fits the frame (a new region), or a view that holds it with what the words name."}]


def _out_and_back_fixture(spans, *, chapters=None, extra_assets=None, regions=None, moments_spec=None):
    words, beats, t = [], [], 0.0
    beat_words = {}
    for bid, chapter, role, dur, gap in spans:
        t = round(t + gap, 3)
        w0 = len(words)
        n = max(4, int(round(dur * 2)))
        step = dur / n
        for k in range(n):
            words.append({"w": f"w{w0 + k}", "s": round(t + k * step, 3), "e": round(t + (k + 1) * step, 3)})
        w1 = len(words)
        beats.append({"id": bid, "chapter": chapter, "role": role, "w0": w0, "w1": w1})
        beat_words[bid] = (w0, w1)
        t = round(t + dur, 3)
    timing = {"duration": t, "words": words, "beats": beats}
    if chapters is not None:
        timing["chapters"] = chapters
    def box_region(x0, y0, x1, y1):
        return region((x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2)

    default_regions = {
        "REGION_P": box_region(395, 576, 3469, 2712),
        "REGION_Q": box_region(2298, 891, 3438, 2385),
        "REGION_WIDE": box_region(1200, 400, 3840, 2800),
    }
    if regions:
        default_regions.update(regions)
    assets = {"main": {"kind": "image", "width": 3840, "height": 5253, "caption": "Main", "regions": default_regions}}
    if extra_assets:
        assets.update(extra_assets)
    picks = {"main_asset": "main", "assets": assets}
    cast = [
        {"id": "part_p", "kind": "thing", "name": "Region P", "also": [], "strip": False, "sub": "",
         "shown_by": [{"region": "REGION_P"}]},
        {"id": "part_q", "kind": "thing", "name": "Region Q", "also": [], "strip": False, "sub": "",
         "shown_by": [{"region": "REGION_Q"}]},
    ]
    moments = []
    for mid, bid, show, move, from_where, about in moments_spec:
        w0, w1 = beat_words[bid]
        moments.append({"id": mid, "line": bid, "w0": w0, "w1": w1, "show": show,
                        "move": move, "from": from_where, "about": about, "say": [], "why": "Show the spoken view."})
    visual = {"schema": "bti.visual/1", "made_from": {"timing": "t", "narration": "n"},
              "cast": cast, "wanted": [], "moments": moments}
    return visual, timing, picks


def test_out_and_back_fires_in_opening_before_brand_card_and_in_repair(tmp_path):
    import json
    from bti.visual import check, repair

    spans = [
        ("b001", "c01", "cold_open", 8.4, 0.0),
        ("b002", "c01", "cold_open", 6.8, 0.0),
        ("b003", "c01", "cold_open", 8.8, 0.0),
        ("b004", "c01", "cold_open", 4.0, 0.0),
        ("b005", "c01", "cold_open", 4.5, 0.0),
        ("b006", "c02", "body", 12.0, 9.1),
    ]
    chapters = [
        {"id": "c01", "title": "Intro", "role": "cold_open", "w0": 0, "w1": 65},
        {"id": "c02", "title": "Part One", "role": "body", "lead": {"kind": "title", "start": 32.5, "end": 41.6},
         "w0": 65, "w1": 89},
    ]
    moments_spec = [
        ("m1", "b001", {"whole": True}, "hold", "whole", None),
        ("m2", "b002", {"region": "REGION_P"}, "push", "whole", "part_p"),
        ("m3", "b003", {"whole": True}, "pull", "previous", None),
        ("m4", "b004", {"region": "REGION_P"}, "push", "whole", "part_p"),
        ("m5", "b005", {"region": "REGION_P"}, "hold", "previous", "part_p"),
        ("m6", "b006", {"whole": True}, "hold", "previous", None),
    ]
    visual, timing, picks = _out_and_back_fixture(spans, chapters=chapters, moments_spec=moments_spec)
    for folder in ("inputs", "out"):
        (tmp_path / folder).mkdir()
    for file, content in (("inputs/picks.json", picks), ("inputs/timing.json", timing),
                          ("inputs/context.json", {"require_heads": False}), ("out/visual.json", visual),
                          ("out/regions.json", {"heads": []})):
        (tmp_path / file).write_text(json.dumps(content))
    _, _, repaired = repair.evaluate(tmp_path, visual, timing, picks, facts=None, sources="")
    expected = [{
        "rule": "V9",
        "moment": "m4",
        "code": "view_out_and_back",
        "args": {"region": "REGION_P"},
        "message": "m4: the camera pulls away from REGION_P and pushes back to it. Keep the wider view for this sentence, or keep REGION_P through all three moments.",
        "fix": "Keep the wider view for this sentence, or keep the region through all three moments.",
    }]
    for issues in (check.run_check(tmp_path)["issues"], repaired):
        assert [row for row in issues if row.get("code") == "view_out_and_back"] == expected


def test_out_and_back_fires_in_body_sequence():
    from bti.visual.validate import validate

    spans = [
        ("b054", "c04", "body", 6.0, 0.0),
        ("b055", "c04", "body", 6.3, 0.0),
        ("b056", "c04", "body", 8.8, 0.0),
        ("b057", "c04", "body", 7.9, 0.0),
        ("b058", "c04", "body", 6.3, 0.0),
    ]
    moments_spec = [
        ("m54", "b054", {"whole": True}, "hold", "whole", None),
        ("m55", "b055", {"region": "REGION_Q"}, "travel", "previous", "part_q"),
        ("m56", "b056", {"whole": True}, "pull", "previous", None),
        ("m57", "b057", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ("m58", "b058", {"region": "REGION_Q"}, "hold", "previous", "part_q"),
    ]
    visual, timing, picks = _out_and_back_fixture(spans, moments_spec=moments_spec)
    found = [row for row in validate(visual, timing, picks, style="gae") if row.get("code") == "view_out_and_back"]
    assert found == [{
        "rule": "V9",
        "moment": "m57",
        "code": "view_out_and_back",
        "args": {"region": "REGION_Q"},
        "message": "m57: the camera pulls away from REGION_Q and pushes back to it. Keep the wider view for this sentence, or keep REGION_Q through all three moments.",
        "fix": "Keep the wider view for this sentence, or keep the region through all three moments.",
    }]


@pytest.mark.parametrize("case,expected_moment", [
    ("wider_region_short", "m4"),
    ("middle_exact_12s", None),
    ("middle_over_12s", None),
    ("middle_split_12s", None),
    ("cutaway_between", None),
    ("different_third_region", None),
    ("reverse_wide_close_wide", None),
])
def test_out_and_back_boundaries_and_exemptions(case, expected_moment):
    from bti.visual.validate import validate

    extra = {"cut": {"kind": "image", "width": 1920, "height": 1080, "caption": "Borrowed"}}
    if case == "wider_region_short":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 8.0, 0.0), ("b4", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"region": "REGION_WIDE"}, "pull", "previous", None),
            ("m4", "b4", {"region": "REGION_Q"}, "push", "previous", "part_q"),
        ]
    elif case == "middle_exact_12s":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 12.0, 0.0), ("b4", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
            ("m4", "b4", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ]
    elif case == "middle_over_12s":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 13.5, 0.0), ("b4", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
            ("m4", "b4", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ]
    elif case == "middle_split_12s":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 6.0, 0.0), ("b4", "c1", "body", 6.5, 0.0), ("b5", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
            ("m4", "b4", {"whole": True}, "hold", "previous", None),
            ("m5", "b5", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ]
    elif case == "cutaway_between":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 5.0, 0.0), ("b4", "c1", "body", 5.0, 0.0), ("b5", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
            ("m4", "b4", {"picture": "cut"}, "hold", "whole", None),
            ("m5", "b5", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ]
    elif case == "different_third_region":
        spans = [("b1", "c1", "body", 5.0, 0.0), ("b2", "c1", "body", 6.0, 0.0),
                 ("b3", "c1", "body", 8.0, 0.0), ("b4", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_P"}, "push", "whole", "part_p"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
            ("m4", "b4", {"region": "REGION_Q"}, "push", "whole", "part_q"),
        ]
    else:
        spans = [("b1", "c1", "body", 6.0, 0.0), ("b2", "c1", "body", 6.0, 0.0), ("b3", "c1", "body", 6.0, 0.0)]
        spec = [
            ("m1", "b1", {"whole": True}, "hold", "whole", None),
            ("m2", "b2", {"region": "REGION_Q"}, "push", "whole", "part_q"),
            ("m3", "b3", {"whole": True}, "pull", "previous", None),
        ]
    visual, timing, picks = _out_and_back_fixture(spans, extra_assets=extra, moments_spec=spec)
    found = [row["moment"] for row in validate(visual, timing, picks, style="gae") if row.get("code") == "view_out_and_back"]
    assert found == ([expected_moment] if expected_moment else [])
