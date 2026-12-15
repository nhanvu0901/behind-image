"""Automatic detail treatments begin in the composer, using existing visual intents."""
import pytest

from bti.compose import compose, detail
from bti.scorecard.audit import measure_frame


def program(*views, starts=None, word_span=4.0):
    starts = starts or [10.0 * i for i in range(len(views))]
    words, beats, moments = [], [], []
    for i, (at, (show, say)) in enumerate(zip(starts, views)):
        mid = f"m{i}"
        w0 = len(words)
        step = word_span / 4
        words.extend({"w": w, "s": at + j * step, "e": at + (j + 0.9) * step}
                     for j, w in enumerate(("Here", "is", "the", "detail.")))
        beats.append({"id": mid, "w0": w0, "w1": len(words)})
        moments.append({"id": mid, "line": mid, "w0": w0, "w1": len(words),
                        "show": show, "move": "hold", "from": "previous", "say": say})
    regions = {
        "script": {"x": 3120, "y": 1230, "rx": 185, "ry": 45},
        "face": {"x": 1300, "y": 1600, "rx": 485, "ry": 400},
        "hand": {"x": 4600, "y": 2370, "rx": 515, "ry": 410},
        "wide": {"x": 3000, "y": 1800, "rx": 2700, "ry": 1600},
        "near": {"x": 3120, "y": 1230, "rx": 520, "ry": 405},
    }
    visual = {"cast": [], "moments": moments}
    timing = {"words": words, "beats": beats, "duration": starts[-1] + 6}
    picks = {"main_asset": "art", "assets": {"art": {
        "file": "art.jpg", "width": 6000, "height": 3600, "regions": regions,
    }}}
    return visual, timing, picks


def shots_for(visual, timing, picks, **kwargs):
    doc, notes = compose(visual, timing, picks, "gae", **kwargs)
    return {s.get("moment"): s for s in doc["shots"]}, notes


WHOLE = {"whole": True}
SCRIPT_POINT = {"point": [{"region": "script", "word": 6}]}
SCRIPT_READ = {"read": {"region": "script", "text": "Fuit hic"}}


@pytest.mark.parametrize("intent", [SCRIPT_POINT, SCRIPT_READ])
def test_tiny_point_or_read_on_the_whole_painting_uses_locator(intent):
    shots, notes = shots_for(*program((WHOLE, []), (WHOLE, [intent]), ({"region": "face"}, [])))
    shot = shots["m1"]
    assert shot["technique"] == detail.MAGNIFIER
    assert shot["slots"]["image"] == {"asset": "art", "region": "script"}
    assert shot["params"] == {"at": "script", "reading": "Fuit hic" if "read" in intent else ""}
    assert shot["transition_in"] == {"technique": "TR-01", "dur": 0.5, "params": {}}
    assert shot["overlays"] == []
    assert {"moment": "m1", "rule": "C8", "what": "magnified"} in notes


@pytest.mark.parametrize(("read", "facts", "expected"), [
    ({"region": "script", "text": "Fuit hic", "translation": "Was here"}, {}, "Was here"),
    (SCRIPT_READ["read"], {"f1": 'The inscription “Fuit hic” translates as “Was here”.'}, "Was here"),
    (SCRIPT_READ["read"], {"f1": '“Different words” means “An unrelated translation”.'}, "Fuit hic"),
])
def test_locator_caption_prefers_explicit_translation(read, facts, expected):
    visual, timing, picks = program((WHOLE, []), (WHOLE, [{"read": read}]))
    timing["beats"][1]["facts"] = ["f1"]
    shots, _ = shots_for(visual, timing, picks, facts=facts)
    assert shots["m1"]["params"]["reading"] == expected


@pytest.mark.parametrize("reason", ["framed", "near", "large", "intro", "labels", "cold", "opening_label", "disabled"])
def test_locator_respects_the_existing_view_and_devices(reason, monkeypatch):
    view = {"region": reason} if reason == "near" else {"region": "script"} if reason == "framed" else WHOLE
    intents = [SCRIPT_READ]
    if reason == "large":
        intents = [{"point": [{"region": "face", "word": 6}]}]
    if reason == "intro":
        intents += [{"intro": "author", "word": 4}]
    if reason == "labels":
        intents += [{"labels": [{"region": "face", "text": "Face"}]}]
    starts = [0, 6] if reason == "opening_label" else None
    visual, timing, picks = program(({"region": "wide"}, []), (view, intents), starts=starts)
    if reason == "cold":
        timing["chapters"] = [{"id": "cold", "role": "cold_open"}]
        timing["beats"][1]["chapter"] = "cold"
    if reason == "intro":
        visual["cast"] = [{"id": "author", "kind": "thing", "name": "Author", "strip": True,
                           "shown_by": [{"region": "script"}]}]
    if reason == "disabled":
        monkeypatch.setattr(detail, "MAGNIFY_REGION_AREA_SHARE", 0)
    shots, notes = shots_for(visual, timing, picks)
    assert all(s["technique"] != detail.MAGNIFIER for s in shots.values())
    assert all(n["what"] != "magnified" for n in notes)
    if reason in ("framed", "disabled"):
        assert any(o["technique"] == "DOC-01" for s in shots.values() for o in s["overlays"])


def test_close_view_borrows_a_pause_to_hold_and_dissolves_to_the_next_detail():
    shots, _ = shots_for(*program(
        (WHOLE, []),
        ({"region": "face"}, [{"point": [{"region": "face", "word": 6}]}]),
        ({"region": "hand"}, []),
        starts=[0, 10, 13.5], word_span=3,
    ))
    close, hand = shots["m1"], shots["m2"]
    assert close["start"]["t"] == 9.5
    assert hand["start"]["t"] - close["start"]["t"] == detail.CLOSE_HOLD_S
    camera = close["params"]["camera"]
    assert 1 < camera[-1]["zoom"] / camera[0]["zoom"] <= 1.12
    assert not {o["technique"] for o in close["overlays"]} & {"AN-01", "HI-01", "X-HI-01"}
    assert hand["transition_in"] == {"technique": "TR-01", "dur": 0.5, "params": {}}
    assert shots["m0"]["transition_in"] is None


def test_close_hold_does_not_move_into_previous_words():
    shots, _ = shots_for(*program(
        (WHOLE, []), ({"region": "wide"}, []), ({"region": "face"}, []), ({"region": "hand"}, []),
        starts=[0, 8, 11, 14], word_span=3,
    ))
    assert shots["m2"]["start"]["t"] == 11
    assert shots["m3"]["start"]["t"] == 14


def test_scorecard_measures_the_enlarged_region():
    visual, timing, picks = program((WHOLE, []), (WHOLE, [SCRIPT_POINT]))
    doc, _ = compose(visual, timing, picks, "gae")
    regions = picks["assets"]["art"]["regions"]
    original = measure_frame(doc, timing, "art", regions, ["script"], 9)
    magnified = measure_frame(doc, timing, "art", regions, ["script"], 12)
    assert magnified["in_frame"] is True
    assert magnified["darkened"] is False
    assert magnified["size_frame_height"] > original["size_frame_height"] * 5


def test_zero_threshold_keeps_the_legacy_pointer(monkeypatch):
    monkeypatch.setattr(detail, "MAGNIFY_REGION_AREA_SHARE", 0)
    shots, notes = shots_for(*program((WHOLE, []), (WHOLE, [SCRIPT_POINT])))
    assert any(o["technique"] in {"AN-01", "X-HI-01"} for s in shots.values() for o in s["overlays"])
    assert all(n["what"] != "magnified" for n in notes)
