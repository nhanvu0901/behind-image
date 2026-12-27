"""The six passes of a research run (brief 2, section C), each reading and writing the run's folder and run.json.

    look      find the picture (or take the one given), check it shows the WHOLE work, our model looks at it: picture.md, crops; nudity or gore warns or stops
    gate      two searches with full pages, the four yes/no questions (a model session reads the pages); 3-4 yes go on, 2 one more search then
              decide, 0-1 stop `not_enough_material`
    pages     the planned searches and Extract calls (addresses only from pages already read)
    overview  one deep Research call: only its addresses and disputes are used; new addresses are fetched with the extracts left
    write     our model, GIVEN THE PICTURE, writes the text from the pages; every paragraph ends with its sources or EYE
    check     a NEW session of another model checks the text against the picture and the pages; what fails is cut and listed

Every pass is a function `run_<pass>(run, env, ctx)` that returns None when the run goes on, or the stop it reached (the run is then
saved as `needs_owner`, `not_enough_material` or `failed`). Seams for the tests are on `Env`.
"""
from __future__ import annotations

import shutil
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from bti.picks import wholework
from bti.picks.auto import session as S

from . import checks as C
from . import pages as P
from . import sessions, store
from .budget import BudgetStop, Ledger
from .client import Web, WebStop
from .store import ResearchError

PASSES = ("look", "gate", "pages", "overview", "write", "check")
LABELS = {"look": "Xem tranh", "gate": "Cổng: có đủ tư liệu không", "pages": "Đọc thêm trang", "overview": "Tổng quan (một lần Research)",
          "write": "Viết bài nghiên cứu", "check": "Kiểm tra trong phiên mới"}
SHAPE_TOLERANCE = 1.1                 # pass 1: the picture's shape against the museum's size (the brief's 10 %)
MAX_PAGES = 99


class Stop(Exception):
    """The run stops here: `status` (needs_owner | not_enough_material | failed), a code, a sentence; `question` for needs_owner."""

    def __init__(self, status: str, code: str, detail: str, question: dict | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.question = status, code, detail, question


@dataclass
class Env:
    cfg: dict
    sites: dict
    blocked: tuple
    models: Callable[[str], str]                       # role -> model id
    web_client: object | None = None                   # a YouComClient-like object (tests: a fake)
    switch: Callable[[], bool] | None = None           # the owner's web switch
    session: Callable | None = None                    # run_session-like (tests: a fake that writes out/)
    check_installed: Callable | None = None
    find_picture: Callable | None = None               # identity -> {"card", "ratio", "trail"}
    fetch_image: Callable | None = None                # (url, dest) -> path
    python: str | None = None
    guard_factory: Callable | None = None
    skill_dir: Path | None = None
    keep_folders: bool = False
    notes: list = field(default_factory=list)


def _run_dir(run: dict) -> Path:
    return store.run_dir(run["id"])


def _ledger(run: dict, env: Env) -> Ledger:
    return Ledger(env.cfg, run.get("ledger"))


def _web(run: dict, env: Env, ledger: Ledger, ctx) -> Web:
    return Web(ledger, env.cfg, env.sites, env.blocked, client=env.web_client, switch=env.switch,
               log=(lambda t: ctx.log(t)) if ctx is not None else None)


def _save_ledger(run: dict, ledger: Ledger) -> None:
    run["ledger"] = ledger.state()


def _warn(run: dict, text: str) -> None:
    if text not in run["warnings"]:
        run["warnings"].append(text)


def _progress(ctx, frac: float, line: str) -> None:
    if ctx is not None:
        ctx.progress(frac, line)


def _cancelled(ctx) -> bool:
    return bool(ctx is not None and ctx.cancelled())


# ---------------------------------------------------------------------------------------------------------------- sessions
_SESSION_SEMAPHORE_LOCK = threading.Lock()
_SESSION_SEMAPHORE: tuple[int, threading.BoundedSemaphore] | None = None


def _session_lock(cfg: dict | None) -> threading.BoundedSemaphore:
    """Module-level counted lock sized by `parallel` so Claude Code / Codex research sessions run side by side."""
    global _SESSION_SEMAPHORE
    limit = max(1, int((cfg or {}).get("parallel") or 1))
    with _SESSION_SEMAPHORE_LOCK:
        if _SESSION_SEMAPHORE is None or _SESSION_SEMAPHORE[0] != limit:
            _SESSION_SEMAPHORE = (limit, threading.BoundedSemaphore(limit))
        return _SESSION_SEMAPHORE[1]


def _limits(env: Env, mode: str) -> S.Limits:
    minutes = float((env.cfg.get("session_minutes") or {}).get(mode if mode in ("look", "write", "check") else "look", 15))
    return S.Limits(minutes=minutes, steps=80 if mode in ("write", "check") else 40, repairs=1)


def _session(mode: str, role: str, run: dict, env: Env, ctx, **build_kw) -> tuple[C.Report, dict]:
    """Build the folder, run one session in it, read the output back with the check. Raises Stop when it gave nothing valid."""
    from bti.draft.inputs import DraftError
    from .helper import run_check
    model = env.models(role)
    limits = _limits(env, mode)
    try:
        (env.check_installed or S.check_installed)(model)
    except DraftError as e:
        raise Stop("failed", e.code, S.refuse_text(e))
    sessions.clean_old()
    folder = sessions.build(mode, run, _run_dir(run), env.cfg, limits, python=env.python, skill_dir=env.skill_dir, **build_kw)
    try:
        runner = env.session or S.run_session
        lock_kw = {}
        if env.session is None:
            lock_kw["wait_for_lock"] = True
            if str(model or "").startswith(("claude:", "codex:")):
                lock_kw["lock"] = _session_lock(env.cfg)
        try:
            out = runner(folder.root, model=model, project_dir=_run_dir(run), ctx=ctx, label=LABELS.get(mode, mode), limits=limits,
                         check_fn=lambda: run_check(folder.root).problems(), python=env.python, guard_factory=env.guard_factory,
                         allow=S.allow_rules(helpers=("check",)), **lock_kw)
        except DraftError as e:
            raise Stop("failed", e.code, S.refuse_text(e))
        if out.status == "cancelled" or _cancelled(ctx):
            raise Stop("cancelled", "cancelled", "Đã dừng.")
        rep = run_check(folder.root)
        if out.status == "tampered":
            raise Stop("failed", "research_tampered", "The session changed files outside its folder; nothing it wrote is kept.")
        if not rep.ok:
            code = out.code if out.status in ("error", "timeout", "limit") and out.code else "research_no_output"
            raise Stop("failed", code, (out.message or "The session ended without a valid answer.") + "\n" + rep.text()[-1500:])
        files = sessions.read_out(folder)
        run.setdefault("sessions", []).append({"mode": mode, "model": model, "steps": out.steps, "turns": out.turns,
                                                         "repairs": out.repairs, "elapsed": round(out.elapsed), "status": out.status})
        return rep, files
    finally:
        if not env.keep_folders:
            shutil.rmtree(folder.root, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------- pages on disk
def _pages(run: dict) -> list[dict]:
    return store.pages(run["id"])


def _add_pages(run: dict, found: list[dict]) -> list[dict]:
    """Store pages not yet kept (by address) as P01, P02, ...; -> the new ones (with their ids)."""
    have = _pages(run)
    urls = {p["url"] for p in have}
    n = len(have)
    new = []
    for page in found:
        if page["url"] in urls or n >= MAX_PAGES:
            continue
        n += 1
        page = {"id": f"P{n:02d}", **page}
        store.write_json(store.page_path(run["id"], page["id"]), page)
        urls.add(page["url"])
        new.append(page)
    return new


def _sources(run: dict) -> list[dict]:
    return [{"id": p["id"], "url": p["url"], "title": p.get("title"), "publisher": p.get("publisher"), "words": p.get("words"),
             "via": p.get("via"), "read_at": p.get("read_at")} for p in _pages(run)]


def _allowed_addresses(page_list: list[dict], blocked: tuple) -> list[str]:
    have = {p["url"] for p in page_list}
    out = []
    for p in page_list:
        for u in P.addresses_in(p):
            if u not in have and u not in out and not P.blocked(u, blocked):
                out.append(u)
    return out[:400]


# ---------------------------------------------------------------------------------------------------------------- pass 0: look
def _picture_note(text: str) -> dict:
    """The picture note the library keeps: a Commons file, else the web address."""
    from bti.picks.main_auto import commons_file
    name = commons_file(text)
    return {"commons": name} if name else {"web": text}


def _get_picture(run: dict, env: Env, ctx) -> dict:
    """The picture of the run in its folder (`picture.<ext>`) -> the picture record. Raises Stop when none can be had."""
    from bti.media import api as media, http
    from bti.media.imageinfo import image_size
    from bti.media.sources import web as webmod
    folder = _run_dir(run)
    have = next((p for p in sorted(folder.glob("picture.*")) if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")), None)
    ident = run["identity"]
    rec: dict = dict(run.get("picture") or {})
    if have is None:
        given = str(ident.get("picture") or "").strip()
        card = None
        if given:
            rec.update(note=_picture_note(given), given=True, url=given)
        else:
            _progress(ctx, 0.05, "Tìm ảnh toàn bức tranh trên Wikimedia Commons…")
            from bti.picks.main_auto import find_free
            found = (env.find_picture or find_free)({"title": ident.get("title"), "artist": ident.get("painter"), "year": ident.get("year")},
                                                    lambda: _cancelled(ctx))
            card = found.get("card")
            rec["ratio"] = found.get("ratio")
            rec["searches"] = (found.get("trail") or {}).get("searches", [])[:12]
            if card is None:
                raise Stop("failed", "research_no_picture", "No picture of the whole work was found on Wikimedia Commons. Give the address of "
                                                             "one (the picture field) and start again.")
            url = card.get("url") or ""
            src = card.get("source") or "commons"
            rec.update(given=False, url=url, title=card.get("title"), page=card.get("page_url"),
                       note={"commons": card["source_id"]} if src == "commons" else {"web": f"{url} {card.get('page_url') or ''}".strip()},
                       words_hit=None)

        def fetch(url, dest):
            path = (env.fetch_image or webmod.fetch_image)(url, dest)
            rec["url"] = url
            return path

        try:
            with http.polite():
                dest = folder / "picture.raw"
                if rec["note"].get("commons"):
                    commons = media.get_source("commons")
                    meta = commons.fetch_meta(rec["note"]["commons"])
                    got = commons.download(meta, dest, min_short_side=0, max_bytes=webmod.MAX_BYTES,
                                           long_side_range=(int(env.cfg["small_picture_px"]), 4000), fetch=fetch)
                else:
                    got = fetch(rec["url"], dest)
        except Exception as e:      # noqa: BLE001 - any refusal of the download is told as it is
            raise Stop("failed", getattr(e, "code", "research_picture_download"), f"The picture could not be downloaded ({e}).")
        got = Path(got)
        final = folder / ("picture" + (got.suffix.lower() if got.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff") else ".jpg"))
        if got != final:
            shutil.move(str(got), str(final))
        have = final
    w, h = image_size(have)
    if not (w and h):
        raise Stop("failed", "research_no_picture", "The picture's file cannot be read.")
    rec.update(file=have.name, width=int(w), height=int(h))
    if max(w, h) < int(env.cfg["small_picture_px"]):
        _warn(run, f"small picture: {w} × {h} px (long side under {env.cfg['small_picture_px']} px)")
    return rec


def run_look(run: dict, env: Env, ctx) -> None:
    from bti.picks.auto import images
    rec = _get_picture(run, env, ctx)
    run["picture"] = rec
    store.save(run)
    _progress(ctx, 0.2, "Mô hình đang xem tranh…")
    rep, files = _session("look", "research.write", run, env, ctx)
    look = rep.value
    folder = _run_dir(run)
    store.write_text(folder / "picture.md", files.get("picture.md", ""))
    store.write_json(folder / "look.json", look)
    crops_dir = folder / "crops"
    if crops_dir.is_dir():
        shutil.rmtree(crops_dir, ignore_errors=True)
    crops_dir.mkdir()
    made = []
    for i, c in enumerate(look["crops"], 1):
        try:
            images.crop(folder / rec["file"], c["box"], crops_dir / f"crop-{i:02d}.jpg")
            made.append({"file": f"crops/crop-{i:02d}.jpg", **c})
        except Exception as e:      # noqa: BLE001 - one crop that fails is a warning
            _warn(run, f"crop {i} could not be made ({type(e).__name__})")
    shape_sign = wholework.shape(rec["width"], rec["height"], rec.get("ratio"))
    v = wholework.verdict(words=rec.get("words_hit"), shape_sign=shape_sign, look=look["whole"])
    rec.update(whole=v, crops=made, look_words=look["words"], cannot_make_out=look["cannot_make_out"])
    run["picture"] = rec
    run["passes"]["look"] = {"state": "done", "whole": v["whole"], "why": v["why"] or look["whole_why"], "nudity_or_gore": look["nudity_or_gore"],
                             "crops": len(made), "words": look["words"]}
    if not v["whole"]:
        raise Stop("failed", "research_picture_not_whole", f"The picture is not the whole work ({v['why']}: {look['whole_why']}). Give the "
                                                           "address of a picture of the whole work and start again. Nothing was paid.")
    if look["nudity_or_gore"]:
        if env.cfg.get("stop_on_nudity", False):
            raise Stop("needs_owner", "research_nudity", "The looking model says the picture shows nudity or gore. The owner decides whether "
                                                         "the research goes on (nothing was paid yet).",
                       {"kind": "nudity", "text": "Tranh có cảnh khỏa thân hoặc máu me (theo mô hình). Tiếp tục nghiên cứu?",
                        "answers": ["continue", "stop"], "owner_only": True, "why": look.get("nudity_why")})
        _warn(run, f"nudity or gore (look model): {look['nudity_why']}")


# ---------------------------------------------------------------------------------------------------------------- pass 1: gate
def _queries(run: dict) -> list[str]:
    i = run["identity"]
    title, painter, museum = i.get("title") or "", i.get("painter") or "", i.get("museum") or ""
    return [" ".join(filter(None, (title, painter, str(i.get("year") or ""), museum, "museum collection provenance dimensions"))),
            " ".join(filter(None, (title, painter, "catalogue essay technical analysis letter review biography")))]


def _extra_query(run: dict) -> str:
    i = run["identity"]
    return " ".join(filter(None, (f"\"{i.get('title')}\"", i.get("painter") or "", "old book catalogue exhibition auction lot")))


def _boost(run: dict) -> list[str]:
    site = (run.get("gate") or {}).get("museum_site")
    return [site] if site else []


def _gate_session(run: dict, env: Env, ctx) -> dict:
    page_list = _pages(run)
    if not page_list:
        raise Stop("not_enough_material", "not_enough_material", "The searches found no page to read.")
    rep, _ = _session("gate", "research.write", run, env, ctx, page_list=page_list,
                      context={"addresses": _allowed_addresses(page_list, env.blocked), "max_queries": env.cfg["page_searches"],
                               "max_extracts": env.cfg["page_extracts"]})
    return rep.value


def run_gate(run: dict, env: Env, ctx) -> None:
    ledger = _ledger(run, env)
    web = _web(run, env, ledger, ctx)
    gate = dict(run.get("gate") or {})
    try:
        if not gate.get("searched"):
            for i, q in enumerate(_queries(run)[: int(env.cfg["gate_searches"])]):
                _progress(ctx, 0.1 + 0.2 * i, f"Tìm trên web: {q[:80]}")
                _add_pages(run, web.search(q))
            gate["searched"] = True
        _save_ledger(run, ledger)
        store.save(run)
        _progress(ctx, 0.5, "Mô hình đọc các trang và trả lời bốn câu hỏi…")
        answer = _gate_session(run, env, ctx)
        rounds = [answer]
        proposed = [q.strip() for q in (answer.get("queries") or []) if isinstance(q, str) and q.strip()]
        if not gate.get("extra_search") and (answer["yes"] == 2 or (answer["yes"] < 2 and proposed)):
            seen_q: set[str] = set()
            extra_qs: list[str] = []
            for q in proposed:
                k = " ".join(q.split()).casefold()
                if k not in seen_q:
                    seen_q.add(k)
                    extra_qs.append(q)
                    if len(extra_qs) == 2:
                        break
            if not extra_qs:
                extra_qs = [_extra_query(run)]
            site = str(answer.get("museum_site") or "").strip()
            boost_extra = (site,) if site else ()
            msg = (f"Hai câu có: tìm thêm một lần: {extra_qs[0][:60]}" if answer["yes"] == 2
                   else f"Thử tìm lại theo ngôn ngữ gốc / tên bảo tàng: {extra_qs[0][:60]}")
            for i, q in enumerate(extra_qs):
                _progress(ctx, 0.7 + 0.05 * i, msg if i == 0 else f"Tìm bổ sung: {q[:60]}")
                _add_pages(run, web.search(q, boost_extra=boost_extra))
            gate["extra_search"] = extra_qs[0]
            gate["extra_searches"] = extra_qs
            _save_ledger(run, ledger)
            store.save(run)
            answer = _gate_session(run, env, ctx)
            rounds.append(answer)
    finally:
        _save_ledger(run, ledger)
        run["left_out"] = (run.get("left_out") or []) + web.left_out
    gate.update(answer)
    gate["rounds"] = [{"yes": r["yes"], "answers": r["answers"]} for r in rounds]
    run["gate"] = gate
    run["kind"] = answer.get("kind") or run.get("kind")
    store.write_json(_run_dir(run) / "gate.json", gate)
    run["passes"]["gate"] = {"state": "done", "yes": answer["yes"], "rounds": len(rounds)}
    # the picture's shape against the size the pages give (the look ran before any page was read)
    ratio = wholework.size_ratio(answer.get("size") or "")
    pic = run.get("picture") or {}
    if ratio and pic.get("width"):
        sign = wholework.shape(pic["width"], pic["height"], ratio, SHAPE_TOLERANCE)
        pic["museum_ratio"] = round(ratio, 4)
        pic["shape_against_museum"] = sign
        if sign == wholework.OFF:
            raise Stop("failed", "research_picture_not_whole", f"The picture's shape ({pic['width']} × {pic['height']} px) differs by more "
                                                               f"than 10 % from the size the pages give ({answer.get('size')}): it may be a "
                                                               "part or another version. Give a picture of the whole work and start again.")
    if answer["yes"] < 3:
        raise Stop("not_enough_material", "not_enough_material",
                   f"The web holds too little on this painting: {answer['yes']} of the four questions answered yes"
                   + (" after one more search." if len(rounds) > 1 else "."))


# ---------------------------------------------------------------------------------------------------------------- pass 2: pages
def run_pages(run: dict, env: Env, ctx) -> None:
    ledger = _ledger(run, env)
    web = _web(run, env, ledger, ctx)
    gate = run.get("gate") or {}
    already = {" ".join(str(q).split()).casefold() for q in (gate.get("extra_search"), *(gate.get("extra_searches") or []))
               if isinstance(q, str) and q.strip()}
    fresh_q = [q for q in (gate.get("queries") or []) if " ".join(str(q).split()).casefold() not in already]
    plan_q = fresh_q[: int(env.cfg["page_searches"])]
    if run.get("note") and run.get("rerun_from") == "pages":
        plan_q = fresh_q[: max(0, int(env.cfg["page_searches"]) - 1)] + [f"\"{run['identity'].get('title')}\" {run['note']}"[:300]]
    done = run["passes"].get("pages") or {}
    stopped = None
    try:
        for i, q in enumerate(plan_q):
            if _cancelled(ctx):
                raise Stop("cancelled", "cancelled", "Đã dừng.")
            _progress(ctx, 0.05 + 0.5 * i / max(1, len(plan_q)), f"Tìm: {q[:80]}")
            _add_pages(run, web.search(q, boost_extra=_boost(run)))
        _save_ledger(run, ledger)
        store.save(run)
        have = {p["url"] for p in _pages(run)}
        wanted = [u for u in gate.get("extracts") or [] if u not in have]      # the gate's check allowed only addresses read in a page
        for i, u in enumerate(wanted[: int(env.cfg["page_extracts"])]):
            if _cancelled(ctx):
                raise Stop("cancelled", "cancelled", "Đã dừng.")
            _progress(ctx, 0.6 + 0.35 * i / max(1, len(wanted)), f"Đọc trọn trang: {u[:80]}")
            page = web.extract(u)
            if page:
                _add_pages(run, [page])
    except BudgetStop as e:
        if e.code == "spend_cap":
            raise
        stopped = e.detail                                # the counts or the cap end this pass early; the pages read are kept
    finally:
        _save_ledger(run, ledger)
        run["left_out"] = (run.get("left_out") or []) + web.left_out
    if stopped:
        _warn(run, f"pages: {stopped}")
    run["passes"]["pages"] = {"state": "done", "searches": len(plan_q), "pages": len(_pages(run)), **({"stopped": stopped} if stopped else {}),
                              **({"before": done} if done else {})}


# ---------------------------------------------------------------------------------------------------------------- pass 3: overview
def run_overview(run: dict, env: Env, ctx) -> None:
    from bti.picks.auto.workspace import render
    ledger = _ledger(run, env)
    web = _web(run, env, ledger, ctx)
    gate = run.get("gate") or {}
    tmpl = sessions.template_text("overview", env.skill_dir)
    ident = run["identity"]
    prompt = render(tmpl, {"TITLE": ident.get("title") or "", "PAINTER": ident.get("painter") or "", "YEAR": ident.get("year") or "",
                           "MUSEUM": ident.get("museum") or "", "VERSIONS": "; ".join(gate.get("versions") or []) or "(none known)",
                           # the sizes and section names WRITE gets (sessions.values), so the overview can take them from config (REVIEW-main B6)
                           "MIN_WORDS": env.cfg.get("min_words", ""), "MAX_WORDS": env.cfg.get("max_words", ""), "MIN_PICTURE_WORDS": env.cfg.get("min_picture_words", ""),
                           "SECTIONS": "\n".join(f"## {n}. {h}" for n, h in C.SECTIONS)})
    have = {p["url"] for p in _pages(run)}
    result = {"ok": False, "content": "", "sources": [], "new_addresses": [], "fetched": []}
    try:
        _progress(ctx, 0.1, "Một lần Research sâu (chỉ để tìm địa chỉ và tranh cãi bị sót)…")
        got = web.overview(prompt, boost_extra=_boost(run))
        result.update(got)
        new = [s["url"] for s in got.get("sources") or [] if s["url"] not in have and not P.blocked(s["url"], env.blocked)]
        result["new_addresses"] = new
        for u in new[: ledger.left("extract")]:
            if _cancelled(ctx):
                raise Stop("cancelled", "cancelled", "Đã dừng.")
            page = web.extract(u)
            if page:
                added = _add_pages(run, [page])
                result["fetched"] += [p["id"] for p in added]
    except BudgetStop as e:
        if e.code == "spend_cap":
            raise
        _warn(run, f"overview: {e.detail}")
    finally:
        _save_ledger(run, ledger)
        run["left_out"] = (run.get("left_out") or []) + web.left_out
    store.write_json(_run_dir(run) / "overview.json", result)
    run["passes"]["overview"] = {"state": "done", "ok": result.get("ok", False), "new_addresses": len(result["new_addresses"]),
                                 "fetched": result["fetched"]}


# ---------------------------------------------------------------------------------------------------------------- pass 4: write
def run_write(run: dict, env: Env, ctx) -> None:
    page_list = _pages(run)
    overview = (store.read_json(_run_dir(run) / "overview.json") or {}).get("content") or ""
    _progress(ctx, 0.05, "Mô hình (thấy tranh) viết bài từ các trang…")
    rep, files = _session("write", "research.write", run, env, ctx, page_list=page_list, overview=overview,
                          context={"min_words": env.cfg["min_words"], "max_words": env.cfg["max_words"],
                                   "min_picture_words": env.cfg["min_picture_words"]})
    store.write_text(_run_dir(run) / "text.md", files["text.md"])
    run["words"], run["picture_words"] = rep.value["words"], rep.value["picture_words"]
    for w in rep.warnings:
        _warn(run, "text: " + w)
    run["passes"]["write"] = {"state": "done", "words": rep.value["words"], "picture_words": rep.value["picture_words"],
                              "cited_pages": rep.value["cited_pages"]}


# ---------------------------------------------------------------------------------------------------------------- pass 5: check
def run_check(run: dict, env: Env, ctx) -> None:
    folder = _run_dir(run)
    text = (folder / "text.md").read_text(encoding="utf-8")
    page_list = _pages(run)
    _progress(ctx, 0.05, "Phiên mới kiểm tra từng câu với tranh và các trang…")
    rep, _ = _session("check", "research.check", run, env, ctx, page_list=page_list, text=text)
    found = rep.value
    final = C.apply_cuts(text, found["cuts"])
    store.write_json(folder / "check.json", found)
    store.write_text(folder / "final.md", final)
    lines = ["# What the check cut", ""]
    for c in found["cuts"]:
        lines += [f"- ({c['kind']}) \"{c['sentence']}\"", f"  Why: {c['why']}"]
    store.write_text(folder / "cut.md", "\n".join(lines) + "\n")
    rep2 = C.check_text(final, {"pages": {p["id"]: len(p.get("paragraphs") or []) for p in page_list}, **{k: env.cfg[k] for k in
                                                                                                     ("min_words", "max_words", "min_picture_words")}})
    sections, _ = C.split_sections(final)
    run["words"] = C.words(final)
    run["picture_words"] = sum(C.words(p) for n, _, ps in sections if n == C.PICTURE_SECTION for p in ps)
    run["cut"] = found["cuts"]
    by_id = {p["id"]: p for p in page_list}
    for w in found["wrong_pages"]:
        page = by_id.get(w["page"])
        if page:
            _warn(run, f"proposed for the exclude list: {page['publisher']} ({w['page']} is wrong about the picture: {w['why'][:160]})")
    if not rep2.ok:
        _warn(run, "the text after the cuts has problems: " + "; ".join(rep2.errors)[:500])
    run["passes"]["check"] = {"state": "done", "cuts": len(found["cuts"]), "wrong_pages": len(found["wrong_pages"]),
                              "words": run["words"], "picture_words": run["picture_words"]}


RUNNERS = {"look": run_look, "gate": run_gate, "pages": run_pages, "overview": run_overview, "write": run_write, "check": run_check}


def default_env(**over) -> Env:
    from bti import settings as bset
    from . import settings as rs
    env = Env(cfg=rs.settings(), sites=rs.sites(), blocked=rs.blocked(), models=bset.model_for, python=sys.executable)
    for k, v in over.items():
        setattr(env, k, v)
    return env


__all__ = ["PASSES", "LABELS", "Env", "Stop", "RUNNERS", "default_env", "WebStop", "ResearchError"]
