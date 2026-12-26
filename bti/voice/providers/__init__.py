"""Synthesis providers. A provider speaks a list of chunks into `dest_dir/<chunk id>.wav` (24 kHz mono 16-bit) and reports, per
chunk id, `{"ok": True, "sec": float}` or `{"ok": False, "error": str}`:

    provider.synth(chunks, dest_dir, ctx, workdir) -> dict[str, dict]

`chatterbox` runs the comic voice worker as a child process (default $0 draft voice);
`azure_omni_vc` runs Azure DragonHDOmni V2 Neural SSML piped into ChatterboxVC (explicit-only final master);
`fake` writes short tones whose length follows the text (tests)."""
from __future__ import annotations

from ..errors import VoiceError


def resolve(name: str, server: dict | None, *, cfg: dict | None = None):
    """The provider called `name`. Real providers need a configured worker, else VoiceError `voice_not_configured`."""
    if name == "fake":
        from .fake import FakeProvider
        return FakeProvider()
    if name == "chatterbox":
        from .chatterbox import ChatterboxProvider
        from ..config import voice_worker
        w = voice_worker(server or {})
        if w is None:
            raise VoiceError("voice_not_configured", "no voice worker is configured on this machine (config/server.json)")
        return ChatterboxProvider(w)
    if name == "azure_omni_vc":
        from .chatterbox import AzureOmniVCProvider
        from ..config import azure_omni_vc_config, voice_worker
        w = voice_worker(server or {})
        if w is None:
            raise VoiceError("voice_not_configured", "no voice worker is configured on this machine (config/server.json)")
        return AzureOmniVCProvider(w, azure_omni_vc_config(cfg))
    raise VoiceError("voice_not_configured", f"unknown voice provider {name!r}", 422)
