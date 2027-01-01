"""Configuration of the voice stage: `config/voice.json` (the stage's own numbers), per-project settings, and the machine
paths read from `config/server.json` (written by CORE; one block per platform).

The voice worker's Python, reference WAV and aligner paths come from `config/server.json`. The script defaults to BTI's
bundled worker. The voice block needs Python and a reference WAV; `worker` can override the bundled script:

    {"windows": {"voice":   {"python": "...", "worker": "...", "reference": "...",
                             "exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7, "device": "cpu", "workers": 1, "threads_per_worker": 0},
                 "aligner": {"python": "...", "model_dir": "..."}},
     "default": {...}}
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VOICE_CONFIG = REPO_ROOT / "config" / "voice.json"
SERVER_CONFIG = REPO_ROOT / "config" / "server.json"
DEFAULT_VOICE_WORKER = Path(__file__).resolve().parent / "providers" / "_bti_chatterbox_worker.py"

TEMPO_KEYS = ("tempo",)
DEFAULT_TEMPO = 0.95
DEFAULT_TEMPO_RANGE = [0.85, 1.2]
# The two silences a project may set for itself (`voice/settings.json`, keys `lead` and `title`), in seconds: the silence before the first
# word and the silence that holds the channel-name beat. A project without its own value uses `silence.lead` / `silence.title`.
LEAD_RANGE = (0.2, 15.0)
TITLE_RANGE = (3.0, 30.0)
SILENCE_RANGES = {"lead": LEAD_RANGE, "title": TITLE_RANGE}
DEFAULT_SYNTH = {"exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7, "device": "cpu",
                 "workers": 1, "threads_per_worker": 0}

DEFAULT_AZURE_OMNI_VC = {
    "voice": "en-GB-Harry:MAI-Voice-2.1",
    "style": "audiobook",
    "styledegree": 0.65,
    "temperature": None,
    "timeout": 90,
    "tempo": 1.0,
    "chunk": {"min_chars": 160, "max_chars": 2400},
}

DEFAULT_PAUSE_EXTENSION = {
    "enabled": True,
    "sentence_min_s": 0.55,
    "beat_min_s": 0.85,
    "question_min_s": 1.00,
    "strong_min_s": 1.10,
    "chapter_min_s": 1.20,
    "silence_db": -42.0,
    "core_db": -52.0,
    "min_valley_ms": 120,
    "guard_ms": 50,
    "fade_ms": 12,
    "hf_guard_hz": 2500,
    "hf_guard_db": -45.0,
    "max_add_s": 1.5,
}
PAUSE_TIERS = frozenset({"sentence", "beat", "question", "strong", "chapter", "none"})
_PAUSE_FLOAT_RANGES = {
    "sentence_min_s": (0.0, 3.0),
    "beat_min_s": (0.0, 3.0),
    "question_min_s": (0.0, 3.0),
    "strong_min_s": (0.0, 3.0),
    "chapter_min_s": (0.0, 3.0),
    "max_add_s": (0.0, 3.0),
    "silence_db": (-100.0, -10.0),
    "core_db": (-100.0, -10.0),
    "hf_guard_db": (-100.0, -10.0),
}
_PAUSE_INT_RANGES = {
    "min_valley_ms": (40, 2000),
    "guard_ms": (10, 200),
    "fade_ms": (2, 50),
    "hf_guard_hz": (500, 12000),
}

_BUILTIN = {
    "silence": {"sentence": 0.50, "beat": 0.80, "chapter": 1.0, "card": 3.2, "card_length": 2.8, "title": 6.2, "lead": 0.35, "tail": 2.5},
    "intro": {"lead": 2.0, "title": 10.2},
    "new_project_tempo": DEFAULT_TEMPO,
    "tempo": DEFAULT_TEMPO, "tempo_range": list(DEFAULT_TEMPO_RANGE),
    "pad": {"enabled": True, "level_db": -24, "duck": 0.37, "chord_seconds": 10},
    "chunk": {"min_chars": 40, "max_chars": 280},
    "target_minutes": 18, "max_part_minutes": 25,
    "estimate": {"load_seconds": 120, "seconds_per_character": 0.55, "chars_per_audio_second": 15.0},
    "fade_ms": 8, "loudness": {"i": -15, "tp": -1.5, "lra": 11}, "aac_bitrate": "192k", "provider": "chatterbox",
    "azure_omni_vc": copy.deepcopy(DEFAULT_AZURE_OMNI_VC),
    "pronounce": {"enabled": True, "model": "agy:gemini-4-neon-low", "timeout": 120},
    "aligner": {"provider": "auto", "model_en": "small.en", "model": "small", "margin": 0.15, "match_floor": 0.6},
    "pause_extension": copy.deepcopy(DEFAULT_PAUSE_EXTENSION),
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_voice_config(path: Path | None = None, override: dict | None = None) -> dict:
    """`config/voice.json` over the built-in defaults, then `override` (tests). A missing or unreadable file means defaults."""
    cfg = copy.deepcopy(_BUILTIN)
    p = Path(path) if path else VOICE_CONFIG
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg = _merge(cfg, data)
    except (OSError, ValueError):
        pass
    return _merge(cfg, override or {}) if override else cfg


def platform_block() -> str:
    return "windows" if sys.platform == "win32" else "default"


def load_server_config(path: Path | None = None) -> dict:
    """The block of `config/server.json` for this platform ({} when the file or the block is missing)."""
    p = Path(path) if path else SERVER_CONFIG
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    block = data.get(platform_block())
    if not isinstance(block, dict):
        block = data.get("default") if isinstance(data.get("default"), dict) else {}
    return block


def _first(d: dict, names: tuple[str, ...]):
    for n in names:
        if d.get(n) not in (None, ""):
            return d[n]
    return None


def voice_worker(server: dict) -> dict | None:
    """Resolve the Chatterbox launch settings, or return None when Python or the reference WAV is unconfigured."""
    v = _first(server or {}, ("voice", "comic_voice", "voice_worker"))
    if not isinstance(v, dict):
        return None
    python = _first(v, ("python", "venv_python"))
    worker = _first(v, ("worker", "worker_script")) or DEFAULT_VOICE_WORKER
    ref = _first(v, ("reference", "reference_voice", "ref"))
    if not (python and ref):
        return None
    out = {"python": str(python), "worker": str(worker), "reference": str(ref)}
    for k, dflt in DEFAULT_SYNTH.items():
        out[k] = v.get(k, dflt)
    return out


def aligner_config(server: dict) -> dict | None:
    """The aligner as `{python, model_dir}` or None when it is not installed on this machine."""
    a = _first(server or {}, ("aligner", "align"))
    if not isinstance(a, dict):
        return None
    python = _first(a, ("python", "venv_python"))
    if not python:
        return None
    return {"python": str(python), "model_dir": str(_first(a, ("model_dir", "cache", "model_cache")) or ""),
            "model": str(a.get("model") or "")}


# ---------------------------------------------------------------- per-project settings
def clamp_tempo(v, cfg: dict) -> float:
    lo, hi = cfg.get("tempo_range", DEFAULT_TEMPO_RANGE)
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = cfg.get("tempo", DEFAULT_TEMPO)
    if x != x:
        x = cfg.get("tempo", DEFAULT_TEMPO)
    return round(min(max(x, lo), hi), 3)


def _in_range(v, rng) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and rng[0] <= v <= rng[1]


def silence_settings(saved: dict | None, cfg: dict) -> dict:
    """The two per-project silences in force: `{"lead", "title", "own": {"lead": bool, "title": bool}, "default": {"lead", "title"},
    "intro": {"lead", "title"}}`. A project's own value (a number in its range) wins; otherwise the value is `silence.lead` /
    `silence.title` of the voice config, exactly as before the project could choose, so a project that never set one keeps its
    timing and its `assemble_sig`. `intro` is what a project the app creates gets written at creation."""
    s = saved if isinstance(saved, dict) else {}
    out: dict = {"own": {}, "default": {}, "intro": {}}
    for k, rng in SILENCE_RANGES.items():
        dflt = float(cfg["silence"][k])
        own = _in_range(s.get(k), rng)
        out[k] = float(s[k]) if own else dflt
        out["own"][k] = own
        out["default"][k] = dflt
        out["intro"][k] = float((cfg.get("intro") or {}).get(k, dflt))
    return out


def silenced(cfg: dict, saved: dict | None) -> dict:
    """`cfg` with the project's own `lead` and `title` in `silence` (the same object when the project has none)."""
    sil = silence_settings(saved, cfg)
    if not any(sil["own"].values()):
        return cfg
    out = dict(cfg)
    out["silence"] = {**cfg["silence"], "lead": sil["lead"], "title": sil["title"]}
    return out


def azure_omni_vc_config(cfg: dict | None) -> dict:
    """Normalized `azure_omni_vc` settings from `cfg` over built-in defaults."""
    raw = (cfg or {}).get("azure_omni_vc")
    merged = _merge(DEFAULT_AZURE_OMNI_VC, raw if isinstance(raw, dict) else {})
    chunk = merged.get("chunk") if isinstance(merged.get("chunk"), dict) else {}
    style_raw = merged.get("style")
    if style_raw is None:
        style: str | None = None
    else:
        s = str(style_raw).strip()
        style = s or None
    deg_raw = merged.get("styledegree")
    if deg_raw is None:
        styledegree: float | None = None
    elif isinstance(deg_raw, bool):
        styledegree = float(DEFAULT_AZURE_OMNI_VC["styledegree"])
    else:
        try:
            deg_f = float(deg_raw)
            if deg_f != deg_f:
                deg_f = float(DEFAULT_AZURE_OMNI_VC["styledegree"])
            styledegree = round(min(max(deg_f, 0.01), 2.0), 4)
        except (TypeError, ValueError):
            styledegree = float(DEFAULT_AZURE_OMNI_VC["styledegree"])
    temp_raw = merged.get("temperature")
    temp = None if temp_raw is None else float(temp_raw)
    return {
        "voice": str(merged.get("voice") or DEFAULT_AZURE_OMNI_VC["voice"]),
        "style": style,
        "styledegree": styledegree,
        "temperature": temp,
        "timeout": float(merged.get("timeout") or DEFAULT_AZURE_OMNI_VC["timeout"]),
        "tempo": float(merged.get("tempo", DEFAULT_AZURE_OMNI_VC["tempo"])),
        "chunk": {
            "min_chars": int(chunk.get("min_chars", DEFAULT_AZURE_OMNI_VC["chunk"]["min_chars"])),
            "max_chars": int(chunk.get("max_chars", DEFAULT_AZURE_OMNI_VC["chunk"]["max_chars"])),
        },
    }


def provider_chunk_bounds(cfg: dict | None, provider_name: str = "chatterbox") -> tuple[int, int]:
    """Return `(min_chars, max_chars)` chunk bounds for the given voice provider."""
    if provider_name == "azure_omni_vc":
        ch = azure_omni_vc_config(cfg)["chunk"]
        return int(ch["min_chars"]), int(ch["max_chars"])
    ch = (cfg or {}).get("chunk") or _BUILTIN["chunk"]
    return int(ch["min_chars"]), int(ch["max_chars"])


def provider_tempo(saved: dict | None, cfg: dict | None, provider_name: str = "chatterbox") -> float:
    """Return effective assembly tempo for `provider_name`.

    `azure_omni_vc` always uses its configured tempo (default `1.0`) because MAI-Voice-2.1 (Harry)
    already speaks at a natural master pace. Other providers use the project's saved tempo.
    """
    eff_cfg = cfg or _BUILTIN
    if provider_name == "azure_omni_vc":
        return clamp_tempo(azure_omni_vc_config(eff_cfg)["tempo"], eff_cfg)
    return project_settings(saved, eff_cfg)["tempo"]


def _clamp_pause_extension(raw: dict | None, base: dict | None = None) -> dict:
    out = copy.deepcopy(DEFAULT_PAUSE_EXTENSION)
    for src in (base, raw):
        if not isinstance(src, dict):
            continue
        for k, v in src.items():
            if k == "enabled":
                if isinstance(v, bool):
                    out[k] = v
            elif k in _PAUSE_FLOAT_RANGES:
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                    lo, hi = _PAUSE_FLOAT_RANGES[k]
                    out[k] = round(min(max(float(v), lo), hi), 4)
            elif k in _PAUSE_INT_RANGES:
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                    lo, hi = _PAUSE_INT_RANGES[k]
                    out[k] = int(round(min(max(float(v), float(lo)), float(hi))))
    return out


def _clean_pause_overrides(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            continue
        bid = k.strip()
        if isinstance(v, str) and v in PAUSE_TIERS:
            out[bid] = v
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0.0 <= float(v) <= 3.0:
            out[bid] = round(float(v), 4)
    return out


def validate_pause_extension(raw: object) -> dict:
    """Validate a user-supplied `pause_extension` dict (strict: rejects unknown keys, bad types, or out-of-range numbers)."""
    if not isinstance(raw, dict):
        raise ValueError("pause_extension must be an object")
    out: dict = {}
    for k, v in raw.items():
        if k == "enabled":
            if not isinstance(v, bool):
                raise ValueError("pause_extension.enabled must be true or false")
            out[k] = v
        elif k in _PAUSE_FLOAT_RANGES:
            lo, hi = _PAUSE_FLOAT_RANGES[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= float(v) <= hi:
                raise ValueError(f"pause_extension.{k} must be a number between {lo} and {hi}")
            out[k] = round(float(v), 4)
        elif k in _PAUSE_INT_RANGES:
            lo, hi = _PAUSE_INT_RANGES[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= float(v) <= hi:
                raise ValueError(f"pause_extension.{k} must be a number between {lo} and {hi}")
            out[k] = int(round(float(v)))
        else:
            raise ValueError(f"unknown pause_extension key: {k}")
    return out


def validate_pause_overrides(raw: object) -> dict:
    """Validate a user-supplied `pause_overrides` dict `{beat_id: tier_or_seconds}`."""
    if not isinstance(raw, dict):
        raise ValueError("pause_overrides must be an object")
    out: dict = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip() or len(k.strip()) > 64:
            raise ValueError("each pause_overrides key must be a non-empty beat id")
        bid = k.strip()
        if isinstance(v, str) and v in PAUSE_TIERS:
            out[bid] = v
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0.0 <= float(v) <= 3.0:
            out[bid] = round(float(v), 4)
        else:
            raise ValueError(
                f"pause_overrides.{bid} must be one of {sorted(PAUSE_TIERS)} or a number between 0.0 and 3.0"
            )
    return out


def pause_settings(cfg: dict | None, saved: dict | None) -> tuple[dict, dict]:
    """Effective `(pause_cfg, pause_overrides)` from global voice config and per-project saved settings."""
    base = (cfg or {}).get("pause_extension")
    s = saved if isinstance(saved, dict) else {}
    pause_cfg = _clamp_pause_extension(s.get("pause_extension"), base if isinstance(base, dict) else None)
    pause_overrides = _clean_pause_overrides(s.get("pause_overrides"))
    return pause_cfg, pause_overrides


def project_settings(saved: dict | None, cfg: dict) -> dict:
    """What the owner can change per project: `tempo` and `pad` (on/off). Everything else is in config files."""
    s = saved if isinstance(saved, dict) else {}
    pad = s.get("pad")
    return {"tempo": clamp_tempo(s.get("tempo", cfg.get("tempo", DEFAULT_TEMPO)), cfg),
            "pad": bool(cfg["pad"].get("enabled", True)) if not isinstance(pad, bool) else pad}
