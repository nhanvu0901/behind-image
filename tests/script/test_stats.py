import pytest

from bti.script import stats
from bti.script.kinds import LABELS
from script_helpers import make_narration, make_outline, words


def test_count_words_ignores_lone_punctuation():
    assert stats.count_words("One — two  three,\nfour.") == 4 and stats.count_words("") == 0


def test_minutes_at_configurable_rate():
    assert stats.WPS_DEFAULT == 2.41
    assert stats.minutes(241 * 60) == 100.0
    assert stats.minutes(120, 2.0) == 1.0 and stats.minutes(120, 0) == 0.0


def test_sentences_keep_abbreviations_and_years():
    s = stats.sentences("Dr. Smith saw it in c. 1390. He left! Was it 1434? Yes.")
    assert s == ["Dr. Smith saw it in c. 1390.", "He left!", "Was it 1434?", "Yes."]


def test_narration_stats_per_chapter_budget():
    n, o = make_narration((100, 200, 100)), make_outline()
    st = stats.narration_stats(n, o)
    assert st["words"] == 400 and st["beats"] == 6 and st["target_words"] == 400 and st["target_ratio"] == 1.0
    assert [c["words"] for c in st["chapters"]] == [100, 200, 100]
    assert st["chapters"][1]["budget"] == 200 and st["chapters"][1]["ratio"] == 1.0
    assert st["minutes"] == round(400 / 2.41 / 60, 2)
    assert stats.narration_stats(n, o, 4.0)["minutes"] == round(400 / 4 / 60, 2)


def test_the_sentence_limit_is_one_number():
    assert stats.MAX_SENTENCE_WORDS == 25
    assert stats.STYLE_TARGETS["max"] == stats.MAX_SENTENCE_WORDS
    assert "p90_max" not in stats.STYLE_TARGETS and "share_over_25_max" not in stats.STYLE_TARGETS      # the old, vaguer limits (32 and a quarter over 25) are gone
    S = lambda k: " ".join(["Word"] * k) + "."
    prof = stats.sentence_profile([S(stats.MAX_SENTENCE_WORDS + 1)] * 10)
    assert f"share_over_{stats.MAX_SENTENCE_WORDS}" in prof          # the key names the limit: change the number and this test says the key must be renamed
    assert prof[f"share_over_{stats.MAX_SENTENCE_WORDS}"] == 1.0


def test_sentence_profile_against_targets():
    S = lambda k: " ".join(["Word"] * k) + "."
    prof = stats.sentence_profile([f"{S(6)} {S(12)} {S(15)} {S(21)}"] * 3)
    assert prof["sentences"] == 12 and prof["median"] == 13.5 and prof["share_over_25"] == 0 and prof["notes"] == []
    assert prof["share_short_8"] == 0.25 and prof["share_long_20"] == 0.25 and prof["max_run_over_8"] == 3 and prof["questions"] == 0
    one = stats.sentence_profile([f"{S(6)} {S(13)} {S(18)} {S(26)}"] * 3)
    assert one["share_over_25"] == 0.25 and any("longer than 25 words" in x for x in one["notes"])
    flat = stats.sentence_profile([S(40)] * 10)
    assert flat["share_over_25"] == 1.0 and flat["notes"]
    monotone = stats.sentence_profile([f"{S(14)} {S(21)}"] * 7)
    assert monotone["max_run_over_8"] == 14 and any("sentences in a row are longer than 8 words" in x for x in monotone["notes"])
    assert monotone["share_long_20"] == 0.5 and any("20 words or longer" in x for x in monotone["notes"])
    frag = stats.sentence_profile(["No. Yes. Ok. " + S(15)] * 5)
    assert frag["share_under_4"] > 0.05 and any("shorter than 4" in x for x in frag["notes"])
    q = stats.sentence_profile(["Why did he hide it? Nobody knew. Was it forged?"])
    assert q["questions"] == 2
    assert stats.sentence_profile([])["sentences"] == 0


def test_legacy_length_is_ignored_in_favor_of_chapter_budgets():
    from bti.script import validate

    n, o = make_narration((100, 200, 100)), make_outline()
    o.target_words = 2000  # A saved outline from before budgets governed length.
    assert stats.narration_stats(n, o)["target_words"] == 400
    assert not {"words_under", "words_off_target"} & {i["code"] for i in validate.validate_narration(n, o)}
    assert {i["code"] for i in validate.validate_outline(o)} & {"outline_short", "budget_sum"} == {"outline_short"}
    o.chapters[1].word_budget = 25000
    assert not {"outline_short", "budget_sum"} & {i["code"] for i in validate.validate_outline(o)}


def test_ear_measures_match_reference_counts_and_case_warning_is_unchanged():
    from bti.auto_run.checks import vet
    from bti.script import validate, versions

    n, o = make_narration((10,), per_chapter=1), make_outline()
    years = (1593, 1652, 1900, 1942, 1949, 1960, 1630, 1639, 1621, 1613, 1972, 1974, 1984, 1982, 1984, 1954, 1972, 1879)
    names = "Ada Flint. Bram Stone. Clara Reed. Dalia Brook. Emil Vale. Flora Pike. Greta Holt. Hugh Grey. A keeper named Iona."
    dates = " ".join(f"The first record says {year}." for year in years)
    n.chapters[0].beats[0].text = f"The painter was Jules Fox. {names} {dates} The records mention the 1940s and 1,600 visitors."
    brief = {"kind": "case", "painting": {"artist": "Jules Fox"}}
    ear = stats.narration_stats(n, o, painter="Jules Fox")["ear"]
    assert tuple(ear[k] for k in ("years_said", "years_distinct", "steps_back", "people_named")) == (18, 16, 6, 9)
    num = versions.numbers(n, o, brief=brief)
    assert num["ear"] == {key: ear[key] for key in versions.EAR_COUNTS}
    assert "steps back 6" in versions.render_numbers(num)
    warnings = [i for i in validate.validate_narration(n, o, brief=brief) if i["code"] in ("case_ear_limits", "ear_limits")]
    assert warnings == [{"level": "warning", "code": "case_ear_limits",
                         "message": "The case narration exceeds the listening targets: years said: 18 (limit 10), people named: 9 (limit 5), steps back: 6 (limit 2).",
                         "args": {"years_said": {"count": 18, "limit": 10}, "people_named": {"count": 9, "limit": 5}, "steps_back": {"count": 6, "limit": 2}}}]
    assert vet("narration", warnings)[0] == "ok"

    years = (1431, 1390, 1441, 1432, 1434, 1934, 1426, 1433)
    n.chapters[0].beats[0].text = " ".join(f"The ledger says {year}." for year in years)
    ear = stats.narration_stats(n, o)["ear"]
    assert (ear["years_said"], ear["years_distinct"], ear["steps_back"]) == (8, 8, 3)


@pytest.mark.parametrize("kind", [None, *(kind for kind in LABELS if kind != "case")])
@pytest.mark.parametrize("year_count,people_count,expected", [
    (11, 5, {"years_said": {"count": 11, "limit": 10}}),
    (10, 6, {"people_named": {"count": 6, "limit": 5}}),
    (10, 5, {}),
])
def test_non_case_listening_limits(kind, year_count, people_count, expected):
    from bti.auto_run.checks import vet
    from bti.script import validate, versions

    n, o = make_narration((10,), per_chapter=1), make_outline()
    dates = " ".join(f"The record says {year}." for year in range(2010, 2010 - year_count, -1))
    people = " ".join(f"A person named Fixture{letter}." for letter in "abcdef"[:people_count])
    n.chapters[0].beats[0].text = f"{dates} {people}"
    brief = {"kind": kind} if kind else None
    num = versions.numbers(n, o, brief=brief)
    assert num["ear"] == {"years_said": year_count, "years_distinct": year_count, "steps_back": year_count - 1, "people_named": people_count}
    assert num["show_ear"] is True
    rendered = versions.render_numbers(num)
    assert f"years said {year_count}" in rendered and f"people named {people_count}" in rendered
    warnings = [i for i in validate.validate_narration(n, o, brief=brief) if i["code"] in ("case_ear_limits", "ear_limits")]
    if expected:
        counts = ", ".join(f"{key.replace('_', ' ')}: {item['count']} (limit {item['limit']})" for key, item in expected.items())
        assert warnings == [{"level": "warning", "code": "ear_limits", "message": f"The narration exceeds the listening targets: {counts}.", "args": expected}]
        assert "- warning ear_limits" in rendered
        verdict, stopping, tolerated = vet("narration", warnings)
        assert verdict == "ok" and stopping == [] and tolerated[0]["code"] == "ear_limits"
    else:
        assert warnings == []
        assert "ear_limits" not in rendered
