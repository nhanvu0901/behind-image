"""Compose and render the cold-open cut-outs on a synthetic harbour painting."""
from copy import deepcopy

import cv2
import numpy as np
import pytest

from bti.compose import compose, detail, teaser
from bti.engine import registry, storyboard
from bti.engine.scene import Scene
from bti.engine.timing import Timing
from bti.visual.validate import validate

SIZE = (1800, 1040)
REGIONS = {
    "LANTERN": {"x": 435, "y": 660, "rx": 34, "ry": 48, "label": "lantern"},
    "FLAG": {"x": 1110, "y": 323, "rx": 57, "ry": 29, "label": "flag"},
    "BELL": {"x": 794, "y": 646, "rx": 37, "ry": 40, "label": "bell"},
    "SHELL": {"x": 1280, "y": 865, "rx": 25, "ry": 17, "label": "shell"},
    "FACE": {"x": 608, "y": 388, "rx": 47, "ry": 65, "label": "face"},
    "WATCH": {"x": 600, "y": 520, "rx": 430, "ry": 470, "label": "watchman"},
}
CUES = ("lantern", "flag", "bell", "shell")


def fixture():
    lines = [
        "This is Harbour Watch by Iris Bell. At the quay there is a lantern, a flag, a bell and a shell.",
        "The watchman stands where the boats come in from the bay at the turning of the tide.",
        "The lantern was raised as a signal when a ship left the harbour after sunset.",
    ]
    timing = {"words": [], "beats": [], "chapters": []}
    moments = []
    time = 2.0
    for index, line in enumerate(lines):
        first = len(timing["words"])
        for token in line.split():
            timing["words"].append({"w": token, "s": round(time, 2), "e": round(time + 0.46, 2)})
            time += 0.52
        last = len(timing["words"])
        beat = f"b{index}"
        chapter = "c1" if index < 2 else "c2"
        timing["beats"].append({"id": beat, "chapter": chapter, "text": line, "w0": first, "w1": last})
        moments.append({"id": f"m{index}", "line": beat, "w0": first, "w1": last, "about": None,
                        "show": {"region": "WATCH"} if index == 1 else {"whole": True},
                        "move": "hold", "from": "previous", "say": [], "why": "test"})
        time += 0.5
    ground = moments[-1]["w0"]
    timing["duration"] = round(time + 1.0, 2)
    timing["chapters"] = [{"id": "c1", "role": "cold_open", "w0": 0, "w1": ground},
                          {"id": "c2", "role": "ground", "w0": ground, "w1": len(timing["words"])}]
    cue_words = {word: next(i for i in range(7, moments[0]["w1"])
                           if timing["words"][i]["w"].lower().strip(".,") == word) for word in CUES}
    moments[0]["say"] = [{"labels": [{"region": word.upper(), "word": cue_words[word], "text": word} for word in CUES]}]
    moments[-1]["say"] = [{"point": [{"region": "LANTERN", "word": ground + 1}]}]
    visual = {"schema": "bti.visual/1", "made_from": {"narration": "n", "timing": "t"}, "cast": [], "wanted": [], "moments": moments}
    picks = {"schema": "bti.picks/1", "main_asset": "A",
             "assets": {"A": {"kind": "image", "file": "painting.png", "width": SIZE[0], "height": SIZE[1], "regions": REGIONS}}}
    return visual, timing, picks, cue_words


def _cutouts(shot):
    return [o for o in shot["overlays"] if o["technique"] == teaser.TEASER_TECHNIQUE]


@pytest.mark.parametrize("magnify", [True, False])
def test_cold_open_marks_become_at_most_three_word_timed_cutouts(magnify, monkeypatch):
    visual, timing, picks, cue_words = fixture()
    if not magnify:
        monkeypatch.setattr(detail, "MAGNIFY_REGION_AREA_SHARE", 0)
    # Existing labels without indices can still use their spoken name.
    visual["moments"][0]["say"][0]["labels"][1].pop("word")
    assert not [i for i in validate(visual, timing, picks) if i.get("level") == "error"]
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    wide, close, ground = (next(s for s in sb["shots"] if s.get("moment") == f"m{i}") for i in range(3))
    opening = next(s for s in sb["shots"] if s["id"] == "s0000")
    assert opening["params"]["camera"] == wide["params"]["camera"]
    discs = _cutouts(wide)
    assert [o["params"]["at"] for o in discs] == [word.upper() for word in CUES[:3]]
    assert [o["start"]["t"] for o in discs] == [timing["words"][cue_words[w]]["s"] for w in CUES[:3]]
    assert all(abs(o["start"]["t"] + o["dur"] - close["start"]["t"]) < 1e-6 for o in discs)
    assert not {"AN-01", "X-HI-01", "KEY-01"} & {o["technique"] for o in wide["overlays"]}
    assert any(note.get("region") == "SHELL" and note["rule"] == "B3" for note in notes)
    assert not _cutouts(close) and not _cutouts(ground)
    assert all(s["technique"] != detail.MAGNIFIER for s in (opening, wide, close))
    if magnify:
        assert ground["technique"] == detail.MAGNIFIER
        assert ground["params"]["at"] == "LANTERN"
    else:
        assert any(o["technique"] in {"AN-01", "X-HI-01"} for o in ground["overlays"])


def test_cold_open_point_can_be_disabled(monkeypatch):
    visual, timing, picks, cue_words = fixture()
    visual["moments"][0]["say"] = [{"point": [{"region": "LANTERN", "word": cue_words["lantern"]}]}]
    on, _ = compose(visual, timing, picks, {"id": "gae"})
    on_shot = next(s for s in on["shots"] if s.get("moment") == "m0")
    assert len(_cutouts(on_shot)) == 1
    monkeypatch.setattr(teaser, "TEASER_CUTOUTS_ENABLED", False)
    off, _ = compose(visual, timing, picks, {"id": "gae"})
    off_shot = next(s for s in off["shots"] if s.get("moment") == "m0")
    assert not _cutouts(off_shot)
    assert any(o["technique"] == "AN-01" for o in off_shot["overlays"])


def paint(path):
    """Make a small, deterministic painting with a recognisable face and distinct detail colours."""
    w, h = SIZE
    sky = np.linspace((94, 112, 126), (156, 178, 195), h, dtype=np.float32)
    art = np.broadcast_to(sky[:, None, :], (h, w, 3)).copy().astype(np.uint8)
    cv2.ellipse(art, (1318, 265), (94, 94), 0, 0, 360, (153, 201, 240), -1, cv2.LINE_AA)
    def polygon(points, colour):
        cv2.fillPoly(art, [np.asarray(points, np.int32)], colour, cv2.LINE_AA)

    polygon([(0, 490), (250, 368), (527, 447), (730, 394), (1000, 467), (1800, 384), (1800, 674), (0, 688)], (106, 117, 121))
    polygon([(0, 570), (1800, 535), (1800, 1040), (0, 1040)], (108, 121, 96))
    rng = np.random.default_rng(127)
    for _ in range(180):
        x, y = int(rng.integers(0, w)), int(rng.integers(559, h))
        cv2.line(art, (x, y), (x + int(rng.integers(15, 150)), y - 2), (124, 140, 119), 2, cv2.LINE_AA)
    polygon([(0, 680), (910, 751), (1500, 1040), (0, 1040)], (70, 83, 96))
    polygon([(505, 720), (510, 506), (570, 438), (645, 432), (733, 524), (702, 738)], (58, 54, 59))
    cv2.ellipse(art, (608, 388), (47, 65), 9, 0, 360, (95, 154, 196), -1, cv2.LINE_AA)
    cv2.line(art, (555, 363), (666, 349), (44, 53, 61), 22, cv2.LINE_AA)
    cv2.circle(art, (629, 386), 4, (45, 51, 58), -1, cv2.LINE_AA)
    cv2.line(art, (425, 711), (445, 613), (40, 50, 62), 11, cv2.LINE_AA)
    cv2.rectangle(art, (402, 619), (468, 702), (68, 141, 216), -1, cv2.LINE_AA)
    cv2.rectangle(art, (413, 628), (456, 690), (125, 213, 255), -1, cv2.LINE_AA)
    cv2.line(art, (1061, 301), (1052, 672), (55, 61, 64), 8, cv2.LINE_AA)
    polygon([(1061, 299), (1110, 284), (1174, 309), (1148, 350), (1060, 345)], (59, 72, 171))
    polygon([(752, 672), (774, 613), (814, 613), (838, 672)], (84, 159, 175))
    cv2.ellipse(art, (794, 674), (42, 10), 0, 0, 360, (49, 100, 118), -1, cv2.LINE_AA)
    cv2.ellipse(art, (1280, 865), (25, 17), 0, 180, 360, (157, 185, 212), -1, cv2.LINE_AA)
    noise = rng.normal(0, 1.7, (h, w, 1))
    assert cv2.imwrite(str(path), np.clip(art + noise, 0, 255).astype(np.uint8))


def render_fixture(path):
    visual, timing, picks, _ = fixture()
    paint(path / "painting.png")
    sb, _ = compose(visual, timing, picks, {"id": "gae"})
    tm = Timing(timing)
    bundle = registry.load_bundle("gae")
    assert not registry.check_registry(bundle)
    assert not [row for row in storyboard.validate(sb, tm, bundle, path) if row["level"] == "error"]
    view = storyboard.resolve(sb, tm, bundle)
    scene = Scene(path, view, tm, bundle)
    stripped = deepcopy(view)
    for shot in stripped["shots"]:
        shot["overlays"] = [ov for ov in shot["overlays"] if ov["technique"] != teaser.TEASER_TECHNIQUE]
    return scene, Scene(path, stripped, tm, bundle)


def test_engine_changes_only_pixels_inside_active_discs(tmp_path):
    scene, control = render_fixture(tmp_path)
    wide = next(s for s in scene.sb["shots"] if s.get("moment") == "m0")
    discs = _cutouts(wide)
    for count, disc in enumerate(discs, 1):
        time = disc["_t0"] + 0.30
        frame, original = scene.frame_at(time), control.frame_at(time)
        painted = np.any(frame != original, axis=2)
        boxes = np.zeros_like(painted)
        view = scene.shot_at(time).base.view(time)
        left, top = view.to_screen(0, 0)
        right, bottom = view.to_screen(*SIZE)
        assert 0 <= left < right <= 1920 and 0 <= top < bottom <= 1080
        for active in discs[:count]:
            x0, y0, x1, y1 = active["params"]["box"]
            assert x0 > right
            boxes[y0:y1, x0:x1] = True
            assert painted[(y0 + y1) // 2, (x0 + x1) // 2]
            assert not painted[y0, x0]  # circle rather than square
        assert not np.any(painted & ~boxes)
    for time in (discs[0]["_t0"] - 0.1, wide["_t1"] + 0.1):
        assert np.array_equal(scene.frame_at(time), control.frame_at(time))
