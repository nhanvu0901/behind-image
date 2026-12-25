"""Unit tests for Azure Neural SSML builder (`bti.voice.ssml`)."""
from __future__ import annotations

import xml.etree.ElementTree as ET

from bti.voice.ssml import DEFAULT_IPA_VOICE, DEFAULT_VOICE, build_chunk_ssml, build_chunk_ssml_info


def _parse(ssml: str) -> ET.Element:
    return ET.fromstring(ssml)


def test_lang_tags_for_multiple_locales():
    table = {
        "Géricault": "lang:fr-FR",
        "Caravaggio": "lang:it-IT",
        "van Eyck": "lang:nl-NL",
    }
    ssml, has_dir = build_chunk_ssml_info(
        "In 1434, van Eyck influenced Caravaggio and Géricault.",
        table,
    )
    assert has_dir is True
    assert f'<voice name="{DEFAULT_VOICE}">' in ssml
    assert "In fourteen thirty-four, " in ssml
    assert '<lang xml:lang="nl-NL">van Eyck</lang>' in ssml
    assert '<lang xml:lang="it-IT">Caravaggio</lang>' in ssml
    assert '<lang xml:lang="fr-FR">Géricault</lang>' in ssml
    assert "<prosody" not in ssml
    _parse(ssml)


def test_possessive_stays_outside_lang_and_phoneme_tags():
    ssml = build_chunk_ssml("Géricault's raft and Géricault’s sketch.", {"Géricault": "lang:fr-FR"})
    assert "<lang xml:lang=\"fr-FR\">Géricault</lang>'s raft" in ssml
    assert "<lang xml:lang=\"fr-FR\">Géricault</lang>'s sketch." in ssml
    _parse(ssml)

    ssml_ipa = build_chunk_ssml("Géricault’s painting.", {"Géricault": "ipa:ʒe.ʁi.ko|Zhay-ree-koh"})
    assert f'<voice name="{DEFAULT_IPA_VOICE}">' in ssml_ipa
    assert '<phoneme alphabet="ipa" ph="ʒe.ʁi.ko">Géricault</phoneme>\'s painting.' in ssml_ipa
    _parse(ssml_ipa)


def test_longest_match_first_and_no_nesting():
    table = {
        "Théodore Géricault": "lang:fr-FR",
        "Géricault": "lang:it-IT",
        "Johannes van Eyck fuit hic": "ipa:joːˈɦɑnəs vɑn ˈɛik ˈfyɪt ˈhɪk|Yo-hahnes vahn Ike fweet hik",
        "van Eyck": "lang:nl-NL",
    }
    ssml_fr = build_chunk_ssml("Théodore Géricault painted it.", table)
    assert '<lang xml:lang="fr-FR">Théodore Géricault</lang>' in ssml_fr
    assert "it-IT" not in ssml_fr
    assert ssml_fr.count("<lang") == 1
    _parse(ssml_fr)

    ssml_ipa = build_chunk_ssml("Above the mirror reads Johannes van Eyck fuit hic.", table)
    assert f'<voice name="{DEFAULT_IPA_VOICE}">' in ssml_ipa
    assert '<phoneme alphabet="ipa" ph="joːˈɦɑnəs vɑn ˈɛik ˈfyɪt ˈhɪk">Johannes van Eyck fuit hic</phoneme>.' in ssml_ipa
    assert "<lang" not in ssml_ipa
    _parse(ssml_ipa)


def test_ipa_switches_voice_and_drops_lang_tags_in_same_chunk():
    table = {
        "Géricault": "lang:fr-FR",
        "Fecit": "ipa:ˈfeːkit|Fay-kit",
    }
    ssml = build_chunk_ssml("Géricault wrote Fecit here.", table)
    assert f'<voice name="{DEFAULT_IPA_VOICE}">' in ssml
    assert '<phoneme alphabet="ipa" ph="ˈfeːkit">Fecit</phoneme>' in ssml
    assert "<lang" not in ssml
    assert "Géricault wrote " in ssml
    _parse(ssml)


def test_xml_escaping_in_text_and_attributes():
    from bti.voice.ssml import _esc_attr

    table = {
        "A&B": "ipa:ˈa&b'|Ay-and-Bee",
        "Bad<Dir>": 'ipa:x"<y>',
    }
    ssml = build_chunk_ssml('AT&T saw a<b >c and A&B with Bad<Dir> and "quotes".', table)
    assert "AT&amp;T" in ssml
    assert "a&lt;b" in ssml
    assert "&gt;c" in ssml
    assert 'ph="ˈa&amp;b&apos;"' in ssml
    assert ">A&amp;B</phoneme>" in ssml
    # Malformed ipa: directive with forbidden XML chars is never leaked into SSML output.
    assert "ipa:" not in ssml
    assert "Bad&lt;Dir&gt;" in ssml
    assert _esc_attr('a&b"c<d>e\'f') == "a&amp;b&quot;c&lt;d&gt;e&apos;f"
    root = _parse(ssml)
    assert root is not None


def test_rate_omits_prosody_at_zero_and_wraps_otherwise():
    ssml_zero, has_dir = build_chunk_ssml_info("Plain English sentence.", {}, rate="0%")
    assert has_dir is False
    assert "<prosody" not in ssml_zero
    _parse(ssml_zero)

    ssml_empty = build_chunk_ssml("Plain English sentence.", {}, rate="")
    assert "<prosody" not in ssml_empty
    _parse(ssml_empty)

    ssml_slow = build_chunk_ssml("Plain English sentence.", {}, rate="-5%")
    assert '<prosody rate="-5%">Plain English sentence.</prosody>' in ssml_slow
    _parse(ssml_slow)


def test_legacy_ascii_and_dashes_work_in_ssml():
    table = {"Arnolfini": "Ar-nol-fee-nee", "Géricault": "lang:fr-FR"}
    ssml = build_chunk_ssml("Arnolfini — painted by Géricault — hangs here.", table)
    assert "Ar-nol-fee-nee, painted by " in ssml
    assert '<lang xml:lang="fr-FR">Géricault</lang>, hangs here.' in ssml
    _parse(ssml)
