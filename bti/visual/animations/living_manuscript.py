"""Style: living_manuscript — Iron-gall ink & translucent watercolor illuminated manuscript."""
from __future__ import annotations

from pathlib import Path

from .common import AnimationContext
from .story_sequence import StyleTreatment, render_story_sequence

STYLE_DIRECTION = (
    "A complete illuminated manuscript miniature on warm aged parchment. Fine iron-gall ink "
    "contours, translucent watercolor, subtle mineral pigments and selective antique gold leaf. "
    "Use large, readable figures and expressive gestures. Compose a single coherent scene in "
    "each illustration. Preserve the same characters and symbolic objects across the sequence. "
    "Keep visual metaphors faithful to the supplied beat. No ornamental letters, calligraphy "
    "or manuscript text."
)

TREATMENT = StyleTreatment(
    style="living_manuscript",
    style_direction=STYLE_DIRECTION,
    rail_dark=False,
    border_mode="manuscript_gold",
    reveal_mode="ink_watercolor",
    camera_moves=(
        (1.00, 1.038, -0.25, -0.08),
        (1.015, 1.050, 0.25, -0.08),
        (1.040, 1.005, 0.0, 0.0),
    ),
)


def render_living_manuscript(ctx: AnimationContext) -> Path:
    """Render ``living_manuscript`` via the unified 3-act museum story engine."""
    return render_story_sequence(ctx, TREATMENT)
