"""The operations of the picks document (`projects/<pid>/picks.json`, schema `bti.picks/1`, step 4).

The field names are the ones the document uses: `beat` (a narration line, `b0003`), `asset` (a key of `assets`), `region`,
`role`, `note`, `status`. A line shows its pictures in order; a line with none shows the main picture again (status `skip`).
Every operation checks its own fields against the document as the earlier operations of the batch left it.
"""
from __future__ import annotations

from bti.media import contentbox as pcb          # panelbox: the painted area of a picture
from bti.picks import doc as pdoc
from bti.picks import service as psvc

from . import schemacheck as S
from .registry import op

ROLES = list(pdoc.ROLES)
SOURCES = list(psvc.SOURCES) + ["book"]
SOURCE_VI = {"commons": "Wikimedia Commons", "met": "Bảo tàng Metropolitan", "pexels": "Pexels", "pixabay": "Pixabay",
             "osm": "OpenStreetMap", "book": "sách của dự án", "web": "trang web"}          # websearch: a picture found by the web search of the automatic choice

_REF_PATTERN = r"^\$[A-Za-z][A-Za-z0-9_]{0,31}$"
BEAT = S.string("A narration line (beat) id, such as b0003.", pattern=r"^b\d{1,8}$", hint="the letter b followed by digits, like b0003")
ASSET = S.string("An asset key of the picks document (such as A12), or a $ref made by an import earlier in the batch.",
                 pattern=r"^(\$[A-Za-z][A-Za-z0-9_]{0,31}|[A-Za-z0-9][A-Za-z0-9_.-]{0,39})$",
                 hint="an asset key like A12, or a $name made by an earlier import")
REGION = S.string("A region name of the asset (letters, digits, spaces, _ . -).", pattern=r"^[A-Za-z0-9_][A-Za-z0-9_ .-]{0,39}$",
                  hint="up to 40 letters, digits, spaces, _ . -")
NOTE = S.string("A short note (up to 400 characters).", max_length=400)
REF = S.string("A name for the asset this operation brings in; later operations of the batch write it as $name.",
               pattern=r"^[A-Za-z][A-Za-z0-9_]{0,31}$", hint="a name of letters, digits and _, starting with a letter")
KINDS = S.array(S.string("What the line does.", enum=list(pdoc.LINE_KINDS)),
                "What the line does: one or two of %s, in the order the line speaks (the automatic choice of pictures writes them). Leave it out to keep what "
                "the line has; send [] to remove it." % ", ".join(pdoc.LINE_KINDS), max_items=pdoc.MAX_KINDS)
MISSING = S.array(S.plain_object({
    "what": S.string("The picture that was asked for and not found.", min_length=1, max_length=pdoc.MISSING_WHAT_MAX),
    "code": S.string("Why it was not found (for example agent_none, no_candidates).", pattern="^" + pdoc.CODE_RE.pattern + "$", hint="lower-case words joined by _"),
    "queries": S.array(S.string("A search wording tried for this picture.", min_length=1, max_length=pdoc.MISSING_WHAT_MAX),
                       "The search wordings tried (first and retry) before giving up.", max_items=4)},
    required=["what", "code"], title="a missing picture {what, code}"),
    "The pictures that were asked for the line and not found (at most %d). Leave it out to keep what the line has; send [] to remove it." % pdoc.MAX_MISSING,
    max_items=pdoc.MAX_MISSING)
CAST_WHERE = S.plain_object({"region": REGION, "asset": ASSET}, title="the main painting region or chosen asset")
CAST_ENTRY = S.plain_object({
    "name": S.string("The figure's name.", min_length=1, max_length=160),
    "also": S.array(S.string("An alias.", min_length=1, max_length=160), max_items=30),
    "line": BEAT, "where": CAST_WHERE, "sure": S.boolean("Whether the identity is certain."),
    "words": S.string("The narration's exact cautious words, or empty.", max_length=400)},
    required=["name", "also", "line", "where", "sure", "words"], title="one named figure")
CAST = S.array(CAST_ENTRY, "Replace the cast entries for this line; other lines are kept.", max_items=100)


SUBJECT_ID = S.string("A stable subject id.", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
SUBJECT = S.plain_object({"id": SUBJECT_ID, "kind": S.string(enum=["person", "thing", "place", "work", "idea", "text"]),
    "name": S.string(min_length=1, max_length=160), "also": S.array(S.string(min_length=1, max_length=160), max_items=30), "sub": S.string(max_length=400), "strip": S.boolean(),
    "where": S.any_of(CAST_WHERE, S.array(CAST_WHERE, min_items=1), {"type": "null"})},
    required=["id", "kind", "name", "strip", "where"], title="a subject")
ABOUT = S.array(S.plain_object({"id": SUBJECT_ID, "words": S.string(min_length=1, max_length=400)},
    required=["id", "words"], title="a subject and its spoken words"), "Subjects in spoken order.", max_items=100)

ITEM = S.plain_object({
    "asset": ASSET,
    "region": S.string("A region of that asset to show, or null for the whole picture.", pattern=REGION["pattern"], nullable=True,
                       hint=REGION["x-hint"]),
    "role": S.string("What the picture is for.", enum=ROLES),
    "note": NOTE,
    "step": S.integer("The step of the wider net (2 or 3) that found this picture.", enum=[2, 3])},
    required=["asset"], title="a picture item {asset, region?, role?, note?}")


# ---------------------------------------------------------------- helpers
def _pic(ctx, key: str) -> str:
    return ctx.pic(key)


def _asset(ctx, value, field: str) -> str:
    key = ctx.resolve(value, "asset", field)
    if key not in ctx.doc["assets"]:
        ctx.bad(field, "no asset %r in the picks" % str(key)[:40], allowed=sorted(ctx.doc["assets"]), code="unknown_asset")
    return key


def _beat(ctx, value, field: str = "beat") -> str:
    f = ctx.facts
    if f.present and value not in f.beat_set:
        ctx.bad(field, "no beat %r in the narration" % str(value)[:20], allowed=f.beat_ids, code="unknown_beat")
    ctx.in_scope(value, field, "beat")
    return value


def _entry(ctx, bid: str) -> dict:
    return ctx.doc["beats"].setdefault(bid, {"items": [], "status": "todo", "note": ""})


def _item(ctx, it: dict, base: str) -> dict:
    key = _asset(ctx, it["asset"], base + "asset")
    a = ctx.doc["assets"][key]
    region = it.get("region") or None
    if region is not None:
        regs = a.get("regions") or {}
        if region not in regs:
            ctx.bad(base + "region", "no region %r on asset %r" % (region, key), allowed=sorted(regs), code="unknown_region")
    role = it.get("role") or ("video" if a.get("kind") == "video" else "detail")
    out = {"asset": key, "region": region, "role": role, "note": it.get("note") or ""}
    if it.get("step") in (2, 3):
        out["step"] = int(it["step"])
    return out



def _set_names(ctx, bid: str, o: dict, items: list[dict]) -> None:
    if "names" not in o:
        return
    current = ctx.doc.get("names") or []
    untouched = [n for n in current if n.get("line") != bid]
    seen = {v.casefold() for n in untouched for v in [n.get("name", "")] + n.get("also", []) if isinstance(v, str)}
    rows = []
    for i, n in enumerate(o["names"]):
        if n["line"] != bid:
            ctx.bad("names[%d].line" % i, "the cast entry must belong to this line")
        where = n["where"]
        if set(where) == {"region"}:
            if not any(it["asset"] == ctx.doc.get("main_asset") and it.get("region") == where["region"] for it in items):
                ctx.bad("names[%d].where" % i, "the main painting region must be one of this line's pictures")
        elif set(where) == {"asset"}:
            key = _asset(ctx, where["asset"], "names[%d].where.asset" % i)
            if not any(it["asset"] == key for it in items):
                ctx.bad("names[%d].where" % i, "the asset must be one of this line's pictures")
            where = {"asset": key}
        else:
            ctx.bad("names[%d].where" % i, "give exactly one region or asset")
        aliases = {v.casefold() for v in [n["name"]] + n["also"]}
        if seen & aliases:
            ctx.bad("names[%d]" % i, "this figure or alias is already in the cast")
        seen.update(aliases)
        rows.append({**n, "where": dict(where)})
    ctx.touch("names")
    ctx.doc["names"] = untouched + rows

def _keep_what_is_known(ctx, b: dict, o: dict) -> None:
    """`kinds` and `missing` of a line stay as they are unless the operation sends new ones (an empty list takes them away)."""
    if "kinds" in o and len(set(o["kinds"])) != len(o["kinds"]):
        ctx.bad("kinds", "the same word is written twice: name each thing the line does once", allowed=list(pdoc.LINE_KINDS))
    for key in ("kinds", "missing"):
        if key in o:
            if o[key]:
                b[key] = [dict(x) if isinstance(x, dict) else x for x in o[key]]
            else:
                b.pop(key, None)


def _say_beat(ctx, bid: str, variant: str = "default", **vars) -> None:
    ctx.say({"beat": bid}, ctx.facts.beat_time(bid), variant, n=ctx.facts.beat_no(bid), **vars)


# ---------------------------------------------------------------- operations
@op("picks", "set_subjects", summary="Replace the project's subject table.",
    schema=S.obj("set_subjects", ["subjects"], {"subjects": S.array(SUBJECT, max_items=1000)}),
    example={"op": "set_subjects", "subjects": [{"id": "memory", "kind": "idea", "name": "memory", "strip": False, "where": None}]},
    sentences="Đã đổi danh sách đối tượng")
def set_subjects(ctx, o):
    ctx.whole_document("set_subjects")
    rows = []
    seen = set()
    for i, subject in enumerate(o["subjects"]):
        row = dict(subject)
        if row["id"] in seen:
            ctx.bad("subjects[%d].id" % i, "the id is repeated")
        seen.add(row["id"])
        if row["kind"] in ("idea", "text") and row["strip"]:
            ctx.bad("subjects[%d].strip" % i, "ideas and texts do not have a strip")
        if not row["name"].strip():
            ctx.bad("subjects[%d].name" % i, "the name cannot be blank")
        if "also" in row:
            if any(not a.strip() for a in row["also"]):
                ctx.bad("subjects[%d].also" % i, "each alternate name must be non-empty")
            row["also"] = list(row["also"])
        where = row["where"]
        resolved = []
        for place in pdoc.subject_places(row):
            if set(place) == {"region"}:
                main = ctx.doc.get("main_asset")
                if place["region"] not in ((ctx.doc.get("assets", {}).get(main) or {}).get("regions") or {}):
                    ctx.bad("subjects[%d].where.region" % i, "no such region on the main painting")
                resolved.append(place)
            elif set(place) == {"asset"}:
                resolved.append({"asset": _asset(ctx, place["asset"], "subjects[%d].where.asset" % i)})
            else:
                ctx.bad("subjects[%d].where" % i, "give a region or asset")
        if where is not None:
            row["where"] = resolved if isinstance(where, list) else resolved[0]
        rows.append(row)
    ctx.touch("subjects")
    ctx.doc["subjects"] = rows
    ctx.say({"part": "subjects"})


@op("picks", "set_about", summary="Set the subjects of a narration line in spoken order.",
    schema=S.obj("set_about", ["beat", "about"], {"beat": BEAT, "about": ABOUT}),
    example={"op": "set_about", "beat": "b0001", "about": []},
    sentences="Đoạn {n}: đã đổi đối tượng")
def set_about(ctx, o):
    bid = _beat(ctx, o["beat"])
    known = {s["id"] for s in ctx.doc.get("subjects") or []}
    for i, row in enumerate(o["about"]):
        if row["id"] not in known:
            ctx.bad("about[%d].id" % i, "no such subject")
        if not row["words"].strip():
            ctx.bad("about[%d].words" % i, "words cannot be blank")
    ctx.touch("beat:" + bid)
    _entry(ctx, bid)["about"] = [dict(row) for row in o["about"]]
    _say_beat(ctx, bid)

@op("picks", "set_main",
    summary="Choose the main picture (the whole painting) of the video.",
    schema=S.obj("set_main", ["asset"], {"asset": ASSET}),
    example={"op": "set_main", "asset": "B"},
    sentences="Tranh chính: đổi sang {pic}")
def set_main(ctx, o):
    ctx.whole_document("set_main")
    key = _asset(ctx, o["asset"], "asset")
    if ctx.doc["assets"][key].get("kind") == "video":
        ctx.bad("asset", "a video cannot be the main picture", code="video_not_main")
    ctx.touch("main")
    from bti.picks.reproductions import set_main
    set_main(ctx.doc, key)
    ctx.say({"asset": key}, pic=_pic(ctx, key))


@op("picks", "set_region",
    summary="Set (add or replace) a named region of an asset: a point, with an optional radius, in pixels of the stored picture.",
    schema=S.obj("set_region", ["asset", "region", "x", "y"], {
        "asset": ASSET, "region": REGION,
        "x": S.number("Centre, pixels from the left edge of the picture."),
        "y": S.number("Centre, pixels from the top edge of the picture."),
        "rx": S.number("Horizontal radius in pixels; leave out for a point.", exclusive_minimum=0),
        "ry": S.number("Vertical radius in pixels; leave out for a point.", exclusive_minimum=0),
        "label": S.string("What the region shows, up to 80 characters.", max_length=80),
        "tight": S.boolean("True when the region box was tightened by the second look and confirmed on a check picture."),
        "thing": S.string("What the region shows, 2 to 8 English words (up to %d characters)." % pdoc.THING_MAX, min_length=1, max_length=pdoc.THING_MAX),
        "rough": S.array(S.integer("Pixel coordinate of the rough box on the stored picture.", minimum=0),
                         "The rough box [x0, y0, x1, y1] in pixels of the stored picture before tightening (kept for the record).", min_items=4, max_items=4)}),
    example={"op": "set_region", "asset": "A", "region": "MIRROR", "x": 700, "y": 420, "rx": 120, "ry": 120, "label": "The mirror",
             "tight": True, "thing": "convex mirror on back wall", "rough": [540, 260, 860, 580]},
    sentences="Vùng {region} của {pic}: đã đặt")
def set_region(ctx, o):
    ctx.whole_document("set_region")
    key = _asset(ctx, o["asset"], "asset")
    a = ctx.doc["assets"][key]
    w, h = int(a.get("width") or 0), int(a.get("height") or 0)
    if w and not 0 <= o["x"] <= w:
        ctx.bad("x", "must be between 0 and %d (the width of the stored picture)" % w)
    if h and not 0 <= o["y"] <= h:
        ctx.bad("y", "must be between 0 and %d (the height of the stored picture)" % h)
    if "rough" in o:
        rb = pdoc._rough(o["rough"])
        if rb is None:
            ctx.bad("rough", "must be four integers [x0, y0, x1, y1] with x0 < x1 and y0 < y1")
        elif key not in ctx.placeholders and ((w and rb[2] > w) or (h and rb[3] > h)):
            ctx.bad("rough", "must lie inside %d x %d (the size of the stored picture)" % (w, h))
    regions = a.get("regions") or {}
    if o["region"] not in regions and len(regions) >= pdoc.MAX_REGIONS:
        ctx.bad("region", "an asset has at most %d regions" % pdoc.MAX_REGIONS)
    rr = pdoc._region({k: o[k] for k in ("x", "y", "rx", "ry", "label", "tight", "thing", "rough") if k in o})
    ctx.touch("regions:" + key)
    a.setdefault("regions", {})[o["region"]] = rr
    ctx.say({"asset": key}, region=o["region"], pic=_pic(ctx, key))


@op("picks", "remove_region",
    summary="Remove a named region of an asset (the pictures of a line that use it must be changed in the same batch, before this operation).",
    schema=S.obj("remove_region", ["asset", "region"], {"asset": ASSET, "region": REGION}),
    example={"op": "remove_region", "asset": "A", "region": "HANDS"},
    sentences="Vùng {region} của {pic}: đã bỏ")
def remove_region(ctx, o):
    ctx.whole_document("remove_region")
    key = _asset(ctx, o["asset"], "asset")
    regions = ctx.doc["assets"][key].get("regions") or {}
    if o["region"] not in regions:
        ctx.bad("region", "no region %r on asset %r" % (o["region"], key), allowed=sorted(regions), code="unknown_region")
    ctx.touch("regions:" + key)
    del ctx.doc["assets"][key]["regions"][o["region"]]
    ctx.say({"asset": key}, region=o["region"], pic=_pic(ctx, key))


@op("picks", "set_picks",
    summary="Replace all the pictures of one narration line (use skip_beat to show the main picture instead).",
    schema=S.obj("set_picks", ["beat", "items"], {
        "beat": BEAT,
        "items": S.array(ITEM, "The pictures of the line, in the order they are shown (1 to %d)." % pdoc.MAX_ITEMS, min_items=1,
                         max_items=pdoc.MAX_ITEMS),
        "reason": S.string("Why these pictures; kept as the note of the line (up to 400 characters).", max_length=400),
        "kinds": KINDS, "missing": MISSING, "names": CAST}),
    example={"op": "set_picks", "beat": "b0003", "items": [{"asset": "B"}, {"asset": "A", "region": "HEAD", "role": "detail"}],
             "reason": "Both pictures show the room."},
    sentences="Đoạn {n}: thay {k} hình")
def set_picks(ctx, o):
    bid = _beat(ctx, o["beat"])
    items = [_item(ctx, it, "items[%d]." % n) for n, it in enumerate(o["items"])]
    ctx.touch("beat:" + bid)
    b = _entry(ctx, bid)
    b["items"], b["status"] = items, "picked"
    if "reason" in o:
        b["note"] = o["reason"]
    _keep_what_is_known(ctx, b, o)
    _set_names(ctx, bid, o, items)
    _say_beat(ctx, bid, k=len(items))


@op("picks", "add_pick",
    summary="Add one picture to a narration line, at the end or at a position.",
    schema=S.obj("add_pick", ["beat", "asset"], {
        "beat": BEAT, "asset": ASSET,
        "region": ITEM["properties"]["region"], "role": ITEM["properties"]["role"], "note": NOTE,
        "position": S.integer("Where to put it among the pictures of the line, counting from 0; leave out to add it last.", minimum=0)}),
    example={"op": "add_pick", "beat": "b0004", "asset": "B", "role": "context"},
    sentences="Đoạn {n}: thêm {pic}")
def add_pick(ctx, o):
    bid = _beat(ctx, o["beat"])
    item = _item(ctx, o, "")
    ctx.touch("beat:" + bid)
    b = _entry(ctx, bid)
    if len(b["items"]) >= pdoc.MAX_ITEMS:
        ctx.bad("beat", "a line shows at most %d pictures" % pdoc.MAX_ITEMS)
    pos = o.get("position")
    if pos is not None and pos > len(b["items"]):
        ctx.bad("position", "must be between 0 and %d (the line has %d picture%s)" % (len(b["items"]), len(b["items"]),
                                                                                       "" if len(b["items"]) == 1 else "s"))
    b["items"].insert(len(b["items"]) if pos is None else int(pos), item)
    b["status"] = "picked"
    _say_beat(ctx, bid, pic=_pic(ctx, item["asset"]))


@op("picks", "remove_stale_beats",
    summary="Remove picks for lines no longer in the current narration, including their names.",
    schema=S.obj("remove_stale_beats", [], {}),
    example={"op": "remove_stale_beats"},
    sentences="Bỏ đoạn {beat} không còn trong lời dẫn")
def remove_stale_beats(ctx, o):
    ctx.whole_document("remove_stale_beats")
    if not ctx.facts.present:
        ctx.bad("", "the current narration is required")
    stale = set(ctx.doc["beats"]) - ctx.facts.beat_set
    for bid in sorted(stale):
        ctx.touch("beat:" + bid)
        del ctx.doc["beats"][bid]
        ctx.say({"beat": bid}, beat=bid)
    if "names" in ctx.doc:
        kept = [n for n in ctx.doc["names"] if n.get("line") in ctx.facts.beat_set]
        if len(kept) != len(ctx.doc["names"]):
            ctx.touch("names")
            ctx.doc["names"] = kept


@op("picks", "remove_pick",
    summary="Remove one picture of a narration line, by its position among the pictures of the line (counting from 0, as the earlier operations of the batch left them).",
    schema=S.obj("remove_pick", ["beat", "index"], {
        "beat": BEAT, "index": S.integer("Position of the picture in the line, counting from 0.", minimum=0)}),
    example={"op": "remove_pick", "beat": "b0001", "index": 0},
    sentences="Đoạn {n}: bỏ {pic}")
def remove_pick(ctx, o):
    bid = _beat(ctx, o["beat"])
    items = (ctx.doc["beats"].get(bid) or {}).get("items") or []
    idx = int(o["index"])
    if idx >= len(items):
        ctx.bad("index", "the line has %d picture%s: the index must be between 0 and %d" % (len(items), "" if len(items) == 1 else "s", len(items) - 1)
                if items else "the line has no picture to remove")
    ctx.touch("beat:" + bid)
    b = _entry(ctx, bid)
    gone = b["items"].pop(idx)
    if not b["items"] and b.get("status") == "picked":
        b["status"] = "todo"
    _say_beat(ctx, bid, pic=_pic(ctx, gone["asset"]))


@op("picks", "skip_beat",
    summary="Make a narration line show the main picture again (it keeps no pictures of its own).",
    schema=S.obj("skip_beat", ["beat"], {
        "beat": BEAT, "reason": S.string("Why; kept as the note of the line (up to 400 characters).", max_length=400),
        "kinds": KINDS, "missing": MISSING, "names": CAST}),
    example={"op": "skip_beat", "beat": "b0003", "reason": "The main picture says it all."},
    sentences="Đoạn {n}: dùng lại tranh chính")
def skip_beat(ctx, o):
    bid = _beat(ctx, o["beat"])
    ctx.touch("beat:" + bid)
    b = _entry(ctx, bid)
    b["items"], b["status"] = [], "skip"
    if "reason" in o:
        b["note"] = o["reason"]
    _keep_what_is_known(ctx, b, o)
    _set_names(ctx, bid, o, [])
    _say_beat(ctx, bid)


@op("picks", "import",
    summary="Bring one found picture into the project (the same sources and code path as POST .../picks/import and .../picks/import-book-image). "
            "Imports run first, before anything is written; a dry run only checks the shape. Videos are cut by the long job, not here. "
            "A download is polite and patient (one request a second to a host; a refusal of \"too many requests\" is waited for, up to about six minutes before the error `source_rate_limited`): send a batch with an import with a long timeout.",
    schema=S.obj("import", ["source", "source_id"], {
        "source": S.string("Where the picture is found: a picture source, or `book` for a picture of the project's books.", enum=SOURCES),
        "source_id": S.string("The id the search gave (or, for `book`, the source_id of GET .../picks/book-images).", min_length=1,
                              max_length=300),
        "as_main": S.boolean("Also make it the main picture."),
        "ref": REF}),
    example={"op": "import", "source": "commons", "source_id": "File:Jan van Eyck - The Arnolfini Portrait - Google Art Project.jpg",
             "ref": "found"},
    sentences={"default": "Nhập hình từ {source}", "main": "Nhập hình từ {source} và đặt làm tranh chính"})
def import_(ctx, o):
    as_main = bool(o.get("as_main"))
    if as_main:
        ctx.whole_document("import with as_main")
    if ctx.dry_run:
        key = "dry_%d" % ctx.index
        while key in ctx.doc["assets"]:
            key += "_"
        asset = {"file": "media/dry_run_%d" % ctx.index, "kind": "image", "title": "", "artist": "", "year": "", "width": 0, "height": 0,
                 "credit": {"flag": None}, "regions": {}}
        ctx.placeholders.add(key)
    else:
        got = ctx.fetched.get(ctx.index)
        if got is None:
            ctx.fail("import_failed", "ops[%d]: the picture was not fetched before the batch was applied" % ctx.index)
        key, asset = got["asset_key"], got["asset"]
        if as_main and asset.get("kind") == "video":
            ctx.bad("as_main", "a video cannot be the main picture", code="video_not_main")
    existed = key in ctx.doc["assets"]
    ctx.touch("asset:" + key)
    ctx.touch("regions:" + key)
    if as_main:
        ctx.touch("main")
    psvc.register_into(ctx.doc, key, asset, as_main)
    ctx.imported.add(key)
    if not existed:
        ctx.created["assets"].append(key)
    ctx.define_ref(o.get("ref"), "asset", key)
    ctx.say({"asset": None if ctx.dry_run else key}, variant="main" if as_main else "default", source=SOURCE_VI[o["source"]])


# capwrite: one caption per picture, shared by all its uses.
@op("picks", "set_caption",
    summary="Set or clear the short caption shown under a borrowed picture.",
    schema=S.obj("set_caption", ["asset", "caption"], {"asset": ASSET,
        "caption": S.string("A clean English picture title, or empty to clear.", max_length=pdoc.CAPTION_MAX),
        "caption_by": S.string("The maker or place and date, if known.", max_length=pdoc.CAPTION_BY_MAX)}),
    example={"op": "set_caption", "asset": "B", "caption": "Silk damask", "caption_by": "Italy, about 1500"},
    sentences="Chú thích của {pic}: đã lưu")
def set_caption(ctx, o):
    ctx.whole_document("set_caption")
    key = _asset(ctx, o["asset"], "asset")
    value = o["caption"].strip()
    if o["caption"] and not pdoc.caption_valid(o["caption"], key):
        ctx.bad("caption", "must be a short, clean picture label")
    by = o.get("caption_by", "")
    if by and not pdoc.caption_value_valid({"title": o["caption"], "by": by}, key):
        ctx.bad("caption_by", "needs a title and a distinct, clean second line")
    ctx.touch("asset:" + key)
    record = ctx.doc["assets"][key]
    record.pop("caption_by", None)
    if value:
        record.update(pdoc.caption_fields({"title": value, "by": by} if "caption_by" in o else value))
    else:
        record.pop("caption", None)
    ctx.say({"asset": key}, pic=_pic(ctx, key))


# visualdoc: the cast ids and period belong to the picture, shared by all uses.
@op("picks", "set_picture_info",
    summary="Set the cast shown by a picture and its period.",
    schema=S.obj("set_picture_info", ["asset", "shows", "period"], {
        "asset": ASSET, "shows": S.array(SUBJECT_ID, "Cast ids shown by this picture.", max_items=1000),
        "period": S.string("When the picture depicts its subject, or null if unknown.", enum=["then", "later", "today", None], nullable=True)}),
    example={"op": "set_picture_info", "asset": "B", "shows": [], "period": None},
    sentences="Thông tin của {pic}: đã lưu")
def set_picture_info(ctx, o):
    ctx.whole_document("set_picture_info")
    key = _asset(ctx, o["asset"], "asset")
    if key == ctx.doc.get("main_asset"):
        ctx.bad("asset", "picture pool fields belong to a borrowed picture")
    if len(set(o["shows"])) != len(o["shows"]):
        ctx.bad("shows", "list each cast id once")
    ctx.touch("asset:" + key)
    ctx.doc["assets"][key]["shows"] = list(o["shows"])
    ctx.doc["assets"][key]["period"] = o["period"]
    ctx.say({"asset": key}, pic=_pic(ctx, key))


# ---------------------------------------------------------------- panelbox (2026-11-20): the painted area of a picture
@op("picks", "set_content_box",
    summary="Set the painted area of a picture: the box (pixels of the stored picture) that is the painting itself, without the black or grey ground of a museum photograph "
            "round a panel. The camera of the video never leaves the box of the main painting; the program finds one by itself when a picture is imported or made the main "
            "one, and this replaces what it found.",
    schema=S.obj("set_content_box", ["asset", "x0", "y0", "x1", "y1"], {
        "asset": ASSET,
        "x0": S.number("Left edge of the painted area, pixels from the left edge of the picture.", minimum=0),
        "y0": S.number("Top edge of the painted area, pixels from the top edge of the picture.", minimum=0),
        "x1": S.number("Right edge of the painted area, pixels from the left edge of the picture (more than x0).", minimum=0),
        "y1": S.number("Bottom edge of the painted area, pixels from the top edge of the picture (more than y0).", minimum=0)}),
    example={"op": "set_content_box", "asset": "A", "x0": 40, "y0": 50, "x1": 1160, "y1": 1550},
    sentences="Vùng tranh của {pic}: đã đặt")
def set_content_box(ctx, o):
    ctx.whole_document("set_content_box")
    key = _asset(ctx, o["asset"], "asset")
    a = ctx.doc["assets"][key]
    if a.get("kind") == "video":
        ctx.bad("asset", "a video has no painted area: only a picture can have one")
    w, h = int(a.get("width") or 0), int(a.get("height") or 0)
    box = (o["x0"], o["y0"], o["x1"], o["y1"])
    problem = None if key in ctx.placeholders else pcb.box_problem(box, w, h)          # the stand-in of a dry run's import has no size
    if problem:
        ctx.bad("x0", problem)
    ctx.touch("asset:" + key)
    a["content_box"] = pcb.record(box, "set")
    ctx.say({"asset": key}, pic=_pic(ctx, key))


@op("picks", "clear_content_box",
    summary="Take away the painted area of a picture, so that the program finds it again from the picture (the main painting gets the new finding when the picks are saved).",
    schema=S.obj("clear_content_box", ["asset"], {"asset": ASSET}),
    example={"op": "clear_content_box", "asset": "D"},
    sentences="Vùng tranh của {pic}: để chương trình tự tìm lại")
def clear_content_box(ctx, o):
    ctx.whole_document("clear_content_box")
    key = _asset(ctx, o["asset"], "asset")
    ctx.touch("asset:" + key)
    ctx.doc["assets"][key].pop("content_box", None)
    ctx.say({"asset": key}, pic=_pic(ctx, key))


# mapnames: keep a distinct pool record for each resolved journey.
@op("picks", "set_map_places",
    summary="Create a map record with ordered geocoded places.",
    schema=S.obj("set_map_places", ["asset", "places", "missing"], {
        "asset": ASSET, "places": S.array(S.plain_object({
            "id": S.string(pattern=r"^[A-Za-z0-9_-]{1,24}$"),
            "name": S.string(min_length=1, max_length=120),
            "lonlat": S.array(S.number(), min_items=2, max_items=2)},
            required=["id", "name", "lonlat"]), min_items=2, max_items=12),
        "missing": S.array(S.string(max_length=200), max_items=12), "ref": REF}),
    example={"op": "set_map_places", "asset": "B", "places": [
        {"id": "p1", "name": "Lucca", "lonlat": [10.5, 43.8]},
        {"id": "p2", "name": "Bruges", "lonlat": [3.2, 51.2]}], "missing": [], "ref": "journey"},
    sentences="Đã lưu các địa điểm trên bản đồ")
def set_map_places(ctx, o):
    import copy, hashlib, json
    source = _asset(ctx, o["asset"], "asset")
    if source == ctx.doc.get("main_asset"):
        ctx.bad("asset", "a map must use a borrowed asset")
    ids = [p["id"] for p in o["places"]]
    if len(set(ids)) != len(ids) or any(not (-180 <= p["lonlat"][0] <= 180 and -85 <= p["lonlat"][1] <= 85) for p in o["places"]):
        ctx.bad("places", "invalid or duplicate map coordinates")
    digest = hashlib.sha256(json.dumps([source, o["places"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
    key = "map_" + digest
    existed = key in ctx.doc["assets"]
    ctx.touch("asset:" + key)
    asset = copy.deepcopy(ctx.doc["assets"][source])
    asset["places"], asset["map_missing"] = copy.deepcopy(o["places"]), list(o["missing"])
    ctx.doc["assets"][key] = asset
    if not existed:
        ctx.created["assets"].append(key)
    ctx.define_ref(o.get("ref"), "asset", key)
    ctx.say({"asset": key})
