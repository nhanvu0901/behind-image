"""Style: illuminated_theatre — Illuminated historical paper-theatre 3-act sequence."""
from __future__ import annotations

from pathlib import Path

from .common import AnimationContext
from .story_sequence import StyleTreatment, render_story_sequence

STYLE_DIRECTION = (
    "Illuminated historical paper theatre. Rich hand-painted gouache, luminous mineral pigments, "
    "restrained gold leaf, fine sepia contours, layered paper craftsmanship and warm theatrical "
    "lighting. Illustrate a complete staged encounter with readable gestures and clear "
    "relationships between the figures. Use grounded compositions and a single dominant action. "
    "Keep faces, hands and relevant objects large and clear. Do not draw curtains or an "
    "external proscenium."
)

TREATMENT = StyleTreatment(
    style="illuminated_theatre",
    style_direction=STYLE_DIRECTION,
    rail_dark=True,
    border_mode="theatre_proscenium",
    reveal_mode="curtain_stage",
    camera_moves=(
        (1.00, 1.045, -0.35, -0.10),
        (1.01, 1.055, 0.30, -0.05),
        (1.045, 1.005, 0.0, 0.0),
    ),
)


def render_illuminated_theatre(ctx: AnimationContext) -> Path:
    """Render ``illuminated_theatre`` via the unified 3-act museum story engine."""
    return render_story_sequence(ctx, TREATMENT)
