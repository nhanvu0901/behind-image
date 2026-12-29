"""Style: clockwork_explainer — Historical technical illustration in walnut & brass frame."""
from __future__ import annotations

from pathlib import Path

from .common import AnimationContext
from .story_sequence import StyleTreatment, render_story_sequence

STYLE_DIRECTION = (
    "A museum-quality historical technical illustration. Warm walnut, aged brass, precise "
    "copperplate contours, measured geometry and restrained watercolor on ivory. Show the "
    "mechanism or process described in this beat as one complete, physically coherent "
    "illustration. Make the relevant working parts, materials and human interaction easy to "
    "recognize at a glance. Use a clear viewpoint and simple uncluttered background. Include "
    "only mechanisms and objects supported by the beat. No annotations, arrows, printed "
    "measurements or labels."
)

TREATMENT = StyleTreatment(
    style="clockwork_explainer",
    style_direction=STYLE_DIRECTION,
    rail_dark=False,
    border_mode="clockwork_brass",
    reveal_mode="engraving_wash",
    camera_moves=(
        (1.00, 1.040, -0.20, 0.0),
        (1.01, 1.050, 0.22, -0.05),
        (1.042, 1.005, 0.0, 0.0),
    ),
)


def render_clockwork_explainer(ctx: AnimationContext) -> Path:
    """Render ``clockwork_explainer`` via the unified 3-act museum story engine."""
    return render_story_sequence(ctx, TREATMENT)
