from bti.visual.views import settled_head_cuts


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
