import json

import pytest

from bti.visual.check import run_check
from bti.visual.validate import validate


def sample():
    return {"schema": "bti.visual/1", "made_from": {"narration": "abc", "timing": "def"},
            "cast": [{"id": "river", "kind": "thing", "name": "river", "also": [], "strip": False, "sub": "", "shown_by": [{"region": "RIVER"}]}],
            "wanted": [], "moments": [{"id": "m1", "line": "b1", "w0": 0, "w1": 2, "about": "river", "show": {"region": "RIVER"}, "move": "hold", "from": "whole", "say": [], "why": "Dòng sông."}]}


def test_reports_multiple_rules_without_mutation():
    doc = sample()
    doc["moments"][0].update(w1=1, show={"region": "SKY"})
    timing = {"words": [{"w": "A", "s": 0, "e": .2}, {"w": "river.", "s": .2, "e": 2}], "beats": [{"id": "b1", "w0": 0, "w1": 2}]}
    before = repr(doc)
    issues = validate(doc, timing)
    assert {issue["rule"] for issue in issues} >= {"V1", "V2", "V3"}
    assert repr(doc) == before
    assert all(issue["message"] for issue in issues)


def timing():
    return {"words": [{"w": w, "s": i * .8, "e": (i + 1) * .8} for i, w in enumerate(["A", "river", "flows", "towards", "Bruges."])],
            "beats": [{"id": "b1", "w0": 0, "w1": 5}]}


def valid():
    doc = sample()
    doc["moments"][0]["w1"] = 5
    doc["moments"][0].update(show={"whole": True}, about=None)
    return doc


def test_valid_document_and_shape_errors_are_reported_together():
    doc = valid()
    doc['moments'][0].update(show={'whole': True}, about=None)
    assert not [i for i in validate(doc, timing()) if i.get("level") != "review"]
    doc = valid()
    doc["moments"][0]["move"] = "fly"
    doc["cast"][0]["strip"] = "yes"
    issues = validate(doc, timing())
    assert len([i for i in issues if i["rule"] == "shape"]) >= 2


def test_missing_want_and_duplicate_introduction():
    doc = valid()
    doc["moments"][0]["show"] = {"want": "missing", "else": {"whole": True}}
    doc["moments"][0]["say"] = [{"intro": "river", "word": 1}, {"intro": "river", "word": 1}]
    rules = {i["rule"] for i in validate(doc, timing())}
    assert {"V4", "V5"} <= rules


def test_point_person_and_bad_text():
    doc = valid()
    doc["cast"][0]["kind"] = "person"
    doc["moments"][0]["say"] = [{"point": [{"region": "RIVER", "word": 1}]}, {"read": {"region": "RIVER", "text": "invented inscription"}}]
    rules = {i["rule"] for i in validate(doc, timing())}
    assert {"V8", "V12"} <= rules


def test_bad_pair_and_map():
    doc = valid()
    doc["moments"][0]["about"] = None
    doc["moments"][0]["show"] = {"map": {"places": ["Bruges"]}, "else": {"whole": True}}
    assert "V11" in {i["rule"] for i in validate(doc, timing())}


def test_proper_name_and_repeated_region():
    doc = valid()
    doc["moments"][0].update(show={"region": "RIVER"}, about="river")
    doc["cast"][0].update(kind="person", name="Bruges", strip=False)
    doc["moments"] = [{**doc["moments"][0], "id": f"m{i}", "w0": i, "w1": i + 1,
                       "show": {"region": "RIVER"} if i % 2 == 0 else {"picture": "OTHER"}}
                      for i in range(9)]
    tm = {"words": [{"w": "word", "s": i, "e": i + .8} for i in range(9)],
          "beats": [{"id": "b1", "w0": 0, "w1": 9}]}
    rules = {i["rule"] for i in validate(doc, tm)}
    assert {"V6", "V10"} <= rules


def test_whole_in_middle_is_reviewed():
    doc = valid()
    first = doc["moments"][0]
    doc["moments"] = [{**first, "id": "m1", "w0": 0, "w1": 1},
                      {**first, "id": "m2", "w0": 1, "w1": 4, "about": None, "show": {"whole": True}},
                      {**first, "id": "m3", "w0": 4, "w1": 5}]
    spoken = timing()
    spoken["beats"] = [{"id": "b1", "w0": 0, "w1": 4}, {"id": "close", "w0": 4, "w1": 5}]
    doc["moments"][-1]["line"] = "close"
    assert any(i["rule"] == "V9" and i["moment"] == "m2" for i in validate(doc, spoken))


def test_shape_errors_do_not_hide_independent_timing_violation():
    doc = valid()
    doc["moments"][0]["move"] = "fly"
    doc["moments"][0]["w1"] = 1
    rules = {issue["rule"] for issue in validate(doc, timing())}
    assert {"shape", "V1", "V2"} <= rules


def test_filename_is_forbidden_even_when_spoken():
    doc = valid()
    doc["moments"][0]["say"] = [{"read": {"region": "RIVER", "text": "painting.jpg"}}]
    spoken = timing()
    spoken["words"][1]["w"] = "painting.jpg"
    picks = {"assets": {"A": {"file": "media/painting.jpg"}}, "main_asset": "A"}
    assert "V12" in {i["rule"] for i in validate(doc, spoken, picks)}


def test_unverifiable_pair_semantics_are_returned_for_review():
    doc = valid()
    doc["moments"][0]["about"] = None
    doc["moments"][0]["show"] = {"pair": [{"picture": "A"}, {"picture": "B"}]}
    checks = validate(doc, timing())
    assert any(i["rule"] == "V11" and i.get("level") == "review" for i in checks)


def test_thing_strip_needs_familiarity_review():
    doc = valid()
    doc["cast"][0].update(strip=True, term=True)
    assert any(i["rule"] == "V6" and i.get("level") == "review" for i in validate(doc, timing()))


def test_missing_wanted_picture_checks_the_actual_fallback():
    doc = valid()
    doc['moments'][0]['about'] = 'river'
    doc["wanted"] = [{"id": "w1", "subject": "river", "kind": "object", "search": "river", "alt": [],
                      "period": None, "status": "none", "picture": None, "tried": ["river"]}]
    doc["moments"][0]["show"] = {"want": "w1", "else": {"region": "SKY"}}
    assert "V3" in {issue["rule"] for issue in validate(doc, timing())}


def test_point_in_main_painting_region_is_allowed():
    doc = valid()
    doc["moments"][0].update(about=None, show={"picture": "B"}, say=[{"point": [{"region": "RIVER", "word": 1}]}])
    picks = {"main_asset": "A", "assets": {"A": {"regions": {"RIVER": {}}}, "B": {"regions": {"DETAIL": {}}}}}
    assert not [i for i in validate(doc, timing(), picks) if i["rule"] == "V8" and i.get("level") != "review"]


def test_thing_strip_no_longer_requires_term_statement():
    doc = valid()
    doc['cast'][0]['strip'] = True
    assert any(i['rule'] == 'V6' and i.get('level') != 'review' for i in validate(doc, timing()))
    doc['cast'][0]['term'] = True
    assert any(i['rule'] == 'V6' and i.get('level') != 'review' for i in validate(doc, timing()))


def test_namecards_require_later_chapter_and_show_the_thing():
    doc = valid()
    doc['cast'][0].update(strip=True, also=['stream'])
    doc['moments'][0].update(show={'region': 'RIVER'}, say=[{'intro': 'river', 'word': 1}])
    spoken = timing()
    spoken['chapters'] = [{'id': 'c1'}, {'id': 'c2'}]
    spoken['beats'] = [{'id': 'b1', 'chapter': 'c1', 'w0': 0, 'w1': 5}]
    assert 'intro_thing_not_needed' in {i.get('code') for i in validate(doc, spoken)}
    spoken['words'].append({'w': 'stream', 's': 4.1, 'e': 5})
    spoken['beats'].append({'id': 'b2', 'chapter': 'c2', 'w0': 5, 'w1': 6})
    assert not {i.get('code') for i in validate(doc, spoken)} & {'intro_thing_not_needed', 'intro_thing_not_shown'}
    doc['moments'][0]['show'] = {'region': 'SKY'}
    assert 'intro_thing_not_shown' in {i.get('code') for i in validate(doc, spoken)}


def test_place_namecard_is_only_on_a_borrowed_picture():
    doc = valid()
    doc['cast'][0].update(kind='place', name='Bruges', strip=True, shown_by=[{'picture': 'MAP'}])
    doc['moments'][0].update(show={'region': 'RIVER'}, say=[{'intro': 'river', 'word': 4}])
    assert 'intro_place_on_painting' in {i.get('code') for i in validate(doc, timing())}
    doc['moments'][0]['show'] = {'picture': 'MAP'}
    assert 'intro_place_on_painting' not in {i.get('code') for i in validate(doc, timing())}


def test_arnolfini_names_follow_kind_rules():
    for name in ('settle', 'tabard', 'pattens', 'paternoster'):
        doc, spoken = valid(), timing()
        doc['cast'][0].update(name=name, kind='thing', strip=True, term=True)
        spoken['words'][1]['w'] = name
        doc['moments'][0].update(show={'region': 'RIVER'}, say=[{'intro': 'river', 'word': 1}])
        assert 'intro_thing_not_needed' in {i.get('code') for i in validate(doc, spoken)}
    for name in ('Giovanni di Nicolao Arnolfini', 'Costanza Trenta', 'Saint Margaret', 'Saint Martha', 'Jan van Eyck'):
        doc, spoken = valid(), timing()
        parts = name.split()
        spoken['words'] = [{'w': w, 's': i, 'e': i + .9} for i, w in enumerate(parts)]
        spoken['beats'][0]['w1'] = len(parts)
        doc['cast'][0].update(name=name, kind='person', strip=True)
        doc['moments'][0].update(w1=len(parts), say=[{'intro': 'river', 'word': 0}])
        assert not [i for i in validate(doc, spoken) if i['rule'] in ('V5', 'V6') and i.get('level') != 'review']


def test_point_requires_main_painting_region_even_if_pool_has_region():
    doc = valid()
    doc['moments'][0].update(about=None, show={'picture': 'B'}, say=[{'point': [{'region': 'DETAIL', 'word': 1}]}])
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': {'RIVER': {}}}, 'B': {'regions': {'DETAIL': {}}}}}
    assert any(i['rule'] == 'V8' and i.get('level') != 'review' for i in validate(doc, timing(), picks))


def test_pair_must_reference_pool_pictures_or_wants():
    doc = valid()
    doc['moments'][0].update(about=None, show={'pair': [{'picture': 'A'}, {'want': 'w1', 'else': {'region': 'RIVER'}}]})
    issues = validate(doc, timing(), {'assets': {'A': {}}})
    assert any(i['rule'] == 'V11' and i.get('level') != 'review' for i in issues)
    doc['wanted'] = [{'id': 'w1', 'subject': 'river', 'kind': 'object', 'search': 'river', 'alt': [], 'period': None, 'status': 'open', 'picture': None, 'tried': []}]
    assert not any(i['rule'] in ('shape', 'V11') and i.get('level') != 'review' for i in validate(doc, timing(), {'assets': {'A': {}}}))


def test_v12_rejects_asset_keys_and_camera_ids():
    for text in ('A123', 'DSC04385', 'image 872', 'museum.example'):
        doc = valid()
        doc['cast'][0]['sub'] = text
        assert any(i['rule'] == 'V12' and i.get('level') != 'review' for i in validate(doc, timing(), {'assets': {'A123': {}}})), text


def closing_example():
    doc = valid()
    first = doc["moments"][0]
    # The closing chapter covers two lines, each with a moment of its own.
    chapters = ("opening", "answer", "ending", "ending")
    doc["moments"] = [{**first, "id": f"m{i + 1}", "line": f"b{i + 1}", "w0": i * 4, "w1": (i + 1) * 4}
                      for i in range(len(chapters))]
    spoken = {
        "words": [{"w": "word", "s": i, "e": i + .8} for i in range(16)],
        "beats": [{"id": m["line"], "chapter": chapter, "w0": m["w0"], "w1": m["w1"]}
                  for m, chapter in zip(doc["moments"], chapters)],
        "chapters": [{"id": "opening"}, {"id": "answer"}, {"id": "ending", "role": "closing"}],
    }
    return doc, spoken


def test_whole_view_is_reviewed_except_at_the_start_and_in_the_closing_chapter():
    doc, spoken = closing_example()
    reviewed = [i["moment"] for i in validate(doc, spoken)
                if i["rule"] == "V9" and i.get("level") == "review" and "whole painting view" in i["message"]]
    assert reviewed == ["m2"]


def test_map_requires_fallback_and_accepts_pool_picture():
    doc = valid()
    doc['moments'][0].update(about=None, show={'map': {'places': ['Paris', 'Rome']}})
    assert any(i['rule'] == 'shape' for i in validate(doc, timing()))
    doc['moments'][0]['show'] = {'map': {'places': ['Paris', 'Rome'], 'picture': 'M'}, 'else': {'whole': True}}
    assert not any(i['rule'] in ('shape', 'V11') and i.get('level') != 'review' for i in validate(doc, timing(), {'assets': {'M': {}}}))
    doc['moments'][0]['show']['map']['picture'] = 'missing'
    assert any(i['rule'] == 'V11' and i.get('level') != 'review' for i in validate(doc, timing(), {'assets': {'M': {}}}))


def test_show_references_real_region_or_pool_picture():
    doc = valid()
    doc['moments'][0].update(about=None, show={'region': 'MISSING'})
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': {'RIVER': {}}}, 'B': {}}}
    assert any(i['rule'] == 'V3' and i.get('level') != 'review' for i in validate(doc, timing(), picks))
    doc['moments'][0]['show'] = {'picture': 'C'}
    assert any(i['rule'] == 'V3' and i.get('level') != 'review' for i in validate(doc, timing(), picks))


def test_found_want_must_name_a_picture_in_pool():
    doc = valid()
    doc['wanted'] = [{'id': 'w1', 'subject': 'river', 'kind': 'object', 'search': 'river', 'alt': [], 'period': None, 'status': 'found', 'picture': 'MISSING', 'tried': ['river']}]
    assert any(i['rule'] == 'V4' and i.get('level') != 'review' for i in validate(doc, timing(), {'assets': {'A': {}}}))


def test_cast_depictions_must_exist_in_painting_or_pool():
    doc = valid()
    doc['cast'][0]['shown_by'] = [{'region': 'MISSING'}, {'picture': 'MISSING'}]
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': {'RIVER': {}}}}}
    assert len([i for i in validate(doc, timing(), picks) if i['rule'] == 'V3' and i.get('level') != 'review']) >= 2


def test_map_subject_is_not_rejected_by_matching_place_spelling():
    doc = valid()
    doc['cast'][0].update(kind='place', name='Bruges', shown_by=[])
    doc['moments'][0]['show'] = {'map': {'places': ['Brugge, Belgium', 'Lucca, Italy']}, 'else': {'whole': True}}
    assert not any(i['rule'] == 'V3' and i.get('level') != 'review' for i in validate(doc, timing()))


def test_pair_want_accepts_a_region_fallback():
    doc = valid()
    doc['wanted'] = [{'id': 'w', 'subject': 'river', 'kind': 'object', 'search': 'river', 'alt': [], 'period': None, 'status': 'none', 'picture': None, 'tried': ['river']}]
    doc['moments'][0].update(about=None, show={'pair': [{'picture': 'B'}, {'want': 'w', 'else': {'region': 'RIVER'}}]})
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': {'RIVER': {}}}, 'B': {}}}
    assert not any(i['rule'] in ('shape', 'V11') and i.get('level') != 'review' for i in validate(doc, timing(), picks))
def test_point_inside_person_region_is_person_but_partial_overlap_is_not():
    doc = valid()
    doc['cast'][0].update(kind='person', shown_by=[{'region': 'BODY'}])
    doc['moments'][0]['say'] = [{'point': [{'region': 'DETAIL', 'word': 1}]}]
    regions = {'BODY': {'x': 50, 'y': 50, 'rx': 25, 'ry': 25},
               'DETAIL': {'x': 50, 'y': 50, 'rx': 15, 'ry': 15}}
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': regions}}}
    errors = [i for i in validate(doc, timing(), picks) if i['rule'] == 'V8' and i.get('level') != 'review']
    assert any('person region' in i['message'] for i in errors)
    regions['DETAIL']['x'] = 75
    errors = [i for i in validate(doc, timing(), picks) if i['rule'] == 'V8' and i.get('level') != 'review']
    assert not any('person region' in i['message'] for i in errors)


def test_first_moment_must_show_whole_painting():
    doc = valid()
    doc['moments'][0]['show'] = {'region': 'RIVER'}
    errors = [i for i in validate(doc, timing()) if i.get('code') == 'first_moment_not_whole']
    assert len(errors) == 1 and errors[0]['moment'] == 'm1'
    doc['moments'][0]['show'] = {'whole': True}
    assert not [i for i in validate(doc, timing()) if i.get('code') == 'first_moment_not_whole']


@pytest.mark.parametrize("arrival", ["hold", "push", "pull"])
def test_closing_can_hold_a_subject_region(arrival):
    doc, spoken = closing_example()
    for moment in doc["moments"][-2:]:
        moment.update(show={"region": "RIVER"}, move="hold", **{"from": "previous"})
    doc["moments"][-2]["move"] = arrival
    picks = {"main_asset": "A", "assets": {"A": {"width": 1200, "height": 1200,
             "regions": {"RIVER": {"x": 600, "y": 600, "rx": 300, "ry": 300}}}}}
    assert not [i for i in validate(doc, spoken, picks) if i.get("level") != "review"]


@pytest.mark.parametrize(("index", "change"), [
    (-2, {"move": "travel"}),
    (-2, {"move": "pull", "from": "RIVER"}),
    (-1, {"move": "pull"}),
    (-1, {"show": {"region": "RIVER"}}),
])
def test_closing_rejects_each_change_of_view_or_later_move(index, change):
    doc, spoken = closing_example()
    doc["moments"][index].update(change)
    errors = [i for i in validate(doc, spoken) if i.get("code") == "closing_view_changes"]
    assert [(i["moment"], i["rule"], i.get("level", "error")) for i in errors] == [
        (doc["moments"][index]["id"], "V9", "error")]
    assert errors[0]["fix"] == ("Give the whole closing chapter one view: the subject of the video as a whole. "
                                "Mark the things its sentences name on that view.")


def test_closing_uses_role_and_falls_back_to_last_lines_chapter():
    doc, spoken = closing_example()
    spoken["chapters"][1]["role"] = "closing"
    del spoken["chapters"][2]["role"]
    doc["moments"][-1]["move"] = "push"
    assert not [i for i in validate(doc, spoken) if i.get("code") == "closing_view_changes"]
    del spoken["chapters"][1]["role"]
    assert [i["moment"] for i in validate(doc, spoken) if i.get("code") == "closing_view_changes"] == ["m4"]


@pytest.mark.parametrize(("show", "region", "is_detail"), [
    ({"whole": True}, {}, False),
    ({"region": "RIVER"}, {"x": 40, "y": 40, "rx": 10, "ry": 25}, False),  # exactly 10%
    ({"region": "RIVER"}, {"x": 40, "y": 40, "rx": 10, "ry": 20}, True),
    ({"region": "RIVER"}, {"box": [0.1, 0.1, 0.3, 0.5]}, True),
    ({"region": "RIVER"}, {"x": 40, "y": 40}, True),
    ({"picture": "B"}, {}, True),
    ({"map": {"places": ["Bruges", "Lucca"]}, "else": {"whole": True}}, {}, True),
    ({"pair": [{"picture": "B"}, {"picture": "C"}]}, {}, True),
])
def test_closing_detail_uses_main_painting_box_area(show, region, is_detail):
    doc, spoken = closing_example()
    for moment in doc["moments"][-2:]:
        moment["show"] = show
    picks = {"main_asset": "A", "assets": {"A": {"width": 100, "height": 100, "regions": {"RIVER": region}},
                                          "B": {"caption": "A portrait"}, "C": {"caption": "A city"}}}
    errors = [i for i in validate(doc, spoken, picks) if i.get("code") == "closing_view_detail"]
    assert [(i["moment"], i["rule"], i.get("level", "error")) for i in errors] == (
        [("m3", "V9", "error")] if is_detail else [])


def test_person_can_be_introduced_over_whole_painting():
    doc = valid()
    doc['cast'][0].update(kind='person', name='river', strip=True)
    doc['moments'][0].update(show={'whole': True}, about='river', say=[{'intro': 'river', 'word': 1}])
    assert not [i for i in validate(doc, timing()) if i.get('rule') in ('V3', 'V5')]


def test_borrowed_pool_picture_requires_plan_caption():
    doc = valid()
    doc['moments'][0]['show'] = {'picture': 'pic'}
    picks = {'main_asset': 'main', 'assets': {'main': {}, 'pic': {'title': 'A woven tapestry'}}}
    assert any(i.get('code') == 'picture_no_caption' for i in validate(doc, timing(), picks))
    doc['captions'] = {'pic': 'A woven tapestry'}
    assert not any(i.get('code') == 'picture_no_caption' for i in validate(doc, timing(), picks))
    picks['assets']['pic']['title'] = 'gallerix.org'
    assert any(i.get('code') == 'picture_unnameable' for i in validate(doc, timing(), picks))


def test_borrowed_intro_does_not_replace_caption_evidence():
    doc = valid()
    doc['moments'][0].update(show={'picture': 'pic'}, say=[{'intro': 'river', 'word': 1}])
    doc['cast'][0].update(kind='person', strip=True, shown_by=[{'picture': 'pic'}])
    picks = {'main_asset': 'main', 'assets': {'main': {}, 'pic': {'title': 'A woven tapestry'}}}
    assert {'picture_no_caption', 'intro_on_borrowed_picture', 'strip_without_painting_view'} <= {i.get('code') for i in validate(doc, timing(), picks)}
    doc['moments'][0]['say'] = []
    for value in ('gallerix.org', 'image.jpg', 'pic'):
        doc['captions'] = {'pic': value}
        errors = [i for i in validate(doc, timing(), picks) if i.get('code') == 'picture_no_caption']
        assert errors and 'source page' in errors[0]['message']


def test_cold_open_rejects_seven_views_and_accepts_five():
    # Arnolfini opening: two sentences are divided across the seven views.
    sizes = [12, 13, 9, 21, 19, 17, 19]
    ends = {11, 33, 54, 73, 90, 109}
    times = [0, 7.5, 11.4, 14.7, 20.5, 29.5, 32.9, 40.7]
    words = []
    offset = 0
    for n, start, end in zip(sizes, times, times[1:]):
        for i in range(n):
            index = offset + i
            words.append({'w': 'word.' if index in ends else 'word',
                          's': start + (end-start)*i/n, 'e': start + (end-start)*(i+1)/n})
        offset += n
    timing = {'words': words, 'duration': times[-1],
              'chapters': [{'id': 'c1', 'role': 'cold_open'}],
              'beats': [{'id': 'b1', 'chapter': 'c1', 'w0': 0, 'w1': 55},
                        {'id': 'b2', 'chapter': 'c1', 'w0': 55, 'w1': 110}]}
    base = valid()['moments'][0]
    spans = [(0, 12), (12, 25), (25, 34), (34, 55), (55, 74), (74, 91), (91, 110)]
    def make(spans, alternate=False):
        doc = valid()
        doc['moments'] = [{**base, 'id': f'm{i}', 'line': 'b1' if a < 55 else 'b2', 'w0': a, 'w1': b,
                           'show': {'whole': True} if i == 0 or (alternate and i % 2 == 0) else {'region': 'RIVER'}}
                          for i, (a, b) in enumerate(spans)]
        return doc
    errors = [i for i in validate(make(spans, alternate=True), timing) if i.get('level') != 'review']
    assert {'opening_cut_in_sentence', 'opening_view_short'} <= {i.get('code') for i in errors}
    # The same seven moments on one view are one shot: the cuts are still wrong, the view is not short.
    codes = {i.get('code') for i in validate(make(spans), timing)}
    assert 'opening_cut_in_sentence' in codes and 'opening_view_short' not in codes
    good = make([(0, 12), (12, 34), (34, 55), (55, 91), (91, 110)])
    good['moments'][3]['say'] = [{'read': {'region': 'RIVER', 'text': 'word'}}]
    assert not [i for i in validate(good, timing) if i.get('code') in ('opening_cut_in_sentence', 'opening_view_short')]
    timing['chapters'][0]['role'] = 'chapter'
    assert not [i for i in validate(make(spans), timing) if i.get('code') in ('opening_cut_in_sentence', 'opening_view_short')]


def test_cold_open_short_line_that_keeps_the_view_is_not_short():
    # Arnolfini 12-03: the last line of the cold open is one sentence of 4.35 s ("So is this a wedding portrait, or a
    # memorial ...?"); a moment cannot leave its line, so it keeps the view of the sentence before and joins its shot.
    words = [{'w': 'word.' if i in (14, 29) else 'word', 's': i * 0.6, 'e': i * 0.6 + 0.5} for i in range(15)]
    words += [{'w': 'word?' if i == 14 else 'word', 's': 9.0 + i * 0.29, 'e': 9.0 + i * 0.29 + 0.25} for i in range(15)]
    timing = {'words': words, 'duration': 13.35,
              'chapters': [{'id': 'c1', 'role': 'cold_open'}],
              'beats': [{'id': 'b1', 'chapter': 'c1', 'w0': 0, 'w1': 15},
                        {'id': 'b2', 'chapter': 'c1', 'w0': 15, 'w1': 30}]}
    base = valid()['moments'][0]
    def make(second_show):
        doc = valid()
        doc['moments'] = [{**base, 'id': 'm1', 'line': 'b1', 'w0': 0, 'w1': 15, 'show': {'whole': True}},
                          {**base, 'id': 'm2', 'line': 'b2', 'w0': 15, 'w1': 30, 'show': second_show}]
        return doc
    short = lambda doc: [i for i in validate(doc, timing) if i.get('code') == 'opening_view_short']
    assert not short(make({'whole': True}))
    errors = short(make({'region': 'RIVER'}))
    assert [e['args']['moment'] for e in errors] == ['m2']


def test_cold_open_refuses_detail_crops_and_allows_figures_or_whole(tmp_path):
    base = valid()['moments'][0]
    doc = valid()
    doc['cast'] = []
    doc['moments'] = [{**base, 'id': f'm{i}', 'line': f'b{i}', 'w0': i * 5, 'w1': (i + 1) * 5} for i in range(3)]
    timing = {'words': [{'w': 'word.' if i % 5 == 4 else 'word', 's': i, 'e': i + 1} for i in range(15)],
              'chapters': [{'id': 'c1', 'role': 'cold_open'}, {'id': 'c2', 'role': 'closing'}],
              'beats': [{'id': f'b{i}', 'chapter': 'c1', 'w0': i * 5, 'w1': (i + 1) * 5} for i in range(3)]}
    timing['beats'][-1]['chapter'] = 'c2'
    doc['moments'][-1]['show'] = {'region': 'COUPLE_DRESS'}
    # The saved Arnolfini boxes, using the project's region names.
    bounds = {'MAN_FIGURE': (1238, 2662, 992, 2108), 'WOMAN_FIGURE': (2926, 3025, 912, 2111),
              'COUPLE_DRESS': (1978, 2004, 1640, 1444), 'TABARD': (1108, 2714, 844, 1414),
              'BED': (3304, 2209, 536, 2209), 'LOWER_GOWN': (2939, 3849, 896, 1314),
              'FLOOR_SHOES': (1082, 4206, 1082, 969), 'PATTENS': (298, 4836, 294, 328),
              'GOWN_FOLDS': (2936, 4590, 884, 560), 'BEADS': (1594, 1528, 36, 218)}
    asset = {'width': 3840, 'height': 5253,
             'regions': {name: dict(zip(('x', 'y', 'rx', 'ry'), box)) for name, box in bounds.items()}}
    picks = {'main_asset': 'A', 'assets': {'A': asset}}
    middle = doc['moments'][1]
    for name in ('MAN_FIGURE', 'WOMAN_FIGURE', 'COUPLE_DRESS'):
        middle['show'] = {'region': name}
        assert not [i for i in validate(doc, timing, picks) if i.get('level') != 'review']
    for name in ('TABARD', 'BED', 'LOWER_GOWN', 'FLOOR_SHOES', 'GOWN_FOLDS', 'PATTENS', 'BEADS'):
        middle['show'] = {'region': name}
        errors = [i for i in validate(doc, timing, picks) if i.get('level') != 'review']
        assert [(i.get('code'), i['rule'], i['moment']) for i in errors] == [('opening_close_view', 'V9', 'm1')]
        assert errors[0]['fix'] == ('In the opening use only the whole painting, the group of people, one whole figure or one whole part of the work, '
                                    'in a region covering at least 25% of the painting or running at least 90% of its height or width; '
                                    'mark a small thing with `point` inside that wider view. '
                                    'Only the sentence that tells the turn may travel closer, to a thing too small to make out in the wide view.')
    timing['words'][5]['w'] = 'beads'
    middle.update(show={'whole': True}, say=[{'point': [{'region': 'BEADS', 'word': 5}]}])
    assert not [i for i in validate(doc, timing, picks) if i.get('level') != 'review']

    # The planner's repair check also sees a crop declared in out/regions.json, before picks store it.
    middle.update(show={'region': 'NEW_DETAIL'}, say=[])
    (tmp_path / 'inputs').mkdir()
    (tmp_path / 'out').mkdir()
    for path, obj in (('inputs/timing.json', timing), ('inputs/picks.json', picks), ('out/visual.json', doc),
                      ('out/regions.json', {'NEW_DETAIL': {'box': [0.1, 0.1, 0.2, 0.2], 'what': 'A shoe'}})):
        (tmp_path / path).write_text(json.dumps(obj), encoding='utf-8')
    report = run_check(tmp_path)
    assert not report['ok'] and any(i.get('code') == 'opening_close_view' for i in report['issues'])
    # Leave room for the odd-height image's pixel rounding above the quarter-area floor.
    (tmp_path / 'out/regions.json').write_text(
        json.dumps({'NEW_DETAIL': {'box': [0.25, 0.25, 0.76, 0.76], 'what': 'A whole figure'}}), encoding='utf-8')
    assert run_check(tmp_path)['ok']


def test_overlapping_neighbour_views_count_as_one_region_visit():
    doc = sample()
    doc['moments'] = [{**doc['moments'][0], 'id': f'm{i}', 'w0': i, 'w1': i+1,
                       'about': None, 'show': {'region': 'A' if i % 2 == 0 else 'B'}, 'move': 'push' if i % 3 else 'hold'}
                      for i in range(10)]
    tm = {'words': [{'w': 'word', 's': i, 'e': i+.8} for i in range(10)],
          'beats': [{'id': 'b1', 'w0': 0, 'w1': 10}]}
    picks = {'main_asset': 'main', 'assets': {'main': {'width': 3840, 'height': 5253,
             'regions': {'A': {'x': 1500, 'y': 2200, 'rx': 1300, 'ry': 1900},
                         'B': {'x': 2500, 'y': 1900, 'rx': 1200, 'ry': 1600}}}}}
    assert not [issue for issue in validate(doc, tm, picks) if issue['rule'] == 'V10']


def test_region_visits_are_counted_like_the_composer_joins_them_within_chapters():
    """The validation keeps a view exactly where the composer does: never across a chapter card (review item 10)."""
    from bti.compose import compose
    words, beats, t, lead = [], [], 0.0, None
    for b in range(4):
        if b == 2:
            lead = {'kind': 'card', 'start': round(t, 3), 'end': round(t + 3.0, 3)}
            t += 3.0
        w0 = len(words)
        for k in range(12):
            words.append({'w': 'word.' if k == 11 else 'word', 's': round(t, 3), 'e': round(t + .4, 3)})
            t += .5
        beats.append({'id': f'b{b}', 'chapter': 'c1' if b < 2 else 'c2', 'w0': w0, 'w1': len(words)})
    tm = {'duration': t, 'words': words, 'beats': beats,
          'chapters': [{'id': 'c1', 'name': 'One'}, {'id': 'c2', 'name': 'Two', 'lead': lead}]}
    picks = {'main_asset': 'A', 'assets': {'A': {'kind': 'image', 'file': 'a.png', 'width': 3840, 'height': 5253,
             'regions': {'ROOM': {'x': 1920, 'y': 2200, 'rx': 1800, 'ry': 1900},
                         'ROOM_LEFT': {'x': 1700, 'y': 2100, 'rx': 1600, 'ry': 1800}}}}}
    doc = sample()
    doc['cast'] = []
    doc['moments'] = [{'id': f'm{i}', 'line': f'b{i}', 'w0': i * 12, 'w1': i * 12 + 12, 'about': None, 'show': show,
                       'move': 'hold', 'from': 'previous', 'say': [], 'why': 'x'}
                      for i, show in enumerate([{'whole': True}, {'region': 'ROOM'}, {'region': 'ROOM'}, {'region': 'ROOM_LEFT'}])]
    sb, notes = compose(doc, tm, picks, {'id': 'gae'})
    room_shots = [s for s in sb['shots'] if (s.get('slots') or {}).get('image', {}).get('region') == 'ROOM']
    assert len(room_shots) == 2                                  # one view in each chapter; the last moment kept it
    assert any(n['moment'] == 'm3' and 'kept the view' in n['what'] for n in notes)
    strict = {'id': 'gae', 'quality': {'region_repeat_max': 1}}
    repeats = [i for i in validate(doc, tm, picks, style=strict) if i['rule'] == 'V10']
    assert {i['moment'] for i in repeats} == {'m1', 'm2'}       # ROOM twice (across the card); ROOM_LEFT kept the view
    doc['cast'] = [{'id': 'hall', 'kind': 'work', 'name': 'Hall', 'also': [], 'sub': '', 'strip': False, 'shown_by': []}]
    want = {'id': 'hall_view', 'subject': 'hall', 'kind': 'work', 'search': 'Hall', 'alt': [],
            'period': None, 'status': 'open', 'picture': None, 'tried': []}
    doc['wanted'] = [want]
    doc['moments'][1]['show'] = {'want': 'hall_view', 'else': {'region': 'ROOM'}}
    assert not [i for i in validate(doc, tm, picks, style=strict, block_repeats=True) if i.get('code') == 'region_repeat']
    want['status'] = 'none'
    repeats = [i for i in validate(doc, tm, picks, style=strict, block_repeats=True) if i.get('code') == 'region_repeat']
    assert {i['moment'] for i in repeats} == {'m1', 'm2'}
    assert all('level' not in i for i in repeats)


def test_v8_treats_region_names_with_same_box_identically_and_protects_cast_head():
    doc = valid()
    doc['cast'][0].update(kind='person', shown_by=[{'region': 'WOMAN_HEAD'}])
    regions = {
        'WOMAN_HEAD': {'x': 50, 'y': 20, 'rx': 10, 'ry': 10},
        'HAT_PIN': {'x': 50, 'y': 20, 'rx': 4, 'ry': 4},
        'FACE_DETAIL': {'x': 50, 'y': 20, 'rx': 5, 'ry': 5},
        'woman_hand': {'x': 50, 'y': 70, 'rx': 5, 'ry': 5},
        'FINGERS_REST': {'x': 50, 'y': 70, 'rx': 5, 'ry': 5},
    }
    picks = {'main_asset': 'A', 'assets': {'A': {'regions': regions}}}
    for region_name in ('woman_hand', 'FINGERS_REST', 'HAT_PIN'):
        doc['moments'][0]['say'] = [{'point': [{'region': region_name, 'word': 1}]}]
        errors = [i for i in validate(doc, timing(), picks) if i['rule'] == 'V8' and i.get('level') != 'review']
        assert not any('person region' in i['message'] for i in errors)
    doc['moments'][0]['say'] = [{'point': [{'region': 'FACE_DETAIL', 'word': 1}]}]
    errors = [i for i in validate(doc, timing(), picks) if i['rule'] == 'V8' and i.get('level') != 'review']
    assert any('person region' in i['message'] for i in errors)


def test_name_subtitle_years_use_outline_source_paragraphs():
    doc = valid()
    member = doc['cast'][0]
    member.update(id='jan_van_eyck', kind='person', name='Jan van Eyck',
                  sub='About 1390 to 1441, court painter in Bruges', shown_by=[])
    evidence = '[HA-01] Jan van Eyck (c. 1390–1441) was court painter.'
    assert not [i for i in validate(doc, timing(), sources=evidence) if i.get('subject') == member['id'] and i['rule'] in ('V7', 'V12')]
    issues = validate(doc, timing(), sources=evidence.replace('1441', '14410'))
    issue = next(i for i in issues if i.get('subject') == member['id'] and '1441' in i['message'])
    assert issue.get('level') != 'review'
    assert issue['fix'] == 'take the years from inputs/sources.md or the fact table, or leave the second line empty'
    member['sub'] += ' then'
    assert any('8 words' in i['message'] for i in validate(doc, timing(), sources=evidence))


def test_visual_checks_match_possessive_and_curly_apostrophe_names():
    doc = valid()
    doc['cast'][0].update(kind='thing', name='Belshazzar’s goblet', strip=True, shown_by=[{'region': 'RIVER'}])
    doc['moments'][0].update(show={'region': 'RIVER'}, w0=0, w1=4, say=[{'intro': 'river', 'word': 0}])
    spoken = {
        'chapters': [{'id': 'c1'}, {'id': 'c2'}],
        'beats': [
            {'id': 'b1', 'chapter': 'c1', 'w0': 0, 'w1': 4},
            {'id': 'b2', 'chapter': 'c2', 'w0': 4, 'w1': 8},
        ],
        'words': [
            {'w': "Belshazzar's", 's': 0.0, 'e': 0.8},
            {'w': 'goblet', 's': 0.8, 'e': 1.6},
            {'w': 'tips', 's': 1.6, 'e': 2.4},
            {'w': 'over.', 's': 2.4, 'e': 3.5},
            {'w': 'Later', 's': 3.6, 'e': 4.2},
            {'w': "Belshazzar's", 's': 4.2, 'e': 5.0},
            {'w': 'goblet', 's': 5.0, 'e': 5.8},
            {'w': 'falls.', 's': 5.8, 'e': 6.8},
        ],
    }
    doc['moments'].append({
        'id': 'm2', 'line': 'b2', 'w0': 4, 'w1': 8,
        'show': {'region': 'RIVER'}, 'about': 'river', 'move': 'hold', 'say': [], 'why': 'follows goblet',
    })
    assert not [i for i in validate(doc, spoken) if i['rule'] in ('V5', 'V6') and i.get('level') != 'review']


def test_bridge_and_outro_hold_the_view_without_new_marks():
    doc = valid()
    first = doc["moments"][0]
    doc["moments"] = [
        {**first, "id": f"m{i}", "line": beat, "w0": i * 3, "w1": (i + 1) * 3}
        for i, beat in enumerate(["opening", "bridge", "close", "outro"])
    ]
    speech = "What happened here? Follow the river. That is home. Tell me below.".split()
    time = {
        "words": [{"w": w, "s": i * 2, "e": (i + 1) * 2} for i, w in enumerate(speech)],
        "beats": [{**{k: m[k] for k in ("w0", "w1")}, "id": m["line"],
                   "chapter": "cold_open" if i < 2 else ("closing" if i == 2 else "outro")}
                  for i, m in enumerate(doc["moments"])],
        "chapters": [{"id": role, "role": role} for role in ("cold_open", "closing", "outro")],
        "duration": 32,
    }
    ending_checks = {"bridge_view_changes", "closing_view_changes", "closing_view_outro_marks"}

    def found():
        return {i.get("code") for i in validate(doc, time)} & ending_checks

    assert not found()
    doc["moments"][1].update(show={"region": "RIVER"}, move="pull")
    doc["moments"][-1].update(show={"region": "RIVER"}, say=[{"point": [{"word": 9, "region": "RIVER"}]}])
    assert found() == ending_checks


def _triptych_opening():
    """A three-panel painting: whole, one wing, a travel to a small thing, whole again; then a closing line."""
    base = valid()['moments'][0]
    doc = valid()
    doc['cast'] = []
    shows = [{'whole': True}, {'region': 'LEFT_WING'}, {'region': 'MONSTER'}, {'whole': True}, {'whole': True}]
    shows[-1] = {'region': 'HELL_LOWER'}
    moves = ['hold', 'push', 'travel', 'pull', 'hold']
    doc['moments'] = [{**base, 'id': f'm{i}', 'line': f'b{i}', 'w0': i * 5, 'w1': (i + 1) * 5, 'show': shows[i], 'move': moves[i]}
                      for i in range(5)]
    timing = {'words': [{'w': 'word.' if i % 5 == 4 else 'word', 's': i, 'e': i + 1} for i in range(25)],
              'chapters': [{'id': 'c1', 'role': 'cold_open'}, {'id': 'c2', 'role': 'closing'}],
              'beats': [{'id': f'b{i}', 'chapter': 'c1' if i < 4 else 'c2', 'w0': i * 5, 'w1': (i + 1) * 5} for i in range(5)]}
    # 6000 x 3300: each wing is a fifth of the width and runs the full height (a fifth of the area).
    boxes = {'LEFT_WING': (600, 1650, 600, 1650), 'MONSTER': (900, 2400, 150, 150),
             'HELL_LOWER': (5400, 2475, 600, 825)}
    asset = {'width': 6000, 'height': 3300, 'regions': {k: dict(zip(('x', 'y', 'rx', 'ry'), b)) for k, b in boxes.items()}}
    return doc, timing, {'main_asset': 'A', 'assets': {'A': asset}}


def _errors(doc, timing, picks):
    return [(i.get('code'), i['moment']) for i in validate(doc, timing, picks) if i.get('level') != 'review']


def test_opening_allows_a_whole_panel_and_a_travel_to_the_turn():
    doc, timing, picks = _triptych_opening()
    # Without a known turn, the one-panel view passes (full height) and the small thing is refused.
    assert _errors(doc, timing, picks) == [('opening_close_view', 'm2')]
    timing['beats'][2]['turn'] = True
    assert _errors(doc, timing, picks) == []
    # A small part that is neither a whole part of the work nor the turn still fails V9.
    doc['moments'][1]['show'] = {'region': 'HELL_LOWER'}
    assert _errors(doc, timing, picks) == [('opening_close_view', 'm1')]
    # The turn line outside the opening grants nothing.
    timing['beats'][2]['chapter'] = 'c3'
    from bti.visual.helpers import turn_lines
    assert turn_lines(timing) == set()


def test_opening_region_fits_by_area_or_span():
    from bti.visual.helpers import opening_region_fits
    assert opening_region_fits((0, 0, 0.5, 0.5))          # a quarter of the area
    assert opening_region_fits((0, 0, 0.2, 1.0))          # a narrow panel, full height
    assert opening_region_fits((0, 0.4, 0.95, 0.6))       # a band across the width
    assert not opening_region_fits((0, 0, 0.2, 0.85))
    assert not opening_region_fits((0.1, 0.1, 0.3, 0.3))


def test_turn_beats_follow_the_cold_open_purpose():
    from types import SimpleNamespace as NS
    from bti.visual.helpers import outline_turn_fact, turn_beats
    def outline(purpose, facts=('f01', 'f02')):
        return NS(chapters=[NS(role='cold_open', purpose=purpose, facts=list(facts)), NS(role='ground', purpose='f09', facts=['f09'])])
    narration = NS(chapters=[NS(role='cold_open', beats=[NS(id='b1', facts=['f01']), NS(id='b2', facts=['f02', 'f01'])]),
                             NS(role='ground', beats=[NS(id='b3', facts=['f02'])])])
    assert outline_turn_fact(outline('The scene f01, then the turn is f02, then the question.')) == 'f02'
    assert outline_turn_fact(outline('Opens on the scene; turn: F02.')) == 'f02'
    assert outline_turn_fact(outline('Only f02 is named.')) == 'f02'
    assert outline_turn_fact(outline('f01 and f02, no word for which.')) is None
    assert turn_beats(narration, outline('the turn f02')) == {'b2'}
    assert turn_beats(narration, outline('no fact named')) == set()
    assert turn_beats(None, outline('the turn f02')) == set()


def test_explainer_kinds_reads_dates_relations_and_compared_numbers():
    from bti.visual.validate import explainer_kinds
    assert explainer_kinds({'show': {'dates': {}}, 'say': []}) == ['time axis']
    assert explainer_kinds({'show': {'relations': {}}, 'say': []}) == ['family tree']
    assert explainer_kinds({'show': {'whole': True}, 'say': [{'number': {'text': '3', 'of': 'x'}}]}) == []
    assert explainer_kinds({'show': {'whole': True}, 'say': [{'number': {'rows': [{}, {}]}}]}) == ['comparison of numbers']


def test_number_rows_each_need_a_word_inside_the_moment():
    from bti.visual.helpers import number_rows
    assert number_rows({"text": "6", "of": "painted"}) == [{"text": "6", "of": "painted"}]
    doc = valid()
    doc["moments"][0]["say"] = [{"number": {"rows": [{"text": "6", "of": "rivers", "word": 1},
                                                       {"text": "2", "of": "towns", "word": 3}]}}]
    rows_issue = lambda d: [i for i in validate(d, timing()) if "number row" in i["message"]]
    assert not [i for i in validate(doc, timing()) if i["rule"] == "shape"]
    assert not rows_issue(doc)
    doc["moments"][0]["say"][0]["number"]["rows"][1]["word"] = 9
    assert rows_issue(doc)
    doc["moments"][0]["say"][0]["number"]["rows"] = [{"text": "6", "of": "rivers", "word": 3},
                                                      {"text": "2", "of": "towns", "word": 1}]
    assert rows_issue(doc)
    doc["moments"][0]["say"][0]["number"]["rows"] = [{"text": "6", "of": "rivers"}]
    assert [i for i in validate(doc, timing()) if i["rule"] == "shape"]


def _with_explainer(words, show, *, start=40.0, cast=None):
    """A three-line script: the whole painting, then `show` on `words` from second `start`, then the whole painting to close."""
    before, after = ["The", "story", "starts."], ["The", "story", "ends", "here."]
    times = [i * .8 for i in range(3)] + [start + i * .8 for i in range(len(words))] + [start + len(words) * .8 + i * .8 for i in range(4)]
    allw = before + words + after
    tm = {"words": [{"w": w, "s": t, "e": t + .8} for w, t in zip(allw, times)],
          "beats": [{"id": "b0", "w0": 0, "w1": 3}, {"id": "b1", "w0": 3, "w1": 3 + len(words)},
                    {"id": "b2", "w0": 3 + len(words), "w1": len(allw)}]}
    base = {"about": None, "move": "hold", "from": "whole", "say": [], "why": "Tranh."}
    doc = {"schema": "bti.visual/1", "made_from": {"narration": "abc", "timing": "def"}, "cast": cast or [], "wanted": [],
           "moments": [dict(base, id="m1", line="b0", w0=0, w1=3, show={"whole": True}),
                       dict(base, id="m2", line="b1", w0=3, w1=3 + len(words), show=show),
                       dict(base, id="m3", line="b2", w0=3 + len(words), w1=len(allw), show={"whole": True})]}
    return doc, tm


_DATE_WORDS = ["In", "1415", "he", "was", "born,", "in", "1444", "he", "moved,", "in", "1462", "he", "joined."]


def _dates_show():
    return {"dates": {"items": [{"date": 1415, "label": "born", "word": 4}, {"date": 1444, "label": "moved", "word": 9},
                                {"date": 1462, "label": "joined", "word": 13}]}, "else": {"whole": True}}


def test_dates_show_is_checked_like_a_map():
    doc, tm = _with_explainer(_DATE_WORDS, _dates_show())
    m = doc["moments"][1]
    errors = lambda d: [i for i in validate(d, tm) if i.get("level") != "review"]
    assert not errors(doc), errors(doc)
    m["show"]["dates"]["items"][2]["word"] = 30
    assert any("date's word" in i["message"] for i in errors(doc))
    m["show"]["dates"]["items"][2].update(word=13, date=1520)
    assert any("1520" in i["message"] for i in validate(doc, tm) if i.get("level") == "review")
    m["show"]["dates"]["items"][2]["date"] = 1462
    m["say"] = [{"point": [{"region": "RIVER", "word": 5}]}]
    assert any(i.get("code") == "explainer_marks" for i in errors(doc))


def test_relations_show_ties_named_people_and_depicts_them():
    cast = [{"id": "ada", "kind": "person", "name": "Ada", "also": [], "strip": False, "sub": "", "shown_by": []}]
    people = [{"id": "a", "name": "Ada", "word": 3}, {"id": "b", "name": "Bo", "word": 5}, {"id": "c", "name": "Cy", "word": 9}]
    ties = [{"from": "a", "to": "b", "kind": "marriage", "word": 4}, {"from": "a", "to": "c", "kind": "descent", "word": 8}]
    doc, tm = _with_explainer(["Ada", "married", "Bo", "and", "their", "son", "Cy", "painted."],
                              {"relations": {"people": people, "ties": ties}, "else": {"whole": True}}, cast=cast)
    doc["moments"][1]["about"] = "ada"
    errors = lambda d: [i for i in validate(d, tm) if i.get("level") != "review"]
    assert not errors(doc), errors(doc)
    ties[1]["to"] = "z"
    assert any("tie joins" in i["message"] for i in errors(doc))


def test_explainers_are_refused_in_the_first_half_minute():
    doc, tm = _with_explainer(_DATE_WORDS, _dates_show(), start=5.0)
    assert any(i.get("code") == "explainer_misplaced" for i in validate(doc, tm))


def test_visual_picture_caption_validates_both_lines():
    doc = valid()
    doc['moments'][0]['show'] = {'picture': 'pic'}
    picks = {'main_asset': 'main', 'assets': {'main': {}, 'pic': {'title': 'A woven tapestry'}}}
    for by, allowed in (('France, 13th century', True), ('', True), ('A woven tapestry', False),
                        ('hình mượn', False), ('picture.jpg', False)):
        doc['captions'] = {'pic': {'title': 'A woven tapestry', 'by': by}}
        assert any(i.get('code') == 'picture_no_caption' for i in validate(doc, timing(), picks)) != allowed


def test_borrowed_picture_returns_counts_views_instead_of_moments_and_rejects_duplicate_wants():
    doc = valid()
    template = doc["moments"][0]
    wanted = {"id": "w1", "subject": "river", "kind": "work", "search": "River study",
              "alt": [], "period": None, "status": "found", "picture": "study", "tried": []}
    doc["wanted"] = [wanted, {**wanted, "id": "w2", "picture": "study_alias"}]
    borrowed = {"want": "w1", "else": {"whole": True}}
    alias = {"want": "w2", "else": {"whole": True}}
    shows = [borrowed, {"picture": "study"}, {"whole": True},
             {"pair": [{"picture": "sketch"}, borrowed]}, alias, borrowed]
    doc["moments"] = [{**template, "id": f"m{i}", "w0": i, "w1": i + 1, "show": show} for i, show in enumerate(shows)]
    tm = {"words": [{"w": "river", "s": i * 3, "e": (i + 1) * 3} for i in range(len(shows))],
          "beats": [{"id": "b1", "w0": 0, "w1": len(shows)}]}
    picks = {"main_asset": "main", "assets": {"main": {"regions": {"RIVER": {}}}, "sketch": {}, "study": {"file": "study.jpg"},
                                             "study_alias": {"file": "study.jpg"}}}
    issues = validate(doc, tm, picks)
    duplicate, = [i for i in issues if i.get("code") == "wanted_same_source_picture"]
    assert duplicate["args"] == {"want": "w2", "previous": "w1"}
    finding, = [i for i in issues if i.get("code") == "borrowed_picture_returns"]
    assert finding["level"] == "review" and finding["hint"]
    assert finding["args"] == {"picture": "study", "count": 3, "moments": ["m0", "m3", "m5"]}


def test_validation_rules_registry_and_dependency_injection():
    from bti.visual.validate import VALIDATION_RULES, ValidationContext, check_heads_v9

    assert VALIDATION_RULES
    assert all(callable(rule) for rule in VALIDATION_RULES)

    # A doc with multiple issues (V1, V2, V3) but missing heads when require_heads=True:
    # passing rules=(check_heads_v9,) must emit ONLY the heads issue.
    doc = sample()
    doc["moments"][0].update(w1=1, show={"region": "SKY"})
    tm = {"words": [{"w": "A", "s": 0, "e": .2}, {"w": "river.", "s": .2, "e": 2}], "beats": [{"id": "b1", "w0": 0, "w1": 2}]}
    only_heads = validate(doc, tm, require_heads=True, rules=(check_heads_v9,))
    assert [i.get("code") for i in only_heads] == ["heads_required"]

    # Injecting a single custom fake rule executes only that rule.
    seen = []

    def fake_rule(ctx: ValidationContext) -> None:
        seen.append(ctx.doc["schema"])
        ctx.issue("CUSTOM", None, "fake finding", code="fake_code")

    custom = validate(valid(), timing(), rules=(fake_rule,))
    assert seen == ["bti.visual/1"]
    assert custom == [{"rule": "CUSTOM", "moment": None, "message": "fake finding", "code": "fake_code"}]
