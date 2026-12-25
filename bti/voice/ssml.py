"""Azure Neural SSML builder for Behind the Image voice synthesis.

Emits SSML tailored to Microsoft's voice capabilities:
  - `MultilingualNeural` voices (default `en-US-BrianMultilingualNeural`) support `<lang xml:lang="...">`
    natively but do NOT support `<phoneme alphabet="ipa">`.
  - Standard single-locale Neural voices (default `en-US-GuyNeural`) support `<phoneme alphabet="ipa">`.

When a chunk contains any `ipa:` directive, the whole chunk switches to `ipa_voice`: `ipa:` entries emit
`<phoneme alphabet="ipa" ph="...">...</phoneme>` and `lang:` entries emit plain XML-escaped text.
Otherwise the chunk uses `voice` and emits `<lang xml:lang="...">...</lang>` for `lang:` entries.
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from .speak import speak_ssml_parts

DEFAULT_VOICE = "en-US-BrianMultilingualNeural"
DEFAULT_IPA_VOICE = "en-US-GuyNeural"
_ATTR_ENTITIES = {'"': "&quot;", "'": "&apos;"}


def _esc_text(s: str) -> str:
    return escape(str(s))


def _esc_attr(s: str) -> str:
    return escape(str(s), _ATTR_ENTITIES)


def build_chunk_ssml_info(
    text: str,
    table: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
    ipa_voice: str = DEFAULT_IPA_VOICE,
    rate: str = "0%",
) -> tuple[str, bool]:
    """Return `(ssml_xml, has_ssml_directives)` for one narration chunk."""
    parts = speak_ssml_parts(text, table)
    has_ipa = any(kind == "ipa" for kind, _, _ in parts)
    has_lang = any(kind == "lang" for kind, _, _ in parts)
    has_directives = has_ipa or has_lang
    chosen_voice = ipa_voice if has_ipa else voice

    body: list[str] = []
    for kind, payload, seg_text in parts:
        esc_seg = _esc_text(seg_text)
        if kind == "ipa":
            body.append(f'<phoneme alphabet="ipa" ph="{_esc_attr(payload)}">{esc_seg}</phoneme>')
        elif kind == "lang" and not has_ipa:
            body.append(f'<lang xml:lang="{_esc_attr(payload)}">{esc_seg}</lang>')
        else:
            body.append(esc_seg)

    inner = "".join(body)
    clean_rate = str(rate or "").strip()
    if clean_rate and clean_rate != "0%":
        inner = f'<prosody rate="{_esc_attr(clean_rate)}">{inner}</prosody>'

    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<voice name="{_esc_attr(chosen_voice)}">{inner}</voice>'
        '</speak>'
    )
    return ssml, has_directives


def build_chunk_ssml(
    text: str,
    table: dict[str, str] | None = None,
    *,
    voice: str = DEFAULT_VOICE,
    ipa_voice: str = DEFAULT_IPA_VOICE,
    rate: str = "0%",
) -> str:
    """Build Azure Neural SSML XML for one chunk."""
    ssml, _ = build_chunk_ssml_info(text, table, voice=voice, ipa_voice=ipa_voice, rate=rate)
    return ssml
