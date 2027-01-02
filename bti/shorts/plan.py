"""Short plan schema, resource resolution, validation, timeline compilation, and generation (`bti.short/2`)."""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any

from bti.media import contentbox
from bti.picks import doc as pdoc
from bti.picks.auto.shapes import region_to_box
from bti.script import store as sstore
from bti.visual import store as vstore

from . import story_gate

SCHEMA = "bti.short/2"
FORMAT = "silent_story"
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "short_plan_v2.md"
FPS = 30
DEFAULT_COVER_T = 1.4
WIDE_MIN_PCT = 72

_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_VALID_MODES = frozenset({"full_on_black", "detail_crop"})
_VALID_MOTIONS = frozenset({"hold", "push_in"})

_ERROR_DEFAULTS = {
    "short_not_published": ("after_fix", "Publish the main video before creating a Short."),
    "short_output_owner": ("no", "Check which project owns the output folder."),
    "short_plan_invalid": ("after_fix", "Fix the bti.short/2 plan schema or story-gate findings and retry."),
    "short_unknown_fact": ("after_fix", "Cite only fact IDs present in outline.facts."),
    "short_unsupported_claim": ("after_fix", "Remove claims not supported by the cited facts or narration."),
    "short_region_missing": ("after_fix", "Use a known region name from the main painting."),
    "short_media_missing": ("after_fix", "Verify the main painting image exists inside the project."),
    "short_duration_invalid": ("after_fix", "Adjust card counts or lengths so total runtime fits 26 to 38 seconds."),
    "short_render_failed": ("later", "Retry rendering the vertical video."),
    "short_audio_failed": ("later", "Check the approved music library and ffmpeg logs, then retry."),
    "short_qc_failed": ("after_fix", "Inspect the QC findings and fix the failing stream or loudness."),
    "short_publish_failed": ("later", "Retry publishing the Short to the output folder."),
}


class ShortError(Exception):
    """Structured error raised by the Short pipeline."""

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        fields: list[str] | None = None,
        retry: str | None = None,
        fix: str | None = None,
    ):
        super().__init__(detail)
        default_retry, default_fix = _ERROR_DEFAULTS.get(code, ("after_fix", "Fix the reported issue and retry."))
        self.code = code
        self.detail = detail
        self.fields = list(fields or [])
        self.retry = retry or default_retry
        self.fix = fix or default_fix

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "detail": self.detail,
            "fields": self.fields,
            "retry": self.retry,
            "fix": self.fix,
        }


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model output (stripping optional markdown code fences)."""
    try:
        return story_gate.extract_json_object(text)
    except ValueError as exc:
        raise ShortError("short_plan_invalid", str(exc)) from exc


def _is_finite_real(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _safe_project_path(pdir: Path, raw: Any, *, field_name: str = "media") -> Path:
    """Resolve a relative asset path strictly inside `pdir`, rejecting traversal, URLs, and escaping symlinks."""
    if not isinstance(raw, str) or not raw.strip():
        raise ShortError("short_media_missing", f"{field_name} path is empty", fields=[field_name])
    s = raw.strip()
    if s.startswith("//") or _URL_SCHEME_RE.match(s) or "\x00" in s:
        raise ShortError("short_media_missing", f"{field_name} path must be a local project file", fields=[field_name])
    if s.startswith(("/", "\\")):
        raise ShortError("short_media_missing", f"{field_name} path must be relative to the project", fields=[field_name])
    norm_parts = s.replace("\\", "/").split("/")
    if any(part == ".." for part in norm_parts):
        raise ShortError("short_media_missing", f"{field_name} path must not contain '..'", fields=[field_name])
    root = Path(pdir).resolve()
    candidate = root / Path(*[p for p in norm_parts if p and p != "."])
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ShortError("short_media_missing", f"{field_name} path escapes the project directory", fields=[field_name])
    return resolved


def _normalize_region_box(region_entry: Any, width: int, height: int) -> tuple[float, float, float, float] | None:
    if not isinstance(region_entry, dict):
        return None
    if "box" in region_entry and isinstance(region_entry["box"], (list, tuple)) and len(region_entry["box"]) == 4:
        b = region_entry["box"]
        if all(_is_finite_real(x) for x in b):
            x0, y0, x1, y1 = (float(x) for x in b)
            if 0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0:
                return (x0, y0, x1, y1)
        return None
    box = region_to_box(region_entry, width, height)
    if box is not None:
        return (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    x, y = region_entry.get("x"), region_entry.get("y")
    if _is_finite_real(x) and _is_finite_real(y) and width > 0 and height > 0:
        fx = min(max(float(x) / width, 0.0), 1.0)
        fy = min(max(float(y) / height, 0.0), 1.0)
        eps = 0.01
        return (max(0.0, fx - eps), max(0.0, fy - eps), min(1.0, fx + eps), min(1.0, fy + eps))
    return None


def _scale_hint_9_16(crop_h_pct: int) -> str:
    if crop_h_pct <= 45:
        return f"[close-up · {crop_h_pct}% H]"
    if crop_h_pct < WIDE_MIN_PCT:
        return f"[medium · {crop_h_pct}% H]"
    return f"[WIDE · {crop_h_pct}% H]"


def _region_label(name: str, entry: Any, crop_h_pct: int) -> str:
    scale = _scale_hint_9_16(crop_h_pct)
    desc_parts: list[str] = []
    if isinstance(entry, dict):
        for k in ("label", "note", "description"):
            val = entry.get(k)
            if isinstance(val, str) and val.strip() and val.strip().lower() not in {"region", name.lower()}:
                desc_parts.append(val.strip())
    if desc_parts:
        return f"{name} — {'; '.join(desc_parts)} {scale}"
    readable = name.replace("_", " ").lower()
    return f"{name} — {readable} {scale}"


def load_resources(pdir: Path) -> dict[str, Any]:
    """Load main painting, content box, normalized regions + labels, and heads from picks.json / visual.json."""
    pdir = Path(pdir)
    picks = pdoc.load(pdir)
    if not isinstance(picks, dict):
        raise ShortError("short_plan_invalid", "Project has no picks.json document")
    assets = picks.get("assets") if isinstance(picks.get("assets"), dict) else {}
    main_key = picks.get("main_asset")
    if not main_key or main_key not in assets:
        raise ShortError("short_region_missing", "Project picks.json has no valid main_asset")
    main = assets[main_key]
    full_image = _safe_project_path(pdir, main.get("file"), field_name="main_asset")
    if not full_image.is_file():
        raise ShortError("short_media_missing", f"Main painting file not found: {main.get('file')}", fields=["main_asset"])
    width = int(main.get("width") or 0)
    height = int(main.get("height") or 0)
    if width <= 0 or height <= 0:
        from PIL import Image
        with Image.open(full_image) as im:
            width, height = im.size

    content_box = contentbox.clean(main.get("content_box"), width, height)

    raw_regions: dict[str, Any] = {}
    if isinstance(main.get("regions"), dict):
        raw_regions.update(main["regions"])

    regions: dict[str, tuple[float, float, float, float]] = {}
    for name, entry in raw_regions.items():
        if not isinstance(name, str):
            continue
        box = _normalize_region_box(entry, width, height)
        if box is not None:
            regions[name] = box

    visual = vstore.load(pdir)
    # Fallback for legacy projects with sparse picks.json regions
    if len(regions) < 4 and isinstance(visual, dict):
        extra_sources: list[dict[str, Any]] = []
        if isinstance(visual.get("regions"), dict):
            extra_sources.append(visual["regions"])
        vmain = visual.get("main")
        if isinstance(vmain, dict) and isinstance(vmain.get("regions"), dict):
            extra_sources.append(vmain["regions"])
        for src in extra_sources:
            for name, entry in src.items():
                if not isinstance(name, str) or name in regions:
                    continue
                box = _normalize_region_box(entry, width, height)
                if box is not None:
                    raw_regions[name] = entry
                    regions[name] = box

    head_names: list[str] = []
    if isinstance(visual, dict) and isinstance(visual.get("heads"), list):
        head_names = [str(h) for h in visual["heads"] if isinstance(h, str)]
    if not head_names and isinstance(main.get("heads"), list):
        head_names = [str(h) for h in main["heads"] if isinstance(h, str)]
    if not head_names:
        for name in regions:
            if {"head", "heads", "face", "faces"}.intersection(name.lower().split("_")):
                head_names.append(name)
    heads: dict[str, tuple[float, float, float, float]] = {
        name: regions[name] for name in head_names if name in regions
    }

    from . import render as short_render

    bound_h = (
        max(1.0, min(float(height), float(content_box[3])) - max(0.0, float(content_box[1])))
        if content_box is not None
        else max(1.0, float(height))
    )
    region_crop_h_pct: dict[str, int] = {}
    region_labels: dict[str, str] = {}
    for name, box in regions.items():
        crop = short_render.compute_detail_crop(
            box, (width, height), heads=heads, content_box=content_box, zoom=1.0
        )
        crop_h_pct = int(round(100.0 * (crop[3] - crop[1]) / bound_h))
        region_crop_h_pct[name] = crop_h_pct
        region_labels[name] = _region_label(name, raw_regions.get(name), crop_h_pct)

    return {
        "pdir": pdir,
        "main_key": main_key,
        "main": main,
        "full_image": full_image,
        "width": width,
        "height": height,
        "content_box": content_box,
        "regions": regions,
        "region_crop_h_pct": region_crop_h_pct,
        "region_labels": region_labels,
        "raw_regions": raw_regions,
        "heads": heads,
    }


def _facts_map(outline: sstore.Outline | None) -> dict[str, str]:
    if outline is None:
        return {}
    return {f.id: f"({f.certainty}) {f.claim}" for f in outline.facts}


def _beats_map(narration: sstore.Narration | None) -> dict[str, str]:
    if narration is None:
        return {}
    out: dict[str, str] = {}
    for ch in narration.chapters:
        for b in ch.beats:
            out[b.id] = b.text
    return out


def _translate_gate_error(exc: ValueError) -> ShortError:
    msg = str(exc)
    low = msg.lower()
    if "fact" in low:
        return ShortError("short_unknown_fact", msg, fields=["cards"])
    if "region" in low:
        return ShortError("short_region_missing", msg, fields=["cards"])
    if "word budget" in low or "runtime" in low or "card length" in low or "wpm" in low:
        return ShortError("short_duration_invalid", msg, fields=["cards"])
    return ShortError("short_plan_invalid", msg)


def normalize_plan(plan: dict[str, Any], resources: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize a `bti.short/2` plan, deterministically assigning framing modes, motion, and climax card."""
    out = copy.deepcopy(plan)
    out["schema"] = SCHEMA
    out["format"] = FORMAT
    raw_cover = out.get("cover_t")
    out["cover_t"] = DEFAULT_COVER_T if raw_cover is None else float(raw_cover)

    cards = out.get("cards") or []
    n = len(cards)
    for i, card in enumerate(cards):
        default_mode = "full_on_black" if (i == 0 or i == n - 1) else "detail_crop"
        raw_mode = card.get("mode")
        mode = raw_mode if raw_mode in _VALID_MODES else default_mode
        card["mode"] = mode

        raw_motion = card.get("motion")
        if raw_motion in _VALID_MOTIONS:
            card["motion"] = raw_motion
        else:
            card["motion"] = "hold" if mode == "full_on_black" else "push_in"

    if n >= 2:
        allowed_climax = {c["id"] for c in cards[n // 2 : -1]}
        if out.get("climax_card") not in allowed_climax:
            out["climax_card"] = cards[-2]["id"]

    if resources is not None and "source" not in out:
        full_img = resources.get("full_image")
        if isinstance(full_img, Path):
            out["source"] = full_img.name

    return out


def compile_timeline(
    plan: dict[str, Any],
    frames: list[int] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compile integer 30fps card timings and climax timestamp onto a copy of `plan`."""
    out = copy.deepcopy(plan)
    cards = out.get("cards") or []
    if not cards:
        raise ShortError("short_plan_invalid", "Plan has no cards to compile")

    if frames is None:
        lengths = [story_gate.word_count(str(c["text"])) for c in cards]
        try:
            frames = story_gate.schedule(lengths)
        except ValueError as exc:
            raise _translate_gate_error(exc) from exc
    if len(frames) != len(cards):
        raise ShortError("short_plan_invalid", f"Frame schedule length ({len(frames)}) != card count ({len(cards)})")

    timeline: list[dict[str, Any]] = []
    cur = 0
    climax_id = out.get("climax_card") or cards[max(0, len(cards) - 2)]["id"]
    climax_t: float | None = None

    for card, f_count in zip(cards, frames):
        f_int = int(f_count)
        start_f = cur
        end_f = cur + f_int
        start_s = round(start_f / FPS, 6)
        end_s = round(end_f / FPS, 6)
        dur_s = round(f_int / FPS, 6)

        card["start_frame"] = start_f
        card["end_frame"] = end_f
        card["frames"] = f_int
        card["start_s"] = start_s
        card["end_s"] = end_s
        card["duration_s"] = dur_s

        entry = {
            "id": card["id"],
            "mode": card.get("mode", "detail_crop"),
            "motion": card.get("motion", "hold" if card.get("mode") == "full_on_black" else "push_in"),
            "region": card["region"],
            "text": card["text"],
            "start_frame": start_f,
            "end_frame": end_f,
            "frames": f_int,
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": dur_s,
        }
        timeline.append(entry)
        if card["id"] == climax_id:
            climax_t = round((start_f + end_f) / (2.0 * FPS), 4)
        cur = end_f

    if climax_t is None:
        mid_card = timeline[max(0, len(timeline) - 2)]
        climax_t = round((mid_card["start_frame"] + mid_card["end_frame"]) / (2.0 * FPS), 4)

    out["fps"] = FPS
    out["frames"] = cur
    out["duration_s"] = round(cur / FPS, 6)
    out["climax_card"] = climax_id
    out["climax_t"] = climax_t
    return out, timeline


def _crop_iou(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def validate_plan(
    plan: Any,
    pdir: Path | None = None,
    outline: sstore.Outline | None = None,
    narration: sstore.Narration | None = None,
    *,
    resources: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[int]]:
    """Validate a `bti.short/2` plan against `story_gate.check_copy` and return `(normalized_plan, frames)`."""
    if pdir is not None:
        pdir = Path(pdir)
        if resources is None:
            resources = load_resources(pdir)
        if outline is None:
            outline = sstore.load_outline(pdir)
        if narration is None:
            narration = sstore.load_narration(pdir)

    facts = _facts_map(outline)
    beats = _beats_map(narration)
    regions_map = (resources or {}).get("region_labels") or {
        k: k for k in ((resources or {}).get("regions") or {})
    }

    try:
        frames = story_gate.check_copy(plan, facts, beats, regions_map, rendered=False)
    except ValueError as exc:
        raise _translate_gate_error(exc) from exc

    assert isinstance(frames, list)
    norm = normalize_plan(plan, resources)

    crop_h_pct_map = (resources or {}).get("region_crop_h_pct") or {}
    if crop_h_pct_map:
        has_non_wide = any(pct < WIDE_MIN_PCT for pct in crop_h_pct_map.values())
        middle = norm["cards"][1:-1]
        for a, b in zip(middle, middle[1:]):
            if a.get("mode") != "detail_crop" or b.get("mode") != "detail_crop":
                continue
            ra, rb = a.get("region"), b.get("region")
            if ra == rb:
                continue
            pa, pb = crop_h_pct_map.get(ra), crop_h_pct_map.get(rb)
            if pa is not None and pb is not None and pa >= WIDE_MIN_PCT and pb >= WIDE_MIN_PCT:
                if not has_non_wide:
                    res_regions = (resources or {}).get("regions") or {}
                    sw = int((resources or {}).get("width") or 0)
                    sh = int((resources or {}).get("height") or 0)
                    if ra in res_regions and rb in res_regions and sw > 0 and sh > 0:
                        from . import render as short_render

                        heads = (resources or {}).get("heads") or {}
                        cbox = (resources or {}).get("content_box")
                        ca = short_render.compute_detail_crop(
                            res_regions[ra], (sw, sh), heads=heads, content_box=cbox, zoom=1.0
                        )
                        cb = short_render.compute_detail_crop(
                            res_regions[rb], (sw, sh), heads=heads, content_box=cbox, zoom=1.0
                        )
                        if _crop_iou(ca, cb) < 0.55:
                            continue
                raise ShortError(
                    "short_plan_invalid",
                    (
                        f"{a['id']} ({ra}, {pa}% height) and {b['id']} ({rb}, {pb}% height) "
                        "are consecutive distinct WIDE regions in 9:16 — replace at least one "
                        "with a close-up or medium region"
                    ),
                    fields=["cards"],
                )

    return norm, frames


def build_prompt(
    outline: sstore.Outline,
    narration: sstore.Narration,
    resources: dict[str, Any],
    *,
    main_title: str = "",
) -> str:
    """Build the v2 silent-story prompt using safe literal substitution (never `.format()`)."""
    template = PROMPT_PATH.read_text(encoding="utf-8")
    narr_lines: list[str] = []
    for ch in narration.chapters:
        narr_lines.append(f"## {ch.title} ({ch.role})")
        for b in ch.beats:
            narr_lines.append(f"- [{b.id}] {b.text}")
    facts_lines = [f"- {f.id} ({f.certainty}): {f.claim}" for f in outline.facts]
    labels = resources.get("region_labels") or {}
    regions_lines = [
        f"- {labels.get(name, name)}"
        for name in sorted((resources.get("regions") or {}).keys())
    ]

    replacements = {
        "{main_title}": main_title or narration.title or "(untitled)",
        "{narration}": "\n".join(narr_lines),
        "{facts}": "\n".join(facts_lines),
        "{regions}": "\n".join(regions_lines) or "(none)",
    }
    prompt = template
    for token, val in replacements.items():
        prompt = prompt.replace(token, val)
    return prompt


def _resolve_model(pdir: Path):
    from bti import agents as AG
    from bti.script import models as M
    from bti.script.providers import get_provider

    res = AG.model_for_project(pdir, "script.narration")
    av = AG.model_availability(res.model)
    if not av.get("available"):
        raise ShortError("short_plan_invalid", av.get("reason") or "script.narration model is unavailable")
    spec = M.resolve(res.model)
    if spec is None or not M.public(spec)["enabled"]:
        raise ShortError("short_plan_invalid", "script.narration model is not enabled")
    return spec, get_provider(spec["provider"])


def generate_plan(
    pdir: Path,
    outline: sstore.Outline,
    narration: sstore.Narration,
    *,
    plan: dict[str, Any] | None = None,
    resources: dict[str, Any] | None = None,
    provider=None,
    spec: dict[str, Any] | None = None,
    review_provider=None,
    main_title: str = "",
) -> tuple[dict[str, Any], list[int], dict[str, Any]]:
    """Validate a supplied `bti.short/2` plan OR generate one via LLM with up to 2 repair retries.

    Returns `(compiled_plan, frames, review_report)`.
    """
    pdir = Path(pdir)
    res = resources if resources is not None else load_resources(pdir)
    facts = _facts_map(outline)
    beats = _beats_map(narration)
    reg_labels = res.get("region_labels") or {k: k for k in (res.get("regions") or {})}

    if plan is not None:
        norm, frames = validate_plan(plan, pdir, outline, narration, resources=res)
        review_res: dict[str, Any] | None = None
        if review_provider is not None:
            try:
                review_res = story_gate.review_copy(norm, facts, beats, reg_labels, review_provider, spec or {})
            except ValueError as exc:
                raise ShortError("short_unsupported_claim", str(exc), fields=["cards"]) from exc
        compiled, timeline = compile_timeline(norm, frames)
        report = {
            "ok": True,
            "schema": SCHEMA,
            "supplied": True,
            "attempts": 0,
            "frames": compiled["frames"],
            "duration_s": compiled["duration_s"],
            "climax_t": compiled["climax_t"],
            "timeline": timeline,
            "review": review_res,
            "semantic_checked": review_res is not None,
        }
        return compiled, frames, report

    if provider is None or spec is None:
        spec, provider = _resolve_model(pdir)

    sys_msg = (
        'Return exactly one valid bti.short/2 JSON object (or {"blocked":"no supported turn"} if unsupported). '
        "No commentary, no markdown fences."
    )
    base_prompt = build_prompt(outline, narration, res, main_title=main_title)
    prompt = base_prompt
    reviewer = review_provider or provider
    last_err: ShortError | None = None

    for attempt in (1, 2, 3):
        raw = provider(spec, sys_msg, prompt, timeout=float(spec.get("timeout") or 300.0))
        blocked_detail: str | None = None
        try:
            cand = extract_json_object(raw)
            if "blocked" in cand:
                blocked_detail = f"plan blocked: {cand.get('blocked')}"
            else:
                norm, frames = validate_plan(cand, pdir, outline, narration, resources=res)
                try:
                    review_res = story_gate.review_copy(norm, facts, beats, reg_labels, reviewer, spec)
                except ValueError as exc:
                    raise ShortError("short_unsupported_claim", str(exc), fields=["cards"]) from exc
                compiled, timeline = compile_timeline(norm, frames)
                report = {
                    "ok": True,
                    "schema": SCHEMA,
                    "supplied": False,
                    "attempts": attempt,
                    "frames": compiled["frames"],
                    "duration_s": compiled["duration_s"],
                    "climax_t": compiled["climax_t"],
                    "timeline": timeline,
                    "review": review_res,
                    "semantic_checked": True,
                }
                return compiled, frames, report
        except ShortError as exc:
            last_err = exc
            if attempt == 3:
                raise
            prompt = (
                base_prompt
                + f"\n\n### Repair Needed (Attempt {attempt})\n"
                + f"Your previous draft failed validation ({exc.code}): {exc.detail}\n"
                + f"Previous draft:\n{str(raw)[:8000]}\n\n"
                + "Fix ONLY the reported issue(s) while keeping all valid cards, citations, and structure intact. "
                + "Return exactly one corrected bti.short/2 JSON object."
            )
        if blocked_detail is not None:
            raise ShortError("short_plan_invalid", blocked_detail)

    raise last_err or ShortError("short_plan_invalid", "Failed to generate a valid bti.short/2 plan")


def short_dir(pdir: Path) -> Path:
    return Path(pdir) / "short"


def save_plan(pdir: Path, plan: dict[str, Any]) -> Path:
    out = short_dir(pdir) / "short.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    sstore.write_json_atomic(out, plan, levels=2)
    return out
