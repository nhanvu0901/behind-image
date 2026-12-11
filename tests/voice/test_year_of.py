import pytest

from bti.voice.speak import speak


def test_year_after_of_and_quantities():
    assert speak("Portrait of 1434") == "Portrait of fourteen thirty-four"
    assert speak("a total of 1434") == "a total of one thousand four hundred thirty-four"
    assert speak("of 1434 pieces") == "of one thousand four hundred thirty-four pieces"


@pytest.mark.parametrize(("written", "spoken"), [
    ("born around 1390 and died in 1441.", "born around thirteen ninety and died in fourteen forty-one."),
    ("painted about 1500.", "painted about fifteen hundred."),
    ("painted about 1500, when ...", "painted about fifteen hundred, when ..."),
    ("In about 1425 he moved to Lille.", "In about fourteen twenty-five he moved to Lille."),
    ("from around 1420 to 1430", "from around fourteen twenty to fourteen thirty"),
    ("made circa 1434", "made circa fourteen thirty-four"),
    ("made c. 1434", "made circa fourteen thirty-four"),
    ("made ca. 1434", "made circa fourteen thirty-four"),
    ("around 1390, Jan van Eyck was born", "around thirteen ninety, Jan van Eyck was born"),
    ("born approximately 1390", "born approximately thirteen ninety"),
    ("painted roughly 1500", "painted roughly fifteen hundred"),
    ("born in an estimated 1390", "born in an estimated thirteen ninety"),
])
def test_approximate_year(written, spoken):
    assert speak(written) == spoken


@pytest.mark.parametrize(("written", "spoken"), [
    ("about 1500 soldiers", "about one thousand five hundred soldiers"),
    ("around 1200 people", "around one thousand two hundred people"),
    ("roughly 2000 copies", "roughly two thousand copies"),
    ("painted about 1500 portraits", "painted about one thousand five hundred portraits"),
    ("in about 1500 portraits", "in about one thousand five hundred portraits"),
    ("made roughly 1500 copies", "made roughly one thousand five hundred copies"),
    ("Around 1500, mostly soldiers, survived.", "Around one thousand five hundred, mostly soldiers, survived."),
    ("more than 1500", "more than one thousand five hundred"),
    ("fewer than 1200", "fewer than one thousand two hundred"),
    ("over 1500 died", "over one thousand five hundred died"),
    ("about 1,500", "about one thousand five hundred"),
    ("a total of 1500", "a total of one thousand five hundred"),
    ("about 1500 died", "about one thousand five hundred died"),
])
def test_quantity_stays_cardinal(written, spoken):
    assert speak(written) == spoken
