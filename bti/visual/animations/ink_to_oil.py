"""Style 4: ink_to_oil — sepia copperplate underdrawing blooming into rich oil color."""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

import cv2
import numpy as np

from .common import (
    AnimationContext,
    H,
    W,
    _head_safe_cover_resize,
    _load_rgb,
    _make_copperplate_sketch,
    _resolve_artwork_sources,
    _ss01,
    _vignette,
    render_clip,
)

def render_ink_to_oil(ctx: AnimationContext) -> Path:
    """Render the ink_to_oil copperplate-to-oil reveal animation clip."""
    main_image = ctx.main_image
    pool_images = ctx.pool_images
    main_heads = ctx.main_heads
    srcs = _resolve_artwork_sources(ctx.spec, main_image, pool_images, min_count=1, max_count=1)
    is_main = False
    if pool_images:
        main_resolved = None
        if main_image is not None:
            try:
                main_resolved = str(Path(main_image).resolve())
            except OSError:
                main_resolved = str(main_image)
        for p in pool_images:
            if _load_rgb(p) is not None:
                try:
                    is_main = main_resolved is not None and str(Path(p).resolve()) == main_resolved
                except OSError:
                    is_main = False
                break
        else:
            is_main = main_image is not None and _load_rgb(main_image) is not None
    elif main_image is not None:
        is_main = _load_rgb(main_image) is not None

    CW, CH = 2120, 1192
    oil = _head_safe_cover_resize(
        srcs[0][0], CW, CH,
        heads=main_heads if is_main else None,
        focus_x=0.5,
        default_focus_y=0.38,
        portrait_focus_y=0.18,
    ).astype(np.float32)
    sketch = _make_copperplate_sketch(oil, seed=19, crosshatch=True)

    # Organic diagonal brush-wash field with multi-frequency paper noise
    yy, xx = np.mgrid[0:CH, 0:CW].astype(np.float32)
    diag = (xx / CW) * 0.72 + (yy / CH) * 0.28
    rng = np.random.default_rng(77)
    n_low = cv2.resize(rng.uniform(-0.09, 0.09, (CH // 48, CW // 48)).astype(np.float32), (CW, CH), interpolation=cv2.INTER_CUBIC)
    n_mid = cv2.resize(rng.uniform(-0.04, 0.04, (CH // 16, CW // 16)).astype(np.float32), (CW, CH), interpolation=cv2.INTER_LINEAR)
    field = diag + n_low + n_mid
    vig = _vignette(strength=0.22, floor=0.72)
    glow_rgb = np.array([28.0, 18.0, 4.0], dtype=np.float32)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        sweep = -0.22 + 1.48 * _ss01(u, 0.14, 0.78)
        m = np.clip((sweep - field) / 0.22, 0.0, 1.0)
        m = m * m * (3.0 - 2.0 * m)
        glow = 4.0 * m * (1.0 - m)
        blended = sketch * (1.0 - m[..., None]) + oil * m[..., None] + glow[..., None] * glow_rgb

        p_cam = _ss01(u, 0.0, 1.0)
        zoom = 0.91 + 0.09 * p_cam
        cx = CW / 2.0 + 18.0 * p_cam
        cy = CH / 2.0 - 12.0 * p_cam
        M = np.array([[zoom, 0.0, W / 2.0 - cx * zoom], [0.0, zoom, H / 2.0 - cy * zoom]], dtype=np.float32)
        return cv2.warpAffine(np.clip(blended, 0, 255).astype(np.uint8), M, (W, H),
                              flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)

    return render_clip(ctx, frame_fn, vignette=vig, fade_max_s=0.45, fade_share=0.15)



def _render_ink_to_oil(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    main_heads: Sequence[tuple[float, float, float, float]] | None = None,
    project_dir: Path | None = None,
) -> Path:
    return render_ink_to_oil(
        AnimationContext(
            spec=spec,
            duration_s=duration_s,
            out_path=Path(out_path),
            project_dir=Path(project_dir) if project_dir is not None else Path(out_path).parent,
            main_image=main_image,
            pool_images=pool_images,
            main_heads=main_heads,
        )
    )
