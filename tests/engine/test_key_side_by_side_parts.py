"""Fix 2-B: KEY-01 labels of side-by-side parts that fill the frame (narrow, wide, narrow), as a folding screen of three leaves.

Each label lies inside its own part and over no neighbour, also when the regions of neighbouring parts overlap at their seams, which is
how regions of a painting's panels are usually drawn. Before the fix the narrow parts lost their labels ("no space inside frame")."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from bti.engine.techniques import explain_over as X

W, H = X.W, X.H
SHARE = 0.9                                            # style compose.mark_visible_area_share


def art(text):
    return SimpleNamespace(width=17.0 * len(text), cap=26.0, below=11.0)


def leaves(seam):
    """Screen anchors (cx, cy, rx, ry) of three leaves filling the frame, 1/4, 1/2 and 1/4 of its width, each region reaching `seam`
    pixels into its neighbour."""
    cuts = [(0, W / 4 + seam), (W / 4 - seam, 3 * W / 4 + seam), (3 * W / 4 - seam, W)]
    return {i: ((a + b) / 2, H / 2, (b - a) / 2, H / 2 - 12) for i, (a, b) in enumerate(cuts)}


def layout(anchors, texts, obstacles=()):
    labels = [{"text": t, "ref": "R%d" % i, "side": "auto", "at": 0.0} for i, t in enumerate(texts)]
    arts = [art(t) for t in texts]
    positions, _ = X.key_label_layout(labels, arts, list(range(len(texts))), {}, anchors, (0, 0, W, H), [], 1.0, "hairline",
                                      min_share=SHARE, obstacles=list(obstacles))
    return {i: (left, base - arts[i].cap, left + arts[i].width, base + arts[i].below) for i, (left, base, _) in positions.items()}


TEXTS = [("Spring", "Summer", "Winter"), ("The Left Leaf", "The Middle Leaf", "The Right Leaf")]


@pytest.mark.parametrize("texts", TEXTS)
@pytest.mark.parametrize("seam", [0, 40, 120, 190])
def test_each_label_lies_inside_its_own_part_and_over_no_neighbour(seam, texts):
    anchors = leaves(seam)
    boxes = layout(anchors, texts)
    assert sorted(boxes) == [0, 1, 2], (seam, texts, boxes)
    parts = {i: X._part_box(a) for i, a in anchors.items()}
    for i, box in boxes.items():
        x0, y0, x1, y1 = parts[i]
        assert x0 - 0.5 <= box[0] and box[2] <= x1 + 0.5 and y0 - 0.5 <= box[1] and box[3] <= y1 + 0.5, (i, box, parts[i])
        for j, other in parts.items():
            if j != i:
                assert not X._hit(box, other), (i, j, box, other)
    for i in boxes:
        for j in boxes:
            if i < j:
                assert not X._hit(boxes[i], boxes[j]), (boxes[i], boxes[j])


def test_a_label_without_a_seam_stays_centred_in_its_part():
    anchors = leaves(0)
    boxes = layout(anchors, TEXTS[1])
    for i, box in boxes.items():
        assert abs((box[0] + box[2]) / 2 - anchors[i][0]) < 1.0


def test_a_strip_over_the_top_moves_the_labels_down_and_keeps_them_in_their_parts():
    anchors = leaves(120)
    strip = (0, 0, W, 0.12 * H)
    boxes = layout(anchors, TEXTS[1], obstacles=[strip])
    assert sorted(boxes) == [0, 1, 2]
    for box in boxes.values():
        assert box[1] >= strip[3]


def test_a_label_wider_than_its_free_stretch_is_left_out_not_laid_over_the_neighbour():
    anchors = leaves(220)                               # the left leaf keeps only about 260 px of its own
    boxes = layout(anchors, ("A very long left leaf", "Summer", "Winter"))
    if 0 in boxes:
        assert not X._hit(boxes[0], X._part_box(anchors[1]))
    assert 1 in boxes and 2 in boxes


def test_edge_fallback_preserves_existing_inside_positions():
    from bti.engine.registry import load_bundle

    texts = TEXTS[0]
    labels = [{"text": text, "ref": str(i), "side": "auto", "at": 0} for i, text in enumerate(texts)]
    arts = [art(text) for text in texts]
    args = (labels, arts, range(3), {}, leaves(120), (0, 0, W, H), [], 1)
    previous = X.key_label_layout(*args, min_share=SHARE)
    edge = set()
    assert X.key_label_layout(*args, min_share=SHARE, edge_style=load_bundle("gae").style["frame_edge"],
                              edge=edge) == previous
    assert len(previous[0]) == 3
    assert not edge


@pytest.mark.parametrize("strip", [(), ((0, H * 0.79, W, H * 0.93),)])
def test_edge_labels_follow_part_order_and_clear_the_strip(strip):
    from bti.engine.registry import load_bundle

    labels = [{"text": text, "ref": text, "side": "auto", "at": 0} for text in ("Right Stud", "Left Stud")]
    arts = [art(label["text"]) for label in labels]
    arts[1].cap *= 0.8
    anchors = {0: (W / 2 + 20, 440, 880, 400), 1: (W / 2 - 20, 440, 880, 400)}
    style = load_bundle("gae").style["frame_edge"]
    edge = set()
    positions, _ = X.key_label_layout(labels, arts, [0, 1], {}, anchors, (0, 0, W, H), [], 1,
                                      min_share=SHARE, obstacles=strip, edge_style=style, edge=edge)
    assert edge == {0, 1}
    right, left = positions[0], positions[1]
    x0, _, x1, bottom = X.frame_edge_bounds(style, strip)
    assert x0 <= left[0] < left[0] + arts[1].width < right[0] < right[0] + arts[0].width <= x1
    assert right[0] - (left[0] + arts[1].width) >= 2.5 * max(a.cap for a in arts)
    assert right[1] == left[1] == bottom - arts[0].below
    if strip:
        assert bottom < strip[0][1]


def test_shared_edge_draws_a_leader_for_each_label_even_when_centred(tmp_path, monkeypatch):
    from test_explain_over import frame, make_project, renderer

    regions = {
        "LEFT": {"x": 1465, "y": 960, "rx": 850, "ry": 385},
        "RIGHT": {"x": 1535, "y": 960, "rx": 850, "ry": 385},
        "SHIELD": {"x": 1500, "y": 1100, "rx": 1090, "ry": 610},
    }
    labels = [{"ref": "LEFT", "text": "Bronze Stud", "at": 0},
              {"ref": "RIGHT", "text": "Silver Stud", "at": 1}]
    project = make_project(tmp_path, "KEY-01", {"labels": labels, "avoid_regions": ["SHIELD"],
                                               "inside_fallback": True, "spoken_timing": True}, regions=regions)
    draw = renderer(project).draw_leader
    lines = []

    def record(f, px, py, sx, sy, alpha):
        lines.append((px, py, sx, sy))
        draw(f, px, py, sx, sy, alpha)

    monkeypatch.setattr(X.LabelsKey, "draw_leader", staticmethod(record))
    frame(project, 0.6)
    assert not lines
    frame(project, 3)
    assert len(lines) == 2
    assert {seg[2:] for seg in lines} == {(925, 400), (995, 400)}
    assert lines[0][0] == lines[0][2]


@pytest.mark.parametrize("strip", [(), ((0, 0, W, H * 0.12),)])
def test_top_half_edge_fallback_packs_at_top_edge_with_downward_leader(tmp_path, monkeypatch, strip):
    from bti.engine.registry import load_bundle
    from test_explain_over import frame, make_project, renderer

    labels = [{"text": text, "ref": text, "side": "auto", "at": 0} for text in ("Right Detail", "Left Detail")]
    arts = [art(label["text"]) for label in labels]
    # Both parts sit wholly in the upper half (y1 = 470 < H/2 = 540) and overlap
    # almost completely, forcing Stage 4 frame-edge fallback.
    anchors = {0: (W / 2 + 20, 260, 880, 210), 1: (W / 2 - 20, 260, 880, 210)}
    style = load_bundle("gae").style["frame_edge"]
    edge = set()
    positions, _ = X.key_label_layout(labels, arts, [0, 1], {}, anchors, (0, 0, W, H), [], 1,
                                      min_share=SHARE, obstacles=strip, edge_style=style, edge=edge)
    assert edge == {0, 1}
    x0, top, x1, _ = X.frame_edge_bounds(style, strip)
    if strip:
        assert top > strip[0][3]
    for i, (left, base, _) in positions.items():
        box_y0, box_y1 = base - arts[i].cap, base + arts[i].below
        assert x0 <= left and left + arts[i].width <= x1
        assert box_y0 >= top - 1e-6 and box_y1 < H / 2
    assert positions[1][0] < positions[0][0]

    # Verify LabelsKey.edge_leader points downward from box bottom toward sy > y1.
    regions = {"TOP": {"x": 1500, "y": 540, "rx": 1400, "ry": 360}}
    project = make_project(tmp_path, "KEY-01", {"labels": [{"ref": "TOP", "text": "Top Detail", "at": 0}]}, regions=regions)
    key = renderer(project)
    drawn = []
    monkeypatch.setattr(X.LabelsKey, "draw_leader", staticmethod(lambda f, px, py, sx, sy, alpha: drawn.append((px, py, sx, sy))))
    canvas = frame(project, 0.0).astype("float32")
    box = (860.0, 54.0, 1060.0, 91.0)
    key.edge_leader(canvas, box, 960.0, 260.0, [], 1.0, always=False)
    assert drawn == [(960.0, 91.0, 960.0, 260.0)]
