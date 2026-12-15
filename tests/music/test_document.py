import pytest

from bti.engine.timing import Timing
from bti.music.document import MusicError, validate


def cue(**changes):
    result = {"recording": "one", "start": {"w": 0, "text": "Hello"}, "end": {"t": 5},
              "offset": 0, "role": "bed", "level": "normal", "fade_in": 1, "fade_out": 1, "why": "Quiet opening."}
    result.update(changes)
    return result


def test_valid_cue_resolves_word_anchor():
    result = validate({"cues": [cue()]}, {"one": {"duration": 60}}, Timing({"words": [{"w": "Hello", "s": 1}]}), 10)
    assert result[0]["start"] == 1
    assert result[0]["end"] == 5


@pytest.mark.parametrize("flags", [{"calm": False}, {}, {"calm": "true"}, {"calm": True, "hidden": True}])
def test_automatic_document_requires_visible_calm_recording(flags):
    doc = {"cues": [cue(start={"t": 0})]}
    rows = {"one": {"duration": 180, **flags}}
    with pytest.raises(MusicError) as exc:
        validate(doc, rows, Timing({}), 10, earlier_videos=[])
    assert exc.value.code == "recording_not_calm"
    assert exc.value.field == "cues[0]"
    assert validate(doc, rows, Timing({}), 10)


@pytest.mark.parametrize("change", [
    {"recording": "unknown"}, {"end": {"t": 12}}, {"offset": 58},
    {"level": "invalid"}, {"fade_in": -1}, {"role": "bad"},
    {"start": {"w": 0, "text": "Changed"}},
])
def test_refuses_invalid_cues(change):
    with pytest.raises(MusicError):
        validate({"cues": [cue(**change)]}, {"one": {"duration": 60}}, Timing({"words": [{"w": "Hello", "s": 1}]}), 10)


def test_refuses_overlap_outside_fades():
    with pytest.raises(MusicError):
        validate({"cues": [cue(start={"t": 0}, end={"t": 5}), cue(start={"t": 3}, end={"t": 8})]},
                 {"one": {"duration": 60}}, Timing({}), 10)


def test_store_round_trip_and_stale_revision(tmp_path):
    from bti.music import store
    tm = Timing({"words": [{"w": "Hello", "s": 1}]})
    library = {"one": {"duration": 60}}
    assert store.read(tmp_path) is None
    saved = store.set_document(tmp_path, {"cues": [cue()]}, library, tm, 10, base_rev=store.revision(None))
    assert store.read(tmp_path) == saved
    with pytest.raises(MusicError) as exc:
        store.set_document(tmp_path, {"cues": []}, library, tm, 10, base_rev=store.revision(None))
    assert exc.value.code == "stale_revision"
    assert store.read(tmp_path) == saved


def test_old_numeric_level_requires_reselecting_music():
    old = cue(level_db=-24)
    with pytest.raises(MusicError, match="choose the music again") as exc:
        validate({"cues": [old]}, {"one": {"duration": 60}}, Timing({"words": [{"w": "Hello", "s": 1}]}), 10)
    assert "choose the music again" in exc.value.fix.lower()


@pytest.mark.parametrize("level", ["soft", "normal", "strong"])
def test_named_level_is_accepted(level):
    assert validate({"cues": [cue(level=level)]}, {"one": {"duration": 60}},
                    Timing({"words": [{"w": "Hello", "s": 1}]}), 10)[0]["level"] == level


def test_short_recordings_are_only_for_swells():
    timing = Timing({"words": [{"w": "Hello", "s": 1}]})
    with pytest.raises(MusicError, match="swell"):
        validate({"cues": [cue()]}, {"one": {"duration": 44}}, timing, 10)
    assert validate({"cues": [cue(role="swell")]}, {"one": {"duration": 44}}, timing, 10)
    assert validate({"cues": [cue()]}, {"one": {"duration": 45}}, timing, 10)


def test_auto_music_lets_the_close_swell_and_keeps_the_outro_quiet():
    from bti.music.helper import validate_ending

    marks = {"closing": 20, "outro": 32}
    validate_ending([{"role": "ending", "start": 20, "end": 46}], marks)
    validate_ending([{"role": "swell", "start": 22, "end": 32}], marks)
    with pytest.raises(MusicError, match="outro"):
        validate_ending([{"role": "swell", "start": 29, "end": 34}], marks)
    with pytest.raises(MusicError, match="closing"):
        validate_ending([{"role": "ending", "start": 35, "end": 46}], marks)


def test_outro_music_landmarks_and_quiet_fade():
    from bti.music.export import landmarks
    from bti.music.mix import _build_filters, _envelope

    timing = Timing({"chapters": [{"id": "c1", "role": "closing", "start": 20}, {"id": "c2", "role": "outro", "start": 32}],
                     "beats": [{"chapter": "c1", "start": 20.5}, {"chapter": "c2", "start": 33}]})
    marks = landmarks({}, timing)
    assert marks == {"chapters": [20, 32], "closing": 20.5, "outro": 33}
    ending = {**cue(role="ending"), "start": 20, "end": 46, "outro_start": 33, "voice_end": 38}
    assert _envelope(ending) == "0"
    filters = _build_filters([("ending.wav", ending)], [-18], 46)
    assert "-6*clip((t-12.5000)/0.5,0,1)" in filters
    assert "afade=t=out:st=25.000000:d=1.000000" in filters


@pytest.mark.parametrize("role, limit, error", [("ident", 45, "ident_repeats"), ("bed", 180, "main_repeats"),
                                                ("ending", 180, "main_repeats")])
def test_music_variety_needs_an_available_alternative(role, limit, error):
    earlier = [{"ident": "one", "main": "one"}]
    doc = {"cues": [cue(role=role, start={"t": 0})]}
    rows = {"one": {"duration": 180, "calm": True}, "two": {"duration": limit - 1, "calm": True}}
    assert validate(doc, rows, Timing({}), 10, earlier_videos=earlier)
    rows["two"]["duration"] = limit
    rows["two"]["calm"] = False
    assert validate(doc, rows, Timing({}), 10, earlier_videos=earlier)
    rows["two"]["calm"] = True
    with pytest.raises(MusicError) as exc:
        validate(doc, rows, Timing({}), 10, earlier_videos=earlier)
    assert exc.value.code == error
    assert validate(doc, rows, Timing({}), 10)  # saved and hand-placed documents still load
    rows["two"]["hidden"] = True
    assert validate(doc, rows, Timing({}), 10, earlier_videos=earlier)


def test_variety_checks_main_across_bed_and_ending_and_checks_total_coverage():
    rows = {key: {"duration": 180, "calm": True} for key in ("one", "two", "three")}
    doc = {"cues": [cue(start={"t": 0}, end={"t": 20}),
                    cue(recording="two", start={"t": 20}, end={"t": 55}),
                    cue(role="ending", start={"t": 55}, end={"t": 72})]}
    with pytest.raises(MusicError) as exc:
        validate(doc, rows, Timing({}), 80, earlier_videos=[{"main": "one"}])
    assert exc.value.code == "main_repeats"
    doc["cues"].append(cue(role="swell", start={"t": 72}, end={"t": 76}))
    assert validate(doc, rows, Timing({}), 80)
    with pytest.raises(MusicError) as exc:
        validate(doc, rows, Timing({}), 80, earlier_videos=[])
    assert exc.value.code == "recording_over_half"


def test_same_recording_crossfade_counts_once_toward_half():
    doc = {"cues": [cue(start={"t": 0}, end={"t": 5}),
                    cue(start={"t": 4}, end={"t": 8})]}
    assert validate(doc, {"one": {"duration": 80, "calm": True}}, Timing({}), 16, earlier_videos=[])
