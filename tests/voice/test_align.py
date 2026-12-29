from types import SimpleNamespace
import struct
import wave

from bti.voice.align import build_words, detect_tail_warnings, even_times, merge_words, written_times
from bti.voice.align_worker import transcribe_clip
from bti.voice.chunks import build_chunks
from bti.voice.config import load_voice_config
from bti.voice.speak import speak_units

from conftest import make_narration


def test_even_times_cover_the_span():
    t = even_times(["a", "bbb", "cc"], 1.0, 4.0)
    assert t[0][0] == 1.0 and abs(t[-1][1] - 4.0) < 1e-9
    assert all(a[1] <= b[0] + 1e-9 for a, b in zip(t, t[1:]))


def test_merge_matches_and_interpolates():
    spoken = "the mirror hangs behind them".split()
    heard = [{"w": "The", "s": 1.0, "e": 1.2}, {"w": "mirror", "s": 1.3, "e": 1.8}, {"w": "behind", "s": 2.4, "e": 2.8}, {"w": "them", "s": 2.8, "e": 3.0}]
    times, matched = merge_words(spoken, heard, (0.9, 3.2))
    assert matched == 4
    assert times[0] == (1.0, 1.2) and times[3] == (2.4, 2.8)
    assert 1.8 <= times[2][0] and times[2][1] <= 2.4                 # "hangs" sits in the gap
    assert all(a[0] <= b[0] for a, b in zip(times, times[1:]))


def test_merge_without_heard_is_even_and_inside_the_span():
    times, matched = merge_words("one two three".split(), None, (2.0, 3.0))
    assert matched == 0 and times[0][0] == 2.0 and abs(times[-1][1] - 3.0) < 1e-9


def test_merge_clamps_to_the_span():
    times, _ = merge_words(["a"], [{"w": "a", "s": 0.0, "e": 9.0}], (1.0, 2.0))
    assert times == [(1.0, 2.0)]


def test_written_words_of_a_number_share_its_spoken_span():
    units = speak_units("In 1434, he left.")
    spoken = " ".join(u.spoken for u in units).split()
    assert len(spoken) == 5                                   # in fourteen thirty-four, he left.
    times = [(i * 1.0, i * 1.0 + 1.0) for i in range(5)]
    w = written_times(units, times, 0.0, 5.0)
    assert [x["w"] for x in w] == ["In", "1434,", "he", "left."]
    assert w[1]["s"] == 1.0 and w[1]["e"] == 3.0 and w[2]["s"] == 3.0


def test_build_words_covers_every_written_word_in_order():
    cfg = load_voice_config()
    n = make_narration()
    cs = build_chunks(n, {}, cfg, "s")
    spans, t = [], 0.5
    for c in cs:
        d = len(c.spoken) * 0.05
        spans.append({"index": c.index, "start": t, "end": t + d})
        t += d + 0.3
    words, st = build_words(cs, spans, {})
    expect = [w for ch in n.chapters for b in ch.beats for w in b.text.split()]
    assert [w["w"] for w in words] == expect
    assert all(a["s"] <= b["s"] for a, b in zip(words, words[1:]))
    assert all(s["start"] <= words[r[0]]["s"] and words[r[1] - 1]["e"] <= s["end"] + 1e-6 for s, r in zip(spans, st["ranges"]))


def _write_pcm16_wav(path, samples, sr=16000):
    data = struct.pack(f"<{len(samples)}h", *[max(-32767, min(32767, int(round(s * 32767)))) for s in samples])
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(data)


def test_detect_tail_warnings_silent_loud_and_short_tails(tmp_path):
    sr = 16000
    # 0..1s speech, 1..2.2s silence (chunk 0: clean silent tail)
    # 2.5..3.5s speech, 3.5..4.7s loud groan (chunk 1: flagged)
    # 5.0..6.0s speech, 6.0..6.4s loud (chunk 2: short tail < 0.75s, ignored)
    samples = (
        [0.1] * sr + [0.0] * int(sr * 1.2)
        + [0.0] * int(sr * 0.3)
        + [0.1] * sr + [0.2] * int(sr * 1.2)
        + [0.0] * int(sr * 0.3)
        + [0.1] * sr + [0.2] * int(sr * 0.4)
    )
    wav_path = tmp_path / "dry.wav"
    _write_pcm16_wav(wav_path, samples, sr=sr)
    chunks = [
        SimpleNamespace(id="c0", index=0, spoken="Clean sentence with silent tail."),
        SimpleNamespace(id="c1", index=1, spoken="Sentence followed by a loud trailing groan."),
        SimpleNamespace(id="c2", index=2, spoken="Short trailing segment."),
    ]
    spans = [
        {"index": 0, "start": 0.0, "end": 2.2},
        {"index": 1, "start": 2.5, "end": 4.7},
        {"index": 2, "start": 5.0, "end": 6.4},
    ]
    heard = {
        0: [{"w": "Clean", "s": 0.0, "e": 0.5}, {"w": "tail.", "s": 0.6, "e": 1.0}],
        1: [{"w": "Sentence", "s": 2.5, "e": 3.0}, {"w": "groan.", "s": 3.1, "e": 3.5}],
        2: [{"w": "Short", "s": 5.0, "e": 5.5}, {"w": "segment.", "s": 5.6, "e": 6.0}],
    }
    res = detect_tail_warnings(chunks, spans, heard, wav_path)
    assert len(res) == 1
    w = res[0]
    assert w["id"] == "c1" and w["index"] == 1
    assert w["start"] == 2.5 and w["end"] == 4.7
    assert w["trailing_sec"] == 1.2 and w["tail_rms_db"] > -38.0
    assert w["spoken"] == "Sentence followed by a loud trailing groan."
    # Missing file or empty heard -> []
    assert detect_tail_warnings(chunks, spans, heard, tmp_path / "missing.wav") == []
    assert detect_tail_warnings(chunks, spans, {}, wav_path) == []


def test_transcribe_clip_uses_vad_first_and_offsets_timestamps():
    calls = []

    class FakeModel:
        def transcribe(self, clip, **kwargs):
            calls.append(kwargs)
            seg = SimpleNamespace(words=[SimpleNamespace(word=" hello ", start=0.12345, end=0.56789)])
            return [seg], None

    res = transcribe_clip(FakeModel(), [0.0], "en", 10.0)
    assert res == [{"w": "hello", "s": 10.1235, "e": 10.5679}]
    assert len(calls) == 1
    assert calls[0]["vad_filter"] is True
    assert calls[0]["language"] == "en"
    assert calls[0]["word_timestamps"] is True
    assert calls[0]["beam_size"] == 5
    assert calls[0]["condition_on_previous_text"] is False


def test_transcribe_clip_falls_back_when_vad_returns_empty():
    calls = []

    class FakeModel:
        def transcribe(self, clip, **kwargs):
            calls.append(kwargs["vad_filter"])
            if kwargs["vad_filter"]:
                return [SimpleNamespace(words=[])], None
            return [SimpleNamespace(words=[SimpleNamespace(word="ok", start=0.2, end=0.4)])], None

    res = transcribe_clip(FakeModel(), [0.0], "en", 2.0)
    assert calls == [True, False]
    assert res == [{"w": "ok", "s": 2.2, "e": 2.4}]


def test_transcribe_clip_falls_back_when_vad_raises():
    calls = []

    class FakeModel:
        def transcribe(self, clip, **kwargs):
            calls.append(kwargs["vad_filter"])
            if kwargs["vad_filter"]:
                raise RuntimeError("onnxruntime missing")
            return [SimpleNamespace(words=[SimpleNamespace(word="hi", start=0.1, end=0.3)])], None

    res = transcribe_clip(FakeModel(), [0.0], "en", 1.5)
    assert calls == [True, False]
    assert res == [{"w": "hi", "s": 1.6, "e": 1.8}]
