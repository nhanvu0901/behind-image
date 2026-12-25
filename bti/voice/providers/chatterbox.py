"""The real voice runs BTI's stand-alone Chatterbox worker in the configured voice Python. The worker takes a job file
and writes one WAV per chunk. `config/server.json` can select a different worker script.

Job file: {"chunks": [{"text", "exaggeration", "cfg_weight", "seed"}], "out_dir", "audio_prompt", "temperature", "device", "seed"}.
The worker writes `out_dir/chunk_<i:05d>.wav` and prints one JSON line per chunk: {"i", "sec", "sr"} or {"i", "error"}.
Every chunk carries its own seed, so a sentence sounds the same wherever it stands in a part."""
from __future__ import annotations

import json
import os
import threading
import time
import wave
from pathlib import Path

from ..errors import VoiceError
from bti.fsio import atomic_replace


def wav_seconds(path: Path, *, complete: bool = False) -> float | None:
    """Duration of a WAV file, None when it is missing, empty or not a WAV."""
    try:
        with wave.open(str(path), "rb") as wf:
            n, sr = wf.getnframes(), wf.getframerate()
            if complete and len(wf.readframes(n)) != n * wf.getnchannels() * wf.getsampwidth():
                return None
        return n / sr if n > 0 and sr > 0 else None
    except (OSError, EOFError, wave.Error):
        return None


class ChatterboxProvider:
    name = "chatterbox"

    def __init__(self, worker: dict):
        self.w = worker
        self.timing: dict = {}

    def command(self, job_file: Path) -> list[str]:
        return [self.w["python"], "-B", self.w["worker"], str(job_file)]

    def job(self, chunks, out_dir: Path) -> dict:
        w = self.w
        rows = []
        for c in chunks:
            row = {
                "text": c.spoken,
                "exaggeration": float(w["exaggeration"]),
                "cfg_weight": float(w["cfg_weight"]),
                "seed": int(c.seed),
            }
            ssml_text = getattr(c, "ssml", "")
            if ssml_text:
                row["ssml"] = ssml_text
            rows.append(row)
        job = {"chunks": rows,
                "out_dir": str(out_dir), "audio_prompt": w["reference"], "temperature": float(w["temperature"]),
                "device": w["device"], "seed": 42}
        threads = int(w.get("threads_per_worker") or 0)
        if threads > 0:
            job["threads"] = threads
        az = w.get("azure")
        if isinstance(az, dict) and az.get("enabled") and az.get("region"):
            # Copy only non-secret fields; AZURE_SPEECH_KEY is passed solely via subprocess env.
            job["azure"] = {
                "enabled": True,
                "region": str(az["region"]),
                "voice": str(az.get("voice") or "en-US-BrianMultilingualNeural"),
                "ipa_voice": str(az.get("ipa_voice") or "en-US-GuyNeural"),
                "rate": str(az.get("rate") or "0%"),
                "timeout": float(az.get("timeout") or 30),
            }
        return job

    def _worker_env(self, threads: int = 0) -> dict[str, str]:
        from bti.script.env import get_key
        env = dict(os.environ)
        if threads > 0:
            env.update(OMP_NUM_THREADS=str(threads), MKL_NUM_THREADS=str(threads))
        az = self.w.get("azure")
        if isinstance(az, dict) and az.get("enabled"):
            key = get_key("AZURE_SPEECH_KEY")
            region = str(az.get("region") or get_key("AZURE_SPEECH_REGION") or "")
            if key:
                env["AZURE_SPEECH_KEY"] = key
            if region:
                env["AZURE_SPEECH_REGION"] = region
        return env

    def synth(self, chunks, dest_dir: Path, ctx, workdir: Path | None = None) -> dict:
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        work = Path(workdir or ctx.workdir) / "chatterbox"
        workers = max(1, int(self.w.get("workers") or 1))
        threads = int(self.w.get("threads_per_worker") or 0)
        if workers >= 2 and len(chunks) >= 2:
            return self._parallel(chunks, dest_dir, ctx, work, workers, threads)
        out_dir = work / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("chunk_*.wav"):
            try:
                old.unlink()
            except OSError:
                pass
        job_file = work / "job.json"
        job_file.write_text(json.dumps(self.job(chunks, out_dir), ensure_ascii=False), encoding="utf-8")
        errors: dict[int, str] = {}
        done = {"n": 0}
        t0 = time.monotonic()
        part_stop_seconds = float(self.w.get("part_stop_seconds", 28 * 60))
        self.stopped_cleanly = False
        self.timing = {"load_s": None, "total_s": None, "chunks": 0}

        def on_line(line: str) -> None:
            line = (line or "").strip()
            if not line.startswith("{"):
                return
            try:
                d = json.loads(line)
            except ValueError:
                return
            if not isinstance(d, dict):
                return
            if d.get("ready"):
                self.timing["load_s"] = round(time.monotonic() - t0, 1)
                engine = d.get("engine")
                if engine:
                    ctx.log("voice model (%s) ready after %.1f s" % (engine, self.timing["load_s"]))
                else:
                    ctx.log("voice model ready after %.1f s" % self.timing["load_s"])
                return
            if d.get("fallback"):
                ctx.log("chunk %s fell back to chatterbox: %s" % (d.get("i"), str(d["fallback"])[:200]))
            if "error" in d and isinstance(d.get("i"), int):
                errors[d["i"]] = str(d["error"])[:300]
                done["n"] += 1
            elif isinstance(d.get("i"), int) and "sec" in d:
                done["n"] += 1
                now = time.monotonic()
                if now - t0 >= part_stop_seconds and not self.stopped_cleanly:
                    self.stopped_cleanly = True
                    if hasattr(ctx, "_run") and ctx._run is not None:
                        ctx._run.kill_children()
            else:
                return
            ctx.progress(min(done["n"] / max(len(chunks), 1), 1.0), f"{done['n']}/{len(chunks)}")

        env = self._worker_env(threads)
        rc = ctx.run_process(self.command(job_file), cwd=str(work), env=env, on_line=on_line)
        self.timing["total_s"] = round(time.monotonic() - t0, 1)
        self.timing["chunks"] = done["n"]
        ctx.log("voice part: %s" % json.dumps(self.timing))
        res: dict[str, dict] = {}
        for i, c in enumerate(chunks):
            src = out_dir / f"chunk_{i:05d}.wav"
            sec = wav_seconds(src)
            if sec is None:
                why = errors.get(i) or ("the voice worker stopped (exit code %s)" % rc if rc else "the voice worker wrote no audio")
                res[c.id] = {"ok": False, "error": why}
                continue
            try:
                atomic_replace(src, dest_dir / f"{c.id}.wav")
            except OSError as e:              # a file that cannot be finished fails this chunk only; the next part retries it
                res[c.id] = {"ok": False, "error": "the audio file could not be finished: %s" % type(e).__name__}
                continue
            res[c.id] = {"ok": True, "sec": sec}
        if not any(r["ok"] for r in res.values()) and rc and not ctx.cancelled() and not self.stopped_cleanly:
            raise VoiceError("voice_worker_failed", "the voice worker failed (exit code %s)" % rc)
        return res


    def _parallel(self, chunks, dest_dir, ctx, work, workers, threads):
        n = min(workers, len(chunks))
        buckets = [chunks[wi::n] for wi in range(n)]
        env = self._worker_env(threads)
        lock = threading.Lock()
        done = {"n": 0}
        errors = {}
        load_times = []
        exits = {}
        t0 = time.monotonic()
        part_stop_seconds = float(self.w.get("part_stop_seconds", 28 * 60))
        self.stopped_cleanly = False

        # Prepare all isolated workspaces before starting any child. An I/O
        # failure cannot leave a running sibling or reuse a leftover WAV.
        for wi, bucket in enumerate(buckets):
            folder = work / f"w{wi}"
            out_dir = folder / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            for old in out_dir.glob("chunk_*.wav"):
                old.unlink()
            (folder / "job.json").write_text(json.dumps(self.job(bucket, out_dir), ensure_ascii=False), encoding="utf-8")

        def worker(wi, bucket):
            folder = work / f"w{wi}"
            job_file = folder / "job.json"

            def on_line(line):
                try:
                    d = json.loads(line)
                except ValueError:
                    return
                if not isinstance(d, dict):
                    return
                with lock:
                    if d.get("ready"):
                        load_times.append(round(time.monotonic() - t0, 1))
                        engine = d.get("engine")
                        if engine:
                            ctx.log("voice model (%s) ready after %.1f s" % (engine, load_times[-1]))
                        else:
                            ctx.log("voice model ready after %.1f s" % load_times[-1])
                        return
                    if d.get("fallback"):
                        ctx.log("chunk %s fell back to chatterbox: %s" % (d.get("i"), str(d["fallback"])[:200]))
                    i = d.get("i")
                    if not isinstance(i, int) or not 0 <= i < len(bucket):
                        return
                    if "error" in d:
                        errors[wi, i] = str(d["error"])[:300]
                    elif "sec" not in d:
                        return
                    done["n"] += 1
                    stop = time.monotonic() - t0 >= part_stop_seconds and not self.stopped_cleanly
                    if stop:
                        self.stopped_cleanly = True
                    ctx.progress(min(done["n"] / len(chunks), 1.0), f"{done['n']}/{len(chunks)}")
                if stop:
                    ctx._run.kill_children()

            return ctx.run_process(self.command(job_file), cwd=str(folder), env=env,
                                   on_line=on_line, separate_stderr=True, on_stderr=None)

        def run(wi, bucket):
            try:
                rc = worker(wi, bucket)
            except Exception as exc:
                rc = -1
                with lock:
                    for i in range(len(bucket)):
                        errors.setdefault((wi, i), str(exc)[:300])
            with lock:
                exits[wi] = rc

        running = [threading.Thread(target=run, args=(wi, bucket), daemon=True)
                   for wi, bucket in enumerate(buckets)]
        for thread in running:
            thread.start()
        for thread in running:
            # Recheck the stop flag while joining in case a worker was still
            # launching when another worker reached the part boundary.
            while thread.is_alive():
                thread.join(0.1)
                with lock:
                    stopped = self.stopped_cleanly
                if stopped:
                    ctx._run.kill_children()

        self.timing = {"load_s": max(load_times, default=None),
                       "total_s": round(time.monotonic() - t0, 1), "chunks": done["n"]}
        ctx.log("voice part: %s" % json.dumps(self.timing))
        res = {}
        for wi, bucket in enumerate(buckets):
            rc = exits[wi]
            for i, c in enumerate(bucket):
                src = work / f"w{wi}" / "out" / f"chunk_{i:05d}.wav"
                sec = wav_seconds(src, complete=True)
                if sec is None:
                    why = errors.get((wi, i)) or ("the voice worker stopped (exit code %s)" % rc if rc else "the voice worker wrote no audio")
                    res[c.id] = {"ok": False, "error": why}
                    continue
                try:
                    atomic_replace(src, dest_dir / f"{c.id}.wav")
                except OSError as e:
                    res[c.id] = {"ok": False, "error": "the audio file could not be finished: %s" % type(e).__name__}
                    continue
                res[c.id] = {"ok": True, "sec": sec}
        rc = next((rc for rc in exits.values() if rc), 0)
        if not any(r["ok"] for r in res.values()) and rc and not ctx.cancelled() and not self.stopped_cleanly:
            raise VoiceError("voice_worker_failed", "the voice worker failed (exit code %s)" % rc)
        return res
