"""Style 3: gallery_wall — bright architectural museum gallery wall with dolly glide."""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .common import (
    AnimationContext,
    CORNICE_LIGHT,
    CORNICE_MID,
    CRIMSON,
    H,
    INK,
    INK_MID,
    PAPER,
    W,
    WAINSCOT_DARK,
    WAINSCOT_WOOD,
    WALL_BASE,
    WALL_BEVEL_HI,
    WALL_BEVEL_LO,
    WALL_PANEL_IN,
    _clean_text,
    _font,
    _resolve_artwork_sources,
    _ss01,
    _vignette,
    render_clip,
)

def _truncate_words(text: str, max_chars: int) -> str:
    """Truncate text cleanly on a word boundary with an ellipsis when exceeding max_chars."""
    s = _clean_text(text)
    if len(s) <= max_chars:
        return s
    limit = max(1, max_chars - 1)
    cut = s[:limit]
    if limit < len(s) and not s[limit].isspace() and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-—–")
    if not cut:
        cut = s[:limit].rstrip()
    return cut + "…"


def _fit_plaque_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    kind: str,
    start_size: int,
    min_size: int,
    max_chars: int,
    max_text_w: float,
) -> tuple[str, object, int]:
    """Fit museum plaque text cleanly without mid-word truncation, gently shrinking font size if needed."""
    fitted = _truncate_words(text, max_chars)
    size = start_size
    font = _font(kind, size)
    while size > min_size and draw.textlength(fitted, font=font) > max_text_w:
        size -= 1
        font = _font(kind, size)
    if draw.textlength(fitted, font=font) > max_text_w:
        words = fitted.rstrip("…").split()
        while len(words) > 1:
            words.pop()
            cand = " ".join(words).rstrip(" ,;:-—–") + "…"
            if draw.textlength(cand, font=font) <= max_text_w:
                fitted = cand
                break
        else:
            raw = words[0] if words else fitted.rstrip("…")
            while len(raw) > 1 and draw.textlength(raw + "…", font=font) > max_text_w:
                raw = raw[:-1]
            fitted = raw + "…"
    return fitted, font, size


def _build_architectural_gallery_wall(items: list[tuple[np.ndarray, str]], subtitle: str) -> tuple[np.ndarray, list[float]]:
    n = len(items)
    spacing = 1220
    margin_x = 920
    WW = margin_x * 2 + spacing * max(1, n - 1)
    WH = 1240

    # 1. Warm bright museum Venetian plaster wall (#E4DAC7) with subtle limestone texture
    rng = np.random.default_rng(42)
    wall = np.full((WH, WW, 3), WALL_BASE, dtype=np.float32)
    fine = rng.normal(0.0, 2.0, (WH, WW, 1)).astype(np.float32)
    plaster_lo = cv2.resize(
        rng.normal(0.0, 5.2, (WH // 24, WW // 24, 1)).astype(np.float32),
        (WW, WH),
        interpolation=cv2.INTER_CUBIC,
    )
    if plaster_lo.ndim == 2:
        plaster_lo = plaster_lo[..., None]
    plaster_md = cv2.resize(
        rng.normal(0.0, 3.0, (WH // 8, WW // 8, 1)).astype(np.float32),
        (WW, WH),
        interpolation=cv2.INTER_LINEAR,
    )
    if plaster_md.ndim == 2:
        plaster_md = plaster_md[..., None]
    # Gentle vertical daylight bounce (warmer upper wall, softly shaded lower wall)
    yy_norm = np.linspace(0.0, 1.0, WH, dtype=np.float32)[:, None, None]
    grad = 1.03 - 0.11 * yy_norm
    wall = np.clip((wall + fine + plaster_lo + plaster_md) * grad, 0, 255)

    # 2. Architectural crown cornice along top
    cornice_h = 84
    wall[0:22, :] = np.array(CORNICE_LIGHT, dtype=np.float32) * 0.92
    wall[22:36, :] = np.array(CORNICE_MID, dtype=np.float32)
    wall[36:50, :] = np.array(CORNICE_LIGHT, dtype=np.float32)
    wall[50:62, :] = np.array(WALL_BEVEL_LO, dtype=np.float32)
    for y in range(62, cornice_h + 26):
        k = 0.80 + 0.20 * ((y - 62) / float(cornice_h + 26 - 62))
        wall[y, :] *= k

    # 3. Dark warm timber wainscot / dado rail along lower wall
    dado_y = WH - 275
    wall[dado_y - 12:dado_y - 4, :] = np.array(CORNICE_LIGHT, dtype=np.float32) * 0.96
    wall[dado_y - 4:dado_y + 10, :] = np.array(WAINSCOT_WOOD, dtype=np.float32) * 1.12
    wall[dado_y + 10:dado_y + 22, :] = np.array(WAINSCOT_DARK, dtype=np.float32) * 0.82
    wall[dado_y + 22:WH - 44, :] = np.array(WAINSCOT_WOOD, dtype=np.float32)
    # Subtle wood grain texture inside wainscot
    wood_grain = cv2.resize(
        rng.normal(0.0, 3.2, (max(4, (WH - dado_y) // 4), max(8, WW // 48), 1)).astype(np.float32),
        (WW, WH - dado_y - 22),
        interpolation=cv2.INTER_LINEAR,
    )
    if wood_grain.ndim == 2:
        wood_grain = wood_grain[..., None]
    wall[dado_y + 22:WH, :] = np.clip(wall[dado_y + 22:WH, :] + wood_grain, 0, 255)
    # Baseboard along bottom
    wall[WH - 44:WH - 36, :] = np.array(WAINSCOT_WOOD, dtype=np.float32) * 1.18
    wall[WH - 36:WH, :] = np.array(WAINSCOT_DARK, dtype=np.float32) * 0.78

    img = Image.fromarray(np.clip(wall, 0, 255).astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(img)

    # 4. Classical recessed wall-panel boiserie moldings framing every artwork bay
    work_xs = [margin_x + i * spacing for i in range(n)]
    panel_top, panel_bot = 152, dado_y - 54
    for cx in work_xs:
        px0, px1 = cx - 525, cx + 525
        # Recessed upper wall bay interior
        d.rectangle([px0, panel_top, px1, panel_bot], fill=(*WALL_PANEL_IN, 105))
        # Outer molding shadow/highlight bevel
        d.line([(px0, panel_top), (px1, panel_top)], fill=(*WALL_BEVEL_LO, 235), width=4)
        d.line([(px0, panel_top), (px0, panel_bot)], fill=(*WALL_BEVEL_LO, 225), width=4)
        d.line([(px0, panel_bot), (px1, panel_bot)], fill=(*WALL_BEVEL_HI, 240), width=4)
        d.line([(px1, panel_top), (px1, panel_bot)], fill=(*WALL_BEVEL_HI, 235), width=4)
        # Inner crisp boiserie bead line
        ip = 18
        d.rectangle([px0 + ip, panel_top + ip, px1 - ip, panel_bot - ip], outline=(*WALL_BEVEL_LO, 155), width=2)
        d.rectangle([px0 + ip + 3, panel_top + ip + 3, px1 - ip - 3, panel_bot - ip - 3], outline=(*WALL_BEVEL_HI, 155), width=1)

        # Corresponding recessed lower timber wainscot panel
        wx0, wx1 = cx - 470, cx + 470
        wy0, wy1 = dado_y + 42, WH - 68
        d.rectangle([wx0, wy0, wx1, wy1], fill=(*WAINSCOT_DARK, 150))
        d.line([(wx0, wy0), (wx1, wy0)], fill=(38, 28, 20, 220), width=3)
        d.line([(wx0, wy0), (wx0, wy1)], fill=(38, 28, 20, 210), width=3)
        d.line([(wx0, wy1), (wx1, wy1)], fill=(128, 102, 79, 200), width=2)
        d.line([(wx1, wy0), (wx1, wy1)], fill=(128, 102, 79, 195), width=2)

    # Overhead subtle bronze gallery track bar
    d.rectangle([0, 96, WW, 105], fill=(64, 54, 44, 230))
    d.rectangle([0, 105, WW, 108], fill=(138, 118, 86, 175))
    for cx in work_xs:
        d.rectangle([cx - 26, 98, cx + 26, 126], fill=(54, 45, 36, 245))
        d.ellipse([cx - 18, 119, cx + 18, 134], fill=(252, 236, 198, 220))

    max_plaque_text_w = 450.0
    cy_mid = 520
    centers: list[float] = []

    for i, (rgb, label) in enumerate(items):
        cx = work_xs[i]
        ih, iw = rgb.shape[:2]
        is_hero = (n >= 3 and i == n // 2) or (n == 2 and i == 1)
        max_h = 560 if is_hero else 510
        max_w = 720 if is_hero else 640
        scale = min(max_w / max(1, iw), max_h / max(1, ih))
        pw, ph = max(80, int(round(iw * scale))), max(80, int(round(ih * scale)))
        pic = Image.fromarray(rgb).resize((pw, ph), Image.Resampling.LANCZOS)

        # Cream museum mat (#F3EBD9) + mitered antique bronze/gilt/ebony frame
        mat_x, mat_y = 44, 42
        fw = 28
        fx0 = cx - (pw + 2 * mat_x) // 2 - fw
        fy0 = cy_mid - (ph + 2 * mat_y) // 2 - fw
        fx1 = fx0 + pw + 2 * mat_x + 2 * fw
        fy1 = fy0 + ph + 2 * mat_y + 2 * fw

        # Soft multi-layered architectural drop shadow
        sh = Image.new("RGBA", (WW, WH), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle([fx0 + 18, fy0 + 24, fx1 + 18, fy1 + 24], fill=(38, 28, 18, 130))
        sh = sh.filter(ImageFilter.GaussianBlur(22))
        img = Image.alpha_composite(img, sh)

        d = ImageDraw.Draw(img)
        # Outer ebony/bronze frame body
        d.rectangle([fx0, fy0, fx1, fy1], fill=(36, 28, 22, 255))
        # Subtle mitered corner lines
        for a, b in (
            ((fx0, fy0), (fx0 + fw, fy0 + fw)),
            ((fx1, fy0), (fx1 - fw, fy0 + fw)),
            ((fx0, fy1), (fx0 + fw, fy1 - fw)),
            ((fx1, fy1), (fx1 - fw, fy1 - fw)),
        ):
            d.line([a, b], fill=(74, 58, 42, 200), width=1)
        # Antique gilt inner molding lip
        d.rectangle([fx0 + 5, fy0 + 5, fx1 - 5, fy1 - 5], outline=(98, 78, 52, 255), width=2)
        d.rectangle([fx0 + fw - 8, fy0 + fw - 8, fx1 - fw + 8, fy1 - fw + 8], outline=(186, 152, 92, 245), width=5)
        d.rectangle([fx0 + fw - 2, fy0 + fw - 2, fx1 - fw + 2, fy1 - fw + 2], outline=(24, 18, 14, 255), width=2)

        # Cream archival museum mat
        mx0, my0, mx1, my1 = fx0 + fw, fy0 + fw, fx1 - fw, fy1 - fw
        d.rectangle([mx0, my0, mx1, my1], fill=(*PAPER, 255))
        # Crisp beveled inner mat window border
        ax0, ay0 = mx0 + mat_x, my0 + mat_y
        d.rectangle([ax0 - 2, ay0 - 2, ax0 + pw + 1, ay0 + ph + 1], outline=(176, 164, 142, 255), width=2)
        img.paste(pic, (ax0, ay0))

        # Crisp English museum wall placard beside lower-right edge of frame
        px0 = fx1 + 26
        py0 = fy1 - 96
        pl_title, f_t, t_size = _fit_plaque_text(
            d, _clean_text(label, "Untitled Study"),
            kind="ital", start_size=25, min_size=18, max_chars=52, max_text_w=max_plaque_text_w,
        )
        raw_sub = _clean_text(subtitle, "")
        if raw_sub:
            pl_sub, f_s, s_size = _fit_plaque_text(
                d, raw_sub,
                kind="reg", start_size=19, min_size=15, max_chars=56, max_text_w=max_plaque_text_w,
            )
            sub_w = d.textlength(pl_sub, font=f_s)
        else:
            pl_sub, f_s, s_size, sub_w = "", None, 19, 0.0
        plw = max(210, int(max(d.textlength(pl_title, font=f_t), sub_w)) + 40)
        plh = 84 if pl_sub else 56
        if px0 + plw > cx + 505:
            # Place below frame right edge if artwork is very wide
            px0 = fx1 - plw
            py0 = fy1 + 20
        sh2 = Image.new("RGBA", (WW, WH), (0, 0, 0, 0))
        ImageDraw.Draw(sh2).rectangle([px0 + 4, py0 + 5, px0 + plw + 4, py0 + plh + 5], fill=(40, 30, 20, 88))
        sh2 = sh2.filter(ImageFilter.GaussianBlur(6))
        img = Image.alpha_composite(img, sh2)
        d = ImageDraw.Draw(img)
        d.rectangle([px0, py0, px0 + plw, py0 + plh], fill=(*PAPER, 248))
        d.rectangle([px0 + 4, py0 + 4, px0 + plw - 4, py0 + plh - 4], outline=(188, 176, 152, 210), width=1)
        d.line([(px0 + 18, py0 + 43), (px0 + 68, py0 + 43)], fill=(*CRIMSON, 215), width=2)
        d.text((px0 + 18, py0 + 11 + (25 - t_size) // 2), pl_title, font=f_t, fill=(*INK, 248))
        if pl_sub and f_s is not None:
            d.text((px0 + 18, py0 + 50 + (19 - s_size) // 2), pl_sub, font=f_s, fill=(*INK_MID, 232))

        centers.append(float(cx + 36))

    # 5. Warm overhead gallery track-light cone illumination gradients
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    yy, xx = np.mgrid[0:WH, 0:WW].astype(np.float32)
    light = np.full((WH, WW), 0.72, dtype=np.float32)
    for cx in work_xs:
        dx = (xx - cx) / 530.0
        dy = (yy - 410.0) / 720.0
        # Conical beam widens slightly downward from overhead fixture
        beam_w = 0.65 + 0.55 * np.clip((yy - 110.0) / 800.0, 0.0, 1.0)
        cone = np.exp(-0.5 * ((dx / beam_w) ** 2 + dy * dy))
        light = np.maximum(light, 0.72 + 0.36 * cone)
    # Gentle warm tungsten tint inside spotlight cones
    warm = np.stack([light * 1.02, light * 0.995, light * 0.95], axis=-1)
    arr = np.clip(arr * warm, 0, 255).astype(np.uint8)
    return arr, centers


def render_gallery_wall(ctx: AnimationContext) -> Path:
    """Render the gallery_wall museum dolly animation clip."""
    items = _resolve_artwork_sources(ctx.spec, ctx.main_image, ctx.pool_images, min_count=3, max_count=4)
    subtitle = _clean_text(ctx.spec.get("subtitle"), "")
    wall, centers = _build_architectural_gallery_wall(items, subtitle)
    vig = _vignette(strength=0.18, floor=0.78)
    n = len(centers)

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        # Smooth lingering dolly glide from painting 0 -> 1 -> ... -> n-1
        if n <= 1:
            cam_x = centers[0]
        else:
            seg_u = u * (n - 1)
            idx = min(n - 2, int(seg_u))
            local = seg_u - idx
            # Linger briefly at each framed bay, glide smoothly between bays
            eased = _ss01(local, 0.14, 0.86)
            cam_x = centers[idx] + (centers[idx + 1] - centers[idx]) * eased
        cam_y = 590.0 - 16.0 * math.sin(math.pi * u)
        zoom = 0.98 + 0.03 * math.sin(math.pi * u)

        M = np.array([[zoom, 0.0, W / 2.0 - cam_x * zoom], [0.0, zoom, H / 2.0 - cam_y * zoom]], dtype=np.float32)
        return cv2.warpAffine(wall, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)

    return render_clip(ctx, frame_fn, vignette=vig, fade_max_s=0.45, fade_share=0.15)



def _render_gallery_wall(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    project_dir: Path | None = None,
) -> Path:
    return render_gallery_wall(
        AnimationContext(
            spec=spec,
            duration_s=duration_s,
            out_path=Path(out_path),
            project_dir=Path(project_dir) if project_dir is not None else Path(out_path).parent,
            main_image=main_image,
            pool_images=pool_images,
        )
    )
