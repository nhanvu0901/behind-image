"""Chatterbox Multilingual v3 TTS & Azure DragonHDOmni V2 + ChatterboxVC worker.

Runs in .venv-chatterbox, NOT the pipeline venv. Kept dependency-free of the repo on purpose:
chatterbox-tts drags in transformers 5, huggingface_hub 1.x, gradio and its own torch.

Two modes controlled by the job JSON:
  - Default (`chatterbox`): ChatterboxMultilingualTTS with t3_mtl23ls_v3.safetensors.
  - Final Master (`job["azure_omni_vc"]`): Azure Neural Speech REST API (SSML, 24kHz PCM WAV)
    piped through ChatterboxVC (`target_voice_path = audio_prompt`). NEVER falls back silently
    to Chatterbox T3 so a video never mixes two different TTS engines.
"""
from __future__ import annotations

import inspect
import json
import math
import os
import socket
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


def _redact_key(msg: str, key: str) -> str:
    text = str(msg)
    if key and len(key) >= 4:
        text = text.replace(key, "***")
    return text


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
    if rms <= 1e-12:
        return -120.0
    return 20.0 * math.log10(rms)


def _check_chunk_audio(wav_1d_np, sr: int, text: str, telemetry: dict | None = None) -> tuple[str | None, float]:
    """Return `(reason, severity_score)` when a synthesis attempt looks truncated or hallucinatory."""
    tel = telemetry or {}
    sr = max(1, int(sr))
    n = len(wav_1d_np) if wav_1d_np is not None else 0
    sec = n / float(sr)
    if sec <= 0.0:
        return ("empty", 1000.0)
    cps = len(text) / max(sec, 0.05)
    completed_at = tel.get("completed_at")
    forced_step = tel.get("forced_step")
    steps = int(tel.get("steps") or 0)
    if tel.get("forced_alignment_rep") or tel.get("forced_token_rep"):
        return ("repetition", 500.0)
    if forced_step is not None and completed_at is None and steps < max(20, len(text)):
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


def _fade_vc_waveform(wav, sr: int, torch_mod, *, fade_ms: float = 10.0):
    """Return 1-D float tensor with clean edge fade-in/out applied (before concatenation/limiting)."""
    x = wav.detach().cpu().reshape(-1).float().clone()
    n = int(x.shape[-1])
    if n > 0:
        fade_n = min(int(round(int(sr) * fade_ms / 1000.0)), n // 2)
        if fade_n > 0:
            ramp = torch_mod.linspace(0.0, 1.0, fade_n, dtype=x.dtype)
            x[:fade_n] *= ramp
            x[-fade_n:] *= ramp.flip(0)
    return x


def _finalize_vc_pcm(wav, torch_mod, *, peak_limit: float = 0.98) -> bytes:
    """Peak-limit 1-D float tensor only if peak > `peak_limit` and convert to 16-bit mono PCM."""
    x = wav.detach().cpu().reshape(-1).float().clone()
    if int(x.shape[-1]) > 0:
        peak = float(x.abs().max().item())
        if peak > peak_limit:
            x *= peak_limit / peak
        x = x.clamp(-1.0, 1.0)
    return (x * 32767.0).round().to(torch_mod.int16).numpy().tobytes()


def _wav_tail_rms_db(wav_path: Path, tail_ms: float = 100.0) -> float:
    """Return RMS in dBFS over the last `tail_ms` milliseconds of a 16-bit mono WAV."""
    with wave.open(str(wav_path), "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        if nch != 1 or sw != 2 or sr <= 0 or nframes <= 0:
            return -120.0
        tail_frames = max(1, min(nframes, int(round(sr * float(tail_ms) / 1000.0))))
        wf.setpos(nframes - tail_frames)
        raw = wf.readframes(tail_frames)
    import numpy as np

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    return _rms_db(samples)


def _pad_wav_trailing_silence(src_wav: Path, dst_wav: Path, pad_s: float = 0.45) -> tuple[int, int]:
    """Write a 16-bit mono WAV copy with `pad_s` seconds of trailing zero silence; return `(orig_frames, sr)`."""
    with wave.open(str(src_wav), "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    pad_frames = max(0, int(round(sr * float(pad_s))))
    pad_bytes = b"\x00" * (pad_frames * nch * sw)
    with wave.open(str(dst_wav), "wb") as wf:
        wf.setnchannels(nch)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(raw + pad_bytes)
    return nframes, sr


def _postprocess_vc_waveform(wav, sr: int, torch_mod, *, fade_ms: float = 10.0, peak_limit: float = 0.98) -> bytes:
    """Apply clean 10ms edge fade-in/out and peak-limit only if peak > 0.98; return 16-bit mono PCM."""
    x = _fade_vc_waveform(wav, sr, torch_mod, fade_ms=fade_ms)
    return _finalize_vc_pcm(x, torch_mod, peak_limit=peak_limit)


def _split_wav_on_silences(
    wav_path: Path,
    work_dir: Path,
    *,
    max_s: float = 24.0,
    target_min_s: float = 14.0,
    tail_min_s: float = 5.0,
) -> list[Path]:
    """Split a continuous 16-bit mono WAV at silence valleys so ChatterboxVC stays well-conditioned.

    Returns `[wav_path]` untouched when duration <= `max_s`. Uses pure numpy + stdlib `wave`.
    """
    with wave.open(str(wav_path), "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        if nch != 1 or sw != 2 or sr <= 0 or nframes <= 0:
            return [wav_path]
        if nframes / float(sr) <= max_s:
            return [wav_path]
        raw = wf.readframes(nframes)

    import numpy as np

    samples = np.frombuffer(raw, dtype=np.int16)
    nframes = int(samples.shape[0])
    if nframes / float(sr) <= max_s:
        return [wav_path]

    frame_n = max(1, int(round(sr * 0.020)))
    num_frames = nframes // frame_n
    if num_frames <= 0:
        return [wav_path]
    trimmed = samples[:num_frames * frame_n].astype(np.float32) / 32768.0
    frames = trimmed.reshape(num_frames, frame_n)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    rms_db = 20.0 * np.log10(np.maximum(rms, 1e-6))

    min_sil_frames = max(1, int(round(0.25 * sr / frame_n)))
    quiet = rms_db < -36.0
    valleys: list[int] = []
    idx = 0
    while idx < num_frames:
        if not quiet[idx]:
            idx += 1
            continue
        end = idx
        while end < num_frames and quiet[end]:
            end += 1
        if end - idx >= min_sil_frames:
            mid_sample = int(((idx + end) / 2.0) * frame_n)
            valleys.append(min(max(mid_sample, 0), nframes))
        idx = end

    max_n = int(round(max_s * sr))
    min_n = int(round(target_min_s * sr))
    tail_n = int(round(tail_min_s * sr))
    cuts: list[int] = []
    pos = 0
    while nframes - pos > max_n:
        lo = pos + min_n
        hi = pos + max_n
        hi_tail = nframes - tail_n
        hi_eff = min(hi, hi_tail) if hi_tail >= lo else hi

        cand = [v for v in valleys if lo <= v <= hi_eff]
        if cand:
            cut = cand[-1]
        else:
            f_lo = max(0, min(num_frames - 1, lo // frame_n))
            f_hi = max(f_lo + 1, min(num_frames, (hi_eff + frame_n - 1) // frame_n))
            best_f = f_lo + int(np.argmin(rms_db[f_lo:f_hi]))
            cut = int(best_f * frame_n + frame_n // 2)
            cut = min(max(cut, lo), hi_eff)
        if cut <= pos or cut >= nframes:
            break
        cuts.append(cut)
        pos = cut

    if not cuts:
        return [wav_path]

    work_dir.mkdir(parents=True, exist_ok=True)
    bounds = [0, *cuts, nframes]
    stem = wav_path.stem.lstrip(".") or "chunk"
    seg_paths: list[Path] = []
    for k in range(len(bounds) - 1):
        a, b = bounds[k], bounds[k + 1]
        if b <= a:
            continue
        seg_path = work_dir / f".az_seg_{stem}_{k:03d}.wav"
        _write_pcm_wav(seg_path, samples[a:b].tobytes(), sr)
        seg_paths.append(seg_path)
    return seg_paths or [wav_path]


def _accepts_kwarg(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def enable_windows_pread_loader(tts_module, load_file) -> None:
    """Keep Chatterbox model weights off safetensors' Windows mmap path."""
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


def load_chatterbox_vc(device: str):
    """Load ChatterboxVC with the Windows safetensors pread guard."""
    import chatterbox.vc as vc_mod
    from safetensors.torch import load_file as safetensors_load_file

    enable_windows_pread_loader(vc_mod, safetensors_load_file)
    return vc_mod.ChatterboxVC.from_pretrained(device=device)


def _retry_after_seconds(headers, default_delay: float) -> float:
    if headers is None:
        return default_delay
    raw = headers.get("Retry-After")
    if not raw:
        return default_delay
    try:
        val = float(str(raw).strip())
    except ValueError:
        return default_delay
    if not math.isfinite(val) or val < 0:
        return default_delay
    return min(val, 60.0)


def _is_timeout_exc(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
        return True
    return False


def _azure_synth_wav(
    ssml: str,
    *,
    key: str,
    region: str,
    out_wav: Path,
    timeout: float = 60.0,
    max_retries: int = 3,
    sleep_fn=time.sleep,
) -> None:
    """Synthesize SSML via Azure Neural Speech REST API into 24kHz mono PCM WAV.

    Retries transient HTTP 429 / 5xx / timeout up to `max_retries` times with exponential backoff
    (respecting numeric `Retry-After` if present). Redacts `key` in all error messages.
    """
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
    attempts = max(1, int(max_retries) + 1)
    for attempt in range(attempts):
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
            body = _redact_key(body, key)
            msg = f"azure HTTP {code}" + (f": {body}" if body else "")
            last_exc = RuntimeError(msg)
            if attempt < attempts - 1 and (code == 429 or 500 <= code < 600):
                delay = _retry_after_seconds(getattr(exc, "headers", None), 1.0 * (2 ** attempt))
                sleep_fn(delay)
                continue
            raise last_exc from None
        except Exception as exc:
            err = _redact_key(f"{type(exc).__name__}: {exc}", key)
            last_exc = RuntimeError(err)
            if attempt < attempts - 1 and _is_timeout_exc(exc):
                sleep_fn(1.0 * (2 ** attempt))
                continue
            raise last_exc from None
    if last_exc is not None:
        raise last_exc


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
    use_rep_penalty = _accepts_kwarg(model.generate, "repetition_penalty")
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
            gen_kwargs = {
                "language_id": language_id,
                "exaggeration": exaggeration,
                "cfg_weight": cfg_weight,
                "temperature": temperature,
            }
            if use_rep_penalty:
                gen_kwargs["repetition_penalty"] = 2.0
            # Chatterbox updates the cached emotion tensor for each chunk's exaggeration.
            wav = model.generate(text, **gen_kwargs)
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
    _write_pcm_wav(out_dir / f"chunk_{i:05d}.wav", best_pcm, int(model.sr))
    msg = {"i": i, "sec": round(best_sec, 4), "sr": int(model.sr)}
    if retries_used > 0:
        msg["retries"] = retries_used
    if best_reason is not None:
        msg["warning"] = best_reason
    return msg


def _run_azure_omni_vc(job: dict, out_dir: Path, prompt: str | None, torch_mod) -> int:
    azure_cfg = job.get("azure_omni_vc") or {}
    azure_key = os.environ.get("AZURE_SPEECH_KEY") or ""
    azure_region = os.environ.get("AZURE_SPEECH_REGION") or ""
    if not azure_key or not azure_region:
        print(json.dumps({"error": "AZURE_SPEECH_KEY and AZURE_SPEECH_REGION are required for azure_omni_vc"}), flush=True)
        return 1

    device = job.get("device") or ("mps" if torch_mod.backends.mps.is_available() else "cpu")
    try:
        vc_model = load_chatterbox_vc(device=device)
        if prompt:
            vc_model.set_target_voice(prompt)
        print(json.dumps({"ready": True, "device": device, "sr": int(vc_model.sr), "engine": "azure_omni_vc"}), flush=True)
    except Exception as exc:
        print(json.dumps({"error": f"vc_init: {_redact_key(repr(exc), azure_key)[:240]}"}), flush=True)
        return 1

    az_timeout = float(azure_cfg.get("timeout") or 90.0)
    max_retries = max(0, int(azure_cfg.get("max_retries", 3)))
    for i, ch in enumerate(job["chunks"]):
        ssml_text = ch.get("ssml") or ""
        if not ssml_text:
            print(json.dumps({"i": i, "error": "missing ssml for azure_omni_vc chunk"}), flush=True)
            continue
        tmp_wav = out_dir / f".azure_tmp_{i:05d}.wav"
        retry_wav = out_dir / f".azure_tmp_retry_{i:05d}.wav"
        seg_paths: list[Path] = []
        padded_paths: list[Path] = []
        tail_retried = False
        try:
            _azure_synth_wav(
                ssml_text,
                key=azure_key,
                region=azure_region,
                out_wav=tmp_wav,
                timeout=az_timeout,
                max_retries=max_retries,
            )
            active_wav = tmp_wav
            tail_db = _wav_tail_rms_db(tmp_wav, tail_ms=100.0)
            if tail_db > -32.0:
                tail_retried = True
                _azure_synth_wav(
                    ssml_text,
                    key=azure_key,
                    region=azure_region,
                    out_wav=retry_wav,
                    timeout=az_timeout,
                    max_retries=max_retries,
                )
                if _wav_tail_rms_db(retry_wav, tail_ms=100.0) < tail_db:
                    active_wav = retry_wav
            seg_paths = _split_wav_on_silences(active_wav, out_dir)
            vc_parts = []
            vc_sr = int(vc_model.sr)
            for k, seg in enumerate(seg_paths):
                padded_seg = out_dir / f".az_pad_{i:05d}_{k:03d}.wav"
                padded_paths.append(padded_seg)
                orig_frames, seg_sr = _pad_wav_trailing_silence(seg, padded_seg, pad_s=0.45)
                seg_wav = vc_model.generate(audio=str(padded_seg))
                x = seg_wav.detach().cpu().reshape(-1)
                keep_frames = min(int(x.shape[-1]), orig_frames + int(round(0.08 * seg_sr)))
                if keep_frames < int(x.shape[-1]):
                    x = x[:keep_frames]
                vc_parts.append(_fade_vc_waveform(x, vc_sr, torch_mod, fade_ms=10.0))
            full_wav = vc_parts[0] if len(vc_parts) == 1 else torch_mod.cat(vc_parts, dim=0)
            pcm = _finalize_vc_pcm(full_wav, torch_mod, peak_limit=0.98)
            sec = full_wav.shape[-1] / float(vc_sr)
            _write_pcm_wav(out_dir / f"chunk_{i:05d}.wav", pcm, vc_sr)
            msg = {"i": i, "sec": round(sec, 4), "sr": vc_sr, "engine": "azure_omni_vc"}
            if len(seg_paths) > 1:
                msg["segments"] = len(seg_paths)
            if tail_retried:
                msg["tail_retried"] = True
            print(json.dumps(msg), flush=True)
        except Exception as exc:
            # NO silent fallback to Chatterbox T3 — surface the error cleanly.
            print(json.dumps({"i": i, "error": _redact_key(repr(exc), azure_key)}), flush=True)
        finally:
            for p in (*padded_paths, *seg_paths, retry_wav, tmp_wav):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
    return 0


def main() -> int:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    import torch
    if int(job.get("threads") or 0) > 0:
        torch.set_num_threads(int(job["threads"]))

    prompt = job.get("audio_prompt") or None
    if isinstance(job.get("azure_omni_vc"), dict):
        return _run_azure_omni_vc(job, out_dir, prompt, torch)

    import chatterbox.mtl_tts  # noqa: F401 - fail before probing torch.backends if unavailable

    device = job.get("device") or ("mps" if torch.backends.mps.is_available() else "cpu")
    model = load_multilingual_v3(device=device)
    print(json.dumps({"ready": True, "device": device, "sr": int(model.sr)}), flush=True)

    import random
    import numpy as np

    def _set_seed(seed_val: int) -> None:
        torch.manual_seed(seed_val)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed_val)
        np.random.seed(seed_val)
        random.seed(seed_val)

    _install_alignment_telemetry()

    prompt_state = {"path": prompt}
    temperature = float(job.get("temperature", 0.8))
    max_retries = max(0, int(job.get("max_retries", 3)))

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
