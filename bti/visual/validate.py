"""Non-destructive shape and visual-script validity checks.

Checks use timing and, where provided, the picks record as evidence. Semantic
claims that cannot be decided from these inputs remain a matter for review.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from bti import textfold
from bti.picks.auto.shapes import clean_box, region_to_box
from bti.style_defaults import DEFAULT_STYLE
import re
from .helpers import found_clip, show_parts, unused_wants
from .helpers import BORROWED_RETURNS_HINT, MAX_BORROWED_SHOWINGS, borrowed_showing_starts, resolve_animation, resolve_want, visible_pair_parts
from .helpers import OPENING_REGION_MIN_AREA, OPENING_REGION_MIN_SPAN, OPENING_VIEW_MIN_S, cast_member, closing_lines, lines_in_role, explainer_show, moment_words, number_rows, opening_bridge_start, relation_names, opening_region_fits, point_is_person, sentence_for_word, show_matches, thing_repeated_later, thing_shown, turn_lines
from .schema import MAX_ANIMATIONS_PER_VIDEO, NARRATIVE_STYLES, VALIDATOR
from bti.engine import limits as EL

SUBTITLE_MAX_WORDS = 8
CLOSING_VIEW_FIX = ("Give the whole closing chapter one view: the subject of the video as a whole. "
                    "Mark the things its sentences name on that view.")
_YEAR_NUMBER = re.compile(r"(?<!\w)\d{2,}(?!\w)")
_SOURCE_PARAGRAPH_ID = re.compile(r"^\[[A-Z]+-\d+\]", re.MULTILINE)
_PICTURE_TEXT_FIELDS = ("caption", "caption_by", "title", "description", "artist", "maker", "year", "date", "period")


def valid_choice_box(box) -> bool:
    """The chooser's box uses the whole picture, with strict fractional bounds."""
    return (isinstance(box, list) and len(box) == 4
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
            and box[0] < box[2] and box[1] < box[3])


def _region_box(region: dict, asset: dict):
    """The region's box in fractions of the painting; a bare point is a box of no size; None when unknown."""
    if "box" in region:      # A new region in out/regions.json is already in fractions of the painting.
        box, _ = clean_box(region["box"], "region")
        return box
    box = region_to_box(region, asset.get("width"), asset.get("height"))
    if box is None:
        from bti.engine.viewchecks import region_point_box
        point = region_point_box(region)
        if point and point[:2] == point[2:] and not region.get("rx"):
            return (0.0, 0.0, 0.0, 0.0)
    return box


def _region_area_share(region: dict, asset: dict) -> float | None:
    box = _region_box(region, asset)
    return (box[2] - box[0]) * (box[3] - box[1]) if box else None


OPENING_REGION_FIX = ("In the opening use only the whole painting, the group of people, one whole figure or one whole part of the work, "
                      f"in a region covering at least {OPENING_REGION_MIN_AREA:.0%} of the painting or running at least "
                      f"{OPENING_REGION_MIN_SPAN:.0%} of its height or width; mark a small thing with `point` inside that wider view. "
                      "Only the sentence that tells the turn may travel closer, to a thing too small to make out in the wide view.")


# Explainers that take the painting off the screen or fill it with text (TIME-01, TREE-01, a NUM-01 comparison) stand only in the
# middle of a video: never as the viewer arrives (the same second as viewchecks.EARLY_S), in the closing chapter or in the outro.
EXPLAINER_EARLY_S = EL.EARLY_S                      # one rule with the storyboard check
CLIPS_PER_VIDEO = (2, 6)            # two to six clips in a video (hard floor of 2 during planning; relaxed ceiling for history-heavy works)
CLIPS_MIN_VIDEO_SECONDS = 120.0     # only full videos (at least 2 minutes and 12 middle moments) require the 2-clip minimum
CLIPS_MIN_MIDDLE_MOMENTS = 12


def _clip_rules(doc: dict, timing: dict, beats: dict, cold_ids: set, closing_line_ids: set, issue) -> None:
    """The clip rules of the visual plan (skills/visual_plan/PLAN.template.md): CLIPS_PER_VIDEO[0] to CLIPS_PER_VIDEO[1] clips in a video,
    never two clips in a row, none in the cold open or the close. Emitted as warnings here so saved plans, repairs, edits and refuse-clip
    never break; `check.run_check` promotes `clips_too_few` and `clips_too_many` to blocking errors during planning."""
    clips = {w["id"]: w for w in doc["wanted"] if w.get("kind") == "clip"}
    by_picture = {w["picture"]: w["id"] for w in clips.values() if w.get("status") == "found" and w.get("picture")}
    def clip_of(moment):
        for part in show_parts(moment.get("show")):
            if part.get("want") in clips:
                wanted = clips[part["want"]]
                if wanted.get("status") == "none":
                    continue            # no footage was found: the moment shows its `else`
                return part["want"]
            if part.get("picture") in by_picture:
                return by_picture[part["picture"]]
        return None
    shown = [(m, clip_of(m)) for m in doc["moments"]]
    words = timing.get("words") or []
    duration = timing.get("duration") if isinstance(timing.get("duration"), (int, float)) else (words[-1]["e"] if words else 0.0)
    middle = [m for m in doc["moments"]
              if (beats.get(m["line"]) or {}).get("chapter") not in cold_ids and m["line"] not in closing_line_ids]
    asked = [w["id"] for w in clips.values() if w.get("status") != "none"]
    if duration >= CLIPS_MIN_VIDEO_SECONDS and len(middle) >= CLIPS_MIN_MIDDLE_MOMENTS and len(asked) < CLIPS_PER_VIDEO[0]:
        issue("V4", None, f"The plan asks for {len(asked)} clip(s); a video must have {CLIPS_PER_VIDEO[0]} to {CLIPS_PER_VIDEO[1]} clips. "
              f"Ask for at least {CLIPS_PER_VIDEO[0]} clips on middle-chapter lines where moving footage shows a craft, place, custom or motion "
              f"(prefer 3 to {CLIPS_PER_VIDEO[1]} so missing footage still leaves at least {CLIPS_PER_VIDEO[0]}).",
              path="wanted", level="warning", code="clips_too_few",
              args={"clips": asked, "min": CLIPS_PER_VIDEO[0], "max": CLIPS_PER_VIDEO[1]})
    if len(asked) > CLIPS_PER_VIDEO[1]:
        issue("V4", None, f"The plan asks for {len(asked)} clips ({', '.join(asked)}); a video has {CLIPS_PER_VIDEO[0]} to {CLIPS_PER_VIDEO[1]}. "
              f"Keep the clips whose footage shows the thing best and ask for stills for the rest.", path="wanted", level="warning",
              code="clips_too_many", args={"clips": asked, "max": CLIPS_PER_VIDEO[1]})
    for (prev, prev_clip), (m, clip) in zip(shown, shown[1:]):
        if prev_clip and clip and prev_clip != clip:
            issue("V4", m["id"], f"{prev['id']}, {m['id']}: two clips ({prev_clip}, {clip}) follow each other. Put a view of the painting or a still "
                  f"between them, or keep one clip.", level="warning", code="clips_in_a_row", moments=[prev["id"], m["id"]],
                  args={"clips": [prev_clip, clip]})
    for m, clip in shown:
        if not clip:
            continue
        where = ("the cold open" if (beats.get(m["line"]) or {}).get("chapter") in cold_ids
                 else "the close" if m["line"] in closing_line_ids else None)
        if where:
            issue("V4", m["id"], f"{m['id']}: no clip in {where}. Show the painting or a still here, and the clip {clip} on a line of a middle chapter.",
                  level="warning", code="clip_in_opening" if where == "the cold open" else "clip_in_close", args={"clip": clip})


def explainer_kinds(moment: dict) -> list[str]:
    """The placement-limited explainers a moment asks for: a dates or relations show, a number that compares rows."""
    show = moment.get("show") or {}
    kinds = [name for key, name in (("dates", "time axis"), ("relations", "family tree")) if key in show]
    if any(len((intent.get("number") or {}).get("rows") or []) >= 2 for intent in moment.get("say") or []):
        kinds.append("comparison of numbers")
    return kinds


def _tokens(text):
    return textfold.words_no_possessive(text)


def _contains(text, phrase):
    a, b = _tokens(text), _tokens(phrase)
    return bool(b) and any(a[i:i + len(b)] == b for i in range(len(a) - len(b) + 1))


_POINT_STOPWORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "by", "with", "from",
    "and", "or", "as", "is", "are", "was", "were", "be", "his", "her", "its",
    "their", "this", "that", "these", "those", "it", "they", "them", "here", "there",
})


def _content_tokens(text):
    return [t for t in _tokens(text) if t not in _POINT_STOPWORDS and len(t) > 1]


def _word_matches(a, b):
    return (
        a == b
        or a + "s" == b
        or b + "s" == a
        or a + "es" == b
        or b + "es" == a
        or (a.endswith("y") and a[:-1] + "ies" == b)
        or (b.endswith("y") and b[:-1] + "ies" == a)
    )


_LABEL_FILLERS = frozenset({"a", "an", "the", "of", "in", "on", "at", "to", "for", "by", "with", "from"})


def label_exceeds_word_limit(text: str, max_words: int = DEFAULT_STYLE["compose"]["label_max_words"]) -> bool:
    """True when a KEY-01 label exceeds `max_words` (allowing 4-word proper names with <= 2 content words)."""
    words = str(text or "").strip().split()
    if len(words) <= max_words:
        return False
    if len(words) == max_words + 1:
        content = [w for w in words if w.casefold() not in _LABEL_FILLERS]
        if len(content) <= max(1, max_words - 1):
            return False
    return True


def _facts_text(facts) -> str:
    """Collect claim strings from a project's facts (dict of id->claim/obj or list of claims)."""
    parts = []
    if isinstance(facts, dict):
        for val in facts.values():
            if isinstance(val, str):
                parts.append(val)
            elif isinstance(val, dict) and isinstance(val.get("claim"), str):
                parts.append(val["claim"])
    elif isinstance(facts, list):
        for item in facts:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("claim"), str):
                parts.append(item["claim"])
    return " ".join(parts)


def _compose_cfg(style: str | dict | None = None) -> dict:
    from bti.engine.registry import load_bundle
    if isinstance(style, dict):
        cfg = dict(load_bundle(style.get("id", "gae")).style.get("compose") or {})
        cfg.update(style.get("compose") or {})
        return cfg
    return dict(load_bundle(style or "gae").style.get("compose") or {})


def _shot_floor(style: str | dict | None = None) -> float:
    return float(_compose_cfg(style)["shot_min_s"])


def _moment_span(moment: dict, timing: dict) -> float:
    words = timing["words"]
    w0, w1 = moment["w0"], moment["w1"]
    start = float(words[w0]["s"])
    speech_end = float(words[w1 - 1]["e"])
    if w1 < len(words):
        slot_end = float(words[w1]["s"])
    elif isinstance(timing.get("duration"), (int, float)):
        slot_end = max(speech_end, float(timing["duration"]))
    else:
        slot_end = speech_end
    for ch in timing.get("chapters") or []:
        lead = ch.get("lead") if isinstance(ch, dict) else None
        if isinstance(lead, dict) and isinstance(lead.get("start"), (int, float)):
            ls = float(lead["start"])
            if speech_end <= ls < slot_end:
                slot_end = ls
    return max(speech_end - start, slot_end - start)


def _show_refs(show: dict) -> list[dict]:
    refs = [show, *show.get("pair", [])]
    refs += [ref["else"] for ref in list(refs) if "else" in ref]
    return refs


def _load_style_limits(style: str | dict | None) -> tuple[str, dict, dict]:
    cfg = _compose_cfg(style)
    from bti.scorecard.targets import load_targets
    style_id = style.get("id", "gae") if isinstance(style, dict) else (style or "gae")
    limits = load_targets(style_id)
    if isinstance(style, dict):
        limits.update(style.get("quality") or {})
    return style_id, cfg, limits


def _check_shape(doc: dict, timing: dict, floor_s: float) -> tuple[list[dict], bool]:
    """Validate document JSON schema; return ``(issues, should_stop_early)``."""
    issues: list[dict] = []
    shape = sorted(VALIDATOR.iter_errors(doc), key=lambda e: tuple(map(str, e.absolute_path)))
    for error in shape:
        path = ".".join(map(str, error.absolute_path)) or "document"
        issues.append({
            "rule": "shape",
            "moment": None,
            "message": f"{path}: {error.message}; supply the specified shape.",
            "path": path,
        })
    safe_shape = all(
        (len(e.absolute_path) >= 3 and e.absolute_path[0] == "moments" and e.absolute_path[2] in ("move", "from", "why"))
        or (len(e.absolute_path) >= 1 and e.absolute_path[0] in ("schema", "made_from"))
        for e in shape
    )
    if not (shape and not safe_shape):
        return issues, False
    # Check speech duration independently when malformed unrelated fields
    # do not prevent identifying the moment's word span.
    words = timing.get("words", []) if isinstance(timing, dict) else []
    moments = doc.get("moments", []) if isinstance(doc, dict) else []
    if isinstance(words, list) and isinstance(moments, list):
        for moment in moments:
            if not isinstance(moment, dict):
                continue
            w0, w1 = moment.get("w0"), moment.get("w1")
            if not all(isinstance(w, int) and not isinstance(w, bool) for w in (w0, w1)) or not 0 <= w0 < w1 <= len(words):
                continue
            try:
                moment_words(moment, timing)
                if _moment_span(moment, timing) < floor_s - 1e-9:
                    mid = moment.get("id", "?")
                    issues.append({"rule": "V2", "moment": mid, "message": f"{mid}: extend the speech span to at least {floor_s:g} seconds."})
            except (KeyError, TypeError, ValueError):
                pass
    return issues, True


@dataclass
class ValidationContext:
    """Shared inputs, derived lookups, helpers, and cross-rule state for visual validation."""

    doc: dict
    timing: dict
    picks: dict | None
    style: str | dict | None
    style_id: str
    facts: dict | list | None
    sources: str
    mark_scope: set[str] | None
    block_repeats: bool
    require_heads: bool
    cfg: dict
    limits: dict
    floor_s: float
    label_max_words: int
    closing_min_area: float
    words: list
    beats: dict
    cold_ids: set
    closing_line_ids: set
    explicit_closing: set
    outro_line_ids: set
    bridge_start: int | None
    turn_line_ids: set
    narration: str
    fact_claims: str
    cast: list
    members: dict
    wanted: dict
    animations_list: list
    animations: dict
    found_pictures: set
    assets: dict
    main: str | None
    main_picture: dict
    main_regions: dict
    # Cross-rule accumulated state
    issues: list[dict] = field(default_factory=list)
    kept_view: dict = field(default_factory=dict)
    view_run: dict = field(default_factory=dict)
    visits: dict = field(default_factory=dict)
    borrowed_subjects: set = field(default_factory=set)
    painting_subjects: set = field(default_factory=set)
    painting_intros: set = field(default_factory=set)

    @classmethod
    def build(
        cls,
        doc: dict,
        timing: dict,
        picks: dict | None = None,
        *,
        style: str | dict | None = None,
        style_id: str | None = None,
        cfg: dict | None = None,
        limits: dict | None = None,
        facts: dict | list | None = None,
        sources: str = "",
        mark_scope: set[str] | None = None,
        block_repeats: bool = False,
        require_heads: bool = False,
        issues: list[dict] | None = None,
    ) -> ValidationContext:
        if style_id is None or cfg is None or limits is None:
            style_id, cfg, limits = _load_style_limits(style)
        words = timing.get("words", [])
        cast = doc["cast"]
        wanted = {w["id"]: w for w in doc["wanted"]}
        animations_list = doc.get("animations") or []
        assets = (picks or {}).get("assets", {})
        main = (picks or {}).get("main_asset")
        main_picture = assets.get(main) or {}
        return cls(
            doc=doc,
            timing=timing,
            picks=picks,
            style=style,
            style_id=style_id,
            facts=facts,
            sources=sources,
            mark_scope=mark_scope,
            block_repeats=block_repeats,
            require_heads=require_heads,
            cfg=cfg,
            limits=limits,
            floor_s=float(cfg["shot_min_s"]),
            label_max_words=int(cfg.get("label_max_words", DEFAULT_STYLE["compose"]["label_max_words"])),
            closing_min_area=float(cfg.get("closing_region_min_area", DEFAULT_STYLE["compose"]["closing_region_min_area"])),
            words=words,
            beats={b.get("id"): b for b in timing.get("beats", [])},
            cold_ids={c.get("id") for c in timing.get("chapters", []) if c.get("role") == "cold_open"},
            closing_line_ids=closing_lines(timing),
            explicit_closing=lines_in_role(timing, "closing"),
            outro_line_ids=lines_in_role(timing, "outro"),
            bridge_start=opening_bridge_start(timing),
            turn_line_ids=turn_lines(timing),
            narration=" ".join(w.get("w", "") for w in words),
            fact_claims=_facts_text(facts),
            cast=cast,
            members={m["id"]: m for m in cast},
            wanted=wanted,
            animations_list=animations_list,
            animations={a["id"]: a for a in animations_list if isinstance(a, dict) and isinstance(a.get("id"), str)},
            found_pictures={w["picture"] for w in wanted.values() if w["status"] == "found"},
            assets=assets,
            main=main,
            main_picture=main_picture,
            main_regions=main_picture.get("regions", {}),
            issues=list(issues) if issues is not None else [],
        )

    def issue(self, rule, moment, message, path=None, subject=None, level="error", **extra) -> None:
        row = {"rule": rule, "moment": moment, "message": message}
        if path is not None:
            row["path"] = path
        if subject is not None:
            row["subject"] = subject
        if level != "error":
            row["level"] = level
        for k, v in extra.items():
            if v is not None:
                row[k] = v
        self.issues.append(row)

    def forbidden_text(self, text) -> bool:
        if (text in self.assets or re.search(r"\b(?:DSC\d+|image\s+\d+)\b", text, re.I)
                or re.search(r"\b[\w-]+\.[a-z0-9]{2,}\b", text, re.I)):
            return True
        for asset in self.assets.values():
            filename = str(asset.get("file", "")).replace("\\", "/").rsplit("/", 1)[-1]
            source = (asset.get("credit") or {}).get("source")
            if filename and _contains(text, filename):
                return True
            if isinstance(source, str) and source and _tokens(text) == _tokens(source):
                return True
        return False

    def depicts(self, show, member) -> bool:
        if show_matches(show, member):
            return True
        if "animation" in show:
            entry = self.animations.get(show["animation"], {})
            if entry.get("status") == "none":
                return self.depicts(show.get("else", {}), member)
            return entry.get("status") in ("open", "ready")
        if "want" in show:
            entry = self.wanted.get(show["want"], {})
            if entry.get("status") == "none":
                return self.depicts(show.get("else", {}), member)
            return entry.get("subject") == member["id"]
        if "pair" in show:
            return any(self.depicts(part, member) if "want" in part else show_matches(part, member) for part in show["pair"])
        if "map" in show:
            return member["kind"] == "place"
        if "relations" in show:
            names = {textfold.fold(name) for name in relation_names(show)}
            return member["kind"] == "person" and any(textfold.fold(n) in names for n in [member["name"], *member["also"]])
        return False

    def planned_view(self, part):
        if "animation" in part:
            anim = self.animations.get(part.get("animation"), {})
            return part if anim.get("status") == "open" else resolve_animation(part, self.animations)
        want = self.wanted.get(part.get("want"), {})
        return part if want.get("status") == "open" else resolve_want(part, self.wanted)

    def shown_pictures(self, show) -> list[str]:
        if "animation" in show:
            resolved = resolve_animation(show, self.animations)
            pic = resolved.get("picture")
            return [pic] if pic and pic != self.main and (self.assets.get(pic) or {}).get("kind", "image") == "image" else []
        parts = [part for _, part in visible_pair_parts(show["pair"], self.wanted)] if "pair" in show else [resolve_want(show, self.wanted)]
        return [part["picture"] for part in parts if part.get("picture") and part["picture"] != self.main
                and (self.assets.get(part["picture"]) or {}).get("kind", "image") == "image"]

    def classify_show(self, show: dict) -> tuple[bool, bool]:
        """Return ``(is_borrowed, is_painting)`` for a moment's ``show`` dict."""
        borrowed = "want" in show or "pair" in show or "animation" in show or show.get("picture", self.main) != self.main
        painting = "whole" in show or "region" in show or (self.main is not None and show.get("picture") == self.main)
        return borrowed, painting

    def valid_word_span(self, moment: dict) -> bool:
        return 0 <= moment["w0"] < moment["w1"] <= len(self.words)


ValidationRule = Callable[[ValidationContext], None]


def check_heads_v9(ctx: ValidationContext) -> None:
    """V9: check ``heads`` declaration and annotated head region boxes."""
    if ctx.require_heads and "heads" not in ctx.doc:
        fix = 'Declare heads in out/regions.json: list a region name for each individual whole painted head, including its hat or veil.'
        ctx.issue("V9", None, fix, code="heads_required", fix=fix)
    if "heads" in ctx.doc and ctx.picks is not None:
        from bti.visual.views import annotated_heads
        boxes = annotated_heads({**ctx.main_picture, "heads": ctx.doc["heads"]})
        for head in ctx.doc["heads"]:
            if head not in boxes:
                ctx.issue("V9", None, f"{head}: use a box for one whole head, including its hat or veil.",
                          code="invalid_head_region", path="heads")


ANIMATION_CUE_MAX_CHARS = 65


def _check_animation_cues(ctx: ValidationContext, anim: dict, ref_moments: list[dict]) -> None:
    """Validate 3-act narrative beats and optional word-synced cue labels."""
    aid = anim["id"]
    cues = anim.get("cues")
    if cues is not None:
        if not isinstance(cues, list) or len(cues) != 3:
            ctx.issue(
                "V4", None,
                f"{aid}: cues must contain exactly 3 items (one per act).",
                path="animations", code="animation_cues_invalid", args={"animation": aid},
            )
        else:
            cue_words = [c.get("word") for c in cues if isinstance(c, dict)]
            valid_words = (
                len(cue_words) == 3
                and all(isinstance(w, int) and not isinstance(w, bool) and w >= 0 for w in cue_words)
            )
            if not valid_words:
                ctx.issue(
                    "V4", None,
                    f"{aid}: each cue must supply a non-negative integer word index.",
                    path="animations", code="animation_cues_invalid", args={"animation": aid},
                )
            elif not (cue_words[0] < cue_words[1] < cue_words[2]):
                ctx.issue(
                    "V4", None,
                    f"{aid}: cue word indices must be strictly increasing (got {cue_words}).",
                    path="animations", code="animation_cues_invalid", args={"animation": aid},
                )
            elif ref_moments:
                valid_spans = [m for m in ref_moments if ctx.valid_word_span(m)]
                if valid_spans:
                    first_w0 = min(m["w0"] for m in valid_spans)
                    last_w1 = max(m["w1"] for m in valid_spans)
                    if cue_words[0] != first_w0 or any(not (first_w0 <= w < last_w1) for w in cue_words):
                        ctx.issue(
                            "V4", None,
                            f"{aid}: cue words {cue_words} must start at word {first_w0} and stay inside [{first_w0}, {last_w1}).",
                            path="animations", code="animation_cues_invalid", args={"animation": aid},
                        )
            for idx, cue in enumerate(cues):
                label = str(cue.get("label") or "").strip() if isinstance(cue, dict) else ""
                if not label:
                    ctx.issue(
                        "V4", None,
                        f"{aid}: cue {idx + 1} label must be non-empty.",
                        path="animations", code="animation_cues_invalid", args={"animation": aid},
                    )
                elif len(label) > ANIMATION_CUE_MAX_CHARS:
                    ctx.issue(
                        "V4", None,
                        f"{aid}: cue {idx + 1} label is {len(label)} chars (max {ANIMATION_CUE_MAX_CHARS}); shorten it to 2–7 plain words.",
                        path="animations", level="warning", code="animation_cue_too_long", args={"animation": aid},
                    )

    if anim.get("style") in NARRATIVE_STYLES:
        beats = anim.get("beats")
        if beats is not None and len(beats) != 3:
            ctx.issue(
                "V4", None,
                f"{aid}: style {anim['style']} requires exactly 3 beats (got {len(beats)}).",
                path="animations", code="animation_beats_invalid", args={"animation": aid},
            )
        if not cues and anim.get("status") == "open":
            ctx.issue(
                "V4", None,
                f"{aid}: narrative animation {anim['style']} is missing 3 word-synced cues; add cues for Act I, II, and III.",
                path="animations", level="warning", code="animation_missing_cues", args={"animation": aid},
            )


def check_cast_and_wanted_v4(ctx: ValidationContext) -> None:
    """Shape duplicate-id, animation, wanted, clip, and cast ``shown_by`` checks."""
    doc = ctx.doc
    for kind, rows in (("cast", ctx.cast), ("wanted", doc["wanted"]), ("animations", ctx.animations_list), ("moments", doc["moments"])):
        counts = Counter(row["id"] for row in rows)
        for ident, n in counts.items():
            if n > 1:
                ctx.issue("shape", ident if kind == "moments" else None, f"{kind}: id {ident} occurs {n} times; give each entry a unique id.")
    if len(ctx.animations_list) > MAX_ANIMATIONS_PER_VIDEO:
        ctx.issue("V4", None, f"animations: at most {MAX_ANIMATIONS_PER_VIDEO} animation entries are allowed per video (got {len(ctx.animations_list)}).", path="animations", code="animations_too_many")
    moments_by_anim: dict[str, list[dict]] = {}
    for m in doc["moments"]:
        if isinstance(m.get("show"), dict) and isinstance(m["show"].get("animation"), str):
            moments_by_anim.setdefault(m["show"]["animation"], []).append(m)
    used_animations = set(moments_by_anim)
    for a in ctx.animations_list:
        if a.get("status") == "ready" and (not a.get("picture") or (ctx.picks is not None and a["picture"] not in ctx.assets)):
            ctx.issue("V4", None, f"{a['id']}: provide a ready animation asset in the pool or change status.", path="animations", code="animation_missing_asset")
        if a["id"] not in used_animations:
            ctx.issue("V4", None, f"{a['id']}: no moment shows this animation. Show it on the moments it is for, "
                      f"{{\"animation\": \"{a['id']}\", \"else\": <a region or the whole painting>}}, or remove it from animations.",
                      path="animations", level="warning", code="animation_unused", args={"animation": a["id"]})
        _check_animation_cues(ctx, a, moments_by_anim.get(a["id"], []))
    picked_sources = {}
    for w in doc["wanted"]:
        if w["subject"] not in ctx.members:
            ctx.issue("V4", None, f"{w['id']}: choose one existing cast subject.")
        if w["status"] == "found" and (not w["picture"] or (ctx.picks is not None and w["picture"] not in ctx.assets)):
            ctx.issue("V4", None, f"{w['id']}: provide a found picture in the pool or change status.")
        if w["status"] == "found" and w["picture"]:
            picture = w["picture"]
            source = (ctx.assets.get(picture) or {}).get("file") or picture
            previous = picked_sources.setdefault((w["subject"], source), w["id"])
            if previous != w["id"]:
                ctx.issue("V4", None, f"{w['id']}: choose a different source picture from {previous} for the same subject.",
                          path="wanted", subject=w["subject"], code="wanted_same_source_picture",
                          args={"want": w["id"], "previous": previous})
    # A want no moment shows is searched (and paid for) for nothing, and a found clip of it never reaches the video (brief 9).
    for w in unused_wants(doc):
        if found_clip(w):
            message = (f"{w['id']}: the clip found for this want is shown by no moment. Show it on the moment of the line it was asked for: "
                       f"{{\"want\": \"{w['id']}\", \"else\": <a region or the whole painting>}}.")
        else:
            message = (f"{w['id']}: no moment shows this wanted picture. Show it on the moment it is for, "
                       f"{{\"want\": \"{w['id']}\", \"else\": <a region or the whole painting>}}, or remove it from wanted.")
        ctx.issue("V4", None, message, path="wanted", level="warning", code="wanted_unused",
                  args={"want": w["id"], "kind": w.get("kind"), "status": w.get("status")})
    _clip_rules(doc, ctx.timing, ctx.beats, ctx.cold_ids, ctx.closing_line_ids, ctx.issue)
    if ctx.picks is not None:
        for member in ctx.cast:
            for place in member["shown_by"]:
                if ("region" in place and place["region"] not in ctx.main_regions) or ("picture" in place and place["picture"] not in ctx.assets):
                    ctx.issue("V3", None, f"{member['id']}: use an existing painting region or pool picture in shown_by.", subject=member["id"])


def check_view_runs_v8_v10(ctx: ValidationContext) -> None:
    """Keep-view (C3) run grouping, hold-limit checks (V10), and label-vs-point checks (V8/V12)."""
    from bti.visual.views import group_of, keep_view_runs, program_spans
    try:
        from bti.engine.registry import load_bundle
        from bti.draft.zones import opening_span
        spans = program_spans(ctx.timing, load_bundle(ctx.style_id).style)
        opening = opening_span(ctx.timing.get("chapters") or [], ctx.words)
    except (KeyError, TypeError, ValueError, IndexError):
        spans, opening = [], None

    groups = {}
    for index, m in enumerate(ctx.doc["moments"]):
        if not ctx.valid_word_span(m):
            continue
        show = m["show"]
        if "pair" in show:
            parts = [ctx.planned_view(part) for part in show["pair"]]
            pictures = [part for part in parts if "picture" in part or "want" in part]
            show = {"pair": pictures} if len(pictures) == 2 else (pictures or parts)[0]
        else:
            show = ctx.planned_view(show)
        start = (opening["dur"] if opening else 0.0) if index == 0 else float(ctx.words[m["w0"]]["s"])
        groups.setdefault(group_of(start, spans), []).append(dict(m, show=show))

    for items in groups.values():
        if ctx.main in ctx.assets:
            from bti.media.contentbox import box_of
            for item, kept in zip(items, keep_view_runs(items, ctx.assets[ctx.main], box_of(ctx.assets[ctx.main]), ctx.members,
                                                       closing_line_ids=ctx.closing_line_ids)):
                ctx.kept_view[item["id"]] = kept
        runs = []
        for item in items:
            if runs and (ctx.kept_view.get(item["id"]) == runs[-1][0]["id"] or item["show"] == runs[-1][0]["show"]):
                runs[-1].append(item)
            else:
                runs.append([item])
        for run in runs:
            ids = [item["id"] for item in run]
            show = run[0]["show"]
            opening_run = run[0]["id"] == ctx.doc["moments"][0]["id"] or all(
                (ctx.beats.get(item["line"]) or {}).get("chapter") in ctx.cold_ids for item in run)
            closing_run = all(item["line"] in ctx.closing_line_ids for item in run)
            if "region" in show or (show.get("whole") and not (opening_run or closing_run)):
                key = ("region", show["region"]) if "region" in show else ("whole", "whole painting")
                ctx.visits.setdefault(key, []).append(run)
            if ("region" in show or show.get("whole")) and not closing_run and all(item.get("move") == "hold" for item in run):
                hold_max = ctx.limits["painting_hold_max_s"]
                duration = _moment_span({"w0": run[0]["w0"], "w1": run[-1]["w1"]}, ctx.timing)
                if duration > hold_max:
                    ctx.issue("V10", ids[0], f"{', '.join(ids)}: allow a change or movement during this {duration:.1f}-second painting view (maximum still hold {hold_max:g}).",
                              code="painting_hold_long", level="review", moments=ids, args={"duration": round(duration, 2), "limit": hold_max})
            for item in run:
                ctx.view_run[item["id"]] = {"w0": run[0]["w0"], "w1": run[-1]["w1"]}
            if ctx.mark_scope is not None and not ctx.mark_scope.intersection(ids):
                continue
            points = {p["region"] for item in run for intent in item["say"] for p in intent.get("point", [])}
            labels = {p["region"] for item in run for intent in item["say"] for p in intent.get("labels", [])}
            if points and len(points | labels) >= 2:
                ctx.issue("V8", ids[0], f"{', '.join(ids)}: two or more named regions in one view need labels. Use each thing’s short spoken name at its word.",
                          code="use_labels", moments=ids)
            elif len(labels) == 1:
                ctx.issue("V12", ids[0], f"{', '.join(ids)}: one label needs another named region in this view. Use a single pointer for just one thing.",
                          code="label_needs_group", moments=ids)


def check_moment_spans_v1_v2(ctx: ValidationContext) -> None:
    """V1/V2/V9: moment word order, line containment, full coverage, opening cuts/views, and speech floor."""
    cursor = 0
    moments = ctx.doc["moments"]
    for index, m in enumerate(moments):
        mid, w0, w1 = m["id"], m["w0"], m["w1"]
        beat = ctx.beats.get(m["line"])
        if not ctx.valid_word_span(m):
            ctx.issue("V1", mid, f"{mid}: use a nonempty word range within the narration.")
            continue
        if w0 != cursor or not beat or w0 < beat.get("w0", 0) or w1 > beat.get("w1", 0):
            ctx.issue("V1", mid, f"{mid}: start at word {cursor} and keep the range inside line {m['line']}.")
        cursor = w1
        moment_words(m, ctx.timing)
        if beat and beat.get("chapter") in ctx.cold_ids:
            advice = "Use one view for the whole sentence, with the people together and pointers on the things named; join a sentence shorter than the minimum with its neighbour."
            previous = moments[index - 1] if index else None
            previous_beat = ctx.beats.get(previous["line"], {}) if previous else {}
            if (previous and previous["w1"] == w0 and previous_beat.get("chapter") in ctx.cold_ids
                    and sentence_for_word(ctx.timing, w0)[0] < w0):
                ctx.issue("V9", mid, f"{mid}: a cut falls inside a sentence. {advice}",
                          code="opening_cut_in_sentence", args={"moment": mid}, fix=advice)
            # Measure the view, not the moment: a short sentence that keeps the view before it is part of that shot.
            view_words = ctx.view_run.get(mid, m)
            if not 0 <= view_words["w0"] < view_words["w1"] <= len(ctx.words):
                view_words = m
            if _moment_span(view_words, ctx.timing) < OPENING_VIEW_MIN_S - 1e-9:
                ctx.issue("V9", mid, f"{mid}: opening view lasts under {OPENING_VIEW_MIN_S:g} seconds. {advice}",
                          code="opening_view_short", args={"moment": mid, "min_seconds": OPENING_VIEW_MIN_S}, fix=advice)
        held = m["line"] in ctx.outro_line_ids or (ctx.bridge_start is not None and w0 >= ctx.bridge_start and beat and beat.get("chapter") in ctx.cold_ids)
        if not held and _moment_span(m, ctx.timing) < ctx.floor_s - 1e-9:
            ctx.issue("V2", mid, f"{mid}: extend the speech span to at least {ctx.floor_s:g} seconds.")
    if cursor != len(ctx.words):
        ctx.issue("V1", None, f"Cover all words through word {len(ctx.words)}; coverage ends at {cursor}.")


def check_framing_and_pacing_v9_v10(ctx: ValidationContext) -> None:
    """V4/V9: opening/bridge/outro/closing framing, borrowed reproductions, detail pixels, and whole-view review."""
    moments = ctx.doc["moments"]
    closing_shows = []
    for index, m in enumerate(moments):
        mid, w0, w1, show = m["id"], m["w0"], m["w1"], m["show"]
        beat = ctx.beats.get(m["line"])
        valid = ctx.valid_word_span(m)
        if valid and ctx.bridge_start is not None and beat and beat.get("chapter") in ctx.cold_ids and w1 > ctx.bridge_start:
            previous = moments[index - 1] if index else None
            in_bridge = w0 >= ctx.bridge_start
            changes_view = in_bridge and previous and (show != previous["show"] or m["move"] != "hold")
            marks_bridge = in_bridge and bool(m["say"])
            for intent in m["say"]:
                if "read" in intent or "number" in intent or intent.get("word", -1) >= ctx.bridge_start:
                    marks_bridge = True
                if any(mark.get("word", ctx.bridge_start) >= ctx.bridge_start
                       for mark in [*intent.get("point", []), *intent.get("labels", [])]):
                    marks_bridge = True
            if changes_view or marks_bridge:
                fix = "Keep the question's view through the bridge, with hold and no new marks or text."
                ctx.issue("V9", mid, f"{mid}: {fix}", code="bridge_view_changes", fix=fix)
        if m["line"] in ctx.outro_line_ids and m["say"]:
            fix = "Keep the closing view unmarked during the outro. Remove new marks and text."
            ctx.issue("V9", mid, f"{mid}: {fix}", code="closing_view_outro_marks", fix=fix)
        if index == 0 and show.get("whole") is not True:
            ctx.issue("V9", mid, f"{mid}: show the whole painting in the first moment.",
                      code="first_moment_not_whole", args={"moment": mid},
                      fix="Show the whole painting in the first moment.")
        in_closing = m["line"] in ctx.closing_line_ids
        if in_closing:
            move = m.get("move")
            if closing_shows:
                changes_view = show != closing_shows[0] or move != "hold"
            else:
                changes_view = move != "hold" and (move not in ("pull", "push") or m.get("from") != "previous")
            if changes_view:
                ctx.issue("V9", mid, f"{mid}: the closing chapter changes view or moves again. {CLOSING_VIEW_FIX}",
                          code="closing_view_changes", args={"moment": mid}, fix=CLOSING_VIEW_FIX)
            if show not in closing_shows:
                closing_shows.append(show)
                region = show.get("region")
                if region is not None:
                    area = _region_area_share(ctx.main_regions[region], ctx.main_picture) if region in ctx.main_regions else None
                    detail = area is not None and area + 1e-9 < ctx.closing_min_area
                else:
                    detail = show.get("whole") is not True
                if ctx.explicit_closing and ctx.picks is not None and ctx.main_picture.get("width") and ctx.main_picture.get("height"):
                    from bti.media.contentbox import box_of
                    from bti.visual.closing import closing_pose

                    painting = box_of(ctx.main_picture) or (0, 0, ctx.main_picture["width"], ctx.main_picture["height"])
                    if show.get("whole") or (region in ctx.main_regions and
                            closing_pose(region, ctx.main_picture, painting, minimum_area=0) is None and not detail):
                        ctx.issue("V9", mid, f"{mid}: this closing view is nearly the whole painting. {CLOSING_VIEW_FIX}",
                                  code="closing_view_near_whole", args={"region": region}, fix=CLOSING_VIEW_FIX)
                if detail:
                    fix = ("Frame the video’s subject in a wider region of the painting. "
                           "Keep the whole subject inside a view smaller than the whole painting.")
                    ctx.issue("V9", mid, f"{mid}: the closing view must use a subject region covering "
                              f"at least {ctx.closing_min_area:.0%} of it. {fix}", code="closing_view_detail",
                              args={"moment": mid, "region": region}, fix=fix)
        if ctx.picks is not None and valid:
            from bti.compose import detail as detail_policy
            from bti.engine.viewchecks import region_point_box
            from bti.media.contentbox import box_of
            from bti.picks import reproductions

            lo, hi = sentence_for_word(ctx.timing, w0)
            spoken = " ".join(word.get("w", "") for word in ctx.words[lo:hi])
            for part in show.get("pair", [show]):
                key = resolve_want(part, ctx.wanted).get("picture")
                if key and reproductions.blocked(key, ctx.picks, spoken):
                    fix = "Use a region of the main painting or a different borrowed picture."
                    ctx.issue("V4", mid, f"{mid}: {key} cannot serve as a borrowed picture here. {fix}",
                              code="main_as_borrowed", fix=fix)

            if ctx.main_picture.get("width") and ctx.main_picture.get("height"):
                paint = box_of(ctx.main_picture) or (0, 0, ctx.main_picture["width"], ctx.main_picture["height"])
                target = detail_policy.locator_target(m, ctx.main_regions, paint)
                if target and not detail_policy.enough_pixels(region_point_box(ctx.main_regions[target])):
                    context = detail_policy.containing_detail(target, ctx.main_regions, paint)
                    fix = f"Mark {target} on {context or 'a larger containing region'} with the normal pointer."
                    ctx.issue("V9", mid, f"{mid}: {target} lacks source pixels for the magnifier. {fix}",
                              code="detail_insufficient_pixels", level="review", fix=fix)
        if ctx.picks is not None and valid and beat and beat.get("chapter") in ctx.cold_ids and m["line"] not in ctx.turn_line_ids:
            for region in dict.fromkeys(ref.get("region") for ref in _show_refs(show)):
                box = _region_box(ctx.main_regions[region], ctx.main_picture) if region in ctx.main_regions else None
                if box is not None and not opening_region_fits(box):
                    ctx.issue("V9", mid, f"{mid}: region {region} is too small for an opening view. {OPENING_REGION_FIX}",
                              code="opening_close_view", args={"moment": mid, "region": region}, fix=OPENING_REGION_FIX)
        if "whole" in show and index > 0 and not in_closing:
            ctx.issue("V9", mid, f"{mid}: whole painting view; verify it serves the narration.", level="review")


def check_moment_subjects_v3(ctx: ValidationContext) -> None:
    """V3/V4/V13: show references, captions, subject depiction/tracking, wants, and animations."""
    for m in ctx.doc["moments"]:
        mid, show, about = m["id"], m["show"], m["about"]
        if ctx.picks is not None:
            for ref in _show_refs(show):
                if ("region" in ref and ref["region"] not in ctx.main_regions) or ("picture" in ref and ref["picture"] not in ctx.assets):
                    ctx.issue("V3", mid, f"{mid}: show an existing painting region or pool picture.")
            from bti.picks.doc import caption_parts, caption_valid, caption_value_valid, picture_caption_value
            from bti.compose.text_guard import has_vietnamese
            for ref in [show, *show.get("pair", [])]:
                key = ref.get("picture")
                if "want" in ref:
                    want = ctx.wanted.get(ref["want"], {})
                    resolved = want.get("picture")
                    if want.get("status") == "found":
                        key = resolved
                if not key or key == ctx.main or key not in ctx.assets:
                    continue
                asset = ctx.assets[key]
                evidence = [asset.get("title"), asset.get("description"), caption_parts(asset.get("caption"))[0]]
                if not any(caption_valid(v, key) for v in evidence):
                    ctx.issue("V3", mid, f"{mid}: picture {key} has no descriptive record; choose another picture or request one.", code="picture_unnameable", args={"asset": key})
                    continue
                override = (ctx.doc.get("captions") or {}).get(key)
                caption = picture_caption_value(asset, override)
                if not caption_value_valid(caption, key) or any(ctx.forbidden_text(line) or has_vietnamese(line)
                                                                 for line in caption_parts(caption) if line):
                    # A resolved search can keep its picture when the chosen caption was refused at import.
                    level = "warning" if key in ctx.found_pictures and not caption else "error"
                    ctx.issue("V3", mid, f"{mid}: write a short, plain English caption for picture {key} in captions, using only its record title, description or source page; never use a file name, site name or guess.", code="picture_no_caption", args={"asset": key}, level=level)
        borrowed, painting = ctx.classify_show(show)
        if borrowed:
            ctx.borrowed_subjects.update(candidate["id"] for candidate in ctx.cast if ctx.depicts(show, candidate))
            for part in show_parts(show):
                key = resolve_want(part, ctx.wanted).get("picture")
                if key and key != ctx.main:
                    ctx.borrowed_subjects.update(ctx.assets.get(key, {}).get("shows", []))
        elif painting:
            ctx.painting_subjects.update(candidate["id"] for candidate in ctx.cast if ctx.depicts(show, candidate))
        member = ctx.members.get(about)
        if about is not None and member is None:
            ctx.issue("V3", mid, f"{mid}: use a cast id for about or null.")
        elif member and member["kind"] in ("person", "place", "work", "thing") and not m.get("about_not_shown") and not ctx.depicts(show, member) and not (show.get("whole") is True and member["kind"] == "person" and any(i.get("intro") == about for i in m["say"])):
            ctx.issue("V3", mid, f"{mid}: show a listed depiction of {about} or explain about_not_shown.")
        if "want" in show and show["want"] not in ctx.wanted:
            ctx.issue("V4", mid, f"{mid}: use a wanted id that exists.")
        if "animation" in show:
            aid = show["animation"]
            if aid not in ctx.animations:
                ctx.issue("V4", mid, f"{mid}: use an animation id that exists.", code="animation_unknown", args={"animation": aid})
            where_anim = ("the cold open" if (ctx.beats.get(m["line"]) or {}).get("chapter") in ctx.cold_ids
                          else "the close" if m["line"] in ctx.closing_line_ids else None)
            if where_anim:
                ctx.issue("V13", mid, f"{mid}: no animation in {where_anim}. Show the painting or a still here, and move {aid} to a middle chapter.",
                          code="animation_in_opening" if where_anim == "the cold open" else "animation_in_close", args={"animation": aid})


def check_explainers_v11_v13(ctx: ValidationContext) -> None:
    """V11/V13: map, pair, dates, relations explainers, marks conflict, and placement rules."""
    for m in ctx.doc["moments"]:
        mid, w0, w1, show = m["id"], m["w0"], m["w1"], m["show"]
        valid = ctx.valid_word_span(m)
        in_closing = m["line"] in ctx.closing_line_ids
        if "map" in show and show["map"].get("picture") and show["map"]["picture"] not in ctx.assets:
            ctx.issue("V11", mid, f"{mid}: map picture must exist in the pool.")
        if "map" in show and len(set(show["map"]["places"])) < 2:
            ctx.issue("V11", mid, f"{mid}: a map requires at least two distinct named places.")
        if "pair" in show and any((part.get("picture") not in ctx.assets if "picture" in part else part.get("want") not in ctx.wanted) for part in show["pair"]):
            ctx.issue("V11", mid, f"{mid}: each pair entry must name a pool picture or wanted picture.")
        if "pair" in show and show["pair"][0] == show["pair"][1]:
            ctx.issue("V11", mid, f"{mid}: compare two different pictures.")
        elif "pair" in show:
            ctx.issue("V11", mid, f"{mid}: verify the narration compares these pictures or names both portraits within three seconds.", level="review")
        if "map" in show and len(set(show["map"]["places"])) >= 2:
            ctx.issue("V11", mid, f"{mid}: verify the narration describes a journey or a connection between these places.", level="review")
        explainer = explainer_show(show)
        if explainer == "dates":
            items = show["dates"]["items"]
            item_words = [item["word"] for item in items]
            if len({item["date"] for item in items}) < 3:
                ctx.issue("V11", mid, f"{mid}: a time axis needs three or more different years the narration states.")
            if any(not valid or not w0 <= word < w1 for word in item_words):
                ctx.issue("V11", mid, f"{mid}: put each date's word inside the moment.")
            elif item_words != sorted(item_words):
                ctx.issue("V11", mid, f"{mid}: order the dates as the voice says them.")
            spoken = {w.get("w", "").strip(".,;:!?()\"'") for w in ctx.words[w0:w1]} if valid else set()
            unspoken = [item["date"] for item in items if str(abs(item["date"])) not in spoken]
            if unspoken:
                ctx.issue("V11", mid, f"{mid}: verify that the narration states the years {', '.join(map(str, unspoken))} in this moment.", level="review")
        elif explainer == "relations":
            people, ties = show["relations"]["people"], show["relations"]["ties"]
            ids = [person["id"] for person in people]
            if len(set(ids)) != len(ids):
                ctx.issue("V11", mid, f"{mid}: give each person of the tree a unique id.")
            if any(tie["from"] not in ids or tie["to"] not in ids or tie["from"] == tie["to"] for tie in ties):
                ctx.issue("V11", mid, f"{mid}: each tie joins two different people of the tree.")
            if any(not valid or not w0 <= word < w1 for word in [p["word"] for p in people] + [t["word"] for t in ties if "word" in t]):
                ctx.issue("V11", mid, f"{mid}: put each name's and tie's word inside the moment.")
            tied = {tie[end] for tie in ties for end in ("from", "to")}
            if set(ids) - tied:
                ctx.issue("V11", mid, f"{mid}: verify that the narration ties {', '.join(sorted(set(ids) - tied))} to the others; leave out a person it does not tie.", level="review")
            moment_text = " ".join(w.get("w", "") for w in ctx.words[w0:w1]) if valid else ""
            unsaid = [person["name"] for person in people if not _contains(moment_text, person["name"])]
            if unsaid:
                ctx.issue("V11", mid, f"{mid}: verify that the narration names {', '.join(unsaid)} in this moment.", level="review")
        if explainer and any("point" in intent or "labels" in intent or "read" in intent for intent in m["say"]):
            fix = "Leave out marks on the painting while a time axis or family tree fills the screen, or show the painting here instead."
            ctx.issue("V13", mid, f"{mid}: {fix}", code="explainer_marks", args={"moment": mid}, fix=fix)
        if valid:
            for kind in explainer_kinds(m):
                where = ("the closing chapter" if in_closing else "the outro" if m["line"] in ctx.outro_line_ids
                         else f"the first {EXPLAINER_EARLY_S:g} seconds" if float(ctx.words[w0]["s"]) < EXPLAINER_EARLY_S - 1e-9 else None)
                if where:
                    fix = (f"Move the {kind} to a step chapter after second {EXPLAINER_EARLY_S:g}, or show the painting here "
                           "and say the content with marks on it.")
                    ctx.issue("V13", mid, f"{mid}: a {kind} may not stand in {where}. {fix}", code="explainer_misplaced",
                              args={"moment": mid, "kind": kind, "where": where}, fix=fix)


def check_say_intents_v5_v6_v8(ctx: ValidationContext) -> None:
    """V5/V6/V8/V12: ``intro``, ``point``, ``read``, ``labels``, ``number``, and screen-text verification."""
    intros = set()
    evidence = (
        ctx.narration
        + " "
        + ctx.fact_claims
        + " "
        + " ".join(str(value) for a in ctx.assets.values() for key, value in a.items() if key in ("caption", "title", "description"))
    )
    for m in ctx.doc["moments"]:
        mid, w0, w1, show, about = m["id"], m["w0"], m["w1"], m["show"], m["about"]
        valid = ctx.valid_word_span(m)
        borrowed, painting = ctx.classify_show(show)
        member = ctx.members.get(about)
        for intent in m["say"]:
            if "intro" in intent:
                who, word = intent["intro"], intent["word"]
                introduced = ctx.members.get(who)
                if introduced and introduced["kind"] == "thing":
                    if not thing_repeated_later(introduced, m["line"], ctx.timing):
                        fix = "Remove the intro (the voice explains the word), and set strip false."
                        ctx.issue("V6", mid, f"{mid}: {who} is not named again in a later chapter. {fix}", subject=who, code="intro_thing_not_needed", args={"moment": mid, "subject": who}, fix=fix)
                    elif not thing_shown(show, introduced, ctx.main_regions):
                        fix = "Show the whole thing in its region or a region containing it, or remove the intro."
                        ctx.issue("V6", mid, f"{mid}: {who} is not shown whole. {fix}", subject=who, code="intro_thing_not_shown", args={"moment": mid, "subject": who}, fix=fix)
                if borrowed:
                    fix = "Remove the intro and set strip false."
                    ctx.issue("V6", mid, f"{mid}: {who} is shown by a borrowed picture, whose caption names it. {fix}",
                              subject=who, code="intro_on_borrowed_picture", args={"moment": mid, "subject": who}, fix=fix)
                elif introduced and introduced["kind"] in ("place", "work"):
                    fix = "Remove the intro and set strip false: a place or another work is named by the caption of its picture."
                    ctx.issue("V6", mid, f"{mid}: {who} is introduced on the main painting. {fix}", subject=who, code="intro_place_on_painting", args={"moment": mid, "subject": who}, fix=fix)
                elif painting:
                    ctx.painting_intros.add(who)
                if who in intros:
                    ctx.issue("V5", mid, f"{mid}: remove the repeated introduction of {who}.")
                intros.add(who)
                if not introduced or not (ctx.depicts(show, introduced) or (introduced["kind"] == "thing" and thing_shown(show, introduced, ctx.main_regions)) or (show.get("whole") is True and introduced["kind"] == "person")):
                    ctx.issue("V5", mid, f"{mid}: introduce {who} while showing a listed depiction.")
                if not valid or not w0 <= word < w1:
                    ctx.issue("V5", mid, f"{mid}: put the intro word inside this moment.")
                elif introduced:
                    spoken = " ".join(w["w"] for w in ctx.words[word:w1])
                    if not any(_contains(spoken, name) and _tokens(spoken)[:len(_tokens(name))] == _tokens(name) for name in [introduced["name"], *introduced["also"]]):
                        ctx.issue("V5", mid, f"{mid}: move the intro word to where {who}'s name or alias is spoken.")
            for point in intent.get("point", []):
                region = point["region"]
                if not valid or not w0 <= point["word"] < w1:
                    ctx.issue("V8", mid, f"{mid}: put point word inside the moment.")
                if "picture" not in show and point_is_person(region, ctx.cast, ctx.main_regions):
                    ctx.issue("V8", mid, f"{mid}: do not point at person region {region}.", person_region=region)
                if ctx.picks is not None and region not in ctx.main_regions:
                    ctx.issue("V8", mid, f"{mid}: use a region present on the main painting.")
                elif valid and w0 <= point["word"] < w1:
                    wi = point["word"]
                    word_text = ctx.words[wi].get("w", "")
                    if member and member.get("kind") == "idea":
                        ctx.issue(
                            "V8", mid,
                            f"{mid}: cannot point to {region} at word {word_text!r} in a moment about idea {about}. Remove the pointer or change about to the concrete thing.",
                            code="point_word_not_name",
                            word=wi,
                            region=region,
                            args={"moment": mid, "word": word_text, "region": region},
                            fix=f"Remove the pointer to {region} from idea moment {mid}, or change the moment's subject to the concrete thing.",
                        )
                    else:
                        win_tokens = [t for k in range(wi, min(w1, wi + 3)) for t in _content_tokens(ctx.words[k].get("w", ""))]
                        holders = [c for c in ctx.cast if any(p.get("region") == region for p in c.get("shown_by", []))]
                        ref_texts = [region.replace("_", " ")]
                        if holders:
                            ref_texts.extend(t for c in holders for t in (c.get("name", ""), *(c.get("also") or [])))
                        elif ctx.picks is not None:
                            reg_obj = ctx.main_regions.get(region) or {}
                            ref_texts.append(reg_obj.get("label", ""))
                        ref_tokens = [t for text in ref_texts for t in _content_tokens(text)]
                        if (ctx.picks is not None or holders) and not (
                            win_tokens and ref_tokens and any(_word_matches(wt, rt) for wt in win_tokens for rt in ref_tokens)
                        ):
                            ctx.issue(
                                "V8", mid,
                                f"{mid}: point word {word_text!r} (index {wi}) does not name region {region}. Move the pointer to the word naming {region}, or remove the pointer.",
                                code="point_word_not_name",
                                word=wi,
                                region=region,
                                args={"moment": mid, "word": word_text, "region": region},
                                fix=f"Move the pointer on {mid} from word {wi} ({word_text!r}) to the word that names {region}, or remove the pointer.",
                            )
                ctx.issue("V8", mid, f"{mid}: verify {region} is not a person and can be framed with the shown picture.", level="review")
            texts = []
            if "read" in intent:
                texts.append(intent["read"]["text"])
                if "translation" in intent["read"]:
                    texts.append(intent["read"]["translation"])
            if "labels" in intent:
                for label in intent["labels"]:
                    texts.append(label["text"])
                    if "word" in label and (not valid or not w0 <= label["word"] < w1):
                        ctx.issue("V12", mid, f"{mid}: put label word inside the moment.")
                    if ctx.picks is not None and label["region"] not in ctx.main_regions:
                        ctx.issue("V12", mid, f"{mid}: use a label region present on the main painting.")
                    if ("word" in label and valid and w0 <= label["word"] < w1
                            and (ctx.mark_scope is None or mid in ctx.mark_scope)):
                        name = _tokens(label["text"])
                        moment_text = " ".join(w["w"] for w in ctx.words[w0:w1])
                        speech = _tokens(" ".join(w["w"] for w in ctx.words[label["word"]:w1]))
                        # A proper name in the sources can label a part the voice describes in other words.
                        if _contains(moment_text, label["text"]) and speech[:len(name)] != name:
                            ctx.issue("V12", mid, f"{mid}: use the short name spoken at word {label['word']} for {label['region']}.",
                                      code="label_word_not_name", region=label["region"])
                    if label_exceeds_word_limit(label["text"], ctx.label_max_words):
                        word_count = len(label["text"].split())
                        ctx.issue(
                            "V12", mid,
                            f"{mid}: label {label['text']!r} for {label['region']} is too long ({word_count} words; max {ctx.label_max_words}). Use the part's own short name.",
                            code="label_too_long",
                            region=label["region"],
                            text=label["text"],
                            args={"moment": mid, "region": label["region"], "text": label["text"], "words": word_count, "max_words": ctx.label_max_words},
                            fix=f"Shorten label {label['text']!r} on {mid} ({label['region']}) to the part's own name in at most {ctx.label_max_words} words.",
                        )
            if "number" in intent:
                row_words = [row["word"] for row in number_rows(intent["number"]) if "word" in row]
                if any(not valid or not w0 <= word < w1 for word in row_words):
                    ctx.issue("V12", mid, f"{mid}: put each number row's word inside the moment.")
                elif row_words != sorted(row_words):
                    ctx.issue("V12", mid, f"{mid}: order the number rows as the voice says them (each number row on its word).")
            for text in texts:
                if ctx.forbidden_text(text):
                    ctx.issue("V12", mid, f"{mid}: replace file or source text {text!r} with a supported label.")
                elif not _contains(evidence, text):
                    ctx.issue("V12", mid, f"{mid}: verify screen text against the narration or picture record: {text!r}.", level="review")


def check_post_moment_rules(ctx: ValidationContext) -> None:
    """V6/V7/V9/V10/V12: cast subtitles/strips, geometric camera checks, view repeats, and borrowed returns."""
    picture_text = " ".join(str(asset.get(field, "")) for asset in ctx.assets.values() for field in _PICTURE_TEXT_FIELDS)
    year_evidence = set(_YEAR_NUMBER.findall(" ".join(
        (ctx.narration, ctx.fact_claims, _SOURCE_PARAGRAPH_ID.sub("", ctx.sources), picture_text))))
    for member in ctx.cast:
        sub = member["sub"]
        if len(sub.split()) > SUBTITLE_MAX_WORDS or any(_contains(sub, name) for name in [member["name"], *member["also"]]):
            ctx.issue("V7", None, f"{member['id']}: shorten sub to {SUBTITLE_MAX_WORDS} words and omit the name and aliases.", subject=member["id"])
        unsupported = sorted(set(_YEAR_NUMBER.findall(sub)) - year_evidence)
        if unsupported:
            fix = "take the years from inputs/sources.md or the fact table, or leave the second line empty"
            ctx.issue("V7", None, f"{member['id']}: subtitle numbers lack evidence ({', '.join(unsupported)}); {fix}.",
                      subject=member["id"], fix=fix)
        if member["kind"] == "thing" and member["strip"]:
            if not any(any(i.get("intro") == member["id"] for i in m["say"]) and thing_repeated_later(member, m["line"], ctx.timing) for m in ctx.doc["moments"]):
                ctx.issue("V6", None, f"{member['id']}: remove the intro (the voice explains the word), and set strip false.", subject=member["id"])
            ctx.issue("V6", None, f"{member['id']}: verify the thing is named again in a later chapter and shown whole at its intro; otherwise remove the intro and set strip false.", subject=member["id"], level="review")
        if member["kind"] in ("person", "place", "work"):
            ident = member["id"]
            only_borrowed = ((ident in ctx.borrowed_subjects and ident not in ctx.painting_subjects)
                             or (bool(member["shown_by"]) and all(ref.get("picture", ctx.main) != ctx.main for ref in member["shown_by"])))
            if only_borrowed and ident not in ctx.painting_intros:
                if member["strip"]:
                    fix = "Set strip false: its picture's caption names it."
                    ctx.issue("V6", None, f"{ident}: {fix}", subject=ident, code="strip_without_painting_view", fix=fix)
            elif member["name"][:1].isupper() and not member["strip"]:
                ctx.issue("V6", None, f"{ident}: verify whether this is a proper name that needs a strip.", subject=ident, level="review")
        if member["kind"] in ("idea", "text") and member["strip"]:
            ctx.issue("V6", None, f"{member['id']}: disable the strip for ideas and text.", subject=member["id"])
        if sub and ctx.forbidden_text(sub):
            ctx.issue("V12", None, f"{member['id']}: replace file or source text in the subtitle.", subject=member["id"])

    geometric = None
    if ctx.main_picture.get("width") and ctx.main_picture.get("height") and ctx.words and ctx.timing.get("duration"):
        from bti.visual.views import predict_painting_visits

        try:
            head_findings = []
            framing_findings = []
            near_whole_findings = []
            small_region_findings = []
            out_and_back_findings = []
            geometric = predict_painting_visits(
                ctx.doc, ctx.timing, ctx.picks, ctx.style or ctx.style_id, ctx.facts,
                head_findings=head_findings, framing_findings=framing_findings,
                near_whole_findings=near_whole_findings,
                small_region_findings=small_region_findings,
                out_and_back_findings=out_and_back_findings,
            )
            for mid, region in dict.fromkeys(near_whole_findings):
                fix = "Choose a smaller region that serves the narration."
                ctx.issue("V9", mid, f"{mid}: region {region} produces a near-whole painting view. {fix}",
                          code="region_view_near_whole", level="review", args={"region": region}, fix=fix)
            for mid, region in framing_findings:
                fix = "Keep enough of the named region visible to recognize the subject and keep heads whole."
                ctx.issue("V9", mid, f"{mid}: the proposed camera crops the region {region}. {fix}",
                          code="region_out_of_frame", args={"region": region}, fix=fix)
            for mid, region, pct, w, h in dict.fromkeys(small_region_findings):
                fix = "Show a part that fits the frame (a new region), or a view that holds it with what the words name."
                ctx.issue("V9", mid, f"{mid}: the view of {region} is mostly other things: the region fills {pct}% of the frame "
                          f"({w} x {h} px, too tall or too narrow for it). Show a part of it that fits the frame, with a new region "
                          "for that part, or a view that holds it together with what the words name.",
                          code="region_small_in_frame", args={"region": region, "pct": pct, "w": w, "h": h}, fix=fix)
            for mid, region in dict.fromkeys(out_and_back_findings):
                fix = "Keep the wider view for this sentence, or keep the region through all three moments."
                ctx.issue("V9", mid, f"{mid}: the camera pulls away from {region} and pushes back to it. "
                          f"Keep the wider view for this sentence, or keep {region} through all three moments.",
                          code="view_out_and_back", args={"region": region}, fix=fix)
            for mid, names in head_findings:
                fix = "Reframe to show the whole heads, or keep the heads entirely outside a view of the thing."
                ctx.issue("V9", mid, f"{mid}: the proposed view cuts or loses {', '.join(names)}. {fix}",
                          code="head_cut_view", fix=fix)
        except (IndexError, KeyError, TypeError, ValueError):
            # Incomplete scripts may not compose. Their structural or reference
            # errors are already reported by the checks above.
            pass

    level = "error" if ctx.block_repeats else "review"
    if geometric is not None:
        from bti.visual.views import SETTLED_FRAME_IOU, frame_iou

        for group in geometric:
            kind = "whole" if group["whole"] else "region"
            limit = ctx.limits[f"{kind}_repeat_max"]
            count = len(group["visits"])
            if count <= limit:
                continue
            regions = sorted(group["regions"])
            name = "whole painting" if group["whole"] else " / ".join(regions) or "the same painting crop"
            alternatives = sorted({region for other in geometric if not other["whole"] and other is not group
                                   and len(other["visits"]) < ctx.limits["region_repeat_max"]
                                   and (group["whole"] or frame_iou(group["frame"], other["frame"]) < SETTLED_FRAME_IOU)
                                   for region in other["regions"] if region not in regions})
            same_regions = f" These region names produce this view: {', '.join(regions)}." if regions else ""
            distinct = f" Smaller distinct views with visits available: {', '.join(alternatives)}." if alternatives else ""
            for visit in group["visits"]:
                ids = list(dict.fromkeys(mid for frame in visit for mid in frame["moments"] if mid))
                if ids:
                    ctx.issue("V10", ids[0], f"{', '.join(ids)}: {name} appears in {count} separate visits (maximum {limit})."
                              f"{same_regions}{distinct} Choose another view that serves the narration.",
                              code=f"{kind}_repeat", level=level, moments=ids,
                              args={"view": name, "count": count, "limit": limit, "regions": regions, "alternatives": alternatives})
    else:
        for (kind, name), runs in ctx.visits.items():
            count = len(runs)
            limit = ctx.limits[f"{kind}_repeat_max"]
            if count > limit:
                for run in runs:
                    ids = [item["id"] for item in run]
                    ctx.issue("V10", ids[0], f"{', '.join(ids)}: {name} appears in {count} separate views (maximum {limit}); choose another view that serves the narration.",
                              code=f"{kind}_repeat", level=level, moments=ids, args={"view": name, "count": count, "limit": limit})

    starts = borrowed_showing_starts((m["id"], ctx.shown_pictures(m["show"])) for m in ctx.doc["moments"])
    for picture, showings in starts.items():
        if len(showings) > MAX_BORROWED_SHOWINGS:
            ctx.issue("V10", showings[MAX_BORROWED_SHOWINGS],
                      f"Borrowed picture {picture} appears in {len(showings)} separate showings. {BORROWED_RETURNS_HINT}",
                      level="review", code="borrowed_picture_returns", hint=BORROWED_RETURNS_HINT,
                      args={"picture": picture, "count": len(showings), "moments": showings})


VALIDATION_RULES: tuple[ValidationRule, ...] = (
    check_heads_v9,
    check_cast_and_wanted_v4,
    check_view_runs_v8_v10,
    check_moment_spans_v1_v2,
    check_framing_and_pacing_v9_v10,
    check_moment_subjects_v3,
    check_explainers_v11_v13,
    check_say_intents_v5_v6_v8,
    check_post_moment_rules,
)


def validate(
    doc: dict,
    timing: dict,
    picks: dict | None = None,
    *,
    style: str | dict | None = None,
    facts: dict | list | None = None,
    sources: str = "",
    mark_scope: set[str] | None = None,
    block_repeats: bool = False,
    require_heads: bool = False,
    rules: Sequence[ValidationRule] = VALIDATION_RULES,
) -> list[dict]:
    """Return all determinable issues without changing the supplied documents."""
    style_id, cfg, limits = _load_style_limits(style)
    issues, stop = _check_shape(doc, timing, float(cfg["shot_min_s"]))
    if stop:
        return issues
    ctx = ValidationContext.build(
        doc,
        timing,
        picks,
        style=style,
        style_id=style_id,
        cfg=cfg,
        limits=limits,
        facts=facts,
        sources=sources,
        mark_scope=mark_scope,
        block_repeats=block_repeats,
        require_heads=require_heads,
        issues=issues,
    )
    for rule in rules:
        rule(ctx)
    return ctx.issues
