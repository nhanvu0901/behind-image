"""Chatterbox Multilingual v3 TTS worker — runs in .venv-chatterbox, NOT the pipeline venv.

Originally copied from the comic-book-pipeline Windows checkout, stages/stage_4/_chatterbox_worker.py,
and upgraded to ChatterboxMultilingualTTS with t3_mtl23ls_v3.safetensors.

Kept dependency-free of the repo on purpose: chatterbox-tts drags in transformers 5,
huggingface_hub 1.x, gradio and its own torch, and installing that over the pipeline venv
would move huggingface_hub 0.36 -> 1.26 under Magi (Stage 2 panel detection, which works).
So it lives in a separate venv and talks over a JSON file + a directory of WAVs.

Protocol
--------
  argv[1] = job JSON:
      {"chunks": [{"text": str, "exaggeration": float, "cfg_weight": float, "language_id": str?}, ...],
       "out_dir": str,
       "audio_prompt": str | null,      # reference wav = the voice to clone
       "language_id": str?,             # default "en"
       "temperature": float,
       "device": "mps" | "cuda" | "cpu"}
  writes  out_dir/chunk_<i>.wav  (one per chunk, model's native sample rate)
  prints  one JSON line per finished chunk: {"i": int, "sec": float, "sr": int}
          so the caller can show progress on a 380-chunk longform run, and a
          {"error": ...} line if a chunk fails.

`exaggeration` is Chatterbox's emotion knob (0.25 flat … 2.0 histrionic, 0.5 neutral) and
`cfg_weight` its pacing/adherence knob — lower reads slower and looser. They are per-chunk
so a narration can carry emotion per scene.
"""
from __future__ import annotations

import json
import inspect
import math
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
import wave
from array import array
from pathlib import Path

_ACTIVE_TELEMETRY: dict | None = None
_ALIGNMENT_HOOK_INSTALLED = False


def _clear_attention_hooks(model) -> None:
    """Clear forward hooks leaked onto T3 self-attention layers by Chatterbox generate()."""
    t3 = getattr(model, "t3", None)
    tfmr = getattr(t3, "tfmr", None)
    layers = getattr(tfmr, "layers", None)
    if not layers:
        return
    for layer in layers:
        attn = getattr(layer, "self_attn", None)
        hooks = getattr(attn, "_forward_hooks", None)
        if hooks is not None and hasattr(hooks, "clear"):
            hooks.clear()


def _new_telemetry() -> dict:
    return {
        "steps": 0,
        "completed_at": None,
        "forced_step": None,
        "forced_long_tail": False,
        "forced_alignment_rep": False,
        "forced_token_rep": False,
    }


def _install_alignment_telemetry() -> None:
    """Wrap AlignmentStreamAnalyzer.step once to capture per-attempt decoding telemetry."""
    global _ALIGNMENT_HOOK_INSTALLED
    if _ALIGNMENT_HOOK_INSTALLED:
        return
    try:
        from chatterbox.models.t3.inference.alignment_stream_analyzer import AlignmentStreamAnalyzer
    except Exception:
        return
    orig_step = getattr(AlignmentStreamAnalyzer, "step", None)
    if orig_step is None:
        return

    def _wrapped_step(self, *args, **kwargs):
        res = orig_step(self, *args, **kwargs)
        tel = _ACTIVE_TELEMETRY
        if tel is not None:
            steps = tel["steps"] + 1
            tel["steps"] = steps
            if tel["completed_at"] is None and getattr(self, "completed_at", None) is not None:
                tel["completed_at"] = steps
            eos_idx = getattr(self, "eos_idx", None)
            forced = False
            if eos_idx is not None and res is not None:
                try:
                    forced = float(res[..., eos_idx].max().item()) > 10000.0
                except Exception:
                    forced = False
            if forced:
                if tel["forced_step"] is None:
                    tel["forced_step"] = steps
                if getattr(self, "long_tail", False) or getattr(self, "complete", False):
                    tel["forced_long_tail"] = True
                if getattr(self, "alignment_repetition", False):
                    tel["forced_alignment_rep"] = True
                if getattr(self, "token_repetition", False):
                    tel["forced_token_rep"] = True
        return res

    AlignmentStreamAnalyzer.step = _wrapped_step
    _ALIGNMENT_HOOK_INSTALLED = True


def _next_seed(seed: int) -> int:
    """Deterministic LCG matching bti/voice/chunks.py:next_seed."""
    return (int(seed) * 1103515245 + 12345) & 0x7FFFFFFF


def _rms_db(arr) -> float:
    if arr is None or len(arr) == 0:
        return -120.0
    try:
        import numpy as np

        x = np.asarray(arr, dtype=np.float64)
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        total = sum(float(v) * float(v) for v in arr)
        rms = math.sqrt(total / len(arr))
    return 20.0 * math.log10(max(rms, 1e-6))


def _check_chunk_audio(wav_1d_np, sr: int, text: str, telemetry: dict | None = None) -> tuple[str | None, float]:
    """Check one generated chunk for truncation, pacing outliers, and trailing hallucinations.

    Returns (reason, badness_score); (None, 0.0) means clean.
    """
    n = len(wav_1d_np) if wav_1d_np is not None else 0
    sec = (n / float(sr)) if sr and sr > 0 else 0.0
    cps = len(text) / max(sec, 0.01)
    tel = telemetry or {}
    steps = int(tel.get("steps") or 0)
    completed_at = tel.get("completed_at")
    forced_step = tel.get("forced_step")

    if steps > 0 and completed_at is None and len(text) >= 15 and sec < 0.8:
        return ("early_abort", 100.0)
    if len(text) >= 15 and cps > 35.0:
        return ("truncated_fast", 100.0)
    if completed_at is not None and steps - completed_at >= 26:
        tail_start = int(((completed_at + 16) / 25.0) * sr)
        tail = wav_1d_np[tail_start:] if wav_1d_np is not None else ()
        if len(tail) > 0 and _rms_db(tail) > -38.0:
            return ("tail_hallucination", float(steps - completed_at))
    if forced_step is not None and completed_at is not None and steps - completed_at >= 20:
        tail_start = int(((completed_at + 14) / 25.0) * sr)
        tail = wav_1d_np[tail_start:] if wav_1d_np is not None else ()
        if len(tail) > 0 and _rms_db(tail) > -40.0:
            return ("forced_tail", float(steps - completed_at))
    if len(text) >= 20 and cps < 9.5:
        return ("slow_outlier", float(abs(cps - 15.0)))
    return (None, 0.0)


def _write_pcm_wav(path: Path, pcm: bytes, sr: int) -> None:
    """Write mono 16-bit PCM bytes to WAV using stdlib wave (no torchaudio/TorchCodec)."""
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm)


def _wav_to_pcm_and_samples(wav, torch_mod, np_mod):
    x = wav.detach().cpu().reshape(-1).clamp(-1.0, 1.0)
    pcm = (x * 32767.0).round().to(torch_mod.int16).numpy().tobytes()
    if hasattr(np_mod, "frombuffer") and hasattr(np_mod, "int16") and hasattr(np_mod, "float32"):
        samples = np_mod.frombuffer(pcm, dtype=np_mod.int16).astype(np_mod.float32) / 32767.0
    else:
        int16_arr = array("h")
        int16_arr.frombytes(pcm)
        if sys.byteorder == "big":
            int16_arr.byteswap()
        samples = [v / 32767.0 for v in int16_arr]
    return pcm, samples


def enable_windows_pread_loader(tts_module, load_file) -> None:
    """Keep Chatterbox model weights off safetensors' Windows mmap path.

    Torch can terminate with a native access violation while indexing mmap-backed safetensors on
    Windows. safetensors 0.8 introduced ``backend="pread"``, which avoids that path. Patch the
    loader reference captured by Chatterbox, rather than changing its provider or model files.
    """
    if sys.platform != "win32":
        return
    if "backend" not in inspect.signature(load_file).parameters:
        raise RuntimeError(
            "Windows Chatterbox requires safetensors >= 0.8 for backend='pread'; "
            "repair the isolated .venv-chatterbox, not the pipeline venv.")

    def _pread_load_file(filename, device="cpu"):
        return load_file(filename, device=device, backend="pread")

    has_safetensors = hasattr(tts_module, "load_safetensors")
    has_load_file = hasattr(tts_module, "load_file")
    if has_safetensors:
        tts_module.load_safetensors = _pread_load_file
    if has_load_file or not has_safetensors:
        tts_module.load_file = _pread_load_file


def load_multilingual_v3(device: str, *, t3_model: str = "t3_mtl23ls_v3.safetensors"):
    """Load ChatterboxMultilingualTTS with v3 T3 weights on both upstream and 0.1.7+cbp.1."""
    import chatterbox.mtl_tts as chatterbox_mtl
    from safetensors.torch import load_file as safetensors_load_file

    enable_windows_pread_loader(chatterbox_mtl, safetensors_load_file)

    from_pretrained = chatterbox_mtl.ChatterboxMultilingualTTS.from_pretrained
    if "t3_model" in inspect.signature(from_pretrained).parameters:
        return from_pretrained(device=device, t3_model="v3")

    # chatterbox-tts 0.1.7+cbp.1 hardcodes t3_mtl23ls_v2.safetensors in from_pretrained.
    import torch
    from huggingface_hub import snapshot_download

    ckpt_dir = Path(
        snapshot_download(
            repo_id=getattr(chatterbox_mtl, "REPO_ID", "ResembleAI/chatterbox"),
            allow_patterns=[
                "ve.pt",
                t3_model,
                "s3gen.pt",
                "grapheme_mtl_merged_expanded_v1.json",
                "conds.pt",
                "Cangjie5_TC.json",
            ],
        )
    )
    map_location = torch.device("cpu") if device in ("cpu", "mps") else None

    ve = chatterbox_mtl.VoiceEncoder()
    ve.load_state_dict(torch.load(ckpt_dir / "ve.pt", map_location=map_location, weights_only=True))
    ve.to(device).eval()

    t3 = chatterbox_mtl.T3(chatterbox_mtl.T3Config.multilingual())
    t3_state = chatterbox_mtl.load_safetensors(str(ckpt_dir / t3_model))
    if "model" in t3_state:
        t3_state = t3_state["model"][0]
    t3.load_state_dict(t3_state)
    t3.to(device).eval()

    s3gen = chatterbox_mtl.S3Gen()
    s3gen.load_state_dict(torch.load(ckpt_dir / "s3gen.pt", map_location=map_location, weights_only=True))
    s3gen.to(device).eval()

    tokenizer = chatterbox_mtl.MTLTokenizer(str(ckpt_dir / "grapheme_mtl_merged_expanded_v1.json"))

    conds = None
    builtin_voice = ckpt_dir / "conds.pt"
    if builtin_voice.exists():
        conds = chatterbox_mtl.Conditionals.load(builtin_voice, map_location=map_location).to(device)

    return chatterbox_mtl.ChatterboxMultilingualTTS(t3, s3gen, ve, tokenizer, device, conds=conds)


def _azure_synth_wav(ssml: str, *, key: str, region: str, out_wav: Path, timeout: float = 30.0) -> None:
    """Synthesize SSML via Azure Neural Speech REST API into `out_wav` and validate WAV framing."""
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
        "User-Agent": "bti-voice",
    }
    data = ssml.encode("utf-8")
    ctx = ssl.create_default_context()
    last_exc: Exception | None = None
    for attempt in range(2):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                wav_bytes = resp.read()
            out_wav.write_bytes(wav_bytes)
            with wave.open(str(out_wav), "rb") as wf:
                if wf.getnframes() <= 0 or wf.getframerate() <= 0:
                    raise RuntimeError("azure returned empty wav")
            return
        except urllib.error.HTTPError as exc:
            code = getattr(exc, "code", 0)
            body = ""
            try:
                body = exc.read(160).decode("utf-8", errors="replace").strip()
            except Exception:
                body = ""
            if key and body:
                body = body.replace(key, "***")
            msg = f"azure HTTP {code}" + (f": {body}" if body else "")
            last_exc = RuntimeError(msg)
            if attempt == 0 and (code == 429 or 500 <= code < 600):
                time.sleep(1.5)
                continue
            raise last_exc from None
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            if key:
                err = err.replace(key, "***")
            last_exc = RuntimeError(err)
            raise last_exc from None
    if last_exc is not None:
        raise last_exc


def load_chatterbox_vc(device: str):
    """Load ChatterboxVC with the Windows safetensors pread guard."""
    import chatterbox.vc as vc_mod
    from safetensors.torch import load_file as safetensors_load_file

    enable_windows_pread_loader(vc_mod, safetensors_load_file)
    return vc_mod.ChatterboxVC.from_pretrained(device=device)


def _synth_chatterbox_chunk(
    model,
    ch: dict,
    i: int,
    *,
    job: dict,
    out_dir: Path,
    prompt_state: dict,
    temperature: float,
    max_retries: int,
    torch_mod,
    np_mod,
    set_seed,
) -> dict:
    """Run one chunk through Chatterbox Multilingual v3 with telemetry, hook cleanup, and auto-reseed."""
    global _ACTIVE_TELEMETRY
    raw_seed = ch.get("seed")
    if raw_seed is None and job.get("seed") is not None:
        raw_seed = int(job["seed"]) + i * 1000
    cur_seed = int(raw_seed) if raw_seed is not None else None
    text = ch["text"]
    language_id = str(ch.get("language_id") or job.get("language_id") or "en")
    exaggeration = float(ch.get("exaggeration", 0.5))
    cfg_weight = float(ch.get("cfg_weight", 0.5))
    best = None  # (score, reason, pcm, sec)
    retries_used = 0
    for attempt in range(max_retries + 1):
        if attempt > 0:
            cur_seed = _next_seed(cur_seed if cur_seed is not None else (42 + i * 1000))
        if cur_seed is not None:
            set_seed(cur_seed)
        if prompt_state["path"] is not None:
            model.prepare_conditionals(prompt_state["path"], exaggeration=exaggeration)
            prompt_state["path"] = None  # A successful preparation supplies the reference for the rest of the job.
        tel = _new_telemetry()
        _ACTIVE_TELEMETRY = tel
        try:
            # Chatterbox updates the cached emotion tensor for each chunk's exaggeration.
            wav = model.generate(
                text,
                language_id=language_id,
                exaggeration=exaggeration,
                cfg_weight=cfg_weight,
                temperature=temperature,
            )
        finally:
            _ACTIVE_TELEMETRY = None
            _clear_attention_hooks(model)
        pcm, samples = _wav_to_pcm_and_samples(wav, torch_mod, np_mod)
        sec = wav.shape[-1] / float(model.sr)
        reason, score = _check_chunk_audio(samples, int(model.sr), text, tel)
        retries_used = attempt
        if reason is None:
            best = (0.0, None, pcm, sec)
            break
        if best is None or score < best[0]:
            best = (score, reason, pcm, sec)
    _, best_reason, best_pcm, best_sec = best
    path = out_dir / f"chunk_{i:05d}.wav"
    _write_pcm_wav(path, best_pcm, int(model.sr))
    msg = {"i": i, "sec": round(best_sec, 4), "sr": int(model.sr)}
    if retries_used > 0:
        msg["retries"] = retries_used
    if best_reason is not None:
        msg["warning"] = best_reason
    return msg


def _redact_key(msg: str, key: str) -> str:
    return msg.replace(key, "***") if key and msg else msg


def main() -> int:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    import torch
    if int(job.get("threads") or 0) > 0:
        torch.set_num_threads(int(job["threads"]))

    azure_cfg = job.get("azure") or {}
    azure_key = os.environ.get("AZURE_SPEECH_KEY") or ""
    azure_region = str(azure_cfg.get("region") or os.environ.get("AZURE_SPEECH_REGION") or "").strip()
    prompt = job.get("audio_prompt") or None
    use_azure_vc = bool(azure_cfg.get("enabled") and azure_key and azure_region and prompt)

    if not use_azure_vc:
        import chatterbox.mtl_tts  # noqa: F401 - fail before probing torch.backends if unavailable

    device = job.get("device") or ("mps" if torch.backends.mps.is_available() else "cpu")

    import random
    import numpy as np

    def _set_seed(seed_val: int) -> None:
        torch.manual_seed(seed_val)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed_val)
        np.random.seed(seed_val)
        random.seed(seed_val)

    prompt_state = {"path": prompt}
    temperature = float(job.get("temperature", 0.8))
    max_retries = max(0, int(job.get("max_retries", 3)))

    if use_azure_vc:
        vc_model = None
        tts_model = None
        startup_fallback = None
        try:
            vc_model = load_chatterbox_vc(device=device)
            vc_model.set_target_voice(prompt)
            print(json.dumps({"ready": True, "device": device, "sr": int(vc_model.sr), "engine": "azure_vc"}), flush=True)
        except Exception as exc:
            startup_fallback = f"vc_init: {_redact_key(repr(exc), azure_key)[:180]}"
            tts_model = load_multilingual_v3(device=device)
            _install_alignment_telemetry()
            print(json.dumps({
                "ready": True,
                "device": device,
                "sr": int(tts_model.sr),
                "engine": "chatterbox_fallback",
                "fallback": startup_fallback,
            }), flush=True)

        az_timeout = float(azure_cfg.get("timeout") or 30.0)
        for i, ch in enumerate(job["chunks"]):
            ssml_text = ch.get("ssml") or ""
            fallback_reason = None
            if vc_model is not None and ssml_text:
                tmp_wav = out_dir / f".azure_tmp_{i:05d}.wav"
                try:
                    _azure_synth_wav(
                        ssml_text,
                        key=azure_key,
                        region=azure_region,
                        out_wav=tmp_wav,
                        timeout=az_timeout,
                    )
                    wav = vc_model.generate(audio=str(tmp_wav))
                    pcm, _ = _wav_to_pcm_and_samples(wav, torch, np)
                    sec = wav.shape[-1] / float(vc_model.sr)
                    _write_pcm_wav(out_dir / f"chunk_{i:05d}.wav", pcm, int(vc_model.sr))
                    print(json.dumps({"i": i, "sec": round(sec, 4), "sr": int(vc_model.sr), "engine": "azure_vc"}), flush=True)
                    continue
                except Exception as exc:
                    fallback_reason = _redact_key(repr(exc), azure_key)[:200]
                finally:
                    try:
                        if tmp_wav.exists():
                            tmp_wav.unlink()
                    except OSError:
                        pass
            else:
                fallback_reason = startup_fallback or "missing_ssml"

            try:
                if tts_model is None:
                    tts_model = load_multilingual_v3(device=device)
                    _install_alignment_telemetry()
                msg = _synth_chatterbox_chunk(
                    tts_model,
                    ch,
                    i,
                    job=job,
                    out_dir=out_dir,
                    prompt_state=prompt_state,
                    temperature=temperature,
                    max_retries=max_retries,
                    torch_mod=torch,
                    np_mod=np,
                    set_seed=_set_seed,
                )
                msg["engine"] = "chatterbox_fallback"
                msg["fallback"] = fallback_reason
                print(json.dumps(msg), flush=True)
            except Exception as exc:
                print(json.dumps({"i": i, "error": _redact_key(repr(exc), azure_key)}), flush=True)
        return 0

    model = load_multilingual_v3(device=device)
    print(json.dumps({"ready": True, "device": device, "sr": int(model.sr)}), flush=True)
    _install_alignment_telemetry()

    for i, ch in enumerate(job["chunks"]):
        try:
            msg = _synth_chatterbox_chunk(
                model,
                ch,
                i,
                job=job,
                out_dir=out_dir,
                prompt_state=prompt_state,
                temperature=temperature,
                max_retries=max_retries,
                torch_mod=torch,
                np_mod=np,
                set_seed=_set_seed,
            )
            print(json.dumps(msg), flush=True)
        except Exception as exc:                      # one bad chunk must not lose the run
            print(json.dumps({"i": i, "error": repr(exc)}), flush=True)
    return 0


if __name__ == "__main__":
    # Direct execution adds this directory to sys.path. The sibling BTI provider
    # would then shadow the Chatterbox package installed in the voice Python.
    if sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
        sys.path.pop(0)
    raise SystemExit(main())
