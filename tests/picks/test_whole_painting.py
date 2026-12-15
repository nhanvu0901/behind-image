
import numpy as np
import pytest
from PIL import Image, ImageEnhance, ImageOps

from bti.media import api
from bti.picks import main_auto, service, websettings, whole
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
    (.94, 1, "large"),
])
def test_coverage_precedes_size_only_for_a_meaningful_gain_at_equal_match(large_coverage, small_match, chosen):
    large, small = {"source_id": "large"}, {"source_id": "small"}
    ranked = [((2, 4000), large, (4000, 4000)), ((small_match, 2000), small, (2000, 2000))]
    coverage = {"large": large_coverage, "small": 1.0}
    result, _ = main_auto._choose_ranked(ranked, lambda card: (card, coverage[card["source_id"]]), None, [], lambda: 1.2)
    assert result["source_id"] == chosen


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
