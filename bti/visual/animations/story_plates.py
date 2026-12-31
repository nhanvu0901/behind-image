"""Shared matting, sprite-sheet splitting, agy plate generation, and compositing helpers
for fine-art narrative animation styles."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Sequence
from urllib.parse import unquote, urlparse

import cv2
import numpy as np
from PIL import Image, ImageDraw

from bti.proc import group_kwargs, kill_tree

from .common import H, INK, PAPER, W, _clean_text, _make_copperplate_sketch, logger

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_EXT_PATTERN = r"\.(?:png|jpe?g|webp)"
_QUOTED_SPAN_RE = re.compile(r"([\"'`])([^\"'`\r\n]+?)\1")
_UNQUOTED_PATH_RE = re.compile(
    rf"(file://(?:localhost)?/[^\r\n\"'<>`]*?{_EXT_PATTERN}"
    rf"|(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\r\n\"'<>`]*?{_EXT_PATTERN}"
    rf"|(?<!:/)(?<![A-Za-z0-9._\\-])/(?!/)[^\r\n\"'<>`]*?{_EXT_PATTERN})",
    re.IGNORECASE,
)
_QUOTED_PATH_RE = re.compile(
    rf"(file://(?:localhost)?/[^\r\n\"'<>`]*?{_EXT_PATTERN}"
    rf"|[A-Za-z]:[\\/][^\r\n\"'<>`]*?{_EXT_PATTERN}"
    rf"|/[^\r\n\"'<>`]*?{_EXT_PATTERN})",
    re.IGNORECASE,
)
_ORIG_SUBPROCESS_RUN = subprocess.run


def _path_dedupe_key(path: Path) -> str:
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    return os.path.normcase(resolved)


def _normalize_image_path_token(raw: str) -> Path | None:
    token = (raw or "").strip()
    if not token:
        return None
    if token.lower().startswith("file://"):
        parsed = urlparse(token)
        path_str = unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost" and re.fullmatch(r"[A-Za-z]:", parsed.netloc):
            path_str = parsed.netloc + path_str
        if re.match(r"^/[A-Za-z]:[\\/]", path_str):
            path_str = path_str[1:]
        cand = Path(path_str)
    else:
        cand = Path(token)
    if cand.suffix.lower() not in _IMAGE_EXTS:
        return None
    return cand


def extract_image_paths(text: str) -> list[Path]:
    """Extract deduplicated image paths from stdout supporting Windows, Unix, and ``file:///`` URIs."""
    if not text:
        return []
    found: list[Path] = []
    seen: set[str] = set()

    def _add(raw_token: str) -> None:
        cand = _normalize_image_path_token(raw_token)
        if cand is None:
            return
        key = _path_dedupe_key(cand)
        if key not in seen:
            seen.add(key)
            found.append(cand)

    # First handle quoted/backticked spans so spaces and (),; inside filenames stay intact.
    spans_to_blank: list[tuple[int, int]] = []
    for m in _QUOTED_SPAN_RE.finditer(text):
        inner = m.group(2).strip()
        if _QUOTED_PATH_RE.fullmatch(inner):
            _add(inner)
            spans_to_blank.append(m.span())

    if spans_to_blank:
        chars = list(text)
        for s, e in spans_to_blank:
            for i in range(s, e):
                chars[i] = " "
        remainder = "".join(chars)
    else:
        remainder = text

    for m in _UNQUOTED_PATH_RE.finditer(remainder):
        _add(m.group(1))
    return found


def _safe_is_file_min_size(path: Path, min_bytes: int) -> bool:
    try:
        return path.is_file() and path.suffix.lower() in _IMAGE_EXTS and path.stat().st_size > min_bytes
    except OSError:
        return False


def _extract_agy_response_text(raw_stdout: str) -> str:
    """Decode ``result.response`` from agy stream-json NDJSON output, or return raw text."""
    parts: list[str] = []
    for line in (raw_stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("event") == "result" and isinstance(ev.get("result"), dict):
            r = ev["result"]
            for key in ("response", "error"):
                val = r.get(key)
                if isinstance(val, str) and val.strip():
                    parts.append(val)
    return "\n".join(parts) if parts else (raw_stdout or "")


def run_agy_image_prompt(
    prompt: str,
    work_dir: Path,
    *,
    timeout_s: int = 270,
) -> tuple[int | None, str, str]:
    """Run ``agy`` safely across platforms with stdin stream-json, UTF-8 decoding, and tree kill."""
    from bti.draft.providers.agy import LOCK, clean_env, find_agy, user_line

    agy_bin = find_agy()
    if not agy_bin:
        return None, "", "agy not found"

    print_timeout = max(60, int(timeout_s - 30))
    cmd = [
        agy_bin,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--add-dir", str(work_dir),
        "--print-timeout", f"{print_timeout}s",
    ]
    env = clean_env()
    payload = user_line(prompt)

    acquired = LOCK.acquire(timeout=max(5.0, float(timeout_s)))
    if not acquired:
        return None, "", "timed out waiting for agy lock"

    feed_path: str | None = None
    feed_file = None
    proc_obj: subprocess.Popen | None = None
    try:
        # Respect monkeypatches of subprocess.run in tests (while still sending stdin stream-json).
        if subprocess.run is not _ORIG_SUBPROCESS_RUN:
            res = subprocess.run(
                cmd,
                cwd=str(work_dir),
                env=env,
                input=payload,
                timeout=timeout_s,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                **group_kwargs(),
            )
            return res.returncode, _extract_agy_response_text(res.stdout or ""), res.stderr or ""

        fd, feed_path = tempfile.mkstemp(prefix="bti-agy-in-", suffix=".ndjson")
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload.encode("ascii"))
        feed_file = open(feed_path, "rb")
        proc_obj = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            env=env,
            stdin=feed_file,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **group_kwargs(),
        )
        try:
            stdout_raw, stderr_raw = proc_obj.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_tree(proc_obj)
            raise
        return proc_obj.returncode, _extract_agy_response_text(stdout_raw or ""), stderr_raw or ""
    finally:
        if proc_obj is not None and proc_obj.poll() is None:
            kill_tree(proc_obj)
        if feed_file is not None:
            try:
                feed_file.close()
            except OSError:
                pass
        if feed_path is not None:
            try:
                os.remove(feed_path)
            except OSError:
                pass
        LOCK.release()


# ─────────────────────────────────────────────────────────────────────────────
# Text & Easing Utilities
# ─────────────────────────────────────────────────────────────────────────────

def beats_of(spec: dict) -> list[str]:
    """Return cleaned narrative beats from ``spec['beats']``, falling back to ``[title, scene]``."""
    raw = spec.get("beats")
    if isinstance(raw, (list, tuple)):
        cleaned = [_clean_text(item) for item in raw]
        cleaned = [item for item in cleaned if item]
        if cleaned:
            return cleaned
    fallback: list[str] = []
    title = _clean_text(spec.get("title"))
    scene = _clean_text(spec.get("scene"))
    if title:
        fallback.append(title)
    if scene and scene != title:
        fallback.append(scene)
    return fallback or ["Historical Study"]


def lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def ease_in_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * x


def ease_in_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 4.0 * x * x * x if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def ease_out_back(x: float, overshoot: float = 1.35) -> float:
    x = max(0.0, min(1.0, x))
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((x - 1.0) ** 3) + overshoot * ((x - 1.0) ** 2)


def cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    u: float,
) -> tuple[float, float]:
    m = 1.0 - u
    return (
        m**3 * p0[0] + 3 * m**2 * u * p1[0] + 3 * m * u**2 * p2[0] + u**3 * p3[0],
        m**3 * p0[1] + 3 * m**2 * u * p1[1] + 3 * m * u**2 * p2[1] + u**3 * p3[1],
    )


def rot_pt_ccw(
    pt: tuple[float, float],
    pivot: tuple[float, float],
    angle_deg: float,
    scale: float = 1.0,
) -> tuple[float, float]:
    """Transform ``pt`` around ``pivot`` matching ``cv2.getRotationMatrix2D``."""
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad) * scale, math.sin(rad) * scale
    dx, dy = pt[0] - pivot[0], pt[1] - pivot[1]
    return (ca * dx + sa * dy, -sa * dx + ca * dy)


# ─────────────────────────────────────────────────────────────────────────────
# Alpha Matting, Sprite Sheet Splitting & Plate Loading
# ─────────────────────────────────────────────────────────────────────────────

def load_rgba_image(path: Path | None) -> np.ndarray | None:
    """Load an image file as uint8 RGBA, or ``None`` if unavailable."""
    if path is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        with Image.open(p) as im:
            return np.asarray(im.convert("RGBA"), dtype=np.uint8)
    except Exception:
        return None


def extract_clean_rgba(
    img_rgb: np.ndarray,
    *,
    white_thresh: int = 232,
    sat_thresh: int = 28,
) -> np.ndarray:
    """Border flood-fill alpha matting with inward color-bleed decontamination.

    Preserves bright interior highlights while removing outer near-white paper backgrounds
    and preventing milky white halos along dark ink outlines.
    """
    rgb = np.asarray(img_rgb, dtype=np.uint8)
    if rgb.ndim == 2:
        rgb = np.stack([rgb, rgb, rgb], axis=-1)
    elif rgb.shape[2] == 4:
        rgb = rgb[..., :3]
    h, w = rgb.shape[:2]
    if h < 2 or w < 2:
        out = np.zeros((h, w, 4), dtype=np.uint8)
        out[..., :3] = rgb
        return out

    rgb_max = rgb.max(axis=2)
    rgb_min = rgb.min(axis=2)
    sat = rgb_max.astype(np.int16) - rgb_min.astype(np.int16)
    luma = (
        0.299 * rgb[..., 0].astype(np.float32)
        + 0.587 * rgb[..., 1].astype(np.float32)
        + 0.114 * rgb[..., 2].astype(np.float32)
    )
    bg_cand = ((rgb_min >= white_thresh) | (luma >= white_thresh + 6)) & (sat <= sat_thresh)

    # Connected components: keep only near-white regions touching the image border as background.
    num_labels, labels = cv2.connectedComponents(bg_cand.astype(np.uint8), connectivity=4)
    if num_labels > 1:
        border_labels = np.unique(
            np.concatenate([labels[0, :], labels[h - 1, :], labels[:, 0], labels[:, w - 1]])
        )
        border_labels = border_labels[border_labels != 0]
        is_bg = np.isin(labels, border_labels)
    else:
        is_bg = np.zeros((h, w), dtype=bool)

    fg_mask = ~is_bg
    if not fg_mask.any():
        return np.zeros((h, w, 4), dtype=np.uint8)

    # Soft anti-aliased edge transition only in a narrow 2px halo adjacent to border background.
    bg_dilated = cv2.dilate(is_bg.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=1).astype(bool)
    edge_band = fg_mask & bg_dilated
    alpha = fg_mask.astype(np.float32)

    if edge_band.any():
        # Suppress bright fringe pixels right next to exterior white paper.
        edge_soft = np.clip((248.0 - luma) / max(16.0, 255.0 - float(white_thresh)), 0.0, 1.0)
        edge_tint = np.clip(sat.astype(np.float32) / max(8.0, float(sat_thresh)), 0.0, 1.0)
        edge_alpha = np.maximum(edge_soft, edge_tint * 0.92)
        alpha[edge_band] = np.minimum(alpha[edge_band], edge_alpha[edge_band])

    # Slight feathering on the silhouette mask to kill jagged stair-stepping.
    alpha_blur = cv2.GaussianBlur(alpha, (3, 3), 0.65)
    alpha = np.where(fg_mask & (~edge_band), 1.0, np.where(is_bg, 0.0, alpha_blur))

    # Inward color-bleed decontamination via distanceTransformWithLabels so dark ink outlines
    # replace milky white fringe RGB along semi-transparent border pixels.
    core_fg = (alpha >= 0.78).astype(np.uint8)
    rgb_out = rgb.copy()
    if core_fg.any() and (~core_fg.astype(bool)).any():
        # distanceTransformWithLabels computes distance to ZERO pixels, so invert core_fg.
        zero_at_core = (1 - core_fg).astype(np.uint8)
        _, nearest_labels = cv2.distanceTransformWithLabels(
            zero_at_core, cv2.DIST_L2, 3, labelType=cv2.DIST_LABEL_PIXEL
        )
        # Map each pixel label -> coordinates of the nearest solid foreground pixel.
        core_ys, core_xs = np.nonzero(core_fg)
        if core_ys.size > 0:
            max_lbl = int(nearest_labels.max())
            # Build LUT only over labels assigned to core pixels (label ids are 1..N).
            lut_y = np.zeros(max_lbl + 1, dtype=np.int32)
            lut_x = np.zeros(max_lbl + 1, dtype=np.int32)
            core_lbls = nearest_labels[core_ys, core_xs]
            lut_y[core_lbls] = core_ys
            lut_x[core_lbls] = core_xs
            decontam_mask = (alpha > 0.02) & (alpha < 0.78)
            if decontam_mask.any():
                ys, xs = np.nonzero(decontam_mask)
                lbls = nearest_labels[ys, xs]
                ny = lut_y[lbls]
                nx = lut_x[lbls]
                # Only copy when the mapped coordinate is genuinely inside the solid foreground.
                valid = core_fg[ny, nx] > 0
                rgb_out[ys[valid], xs[valid]] = rgb[ny[valid], nx[valid]]

    out = np.zeros((h, w, 4), dtype=np.uint8)
    out[..., :3] = rgb_out
    out[..., 3] = np.clip(alpha * 255.0, 0.0, 255.0).astype(np.uint8)
    return out


def split_sprite_sheet(
    sheet_rgb: np.ndarray,
    max_sprites: int = 6,
    min_area_frac: float = 0.012,
) -> list[np.ndarray]:
    """Extract clean separated RGBA sprites via connected components sorted top-to-bottom, left-to-right."""
    rgba = extract_clean_rgba(sheet_rgb)
    h, w = rgba.shape[:2]
    total_area = float(max(1, h * w))
    min_area = max(64.0, total_area * float(min_area_frac))

    # Bridge tiny thin gaps (e.g. narrow highlights or disconnected nibs) solely for grouping.
    fg_bin = (rgba[..., 3] > 28).astype(np.uint8)
    k = max(3, int(round(min(h, w) * 0.012)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    grouped = cv2.morphologyEx(fg_bin, cv2.MORPH_CLOSE, kernel, iterations=1)

    n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    candidates: list[tuple[int, float, float, int, int, int, int]] = []
    for lbl in range(1, n_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        x = int(stats[lbl, cv2.CC_STAT_LEFT])
        y = int(stats[lbl, cv2.CC_STAT_TOP])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        cx, cy = float(centroids[lbl, 0]), float(centroids[lbl, 1])
        candidates.append((area, cx, cy, x, y, bw, bh))

    if not candidates:
        # Whole sheet as one trimmed sprite if foreground exists.
        ys, xs = np.nonzero(rgba[..., 3] > 18)
        if ys.size == 0:
            return []
        pad = 6
        x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)
        y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
        return [rgba[y0:y1, x0:x1].copy()]

    # Keep the largest up to max_sprites, then sort top-to-bottom (row bands) then left-to-right.
    candidates.sort(key=lambda item: item[0], reverse=True)
    kept = candidates[: max(1, int(max_sprites))]
    row_band = max(40.0, h * 0.22)
    kept.sort(key=lambda item: (int(item[2] // row_band), item[1]))

    sprites: list[np.ndarray] = []
    for _, _, _, x, y, bw, bh in kept:
        pad = max(6, int(round(max(bw, bh) * 0.03)))
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
        crop = rgba[y0:y1, x0:x1].copy()
        if (crop[..., 3] > 20).any():
            sprites.append(crop)
    return sprites


def _collect_role_files(
    plates_dir: Path,
    work_dir: Path,
    stdout_text: str,
    roles: Sequence[str],
) -> dict[str, Path]:
    """Match generated plate image files by role stem inside plates_dir, work_dir, or stdout."""
    found: dict[str, Path] = {}
    candidates: list[Path] = []
    seen_keys: set[str] = set()

    def _add_candidate(path: Path) -> None:
        if not _safe_is_file_min_size(path, 1024):
            return
        key = _path_dedupe_key(path)
        if key not in seen_keys:
            seen_keys.add(key)
            candidates.append(path)

    for d in (plates_dir, work_dir):
        try:
            if not d.is_dir():
                continue
            entries = sorted(d.rglob("*"))
        except OSError:
            continue
        for p in entries:
            _add_candidate(p)

    for cand in extract_image_paths(stdout_text or ""):
        _add_candidate(cand)

    role_set = [r.lower() for r in roles]
    for role, role_lo in zip(roles, role_set):
        for p in candidates:
            stem = p.stem.lower()
            if stem == role_lo or stem.startswith(f"{role_lo}_") or stem.startswith(f"{role_lo}-"):
                found[role] = p
                break

    # Fallback: match substring if exact stem missed.
    for role, role_lo in zip(roles, role_set):
        if role in found:
            continue
        for p in candidates:
            if p in found.values():
                continue
            if role_lo in p.stem.lower():
                found[role] = p
                break

    # Last-resort positional fallback when exact expected count exists.
    if len(found) < len(roles):
        remaining_roles = [r for r in roles if r not in found]
        remaining_files = [p for p in candidates if p not in found.values()]
        for role, p in zip(remaining_roles, remaining_files):
            found[role] = p
    return found


def generate_story_plates(
    spec: dict,
    style: str,
    role_specs: list[tuple[str, str]],
    work_dir: Path,
    *,
    timeout_s: int = 270,
) -> dict[str, Path]:
    """Invoke ``agy`` sequentially (1-2 files) to generate story plates for a narrative explainer."""
    if os.environ.get("BTI_NO_REAL_MODELS") == "1" or not role_specs:
        return {}
    try:
        from bti.draft.providers.agy import find_agy

        agy_bin = find_agy()
    except Exception:
        return {}
    if not agy_bin:
        return {}

    plates_dir = work_dir / "plates"
    plates_dir.mkdir(parents=True, exist_ok=True)
    title = _clean_text(spec.get("title"), "Historical Narrative")
    scene = _clean_text(spec.get("scene"), title)
    beats = beats_of(spec)
    beats_block = "\n".join(f"- Beat {idx + 1}: {b}" for idx, b in enumerate(beats[:6]))

    roles = [role for role, _ in role_specs]
    file_lines = "\n".join(
        f"{idx + 1}. `{plates_dir / f'{role}.png'}` — {desc}"
        for idx, (role, desc) in enumerate(role_specs)
    )
    prompt = (
        f"Generate {len(role_specs)} image file(s) for the `{style}` fine-art explainer animation "
        f"saved directly inside {plates_dir}.\n"
        f"IMPORTANT: Invoke your `image-generator` subagent SEQUENTIALLY (one file at a time, NOT in parallel) "
        f"to avoid rate-limit / 503 bursts.\n\n"
        f"Title: {title}\n"
        f"Scene: {scene}\n"
        f"Story beats:\n{beats_block}\n\n"
        f"Files to create:\n{file_lines}\n\n"
        f"Hard rules for ALL images: NO text, NO letters, NO numbers, NO watermarks, NO borders, "
        f"NO signatures, NO modern objects. After saving all files, print the exact absolute path of each file."
    )

    try:
        returncode, stdout_text, stderr_text = run_agy_image_prompt(prompt, work_dir, timeout_s=timeout_s)
    except Exception as exc:
        logger.warning("%s agy story plate generation failed: %s", style, exc)
        return {}

    found = _collect_role_files(plates_dir, work_dir, stdout_text, roles)
    if len(found) < len(roles):
        logger.warning(
            "%s found %d/%d story plate(s) (rc=%s). stderr_tail=%r stdout_tail=%r",
            style, len(found), len(roles), returncode, stderr_text[-300:], stdout_text[-300:],
        )
    return found


ACT_ROLES: tuple[str, str, str] = ("act_1", "act_2", "act_3")
ACT_MIN_WIDTH = 640
ACT_MIN_HEIGHT = 360
ACT_MIN_STD = 2.0
ACT_MIN_PAIR_DIFF = 3.0
ACT_MIN_LOCAL_PIXEL_DIFF = 18.0
ACT_MIN_LOCAL_CHANGED_FRAC = 0.02
ACT_MIN_LOCAL_P95 = 24.0


def act_plates_cache_key(spec: dict, style: str) -> str:
    """Deterministic 12-hex cache key for a 3-act illustrated plate set."""
    title = _clean_text(spec.get("title"), "Historical Narrative")
    subtitle = _clean_text(spec.get("subtitle"))
    scene = _clean_text(spec.get("scene"), title)
    beats = beats_of(spec)
    padded_beats = list(beats[:3])
    while len(padded_beats) < 3:
        padded_beats.append(padded_beats[-1] if padded_beats else title)
    payload = json.dumps(
        ("act_plates_v2", style, title, subtitle, scene, padded_beats),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def act_plates_cache_dir(project_dir: Path, spec: dict, style: str) -> Path:
    """Return `project_dir/cache/animation_plates/<hash12>` for `spec` and `style`."""
    return Path(project_dir) / "cache" / "animation_plates" / act_plates_cache_key(spec, style)


def _decode_rgb_plate(path: Path) -> np.ndarray | None:
    try:
        with Image.open(path) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
    except Exception:
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        return None
    return rgb


def _collect_exact_role_files(
    plates_dir: Path,
    work_dir: Path,
    stdout_text: str,
    roles: Sequence[str],
    *,
    exclude_paths: Sequence[Path] = (),
) -> dict[str, Path]:
    """Match generated plate files STRICTLY by role stem (`act_1`, `act_2`, `act_3`).

    Never guesses order positionally and never reuses the same file for two roles.
    """
    candidates: list[Path] = []
    seen_keys: set[str] = {_path_dedupe_key(Path(p)) for p in exclude_paths}

    def _add(path: Path) -> None:
        if not _safe_is_file_min_size(path, 1024):
            return
        key = _path_dedupe_key(path)
        if key not in seen_keys:
            seen_keys.add(key)
            candidates.append(path)

    for d in (plates_dir, work_dir):
        try:
            if not d.is_dir():
                continue
            entries = sorted(d.rglob("*"))
        except OSError:
            continue
        for p in entries:
            _add(p)
    for cand in extract_image_paths(stdout_text or ""):
        _add(cand)

    found: dict[str, Path] = {}
    used_keys: set[str] = set()
    for role in roles:
        role_lo = role.lower()
        role_re = re.compile(rf"(?:^|[^a-z0-9]){re.escape(role_lo)}(?:$|[^a-z0-9])", re.IGNORECASE)
        for p in candidates:
            key = _path_dedupe_key(p)
            if key in used_keys:
                continue
            stem = p.stem.lower()
            if stem == role_lo or stem.startswith(f"{role_lo}_") or stem.startswith(f"{role_lo}-"):
                found[role] = p
                used_keys.add(key)
                break
        if role in found:
            continue
        for p in candidates:
            key = _path_dedupe_key(p)
            if key in used_keys:
                continue
            if role_re.search(p.stem):
                found[role] = p
                used_keys.add(key)
                break
    return found


def _plate_pair_metrics(thumb_a: np.ndarray, thumb_b: np.ndarray) -> tuple[float, float, float]:
    """Return `(mean_diff, local_changed_frac, p95_diff)` between two float32 RGB thumbnails."""
    pix_diff = np.mean(np.abs(thumb_a - thumb_b), axis=2)
    mean_diff = float(np.mean(pix_diff))
    local_frac = float(np.mean(pix_diff >= ACT_MIN_LOCAL_PIXEL_DIFF))
    p95 = float(np.percentile(pix_diff, 95))
    return mean_diff, local_frac, p95


def _plates_are_distinct(
    thumb_a: np.ndarray,
    thumb_b: np.ndarray,
    *,
    min_pair_diff: float = ACT_MIN_PAIR_DIFF,
) -> bool:
    """Return True if two act-plate thumbnails differ globally or via a localized subject change."""
    mean_diff, local_frac, p95 = _plate_pair_metrics(thumb_a, thumb_b)
    if mean_diff >= min_pair_diff:
        return True
    if min_pair_diff <= ACT_MIN_PAIR_DIFF:
        return local_frac >= ACT_MIN_LOCAL_CHANGED_FRAC and p95 >= ACT_MIN_LOCAL_P95
    return False


def _validate_single_act_plate(
    path: Path,
    *,
    min_width: int = ACT_MIN_WIDTH,
    min_height: int = ACT_MIN_HEIGHT,
    min_std: float = ACT_MIN_STD,
) -> np.ndarray | None:
    if not path.is_file():
        return None
    rgb = _decode_rgb_plate(path)
    if rgb is None:
        return None
    h, w = rgb.shape[:2]
    if w < min_width or h < min_height:
        return None
    if float(rgb.std()) < min_std:
        return None
    return rgb


def _diagnose_act_plates(
    paths: dict[str, Path] | Sequence[Path],
    *,
    min_width: int = ACT_MIN_WIDTH,
    min_height: int = ACT_MIN_HEIGHT,
    min_std: float = ACT_MIN_STD,
    min_pair_diff: float = ACT_MIN_PAIR_DIFF,
) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray] | None, str, dict[str, Path]]:
    """Validate 3 act plates and report exact failure metrics plus valid distinct roles to keep."""
    role_paths: dict[str, Path] = {}
    if isinstance(paths, dict):
        for role in ACT_ROLES:
            raw = paths.get(role)
            if raw is not None:
                role_paths[role] = Path(raw)
    else:
        if len(paths) != 3:
            return None, f"expected 3 act plates, got {len(paths)}", {}
        for role, raw in zip(ACT_ROLES, paths):
            if raw is not None:
                role_paths[role] = Path(raw)

    reasons: list[str] = []
    keep_roles: dict[str, Path] = {}
    kept_keys: set[str] = set()
    kept_arrays: dict[str, np.ndarray] = {}
    kept_thumbs: list[tuple[str, np.ndarray]] = []

    for role in ACT_ROLES:
        p = role_paths.get(role)
        if p is None:
            reasons.append(f"{role}: missing")
            continue
        key = _path_dedupe_key(p)
        if key in kept_keys:
            reasons.append(f"{role}: duplicate file path")
            continue
        if not p.is_file():
            reasons.append(f"{role}: file not found")
            continue
        rgb = _decode_rgb_plate(p)
        if rgb is None:
            reasons.append(f"{role}: unreadable image")
            continue
        h, w = rgb.shape[:2]
        if w < min_width or h < min_height:
            reasons.append(f"{role}: undersized {w}x{h}")
            continue
        std = float(rgb.std())
        if std < min_std:
            reasons.append(f"{role}: low std {std:.2f}")
            continue

        thumb = cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
        distinct = True
        for prev_role, prev_thumb in kept_thumbs:
            if not _plates_are_distinct(prev_thumb, thumb, min_pair_diff=min_pair_diff):
                mean_diff, local_frac, p95 = _plate_pair_metrics(prev_thumb, thumb)
                reasons.append(
                    f"{prev_role} vs {role}: mean_diff={mean_diff:.2f}, "
                    f"local_frac={local_frac:.3f}, p95={p95:.1f}"
                )
                distinct = False
                break
        if not distinct:
            continue

        keep_roles[role] = p
        kept_keys.add(key)
        kept_arrays[role] = rgb
        kept_thumbs.append((role, thumb))

    if len(keep_roles) == 3:
        return (kept_arrays["act_1"], kept_arrays["act_2"], kept_arrays["act_3"]), "", keep_roles
    return None, "; ".join(reasons) or "validation failed", keep_roles


def validate_act_plates(
    paths: dict[str, Path] | Sequence[Path],
    *,
    min_width: int = ACT_MIN_WIDTH,
    min_height: int = ACT_MIN_HEIGHT,
    min_std: float = ACT_MIN_STD,
    min_pair_diff: float = ACT_MIN_PAIR_DIFF,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Decode and strictly validate 3 distinct full-scene act plates.

    Returns ``(act1_rgb, act2_rgb, act3_rgb)`` or ``None`` if any role is missing,
    corrupted, undersized, blank/uniform, duplicated, or visually indistinguishable.
    """
    arrays, _reason, _keep_roles = _diagnose_act_plates(
        paths,
        min_width=min_width,
        min_height=min_height,
        min_std=min_std,
        min_pair_diff=min_pair_diff,
    )
    return arrays


def _load_cached_act_plates(cache_dir: Path | None) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    if cache_dir is None:
        return None
    d = Path(cache_dir)
    paths = {role: d / f"{role}.jpg" for role in ACT_ROLES}
    if not all(p.is_file() for p in paths.values()):
        return None
    return validate_act_plates(paths)


def _save_act_plates_cache(cache_dir: Path | None, found: dict[str, Path], arrays: tuple[np.ndarray, np.ndarray, np.ndarray]) -> None:
    if cache_dir is None:
        return
    d = Path(cache_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        for role, rgb in zip(ACT_ROLES, arrays):
            dst = d / f"{role}.jpg"
            src = found.get(role)
            if src is not None and src.suffix.lower() in (".jpg", ".jpeg") and src.is_file():
                shutil.copy2(src, dst)
            else:
                Image.fromarray(rgb, mode="RGB").save(dst, format="JPEG", quality=94)
    except OSError as exc:
        logger.warning("Could not write act plate cache %s: %s", d, exc)


def _save_partial_act_plates_cache(
    cache_dir: Path | None,
    newly_found: dict[str, Path],
    cached_roles: dict[str, Path],
) -> None:
    if cache_dir is None or not newly_found:
        return
    d = Path(cache_dir)
    kept_thumbs: list[np.ndarray] = []
    seen_keys: set[str] = set()
    for role in ACT_ROLES:
        p = cached_roles.get(role)
        if p is None:
            continue
        rgb = _validate_single_act_plate(p)
        if rgb is not None:
            seen_keys.add(_path_dedupe_key(p))
            kept_thumbs.append(cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32))
    try:
        d.mkdir(parents=True, exist_ok=True)
        for role in ACT_ROLES:
            if role in cached_roles or role not in newly_found:
                continue
            dst = d / f"{role}.jpg"
            if dst.is_file() and _validate_single_act_plate(dst) is not None:
                continue
            src = Path(newly_found[role])
            key = _path_dedupe_key(src)
            if key in seen_keys:
                continue
            rgb = _validate_single_act_plate(src)
            if rgb is None:
                continue
            thumb = cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
            if any(not _plates_are_distinct(thumb, prev) for prev in kept_thumbs):
                continue
            seen_keys.add(key)
            kept_thumbs.append(thumb)
            if src.suffix.lower() in (".jpg", ".jpeg") and src.is_file():
                shutil.copy2(src, dst)
            else:
                Image.fromarray(rgb, mode="RGB").save(dst, format="JPEG", quality=94)
    except OSError as exc:
        logger.warning("Could not write partial act plate cache %s: %s", d, exc)


def _build_act_plates_prompt(
    *,
    plates_dir: Path,
    target_roles: Sequence[str],
    ref_roles: Sequence[str],
    title: str,
    subtitle: str,
    scene: str,
    medium: str,
    beat_by_role: dict[str, str],
    retry_reason: str = "",
) -> str:
    file_lines = "\n".join(f"- `{plates_dir / f'{r}.jpg'}`" for r in target_roles)
    beat_lines = "\n".join(f"{r}.jpg — {beat_by_role[r]}" for r in target_roles)
    if ref_roles:
        ref_lines = "\n".join(
            f"- `{plates_dir / f'{r}.jpg'}` ({beat_by_role[r]})"
            for r in ACT_ROLES
            if r in ref_roles
        )
        header_block = (
            f"Create the remaining {len(target_roles)} coherent 16:9 museum-quality illustration(s) "
            f"for one historical documentary sequence.\n"
            f"Existing reference plate(s) already inside {plates_dir} (read them first for visual "
            f"continuity, do NOT overwrite them):\n"
            f"{ref_lines}\n\n"
            f"Generate and save ONLY the missing file(s) directly inside {plates_dir} as:\n"
            f"{file_lines}\n\n"
        )
        continuity_line = (
            f"Keep recurring characters, clothing, facial features, objects, scale, period and "
            f"spatial orientation consistent with the existing reference plate(s).\n\n"
        )
        closing_line = f"After saving the missing file(s), print the exact absolute path of each file."
    else:
        header_block = (
            f"Create three separate, coherent 16:9 museum-quality illustrations for one "
            f"historical documentary sequence.\n"
            f"Save them directly inside {plates_dir} as:\n"
            f"{file_lines}\n\n"
        )
        continuity_line = (
            f"Keep recurring characters, clothing, facial features, objects, scale, period and "
            f"spatial orientation consistent. Use the first image as a visual reference for the "
            f"others when supported.\n\n"
        )
        closing_line = f"After saving all three files, print the exact absolute path of each file."

    retry_block = ""
    if retry_reason:
        retry_block = (
            f"RETRY REQUIREMENT (previous attempt failed validation: {retry_reason}):\n"
            f"Make each regenerated plate at least 1280x720 with rich detail and a clearly "
            f"distinct visual composition/subject from the reference plate(s) — never duplicate "
            f"or near-duplicate an existing plate.\n\n"
        )

    return (
        f"{header_block}"
        f"{retry_block}"
        f"TITLE: {title}\n"
        f"CONTEXT: {subtitle}\n"
        f"SCENE AND CONTINUITY: {scene}\n"
        f"ART MEDIUM: {medium}\n\n"
        f"Generate sequentially (one file at a time via your `image-generator` subagent, "
        f"NOT in parallel, to avoid rate-limit / 503 bursts).\n"
        f"Generate each plate cleanly in one pass (at most one retry only if a plate has readable text "
        f"or an unmistakable factual error) so all plates finish promptly.\n\n"
        f"{beat_lines}\n\n"
        f"Each image must depict ONLY its assigned beat as one complete, self-explanatory scene.\n\n"
        f"{continuity_line}"
        f"Each image must communicate one dominant visual idea. Make the important action and "
        f"its result unmistakable. Respect exact object counts and relationships. Do not reveal "
        f"later events early.\n\n"
        f"Keep essential faces, hands and objects within the central safe composition. Leave "
        f"the lower 18% free of essential information for editorial captions.\n\n"
        f"No typography, letters, numerals, written documents with readable text, subtitles, "
        f"labels or watermark.\n\n"
        f"No sprite sheets, isolated cutouts, split panels, collages, decorative frames or "
        f"artificial UI.\n\n"
        f"Do not invent narrative props, actions or outcomes. Respect the historical period "
        f"supplied in the context.\n\n"
        f"{closing_line}"
    )


def _is_within_dir(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def generate_act_plates(
    spec: dict,
    style: str,
    style_direction: str,
    work_dir: Path,
    *,
    cache_dir: Path | None = None,
    timeout_s: int = 780,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Generate 3 sequential, visually distinct 16:9 story plates (`act_1..3.jpg`).

    Checks `cache_dir` first when provided (including incremental partial-plate resume).
    Never duplicates plate 1 into plate 2/3 and never guesses role order positionally.
    Returns ``None`` when offline, when `agy` is unavailable, or when strict validation fails.
    """
    cached = _load_cached_act_plates(cache_dir)
    if cached is not None:
        return cached

    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return None
    try:
        from bti.draft.providers.agy import find_agy

        agy_bin = find_agy()
    except Exception:
        return None
    if not agy_bin:
        return None

    work_dir = Path(work_dir)
    plates_dir = work_dir / "plates"
    plates_dir.mkdir(parents=True, exist_ok=True)
    cached_roles: dict[str, Path] = {}
    if cache_dir is not None:
        cache_d = Path(cache_dir)
        for role in ACT_ROLES:
            cand = cache_d / f"{role}.jpg"
            if _validate_single_act_plate(cand) is not None:
                dst = plates_dir / f"{role}.jpg"
                try:
                    shutil.copy2(cand, dst)
                    cached_roles[role] = dst
                except OSError as exc:
                    logger.warning("Could not restore cached act plate %s: %s", cand, exc)

    missing_roles = [r for r in ACT_ROLES if r not in cached_roles]
    if not missing_roles:
        return validate_act_plates(cached_roles)

    title = _clean_text(spec.get("title"), "Historical Narrative")
    subtitle = _clean_text(spec.get("subtitle"), title)
    scene = _clean_text(spec.get("scene"), title)
    beats = beats_of(spec)
    while len(beats) < 3:
        beats.append(beats[-1] if beats else title)
    b0, b1, b2 = beats[0], beats[1], beats[2]
    beat_by_role = dict(zip(ACT_ROLES, (b0, b1, b2)))
    medium = _clean_text(style_direction, style)

    prompt = _build_act_plates_prompt(
        plates_dir=plates_dir,
        target_roles=missing_roles,
        ref_roles=list(cached_roles.keys()),
        title=title,
        subtitle=subtitle,
        scene=scene,
        medium=medium,
        beat_by_role=beat_by_role,
    )

    try:
        returncode, stdout_text, stderr_text = run_agy_image_prompt(prompt, work_dir, timeout_s=timeout_s)
    except Exception as exc:
        logger.warning("%s agy act plate generation failed: %s", style, exc)
        return None

    newly_found = _collect_exact_role_files(
        plates_dir,
        work_dir,
        stdout_text,
        missing_roles,
        exclude_paths=list(cached_roles.values()),
    )
    found = {**cached_roles, **newly_found}
    if len(found) < 3:
        _save_partial_act_plates_cache(cache_dir, newly_found, cached_roles)
        logger.warning(
            "%s found %d/3 exact act plate(s) (rc=%s). stderr_tail=%r stdout_tail=%r",
            style, len(found), returncode, stderr_text[-300:], stdout_text[-300:],
        )
        return None

    validated, reason, keep_roles = _diagnose_act_plates(found)
    if validated is not None:
        _save_act_plates_cache(cache_dir, found, validated)
        return validated

    logger.warning(
        "%s act plates failed strict validation (%s); retrying offending role(s).",
        style, reason,
    )
    if keep_roles:
        _save_partial_act_plates_cache(cache_dir, keep_roles, cached_roles)

    retry_roles = [r for r in ACT_ROLES if r not in keep_roles]
    kept_in_plates: dict[str, Path] = {}
    for role, src_path in keep_roles.items():
        dst = plates_dir / f"{role}.jpg"
        if _path_dedupe_key(src_path) != _path_dedupe_key(dst):
            try:
                if src_path.suffix.lower() in (".jpg", ".jpeg") and src_path.is_file():
                    shutil.copy2(src_path, dst)
                else:
                    rgb = _decode_rgb_plate(src_path)
                    if rgb is not None:
                        Image.fromarray(rgb, mode="RGB").save(dst, format="JPEG", quality=94)
                    else:
                        dst = src_path
            except OSError:
                dst = src_path
        kept_in_plates[role] = dst

    kept_keys = {_path_dedupe_key(p) for p in kept_in_plates.values()}
    for role in retry_roles:
        to_remove: list[Path] = []
        old = found.get(role)
        if old is not None and _is_within_dir(old, work_dir):
            to_remove.append(old)
        role_re = re.compile(rf"(?:^|[^a-z0-9]){re.escape(role.lower())}(?:$|[^a-z0-9])", re.IGNORECASE)
        try:
            for p in plates_dir.rglob("*"):
                if p.is_file() and p.suffix.lower() in _IMAGE_EXTS and role_re.search(p.stem):
                    to_remove.append(p)
        except OSError:
            pass
        for p in to_remove:
            if _path_dedupe_key(p) in kept_keys:
                continue
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    retry_prompt = _build_act_plates_prompt(
        plates_dir=plates_dir,
        target_roles=retry_roles,
        ref_roles=list(kept_in_plates.keys()),
        title=title,
        subtitle=subtitle,
        scene=scene,
        medium=medium,
        beat_by_role=beat_by_role,
        retry_reason=reason,
    )
    try:
        retry_rc, retry_stdout, retry_stderr = run_agy_image_prompt(retry_prompt, work_dir, timeout_s=timeout_s)
    except Exception as exc:
        logger.warning("%s agy act plate targeted retry failed: %s", style, exc)
        return None

    retry_found = _collect_exact_role_files(
        plates_dir,
        work_dir,
        retry_stdout,
        retry_roles,
        exclude_paths=list(kept_in_plates.values()),
    )
    merged = {**kept_in_plates, **retry_found}
    if len(merged) < 3:
        _save_partial_act_plates_cache(cache_dir, retry_found, kept_in_plates)
        logger.warning(
            "%s targeted retry found %d/3 exact act plate(s) (rc=%s). stderr_tail=%r stdout_tail=%r",
            style, len(merged), retry_rc, retry_stderr[-300:], retry_stdout[-300:],
        )
        return None

    validated_retry, reason_retry, _ = _diagnose_act_plates(merged)
    if validated_retry is None:
        logger.warning(
            "%s act plates failed strict validation after retry (%s).",
            style, reason_retry,
        )
        return None

    _save_act_plates_cache(cache_dir, merged, validated_retry)
    return validated_retry


# ─────────────────────────────────────────────────────────────────────────────
# Smooth Sub-Pixel Compositing & Ink-to-Watercolor Reveal
# ─────────────────────────────────────────────────────────────────────────────

def composite_rgba(
    dst_rgb: np.ndarray,
    sprite_rgba: np.ndarray,
    cx: float,
    cy: float,
    *,
    scale: float = 1.0,
    angle_deg: float = 0.0,
    alpha_mul: float = 1.0,
    flip_x: bool = False,
    pivot_xy: tuple[float, float] | None = None,
) -> None:
    """Alpha-composite an RGBA sprite onto a float32/uint8 RGB canvas via float-precision warpAffine."""
    if alpha_mul <= 0.002 or scale <= 0.001 or sprite_rgba.size == 0:
        return
    src = sprite_rgba[:, ::-1] if flip_x else sprite_rgba
    sh, sw = src.shape[:2]
    if pivot_xy is None:
        px, py = (sw - 1) * 0.5, (sh - 1) * 0.5
    else:
        px = (sw - 1 - pivot_xy[0]) if flip_x else pivot_xy[0]
        py = pivot_xy[1]

    ch, cw = dst_rgb.shape[:2]
    M = cv2.getRotationMatrix2D((float(px), float(py)), float(angle_deg), float(scale))
    M[0, 2] += float(cx) - float(px)
    M[1, 2] += float(cy) - float(py)

    corners = np.array([[0, 0, 1], [sw, 0, 1], [sw, sh, 1], [0, sh, 1]], dtype=np.float32)
    dst_c = (M @ corners.T).T
    x0 = max(0, int(math.floor(dst_c[:, 0].min())) - 2)
    y0 = max(0, int(math.floor(dst_c[:, 1].min())) - 2)
    x1 = min(cw, int(math.ceil(dst_c[:, 0].max())) + 2)
    y1 = min(ch, int(math.ceil(dst_c[:, 1].max())) + 2)
    if x1 <= x0 or y1 <= y0:
        return

    M_roi = M.copy()
    M_roi[0, 2] -= x0
    M_roi[1, 2] -= y0
    interp = cv2.INTER_AREA if scale < 0.72 else cv2.INTER_LINEAR
    warped = cv2.warpAffine(
        src,
        M_roi,
        (x1 - x0, y1 - y0),
        flags=interp,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    a = (warped[..., 3:4].astype(np.float32) / 255.0) * float(alpha_mul)
    rgb = warped[..., :3].astype(np.float32)
    roi = dst_rgb[y0:y1, x0:x1]
    if dst_rgb.dtype == np.uint8:
        blended = roi.astype(np.float32) * (1.0 - a) + rgb * a
        dst_rgb[y0:y1, x0:x1] = np.clip(blended, 0.0, 255.0).astype(np.uint8)
    else:
        dst_rgb[y0:y1, x0:x1] = roi * (1.0 - a) + rgb * a


def make_ink_line_layer(rgba: np.ndarray) -> np.ndarray:
    """Create a sepia iron-gall contour layer for an RGBA sprite preserving its silhouette."""
    gray = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32)
    g1 = cv2.GaussianBlur(gray, (3, 3), 0.7)
    g2 = cv2.GaussianBlur(gray, (9, 9), 2.0)
    edge = np.clip((g2 - g1) * 0.095, 0.0, 1.0)
    tone = np.clip((185.0 - gray) / 145.0, 0.0, 1.0)
    ink = np.clip(edge * 1.15 + tone * 0.58, 0.0, 0.96)
    paper_f = np.array(PAPER, dtype=np.float32)[None, None, :]
    sepia_f = np.array((56.0, 42.0, 30.0), dtype=np.float32)[None, None, :]
    out = np.zeros_like(rgba, dtype=np.uint8)
    out[..., :3] = np.clip(paper_f * (1.0 - ink[..., None]) + sepia_f * ink[..., None], 0.0, 255.0).astype(np.uint8)
    out[..., 3] = np.clip(rgba[..., 3].astype(np.float32) * np.clip(ink * 1.45, 0.10, 1.0), 0.0, 255.0).astype(np.uint8)
    return out


def ink_reveal_rgba(
    sprite_rgba: np.ndarray,
    progress: float,
    *,
    direction: str = "bottom_to_top",
    wash_lag: float = 0.28,
    ink_layer: np.ndarray | None = None,
) -> np.ndarray:
    """Return an RGBA frame blending progressive iron-gall ink contours into full watercolor wash."""
    p = max(0.0, min(1.0, float(progress)))
    if p <= 0.001:
        return np.zeros_like(sprite_rgba, dtype=np.uint8)
    if p >= 0.999:
        return sprite_rgba

    sh, sw = sprite_rgba.shape[:2]
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    if direction in ("bottom_to_top", "bottom_up"):
        coord = 1.0 - (yy / max(1.0, sh - 1))
    elif direction in ("left_to_right", "left_right"):
        coord = xx / max(1.0, sw - 1)
    elif direction in ("right_to_left", "right_left"):
        coord = 1.0 - (xx / max(1.0, sw - 1))
    else:
        coord = yy / max(1.0, sh - 1)

    wave = 0.055 * np.sin(xx * 0.045 + yy * 0.032)
    c_warped = coord + wave

    ink_p = p * (1.0 + wash_lag)
    wash_p = ((p - wash_lag) / max(0.01, 1.0 - wash_lag) if p > wash_lag else 0.0) * 1.12

    ink_mask = np.clip((ink_p - c_warped) / 0.12, 0.0, 1.0)
    wash_mask = np.clip((wash_p - c_warped) / 0.22, 0.0, 1.0)
    wash_mask = wash_mask * wash_mask * (3.0 - 2.0 * wash_mask)

    ink_rgba = ink_layer if ink_layer is not None else make_ink_line_layer(sprite_rgba)
    ir = ink_rgba[..., :3].astype(np.float32)
    fr = sprite_rgba[..., :3].astype(np.float32)
    ia = ink_rgba[..., 3].astype(np.float32) / 255.0
    fa = sprite_rgba[..., 3].astype(np.float32) / 255.0

    out = np.zeros_like(sprite_rgba, dtype=np.uint8)
    out[..., :3] = np.clip(ir * (1.0 - wash_mask[..., None]) + fr * wash_mask[..., None], 0.0, 255.0).astype(np.uint8)
    out_a = (ia * ink_mask) * (1.0 - wash_mask) + (fa * wash_mask)
    out[..., 3] = np.clip(out_a * 255.0, 0.0, 255.0).astype(np.uint8)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Shared Ornamental Canvas Effects (Glows, Shadows, Ribbons, Borders, Medallions)
# ─────────────────────────────────────────────────────────────────────────────

def add_radial_glow(
    canvas: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    color_rgb: tuple[float, float, float],
    intensity: float,
) -> None:
    """Fast additive warm radial glow inside a clipped bounding box."""
    if intensity <= 0.002 or radius < 2.0:
        return
    ch, cw = canvas.shape[:2]
    x0, y0 = max(0, int(cx - radius)), max(0, int(cy - radius))
    x1, y1 = min(cw, int(cx + radius + 1)), min(ch, int(cy + radius + 1))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / (radius * radius)
    mask = np.clip(1.0 - d2, 0.0, 1.0)
    falloff = (mask * mask * mask) * intensity
    col = np.array(color_rgb, dtype=np.float32)[None, None, :]
    canvas[y0:y1, x0:x1] = np.clip(canvas[y0:y1, x0:x1] + col * falloff[..., None], 0.0, 255.0)


def draw_contact_shadow(
    canvas: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    opacity: float = 0.42,
    color_rgb: tuple[float, float, float] = (28.0, 20.0, 14.0),
) -> None:
    """Soft grounded elliptical contact shadow blended onto float32 RGB canvas."""
    if opacity <= 0.005 or rx < 2.0 or ry < 1.0:
        return
    ch, cw = canvas.shape[:2]
    pad = 1.45
    x0, y0 = max(0, int(cx - rx * pad)), max(0, int(cy - ry * pad))
    x1, y1 = min(cw, int(cx + rx * pad + 1)), min(ch, int(cy + ry * pad + 1))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
    a = np.clip(1.0 - d / 1.25, 0.0, 1.0)
    a = (a * a) * opacity
    col = np.array(color_rgb, dtype=np.float32)[None, None, :]
    canvas[y0:y1, x0:x1] = canvas[y0:y1, x0:x1] * (1.0 - a[..., None]) + col * a[..., None]


def draw_manuscript_border(
    canvas: np.ndarray,
    alpha: float,
    *,
    gold_rgb: tuple[float, float, float] = (188.0, 148.0, 62.0),
    ink_rgb: tuple[float, float, float] = (66.0, 50.0, 36.0),
    margin: int = 32,
) -> None:
    """Delicate double-ruled antique gold and sepia illuminated manuscript frame."""
    if alpha <= 0.01:
        return
    overlay = canvas.copy()
    m1, m2, m3 = margin, margin + 10, margin + 16
    cv2.rectangle(overlay, (m1, m1), (W - m1, H - m1), ink_rgb, 2, cv2.LINE_AA)
    cv2.rectangle(overlay, (m2, m2), (W - m2, H - m2), gold_rgb, 2, cv2.LINE_AA)
    cv2.rectangle(overlay, (m3, m3), (W - m3, H - m3), ink_rgb, 1, cv2.LINE_AA)
    for cx, cy in ((m2, m2), (W - m2, m2), (m2, H - m2), (W - m2, H - m2)):
        sx = 1 if cx < W / 2 else -1
        sy = 1 if cy < H / 2 else -1
        cv2.circle(overlay, (cx, cy), 11, gold_rgb, -1, cv2.LINE_AA)
        cv2.circle(overlay, (cx, cy), 11, ink_rgb, 2, cv2.LINE_AA)
        cv2.circle(overlay, (cx, cy), 4, (243.0, 224.0, 152.0), -1, cv2.LINE_AA)
        cv2.line(overlay, (cx + sx * 16, cy), (cx + sx * 64, cy), gold_rgb, 2, cv2.LINE_AA)
        cv2.line(overlay, (cx, cy + sy * 16), (cx, cy + sy * 64), gold_rgb, 2, cv2.LINE_AA)
        cv2.circle(overlay, (cx + sx * 64, cy), 3, gold_rgb, -1, cv2.LINE_AA)
        cv2.circle(overlay, (cx, cy + sy * 64), 3, gold_rgb, -1, cv2.LINE_AA)
    canvas[:] = canvas * (1.0 - alpha) + overlay * alpha


def draw_gold_ribbon(
    canvas: np.ndarray,
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    head: float,
    tail: float,
    alpha: float,
    thick: float = 5.5,
) -> None:
    """Draw a tapered calligraphic antique-gold Bézier ribbon with glowing dust motes."""
    if alpha <= 0.01 or head <= tail + 0.01:
        return
    ov = canvas.copy()
    n = 56
    pts = [cubic_bezier(p0, p1, p2, p3, max(0.0, min(1.0, tail + (head - tail) * (k / n)))) for k in range(n + 1)]
    for k in range(n):
        u_seg = k / max(1, n - 1)
        taper = math.sin(u_seg * math.pi) ** 0.55
        w_core = max(1, int(round(thick * (0.22 + 0.95 * taper))))
        a_pt = (int(round(pts[k][0])), int(round(pts[k][1])))
        b_pt = (int(round(pts[k + 1][0])), int(round(pts[k + 1][1])))
        cv2.line(ov, a_pt, b_pt, (138.0, 96.0, 26.0), w_core + 3, cv2.LINE_AA)
        cv2.line(ov, a_pt, b_pt, (238.0, 194.0, 74.0), w_core, cv2.LINE_AA)
        if w_core >= 3:
            cv2.line(ov, a_pt, b_pt, (255.0, 244.0, 184.0), max(1, w_core // 3), cv2.LINE_AA)
    for k in range(10):
        s = tail + (head - tail) * (k / 9.0)
        pt = cubic_bezier(p0, p1, p2, p3, max(0.0, min(1.0, s)))
        jx = math.sin(k * 5.7 + head * 18.0) * 16.0
        jy = math.cos(k * 4.3 + head * 15.0) * 14.0
        add_radial_glow(ov, pt[0] + jx, pt[1] + jy, 14.0, (255.0, 224.0, 118.0), 0.50)
    tip = cubic_bezier(p0, p1, p2, p3, max(0.0, min(1.0, head)))
    add_radial_glow(ov, tip[0], tip[1], 36.0, (255.0, 218.0, 102.0), 0.72)
    canvas[:] = canvas * (1.0 - alpha) + ov * alpha


def make_medallion_rgba(
    rgb: np.ndarray,
    *,
    size: int = 380,
    seed: int = 17,
    gold_ring: bool = True,
    slate_wash: float = 0.14,
) -> np.ndarray:
    """Create a sepia-ink copperplate & gold-rimmed circular medallion RGBA cutout from an artwork crop."""
    h, w = rgb.shape[:2]
    side = min(h, w)
    x0, y0 = (w - side) // 2, (h - side) // 2
    sq = cv2.resize(rgb[y0:y0 + side, x0:x0 + side], (size, size), interpolation=cv2.INTER_AREA if side > size else cv2.INTER_CUBIC)
    sketch = _make_copperplate_sketch(sq, seed=seed, crosshatch=True, slate_wash=slate_wash)
    # Warm subtle antique gold highlight tint in mid-high tones
    luma = (0.299 * sketch[..., 0] + 0.587 * sketch[..., 1] + 0.114 * sketch[..., 2]) / 255.0
    gold_lift = np.clip((luma - 0.55) / 0.45, 0.0, 1.0)[..., None]
    sketch = np.clip(sketch * (1.0 - 0.18 * gold_lift) + np.array([232.0, 198.0, 118.0], dtype=np.float32) * (0.18 * gold_lift), 0.0, 255.0)

    mask_im = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask_im)
    pad = 8
    md.ellipse([pad, pad, size - pad - 1, size - pad - 1], fill=255)
    alpha = np.asarray(mask_im, dtype=np.uint8)

    out = np.dstack([sketch.astype(np.uint8), alpha])
    if gold_ring:
        im = Image.fromarray(out, "RGBA")
        d = ImageDraw.Draw(im, "RGBA")
        d.ellipse([pad, pad, size - pad - 1, size - pad - 1], outline=(58, 40, 22, 255), width=6)
        d.ellipse([pad + 5, pad + 5, size - pad - 6, size - pad - 6], outline=(212, 170, 74, 255), width=6)
        d.ellipse([pad + 12, pad + 12, size - pad - 13, size - pad - 13], outline=(78, 56, 32, 230), width=2)
        out = np.asarray(im, dtype=np.uint8)
    return out


def make_procedural_emblem(kind: str = "seal", size: int = 340) -> np.ndarray:
    """Create a crisp antique-gold & iron-gall procedural medallion when no images are supplied."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im, "RGBA")
    cx = cy = size // 2
    r = size // 2 - 14
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(239, 227, 198, 255), outline=(59, 47, 38, 255), width=6)
    d.ellipse([cx - r + 10, cy - r + 10, cx + r - 10, cy + r - 10], outline=(196, 154, 66, 255), width=5)
    d.ellipse([cx - r + 22, cy - r + 22, cx + r - 22, cy + r - 22], outline=(98, 76, 54, 220), width=2)

    gold = (212, 168, 68, 255)
    ink = (*INK, 255)
    crimson = (146, 46, 34, 255)
    if kind == "arch":
        pts = [(cx - 56, cy + 72), (cx - 56, cy - 10), (cx, cy - 82), (cx + 56, cy - 10), (cx + 56, cy + 72)]
        d.polygon(pts, fill=(182, 154, 118, 210), outline=ink, width=4)
        d.line([(cx - 72, cy + 72), (cx + 72, cy + 72)], fill=ink, width=5)
        d.ellipse([cx - 18, cy - 28, cx + 18, cy + 8], fill=gold, outline=ink, width=3)
    elif kind == "coin":
        d.ellipse([cx - 88, cy - 88, cx + 88, cy + 88], fill=gold, outline=(96, 66, 22, 255), width=6)
        d.ellipse([cx - 68, cy - 68, cx + 68, cy + 68], outline=(252, 232, 158, 255), width=4)
        d.polygon([(cx, cy - 42), (cx + 28, cy), (cx, cy + 42), (cx - 28, cy)], fill=(238, 198, 92, 255), outline=(108, 72, 24, 255), width=3)
    else:
        for k in range(8):
            ang = k * math.pi / 4.0
            x2 = cx + math.cos(ang) * (r * 0.56)
            y2 = cy + math.sin(ang) * (r * 0.56)
            d.line([(cx, cy), (x2, y2)], fill=gold, width=4)
        d.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=crimson, outline=ink, width=4)
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=gold, outline=ink, width=2)
    return np.asarray(im, dtype=np.uint8)
