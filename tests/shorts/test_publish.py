"""Stage 2 tests for `bti.short/2` atomic publication, `short.txt`, ownership, rebuild sync, and final.mp4 preservation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from bti.output import facts as F, fsutil, publish as output_publish
from bti.output.paths import FINAL_VIDEO, SHORT_TEXT, SHORT_VIDEO, STATE_FILE, folder_of
from bti.shorts import ShortError, publish as short_publish


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _setup_published_export(
    pdir: Path,
    out_root: Path,
    *,
    key: str = "bruegel-the-hunters-in-the-snow",
    created: str = "2027-01-01T10:00:00+0000",
    pid: str | None = None,
) -> tuple[Path, str, Path]:
    pid = pid or pdir.name
    (pdir / "project.json").write_text(
        json.dumps({"id": pid, "title": "The Hunters in the Snow", "artist": "Bruegel", "year": "1565", "artwork_key": key, "created": created}),
        encoding="utf-8",
    )
    edir = pdir / "export"
    edir.mkdir(parents=True, exist_ok=True)
    video_src = edir / f"{pid}.mp4"
    video_src.write_bytes(b"MAIN_VIDEO_BYTES_" + created.encode("utf-8"))
    (edir / "description.txt").write_text("desc", encoding="utf-8")
    (edir / "chapters.txt").write_text("00:00 Start", encoding="utf-8")
    manifest = {
        "schema": "bti.export/1",
        "pid": pid,
        "storyboard_rev": "sb_rev_1",
        "audio_sig": "audio_sig_1",
        "created": created,
        "report_status": "ok",
        "files": {"video": f"{pid}.mp4", "description": "description.txt", "chapters": "chapters.txt"},
        "duration": 531.6,
        "frames": 15948,
        "fps": 30,
        "width": 1920,
        "chapters": 1,
        "short_requested": True,
    }
    (edir / "export.json").write_text(json.dumps(manifest), encoding="utf-8")
    (pdir / "title.json").write_text(
        json.dumps({
            "schema": "bti.title/1",
            "chosen": {"text": "Approved Title", "by": "human", "at": created, "source": "person", "option": None},
            "youtube_title": {"text": "The Hidden World Inside a Medieval Winter Painting", "by": "human", "at": created, "source": "person", "option": 1},
            "candidates": [],
            "history": [],
        }),
        encoding="utf-8",
    )

    _f, rev = short_publish.current_export_facts(pdir)
    assert rev is not None
    folder = folder_of(out_root, key)
    folder.mkdir(parents=True, exist_ok=True)
    fsutil.put_file(video_src, folder / FINAL_VIDEO, link=True)
    state = {
        "schema": "bti.output/1",
        "key": key,
        "project": pid,
        "project_created": created,
        "parts": {"export": {"rev": rev, "out_of_date": False, "files": [FINAL_VIDEO]}},
        "revisions": {"export": rev},
        "warnings": [],
        "runs": [{"project": pid, "writes": 1}],
    }
    fsutil.write_json(folder / STATE_FILE, state)
    return folder, rev, folder / FINAL_VIDEO


def test_published_short_is_unique_per_export_revision(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = _setup_published_export(short_project, out_root)
    final_hash = _sha(final_mp4)

    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"SHORT_V2")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    music_row = {"id": "swell01", "composer": "W. A. Mozart", "work": "Adagio in C", "title": "Swelling Adagio"}

    res = short_publish.publish_short(
        short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc, frames=960, music_row=music_row
    )
    assert res["published"] is True
    assert (folder / SHORT_VIDEO).read_bytes() == b"SHORT_V2"
    assert _sha(final_mp4) == final_hash

    txt = (folder / SHORT_TEXT).read_text(encoding="utf-8")
    assert "TITLE\nWhere Would You Step Into Bruegel's Winter?" in txt
    assert "DESCRIPTION\n" in txt
    assert "RELATED VIDEO\nThe Hidden World Inside a Medieval Winter Painting" in txt
    assert "PROJECT\nhunters-v5" in txt
    assert "COVER\n00:00.000" in txt or "COVER\n00:01.400" in txt
    assert "FORMAT\nSilent Story" in txt
    assert "MUSIC\nW. A. Mozart - Swelling Adagio" in txt
    assert "PUBLISHING\nSelect the main video as the Related Video in YouTube Studio before publishing." in txt
    assert "\nCTA\n" not in txt
    assert "THE FULL STORY" not in txt
    assert "None (voice only)" not in txt

    st = output_publish.read_state(folder)
    assert st["short"]["schema"] == "bti.short/2"
    assert st["short"]["format"] == "silent_story"
    assert st["short"]["cards"] == 11
    assert st["short"]["title"] == hunters_v2_a["title"]
    assert st["short"]["source_rev"] == rev
    assert st["short"]["video"] == SHORT_VIDEO
    assert st["short"]["width"] == 1080 and st["short"]["height"] == 1920
    assert sorted(p.name for p in folder.glob("short*")) == ["short.mp4", "short.txt"]

    proj_st = json.loads((short_project / "short" / "status.json").read_text(encoding="utf-8"))
    assert proj_st["provider"] == "silent"
    assert proj_st["format"] == "silent_story"
    assert proj_st["title"] == hunters_v2_a["title"]
    assert proj_st["cards"] == 11
    assert proj_st["music_id"] == "swell01"
    assert proj_st["music_title"] == "Swelling Adagio"
    assert proj_st["music_composer"] == "W. A. Mozart"

    # Re-publish same revision overwrites single short.mp4 + short.txt (never duplicates)
    partial.write_bytes(b"SHORT_V2_REPLACED")
    short_publish.publish_short(
        short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc, frames=960, music_row=music_row
    )
    assert sorted(p.name for p in folder.glob("short*")) == ["short.mp4", "short.txt"]
    assert (folder / SHORT_VIDEO).read_bytes() == b"SHORT_V2_REPLACED"
    assert _sha(final_mp4) == final_hash


def test_music_label_fallback_and_work_only(short_project: Path):
    assert short_publish.resolve_music_label(short_project, music_row=None) == "Classical recording"
    assert short_publish.resolve_music_label(short_project, music_row={}) == "Classical recording"
    assert short_publish.resolve_music_label(short_project, music_row={"composer": "J. S. Bach", "work": "Cello Suite"}) == "J. S. Bach - Cello Suite"
    assert short_publish.resolve_music_label(short_project, music_row={"composer": "Chopin", "work": "Op. 28", "title": "Prelude in E minor"}) == "Chopin - Prelude in E minor"


def test_ownership_refused_for_other_project(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = _setup_published_export(short_project, out_root)
    st = output_publish.read_state(folder)
    st["project"] = "other-project"
    fsutil.write_json(folder / STATE_FILE, st)

    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"SHORT_BYTES")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    with pytest.raises(ShortError) as ei:
        short_publish.publish_short(short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc)
    assert ei.value.code == "short_output_owner"
    assert not (folder / SHORT_VIDEO).exists()
    assert final_mp4.is_file()


def test_stale_revision_refused_before_publish(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, _rev, final_mp4 = _setup_published_export(short_project, out_root)
    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"STALE_SHORT")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    with pytest.raises(ShortError) as ei:
        short_publish.publish_short(short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev="old_rev_deadbeef", qc=qc)
    assert ei.value.code == "short_publish_failed"
    assert not (folder / SHORT_VIDEO).exists()
    assert final_mp4.is_file()


def test_takeover_purge_removes_short_files(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, rev, _final_mp4 = _setup_published_export(short_project, out_root)
    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"SHORT_TO_PURGE")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    short_publish.publish_short(short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc)
    assert (folder / SHORT_VIDEO).is_file() and (folder / SHORT_TEXT).is_file()

    output_publish.purge_content(folder)
    assert not (folder / SHORT_VIDEO).exists()
    assert not (folder / SHORT_TEXT).exists()
    assert not (folder / FINAL_VIDEO).exists()


def test_sync_short_if_current_restores_without_creating_new(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, rev, final_mp4 = _setup_published_export(short_project, out_root)
    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"SHORT_REBUILD")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    short_publish.publish_short(short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc, frames=960)

    # Simulate deleted output short files before rebuild
    (folder / SHORT_VIDEO).unlink()
    (folder / SHORT_TEXT).unlink()
    st = output_publish.read_state(folder)
    st.pop("short", None)

    written = short_publish.sync_short_if_current(short_project, folder, st)
    assert SHORT_VIDEO in written and SHORT_TEXT in written
    assert (folder / SHORT_VIDEO).read_bytes() == b"SHORT_REBUILD"
    assert st["short"]["source_rev"] == rev
    assert st["short"]["schema"] == "bti.short/2"
    assert st["short"]["format"] == "silent_story"
    assert st["short"]["cards"] == 11
    assert final_mp4.is_file()

    # Unchanged second call writes nothing
    assert short_publish.sync_short_if_current(short_project, folder, st) == []


def test_build_state_preserves_short_only_for_matching_owner_and_rev(short_project: Path, tmp_path: Path, hunters_v2_a: dict):
    out_root = tmp_path / "output"
    folder, rev, _final_mp4 = _setup_published_export(short_project, out_root)
    partial = tmp_path / "short.partial.mp4"
    partial.write_bytes(b"SHORT_KEEP")
    qc = {"ok": True, "width": 1080, "height": 1920, "duration": 32.0, "lufs": -14.0, "true_peak": -1.5}
    short_publish.publish_short(short_project, out_root, partial_mp4=partial, plan=hunters_v2_a, source_rev=rev, qc=qc)

    prev = output_publish.read_state(folder)
    f = F.collect(short_project)
    st_parts = {"export": {"rev": rev, "out_of_date": False, "video": {"file": FINAL_VIDEO}}}
    kept = output_publish._build_state(f, st_parts, prev, False, "2027-01-01T11:00:00+0000", "rebuild", "fp", [], None, {"changes": 0, "jobs": 0, "auto_runs": 0}, short_project, folder)
    assert kept["short"]["source_rev"] == rev

    # Takeover drops short
    dropped = output_publish._build_state(f, st_parts, prev, True, "2027-01-01T11:00:00+0000", "rebuild", "fp", [], None, {"changes": 0, "jobs": 0, "auto_runs": 0}, short_project, folder)
    assert "short" not in dropped

    # New export rev drops short
    st_parts_new = {"export": {"rev": "different_rev", "out_of_date": False, "video": {"file": FINAL_VIDEO}}}
    dropped_rev = output_publish._build_state(f, st_parts_new, prev, False, "2027-01-01T11:00:00+0000", "rebuild", "fp", [], None, {"changes": 0, "jobs": 0, "auto_runs": 0}, short_project, folder)
    assert "short" not in dropped_rev


def test_related_title_falls_back_to_approved_title(short_project: Path, hunters_v2_a: dict):
    (short_project / "title.json").write_text(
        json.dumps({
            "schema": "bti.title/1",
            "chosen": {"text": "Fallback Approved Title", "by": "human", "at": "2027-01-01T10:00:00+0000", "source": "person", "option": None},
            "candidates": [],
            "history": [],
        }),
        encoding="utf-8",
    )
    txt = short_publish.build_short_txt(short_project, hunters_v2_a)
    assert "RELATED VIDEO\nFallback Approved Title" in txt
    assert "FORMAT\nSilent Story" in txt
    assert "COVER\n00:01.400" in txt
    assert "\nCTA\n" not in txt
