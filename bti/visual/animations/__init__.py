"""Modular animation style registry for the Raking Light visual pipeline."""
from __future__ import annotations

from .archival_print import render_archival_print
from .common import (
    AnimationContext,
    StyleRenderer,
    render_clip,
)
from .etching_cutout import render_etching_cutout
from .gallery_wall import render_gallery_wall
from .ink_to_oil import render_ink_to_oil
from .sketchbook_folio import render_sketchbook_folio

STYLE_RENDERERS: dict[str, StyleRenderer] = {
    "archival_print": render_archival_print,
    "etching_cutout": render_etching_cutout,
    "gallery_wall": render_gallery_wall,
    "ink_to_oil": render_ink_to_oil,
    "sketchbook_folio": render_sketchbook_folio,
}

SUPPORTED_STYLES: tuple[str, ...] = tuple(STYLE_RENDERERS)

__all__ = [
    "AnimationContext",
    "STYLE_RENDERERS",
    "SUPPORTED_STYLES",
    "StyleRenderer",
    "render_archival_print",
    "render_clip",
    "render_etching_cutout",
    "render_gallery_wall",
    "render_ink_to_oil",
    "render_sketchbook_folio",
]
