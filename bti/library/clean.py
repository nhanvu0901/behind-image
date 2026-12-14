"""Parser of the clean-text page format (docs/design/2026-11-16-clean-text-format.md) and assembly of one
catalogue entry into body text plus an outline (headings, captions, meta, details).

A page uses its clean file when it exists, otherwise the PDF text layer (`text_source`: clean / mixed / layer).
The layout rules and the correction files of textfix.py decide what each block is (main text, label, caption, side box, call-out,
dropped) before the entry is put together; side boxes come after the main text, each under a heading that says what it is."""
from __future__ import annotations

import re

from . import config, extract, restored as restored_text, textfix

TAG = re.compile(r"^\[([A-Za-z][\w-]*)\]\s?(.*)$")
NON_BODY_TYPES = {"front", "contents", "notes", "credits", "index", "back", "blank"}
DETAIL_BOOKS = {"hodge_aid"}  # `##` headings of Hodge are the named details of the painting


def parse_page(text: str) -> dict:
    """-> {type, blocks:[{kind,text}], continues}. kinds: h1 h2 h3 meta caption credit note quote sidebar-start sidebar-end p
    (any other tag stays a `p` with its tag, as written)."""
    lines = text.replace("\r", "").split("\n")
    ptype, blocks, continues = "body", [], False
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        m = TAG.match(s)
        if m:
            tag, rest = m.group(1).lower(), m.group(2).strip()
            if tag == "page-type":
                ptype = rest.lower() or "body"
            elif tag == "continues":
                continues = True
            elif tag in ("meta", "caption", "credit", "note", "quote", "sidebar-start", "sidebar-end"):
                blocks.append({"kind": tag, "text": rest})
            else:
                blocks.append({"kind": "p", "text": s})
            continue
        h = re.match(r"^(#{1,3})\s+(.*)$", s)
        if h:
            blocks.append({"kind": f"h{len(h.group(1))}", "text": h.group(2).strip()})
        else:
            blocks.append({"kind": "p", "text": s})
    return {"type": ptype, "blocks": blocks, "continues": continues}


def layer_page(text: str) -> dict:
    t = extract.repair(text).strip()
    return {"type": "body", "blocks": [{"kind": "p", "text": t}] if t else [], "continues": False}


def entry(work: dict, restored: bool = False) -> dict:
    """Assemble the pages of one entry. Returns {body, words, text_source, outline, pages:[{page,source,type}], fixes}.

    The body is the main text in page order (headings, paragraphs, quotations), the call-outs of a details page at the end of the
    introduction, then each side box under a heading `## Side box: <title>` or `## Side box on another work: <caption>`. A paragraph
    that ends a page with [continues] is joined to the first paragraph of the same flow on the next page with text (plates in
    between do not stop it); a paragraph cut in two (textfix.broken_split) or named by a `join` correction is joined to the next.
    `fixes` = {"applied", "failed", "roles"} from textfix.prepare: what the layout rules and the correction file did.

    restored=True builds the text of a work at trust level `restored` (see restored.py) from the RESTORED pages and nothing else:
    every [[? ... ?]] passage becomes the mark […]; plate pages are left out; no caption is kept (the review found the captions still
    machine text, so outline["captions"] is empty); headings and the [meta] line stay; the words are the words that remain."""
    book_id = work["id"].split("/")[0]
    include_notes = config.BOOK_BY_ID.get(book_id, {}).get("include_source_notes", False)
    a, b = work["pdf_pages"]
    recs, pages, srcs = [], [], []
    for p in range(a, b + 1):
        if restored:
            text, src = restored_text.mark_unclear(restored_text.page_text(book_id, p)), "restored"
        else:
            text, src = extract.page_text(book_id, p)
        pg = parse_page(text) if src in ("clean", "restored") else layer_page(text)
        srcs.append(src)
        pages.append({"page": p, "source": src, "type": pg["type"]})
        brk = pg["type"] in NON_BODY_TYPES or (restored and pg["type"] == "plate")
        recs.append({"page": p, "break": brk, "continues": pg["continues"] and not brk,
                     "blocks": [] if brk else [
                         {**blk, "page": p, "kind": "p" if include_notes and blk["kind"] == "note" else blk["kind"]}
                         for blk in pg["blocks"]
                     ]})
    fixes = textfix.prepare(work, recs, restored=restored)

    headings, captions, meta = [], [], []
    main: list[dict] = []                  # headings and paragraphs of the main text
    callouts: list[dict] = []
    boxes: dict[str, dict] = {}            # box title -> {kind, page, blocks}
    pending = None                         # the flow whose last paragraph goes on on the next page with text

    def add(flow: list[dict], blk: dict, cont: bool) -> None:
        prev = flow[-1] if flow and flow[-1]["kind"] in ("p", "quote") else None
        if prev is None and cont and blk["kind"] == "p":
            # the page starts with a heading (a headline printed above the text): the paragraph cut at the end of the last page goes
            # on after it only when it stopped in the middle of a sentence; it stays where it was, before the heading
            j = next((j for j in range(len(flow) - 1, -1, -1) if flow[j]["kind"] in ("p", "quote")), None)
            if j is not None and flow[j]["kind"] == "p" and not textfix.is_terminal(flow[j]["text"]):
                flow[j] = {**flow[j], "text": flow[j]["text"] + " " + blk["text"], "join_next": blk.get("join_next")}
                return
        if prev is None or blk["kind"] not in ("p", "quote") or (blk["kind"] == "quote" and prev["kind"] == "p"):
            flow.append(blk)
        elif blk["kind"] == "p" and prev["kind"] == "p" and (cont or prev.get("join_next") or textfix.broken_split(prev["text"], blk["text"])):
            flow[-1] = {**prev, "text": prev["text"] + " " + blk["text"], "join_next": blk.get("join_next")}
        elif prev["kind"] == "quote" and blk["kind"] == "quote" and cont:
            flow[-1] = {**prev, "text": prev["text"] + " " + blk["text"]}      # a quotation that goes on on the next page
        elif prev["kind"] == "quote" and blk["kind"] == "p" and textfix.broken_split(prev["text"], blk["text"]):
            # a first line tagged [quote] that the next paragraph goes on with mid-sentence: one paragraph, not a quotation
            flow[-1] = {**prev, "kind": "p", "text": prev["text"] + " " + blk["text"], "join_next": blk.get("join_next")}
        else:
            flow.append(blk)

    for rec in recs:
        if rec["break"]:
            pending = None
            continue
        p = rec["page"]
        seen: set[str] = set()             # the flows that already had a paragraph on this page
        last_flow = None
        for blk in rec["blocks"]:
            k, role, t = blk["kind"], blk.get("role") or "body", blk["text"]
            if role == "drop" or k in ("credit", "note", "sic", "sidebar-start", "sidebar-end"):
                continue
            if role == "meta":
                meta.append(t)
                continue
            if role == "caption":
                if not restored:
                    captions.append({"page": p, "text": t})
                continue
            if role in textfix.BOX_ROLES:
                bx = boxes.setdefault(blk.get("box_title") or "aside", {"kind": role, "page": p, "blocks": []})
                flow_id, flow = "box:" + (blk.get("box_title") or "aside"), bx["blocks"]
            elif role == "callout":
                callouts.append(blk)
                last_flow = None
                continue
            else:
                flow_id, flow = "main", main
            if k in ("h1", "h2", "h3"):
                headings.append({"level": int(k[1]), "text": t, "page": p})
                flow.append(blk)
                last_flow = None
                continue
            add(flow, blk, cont=pending == flow_id and flow_id not in seen)
            seen.add(flow_id)
            last_flow = flow_id
        if rec["continues"]:
            pending = last_flow
        elif seen:
            pending = None

    first_h2 = next((i for i, x in enumerate(main) if x["kind"] in ("h2", "h3")), len(main))
    main[first_h2:first_h2] = callouts
    body_blocks = list(main)
    for title, bx in boxes.items():
        label = ("Side box on another work: " if bx["kind"] == "other_work" else "Side box: ") + title
        body_blocks.append({"kind": "h2", "text": label, "box": True})
        body_blocks += bx["blocks"]
    lines = []
    for blk in body_blocks:
        k = blk["kind"]
        lines.append({"h1": "# ", "h2": "## ", "h3": "### ", "quote": "> "}.get(k, "") + blk["text"])
    body = "\n\n".join(lines)
    count = restored_text.count_words if restored else (lambda t: len(t.split()))
    words = sum(count(blk["text"]) for blk in body_blocks if blk["kind"] in ("p", "quote"))
    kinds = set(srcs)
    source = next(iter(kinds)) if len(kinds) == 1 else "mixed"          # clean, layer or restored; any mix is "mixed"
    if source == "layer" and work.get("headings"):  # digital layer text has no markup: use font-size headings
        headings = [{"level": 2, "text": h, "page": None} for h in work["headings"]]
    outline = {"headings": headings, "captions": captions, "meta": meta}
    if boxes:
        outline["boxes"] = [{"title": t, "kind": bx["kind"], "page": bx["page"],
                             "words": sum(len(x["text"].split()) for x in bx["blocks"] if x["kind"] in ("p", "quote"))}
                            for t, bx in boxes.items()]
    if callouts:
        outline["callouts"] = [{"page": c["page"], "words": len(c["text"].split())} for c in callouts]
    if book_id in DETAIL_BOOKS:
        outline["details"] = [h["text"] for h in headings if h["level"] == 2]
    return {"body": body, "words": words, "text_source": source, "outline": outline, "pages": pages,
            "ocr": book_id in ("hodge_aid", "hagen_wgps"), "fixes": fixes}
