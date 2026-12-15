"""Render the registered locator and its shot transition through the engine."""
from copy import deepcopy

import numpy as np
import pytest

from bti.engine.vfx import backdrop


@pytest.fixture
def locator(tiny_project):
    doc = tiny_project.storyboard()
    doc["shots"] = doc["shots"][:2]
    doc["shots"][0]["overlays"] = []
    shot = doc["shots"][1]
    shot.update(technique="X-LAY-02", intent="point_at", slots={"image": {"asset": "A", "region": "ink"}},
                params={"at": "ink", "reading": "Jan van Eyck was here."},
                transition_in={"technique": "TR-01", "dur": 0.5, "params": {}})
    doc["assets"]["A"]["regions"]["ink"] = {"x": 500, "y": 470, "rx": 48, "ry": 19}
    doc["end"] = {"t": 12, "fade_s": 0}
    assert not [i for i in tiny_project.validate(doc) if i["level"] == "error"]
    return tiny_project, doc


def test_locator_is_framed_and_static_while_detail_pushes(locator):
    project, doc = locator
    project.use_draft(doc)
    early = project.frame_at(7, 960)
    late = project.frame_at(11, 960)
    assert np.array_equal(early[:, :420], late[:, :420])
    assert np.mean(np.abs(early[:, 500:].astype(float) - late[:, 500:])) > 0.4
    assert np.array_equal(early, project.frame_at(7, 960))

    scene = project._scene()
    frame = scene.frame_float(8)
    background = backdrop()
    assert np.array_equal(frame[90, 1200], background[90, 1200])
    # The locator mark lands on the right of the small painting, at the region.
    mark = frame[420:475, 478:535]
    assert (mark[:, :, 2] > 185).sum() > 10
    # The unmarked painting is substantially dimmer than the enlarged source.
    assert frame[460, 490].mean() < frame[497, 1373].mean() * 0.65


def test_locator_caption_is_optional_and_dissolves_with_both_panels(locator):
    project, doc = locator
    project.use_draft(doc)
    scene = project._scene()
    at = scene.shots[1].t0
    t = at + 0.25
    outgoing, incoming = (shot.render(t) for shot in scene.shots)
    assert np.allclose(scene.frame_float(t), 0.5 * (outgoing + incoming))

    no_caption = deepcopy(doc)
    no_caption["shots"][1]["params"]["reading"] = ""
    with_text = project.frame_at(at + 1, 960)
    project.use_draft(no_caption)
    without_text = project.frame_at(at + 1, 960)
    assert np.array_equal(with_text[:, :420], without_text[:, :420])
    assert np.count_nonzero(with_text[330:460, 475:, 2] > 215) > 60
    assert np.count_nonzero(without_text[330:460, 475:, 2] > 215) == 0


def test_locator_requires_a_known_named_region(locator):
    project, doc = locator
    doc["shots"][1]["params"]["at"] = "unknown"
    assert any(i["code"] == "region_undefined" for i in project.validate(doc))
