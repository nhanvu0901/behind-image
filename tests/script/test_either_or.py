"""Fix 7-B: a disputed aside told as one either-or sentence in the narrator's own voice (the draft wording of prompts/rules_voice.md) raises
none of the narration checks that guard hedging and attribution: no softener is counted, no attribution phrase is found, and no check
about the certainty of a disputed fact exists that it could trip."""
import pytest

from bti.script import sourcenames, validate
from bti.script.stats import voice_counts
from bti.script.store import Fact
from script_helpers import make_narration, make_outline

EITHER_OR = [
    "The figure on the lid is a saint, either the one sailors prayed to, or the one who guarded the town.",
    "The carved woman on the chair is a saint, either Martha, who kept the house, or Margaret, who guarded childbirth.",
    "She is either Saint Martha or Saint Margaret.",
]


@pytest.mark.parametrize("sentence", EITHER_OR)
def test_an_either_or_counts_no_softener_and_no_attribution(sentence):
    assert voice_counts(sentence)[0] == 0
    assert sourcenames.find_attribution(sentence) == []


@pytest.mark.parametrize("sentence", EITHER_OR)
def test_an_either_or_of_a_disputed_aside_adds_no_voice_or_attribution_warning(sentence):
    n = make_narration((84, 200, 100), per_chapter=4)
    n.chapters[0].beats[-1].text = n.chapters[0].beats[-1].text[:-1] + "?"
    n.chapters[1].beats[-1].facts = ["f02"]
    o = make_outline(approved=True)
    o.facts.append(Fact("f03", "The carved figure on the chair is Saint Martha or Saint Margaret.", ["PAY-03"], "disputed",
                        "sources differ: Martha, patron of housewives, or Margaret, patron of childbirth", "aside"))
    o.chapters[1].facts.append("f03")
    beat = n.chapters[1].beats[1]
    beat.text, beat.facts = beat.text + " " + sentence, ["f01", "f03"]
    codes = {i["code"] for i in validate.validate_narration(n, o) if sentence in str(i.get("sentence", "")) + str(i.get("message", ""))}
    codes |= {i["code"] for i in validate.validate_narration(n, o) if i.get("beat") == beat.id}
    assert not codes & {"softener_density", "softener_stack", "attribution_phrase", "source_talk", "spoken_chars"}
