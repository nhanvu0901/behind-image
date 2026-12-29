"""Ten bespoke 1080p museum-grade animation renderers for the Raking Light visual pipeline.

Styles (plus cartographic_map via upgraded MAP-01 = 11 total):
  1. archival_print      — English antique newspaper/broadside unfold & crimson ink highlight sweep
  2. etching_cutout      — 2.5D copperplate etching cutout stage (optional agy plates + procedural fallback)
  3. gallery_wall        — Bright architectural museum gallery wall with molding, wainscot & dolly glide
  4. ink_to_oil          — Sepia copperplate underdrawing blooming organically into rich oil color
  5. sketchbook_folio    — Minimalist open cloth-bound sketchbook with smooth 3D page turns
  6. illuminated_theatre — Illuminated medieval paper-theatre stage with embers, swirl wipe & heroic close-up
  7. living_manuscript   — Living iron-gall ink & gold-leaf manuscript with Bézier ribbons & payoff sheen
  8. clockwork_explainer — Architectural elevation with 3D shutters, RK4 balance scale & convex lens
  9. shadow_play_noir    — Backlit amber Lotte Reiniger paper-cut shadow theater
 10. woodcut_epic        — 19th-century woodcut engraving & Verlet tension physics engine

This module is a thin facade over ``bti.visual.animations`` providing the
``STYLE_RENDERERS`` strategy registry, ``render_animation()``, and
backwards-compatible re-exports.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import subprocess  # re-exported for test monkeypatching (animate.subprocess.run)

from bti.visual.animations import (
    STYLE_RENDERERS,
    SUPPORTED_STYLES,
    AnimationContext,
    AnimationTimeline,
    StyleRenderer,
    render_archival_print,
    render_clip,
    render_clockwork_explainer,
    render_etching_cutout,
    render_gallery_wall,
    render_illuminated_theatre,
    render_ink_to_oil,
    render_living_manuscript,
    render_shadow_play_noir,
    render_sketchbook_folio,
    render_woodcut_epic,
)
from bti.visual.animations.archival_print import (
    _AP_SHEET_H,
    _AP_SHEET_W,
    _AP_TABLE_H,
    _AP_TABLE_W,
    _build_archival_print_assets,
    _build_archival_print_layout,
    _build_archival_print_sheet,
    _make_woodcut_engraving,
    _render_archival_print,
)
from bti.visual.animations.common import (
    CORNICE_LIGHT,
    CORNICE_MID,
    CRIMSON,
    FIXED_STYLE_BLOCK,
    FPS,
    H,
    INK,
    INK_F,
    INK_LIGHT,
    INK_MID,
    MAX_DURATION_S,
    MIN_DURATION_S,
    PAPER,
    PAPER_F,
    SLATE_DARK,
    SLATE_LIGHT,
    W,
    WAINSCOT_DARK,
    WAINSCOT_WOOD,
    WALL_BASE,
    WALL_BEVEL_HI,
    WALL_BEVEL_LO,
    WALL_PANEL_IN,
    _clean_folio_text,
    _clean_text,
    _cover_resize,
    _fade_in,
    _font,
    _head_safe_cover_resize,
    _human_title_from_path,
    _load_rgb,
    _make_copperplate_sketch,
    _make_paper,
    _normalize_head_boxes,
    _resolve_artwork_sources,
    _ss01,
    _vignette,
    _write_frames,
    clamp_duration,
)
from bti.visual.animations.etching_cutout import (
    _collect_etching_plates,
    _render_etching_cutout,
    _try_generate_agy_etching_plates,
)
from bti.visual.animations.gallery_wall import (
    _build_architectural_gallery_wall,
    _render_gallery_wall,
)
from bti.visual.animations.ink_to_oil import _render_ink_to_oil
from bti.visual.animations.sketchbook_folio import _render_sketchbook_folio


def render_animation(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    project_dir: Path,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
    use_real_models: bool = False,
    plates: list[Path] | None = None,
    timeline: AnimationTimeline | None = None,
    min_duration_s: float = MIN_DURATION_S,
    renderers: Mapping[str, StyleRenderer] = STYLE_RENDERERS,
) -> Path:
    """Render one bespoke 1080p @ 30fps H.264 animation clip for the given visual-script spec."""
    style = str(spec.get("style") or "").strip()
    renderer = renderers.get(style)
    if renderer is None:
        raise ValueError(f"Unsupported animation style: {style!r} (expected one of {', '.join(renderers)})")
    dur = clamp_duration(duration_s, min_duration_s=min_duration_s, max_duration_s=MAX_DURATION_S)
    ctx = AnimationContext(
        spec=spec,
        duration_s=dur,
        out_path=Path(out_path),
        project_dir=Path(project_dir),
        main_image=main_image,
        pool_images=pool_images,
        main_heads=main_heads,
        use_real_models=use_real_models,
        plates=plates,
        timeline=timeline,
    )
    return renderer(ctx)
