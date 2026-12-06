import pytest
from PIL import Image

from bti.thumbnail.caption import CaptionError, headline_fields, validate_caption
from bti.thumbnail.crop import Box, Region, detail_crop, whole_crop
from bti.thumbnail.lettering import INK, PAPER, accent_choice, choose_ink, contrast, mark
from bti.thumbnail.render import render_project


@pytest.mark.parametrize(("size", "expected"), [((1200, 2600), "contain"), ((5000, 1400), "contain"),
                                                  ((2400, 1500), "cover")])
def test_whole_fits_expected_aspect(size, expected):
    crop = whole_crop(size, [])
    assert crop.mode == expected
    if expected == "contain":
        assert crop.box == Box(0, 0, *size)


def test_cover_does_not_cut_people_at_opposite_edges():
    people = [Region("left", Box(0, 200, 100, 800), person=True),
              Region("right", Box(2300, 200, 2400, 800), person=True)]
    assert whole_crop((2400, 1100), people).mode == "contain"


def test_detail_keeps_focal_box_clear_of_stamp_and_mark():
    region = Region("answer", Box(2200, 1800, 2480, 2250))
    crop = detail_crop((3200, 2600), region, [], (.16, .05))
    focal = crop.project(region.box)
    assert Box(.04, .04, .96, .96).contains(focal)
    assert not focal.overlaps(Box(.71, .73, 1, 1))
    assert .35 <= focal.height <= .65


def test_tiny_region_respects_upscale_limit_and_reports_wider_crop():
    region = Region("pin", Box(1500, 1450, 1550, 1500))
    crop = detail_crop((3200, 3000), region, [], (.16, .05))
    assert crop.box.width >= 1200
    assert "detail_widened" in crop.notes


def test_face_is_preferred_when_a_nude_dominates_the_whole_cover():
    regions = [Region("nude", Box(0, 0, 2400, 1400), person=True, nude=True),
               Region("face", Box(1080, 180, 1300, 410), person=True, face=True)]
    crop = whole_crop((2400, 1400), regions)
    assert crop.mode == "contain"
    assert "whole_nude_contained" in crop.notes


@pytest.mark.parametrize(("background", "expected"), [(0, PAPER), (255, INK), (117, None)])
def test_contrast_choice(background, expected):
    canvas = Image.new("RGB", (20, 20), (background,) * 3)
    assert choose_ink(canvas, Image.new("L", canvas.size, 255), (0, 0)) == expected


def test_accent_prefers_subject_color_and_requires_contrast_on_key_glyphs():
    import numpy as np

    palette = [((175, 151, 111), .01, True), ((217, 182, 133), .2, False)]
    dark = np.full(100, .02)
    accent, check = accent_choice(palette, (), dark, PAPER)
    assert accent != PAPER
    assert check["palettes"]["crop"]["on_subject"]
    assert np.all(contrast(accent, dark) >= 4.5)
    accent, check = accent_choice((), palette, dark, PAPER)
    assert accent != PAPER and check["source"] == "whole"
    assert check["palettes"]["crop"]["reason"] == "chroma_or_gamut"
    refused, check = accent_choice(palette, palette, np.full(100, .24), PAPER)
    assert refused == PAPER and check["reason"] == "contrast"
    assert check["palettes"]["whole"]["delta_e76"] >= 20
    assert check["palettes"]["whole"]["contrast_coverage"] < .90


def test_accent_expands_lightness_only_after_both_palettes_fail():
    import numpy as np

    red, ochre = (141, 76, 70), (125, 89, 40)
    dark = np.full(100, .02)
    crop, whole = [(red, .1, True)], [(ochre, .2, False)]
    accent, check = accent_choice(crop, whole, dark, PAPER)
    assert accent != PAPER
    assert check["source"] == "whole"
    assert check["palettes"]["crop"]["reason"] == check["palettes"]["whole"]["reason"] == "contrast"
    assert check["extended_palettes"]["whole"]["swatch"] == ochre
    picked = check["extended_palettes"]["whole"]
    assert 12 < abs(picked["lightness_shift"]) <= 20
    assert 18 <= picked["chroma"] <= 48 and picked["delta_e76"] >= 20
    assert np.all(contrast(accent, dark) >= 4.5)


def test_mark_moves_clear_of_person():
    canvas = Image.new("RGB", (1920, 1080))
    result = mark(canvas, [Box(.02, .02, .28, .24)])
    assert result.corner == "top_right"


def test_accent_can_use_a_less_enlarged_key_line_to_fit():
    from bti.thumbnail.layouts import Style, typeset

    caption = {"text": "Who is the man in the mirror?", "key": "mirror", "break": 3}
    lines, offsets = typeset("accent", caption, Style((.10, .122), 3), (1920, 1080))
    assert offsets and 1.2 <= lines[1].cap / lines[0].cap < 1.4


@pytest.mark.parametrize("text", ["Only two", "One two three four five six seven",
                                 "Uncharacteristically long words and more", "Hidden\nClue"])
def test_invalid_caption(text):
    with pytest.raises(CaptionError):
        validate_caption(text, "")


def test_title_overlap_ignores_stop_words_but_singularizes_content_words():
    assert validate_caption("Was she painted twice?", "Was she there?") == "Was she painted twice?"
    with pytest.raises(CaptionError, match="video title"):
        validate_caption("Was a wife painted?", "Wives and Mirrors")


def test_valid_caption_defaults_to_a_content_word_and_phrase_break():
    assert headline_fields("He was widowed in 1433", "") == {
        "text": "He was widowed in 1433", "key": "widowed", "break": 3,
    }


@pytest.mark.parametrize("key, line_break", [("was", 3), ("missing", 3), ("1433", 0), ("1433", 5), ("1433", True)])
def test_explicit_headline_fields_are_validated(key, line_break):
    with pytest.raises(CaptionError, match="key|break"):
        headline_fields("He was widowed in 1433", "", key=key, line_break=line_break)


def test_missing_inputs_report_each_image(tmp_path):
    result = render_project(tmp_path, caption_reason="caption_template_missing")
    assert {name: item["reason"] for name, item in result["variants"].items()} == {
        name: "main_painting_missing" for name in ("whole", "detail", "split", "headline", "accent")
    }
    assert result["caption_reason"] == "caption_template_missing"


def test_detail_shifts_to_keep_an_adjacent_person_whole_or_outside():
    focus = Region("answer", Box(1600, 950, 1900, 1370))
    head = Region("head", Box(2200, 800, 2700, 1400), person=True, face=True)
    crop = detail_crop((3600, 2600), focus, [head], (.16, .05))
    assert crop is not None
    assert not crop.box.overlaps(head.box) or Box(.04, .04, .96, .96).contains(crop.project(head.box))


def test_detail_can_cut_the_body_while_preserving_the_inferred_head():
    focus = Region("brooch", Box(1470, 1100, 1670, 1280))
    person = Region("sitter", Box(1300, 450, 2000, 1660), person=True)
    crop = detail_crop((3600, 2600), focus, [person], (.16, .05))
    assert crop is not None
    head = Box(1300, 450, 2000, 716.2)
    assert not crop.box.overlaps(head) or Box(.04, .04, .96, .96).contains(crop.project(head))
    assert not crop.box.contains(person.box)
    assert crop.box.overlaps(person.box)


def test_detail_refuses_to_pin_the_focal_center_to_the_top_edge():
    focus = Region("answer", Box(1500, 100, 1850, 200))
    assert detail_crop((3600, 2600), focus, [], (.16, .05)) is None


def test_detail_positions_a_faces_estimated_eye_line_near_038():
    face = Region("face", Box(1600, 950, 1900, 1370), person=True, face=True)
    crop = detail_crop((3600, 2600), face, [face], (.16, .05))
    projected = crop.project(face.box)
    assert .35 <= projected.center[1] <= .65
    assert projected.y0 + .35 * projected.height == pytest.approx(.38, abs=.01)


def test_detail_tries_the_next_candidate_before_using_the_whole():
    from bti.thumbnail.render import _pick_detail

    art = Image.new("RGB", (3600, 2600))
    too_high = Region("signature", Box(1500, 100, 1850, 200))
    centered = Region("brooch", Box(1600, 950, 1900, 1370))
    crop, _, _, reason = _pick_detail(art, [], [too_high, centered])
    assert reason is None
    assert crop.region == centered


def test_detail_rejects_a_crop_that_needs_more_than_45_percent_of_the_painting():
    face = Region("face", Box(1300, 500, 1700, 1500), person=True, face=True)
    assert detail_crop((3000, 2000), face, [face], (.16, .05)) is None


def test_detail_can_include_body_without_cutting_its_inferred_head():
    focus = Region("answer", Box(1600, 950, 1900, 1370))
    person = Region("sitter", Box(2100, 800, 2700, 2400), person=True)
    crop = detail_crop((3600, 2600), focus, [person], (.16, .05))
    head = Box(2100, 800, 2700, 1152)
    assert not crop.box.overlaps(head) or Box(.04, .04, .96, .96).contains(crop.project(head))


def test_answer_and_ending_card_regions_precede_the_largest_face():
    from bti.thumbnail.inputs import detail_regions

    answer = Region("brooch", Box(400, 400, 670, 800))
    ending = Region("signature", Box(1300, 500, 1500, 700))
    body = Region("sitter", Box(1500, 200, 2300, 2200), person=True)
    face = Region("face", Box(1650, 220, 1950, 650), person=True, face=True)
    moments = {"moments": [{"line": "b1", "show": {"region": "brooch"}}]}
    timing = {"beats": [{"id": "b1", "chapter": "answer"}]}
    result = detail_regions([body, face, answer, ending], moments, timing, "answer", {}, "signature", (3000, 2300))
    assert [region.name for region in result] == ["brooch", "signature", "face"]
