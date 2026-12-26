"""Automatic pronunciation table for non-English words and proper names.

Calls a lightweight single-turn model (default `agy:gemini-4-neon-low`) once per narration revision
to fill `voice/pronounce.json`:
  - `chatterbox`: English phonetic respellings (`prompts/pronounce.md`), tracked via `auto_narration_rev`.
  - `azure_omni_vc`: BCP-47 `lang:<locale>` tags (`prompts/pronounce_azure.md`), tracked via `auto_azure_narration_rev`.

Existing manual entries are never overwritten (for `azure_omni_vc`, existing `lang:` entries are
never overwritten), and model failures degrade gracefully without blocking voice synthesis.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable

from bti.script import models as script_models
from bti.script.providers import ProviderError, get_provider

from . import files, speak, ssml
from .lexicon import _norm_key, parse_azure_directive, parse_lang_locale, shared_plain_keys

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPT_FILE = REPO_ROOT / "prompts" / "pronounce.md"
AZURE_PROMPT_FILE = REPO_ROOT / "prompts" / "pronounce_azure.md"
DEFAULT_MODEL = "agy:gemini-4-neon-low"
DEFAULT_TIMEOUT = 120.0
MAX_AUTO_ENTRIES = 60
MAX_TABLE = 500
ALLOWED_AZURE_LOCALES = frozenset({"fr-FR", "it-IT", "nl-NL", "de-DE", "es-ES", "pt-PT", "ja-JP"})
SUPPORTED_PROVIDERS = frozenset({"chatterbox", "azure_omni_vc"})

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


def rev_key(provider: str = "chatterbox") -> str:
    """Return the `voice/pronounce.json` revision metadata key for `provider`."""
    return "auto_azure_narration_rev" if provider == "azure_omni_vc" else "auto_narration_rev"


def pronounce_config(cfg: dict | None) -> dict:
    raw = (cfg or {}).get("pronounce")
    d = raw if isinstance(raw, dict) else {}
    return {
        "enabled": bool(d.get("enabled", True)),
        "model": str(d.get("model") or DEFAULT_MODEL),
        "timeout": float(d.get("timeout") or DEFAULT_TIMEOUT),
    }


def load_prompt(path: Path | None = None, *, mode: str = "chatterbox") -> str:
    if path is not None:
        return Path(path).read_text(encoding="utf-8").strip()
    p = AZURE_PROMPT_FILE if mode == "azure_omni_vc" else PROMPT_FILE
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


def _parse_azure_entries(obj: dict, text: str) -> dict[str, str]:
    latin_spans = ssml.find_latin_spans(text)
    plain_keys = shared_plain_keys()
    out: dict[str, str] = {}
    seen_lower: set[str] = set()
    for k, v in obj.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        written = " ".join(k.split()).strip(" \t\r\n.,;:!?\"“”‘’()[]{}")
        if len(written) < 2 or len(written) > 80:
            continue
        if written.lower() in _PLAIN_ENGLISH:
            continue
        # Only accept `lang:<bcp47>` from the LLM (never `sub:` or `plain`).
        locale = parse_lang_locale(v)
        if locale is None or locale not in ALLOWED_AZURE_LOCALES:
            continue
        low = _norm_key(written)
        if low in plain_keys or low in seen_lower:
            continue
        pat = re.compile(ssml._phrase_pattern(written), re.IGNORECASE)
        is_single_ascii = ssml._is_single_ascii_word(written)
        valid_match = False
        for m in pat.finditer(text):
            if ssml._overlaps_any(m.start(), m.end(), latin_spans):
                continue
            if is_single_ascii and not m.group(0)[:1].isupper():
                continue
            valid_match = True
            break
        if not valid_match:
            continue
        seen_lower.add(low)
        out[written] = f"lang:{locale}"
        if len(out) >= MAX_AUTO_ENTRIES:
            break
    return out


def parse_entries(raw: str, text: str, *, mode: str = "chatterbox") -> dict[str, str]:
    """Extract and validate a clean `{written: spoken_or_lang}` table matching actual runs in `text`."""
    obj = _extract_json_object(raw)
    if not obj:
        return {}
    if mode == "azure_omni_vc":
        return _parse_azure_entries(obj, text)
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
    provider = getattr(plan, "provider", None)
    if provider not in SUPPORTED_PROVIDERS:
        return False
    if isinstance(scope, list):
        return False
    if os.environ.get("BTI_NO_REAL_MODELS") == "1":
        return False
    rev = plan.narration.rev() if getattr(plan, "narration", None) is not None else None
    if not rev:
        return False
    meta = files.read_pronounce_meta(pdir)
    return meta.get(rev_key(provider)) != rev


def generate_pronunciations(text: str, *, model_id: str = DEFAULT_MODEL, timeout: float = DEFAULT_TIMEOUT,
                            cancel=None, complete_fn: Callable[..., str] | None = None,
                            mode: str = "chatterbox") -> dict[str, str]:
    """Run one single-turn model call and return validated entries for `mode`."""
    if not (text or "").strip():
        return {}
    system = load_prompt(mode=mode)
    user = f"NARRATION:\n\n{text.strip()}"
    if complete_fn is not None:
        raw = complete_fn(system, user, timeout=timeout, cancel=cancel)
    else:
        spec = _resolve_model(model_id)
        if spec.get("unavailable"):
            raise ProviderError(spec.get("unavailable_kind") or "config", str(spec["unavailable"]))
        complete = get_provider(spec["provider"])
        raw = complete(spec, system, user, timeout=timeout, cancel=cancel)
    return parse_entries(raw, text, mode=mode)


def ensure_pronounce(pdir: Path, narration, *, cfg: dict | None = None, cancel=None, log=None,
                     complete_fn: Callable[..., str] | None = None,
                     provider: str = "chatterbox") -> dict[str, str]:
    """Populate `voice/pronounce.json` for `narration` once per narration revision and provider mode.

    Existing manual entries always win for `chatterbox`; for `azure_omni_vc`, existing `lang:` entries
    are never overwritten and missing/non-`lang:` entries are safely added/upgraded without deleting
    unrelated entries. Any non-cancellation model/network error is logged and ignored.
    Returns the dict of newly added/upgraded entries.
    """
    pc = pronounce_config(cfg)
    if not pc["enabled"]:
        return {}
    mode = "azure_omni_vc" if provider == "azure_omni_vc" else "chatterbox"
    rk = rev_key(mode)
    rev = narration.rev()
    meta = files.read_pronounce_meta(pdir)
    if meta.get(rk) == rev:
        return {}
    text = narration_text(narration)
    if not text:
        return {}
    try:
        generated = generate_pronunciations(
            text, model_id=pc["model"], timeout=pc["timeout"], cancel=cancel,
            complete_fn=complete_fn, mode=mode,
        )
    except ProviderError as e:
        if e.kind == "cancelled":
            raise
        if log:
            log(f"auto-pronounce ({mode}) skipped ({e.kind}): {e.message}")
        return {}
    except Exception as e:  # noqa: BLE001 - pronunciation helper never blocks voice synthesis
        if log:
            log(f"auto-pronounce ({mode}) skipped ({type(e).__name__}): {e}")
        return {}

    added: dict[str, str] = {}
    with files.project_lock(pdir):
        existing_meta = files.read_pronounce_meta(pdir)
        existing = files.read_pronounce(pdir)
        merged = dict(existing)
        if mode == "azure_omni_vc":
            plain_keys = shared_plain_keys()
            existing_by_lower = {_norm_key(k): k for k in existing}
            existing_directive_lower = {
                _norm_key(k)
                for k, v in existing.items()
                if parse_azure_directive(v) is not None
            }
            for k, v in generated.items():
                low = _norm_key(k)
                if low in plain_keys or low in existing_directive_lower:
                    continue
                prev_key = existing_by_lower.get(low)
                if prev_key is None and len(merged) >= MAX_TABLE:
                    break
                if prev_key is not None and prev_key != k:
                    merged.pop(prev_key, None)
                merged[k] = v
                existing_by_lower[low] = k
                added[k] = v
            new_meta = dict(existing_meta)
            new_meta["auto_azure_narration_rev"] = rev
            new_meta["auto_azure_model"] = pc["model"]
            new_meta["auto_azure_keys"] = sorted(added)
        else:
            existing_lower = {" ".join(k.lower().split()) for k in existing}
            for k, v in generated.items():
                if len(merged) >= MAX_TABLE:
                    break
                if " ".join(k.lower().split()) in existing_lower:
                    continue
                merged[k] = v
                added[k] = v
            new_meta = dict(existing_meta)
            new_meta["auto_narration_rev"] = rev
            new_meta["auto_model"] = pc["model"]
            new_meta["auto_keys"] = sorted(added)
        files.write_pronounce(pdir, merged, meta=new_meta)
    if log:
        if added:
            sample = ", ".join(f"{k} -> {v}" for k, v in list(added.items())[:8])
            log(f"auto-pronounce ({mode}, {pc['model']}): added {len(added)} entry(ies): {sample}")
        else:
            log(f"auto-pronounce ({mode}, {pc['model']}): no foreign/tricky entries needed")
    return added
