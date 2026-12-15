"""Dossiers: one per artwork, merged across the books that cover it. No LLM.

library/dossiers/<artwork_key>/dossier.json + sources/<book_id>_<nnn>.txt (body text only).
Re-runnable at any time: picks up new clean-text pages."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import catalogue, clean, config, extract, textfix

PRIORITY = ["payne_gae", "hodge_aid", "brookehitching_mad", "hagen_wgps", "grovier_nws", "dasal_artcurious"]
YEAR_TOLERANCE = 5


def dossiers_dir() -> Path:
    return config.LIB_DIR / "dossiers"


def dossier_path(key: str) -> Path:
    return dossiers_dir() / key / "dossier.json"


def _prio(w: dict) -> int:
    b = w["id"].split("/")[0]
    return PRIORITY.index(b) if b in PRIORITY else 99


def _identity(works: list[dict]) -> dict:
    ws = sorted(works, key=_prio)
    pick = lambda f: next((w[f] for w in ws if w.get(f)), None)
    ident = {"title": pick("title"), "artist": pick("artist"), "year": pick("year")}
    variants, conflicts = {}, []
    for f in ("title", "artist", "year"):
        vals: dict[str, list[str]] = {}
        for w in ws:
            if w.get(f):
                vals.setdefault(str(w[f]), []).append(w["id"])
        variants[f] = [{"value": v, "works": ids} for v, ids in vals.items()]
    # title conflict: different normalised titles
    tn: dict[str, list] = {}
    for w in ws:
        tn.setdefault(catalogue.title_norm(w["title"]), []).append(w)
    if len(tn) > 1:
        conflicts.append({"field": "title", "values": [{"work_id": w["id"], "value": w["title"]} for w in ws]})
    with_artist = [w for w in ws if w.get("artist")]
    if len(with_artist) > 1 and any(not catalogue.artists_match(with_artist[0]["artist"], w["artist"])
                                    for w in with_artist[1:]):
        conflicts.append({"field": "artist", "values": [{"work_id": w["id"], "value": w["artist"]} for w in with_artist]})
    yrs = [w for w in ws if w.get("year_num") is not None and w.get("year") and not w.get("year_from_group")]
    if len(yrs) > 1 and max(w["year_num"] for w in yrs) - min(w["year_num"] for w in yrs) > YEAR_TOLERANCE:
        conflicts.append({"field": "year", "values": [{"work_id": w["id"], "value": w["year"]} for w in yrs]})
    return {"identity": ident, "variants": variants, "conflicts": conflicts}


def build_one(key: str, art: dict, out_dir: Path | None = None, log=None) -> dict:
    """Write the dossier of `art` (`{"works": [ids]}`) into `out_dir` (default library/dossiers/<key>).
    Each source records what the text corrections did (`text_fixes`: applied, failed, roles; see textfix.py); a correction that
    failed is also written to `log` when one is given. The recorded disagreements of the books (library/overrides/text/conflicts.json)
    that concern two or more of the works are added to `conflicts`."""
    d = out_dir or (dossiers_dir() / key)
    works = []
    for wid in art["works"]:
        bid, n = wid.split("/")
        w = catalogue.load_work(bid, int(n))
        if w:
            works.append(w)
    works.sort(key=_prio)
    src_dir = d / "sources"
    if src_dir.exists():
        shutil.rmtree(src_dir)
    src_dir.mkdir(parents=True, exist_ok=True)
    sources, images = [], []
    for w in works:
        bid = w["id"].split("/")[0]
        tr = catalogue.work_trust(w)          # normal, restored or low: decided per WORK (the book is only its starting point)
        e = clean.entry(w, restored=tr["trust"] == "restored")     # a restored work gets its restored text and nothing else
        base = f"{bid}_{w['n']:03d}"
        (src_dir / f"{base}.txt").write_text(e["body"] + "\n", encoding="utf-8")
        s = {"work_id": w["id"], "book_id": bid, "n": w["n"], "pdf_pages": w["pdf_pages"], "words": e["words"],
             "text_source": e["text_source"], "ocr": e["ocr"], "title": w["title"], "artist": w.get("artist"),
             "year": w.get("year"), "file": f"sources/{base}.txt", **tr, "outline": e["outline"],
             "pages_clean": sum(1 for p in e["pages"] if p["source"] in ("clean", "restored")), "pages_total": len(e["pages"]),
             "text_fixes": {"applied": len(e["fixes"]["applied"]), "failed": e["fixes"]["failed"], "roles": e["fixes"]["roles"]}}
        if w.get("headline"):
            s["headline"] = w["headline"]
        for f in e["fixes"]["failed"]:
            if log:
                log(f"[text-fix] {w['id']} page {f.get('page')}: {f.get('op')} {f.get('para') or f.get('find') or ''!r} not applied: {f['error']}")
        sources.append(s)
        for im in extract.images(bid, *w["pdf_pages"]):
            images.append({"work_id": w["id"], **im})
    ident = _identity(works)
    ident["conflicts"] += textfix.dossier_conflicts([w["id"] for w in works])
    research = _research_source(art, d)                 # brief 2: the accepted web research of the painting, after the books
    if research:
        sources.append(research)
        for f in ("title", "artist", "year"):
            if not ident["identity"].get(f) and research.get(f):
                ident["identity"][f] = research[f]
    srcs = {s["text_source"] for s in sources}
    doc = {"artwork_key": key, "kind": "theme" if key.startswith("theme-") else "artwork", **ident, "sources": sources,
           "totals": {"books": len({s["book_id"] for s in sources}), "sources": len(sources),
                      "words": sum(s["words"] for s in sources),
                      "words_normal": sum(s["words"] for s in sources if s["trust"] == "normal"),
                      "words_restored": sum(s["words"] for s in sources if s["trust"] == "restored"),
                      "words_low": sum(s["words"] for s in sources if s["trust"] == "low"),
                      "words_research": sum(s["words"] for s in sources if s["trust"] == "research"),
                      "pages_clean": sum(s["pages_clean"] for s in sources),
                      "pages_total": sum(s["pages_total"] for s in sources)},
           "only_low_trust": bool(sources) and all(s["trust"] == "low" for s in sources),     # every source is `low`
           # none is `normal` or checked web research (restored and/or low)
           "no_normal_source": bool(sources) and not any(s["trust"] in ("normal", "research") for s in sources),
           "images": images,
           "details": next((s["outline"]["details"] for s in sources if s["outline"].get("details")), []),
           "rights": min((w.get("rights") or {"status": "unknown"} for w in works),
                         key=lambda r: ["copyright_likely", "unknown", "pd_likely"].index(r["status"]),
                         default={"status": "unknown", "basis": ""}),
           "text_source": next(iter(srcs)) if len(srcs) == 1 else "mixed"}      # clean, layer or restored; any mix is "mixed"
    catalogue.write_json(d / "dossier.json", doc)
    return doc


def _research_source(art: dict, d: Path) -> dict | None:
    rid = art.get("research")
    if not isinstance(rid, str) or not rid:
        return None
    from .research import entry
    return entry.source_for(rid, d)


def build_all(keys: list[str] | None = None, log=print) -> dict:
    arts = catalogue.load_artworks()
    todo = keys if keys is not None else list(arts)
    done = {}
    for k in todo:
        if k in arts:
            done[k] = build_one(k, arts[k], log=log)
    if keys is None:  # drop dossiers of artworks that no longer exist (after a merge or split)
        root = dossiers_dir()
        if root.is_dir():
            for d in root.iterdir():
                if d.is_dir() and d.name not in arts:
                    shutil.rmtree(d)
    else:
        for k in keys:
            if k not in arts and (dossiers_dir() / k).is_dir():
                shutil.rmtree(dossiers_dir() / k)
    return done


def keys_of_book(book_id: str) -> list[str]:
    """The artworks that have at least one work of this book: the dossiers a change of that book can touch."""
    return [k for k, a in catalogue.load_artworks().items() if any(w.split("/")[0] == book_id for w in a["works"])]


def build_book(book_id: str, log=print) -> dict:
    """Rebuild only the dossiers that contain a work of `book_id` (the others are not read). Returns {artwork_key: dossier}."""
    if book_id not in config.BOOK_BY_ID:
        raise KeyError(f"unknown book {book_id!r}")
    return build_all(keys_of_book(book_id), log)


def live_trust(src: dict) -> dict:
    """{trust, trust_note} of a source of a dossier as the library says now (an edit of overrides/books.json shows at once), but
    never `restored` unless the dossier's own text for this source was built from the restored pages: a dossier that was not
    rebuilt after a review keeps the text it has, and a label must not promise more than the text is."""
    if src.get("book_id") == "web_research":           # brief 2: not a book; its level is its own
        return {"trust": "research", "trust_note": src.get("trust_note") or ""}
    now = catalogue.work_trust({"id": src["work_id"], "pdf_pages": src["pdf_pages"]})
    if now["trust"] == "restored" and src.get("trust") != "restored":
        kept = src.get("trust")
        return {"trust": kept if kept in catalogue.TRUST_LEVELS else "low", "trust_note": src.get("trust_note") or ""}
    return now


def load(key: str) -> dict | None:
    """The dossier of an artwork; None when there is none (or the key cannot be a folder name). A file that is there but
    damaged raises catalogue.LibraryDataError (a ValueError that names the file); a dossier that is not an object too."""
    if not isinstance(key, str) or not key or "\x00" in key or "/" in key or len(key.encode("utf-8", "ignore")) > 200:
        return None
    f = dossier_path(key)
    try:
        if not f.is_file():              # an old key (alias): the dossier lives under the current key
            cur = catalogue.resolve_key(key)
            if cur and cur != key:
                f = dossier_path(cur)
        if not f.is_file():
            return None
    except OSError:
        return None
    d = catalogue.read_json(f)
    if not isinstance(d, dict):
        raise catalogue.LibraryDataError("dossier.json of %s is corrupt: the top level must be an object" % key[:60])
    return d


def summary(done: dict) -> dict:
    multi = [d for d in done.values() if d["totals"]["sources"] >= 2]
    srcs = [s["text_source"] for d in done.values() for s in d["sources"]]
    pc = sum(d["totals"]["pages_clean"] for d in done.values())
    pt = sum(d["totals"]["pages_total"] for d in done.values())
    top = sorted(done.values(), key=lambda d: -d["totals"]["words"])[:5]
    return {"artworks": len(done), "with_2plus_sources": len(multi),
            "largest": [(d["artwork_key"], d["totals"]["words"], d["totals"]["sources"]) for d in top],
            "conflicts": sum(len(d["conflicts"]) for d in done.values()),
            "text_conflicts": sum(1 for d in done.values() for c in d["conflicts"] if str(c.get("field", "")).startswith("text")),
            "text_fixes_applied": sum((s.get("text_fixes") or {}).get("applied", 0) for d in done.values() for s in d["sources"]),
            "text_fixes_failed": sum(len((s.get("text_fixes") or {}).get("failed") or []) for d in done.values() for s in d["sources"]),
            "artworks_with_conflicts": sum(1 for d in done.values() if d["conflicts"]),
            "sources_by_text": {k: srcs.count(k) for k in ("clean", "mixed", "layer", "restored")},
            "sources_by_trust": {k: sum(1 for d in done.values() for s in d["sources"] if s["trust"] == k) for k in catalogue.TRUST_LEVELS},
            "pages_clean": pc, "pages_total": pt}


# ------------------------------------------------------------------ manual merge / split
def _refresh(before: dict) -> dict:
    """After a regroup: rebuild dossiers of artworks that are new or changed, drop vanished ones."""
    after = catalogue.load_artworks()
    old = {k: tuple(a["works"]) for k, a in before.items()}
    changed = [k for k, a in after.items() if old.get(k) != tuple(a["works"])]
    for k in before:
        if k not in after and (dossiers_dir() / k).is_dir():
            shutil.rmtree(dossiers_dir() / k)
    build_all(changed)
    return after


def merge_artworks(key_a: str, key_b: str) -> str:
    """Force the entries of two artworks into one (written to library/overrides/artworks.json). Returns the key."""
    arts = catalogue.load_artworks()
    if key_a not in arts or key_b not in arts:
        raise KeyError("artwork not found")
    if key_a == key_b:
        raise ValueError("cannot merge an artwork with itself")
    if not arts[key_a]["works"] or not arts[key_b]["works"]:
        raise ValueError("a painting known only from web research has no book entry to merge")
    ids = arts[key_a]["works"] + arts[key_b]["works"]
    ovr = catalogue.load_artwork_overrides()
    ovr["split"] = [x for x in ovr["split"] if x not in ids]
    keep, fused = [], set(ids)
    for g in ovr["merge"]:
        if fused & set(g):
            fused |= set(g)
        else:
            keep.append(g)
    ovr["merge"] = keep + [sorted(fused)]
    catalogue.save_artwork_overrides(ovr)
    catalogue.regroup()
    after = _refresh(arts)
    return next(k for k, a in after.items() if ids[0] in a["works"])


def split_work(work_id: str) -> str:
    """Take one entry out of its artwork: it becomes its own artwork and is never auto-merged again."""
    arts = catalogue.load_artworks()
    key = next((k for k, a in arts.items() if work_id in a["works"]), None)
    if key is None:
        raise KeyError("work not found")
    if len(arts[key]["works"]) < 2:
        raise ValueError("the artwork has only one source")
    ovr = catalogue.load_artwork_overrides()
    ovr["merge"] = [g for g in ([x for x in g if x != work_id] for g in ovr["merge"]) if len(g) >= 2]
    if work_id not in ovr["split"]:
        ovr["split"].append(work_id)
    catalogue.save_artwork_overrides(ovr)
    catalogue.regroup()
    after = _refresh(arts)
    return next(k for k, a in after.items() if work_id in a["works"])
