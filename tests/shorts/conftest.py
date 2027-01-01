from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bti.script.store import Beat, Fact, NChapter, Narration, Outline, save_narration, save_outline, write_json_atomic

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "hunters_option_a.json"


@pytest.fixture
def option_a() -> dict:
    return copy.deepcopy(json.loads(FIXTURE_PATH.read_text(encoding="utf-8")))


@pytest.fixture
def hunters_outline() -> Outline:
    return Outline(
        thesis="Bruegel built a winter world in layers.",
        facts=[
            Fact(id="f02", claim="This painting belongs to a set of panels showing the seasons.", certainty="established"),
            Fact(id="f13", claim="Three hunters walk downhill past four bare trees.", certainty="established"),
            Fact(
                id="f16",
                claim="Scans from the Inside Bruegel project revealed the closest hunter leaning forward was added late, painted over a tree trunk and finished snow.",
                certainty="established",
            ),
            Fact(id="f24", claim="Nicolaes Jongelinck ordered the set of seasons paintings.", certainty="established"),
        ],
    )


@pytest.fixture
def hunters_narration() -> Narration:
    return Narration(
        project="hunters-v5",
        title="The Hunters in the Snow",
        language="en",
        chapters=[
            NChapter(
                id="c01",
                role="cold_open",
                title="Opening",
                card=False,
                beats=[
                    Beat(id="b0001", text="Three hunters walk downhill past four bare trees in winter snow.", facts=["f13"]),
                    Beat(id="b0002", text="The Inside Bruegel project scanned the panel and found the closest hunter was added late over a tree trunk and finished snow.", facts=["f16"]),
                    Beat(id="b0003", text="The painting belongs to a set of the seasons ordered by Nicolaes Jongelinck.", facts=["f02", "f24"]),
                ],
            )
        ],
    )


def _make_painting(path: Path, width: int = 1920, height: int = 1366) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    r = np.clip(180.0 - 90.0 * (yy / height) + 30.0 * np.sin(xx / 90.0), 0, 255)
    g = np.clip(190.0 - 80.0 * (yy / height) + 20.0 * np.cos(yy / 110.0), 0, 255)
    b = np.clip(205.0 - 70.0 * (yy / height), 0, 255)
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    Image.fromarray(rgb, mode="RGB").save(path, format="JPEG", quality=92)


def _make_video(path: Path, duration_s: float = 4.0) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-nostdin",
            "-f", "lavfi", "-i", f"testsrc=size=640x360:rate=30:duration={duration_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
            str(path),
        ],
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


@pytest.fixture
def short_project(tmp_path: Path, hunters_outline: Outline, hunters_narration: Narration) -> Path:
    pdir = tmp_path / "hunters-v5"
    pdir.mkdir(parents=True)
    media_dir = pdir / "media"
    _make_painting(media_dir / "hunters_snow.jpg", 1920, 1366)
    has_video = _make_video(media_dir / "inside_bruegel_late.mp4", duration_s=18.0)
    if not has_video:
        (media_dir / "inside_bruegel_late.mp4").write_bytes(b"")

    save_outline(pdir, hunters_outline)
    save_narration(pdir, hunters_narration)

    def reg(x0, y0, x1, y1):
        return {
            "x": round(0.5 * (x0 + x1) * 1920),
            "y": round(0.5 * (y0 + y1) * 1366),
            "rx": round(0.5 * (x1 - x0) * 1920),
            "ry": round(0.5 * (y1 - y0) * 1366),
            "label": "region",
        }

    picks = {
        "schema": "bti.picks/1",
        "main_asset": "main",
        "assets": {
            "main": {
                "file": "media/hunters_snow.jpg",
                "kind": "image",
                "width": 1920,
                "height": 1366,
                "regions": {
                    "CLOSEST_HUNTER_TRACKS": reg(0.08, 0.35, 0.34, 0.88),
                    "SECOND_HUNTER_HEAD": reg(0.18, 0.42, 0.25, 0.50),
                    "HUNTERS_AND_TREES": reg(0.02, 0.12, 0.48, 0.90),
                    "HIGH_HILLSIDE_SWEEP": reg(0.32, 0.18, 0.96, 0.65),
                    "FROZEN_PONDS": reg(0.38, 0.46, 0.92, 0.86),
                    "CLOSING_WINTER_VALLEY": reg(0.02, 0.05, 0.98, 0.95),
                },
            },
            "inside_bruegel_late": {
                "file": "media/inside_bruegel_late.mp4",
                "kind": "video",
                "width": 640,
                "height": 360,
                "duration": 18.0,
            },
        },
        "beats": {},
        "approval": {"approved": True, "sha1": "test"},
    }
    write_json_atomic(pdir / "picks.json", picks, levels=1)

    visual = {
        "schema": "bti.visual/1",
        "heads": ["SECOND_HUNTER_HEAD"],
        "wanted": [],
        "animations": [
            {"id": "anim2", "status": "ready", "picture": "inside_bruegel_late"},
        ],
    }
    write_json_atomic(pdir / "visual.json", visual, levels=1)
    return pdir


def setup_fresh_published_export(
    pdir: Path,
    out_root: Path,
    *,
    key: str = "bruegel-the-hunters-in-the-snow",
    created: str = "2027-01-01T10:00:00+0000",
    short_requested: bool = True,
    allow_model: bool = True,
    allow_machine: bool = True,
) -> tuple[Path, str, Path]:
    """Create a genuinely fresh export (matching `export_run.stale_reason() is None`) + published `output/` folder."""
    from bti import auto as auto_mod
    from bti.editor.common import compute_rev, file_signature
    from bti.music.export import signature as music_signature
    from bti.output import fsutil
    from bti.output.paths import FINAL_VIDEO, STATE_FILE, folder_of
    from bti.shorts import publish as short_publish

    pid = pdir.name
    (pdir / "project.json").write_text(
        json.dumps({"id": pid, "title": "The Hunters in the Snow", "artist": "Bruegel", "year": "1565", "artwork_key": key, "created": created}),
        encoding="utf-8",
    )
    sb = {"schema": "bti.storyboard/1", "title": "The Hunters in the Snow", "audio": "audio/mix.m4a", "timing": "timing.json", "shots": [], "approvals": {"storyboard": {"rev": "r", "by": "human", "approved_at": created}}}
    write_json_atomic(pdir / "storyboard.json", sb, levels=1)
    audio = pdir / "audio" / "mix.m4a"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"FAKE_AUDIO_MIX")
    edir = pdir / "export"
    edir.mkdir(parents=True, exist_ok=True)
    video_src = edir / f"{pid}.mp4"
    video_src.write_bytes(b"MAIN_VIDEO_" + created.encode("utf-8"))
    (edir / "description.txt").write_text("desc", encoding="utf-8")
    (edir / "chapters.txt").write_text("00:00 Start", encoding="utf-8")
    manifest = {
        "schema": "bti.export/1",
        "pid": pid,
        "storyboard_rev": compute_rev(sb),
        "audio_sig": file_signature(audio),
        "music_sig": music_signature(pdir),
        "created": created,
        "report_status": "ok",
        "files": {"video": video_src.name, "description": "description.txt", "chapters": "chapters.txt"},
        "duration": 531.6,
        "frames": 15948,
        "fps": 30,
        "width": 1920,
        "chapters": 1,
        "short_requested": short_requested,
    }
    (edir / "export.json").write_text(json.dumps(manifest), encoding="utf-8")
    auto_doc = auto_mod.default_doc()
    auto_doc["enabled"] = True
    auto_doc["spend"] = {"model": allow_model, "machine_time": allow_machine, "paid": False}
    (pdir / "auto.json").write_text(json.dumps(auto_doc), encoding="utf-8")

    _f, rev = short_publish.current_export_facts(pdir)
    assert rev is not None
    folder = folder_of(out_root, key)
    folder.mkdir(parents=True, exist_ok=True)
    fsutil.put_file(video_src, folder / FINAL_VIDEO, link=True)
    fsutil.write_json(folder / STATE_FILE, {
        "schema": "bti.output/1",
        "key": key,
        "project": pid,
        "project_created": created,
        "parts": {"export": {"rev": rev, "out_of_date": False, "files": [FINAL_VIDEO]}},
        "revisions": {"export": rev},
        "warnings": [],
        "runs": [{"project": pid, "writes": 1}],
    })
    return folder, rev, folder / FINAL_VIDEO
