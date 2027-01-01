from __future__ import annotations

import copy
import json
import math
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bti.script.store import Beat, Fact, NChapter, Narration, Outline, save_narration, save_outline, write_json_atomic

FIXTURE_V2_PATH = Path(__file__).parent / "fixtures" / "hunters_v2_a.json"


@pytest.fixture
def hunters_v2_a() -> dict:
    return copy.deepcopy(json.loads(FIXTURE_V2_PATH.read_text(encoding="utf-8")))


@pytest.fixture
def hunters_outline() -> Outline:
    return Outline(
        thesis="Bruegel built a winter world in layers of work and stillness.",
        facts=[
            Fact(id="f02", claim="This painting belongs to a set of panels showing the seasons.", certainty="established"),
            Fact(id="f09", claim="Villagers tend a fire outside the inn, singeing a pig over straw flames.", certainty="established"),
            Fact(id="f13", claim="Three hunters walk downhill past bare trees carrying a single fox.", certainty="established"),
            Fact(id="f15", claim="A pack of hunting hounds walks beside them; one black hound turns its head toward the viewer.", certainty="established"),
            Fact(
                id="f16",
                claim="Scans from the Inside Bruegel project revealed the closest hunter leaning forward was added late.",
                certainty="established",
            ),
            Fact(id="f17", claim="On the frozen pond below, a couple stands holding hands on the ice.", certainty="established"),
            Fact(id="f24", claim="Nicolaes Jongelinck ordered the set of seasons paintings.", certainty="established"),
            Fact(id="f27", claim="A wide snow-covered valley stretches downhill from the foreground ridge toward the frozen ponds.", certainty="established"),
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
                    Beat(id="b0009", text="Beside the inn on the left, villagers gather around an open fire.", facts=["f09"]),
                    Beat(id="b0010", text="Smoke curls into the cold air as they prepare food for winter.", facts=["f09"]),
                    Beat(id="b0011", text="A man holds burning straw close to the flames to singe a pig on a bench.", facts=["f09"]),
                    Beat(id="b0013", text="The inn sign hangs crooked overhead while the outdoor work continues.", facts=["f09"]),
                    Beat(id="b0015", text="Three hunters trudge down the ridge with only one fox slung over a spear.", facts=["f13"]),
                    Beat(id="b0018", text="Their tired hounds trot along the snow-packed slope beside them.", facts=["f15"]),
                    Beat(id="b0019", text="One black hound in the foreground glances back toward the viewer.", facts=["f15"]),
                    Beat(id="b0020", text="Farther down the hill, skaters glide across the ponds and a couple holds hands.", facts=["f17"]),
                    Beat(id="b0033", text="The wide valley opens below the ridge into a quiet winter panorama.", facts=["f27"]),
                ],
            )
        ],
    )


def make_painting(path: Path, width: int = 3840, height: int = 2733, *, dark: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    if dark:
        r = np.clip(6.0 + 10.0 * np.sin(xx / 180.0) ** 2, 0, 255)
        g = np.clip(5.0 + 8.0 * np.cos(yy / 180.0) ** 2, 0, 255)
        b = np.clip(7.0 + 6.0 * np.sin((xx + yy) / 260.0) ** 2, 0, 255)
    else:
        r = np.clip(185.0 - 85.0 * (yy / height) + 28.0 * np.sin(xx / 140.0), 0, 255)
        g = np.clip(195.0 - 75.0 * (yy / height) + 22.0 * np.cos(yy / 160.0), 0, 255)
        b = np.clip(210.0 - 65.0 * (yy / height), 0, 255)
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    Image.fromarray(rgb, mode="RGB").save(path, format="JPEG", quality=90)


def make_synth_wav(
    path: Path,
    duration_s: float = 56.0,
    *,
    sr: int = 16000,
    freq: float = 220.0,
    swell_center_s: float | None = None,
    swell_gain_db: float = 0.0,
    base_amp: float = 0.14,
) -> None:
    """Write a clean harmonic synthetic WAV with an optional smooth Gaussian swell (offline & fast)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (
        0.55 * np.sin(2.0 * math.pi * freq * t)
        + 0.30 * np.sin(2.0 * math.pi * freq * 1.25 * t)
        + 0.15 * np.sin(2.0 * math.pi * freq * 1.5 * t)
    )
    env = np.full(n, base_amp, dtype=np.float32)
    if swell_center_s is not None and swell_gain_db != 0.0:
        gain_lin = 10.0 ** (swell_gain_db / 20.0)
        bump = np.exp(-0.5 * ((t - swell_center_s) / 4.5) ** 2)
        env = base_amp * (1.0 + (gain_lin - 1.0) * bump)
    pcm = np.clip(sig * env * 32767.0, -32767.0, 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        stereo = np.stack([pcm, pcm], axis=-1).reshape(-1)
        wf.writeframes(stereo.tobytes())


def make_music_library(music_dir: Path) -> Path:
    """Create a tiny offline classical library with one flat track and one swelling track."""
    music_dir.mkdir(parents=True, exist_ok=True)
    flat_wav = music_dir / "flat_sarabande.wav"
    swell_wav = music_dir / "swell_adagio.wav"
    cc_by_wav = music_dir / "excluded_ccby.wav"

    make_synth_wav(flat_wav, duration_s=55.0, freq=196.0, swell_center_s=20.0, swell_gain_db=-3.0, base_amp=0.18)
    make_synth_wav(swell_wav, duration_s=62.0, freq=261.63, swell_center_s=36.0, swell_gain_db=8.5, base_amp=0.10)
    make_synth_wav(cc_by_wav, duration_s=62.0, freq=329.63, swell_center_s=36.0, swell_gain_db=10.0, base_amp=0.10)

    rows = [
        {
            "id": "flat01",
            "title": "Flat Sarabande",
            "work": "Suite No. 1",
            "composer": "J. S. Bach",
            "file": flat_wav.name,
            "license": "CC0",
            "duration": 55.0,
            "hidden": False,
        },
        {
            "id": "swell01",
            "title": "Swelling Adagio",
            "work": "Adagio in C",
            "composer": "W. A. Mozart",
            "file": swell_wav.name,
            "license": "Public domain",
            "duration": 62.0,
            "hidden": False,
        },
        {
            "id": "ccby01",
            "title": "Excluded CC-BY Piece",
            "work": "Other Work",
            "composer": "Unknown",
            "file": cc_by_wav.name,
            "license": "CC-BY-4.0",
            "duration": 62.0,
            "hidden": False,
        },
    ]
    write_json_atomic(music_dir / "library.json", rows, levels=1)
    return music_dir


@pytest.fixture
def short_project(tmp_path: Path, hunters_outline: Outline, hunters_narration: Narration) -> Path:
    pdir = tmp_path / "hunters-v5"
    pdir.mkdir(parents=True)
    media_dir = pdir / "media"
    make_painting(media_dir / "hunters_snow.jpg", 3840, 2733)

    save_outline(pdir, hunters_outline)
    save_narration(pdir, hunters_narration)

    def reg(x0, y0, x1, y1, label):
        return {
            "x": round(0.5 * (x0 + x1) * 3840),
            "y": round(0.5 * (y0 + y1) * 2733),
            "rx": round(0.5 * (x1 - x0) * 3840),
            "ry": round(0.5 * (y1 - y0) * 2733),
            "label": label,
        }

    picks = {
        "schema": "bti.picks/1",
        "main_asset": "main",
        "assets": {
            "main": {
                "file": "media/hunters_snow.jpg",
                "kind": "image",
                "width": 3840,
                "height": 2733,
                "regions": {
                    "HILLSIDE_AND_VALLEY": reg(0.02, 0.04, 0.98, 0.96, "snow-covered hillside and distant valley"),
                    "HUNTERS_AND_TREES": reg(0.16, 0.25, 0.48, 0.92, "three hunters passing bare dark trees"),
                    "HOUND_AND_HUNTERS": reg(0.05, 0.10, 0.45, 0.95, "pack of hounds walking beside hunters"),
                    "FIRST_HUNTER_FOX": reg(0.22, 0.42, 0.35, 0.72, "single fox carried over hunter shoulder"),
                    "BLACK_HOUND": reg(0.06, 0.68, 0.20, 0.96, "black hound glancing toward the viewer"),
                    "SECOND_HUNTER_HEAD": reg(0.24, 0.40, 0.28, 0.48, "head of the second hunter"),
                    "FIRE_VILLAGERS": reg(0.01, 0.32, 0.20, 0.78, "villagers tending fire outside the inn"),
                    "UPPER_POND": reg(0.60, 0.20, 0.92, 0.92, "frozen upper pond with skaters"),
                    "POND_COUPLE": reg(0.77, 0.43, 0.88, 0.70, "couple holding hands on the ice"),
                    "WINTER_FIGURES_WIDE": reg(0.02, 0.05, 0.98, 0.95, "full winter scene with ridge and ponds"),
                },
            }
        },
        "beats": {},
        "approval": {"approved": True, "sha1": "test"},
    }
    write_json_atomic(pdir / "picks.json", picks, levels=1)

    visual = {
        "schema": "bti.visual/1",
        "heads": ["SECOND_HUNTER_HEAD"],
        "wanted": [],
    }
    write_json_atomic(pdir / "visual.json", visual, levels=1)
    return pdir


def resolve_test_tools():
    from bti.export.render import Tools

    ff = shutil.which("ffmpeg")
    fp = shutil.which("ffprobe")
    if not ff or not fp:
        alt = Path("/opt/homebrew/opt/ffmpeg-full/bin")
        if (alt / "ffmpeg").is_file() and (alt / "ffprobe").is_file():
            ff = str(alt / "ffmpeg")
            fp = str(alt / "ffprobe")
    if not ff or not fp:
        pytest.skip("ffmpeg/ffprobe not available")
    return Tools(ffmpeg=[ff], ffprobe=[fp])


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
    """Create a fresh export (matching `export_run.stale_reason() is None`) + published `output/` folder."""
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
