"""Find, preview and import footage for the visual planning job."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Callable

from bti.media import api, clips, http
from bti.media.errors import MediaError, RealModelsOff
from bti.media.licence import flag_for_meta
from bti.media.sources import web as web_source
from bti.fsio import atomic_replace

from . import search as asearch
from .shapes import CLIP_SECONDS

MIN_SPAN = int(CLIP_SECONDS[0])          # the clip lengths the plan may ask for (shapes.CLIP_SECONDS)
MAX_SPAN = int(CLIP_SECONDS[1])
PREVIEW_SECONDS = 12
PREVIEW_HEIGHT = 360
CLIP_ERRORS = (MediaError, http.MediaHTTPError, OSError, ValueError, subprocess.TimeoutExpired)


def _paid_search(query, *, timeout):
    """The video search uses the same ticket and failure codes as picture search."""
    try:
        payload = web_source.WebSource(search_timeout=timeout).search_payload(query, domains=("youtube.com",))
    except (web_source.WebOff, web_source.WebNoKey, RealModelsOff) as exc:
        return {"errors": [{"code": exc.code}]}
    except http.MediaHTTPError as exc:
        code = "source_rate_limited" if exc.rate_limited else "source_error"
        return {"errors": [{"code": code, "retry_after": exc.retry_after}]}
    return {"items": clips.parse_search_results(payload)}


def _preview_windows(info, moments):
    if not isinstance(info, dict):
        return []
    try:
        duration = float(info.get("duration") or 0)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(duration) or duration < MIN_SPAN:
        return []
    windows = []
    for moment in moments or []:
        if not isinstance(moment, dict):
            continue
        ms, me = moment.get("start"), moment.get("end")
        if isinstance(ms, bool) or isinstance(me, bool) or not isinstance(ms, (int, float)) or not isinstance(me, (int, float)):
            continue
        ms, me = float(ms), float(me)
        if not (math.isfinite(ms) and math.isfinite(me)) or me <= ms or me <= 0 or ms >= duration:
            continue
        length = min(PREVIEW_SECONDS, max(6, me - ms), duration)
        start = round(max(0, min(ms, duration - length)), 3)
        end = min(duration, start + length)
        if end > start and [start, end] not in windows:
            windows.append([start, end])
    if windows:
        return windows
    if duration >= 45:
        for frac in (0.25, 0.55):
            start = int(duration * frac)
            end = min(duration, start + min(PREVIEW_SECONDS, duration - start))
            if end - start >= MIN_SPAN and [start, end] not in windows:
                windows.append([start, end])
        return windows
    return [[0, min(PREVIEW_SECONDS, duration)]]


def _youtube_cards(project, query, ranked, query_count, *, stopped, time_left, log, limited, clock):
    ranked_info = []
    for candidate in ranked[:4]:
        if stopped():
            break
        try:
            info, cues = clips.video_metadata_with_cues(candidate["url"], timeout=min(clips.META_TIMEOUT, time_left()))
            moments = clips.find_moments(query, info, cues, k=2)
            windows = _preview_windows(info, moments)
            if windows:
                row = clips.score_video(query, candidate, info, moments, query_count)
                ranked_info.append((row["score"], candidate, info, windows))
        except http.MediaHTTPError as exc:
            log(f'{candidate["url"]}: {exc}')
            if exc.rate_limited:
                limited["youtube"] = clock() + (exc.retry_after or asearch.DEFAULT_WAIT)
                return
        except CLIP_ERRORS as exc:
            log(f'{candidate["url"]}: {exc}')
            if isinstance(exc, RealModelsOff):
                return
    ranked_info.sort(key=lambda row: -row[0])
    for _, candidate, info, windows in ranked_info[:3]:
        for start, end in windows:
            if stopped():
                return
            try:
                result = clips.fetch_section(project, candidate["url"], start, end, info=info,
                                             preview=True, max_height=PREVIEW_HEIGHT, strict_licence=False,
                                             time_left=time_left)
            except CLIP_ERRORS as exc:
                log(f'{candidate["url"]}: {exc}')
                if isinstance(exc, http.MediaHTTPError) and exc.rate_limited:
                    limited["youtube"] = clock() + (exc.retry_after or asearch.DEFAULT_WAIT)
                    return
                if isinstance(exc, RealModelsOff):
                    return
                continue
            credit = result["credit"]
            yield {"source": "youtube", "source_id": candidate["id"], "media": "video", "round": 2,
                   "page_url": candidate["url"], "title": credit["title"], "author": credit["author"],
                   "licence": credit["licence"], "flag": credit["flag"],
                   "thumb": Path(result["sheet"]).relative_to(project).as_posix(), "clip_window": [start, end],
                   "clip_info": result["info"]}


def search_round_two(project, requests, state, first, *, web, clock=time.monotonic,
                     cancelled: Callable[[], bool], log, paid_search=None, time_left=None, progress=None, save_budget=None):
    """Append new clip sheets to the same second-round view used for pictures."""
    if not web.usable():
        return
    wants = state["wants"]
    todo = [req for req in requests if req["type"] == "clip" and
            (not wants[req["id"]]["candidates"] or (first.get(req["id"]) or {}).get("pick") is None)]
    if not todo:
        return
    deadline = clock() + asearch.SEARCH_SECONDS
    time_left = time_left or (lambda: deadline - clock())

    def stopped():
        return cancelled() or time_left() <= 0

    r2 = state.setdefault("round2", {"searched": False, "wants": [], "map": {}, "budget": []})
    tools = clips.tool_status() if web.left() else None
    if tools and not tools["available"]:
        log(f'Bỏ qua tìm video YouTube ({tools["code"]}).')
        return
    limited = state["limited"]

    def paid_request(_project, query, _limit):
        return _paid_search(query, timeout=min(web_source.SEARCH_TIMEOUT, time_left()))

    for i, req in enumerate(todo):
        if stopped() or not web.usable():
            break
        wid = req["id"]
        if wid in r2["wants"] or wid in r2["budget"]:
            continue
        row = wants[wid]
        query = " ".join(req["search"].split())
        if not query or limited.get("youtube", 0) > clock():
            continue
        if progress:
            progress(i / len(todo), f"Đang tìm clip YouTube {i + 1}/{len(todo)}: {query[:60]}")
        replies = {}
        refused = set(req.get("refused") or [])

        def eligible_candidates():
            return [c for c in clips.gather_candidates(list(replies), search=replies.__getitem__) if c["id"] not in refused]

        for idx, q in enumerate((query, f"{query} documentary", f"{query} art history")):
            if stopped():
                break
            if idx == 2 and len(eligible_candidates()) >= 2:
                break
            with web_source.ticket():
                n = asearch.web_ask(project, row, state, web, q, clock=clock, skipped={},
                                    search=paid_search or paid_request,
                                    ask_take=lambda _, term, items: replies.update({term: items}))
            if save_budget:
                save_budget()
            if n < 0 or len(eligible_candidates()) >= 3:
                break
        ranked = eligible_candidates()
        cards = list(_youtube_cards(project, query, ranked, len(replies), stopped=stopped,
                                   time_left=time_left, log=log, limited=limited, clock=clock))
        clips.prune_clips_cache(project)
        cards = [card for card in cards if (project / card["thumb"]).is_file()]
        budget_short = row.pop("web_short", False)
        if cards:
            last = max((c["n"] for c in row["candidates"]), default=0)
            for n, card in enumerate(cards, last + 1):
                card["n"] = n
            row["candidates"].extend(cards)
            row.update(status="found", code=None, source=None, seconds=None)
            r2["wants"].append(wid)
            r2["map"][wid] = [c["n"] for c in cards]
        elif budget_short:
            row["code"] = "web_budget"
            r2["budget"].append(wid)
    state["web"] = web.public()


def _free_source(project, candidate):
    source = api.get_source(candidate["source"])
    source_id = candidate["source_id"]
    meta = source.fetch_meta(source_id)
    if meta.get("kind") != "video" and not str(meta.get("mime") or "").startswith("video/"):
        raise MediaError("the source did not return a video")
    cache = project / "cache" / "clips" / "src"
    cache.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f'{candidate["source"]}:{source_id}'.encode()).hexdigest()[:24]
    raw = cache / f"free_{digest}{api.ext_for(meta)}"
    if not clips._usable_cached_video(raw, MIN_SPAN):
        with tempfile.TemporaryDirectory(prefix="free-", dir=cache) as td:
            download = source.download(meta, Path(td) / raw.name, min_short_side=0)
            if not clips._usable_cached_video(download, MIN_SPAN):
                raise MediaError("the source video is too short or unreadable")
            atomic_replace(download, raw)
    return raw, source, meta


def free_sheet(project, candidate, limited, clock, *, log, time_left):
    """Produce one sheet spanning a free-source video in source seconds."""
    if candidate["source"] not in asearch.CLIP_SOURCES or candidate["media"] != "video" or time_left() <= 0:
        return None
    try:
        raw, _, _ = _free_source(project, candidate)
        duration = clips.probe_video(raw)["duration"]
        if time_left() <= 0:
            return None
        sheet = project / "cache" / "clips" / "preview" / f"{raw.stem}.jpg"
        clips.contact_sheet(raw, sheet, every=max(1, duration / 24), timeout=time_left())
        candidate["clip_window"] = [0, duration]
        return sheet.relative_to(project).as_posix()
    except CLIP_ERRORS as exc:
        if isinstance(exc, http.MediaHTTPError) and exc.rate_limited:
            limited[candidate["source"]] = clock() + (exc.retry_after or asearch.DEFAULT_WAIT)
        log(f'{candidate["source"]}: {exc}')
        return None
    finally:
        clips.prune_clips_cache(project)


def import_choice(project, candidate, start, end):
    """Import the selected section as a muted video using the source's credit."""
    if candidate["source"] == "youtube":
        return api.import_clip(project, candidate["page_url"], start, end, info=candidate["clip_info"],
                               strict_licence=False, require_root=True)
    ident = f'clip:{candidate["source"]}:{candidate["source_id"]}:{start:.3f}-{end:.3f}'
    hit = clips.registered_clip(project, ident)
    if hit:
        return hit
    try:
        raw, source, meta = _free_source(project, candidate)
        if clips.probe_video(raw)["duration"] < end - 0.001:
            raise MediaError("the source video no longer covers the selected span")
        credit = {**source.credit(meta), "title": meta.get("title") or "", "flag": flag_for_meta(meta),
                  "source_start": start, "source_end": end}
        with tempfile.TemporaryDirectory(prefix="cut-", dir=raw.parent) as td:
            cut = Path(td) / "cut.mp4"
            clips.normalize(raw, cut, start=start, duration=end - start)
            if not clips._usable_cached_video(cut, end - start):
                raise MediaError("the cut video does not cover the selected span")
            return clips.store_clip(project, ident, cut, credit, require_root=True)
    finally:
        clips.prune_clips_cache(project)


def clear_previews(project, *, sheets=False):
    """Keep sheets available for checkpoint recovery until the write succeeds."""
    folder = project / "cache" / "clips" / "preview"
    for path in folder.glob("*" if sheets else "*.mp4"):
        if path.is_file():
            path.unlink(missing_ok=True)


def main(argv=None):
    from bti.picks import websettings

    parser = argparse.ArgumentParser(description="Find YouTube footage and produce time-coded sheets (paid).")
    parser.add_argument("query")
    parser.add_argument("--project", type=Path, default=Path.cwd(),
                        help="Project folder for the preview cache (default: current folder)")
    args = parser.parse_args(argv)
    config = websettings.for_run()
    if not config["on"]:
        parser.exit(3, "Refused: auto_web_search is off.\n")
    if not args.query.strip():
        parser.error("query must contain search words")
    if not args.project.is_dir():
        parser.error("--project must be an existing directory")
    web = asearch.Web(**config)
    state = asearch.new_state()
    state["wants"]["clip"] = {"candidates": []}
    search_round_two(args.project, [{"id": "clip", "type": "clip", "search": args.query}], state, {},
                     web=web, cancelled=lambda: False, log=lambda note: print(note, file=sys.stderr))
    print(json.dumps({"items": state["wants"]["clip"]["candidates"], "web": web.public()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
