"""Corrections of the text of an entry, applied every time an entry is assembled (clean.entry). Nothing here writes into
library/clean_text: the clean pages stay as they were made, and every fix is applied again at each build, so a rebuild keeps it.

Two layers:

1. Layout rules (code, general). They recognise parts of a page that are not the main text of the entry:
   - every book: `[sidebar-start] Title` ... `[sidebar-end]` (a boxed aside, Dasal) is a side box; a paragraph cut in two at a line
     or a page (it ends without a full stop and the next one starts in lower case) is joined.
   - Hodge (`hodge_aid`): the label of the work under its title (medium, size, museum) is meta; the comparison box (a caption of
     another picture and its paragraph) is a side box, also when the caption was glued to the start of the paragraph; a short titled
     aside is a side box; the italic call-out of a details page is not part of the detail it sits beside; a line in capitals read from
     inside a picture is dropped.
   Side boxes are moved after the main text, each under a heading that says what it is ("Side box on another work: <caption>"), so
   a reader never takes the facts of another picture for facts of this one. Call-outs are moved to the end of the introduction.

2. Correction files (data, made by a person from the PDF page): library/overrides/text/<book_id>.json, tracked in git:

     {"book_id": "hodge_aid",
      "works": {"hodge_aid/003": [
          {"op": "replace", "page": 25, "find": "isth-century", "replace": "15th-century", "why": "OCR: ..."},
          {"op": "mark", "page": 22, "para": "Believed to be", "as": "other_work", "title": "...", "why": "..."},
          {"op": "drop", "page": 385, "para": "IRT", "why": "..."},
          {"op": "join", "page": 386, "para": "Action painting", "why": "..."},
          {"op": "split", "page": 221, "para": "Train Tracks", "at": "The Impressionists", "as": "caption", "why": "..."},
          {"op": "move", "page": 142, "para": "Holbein refers", "before": "Central role of mathematics", "why": "..."}]}}

   `page` is the 1-based PDF page; `para` is the start of one paragraph of that page (as the clean page has it, or as the layout rules
   left it); `find` must occur exactly once on the page (in the paragraph `para` when one is given). Every entry needs `why`.
   A correction that does not match is reported (clean.entry's `fixes.failed`, the dossier source's `text_fixes`, the build log and
   `python -m bti.library textfix`), never skipped without a word.

   library/overrides/text/conflicts.json lists real disagreements of the books (an author against another author, or one passage
   of a book against another): they are not errors, the text is kept, and each is written into the `conflicts` of every dossier
   that holds at least two of its passages, so that the outline sees the point as disputed.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import catalogue, config

ROLES = ("body", "meta", "caption", "box", "other_work", "callout", "drop")
OPS = ("replace", "mark", "drop", "join", "split", "move")
BOX_ROLES = ("box", "other_work")
DEFAULT_ROLE = {"caption": "caption", "meta": "meta", "credit": "drop", "note": "drop", "sic": "drop"}

# A paragraph ends: . ! ? … : ; optionally followed by closing quotes or brackets ("artists’" does not end one).
TERMINAL = re.compile(r"[.!?…:;][\"'’”)\]]*$")
LOWER_START = re.compile(r"^[a-zà-ÿ]")
COUNTRIES = ("USA", "UK", "France", "Italy", "Germany", "Spain", "Austria", "Netherlands", "Vatican City", "Switzerland", "Norway",
             "Russia", "Japan", "Belgium", "Denmark", "Sweden", "Czech Republic", "Hungary", "Canada", "Mexico", "Australia", "Ireland",
             "Israel", "Brazil", "Poland", "Portugal", "Scotland", "Finland", "Greece", "Turkey", "Egypt", "India", "China",
             "private collection", "Private Collection")
MEDIUM = (r"(?:oil|oils|tempera|fresco|enamel|acrylic|watercolou?r|ink|gouache|pastel|bronze|marble|charcoal|chalk|woodcut|woodblock|"
          r"lithograph|etching|engraving|mosaic|carved|limewood|silkscreen|screenprint|mixed media|collage|pencil|graphite|crayon|"
          r"photograph|gelatin|steel|stainless|plaster|wood|glass|wax|0il|paint|synthetic|polymer|lacquer|terracotta|stone|"
          r"tapestry|felt|aluminium|cast|household|egg|stucco|painted)")
DIMS = re.compile(r"\d[\d.,]*\s*(?:[x×хX]\s*[\dIilo]|cm\b|m\b|ft\b|in\.)")
YEAR_SEG = re.compile(r",\s*(?:c\.\s*)?(?:[\dIilo]{3,4}s?(?:\s*[–-]\s*[\dIilo]{1,4})?"
                      r"|\d{1,4}\s*(?:BC|AD)\s*[–-]\s*(?:AD\s*)?\d{1,4}|(?:AD|BC)\s*\d{1,4}|\d{1,4}\s*(?:BC|AD))\s*,")
# a caption of a picture: "[Detail from ]Title, Artist, [c. ]year, medium, size, place, ..., Country"
CAPTION_HEAD = re.compile(r"^(?:Detail from\s+)?\S.{0,200}?" + YEAR_SEG.pattern + r"\s*(?:(?:[^,]{0,40}\s)?" + MEDIUM + r"\b|"
                          + DIMS.pattern + ")", re.I)


class CorrectionError(ValueError):
    """A correction file is there but malformed; the message names the file and the entry."""


# ------------------------------------------------------------------ correction files
def text_dir() -> Path:
    return config.LIB_DIR / "overrides" / "text"


def corrections_path(book_id: str) -> Path:
    return text_dir() / f"{book_id}.json"


def conflicts_path() -> Path:
    return text_dir() / "conflicts.json"


def _check_fix(f, where: str) -> None:
    if not isinstance(f, dict):
        raise CorrectionError(f"{where}: an entry must be an object")
    op = f.get("op")
    if op not in OPS:
        raise CorrectionError(f"{where}: op must be one of {', '.join(OPS)}")
    if not isinstance(f.get("page"), int) or isinstance(f.get("page"), bool) or f["page"] < 1:
        raise CorrectionError(f"{where}: page must be a PDF page number (1-based)")
    if not isinstance(f.get("why"), str) or not f["why"].strip():
        raise CorrectionError(f"{where}: why (the reason, with what the print says) is required")
    need = {"replace": ("find", "replace"), "mark": ("para", "as"), "drop": ("para",), "join": ("para",),
            "split": ("para", "at", "as"), "move": ("para", "before")}[op]
    if "through" in f and (op != "join" or not isinstance(f["through"], str) or not f["through"]):
        raise CorrectionError(f"{where}: `through` (the start of the last paragraph to join) belongs to a join and is text")
    for k in need:
        if not isinstance(f.get(k), str) or (k != "replace" and not f[k]):
            raise CorrectionError(f"{where}: {op} needs a text `{k}`")
    if "para" in f and not isinstance(f["para"], str):
        raise CorrectionError(f"{where}: para must be text")
    for k in ("as", "then"):
        if k in f and f[k] not in ROLES:
            raise CorrectionError(f"{where}: {k} must be one of {', '.join(ROLES)}")


def load_corrections(book_id: str) -> dict[str, list[dict]]:
    """{work_id: [correction, ...]} of one book ({} when the book has no file). A file that is there but malformed raises
    catalogue.LibraryDataError (the build stops and names the file: a correction is never dropped without a word)."""
    f = corrections_path(book_id)
    if not f.is_file():
        return {}
    d = catalogue.read_json(f)
    try:
        if not isinstance(d, dict) or not isinstance(d.get("works", {}), dict):
            raise CorrectionError("the top level must be an object with `works`: {work_id: [corrections]}")
        out: dict[str, list[dict]] = {}
        for wid, fixes in d.get("works", {}).items():
            if not isinstance(wid, str) or not wid.startswith(book_id + "/") or not config.WORK_ID_RE.fullmatch(wid):
                raise CorrectionError(f"{wid!r} is not a work id of {book_id}")
            if not isinstance(fixes, list):
                raise CorrectionError(f"{wid}: the corrections must be a list")
            for i, fx in enumerate(fixes):
                _check_fix(fx, f"{wid} #{i + 1}")
            out[wid] = fixes
        return out
    except CorrectionError as e:
        raise catalogue.LibraryDataError(f"{f.name} (library/overrides/text) is malformed: {e}")


def load_conflicts() -> list[dict]:
    """The recorded disagreements of the books (library/overrides/text/conflicts.json), [] when there is no file."""
    f = conflicts_path()
    if not f.is_file():
        return []
    d = catalogue.read_json(f)
    items = d.get("conflicts") if isinstance(d, dict) else None
    if not isinstance(items, list):
        raise catalogue.LibraryDataError("conflicts.json (library/overrides/text) is malformed: `conflicts` must be a list")
    for i, c in enumerate(items):
        vals = c.get("values") if isinstance(c, dict) else None
        if not (isinstance(c, dict) and isinstance(c.get("topic"), str) and isinstance(vals, list) and len(vals) >= 2
                and isinstance(c.get("why"), str)
                and all(isinstance(v, dict) and isinstance(v.get("work_id"), str) and isinstance(v.get("value"), str)
                        and isinstance(v.get("page"), int) for v in vals)):
            raise catalogue.LibraryDataError(f"conflicts.json (library/overrides/text) is malformed: entry #{i + 1} needs topic, why "
                                             "and at least two values {work_id, page, value}")
    return items


def dossier_conflicts(work_ids: list[str]) -> list[dict]:
    """The recorded disagreements that concern this dossier: those with at least two passages in its works. Shaped like the identity
    conflicts ({field, values: [{work_id, value}]}) so that the brief lists them, with `field` = "text: <topic>"."""
    have = set(work_ids)
    out = []
    for c in load_conflicts():
        vals = [v for v in c["values"] if v["work_id"] in have]
        if len(vals) < 2:
            continue
        out.append({"field": "text: " + c["topic"], "topic": c["topic"], "kind": c.get("kind") or "text",
                    "values": [{"work_id": v["work_id"], "page": v["page"], "value": v["value"]} for v in vals],
                    "why": c["why"]})
    return out


# ------------------------------------------------------------------ helpers
def _words(t: str) -> int:
    return len(t.split())


def is_terminal(t: str) -> bool:
    return bool(TERMINAL.search(t.rstrip()))


def _country_end(t: str, start: int) -> int | None:
    """The end of the first ", <Country>" at or after `start` that ends the text or is followed by the start of a sentence."""
    best = None
    for c in COUNTRIES:
        for m in re.finditer(r",\s*" + re.escape(c) + r"(?=\s|$)", t[start:]):
            end = start + m.end()
            rest = t[end:].lstrip()
            if not rest or re.match(r"[A-Z‘“'\"(]", rest):
                if best is None or end < best:
                    best = end
                break
    return best


def caption_prefix(t: str) -> int | None:
    """The length of a picture caption at the start of `t` ("Title, Artist, 1433, oil on oak panel, 26 x 19 cm, ..., UK"), or
    None when `t` does not start with one. The caption ends at its country; a caption with no country it can find is not taken."""
    m = CAPTION_HEAD.match(t) if len(t) >= 30 else None
    if m is None:
        return None
    d = DIMS.search(t, m.start(), 500)          # a caption without a size (a mosaic in its church) ends at its country too
    return _country_end(t, d.end() if d else m.end())


def is_label(t: str) -> bool:
    """The label of the work printed under its title: medium, size and place, no sentence ("oil on canvas 92 x 73 cm ... UK")."""
    s = t.strip()
    if is_terminal(s) or _words(s) > 40 or not re.match(MEDIUM + r"\b", s, re.I):
        return False
    return bool(DIMS.search(s)) or any(s.endswith(c) for c in COUNTRIES)


def is_place_line(t: str) -> bool:
    """A short line that is only a place ("National Gallery, London, UK"): no sentence, ends with a country."""
    s = t.strip()
    return _words(s) <= 10 and not is_terminal(s) and any(s.endswith(c) for c in COUNTRIES)


def is_junk(t: str) -> bool:
    """A line in capitals that OCR read from inside a picture: an inscription ("JESVS NAZA", "VIMEN AITQ.,", "REX"), a poster or a
    speech balloon ("I PRESSED THE FIRE CONTROL..."). No lower-case letter at all."""
    s = t.strip()
    letters = [c for c in s if c.isalpha()]
    return bool(letters) and _words(s) <= 25 and not any(c.islower() for c in letters)


def is_box_title(t: str) -> bool:
    """A short title of an aside ("Stealing the Mona Lisa", "The bombing of Guernica", "Art Deco design"): 2 to 8 words, a capital
    first, no comma, no sentence end."""
    s = t.strip()
    ws = s.split()
    return (2 <= len(ws) <= 8 and not is_terminal(s) and "," not in s and s[0].isupper() and any(c.islower() for c in s))


SENTENCE_END = re.compile(r"[.!?…][\"'’”)\]]*$")


def broken_split(prev: str, nxt: str) -> bool:
    """`prev` was cut in the middle of a sentence and `nxt` goes on with it: `prev` does not end a sentence (a colon or a semicolon
    does not end one: the lines of a quotation printed line by line) and `nxt` starts in lower case."""
    return not SENTENCE_END.search(prev.rstrip()) and bool(LOWER_START.match(nxt.strip()))


def caption_title(cap: str) -> str:
    """"Detail from Water-Lilies – Setting Sun, Claude Monet, c. 1915–26, oil ..." -> "Water-Lilies – Setting Sun, Claude Monet,
    c. 1915–26": what the box is about, for its heading (title, artist and year; no size or place)."""
    m = YEAR_SEG.search(cap)
    head = cap[:m.end() - 1] if m else cap
    return re.sub(r"^Detail from\s+", "", head.strip(), flags=re.I).strip(" ,")


def same_work(cap: str, work: dict) -> bool:
    """Does the caption name this very work (a detail of it, or "Back of <title>"), not another picture? The caption's title must be
    the work's title, followed by the work's artist ("At the Moulin Rouge, The Dance, ..." is another picture than "At the Moulin
    Rouge"; "Cornelia, Mother of the Gracchi, Pierre Peyron" another than Kauffmann's)."""
    c = caption_title(cap)
    back = c.lower().startswith("back of ")
    head = catalogue.title_norm(c[8:] if back else c)
    title = catalogue.title_norm(work.get("title") or "")
    if not title or not (head + " ").startswith(title + " "):
        return False
    if back:
        return True
    rest = head[len(title):].split()
    return bool(rest) and rest[0] in catalogue.artist_tokens(work.get("artist") or "")


def _set(blk: dict, role: str, why: str, src: str = "rule") -> None:
    blk["role"], blk["why"], blk["src"] = role, why, src


def _to_box(blk: dict, role: str, title: str, why: str, src: str = "rule") -> None:
    _set(blk, role, why, src)
    blk["box_title"] = title
    if blk["kind"] in ("h2", "h3"):
        blk["kind"] = "p"


def _role(blk: dict) -> str:
    return blk.get("role") or "body"


# ------------------------------------------------------------------ layout rules
def sidebar_rules(recs: list[dict]) -> None:
    """`[sidebar-start] Title` ... `[sidebar-end]`: the blocks between are a side box with that title. A box cut by a page ends
    its page with `[sidebar-end]` and starts the next with an empty `[sidebar-start]`: that is the same box."""
    title = None          # the open box
    last = None           # the box that closed last, and whether it closed at the end of its page
    closed_at_end = False
    n = 0
    for rec in recs:
        bl = rec["blocks"]
        for i, blk in enumerate(bl):
            k = blk["kind"]
            if k == "sidebar-start":
                name = blk["text"].strip()
                if not name and last and closed_at_end and not any(x["kind"] in ("p", "quote") for x in bl[:i]):
                    title = last                                   # the same box, cut by the page
                else:
                    n += 1
                    title = name or f"aside {n}"
                _set(blk, "drop", "sidebar marker")
            elif k == "sidebar-end":
                last, title = title, None
                closed_at_end = not any(x["kind"] in ("p", "quote", "h2", "h3") for x in bl[i + 1:])
                _set(blk, "drop", "sidebar marker")
            elif title and k in ("p", "quote", "h2", "h3"):
                _to_box(blk, "box", title, "inside [sidebar-start] ... [sidebar-end]")


def hodge_rules(work: dict, recs: list[dict]) -> None:
    """The layout of a Hodge entry (Art in Detail): a title page (title, artist, year, the label of the work, the introduction and a
    comparison box), a plate, and details pages (one paragraph under each `##` heading, an italic call-out, a comparison box at the
    bottom of the last page). See the module text for what each part becomes."""
    title_seen = False
    for ri, rec in enumerate(recs):
        bl = rec["blocks"]
        if not bl:
            continue
        has_h1 = any(b["kind"] == "h1" for b in bl)
        details_page = any(b["kind"] == "h2" for b in bl)
        intro_page = has_h1 or (title_seen and not details_page)
        title_seen = title_seen or has_h1
        # 1. the label of the work, lines read from pictures, captions (also glued to the start of a paragraph)
        label_zone = has_h1               # right after the title and the meta lines of the title page
        i = 0
        while i < len(bl):
            b = bl[i]
            k, t = b["kind"], b["text"]
            i += 1
            if k in ("h1", "meta") or (k == "caption" and _role(b) == "caption" and not (intro_page and is_label(t))):
                if k == "caption":
                    label_zone = False
                continue
            if k not in ("p", "caption") or _role(b) not in ("body", "caption"):
                if k in ("h2", "h3", "quote"):
                    label_zone = False
                continue
            if intro_page and is_label(t):
                _set(b, "meta", "the label of the work under its title (medium, size, place), not a paragraph")
            elif label_zone and (is_place_line(t) or (not is_terminal(t) and _words(t) <= 6)):
                _set(b, "meta", "a line of the label of the work under its title, not a paragraph")
            elif is_junk(t):
                _set(b, "drop", "a line in capitals read from inside a picture")
            else:
                label_zone = False
                n = caption_prefix(t)
                if n is not None:
                    cap, rest = t[:n].strip(), t[n:].strip()
                    if rest:                      # a caption glued to the start of the box text: two blocks
                        bl.insert(i, {**b, "text": rest, "orig": b.get("orig", t)})
                        b["orig"], b["text"] = b.get("orig", t), cap
                    _set(b, "caption", "the caption of a picture" + (", glued to the start of the box text" if rest else ""))
        # 2. a caption (or a run of caption lines) and the paragraph after it are a side box
        for i, b in enumerate(bl):
            if _role(b) != "caption":
                continue
            nxt = next((x for x in bl[i + 1:] if _role(x) != "drop"), None)
            if nxt is None or nxt["kind"] != "p" or _role(nxt) != "body":
                continue
            j = i
            while j > 0 and _role(bl[j - 1]) == "caption":
                j -= 1
            cap = " ".join(x["text"] for x in bl[j:i + 1])
            other = not same_work(cap, work)
            _to_box(nxt, "other_work" if other else "box", caption_title(cap),
                    "the text of a side box under the caption of " + ("another picture" if other else "a detail of this work"))
        # 3. a short titled aside, or a place named under the photograph of a building, and the paragraph after it
        for i, b in enumerate(bl):
            if b["kind"] != "p" or _role(b) != "body" or not (is_box_title(b["text"]) or is_place_line(b["text"])):
                continue
            nxt = bl[i + 1] if i + 1 < len(bl) else None
            if nxt is None or nxt["kind"] != "p" or _role(nxt) != "body" or _words(nxt["text"]) < 15:
                continue
            _set(b, "drop", "the title of a side box (it is the heading of the box)")
            _to_box(nxt, "box", b["text"].strip(), "the text of a titled side box")
        # 4. call-outs: on a details page (not the title page), a paragraph that no heading owns
        if details_page and not has_h1:
            owned, first_main = False, True
            prev_continues = _prev_body_continues(recs, ri)
            for b in bl:
                k = b["kind"]
                if k in ("h2", "h3"):
                    owned, first_main = True, False
                    continue
                if k != "p" or _role(b) != "body":
                    continue
                if owned or (first_main and prev_continues) or LOWER_START.match(b["text"]) or _words(b["text"]) < 12:
                    owned, first_main = False, False
                    continue
                first_main = False
                _set(b, "callout", "an italic call-out of a details page, not part of the detail it sits beside")


def _prev_body_continues(recs: list[dict], ri: int) -> bool:
    """Did the last page with text before page record `ri` end with [continues] (plates in between do not count)?"""
    for rec in reversed(recs[:ri]):
        if rec.get("break"):
            return False
        if rec["continues"] or any(b["kind"] == "p" for b in rec["blocks"]):
            return bool(rec["continues"])
    return False


BOOK_RULES = {"hodge_aid": hodge_rules}


# ------------------------------------------------------------------ corrections
def _find_para(rec: dict, para: str) -> list[dict]:
    return [b for b in rec["blocks"] if b["kind"] not in ("sidebar-start", "sidebar-end")
            and (b["text"].startswith(para) or b.get("orig", "").startswith(para))]


def apply_corrections(recs: list[dict], fixes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Apply the corrections of one work to its page records, in the order of the file. -> (applied, failed); a failed one says why
    and changes nothing."""
    by_page = {r["page"]: r for r in recs}
    applied, failed = [], []
    for fx in fixes:
        rec = by_page.get(fx["page"])
        info = {k: fx[k] for k in ("op", "page", "para", "find", "at", "as", "through", "before", "why") if k in fx}
        if rec is None or rec.get("break"):
            failed.append({**info, "error": f"page {fx['page']} is not a text page of this entry"})
            continue
        op = fx["op"]
        if op == "replace":
            cands = _find_para(rec, fx["para"]) if fx.get("para") else rec["blocks"]
            hits = [b for b in cands if fx["find"] in b["text"]]
            count = sum(b["text"].count(fx["find"]) for b in hits)
            if count != 1:
                failed.append({**info, "error": f"`find` occurs {count} times on the page (it must occur once)"})
                continue
            b = hits[0]
            b.setdefault("orig", b["text"])
            b["text"] = b["text"].replace(fx["find"], fx["replace"])
            b.setdefault("fixed", []).append(fx["why"])
            applied.append(info)
            continue
        hits = _find_para(rec, fx["para"])
        if len(hits) != 1:
            failed.append({**info, "error": f"`para` starts {len(hits)} paragraphs of the page (it must start exactly one)"})
            continue
        b = hits[0]
        if op in ("mark", "drop"):
            role = "drop" if op == "drop" else fx["as"]
            if role in BOX_ROLES:
                _to_box(b, role, fx.get("title") or b.get("box_title") or "aside", fx["why"], "fix")
            else:
                _set(b, role, fx["why"], "fix")
                if role in ("body", "callout") and b["kind"] == "caption":
                    b["kind"] = "p"
        elif op == "join":
            bl = rec["blocks"]
            i = bl.index(b)
            if fx.get("through"):
                ends = [j for j in range(i + 1, len(bl)) if bl[j]["text"].startswith(fx["through"])]
                if len(ends) != 1:
                    failed.append({**info, "error": f"`through` starts {len(ends)} paragraphs after `para` on the page (it must start one)"})
                    continue
                for x in bl[i:ends[0]]:
                    x["join_next"] = fx["why"]
            else:
                b["join_next"] = fx["why"]
        elif op == "move":
            bl = rec["blocks"]
            dest = [x for x in bl if x is not b and (x["text"].startswith(fx["before"]) or x.get("orig", "").startswith(fx["before"]))]
            if len(dest) != 1:
                failed.append({**info, "error": f"`before` starts {len(dest)} blocks of the page (it must start exactly one)"})
                continue
            bl.remove(b)
            bl.insert(bl.index(dest[0]), b)
        elif op == "split":
            pos = b["text"].find(fx["at"])
            if pos <= 0:
                failed.append({**info, "error": "`at` is not inside the paragraph (after its start)"})
                continue
            idx = rec["blocks"].index(b)
            first, second = b["text"][:pos].strip(), b["text"][pos:].strip()
            nb = {**b, "text": second, "orig": b.get("orig", b["text"])}
            nb.pop("join_next", None)
            b["orig"], b["text"] = b.get("orig", b["text"]), first
            _set(b, fx["as"], fx["why"], "fix")
            then = fx.get("then")
            if then in BOX_ROLES:
                _to_box(nb, then, fx.get("title") or (caption_title(first) if fx["as"] == "caption" else "aside"), fx["why"], "fix")
            elif then:
                _set(nb, then, fx["why"], "fix")
            rec["blocks"].insert(idx + 1, nb)
        applied.append(info)
    return applied, failed


def merge_joins(recs: list[dict]) -> None:
    """A paragraph marked `join_next` (a join correction) takes in the next paragraph of its page now, whatever that one was made
    (the first one's role wins: a box text broken into lines stays one box paragraph). The last paragraph of a page keeps the mark:
    the assembly joins it to the next paragraph of its flow on the next page."""
    for rec in recs:
        bl = rec["blocks"]
        i = 0
        while i < len(bl):
            b = bl[i]
            if b.get("join_next") and b["kind"] == "p":
                j = next((j for j in range(i + 1, len(bl)) if bl[j]["kind"] == "p" and _role(bl[j]) != "drop"), None)
                if j is not None:
                    nb = bl.pop(j)
                    b["orig"] = b.get("orig", b["text"])
                    b["text"] = b["text"].rstrip() + " " + nb["text"].lstrip()
                    b["join_next"] = nb.get("join_next")
                    continue
            i += 1


# ------------------------------------------------------------------ the whole pass
def prepare(work: dict, recs: list[dict], restored: bool = False) -> dict:
    """Give every block of the entry's page records a role (layout rules, then the correction file) and mark the paragraphs that
    must be joined. -> {"applied": [...], "failed": [...], "roles": {role: count}}. A restored text (restored.py) gets the sidebar
    rule only: its pages are another text, the corrections are written for the clean pages."""
    book_id = work["id"].split("/")[0]
    for rec in recs:
        for b in rec["blocks"]:
            b.setdefault("role", DEFAULT_ROLE.get(b["kind"], "body"))
    sidebar_rules(recs)
    applied: list[dict] = []
    failed: list[dict] = []
    if not restored:
        rule = BOOK_RULES.get(book_id)
        if rule:
            rule(work, recs)
        fixes = load_corrections(book_id).get(work["id"], [])
        if fixes:
            applied, failed = apply_corrections(recs, fixes)
        merge_joins(recs)
    elif load_corrections(book_id).get(work["id"]):
        failed = [{"op": "all", "error": "not applied: this work's text is the restored text, the corrections are for the clean pages"}]
    roles: dict[str, int] = {}
    for rec in recs:
        for b in rec["blocks"]:
            if b["kind"] in ("p", "quote", "caption"):
                roles[b["role"]] = roles.get(b["role"], 0) + 1
    return {"applied": applied, "failed": failed, "roles": roles}


def check_book(book_id: str) -> list[dict]:
    """Every correction of a book against the current clean text: [{work_id, ...failed}] (empty when all match). Reads the catalogue
    for the pages of each work; a work id that the catalogue does not have is a failure too."""
    from . import clean
    out = []
    works = {w["id"]: w for w in catalogue.load_works(book_id)}
    for wid, fixes in load_corrections(book_id).items():
        w = works.get(wid)
        if w is None:
            out.append({"work_id": wid, "op": "all", "error": "no such work in the catalogue"})
            continue
        e = clean.entry(w)
        out += [{"work_id": wid, **f} for f in e["fixes"]["failed"]]
    return out
