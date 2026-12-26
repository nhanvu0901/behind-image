"""Automatic pronunciation table for non-English words and proper names.

Calls a lightweight single-turn model (default `agy:gemini-4-neon-low`) once per narration revision
to fill `voice/pronounce.json` with English phonetic respellings for ChatterboxTTS. Existing manual
entries are never overwritten, and model failures degrade gracefully without blocking voice synthesis.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable

from bti.script import models as script_models
from bti.script.providers import ProviderError, get_provider

from . import files, lexicon, speak

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPT_FILE = REPO_ROOT / "prompts" / "pronounce.md"
DEFAULT_MODEL = "agy:gemini-4-neon-low"
DEFAULT_TIMEOUT = 120.0
MAX_AUTO_ENTRIES = 60
MAX_TABLE = 500

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_SPOKEN_OK = re.compile(r"^[A-Za-z][A-Za-z \-']*$")
_PLAIN_ENGLISH = frozenset({
    "a", "an", "the", "and", "or", "but", "for", "nor", "of", "in", "on", "at", "to", "from", "by",
    "with", "as", "is", "are", "was", "were", "be", "been", "this", "that", "these", "those", "it",
    "its", "he", "his", "him", "she", "her", "they", "their", "them", "we", "our", "you", "your",
    "paris", "france", "french", "italy", "italian", "london", "england", "english", "europe",
    "european", "new york", "roman", "rome", "latin", "greek", "christian", "catholic", "spain",
    "spanish", "germany", "german", "dutch", "flemish", "museum", "painting", "portrait", "canvas",
})


def pronounce_config(cfg: dict | None) -> dict:
    raw = (cfg or {}).get("pronounce")
    d = raw if isinstance(raw, dict) else {}
    return {
        "enabled": bool(d.get("enabled", True)),
        "model": str(d.get("model") or DEFAULT_MODEL),
        "timeout": float(d.get("timeout") or DEFAULT_TIMEOUT),
    }


def load_prompt(path: Path | None = None) -> str:
    p = Path(path) if path else PROMPT_FILE
    return p.read_text(encoding="utf-8").strip()


def narration_text(narration) -> str:
    lines: list[str] = []
    for ch in getattr(narration, "chapters", []) or []:
        for beat in getattr(ch, "beats", []) or []:
            txt = str(getattr(beat, "text", "") or "").strip()
            if txt:
                lines.append(txt)
    return "\n\n".join(lines)


def _spoken_tokens_runs(text: str, max_n: int) -> set[tuple[str, ...]]:
    """All valid normalized token runs in `text` that `speak._apply_table` can match (length 1..max_n).

    Includes possessive base forms (so a key like `"Cézanne"` matches `"Cézanne’s"` in text)
    and apostrophe-elided forms (so `"Ginevra de' Benci"` matches `"Ginevra de’ Benci"`).
    """
    toks = str(text or "").split()
    if not toks or max_n <= 0:
        return set()
    runs: set[tuple[str, ...]] = set()
    total = len(toks)
    for i in range(total):
        limit = min(max_n, total - i)
        for n in range(1, limit + 1):
            parsed = speak._table_run_key(toks[i:i + n])
            if parsed is None:
                break
            key = parsed[0]
            runs.add(key)
            stripped = tuple(w[:-1] if len(w) > 1 and w.endswith("'") else w for w in key)
            if stripped != key:
                runs.add(stripped)
            if key[-1].endswith("'s") and len(key[-1]) > 2:
                base = (*key[:-1], key[-1][:-2])
                runs.add(base)
                base_stripped = tuple(w[:-1] if len(w) > 1 and w.endswith("'") else w for w in base)
                if base_stripped != base:
                    runs.add(base_stripped)
    return runs


def _extract_json_object(raw: str) -> dict | None:
    s = (raw or "").strip()
    if not s:
        return None
    s = _FENCE_RE.sub("", s).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    lo, hi = s.find("{"), s.rfind("}")
    if lo != -1 and hi > lo:
        try:
            obj = json.loads(s[lo:hi + 1])
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None
    return None


def parse_entries(raw: str, text: str) -> dict[str, str]:
    """Extract and validate a clean `{written: spoken}` table matching actual runs in `text`."""
    obj = _extract_json_object(raw)
    if not obj:
        return {}
    candidates: list[tuple[str, str, tuple[str, ...]]] = []
    max_n = 0
    for k, v in obj.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        written = " ".join(k.split()).strip(" \t\r\n.,;:!?\"“”‘’()[]{}")
        spoken = " ".join(v.split()).strip()
        if len(written) < 2 or len(written) > 80 or not spoken or len(spoken) > 160:
            continue
        if written.lower() in _PLAIN_ENGLISH:
            continue
        lang = speak.parse_lang_directive(spoken)
        if lang is not None:
            spoken = f"lang:{lang}"
        else:
            if not _SPOKEN_OK.fullmatch(spoken):
                continue
            if spoken.lower() == written.lower():
                continue
            if len(spoken) > max(32, len(written) * 3):
                continue
        parsed = speak._table_run_key(written.split())
        if parsed is None:
            continue
        key_tokens = parsed[0]
        max_n = max(max_n, len(key_tokens))
        candidates.append((written, spoken, key_tokens))
    if not candidates:
        return {}
    present = _spoken_tokens_runs(text, max_n)
    out: dict[str, str] = {}
    seen_lower: set[str] = set()
    for written, spoken, key_tokens in candidates:
        if key_tokens not in present:
            continue
        low = " ".join(key_tokens)
        if low in seen_lower:
            continue
        seen_lower.add(low)
        out[written] = spoken
        if len(out) >= MAX_AUTO_ENTRIES:
            break
    return out


def _resolve_model(model_id: str) -> dict:
    spec = script_models.resolve(model_id)
    if spec is not None:
        return spec
    if ":" in model_id:
        prefix, slug = model_id.split(":", 1)
        if prefix == "agy" and slug:
            return {"id": model_id, "provider": "antigravity", "model": slug, "label": f"Antigravity CLI: {slug}"}
    raise ProviderError("config", f"unknown pronunciation model {model_id!r}")


def should_run(pdir: Path, plan, cfg: dict | None = None, *, scope="changed") -> bool:
    """True when the voice run should ask the lightweight model to populate `voice/pronounce.json`."""
    pc = pronounce_config(cfg)
    if not pc["enabled"]:
        return False
    if getattr(plan, "provider", None) != "chatterbox":
        return False
    if isinstance(scope, list):
        return False
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return False
    rev = plan.narration.rev() if getattr(plan, "narration", None) is not None else None
    if not rev:
        return False
    meta = files.read_pronounce_meta(pdir)
    return meta.get("auto_narration_rev") != rev


def generate_pronunciations(text: str, *, model_id: str = DEFAULT_MODEL, timeout: float = DEFAULT_TIMEOUT,
                            cancel=None, complete_fn: Callable[..., str] | None = None) -> dict[str, str]:
    """Run one single-turn model call and return validated `{written: spoken}` entries."""
    if not (text or "").strip():
        return {}
    system = load_prompt()
    user = f"NARRATION:\n\n{text.strip()}"
    if complete_fn is not None:
        raw = complete_fn(system, user, timeout=timeout, cancel=cancel)
    else:
        spec = _resolve_model(model_id)
        if spec.get("unavailable"):
            raise ProviderError(spec.get("unavailable_kind") or "config", str(spec["unavailable"]))
        complete = get_provider(spec["provider"])
        raw = complete(spec, system, user, timeout=timeout, cancel=cancel)
    return parse_entries(raw, text)


def ensure_pronounce(pdir: Path, narration, *, cfg: dict | None = None, cancel=None, log=None,
                     complete_fn: Callable[..., str] | None = None,
                     lexicon_path: Path | None = None) -> dict[str, str]:
    """Populate `voice/pronounce.json` for `narration` once per narration revision.

    Merge precedence (highest wins): existing manual entries in `voice/pronounce.json` >
    shared lexicon entries > newly generated model entries. Newly generated `lang:<code>`
    entries are persisted to the shared lexicon only when `complete_fn is None`.
    Any non-cancellation model/network error is logged and ignored so voice synthesis is
    never blocked by the pronunciation helper.
    Returns the dict of newly added entries.
    """
    pc = pronounce_config(cfg)
    if not pc["enabled"]:
        return {}
    rev = narration.rev()
    meta = files.read_pronounce_meta(pdir)
    if meta.get("auto_narration_rev") == rev:
        return {}
    text = narration_text(narration)
    if not text:
        return {}
    from_lexicon = lexicon.match_in_text(text, lexicon.load_lexicon(lexicon_path))
    try:
        generated = generate_pronunciations(
            text, model_id=pc["model"], timeout=pc["timeout"], cancel=cancel, complete_fn=complete_fn,
        )
    except ProviderError as e:
        if e.kind == "cancelled":
            raise
        if log:
            log(f"auto-pronounce skipped ({e.kind}): {e.message}")
        return {}
    except Exception as e:  # noqa: BLE001 - pronunciation helper never blocks voice synthesis
        if log:
            log(f"auto-pronounce skipped ({type(e).__name__}): {e}")
        return {}

    candidates: dict[str, str] = {}
    candidates_lower: set[str] = set()
    for src in (from_lexicon, generated):
        for k, v in src.items():
            low = " ".join(k.lower().split())
            if low in candidates_lower:
                continue
            candidates[k] = v
            candidates_lower.add(low)

    added: dict[str, str] = {}
    with files.project_lock(pdir):
        existing = files.read_pronounce(pdir)
        existing_lower = {" ".join(k.lower().split()) for k in existing}
        merged = dict(existing)
        for k, v in candidates.items():
            if len(merged) >= MAX_TABLE:
                break
            if " ".join(k.lower().split()) in existing_lower:
                continue
            merged[k] = v
            added[k] = v
        files.write_pronounce(
            pdir,
            merged,
            meta={"auto_narration_rev": rev, "auto_model": pc["model"], "auto_keys": sorted(added)},
        )

    if complete_fn is None:
        new_lang_entries = {k: v for k, v in generated.items() if speak.parse_lang_directive(v) is not None}
        if new_lang_entries:
            lexicon.merge_into_lexicon(new_lang_entries, path=lexicon_path)

    if log:
        if added:
            sample = ", ".join(f"{k} -> {v}" for k, v in list(added.items())[:8])
            log(f"auto-pronounce ({pc['model']}): added {len(added)} entry(ies): {sample}")
        else:
            log(f"auto-pronounce ({pc['model']}): no foreign/tricky entries needed")
    return added
