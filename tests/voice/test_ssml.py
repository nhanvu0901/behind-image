"""Tests for shared foreign-language lexicon and clean Azure Neural SSML builder."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET

from bti.voice import lexicon, speak, ssml


def test_parse_lang_locale_maps_2_letter_and_bcp47():
    assert lexicon.parse_lang_locale("lang:fr") == "fr-FR"
    assert lexicon.parse_lang_locale("lang:it") == "it-IT"
    assert lexicon.parse_lang_locale("lang:nl") == "nl-NL"
    assert lexicon.parse_lang_locale("lang:de") == "de-DE"
    assert lexicon.parse_lang_locale("lang:es") == "es-ES"
    assert lexicon.parse_lang_locale("lang:ja") == "ja-JP"
    assert lexicon.parse_lang_locale("lang:pt") == "pt-PT"
    assert lexicon.parse_lang_locale("lang:fr-ca") == "fr-CA"
    assert lexicon.parse_lang_locale("lang:IT_it") == "it-IT"
    assert lexicon.parse_lang_locale("Broozh") is None
    assert lexicon.parse_lang_locale("Deh-lohb") is None
    assert lexicon.parse_lang_locale("") is None


def test_parse_azure_directive_supports_plain_lang_sub():
    assert lexicon.parse_azure_directive("plain") == ("plain", "")
    assert lexicon.parse_azure_directive("  PLAIN  ") == ("plain", "")
    assert lexicon.parse_azure_directive("lang:fr") == ("lang", "fr-FR")
    assert lexicon.parse_azure_directive("lang:IT_it") == ("lang", "it-IT")
    assert lexicon.parse_azure_directive("sub:Yahn van Ike") == ("sub", "Yahn van Ike")
    assert lexicon.parse_azure_directive("sub:") is None
    assert lexicon.parse_azure_directive("sub:   ") is None
    assert lexicon.parse_azure_directive("sub:<bad>") is None
    assert lexicon.parse_azure_directive("sub:" + "a" * 121) is None
    assert lexicon.parse_azure_directive("Broozh") is None
    assert lexicon.parse_azure_directive("") is None


def test_default_lexicon_has_english_first_directives_and_no_latin_typo():
    lex = lexicon.load_lexicon()
    assert "Johannes van Eyck fuit hic" not in lex
    assert "Luneuilla" not in lex
    # Anglicized / documentary standard names stay plain English.
    for name in (
        "Jan van Eyck", "Van Eyck", "van Eyck", "Johannes Vermeer", "Pieter Bruegel",
        "Hieronymus Bosch", "Petrus Christus", "Ghent", "Giovanni di Nicolao Arnolfini",
        "Giovanni Arnolfini", "Giovanni", "Arnolfini", "Costanza Trenta", "Costanza",
        "Lucca", "Artemisia Gentileschi", "Caravaggio", "Albrecht Dürer", "Gustav Klimt",
        "Erwin Panofsky", "Panofsky", "Francisco Goya", "Diego Velázquez", "Pablo Picasso",
        "Eugène Delacroix", "Delacroix", "Théodore Géricault", "Géricault", "Versailles",
        "Marie Antoinette",
    ):
        assert lex[name] == "plain", f"{name}: {lex.get(name)}"
    # Rare / hard foreign names keep BCP-47 lang tags.
    assert lex["Bruges"] == "lang:fr-FR"
    assert lex["Hernoul le Fin"] == "lang:fr-FR"
    assert lex["Emilie Flöge"] == "lang:de-DE"
    assert lex["Príncipe Pío"] == "lang:es-ES"
    assert lex["Katsushika Hokusai"] == "lang:ja-JP"
    assert lex["Kanagawa"] == "lang:ja-JP"
    assert lex["Les Demoiselles d'Avignon"] == "lang:fr-FR"
    for phrase, val in lex.items():
        parsed = lexicon.parse_azure_directive(val)
        assert parsed is not None and parsed[0] in {"plain", "lang"}, f"{phrase}: {val}"


def test_azure_lang_table_merge_precedence_and_plain_blocks_project_lang(tmp_path):
    lex_file = tmp_path / "lexicon.json"
    lex_file.write_text(json.dumps({
        "Bruges": "lang:fr",
        "Arnolfini": "lang:it-IT",
        "Van Eyck": "plain",
        "Jan van Eyck": "plain",
        "Giovanni": "plain",
        "Delobre": "lang:fr-FR",
        "OldFake": "ohld-fayk",
    }), encoding="utf-8")
    project_table = {
        "Bruges": "Broozh",                     # fake-English respelling ignored
        "Van Eyck": "lang:nl-NL",               # BLOCKED by shared "plain"
        "Jan van Eyck": "sub:Yahn van Ike",     # explicit sub: ALLOWED over shared "plain"
        "Delobre": "plain",                     # explicit plain ALLOWED over shared "lang:"
        "Arnolfini": "lang:fr-CA",              # project lang: overrides shared lang:
        "Luneuilla": "lang:fr",                 # new project lang: normalized to BCP-47
    }
    merged = lexicon.azure_lang_table(project_table, lexicon_path=lex_file)
    assert merged == {
        "Bruges": "lang:fr-FR",
        "Arnolfini": "lang:fr-CA",
        "Van Eyck": "plain",
        "Jan van Eyck": "sub:Yahn van Ike",
        "Giovanni": "plain",
        "Delobre": "plain",
        "Luneuilla": "lang:fr-FR",
    }


def test_ssml_longest_match_first_and_valid_xml():
    rules = {
        "Jan van Eyck": "lang:nl-NL",
        "van Eyck": "lang:nl-NL",
        "Giovanni di Nicolao Arnolfini": "lang:it-IT",
        "Giovanni Arnolfini": "lang:it-IT",
        "Arnolfini": "lang:it-IT",
        "Bruges": "lang:fr-FR",
        "Les Demoiselles d'Avignon": "lang:fr-FR",
    }
    text = (
        "In Bruges, Jan van Eyck painted Giovanni di Nicolao Arnolfini's portrait "
        "centuries before Les Demoiselles d’Avignon."
    )
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, rules)
    assert has_tags is True
    assert 'xml:lang="en-GB"' in xml_out
    assert 'xmlns:mstts="https://www.w3.org/2001/mstts"' in xml_out
    assert f'<voice name="{ssml.DEFAULT_VOICE}">' in xml_out
    assert '<mstts:express-as style="audiobook" styledegree="0.65">' in xml_out
    assert "parameters=" not in xml_out
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert '<lang xml:lang="nl-NL">Jan van Eyck</lang>' in xml_out
    assert '<lang xml:lang="it-IT">Giovanni di Nicolao Arnolfini</lang>\'s' in xml_out
    assert '<lang xml:lang="fr-FR">Les Demoiselles d’Avignon</lang>' in xml_out
    assert xml_out.count("<lang ") == 4
    root = ET.fromstring(xml_out)
    assert root.tag.endswith("speak")


def test_ssml_normalizes_standalone_amp_and_escapes_xml():
    text = "Light & shadow <in> \"Bruges\" — A&B"
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, {"Bruges": "lang:fr-FR"})
    assert has_tags is True
    assert "Light and shadow" in xml_out
    assert "&lt;in&gt;" in xml_out
    assert "A&amp;B" in xml_out
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    ET.fromstring(xml_out)


def test_ssml_case_insensitive_multiword_and_single_word_uppercase_guard():
    rules = {
        "van Eyck": "lang:nl-NL",
        "de La Tour": "lang:fr-FR",
        "Jan van Eyck": "lang:nl-NL",
        "Fin": "lang:fr-FR",
        "Lucca": "lang:it-IT",
        "Bruges": "lang:fr-FR",
    }
    text = (
        "Finding fin or bruges is different from Fin, Bruges, and Lucca. "
        "Van Eyck and van Eyck met De La Tour and de La Tour before Jan Van Eyck arrived."
    )
    xml_out = ssml.build_chunk_ssml(text, rules)
    assert '<lang xml:lang="fr-FR">Fin</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert '<lang xml:lang="it-IT">Lucca</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">fin</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">bruges</lang>' not in xml_out
    assert "<lang xml:lang=\"fr-FR\">Fin</lang>ding" not in xml_out
    assert '<lang xml:lang="nl-NL">Van Eyck</lang>' in xml_out
    assert '<lang xml:lang="nl-NL">van Eyck</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">De La Tour</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">de La Tour</lang>' in xml_out
    assert '<lang xml:lang="nl-NL">Jan Van Eyck</lang>' in xml_out
    ET.fromstring(xml_out)


def test_ssml_protects_latin_inscriptions_and_preserves_paragraphs():
    rules = {
        "Jan van Eyck": "lang:nl-NL",
        "van Eyck": "lang:nl-NL",
        "de La Tour": "lang:fr-FR",
        "La Tour": "lang:fr-FR",
        "Bruges": "lang:fr-FR",
        "Lothar": "lang:fr-FR",
        "Luneuilla": "lang:fr-FR",
    }
    text = (
        "In Bruges, the wall reads Johannes van Eyck fuit hic fourteen thirty-four, which means he was here.\n\n"
        "Another canvas reads G. de La Tour Fecit Luneuilla Lothar. Later, Jan van Eyck returned to Bruges."
    )
    spans = ssml.find_latin_spans(text)
    protected = [text[a:b] for a, b in spans]
    assert "Johannes van Eyck fuit hic fourteen thirty-four" in protected
    assert "G. de La Tour Fecit Luneuilla Lothar" in protected

    xml_out = ssml.build_chunk_ssml(text, rules, temperature=0.4)
    assert 'parameters="temperature=0.4"' in xml_out
    assert "<p><s>In <lang xml:lang=\"fr-FR\">Bruges</lang>, the wall reads Johannes van Eyck fuit hic fourteen thirty-four, which means he was here.</s></p>" in xml_out
    assert "<p><s>Another canvas reads G. de La Tour Fecit Luneuilla Lothar.</s> <s>Later, <lang xml:lang=\"nl-NL\">Jan van Eyck</lang> returned to <lang xml:lang=\"fr-FR\">Bruges</lang>.</s></p>" in xml_out
    assert "Johannes van Eyck fuit hic fourteen thirty-four" in xml_out
    assert "G. de La Tour Fecit Luneuilla Lothar" in xml_out
    assert '<lang xml:lang="nl-NL">Jan van Eyck</lang>' in xml_out
    assert xml_out.count('<lang xml:lang="fr-FR">Bruges</lang>') == 2
    assert '<lang xml:lang="nl-NL">van Eyck</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">de La Tour</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">Lothar</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">Luneuilla</lang>' not in xml_out
    root = ET.fromstring(xml_out)
    voice_el = root.find("{http://www.w3.org/2001/10/synthesis}voice")
    assert voice_el is not None
    express_el = voice_el.find("{https://www.w3.org/2001/mstts}express-as")
    assert express_el is not None
    ps = express_el.findall("{http://www.w3.org/2001/10/synthesis}p")
    assert len(ps) == 2
    assert len(ps[0].findall("{http://www.w3.org/2001/10/synthesis}s")) == 1
    assert len(ps[1].findall("{http://www.w3.org/2001/10/synthesis}s")) == 2


def test_ssml_temperature_omitted_when_none():
    xml_out = ssml.build_chunk_ssml("Hello Bruges.", {"Bruges": "lang:fr-FR"}, temperature=None)
    assert "parameters=" not in xml_out
    assert f'<voice name="{ssml.DEFAULT_VOICE}">' in xml_out
    ET.fromstring(xml_out)


def test_default_lexicon_includes_standalone_short_names():
    lex = lexicon.load_lexicon()
    for name, val in {
        "Giovanni": "plain",
        "Costanza": "plain",
        "Lucca": "plain",
        "Ghent": "plain",
        "Erwin Panofsky": "plain",
        "Panofsky": "plain",
        "Van Eyck": "plain",
        "De La Tour": "lang:fr-FR",
        "Bruges": "lang:fr-FR",
        "Hernoul le Fin": "lang:fr-FR",
    }.items():
        assert lex.get(name) == val


def test_ssml_plain_blocks_nested_lang_and_has_tags_false_when_only_plain():
    rules = {
        "Jan van Eyck": "plain",
        "van Eyck": "lang:nl-NL",
        "Eyck": "lang:nl-NL",
        "Arnolfini": "plain",
    }
    text = "Jan van Eyck painted Arnolfini."
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, rules)
    assert has_tags is False
    assert "<lang" not in xml_out
    assert "<sub" not in xml_out
    assert "Jan van Eyck painted Arnolfini." in xml_out
    ET.fromstring(xml_out)


def test_ssml_sub_directive_escapes_attr_and_respects_latin_guard():
    rules = {
        "Jan van Eyck": "sub:Yahn \"van\" Ike's",
        "Bruges": "lang:fr-FR",
        "Hernoul le Fin": "lang:fr-FR",
        "Van Eyck": "plain",
        "Fin": "sub:Fahn",
    }
    text = (
        "In Bruges, Jan van Eyck painted Hernoul le Fin while finding fin. "
        "The Latin wall reads Johannes van Eyck fuit hic 1434."
    )
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, rules)
    assert has_tags is True
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">Hernoul le Fin</lang>' in xml_out
    assert '<sub alias="Yahn &quot;van&quot; Ike&apos;s">Jan van Eyck</sub>' in xml_out
    assert '<sub alias="Fahn">fin</sub>' not in xml_out
    assert "Johannes van Eyck fuit hic 1434" in xml_out
    assert '<sub alias="Yahn' not in xml_out.split("reads ", 1)[1]
    ET.fromstring(xml_out)


def test_ssml_shared_plain_blocks_project_lang_end_to_end():
    merged = lexicon.azure_lang_table({
        "Van Eyck": "lang:nl-NL",
        "Jan van Eyck": "lang:nl-NL",
    })
    xml_out, has_tags = ssml.build_chunk_ssml_info(
        "In Bruges, Jan van Eyck and Van Eyck met Hernoul le Fin.",
        merged,
    )
    assert has_tags is True
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">Hernoul le Fin</lang>' in xml_out
    assert "<lang xml:lang=\"nl-NL\">" not in xml_out
    assert "Jan van Eyck and Van Eyck" in xml_out
    ET.fromstring(xml_out)


def test_chatterbox_speak_ignores_azure_directives():
    table = {
        "Bruges": "lang:fr-FR",
        "Delobre": "Deh-lohb",
        "Arnolfini": "lang:it",
        "Van Eyck": "plain",
        "Ghent": "sub:Gent",
    }
    spoken = speak.speak("In Bruges, Delobre met Arnolfini, Van Eyck, and Ghent.", table)
    assert "lang:" not in spoken
    assert "sub:" not in spoken
    assert "plain" not in spoken
    assert "Bruges" in spoken
    assert "Deh-lohb" in spoken
    assert "Arnolfini" in spoken
    assert "Van Eyck" in spoken
    assert "Ghent" in spoken


def test_ssml_ps_wrapping_abbreviations_and_no_cross_sentence_tags():
    ns = "{http://www.w3.org/2001/10/synthesis}"
    mstts_ns = "{https://www.w3.org/2001/mstts}"
    rules = {
        "Bruges": "lang:fr-FR",
        "La Tour": "lang:fr-FR",
        "Turner": "plain",
        "St. Eligius": "sub:Saint Eligius",
    }
    text = (
        "In Bruges, St. Eligius welcomed Mr. Smith, Mrs. Jones, Ms. Brown, and Dr. Reed Jr. and Sr. vs. No. 5 (c. 1434, ca. 1435). "
        "Next, J. M. W. Turner studied G. de La Tour! "
        "“Did he leave?” Yes.\n\n"
        "A second paragraph closes the chapter."
    )
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, rules, temperature=0.4)
    assert has_tags is True
    assert xml_out.startswith(
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="en-GB">'
        f'<voice name="{ssml.DEFAULT_VOICE}" parameters="temperature=0.4">'
        '<mstts:express-as style="audiobook" styledegree="0.65"><p><s>'
    )
    assert xml_out.endswith("</s></p></mstts:express-as></voice></speak>")

    root = ET.fromstring(xml_out)
    voice_el = root.find(f"{ns}voice")
    express_el = voice_el.find(f"{mstts_ns}express-as")
    assert express_el is not None
    ps = express_el.findall(f"{ns}p")
    assert len(ps) == 2

    p1_sents = ["".join(s.itertext()) for s in ps[0].findall(f"{ns}s")]
    assert p1_sents == [
        "In Bruges, St. Eligius welcomed Mr. Smith, Mrs. Jones, Ms. Brown, and Dr. Reed Jr. and Sr. vs. No. 5 (c. 1434, ca. 1435).",
        "Next, J. M. W. Turner studied G. de La Tour!",
        "“Did he leave?”",
        "Yes.",
    ]
    p2_sents = ["".join(s.itertext()) for s in ps[1].findall(f"{ns}s")]
    assert p2_sents == ["A second paragraph closes the chapter."]

    # Ensure <lang> and <sub> stay strictly inside <s> elements.
    for s_el in root.iter(f"{ns}s"):
        for child in s_el:
            assert child.tag in {f"{ns}lang", f"{ns}sub"}
    assert '<sub alias="Saint Eligius">St. Eligius</sub>' in xml_out
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">La Tour</lang>' in xml_out


def test_ssml_latin_guard_survives_sentence_split_within_paragraph():
    rules = {
        "van Eyck": "lang:nl-NL",
        "Luneuilla": "lang:fr-FR",
        "Bruges": "lang:fr-FR",
    }
    text = "The frame says Johannes van Eyck fuit hic 1434. Later in Bruges, G. de La Tour Fecit Luneuilla Lothar."
    xml_out, has_tags = ssml.build_chunk_ssml_info(text, rules)
    assert has_tags is True
    assert '<lang xml:lang="nl-NL">van Eyck</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">Luneuilla</lang>' not in xml_out
    assert '<lang xml:lang="fr-FR">Bruges</lang>' in xml_out
    assert "</p>" in xml_out and "</s> <s>" in xml_out
    ET.fromstring(xml_out)


def test_ssml_default_harry_audiobook_065_envelope():
    ns = "{http://www.w3.org/2001/10/synthesis}"
    mstts_ns = "{https://www.w3.org/2001/mstts}"
    rules = {"Bruges": "lang:fr-FR", "St. Eligius": "sub:Saint Eligius"}
    xml_out, has_tags = ssml.build_chunk_ssml_info("In Bruges, St. Eligius waited.", rules)
    assert has_tags is True
    assert xml_out == (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="en-GB">'
        '<voice name="en-GB-Harry:MAI-Voice-2.1">'
        '<mstts:express-as style="audiobook" styledegree="0.65">'
        '<p><s>In <lang xml:lang="fr-FR">Bruges</lang>, '
        '<sub alias="Saint Eligius">St. Eligius</sub> waited.</s></p>'
        "</mstts:express-as></voice></speak>"
    )
    assert "parameters=" not in xml_out
    root = ET.fromstring(xml_out)
    express = root.find(f"{ns}voice/{mstts_ns}express-as")
    assert express is not None and express.attrib == {"style": "audiobook", "styledegree": "0.65"}

    # Plain sentence without pronunciation tags still wraps in express-as, with has_tags=False.
    plain_xml, plain_has_tags = ssml.build_chunk_ssml_info("A quiet gallery.", rules)
    assert plain_has_tags is False
    assert '<mstts:express-as style="audiobook" styledegree="0.65">' in plain_xml
    ET.fromstring(plain_xml)


def test_ssml_style_none_or_empty_omits_mstts_and_locale_matches_voice():
    xml_none = ssml.build_chunk_ssml("Hello world.", style=None)
    assert "xmlns:mstts" not in xml_none
    assert "mstts:express-as" not in xml_none
    assert 'xml:lang="en-GB"' in xml_none
    ET.fromstring(xml_none)

    xml_empty = ssml.build_chunk_ssml("Hello world.", style="", voice="en-US-Andrew:DragonHDOmniV2Neural")
    assert "xmlns:mstts" not in xml_empty
    assert "mstts:express-as" not in xml_empty
    assert 'xml:lang="en-US"' in xml_empty
    ET.fromstring(xml_empty)

    xml_fallback = ssml.build_chunk_ssml("Hello world.", style="narration", styledegree=None, voice="CustomVoice")
    assert 'xml:lang="en-US"' in xml_fallback
    assert '<mstts:express-as style="narration">' in xml_fallback
    assert "styledegree=" not in xml_fallback
    ET.fromstring(xml_fallback)
