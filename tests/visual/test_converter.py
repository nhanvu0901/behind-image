from bti.visual.from_project import convert


def test_convert_preserves_shots_cast_and_picture_pool():
    timing = {"duration": 4, "words": [{"w": w, "s": i, "e": i + .8} for i, w in enumerate(["The", "river", "is", "blue."])],
              "beats": [{"id": "b1", "w0": 0, "w1": 4}]}
    picks = {"main_asset": "A", "assets": {"A": {}, "B": {}},
             "subjects": [{"id": "river", "kind": "thing", "name": "river", "strip": False, "where": [{"region": "RIVER"}, {"asset": "B"}]}],
             "beats": {"b1": {"about": [{"id": "river", "words": "river"}]}}}
    storyboard = {"shots": [{"id": "s0000", "start": {"t": 0}, "technique": "CAM-01"},
                            {"id": "s1", "start": {"w": 0}, "technique": "CAM-01", "slots": {"image": {"asset": "A", "region": "RIVER"}}, "overlays": []},
                            {"id": "s2", "start": {"w": 2}, "technique": "CAM-01", "slots": {"image": {"asset": "B"}}, "overlays": []}]}
    doc, augmented = convert(storyboard, timing, picks, "narhash", "timhash")
    assert [m["w0"] for m in doc["moments"]] == [0, 2]
    assert [m["w1"] for m in doc["moments"]] == [2, 4]
    assert doc["moments"][0]["show"] == {"region": "RIVER"}
    assert doc["moments"][0]["about"] == "river"
    assert doc["moments"][1]["show"] == {"picture": "B"}
    assert augmented["assets"]["B"]["shows"] == ["river"]
    assert "shows" not in picks["assets"]["B"]


def test_issue_counts_distinguish_findings_and_affected_moments():
    from bti.visual.from_project import issue_counts
    document = {"moments": [{"id": "m1", "about": "river", "say": []},
                            {"id": "m2", "about": "river", "say": []},
                            {"id": "m3", "about": None, "say": []}]}
    issues = [{"rule": "V7", "moment": None, "subject": "river", "message": "x"},
              {"rule": "V7", "moment": "m1", "message": "y"}]
    assert issue_counts(document, issues, "V7") == (2, 2)


def test_convert_map_from_named_legacy_places():
    timing = {"duration": 3, "words": [{"w": "Lucca", "s": 0, "e": 1}, {"w": "Bruges", "s": 1, "e": 3}],
              "beats": [{"id": "b1", "w0": 0, "w1": 2}]}
    picks = {"main_asset": "A", "assets": {"A": {}}, "beats": {}}
    storyboard = {"shots": [{"id": "s1", "start": {"w": 0}, "technique": "MAP-01",
                              "params": {"places": [{"name": "Lucca, Italy"}, {"name": "Bruges, Belgium"}]}}]}
    doc, _ = convert(storyboard, timing, picks, "n", "t")
    assert doc["moments"][0]["show"] == {"map": {"places": ["Lucca, Italy", "Bruges, Belgium"]}, "else": {"whole": True}}


def test_uncertain_main_picture_frame_is_marked_in_the_moment():
    timing = {"duration": 3, "words": [{"w": "The", "s": 0, "e": 1}, {"w": "face", "s": 1, "e": 2}],
              "beats": [{"id": "b1", "w0": 0, "w1": 2}]}
    picks = {"main_asset": "A", "assets": {"A": {}}, "beats": {}}
    storyboard = {"shots": [{"id": "s1", "start": {"w": 0}, "technique": "CAM-01", "slots": {"image": {"asset": "A"}}}]}
    notes = []
    doc, _ = convert(storyboard, timing, picks, "n", "t", notes)
    assert "kiểm tra" in doc["moments"][0]["why"]
    assert notes


def test_unconvertible_number_overlay_is_reported():
    timing = {"duration": 3, "words": [{"w": "Two", "s": 0, "e": 1}, {"w": "rings", "s": 1, "e": 2}],
              "beats": [{"id": "b1", "w0": 0, "w1": 2}]}
    picks = {"main_asset": "A", "assets": {"A": {}}, "beats": {}}
    storyboard = {"shots": [{"id": "s1", "start": {"w": 0}, "technique": "CAM-01",
                              "slots": {"image": {"asset": "A", "region": "R"}},
                              "overlays": [{"technique": "NUM-01", "params": {}}]}]}
    notes = []
    doc, _ = convert(storyboard, timing, picks, "n", "t", notes)
    assert any("number" in note for note in notes)
    assert "kiểm tra" in doc["moments"][0]["why"]


def test_number_overlay_with_rows_becomes_one_compared_number():
    words = ["Six", "were", "painted", "and", "two", "survive", "today", "now."]
    timing = {"duration": 8, "words": [{"w": w, "s": i, "e": i + .8} for i, w in enumerate(words)],
              "beats": [{"id": "b1", "w0": 0, "w1": 8}]}
    picks = {"main_asset": "A", "assets": {"A": {}}, "beats": {}}
    rows = [{"value": "6", "label": "painted", "at": 0}, {"value": "2", "label": "survive", "at": 4}]
    storyboard = {"shots": [{"id": "s1", "start": {"w": 0}, "technique": "CAM-01",
                              "slots": {"image": {"asset": "A", "region": "R"}},
                              "overlays": [{"technique": "NUM-01", "start": {"w": 0}, "params": {"rows": rows}}]}]}
    doc, _ = convert(storyboard, timing, picks, "n", "t")
    assert doc["moments"][0]["say"] == [{"number": {"rows": [{"text": "6", "of": "painted", "word": 0},
                                                              {"text": "2", "of": "survive", "word": 4}]}}]


def test_time_axis_and_tree_shots_become_dates_and_relations_shows():
    words = ["Born", "1415", "citizen", "1444", "guild", "1462", "his", "son", "Jan."]
    timing = {"duration": 9, "words": [{"w": w, "s": i, "e": i + .8} for i, w in enumerate(words)],
              "beats": [{"id": "b1", "w0": 0, "w1": 6}, {"id": "b2", "w0": 6, "w1": 9}]}
    picks = {"main_asset": "A", "assets": {"A": {}}, "beats": {}}
    items = [{"date": 1415, "label": "born", "at": 1.0, "side": "auto", "accent": False},
             {"date": 1444, "label": "citizen", "at": 3.0, "side": "auto", "accent": True},
             {"date": 1462, "label": "guild", "at": 5.0, "side": "auto", "accent": False}]
    nodes = [{"id": "p", "name": "Pieter", "sub": "", "at": 0.1}, {"id": "m", "name": "Maria", "sub": "", "at": 0.5},
             {"id": "j", "name": "Jan", "sub": "son", "at": 2.0, "strong": True}]
    edges = [{"from": "p", "to": "m", "kind": "marriage", "label": "", "at": 0.6},
             {"from": "p", "to": "j", "kind": "descent", "label": "", "at": 2.1}]
    storyboard = {"shots": [{"id": "s1", "start": {"w": 0}, "technique": "TIME-01", "params": {"items": items}},
                            {"id": "s2", "start": {"w": 6}, "technique": "TREE-01", "params": {"nodes": nodes, "edges": edges}}]}
    doc, _ = convert(storyboard, timing, picks, "n", "t")
    dates = doc["moments"][0]["show"]
    assert dates["else"] == {"whole": True}
    assert [(i["date"], i["word"]) for i in dates["dates"]["items"]] == [(1415, 1), (1444, 3), (1462, 5)]
    assert dates["dates"]["items"][1]["accent"] is True
    tree = doc["moments"][1]["show"]["relations"]
    assert [p["word"] for p in tree["people"]] == [6, 6, 8]
    assert [t["kind"] for t in tree["ties"]] == ["marriage", "descent"]
