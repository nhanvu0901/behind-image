"""Short plan schema, resource resolution, validation, grounding check, and generation (`bti.short/1`)."""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from bti.picks import doc as pdoc
from bti.picks.auto.shapes import region_to_box
from bti.script import store as sstore
from bti.visual import store as vstore

SCHEMA = "bti.short/1"
CTA_TEXT = "THE FULL STORY ↓"
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "short_plan.md"

ANGLE_KINDS = frozenset({
    "hidden_detail",
    "technical_discovery",
    "visual_contradiction",
    "unexpected_context",
    "artist_decision",
})
LAYOUTS = frozenset({
    "hook",
    "full_bleed",
    "evidence_split",
    "animation_showcase",
    "cta_handoff",
})
HOOK_VARIANTS = frozenset({
    "hook_scan",
    "hook_pan",
    "hook_reveal",
})
POINTER_KINDS = frozenset({"circle", "highlight"})

TOP_KEYS = frozenset({
    "schema",
    "title",
    "description",
    "hook_text",
    "cta_text",
    "cover_t",
    "angle_kind",
    "beats",
    "shots",
})
BEAT_KEYS = frozenset({"id", "text", "facts"})
SHOT_KEYS = frozenset({"beats", "layout", "region", "variant", "region_b", "media", "media_in", "pointer"})
POINTER_KEYS = frozenset({"kind", "region"})

MIN_WORDS = 80
MAX_WORDS = 125
TARGET_WORDS_MIN = 90
TARGET_WORDS_MAX = 105
MAX_SENTENCE_WORDS = 20
COVER_T_MIN = 0.3
COVER_T_MAX = 4.8

_BEAT_ID_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_SENT_SPLIT_RE = re.compile(r"[.!?]+")
_NUMBER_RE = re.compile(r"(?<!\w)\d[\d,]*(?:\.\d+)?(?!\w)")
_COMMON_CAP_WORDS = frozenset({
    "I", "A", "An", "The", "And", "But", "Or", "If", "In", "On", "At", "To", "Of", "For",
    "From", "By", "With", "Over", "Under", "Inside", "Look", "Now", "Watch", "Tap", "See",
    "Here", "There", "This", "That", "These", "Those", "What", "Who", "Where", "When", "Why",
    "How", "He", "She", "They", "We", "You", "It", "His", "Her", "Their", "Our", "Your", "Its",
    "Not", "No", "Yes", "Just", "Even", "Still", "Only", "First", "Next", "Then", "Yet",
    "Scans", "Painted", "Winter", "Summer", "Spring", "Autumn", "Fall", "Related", "Video",
    "Full", "Story", "Short", "Painting", "Panel", "Canvas", "Snow", "Hunter", "Hunters",
    "Tree", "Trees", "Coat", "Set", "Seasons", "Notice", "Check", "Follow", "Zoom",
})

_ERROR_DEFAULTS = {
    "short_not_published": ("after_fix", "Publish the main video before creating a Short."),
    "short_output_owner": ("no", "Check which project owns the output folder."),
    "short_plan_invalid": ("after_fix", "Fix the Short plan schema or fields and retry."),
    "short_unknown_fact": ("after_fix", "Cite only fact IDs present in outline.facts."),
    "short_unsupported_claim": ("after_fix", "Remove claims not supported by the cited facts or narration."),
    "short_region_missing": ("after_fix", "Use a known region name or a valid normalized [x0, y0, x1, y1] box."),
    "short_media_missing": ("after_fix", "Use an existing registered video asset inside the project."),
    "short_duration_invalid": ("after_fix", "Adjust the spoken word count so voice duration fits 35-55 seconds."),
    "short_alignment_failed": ("after_fix", "Check Whisper aligner availability and audio clarity."),
    "short_render_failed": ("later", "Retry rendering the vertical video."),
    "short_audio_failed": ("later", "Check the audio mix and ffmpeg logs, then retry."),
    "short_qc_failed": ("after_fix", "Inspect the QC findings and fix the failing stream or loudness."),
    "short_publish_failed": ("later", "Retry publishing the Short to the output folder."),
}


class ShortError(Exception):
    """Structured error raised by the Short pipeline (maps to section 10.2 error codes)."""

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


def _is_finite_real(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _check_no_em_dash(text: str, field_name: str) -> None:
    if "\u2014" in text:
        raise ShortError(
            "short_plan_invalid",
            f"{field_name} must not contain an em dash (U+2014)",
            fields=[field_name],
        )


def _safe_project_path(pdir: Path, raw: Any, *, field_name: str = "media") -> Path:
    """Resolve a relative asset path strictly inside `pdir`, rejecting traversal, URLs, and escaping symlinks."""
    if not isinstance(raw, str) or not raw.strip():
        raise ShortError("short_media_missing", f"{field_name} path is empty", fields=[field_name])
    s = raw.strip()
    if s.startswith("//") or _URL_SCHEME_RE.match(s) or "\x00" in s:
        raise ShortError("short_media_missing", f"{field_name} path must be a local project file, not a URL or drive path", fields=[field_name])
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
    # Fall back to point with tiny box if only (x, y) exists
    x, y = region_entry.get("x"), region_entry.get("y")
    if _is_finite_real(x) and _is_finite_real(y) and width > 0 and height > 0:
        fx = min(max(float(x) / width, 0.0), 1.0)
        fy = min(max(float(y) / height, 0.0), 1.0)
        eps = 0.01
        return (max(0.0, fx - eps), max(0.0, fy - eps), min(1.0, fx + eps), min(1.0, fy + eps))
    return None


def load_resources(pdir: Path) -> dict[str, Any]:
    """Load approved main painting, normalized regions, heads, video assets, and animation ID map from picks + visual."""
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

    raw_regions = main.get("regions") if isinstance(main.get("regions"), dict) else {}
    regions: dict[str, tuple[float, float, float, float]] = {}
    for name, entry in raw_regions.items():
        if not isinstance(name, str):
            continue
        box = _normalize_region_box(entry, width, height)
        if box is not None:
            regions[name] = box

    visual = vstore.load(pdir)
    animation_map: dict[str, str] = {}
    head_names: list[str] = []
    if isinstance(visual, dict):
        for anim in visual.get("animations") or []:
            if not isinstance(anim, dict):
                continue
            aid = anim.get("id")
            pic = anim.get("picture")
            status = anim.get("status")
            if isinstance(aid, str) and aid and isinstance(pic, str) and pic and (status in (None, "ready")):
                animation_map[aid] = pic
        if isinstance(visual.get("heads"), list):
            head_names = [str(h) for h in visual["heads"] if isinstance(h, str)]
    if not head_names and isinstance(main.get("heads"), list):
        head_names = [str(h) for h in main["heads"] if isinstance(h, str)]
    if not head_names:
        # Infer from region names matching face/head tokens when no explicit list is recorded
        for name in regions:
            if {"head", "heads", "face", "faces"}.intersection(name.lower().split("_")):
                head_names.append(name)
    heads: dict[str, tuple[float, float, float, float]] = {
        name: regions[name] for name in head_names if name in regions
    }

    videos: dict[str, dict[str, Any]] = {}
    for key, asset in assets.items():
        if not isinstance(asset, dict):
            continue
        kind = str(asset.get("kind") or "").lower()
        fpath = asset.get("file")
        is_video = kind == "video" or (isinstance(fpath, str) and Path(fpath).suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"})
        if not is_video or not isinstance(fpath, str):
            continue
        try:
            resolved = _safe_project_path(pdir, fpath, field_name=f"assets.{key}")
        except ShortError:
            resolved = None
        videos[key] = {
            "key": key,
            "file": fpath,
            "path": resolved,
            "width": int(asset.get("width") or 0),
            "height": int(asset.get("height") or 0),
            "duration": float(asset["duration"]) if _is_finite_real(asset.get("duration")) else None,
        }

    return {
        "pdir": pdir,
        "main_key": main_key,
        "main": main,
        "full_image": full_image,
        "width": width,
        "height": height,
        "regions": regions,
        "raw_regions": raw_regions,
        "heads": heads,
        "assets": assets,
        "videos": videos,
        "animation_map": animation_map,
    }


def resolve_animation_ids(plan: dict[str, Any], resources: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `plan` with `visual.animations[].id` resolved to its registered asset key."""
    anim_map = resources.get("animation_map") or {}
    videos = resources.get("videos") or {}
    if not anim_map or not isinstance(plan.get("shots"), list):
        return plan
    shots = []
    changed = False
    for shot in plan["shots"]:
        if isinstance(shot, dict) and isinstance(shot.get("media"), str):
            m = shot["media"]
            if m not in videos and m in anim_map:
                shot = {**shot, "media": anim_map[m]}
                changed = True
        shots.append(shot)
    return {**plan, "shots": shots} if changed else plan


def probe_media_duration(ffprobe: list[str] | str | None, path: Path) -> float:
    """Return media duration in seconds using ffprobe, verifying a video stream exists."""
    if ffprobe is None:
        cmd_prefix = ["ffprobe"]
    elif isinstance(ffprobe, str):
        cmd_prefix = [ffprobe]
    else:
        cmd_prefix = list(ffprobe)
    cmd = [
        *cmd_prefix, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ShortError("short_media_missing", f"ffprobe could not inspect {path.name}: {exc}", fields=["media"]) from exc
    if res.returncode != 0:
        raise ShortError("short_media_missing", f"ffprobe failed on {path.name}: {res.stderr[-200:]}", fields=["media"])
    try:
        data = json.loads(res.stdout)
    except ValueError as exc:
        raise ShortError("short_media_missing", f"ffprobe returned invalid JSON for {path.name}", fields=["media"]) from exc
    streams = data.get("streams") or []
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if vstream is None:
        raise ShortError("short_media_missing", f"media file has no video stream: {path.name}", fields=["media"])
    dur_raw = vstream.get("duration") or (data.get("format") or {}).get("duration")
    try:
        dur = float(dur_raw)
    except (TypeError, ValueError) as exc:
        raise ShortError("short_media_missing", f"media file has no readable duration: {path.name}", fields=["media"]) from exc
    if not math.isfinite(dur) or dur <= 0.0:
        raise ShortError("short_media_missing", f"media file has invalid duration ({dur}): {path.name}", fields=["media"])
    return dur


def _validate_region(value: Any, regions: dict[str, tuple[float, float, float, float]], field_name: str) -> None:
    if isinstance(value, str):
        if value not in regions:
            raise ShortError("short_region_missing", f"Unknown region name {value!r} in {field_name}", fields=[field_name])
        return
    if isinstance(value, list) and len(value) == 4:
        if not all(_is_finite_real(x) for x in value):
            raise ShortError("short_region_missing", f"Region box in {field_name} must contain 4 finite numbers (no booleans)", fields=[field_name])
        x0, y0, x1, y1 = (float(x) for x in value)
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ShortError(
                "short_region_missing",
                f"Region box {value} in {field_name} must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1",
                fields=[field_name],
            )
        return
    raise ShortError("short_region_missing", f"{field_name} must be a region name or [x0, y0, x1, y1] box", fields=[field_name])


def _count_words(text: str) -> int:
    return len(text.split())


def validate_plan(
    plan: Any,
    pdir: Path | None = None,
    outline: sstore.Outline | None = None,
    *,
    resources: dict[str, Any] | None = None,
    check_media: bool = True,
    ffprobe: list[str] | str | None = None,
    shot_durations: dict[int, float] | list[float] | None = None,
) -> dict[str, Any]:
    """Strictly validate a `bti.short/1` plan dict against every rule in section 4.3.

    Returns `{"ok": True, "words": int, "warnings": [...], "media_durations": {shot_idx: float}}`.
    Raises `ShortError` on the first violated rule.
    """
    if not isinstance(plan, dict):
        raise ShortError("short_plan_invalid", "Plan must be a JSON object")

    unknown = sorted(set(plan.keys()) - TOP_KEYS)
    if unknown:
        raise ShortError("short_plan_invalid", f"Unknown top-level field(s): {', '.join(unknown)}", fields=unknown)
    missing = sorted(TOP_KEYS - set(plan.keys()))
    if missing:
        raise ShortError("short_plan_invalid", f"Missing required field(s): {', '.join(missing)}", fields=missing)

    if plan["schema"] != SCHEMA:
        raise ShortError("short_plan_invalid", f"schema must be {SCHEMA!r}, got {plan['schema']!r}", fields=["schema"])

    title = plan["title"]
    if not isinstance(title, str) or not (1 <= len(title.strip()) <= 80):
        raise ShortError("short_plan_invalid", "title must be a string of 1 to 80 characters", fields=["title"])
    _check_no_em_dash(title, "title")

    desc = plan["description"]
    if not isinstance(desc, str) or not (1 <= len(desc.strip()) <= 500):
        raise ShortError("short_plan_invalid", "description must be a string of 1 to 500 characters", fields=["description"])
    _check_no_em_dash(desc, "description")

    hook_text = plan["hook_text"]
    if not isinstance(hook_text, str) or not (2 <= _count_words(hook_text.strip()) <= 8):
        raise ShortError("short_plan_invalid", "hook_text must contain 2 to 8 words", fields=["hook_text"])
    _check_no_em_dash(hook_text, "hook_text")

    if plan["cta_text"] != CTA_TEXT:
        raise ShortError("short_plan_invalid", f"cta_text must be exactly {CTA_TEXT!r}", fields=["cta_text"])

    cover_t = plan["cover_t"]
    if not _is_finite_real(cover_t) or not (COVER_T_MIN <= float(cover_t) <= COVER_T_MAX):
        raise ShortError("short_plan_invalid", f"cover_t must be a finite number in [{COVER_T_MIN}, {COVER_T_MAX}]", fields=["cover_t"])

    if plan["angle_kind"] not in ANGLE_KINDS:
        raise ShortError("short_plan_invalid", f"angle_kind must be one of {sorted(ANGLE_KINDS)}", fields=["angle_kind"])

    beats = plan["beats"]
    if not isinstance(beats, list) or len(beats) < 2:
        raise ShortError("short_plan_invalid", "beats must be a list with at least 2 beats", fields=["beats"])

    shots = plan["shots"]
    if not isinstance(shots, list) or len(shots) < 2:
        raise ShortError("short_plan_invalid", "shots must be a list with at least 2 shots (hook and cta_handoff)", fields=["shots"])

    # Determine CTA beat IDs from last shot (validated below too)
    last_shot = shots[-1]
    cta_beat_ids: set[str] = set()
    if isinstance(last_shot, dict) and last_shot.get("layout") == "cta_handoff" and isinstance(last_shot.get("beats"), list):
        cta_beat_ids = {b for b in last_shot["beats"] if isinstance(b, str)}

    fact_ids = outline.fact_ids() if outline is not None else None
    beat_ids: list[str] = []
    seen_ids: set[str] = set()
    prev_prefix: str | None = None
    prev_num: int | None = None
    total_words = 0

    for idx, beat in enumerate(beats):
        bf = f"beats[{idx}]"
        if not isinstance(beat, dict):
            raise ShortError("short_plan_invalid", f"{bf} must be an object", fields=[bf])
        b_unknown = sorted(set(beat.keys()) - BEAT_KEYS)
        if b_unknown:
            raise ShortError("short_plan_invalid", f"{bf} has unknown field(s): {', '.join(b_unknown)}", fields=[bf])
        b_missing = sorted(BEAT_KEYS - set(beat.keys()))
        if b_missing:
            raise ShortError("short_plan_invalid", f"{bf} is missing field(s): {', '.join(b_missing)}", fields=[bf])

        bid = beat["id"]
        if not isinstance(bid, str) or not bid.strip():
            raise ShortError("short_plan_invalid", f"{bf}.id must be a non-empty string", fields=[f"{bf}.id"])
        if bid in seen_ids:
            raise ShortError("short_plan_invalid", f"Duplicate beat id {bid!r}", fields=[f"{bf}.id"])
        m = _BEAT_ID_RE.match(bid)
        if not m:
            raise ShortError("short_plan_invalid", f"{bf}.id {bid!r} must follow sequential prefix+number form (e.g. s01)", fields=[f"{bf}.id"])
        prefix, num = m.group(1), int(m.group(2))
        if prev_prefix is not None:
            if prefix != prev_prefix or num != prev_num + 1:
                raise ShortError(
                    "short_plan_invalid",
                    f"Beat IDs must be sequential ({prev_prefix}{prev_num:02d} -> got {bid})",
                    fields=[f"{bf}.id"],
                )
        prev_prefix, prev_num = prefix, num
        seen_ids.add(bid)
        beat_ids.append(bid)

        text = beat["text"]
        if not isinstance(text, str) or not text.strip():
            raise ShortError("short_plan_invalid", f"{bf}.text must be a non-empty string", fields=[f"{bf}.text"])
        _check_no_em_dash(text, f"{bf}.text")
        for sent in _SENT_SPLIT_RE.split(text):
            sent_s = sent.strip()
            if not sent_s:
                continue
            wc = _count_words(sent_s)
            if wc > MAX_SENTENCE_WORDS:
                raise ShortError(
                    "short_plan_invalid",
                    f"{bf}.text has a sentence with {wc} words (max {MAX_SENTENCE_WORDS}): {sent_s!r}",
                    fields=[f"{bf}.text"],
                )
        total_words += _count_words(text)

        facts = beat["facts"]
        if not isinstance(facts, list) or not all(isinstance(f, str) and f.strip() for f in facts):
            raise ShortError("short_plan_invalid", f"{bf}.facts must be a list of fact id strings", fields=[f"{bf}.facts"])
        if len(set(facts)) != len(facts):
            raise ShortError("short_plan_invalid", f"{bf}.facts contains duplicate fact IDs", fields=[f"{bf}.facts"])
        if fact_ids is not None:
            unknown_facts = [f for f in facts if f not in fact_ids]
            if unknown_facts:
                raise ShortError(
                    "short_unknown_fact",
                    f"{bf} cites unknown fact ID(s): {', '.join(unknown_facts)}",
                    fields=[f"{bf}.facts"],
                )
        if not facts and bid not in cta_beat_ids:
            raise ShortError(
                "short_plan_invalid",
                f"{bf} ({bid}) must cite at least one fact ID (only the final CTA beat may use facts: [])",
                fields=[f"{bf}.facts"],
            )

    if not (MIN_WORDS <= total_words <= MAX_WORDS):
        raise ShortError(
            "short_plan_invalid",
            f"Spoken word count is {total_words}; must be between {MIN_WORDS} and {MAX_WORDS}",
            fields=["beats"],
        )

    warnings: list[str] = []
    if not (TARGET_WORDS_MIN <= total_words <= TARGET_WORDS_MAX):
        warnings.append(f"word_count_off_target:{total_words}")

    # Load resources if pdir provided and resources not passed in
    if resources is None and pdir is not None:
        resources = load_resources(Path(pdir))
    regions = (resources or {}).get("regions") or {}
    videos = (resources or {}).get("videos") or {}
    res_pdir = Path(pdir) if pdir is not None else ((resources or {}).get("pdir"))

    covered_beats: list[str] = []
    media_durations: dict[int, float] = {}

    for idx, shot in enumerate(shots):
        sf = f"shots[{idx}]"
        if not isinstance(shot, dict):
            raise ShortError("short_plan_invalid", f"{sf} must be an object", fields=[sf])
        s_unknown = sorted(set(shot.keys()) - SHOT_KEYS)
        if s_unknown:
            raise ShortError("short_plan_invalid", f"{sf} has unknown field(s): {', '.join(s_unknown)}", fields=[sf])
        for req in ("beats", "layout", "region"):
            if req not in shot:
                raise ShortError("short_plan_invalid", f"{sf} is missing required field {req!r}", fields=[f"{sf}.{req}"])

        s_beats = shot["beats"]
        if not isinstance(s_beats, list) or not s_beats or not all(isinstance(b, str) for b in s_beats):
            raise ShortError("short_plan_invalid", f"{sf}.beats must be a non-empty list of beat IDs", fields=[f"{sf}.beats"])
        covered_beats.extend(s_beats)

        layout = shot["layout"]
        if layout not in LAYOUTS:
            raise ShortError("short_plan_invalid", f"{sf}.layout {layout!r} must be one of {sorted(LAYOUTS)}", fields=[f"{sf}.layout"])
        if idx == 0 and layout != "hook":
            raise ShortError("short_plan_invalid", "First shot must have layout 'hook'", fields=[f"{sf}.layout"])
        if idx > 0 and layout == "hook":
            raise ShortError("short_plan_invalid", "Only the first shot may have layout 'hook'", fields=[f"{sf}.layout"])
        if idx == len(shots) - 1 and layout != "cta_handoff":
            raise ShortError("short_plan_invalid", "Last shot must have layout 'cta_handoff'", fields=[f"{sf}.layout"])
        if idx < len(shots) - 1 and layout == "cta_handoff":
            raise ShortError("short_plan_invalid", "Only the last shot may have layout 'cta_handoff'", fields=[f"{sf}.layout"])

        if layout == "hook":
            variant = shot.get("variant")
            if variant not in HOOK_VARIANTS:
                raise ShortError(
                    "short_plan_invalid",
                    f"{sf}.variant must be one of {sorted(HOOK_VARIANTS)}",
                    fields=[f"{sf}.variant"],
                )
        elif "variant" in shot and shot["variant"] is not None:
            raise ShortError("short_plan_invalid", f"{sf}.variant is only valid for hook shots", fields=[f"{sf}.variant"])

        _validate_region(shot["region"], regions, f"{sf}.region")

        if layout == "evidence_split":
            if "region_b" not in shot:
                raise ShortError("short_plan_invalid", f"{sf} (evidence_split) requires region_b", fields=[f"{sf}.region_b"])
            _validate_region(shot["region_b"], regions, f"{sf}.region_b")
        elif "region_b" in shot and shot["region_b"] is not None:
            _validate_region(shot["region_b"], regions, f"{sf}.region_b")

        if layout == "animation_showcase":
            media_key = shot.get("media")
            if not isinstance(media_key, str) or not media_key.strip():
                raise ShortError("short_media_missing", f"{sf} (animation_showcase) requires a media key", fields=[f"{sf}.media"])
            if any(tok in media_key for tok in ("..", "/", "\\", ":")):
                raise ShortError("short_media_missing", f"{sf}.media must be a registered asset key, not a path or URL", fields=[f"{sf}.media"])
            if media_key not in videos:
                raise ShortError("short_media_missing", f"{sf}.media {media_key!r} is not a registered video asset", fields=[f"{sf}.media"])
            vinfo = videos[media_key]
            media_in = shot.get("media_in", 0.0)
            if not _is_finite_real(media_in) or float(media_in) < 0.0:
                raise ShortError("short_plan_invalid", f"{sf}.media_in must be a finite number >= 0", fields=[f"{sf}.media_in"])
            media_in_f = float(media_in)
            if check_media:
                if res_pdir is None:
                    raise ShortError("short_media_missing", f"{sf}.media cannot be verified without project directory", fields=[f"{sf}.media"])
                media_path = _safe_project_path(res_pdir, vinfo["file"], field_name=f"{sf}.media")
                if not media_path.is_file():
                    raise ShortError("short_media_missing", f"{sf}.media file is missing: {vinfo['file']}", fields=[f"{sf}.media"])
                media_dur = probe_media_duration(ffprobe, media_path)
                media_durations[idx] = media_dur
                if media_in_f >= media_dur:
                    raise ShortError(
                        "short_media_missing",
                        f"{sf}.media_in ({media_in_f:.2f}s) exceeds media duration ({media_dur:.2f}s)",
                        fields=[f"{sf}.media_in"],
                    )
                shot_dur = None
                if isinstance(shot_durations, dict):
                    shot_dur = shot_durations.get(idx)
                elif isinstance(shot_durations, list) and idx < len(shot_durations):
                    shot_dur = shot_durations[idx]
                if shot_dur is not None and media_in_f + float(shot_dur) > media_dur + 0.05:
                    raise ShortError(
                        "short_media_missing",
                        f"{sf} range [{media_in_f:.2f}, {media_in_f + float(shot_dur):.2f}]s exceeds media duration ({media_dur:.2f}s)",
                        fields=[f"{sf}.media_in"],
                    )
        elif "media" in shot and shot["media"] is not None:
            raise ShortError("short_plan_invalid", f"{sf}.media is only valid for animation_showcase shots", fields=[f"{sf}.media"])

        if "pointer" in shot and shot["pointer"] is not None:
            ptr = shot["pointer"]
            if not isinstance(ptr, dict):
                raise ShortError("short_plan_invalid", f"{sf}.pointer must be an object", fields=[f"{sf}.pointer"])
            p_unknown = sorted(set(ptr.keys()) - POINTER_KEYS)
            if p_unknown:
                raise ShortError("short_plan_invalid", f"{sf}.pointer has unknown field(s): {', '.join(p_unknown)}", fields=[f"{sf}.pointer"])
            if ptr.get("kind") not in POINTER_KINDS:
                raise ShortError("short_plan_invalid", f"{sf}.pointer.kind must be one of {sorted(POINTER_KINDS)}", fields=[f"{sf}.pointer.kind"])
            if "region" not in ptr:
                raise ShortError("short_plan_invalid", f"{sf}.pointer requires region", fields=[f"{sf}.pointer.region"])
            _validate_region(ptr["region"], regions, f"{sf}.pointer.region")

    if covered_beats != beat_ids:
        raise ShortError(
            "short_plan_invalid",
            f"shots must cover all beats in exact order once each (expected {beat_ids}, got {covered_beats})",
            fields=["shots"],
        )

    return {
        "ok": True,
        "words": total_words,
        "warnings": warnings,
        "media_durations": media_durations,
    }


def _narration_text(narration: sstore.Narration | None) -> str:
    if narration is None:
        return ""
    parts = [narration.title or ""]
    for ch in narration.chapters:
        parts.append(ch.title or "")
        for b in ch.beats:
            parts.append(b.text or "")
    return " ".join(parts)


def _extract_proper_candidates(text: str) -> list[str]:
    """Return likely proper-name tokens not at sentence start and not in common stopwords."""
    found: list[str] = []
    for sent in _SENT_SPLIT_RE.split(text):
        words = [w.strip(".,;:!?\"'()[]") for w in sent.strip().split()]
        for i, w in enumerate(words):
            if not w or len(w) < 2:
                continue
            if i == 0:
                continue
            clean = re.sub(r"['’]s$", "", w)
            if clean and clean[0].isupper() and any(ch.isalpha() for ch in clean):
                if clean not in _COMMON_CAP_WORDS and clean.lower() not in {c.lower() for c in _COMMON_CAP_WORDS}:
                    found.append(clean)
    return found


def verify_grounding(
    plan: dict[str, Any],
    outline: sstore.Outline | None,
    narration: sstore.Narration | None = None,
    *,
    provider=None,
    spec: dict[str, Any] | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Two-layer factual grounding check (deterministic Layer 1 + optional semantic Layer 2 via provider)."""
    unsupported: list[dict[str, str]] = []
    if outline is None:
        return {"facts_valid": False, "semantic_checked": False, "unsupported": [{"beat": "*", "reason": "outline missing"}]}

    facts_by_id = {f.id: f for f in outline.facts}
    narr_text = _narration_text(narration)
    narr_low = narr_text.lower()
    all_fact_claims_low = " ".join(f.claim for f in outline.facts).lower()
    narr_nums = {m.replace(",", "") for m in _NUMBER_RE.findall(narr_text + " " + " ".join(f.claim for f in outline.facts))}

    for beat in plan.get("beats") or []:
        bid = beat.get("id", "?")
        text = str(beat.get("text") or "")
        cited = list(beat.get("facts") or [])
        for fid in cited:
            if fid not in facts_by_id:
                raise ShortError("short_unknown_fact", f"Beat {bid} cites unknown fact {fid!r}", fields=["beats"])
        if not cited:
            continue
        cited_claims = " ".join(facts_by_id[fid].claim for fid in cited)
        corpus_low = (cited_claims + " " + narr_text).lower()

        # Numbers/years check (2+ digits, avoiding spelled-out small counts)
        for raw_num in _NUMBER_RE.findall(text):
            norm_num = raw_num.replace(",", "")
            if len(norm_num) >= 2 and norm_num not in narr_nums:
                unsupported.append({"beat": bid, "reason": f"number '{raw_num}' not found in cited facts or narration"})

        # Mid-sentence proper name check
        for name in _extract_proper_candidates(text):
            if name.lower() not in corpus_low and name.lower() not in narr_low and name.lower() not in all_fact_claims_low:
                unsupported.append({"beat": bid, "reason": f"proper name '{name}' not found in cited facts or narration"})

    semantic_checked = False
    if provider is not None and not unsupported:
        semantic_checked = True
        sys_msg = (
            "You are a strict fact-checker. Compare each Short beat against its cited outline facts "
            "and approved narration. Return ONLY JSON: {\"unsupported\": [{\"beat\": \"s01\", \"reason\": \"...\"}]}. "
            "Return {\"unsupported\": []} if every claim is supported."
        )
        facts_block = "\n".join(f"- {f.id} ({f.certainty}): {f.claim}" for f in outline.facts)
        beats_block = "\n".join(f"- {b['id']} [facts: {', '.join(b['facts'])}]: {b['text']}" for b in plan.get("beats") or [] if b.get("facts"))
        user_msg = f"FACTS:\n{facts_block}\n\nNARRATION:\n{narr_text}\n\nSHORT BEATS:\n{beats_block}"
        raw = provider(spec or {}, sys_msg, user_msg, timeout=timeout)
        parsed = extract_json_object(raw)
        items = parsed.get("unsupported") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            raise ShortError("short_unsupported_claim", "Semantic grounding checker returned invalid JSON")
        for item in items:
            if isinstance(item, dict) and item.get("beat"):
                unsupported.append({"beat": str(item["beat"]), "reason": str(item.get("reason") or "unsupported claim")})

    if unsupported:
        return {
            "facts_valid": False,
            "semantic_checked": semantic_checked,
            "unsupported": unsupported,
            "layer": "semantic" if semantic_checked else "deterministic",
        }
    return {
        "facts_valid": semantic_checked,
        "semantic_checked": semantic_checked,
        "unsupported": [],
        "layer": "semantic" if semantic_checked else "deterministic",
    }


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model output (stripping optional markdown code fences)."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        raise ShortError("short_plan_invalid", "Model output did not contain a JSON object")
    try:
        obj = json.loads(s[start:end + 1])
    except ValueError as exc:
        raise ShortError("short_plan_invalid", f"Model output is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise ShortError("short_plan_invalid", "Model output top-level JSON must be an object")
    return obj


def build_prompt(
    outline: sstore.Outline,
    narration: sstore.Narration,
    resources: dict[str, Any],
    *,
    main_title: str = "",
    word_budget: tuple[int, int] | None = None,
    media_durations: dict[str, float] | None = None,
) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    narr_lines = []
    for ch in narration.chapters:
        narr_lines.append(f"## {ch.title} ({ch.role})")
        for b in ch.beats:
            narr_lines.append(f"- [{b.id}] {b.text}")
    facts_lines = [f"- {f.id} ({f.certainty}): {f.claim}" for f in outline.facts]
    regions_lines = []
    for name, box in sorted((resources.get("regions") or {}).items()):
        regions_lines.append(f"- {name}: [{box[0]:.3f}, {box[1]:.3f}, {box[2]:.3f}, {box[3]:.3f}]")
    media_lines = []
    for key, info in sorted((resources.get("videos") or {}).items()):
        dur = (media_durations or {}).get(key) or info.get("duration")
        dur_txt = f"{dur:.2f}s" if _is_finite_real(dur) else "unknown duration"
        media_lines.append(f"- {key} ({dur_txt}): {info['file']}")
    replacements = {
        "{main_title}": main_title or narration.title or "(untitled)",
        "{narration}": "\n".join(narr_lines),
        "{facts}": "\n".join(facts_lines),
        "{regions}": "\n".join(regions_lines) or "(none)",
        "{media}": "\n".join(media_lines) or "(none)",
    }
    prompt = template
    for token, val in replacements.items():
        prompt = prompt.replace(token, val)
    if word_budget is not None:
        lo, hi = word_budget
        prompt += f"\n\n### Adjusted Word Budget\nWrite between {lo} and {hi} spoken English words total.\n"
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
    grounding_provider=None,
    main_title: str = "",
    check_media: bool = True,
    ffprobe: list[str] | str | None = None,
    word_budget: tuple[int, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate a supplied `plan` OR generate one via the project's model (max 1 repair retry).

    Returns `(normalized_plan, report)`.
    """
    pdir = Path(pdir)
    res = resources if resources is not None else load_resources(pdir)

    if plan is not None:
        norm = resolve_animation_ids(plan, res)
        vrep = validate_plan(norm, pdir, outline, resources=res, check_media=check_media, ffprobe=ffprobe)
        grep = verify_grounding(norm, outline, narration, provider=grounding_provider, spec=spec)
        if grep["unsupported"]:
            reasons = "; ".join(f"{u['beat']}: {u['reason']}" for u in grep["unsupported"])
            raise ShortError("short_unsupported_claim", f"Unsupported claim(s): {reasons}", fields=["beats"])
        return norm, {**vrep, "grounding": grep, "supplied": True, "attempts": 0}

    if provider is None or spec is None:
        spec, provider = _resolve_model(pdir)

    sys_msg = "Return exactly one valid bti.short/1 JSON object. No commentary, no markdown fences."
    base_prompt = build_prompt(outline, narration, res, main_title=main_title, word_budget=word_budget)
    last_err: ShortError | None = None
    prompt = base_prompt

    for attempt in (1, 2):
        raw = provider(spec, sys_msg, prompt, timeout=float(spec.get("timeout") or 300.0))
        try:
            cand = extract_json_object(raw)
            norm = resolve_animation_ids(cand, res)
            vrep = validate_plan(norm, pdir, outline, resources=res, check_media=check_media, ffprobe=ffprobe)
            grep = verify_grounding(norm, outline, narration, provider=grounding_provider or provider, spec=spec)
            if grep["unsupported"]:
                reasons = "; ".join(f"{u['beat']}: {u['reason']}" for u in grep["unsupported"])
                raise ShortError("short_unsupported_claim", f"Unsupported claim(s): {reasons}", fields=["beats"])
            return norm, {**vrep, "grounding": grep, "supplied": False, "attempts": attempt}
        except ShortError as exc:
            last_err = exc
            if attempt == 2:
                raise
            prompt = (
                base_prompt
                + f"\n\n### Repair Needed\nYour previous JSON failed validation ({exc.code}): {exc.detail}\n"
                + "Return a single corrected bti.short/1 JSON object fixing this error."
            )

    raise last_err or ShortError("short_plan_invalid", "Failed to generate a valid Short plan")


def short_dir(pdir: Path) -> Path:
    return Path(pdir) / "short"


def save_plan(pdir: Path, plan: dict[str, Any]) -> Path:
    out = short_dir(pdir) / "short.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    sstore.write_json_atomic(out, plan, levels=2)
    return out
