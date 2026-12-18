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
