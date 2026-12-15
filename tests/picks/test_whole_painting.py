
import numpy as np
import pytest
from PIL import Image, ImageEnhance, ImageOps

from bti.media import api
from bti.picks import context, main_auto, service, websettings, whole
from bti.picks.errors import PicksError
from bti.picks.references import References


@pytest.fixture
def pictures(tmp_path):
    rng = np.random.default_rng(22)
    # Interpolated patches give the picture sharp, distinctive texture at several scales.
    painting = Image.fromarray(rng.integers(0, 255, (140, 120), dtype=np.uint8)).resize((600, 700), Image.Resampling.BICUBIC)
    images = {
        "whole": painting,
        "trim_1_5": painting.crop((9, 11, 591, 689)),
        "trim_6": painting.crop((36, 42, 564, 658)),
        "frame": ImageOps.expand(ImageEnhance.Brightness(painting).enhance(.68), border=15, fill=0),
        "crop": painting.crop((125, 150, 470, 525)).resize((600, 650)),
        "other": Image.fromarray(rng.integers(0, 255, (140, 120), dtype=np.uint8)).resize((600, 700), Image.Resampling.BICUBIC),
    }
    paths = {name: tmp_path / f"{name}.jpg" for name in images}
    for name, image in images.items():
        image.save(paths[name], quality=90)
    return paths


def test_bidirectional_painted_area(pictures):
    reference = pictures["whole"]
    assert whole.compare_whole(reference, reference).status == "whole"
    assert whole.compare_whole(pictures["frame"], reference).status == "whole"
    assert whole.compare_whole(reference, pictures["frame"]).status == "whole"
    crop = whole.compare_whole(pictures["crop"], reference)
    assert crop.status == "partial" and crop.reference_coverage == pytest.approx(.31, abs=.02)
    assert whole.compare_whole(reference, pictures["crop"]).status == "coverage"
    assert whole.compare_whole(pictures["other"], reference).status == "different"


def test_small_edge_trim_passes_but_six_percent_each_side_is_partial(pictures):
    reference = pictures["whole"]
    small_trim = pictures["trim_1_5"]
    for candidate, ref in ((small_trim, reference), (reference, small_trim)):
        comparison = whole.compare_whole(candidate, ref)
        assert comparison.status == "whole"
        assert min(comparison.reference_coverage, comparison.candidate_coverage) == pytest.approx(.94, abs=.01)
    comparison = whole.compare_whole(pictures["trim_6"], reference)
    assert comparison.status == "partial"
    assert comparison.reference_coverage == pytest.approx(.7744, abs=.01)
    assert whole.compare_whole(reference, pictures["trim_6"]).status == "coverage"


@pytest.mark.parametrize(("large_coverage", "small_match", "chosen"), [
    (.94, 2, "small"),
    (.98, 2, "large"),
    (.99, 2, "large"),
    (.94, 1, "small"),
    (.98, 1, "large"),
])
def test_verified_images_use_size_and_coverage_across_title_matches(large_coverage, small_match, chosen):
    large, small = {"source_id": "large"}, {"source_id": "small"}
    ranked = [((1, 4000), large, (4000, 4000)), ((small_match, 2000), small, (2000, 2000))]
    coverage = {"large": large_coverage, "small": 1.0}
    result, _ = main_auto._choose_ranked(ranked, lambda card: (card, coverage[card["source_id"]]), None, [], lambda: 1.2,
                                         verified=True)
    assert result["source_id"] == chosen


def test_without_a_reference_the_exact_title_still_beats_a_larger_image():
    large, small = {"source_id": "large"}, {"source_id": "small"}
    ranked = [((1, 4000), large, (4000, 4000)), ((2, 2000), small, (2000, 2000))]
    result, _ = main_auto._choose_ranked(ranked, lambda card: (card, None), None, [], lambda: 1.2)
    assert result is small


def test_museum_reference_keeps_its_full_size_in_the_ranking():
    identity = {"title": "The Test Painting", "artist": "A. Painter", "year": "1434"}
    commons = {"source": "commons", "source_id": "File:The Test Painting.jpg", "kind": "image",
               "title": identity["title"], "author": identity["artist"], "width": 3840, "height": 5100}
    museum = {**commons, "source": "met", "source_id": "123", "width": 6000, "height": 6500}
    result = main_auto._best([commons], identity, None, check=lambda card: (card, 1.0),
                             verified=True, references=[museum])
    assert result is museum


def test_primavera_frame_does_not_add_usable_coverage(monkeypatch):
    bare = {"source_id": "File:Botticelli-primavera.jpg"}
    framed = {"source_id": "File:Sandro Botticelli - La Primavera - Google Art Project.jpg"}
    refs = References(lambda card: (None, [None] * 12, card["source_id"]))
    refs.add("wikidata", framed)
    refs.add("wikipedia", bare)

    def compare(candidate, reference):
        # Recorded overlap of the two Commons files. Each also matches itself.
        if candidate[2] == reference[2]:
            return whole.Comparison("whole", 1, 1)
        if candidate[2] == framed["source_id"]:
            return whole.Comparison("whole", 1, .9282)
        return whole.Comparison("whole", .9282, 1)

    def check(card):
        return card, refs.assess(refs.picture(card), rank_coverage=True)[3]

    monkeypatch.setattr(whole, "compare_features", compare)
    ranked = [((1, 3840), framed, (3840, 2551)), ((2, 3840), bare, (3840, 2523))]
    result, _ = main_auto._choose_ranked(ranked, check, None, [], lambda: 1.2, verified=True)
    assert result is bare


@pytest.mark.parametrize("in_search", [False, True])
def test_eligius_prefers_the_larger_whole_reproduction(proj, monkeypatch, in_search):
    # File identities and dimensions from Commons; creator, names and year from Q2408910.
    artist = "Petrus Christus"
    book_title = "St. Eligius"
    item_title = "A Goldsmith in His Shop"
    small = {"source": "commons", "kind": "image", "title": book_title, "author": artist,
             "source_id": "File:Petrus christus, sant'eligio nella bottega di un orafo 01FXD.jpg",
             "width": 1304, "height": 1500}
    full = {**small, "title": item_title, "source_id": "File:A Goldsmith in his Shop MET DT711.jpg",
            "width": 3219, "height": 3699}
    crop = {**small, "source_id": "File:Petrus christus, sant'eligio nella bottega di un orafo 02.jpg",
            "width": 1686, "height": 1813}
    copy = {**full, "source_id": "File:A Goldsmith in His Shop - copy.jpg", "height": 4100}
    other = {**full, "source_id": "File:A Goldsmith in His Shop - other.jpg", "author": "Another Painter", "height": 4200}
    # With P18, the full picture need not surface in either search. Without P18 the
    # alternate name still qualifies the Commons result on the first search.
    lead = {**small, "page_title": item_title, "wikidata_id": "Q2408910"}
    cards = [small, crop, copy, other, *([full] if in_search else [])]

    class Commons:
        def search(self, query, limit):
            assert query == "St. Eligius Petrus Christus 1449"
            return cards

        def fetch_meta(self, file, *, thumb_width):
            assert file == "A Goldsmith in his Shop MET DT711.jpg"
            return full

    class Wikipedia:
        def search_leads(self, query):
            return [lead]

        def work_facts(self, item):
            assert item == "Q2408910"
            return {"names": [item_title, "A Goldsmith in His Shop, Possibly Saint Eligius"],
                    "creators": [artist], "year_ranges": [(1449, 1449)],
                    "image": None if in_search else full["source_id"].removeprefix("File:")}

    def compare(candidate, reference):
        candidate_id, reference_id = candidate[2], reference[2]
        if candidate_id == crop["source_id"]:
            return whole.Comparison("partial", .2566, 1.0)
        if candidate_id == small["source_id"] and reference_id == full["source_id"]:
            return whole.Comparison("whole", .9523, 1.0)
        return whole.Comparison("whole", 1.0, 1.0)

    def load(card):
        assert card["source_id"] not in {copy["source_id"], other["source_id"]}
        return None, [None] * 12, card["source_id"]

    monkeypatch.setattr(context, "identity", lambda pdir: {"title": book_title, "artist": artist, "year": "1449"})
    monkeypatch.setattr(context, "dossier", lambda pdir: {})
    monkeypatch.setattr(whole, "compare_features", compare)
    monkeypatch.setitem(api._SOURCES, "commons", Commons())
    monkeypatch.setitem(api._SOURCES, "wikipedia", Wikipedia())
    monkeypatch.setattr(service, "import_asset", lambda pdir, source, source_id, **kw: (source_id, kw["whole_check"](None)))
    assert main_auto.select(proj, "cli:test", lambda: False, load_preview=load) == (full["source_id"], "whole")


def test_two_independent_references_outweigh_the_other_one(pictures):
    refs = References(lambda card: whole.features(pictures[card["source_id"]]))
    refs.add("wikidata", {"source_id": "crop", "width": 2600, "height": 2900})
    refs.add("wikipedia", {"source_id": "whole", "width": 1600, "height": 1850})
    refs.add("museum", {"source_id": "frame", "width": 3000, "height": 3500})
    assert refs.assess(whole.features(pictures["frame"]))[0] == "whole"
    status, reason, fallback, _ = refs.assess(whole.features(pictures["crop"]))
    assert status == whole.PARTIAL and "covers 31% of reference" in reason
    assert fallback["source_id"] == "frame"


def test_main_auto_replaces_crop_and_main_set_warns(proj, monkeypatch, pictures):
    title, artist = "The Test Painting", "A. Painter"
    reference = {"source_id": "File:Main.jpg", "source": "commons", "kind": "image", "width": 1300, "height": 1500}
    crop = {**reference, "source_id": "File:Alternate.jpg", "title": title, "author": artist, "width": 2600, "height": 2900}
    closer_crop = {**crop, "source_id": "File:Closer.jpg", "width": 2000, "height": 2250}
    paths = {reference["source_id"]: pictures["whole"], crop["source_id"]: pictures["crop"],
             closer_crop["source_id"]: pictures["trim_6"]}
    candidates = [crop]

    class Commons:
        def search(self, query, limit):
            return candidates

        def fetch_meta(self, file, *, thumb_width):
            assert file == "Main.jpg" and thumb_width == 500
            return reference

    class Wikipedia:
        def search_leads(self, query):
            return [{**crop, "page_title": title, "wikidata_id": "Q1"}]

        def work_facts(self, item):
            assert item == "Q1"
            return {"names": [title], "creators": [artist], "image": "Main.jpg"}

        def work_aspect(self, item):
            return 600 / 700

    def fake_import(pdir, source, source_id, as_main, *, actor, note, base_rev, whole_check):
        return {"asset_key": source_id, "warning": whole_check({"file": str(paths[source_id])})}

    load_preview = lambda self, card: whole.features(paths[card["source_id"]])
    monkeypatch.setattr(References, "_preview", load_preview)
    monkeypatch.setattr(service, "import_asset", fake_import)
    monkeypatch.setattr(websettings, "enabled", lambda: False)
    monkeypatch.setitem(api._SOURCES, "commons", Commons())
    monkeypatch.setitem(api._SOURCES, "wikipedia", Wikipedia())
    result = main_auto.select(proj, "cli:test", lambda: False)
    assert result == {"asset_key": reference["source_id"], "warning": "whole"}
    result = main_auto.set_main(proj, crop["source_id"])
    assert result == {"asset_key": crop["source_id"], "warning": whole.PARTIAL}

    reference["width"] = 800
    candidates.append(closer_crop)
    with pytest.raises(PicksError) as refused:
        main_auto.select(proj, "cli:test", lambda: False)
    detail = refused.value.detail
    assert "All matching candidates show only part" in detail
    assert "No reference is large enough to import" in detail
    assert "The closest candidate, File:Closer.jpg, covers 77." in detail
    assert "Nearest candidates: File:Closer.jpg:" in detail
    assert "Use picks.main_set" in detail


def test_wikidata_dimensions_tighten_shape_when_reference_is_unavailable(proj, monkeypatch):
    # The filename is neutral so only the shape check can exclude the crop.
    card = {"source_id": "File:Alternate-02.jpg", "source": "commons", "kind": "image", "width": 1080,
            "height": 1000, "title": "The Test Painting", "author": "A. Painter"}

    class Commons:
        def search(self, query, limit):
            return [card]

    class Wikipedia:
        def search_leads(self, query):
            return [{**card, "page_title": "The Test Painting", "wikidata_id": "Q1"}]

        def work_aspect(self, item):
            return 1.0

    monkeypatch.setattr(websettings, "enabled", lambda: False)
    monkeypatch.setitem(api._SOURCES, "commons", Commons())
    monkeypatch.setitem(api._SOURCES, "wikipedia", Wikipedia())
    with pytest.raises(PicksError, match="its shape"):
        main_auto.select(proj, "cli:test", lambda: False, load_preview=lambda card: None)
