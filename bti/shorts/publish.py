"""Atomic publication, metadata generation (`short.txt`), and rebuild sync for Shorts."""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any

from bti.fsio import atomic_replace
from bti.output import facts as F, fsutil, parts as P, publish as output_publish
from bti.output.paths import FINAL_VIDEO, SHORT_TEXT, SHORT_VIDEO, STATE_FILE, folder_of
from bti.script import store as sstore

from . import plan as short_plan
from .plan import ShortError, short_dir

log = logging.getLogger("bti.shorts.publish")

SCHEMA = short_plan.SCHEMA
FORMAT = short_plan.FORMAT
FORMAT_LABEL = "Silent Story"
STATUS_SCHEMA = "bti.short.status/1"


def format_cover_ts(seconds: float) -> str:
    """Format `cover_t` as `MM:SS.mmm` (e.g. `00:01.400`)."""
    sec = max(0.0, float(seconds))
    total_ms = int(round(sec * 1000.0))
    mm = total_ms // 60000
    rem_ms = total_ms % 60000
    ss = rem_ms // 1000
    ms = rem_ms % 1000
    return f"{mm:02d}:{ss:02d}.{ms:03d}"


def resolve_related_title(pdir: Path) -> str:
    """Return `title.youtube_title.text`, falling back to approved video title, narration title, or pid."""
    pdir = Path(pdir)
    try:
        from bti.title import store as tstore
        doc, _prob = tstore.read(pdir)
        if isinstance(doc, dict):
            yt = doc.get("youtube_title")
            if isinstance(yt, dict) and isinstance(yt.get("text"), str) and yt["text"].strip():
                return yt["text"].strip()
            chosen = doc.get("chosen")
            if isinstance(chosen, dict) and isinstance(chosen.get("text"), str) and chosen["text"].strip():
                return chosen["text"].strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        narr = sstore.load_narration(pdir)
        if narr is not None and narr.title and narr.title.strip():
            return narr.title.strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        meta = sstore.read_object(pdir / "project.json", "project")
        if isinstance(meta, dict) and isinstance(meta.get("title"), str) and meta["title"].strip():
            return meta["title"].strip()
    except Exception:  # noqa: BLE001
        pass
    return pdir.name


def resolve_music_label(pdir: Path, music_row: dict[str, Any] | None = None) -> str:
    """Build the clean MUSIC block text for `short.txt`."""
    row = music_row
    if row is None:
        try:
            from bti.music import library as music_library, store as music_store
            doc = music_store.read(pdir)
            cues = doc.get("cues") if isinstance(doc, dict) else None
            if isinstance(cues, list) and cues:
                idx = music_library.index()
                first_id = cues[0].get("recording") if isinstance(cues[0], dict) else None
                if isinstance(first_id, str) and first_id in idx:
                    row = idx[first_id]
        except Exception:  # noqa: BLE001
            row = None
    if not isinstance(row, dict):
        return "Classical recording"
    composer = str(row.get("composer") or "").strip()
    title = str(row.get("title") or "").strip()
    work = str(row.get("work") or "").strip()
    piece = title or work
    if composer and piece:
        piece_cf = piece.casefold()
        comp_cf = composer.casefold()
        if piece_cf.startswith(f"{comp_cf} - ") or piece_cf.startswith(f"{comp_cf} — "):
            return piece
        return f"{composer} - {piece}"
    if piece:
        return piece
    if composer:
        return composer
    return "Classical recording"


def build_short_txt(
    pdir: Path,
    plan: dict[str, Any],
    *,
    music_row: dict[str, Any] | None = None,
    related_title: str | None = None,
) -> str:
    """Render clean `bti.short/2` `short.txt` (no CTA section)."""
    pdir = Path(pdir)
    rel = related_title.strip() if isinstance(related_title, str) and related_title.strip() else resolve_related_title(pdir)
    music_txt = resolve_music_label(pdir, music_row=music_row)
    cover_raw = plan.get("cover_t")
    cover = format_cover_ts(short_plan.DEFAULT_COVER_T if cover_raw is None else float(cover_raw))
    title = str(plan.get("title") or "").strip()
    desc = str(plan.get("description") or "").strip()
    return (
        f"TITLE\n{title}\n\n"
        f"DESCRIPTION\n{desc}\n\n"
        f"RELATED VIDEO\n{rel}\n\n"
        f"PROJECT\n{pdir.name}\n\n"
        f"COVER\n{cover}\n\n"
        f"FORMAT\n{FORMAT_LABEL}\n\n"
        f"MUSIC\n{music_txt}\n\n"
        "PUBLISHING\n"
        "Select the main video as the Related Video in YouTube Studio before publishing.\n"
    )


def current_export_facts(pdir: Path) -> tuple[Any, str | None]:
    """Collect project facts and compute `source_rev = output.parts.export_video_rev(f)`."""
    f = F.collect(Path(pdir))
    return f, P.export_video_rev(f)


def current_source_rev(pdir: Path) -> str | None:
    """Single revision key for Shorts: `output.parts.export_video_rev(f)`."""
    _f, rev = current_export_facts(pdir)
    return rev


def final_matches_export(f: Any, folder: Path) -> bool:
    """Verify `output/<key>/final.mp4` exists, is non-empty, and matches the project's exported MP4."""
    final = Path(folder) / FINAL_VIDEO
    if not final.is_file():
        return False
    try:
        fstat = final.stat()
    except OSError:
        return False
    if fstat.st_size <= 0:
        return False
    m = f.export_manifest
    if not isinstance(m, dict):
        return False
    names = m.get("files") if isinstance(m.get("files"), dict) else {}
    src = Path(f.pdir) / "export" / str(names.get("video") or (f.pid + ".mp4"))
    if not src.is_file():
        return False
    if fsutil.same_file(src, final):
        return True
    try:
        sstat = src.stat()
        return sstat.st_size == fstat.st_size and sstat.st_mtime_ns == fstat.st_mtime_ns
    except OSError:
        return False


def short_state_entry(plan: dict[str, Any], source_rev: str, qc: dict[str, Any]) -> dict[str, Any]:
    """Build the optional `"short"` object stored in `output/<key>/state.json`."""
    return {
        "schema": SCHEMA,
        "format": FORMAT,
        "source_rev": source_rev,
        "video": SHORT_VIDEO,
        "text": SHORT_TEXT,
        "title": str(plan.get("title") or "").strip(),
        "cards": len(plan.get("cards") or []),
        "duration": round(float(qc.get("duration") or 0.0), 3),
        "width": int(qc.get("width") or 1080),
        "height": int(qc.get("height") or 1920),
    }


def _write_project_short_files(pdir: Path, partial_mp4: Path, txt: str) -> tuple[Path, Path]:
    sdir = short_dir(pdir)
    sdir.mkdir(parents=True, exist_ok=True)
    dst_mp4 = sdir / SHORT_VIDEO
    dst_txt = sdir / SHORT_TEXT

    tmp_mp4 = sdir / (SHORT_VIDEO + ".part")
    tmp_mp4.unlink(missing_ok=True)
    try:
        shutil.copy2(partial_mp4, tmp_mp4)
        atomic_replace(tmp_mp4, dst_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    sstore.write_text_atomic(dst_txt, txt, levels=1)
    return dst_mp4, dst_txt


def _write_status_done(
    pdir: Path,
    *,
    source_rev: str,
    job_id: str | None,
    provider: str,
    source_provider: str | None,
    plan: dict[str, Any],
    music_row: dict[str, Any] | None,
    qc: dict[str, Any],
    frames: int,
    warnings: list[str] | None = None,
    published: bool = False,
) -> dict[str, Any]:
    sdir = short_dir(pdir)
    sdir.mkdir(parents=True, exist_ok=True)
    mrow = music_row if isinstance(music_row, dict) else {}
    music_id = str(mrow.get("id") or mrow.get("recording_id") or "").strip() or None
    music_title = str(mrow.get("title") or mrow.get("work") or "").strip() or None
    music_composer = str(mrow.get("composer") or "").strip() or None
    doc = {
        "schema": STATUS_SCHEMA,
        "format": FORMAT,
        "source_rev": source_rev,
        "state": "done",
        "job_id": job_id,
        "provider": provider,
        "source_provider": source_provider,
        "title": str(plan.get("title") or "").strip() or None,
        "cards": len(plan.get("cards") or []),
        "music_id": music_id,
        "music_title": music_title,
        "music_composer": music_composer,
        "duration": round(float(qc.get("duration") or 0.0), 3),
        "frames": int(frames),
        "width": int(qc.get("width") or 1080),
        "height": int(qc.get("height") or 1920),
        "lufs": qc.get("lufs"),
        "true_peak": qc.get("true_peak"),
        "published": bool(published),
        "error": None,
        "warnings": list(warnings or []),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    sstore.write_json_atomic(sdir / "status.json", doc, levels=1)
    return doc


def publish_short(
    pdir: Path,
    output_root: Path | None,
    *,
    partial_mp4: Path,
    plan: dict[str, Any],
    source_rev: str,
    qc: dict[str, Any],
    frames: int = 0,
    job_id: str | None = None,
    provider: str = "silent",
    source_provider: str | None = None,
    music_row: dict[str, Any] | None = None,
    related_title: str | None = None,
    warnings: list[str] | None = None,
    write_status: bool = True,
) -> dict[str, Any]:
    """Atomically publish a verified Short.

    Order:
    1. Verify `partial_mp4`.
    2. Atomic replace `projects/<pid>/short/short.mp4`.
    3. Write `projects/<pid>/short/short.txt`.
    4. Under `publish.folder_lock(folder)`, re-check ownership, `source_rev`, and `final.mp4`.
    5. Publish `output/<key>/short.mp4` via `fsutil.put_file()` + atomic `short.txt` + optional `state["short"]`.
    6. Write `projects/<pid>/short/status.json` (`state: "done"`) last.
    """
    pdir = Path(pdir)
    partial_mp4 = Path(partial_mp4)
    if not partial_mp4.is_file() or partial_mp4.stat().st_size <= 0:
        raise ShortError("short_publish_failed", f"Verified Short video is missing or empty: {partial_mp4.name}", retry="after_fix")

    txt = build_short_txt(pdir, plan, music_row=music_row, related_title=related_title)
    try:
        proj_mp4, proj_txt = _write_project_short_files(pdir, partial_mp4, txt)
    except OSError as exc:
        raise ShortError("short_publish_failed", f"Failed to write project Short files: {exc}", retry="later") from exc

    published = False
    folder_str: str | None = None
    entry = short_state_entry(plan, source_rev, qc)

    if output_root is not None:
        out_root = Path(output_root)
        f, now_rev = current_export_facts(pdir)
        if not f.eligible:
            raise ShortError("short_not_published", f"Project is not eligible for output publication: {f.skip_reason}")
        if now_rev != source_rev:
            raise ShortError("short_publish_failed", "Main export revision changed while Short was rendering; refusing stale publish.", retry="after_fix")
        folder = folder_of(out_root, f.key)
        folder_str = str(folder)
        try:
            with output_publish.folder_lock(folder):
                state = output_publish.read_state(folder)
                if state is None:
                    raise ShortError("short_not_published", "Output folder state.json does not exist yet.")
                if state.get("project") != pdir.name:
                    raise ShortError(
                        "short_output_owner",
                        f"Output folder is owned by {state.get('project')!r}, not {pdir.name!r}.",
                        retry="no",
                    )
                f2, now_rev2 = current_export_facts(pdir)
                if now_rev2 != source_rev:
                    raise ShortError("short_publish_failed", "Main export revision changed before publication.", retry="after_fix")
                exp_part = (state.get("parts") or {}).get("export") or {}
                if exp_part.get("rev") != source_rev or exp_part.get("out_of_date"):
                    raise ShortError("short_not_published", "Published export in output/ does not match this Short's source_rev.")
                if not final_matches_export(f2, folder):
                    raise ShortError("short_not_published", "Published final.mp4 is missing or does not match the project export.")

                fsutil.put_file(proj_mp4, folder / SHORT_VIDEO, link=True)
                fsutil.write_text(folder / SHORT_TEXT, txt)
                state["short"] = entry
                fsutil.write_json(folder / STATE_FILE, state)
                published = True
        except ShortError:
            raise
        except OSError as exc:
            raise ShortError("short_publish_failed", f"Failed to publish Short into output folder: {exc}", retry="later") from exc

    status_doc = None
    if write_status:
        status_doc = _write_status_done(
            pdir,
            source_rev=source_rev,
            job_id=job_id,
            provider=provider,
            source_provider=source_provider,
            plan=plan,
            music_row=music_row,
            qc=qc,
            frames=frames,
            warnings=warnings,
            published=published,
        )

    return {
        "published": published,
        "folder": folder_str,
        "video": SHORT_VIDEO,
        "text": SHORT_TEXT,
        "project_video": str(proj_mp4),
        "project_text": str(proj_txt),
        "short_entry": entry,
        "status": status_doc,
    }


def sync_short_if_current(pdir: Path, folder: Path, state: dict[str, Any]) -> list[str]:
    """Restore an existing, current Short into `folder` during `bti output` rebuilds.

    Never creates a new Short and never touches `final.mp4`.
    """
    pdir = Path(pdir)
    folder = Path(folder)
    if state.get("project") != pdir.name:
        return []
    exp_part = (state.get("parts") or {}).get("export") or {}
    exp_rev = exp_part.get("rev")
    if not exp_rev or exp_part.get("out_of_date"):
        return []
    sdir = short_dir(pdir)
    status = fsutil.read_json(sdir / "status.json")
    if not isinstance(status, dict) or status.get("state") != "done" or status.get("source_rev") != exp_rev:
        return []
    proj_mp4 = sdir / SHORT_VIDEO
    proj_txt = sdir / SHORT_TEXT
    if not proj_mp4.is_file() or proj_mp4.stat().st_size <= 0:
        return []
    written: list[str] = []
    try:
        how = fsutil.put_file(proj_mp4, folder / SHORT_VIDEO, link=True)
        if how != "same":
            written.append(SHORT_VIDEO)
        if proj_txt.is_file():
            if fsutil.write_text(folder / SHORT_TEXT, proj_txt.read_text(encoding="utf-8")):
                written.append(SHORT_TEXT)
        is_v2 = status.get("format") == FORMAT
        entry: dict[str, Any] = {
            "schema": SCHEMA if is_v2 else "bti.short/1",
            "source_rev": exp_rev,
            "video": SHORT_VIDEO,
            "text": SHORT_TEXT,
            "duration": round(float(status.get("duration") or 0.0), 3),
            "width": int(status.get("width") or 1080),
            "height": int(status.get("height") or 1920),
        }
        if is_v2:
            entry["format"] = FORMAT
            if status.get("title"):
                entry["title"] = str(status["title"])
            if status.get("cards") is not None:
                entry["cards"] = int(status["cards"])
        state["short"] = entry
    except OSError as exc:
        log.warning("short: failed to restore Short for %s during output sync: %s", pdir.name, exc)
    return written


def preserved_short_entry(folder: Path, prev: dict[str, Any] | None, takeover: bool, pid: str, exp_rev: str | None, exp_out_of_date: bool) -> dict[str, Any] | None:
    """Return `prev["short"]` when owner, `source_rev`, and file still match; otherwise None."""
    if takeover or not isinstance(prev, dict) or prev.get("project") != pid:
        return None
    if not exp_rev or exp_out_of_date:
        return None
    entry = prev.get("short")
    if not isinstance(entry, dict) or entry.get("source_rev") != exp_rev:
        return None
    if not (Path(folder) / SHORT_VIDEO).is_file():
        return None
    return dict(entry)
