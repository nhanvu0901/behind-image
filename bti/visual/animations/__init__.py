"""Modular animation style registry for the Raking Light visual pipeline."""
from __future__ import annotations

from .archival_print import render_archival_print
from .clockwork_explainer import render_clockwork_explainer
from .common import (
    AnimationContext,
    AnimationTimeline,
    StyleRenderer,
    render_clip,
)
from .etching_cutout import render_etching_cutout
from .gallery_wall import render_gallery_wall
from .illuminated_theatre import render_illuminated_theatre
from .ink_to_oil import render_ink_to_oil
from .living_manuscript import render_living_manuscript
from .shadow_play_noir import render_shadow_play_noir
from .sketchbook_folio import render_sketchbook_folio
from .woodcut_epic import render_woodcut_epic

STYLE_RENDERERS: dict[str, StyleRenderer] = {
    "archival_print": render_archival_print,
    "etching_cutout": render_etching_cutout,
    "gallery_wall": render_gallery_wall,
    "ink_to_oil": render_ink_to_oil,
    "sketchbook_folio": render_sketchbook_folio,
    "illuminated_theatre": render_illuminated_theatre,
    "living_manuscript": render_living_manuscript,
    "clockwork_explainer": render_clockwork_explainer,
    "shadow_play_noir": render_shadow_play_noir,
    "woodcut_epic": render_woodcut_epic,
}

SUPPORTED_STYLES: tuple[str, ...] = tuple(STYLE_RENDERERS)

__all__ = [
    "AnimationContext",
    "AnimationTimeline",
    "STYLE_RENDERERS",
    "SUPPORTED_STYLES",
    "StyleRenderer",
    "render_archival_print",
    "render_clip",
    "render_clockwork_explainer",
    "render_etching_cutout",
    "render_gallery_wall",
    "render_illuminated_theatre",
    "render_ink_to_oil",
    "render_living_manuscript",
    "render_shadow_play_noir",
    "render_sketchbook_folio",
    "render_woodcut_epic",
]
