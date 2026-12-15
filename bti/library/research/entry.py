"""A research run in the library (brief 2, section D): the research index, the dossier source, accept and reject.

    library/research/index.json   {key: {"run", "title", "artist", "year", "museum", "kind", "picture", "words", "pages", "accepted_at",
                                         "accepted_by", "artwork_key"}}: the ONE accepted run of each painting (a later accepted run replaces
                                  the pointer; the earlier run's folder stays)

A research source is not a book: in a dossier it is a source with `book_id: "web_research"`, no `pdf_pages`, `text_source: "research"` and
trust `research`. A painting found only on the web is an artwork with no works (`works: []`, `research: <run id>`), merged into the artworks
when they are loaded (`catalogue.load_artworks`), so a rebuild of the catalogue never loses it.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from bti.library import catalogue, config

from . import checks as C
from . import store
from .store import ResearchError

BOOK_ID = "web_research"
TEXT_SOURCE = "research"
TRUST = "research"
TRUST_NOTE = ("Nghiên cứu web đã kiểm tra: từng đoạn dẫn trang nguồn và đã soát lại với bức tranh. Ngày tháng, con số và lời trích "
              "chỉ lấy từ trang được dẫn.")
TRUST_NOTE_EN = ("checked web research: every paragraph names the web pages it comes from (or EYE: what the picture shows), and a second "
                 "model checked it against the picture and those pages and cut what failed. A date, a figure or a quotation must come "
                 "from a cited page.")
_CITE_TAIL = re.compile(r"\s*\[(?:\s*(?:P\d{2}§\d+|EYE)\s*,?)+\]\s*$")


# ---------------------------------------------------------------------------------------------------------------- keys
def make_key(title: str, painter: str | None) -> str:
    """The key the catalogue would give: the artist's key word and five words of the title (`regroup`'s rule)."""
    return f"{catalogue.artist_key_word(painter)}-{catalogue.slug(title, 5)}"[:80].strip("-")


def find_in_library(title: str, painter: str | None, arts=None) -> str | None:
    """The key of an artwork of the books with this title and painter (same normalised title, same artist key word), else None."""
    arts = arts if arts is not None else catalogue.load_artworks()
    want_t, want_a = catalogue.title_norm(title), catalogue.artist_key_word(painter)
    key = make_key(title, painter)
    hit = arts.resolve(key) if hasattr(arts, "resolve") else (key if key in arts else None)
    if hit and (arts[hit].get("works") or []):
        return hit
    for k, a in arts.items():
        if not a.get("works"):
            continue
        if catalogue.title_norm(a.get("title")) == want_t and catalogue.artist_key_word(a.get("artist")) == want_a:
            return k
    return None


# ---------------------------------------------------------------------------------------------------------------- the index merged
def merged(data: dict, index: dict | None = None) -> dict:
    """`data` (artworks.json) with the research index: an accepted run of an artwork of the books adds `research` to it; a painting known
    only from the web becomes an artwork with no works. (The keys of the index that a rebuild renamed are followed through `aliases`.)"""
    index = index if index is not None else store.index()
    if not index:
        return data
    out = dict(data)
    aliases = catalogue.load_aliases()
    for key, e in index.items():
        if not isinstance(e, dict) or not isinstance(e.get("run"), str):
            continue
        target = e.get("artwork_key") or key
        target = target if target in out else aliases.get(target, target)
        if target in out and isinstance(out[target], dict):
            out[target] = {**out[target], "research": e["run"]}
        elif target == key:
            out[key] = {"title": e.get("title"), "artist": e.get("artist"), "year": e.get("year"), "works": [], "research": e["run"],
                        "research_only": True}
    return out


def entry_of(key: str) -> dict | None:
    e = store.index().get(key)
    return e if isinstance(e, dict) else None


def is_research_only(art: dict | None) -> bool:
    return bool(art) and not (art.get("works") or []) and bool(art.get("research"))


# ---------------------------------------------------------------------------------------------------------------- the dossier source
def body_of(final: str) -> str:
    """The source text a dossier keeps (the books' format): `## ` headings, one paragraph per line. The paragraph's sources stay at its end."""
    sections, _ = C.split_sections(final)
    lines = []
    for n, heading, paras in sections:
        lines.append(f"## {n}. {heading.title() if heading.isupper() else heading}")
        for p in paras:
            lines.append(" ".join(p.split()))
    return "\n".join(lines)


def source_for(rid: str, out_dir: Path) -> dict | None:
    """Write the text of accepted run `rid` into `out_dir/sources/web_research.txt` -> the dossier's source record (None when the run or its
    text is gone)."""
    try:
        run = store.load(rid)
    except ResearchError:
        return None
    final = store.run_dir(rid) / "final.md"
    if not final.is_file():
        return None
    body = body_of(final.read_text(encoding="utf-8"))
    ident = run.get("identity") or {}
    title = ident.get("title") or ""
    (out_dir / "sources").mkdir(parents=True, exist_ok=True)
    (out_dir / "sources" / f"{BOOK_ID}.txt").write_text(f"# {title}\n" + body + "\n", encoding="utf-8")
    pages = [{"id": p["id"], "url": p["url"], "title": p.get("title"), "publisher": p.get("publisher"), "read_at": p.get("read_at")}
             for p in store.pages(rid)]
    words = sum(len(_CITE_TAIL.sub("", line).split()) for line in body.splitlines() if not line.startswith("## "))
    return {"work_id": f"{BOOK_ID}/{run['run']}", "book_id": BOOK_ID, "n": 0, "pdf_pages": None, "words": words,
            "text_source": TEXT_SOURCE, "ocr": False, "title": title, "artist": ident.get("painter"), "year": ident.get("year"),
            "file": f"sources/{BOOK_ID}.txt", "trust": TRUST, "trust_note": TRUST_NOTE, "outline": {}, "pages_clean": 0, "pages_total": 0,
            "text_fixes": {"applied": 0, "failed": [], "roles": {}}, "research_run": rid, "researched_at": (run.get("accepted") or {}).get("at"),
            "web_pages": pages, "picture": {k: v for k, v in (run.get("picture") or {}).items() if k in ("note", "width", "height", "url")},
            "museum": ident.get("museum")}


# ---------------------------------------------------------------------------------------------------------------- accept / reject
def can_accept(run: dict, actor: str | None) -> tuple[bool, str]:
    """Whoever started the run accepts it: a run started on the web page (actor `human`) only by the owner; a run started from a terminal
    or by an agent (`agent:<model>`, `cli:<name>`: the API, `bti research`) by an agent or a terminal too. A run that waited on the owner for nudity or gore is accepted only by a person."""
    if (actor or "human") == "human":
        return True, ""
    if any(a.get("kind") == "nudity" for a in run.get("answers") or []):
        return False, "the owner answered a question on this run (nudity or gore): only the owner accepts it"
    started = run.get("actor") or "human"
    if started == "human":
        return False, "this run was started on the web page: only the owner accepts it"
    return True, ""


def accept(rid: str, *, actor: str, rebuild: bool = True) -> dict:
    """Accept a `ready` run: the index points to it, its kind and picture go with it, and the dossier of the painting is built again."""
    from bti.library import dossiers
    with store.lock():
        run = store.load(rid)
        if run["status"] != "ready":
            raise ResearchError("research_not_ready", f"Only a run that is ready can be accepted; this one is {run['status']}.", 409,
                                status_now=run["status"])
        ok, why = can_accept(run, actor)
        if not ok:
            raise ResearchError("gate_needs_human", why, 403, gate="research_accept")
        ident = run.get("identity") or {}
        prev = entry_of(run["key"])
        entry = {"run": rid, "title": ident.get("title"), "artist": ident.get("painter"), "year": ident.get("year"),
                 "museum": ident.get("museum"), "kind": run.get("kind"), "picture": (run.get("picture") or {}).get("note"),
                 "words": run.get("words"), "pages": len(run.get("sources") or []), "accepted_at": store.now_iso(), "accepted_by": actor,
                 "artwork_key": run.get("artwork_key")}
        run["status"] = "accepted"
        run["accepted"] = {"at": entry["accepted_at"], "by": actor, **({"replaces": prev["run"]} if prev and prev.get("run") != rid else {})}
        run.setdefault("history", []).append({"at": entry["accepted_at"], "what": "accepted", "by": actor})
        store.save(run)
        store.set_index(run["key"], entry)
        if prev and prev.get("run") not in (None, rid):
            def old(r):
                if r.get("status") == "accepted":
                    r["status"] = "replaced"
                    r.setdefault("history", []).append({"at": store.now_iso(), "what": "replaced", "by_run": rid})
                return r
            try:
                store.update(prev["run"], old)
            except ResearchError:
                pass
    key = run.get("artwork_key") or run["key"]
    built = None
    if rebuild:
        arts = catalogue.load_artworks()
        k = arts.resolve(key)
        if k:
            built = dossiers.build_one(k, arts[k])
    return {"run": run, "entry": entry, "artwork_key": key, "dossier_words": (built or {}).get("totals", {}).get("words")}


def reject(rid: str, *, actor: str, why: str | None = None) -> dict:
    with store.lock():
        run = store.load(rid)
        if run["status"] not in ("ready", "not_enough_material", "failed", "needs_owner"):
            raise ResearchError("research_not_ready", f"A run that is {run['status']} cannot be rejected.", 409, status_now=run["status"])
        run["status"] = "rejected"
        run["rejected"] = {"at": store.now_iso(), "by": actor, "why": (why or "")[:500]}
        run.setdefault("history", []).append({"at": run["rejected"]["at"], "what": "rejected", "by": actor})
        store.save(run)
        return run


def set_main_picture(pdir: Path, rid: str, *, actor: str = "human", set_main=None, upload=None) -> dict:
    """The main picture of a new project made from a researched painting (D.6): the Commons file through `picks.main_set`'s own code, else
    the run's downloaded web picture as an upload with its address. Never raises: -> {"ok", "how", "asset_key" | "why"}."""
    try:
        run = store.load(rid)
        pic = run.get("picture") or {}
        note = pic.get("note") or {}
        if note.get("commons"):
            from bti.picks.main_auto import set_main as default_set_main
            out = (set_main or default_set_main)(pdir, note["commons"], actor)
            return {"ok": True, "how": "commons", "file": note["commons"], "asset_key": out.get("asset_key")}
        f = store.run_dir(rid) / str(pic.get("file") or "")
        if pic.get("file") and f.is_file():
            from bti.picks.service import upload as default_upload
            ident = run.get("identity") or {}
            meta = {"source_url": pic.get("page") or pic.get("url"), "title": ident.get("title"), "artist": ident.get("painter"),
                    "year": ident.get("year"), "original_name": f.name}
            out = (upload or default_upload)(Path(pdir), f, meta, as_main=True)
            return {"ok": True, "how": "web", "url": pic.get("url"), "asset_key": out.get("asset_key")}
        return {"ok": False, "why": "the run has no picture file"}
    except Exception as e:      # noqa: BLE001 - the project is made; the main picture can be set by hand
        return {"ok": False, "why": f"{type(e).__name__}: {str(e)[:200]}"}


def thin_text(art: dict, dossier: dict | None, min_words: int | None = None) -> bool:
    """The thin-text rule of PAINTINGS.md (tools/paintings_table.py), for the library API: one book and under `min_words` words."""
    min_words = min_words if min_words is not None else THIN_WORDS
    books = {w.split("/")[0] for w in art.get("works") or []}
    words = int(((dossier or {}).get("totals") or {}).get("words") or 0)
    return len(books) <= 1 and words < min_words and not art.get("research")


THIN_WORDS = 1500


def remove_folder(rid: str) -> None:
    """Only for tests and a rejected run the owner asks to drop: the run's folder."""
    shutil.rmtree(store.run_dir(rid), ignore_errors=True)


__all__ = ["BOOK_ID", "TRUST", "TRUST_NOTE", "TRUST_NOTE_EN", "make_key", "find_in_library", "merged", "entry_of", "is_research_only",
           "source_for", "can_accept", "accept", "reject", "thin_text"]
