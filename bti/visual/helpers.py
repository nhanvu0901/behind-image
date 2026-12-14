"""Pure lookups shared by visual-script consumers."""
from __future__ import annotations

import re

from bti import textfold


PERSON_MIN_REGION_COVERAGE = 1 / 4  # Small details inside a figure's rectangle can belong to the background.


def point_is_person(region: str, cast: list, regions: dict) -> bool:
    """A point target must name a person region or largely overlap it and cover a substantial part of it."""
    return next(person_region_matches(region, cast, regions), None) is not None


def person_region_matches(region: str, cast: list, regions: dict):
    """Yield the cast id and region behind each person match for a pointer target."""
    from bti.engine.viewchecks import region_point_box
    target = region_point_box(regions.get(region))
    target_area = (target[2] - target[0]) * (target[3] - target[1]) if target else 0.0
    for member in cast:
        if not isinstance(member, dict) or member.get("kind") != "person":
            continue
        for where in member.get("shown_by") or []:
            if not isinstance(where, dict):
                continue
            name = where.get("region")
            if name == region:
                yield member.get("id"), name
                continue
            if not name:
                continue
            outer = region_point_box(regions.get(name))
            if target and outer and target_area > 0:
                overlap = max(0.0, min(target[2], outer[2]) - max(target[0], outer[0])) * max(0.0, min(target[3], outer[3]) - max(target[1], outer[1]))
                outer_area = (outer[2] - outer[0]) * (outer[3] - outer[1])
                if overlap > target_area / 2 and overlap >= PERSON_MIN_REGION_COVERAGE * outer_area:
                    yield member.get("id"), name


def moment_words(moment: dict, timing: dict) -> tuple[list[str], float, float]:
    """Return the words and speech boundaries of a nonempty half-open span."""
    words = timing["words"]
    start, end = moment["w0"], moment["w1"]
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(words):
        raise ValueError("moment must have a nonempty word range within timing")
    return [w["w"] for w in words[start:end]], words[start]["s"], words[end - 1]["e"]


def sentence_for_word(timing: dict, index: int) -> tuple[int, int]:
    """Return the half-open sentence span using punctuation in the aligned words."""
    words = timing["words"]
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(words):
        raise IndexError(index)
    def ends(word):
        return bool(re.search(r'[.!?][\"\u2019\u201d\')\]]*$', word["w"]))
    start = index
    while start > 0 and not ends(words[start - 1]):
        start -= 1
    end = index + 1
    while end < len(words) and not ends(words[end - 1]):
        end += 1
    return start, end


def cast_member(cast: list[dict], member_id: str) -> dict | None:
    return next ( (member for member in cast if member.get("id") == member_id), None )


def show_matches(show: dict, member: dict) -> bool:
    """Match a concrete region or picture exactly against a cast member's places."""
    return show in member.get("shown_by", [])


def thing_repeated_later(member: dict, line: str, timing: dict) -> bool:
    """Whether a name or alias occurs in a subsequent chapter's speech."""
    chapters = [c.get('id') for c in timing.get('chapters', [])]
    beats = timing.get('beats', [])
    current = next((b.get('chapter') for b in beats if b.get('id') == line), None)
    if current not in chapters:
        return False
    later = set(chapters[chapters.index(current) + 1:])
    words = timing.get('words', [])
    name_toks = [t for n in [member.get('name', ''), *(member.get('also') or [])] if n and (t := textfold.words_no_possessive(n))]
    for beat in beats:
        if beat.get('chapter') not in later:
            continue
        spoken = ' '.join(w.get('w', '') for w in words[beat.get('w0', 0):beat.get('w1', 0)])
        have = textfold.words_no_possessive(spoken)
        for nt in name_toks:
            if any(have[i:i + len(nt)] == nt for i in range(len(have) - len(nt) + 1)):
                return True
    return False


def thing_shown(show: dict, member: dict, regions: dict) -> bool:
    """A region must contain the whole recorded region of the thing."""
    from bti.engine.viewchecks import region_point_box
    view = show.get('region')
    if not view:
        return False
    outer = region_point_box(regions.get(view))
    for where in member.get('shown_by', []):
        name = where.get('region')
        if name == view:
            return True
        inner = region_point_box(regions.get(name))
        if outer and inner and outer[0] <= inner[0] <= inner[2] <= outer[2] and outer[1] <= inner[1] <= inner[3] <= outer[3]:
            return True
    return False


def borrowed_show(show: dict, wanted: list, main: str | None) -> bool:
    """True only for a pool picture (including a resolved wanted picture)."""
    show = resolve_show(show, wanted)
    if 'pair' in show:
        return any(borrowed_show(part, wanted, main) for part in show['pair'])
    if 'want' in show:
        return True
    return bool(show.get('picture') and show['picture'] != main)


def pool_shows(picks: dict) -> dict[str, list[str]]:
    """Return each non-main asset and the cast ids recorded for it."""
    return {key: list(asset.get("shows", [])) for key, asset in picks.get("assets", {}).items()
            if key != picks.get("main_asset")}


def resolve_show(show: dict, wanted: list[dict]) -> dict:
    """Resolve a completed search without altering the original show."""
    import copy
    row = next((item for item in wanted if item.get("id") == show.get("want")), None)
    if row and row.get("status") == "none":
        return copy.deepcopy(show["else"])
    if row and row.get("status") == "found" and row.get("picture"):
        return {"picture": row["picture"]}
    return copy.deepcopy(show)


def resolve_want(show: dict, wanted: dict[str, dict]) -> dict:
    """Resolve a want for composition, using its fallback whenever no picture is ready."""
    if "want" not in show:
        return show
    row = wanted.get(show["want"], {})
    if row.get("status") == "found" and row.get("picture"):
        return {"picture": row["picture"]}
    fallback = show.get("else")
    return fallback if isinstance(fallback, dict) else {}


def visible_pair_parts(pair: list[dict], wanted: dict[str, dict]) -> list[tuple[dict, dict]]:
    """Return the original and resolved parts kept by the composer for a pair."""
    parts = [(part, resolve_want(part, wanted)) for part in pair]
    pictures = [(part, resolved) for part, resolved in parts if "picture" in resolved]
    # LAY-01 takes picture slots. When neither picture was found, keep the first painting fallback.
    return pictures or parts[:1]


NUMBER_ROWS_MIN_S = 5.0     # a number that compares 2 to 3 values stays at least this long (NUM-01: 5 to 9 s for two rows)
NUMBER_ROW_GAP_S = 1.2      # the next row never starts before the marks of the one before have run out (1.1 s)
NUMBER_LAST_ROW_S = 2.5     # the last row stays readable at least this long before the overlay ends


EXPLAINER_SHOWS = ("dates", "relations")   # show kinds that take the painting off the screen (TIME-01, TREE-01)
EXPLAINER_TECHNIQUES = {"dates": "TIME-01", "relations": "TREE-01"}
# Shows that are not a camera on the main painting (a borrowed picture, a pair, a map, a time axis, a tree), and the base
# techniques drawn without one. One list for the composer, the schedule and later work (fixes 5 and 6).
OFF_PAINTING_SHOWS = ("picture", "pair", "map", *EXPLAINER_SHOWS)
OFF_PAINTING_TECHNIQUES = ("LAY-01", "MAP-01", *EXPLAINER_TECHNIQUES.values())


def explainer_show(show: dict) -> str | None:
    """`dates` or `relations` when the show is a time axis or a relations tree, else None."""
    return next((kind for kind in EXPLAINER_SHOWS if isinstance(show, dict) and kind in show), None)


def relation_names(show: dict) -> list[str]:
    """The names a relations tree puts on the screen."""
    return [person["name"] for person in (show.get("relations") or {}).get("people") or [] if person.get("name")]


def number_rows(data: dict) -> list[dict]:
    """The rows of a `number` intent: one row (`text`, `of`), or the 2 to 3 compared rows, each with its word."""
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("rows"), list):
        return [r for r in data["rows"] if isinstance(r, dict)]
    return [{"text": data.get("text", ""), "of": data.get("of", "")}]


OPENING_VIEW_MIN_S = 5.0
OPENING_REGION_MIN_AREA = 1 / 4  # A figure or group in a crowded painting may cover only a quarter of the image.
# One whole part of the work (a panel of a triptych, one bank of a river) may be narrow but runs most of the height or width.
OPENING_REGION_MIN_SPAN = 0.9  # 0.8 would let a tall thing through (the saved Arnolfini bed runs 84% of the height)


def opening_region_fits(box) -> bool:
    """True when a region (x0, y0, x1, y1 in fractions of the painting) is wide enough for an opening view."""
    width, height = box[2] - box[0], box[3] - box[1]
    return (width * height + 1e-9 >= OPENING_REGION_MIN_AREA
            or height + 1e-9 >= OPENING_REGION_MIN_SPAN or width + 1e-9 >= OPENING_REGION_MIN_SPAN)


def turn_lines(timing: dict) -> set[str]:
    """The cold-open lines that tell the outline's turn (marked by `timing_with_chapter_roles`)."""
    cold = lines_in_role(timing, "cold_open")
    return {beat["id"] for beat in timing.get("beats", []) if beat.get("turn") and beat.get("id") in cold}

CLOSING_VIEW_GUIDANCE = (
    "Keep one view through the whole closing chapter: frame the subject of the video in the painting, "
    "using the whole painting only if no narrower view holds it. The first moment may arrive from the previous view "
    "with a pull or push. After that, keep the same show and use hold. Mark named details on that view through the close. Keep it unchanged and unmarked during the outro."
)


def lines_in_role(timing: dict, role: str) -> set[str]:
    chapters = {c["id"] for c in timing.get("chapters", []) if c.get("role") == role and c.get("id")}
    return {beat["id"] for beat in timing.get("beats", []) if beat.get("chapter") in chapters}


def closing_lines(timing: dict) -> set[str]:
    """The closing view spans the story's close and the outro."""
    beats = timing.get("beats", [])
    outros = lines_in_role(timing, "outro")
    closing = lines_in_role(timing, "closing")
    story_beats = [b for b in beats if b["id"] not in outros]
    if not closing and story_beats:
        last = story_beats[-1]
        chapter = last.get("chapter")
        closing = {b["id"] for b in story_beats if b.get("chapter") == chapter} if chapter else {last["id"]}
    return closing | outros


def opening_bridge_start(timing: dict) -> int | None:
    """Find the first timed word spoken after the opening's penultimate question."""
    from bti.script.cold_open import bridge_index
    cold = lines_in_role(timing, "cold_open")
    words = timing.get("words") or []
    spans = []
    for beat in timing.get("beats", []):
        if beat["id"] not in cold or not 0 <= beat["w0"] < beat["w1"] <= len(words):
            continue
        start = beat["w0"]
        while start < beat["w1"]:
            end = min(beat["w1"], sentence_for_word(timing, start)[1])
            spans.append((start, " ".join(w["w"] for w in words[start:end])))
            start = end
    at = bridge_index([s for _, s in spans])
    return spans[at][0] if at is not None else None


_FACT_ID = re.compile(r"\b[fF]\d+\b")
_TURN_FACT = re.compile(r"\bturn\b\W+(?:\w+\W+){0,6}?([fF]\d+)\b", re.IGNORECASE)


def outline_turn_fact(outline) -> str | None:
    """The fact id the cold open's PURPOSE names as its turn, or None when it cannot be told apart."""
    cold = next((c for c in getattr(outline, "chapters", []) or [] if c.role == "cold_open"), None)
    if cold is None:
        return None
    purpose = cold.purpose or ""
    named = _TURN_FACT.search(purpose)
    if named:
        return named.group(1).lower()
    ids = list(dict.fromkeys(i.lower() for i in _FACT_ID.findall(purpose)))
    listed = [i for i in ids if i in {f.lower() for f in cold.facts}] or ids
    return listed[0] if len(listed) == 1 else None


def turn_beats(narration, outline) -> set[str]:
    """Cold-open beats whose facts include the outline's turn fact (empty when the turn is unknown)."""
    fact = outline_turn_fact(outline) if outline else None
    if not fact or narration is None:
        return set()
    return {b.id for c in narration.chapters if c.role == "cold_open" for b in c.beats
            if fact in {f.lower() for f in b.facts}}


def timing_with_chapter_roles(timing: dict, project) -> dict:
    """Attach chapter roles, and the cold-open lines that tell the turn, without changing the persisted timing or its hash."""
    from bti.script.store import load_narration, load_outline
    narration = load_narration(project)
    roles = {c.id: c.role for c in narration.chapters} if narration else {}
    outline = load_outline(project)
    if outline:
        roles.update({c.id: c.role for c in outline.chapters if c.role == "closing" and roles.get(c.id) != "outro"})
    turns = turn_beats(narration, outline)
    out = {**timing, "chapters": [{**c, **({"role": roles[c.get("id")]} if c.get("id") in roles else {})}
                                   for c in timing.get("chapters", [])]}
    if turns and "beats" in timing:
        out["beats"] = [{**b, "turn": True} if b.get("id") in turns else b for b in timing["beats"]]
    return out


# ---------------------------------------------------------------------------------------------- wanted pictures no moment uses (brief 9)
def show_parts(show: dict) -> list[dict]:
    """The views a show names: the show itself, or each half of a pair."""
    if not isinstance(show, dict):
        return []
    pair = show.get("pair")
    return [part for part in pair if isinstance(part, dict)] if isinstance(pair, list) else [show]


def wants_in_use(visual: dict) -> set[str]:
    """The wanted ids a moment shows, and the ids whose found picture a moment shows directly by its key."""
    wanted = [w for w in visual.get("wanted") or [] if isinstance(w, dict)]
    by_picture = {w["picture"]: w["id"] for w in wanted if w.get("status") == "found" and w.get("picture")}
    used = set()
    for moment in visual.get("moments") or []:
        if not isinstance(moment, dict):
            continue
        for part in show_parts(moment.get("show")):
            if isinstance(part.get("want"), str):
                used.add(part["want"])
            elif part.get("picture") in by_picture:
                used.add(by_picture[part["picture"]])
    return used


def unused_wants(visual: dict) -> list[dict]:
    """The wanted entries that no moment shows, in the order of `wanted`."""
    used = wants_in_use(visual)
    return [w for w in visual.get("wanted") or [] if isinstance(w, dict) and w.get("id") not in used]


def found_clip(want: dict) -> bool:
    return want.get("kind") == "clip" and want.get("status") == "found" and bool(want.get("picture"))


_REGION_MARKS = ("point", "labels", "read")    # marks drawn on the painting; footage has none of its regions


def _plain_view(show: dict) -> dict | None:
    """A show that can stand as a want's fallback (`else`): a region or the whole painting."""
    if isinstance(show, dict) and set(show) == {"region"} and isinstance(show["region"], str):
        return {"region": show["region"]}
    if isinstance(show, dict) and show.get("whole") is True and set(show) == {"whole"}:
        return {"whole": True}
    return None


def restore_found_clips(before: dict, after: dict) -> list[dict]:
    """Put back a FOUND clip that a later pass (the repair after the search, a review edit) dropped from the moments.

    `after` is changed in place. A moment of `after` that shows the clip's picture by its key gets its want back (so the
    projection, the refusal route and the counts still see it). A clip no moment of `after` shows any more goes back on the
    moment of the same line that overlaps most the words of the moment that showed it in `before`: the show becomes
    `{"want": id, "else": <that moment's region or whole view>}`, and marks on painting regions, which footage cannot carry,
    are taken off that moment. A clip whose line has no plain moment left (only explainers, maps or pairs) is not placed.
    Returns one note per clip handled: {want, moment, action: "relinked" | "placed" | "not_placed", dropped_marks}."""
    notes = []
    wanted = {w["id"]: w for w in after.get("wanted") or [] if isinstance(w, dict) and isinstance(w.get("id"), str)}
    clips = {wid: w for wid, w in wanted.items() if found_clip(w)}
    if not clips:
        return notes
    moments = [m for m in after.get("moments") or [] if isinstance(m, dict)]
    origin = {}
    for old in before.get("moments") or []:
        if not isinstance(old, dict):
            continue
        for part in show_parts(old.get("show")):
            if part.get("want") in clips and part["want"] not in origin:
                origin[part["want"]] = (old, part)
    referenced = {part["want"] for m in moments for part in show_parts(m.get("show")) if isinstance(part.get("want"), str)}
    for wid, want in clips.items():
        if wid in referenced:
            continue
        fallback = (origin.get(wid) or (None, {}))[1].get("else")
        fallback = fallback if isinstance(fallback, dict) and fallback else {"whole": True}
        # The repair works on the settled script, where the want already reads as its picture: keep that view, relink it.
        relinked = next((m for m in moments if m.get("show") == {"picture": want["picture"]}), None)
        if relinked is not None:
            relinked["show"] = {"want": wid, "else": fallback}
            notes.append({"want": wid, "moment": relinked.get("id"), "action": "relinked", "dropped_marks": 0})
            continue
        if wid not in origin:
            notes.append({"want": wid, "moment": None, "action": "not_placed", "dropped_marks": 0})
            continue
        old = origin[wid][0]

        def overlap(m):
            if m.get("line") != old.get("line") or not all(isinstance(m.get(k), int) for k in ("w0", "w1")):
                return 0
            return max(0, min(m["w1"], old["w1"]) - max(m["w0"], old["w0"]))

        candidates = [m for m in moments if overlap(m) > 0 and _plain_view(m.get("show")) is not None]
        if not candidates:
            notes.append({"want": wid, "moment": old.get("id"), "action": "not_placed", "dropped_marks": 0})
            continue
        # The same moment first, then a moment without marks on the painting, then the widest overlap.
        target = max(candidates, key=lambda m: (m.get("id") == old.get("id"),
                                                not any(k in i for i in m.get("say") or [] for k in _REGION_MARKS),
                                                overlap(m)))
        target["show"] = {"want": wid, "else": _plain_view(target["show"])}
        if target.get("move") not in ("hold", "push"):
            target["move"] = "hold"
        say = target.get("say") or []
        kept = [intent for intent in say if not any(k in intent for k in _REGION_MARKS)]
        target["say"] = kept
        notes.append({"want": wid, "moment": target.get("id"), "action": "placed", "dropped_marks": len(say) - len(kept)})
    return notes


def clip_counts(visual: dict | None, storyboard: dict | None) -> dict:
    """How many clips the visual script asked for, found, and shows in the storyboard (FOOT-01 shots, one per clip)."""
    wanted = [w for w in (visual or {}).get("wanted") or [] if isinstance(w, dict) and w.get("kind") == "clip"]
    found = {w.get("picture") for w in wanted if found_clip(w)}
    shown = set()
    for shot in (storyboard or {}).get("shots") or []:
        if not isinstance(shot, dict):
            continue
        for slot in (shot.get("slots") or {}).values():
            if isinstance(slot, dict) and slot.get("asset") in found:
                shown.add(slot["asset"])
    return {"asked": len(wanted), "found": len(found), "shown": len(shown)}
