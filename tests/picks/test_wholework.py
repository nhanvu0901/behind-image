"""The whole-work check shared by the main-painting search and the research job's first pass."""
from bti.picks import main_auto, wholework as ww


def test_a_part_word_is_found_once_the_known_name_is_taken_out():
    assert ww.partial_word("arnolfini portrait detail of the mirror", "arnolfini portrait") == "detail"
    assert ww.partial_word("arnolfini portrait", "arnolfini portrait") is None
    # a title that itself holds such a word is not a part
    assert ww.partial_word("the copy of the letter", "the copy of the letter") is None
    assert ww.partial_word("the copy of the letter cropped", "the copy of the letter") == "cropped"


def test_the_museum_size_line_gives_width_over_height_height_first():
    assert abs(ww.size_ratio("Oil on oak, 82.2 × 60 cm") - 60 / 82.2) < 1e-9
    assert abs(ww.size_ratio("82,2 x 60 cm") - 60 / 82.2) < 1e-9
    assert abs(ww.size_ratio("Width: 60 cm; Height: 82 cm") - 60 / 82) < 1e-9
    assert ww.size_ratio("no size here") is None
    assert ww.size_ratio("0 x 60 cm") is None


def test_shape_is_ok_off_or_unknown():
    r = 60 / 82
    assert ww.shape(600, 820, r) == ww.OK
    assert ww.shape(820, 600, r) == ww.OFF
    assert ww.shape(600, 820, None) == ww.UNKNOWN
    assert ww.shape(0, 820, r) == ww.UNKNOWN
    assert ww.shape_ok(600, 820, None) and not ww.shape_ok(820, 600, r)


def test_any_sign_against_wins_and_a_pass_needs_a_yes():
    assert not ww.verdict(words="detail", shape_sign=ww.OK, look=True)["whole"]
    assert not ww.verdict(shape_sign=ww.OFF, look=True)["whole"]
    no = ww.verdict(shape_sign=ww.OK, look=False)
    assert not no["whole"] and "looking model" in no["why"]
    assert ww.verdict(look=True)["whole"]
    assert ww.verdict(shape_sign=ww.OK)["whole"]
    unsure = ww.verdict()
    assert not unsure["whole"] and "nothing shows" in unsure["why"]


def test_the_main_painting_search_uses_the_shared_rules():
    assert main_auto._PARTIAL is ww.PARTIAL
    assert main_auto.RATIO_TOLERANCE == ww.RATIO_TOLERANCE
    assert main_auto._shape_ok(600, 820, 60 / 82) and not main_auto._shape_ok(820, 600, 60 / 82)


def test_the_free_search_without_a_project_takes_the_whole_work_and_never_a_part(monkeypatch):
    from bti.media import api

    def card(name, w, h, **extra):
        return {"source": "commons", "source_id": f"File:{name}.jpg", "title": "The Test Painting", "author": "A. Painter",
                "kind": "image", "width": w, "height": h, **extra}
    found = [card("The Test Painting (detail)", 8000, 10000), card("Copy after A. Painter - The Test Painting", 6400, 8000),
             card("A. Painter - The Test Painting", 3200, 4000), card("The Test Painting - wide", 7000, 4000)]

    class Commons:
        def search(self, query, limit):
            return found

    class Wikipedia:
        def search_leads(self, query):
            return []

        def work_facts(self, item):
            return None
    monkeypatch.setitem(api._SOURCES, "commons", Commons())
    monkeypatch.setitem(api._SOURCES, "wikipedia", Wikipedia())
    got = main_auto.find_free({"title": "The Test Painting", "artist": "A. Painter", "year": "1872"}, ratio=0.8)
    assert got["card"]["source_id"] == "File:A. Painter - The Test Painting.jpg"
    whys = " ".join(m["why"] for m in got["trail"]["misses"]) if got["trail"]["misses"] else ""
    assert got["trail"]["searches"]
    none = main_auto.find_free({"title": "", "artist": "A. Painter"})
    assert none["card"] is None and whys == ""
