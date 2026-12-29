"""Style 2: etching_cutout — Nano Banana 3-plate 2.5D museum etching engine."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

import cv2
import numpy as np

from .common import (
    AnimationContext,
    FIXED_STYLE_BLOCK,
    H,
    W,
    _clean_text,
    _cover_resize,
    logger,
    render_clip,
)

_ETCHING_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_ETCHING_PATH_RE = re.compile(r"([A-Za-z]:\\[^\s\"'<>(),;]+?\.(?:png|jpe?g|webp)|/[^\s\"'<>(),;]+?\.(?:png|jpe?g|webp))", re.IGNORECASE)


def _match_etching_role(path: Path) -> str | None:
    stem = path.stem.lower()
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stem) if tok]
    for role in ("bg", "mid", "fg"):
        if stem == role or stem.startswith(f"{role}_") or stem.startswith(f"{role}-") or role in tokens:
            return role
    if any(k in stem for k in ("backdrop", "horizon", "sky")):
        return "bg"
    if any(k in stem for k in ("foreground", "wave", "swell")):
        return "fg"
    if any(k in stem for k in ("cutout", "subject", "hero")):
        return "mid"
    return None


def _collect_etching_plates(plates_dir: Path, work_dir: Path, stdout_text: str) -> list[Path]:
    """Find generated bg/mid/fg plates across plates_dir, work_dir, and absolute paths printed in stdout."""
    candidates: list[Path] = []
    if plates_dir.is_dir():
        candidates.extend(sorted(p for p in plates_dir.iterdir() if p.is_file()))
    if work_dir.is_dir():
        for p in sorted(work_dir.iterdir()):
            if p.is_file():
                candidates.append(p)
            elif p.is_dir() and p != plates_dir:
                candidates.extend(sorted(c for c in p.iterdir() if c.is_file()))
    for raw in _ETCHING_PATH_RE.findall(stdout_text or ""):
        candidates.append(Path(raw.rstrip(".,;:")))

    chosen: dict[str, Path] = {}
    seen: set[str] = set()
    for cand in candidates:
        if cand.suffix.lower() not in _ETCHING_EXTS:
            continue
        try:
            if not cand.is_file() or cand.stat().st_size <= 4096:
                continue
            key = str(cand.resolve())
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        role = _match_etching_role(cand)
        if role and role not in chosen:
            chosen[role] = cand

    ordered = [chosen[r] for r in ("bg", "mid", "fg") if r in chosen]
    return ordered


def _try_generate_agy_etching_plates(spec: dict, work_dir: Path, *, timeout_s: int = 480) -> list[Path]:
    """Call `agy` to invoke its `image-generator` subagent in parallel for 3 copperplate etching plates."""
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return []
    try:
        from bti.draft.providers.agy import find_agy
        agy_bin = find_agy()
    except Exception:
        return []
    if not agy_bin:
        return []

    plates_dir = work_dir / "plates"
    plates_dir.mkdir(parents=True, exist_ok=True)
    scene_desc = _clean_text(spec.get("scene") or spec.get("title"), "Historical museum scene")
    prompt = (
        f"Invoke your `image-generator` subagent IN PARALLEL to generate 3 separate museum etching image files "
        f"saved directly inside {plates_dir}:\n"
        f"1. `{plates_dir / 'bg.jpg'}` — 16:9 widescreen atmospheric backdrop (sky, horizon, clouds, or architecture only; "
        f"NO main subject, NO people, NO text, NO borders).\n"
        f"2. `{plates_dir / 'mid.jpg'}` — the main historical subject isolated cleanly on a PURE SOLID FLAT WHITE (#FFFFFF) "
        f"background with generous white margin all around (NO sky, NO ground shadow, NO text, NO borders).\n"
        f"3. `{plates_dir / 'fg.jpg'}` — a wide foreground atmospheric/framing element (e.g. ocean swells, mist, foliage, "
        f"or architectural foreground) spanning the lower band on a PURE SOLID FLAT WHITE (#FFFFFF) background "
        f"(NO main subject, NO text, NO borders).\n"
        f"Scene description: {scene_desc}.\n"
        f"Strict style block for ALL 3 plates: {FIXED_STYLE_BLOCK}\n"
        f"After generating all 3 files, print the exact absolute file path of each saved image (bg, mid, fg)."
    )
    stdout_text = ""
    stderr_text = ""
    returncode: int | None = None
    try:
        proc = subprocess.run(
            [
                agy_bin,
                "-p", prompt,
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--add-dir", str(work_dir),
                "--print-timeout", f"{max(60, int(timeout_s - 30))}s",
            ],
            cwd=str(work_dir),
            timeout=timeout_s,
            capture_output=True,
            text=True,
            check=False,
        )
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
        returncode = proc.returncode
    except Exception as exc:
        logger.warning("etching_cutout agy plate generation failed: %s", exc)
        return []

    found = _collect_etching_plates(plates_dir, work_dir, stdout_text)
    if len(found) < 2:
        logger.warning(
            "etching_cutout found only %d plate(s) (rc=%s). stderr_tail=%r stdout_tail=%r",
            len(found), returncode, stderr_text[-350:], stdout_text[-350:],
        )
        return []
    return found


def _smoothstep_arr(edge0: float, edge1: float, x: np.ndarray | float) -> np.ndarray:
    t = np.clip((np.asarray(x, dtype=np.float32) - edge0) / (edge1 - edge0 + 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _extract_etching_rgba(
    img_bgr: np.ndarray,
    *,
    flood_min_rgb: float = 242.0,
    flood_max_sat: float = 10.0,
    remove_enclosed_pockets: bool = False,
    pocket_max_y_frac: float = 0.72,
    pocket_min_area: int = 30,
    defringe_dist_low: float = 7.0,
    defringe_dist_high: float = 48.0,
    edge_band_px: int = 3,
    soften_alpha_sigma: float = 0.45,
) -> np.ndarray:
    """Extract a museum etching on pure white (#FFFFFF) to straight RGBA float32 [0..1] with de-fringing."""
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
    h, w, _ = rgb.shape
    min_c = rgb.min(axis=2)
    max_c = rgb.max(axis=2)
    sat = max_c - min_c

    passable = ((min_c >= flood_min_rgb) & (sat <= flood_max_sat)).astype(np.uint8)
    _n_cc, labels, _stats, _ = cv2.connectedComponentsWithStats(passable, connectivity=4)
    border_labels = set()
    border_labels.update(np.unique(labels[0, :]).tolist())
    border_labels.update(np.unique(labels[-1, :]).tolist())
    border_labels.update(np.unique(labels[:, 0]).tolist())
    border_labels.update(np.unique(labels[:, -1]).tolist())
    border_labels.discard(0)
    bg_mask = np.isin(labels, list(border_labels)).astype(np.uint8) if border_labels else np.zeros((h, w), dtype=np.uint8)

    if remove_enclosed_pockets:
        pocket_pass = ((min_c >= 244.0) & (sat <= 8.0)).astype(np.uint8)
        pn, plabels, pstats, _ = cv2.connectedComponentsWithStats(pocket_pass, connectivity=4)
        pocket_max_y = int(round(h * pocket_max_y_frac))
        remove_ids = []
        for i in range(1, pn):
            area = pstats[i, cv2.CC_STAT_AREA]
            y_top = pstats[i, cv2.CC_STAT_TOP]
            bh = pstats[i, cv2.CC_STAT_HEIGHT]
            if area < pocket_min_area or (y_top + bh) > pocket_max_y:
                continue
            m = plabels == i
            if float(rgb[m].mean()) >= 248.5 and float(sat[m].mean()) <= 5.0:
                remove_ids.append(i)
        if remove_ids:
            bg_mask = np.maximum(bg_mask, np.isin(plabels, remove_ids).astype(np.uint8))

    dist_white = np.maximum(255.0 - min_c, sat * 2.35)
    k_band = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge_band_px * 2 + 1, edge_band_px * 2 + 1))
    near_bg = cv2.dilate(bg_mask, k_band, iterations=1).astype(bool)

    alpha = np.ones((h, w), dtype=np.float32)
    alpha[bg_mask > 0] = 0.0

    edge_zone = near_bg & (bg_mask == 0)
    edge_alpha = _smoothstep_arr(defringe_dist_low, defringe_dist_high, dist_white)
    k_1px = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    adj_1px = (cv2.dilate(bg_mask, k_1px, iterations=1) > 0) & (bg_mask == 0)
    alpha[edge_zone] = np.where(
        adj_1px[edge_zone],
        np.minimum(edge_alpha[edge_zone], _smoothstep_arr(defringe_dist_low + 4.0, defringe_dist_high + 10.0, dist_white[edge_zone])),
        np.maximum(edge_alpha[edge_zone], 0.35 * (dist_white[edge_zone] > 20.0)),
    )
    alpha[adj_1px & (min_c >= 232.0) & (sat <= 12.0)] = 0.0

    if soften_alpha_sigma > 0:
        alpha_blur = cv2.GaussianBlur(alpha, (0, 0), soften_alpha_sigma)
        alpha = np.where(near_bg, np.minimum(alpha, 0.25 * alpha + 0.75 * alpha_blur), 1.0)
        alpha = np.where(bg_mask > 0, np.where(alpha_blur > 0.08, alpha_blur * 0.4, 0.0), alpha)

    rgb_clean = rgb.copy()
    solid = (alpha >= 0.92).astype(np.float32)
    w_blur = cv2.GaussianBlur(solid, (0, 0), 2.2)
    num_blur = cv2.GaussianBlur(rgb * solid[..., None], (0, 0), 2.2)
    inpaint_rgb = num_blur / np.maximum(w_blur[..., None], 1e-4)

    a_safe = np.maximum(alpha[..., None], 0.16)
    unmixed = np.clip((rgb - (1.0 - a_safe) * 255.0) / a_safe, 0.0, 255.0)

    bleed_mask = ((alpha < 0.98) & near_bg)[..., None]
    edge_weight = np.clip((1.0 - alpha) * 1.65, 0.0, 1.0)[..., None]
    target_edge = 0.55 * unmixed + 0.45 * np.minimum(inpaint_rgb, unmixed + 18.0)
    lum_t = target_edge.mean(axis=2, keepdims=True)
    is_neutral = (target_edge.max(axis=2, keepdims=True) - target_edge.min(axis=2, keepdims=True)) < 22.0
    target_edge = np.clip(target_edge * np.where(is_neutral & (lum_t > 165.0), 0.72, 1.0), 0.0, 255.0)

    mix = np.where(bleed_mask, edge_weight, 0.0)
    rgb_clean = rgb_clean * (1.0 - mix) + target_edge * mix

    bg_fill = alpha < 0.02
    if np.any(bg_fill):
        w_b2 = cv2.GaussianBlur(solid, (0, 0), 4.0)
        n_b2 = cv2.GaussianBlur(rgb_clean * solid[..., None], (0, 0), 4.0)
        fill_col = np.where(w_b2[..., None] > 1e-3, n_b2 / np.maximum(w_b2[..., None], 1e-3), np.array([75.0, 82.0, 86.0], dtype=np.float32))
        rgb_clean[bg_fill] = fill_col[bg_fill]

    return np.dstack([rgb_clean / 255.0, np.clip(alpha, 0.0, 1.0)]).astype(np.float32)


def _build_panoramic_strip(fg_rgba: np.ndarray, *, overlap_px: int = 220, mirror_first: bool = False, repeats: int = 3) -> np.ndarray:
    """Build a wide seamless foreground strip using raised-cosine horizontal crossfade (no mirror symmetry)."""
    base = fg_rgba[:, ::-1, :].copy() if mirror_first else fg_rgba.copy()
    h, tw, _ = base.shape
    ov = max(1, min(overlap_px, max(1, tw // 3)))
    total_w = tw * repeats - ov * (repeats - 1)
    canvas = np.zeros((h, total_w, 4), dtype=np.float32)

    ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, ov, dtype=np.float32))
    ramp_2d = ramp[None, :, None]
    canvas[:, :tw, :] = base
    cur_x = tw - ov
    for _ in range(1, repeats):
        old_sl = canvas[:, cur_x:cur_x + ov, :]
        new_sl = base[:, :ov, :]
        old_a = old_sl[..., 3:4] * (1.0 - ramp_2d)
        new_a = new_sl[..., 3:4] * ramp_2d
        sum_a = np.maximum(old_a + new_a, 1e-5)
        canvas[:, cur_x:cur_x + ov, :3] = (old_sl[..., :3] * old_a + new_sl[..., :3] * new_a) / sum_a
        canvas[:, cur_x:cur_x + ov, 3:4] = old_sl[..., 3:4] * (1.0 - ramp_2d) + new_sl[..., 3:4] * ramp_2d
        canvas[:, cur_x + ov:cur_x + tw, :] = base[:, ov:, :]
        cur_x += tw - ov
    return canvas


def _grade_etching_backdrop(bg_bgr: np.ndarray, out_w: int = 2360, out_h: int = 1328) -> tuple[np.ndarray, np.ndarray]:
    bh, bw = bg_bgr.shape[:2]
    pad_y = min(14, max(0, (bh - 16) // 8))
    pad_x = min(14, max(0, (bw - 16) // 8))
    crop = bg_bgr[pad_y:bh - pad_y or bh, pad_x:bw - pad_x or bw]
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
    cool_tint = np.array([0.84, 0.92, 0.98], dtype=np.float32)
    warm_tint = np.array([1.03, 0.99, 0.93], dtype=np.float32)
    tone_mix = _smoothstep_arr(0.25, 0.85, lum)
    graded = np.clip((rgb * (cool_tint * (1.0 - tone_mix) + warm_tint * tone_mix) - 0.45) * 1.13 + 0.40, 0.0, 1.0)
    yy = np.linspace(0.0, 1.0, graded.shape[0], dtype=np.float32)[:, None, None]
    graded = np.clip(graded * (0.86 + 0.14 * _smoothstep_arr(0.0, 0.38, yy)), 0.0, 1.0)

    # Cover-resize cleanly so aspect ratios of any generated bg plate fill the parallax canvas seamlessly
    sky_placed = _cover_resize(np.clip(graded * 255.0, 0, 255).astype(np.uint8), out_w, out_h, focus_x=0.5, focus_y=0.45).astype(np.float32) / 255.0

    gy, gx = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    gx /= out_w
    gy /= out_h
    glow_core = np.exp(-(((gx - 0.45) / 0.15) ** 2 + ((gy - 0.20) / 0.16) ** 2))
    dx, dy = gx - 0.45, gy - 0.20
    angle = np.arctan2(dy, dx)
    dist = np.sqrt((dx * 1.15) ** 2 + dy * dy)
    fan = np.exp(-((angle - 0.92) / 0.45) ** 2) * (dy > -0.02)
    rays = fan * (0.6 + 0.4 * np.sin((angle - 0.92) * 24.0)) * np.exp(-dist * 2.15) * (1.0 - _smoothstep_arr(0.55, 0.75, gy))
    moon_mask = np.clip(0.80 * glow_core + 0.55 * rays, 0.0, 1.0).astype(np.float32)
    return np.clip(sky_placed, 0.0, 1.0), moon_mask


def _grade_etching_subject(mid_rgba: np.ndarray) -> np.ndarray:
    rgb = mid_rgba[..., :3].copy()
    a = mid_rgba[..., 3:4].copy()
    h, w, _ = rgb.shape
    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
    red_mask = _smoothstep_arr(0.11, 0.28, rgb[..., 0] - np.maximum(rgb[..., 1], rgb[..., 2]))[..., None]

    shadow_tint = np.array([0.74, 0.80, 0.86], dtype=np.float32)
    mid_tint = np.array([0.89, 0.90, 0.90], dtype=np.float32)
    hi_tint = np.array([1.05, 1.02, 0.95], dtype=np.float32)
    low_m = _smoothstep_arr(0.12, 0.50, lum)
    hi_m = _smoothstep_arr(0.52, 0.90, lum)
    tint = (shadow_tint * (1.0 - low_m) + mid_tint * low_m) * (1.0 - hi_m) + hi_tint * hi_m
    graded = np.clip((rgb * tint - 0.42) * 1.12 + 0.37, 0.0, 1.0)

    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :, None]
    upper_lit = (1.0 - _smoothstep_arr(0.10, 0.62, yy)) * (1.0 - 0.35 * _smoothstep_arr(0.55, 1.0, xx))
    graded = np.clip(graded + upper_lit * lum * np.array([0.07, 0.075, 0.08], dtype=np.float32), 0.0, 1.0)
    graded *= (1.0 - 0.28 * _smoothstep_arr(0.68, 1.0, yy))
    mist_col = np.array([0.20, 0.27, 0.31], dtype=np.float32)
    wet_mix = 0.22 * _smoothstep_arr(0.76, 1.0, yy)
    graded = graded * (1.0 - wet_mix) + mist_col * wet_mix

    crimson_boost = np.clip(rgb * np.array([1.14, 0.86, 0.84], dtype=np.float32), 0.0, 1.0)
    graded = graded * (1.0 - red_mask * 0.85) + crimson_boost * (red_mask * 0.85)
    return np.dstack([np.clip(graded, 0.0, 1.0), np.clip(a, 0.0, 1.0)]).astype(np.float32)


def _grade_etching_fg(fg_rgba: np.ndarray, *, is_back: bool = False) -> np.ndarray:
    rgb = fg_rgba[..., :3].copy()
    a = fg_rgba[..., 3:4].copy()
    h = rgb.shape[0]
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    lum = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]

    if is_back:
        graded = rgb * np.array([0.62, 0.72, 0.79], dtype=np.float32) * 0.81
        haze = np.array([0.44, 0.51, 0.55], dtype=np.float32)
        haze_amt = 0.24 * (1.0 - _smoothstep_arr(0.35, 0.85, yy)) + 0.09
        graded = cv2.GaussianBlur(graded * (1.0 - haze_amt) + haze * haze_amt, (0, 0), 0.90)
        a = a * 0.88
    else:
        hi_m = _smoothstep_arr(0.55, 0.92, lum)
        tint = np.array([0.74, 0.83, 0.89], dtype=np.float32) * (1.0 - hi_m) + np.array([0.96, 0.97, 0.96], dtype=np.float32) * hi_m
        graded = np.clip((rgb * tint - 0.44) * 1.15 + 0.39, 0.0, 1.0)
        graded *= (1.0 - 0.36 * _smoothstep_arr(0.62, 1.0, yy))
        foam_glint = _smoothstep_arr(0.70, 0.95, lum) * (1.0 - _smoothstep_arr(0.45, 0.78, yy))
        graded = np.clip(graded + foam_glint * np.array([0.05, 0.06, 0.065], dtype=np.float32), 0.0, 1.0)
    return np.dstack([np.clip(graded, 0.0, 1.0), np.clip(a, 0.0, 1.0)]).astype(np.float32)


def _make_seamless_mist_texture(w: int = 1280, h: int = 420, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    acc = np.zeros((h, w), dtype=np.float32)
    for freq, amp in ((8, 0.42), (16, 0.28), (32, 0.18), (64, 0.12)):
        small = rng.random((max(2, freq // 2), freq), dtype=np.float32)
        small_wrap = np.hstack([small, small[:, :1]])
        acc += cv2.resize(small_wrap, (w + max(1, int(w / freq)), h), interpolation=cv2.INTER_CUBIC)[:, :w] * amp
    acc = (acc - acc.min()) / max(float(acc.max() - acc.min()), 1e-5)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    env = np.maximum(np.sin(math.pi * yy), 0.0) ** 1.35
    return np.clip(_smoothstep_arr(0.38, 0.85, acc) * env, 0.0, 1.0).astype(np.float32)


def _make_grain_bank(w: int, h: int, n: int = 12, seed: int = 7) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    gh, gw = max(2, h // 2), max(2, w // 2)
    bank = []
    for _ in range(n):
        g = cv2.GaussianBlur(rng.normal(0.0, 1.0, (gh, gw)).astype(np.float32), (0, 0), 0.55)
        bank.append((cv2.resize(g, (w, h), interpolation=cv2.INTER_LINEAR) * 0.011)[..., None].astype(np.float32))
    return bank


def _composite_over(dst_rgb: np.ndarray, src_rgba: np.ndarray) -> None:
    a = src_rgba[..., 3:4]
    dst_rgb[:] = dst_rgb * (1.0 - a) + src_rgba[..., :3] * a


def _composite_subrect(dst_rgb: np.ndarray, src_rgba: np.ndarray, x0: int, y0: int, opacity: float = 1.0) -> None:
    sh, sw, _ = src_rgba.shape
    dh, dw, _ = dst_rgb.shape
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(dw, x0 + sw), min(dh, y0 + sh)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    s = src_rgba[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0]
    a = s[..., 3:4] * opacity
    dst_rgb[dy0:dy1, dx0:dx1] = dst_rgb[dy0:dy1, dx0:dx1] * (1.0 - a) + s[..., :3] * a


_MARITIME_RE = re.compile(
    r"\b(?:sea|ocean|ship|raft|boat|wave|storm|sail|medusa|voyage|fleet|harbor|harbour|port|river)\b",
    re.IGNORECASE,
)


def _is_maritime_spec(spec: dict) -> bool:
    text = " ".join(str(spec.get(k) or "") for k in ("scene", "title", "subtitle"))
    return bool(_MARITIME_RE.search(text))


def _filter_fg_islands(
    fg_rgba: np.ndarray,
    *,
    min_area_frac: float = 0.015,
    lower_half_frac: float = 0.45,
) -> np.ndarray | None:
    """Keep only substantial connected foreground bands touching/near the lower half.

    Drops small disconnected floating white/outlier islands. Returns ``None`` if no
    valid foreground component remains so the caller can render clean ``bg + mid``.
    """
    h, w = fg_rgba.shape[:2]
    if h < 2 or w < 2:
        return None
    fg_bin = (fg_rgba[..., 3] > 0.05).astype(np.uint8)
    n_labels, labels, stats, _ = cv2.connectedComponentsWithStats(fg_bin, connectivity=8)
    if n_labels <= 1:
        return None
    min_area = float(h * w) * float(min_area_frac)
    lower_y = float(h) * float(lower_half_frac)
    keep_ids = [
        lbl for lbl in range(1, n_labels)
        if float(stats[lbl, cv2.CC_STAT_AREA]) >= min_area
        and float(stats[lbl, cv2.CC_STAT_TOP] + stats[lbl, cv2.CC_STAT_HEIGHT]) >= lower_y
    ]
    if not keep_ids:
        return None
    keep_mask = np.isin(labels, keep_ids)
    out = fg_rgba.copy()
    out[~keep_mask, 3] = 0.0
    out[~keep_mask, :3] = 0.0
    return out


def render_etching_cutout(ctx: AnimationContext) -> Path:
    """Render the etching_cutout 2.5D museum plate animation clip."""
    spec = ctx.spec
    use_real_models = ctx.use_real_models
    plates = ctx.plates
    _ = (ctx.main_image, ctx.pool_images)  # NEVER synthesize fake postcard cutouts from paintings
    td_obj = tempfile.TemporaryDirectory(prefix="bti-etch-")
    try:
        if plates is not None:
            resolved_plates = [Path(p) for p in plates if Path(p).is_file()]
        elif use_real_models:
            resolved_plates = _try_generate_agy_etching_plates(spec, Path(td_obj.name))
        else:
            resolved_plates = []

        if len(resolved_plates) < 2:
            raise RuntimeError("etching_cutout requires at least 2 generated plates")

        bg_bgr = cv2.imread(str(resolved_plates[0]), cv2.IMREAD_COLOR)
        mid_bgr = cv2.imread(str(resolved_plates[1]), cv2.IMREAD_COLOR)
        fg_bgr = cv2.imread(str(resolved_plates[2]), cv2.IMREAD_COLOR) if len(resolved_plates) >= 3 else None
        if bg_bgr is None or mid_bgr is None:
            raise RuntimeError("etching_cutout requires at least 2 generated plates")

        # Layer 1: Sky / atmospheric backdrop
        bg_w, bg_h = 2360, 1328
        sky_plate, moon_mask = _grade_etching_backdrop(bg_bgr, out_w=bg_w, out_h=bg_h)

        # Layer 3: Hero subject isolated on pure #FFFFFF
        mid_rgba_raw = _extract_etching_rgba(
            mid_bgr,
            flood_min_rgb=242.0, flood_max_sat=10.0,
            remove_enclosed_pockets=True, pocket_max_y_frac=0.72, pocket_min_area=30,
            defringe_dist_low=7.0, defringe_dist_high=48.0, edge_band_px=3, soften_alpha_sigma=0.45,
        )
        ys, xs = np.where(mid_rgba_raw[..., 3] > 0.05)
        if ys.size >= 16 and xs.size >= 16:
            pad = 14
            rx0, rx1 = max(0, int(xs.min()) - pad), min(mid_rgba_raw.shape[1], int(xs.max()) + pad)
            ry0, ry1 = max(0, int(ys.min()) - pad), min(mid_rgba_raw.shape[0], int(ys.max()) + pad)
            mid_crop = mid_rgba_raw[ry0:ry1, rx0:rx1]
        else:
            mid_crop = mid_rgba_raw

        mid_graded = _grade_etching_subject(mid_crop)
        hero_base_w = 1140
        hero_scale0 = hero_base_w / max(1, mid_graded.shape[1])
        hero_base_h = max(32, min(860, int(round(mid_graded.shape[0] * hero_scale0))))
        if mid_graded.shape[0] * hero_scale0 > 860:
            hero_scale0 = 860.0 / max(1, mid_graded.shape[0])
            hero_base_w = max(32, int(round(mid_graded.shape[1] * hero_scale0)))
            hero_base_h = 860
        mid_hero = cv2.resize(mid_graded, (hero_base_w, hero_base_h), interpolation=cv2.INTER_LANCZOS4)
        mid_hero[..., 3] = np.clip(mid_hero[..., 3], 0.0, 1.0)

        # Contact shadow ellipse beneath hero subject
        sh_w, sh_h = hero_base_w + 140, 220
        sy, sx = np.mgrid[0:sh_h, 0:sh_w].astype(np.float32)
        sr = np.sqrt(((sx - sh_w * 0.5) / (sh_w * 0.41)) ** 2 + ((sy - sh_h * 0.52) / (sh_h * 0.34)) ** 2)
        hull_shadow = np.zeros((sh_h, sh_w, 4), dtype=np.float32)
        hull_shadow[..., :3] = np.array([0.05, 0.08, 0.10], dtype=np.float32)
        hull_shadow[..., 3] = np.clip(np.exp(-sr * sr * 2.1) * 0.52, 0.0, 1.0)

        # Layer 2 & 4: Optional foreground framing strip (3-tile raised-cosine panoramic parallax)
        fg_back = None
        fg_front = None
        if fg_bgr is not None:
            fg_rgba_raw = _extract_etching_rgba(
                fg_bgr,
                flood_min_rgb=242.0, flood_max_sat=10.0,
                remove_enclosed_pockets=False,
                defringe_dist_low=6.0, defringe_dist_high=42.0, edge_band_px=3, soften_alpha_sigma=0.40,
            )
            fg_filtered = _filter_fg_islands(fg_rgba_raw, min_area_frac=0.015, lower_half_frac=0.45)
            if fg_filtered is not None:
                wys, _ = np.where(fg_filtered[..., 3] > 0.05)
                wy0 = max(0, int(wys.min()) - 20) if wys.size >= 16 else 0
                fg_crop = fg_filtered[wy0:, :]
                # Ensure wide band fills 1920px comfortably after 3-tile panoramic stitching
                min_tile_w = 1040
                if fg_crop.shape[1] < min_tile_w:
                    s_up = min_tile_w / max(1, fg_crop.shape[1])
                    fg_crop = cv2.resize(
                        fg_crop,
                        (min_tile_w, max(64, int(round(fg_crop.shape[0] * s_up)))),
                        interpolation=cv2.INTER_CUBIC,
                    )

                fg_back_tile = _grade_etching_fg(
                    _build_panoramic_strip(fg_crop, overlap_px=240, mirror_first=True, repeats=3), is_back=True,
                )
                fg_front_tile = _grade_etching_fg(
                    _build_panoramic_strip(fg_crop, overlap_px=220, mirror_first=False, repeats=3), is_back=False,
                )
                target_bh = max(240, min(520, int(round(fg_back_tile.shape[0] * 0.99))))
                target_fh = max(220, min(460, int(round(fg_front_tile.shape[0] * 1.04))))
                bw_s = max(W + 400, int(round(fg_back_tile.shape[1] * (target_bh / max(1, fg_back_tile.shape[0])))))
                fw_s = max(W + 900, int(round(fg_front_tile.shape[1] * (target_fh / max(1, fg_front_tile.shape[0])))))
                fg_back = cv2.resize(fg_back_tile, (bw_s, target_bh), interpolation=cv2.INTER_LANCZOS4)
                fg_front = cv2.resize(fg_front_tile, (fw_s, target_fh), interpolation=cv2.INTER_LANCZOS4)
    finally:
        td_obj.cleanup()

    mist_tex_1 = _make_seamless_mist_texture(1280, 380, seed=42)
    mist_tex_2 = _make_seamless_mist_texture(1280, 290, seed=99)
    mist_col_1 = np.array([0.74, 0.80, 0.83], dtype=np.float32)
    mist_col_2 = np.array([0.82, 0.86, 0.86], dtype=np.float32)
    moon_tint = np.array([0.14, 0.135, 0.115], dtype=np.float32)

    yy_v, xx_v = np.mgrid[0:H, 0:W].astype(np.float32)
    r_v = np.sqrt((((xx_v / W - 0.5) * 2.0) * 0.92) ** 2 + (((yy_v / H - 0.46) * 2.0) * 1.05) ** 2)
    vignette = (1.0 - 0.44 * _smoothstep_arr(0.68, 1.38, r_v))[..., None].astype(np.float32)
    grain_bank = _make_grain_bank(W, H, n=12, seed=7)

    w1 = 2.0 * math.pi / 5.4
    w2 = 2.0 * math.pi / 3.1
    motion_scale = 1.0 if _is_maritime_spec(spec) else 0.25

    def frame_fn(t: float, u: float, fi: int) -> np.ndarray:
        ue = 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, u)))

        # Layer 1: Atmospheric sky/backdrop with gentle push & drift
        sky_zoom = 1.00 + 0.072 * ue
        cx = bg_w * 0.495 + (-80.0 + 165.0 * ue)
        cy = bg_h * 0.456 + (-18.0 + 26.0 * ue)
        M_sky = np.array([
            [sky_zoom, 0.0, W * 0.5 - cx * sky_zoom],
            [0.0, sky_zoom, H * 0.5 - cy * sky_zoom],
        ], dtype=np.float32)
        frame = cv2.warpAffine(sky_plate, M_sky, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

        moon_pulse = 0.62 + 0.38 * (0.5 + 0.5 * math.sin(2.0 * math.pi * t / 4.8 + 0.4))
        moon_frame = cv2.warpAffine(moon_mask, M_sky, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[..., None]
        frame = np.clip(frame + moon_frame * moon_pulse * moon_tint, 0.0, 1.0)

        # Layer 2: Mirrored mid-back foreground swell behind hero subject
        if fg_back is not None:
            wb_w = fg_back.shape[1]
            wb_speed = 28.0 * motion_scale
            wb_heave = (8.5 * math.sin(w1 * t + 1.1) + 3.2 * math.sin(w2 * t - 0.5)) * motion_scale
            wb_y = int(round(max(H - fg_back.shape[0] - 40, 646) + wb_heave))
            wb_src_x = max(0, min(wb_w - W, int(round(wb_w * 0.30 - wb_speed * t))))
            _composite_subrect(frame, fg_back[:, wb_src_x:wb_src_x + W, :], 0, wb_y, opacity=0.90)

        # Layer 3: Hero subject with smooth dual-frequency organic heave, pitch, drift & push-in
        mid_zoom = 1.00 + 0.082 * ue
        roll_deg = (1.85 * math.sin(w1 * t + 0.35) + 0.80 * math.sin(w2 * t + 1.55)) * motion_scale
        heave_y = (15.0 * math.sin(w1 * t - 0.55) + 4.8 * math.sin(w2 * t + 0.85)) * motion_scale
        surge_x = (6.5 * math.sin(w1 * t + 0.1)) * motion_scale + (-34.0 + 72.0 * ue) * (0.25 if motion_scale < 1.0 else 1.0)
        mid_cx = 928.0 + surge_x
        mid_cy = 562.0 + heave_y

        _composite_subrect(
            frame, hull_shadow,
            int(round(mid_cx - sh_w * 0.5)),
            int(round(mid_cy + hero_base_h * 0.25 * mid_zoom - sh_h * 0.45)),
            opacity=0.95,
        )
        piv_x, piv_y = hero_base_w * 0.49, hero_base_h * 0.62
        M_mid = cv2.getRotationMatrix2D((piv_x, piv_y), -roll_deg, mid_zoom)
        M_mid[0, 2] += mid_cx - piv_x
        M_mid[1, 2] += mid_cy + (piv_y - hero_base_h * 0.5) * mid_zoom - piv_y
        mid_warped = cv2.warpAffine(mid_hero, M_mid, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0.0, 0.0, 0.0, 0.0))
        _composite_over(frame, mid_warped)

        # Drifting translucent mid-layer mist ribbon
        m1_roll = np.roll(mist_tex_1, int(round((t * 105.0) % mist_tex_1.shape[1])), axis=1)
        m1_a = (cv2.resize(m1_roll, (W, 380), interpolation=cv2.INTER_LINEAR) * (0.14 + 0.04 * math.sin(t * 0.9)))[..., None]
        frame[560:940] = frame[560:940] * (1.0 - m1_a) + mist_col_1 * m1_a

        # Layer 4: Foreground framing strip (~2.4x faster parallax than back swell)
        if fg_front is not None:
            wf_w, wf_h = fg_front.shape[1], fg_front.shape[0]
            wf_speed = 68.0 * motion_scale
            wf_heave = (15.5 * math.sin(w1 * t + 2.55) + 5.5 * math.sin(w2 * t - 1.15)) * motion_scale
            wf_y = int(round(max(H - wf_h - 30, 758) + wf_heave))
            wf_start_x = min(wf_w - W, max(0, int(round((wf_w - W) * 0.52))))
            wf_src_x = max(0, min(wf_w - W, int(round(wf_start_x - wf_speed * t))))
            wf_slice = fg_front[:, wf_src_x:wf_src_x + W, :]
            _composite_subrect(frame, wf_slice, 0, wf_y, opacity=1.0)
            wf_bottom = wf_y + wf_h
            if wf_bottom < H:
                deep_row = wf_slice[-1:, :, :3] * 0.78
                frame[wf_bottom:H] = np.repeat(deep_row, H - wf_bottom, axis=0)

        # Foreground drifting mist wisps
        m2_roll = np.roll(mist_tex_2, int(round((t * 190.0) % mist_tex_2.shape[1])), axis=1)
        m2_a = (cv2.resize(m2_roll, (W, 290), interpolation=cv2.INTER_LINEAR) * 0.11)[..., None]
        frame[695:985] = frame[695:985] * (1.0 - m2_a) + mist_col_2 * m2_a

        # Archival rag-paper grain + vignette + smooth fades (ZERO text boxes, ZERO vector waves!)
        frame = frame * vignette + grain_bank[fi % len(grain_bank)]
        return frame * 255.0 + 0.5

    return render_clip(ctx, frame_fn, vignette=None, fade_max_s=0.42, fade_share=0.14)



def _render_etching_cutout(
    spec: dict,
    duration_s: float,
    out_path: Path,
    *,
    main_image: Path | None = None,
    pool_images: list[Path] | None = None,
    use_real_models: bool = False,
    plates: list[Path] | None = None,
    project_dir: Path | None = None,
) -> Path:
    return render_etching_cutout(
        AnimationContext(
            spec=spec,
            duration_s=duration_s,
            out_path=Path(out_path),
            project_dir=Path(project_dir) if project_dir is not None else Path(out_path).parent,
            main_image=main_image,
            pool_images=pool_images,
            use_real_models=use_real_models,
            plates=plates,
        )
    )
