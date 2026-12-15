"""Replay selected Wikipedia and Wikidata facts without network access."""
import pytest

from bti.media.sources.wikipedia import WikipediaSource
from bti.picks import main_auto


# Names, creators and inception years recorded from the corresponding Wikidata items.
WORKS = {
    "Q2408910": {
        "names": ["A Goldsmith in His Shop", "A Goldsmith in His Shop, Possibly Saint Eligius",
                  "Sant'Eligio nella bottega di un orefice"],
        "creators": ["Petrus Christus"],
        "year_ranges": [(1449, 1449)],
        "image": "A Goldsmith in his Shop MET DT711.jpg",
    },
    "Q318947": {"names": ["Supper at Emmaus", "The Supper at Emmaus"], "creators": ["Caravaggio"],
                "year_ranges": [(1601, 1601)]},
    "Q2097931": {"names": ["Supper at Emmaus", "Cena in Emmaus"], "creators": ["Caravaggio"],
                 "year_ranges": [(1606, 1606)]},
    "Q2247406": {"names": ["Judith Slaying Holofernes", "Judith Beheading Holofernes"],
                 "creators": ["Artemisia Gentileschi"], "year_ranges": [(1613, 1613)]},
    "Q1150997": {"names": ["Saturn Devouring His Son"], "creators": ["Francisco Goya"],
                 "year_ranges": [(1819, 1819)]},
    "Q1131019": {"names": ["The Story of Nastagio Degli Onesti, part one", "L'Histoire de Nastagio degli Onesti"],
                 "creators": ["Sandro Botticelli"], "year_ranges": [(1483, 1483)]},
    "Q1212269": {"names": ["The Execution of Emperor Maximilian", "The Execution of Maximilian"],
                 "creators": ["Édouard Manet"], "year_ranges": [(1867, 1869)], "painting_series": True},
}


@pytest.mark.parametrize("title, artist, year, candidates, expected, evidence", [
    ("A Goldsmith in His Shop", "Petrus Christus", "1449", ["Q2408910"], "Q2408910", "equal name"),
    ("St. Eligius", "Petrus Christus", "1449", ["Q360798", "Q312616", "Q2408910"],
     "Q2408910", "same artist and title words"),
    ("Judith Beheading Holofernes", "Caravaggio", "", ["Q2247406"], None, "another artist"),
    ("The Supper at Emmaus", "Caravaggio", "", ["Q2097931", "Q318947"], None, "match equally well"),
    ("The Supper at Emmaus", "Caravaggio", "1601", ["Q2097931", "Q318947"], "Q318947", "equal name"),
    ("Supper Emmaus", "Caravaggio", "1601", ["Q2097931"], None, "the years contradict"),
    ("St. Eligius", "Petrus Christus", "1455–1460", ["Q2408910"], None, "the years contradict"),
    ("Saturn Devouring His Son", "Francisco de Goya", "1819–1823", ["Q1150997"], "Q1150997", "equal name"),
    ("The Story of Nastagio degli Onesti", "Sandro Botticelli", "1482–1483", ["Q1131019"], None, "the item names a part"),
    ("L'Histoire de Nastagio degli Onesti", "Sandro Botticelli", "1482–1483", ["Q1131019"], None, "the item names a part"),
    ("The Execution of Maximilian", "Édouard Manet", "1868", ["Q1212269"], None, "a series does not identify"),
])
def test_links_only_the_identified_item(title, artist, year, candidates, expected, evidence):
    class Commons:
        def fetch_meta(self, file, *, thumb_width):
            return {"source_id": f"File:{file}"}

    class Wikipedia:
        def work_facts(self, item):
            return WORKS.get(item)

    identity = {"title": title, "artist": artist, "year": year}
    leads = [{"wikidata_id": item, "source_id": ""} for item in candidates]
    trail = {"searches": []}
    refs, facts, item = main_auto._work_references(
        Commons(), Wikipedia(), leads, identity, {}, trail, lambda: False, lambda _: ((600, 600), [None] * 12),
    )

    assert item == expected
    assert [record["item"] for record in facts] == ([expected] if expected else [])
    assert any(evidence in entry for entry in trail["searches"])
    if expected == "Q2408910":
        assert refs.entries[0][1]["source_id"] == "File:A Goldsmith in his Shop MET DT711.jpg"
    else:
        assert not refs.entries
        assert "No reference image" in trail["reference_missing"]


def test_wikidata_reads_inception_from_recorded_eligius_claim(monkeypatch):
    wiki = WikipediaSource()

    def answer(url, params):
        if params["ids"] == "Q312616":
            return {"entities": {"Q312616": {"labels": {"en": {"value": "Petrus Christus"}}}}}
        assert params["ids"] == "Q2408910"
        return {"entities": {"Q2408910": {
            "labels": {"en": {"value": "A Goldsmith in His Shop"}},
            "claims": {
                "P170": [{"mainsnak": {"datavalue": {"value": {"id": "Q312616"}}}}],
                "P571": [{"rank": "normal", "mainsnak": {"datavalue": {"value": {
                    "time": "+1449-00-00T00:00:00Z", "precision": 9,
                }}}}],
            },
        }}}

    monkeypatch.setattr(wiki, "_get", answer)
    assert wiki.work_facts("Q2408910")["year_ranges"] == [(1449, 1449)]
