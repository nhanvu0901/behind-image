"""Whisper alignment worker for foreign-phrase audio splicing.

Runs in the ALIGNER's Python (`.venv-align`, which has faster-whisper), not in the app's.

    python splice_align_worker.py <jobs.json> <out.json> <model> [model_dir]

`jobs.json`: [{"key": str, "wav": str, "prompt": str}, ...].
Loads WhisperModel ONCE, decodes each WAV as a 16 kHz mono float32 numpy array via stdlib `wave`
(never passes a filepath string to `model.transcribe()` because PyAV in `.venv-align` raises
`TypeError: open() got an unexpected keyword argument 'metadata_errors'`), and writes
`{key: [{"w": str, "s": float, "e": float}, ...]}` to `out.json`.
"""
from __future__ import annotations

import json
import sys
import wave


def _load_wav_16k(path: str, np_mod):
    """Read a PCM WAV file as 16 kHz mono float32 numpy array in [-1, 1]."""
    with wave.open(path, "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if nframes <= 0 or sr <= 0 or nch < 1:
        return np_mod.zeros(0, dtype=np_mod.float32)
    if sw == 2:
        data = np_mod.frombuffer(raw, dtype="<i2").astype(np_mod.float32) / 32768.0
    elif sw == 4:
        data = np_mod.frombuffer(raw, dtype="<i4").astype(np_mod.float32) / 2147483648.0
    elif sw == 1:
        data = (np_mod.frombuffer(raw, dtype=np_mod.uint8).astype(np_mod.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"unsupported WAV sample width: {sw}")
    if nch > 1:
        data = data.reshape(-1, nch).mean(axis=1)
    target_sr = 16000
    if sr != target_sr and len(data) > 1:
        out_len = max(1, int(round(len(data) * target_sr / float(sr))))
        x_old = np_mod.linspace(0.0, 1.0, len(data), dtype=np_mod.float64)
        x_new = np_mod.linspace(0.0, 1.0, out_len, dtype=np_mod.float64)
        data = np_mod.interp(x_new, x_old, data).astype(np_mod.float32)
    return data.astype(np_mod.float32, copy=False)


def main(argv: list[str]) -> int:
    jobs_file, out_file, model_name = argv[1:4]
    model_dir = argv[4] if len(argv) > 4 and argv[4] else None
    import numpy as np
    from faster_whisper import WhisperModel

    with open(jobs_file, encoding="utf-8") as fh:
        items = json.load(fh)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", download_root=model_dir, cpu_threads=6)
    out: dict[str, list[dict]] = {}
    for n, item in enumerate(items):
        key = str(item["key"])
        wav_path = str(item["wav"])
        prompt = item.get("prompt") or None
        words: list[dict] = []
        try:
            audio_16k = _load_wav_16k(wav_path, np)
            if len(audio_16k) > 1600:
                segs, _ = model.transcribe(
                    audio_16k,
                    word_timestamps=True,
                    beam_size=5,
                    condition_on_previous_text=False,
                    initial_prompt=prompt,
                )
                for s in segs:
                    for w in (s.words or []):
                        words.append({
                            "w": w.word.strip(),
                            "s": round(float(w.start), 4),
                            "e": round(float(w.end), 4),
                        })
        except Exception:
            words = []
        out[key] = words
        print(json.dumps({"i": n, "of": len(items)}), flush=True)
    with open(out_file, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
