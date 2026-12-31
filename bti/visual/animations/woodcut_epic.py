"""Style: woodcut_epic — Dramatic historical woodcut engraving in 3 acts."""
from __future__ import annotations

from pathlib import Path

from .common import AnimationContext
from .story_sequence import StyleTreatment, render_story_sequence

STYLE_DIRECTION = (
    "Dramatic historical woodcut engraving. Deep Prussian-black ink, crisp carved contours, "
    "directional cross-hatching, restrained sepia and slate washes on aged paper. Create a "
    "complete, legible historical scene. Use a strong compositional direction and clear "
    "foreground, middle distance and background. The opening scene establishes the situation. "
    "The second isolates the decisive change. The third reveals its consequences. Include the "
    "environment, weather, crowds, vehicles and objects only when supported by the assigned beat."
)

TREATMENT = StyleTreatment(
    style="woodcut_epic",
    style_direction=STYLE_DIRECTION,
    rail_dark=False,
    border_mode="woodcut_press",
    reveal_mode="woodcut_hatch",
    camera_moves=(
        (1.00, 1.045, -0.30, 0.0),
        (1.02, 1.055, 0.30, -0.08),
        (1.048, 1.005, 0.0, 0.0),
    ),
)


def render_woodcut_epic(ctx: AnimationContext) -> Path:
    """Render ``woodcut_epic`` via the unified 3-act museum story engine."""
    return render_story_sequence(ctx, TREATMENT)
