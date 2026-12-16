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
