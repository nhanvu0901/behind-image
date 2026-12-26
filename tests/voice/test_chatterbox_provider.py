"""The real providers against scripted child processes and unit-mocked HTTP/VC (no model or network)."""
from __future__ import annotations

import io
import json
import sys
import urllib.error
import wave
from pathlib import Path

import pytest

from bti.voice import files
from bti.voice.chunks import build_chunks
from bti.voice.config import load_voice_config
from bti.voice.errors import VoiceError
from bti.voice.providers import _bti_chatterbox_worker as worker_mod
from bti.voice.providers import resolve
from bti.voice.providers.chatterbox import AzureOmniVCProvider, ChatterboxProvider, wav_seconds
from bti.voice.providers.fake import tone_samples, write_wav
from conftest import FakeCtx, make_narration

W = {"python": "py", "worker": "w.py", "reference": "/x/ref.wav", "exaggeration": 0.35, "cfg_weight": 0.5, "temperature": 0.7, "device": "cpu"}
BUNDLED_WORKER = Path(__file__).resolve().parents[2] / "bti" / "voice" / "providers" / "_bti_chatterbox_worker.py"


def chunks(provider_name: str = "chatterbox"):
    return build_chunks(make_narration(), {}, load_voice_config(), "s", provider_name=provider_name)[:3]


def _make_wav_bytes(sr: int = 24000, nframes: int = 240) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x01\x00" * nframes)
    return buf.getvalue()


def test_job_file_has_one_seed_per_chunk_and_the_settings(tmp_path):
    p = ChatterboxProvider(W)
    cs = chunks()
    job = p.job(cs, tmp_path / "out")
    assert [c["seed"] for c in job["chunks"]] == [c.seed for c in cs]
    assert [c["text"] for c in job["chunks"]] == [c.spoken for c in cs]
    assert job["audio_prompt"] == "/x/ref.wav" and job["temperature"] == 0.7 and job["chunks"][0]["exaggeration"] == 0.35
    assert "azure_omni_vc" not in job
    assert "ssml" not in job["chunks"][0]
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


def test_azure_omni_vc_job_hides_key_and_passes_via_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", "super-secret-azure-key-12345")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    cfg = load_voice_config()
    p = resolve("azure_omni_vc", {"voice": W}, cfg=cfg)
    assert isinstance(p, AzureOmniVCProvider)
    cs = chunks("azure_omni_vc")
    assert all(c.ssml.startswith("<speak ") for c in cs)

    job = p.job(cs, tmp_path / "out")
    job_text = json.dumps(job)
    assert "super-secret-azure-key-12345" not in job_text
    assert job["azure_omni_vc"]["voice"] == "en-US-Andrew:DragonHDOmniV2Neural"
    assert job["azure_omni_vc"]["timeout"] == 90.0
    assert all(row.get("ssml", "").startswith("<speak ") for row in job["chunks"])

    env = p._worker_env(threads=4)
    assert env["AZURE_SPEECH_KEY"] == "super-secret-azure-key-12345"
    assert env["AZURE_SPEECH_REGION"] == "eastus"
    assert env["OMP_NUM_THREADS"] == "4"


def test_azure_omni_vc_synth_redacts_key_and_surfaces_fatal_error(tmp_path, monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", "super-secret-azure-key-12345")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    p = resolve("azure_omni_vc", {"voice": W}, cfg=load_voice_config())
    cs = chunks("azure_omni_vc")
    captured_env = {}

    class EnvCtx(FakeCtx):
        def run_process(self, cmd, cwd=None, env=None, on_line=None):
            captured_env.update(env or {})
            on_line(json.dumps({"error": "bad key super-secret-azure-key-12345"}))
            return 1

    ctx = EnvCtx(tmp_path / "w")
    with pytest.raises(VoiceError) as exc_info:
        p.synth(cs, files.chunks_dir(tmp_path), ctx)
    assert captured_env["AZURE_SPEECH_KEY"] == "super-secret-azure-key-12345"
    assert "super-secret-azure-key-12345" not in exc_info.value.message
    assert "***" in exc_info.value.message


def test_azure_synth_wav_retries_429_and_5xx_with_retry_after(tmp_path, monkeypatch):
    secret = "az-secret-key-987654"
    wav_bytes = _make_wav_bytes()
    calls = {"n": 0}
    sleeps: list[float] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return wav_bytes

    def fake_urlopen(req, timeout=60, context=None):
        calls["n"] += 1
        assert req.get_header("X-microsoft-outputformat") == "riff-24khz-16bit-mono-pcm"
        assert req.get_header("Ocp-apim-subscription-key") == secret
        if calls["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {"Retry-After": "2"}, io.BytesIO(b"rate limited")
            )
        if calls["n"] == 2:
            raise urllib.error.HTTPError(
                req.full_url, 503, "Unavailable", {}, io.BytesIO(secret.encode("utf-8"))
            )
        return FakeResp()

    monkeypatch.setattr(worker_mod.urllib.request, "urlopen", fake_urlopen)
    out_wav = tmp_path / "az.wav"
    worker_mod._azure_synth_wav(
        "<speak/>", key=secret, region="eastus", out_wav=out_wav, timeout=30.0, max_retries=3, sleep_fn=sleeps.append
    )
    assert calls["n"] == 3
    assert sleeps == [2.0, 2.0]
    assert out_wav.read_bytes() == wav_bytes


def test_azure_synth_wav_redacts_key_and_stops_after_max_retries(tmp_path, monkeypatch):
    secret = "az-secret-key-987654"
    calls = {"n": 0}
    sleeps: list[float] = []

    def fake_urlopen(req, timeout=60, context=None):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            req.full_url, 500, "Server Error", {}, io.BytesIO(f"oops {secret}".encode("utf-8"))
        )

    monkeypatch.setattr(worker_mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as exc_info:
        worker_mod._azure_synth_wav(
            "<speak/>", key=secret, region="eastus", out_wav=tmp_path / "az.wav",
            timeout=30.0, max_retries=3, sleep_fn=sleeps.append,
        )
    assert calls["n"] == 4
    assert sleeps == [1.0, 2.0, 4.0]
    assert secret not in str(exc_info.value)
    assert "***" in str(exc_info.value)


def test_azure_synth_wav_retries_timeout(tmp_path, monkeypatch):
    wav_bytes = _make_wav_bytes()
    calls = {"n": 0}
    sleeps: list[float] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return wav_bytes

    def fake_urlopen(req, timeout=60, context=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("timed out")
        return FakeResp()

    monkeypatch.setattr(worker_mod.urllib.request, "urlopen", fake_urlopen)
    worker_mod._azure_synth_wav(
        "<speak/>", key="k12345", region="eastus", out_wav=tmp_path / "az.wav",
        timeout=5.0, max_retries=2, sleep_fn=sleeps.append,
    )
    assert calls["n"] == 2 and sleeps == [1.0]


def test_azure_omni_vc_worker_no_silent_fallback_to_chatterbox_t3(tmp_path, monkeypatch, capsys):
    secret = "secret-token-xyz-999"
    monkeypatch.setenv("AZURE_SPEECH_KEY", secret)
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            self.voice = path

        def generate(self, audio):
            raise AssertionError("VC.generate must not run after Azure failure")

    class FakeTorch:
        class backends:
            class mps:
                @staticmethod
                def is_available():
                    return False

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", lambda device: FakeVC())

    def fail_t3(device):
        raise AssertionError("NEVER fall back to Chatterbox T3 in azure_omni_vc mode!")

    monkeypatch.setattr(worker_mod, "load_multilingual_v3", fail_t3)

    def fail_azure(*a, **kw):
        raise RuntimeError(f"azure HTTP 500: leaked {secret}")

    monkeypatch.setattr(worker_mod, "_azure_synth_wav", fail_azure)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    job = {
        "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 30},
        "chunks": [{"text": "Hello", "ssml": "<speak/>"}],
        "device": "cpu",
    }
    rc = worker_mod._run_azure_omni_vc(job, out_dir, "/x/ref.wav", FakeTorch)
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[0]["ready"] is True and lines[0]["engine"] == "azure_omni_vc"
    assert lines[1]["i"] == 0 and "error" in lines[1]
    assert secret not in lines[1]["error"] and "***" in lines[1]["error"]
    assert not (out_dir / "chunk_00000.wav").exists()


def test_azure_omni_vc_worker_missing_env_fails_without_fallback(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)

    def fail_load(*a, **kw):
        raise AssertionError("Must not load any model when Azure env is missing")

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", fail_load)
    monkeypatch.setattr(worker_mod, "load_multilingual_v3", fail_load)

    rc = worker_mod._run_azure_omni_vc({"azure_omni_vc": {}, "chunks": []}, tmp_path, None, object())
    assert rc == 1
    out = json.loads(capsys.readouterr().out.strip())
    assert "AZURE_SPEECH_KEY" in out["error"]


def _make_fake_torch_mod():
    """Minimal torch-like tensor shim (pure numpy) so worker DSP tests run in .venv without torch."""
    import numpy as np

    class _FakeTensor:
        def __init__(self, arr):
            self._arr = np.asarray(arr)

        @property
        def shape(self):
            return self._arr.shape

        @property
        def dtype(self):
            return self._arr.dtype

        def detach(self):
            return self

        def cpu(self):
            return self

        def reshape(self, *s):
            return _FakeTensor(self._arr.reshape(*s))

        def float(self):
            return _FakeTensor(self._arr.astype(np.float32))

        def clone(self):
            return _FakeTensor(self._arr.copy())

        def abs(self):
            return _FakeTensor(np.abs(self._arr))

        def max(self):
            return _FakeTensor(np.max(self._arr))

        def item(self):
            return float(self._arr.item())

        def flip(self, axis):
            return _FakeTensor(np.flip(self._arr, axis=axis).copy())

        def clamp(self, lo, hi):
            return _FakeTensor(np.clip(self._arr, lo, hi))

        def round(self):
            return _FakeTensor(np.round(self._arr))

        def to(self, dtype):
            return _FakeTensor(self._arr.astype(dtype))

        def numpy(self):
            return self._arr

        def __getitem__(self, idx):
            return _FakeTensor(self._arr[idx])

        def __setitem__(self, idx, val):
            self._arr[idx] = val._arr if isinstance(val, _FakeTensor) else val

        def __imul__(self, other):
            self._arr = self._arr * (other._arr if isinstance(other, _FakeTensor) else other)
            return self

        def __mul__(self, other):
            return _FakeTensor(self._arr * (other._arr if isinstance(other, _FakeTensor) else other))

    class _FakeTorch:
        int16 = np.int16

        class backends:
            class mps:
                @staticmethod
                def is_available():
                    return False

        @staticmethod
        def full(shape, val, dtype=np.float32):
            return _FakeTensor(np.full(shape, val, dtype=dtype))

        @staticmethod
        def zeros(shape, dtype=np.float32):
            return _FakeTensor(np.zeros(shape, dtype=dtype))

        @staticmethod
        def linspace(start, end, steps, dtype=np.float32):
            return _FakeTensor(np.linspace(start, end, steps, dtype=dtype))

        @staticmethod
        def cat(tensors, dim=0):
            return _FakeTensor(np.concatenate([t._arr for t in tensors], axis=dim))

    return _FakeTorch


def test_azure_omni_vc_worker_applies_vc_fade_and_peak_limit(tmp_path, monkeypatch, capsys):
    fake_torch = _make_fake_torch_mod()

    monkeypatch.setenv("AZURE_SPEECH_KEY", "k123456")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    called = {}

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            called["ref"] = path

        def generate(self, audio):
            called["audio"] = audio
            assert Path(audio).is_file()
            return fake_torch.full((1, 2400), 1.5)

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", lambda device: FakeVC())

    def fake_az(ssml, *, key, region, out_wav, timeout, max_retries):
        called["ssml"] = ssml
        Path(out_wav).write_bytes(_make_wav_bytes())

    monkeypatch.setattr(worker_mod, "_azure_synth_wav", fake_az)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    job = {
        "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 30},
        "chunks": [{"text": "Hello", "ssml": "<speak>Hello</speak>"}],
        "device": "cpu",
    }
    rc = worker_mod._run_azure_omni_vc(job, out_dir, "/x/ref.wav", fake_torch)
    assert rc == 0
    assert called["ref"] == "/x/ref.wav"
    assert called["ssml"] == "<speak>Hello</speak>"
    assert not Path(called["audio"]).exists()  # temp WAV cleaned up

    wav_path = out_dir / "chunk_00000.wav"
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getframerate() == 24000 and wf.getnchannels() == 1 and wf.getsampwidth() == 2
        raw = wf.readframes(wf.getnframes())
    import struct
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    assert samples[0] == 0 and samples[-1] == 0  # 10ms fade-in/out applied
    assert max(abs(s) for s in samples) <= int(round(0.98 * 32767)) + 1


def test_chatterbox_chunk_passes_repetition_penalty_when_supported(tmp_path):
    import numpy as np

    fake_torch = _make_fake_torch_mod()
    seen = {}

    class FakeModel:
        sr = 24000

        def prepare_conditionals(self, path, exaggeration=0.5):
            seen["ref"] = path

        def generate(self, text, language_id="en", exaggeration=0.5, cfg_weight=0.5, temperature=0.7, repetition_penalty=1.2):
            seen["rep"] = repetition_penalty
            return fake_torch.zeros((1, 24000))

    msg = worker_mod._synth_chatterbox_chunk(
        FakeModel(),
        {"text": "Hello world from London.", "exaggeration": 0.35, "cfg_weight": 0.5, "seed": 7},
        0,
        job={"seed": 42},
        out_dir=tmp_path,
        prompt_state={"path": "/x/ref.wav"},
        temperature=0.7,
        max_retries=0,
        torch_mod=fake_torch,
        np_mod=np,
        set_seed=lambda s: None,
    )
    assert msg["i"] == 0 and msg["sr"] == 24000
    assert seen["rep"] == 2.0
    assert seen["ref"] == "/x/ref.wav"


def test_split_wav_on_silences_and_concat_through_mock_vc(tmp_path, monkeypatch, capsys):
    import numpy as np

    sr = 24000
    rng = np.random.default_rng(7)

    def _speech(sec: float) -> np.ndarray:
        t = np.arange(int(sr * sec), dtype=np.float32) / sr
        sig = 0.25 * np.sin(2.0 * np.pi * 220.0 * t) + 0.05 * rng.normal(0.0, 1.0, len(t)).astype(np.float32)
        return np.clip(sig, -1.0, 1.0)

    def _silence(sec: float) -> np.ndarray:
        return np.zeros(int(sr * sec), dtype=np.float32)

    # Build a 50s synthetic chapter with clear 0.6s silence valleys at ~18s and ~36s.
    audio = np.concatenate([
        _speech(17.7), _silence(0.6),
        _speech(17.7), _silence(0.6),
        _speech(13.4),
    ])
    pcm_in = (audio * 32767.0).astype(np.int16).tobytes()
    chapter_wav = tmp_path / "chapter.wav"
    with wave.open(str(chapter_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_in)

    segs = worker_mod._split_wav_on_silences(chapter_wav, tmp_path / "segs")
    assert len(segs) == 3
    seg_durs = [wav_seconds(p) for p in segs]
    assert all(d is not None and 12.0 <= d <= 24.0 for d in seg_durs), seg_durs
    assert abs(sum(seg_durs) - (len(audio) / sr)) < 0.05

    # Short WAV (<= 24s) is returned untouched.
    short_wav = tmp_path / "short.wav"
    with wave.open(str(short_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((_speech(10.0) * 32767.0).astype(np.int16).tobytes())
    assert worker_mod._split_wav_on_silences(short_wav, tmp_path / "segs") == [short_wav]

    # Run full _run_azure_omni_vc pipeline with mock VC over the 50s chapter.
    fake_torch = _make_fake_torch_mod()
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k123456")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    vc_calls: list[Path] = []

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            self.voice = path

        def generate(self, audio):
            p = Path(audio)
            vc_calls.append(p)
            with wave.open(str(p), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            # Scale up slightly to verify single chapter-level peak limiting.
            return fake_torch.full((1, len(arr)), 1.2)

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", lambda device: FakeVC())
    monkeypatch.setattr(
        worker_mod,
        "_azure_synth_wav",
        lambda ssml, *, key, region, out_wav, timeout, max_retries: Path(out_wav).write_bytes(chapter_wav.read_bytes()),
    )

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    job = {
        "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 90},
        "chunks": [{"text": "Chapter", "ssml": "<speak>Chapter</speak>"}],
        "device": "cpu",
    }
    rc = worker_mod._run_azure_omni_vc(job, out_dir, "/x/ref.wav", fake_torch)
    assert rc == 0
    assert len(vc_calls) == 3
    assert all(not p.exists() for p in vc_calls)  # all temp segment/padded WAVs cleaned up
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert lines[1]["segments"] == 3
    # Each of the 3 segments was padded by +0.45s before VC, then trimmed to orig_frames + 0.08s
    # (discarding the extra silence buffer, NOT adding +0.45s per segment!).
    expected_with_decay = (len(audio) / sr) + 3 * 0.08
    actual_dur = wav_seconds(out_dir / "chunk_00000.wav")
    assert abs(actual_dur - expected_with_decay) < 0.05
    assert actual_dur < (len(audio) / sr) + 0.30


def test_pad_wav_trailing_silence_and_vc_trim_back(tmp_path, monkeypatch, capsys):
    import numpy as np

    sr = 24000
    orig_frames = sr  # 1.0s
    t = np.arange(orig_frames, dtype=np.float32) / sr
    sig = 0.2 * np.sin(2.0 * np.pi * 220.0 * t)
    # Add 0.2s quiet tail so the clipped-tail guard does NOT trigger.
    quiet = np.zeros(int(0.2 * sr), dtype=np.float32)
    full = np.concatenate([sig, quiet])
    src = tmp_path / "src.wav"
    dst = tmp_path / "dst.wav"
    with wave.open(str(src), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((full * 32767.0).astype(np.int16).tobytes())

    got_frames, got_sr = worker_mod._pad_wav_trailing_silence(src, dst, pad_s=0.45)
    assert got_frames == len(full) and got_sr == sr
    assert abs(wav_seconds(dst) - ((len(full) / sr) + 0.45)) < 0.005

    fake_torch = _make_fake_torch_mod()
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k123456")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    seen_padded_dur = {}

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            pass

        def generate(self, audio):
            seen_padded_dur["path"] = Path(audio)
            seen_padded_dur["dur"] = wav_seconds(Path(audio))
            with wave.open(str(audio), "rb") as wf:
                n = wf.getnframes()
            return fake_torch.full((1, n), 0.5)

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", lambda device: FakeVC())
    monkeypatch.setattr(
        worker_mod,
        "_azure_synth_wav",
        lambda ssml, *, key, region, out_wav, timeout, max_retries: Path(out_wav).write_bytes(src.read_bytes()),
    )

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    rc = worker_mod._run_azure_omni_vc(
        {
            "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 30},
            "chunks": [{"text": "Hi", "ssml": "<speak>Hi</speak>"}],
            "device": "cpu",
        },
        out_dir,
        "/x/ref.wav",
        fake_torch,
    )
    assert rc == 0
    assert abs(seen_padded_dur["dur"] - ((len(full) / sr) + 0.45)) < 0.005
    assert not seen_padded_dur["path"].exists()
    out_wav = out_dir / "chunk_00000.wav"
    assert abs(wav_seconds(out_wav) - ((len(full) / sr) + 0.08)) < 0.005
    # Verify no leftover temp files.
    assert [p.name for p in out_dir.iterdir()] == ["chunk_00000.wav"]


def test_azure_clipped_tail_guard_retries_once_and_picks_quieter_tail(tmp_path, monkeypatch, capsys):
    import numpy as np

    sr = 24000

    def _make_pcm_wav(path: Path, loud_tail: bool) -> bytes:
        t = np.arange(sr // 2, dtype=np.float32) / sr
        speech = 0.35 * np.sin(2.0 * np.pi * 240.0 * t)
        if not loud_tail:
            # 120ms quiet tail at the end -> RMS well below -32 dB.
            speech[-int(0.12 * sr):] = 0.0
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes((speech * 32767.0).astype(np.int16).tobytes())
        data = buf.getvalue()
        path.write_bytes(data)
        return data

    loud_bytes = _make_pcm_wav(tmp_path / "loud.wav", loud_tail=True)
    quiet_bytes = _make_pcm_wav(tmp_path / "quiet.wav", loud_tail=False)
    assert worker_mod._wav_tail_rms_db(tmp_path / "loud.wav", tail_ms=100.0) > -32.0
    assert worker_mod._wav_tail_rms_db(tmp_path / "quiet.wav", tail_ms=100.0) < -32.0

    fake_torch = _make_fake_torch_mod()
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k123456")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")

    # Case 1: first attempt clipped (loud), retry clean (quiet) -> picks retry.
    calls = {"n": 0}
    vc_input_tails: list[float] = []

    class FakeVC:
        sr = 24000

        def set_target_voice(self, path):
            pass

        def generate(self, audio):
            # Check the tail before the 0.45s silence pad (i.e. frames [0.4s .. 0.5s]).
            with wave.open(str(audio), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
            seg_tail = arr[int(0.40 * sr):int(0.50 * sr)]
            vc_input_tails.append(worker_mod._rms_db(seg_tail))
            return fake_torch.zeros((1, sr // 2))

    def fake_az_1(ssml, *, key, region, out_wav, timeout, max_retries):
        calls["n"] += 1
        Path(out_wav).write_bytes(loud_bytes if calls["n"] == 1 else quiet_bytes)

    monkeypatch.setattr(worker_mod, "load_chatterbox_vc", lambda device: FakeVC())
    monkeypatch.setattr(worker_mod, "_azure_synth_wav", fake_az_1)

    out1 = tmp_path / "out1"
    out1.mkdir()
    rc = worker_mod._run_azure_omni_vc(
        {
            "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 30},
            "chunks": [{"text": "Hi", "ssml": "<speak>Hi</speak>"}],
            "device": "cpu",
        },
        out1,
        "/x/ref.wav",
        fake_torch,
    )
    assert rc == 0
    assert calls["n"] == 2
    assert vc_input_tails[-1] < -32.0
    assert [p.name for p in out1.iterdir()] == ["chunk_00000.wav"]

    # Case 2: both attempts clipped, first slightly quieter -> keeps first attempt and retries only once.
    calls["n"] = 0
    t = np.arange(sr // 2, dtype=np.float32) / sr
    louder_buf = io.BytesIO()
    with wave.open(louder_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((0.7 * np.sin(2.0 * np.pi * 240.0 * t) * 32767.0).astype(np.int16).tobytes())
    louder_bytes = louder_buf.getvalue()

    def fake_az_2(ssml, *, key, region, out_wav, timeout, max_retries):
        calls["n"] += 1
        Path(out_wav).write_bytes(loud_bytes if calls["n"] == 1 else louder_bytes)

    monkeypatch.setattr(worker_mod, "_azure_synth_wav", fake_az_2)
    out2 = tmp_path / "out2"
    out2.mkdir()
    rc = worker_mod._run_azure_omni_vc(
        {
            "azure_omni_vc": {"voice": "en-US-Andrew:DragonHDOmniV2Neural", "timeout": 30},
            "chunks": [{"text": "Hi", "ssml": "<speak>Hi</speak>"}],
            "device": "cpu",
        },
        out2,
        "/x/ref.wav",
        fake_torch,
    )
    assert rc == 0
    assert calls["n"] == 2
    loud_db = worker_mod._wav_tail_rms_db(tmp_path / "loud.wav", tail_ms=100.0)
    assert abs(vc_input_tails[-1] - loud_db) < 0.5
    assert [p.name for p in out2.iterdir()] == ["chunk_00000.wav"]
