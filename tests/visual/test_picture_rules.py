from pathlib import Path

import numpy as np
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



def test_region_reframe_shifts_first_then_fits_the_whole_subject_on_matte():
    from bti.visual.views import cuts_in_pose, region_bounds, region_fit, region_view_fits

    painting = (0, 0, 1920, 2200)
    asset = {"width": 1920, "height": 2200, "heads": ["CAP"], "regions": {
        "CAP": region(960, 570, 130, 190),
        "SMALL": region(1230, 1230, 112, 160),
        "TALL": region(1160, 1190, 410, 660),
    }}
    for name, start, expect_shift in (
        ("SMALL", (960, 1200, 1), True),
        ("TALL", (960, 1190, 1), False),
    ):
        focus = region_bounds(asset, [name], painting)[name]
        assert cuts_in_pose(start, asset, [name], painting)
        pose = detail.reframe_region(start, asset, painting, [name], [focus], [], [])
        assert region_view_fits(focus, pose)
        assert not cuts_in_pose(pose, asset, [name], painting)
        if expect_shift:
            assert pose[2] == start[2]
        else:
            head = region_bounds(asset, ["CAP"], painting)["CAP"]
            assert region_view_fits(head, pose)
            assert pose[2] < region_fit(focus)
            assert pose[2] > 1.2 * region_fit(painting)
            assert pose[0] == 960  # the matte is symmetric on a portrait painting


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
    pose = detail.reframe_region(start, asset, painting, ["CLASP"], [focus], [], [])
    assert start[2] < pose[2] <= region_fit(focus)
    assert region_view_fits(focus, pose)
    assert not cuts_in_pose(pose, asset, ["CLASP"], painting)
    assert not near_whole(painted_frame(pose, painting), painting)


def test_plan_and_repair_report_a_camera_cropping_the_planned_region(tmp_path, monkeypatch):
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

    def crop_region(*args, **kwargs):
        board, notes = original_compose(*args, **kwargs)
        shot = next(s for s in board["shots"] if s.get("moment") == target["id"])
        shot["params"]["camera"] = [{"at": {"rel": 0}, "cx": 1400, "cy": 1400, "zoom": 2, "ease": "linear"}]
        shot["slots"]["image"]["region"] = "COUNTER"
        return board, notes

    monkeypatch.setattr(composition, "compose", crop_region)
    for folder in ("inputs", "out"):
        (tmp_path / folder).mkdir()
    for file, content in (("inputs/picks.json", picks), ("inputs/timing.json", timing),
                          ("inputs/context.json", {"require_heads": True}), ("out/visual.json", visual),
                          ("out/regions.json", {"heads": []})):
        (tmp_path / file).write_text(json.dumps(content))
    assert "region_out_of_frame" in {row.get("code") for row in check.run_check(tmp_path)["issues"]}
    _, _, issues = repair.evaluate(tmp_path, visual, timing, picks, facts=None, sources="")
    assert "region_out_of_frame" in {row.get("code") for row in issues}
