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


def test_default_lexicon_has_clean_bcp47_and_no_latin_typo():
    lex = lexicon.load_lexicon()
    assert "Johannes van Eyck fuit hic" not in lex
    assert "Luneuilla" not in lex
    assert lex["Bruges"] == "lang:fr-FR"
    assert lex["Jan van Eyck"] == "lang:nl-NL"
    assert lex["Giovanni di Nicolao Arnolfini"] == "lang:it-IT"
    assert lex["Albrecht Dürer"] == "lang:de-DE"
    assert lex["Francisco Goya"] == "lang:es-ES"
    assert lex["Katsushika Hokusai"] == "lang:ja-JP"
    assert lex["Les Demoiselles d'Avignon"] == "lang:fr-FR"
    for phrase, val in lex.items():
        assert lexicon.parse_lang_locale(val) is not None, f"{phrase}: {val}"


def test_azure_lang_table_ignores_ascii_respellings_and_project_lang_overrides(tmp_path):
    lex_file = tmp_path / "lexicon.json"
    lex_file.write_text(json.dumps({
        "Bruges": "lang:fr",
        "Arnolfini": "lang:it-IT",
        "OldFake": "ohld-fayk",
    }), encoding="utf-8")
    project_table = {
        "Bruges": "Broozh",             # fake-English respelling must be ignored
        "Delobre": "Deh-lohb",          # fake-English respelling must be ignored
        "Arnolfini": "lang:fr-CA",      # project lang: overrides lexicon lang:
        "Vermeer": "lang:nl",           # project lang: adds normalized BCP-47
    }
    merged = lexicon.azure_lang_table(project_table, lexicon_path=lex_file)
    assert merged == {
        "Bruges": "lang:fr-FR",
        "Arnolfini": "lang:fr-CA",
        "Vermeer": "lang:nl-NL",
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
    assert f'<voice name="{ssml.DEFAULT_VOICE}">' in xml_out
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


def test_ssml_is_case_aware_and_respects_word_boundaries():
    rules = {"La Tour": "lang:fr-FR", "Fin": "lang:fr-FR"}
    text = "Finding la tour is different from finding La Tour or Fin."
    xml_out = ssml.build_chunk_ssml(text, rules)
    assert '<lang xml:lang="fr-FR">La Tour</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">Fin</lang>' in xml_out
    assert '<lang xml:lang="fr-FR">la tour</lang>' not in xml_out
    assert "<lang xml:lang=\"fr-FR\">Fin</lang>ding" not in xml_out


def test_chatterbox_speak_ignores_lang_directives():
    table = {"Bruges": "lang:fr-FR", "Delobre": "Deh-lohb", "Arnolfini": "lang:it"}
    spoken = speak.speak("In Bruges, Delobre met Arnolfini.", table)
    assert "lang:" not in spoken
    assert "Bruges" in spoken
    assert "Deh-lohb" in spoken
    assert "Arnolfini" in spoken
