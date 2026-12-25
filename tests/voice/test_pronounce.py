"""Unit and integration tests for automatic foreign-word pronunciation (`bti.voice.pronounce`)."""
from __future__ import annotations

import json

import pytest

from bti.longjob.config import ServerConfig
from bti.longjob.fakes import FakeProbes
from bti.longjob.heavy import HeavySlot
from bti.longjob.manager import LongJobManager
from bti.script import store
from bti.script.providers import ProviderError
from bti.voice import files, pronounce, run as voice_run
from bti.voice.config import load_voice_config
from bti.voice.plan import make_plan
from bti.voice.providers.fake import FakeProvider

from conftest import needs_ffmpeg, write_project

FRENCH_TEXTS = {
    "c1": [
        ("b0001", "Up near the right edge, sweeping Latin lettering reads G de La Tour Fecit Luneuilla Lothar, naming the painter and his town."),
        ("b0002", "A French restorer named Delobre worked in Paris before the museum bought the canvas."),
    ],
}


def test_default_pronounce_config_uses_neon_low():
    cfg = load_voice_config()
    pc = pronounce.pronounce_config(cfg)
    assert pc["enabled"] is True
    assert pc["model"] == "agy:gemini-4-neon-low"
    assert pc["timeout"] == 120.0


def test_parse_entries_filters_to_valid_narration_matches():
    text = (
        "Up near the right edge, sweeping Latin lettering reads G de La Tour Fecit Luneuilla Lothar. "
        "A restorer named Delobre worked in Paris on the painting."
    )
    raw = """```json
    {
      "Fecit": "Fay-kit",
      "Luneuilla": "Loo-nay-veel-la",
      "Lothar": "Lo-tahr",
      "Delobre": "Duh-lob-ruh",
      "Paris": "Pah-ree",
      "painting": "payn-ting",
      "Hallucinated": "Hah-loo",
      "Fecit_ipa": "/fe.kit/",
      "La Tour": "La Tour",
      "G": "Zhay",
      "right edge, sweeping": "ryt ej"
    }
    ```"""
    parsed = pronounce.parse_entries(raw, text)
    assert parsed == {
        "Fecit": "Fay-kit",
        "Luneuilla": "Loo-nay-veel-la",
        "Lothar": "Lo-tahr",
        "Delobre": "Duh-lob-ruh",
    }


def test_parse_entries_rejects_non_ascii_or_ipa_spoken_values():
    text = "The painting hangs in Lunéville near Bruges."
    raw = json.dumps({
        "Lunéville": "Loo-nay-véel",
        "Bruges": "Broozh",
    })
    assert pronounce.parse_entries(raw, text) == {"Bruges": "Broozh"}


def test_curly_apostrophes_possessives_and_elided_particles_match_end_to_end():
    from bti.voice import speak

    text = (
        "Cézanne’s retrospective and Les Demoiselles d’Avignon inspired painters, "
        "while Karel van Mander’s book praised Bruegel’s work and Cosimo de’ Medici met Ginevra de’ Benci."
    )
    raw = json.dumps({
        "Cézanne": "Say-zahn",
        "Les Demoiselles d'Avignon": "Lay Dem-wahzel Dah-veenyohn",
        "Karel van Mander": "Kah-rel vahn Mahnder",
        "Bruegel": "Broy-gul",
        "Cosimo de' Medici": "Koh-zeemo deh Meh-deechee",
        "Ginevra de’ Benci": "Jee-nevrah deh Ben-chee",
    })
    table = pronounce.parse_entries(raw, text)
    assert set(table) == {
        "Cézanne",
        "Les Demoiselles d'Avignon",
        "Karel van Mander",
        "Bruegel",
        "Cosimo de' Medici",
        "Ginevra de’ Benci",
    }
    spoken = speak.speak(text, table)
    assert "Say-zahn's retrospective" in spoken
    assert "Lay Dem-wahzel Dah-veenyohn" in spoken
    assert "Kah-rel vahn Mahnder's book" in spoken
    assert "Broy-gul's work" in spoken
    assert "Koh-zeemo deh Meh-deechee" in spoken
    assert "Jee-nevrah deh Ben-chee" in spoken


def test_ensure_pronounce_caches_by_rev_and_preserves_manual_entries(tmp_path):
    pdir = write_project(tmp_path, "ft", FRENCH_TEXTS)
    narr = store.load_narration(pdir)
    assert narr is not None

    # Owner already set a manual pronunciation for Delobre.
    files.write_pronounce(pdir, {"Delobre": "Deh-LOHB"})
    calls = []

    def fake_complete(system, user, *, timeout, cancel):
        calls.append((system, user))
        return json.dumps({
            "Fecit": "Fay-kit",
            "Luneuilla": "Loo-nay-veel-la",
            "delobre": "Duh-lob-ruh",
        })

    cfg = load_voice_config()
    added = pronounce.ensure_pronounce(pdir, narr, cfg=cfg, complete_fn=fake_complete)
    assert added == {"Fecit": "Fay-kit", "Luneuilla": "Loo-nay-veel-la"}
    assert len(calls) == 1

    table = files.read_pronounce(pdir)
    assert table["Delobre"] == "Deh-LOHB"
    assert table["Fecit"] == "Fay-kit"
    assert table["Luneuilla"] == "Loo-nay-veel-la"
    meta = files.read_pronounce_meta(pdir)
    assert meta["auto_narration_rev"] == narr.rev()
    assert meta["auto_model"] == "agy:gemini-4-neon-low"

    # Second run for the same narration revision does not call the model again.
    added2 = pronounce.ensure_pronounce(pdir, narr, cfg=cfg, complete_fn=fake_complete)
    assert added2 == {}
    assert len(calls) == 1

    # Owner manually removes Fecit via write_pronounce -> auto_narration_rev is preserved,
    # so auto-pronounce will not overwrite the owner's edit on the same narration.
    files.write_pronounce(pdir, {"Delobre": "Deh-LOHB", "Luneuilla": "Loo-nay-veel-la"})
    assert files.read_pronounce_meta(pdir)["auto_narration_rev"] == narr.rev()
    assert pronounce.ensure_pronounce(pdir, narr, cfg=cfg, complete_fn=fake_complete) == {}
    assert len(calls) == 1


def test_ensure_pronounce_degrades_gracefully_on_model_error(tmp_path):
    pdir = write_project(tmp_path, "ft_err", FRENCH_TEXTS)
    narr = store.load_narration(pdir)
    assert narr is not None
    logs: list[str] = []

    def failing_complete(system, user, *, timeout, cancel):
        raise ProviderError("timeout", "agy timed out")

    added = pronounce.ensure_pronounce(pdir, narr, cfg=load_voice_config(), log=logs.append, complete_fn=failing_complete)
    assert added == {}
    assert any("timeout" in line for line in logs)
    assert files.read_pronounce_meta(pdir).get("auto_narration_rev") is None


def test_should_run_gates_provider_scope_env_and_rev(tmp_path, monkeypatch):
    pdir = write_project(tmp_path, "ft_gate", FRENCH_TEXTS)
    cfg = load_voice_config()
    plan_fake = make_plan(pdir, cfg=cfg, provider="fake")
    plan_cb = make_plan(pdir, cfg=cfg, provider="chatterbox")

    # Under test default BTI_NO_REAL_MODELS=1 it stays off.
    assert pronounce.should_run(pdir, plan_cb, cfg) is False

    monkeypatch.delenv("BTI_NO_REAL_MODELS", raising=False)
    assert pronounce.should_run(pdir, plan_fake, cfg) is False
    assert pronounce.should_run(pdir, plan_cb, cfg) is True
    assert pronounce.should_run(pdir, plan_cb, cfg, scope=["abcdef012345"]) is False
    assert pronounce.should_run(pdir, plan_cb, {**cfg, "pronounce": {"enabled": False}}) is False

    files.write_pronounce(pdir, {}, meta={"auto_narration_rev": plan_cb.narration.rev()})
    assert pronounce.should_run(pdir, plan_cb, cfg) is False


@needs_ffmpeg
def test_voice_job_runs_pronounce_before_synth_and_updates_spoken_chunks(tmp_path, monkeypatch):
    pdir = write_project(tmp_path, "ft_job", FRENCH_TEXTS)
    cfg = load_voice_config(override={"provider": "fake", "aligner": {"provider": "even"}})
    plan = make_plan(pdir, cfg=cfg, provider="fake")
    spoken_seen: list[str] = []

    class RecordingFake(FakeProvider):
        def synth(self, chunks, out_dir, ctx, workdir):
            spoken_seen.extend(c.spoken for c in chunks)
            return super().synth(chunks, out_dir, ctx, workdir)

    monkeypatch.setattr(
        pronounce,
        "generate_pronunciations",
        lambda text, **kw: {"Fecit": "Fay-kit", "Luneuilla": "Loo-nay-veel-la", "Lothar": "Lo-tahr"},
    )

    from bti.voice import align as align_mod
    mgr = LongJobManager(heavy=HeavySlot(ServerConfig(), probes=FakeProbes()))
    mgr.configure(projects_root=tmp_path)
    parts = voice_run.make_parts(
        pdir, "ft_job", plan, provider=RecordingFake(), aligner=align_mod.EvenAligner(),
        force_ids=None, since=0.0, cfg=cfg, worker=None, scope_all=False, auto_pronounce=True,
    )
    assert parts[0].key == "pronounce"
    rec = mgr.start(kind="voice", pid="ft_job", project_dir=pdir, parts=parts, meta={"provider": "fake"})
    done = mgr.wait(rec["id"], timeout=30.0)
    assert done is not None and done["state"] == "done", done
    assert any("Fay-kit Loo-nay-veel-la Lo-tahr" in s for s in spoken_seen), spoken_seen
    assert files.read_pronounce(pdir)["Luneuilla"] == "Loo-nay-veel-la"

    # timing.json preserves the original written tokens for storyboard alignment.
    timing = json.loads(files.timing_path(pdir).read_text(encoding="utf-8"))
    written_words = [w["w"] for w in timing["words"]]
    assert "Fecit" in written_words
    assert "Luneuilla" in written_words
    assert "Lothar," in written_words


def test_parse_entries_accepts_lang_ipa_and_legacy_and_rejects_invalid():
    text = (
        "Théodore Géricault painted the Raft, while Johannes van Eyck fuit hic "
        "and Delobre worked on Bruges in Paris. Also Lunéville and Medici and Vermeer."
    )
    raw = json.dumps({
        "Théodore Géricault": "lang:fr-FR",
        "Johannes van Eyck fuit hic": "ipa:joːˈɦɑnəs vɑn ˈɛik ˈfyɪt ˈhɪk|Yo-hahnes vahn Ike fweet hik",
        "Delobre": "ipa:də.lɔbʁ",
        "Bruges": "Broozh",
        "Lunéville": "lang:xx-yy",
        "Medici": "lang:it",
        "Vermeer": "ipa:vərˈmeːr|bad123",
        "Paris": "lang:fr-FR",
    })
    parsed = pronounce.parse_entries(raw, text)
    assert parsed == {
        "Théodore Géricault": "lang:fr-FR",
        "Johannes van Eyck fuit hic": "ipa:joːˈɦɑnəs vɑn ˈɛik ˈfyɪt ˈhɪk|Yo-hahnes vahn Ike fweet hik",
        "Delobre": "ipa:də.lɔbʁ",
        "Bruges": "Broozh",
    }


def test_speak_preserves_text_for_lang_and_uses_fallback_for_ipa():
    from bti.voice import speak

    text = "Théodore Géricault’s study near Johannes van Eyck fuit hic and Delobre’s note in Bruges."
    table = {
        "Théodore Géricault": "lang:fr-FR",
        "Johannes van Eyck fuit hic": "ipa:joːˈɦɑnəs vɑn ˈɛik ˈfyɪt ˈhɪk|Yo-hahnes vahn Ike fweet hik",
        "Delobre": "ipa:də.lɔbʁ",
        "Bruges": "Broozh",
    }
    spoken = speak.speak(text, table)
    assert "lang:" not in spoken
    assert "ipa:" not in spoken
    assert "Théodore Géricault's study" in spoken
    assert "Yo-hahnes vahn Ike fweet hik" in spoken
    assert "Delobre's note" in spoken
    assert "Broozh." in spoken


def test_chunks_invalidate_and_mark_pronounce_changed_on_lang_and_ipa(tmp_path):
    from bti.voice import status
    from bti.voice.chunks import written_hash

    texts = {
        "c1": [
            ("b0001", "Théodore Géricault painted a massive canvas in Paris during eighteen nineteen."),
            ("b0002", "A completely unrelated second sentence sits calmly in another beat here."),
        ],
    }
    pdir = write_project(tmp_path, "ssml_inv", texts)
    cfg = load_voice_config()
    base_plan = make_plan(pdir, cfg=cfg, provider="fake")
    prior = [{"id": c.id, "th": c.th, "wh": written_hash(c)} for c in base_plan.chunks]

    files.write_pronounce(pdir, {"Théodore Géricault": "lang:fr-FR"})
    lang_plan = make_plan(pdir, cfg=cfg, provider="fake")
    assert lang_plan.chunks[0].spoken == base_plan.chunks[0].spoken
    assert lang_plan.chunks[0].th != base_plan.chunks[0].th
    assert lang_plan.chunks[0].id != base_plan.chunks[0].id
    assert '<lang xml:lang="fr-FR">Théodore Géricault</lang>' in lang_plan.chunks[0].ssml
    assert lang_plan.chunks[1].id == base_plan.chunks[1].id
    changed = [c for c in lang_plan.chunks if c.id != base_plan.chunks[c.index].id]
    assert status.classify_changed(changed, prior) == {"pronounce_changed": 1}

    # Changing from lang: to ipa: invalidates the same chunk again
    files.write_pronounce(pdir, {"Théodore Géricault": "ipa:te.ɔ.dɔʁ ʒe.ʁi.ko"})
    ipa_plan = make_plan(pdir, cfg=cfg, provider="fake")
    assert ipa_plan.chunks[0].id != lang_plan.chunks[0].id
    assert ipa_plan.chunks[0].th != lang_plan.chunks[0].th
    assert '<phoneme alphabet="ipa" ph="te.ɔ.dɔʁ ʒe.ʁi.ko">Théodore Géricault</phoneme>' in ipa_plan.chunks[0].ssml
    assert ipa_plan.chunks[1].id == base_plan.chunks[1].id


def test_voice_api_accepts_ipa_values_up_to_240_chars(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from bti.editor.common import ApiError
    from bti.editor.voice_api import make_router
    from bti.longjob.config import ServerConfig
    from bti.longjob.fakes import FakeProbes
    from bti.longjob.heavy import HeavySlot
    from bti.longjob.manager import LongJobManager

    write_project(tmp_path, "vipa")
    mgr = LongJobManager(heavy=HeavySlot(ServerConfig(), probes=FakeProbes()))
    mgr.configure(projects_root=tmp_path)
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _e(_, e):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": e.detail, **e.extra}, status_code=e.status)

    cfg = load_voice_config(override={"provider": "fake", "aligner": {"provider": "even"}})
    app.include_router(make_router(tmp_path, cfg=cfg, server={}, provider="fake", manager=mgr))
    client = TestClient(app)

    val_200 = "ipa:" + ("ə" * 150) + "|" + ("a" * 45)
    assert 160 < len(val_200) <= 240
    r = client.put("/api/projects/vipa/voice/settings", json={"pronounce": {"Inscription": val_200}})
    assert r.status_code == 200
    assert r.json()["pronounce"]["Inscription"] == val_200

    too_long = "ipa:" + ("ə" * 240)
    r2 = client.put("/api/projects/vipa/voice/settings", json={"pronounce": {"Inscription": too_long}})
    assert r2.status_code == 422 and r2.json()["code"] == "bad_pronounce"
