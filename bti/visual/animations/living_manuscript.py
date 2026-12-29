"""Living illuminated manuscript story explainer animation renderer."""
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
    W,
    _centered_tracked,
    _clean_text,
    _font,
    _load_rgb,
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
    draw_gold_ribbon,
    draw_manuscript_border,
    ease_out_back,
    ease_out_cubic,
    extract_clean_rgba,
    generate_story_plates,
    ink_reveal_rgba,
    lerp,
    load_rgba_image,
    make_ink_line_layer,
    make_medallion_rgba,
    make_procedural_emblem,
    split_sprite_sheet,
)


def _fit_sprite_height(rgba: np.ndarray, target_h: float) -> np.ndarray:
    sh, sw = rgba.shape[:2]
    if sh < 1 or sw < 1:
        return rgba
    scale = target_h / float(sh)
    nw = max(16, int(round(sw * scale)))
    nh = max(16, int(round(sh * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    return cv2.resize(rgba, (nw, nh), interpolation=interp)


def _load_manuscript_sprites(ctx: AnimationContext) -> list[np.ndarray]:
    """Load 4 sequential manuscript stage emblems from plates, agy, or offline synthesis."""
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
        if len(plate_paths) == 1:
            sheet = _load_rgb(plate_paths[0])
            if sheet is not None:
                sprites = split_sprite_sheet(sheet, max_sprites=4)
        elif len(plate_paths) >= 2:
            for p in plate_paths[:4]:
                rgba = load_rgba_image(p)
                if rgba is not None:
                    if rgba[..., 3].min() >= 250:
                        rgba = extract_clean_rgba(rgba[..., :3])
                    sprites.append(rgba)
        if sprites:
            while len(sprites) < 4:
                sprites.append(sprites[len(sprites) % len(sprites)])
            return sprites[:4]

    if ctx.use_real_models and os.environ.get("BTI_NO_REAL_MODELS") != "1":
        beats = beats_of(ctx.spec)
        beats_hint = "; ".join(beats[:4])
        with tempfile.TemporaryDirectory(prefix="bti-manuscript-", ignore_cleanup_errors=True) as td:
            generated = generate_story_plates(
                ctx.spec,
                "living_manuscript",
                [
                    (
                        "sheet",
                        "1:1 museum iron-gall sepia ink and antique gold-leaf illuminated manuscript "
                        "illustration sheet on a PURE SOLID FLAT WHITE (#FFFFFF) background with a spacious "
                        f"2x2 grid showing 4 sequential visual emblems/stages of: {beats_hint}. "
                        "Crisp calligraphic contours, delicate translucent watercolor wash, generous white "
                        "gutters between all 4 items, NO overlapping, NO borders, NO text, NO letters.",
                    ),
                ],
                Path(td),
            )
            gen_sheet = _load_rgb(generated.get("sheet")) if generated.get("sheet") else None
            gen_sprites = split_sprite_sheet(gen_sheet, max_sprites=4) if gen_sheet is not None else []
        if not gen_sprites:
            raise RuntimeError("living_manuscript could not generate required illustration sheet")
        while len(gen_sprites) < 4:
            gen_sprites.append(gen_sprites[len(gen_sprites) % len(gen_sprites)])
        return gen_sprites[:4]

    # Offline deterministic synthesis: sepia-ink & antique-gold framed medallions.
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

    for idx, src in enumerate(sources[:4]):
        sprites.append(make_medallion_rgba(src, size=360, seed=29 + idx * 13, gold_ring=True, slate_wash=0.16))
    kinds = ("seal", "arch", "arch", "coin")
    while len(sprites) < 4:
        sprites.append(make_procedural_emblem(kind=kinds[len(sprites) % 4], size=350))
    return sprites[:4]


def _draw_gold_bead(canvas: np.ndarray, kind: str, x: float, y: float, r: float, ang_deg: float, alpha: float) -> None:
    if alpha <= 0.02:
        return
    pad = int(math.ceil(r + 8))
    x0, y0 = max(0, int(x) - pad), max(0, int(y) - pad)
    x1, y1 = min(W, int(x) + pad + 1), min(H, int(y) + pad + 1)
    if x1 <= x0 or y1 <= y0:
        return
    roi = canvas[y0:y1, x0:x1]
    ov = roi.copy() if alpha < 0.99 else roi
    ix, iy = int(round(x - x0)), int(round(y - y0))
    if kind == "coin":
        rx, ry = max(3, int(round(r))), max(2, int(round(r * 0.68)))
        cv2.ellipse(ov, (ix, iy), (rx, ry), ang_deg, 0, 360, (124.0, 86.0, 22.0), -1, cv2.LINE_AA)
        cv2.ellipse(ov, (ix, iy), (rx - 1, ry - 1), ang_deg, 0, 360, (234.0, 188.0, 68.0), -1, cv2.LINE_AA)
        cv2.ellipse(ov, (ix - 1, iy - 1), (max(1, rx - 3), max(1, ry - 3)), ang_deg, 0, 360, (255.0, 234.0, 146.0), 1, cv2.LINE_AA)
        cv2.circle(ov, (ix - 2, iy - 2), max(1, int(r * 0.22)), (255.0, 248.0, 210.0), -1, cv2.LINE_AA)
    else:
        col_dark = (96.0, 18.0, 24.0) if kind == "ruby" else (22.0, 76.0, 48.0)
        col_mid = (182.0, 42.0, 46.0) if kind == "ruby" else (46.0, 138.0, 82.0)
        col_hi = (248.0, 168.0, 152.0) if kind == "ruby" else (168.0, 238.0, 182.0)
        rad_a = math.radians(ang_deg)
        pts = np.array(
            [[int(round(ix + math.cos(rad_a + k * math.pi / 3.0) * r)),
              int(round(iy + math.sin(rad_a + k * math.pi / 3.0) * r * 0.85))] for k in range(6)],
            dtype=np.int32,
        ).reshape(-1, 1, 2)
        cv2.fillPoly(ov, [pts], col_mid, cv2.LINE_AA)
        cv2.polylines(ov, [pts], True, col_dark, 2, cv2.LINE_AA)
        cv2.circle(ov, (ix - 2, iy - 2), max(1, int(r * 0.28)), col_hi, -1, cv2.LINE_AA)
    if alpha < 0.99:
        canvas[y0:y1, x0:x1] = roi * (1.0 - alpha) + ov * alpha


def _draw_arch_guide(canvas: np.ndarray, cx: float, bot_y: float, w: float, h: float, progress: float, alpha: float) -> None:
    """Delicate crimson-sepia construction guide sketching a Gothic pointed arch behind emblem #2."""
    if progress <= 0.01 or alpha <= 0.01:
        return
    ov = canvas.copy()
    hw = w * 0.5
    spring_y = bot_y - h * 0.52
    apex_y = bot_y - h
    pts: list[tuple[float, float]] = []
    for k in range(14):
        pts.append((cx - hw, lerp(bot_y, spring_y, k / 13.0)))
    for k in range(18):
        pts.append(cubic_bezier((cx - hw, spring_y), (cx - hw * 0.92, spring_y - h * 0.30), (cx - hw * 0.22, apex_y + h * 0.12), (cx, apex_y), k / 17.0))
    for k in range(18):
        pts.append(cubic_bezier((cx, apex_y), (cx + hw * 0.22, apex_y + h * 0.12), (cx + hw * 0.92, spring_y - h * 0.30), (cx + hw, spring_y), k / 17.0))
    for k in range(14):
        pts.append((cx + hw, lerp(spring_y, bot_y, k / 13.0)))
    n_draw = max(2, int(len(pts) * min(1.0, progress)))
    arr = np.array([[int(round(p[0])), int(round(p[1]))] for p in pts[:n_draw]], dtype=np.int32).reshape(-1, 1, 2)
    cv2.polylines(ov, [arr], False, (128.0, 56.0, 42.0), 2, cv2.LINE_AA)
    if progress > 0.12:
        cv2.line(ov, (int(cx - hw - 18), int(bot_y)), (int(cx + hw + 18), int(bot_y)), (148.0, 126.0, 96.0), 1, cv2.LINE_AA)
    canvas[:] = canvas * (1.0 - alpha) + ov * alpha


def render_living_manuscript(ctx: AnimationContext) -> Path:
    """Render a 3-act living illuminated manuscript explainer scaled to ``ctx.duration_s``."""
    dur = clamp_duration(ctx.duration_s)
    parch_base = _make_paper(W, H, seed=29, grain_std=3.2).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    edge_d = np.minimum.reduce([xx, W - 1 - xx, yy, H - 1 - yy])
    edge_warm = np.clip(1.0 - edge_d / 180.0, 0.0, 1.0)
    parch_base = parch_base * (1.0 - edge_warm[..., None] * 0.08) + np.array([218.0, 198.0, 162.0]) * (edge_warm[..., None] * 0.08)
    vig_parch = _vignette(W, H, strength=0.22, floor=0.78)

    raw_sprites = _load_manuscript_sprites(ctx)
    emblem_origin = _fit_sprite_height(raw_sprites[0], 390.0)
    emblem_a = _fit_sprite_height(raw_sprites[1], 420.0)
    emblem_b = _fit_sprite_height(raw_sprites[2], 420.0)
    emblem_payoff = _fit_sprite_height(raw_sprites[3], 280.0)

    ink_origin = make_ink_line_layer(emblem_origin)
    ink_a = make_ink_line_layer(emblem_a)
    ink_b = make_ink_line_layer(emblem_b)
    ink_payoff = make_ink_line_layer(emblem_payoff)

    # Pre-render crisp antique-ink title caption at bottom margin.
    title_text = _clean_text(ctx.spec.get("title"), "")
    title_rgba: np.ndarray | None = None
    if title_text:
        im_t = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dt = ImageDraw.Draw(im_t, "RGBA")
        _centered_tracked(dt, title_text, _font("ital", 32), W * 0.5, 982.0, (*INK, 232), track=0.8)
        title_rgba = np.asarray(im_t, dtype=np.uint8)

    # Seeded golden droplets/beads pouring from emblem #1 and feeding emblems #2 and #3.
    rng = np.random.default_rng(202)
    origin_cx, origin_cy = 365.0, 320.0
    pour_x, pour_y = origin_cx + 110.0, origin_cy + 90.0
    n_beads = 30
    beads = []
    for i in range(n_beads):
        release_u = 0.12 + (i / n_beads) * 0.11 + rng.uniform(-0.002, 0.002)
        kind = "coin" if i % 5 != 0 else ("ruby" if i % 10 == 0 else "emerald")
        col_slot = i % 8
        row_slot = i // 8
        land_x = 290.0 + col_slot * 38.0 + rng.uniform(-14.0, 14.0) + row_slot * 14.0
        land_y = 855.0 - row_slot * 18.0 + rng.uniform(-6.0, 8.0)
        rad = rng.uniform(13.0, 18.0) if kind == "coin" else rng.uniform(10.0, 13.5)
        group = 1 if i < n_beads // 2 else 2
        idx_in_grp = i if group == 1 else i - (n_beads // 2)
        lift_u = (0.33 + idx_in_grp * 0.005) if group == 1 else (0.53 + idx_in_grp * 0.005)
        beads.append(
            dict(
                i=i,
                kind=kind,
                release_u=release_u,
                land_x=land_x,
                land_y=land_y,
                rad=rad,
                spin_spd=rng.uniform(-340.0, 340.0),
                group=group,
                lift_u=lift_u,
            )
        )

    impact_u = 0.85
    impact_t = impact_u * dur

    def frame_fn(t: float, u: float, _fi: int) -> np.ndarray:
        frame = parch_base.copy()

        # Subtle micro-shake at the Act III kinetic payoff pulse.
        sx, sy = 0.0, 0.0
        dt_hit = t - impact_t
        if 0.0 <= dt_hit <= 0.42:
            damp = math.exp(-dt_hit * 12.0)
            sx = math.sin(dt_hit * 92.0) * 8.0 * damp
            sy = math.cos(dt_hit * 78.0) * 6.5 * damp

        # ── ACT I: Origin emblem ink-to-watercolor reveal + pouring gold droplets ──
        origin_fade = 1.0 - _ss01(u, 0.69, 0.76)
        origin_rev = _ss01(u, 0.01, 0.12)
        if origin_fade > 0.01 and origin_rev > 0.001:
            tilt = -5.0 * math.sin(_ss01(u, 0.12, 0.26) * math.pi)
            revealed = ink_reveal_rgba(emblem_origin, origin_rev, direction="left_to_right", ink_layer=ink_origin)
            composite_rgba(frame, revealed, origin_cx, origin_cy, angle_deg=tilt, alpha_mul=origin_fade)

        if u < 0.75:
            fall_span = 0.042
            for b in beads:
                ru = b["release_u"]
                if u < ru:
                    continue
                lu = b["lift_u"]
                if u < lu:
                    au = u - ru
                    if au <= fall_span:
                        fu = au / fall_span
                        px = lerp(pour_x, b["land_x"], fu)
                        py = lerp(pour_y, b["land_y"], fu * fu)
                        ang = b["spin_spd"] * au * dur
                    else:
                        bt = (au - fall_span) * dur
                        bounce = 24.0 * math.exp(-bt * 6.5) * abs(math.sin(bt * 12.0))
                        px = b["land_x"]
                        py = b["land_y"] - bounce
                        ang = b["spin_spd"] * fall_span * dur * 0.3
                    draw_contact_shadow(frame, px, b["land_y"] + 6.0, b["rad"] * 1.15, b["rad"] * 0.42, 0.24)
                    _draw_gold_bead(frame, b["kind"], px, py, b["rad"], ang, 1.0)
                else:
                    ul = (u - lu) / 0.072
                    if ul < 1.0:
                        if b["group"] == 1:
                            tgt = (865.0 + math.sin(b["i"] * 1.9) * 58.0, 610.0 - ul * 200.0)
                            c1 = (b["land_x"] + 120.0, b["land_y"] - 210.0)
                            c2 = (720.0, 555.0)
                        else:
                            tgt = (1455.0 + math.sin(b["i"] * 2.1) * 58.0, 595.0 - ul * 185.0)
                            c1 = (b["land_x"] + 260.0, b["land_y"] - 390.0)
                            c2 = (1180.0, 290.0)
                        pt = cubic_bezier((b["land_x"], b["land_y"]), c1, c2, tgt, ease_out_cubic(ul))
                        al = 1.0 - _ss01(ul, 0.65, 1.0)
                        add_radial_glow(frame, pt[0], pt[1], 24.0, (255.0, 214.0, 88.0), 0.55 * al)
                        _draw_gold_bead(frame, b["kind"], pt[0], pt[1], b["rad"] * (1.0 - ul * 0.35), b["spin_spd"] * ul, al)

        # ── ACT II: Calligraphic golden ribbons & sequential centerpiece emblems ──
        guide1_a = _ss01(u, 0.27, 0.295) * (1.0 - _ss01(u, 0.38, 0.44))
        _draw_arch_guide(frame, 865.0, 845.0, 285.0, 520.0, _ss01(u, 0.27, 0.325), 0.72 * guide1_a)

        if 0.32 <= u <= 0.50:
            ru = (u - 0.32) / 0.18
            h1 = min(1.0, ru * 1.45)
            t1 = max(0.0, ru * 1.45 - 0.55)
            draw_gold_ribbon(frame, (445, 835), (560, 560), (740, 740), (865, 620), h1, t1, 0.90, 6.5)
            draw_gold_ribbon(frame, (390, 855), (540, 680), (710, 470), (855, 420), max(0.0, h1 - 0.12), max(0.0, t1 - 0.12), 0.78, 4.5)

        if 0.52 <= u <= 0.705:
            ru = (u - 0.52) / 0.185
            h2 = min(1.0, ru * 1.45)
            t2 = max(0.0, ru * 1.45 - 0.55)
            draw_gold_ribbon(frame, (430, 835), (690, 310), (1180, 220), (1455, 580), h2, t2, 0.92, 6.5)
            draw_gold_ribbon(frame, (465, 855), (840, 520), (1140, 360), (1455, 420), max(0.0, h2 - 0.12), max(0.0, t2 - 0.12), 0.80, 4.5)

        rec_u = _ss01(u, 0.72, 0.825)
        t1_cx = lerp(865.0, 690.0, rec_u)
        t2_cx = lerp(1455.0, 1230.0, rec_u)
        th_cy = lerp(605.0, 395.0, rec_u)
        th_sc = lerp(1.05, 0.72, rec_u)
        th_alpha = lerp(1.0, 0.86, rec_u)

        rev1 = _ss01(u, 0.34, 0.51)
        if rev1 > 0.01:
            draw_contact_shadow(frame, t1_cx, th_cy + emblem_a.shape[0] * 0.46 * th_sc, 140.0 * th_sc, 20.0 * th_sc, 0.26 * th_alpha)
            revealed = ink_reveal_rgba(emblem_a, rev1, direction="bottom_to_top", ink_layer=ink_a)
            composite_rgba(frame, revealed, t1_cx, th_cy, scale=th_sc, alpha_mul=th_alpha)
            if 0.42 <= u <= 0.54:
                su = _ss01(u, 0.42, 0.54)
                add_radial_glow(frame, t1_cx, th_cy + 180.0 - su * 360.0, 165.0, (255.0, 224.0, 118.0), 0.42 * math.sin(su * math.pi))

        rev2 = _ss01(u, 0.54, 0.71)
        if rev2 > 0.01:
            draw_contact_shadow(frame, t2_cx, th_cy + emblem_b.shape[0] * 0.46 * th_sc, 140.0 * th_sc, 20.0 * th_sc, 0.26 * th_alpha)
            revealed = ink_reveal_rgba(emblem_b, rev2, direction="bottom_to_top", ink_layer=ink_b)
            composite_rgba(frame, revealed, t2_cx, th_cy, scale=th_sc, alpha_mul=th_alpha)
            if 0.62 <= u <= 0.74:
                su = _ss01(u, 0.62, 0.74)
                add_radial_glow(frame, t2_cx, th_cy + 180.0 - su * 360.0, 165.0, (255.0, 224.0, 118.0), 0.42 * math.sin(su * math.pi))

        # ── ACT III: Converging filigree, kinetic payoff pulse & rolling/glinting golden emblem ──
        if u >= 0.72:
            if u <= 0.85:
                sp_u = (u - 0.72) / 0.13
                h_s = min(1.0, sp_u * 1.35)
                t_s = max(0.0, sp_u * 1.35 - 0.55)
                draw_gold_ribbon(frame, (t1_cx, 255), (540, 560), (730, 620), (955, 705), h_s, t_s, 0.85, 4.5)
                draw_gold_ribbon(frame, (t2_cx, 255), (1380, 560), (1190, 620), (965, 705), h_s, t_s, 0.85, 4.5)

            pay_cx, pay_cy = 960.0 + sx, 745.0 + sy
            pay_rev = _ss01(u, 0.75, 0.83)
            if 0.75 <= u <= 0.90:
                pop = lerp(0.84, 1.0, ease_out_back(_ss01(u, 0.75, 0.84), 1.15))
                fade_center = 1.0 - _ss01(u, 0.855, 0.90)
                draw_contact_shadow(frame, pay_cx, pay_cy + 125.0, 145.0 * pop, 24.0, 0.28 * pay_rev * fade_center)
                revealed = ink_reveal_rgba(emblem_payoff, pay_rev, direction="bottom_to_top", ink_layer=ink_payoff)
                composite_rgba(frame, revealed, pay_cx, pay_cy, scale=pop, alpha_mul=fade_center)

            # Impact flash ring & delicate gold spark burst at impact_u.
            if impact_u - 0.005 <= u <= impact_u + 0.06:
                dt = max(0.0, t - impact_t)
                uf = min(1.0, dt / max(0.15, 0.055 * dur))
                flash_a = math.exp(-dt * 7.5)
                add_radial_glow(frame, pay_cx, pay_cy, 230.0 * (0.5 + 0.6 * uf), (255.0, 214.0, 96.0), 0.76 * flash_a)
                ov = frame.copy()
                rad = int(28 + 205 * ease_out_cubic(uf))
                cv2.circle(ov, (int(pay_cx), int(pay_cy)), rad, (224.0, 174.0, 56.0), max(1, int(7 * (1.0 - uf))), cv2.LINE_AA)
                al_r = (1.0 - uf) ** 1.4 * 0.70
                frame[:] = frame * (1.0 - al_r) + ov * al_r
                for k in range(18):
                    ang_sp = -math.pi * (0.08 + 0.84 * (k / 17.0)) + math.sin(k * 7.1) * 0.14
                    spd_sp = 210.0 + (k % 5) * 85.0
                    spx = pay_cx + math.cos(ang_sp) * spd_sp * dt
                    spy = pay_cy + math.sin(ang_sp) * spd_sp * dt + 360.0 * dt * dt
                    op_sp = max(0.0, 1.0 - uf)
                    add_radial_glow(frame, spx, spy, 14.0, (255.0, 216.0, 92.0), 0.62 * op_sp)
                    cv2.circle(frame, (int(spx), int(spy)), max(1, int(3.2 * op_sp)), (255.0, 246.0, 200.0), -1, cv2.LINE_AA)

            # Rolling & gleaming golden payoff medallion settling smoothly rightward.
            if u >= impact_u:
                pop_u = _ss01(u, impact_u, impact_u + 0.03)
                coin_sc = lerp(0.55, 0.92, ease_out_back(pop_u, 1.15))
                coin_r = emblem_payoff.shape[0] * 0.5 * coin_sc
                roll_u = ease_out_cubic(_ss01(u, impact_u + 0.015, 0.955))
                coin_x = lerp(960.0, 1340.0, roll_u)
                floor_y = 900.0 - coin_r
                arc_u = _ss01(u, impact_u, impact_u + 0.038)
                coin_y = lerp(745.0, floor_y, arc_u) - math.sin(arc_u * math.pi) * 80.0
                dx_rolled = coin_x - 960.0
                roll_angle_deg = -math.degrees(dx_rolled / max(12.0, coin_r))

                sh_dist = max(0.0, floor_y - coin_y)
                draw_contact_shadow(frame, coin_x, 902.0, coin_r * 0.85, 16.0, 0.34 * max(0.2, 1.0 - sh_dist / 260.0))
                composite_rgba(frame, emblem_payoff, coin_x, coin_y, scale=coin_sc, angle_deg=roll_angle_deg)

                # Diagonal specular gold sheen sweeping across settled medallion.
                if u >= 0.92:
                    sh_u = (u - 0.92) / 0.075
                    if 0.0 <= sh_u <= 1.0:
                        cy_i, cx_i = int(round(coin_y)), int(round(coin_x))
                        rr = int(round(coin_r * 0.94))
                        x0_c, y0_c = max(0, cx_i - rr), max(0, cy_i - rr)
                        x1_c, y1_c = min(W, cx_i + rr + 1), min(H, cy_i + rr + 1)
                        if x1_c > x0_c and y1_c > y0_c:
                            yy_c, xx_c = np.mgrid[y0_c:y1_c, x0_c:x1_c].astype(np.float32)
                            in_coin = ((xx_c - cx_i) ** 2 + (yy_c - cy_i) ** 2) <= (rr * rr)
                            diag = ((xx_c - cx_i) * 0.72 + (yy_c - cy_i) * 0.68) / max(1.0, rr)
                            band_pos = lerp(-1.6, 1.6, sh_u)
                            sheen = np.exp(-((diag - band_pos) / 0.28) ** 2) * in_coin.astype(np.float32)
                            col_s = np.array([255.0, 248.0, 212.0], dtype=np.float32)[None, None, :]
                            frame[y0_c:y1_c, x0_c:x1_c] = np.clip(
                                frame[y0_c:y1_c, x0_c:x1_c] + col_s * (sheen[..., None] * 0.48), 0.0, 255.0
                            )

        draw_manuscript_border(frame, 0.88, gold_rgb=(188.0, 148.0, 62.0), ink_rgb=(66.0, 50.0, 36.0), margin=32)

        if title_rgba is not None:
            ta = _ss01(u, 0.04, 0.12)
            if ta > 0.005:
                a = (title_rgba[..., 3:4].astype(np.float32) / 255.0) * ta
                frame = frame * (1.0 - a) + title_rgba[..., :3].astype(np.float32) * a

        return frame

    return render_clip(ctx, frame_fn, vignette=vig_parch)
