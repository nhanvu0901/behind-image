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
    (chatterbox / "mtl_tts.py").write_text("raise SystemExit('fake Chatterbox reached')\n", encoding="utf-8")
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


def _load_worker_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("_test_bti_chatterbox_worker", BUNDLED_WORKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_enable_windows_pread_loader_patches_safetensors_and_load_file(monkeypatch):
    from types import SimpleNamespace

    worker = _load_worker_module()
    calls = []

    def fake_load(filename, device="cpu", backend="mmap"):
        calls.append((filename, device, backend))
        return {"w": 1}

    monkeypatch.setattr(worker.sys, "platform", "win32")

    mtl = SimpleNamespace(load_safetensors=fake_load)
    worker.enable_windows_pread_loader(mtl, fake_load)
    assert not hasattr(mtl, "load_file")
    assert mtl.load_safetensors("t3.safetensors", device="cpu") == {"w": 1}
    assert calls[-1] == ("t3.safetensors", "cpu", "pread")

    legacy = SimpleNamespace(load_file=fake_load)
    worker.enable_windows_pread_loader(legacy, fake_load)
    assert not hasattr(legacy, "load_safetensors")
    legacy.load_file("t3.safetensors", device="cuda")
    assert calls[-1] == ("t3.safetensors", "cuda", "pread")

    both = SimpleNamespace(load_safetensors=fake_load, load_file=fake_load)
    worker.enable_windows_pread_loader(both, fake_load)
    both.load_safetensors("a.safetensors")
    both.load_file("b.safetensors")
    assert calls[-2:] == [("a.safetensors", "cpu", "pread"), ("b.safetensors", "cpu", "pread")]

    empty = SimpleNamespace()
    worker.enable_windows_pread_loader(empty, fake_load)
    empty.load_file("c.safetensors")
    assert calls[-1] == ("c.safetensors", "cpu", "pread")

    monkeypatch.setattr(worker.sys, "platform", "darwin")
    unchanged = SimpleNamespace(load_safetensors=fake_load)
    worker.enable_windows_pread_loader(unchanged, fake_load)
    assert unchanged.load_safetensors is fake_load


def test_enable_windows_pread_loader_requires_backend_param(monkeypatch):
    from types import SimpleNamespace
    import pytest

    worker = _load_worker_module()
    monkeypatch.setattr(worker.sys, "platform", "win32")

    def old_load(filename, device="cpu"):
        return {}

    with pytest.raises(RuntimeError, match="safetensors >= 0.8"):
        worker.enable_windows_pread_loader(SimpleNamespace(load_safetensors=old_load), old_load)


def test_load_multilingual_v3_uses_upstream_t3_model_when_supported(monkeypatch):
    import types

    worker = _load_worker_module()
    seen = {}

    def fake_safetensors_load(filename, device="cpu", backend="mmap"):
        seen["backend"] = backend
        return {}

    class FakeModel:
        @classmethod
        def from_pretrained(cls, device="cpu", t3_model="v2"):
            seen["from_pretrained"] = (device, t3_model, fake_mtl.load_safetensors("x.safetensors"))
            return "upstream-v3"

    fake_mtl = types.ModuleType("chatterbox.mtl_tts")
    fake_mtl.ChatterboxMultilingualTTS = FakeModel
    fake_mtl.load_safetensors = fake_safetensors_load

    fake_chatterbox = types.ModuleType("chatterbox")
    fake_chatterbox.mtl_tts = fake_mtl
    fake_safetensors_torch = types.ModuleType("safetensors.torch")
    fake_safetensors_torch.load_file = fake_safetensors_load
    fake_safetensors = types.ModuleType("safetensors")
    fake_safetensors.torch = fake_safetensors_torch

    monkeypatch.setattr(worker.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "chatterbox", fake_chatterbox)
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", fake_mtl)
    monkeypatch.setitem(sys.modules, "safetensors", fake_safetensors)
    monkeypatch.setitem(sys.modules, "safetensors.torch", fake_safetensors_torch)

    assert worker.load_multilingual_v3("cpu") == "upstream-v3"
    assert seen["from_pretrained"] == ("cpu", "v3", {})
    assert seen["backend"] == "pread"


def test_load_multilingual_v3_falls_back_for_legacy_017_with_pread(monkeypatch, tmp_path):
    import types

    worker = _load_worker_module()
    ckpt = tmp_path / "ckpt"
    ckpt.mkdir()
    (ckpt / "conds.pt").write_bytes(b"conds")

    calls = []

    class FakeComponent:
        def __init__(self, kind, *args):
            self.kind = kind
            self.args = args
            self.state = None
            self.device = None
            self.eval_called = False

        def load_state_dict(self, state):
            self.state = state

        def to(self, device):
            self.device = device
            return self

        def eval(self):
            self.eval_called = True
            return self

    class FakeConds:
        def __init__(self, path, map_location):
            self.path = path
            self.map_location = map_location
            self.device = None

        @classmethod
        def load(cls, path, map_location=None):
            return cls(path, map_location)

        def to(self, device):
            self.device = device
            return self

    class FakeLegacyModel:
        @classmethod
        def from_pretrained(cls, device="cpu"):
            raise AssertionError("legacy from_pretrained must not be called")

        def __init__(self, t3, s3gen, ve, tokenizer, device, conds=None):
            self.parts = (t3, s3gen, ve, tokenizer, device, conds)

    def fake_safetensors_load(filename, device="cpu", backend="mmap"):
        calls.append(("load_safetensors", filename, device, backend))
        return {"model": [{"t3_weight": 1}]}

    fake_mtl = types.ModuleType("chatterbox.mtl_tts")
    fake_mtl.REPO_ID = "ResembleAI/chatterbox"
    fake_mtl.ChatterboxMultilingualTTS = FakeLegacyModel
    fake_mtl.load_safetensors = fake_safetensors_load
    fake_mtl.VoiceEncoder = lambda: FakeComponent("ve")
    fake_mtl.T3 = lambda cfg: FakeComponent("t3", cfg)
    fake_mtl.T3Config = types.SimpleNamespace(multilingual=lambda: "mtl-cfg")
    fake_mtl.S3Gen = lambda: FakeComponent("s3gen")
    fake_mtl.MTLTokenizer = lambda path: ("tok", path)
    fake_mtl.Conditionals = FakeConds

    fake_torch = types.ModuleType("torch")
    fake_torch.device = lambda name: f"dev:{name}"
    fake_torch.load = lambda path, map_location=None, weights_only=False: (
        calls.append(("torch.load", Path(path).name, map_location, weights_only)) or {"pt": Path(path).name}
    )

    fake_hf = types.ModuleType("huggingface_hub")
    fake_hf.snapshot_download = lambda repo_id, allow_patterns: (
        calls.append(("snapshot_download", repo_id, allow_patterns)) or str(ckpt)
    )

    fake_chatterbox = types.ModuleType("chatterbox")
    fake_chatterbox.mtl_tts = fake_mtl
    fake_safetensors_torch = types.ModuleType("safetensors.torch")
    fake_safetensors_torch.load_file = fake_safetensors_load
    fake_safetensors = types.ModuleType("safetensors")
    fake_safetensors.torch = fake_safetensors_torch

    monkeypatch.setattr(worker.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "chatterbox", fake_chatterbox)
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", fake_mtl)
    monkeypatch.setitem(sys.modules, "safetensors", fake_safetensors)
    monkeypatch.setitem(sys.modules, "safetensors.torch", fake_safetensors_torch)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    model = worker.load_multilingual_v3("cpu")
    t3, s3gen, ve, tokenizer, device, conds = model.parts
    assert device == "cpu"
    assert calls[0] == (
        "snapshot_download",
        "ResembleAI/chatterbox",
        ["ve.pt", "t3_mtl23ls_v3.safetensors", "s3gen.pt", "grapheme_mtl_merged_expanded_v1.json", "conds.pt", "Cangjie5_TC.json"],
    )
    assert ("load_safetensors", str(ckpt / "t3_mtl23ls_v3.safetensors"), "cpu", "pread") in calls
    assert ("torch.load", "ve.pt", "dev:cpu", True) in calls
    assert ("torch.load", "s3gen.pt", "dev:cpu", True) in calls
    assert t3.args == ("mtl-cfg",) and t3.state == {"t3_weight": 1} and t3.eval_called and t3.device == "cpu"
    assert s3gen.state == {"pt": "s3gen.pt"} and s3gen.eval_called and s3gen.device == "cpu"
    assert ve.state == {"pt": "ve.pt"} and ve.eval_called and ve.device == "cpu"
    assert tokenizer == ("tok", str(ckpt / "grapheme_mtl_merged_expanded_v1.json"))
    assert conds.path == ckpt / "conds.pt" and conds.map_location == "dev:cpu" and conds.device == "cpu"


def test_worker_main_passes_language_id_to_generate(monkeypatch, tmp_path):
    import types

    worker = _load_worker_module()
    gen_calls = []

    class FakeWav:
        shape = (1, 4)

        def detach(self):
            return self

        def cpu(self):
            return self

        def reshape(self, *args):
            return self

        def clamp(self, *args):
            return self

        def __mul__(self, other):
            return self

        def round(self):
            return self

        def to(self, dtype):
            return self

        def numpy(self):
            return self

        def tobytes(self):
            return b"\x00\x00" * 4

    class FakeModel:
        sr = 24000

        def generate(self, text, **kwargs):
            gen_calls.append((text, kwargs))
            return FakeWav()

    fake_torch = types.ModuleType("torch")
    fake_torch.int16 = "int16"
    fake_torch.set_num_threads = lambda n: None
    fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    fake_numpy = types.ModuleType("numpy")
    fake_chatterbox = types.ModuleType("chatterbox")
    fake_chatterbox.mtl_tts = types.ModuleType("chatterbox.mtl_tts")

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setitem(sys.modules, "chatterbox", fake_chatterbox)
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", fake_chatterbox.mtl_tts)
    monkeypatch.setattr(worker, "load_multilingual_v3", lambda device: FakeModel())

    job_file = tmp_path / "job.json"
    out_dir = tmp_path / "out"
    job_file.write_text(
        json.dumps(
            {
                "device": "cpu",
                "out_dir": str(out_dir),
                "temperature": 0.7,
                "chunks": [
                    {"text": "first", "exaggeration": 0.4, "cfg_weight": 0.5},
                    {"text": "second", "exaggeration": 0.4, "cfg_weight": 0.5, "language_id": "fr"},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [str(BUNDLED_WORKER), str(job_file)])
    assert worker.main() == 0
    assert gen_calls == [
        ("first", {"language_id": "en", "exaggeration": 0.4, "cfg_weight": 0.5, "temperature": 0.7}),
        ("second", {"language_id": "fr", "exaggeration": 0.4, "cfg_weight": 0.5, "temperature": 0.7}),
    ]

    gen_calls.clear()
    job_file.write_text(
        json.dumps(
            {
                "device": "cpu",
                "out_dir": str(out_dir),
                "language_id": "vi",
                "chunks": [{"text": "third"}],
            }
        ),
        encoding="utf-8",
    )
    assert worker.main() == 0
    assert gen_calls[0][1]["language_id"] == "vi"


def test_clear_attention_hooks_clears_all_layers_and_tolerates_mocks():
    from types import SimpleNamespace

    worker = _load_worker_module()
    hooks_a = {0: lambda: None, 1: lambda: None}
    hooks_b = {2: lambda: None}
    model = SimpleNamespace(
        t3=SimpleNamespace(
            tfmr=SimpleNamespace(
                layers=[
                    SimpleNamespace(self_attn=SimpleNamespace(_forward_hooks=hooks_a)),
                    SimpleNamespace(self_attn=SimpleNamespace(_forward_hooks=hooks_b)),
                    SimpleNamespace(),
                ]
            )
        )
    )
    worker._clear_attention_hooks(model)
    assert hooks_a == {} and hooks_b == {}
    # Mock models without t3.tfmr.layers do not raise
    worker._clear_attention_hooks(SimpleNamespace())
    worker._clear_attention_hooks(SimpleNamespace(t3=SimpleNamespace()))


def test_check_chunk_audio_cases():
    worker = _load_worker_module()
    sr = 24000
    text_30 = "a" * 30
    silence = [0.0] * (sr * 2)
    loud = [0.2] * (sr * 2)

    # Clean normal chunk (2.0s for 30 chars => 15 cps)
    assert worker._check_chunk_audio(silence, sr, text_30, {"steps": 40, "completed_at": 28, "forced_step": None}) == (None, 0.0)
    # Empty telemetry (non-multilingual mock) stays clean
    assert worker._check_chunk_audio(silence, sr, text_30, {}) == (None, 0.0)

    # Early abort
    reason, score = worker._check_chunk_audio([0.1] * int(sr * 0.5), sr, text_30, {"steps": 12, "completed_at": None})
    assert reason == "early_abort" and score == 100.0

    # Truncated fast
    reason, score = worker._check_chunk_audio([0.1] * int(sr * 0.5), sr, text_30, {})
    assert reason == "truncated_fast" and score == 100.0

    # Slow outlier (4.0s for 30 chars => 7.5 cps)
    reason, score = worker._check_chunk_audio([0.05] * (sr * 4), sr, text_30, {})
    assert reason == "slow_outlier" and score > 0.0

    # Tail hallucination: steps - completed_at >= 26 AND loud tail after (completed_at + 16)/25 s
    wav_tail = [0.0] * int(sr * 2.0) + [0.2] * int(sr * 1.5)  # 3.5s total; completed_at=40 -> tail_start=(56/25)=2.24s
    reason, score = worker._check_chunk_audio(wav_tail, sr, "a" * 40, {"steps": 70, "completed_at": 40, "forced_step": None})
    assert reason == "tail_hallucination" and score == 30.0
    # Same step gap but silent tail -> NOT flagged as tail hallucination
    wav_silent_tail = [0.0] * int(sr * 3.5)
    reason, _ = worker._check_chunk_audio(wav_silent_tail, sr, "a" * 40, {"steps": 70, "completed_at": 40, "forced_step": None})
    assert reason is None

    # Forced tail: forced_step set, steps - completed_at >= 20, loud tail after (completed_at + 14)/25 s
    wav_forced = [0.0] * int(sr * 1.8) + [0.05] * int(sr * 1.2)  # 3.0s; completed_at=38 -> tail_start=2.08s
    reason, score = worker._check_chunk_audio(wav_forced, sr, "a" * 35, {"steps": 60, "completed_at": 38, "forced_step": 60})
    assert reason == "forced_tail" and score == 22.0


def test_worker_retry_reseed_clears_hooks_and_picks_clean_take(monkeypatch, tmp_path, capsys):
    import struct
    import types

    worker = _load_worker_module()

    class PcmWav:
        def __init__(self, samples):
            self._pcm = struct.pack(f"<{len(samples)}h", *[max(-32767, min(32767, int(round(s * 32767)))) for s in samples])
            self.shape = (1, len(samples))

        def detach(self): return self
        def cpu(self): return self
        def reshape(self, *args): return self
        def clamp(self, *args): return self
        def __mul__(self, other): return self
        def round(self): return self
        def to(self, dtype): return self
        def numpy(self): return self
        def tobytes(self): return self._pcm

    hooks = {}
    hook_sizes_on_enter = []
    seeds_seen = []
    attempts = {"n": 0}
    text = "The chandelier hangs high above the couple."

    class FakeModel:
        sr = 24000

        def __init__(self):
            self.t3 = types.SimpleNamespace(
                tfmr=types.SimpleNamespace(
                    layers=[types.SimpleNamespace(self_attn=types.SimpleNamespace(_forward_hooks=hooks))]
                )
            )

        def generate(self, txt, **kwargs):
            hook_sizes_on_enter.append(len(hooks))
            hooks[len(hooks)] = lambda: None  # simulate leaked hook
            attempts["n"] += 1
            if attempts["n"] == 1:
                # First take: too fast / truncated (0.5s for 43 chars)
                return PcmWav([0.1] * 12000)
            # Second take: clean 2.5s
            return PcmWav([0.05] * 60000)

    fake_torch = types.ModuleType("torch")
    fake_torch.int16 = "int16"
    fake_torch.set_num_threads = lambda n: None
    fake_torch.manual_seed = lambda s: seeds_seen.append(s)
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    fake_numpy = types.ModuleType("numpy")
    fake_numpy.random = types.SimpleNamespace(seed=lambda s: None)
    fake_chatterbox = types.ModuleType("chatterbox")
    fake_chatterbox.mtl_tts = types.ModuleType("chatterbox.mtl_tts")

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setitem(sys.modules, "chatterbox", fake_chatterbox)
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", fake_chatterbox.mtl_tts)
    monkeypatch.setattr(worker, "load_multilingual_v3", lambda device: FakeModel())

    job_file = tmp_path / "job.json"
    out_dir = tmp_path / "out"
    job_file.write_text(
        json.dumps({
            "device": "cpu",
            "out_dir": str(out_dir),
            "temperature": 0.7,
            "max_retries": 3,
            "chunks": [{"text": text, "seed": 123}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [str(BUNDLED_WORKER), str(job_file)])
    assert worker.main() == 0
    assert attempts["n"] == 2
    assert hook_sizes_on_enter == [0, 0] and hooks == {}
    assert seeds_seen == [123, worker._next_seed(123)]
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[-1]["i"] == 0 and lines[-1]["retries"] == 1 and "warning" not in lines[-1]
    assert abs(lines[-1]["sec"] - 2.5) < 0.01

    # All retries still flagged: emits warning and saves least-bad candidate
    attempts["n"] = 0
    seeds_seen.clear()

    class AlwaysBadModel(FakeModel):
        def generate(self, txt, **kwargs):
            attempts["n"] += 1
            if attempts["n"] == 2:
                # slow_outlier (badness ~9.0) beats truncated_fast (badness 100.0)
                return PcmWav([0.05] * (24000 * 8))
            return PcmWav([0.1] * 12000)

    monkeypatch.setattr(worker, "load_multilingual_v3", lambda device: AlwaysBadModel())
    assert worker.main() == 0
    assert attempts["n"] == 4
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[-1]["retries"] == 3 and lines[-1]["warning"] == "slow_outlier"
    assert abs(lines[-1]["sec"] - 8.0) < 0.01


def test_alignment_stream_analyzer_telemetry_capture(monkeypatch):
    import types

    worker = _load_worker_module()

    class FakeScalar:
        def __init__(self, val): self._val = val
        def item(self): return self._val

    class FakeLogits:
        def __init__(self, eos_val): self._eos_val = eos_val
        def __getitem__(self, idx): return self
        def max(self): return FakeScalar(self._eos_val)

    class FakeAnalyzer:
        eos_idx = 2

        def __init__(self):
            self.completed_at = None
            self.complete = False
            self.long_tail = False
            self.alignment_repetition = False
            self.token_repetition = False

        def step(self, logits, next_token=None):
            return logits

    mod_name = "chatterbox.models.t3.inference.alignment_stream_analyzer"
    fake_mod = types.ModuleType(mod_name)
    fake_mod.AlignmentStreamAnalyzer = FakeAnalyzer
    monkeypatch.setitem(sys.modules, mod_name, fake_mod)

    worker._install_alignment_telemetry()
    worker._install_alignment_telemetry()  # idempotent guard
    tel = worker._new_telemetry()
    worker._ACTIVE_TELEMETRY = tel
    try:
        az = FakeAnalyzer()
        az.step(FakeLogits(1.0))
        az.completed_at = 2
        az.complete = True
        az.step(FakeLogits(1.0))
        az.long_tail = True
        az.step(FakeLogits(15000.0))
    finally:
        worker._ACTIVE_TELEMETRY = None

    assert tel == {
        "steps": 3,
        "completed_at": 2,
        "forced_step": 3,
        "forced_long_tail": True,
        "forced_alignment_rep": False,
        "forced_token_rep": False,
    }


def test_azure_config_env_and_job_never_leak_secret_key(monkeypatch, tmp_path):
    from bti.script import env as script_env
    from bti.voice.config import azure_config
    from bti.voice.plan import settings_signature

    assert "AZURE_SPEECH_KEY" in script_env.ALLOWED
    assert "AZURE_SPEECH_REGION" in script_env.ALLOWED

    cfg = load_voice_config()
    # Default pytest BTI_NO_REAL_MODELS=1 keeps Azure off.
    monkeypatch.setenv("AZURE_SPEECH_KEY", "super-secret-azure-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    assert azure_config(cfg) is None
    assert settings_signature("chatterbox", W) == settings_signature("chatterbox", W)

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    az = azure_config(cfg)
    assert az == {
        "enabled": True,
        "region": "eastus",
        "voice": "en-US-BrianMultilingualNeural",
        "ipa_voice": "en-US-GuyNeural",
        "rate": "0%",
        "timeout": 30.0,
    }
    assert "super-secret-azure-key" not in json.dumps(az)

    w_az = voice_worker({"voice": W}, cfg=cfg)
    assert "super-secret-azure-key" not in json.dumps(w_az)
    assert settings_signature("chatterbox", w_az) != settings_signature("chatterbox", W)
    assert "azure_vc:en-US-BrianMultilingualNeural:en-US-GuyNeural:0%" in settings_signature("chatterbox", w_az)

    cs = chunks()
    p = ChatterboxProvider(w_az)
    job = p.job(cs, tmp_path / "out")
    assert "super-secret-azure-key" not in json.dumps(job)
    assert job["azure"]["enabled"] is True and job["azure"]["region"] == "eastus"
    assert job["chunks"][0]["ssml"] == cs[0].ssml

    # Secret key is passed ONLY in subprocess env.
    seen_env = {}
    ctx = FakeCtx(tmp_path / "w")

    def fake_proc(cmd, cwd=None, env=None, on_line=None):
        seen_env.update(env or {})
        job_on_disk = Path(cmd[-1]).read_text(encoding="utf-8")
        assert "super-secret-azure-key" not in job_on_disk
        on_line(json.dumps({"ready": True, "device": "cpu", "sr": 24000, "engine": "azure_vc"}))
        on_line(json.dumps({"i": 0, "sec": 1.0, "sr": 24000, "engine": "chatterbox_fallback", "fallback": "HTTP 429"}))
        return 0

    ctx.run_process = fake_proc
    p.synth(cs[:1], tmp_path / "dest", ctx)
    assert seen_env["AZURE_SPEECH_KEY"] == "super-secret-azure-key"
    assert seen_env["AZURE_SPEECH_REGION"] == "eastus"
    assert any("azure_vc" in line for line in ctx.logs)
    assert any("fell back to chatterbox" in line and "HTTP 429" in line for line in ctx.logs)


def test_worker_azure_vc_primary_never_loads_multilingual_v3(monkeypatch, tmp_path, capsys):
    import struct
    import types

    worker = _load_worker_module()

    class PcmWav:
        def __init__(self, samples):
            self._pcm = struct.pack(f"<{len(samples)}h", *[max(-32767, min(32767, int(round(s * 32767)))) for s in samples])
            self.shape = (1, len(samples))

        def detach(self): return self
        def cpu(self): return self
        def reshape(self, *args): return self
        def clamp(self, *args): return self
        def __mul__(self, other): return self
        def round(self): return self
        def to(self, dtype): return self
        def numpy(self): return self
        def tobytes(self): return self._pcm

    az_calls = []
    vc_calls = []
    target_voice = []

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            target_voice.append(path)

        def generate(self, audio):
            vc_calls.append(audio)
            assert Path(audio).is_file()
            return PcmWav([0.05] * 24000)

    def fake_azure_synth(ssml, *, key, region, out_wav, timeout=30.0):
        az_calls.append((ssml, key, region, timeout))
        write_wav(out_wav, tone_samples("hello world", 3))

    def fail_mtl(device):
        raise AssertionError("load_multilingual_v3 must NOT be loaded when Azure+VC succeeds")

    fake_torch = types.ModuleType("torch")
    fake_torch.int16 = "int16"
    fake_torch.set_num_threads = lambda n: None
    fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    fake_numpy = types.ModuleType("numpy")

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "test-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    monkeypatch.setattr(worker, "load_chatterbox_vc", lambda device: FakeVC())
    monkeypatch.setattr(worker, "load_multilingual_v3", fail_mtl)
    monkeypatch.setattr(worker, "_azure_synth_wav", fake_azure_synth)

    out_dir = tmp_path / "out"
    job_file = tmp_path / "job.json"
    ssml_text = '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US"><voice name="en-US-BrianMultilingualNeural"><lang xml:lang="fr-FR">Géricault</lang>\'s raft.</voice></speak>'
    job_file.write_text(
        json.dumps({
            "device": "cpu",
            "out_dir": str(out_dir),
            "audio_prompt": "/x/ref.wav",
            "azure": {"enabled": True, "region": "eastus", "timeout": 12.0},
            "chunks": [{"text": "Géricault's raft.", "ssml": ssml_text, "exaggeration": 0.35, "cfg_weight": 0.5, "seed": 7}],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [str(BUNDLED_WORKER), str(job_file)])
    assert worker.main() == 0
    assert target_voice == ["/x/ref.wav"]
    assert az_calls == [(ssml_text, "test-key", "eastus", 12.0)]
    assert len(vc_calls) == 1
    assert not Path(vc_calls[0]).exists()  # temp azure WAV cleaned up
    assert wav_seconds(out_dir / "chunk_00000.wav") == 1.0
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[0]["ready"] is True and lines[0]["engine"] == "azure_vc"
    assert lines[1]["i"] == 0 and lines[1]["engine"] == "azure_vc" and "fallback" not in lines[1]


def test_worker_azure_vc_falls_back_lazily_to_multilingual_v3(monkeypatch, tmp_path, capsys):
    import struct
    import types

    worker = _load_worker_module()

    class PcmWav:
        def __init__(self, samples):
            self._pcm = struct.pack(f"<{len(samples)}h", *[max(-32767, min(32767, int(round(s * 32767)))) for s in samples])
            self.shape = (1, len(samples))

        def detach(self): return self
        def cpu(self): return self
        def reshape(self, *args): return self
        def clamp(self, *args): return self
        def __mul__(self, other): return self
        def round(self): return self
        def to(self, dtype): return self
        def numpy(self): return self
        def tobytes(self): return self._pcm

    mtl_loads = []
    prep_calls = []
    gen_calls = []
    call_num = {"n": 0}

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            pass

        def generate(self, audio):
            return PcmWav([0.05] * 24000)

    class FakeMTL:
        sr = 24000

        def prepare_conditionals(self, prompt, exaggeration=0.5):
            prep_calls.append((prompt, exaggeration))

        def generate(self, text, **kwargs):
            gen_calls.append(text)
            return PcmWav([0.05] * 48000)

    def flaky_azure(ssml, *, key, region, out_wav, timeout=30.0):
        call_num["n"] += 1
        if call_num["n"] == 1:
            write_wav(out_wav, tone_samples("ok chunk", 3))
            return
        raise RuntimeError(f"azure HTTP 429 quota exceeded key={key}")

    def fake_load_mtl(device):
        mtl_loads.append(device)
        return FakeMTL()

    fake_torch = types.ModuleType("torch")
    fake_torch.int16 = "int16"
    fake_torch.set_num_threads = lambda n: None
    fake_torch.manual_seed = lambda s: None
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    fake_numpy = types.ModuleType("numpy")
    fake_numpy.random = types.SimpleNamespace(seed=lambda s: None)

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "secret-tok-99")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westus2")
    monkeypatch.setattr(worker, "load_chatterbox_vc", lambda device: FakeVC())
    monkeypatch.setattr(worker, "load_multilingual_v3", fake_load_mtl)
    monkeypatch.setattr(worker, "_azure_synth_wav", flaky_azure)

    out_dir = tmp_path / "out"
    job_file = tmp_path / "job.json"
    job_file.write_text(
        json.dumps({
            "device": "cpu",
            "out_dir": str(out_dir),
            "audio_prompt": "/x/ref.wav",
            "azure": {"enabled": True, "region": "westus2"},
            "chunks": [
                {"text": "First sentence ok.", "ssml": "<speak/>", "seed": 1},
                {"text": "Second sentence hits 429 rate limit.", "ssml": "<speak/>", "seed": 2},
                {"text": "Third sentence reuses lazy model.", "ssml": "<speak/>", "seed": 3},
            ],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [str(BUNDLED_WORKER), str(job_file)])
    assert worker.main() == 0
    assert mtl_loads == ["cpu"]  # lazy-loaded only ONCE
    assert prep_calls == [("/x/ref.wav", 0.5)]
    assert gen_calls == ["Second sentence hits 429 rate limit.", "Third sentence reuses lazy model."]
    assert all(wav_seconds(out_dir / f"chunk_{i:05d}.wav") > 0 for i in range(3))

    raw_out = capsys.readouterr().out
    assert "secret-tok-99" not in raw_out
    lines = [json.loads(line) for line in raw_out.strip().splitlines()]
    assert lines[0]["engine"] == "azure_vc"
    assert lines[1]["i"] == 0 and lines[1]["engine"] == "azure_vc"
    assert lines[2]["i"] == 1 and lines[2]["engine"] == "chatterbox_fallback" and "429" in lines[2]["fallback"]
    assert lines[3]["i"] == 2 and lines[3]["engine"] == "chatterbox_fallback" and "429" in lines[3]["fallback"]


def test_worker_vc_init_failure_falls_back_to_multilingual_v3(monkeypatch, tmp_path, capsys):
    import struct
    import types

    worker = _load_worker_module()

    class PcmWav:
        def __init__(self, samples):
            self._pcm = struct.pack(f"<{len(samples)}h", *[int(s * 32767) for s in samples])
            self.shape = (1, len(samples))

        def detach(self): return self
        def cpu(self): return self
        def reshape(self, *args): return self
        def clamp(self, *args): return self
        def __mul__(self, other): return self
        def round(self): return self
        def to(self, dtype): return self
        def numpy(self): return self
        def tobytes(self): return self._pcm

    class FakeMTL:
        sr = 24000

        def prepare_conditionals(self, prompt, exaggeration=0.5):
            pass

        def generate(self, text, **kwargs):
            return PcmWav([0.05] * 24000)

    def broken_vc(device):
        raise RuntimeError("missing vc weights")

    fake_torch = types.ModuleType("torch")
    fake_torch.int16 = "int16"
    fake_torch.set_num_threads = lambda n: None
    fake_torch.manual_seed = lambda s: None
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    fake_numpy = types.ModuleType("numpy")
    fake_numpy.random = types.SimpleNamespace(seed=lambda s: None)

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    monkeypatch.setattr(worker, "load_chatterbox_vc", broken_vc)
    monkeypatch.setattr(worker, "load_multilingual_v3", lambda device: FakeMTL())

    out_dir = tmp_path / "out"
    job_file = tmp_path / "job.json"
    job_file.write_text(
        json.dumps({
            "device": "cpu",
            "out_dir": str(out_dir),
            "audio_prompt": "/x/ref.wav",
            "azure": {"enabled": True, "region": "eastus"},
            "chunks": [{"text": "Fallback at startup.", "ssml": "<speak/>", "seed": 5}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [str(BUNDLED_WORKER), str(job_file)])
    assert worker.main() == 0
    assert wav_seconds(out_dir / "chunk_00000.wav") == 1.0
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[0]["engine"] == "chatterbox_fallback" and "vc_init" in lines[0]["fallback"]
    assert lines[1]["engine"] == "chatterbox_fallback" and "vc_init" in lines[1]["fallback"]


def test_azure_synth_wav_retries_429_once_and_redacts_key(monkeypatch, tmp_path):
    import io
    import urllib.error

    worker = _load_worker_module()
    sample_wav = tmp_path / "sample.wav"
    write_wav(sample_wav, tone_samples("hi", 3))
    wav_bytes = sample_wav.read_bytes()

    attempts = {"n": 0}
    sleeps = []

    class FakeResp:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return wav_bytes

    def fake_urlopen(req, timeout=30.0, context=None):
        attempts["n"] += 1
        assert req.get_header("Ocp-apim-subscription-key") == "secret-az-key"
        if attempts["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limit secret-az-key")
            )
        return FakeResp()

    monkeypatch.setattr(worker.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(worker.time, "sleep", sleeps.append)

    out = tmp_path / "out.wav"
    worker._azure_synth_wav("<speak/>", key="secret-az-key", region="eastus", out_wav=out, timeout=15.0)
    assert attempts["n"] == 2
    assert sleeps == [1.5]
    assert wav_seconds(out) > 0

    def always_401(req, timeout=30.0, context=None):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"bad key secret-az-key")
        )

    import pytest
    monkeypatch.setattr(worker.urllib.request, "urlopen", always_401)
    with pytest.raises(RuntimeError) as exc_info:
        worker._azure_synth_wav("<speak/>", key="secret-az-key", region="eastus", out_wav=out)
    assert "401" in str(exc_info.value)
    assert "secret-az-key" not in str(exc_info.value)
