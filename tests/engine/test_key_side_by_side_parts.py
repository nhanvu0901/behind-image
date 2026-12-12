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
