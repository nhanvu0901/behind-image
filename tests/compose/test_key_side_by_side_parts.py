"""Fix 2-B through the composer: three labels of side-by-side parts filling the frame (narrow, wide, narrow) on one held whole view.

The old storyboards had C7 notes "label ... omitted: no space inside frame" for the narrow parts when the regions overlapped at their seams.
The case is a synthetic folding screen of three leaves."""
from __future__ import annotations

import pytest

from bti.compose import compose
from bti.engine import registry, storyboard
from bti.engine.timing import Timing

from test_pointseq import _scene

PW, PH = 3000, 1700
TEXTS = ("The Left Leaf", "The Middle Leaf", "The Right Leaf")


def _leaves(seam):
    def region(a, b):
        return {"x": (a + b) / 2, "y": PH / 2, "rx": (b - a) / 2, "ry": PH / 2 - 20, "label": "leaf"}
    return {"LEFT_LEAF": region(0, 750 + seam), "MIDDLE_LEAF": region(750 - seam, 2250 + seam), "RIGHT_LEAF": region(2250 - seam, 3000)}


@pytest.mark.parametrize("seam", [0, 200, 300])
def test_three_labels_of_side_by_side_parts_are_all_drawn_and_none_is_omitted_for_space(seam):
    regions = _leaves(seam)
    visual, timing, picks = _scene([4.0, 4.0, 4.0], regions=regions)
    picks["assets"]["A"].update(width=PW, height=PH)
    for moment, region, text in zip(visual["moments"], regions, TEXTS):
        moment.update(show={"whole": True}, move="hold", say=[{"labels": [{"region": region, "word": moment["w0"] + 2, "text": text}]}])
    sb, notes = compose(visual, timing, picks, {"id": "gae"})
    keys = [o for s in sb["shots"] for o in s["overlays"] if o["technique"] == "KEY-01"]
    assert [[row["text"] for row in key["params"]["labels"]] for key in keys] == [list(TEXTS)]
    assert not [n for n in notes if n.get("rule") == "C7" and n.get("reason") == "no_space"]
    assert not [i for i in storyboard.validate(sb, Timing(timing), registry.load_bundle("gae")) if i["level"] == "error"]
