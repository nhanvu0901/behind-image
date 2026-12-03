"""The text corrections of an entry (bti/library/textfix.py): the layout rules, the correction files and the recorded disagreements.
Everything runs on a temporary library and fake pages: nothing reads or writes the real library."""
import json

import pytest

from bti.library import catalogue, clean, config, dossiers, extract, textfix


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LIB_DIR", tmp_path / "library")
    (config.LIB_DIR / "overrides" / "text").mkdir(parents=True)
    return config.LIB_DIR


def pages(monkeypatch, texts: dict[int, str]):
    monkeypatch.setattr(extract, "page_text", lambda b, n: (texts[n], "clean"))


def corrections(book: str, works: dict):
    (config.LIB_DIR / "overrides" / "text" / f"{book}.json").write_text(
        json.dumps({"book_id": book, "works": works}, ensure_ascii=False), encoding="utf-8")


def W(wid, a, b, title="The Arnolfini Portrait", artist="Jan van Eyck"):
    return {"id": wid, "n": int(wid[-3:]), "pdf_pages": [a, b], "title": title, "artist": artist}


def body_paras(e):
    return e["body"].split("\n\n")


# ---------------------------------------------------------------- a Hodge entry: title page, plate, details page
HODGE_TITLE = """[page-type] body
# THE ARNOLFINI PORTRAIT
[meta] JAN VAN EYCK
[meta] 1434

National Gallery, London, UK

THE EARLY LIFE OF Jan van Eyck (c. 1390–1441) is a mystery. It is thought he was born in Maaseik in present-day Belgium.

[caption] Portrait of a Man, Jan van Eyck, 1433, oil on oak panel, 26 × 19 cm (10 ¼ × 7½ in.), National Gallery, London, UK

Believed to be a self-portrait of Van Eyck, on the frame is an inscription that is a pun on his name: ‘Als Ich Can’ (I/Eyck can).
"""
HODGE_DETAILS = """[page-type] body
## COSTLY CLOTHES

The Oriental rug was a rare commodity in isth-century northern Europe.

## SYMBOLS

One of Van Eyck’s techniques was the incorporation of symbols that viewers could hunt for, enabling them to read his paintings.

Van Eyck painted with precision and confidence. His handling of oil paint was masterful and he used varied techniques.

JESVS NAZA

Train Tracks at the Saint-Lazare Station, Claude Monet, 1877, oil on canvas, 60.5 × 81 cm (23¾ x 32 in.), Pola Museum of Art, Kanagawa, Japan The Impressionists were inspired by Turner’s free handling.
"""


def test_hodge_layout_rules(lib, monkeypatch):
    pages(monkeypatch, {22: HODGE_TITLE, 23: "[page-type] plate", 24: HODGE_DETAILS})
    e = clean.entry(W("hodge_aid/003", 22, 24))
    paras = body_paras(e)
    # the label under the title is meta, not a paragraph
    assert "National Gallery, London, UK" in e["outline"]["meta"] and "National Gallery, London, UK" not in paras
    # the call-out of the details page is moved to the end of the introduction, before the first detail
    assert paras.index("Van Eyck painted with precision and confidence. His handling of oil paint was masterful and he used varied "
                       "techniques.") == paras.index("## COSTLY CLOTHES") - 1
    # a line in capitals read from a picture is dropped
    assert "JESVS NAZA" not in e["body"]
    # both comparison boxes come after the main text, each under a heading that names the other picture
    i1 = paras.index("## Side box on another work: Portrait of a Man, Jan van Eyck, 1433")
    i2 = paras.index("## Side box on another work: Train Tracks at the Saint-Lazare Station, Claude Monet, 1877")
    assert i1 > paras.index("## SYMBOLS") and paras[i1 + 1].startswith("Believed to be a self-portrait")
    assert paras[i2 + 1] == "The Impressionists were inspired by Turner’s free handling."
    # the glued caption is a caption; box headings are not details of the painting
    assert any(c["text"].startswith("Train Tracks at the Saint-Lazare Station") and c["text"].endswith("Japan")
               for c in e["outline"]["captions"])
    assert e["outline"]["details"] == ["COSTLY CLOTHES", "SYMBOLS"]
    assert [b["kind"] for b in e["outline"]["boxes"]] == ["other_work", "other_work"]
    assert e["fixes"]["roles"]["other_work"] == 2 and e["fixes"]["roles"]["callout"] == 1


def test_a_caption_of_a_detail_of_this_work_is_a_plain_side_box(lib, monkeypatch):
    page = HODGE_TITLE.replace("[caption] Portrait of a Man, Jan van Eyck, 1433,",
                               "[caption] Detail from The Arnolfini Portrait, Jan van Eyck, 1434,")
    pages(monkeypatch, {22: page})
    e = clean.entry(W("hodge_aid/003", 22, 22))
    assert "## Side box: The Arnolfini Portrait, Jan van Eyck, 1434" in body_paras(e)
    # same title, another artist: another work
    assert not textfix.same_work("Cornelia, Mother of the Gracchi, Pierre Peyron, 1782, oil on canvas, 24 × 32 cm, Musée, France",
                                 {"title": "Cornelia, Mother of the Gracchi", "artist": "Angelica Kauffmann"})
    assert not textfix.same_work("At the Moulin Rouge, The Dance, Henri de Toulouse-Lautrec, 1890, oil on canvas, 115 × 150 cm, USA",
                                 {"title": "At the Moulin Rouge", "artist": "Henri de Toulouse-Lautrec"})
    assert textfix.same_work("Back of the Portinari Altarpiece, the Annunciation, Hugo van der Goes, c. 1479, oil on panel, 253 x 141 cm",
                             {"title": "Portinari Altarpiece", "artist": "Hugo van der Goes"})


def test_a_titled_aside_and_a_place_caption_become_side_boxes(lib, monkeypatch):
    p1 = ("[page-type] body\n# PROCESSION OF THE MAGI\n[meta] BENOZZO GOZZOLI\n\nTHE SON OF A tailor, Benozzo Gozzoli was born in "
          "Sant’Ilario and moved to Florence in 1427.\n\nPalazzo Medici Riccardi, Florence, Italy\n\nBetween 1444 and 1484, the sculptor "
          "Michelozzo designed the Medici Palace for Cosimo de’ Medici, blending Gothic and classical styles.\n")
    p2 = ("[page-type] body\n## THE KING\n\nThe young king rides a white horse.\n\nThe bombing of Guernica\n\nIn 1937, a journalist was "
          "sent to Spain to report on the Civil War and his account of the bombing was published widely.\n")
    pages(monkeypatch, {42: p1, 43: p2})
    e = clean.entry(W("hodge_aid/008", 42, 43, "Procession of the Magi", "Benozzo Gozzoli"))
    paras = body_paras(e)
    assert "## Side box: Palazzo Medici Riccardi, Florence, Italy" in paras
    assert "## Side box: The bombing of Guernica" in paras and "The bombing of Guernica" not in paras
    assert paras[paras.index("## THE KING") + 1] == "The young king rides a white horse."


# ---------------------------------------------------------------- correction files
def test_corrections_apply_and_a_miss_is_reported(lib, monkeypatch):
    pages(monkeypatch, {22: HODGE_TITLE, 23: "[page-type] plate", 24: HODGE_DETAILS})
    corrections("hodge_aid", {"hodge_aid/003": [
        {"op": "replace", "page": 24, "find": "isth-century", "replace": "15th-century", "why": "OCR (print p. 20)"},
        {"op": "replace", "page": 24, "find": "no such words", "replace": "x", "why": "test"},
        {"op": "drop", "page": 22, "para": "THE EARLY LIFE", "why": "test"},
        {"op": "replace", "page": 99, "find": "a", "replace": "b", "why": "test"}]})
    e = clean.entry(W("hodge_aid/003", 22, 24))
    assert "15th-century northern Europe" in e["body"] and "isth" not in e["body"]
    assert "THE EARLY LIFE" not in e["body"]
    failed = e["fixes"]["failed"]
    assert len(e["fixes"]["applied"]) == 2 and len(failed) == 2
    assert "occurs 0 times" in failed[0]["error"] and "not a text page" in failed[1]["error"]


def test_mark_split_join_and_move(lib, monkeypatch):
    p = ("[page-type] body\n## FIRST\n\nOne detail.\n\n## SECOND\n\nAnother detail.\n\nDramatic changes From 1920 to 1930, the "
         "nation grew richer.\n\nTondos were popular formats during the\n\nRenaissance; the term was invented\n\nat the time.\n\n"
         "A paragraph about a painting by someone else.\n")
    pages(monkeypatch, {5: p})
    corrections("payne_gae", {"payne_gae/001": [
        {"op": "split", "page": 5, "para": "Dramatic changes", "at": "From 1920", "as": "drop", "then": "box", "title": "Dramatic changes",
         "why": "a glued box title"},
        {"op": "join", "page": 5, "para": "Tondos were", "through": "at the time", "why": "lines of one paragraph"},
        {"op": "mark", "page": 5, "para": "A paragraph about", "as": "other_work", "title": "Another, Someone, 1900", "why": "box"},
        {"op": "move", "page": 5, "para": "Another detail.", "before": "FIRST", "why": "reading order"}]})
    e = clean.entry(W("payne_gae/001", 5, 5))
    paras = body_paras(e)
    assert not e["fixes"]["failed"]
    assert paras[:2] == ["Another detail.", "## FIRST"]
    assert "Tondos were popular formats during the Renaissance; the term was invented at the time." in paras
    assert paras[-4:] == ["## Side box: Dramatic changes", "From 1920 to 1930, the nation grew richer.",
                          "## Side box on another work: Another, Someone, 1900", "A paragraph about a painting by someone else."]


@pytest.mark.parametrize("bad", [
    {"works": {"hodge_aid/003": [{"op": "replace", "page": 3, "find": "a", "replace": "b"}]}},          # no why
    {"works": {"hodge_aid/003": [{"op": "paint", "page": 3, "why": "x"}]}},                             # unknown op
    {"works": {"payne_gae/003": []}},                                                                   # a work of another book
    {"works": {"hodge_aid/003": [{"op": "mark", "page": 3, "para": "x", "as": "nonsense", "why": "x"}]}},
    {"works": []},
])
def test_a_malformed_correction_file_stops_the_build(lib, bad):
    (lib / "overrides" / "text" / "hodge_aid.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(catalogue.LibraryDataError):
        textfix.load_corrections("hodge_aid")


def test_check_book_lists_the_corrections_that_no_longer_match(lib, monkeypatch):
    (lib / "books" / "hodge_aid").mkdir(parents=True)
    (lib / "books" / "hodge_aid" / "works.json").write_text(json.dumps([W("hodge_aid/003", 22, 24)]), encoding="utf-8")
    pages(monkeypatch, {22: HODGE_TITLE, 23: "[page-type] plate", 24: HODGE_DETAILS})
    corrections("hodge_aid", {"hodge_aid/003": [{"op": "replace", "page": 24, "find": "isth-century", "replace": "15th-century",
                                                  "why": "OCR"}],
                              "hodge_aid/050": [{"op": "drop", "page": 1, "para": "x", "why": "x"}]})
    assert [f["work_id"] for f in textfix.check_book("hodge_aid")] == ["hodge_aid/050"]


# ---------------------------------------------------------------- general rules of every book
def test_sidebars_become_one_box_across_a_page(lib, monkeypatch):
    p1 = ("[page-type] body\n\nMain text that goes on.\n\n[sidebar-start] The Great Protest\n\nOn October 5, a group convened.\n\n"
          "But in his own\n\n[sidebar-end]\n\n[continues]\n")
    p2 = "[page-type] body\n\n[sidebar-start]\n\nsmall way, he was revolutionary.\n\n[sidebar-end]\n\nMore main text.\n"
    pages(monkeypatch, {1: p1, 2: p2})
    e = clean.entry(W("dasal_artcurious/001", 1, 2, "Theme", None))
    assert "[sidebar" not in e["body"]
    assert body_paras(e) == ["Main text that goes on.", "More main text.", "## Side box: The Great Protest",
                             "On October 5, a group convened.", "But in his own small way, he was revolutionary."]


def test_cut_paragraphs_are_joined(lib, monkeypatch):
    p1 = ("[page-type] body\n\nAs Pollock could not afford artists’\n\ncanvases he bought cheaper ones.\n\n"
          "[quote] The Garden is a painting that roars with\n\nthe noise of its crowd.\n\nThe city’s flowering under its\n\n[continues]\n")
    p2 = "[page-type] plate\n\n[caption] A picture."
    p3 = "[page-type] body\n\n# A headline\n\nMedici ruler Lorenzo.\n\n## NEXT\n\nText.\n"
    pages(monkeypatch, {1: p1, 2: p2, 3: p3})
    e = clean.entry(W("hagen_wgps/017", 1, 3, "Procris", "Piero di Cosimo"))
    assert body_paras(e) == ["As Pollock could not afford artists’ canvases he bought cheaper ones.",
                             "The Garden is a painting that roars with the noise of its crowd.",
                             "The city’s flowering under its Medici ruler Lorenzo.", "# A headline", "## NEXT", "Text."]


def test_a_finished_paragraph_is_not_joined_past_a_heading(lib, monkeypatch):
    p1 = "[page-type] body\n\n## JOHN\n\nJohn was beheaded long before.\n\nCAL S\n\n[continues]\n"
    p2 = "[page-type] body\n\n## THE VIRGIN\n\nThe Virgin is smaller.\n"
    pages(monkeypatch, {1: p1, 2: p2})
    e = clean.entry(W("hodge_aid/018", 1, 2, "Isenheim Altarpiece", "Matthias Grünewald"))
    assert body_paras(e) == ["## JOHN", "John was beheaded long before.", "## THE VIRGIN", "The Virgin is smaller."]


def test_a_quotation_goes_on_on_the_next_page(lib, monkeypatch):
    p1 = "[page-type] body\n\n[quote] Someone turned her around. Faced with her abdication of\n\n[caption] Objects.\n\n[continues]\n"
    p2 = "[page-type] body\n\n[quote] human psychology, a group formed.\n\nAfter.\n"
    pages(monkeypatch, {1: p1, 2: p2})
    e = clean.entry(W("brookehitching_mad/060", 1, 2, "Rhythm 0", "Marina Abramović"))
    assert body_paras(e) == ["> Someone turned her around. Faced with her abdication of human psychology, a group formed.", "After."]


# ---------------------------------------------------------------- disagreements of the books
def test_recorded_disagreements_reach_the_dossier(lib, monkeypatch):
    (lib / "overrides" / "text" / "conflicts.json").write_text(json.dumps({"conflicts": [
        {"topic": "the saint carved on the chair", "kind": "between_books", "why": "both printed",
         "values": [{"work_id": "payne_gae/002", "page": 28, "value": "St Martha"},
                    {"work_id": "hodge_aid/003", "page": 24, "value": "St Margaret"}]},
        {"topic": "time of day", "kind": "within_book", "why": "both printed",
         "values": [{"work_id": "hodge_aid/050", "page": 220, "value": "morning"},
                    {"work_id": "hodge_aid/050", "page": 221, "value": "evening"}]}]}), encoding="utf-8")
    got = textfix.dossier_conflicts(["payne_gae/002", "hodge_aid/003"])
    assert len(got) == 1 and got[0]["field"] == "text: the saint carved on the chair"
    assert [v["value"] for v in got[0]["values"]] == ["St Martha", "St Margaret"]
    assert textfix.dossier_conflicts(["hodge_aid/003"]) == []                      # one passage only: nothing to dispute
    assert [c["topic"] for c in textfix.dossier_conflicts(["hodge_aid/050"])] == ["time of day"]
    # the dossier carries them next to the identity conflicts
    for bid, n, a, b in (("payne_gae", 2, 1, 1), ("hodge_aid", 3, 22, 24)):
        (lib / "books" / bid).mkdir(parents=True, exist_ok=True)
        (lib / "books" / bid / "works.json").write_text(json.dumps([{**W(f"{bid}/{n:03d}", a, b), "year": "1434"}]), encoding="utf-8")
    pages(monkeypatch, {1: "[page-type] body\n\nText.", 22: HODGE_TITLE, 23: "[page-type] plate", 24: HODGE_DETAILS})
    monkeypatch.setattr(extract, "images", lambda *a: [])
    doc = dossiers.build_one("eyck-the-arnolfini-portrait", {"works": ["payne_gae/002", "hodge_aid/003"]}, out_dir=lib / "d")
    assert [c["field"] for c in doc["conflicts"]] == ["text: the saint carved on the chair"]
    src = next(s for s in doc["sources"] if s["book_id"] == "hodge_aid")
    assert src["text_fixes"]["failed"] == [] and src["text_fixes"]["roles"]["other_work"] == 2
    assert (lib / "d" / "sources" / "hodge_aid_003.txt").read_text(encoding="utf-8").count("## Side box on another work") == 2
