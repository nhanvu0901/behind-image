"""Illuminated paper-theatre story explainer animation renderer."""
from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .common import (
    AnimationContext,
    H,
    INK,
    PAPER,
    W,
    _centered_tracked,
    _clean_text,
    _cover_resize,
    _font,
    _load_rgb,
    _make_copperplate_sketch,
    _make_paper,
    _make_varied_crops,
    _ss01,
    _vignette,
    clamp_duration,
    render_clip,
)
from .story_plates import (
    add_radial_glow,
    beats_of,
    composite_rgba,
    cubic_bezier,
    draw_contact_shadow,
    draw_manuscript_border,
    ease_in_cubic,
    ease_out_back,
    ease_out_cubic,
    extract_clean_rgba,
    generate_story_plates,
    lerp,
    load_rgba_image,
    make_medallion_rgba,
    make_procedural_emblem,
    split_sprite_sheet,
)

_STAGE_W, _STAGE_H = 2160, 1215


def _make_offline_backdrop(ctx: AnimationContext) -> np.ndarray:
    """Synthesize a warm illuminated paper-theatre stage backdrop without external models."""
    main_rgb = _load_rgb(ctx.main_image)
    if main_rgb is None and ctx.pool_images:
        for p in ctx.pool_images:
            main_rgb = _load_rgb(p)
            if main_rgb is not None:
                break

    if main_rgb is not None:
        base = _cover_resize(main_rgb, _STAGE_W, _STAGE_H, focus_x=0.5, focus_y=0.45).astype(np.float32)
        base = cv2.GaussianBlur(base, (19, 19), 5.5)
        # Warm theatrical lantern grading: soft candlelit umber walls, lighter stage center.
        base = base * np.array([0.74, 0.62, 0.48], dtype=np.float32)[None, None, :]
    else:
        base = _make_paper(_STAGE_W, _STAGE_H, seed=41, grain_std=3.4).astype(np.float32)
        yy, xx = np.mgrid[0:_STAGE_H, 0:_STAGE_W].astype(np.float32)
        grad = np.clip(yy / _STAGE_H, 0.0, 1.0)[..., None]
        top_col = np.array([62.0, 44.0, 32.0], dtype=np.float32)
        bot_col = np.array([128.0, 96.0, 68.0], dtype=np.float32)
        base = top_col * (1.0 - grad) + bot_col * grad + (base - np.array(PAPER, dtype=np.float32)) * 0.45

    # Paint subtle paper-theatre proscenium arch + stage floor plank line so the stage always reads grounded.
    ov = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(ov, "RGBA")
    floor_y = int(_STAGE_H * 0.77)
    d.rectangle([0, floor_y, _STAGE_W, _STAGE_H], fill=(56, 40, 28, 130))
    d.line([(0, floor_y), (_STAGE_W, floor_y)], fill=(198, 158, 86, 120), width=4)
    # Soft side curtains/wings framing the illuminated center.
    d.polygon([(0, 0), (260, 0), (190, floor_y), (0, _STAGE_H)], fill=(34, 22, 16, 175))
    d.polygon([(_STAGE_W, 0), (_STAGE_W - 260, 0), (_STAGE_W - 190, floor_y), (_STAGE_W, _STAGE_H)], fill=(34, 22, 16, 175))
    # Overhead scalloped arch silhouette.
    d.rectangle([0, 0, _STAGE_W, 92], fill=(32, 21, 15, 165))
    d.arc([160, 30, _STAGE_W - 160, 420], start=180, end=360, fill=(208, 168, 76, 125), width=5)
    return np.asarray(ov, dtype=np.float32)


def _make_offline_sprites(ctx: AnimationContext) -> list[np.ndarray]:
    """Create copperplate paper-cutout sprites from project images (or procedural emblems)."""
    sources: list[np.ndarray] = []
    if ctx.pool_images:
        for p in ctx.pool_images:
            rgb = _load_rgb(p)
            if rgb is not None:
                sources.append(rgb)
            if len(sources) >= 4:
                break
    if not sources:
        main_rgb = _load_rgb(ctx.main_image)
        if main_rgb is not None:
            sources = _make_varied_crops(main_rgb, 4)

    sprites: list[np.ndarray] = []
    for idx, src in enumerate(sources[:4]):
        med = make_medallion_rgba(src, size=360, seed=53 + idx * 11, gold_ring=True, slate_wash=0.12)
        sprites.append(med)
    while len(sprites) < 4:
        kind = ("seal", "arch", "coin", "seal")[len(sprites) % 4]
        sprites.append(make_procedural_emblem(kind=kind, size=340))
    return sprites


def _fit_sprite_height(rgba: np.ndarray, target_h: float) -> np.ndarray:
    """Resize sprite preserving aspect ratio so its height matches ``target_h``."""
    sh, sw = rgba.shape[:2]
    if sh < 1 or sw < 1:
        return rgba
    scale = target_h / float(sh)
    nw = max(16, int(round(sw * scale)))
    nh = max(16, int(round(sh * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    return cv2.resize(rgba, (nw, nh), interpolation=interp)


def _load_theatre_assets(ctx: AnimationContext) -> tuple[np.ndarray, list[np.ndarray]]:
    """Resolve stage backdrop and 3-4 cutout sprites from plates, agy, or offline synthesis."""
    bg_rgb: np.ndarray | None = None
    sprites: list[np.ndarray] = []

    if ctx.plates:
        plate_paths: list[Path] = []
        for p in ctx.plates:
            if p is None:
                continue
            cp = Path(p)
            try:
                if cp.is_file():
                    plate_paths.append(cp)
            except OSError:
                continue
        if plate_paths:
            bg_rgb = _load_rgb(plate_paths[0])
            rest = plate_paths[1:]
            if len(rest) == 1:
                sheet = _load_rgb(rest[0])
                if sheet is not None:
                    sprites = split_sprite_sheet(sheet, max_sprites=4)
            elif len(rest) >= 2:
                for p in rest[:4]:
                    rgba = load_rgba_image(p)
                    if rgba is not None:
                        if rgba[..., 3].min() >= 250:
                            rgba = extract_clean_rgba(rgba[..., :3])
                        sprites.append(rgba)
        if bg_rgb is not None and sprites:
            bg_f = _cover_resize(bg_rgb, _STAGE_W, _STAGE_H, focus_x=0.5, focus_y=0.5).astype(np.float32)
            while len(sprites) < 4:
                sprites.append(sprites[len(sprites) % len(sprites)])
            return bg_f, sprites[:4]

    if ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
        beats = beats_of(ctx.spec)
        beats_hint = "; ".join(beats[:4])
        with tempfile.TemporaryDirectory(prefix="bti-theatre-", ignore_cleanup_errors=True) as td:
            generated = generate_story_plates(
                ctx.spec,
                "illuminated_theatre",
                [
                    (
                        "bg",
                        "16:9 illuminated medieval paper-theatre stage backdrop in rich warm gouache, "
                        "lantern/hearth glow, atmospheric architectural depth matching the scene and beats "
                        f"({beats_hint}). NO characters, NO people, NO text, NO borders.",
                    ),
                    (
                        "sheet",
                        "1:1 sprite sheet on a PURE SOLID FLAT WHITE (#FFFFFF) background containing "
                        "4 cleanly separated hand-painted gouache & sepia-ink story characters/props "
                        f"arranged in a spacious 2x2 grid with generous white gutters matching: {beats_hint}. "
                        "NO overlapping shapes, NO ground shadows, NO text, NO labels.",
                    ),
                ],
                Path(td),
            )
            gen_bg = _load_rgb(generated.get("bg")) if generated.get("bg") else None
            gen_sheet = _load_rgb(generated.get("sheet")) if generated.get("sheet") else None
            gen_sprites = split_sprite_sheet(gen_sheet, max_sprites=4) if gen_sheet is not None else []
        if gen_bg is None or not gen_sprites:
            raise RuntimeError("illuminated_theatre could not generate required story plates (bg + sheet)")
        bg_f = _cover_resize(gen_bg, _STAGE_W, _STAGE_H, focus_x=0.5, focus_y=0.5).astype(np.float32)
        while len(gen_sprites) < 4:
            gen_sprites.append(gen_sprites[len(gen_sprites) % len(gen_sprites)])
        return bg_f, gen_sprites[:4]

    # Offline deterministic synthesis for tests and non-model runs.
    first_plate = Path(ctx.plates[0]) if (ctx.plates and ctx.plates[0] is not None) else None
    try:
        first_rgb = _load_rgb(first_plate) if (first_plate is not None and first_plate.is_file()) else None
    except OSError:
        first_rgb = None
    bg_f = _cover_resize(first_rgb, _STAGE_W, _STAGE_H).astype(np.float32) if first_rgb is not None else _make_offline_backdrop(ctx)
    return bg_f, _make_offline_sprites(ctx)


def _draw_swirl_wipe(canvas: np.ndarray, u: float) -> None:
    """Sweeping intertwined antique-gold Bézier manuscript ribbons across the frame."""
    if u <= 0.0 or u >= 1.0:
        return
    env = math.sin(u * math.pi) ** 0.65
    overlay = canvas.copy()
    paths = [
        ((-180.0, 920.0), (420.0, 180.0), (1380.0, 980.0), (2120.0, 190.0), 22.0, (245.0, 206.0, 104.0)),
        ((-220.0, 740.0), (540.0, 90.0), (1260.0, 860.0), (2100.0, 340.0), 12.0, (255.0, 238.0, 168.0)),
        ((-140.0, 1030.0), (620.0, 360.0), (1340.0, 1060.0), (2140.0, 110.0), 10.0, (186.0, 132.0, 42.0)),
    ]
    head = max(0.0, min(1.0, u * 1.25))
    tail = max(0.0, min(1.0, u * 1.25 - 0.52))
    for p0, p1, p2, p3, thick, col in paths:
        pts = [cubic_bezier(p0, p1, p2, p3, tail + (head - tail) * (k / 90.0)) for k in range(91)]
        arr = np.array([[int(round(px)), int(round(py))] for px, py in pts], dtype=np.int32).reshape(-1, 1, 2)
        cv2.polylines(overlay, [arr], False, (96.0, 62.0, 16.0), int(thick + 10), cv2.LINE_AA)
        cv2.polylines(overlay, [arr], False, col, int(thick), cv2.LINE_AA)
        cv2.polylines(overlay, [arr], False, (255.0, 248.0, 212.0), max(2, int(thick * 0.30)), cv2.LINE_AA)
        for k in range(20):
            s = tail + (head - tail) * (k / 19.0)
            if 0.02 < s < 0.98:
                pt = cubic_bezier(p0, p1, p2, p3, s)
                jx = math.sin(k * 7.3 + u * 24.0) * 42.0
                jy = math.cos(k * 5.9 + u * 19.0) * 36.0
                r = 6.0 + 10.0 * abs(math.sin(k * 3.1 + u * 14.0))
                add_radial_glow(overlay, pt[0] + jx, pt[1] + jy, r * 2.2, (255.0, 226.0, 128.0), 0.52 * env)
    canvas[:] = canvas * (1.0 - 0.88 * env) + overlay * (0.88 * env)


def _draw_gold_trail_mark(canvas: np.ndarray, cx: float, cy: float, scale: float, alpha: float) -> None:
    """Embossed glowing gold diamond-star imprint marking story progression across the stage floor."""
    if alpha <= 0.01:
        return
    add_radial_glow(canvas, cx, cy, 34.0 * scale, (255.0, 198.0, 82.0), 0.38 * alpha)
    ov = canvas.copy()
    rx, ry = 18.0 * scale, 10.0 * scale
    pts = np.array(
        [[cx, cy - ry], [cx + rx, cy], [cx, cy + ry], [cx - rx, cy]],
        dtype=np.int32,
    ).reshape(-1, 1, 2)
    cv2.fillPoly(ov, [pts], (236.0, 192.0, 82.0), cv2.LINE_AA)
    cv2.polylines(ov, [pts], True, (108.0, 74.0, 24.0), 2, cv2.LINE_AA)
    cv2.circle(ov, (int(round(cx)), int(round(cy))), max(2, int(round(4.0 * scale))), (255.0, 244.0, 190.0), -1, cv2.LINE_AA)
    canvas[:] = canvas * (1.0 - alpha) + ov * alpha


def render_illuminated_theatre(ctx: AnimationContext) -> Path:
    """Render a 3-act illuminated paper-theatre story explainer scaled to ``ctx.duration_s``."""
    dur = clamp_duration(ctx.duration_s)
    bg_base, raw_sprites = _load_theatre_assets(ctx)

    # Dark warm bokeh plate for Act II heroic close-up.
    bg_cu = cv2.resize(bg_base, (2048, 1152), interpolation=cv2.INTER_CUBIC)
    bg_cu = cv2.GaussianBlur(bg_cu, (35, 35), 11.0)
    bg_cu = bg_cu * np.array([0.46, 0.36, 0.28], dtype=np.float32)[None, None, :]

    # Normalize the 4 stage actors/props to balanced visual heights.
    hero = _fit_sprite_height(raw_sprites[0], 430.0)
    subject = _fit_sprite_height(raw_sprites[1], 395.0)
    companion = _fit_sprite_height(raw_sprites[2], 355.0)
    payoff = _fit_sprite_height(raw_sprites[3], 370.0)
    hero_cu = _fit_sprite_height(raw_sprites[0], 640.0)
    payoff_cu = _fit_sprite_height(raw_sprites[3], 420.0)

    vig_theatre = _vignette(W, H, strength=0.34, floor=0.58)
    vig_closeup = _vignette(W, H, strength=0.54, floor=0.34)

    # Pre-render subtle English title card overlay for Act III.
    title_text = _clean_text(ctx.spec.get("title"), "")
    title_rgba: np.ndarray | None = None
    if title_text:
        im_t = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dt = ImageDraw.Draw(im_t, "RGBA")
        fnt = _font("ital", 34)
        # Soft dark drop behind text so title always reads legibly over warm theatre backdrops.
        _centered_tracked(dt, title_text, fnt, W * 0.5 + 1.5, 983.5, (24, 16, 10, 195), track=0.6)
        _centered_tracked(dt, title_text, fnt, W * 0.5, 982.0, (248, 232, 192, 238), track=0.6)
        title_rgba = np.asarray(im_t, dtype=np.uint8)

    # Deterministic rising embers and doorway dust motes.
    rng = np.random.default_rng(101)
    n_embers = 44
    e_phase = rng.uniform(0.0, 1.0, n_embers)
    e_speed = rng.uniform(0.22, 0.50, n_embers)
    e_xoff = rng.uniform(-85.0, 95.0, n_embers)
    e_sway = rng.uniform(14.0, 38.0, n_embers)
    e_freq = rng.uniform(1.4, 3.2, n_embers)
    e_size = rng.uniform(1.8, 4.4, n_embers)
    e_col_t = rng.uniform(0.0, 1.0, n_embers)

    n_motes = 26
    m_x = rng.uniform(760.0, 1340.0, n_motes)
    m_y = rng.uniform(220.0, 720.0, n_motes)
    m_ph = rng.uniform(0.0, math.tau, n_motes)
    m_r = rng.uniform(1.6, 3.4, n_motes)

    # Two proportional Act II impact moments.
    hit1_u, hit2_u = 0.47, 0.56
    hit1_t, hit2_t = hit1_u * dur, hit2_u * dur

    def make_burst(seed: int, t0: float, n: int = 44):
        rg = np.random.default_rng(seed)
        sparks = []
        for _ in range(n):
            ang = rg.uniform(-math.pi * 0.78, math.pi * 0.22)
            spd = rg.uniform(320.0, 1080.0)
            life = rg.uniform(0.45, 1.15)
            sz = rg.uniform(2.5, 5.5)
            warm = rg.uniform(0.0, 1.0)
            sparks.append((t0, math.cos(ang) * spd, math.sin(ang) * spd - rg.uniform(70, 260), life, sz, warm))
        return sparks

    burst_sparks = make_burst(701, hit1_t, 44) + make_burst(702, hit2_t, 48)

    def draw_dust_puffs(
        canvas: np.ndarray,
        t: float,
        origin_x: float,
        origin_y: float,
        start_u: float,
        end_u: float,
        seed: int,
        count: int = 10,
        spread_x: float = 160.0,
    ) -> None:
        start_t, end_t = start_u * dur, end_u * dur
        if t < start_t or t > end_t + 1.2:
            return
        rg = np.random.default_rng(seed)
        for i in range(count):
            birth = start_t + (end_t - start_t) * (i / max(1, count - 1))
            age = t - birth
            life = rg.uniform(0.55, 1.05)
            a_vx, b_vx = -spread_x * 0.65, spread_x * 0.95
            vx = rg.uniform(min(a_vx, b_vx), max(a_vx, b_vx))
            vy = rg.uniform(-52.0, -18.0)
            r0 = rg.uniform(16.0, 30.0)
            if 0.0 <= age <= life:
                pu = age / life
                px = origin_x + vx * pu
                py = origin_y + vy * (pu ** 0.7)
                rad = r0 * (1.0 + pu * 2.0)
                op = (1.0 - pu) ** 2 * 0.32
                add_radial_glow(canvas, px, py, rad, (226.0, 198.0, 152.0), op)

    def render_wide_stage(t: float, u: float) -> np.ndarray:
        if u < 0.40:
            cam_zoom = lerp(1.00, 1.06, _ss01(u, 0.0, 0.28))
            cam_cx = lerp(1080.0, 1055.0, _ss01(u, 0.08, 0.28))
            cam_cy = lerp(608.0, 598.0, _ss01(u, 0.0, 0.28))
        else:
            cam_zoom = lerp(1.05, 1.00, _ss01(u, 0.68, 0.98))
            cam_cx = lerp(1065.0, 1085.0, _ss01(u, 0.68, 0.98))
            cam_cy = lerp(600.0, 608.0, _ss01(u, 0.68, 0.98))

        crop_w, crop_h = W / cam_zoom, H / cam_zoom
        x0 = max(0.0, min(bg_base.shape[1] - crop_w, cam_cx - crop_w * 0.5))
        y0 = max(0.0, min(bg_base.shape[0] - crop_h, cam_cy - crop_h * 0.5))
        M = np.array([[cam_zoom, 0.0, -x0 * cam_zoom], [0.0, cam_zoom, -y0 * cam_zoom]], dtype=np.float32)
        frame = cv2.warpAffine(bg_base, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)

        hx, hy = (580.0 - x0) * cam_zoom, (695.0 - y0) * cam_zoom
        flicker = 1.0 + 0.16 * math.sin(t * 7.3) + 0.10 * math.sin(t * 13.1 + 1.2) + 0.06 * math.cos(t * 21.7)
        add_radial_glow(frame, hx, hy, 250.0 * cam_zoom, (255.0, 136.0, 38.0), 0.34 * flicker)
        add_radial_glow(frame, hx, hy - 14.0, 120.0 * cam_zoom, (255.0, 210.0, 96.0), 0.30 * flicker)
        add_radial_glow(frame, hx + 115.0, hy + 205.0, 300.0 * cam_zoom, (255.0, 148.0, 48.0), 0.13 * flicker)

        for i in range(n_motes):
            mx = m_x[i] + math.sin(t * 0.55 + m_ph[i]) * 26.0
            my = m_y[i] + math.cos(t * 0.42 + m_ph[i] * 1.3) * 18.0
            al = 0.22 + 0.18 * math.sin(t * 1.4 + m_ph[i])
            add_radial_glow(frame, mx, my, m_r[i] * 2.6, (255.0, 244.0, 206.0), al)

        # Act III glowing gold trail marks across the open stage floor.
        if u >= 0.76:
            marks = [
                (890.0, 916.0, 1.06, 0.78),
                (1035.0, 910.0, 1.03, 0.81),
                (1180.0, 905.0, 1.00, 0.84),
                (1325.0, 900.0, 0.97, 0.87),
            ]
            for mx, my, msc, mu in marks:
                if u >= mu:
                    a_mark = _ss01(u, mu, mu + 0.03)
                    shimmer = 0.85 + 0.15 * math.sin(t * 4.5 + mu * 10.0)
                    _draw_gold_trail_mark(frame, mx, my, msc, a_mark * shimmer)

        if u < 0.40:
            # ACT I: Protagonist enters left, dynamic subject enters right-center, companion hops into foreground.
            el_x = lerp(520.0, 690.0, ease_out_cubic(_ss01(u, 0.04, 0.24)))
            el_bob = math.sin(t * 2.6) * 3.0
            el_tilt = -3.0 * math.sin(_ss01(u, 0.04, 0.24) * math.pi)
            el_foot_y = 885.0

            sb_in = _ss01(u, 0.08, 0.22)
            sb_x = lerp(1960.0, 1085.0, ease_out_cubic(sb_in))
            sb_bounce = abs(math.sin((u - 0.08) * 30.0)) * 24.0 * (1.0 - sb_in * 0.6) if sb_in > 0 else 0.0
            sb_tilt = 5.5 * math.sin(t * 5.2) * (0.4 + 0.6 * sb_in)
            sb_foot_y = 888.0 - sb_bounce

            cp_u = _ss01(u, 0.18, 0.30)
            cp_x = lerp(1365.0, 1480.0, ease_out_cubic(cp_u))
            cp_hop = math.sin(cp_u * math.pi) * 48.0
            cp_foot_y = lerp(935.0, 945.0, cp_u) - cp_hop
            cp_tilt = -10.0 * math.sin(min(1.0, cp_u * 1.15) * math.pi) + math.sin(t * 3.0) * 1.2

            draw_contact_shadow(frame, el_x, el_foot_y + 8, 118.0, 20.0, 0.44)
            if sb_in > 0.01:
                draw_contact_shadow(frame, sb_x, 898.0, 138.0, 22.0, 0.40 * min(1.0, sb_in * 1.5))
            draw_contact_shadow(frame, cp_x, 954.0, 94.0 * (1.0 - cp_hop / 240.0), 16.0, 0.36 * (1.0 - cp_hop / 220.0))

            draw_dust_puffs(frame, t, 1320.0, 890.0, 0.10, 0.20, 301, count=12, spread_x=200.0)
            draw_dust_puffs(frame, t, 1085.0, 892.0, 0.19, 0.28, 302, count=8, spread_x=160.0)

            if sb_in > 0.01:
                composite_rgba(frame, subject, sb_x, sb_foot_y - subject.shape[0] * 0.5, angle_deg=sb_tilt)
            composite_rgba(frame, hero, el_x, el_foot_y - hero.shape[0] * 0.5 + el_bob, angle_deg=el_tilt)
            composite_rgba(frame, companion, cp_x, cp_foot_y - companion.shape[0] * 0.5, angle_deg=cp_tilt)
        else:
            # ACT III: Resolution glide — hero calmly anchors left, transformed payoff glides across stage!
            el_x = 670.0
            el_foot_y = 885.0
            el_bob = math.sin(t * 2.3) * 2.0

            cp_x = 1480.0
            cp_foot_y = 945.0
            cp_lean = lerp(-4.0, 6.0, _ss01(u, 0.68, 0.78)) + math.sin(t * 2.0) * 1.0

            settle_u = _ss01(u, 0.66, 0.73)
            glide_u = _ss01(u, 0.76, 0.96)
            glide_pos = 0.35 * glide_u + 0.65 * (glide_u ** 1.45)
            pf_x = lerp(1070.0, 1780.0, glide_pos)
            pf_drop = (1.0 - ease_out_back(settle_u, 0.9)) * -26.0
            pf_arc = abs(math.sin((glide_u) * math.pi * 4.0)) * 28.0 * min(1.0, glide_u * 3.0) if glide_u > 0 else 0.0
            pf_tilt = math.cos(glide_u * math.pi * 4.0) * 4.5 if glide_u > 0 else math.sin(t * 2.0) * 0.9
            pf_foot_y = 882.0 + pf_drop - pf_arc

            draw_contact_shadow(frame, el_x, el_foot_y + 8, 118.0, 20.0, 0.44)
            draw_contact_shadow(frame, cp_x, cp_foot_y + 8, 94.0, 16.0, 0.36)
            draw_contact_shadow(frame, pf_x, 892.0, 130.0 * (1.0 - pf_arc / 240.0), 20.0, 0.40 * (1.0 - pf_arc / 200.0))

            draw_dust_puffs(frame, t, 1080.0, 886.0, 0.77, 0.87, 401, count=10, spread_x=-170.0)
            composite_rgba(frame, payoff, pf_x, pf_foot_y - payoff.shape[0] * 0.5, angle_deg=pf_tilt)
            composite_rgba(frame, hero, el_x, el_foot_y - hero.shape[0] * 0.5 + el_bob, angle_deg=0.0)
            composite_rgba(frame, companion, cp_x, cp_foot_y - companion.shape[0] * 0.5, angle_deg=cp_lean)

        # Continuous hearth embers drifting upward.
        for i in range(n_embers):
            p = (e_phase[i] + t * e_speed[i]) % 1.0
            ex = hx + e_xoff[i] + math.sin(t * e_freq[i] + e_phase[i] * 12.0) * e_sway[i] * (0.4 + p)
            ey = hy - p * 440.0
            alpha_e = math.sin(p * math.pi) * (0.85 if p < 0.7 else 0.55)
            col = (255.0, 165.0 + 75.0 * e_col_t[i], 55.0 + 85.0 * e_col_t[i])
            add_radial_glow(frame, ex, ey, e_size[i] * 3.8, col, 0.56 * alpha_e)
            cv2.circle(frame, (int(round(ex)), int(round(ey))), max(1, int(round(e_size[i] * 0.55))), (255.0, 244.0, 200.0), -1, cv2.LINE_AA)

        return frame * vig_theatre

    def render_closeup(t: float, u: float) -> np.ndarray:
        sx, sy = 0.0, 0.0
        flash_amt = 0.0
        pulse_sc = 1.0
        for t_hit in (hit1_t, hit2_t):
            dt = t - t_hit
            if 0.0 <= dt <= 0.48:
                damp = math.exp(-dt * 11.0)
                sx += math.sin(dt * 86.0) * 10.5 * damp
                sy += math.cos(dt * 74.0) * 8.0 * damp
                pulse_sc += 0.06 * math.exp(-dt * 9.0)
            if -0.02 <= dt <= 0.52:
                flash_amt = max(flash_amt, math.exp(-max(0.0, dt) * 7.5))

        cu_zoom = 1.0 + 0.04 * math.sin(_ss01(u, 0.37, 0.66) * math.pi * 0.85)
        cw_s, ch_s = W / cu_zoom, H / cu_zoom
        x0 = (bg_cu.shape[1] - cw_s) * 0.5 + sx
        y0 = (bg_cu.shape[0] - ch_s) * 0.5 + sy
        M = np.array([[cu_zoom, 0.0, -x0 * cu_zoom], [0.0, cu_zoom, -y0 * cu_zoom]], dtype=np.float32)
        frame = cv2.warpAffine(bg_cu, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)

        flicker = 1.0 + 0.14 * math.sin(t * 7.8) + 0.08 * math.cos(t * 15.2)
        add_radial_glow(frame, 360.0 + sx, 720.0 + sy, 760.0, (255.0, 122.0, 28.0), 0.34 * flicker)

        hero_cx, hero_cy = 720.0 + sx * 0.35, 560.0 + sy * 0.35
        focus_cx, focus_cy = 1175.0 + sx * 0.25, 590.0 + sy * 0.25

        # Subtle rhythmic anticipation tilt toward focal emblem before each impact.
        hero_tilt = 0.0
        for hu in (hit1_u, hit2_u):
            du = u - hu
            if -0.04 <= du < 0.0:
                hero_tilt -= 7.0 * _ss01(du, -0.04, -0.008)
            elif 0.0 <= du < 0.02:
                hero_tilt += 8.0 * ease_in_cubic(1.0 - du / 0.02)

        add_radial_glow(frame, hero_cx, hero_cy - 120.0, 280.0, (255.0, 212.0, 112.0), 0.26 + 0.06 * math.sin(t * 2.8))
        add_radial_glow(frame, focus_cx, focus_cy, 250.0, (255.0, 192.0, 68.0), 0.30 + 0.12 * math.sin(t * 5.0))

        composite_rgba(frame, hero_cu, hero_cx, hero_cy, scale=1.0 + 0.02 * math.sin(t * 2.2), angle_deg=hero_tilt)
        composite_rgba(frame, payoff_cu, focus_cx, focus_cy, scale=pulse_sc, angle_deg=math.sin(t * 1.9) * 2.0)

        if flash_amt > 0.01:
            add_radial_glow(frame, focus_cx, focus_cy, 230.0 * (0.65 + 0.40 * (1.0 - flash_amt)), (255.0, 186.0, 64.0), 0.72 * flash_amt)
            add_radial_glow(frame, focus_cx, focus_cy, 92.0, (255.0, 242.0, 185.0), 0.66 * flash_amt)

        for t_hit in (hit1_t, hit2_t):
            dt = t - t_hit
            if 0.0 <= dt <= 0.58:
                ru = dt / 0.58
                rad = int(34 + 265 * ease_out_cubic(ru))
                ov = frame.copy()
                cv2.circle(ov, (int(focus_cx), int(focus_cy)), rad, (255.0, 208.0, 92.0), max(1, int(7 * (1.0 - ru))), cv2.LINE_AA)
                al = (1.0 - ru) ** 1.4 * 0.62
                frame[:] = frame * (1.0 - al) + ov * al

        for t0, vx, vy, life, sz, warm in burst_sparks:
            age = t - t0
            if 0.0 <= age <= life:
                su = age / life
                g = 720.0
                px = focus_cx + vx * age
                py = focus_cy - 10.0 + vy * age + 0.5 * g * age * age
                dt_prev = max(0.0, age - 0.032)
                px0 = focus_cx + vx * dt_prev
                py0 = focus_cy - 10.0 + vy * dt_prev + 0.5 * g * dt_prev * dt_prev
                op = (1.0 - su) ** 0.85
                col = (255.0, lerp(240.0, 128.0, su * 0.8 + warm * 0.2), lerp(185.0, 24.0, su))
                add_radial_glow(frame, px, py, sz * 4.5, col, 0.50 * op)
                cv2.line(frame, (int(px0), int(py0)), (int(px), int(py)), col, max(1, int(sz * 0.85)), cv2.LINE_AA)
                cv2.circle(frame, (int(px), int(py)), max(1, int(sz * 0.65)), (255.0, 250.0, 224.0), -1, cv2.LINE_AA)

        for i in range(22):
            p = (e_phase[i] + t * e_speed[i] * 0.9) % 1.0
            ex = 200.0 + i * 74.0 + math.sin(t * e_freq[i] + i) * 40.0
            ey = 1120.0 - p * 1180.0
            add_radial_glow(frame, ex, ey, 11.0, (255.0, 178.0, 62.0), 0.34 * math.sin(p * math.pi))

        return frame * vig_closeup

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        if u < 0.365:
            frame = render_wide_stage(t, u)
        elif u < 0.380:
            a = _ss01(u, 0.365, 0.380)
            frame = render_wide_stage(t, u) * (1.0 - a) + render_closeup(t, u) * a
        elif u < 0.650:
            frame = render_closeup(t, u)
        elif u < 0.665:
            a = _ss01(u, 0.650, 0.665)
            frame = render_closeup(t, u) * (1.0 - a) + render_wide_stage(t, u) * a
        else:
            frame = render_wide_stage(t, u)

        if 0.33 <= u <= 0.41:
            _draw_swirl_wipe(frame, (u - 0.33) / 0.08)
        elif 0.62 <= u <= 0.70:
            _draw_swirl_wipe(frame, 1.0 - (u - 0.62) / 0.08)

        border_a = lerp(0.18, 0.88, _ss01(u, 0.88, 0.98))
        draw_manuscript_border(frame, border_a, gold_rgb=(208.0, 168.0, 74.0), ink_rgb=(48.0, 34.0, 22.0), margin=26)

        if title_rgba is not None:
            ta = _ss01(u, 0.78, 0.86)
            if ta > 0.005:
                a = (title_rgba[..., 3:4].astype(np.float32) / 255.0) * ta
                frame = frame * (1.0 - a) + title_rgba[..., :3].astype(np.float32) * a

        return frame

    return render_clip(ctx, frame_fn)
