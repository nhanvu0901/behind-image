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
import sys
from pathlib import Path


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


def main() -> int:
    job = json.loads(Path(sys.argv[1]).read_text())
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    import wave

    import torch
    if int(job.get("threads") or 0) > 0:
        torch.set_num_threads(int(job["threads"]))
    import chatterbox.mtl_tts  # noqa: F401 - fail before probing torch.backends if unavailable

    def _save_wav(path: Path, wav, sr: int) -> None:
        """Write float32 [-1,1] as 16-bit PCM. torchaudio.save is NOT used: torchaudio 2.11
        routes it through TorchCodec, which is another native dependency to install and
        keep matched to torch — for mono 16-bit the stdlib does the whole job."""
        x = wav.detach().cpu().reshape(-1).clamp(-1.0, 1.0)
        pcm = (x * 32767.0).round().to(torch.int16).numpy().tobytes()
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sr))
            wf.writeframes(pcm)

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

    prompt = job.get("audio_prompt") or None
    temperature = float(job.get("temperature", 0.8))
    for i, ch in enumerate(job["chunks"]):
        seed = ch.get("seed")
        if seed is None and job.get("seed") is not None:
            seed = int(job["seed"]) + i * 1000
        if seed is not None:
            _set_seed(int(seed))
        try:
            text = ch["text"]
            language_id = str(ch.get("language_id") or job.get("language_id") or "en")
            exaggeration = float(ch.get("exaggeration", 0.5))
            cfg_weight = float(ch.get("cfg_weight", 0.5))
            if prompt is not None:
                model.prepare_conditionals(prompt, exaggeration=exaggeration)
                prompt = None  # A successful preparation supplies the reference for the rest of the job.
            # Chatterbox updates the cached emotion tensor for each chunk's exaggeration.
            wav = model.generate(
                text,
                language_id=language_id,
                exaggeration=exaggeration,
                cfg_weight=cfg_weight,
                temperature=temperature,
            )
            path = out_dir / f"chunk_{i:05d}.wav"
            _save_wav(path, wav, model.sr)
            sec = wav.shape[-1] / float(model.sr)
            print(json.dumps({"i": i, "sec": round(sec, 4), "sr": int(model.sr)}), flush=True)
        except Exception as exc:                      # one bad chunk must not lose the run
            print(json.dumps({"i": i, "error": repr(exc)}), flush=True)
    return 0


if __name__ == "__main__":
    # Direct execution adds this directory to sys.path. The sibling BTI provider
    # would then shadow the Chatterbox package installed in the voice Python.
    if sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
        sys.path.pop(0)
    raise SystemExit(main())
