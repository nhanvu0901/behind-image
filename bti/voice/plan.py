"""The plan of a voice run: the chunks of the narration as it is NOW, the settings, and the signatures that say what is fresh."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from bti.script import store
from bti.script.limits import END_SCREEN_HOLD_S

from . import files
from .chunks import Chunk, build_chunks
from .config import azure_omni_vc_config, load_voice_config, pause_settings, project_settings, provider_tempo, silenced
from .errors import VoiceError


@dataclass
class Plan:
    chunks: list[Chunk]
    narration: object
    settings: dict                      # {tempo, pad}; the project's own `lead` and `title` silences are in `cfg["silence"]`
    table: dict
    seeds: dict
    provider: str
    settings_sig: str                   # what makes a chunk's audio (voice settings, provider)
    assemble_sig: str                   # what makes the mix and the timing
    text_hash: str                      # the spoken text of the whole narration
    cfg: dict = field(default_factory=dict)
    pause_cfg: dict = field(default_factory=dict)
    pause_overrides: dict = field(default_factory=dict)

    def by_id(self) -> dict[str, Chunk]:
        return {c.id: c for c in self.chunks}


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def settings_signature(provider: str, worker: dict | None, *, cfg: dict | None = None) -> str:
    """Everything outside the text that changes how a chunk sounds."""
    w = worker or {}
    ref = Path(str(w.get("reference") or "")).name
    parts = [provider, ref, str(w.get("exaggeration", "")), str(w.get("cfg_weight", "")), str(w.get("temperature", ""))]
    if provider == "azure_omni_vc":
        az = azure_omni_vc_config(cfg)
        style = az.get("style")
        deg = az.get("styledegree")
        style_part = (f":s={style}" + (f"@{deg:g}" if deg is not None else "")) if style else ""
        temp = az.get("temperature")
        temp_part = f":t{temp:g}" if temp is not None else ""
        parts.append(f"azure_omni_vc:{az['voice']}{style_part}{temp_part}:chapter")
    return "|".join(parts)


def assemble_signature(chunks: list[Chunk], narration, settings: dict, cfg: dict, *,
                       pause_cfg: dict | None = None, pause_overrides: dict | None = None) -> str:
    struct = [[c.id, c.beat, c.chapter, round(c.gap, 3), len(c.written)] for c in chunks]
    outro = any(c.role == "outro" for c in narration.chapters)
    chapters = [[c.id, c.title, bool(c.card), *([c.role] if outro else [])] for c in narration.chapters]
    if pause_cfg is None:
        pause_cfg, _ = pause_settings(cfg, None)
    payload = {
        "chunks": struct,
        "chapters": chapters,
        "tempo": settings["tempo"],
        "pad": settings["pad"],
        "padcfg": cfg["pad"],
        "tail": cfg["silence"]["tail"],
        "fade": cfg["fade_ms"],
        "loud": cfg["loudness"],
        "aac": cfg["aac_bitrate"],
        "pauses": dict(sorted(pause_cfg.items())),
    }
    if pause_overrides:
        payload["pause_overrides"] = dict(sorted(pause_overrides.items()))
    return _sha(files.canonical(payload))


def load_approved_narration(pdir: Path, *, need_approval: bool = True):
    """The narration of the project. VoiceError `narration_missing` / `narration_not_approved`."""
    n = store.load_narration(pdir)
    if n is None:
        raise VoiceError("narration_missing", "the project has no narration yet")
    if need_approval:
        o = store.load_outline(pdir)
        if not store.narration_approval(n, o)["approved"]:
            raise VoiceError("narration_not_approved", "the narration is not approved")
    return n


def make_plan(pdir: Path, *, cfg: dict | None = None, provider: str, worker: dict | None = None, narration=None,
              need_approval: bool = True) -> Plan:
    cfg = cfg or load_voice_config()
    n = narration if narration is not None else load_approved_narration(pdir, need_approval=need_approval)
    manifest = files.read_manifest(pdir) or {}
    seeds = manifest.get("seeds") if isinstance(manifest.get("seeds"), dict) else {}
    table = files.read_pronounce(pdir)
    saved = files.read_settings(pdir)
    settings = project_settings(saved, cfg)
    settings["tempo"] = provider_tempo(saved, cfg, provider)
    pause_cfg, pause_overrides = pause_settings(cfg, saved)
    cfg = silenced(cfg, saved)          # the gaps of this project: its own `lead` and `title` over the config's (the same cfg when it has none)
    if any(c.role == "outro" for c in n.chapters):
        cfg = {**cfg, "silence": {**cfg["silence"], "tail": END_SCREEN_HOLD_S}}
    sig = settings_signature(provider, worker, cfg=cfg)
    chunks = build_chunks(n, table, cfg, sig, seeds, provider_name=provider)
    if not chunks:
        raise VoiceError("nothing_to_say", "the narration has no sentence to speak")
    text_hash = _sha("\n".join(f"{c.beat}:{c.th}" for c in chunks))
    return Plan(
        chunks, n, settings, table, seeds, provider, sig,
        assemble_signature(chunks, n, settings, cfg, pause_cfg=pause_cfg, pause_overrides=pause_overrides),
        text_hash, cfg, pause_cfg=pause_cfg, pause_overrides=pause_overrides,
    )
