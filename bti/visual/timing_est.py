"""Deterministic word timing for planning while the voice is being made."""
from bti.voice import align, assemble, planner
from bti.voice.config import load_server_config, load_voice_config, voice_worker
from bti.voice.plan import make_plan
from bti.voice.timingfile import build_timing


def estimate_timing(pdir):
    cfg = load_voice_config()
    provider = cfg["provider"]
    worker = voice_worker(load_server_config()) if provider == "chatterbox" else None
    plan = make_plan(pdir, cfg=cfg, provider=provider, worker=worker)
    durations = [planner.estimate_audio_seconds(len(c.spoken), cfg) / plan.settings["tempo"]
                 for c in plan.chunks]
    layout = assemble.layout(durations, [c.gap for c in plan.chunks], plan.cfg["silence"]["tail"])
    spans = [{"index": i, "id": c.id, "start": round(a, 4), "end": round(b, 4)}
             for i, (c, (a, b)) in enumerate(zip(plan.chunks, layout["spans"]))]
    words, stats = align.build_words(plan.chunks, spans, {})
    return build_timing(plan, spans, words, stats["ranges"], layout["duration"], cfg)
