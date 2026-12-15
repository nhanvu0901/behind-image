from bti.visual.views import painting_visits, settled_head_cuts


def test_wide_frame_protects_neighbours_but_a_detail_can_crop_them():
    painting = (0, 0, 1920, 1588)
    asset = {"regions": {
        "FIGURE": {"x": 1400, "y": 840, "rx": 165, "ry": 620},
        "FIGURE_HEAD": {"x": 1400, "y": 390, "rx": 65, "ry": 100},
        "NEIGHBOUR_HEAD": {"x": 1020, "y": 230, "rx": 80, "ry": 120},
    }}
    wide = [(0, 960, 928, .80, "linear")]
    assert settled_head_cuts(wide, 0, 5, asset, ["FIGURE"], painting) == {"NEIGHBOUR_HEAD": 0}
    close = [(0, 1445, 380, 2.1, "linear")]
    assert not settled_head_cuts(close, 0, 5, asset, ["FIGURE_HEAD"], painting)


def test_geometric_visits_join_similar_neighbours_and_keep_smaller_details_distinct():
    def view(region, frame, whole=False, boundary=False):
        return {"regions": [region], "frame": frame, "whole": whole, "boundary": boundary}

    one = view("A", (0, 0, 100, 100))
    similar = view("B", (5, 0, 105, 100))
    inset = view("C", (20, 20, 70, 70))
    wide = view("D", (0, 10, 150, 95), whole=True)
    opening = view("OPENING", (0, 0, 150, 100), whole=True, boundary=True)
    whole, detail, small = painting_visits([opening, one, similar, inset, one, wide, opening])
    assert whole["regions"] == {"D"}
    assert detail["visits"] == [[one, similar], [one]]
    assert detail["regions"] == {"A", "B"}
    assert small["visits"] == [[inset]]
