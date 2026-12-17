"""The real provider against a scripted child process (no model): the job file, the protocol lines, the moving of files."""
import json
import subprocess
import sys
import wave
from pathlib import Path

from bti.voice import files
from bti.voice.chunks import build_chunks
from bti.voice.config import load_voice_config, voice_worker, aligner_config
from bti.voice.providers import resolve
from bti.voice.providers.chatterbox import ChatterboxProvider, wav_seconds
from bti.voice.providers.fake import write_wav, tone_samples
from conftest import FakeCtx, make_narration

W = {"python": "py", "worker": "w.py", "reference": "/x/ref.wav", "exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7, "device": "cpu"}
BUNDLED_WORKER = Path(__file__).resolve().parents[2] / "bti" / "voice" / "providers" / "_bti_chatterbox_worker.py"


def chunks():
    return build_chunks(make_narration(), {}, load_voice_config(), "s")[:3]


def test_job_file_has_one_seed_per_chunk_and_the_settings(tmp_path):
    p = ChatterboxProvider(W)
    cs = chunks()
    job = p.job(cs, tmp_path / "out")
    assert [c["seed"] for c in job["chunks"]] == [c.seed for c in cs]
    assert [c["text"] for c in job["chunks"]] == [c.spoken for c in cs]
    assert job["audio_prompt"] == "/x/ref.wav" and job["temperature"] == 0.7 and job["chunks"][0]["exaggeration"] == 0.35
    assert p.command(tmp_path / "job.json") == ["py", "-B", "w.py", str(tmp_path / "job.json")]


def test_synth_moves_files_and_reports_failures(tmp_path):
    p = resolve("chatterbox", {"voice": {k: v for k, v in W.items() if k != "worker"}})
    cs = chunks()
    ctx = FakeCtx(tmp_path / "w")

    def child(cmd, on_line):
        work = tmp_path / "w" / "chatterbox"
        assert BUNDLED_WORKER.is_file()
        assert cmd == ["py", "-B", str(BUNDLED_WORKER), str(work / "job.json")]
        job = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        out = work / "out"
        assert job == ChatterboxProvider(W).job(cs, out)
        on_line(json.dumps({"ready": True, "device": "cpu", "sr": 24000}))
        for i in (0, 2):                               # chunk 1 fails
            write_wav(out / f"chunk_{i:05d}.wav", tone_samples("hello there", 3))
            on_line(json.dumps({"i": i, "sec": 0.5, "sr": 24000}))
        on_line(json.dumps({"i": 1, "error": "boom"}))
        on_line("some log line")
        return 0
    ctx.on_process = child
    res = p.synth(cs, files.chunks_dir(tmp_path), ctx)
    assert res[cs[0].id]["ok"] and res[cs[2].id]["ok"]
    assert not res[cs[1].id]["ok"] and res[cs[1].id]["error"] == "boom"
    assert wav_seconds(files.chunk_path(tmp_path, cs[0].id)) > 0
    assert ctx.progress_log[-1][0] == 1.0
    assert p.timing["load_s"] is not None


def test_bundled_worker_imports_chatterbox_from_the_voice_environment(tmp_path):
    packages = tmp_path / "packages"
    chatterbox = packages / "chatterbox"
    chatterbox.mkdir(parents=True)
    (packages / "torch.py").touch()
    (chatterbox / "__init__.py").touch()
    (chatterbox / "tts.py").write_text("raise SystemExit('fake Chatterbox reached')\n", encoding="utf-8")
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"chunks": [], "out_dir": str(tmp_path / "out")}), encoding="utf-8")

    # Reproduce how a direct script launch puts the script's directory ahead of site-packages.
    direct_script = """
import runpy
import sys
from pathlib import Path

worker, job_file, packages = sys.argv[1:]
sys.argv = [worker, job_file]
sys.path[:0] = [str(Path(worker).parent), packages]
runpy.run_path(worker, run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-B", "-c", direct_script, str(BUNDLED_WORKER), str(job), str(packages)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.stderr.strip() == "fake Chatterbox reached"


def test_worker_crash_with_nothing_written_raises(tmp_path):
    import pytest
    from bti.voice.errors import VoiceError
    ctx = FakeCtx(tmp_path / "w")
    ctx.on_process = lambda cmd, on_line: 3
    with pytest.raises(VoiceError) as e:
        ChatterboxProvider(W).synth(chunks(), files.chunks_dir(tmp_path), ctx)
    assert e.value.code == "voice_worker_failed"


def test_server_config_keys():
    srv = {"voice": {"python": "p", "worker": "w", "reference_voice": "r.wav", "temperature": 0.6},
           "aligner": {"python": "ap", "model": "small.en"}}
    w = voice_worker(srv)
    assert w["worker"] == "w"
    assert w["reference"] == "r.wav" and w["temperature"] == 0.6 and w["exaggeration"] == 0.35
    assert aligner_config(srv)["model"] == "small.en"
    assert voice_worker({"voice": None}) is None and aligner_config({"aligner": None}) is None


def test_parallel_workers_split_round_robin_and_set_threads(tmp_path):
    import threading

    cs = chunks()
    barrier = threading.Barrier(2)
    ctx = FakeCtx(tmp_path / "work")
    seen = {}

    def process(cmd, cwd, env, on_line, *, separate_stderr, on_stderr):
        job = json.loads(Path(cmd[-1]).read_text())
        wi = int(Path(cwd).name[1:])
        seen[wi] = job
        assert job["threads"] == 4
        assert env["OMP_NUM_THREADS"] == env["MKL_NUM_THREADS"] == "4"
        assert separate_stderr and on_stderr is None
        barrier.wait(5)
        on_line('{"ready": true}')
        for i, _ in enumerate(job["chunks"]):
            write_wav(Path(job["out_dir"]) / f"chunk_{i:05d}.wav", tone_samples("test", 3))
            on_line(json.dumps({"i": i, "sec": 1}))
        return 0

    ctx.run_process = process
    provider = ChatterboxProvider({**W, "workers": 2, "threads_per_worker": 4})
    dest = tmp_path / "dest"
    res = provider.synth(cs, dest, ctx)
    assert set(seen) == {0, 1}
    for wi in seen:
        assert [c["seed"] for c in seen[wi]["chunks"]] == [c.seed for c in cs[wi::2]]
    assert set(res) == {c.id for c in cs}
    assert all(res[c.id]["ok"] and (dest / f"{c.id}.wav").is_file() for c in cs)
    assert provider.timing["chunks"] == len(cs)
    assert provider.timing["load_s"] is not None
    assert ctx.progress_log[-1][0] == 1.0


def test_parallel_worker_failure_preserves_finished_chunks(tmp_path):
    cs = chunks()
    ctx = FakeCtx(tmp_path / "work")

    def process(cmd, cwd, env, on_line, **kwargs):
        job = json.loads(Path(cmd[-1]).read_text())
        if Path(cwd).name == "w1":
            on_line('{"i": 0, "error": "boom"}')
            return 3
        for i, _ in enumerate(job["chunks"]):
            write_wav(Path(job["out_dir"]) / f"chunk_{i:05d}.wav", tone_samples("test", 3))
            on_line(json.dumps({"i": i, "sec": 1}))
        return 0

    ctx.run_process = process
    res = ChatterboxProvider({**W, "workers": 2}).synth(cs, tmp_path / "dest", ctx)
    assert res[cs[1].id] == {"ok": False, "error": "boom"}
    assert all(res[c.id]["ok"] for c in cs[::2])
    assert not (tmp_path / "dest" / f"{cs[1].id}.wav").exists()


def test_parallel_part_stop_kills_both_workers_and_keeps_audio(tmp_path):
    import threading
    from types import SimpleNamespace

    cs = chunks()
    ctx = FakeCtx(tmp_path / "work")
    ready = threading.Barrier(2)
    killed = threading.Event()
    ctx._run = SimpleNamespace(kill_children=killed.set)

    def process(cmd, cwd, env, on_line, **kwargs):
        job = json.loads(Path(cmd[-1]).read_text())
        ready.wait(5)
        if Path(cwd).name == "w0":
            write_wav(Path(job["out_dir"]) / "chunk_00000.wav", tone_samples("test", 3))
            on_line('{"i": 0, "sec": 1}')
        assert killed.wait(5)
        return -1

    ctx.run_process = process
    p = ChatterboxProvider({**W, "workers": 2, "part_stop_seconds": 0})
    res = p.synth(cs, tmp_path / "dest", ctx)
    assert p.stopped_cleanly and killed.is_set()
    assert res[cs[0].id]["ok"]
    assert all(not res[c.id]["ok"] for c in cs[1:])


def test_worker_count_and_threads_do_not_change_chunk_signature():
    from bti.voice.plan import settings_signature

    assert settings_signature("chatterbox", W) == settings_signature(
        "chatterbox", {**W, "workers": 2, "threads_per_worker": 4})
    defaults = voice_worker({"voice": W})
    assert defaults["workers"] == 1 and defaults["threads_per_worker"] == 0


def test_parallel_stopped_worker_does_not_cache_truncated_wav(tmp_path):
    cs = chunks()
    ctx = FakeCtx(tmp_path / "work")

    def process(cmd, cwd, env, on_line, **kwargs):
        job = json.loads(Path(cmd[-1]).read_text())
        path = Path(job["out_dir"]) / "chunk_00000.wav"
        write_wav(path, tone_samples("test", 3))
        if Path(cwd).name == "w1":
            path.write_bytes(path.read_bytes()[:64])
            return -1
        return 0

    ctx.run_process = process
    res = ChatterboxProvider({**W, "workers": 2}).synth(cs, tmp_path / "dest", ctx)
    assert res[cs[0].id]["ok"]
    assert not res[cs[1].id]["ok"]
    assert not (tmp_path / "dest" / f"{cs[1].id}.wav").exists()
