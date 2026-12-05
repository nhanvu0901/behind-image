"""Numbers of the export that depend on the machine. They come from `config/server.json` (written by CORE; one block per
platform, "windows" and "default"); a missing file or key falls back to the defaults below, so the module works without it."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config" / "server.json"
AMF_VIDEO_ARGS = (
    "-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "14", "-qp_p", "16",
    "-pix_fmt", "yuv420p", "-g", "60",
)
_PROBE_LOCK = threading.Lock()


@dataclass(frozen=True)
class Settings:
    render_threads: int = 4          # `--threads` of the engine (0 = automatic)
    part_seconds: float = 60.0       # target length of one render part
    render_speed: float = 2.0        # minutes of compute per minute of video (measured on the server, W1)
    fps: int = 30
    width: int = 1920
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    language: str = "eng"            # language tag of the audio track (the narration is English)
    encoder: str | None = None       # None = select based on FFmpeg and the GPU


def load_settings(path: Path | None = None, platform: str | None = None) -> Settings:
    """`platform` is "windows" or "default" (None: by `os.name`). Unknown or invalid values are ignored."""
    path = Path(path) if path else CONFIG_PATH
    block: dict = {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            plat = platform or ("windows" if os.name == "nt" else "default")
            b = doc.get(plat)
            if not isinstance(b, dict):
                b = doc.get("default")
            block = b if isinstance(b, dict) else {}
    except (OSError, ValueError):
        block = {}
    d = Settings()
    kw = {}
    th = block.get("render_threads")
    if isinstance(th, int) and not isinstance(th, bool) and 0 <= th <= 64:
        kw["render_threads"] = th
    ps = block.get("part_seconds", block.get("part_length"))
    if isinstance(ps, (int, float)) and not isinstance(ps, bool) and 30 <= ps <= 1200:
        kw["part_seconds"] = float(ps)
    sp = block.get("render_speed")
    if isinstance(sp, (int, float)) and not isinstance(sp, bool) and 0.1 <= sp <= 20:
        kw["render_speed"] = float(sp)
    for k in ("ffmpeg", "ffprobe", "language"):
        v = block.get(k)
        if isinstance(v, str) and v.strip():
            kw[k] = v.strip()
    if block.get("encoder") in ("amf", "x264"):
        kw["encoder"] = block["encoder"]
    return Settings(**{**d.__dict__, **kw})


@cache
def _amf_unavailable(ffmpeg: str) -> str | None:
    """The failure reason, or None after a successful one-frame encode."""
    def run(*args):
        return subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", *args],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=10, encoding="utf-8", errors="replace",
        )

    try:
        encoders = run("-encoders")
        if encoders.returncode:
            return f"ffmpeg -encoders exited with code {encoders.returncode}"
        if not re.search(r"^\s*V\S*\s+h264_amf(?:\s|$)", encoders.stdout, re.MULTILINE):
            return "ffmpeg does not list h264_amf"
        trial = run("-v", "error", "-f", "lavfi", "-i", "color=size=1920x1080:rate=30",
                    "-frames:v", "1", *AMF_VIDEO_ARGS, "-abort_on", "empty_output", "-f", "null", "-")
        if trial.returncode:
            detail = next((line.strip() for line in trial.stderr.splitlines() if line.strip()), "")
            return f"h264_amf test encode failed (exit {trial.returncode}): {detail[:200]}".rstrip(": ")
    except OSError as exc:
        return f"ffmpeg could not start ({type(exc).__name__})"
    except subprocess.TimeoutExpired:
        return "ffmpeg timed out while checking h264_amf"
    return None


def select_encoder(settings: Settings) -> tuple[str, str | None]:
    """Resolve the export encoder and explain any fallback."""
    if settings.encoder == "x264":
        return "x264", None
    with _PROBE_LOCK:
        reason = _amf_unavailable(settings.ffmpeg)
    return ("x264", reason) if reason else ("amf", None)
