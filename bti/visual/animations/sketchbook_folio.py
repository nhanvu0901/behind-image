"""Style 5: sketchbook_folio — minimalist open cloth-bound sketchbook with 3D page turns."""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .common import (
    AnimationContext,
    CRIMSON,
    H,
    INK,
    INK_MID,
    W,
    _clean_folio_text,
    _font,
    _make_copperplate_sketch,
    _make_paper,
    _resolve_artwork_sources,
    _ss01,
    _vignette,
    _wrap_text,
    render_clip,
)

def _make_book_page(pw: int, ph: int, seed: int, side: str) -> Image.Image:
    arr = _make_paper(pw, ph, seed=seed, grain_std=2.6).astype(np.float32)
    xs = np.linspace(0.0, 1.0, pw, dtype=np.float32)
    if side == "left":
        gutter = np.clip(1.0 - 0.30 * np.exp(-((1.0 - xs) / 0.085) ** 1.4), 0.65, 1.0)
    else:
        gutter = np.clip(1.0 - 0.30 * np.exp(-(xs / 0.085) ** 1.4), 0.65, 1.0)
    arr *= gutter[None, :, None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGB")


def _mount_minimal_artwork_page(page: Image.Image, rgb: np.ndarray, caption: str, *, as_sketch: bool = False, seed: int = 101) -> None:
    """Mount an artwork or sepia ink study cleanly — NO 'Fig. 1', NO 'STUDY PLATE', NO corner stamps."""
    pw, ph = page.size
    d = ImageDraw.Draw(page)
    if as_sketch:
        shown = np.clip(_make_copperplate_sketch(rgb, seed=seed, crosshatch=True), 0, 255).astype(np.uint8)
    else:
        arr = rgb.astype(np.float32)
        arr[..., 0] *= 0.98
        arr[..., 1] *= 0.955
        arr[..., 2] *= 0.90
        shown = np.clip(arr, 0, 255).astype(np.uint8)

    im = Image.fromarray(shown)
    max_w = pw - 150
    max_h = ph - 250
    scale = min(max_w / max(1, im.width), max_h / max(1, im.height))
    mw, mh = max(60, int(round(im.width * scale))), max(60, int(round(im.height * scale)))
    im = im.resize((mw, mh), Image.Resampling.LANCZOS)

    x0 = (pw - mw) // 2
    y0 = (ph - mh) // 2 - 22
    # Quiet paper shadow & delicate single sepia hairline frame (minimalist art-book feel)
    d.rectangle([x0 + 4, y0 + 5, x0 + mw + 4, y0 + mh + 5], fill=(198, 187, 168))
    page.paste(im, (x0, y0))
    d.rectangle([x0, y0, x0 + mw, y0 + mh], outline=(98, 84, 70), width=1)

    clean_cap = _clean_folio_text(caption)
    if clean_cap:
        f_cap = _font("ital", 24)
        cap_lines = _wrap_text(d, clean_cap, f_cap, max_w)[:2]
        cy = y0 + mh + 26
        for cl in cap_lines:
            tw = d.textlength(cl, font=f_cap)
            d.text(((pw - tw) / 2.0, cy), cl, font=f_cap, fill=INK_MID)
            cy += 32


def _draw_minimal_text_page(page: Image.Image, heading: str, subtitle: str, body: str) -> None:
    """Clean, generous minimalist book text page — NO folio numbers, NO archive stamps."""
    pw, ph = page.size
    d = ImageDraw.Draw(page)
    h_txt = _clean_folio_text(heading)
    s_txt = _clean_folio_text(subtitle)
    b_txt = _clean_folio_text(body)

    f_head = _font("med", 42)
    f_sub = _font("ital", 27)
    f_body = _font("reg", 26)

    x0 = 104
    y = 240
    if h_txt:
        for hl in _wrap_text(d, h_txt, f_head, pw - 208)[:3]:
            d.text((x0, y), hl, font=f_head, fill=INK)
            y += 54
        y += 14
        d.line([(x0, y), (x0 + 130, y)], fill=CRIMSON, width=2)
        y += 26
    if s_txt:
        for sl in _wrap_text(d, s_txt, f_sub, pw - 208)[:2]:
            d.text((x0, y), sl, font=f_sub, fill=INK_MID)
            y += 38
        y += 28
    if b_txt:
        for bl in _wrap_text(d, b_txt, f_body, pw - 208)[:6]:
            d.text((x0, y), bl, font=f_body, fill=INK)
            y += 42


def render_sketchbook_folio(ctx: AnimationContext) -> Path:
    """Render the sketchbook_folio open-book animation clip."""
    spec = ctx.spec
    duration_s = ctx.duration_s
    n_spreads = 3 if duration_s >= 18.0 else 2
    srcs = _resolve_artwork_sources(spec, ctx.main_image, ctx.pool_images, min_count=n_spreads, max_count=4)

    PW, PH = 740, 848
    BX0 = (W - 2 * PW) // 2
    BY0 = (H - PH) // 2
    SPINE_X = W // 2

    title = _clean_folio_text(spec.get("title"))
    subtitle = _clean_folio_text(spec.get("subtitle"))
    extra_lines = [_clean_folio_text(x) for x in (spec.get("lines") or []) if _clean_folio_text(x)]

    spreads: list[tuple[np.ndarray, np.ndarray]] = []
    # Spread 0: clean title/context left + hero sepia sketch right
    l0 = _make_book_page(PW, PH, seed=101, side="left")
    _draw_minimal_text_page(l0, title, subtitle, extra_lines[0] if extra_lines else "")
    r0 = _make_book_page(PW, PH, seed=102, side="right")
    _mount_minimal_artwork_page(r0, srcs[0][0], srcs[0][1] if srcs[0][1] != title else (subtitle or title), as_sketch=True, seed=102)
    spreads.append((np.asarray(l0, np.float32), np.asarray(r0, np.float32)))

    # Spread 1: ink study left + full warm artwork right
    src1 = srcs[1 % len(srcs)]
    l1 = _make_book_page(PW, PH, seed=103, side="left")
    _mount_minimal_artwork_page(l1, srcs[0][0], title, as_sketch=False, seed=103)
    r1 = _make_book_page(PW, PH, seed=104, side="right")
    _mount_minimal_artwork_page(r1, src1[0], src1[1] if src1[1] != title else subtitle, as_sketch=True, seed=104)
    spreads.append((np.asarray(l1, np.float32), np.asarray(r1, np.float32)))

    # Optional Spread 2 for longer narration spans
    if n_spreads == 3:
        src2 = srcs[2 % len(srcs)]
        l2 = _make_book_page(PW, PH, seed=105, side="left")
        _draw_minimal_text_page(l2, subtitle or title, "", extra_lines[1] if len(extra_lines) > 1 else "")
        r2 = _make_book_page(PW, PH, seed=106, side="right")
        _mount_minimal_artwork_page(r2, src2[0], src2[1], as_sketch=False, seed=106)
        spreads.append((np.asarray(l2, np.float32), np.asarray(r2, np.float32)))

    # Warm dark walnut studio desk + antique cloth-bound cover
    rng = np.random.default_rng(55)
    desk = np.full((H, W, 3), (42, 33, 26), dtype=np.float32)
    grain_x = cv2.resize(rng.normal(0.0, 2.8, (H // 6, max(4, W // 64), 1)).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    if grain_x.ndim == 2:
        grain_x = grain_x[..., None]
    desk = np.clip(desk + grain_x + rng.normal(0.0, 1.5, (H, W, 1)).astype(np.float32), 0, 255)
    pad = 24
    cv2.rectangle(desk, (BX0 - pad + 14, BY0 - pad + 18), (BX0 + 2 * PW + pad + 14, BY0 + PH + pad + 18), (12, 9, 7), -1)
    desk = cv2.GaussianBlur(desk, (31, 31), 12)
    # Cloth-bound cover
    cv2.rectangle(desk, (BX0 - pad, BY0 - pad), (BX0 + 2 * PW + pad, BY0 + PH + pad), (74, 56, 44), -1)
    cv2.rectangle(desk, (BX0 - pad + 5, BY0 - pad + 5), (BX0 + 2 * PW + pad - 5, BY0 + PH + pad - 5), (102, 79, 62), 2)
    # Fanned cream page edges beneath the open book
    for k in range(4, 0, -1):
        c = 212 - k * 9
        cv2.rectangle(desk, (BX0 - k * 3, BY0 + k * 2), (BX0 + 2 * PW + k * 3, BY0 + PH + k * 2), (c, c - 10, c - 26), 1)

    vig = _vignette(strength=0.28, floor=0.66)
    leaf_mask_full = np.full((PH, PW), 255, dtype=np.uint8)
    turn_windows = [(0.36, 0.58)] if n_spreads == 2 else [(0.26, 0.41), (0.61, 0.76)]

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        frame = desk.copy()
        cur_idx = 0
        active_turn: tuple[int, float] | None = None
        for idx, (a, b) in enumerate(turn_windows):
            if u >= b:
                cur_idx = idx + 1
            elif u > a:
                active_turn = (idx, _ss01(u, a, b))
                cur_idx = idx
                break

        if active_turn is None:
            left_p, right_p = spreads[cur_idx]
            frame[BY0:BY0 + PH, BX0:SPINE_X] = left_p
            frame[BY0:BY0 + PH, SPINE_X:SPINE_X + PW] = right_p
        else:
            s_idx, turn = active_turn
            l_cur, r_cur = spreads[s_idx]
            l_nxt, r_nxt = spreads[s_idx + 1]
            frame[BY0:BY0 + PH, BX0:SPINE_X] = l_cur
            frame[BY0:BY0 + PH, SPINE_X:SPINE_X + PW] = r_nxt

            ang = turn * math.pi
            cos_a = math.cos(ang)
            lift = math.sin(ang)
            if turn <= 0.5:
                w_cur = max(2, int(round(PW * cos_a)))
                src_pts = np.float32([[0, 0], [PW, 0], [PW, PH], [0, PH]])
                dst_pts = np.float32([
                    [SPINE_X, BY0],
                    [SPINE_X + w_cur, BY0 - int(48 * lift)],
                    [SPINE_X + w_cur, BY0 + PH + int(22 * lift)],
                    [SPINE_X, BY0 + PH],
                ])
                leaf_src = r_cur * (1.0 - 0.14 * lift)
                sh_w = int(115 * lift)
                if sh_w > 2:
                    sx0 = SPINE_X + w_cur
                    sx1 = min(SPINE_X + PW, sx0 + sh_w)
                    if sx1 > sx0:
                        frame[BY0:BY0 + PH, sx0:sx1] *= np.linspace(0.58, 1.0, sx1 - sx0, dtype=np.float32)[None, :, None]
            else:
                w_cur = max(2, int(round(PW * (-cos_a))))
                src_pts = np.float32([[0, 0], [PW, 0], [PW, PH], [0, PH]])
                dst_pts = np.float32([
                    [SPINE_X - w_cur, BY0 - int(48 * lift)],
                    [SPINE_X, BY0],
                    [SPINE_X, BY0 + PH],
                    [SPINE_X - w_cur, BY0 + PH + int(22 * lift)],
                ])
                leaf_src = l_nxt * (1.0 - 0.14 * lift)
                sh_w = int(115 * lift)
                if sh_w > 2:
                    sx1 = SPINE_X - w_cur
                    sx0 = max(BX0, sx1 - sh_w)
                    if sx1 > sx0:
                        frame[BY0:BY0 + PH, sx0:sx1] *= np.linspace(1.0, 0.58, sx1 - sx0, dtype=np.float32)[None, :, None]

            Hmat = cv2.getPerspectiveTransform(src_pts, dst_pts)
            warped = cv2.warpPerspective(leaf_src, Hmat, (W, H), flags=cv2.INTER_LINEAR)
            mask = cv2.warpPerspective(leaf_mask_full, Hmat, (W, H), flags=cv2.INTER_LINEAR)
            am = (mask.astype(np.float32) / 255.0)[..., None]
            frame = frame * (1.0 - am) + warped * am

        # Center spine crease hairline
        frame[BY0:BY0 + PH, SPINE_X - 1:SPINE_X + 2] *= 0.65

        # Gentle slow push-in
        zoom = 0.99 + 0.045 * _ss01(u, 0.0, 1.0)
        M = cv2.getRotationMatrix2D((W / 2.0, H / 2.0), 0.0, zoom)
        return cv2.warpAffine(frame, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    return render_clip(ctx, frame_fn, vignette=vig, fade_max_s=0.45, fade_share=0.15)



def _render_sketchbook_folio(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    project_dir: Path | None = None,
) -> Path:
    return render_sketchbook_folio(
        AnimationContext(
            spec=spec,
            duration_s=duration_s,
            out_path=Path(out_path),
            project_dir=Path(project_dir) if project_dir is not None else Path(out_path).parent,
            main_image=main_image,
            pool_images=pool_images,
        )
    )
