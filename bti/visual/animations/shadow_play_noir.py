"""Style: shadow_play_noir — Backlit amber European paper-cut shadow theater."""
from __future__ import annotations

from pathlib import Path

from .common import AnimationContext
from .story_sequence import StyleTreatment, render_story_sequence

STYLE_DIRECTION = (
    "European backlit paper-cut shadow theatre. Deep charcoal silhouettes against luminous "
    "amber translucent parchment, sharply articulated profiles, layered cut-paper craftsmanship "
    "and dramatic negative space. Show only the people, objects, locations and actions "
    "explicitly described in the assigned beat. Use clear silhouette separation and restrained "
    "staging. Preserve uncertainty where the historical account is uncertain. Do not imply a "
    "crime, culprit, disappearance, recovery or elapsed time unless explicitly supported."
)

TREATMENT = StyleTreatment(
    style="shadow_play_noir",
    style_direction=STYLE_DIRECTION,
    rail_dark=True,
    border_mode="shadow_velvet",
    reveal_mode="amber_shadow",
    camera_moves=(
        (1.00, 1.036, -0.22, 0.0),
        (1.01, 1.048, 0.28, -0.04),
        (1.040, 1.005, 0.0, 0.0),
    ),
)


def render_shadow_play_noir(ctx: AnimationContext) -> Path:
    """Render ``shadow_play_noir`` via the unified 3-act museum story engine."""
    return render_story_sequence(ctx, TREATMENT)
