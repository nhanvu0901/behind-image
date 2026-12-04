"""Small region pushes from the Arnolfini visual review of 2026-12-04."""

from copy import deepcopy

import pytest

from bti.compose.composer import compose


# Pixel geometry and subject IDs from the project picks and visual script.
DETAILS = (
    ("m42", "bead_strand", "BEADS_CLOSE", (1590, 1558, 43, 187)),
    ("m61", "carved_saint", "CARVED_SAINT", (2467, 1039, 42, 106)),
    ("m72", "mirror_glass_view", "MIRROR_REFLECTION", (1942, 1564, 161, 152)),
    ("m74", "jan_van_eyck", "MIRROR_DOOR", (1966, 1597, 32, 55)),
)
HEAD_REGIONS = {
    "MAN_HEAD": (1091, 943, 438, 372),
    "MAN_FACE": (1078, 1094, 179, 220),
    "WOMAN_HEAD": (3032, 1266, 342, 365),
    "WOMAN_FACE": (2906, 1236, 152, 194),
    "DATE_AND_WIFE": (2503, 1322, 914, 317),
}


@pytest.fixture(scope="module")
def arnolfini():
    detail_regions = {name: box for _, _, name, box in DETAILS}
    regions = {
        name: dict(zip(("x", "y", "rx", "ry"), box))
        for name, box in (HEAD_REGIONS | detail_regions).items()
    }
    picks = {
        "main_asset": "arnolfini",
        "assets": {"arnolfini": {"file": "arnolfini.jpg", "width": 3840, "height": 5253, "regions": regions}},
    }
    subjects = {
        "jan_van_eyck": ("MIRROR_DOOR",),
        "giovanni": ("MAN_HEAD", "MAN_FACE"),
        "costanza": ("WOMAN_HEAD", "WOMAN_FACE", "DATE_AND_WIFE"),
    }
    cast = [
        {"id": subject, "kind": "person", "shown_by": [{"region": name} for name in names]}
        for subject, names in subjects.items()
    ]
    # Give every recorded moment its own sentence at compact, synthetic times.
    moments, words, beats = [], [], []
    for i, (mid, subject, name, _) in enumerate(DETAILS):
        w0 = len(words)
        words.extend({"w": word, "s": 6 * i + j, "e": 6 * i + j + 0.9}
                     for j, word in enumerate(("Look", "at", "this", "detail", "here", "now.")))
        w1 = len(words)
        beats.append({"id": mid, "w0": w0, "w1": w1})
        moments.append({
            "id": mid, "line": mid, "w0": w0, "w1": w1, "about": subject,
            "show": {"region": name}, "move": "push", "from": "previous", "say": [],
        })
    return {"cast": cast, "moments": moments}, {"words": words, "beats": beats, "duration": 24}, picks


def assert_centred_on_region(end, box, painted=(0, 0, 3840, 5253)):
    x, y, rx, ry = box
    half_w, half_h = 960 / end["zoom"], 540 / end["zoom"]
    assert abs(x - end["cx"]) + rx <= half_w + 0.05
    assert abs(y - end["cy"]) + ry <= half_h + 0.05
    x0, y0, x1, y1 = painted
    assert end["cx"] == pytest.approx(min(max(x, x0 + half_w), x1 - half_w), abs=0.05)
    assert end["cy"] == pytest.approx(min(max(y, y0 + half_h), y1 - half_h), abs=0.05)


@pytest.mark.parametrize("mid, name, box", [(mid, name, box) for mid, _, name, box in DETAILS],
                         ids=[row[0] for row in DETAILS])
def test_push_ends_centred_on_the_whole_region(arnolfini, mid, name, box):
    visual, timing, picks = arnolfini
    storyboard, _ = compose(visual, timing, picks, {"id": "gae"})
    shots = {shot["id"]: shot for shot in storyboard["shots"]}
    assert f"s_{mid}" in shots, "the push needs its own view of the named region"
    shot = shots[f"s_{mid}"]
    assert shot["slots"]["image"]["region"] == name
    assert_centred_on_region(shot["params"]["camera"][-1], box)


def test_push_is_centred_as_close_as_the_painted_edge_allows(arnolfini):
    visual, timing, picks = deepcopy(arnolfini)
    picks["assets"]["arnolfini"]["content_box"] = {
        "x0": 1400, "y0": 0, "x1": 3840, "y1": 5253, "how": "set",
    }
    storyboard, _ = compose(visual, timing, picks, {"id": "gae"})
    beads = next(shot for shot in storyboard["shots"] if shot["id"] == "s_m42")
    assert_centred_on_region(beads["params"]["camera"][-1], DETAILS[0][3], (1400, 0, 3840, 5253))


def test_push_finishes_on_nearby_mirror_door_instead_of_holding_the_reflection(arnolfini):
    visual, timing, picks = deepcopy(arnolfini)
    box = (1952, 1574, 32, 55)
    picks["assets"]["arnolfini"]["regions"]["MIRROR_DOOR"].update(x=box[0], y=box[1])
    storyboard, _ = compose(visual, timing, picks, {"id": "gae"})
    shots = {shot["id"]: shot for shot in storyboard["shots"]}
    assert "s_m74" in shots
    assert_centred_on_region(shots["s_m74"]["params"]["camera"][-1], box)


def test_push_can_widen_around_its_target_to_keep_its_own_person(arnolfini):
    visual, timing, picks = deepcopy(arnolfini)
    picks["assets"]["arnolfini"]["regions"]["JAN_HEAD"] = {"x": 2440, "y": 1597, "rx": 50, "ry": 50}
    visual["cast"][0]["shown_by"].append({"region": "JAN_HEAD"})
    storyboard, _ = compose(visual, timing, picks, {"id": "gae"})
    door = next(shot for shot in storyboard["shots"] if shot["id"] == "s_m74")
    end = door["params"]["camera"][-1]
    assert_centred_on_region(end, DETAILS[-1][3])
    assert end["cx"] + 960 / end["zoom"] >= 2490 - 0.02
    assert end["zoom"] < 2
