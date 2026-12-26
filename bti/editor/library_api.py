"""HTTP API of the book library (front door of the pipeline). Mounted from app.py.

Local, private research tool: reads books/ and library/, writes only projects/<slug>/ and library/cache/.
No endpoint exports or publishes book pages beyond rendering them for the local page."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse

from bti.library.research import entry as research_entry
from bti.library import catalogue, config as libcfg, dossiers, extract
from bti.library import projects as libprojects
from bti.output import fsutil as output_fsutil
from bti.output.paths import INDEX_JSON

from .common import ApiError, read_json, safe_join, segment_ok, storyboard_approval, string_list, valid_pid

STAGE_RANK = {s: i for i, s in enumerate(libprojects.STAGES)}

CENTURY_MAX = 21


def _book(book_id: str) -> dict:
    if not libcfg.BOOK_ID_RE.fullmatch(book_id) or book_id not in libcfg.BOOK_BY_ID:
        raise ApiError(404, "book not found", code="book_not_found")
    f = libcfg.book_dir(book_id) / "book.json"
    if not f.is_file():
        raise ApiError(404, "book not catalogued; run python -m bti.library build", code="book_not_catalogued")
    return catalogue.read_json(f)


def _work(book_id: str, n: int) -> dict:
    _book(book_id)
    w = catalogue.load_work(book_id, n)
    if w is None:
        raise ApiError(404, "work not found", code="work_not_found")
    return w


def century(w: dict) -> int | None:
    y = w.get("year_num")
    if y is None:
        return None
    return (y - 1) // 100 + 1 if y > 0 else 0


def make_router(projects_root: Path) -> APIRouter:
    r = APIRouter(prefix="/api/library")

    def project_index() -> dict[str, list[dict]]:
        """work_id -> projects that use it."""
        idx: dict[str, list[dict]] = {}
        if not projects_root.is_dir():
            return idx
        for d in sorted(projects_root.iterdir()):
            f = d / "project.json"
            if not (valid_pid(d.name) and f.is_file()):
                continue
            try:                    # a damaged project is left out of the index; it never breaks the list for the others
                p = read_json(f)
                if not isinstance(p, dict):
                    continue
                srcs = [s for s in (p.get("sources") if isinstance(p.get("sources"), list) else []) if isinstance(s, dict)]
                entry = {"id": d.name, "stage": libprojects.infer_stage(d), "has_storyboard": (d / "storyboard.json").is_file()}
            except Exception:       # noqa: BLE001
                continue
            for s in srcs:
                wid = s.get("work_id")
                if isinstance(wid, str):
                    idx.setdefault(wid, []).append(dict(entry))
        return idx

    def others(w: dict, arts: dict) -> list[dict]:
        a = arts.get(w.get("artwork_key") or "") or {}
        out = []
        for wid in a.get("works", []):
            if wid == w["id"]:
                continue
            bid, n = wid.split("/")
            ow = catalogue.load_work(bid, int(n))
            out.append({"work_id": wid, "book_id": bid, "n": int(n), "title": ow["title"] if ow else None,
                        "pdf_pages": ow["pdf_pages"] if ow else None})
        return out

    def row(w: dict, arts: dict, pidx: dict) -> dict:
        bid = w["id"].split("/")[0]
        return {**{k: w.get(k) for k in ("id", "n", "title", "artist", "year", "year_raw", "headline", "pdf_pages", "words",
                                         "n_images", "artwork_key", "rights")},
                "book_id": bid, "century": century(w), "also_in": others(w, arts),
                "projects": pidx.get(w["id"], []),
                "thumb_url": f"/api/library/works/{bid}/{w['n']}/page/{w['pdf_pages'][0]}.jpg?w=240"}

    def _safe_artworks() -> catalogue.ArtworksDict:
        try:
            return catalogue.load_artworks()
        except (catalogue.LibraryDataError, OSError, ValueError):
            return catalogue.ArtworksDict({})

    def _projects_by_artwork(arts: catalogue.ArtworksDict) -> dict[str, list[dict]]:
        wid_to_art: dict[str, str] = {}
        for art_key, art in arts.items():
            for wid in (art.get("works") if isinstance(art, dict) else None) or []:
                if isinstance(wid, str):
                    wid_to_art.setdefault(wid, art_key)

        idx: dict[str, dict[str, dict]] = {}
        if not projects_root.is_dir():
            return {}
        for d in sorted(projects_root.iterdir()):
            f = d / "project.json"
            if not (valid_pid(d.name) and f.is_file()):
                continue
            try:
                p = read_json(f)
                if not isinstance(p, dict):
                    continue
                stage = libprojects.infer_stage(d)
                mtime = max(d.stat().st_mtime, f.stat().st_mtime)
            except Exception:       # noqa: BLE001
                continue
            keys: set[str] = set()
            for field in ("artwork_key", "artwork"):
                val = p.get(field)
                if isinstance(val, str) and val:
                    keys.add(arts.resolve(val) or val)
            srcs = p.get("sources") if isinstance(p.get("sources"), list) else []
            for s in srcs:
                if isinstance(s, dict) and isinstance(s.get("work_id"), str):
                    ak = wid_to_art.get(s["work_id"])
                    if ak:
                        keys.add(arts.resolve(ak) or ak)
            for ak in keys:
                idx.setdefault(ak, {})[d.name] = {
                    "id": d.name,
                    "stage": stage,
                    "_rank": STAGE_RANK.get(stage, -1),
                    "_mtime": mtime,
                }
        out: dict[str, list[dict]] = {}
        for ak, by_pid in idx.items():
            rows = sorted(by_pid.values(), key=lambda x: (-x["_rank"], -x["_mtime"], x["id"]))
            out[ak] = [{"id": x["id"], "stage": x["stage"]} for x in rows]
        return out

    def _output_by_key(request: Request, arts: catalogue.ArtworksDict) -> dict[str, dict]:
        output_root = getattr(request.app.state, "output_root", None)
        if not output_root:
            return {}
        idx_path = Path(output_root) / INDEX_JSON
        if not idx_path.is_file():
            return {}
        doc = output_fsutil.read_json(idx_path)
        folders = doc.get("folders") if isinstance(doc, dict) else None
        if not isinstance(folders, list):
            return {}
        out: dict[str, dict] = {}
        for r_ in folders:
            if not isinstance(r_, dict) or not isinstance(r_.get("key"), str):
                continue
            raw_k = r_["key"]
            out[raw_k] = r_
            resolved = arts.resolve(raw_k)
            if resolved and resolved not in out:
                out[resolved] = r_
        return out

    def _project_main_image(projects: list[dict]) -> tuple[str | None, str | None]:
        """Return (thumb_url, full_thumb_url) from the latest linked project with a valid picks.json main_asset file."""
        for proj in projects:
            pid = proj.get("id")
            if not (isinstance(pid, str) and valid_pid(pid)):
                continue
            proj_dir = projects_root / pid
            picks_path = proj_dir / "picks.json"
            if not picks_path.is_file():
                continue
            try:
                picks = read_json(picks_path)
            except Exception:       # noqa: BLE001
                continue
            if not isinstance(picks, dict):
                continue
            ma = picks.get("main_asset")
            assets = picks.get("assets")
            if not (isinstance(ma, str) and ma and isinstance(assets, dict)):
                continue
            asset = assets.get(ma)
            rel = asset.get("file") if isinstance(asset, dict) else None
            if not (isinstance(rel, str) and rel):
                continue
            try:
                target = safe_join(proj_dir, rel)
            except ApiError:
                continue
            if not target.is_file():
                continue
            url_rel = quote(rel, safe="/")
            base = f"/api/projects/{pid}/files/{url_rel}"
            return f"{base}?w=900", base
        return None, None

    @r.get("/queue")
    def queue(request: Request):
        queue_path = libcfg.LIB_DIR / "painting_queue.json"
        if not queue_path.is_file():
            return {"configured": False, "items": [], "counts": {}}
        doc = catalogue.read_json(queue_path)
        if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
            raise catalogue.LibraryDataError("painting_queue.json is corrupt: expected an object with an items array")

        arts = _safe_artworks()
        proj_by_art = _projects_by_artwork(arts)
        out_by_key = _output_by_key(request, arts)

        enriched: list[dict] = []
        counts = {
            "total": 0,
            "done": 0,
            "in_progress": 0,
            "unstarted": 0,
            "excluded": 0,
            "active_or_done": 0,
            "priority": 0,
            "rest": 0,
            "new_books": 0,
        }
        for raw_item in doc["items"]:
            if not isinstance(raw_item, dict):
                continue
            item = dict(raw_item)
            raw_key = item.get("key") if isinstance(item.get("key"), str) and item.get("key") else None
            resolved_key = arts.resolve(raw_key) if raw_key else None
            match_key = resolved_key or raw_key

            projects = list(proj_by_art.get(match_key, [])) if match_key else []
            out_row = (out_by_key.get(resolved_key) if resolved_key else None) or (out_by_key.get(raw_key) if raw_key else None)
            output = (
                {
                    "status": out_row.get("status"),
                    "step": out_row.get("step"),
                    "last_run": out_row.get("last_run"),
                    "length_seconds": out_row.get("length_seconds"),
                    "video": bool(out_row.get("video")),
                }
                if out_row
                else None
            )

            if (output and output.get("status") == "done") or any(p["stage"] == "rendered" for p in projects):
                eff = "done"
            elif projects or (output and output.get("status") == "in_progress"):
                eff = "in_progress"
            elif item.get("group") == "excluded":
                eff = "excluded"
            else:
                eff = "unstarted"

            art_entry = arts.get(match_key) if match_key else None
            in_library = art_entry is not None
            rid = art_entry.get("research") if isinstance(art_entry, dict) and isinstance(art_entry.get("research"), str) else None
            # Never fall back to a scanned book page (/api/library/works/.../page/...).
            # Resolve strictly from a project's main painting file or a web-research painting picture.
            thumb_url, full_thumb_url = _project_main_image(projects)
            if not thumb_url and rid:
                thumb_url = f"/api/library/research/{rid}/picture?w=480"
                full_thumb_url = f"/api/library/research/{rid}/picture?w=960"

            item["raw_status"] = raw_item.get("status")
            item["effective_status"] = eff
            item["projects"] = projects
            item["latest_project"] = projects[0] if projects else None
            item["output"] = output
            item["in_library"] = in_library
            item["thumb_url"] = thumb_url
            item["full_thumb_url"] = full_thumb_url
            item["commons_file"] = str(raw_item.get("file") or "")
            item["image_url"] = str(raw_item.get("image_url") or "")
            enriched.append(item)

            counts["total"] += 1
            counts[eff] += 1
            group = item.get("group")
            qnum = item.get("queue")
            q_int = qnum if isinstance(qnum, int) and not isinstance(qnum, bool) else None
            if eff in ("done", "in_progress") or group in ("done", "active"):
                counts["active_or_done"] += 1
            if group == "queue" and q_int is not None and 1 <= q_int <= 25:
                counts["priority"] += 1
            if (group == "queue" and q_int is not None and q_int > 25) or group == "other":
                counts["rest"] += 1
            if group == "new_books" or bool(item.get("new_book")):
                counts["new_books"] += 1

        return {
            "configured": True,
            "generated_at": doc.get("generated_at"),
            "counts": counts,
            "items": enriched,
        }

    @r.get("/books")
    def books():
        pidx = project_index()
        out = []
        for b in catalogue.load_books():
            ws = catalogue.load_works(b["id"])
            out.append({**b, "n_with_project": sum(1 for w in ws if pidx.get(w["id"])),
                        "cover_url": f"/api/library/books/{b['id']}/cover.jpg?w=300"})
        return out

    @r.get("/books/{book_id}/cover.jpg")
    def cover(book_id: str, w: int = Query(300)):
        _book(book_id)
        return _jpeg(book_id, 1, w)

    @r.get("/books/{book_id}/works")
    def works(book_id: str, q: str = "", century_: int | None = Query(None, alias="century"),
              rights: str = "", multi: bool = False):
        _book(book_id)
        arts, pidx = catalogue.load_artworks(), project_index()
        ql = catalogue.norm(q)
        out = []
        for w in catalogue.load_works(book_id):
            rw = row(w, arts, pidx)
            if ql:
                hay = catalogue.norm(" ".join(str(x or "") for x in (w["title"], w.get("artist"), w.get("year"),
                                                                       w.get("headline"))))
                if ql not in hay:
                    continue
            if century_ is not None and rw["century"] != century_:
                continue
            if rights and (w.get("rights") or {}).get("status") != rights:
                continue
            if multi and not rw["also_in"]:
                continue
            out.append(rw)
        return out

    @r.get("/works/{book_id}/{n}")
    def work_detail(book_id: str, n: int):
        w = _work(book_id, n)
        arts, pidx = catalogue.load_artworks(), project_index()
        t = extract.work_text(w)
        a, b = w["pdf_pages"]
        imgs = [{**im, "url": f"/api/library/works/{book_id}/{n}/image/{im['xref']}.jpg?w=700"}
                for im in extract.images(book_id, a, b)]
        return {**row(w, arts, pidx), "headings": w.get("headings", []), "text": t["text"], "ocr": t["ocr"],
                "text_source": t["text_source"],
                "pages": [{"page": p, "url": f"/api/library/works/{book_id}/{n}/page/{p}.jpg?w=900"}
                          for p in range(a, b + 1)],
                "images": imgs, "rights_note": catalogue.RIGHTS_NOTE}

    @r.get("/works/{book_id}/{n}/page/{pdf_page}.jpg")
    def work_page(book_id: str, n: int, pdf_page: int, w: int = Query(800)):
        wk = _work(book_id, n)
        a, b = wk["pdf_pages"]
        if not a <= pdf_page <= b:
            raise ApiError(404, "page is not part of this entry", code="page_not_in_work")
        return _jpeg(book_id, pdf_page, w)

    @r.get("/works/{book_id}/{n}/image/{xref}.jpg")
    def work_image(book_id: str, n: int, xref: int, w: int = Query(700)):
        wk = _work(book_id, n)
        a, b = wk["pdf_pages"]
        if xref not in {im["xref"] for im in extract.images(book_id, a, b)}:
            raise ApiError(404, "image is not part of this entry", code="image_not_in_work")
        if not 64 <= w <= 2400:
            raise ApiError(422, "w must be between 64 and 2400", code="invalid_field", field="w")
        try:
            return FileResponse(extract.render_image(book_id, xref, w), media_type="image/jpeg",
                                headers={"Cache-Control": "private, max-age=86400"})
        except Exception:
            raise ApiError(415, "cannot extract this image", code="image_extract_failed")

    def art_row(key: str, a: dict, arts_pidx: dict) -> dict:
        bad = None
        try:
            d = dossiers.load(key) or {}
        except ValueError as e:     # this artwork's dossier is damaged: its row falls back to the catalogue, the list still works
            d, bad = {}, str(e)[:200]
        ids = a["works"]
        books_ = []
        levels = []                         # the trust level of each work of the artwork (normal, restored, low), as the library says now
        srcs = {x.get("work_id"): x for x in d.get("sources") or [] if isinstance(x, dict) and x.get("pdf_pages")}
        yn = None
        status = "unknown"
        projs = []
        for wid in ids:
            bid, n = wid.split("/")
            books_.append(bid)
            w = catalogue.load_work(bid, int(n))
            levels.append(dossiers.live_trust(srcs[wid])["trust"] if wid in srcs
                          else catalogue.work_trust(w)["trust"] if w else catalogue.book_trust(bid)["trust"])
            if w and yn is None and w.get("year_num") is not None:
                yn = w["year_num"]
            for p in arts_pidx.get(wid, []):
                if p["id"] not in [x["id"] for x in projs]:
                    projs.append(p)
        rt = d.get("rights") or {"status": "unknown", "basis": ""}
        rid = a.get("research") if isinstance(a.get("research"), str) else None
        if rid:                              # brief 2: the accepted web research counts as one source, of its own level
            levels.append("research")
        return {"artwork_key": key, "title": d.get("identity", {}).get("title") or a["title"],
                "artist": d.get("identity", {}).get("artist") or a.get("artist"),
                "year": d.get("identity", {}).get("year") or a.get("year"), "year_raw": a.get("year_raw"), "kind": d.get("kind", "artwork"),
                "century": None if yn is None else ((yn - 1) // 100 + 1 if yn > 0 else 0),
                "books": books_, "n_sources": len(ids) + (1 if rid else 0), "words": (d.get("totals") or {}).get("words", 0),
                "words_normal": (d.get("totals") or {}).get("words_normal", 0),
                "words_restored": (d.get("totals") or {}).get("words_restored", 0),
                "words_low": (d.get("totals") or {}).get("words_low", 0),
                "words_research": (d.get("totals") or {}).get("words_research", 0),
                "research": rid, "research_only": not ids and bool(rid),
                "thin_text": research_entry.thin_text(a, d),
                "only_low_trust": bool(d.get("only_low_trust")),                      # every source is `low`
                "no_normal_source": bool(levels) and not {"normal", "research"} & set(levels),   # none is `normal` or research
                "low_trust_books": [b for b, lv in zip(books_, levels) if lv == "low"],
                "restored_books": [b for b, lv in zip(books_, levels) if lv == "restored"],
                "text_source": d.get("text_source"), "n_conflicts": len(d.get("conflicts") or []),
                "rights": rt, "projects": projs,
                "thumb_url": _thumb_for(ids[0]) if ids else (f"/api/library/research/{rid}/picture?w=240" if rid else None),
                **({"data_error": bad} if bad else {})}

    def _thumb_for(wid: str) -> str:
        bid, n = wid.split("/")
        w = catalogue.load_work(bid, int(n))
        pg = w["pdf_pages"][0] if w else 1
        return f"/api/library/works/{bid}/{n}/page/{pg}.jpg?w=240"

    @r.get("/artworks")
    def artworks_list(q: str = "", century_: int | None = Query(None, alias="century"), has_project: bool | None = None,
                      min_sources: int = 1, kind: str = "artwork", rights: str = "", sort: str = "sources"):
        arts, pidx = catalogue.load_artworks(), project_index()
        ql = catalogue.norm(q)
        out = []
        for k, a in arts.items():
            row_ = art_row(k, a, pidx)
            if kind and row_["kind"] != kind:
                continue
            if ql and ql not in catalogue.norm(f"{row_['title']} {row_['artist'] or ''} {row_['year'] or ''} {k}"):
                continue
            if century_ is not None and row_["century"] != century_:
                continue
            if has_project is not None and bool(row_["projects"]) != has_project:
                continue
            if row_["n_sources"] < min_sources:
                continue
            if rights and row_["rights"]["status"] != rights:
                continue
            out.append(row_)
        keyf = {"sources": lambda x: (-x["n_sources"], -x["words"], x["title"] or ""),
                "words": lambda x: (-x["words"], x["title"] or ""),
                "title": lambda x: (catalogue.norm(x["title"]),),
                "year": lambda x: (x["century"] is None, x["century"] or 0, catalogue.norm(x["title"]))}.get(sort)
        if keyf is None:
            raise ApiError(422, "sort must be sources, words, title or year", code="invalid_field", field="sort")
        out.sort(key=keyf)
        return out

    @r.get("/artworks/{artwork_key}")
    def artwork(artwork_key: str):
        arts = catalogue.load_artworks()
        cur = arts.resolve(artwork_key) if segment_ok(artwork_key) else None   # an old key (alias) opens the current artwork
        a = arts.get(cur) if cur else None
        if a is None:
            raise ApiError(404, "artwork not found", code="artwork_not_found")
        artwork_key, pidx = cur, project_index()
        ws = []
        for wid in a["works"]:
            bid, n = wid.split("/")
            w = catalogue.load_work(bid, int(n))
            if w:
                ws.append(row(w, arts, pidx))
        d = dossiers.load(artwork_key)
        if d is not None:
            for s in d["sources"]:
                s.update(dossiers.live_trust(s))  # live, so a change in overrides/books.json shows at once (never `restored` for a text that is not)
                s["text_url"] = f"/api/library/artworks/{artwork_key}/source/{Path(s['file']).stem}"
                if not s.get("pdf_pages"):       # the web research (brief 2): its pages are web pages, listed in `web_pages`
                    s["pages"] = []
                    continue
                s["pages"] = [{"page": p, "url": f"/api/library/works/{s['book_id']}/{s['n']}/page/{p}.jpg?w=900"}
                              for p in range(s["pdf_pages"][0], s["pdf_pages"][1] + 1)]
            for im in d["images"]:
                bid, n = im["work_id"].split("/")
                im["url"] = f"/api/library/works/{bid}/{int(n)}/image/{im['xref']}.jpg?w=700"
        return {"artwork_key": artwork_key, **a, "works_detail": ws, "dossier": d,
                "projects": art_row(artwork_key, a, pidx)["projects"], "rights_note": catalogue.RIGHTS_NOTE}

    @r.get("/artworks/{artwork_key}/source/{name}")
    def artwork_source(artwork_key: str, name: str):
        if not (segment_ok(artwork_key) and segment_ok(name)):
            raise ApiError(404, "dossier not found", code="dossier_not_found")
        artwork_key = catalogue.resolve_key(artwork_key) or artwork_key
        d = dossiers.load(artwork_key)
        if d is None:
            raise ApiError(404, "dossier not found", code="dossier_not_found")
        s = next((x for x in d["sources"] if Path(x["file"]).stem == name), None)
        if s is None:
            raise ApiError(404, "source not found", code="source_not_found")
        f = dossiers.dossier_path(artwork_key).parent / s["file"]
        try:
            if not f.is_file():
                raise ApiError(404, "source text missing", code="source_text_missing")
            return {"work_id": s["work_id"], "text": f.read_text(encoding="utf-8")}
        except UnicodeDecodeError:
            raise ApiError(409, f"{f.name} is not UTF-8 text", data_error="library", code="library_file_unreadable")
        except PermissionError:
            raise ApiError(409, f"{f.name} cannot be read (permission denied)", data_error="library", code="library_file_unreadable")
        except OSError:
            raise ApiError(404, "source text missing", code="source_text_missing")

    @r.post("/artworks/merge")
    def merge(body: dict = Body(...)):
        a, b = body.get("key"), body.get("with")
        if not isinstance(a, str) or not isinstance(b, str):
            raise ApiError(422, "key and with (artwork keys) are required", code="invalid_field", field="key" if not isinstance(a, str) else "with")
        try:
            return {"artwork_key": dossiers.merge_artworks(a, b)}
        except KeyError:
            raise ApiError(404, "artwork not found", code="artwork_not_found")
        except ValueError as e:
            raise ApiError(422, str(e), code="merge_refused")

    @r.post("/artworks/split")
    def split(body: dict = Body(...)):
        wid = body.get("work_id")
        if not isinstance(wid, str) or not libcfg.WORK_ID_RE.fullmatch(wid):
            raise ApiError(422, "work_id is required", code="invalid_field", field="work_id")
        try:
            return {"artwork_key": dossiers.split_work(wid)}
        except KeyError:
            raise ApiError(404, "work not found", code="work_not_found")
        except ValueError as e:
            raise ApiError(422, str(e), code="split_refused")

    @r.post("/projects")
    def create(request: Request, body: dict = Body(...)):
        wids = string_list(body.get("work_ids"), "work_ids", max_items=50, max_len=100)
        slug = body.get("slug") or None
        key = body.get("artwork_key")
        excl = string_list(body.get("exclude"), "exclude", max_items=50, max_len=100)
        if slug is not None and not isinstance(slug, str):
            raise ApiError(422, "slug must be a string", code="invalid_field", field="slug")
        if key is not None and not isinstance(key, str):
            raise ApiError(422, "artwork_key must be a string", code="invalid_field", field="artwork_key")
        try:
            proj = libprojects.create_project(wids, slug, projects_root, artwork_key=key, exclude=excl)
        except libprojects.ProjectError as e:
            raise ApiError(e.status, str(e), code="project_create_refused")
        except FileNotFoundError as e:
            raise ApiError(404, str(e), code="project_source_missing")
        # brief 2: a project of a researched painting with no book takes the research's picture as its main picture
        art = catalogue.load_artworks().get(proj.get("artwork_key")) if isinstance(proj, dict) else None
        if art and research_entry.is_research_only(art) and not wids:
            proj = {**proj, "main_picture": research_entry.set_main_picture(Path(projects_root) / proj["id"], art["research"],
                                                                            actor=body.get("actor") if isinstance(body.get("actor"), str) else "human")}
        # worker endcard: the painting's ending card is made by itself once its painting and sources are set (owner decision 2026-12-03), in the
        # background, when the painting has none for these sources and the card's agent can run; it never delays or fails the creation
        jobs = getattr(request.app.state, "script_jobs", None)
        if jobs is not None and isinstance(proj, dict) and proj.get("id"):
            from bti.script import endcard_job
            endcard_job.start_auto(jobs, projects_root, proj["id"])
        return proj

    return r


def _jpeg(book_id: str, pdf_page: int, w: int):
    if not 64 <= w <= 2400:
        raise ApiError(422, "w must be between 64 and 2400", code="invalid_field", field="w")
    try:
        f = extract.render_page(book_id, pdf_page, w)
    except IndexError:
        raise ApiError(404, "page not found", code="page_not_found")
    except FileNotFoundError:
        raise ApiError(404, "book PDF is missing", code="book_pdf_missing")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


def stage_of(d: Path, states: dict | None = None) -> str:
    from bti.script.stage import bump_stage   # adds `outlined` / `script` from the approved script files
    return bump_stage(libprojects.infer_stage(d, states), d)
