import pytest
from PIL import Image

from bti.thumbnail.caption import CaptionError, validate_caption
from bti.thumbnail.crop import Box, Region, detail_crop, whole_crop
from bti.thumbnail.render import INK, PAPER, choose_ink, mark, place_caption, render_project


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


def test_mark_moves_clear_of_person():
    canvas = Image.new("RGB", (1920, 1080))
    result = mark(canvas, [Box(.02, .02, .28, .24)])
    assert result.corner == "top_right"


def test_caption_uses_first_free_slot_and_omits_when_all_are_blocked():
    canvas = Image.new("RGB", (1920, 1080))
    assert place_caption(canvas, "Hidden?", [Box(.53, .05, .96, .32)]).corner == "middle_left"
    assert place_caption(canvas, "Hidden?", [Box(0, 0, 1, 1)]) is None


def test_three_word_caption_uses_the_wide_upper_band_on_one_line():
    canvas = Image.new("RGB", (1920, 1080))
    result = place_caption(canvas, "Widowed in 1433", [])
    assert result is not None
    assert result.corner == "upper_band"
    assert result.mask.width > .60 * canvas.width
    assert result.mask.height < .15 * canvas.height


def test_caption_uses_one_line_in_a_wide_band_before_wrapping_in_a_narrow_slot():
    canvas = Image.new("RGB", (1920, 1080))
    result = place_caption(canvas, "summer narrow", [])
    assert result is not None
    assert result.corner == "upper_band"
    assert result.mask.width > .40 * canvas.width


def test_caption_shrinks_below_ten_percent_to_fit_a_narrow_slot():
    canvas = Image.new("RGB", (1920, 1080))
    result = place_caption(canvas, "Until Death", [])
    assert result is not None
    assert result.corner == "upper_right"
    assert .37 < result.mask.width / canvas.width <= .40


def test_wide_bands_clear_the_grown_detail_and_the_duration_stamp():
    canvas = Image.new("RGB", (1920, 1080))
    result = place_caption(canvas, "Widowed in 1433", [], detail_box=Box(.40, .32, .50, .38))
    assert result is not None
    assert result.corner == "lower_left_band"
    assert Box(.06, .65, .70, .88).grow(.001).contains(result.box(canvas.size))

    blocked = Box(.40, .32, .50, .63)
    assert place_caption(canvas, "Widowed in 1433", [], detail_box=blocked) is None


@pytest.mark.parametrize("slot", ["upper_right", "middle_left"])
def test_caption_wraps_at_a_word_and_aligns_both_lines_in_the_slot(slot):
    canvas = Image.new("RGB", (1920, 1080))
    result = place_caption(canvas, "summer narrow", [], preferred=slot)
    assert result is not None
    width, height = result.mask.size
    midpoint = height // 2
    upper = result.mask.crop((0, 0, width, midpoint)).getbbox()
    lower = result.mask.crop((0, midpoint, width, height)).getbbox()
    assert upper[2] - upper[0] > lower[2] - lower[0]
    assert midpoint + lower[1] - upper[1] == pytest.approx(173, abs=13)
    if slot == "upper_right":
        assert upper[2] == lower[2] == width
        assert result.box(canvas.size).x1 == pytest.approx(.94, abs=.001)
    else:
        assert upper[0] == lower[0] == 0
        assert result.box(canvas.size).x0 == pytest.approx(.06, abs=.001)


def test_caption_does_not_shrink_past_the_floor_or_wrap_an_unbalanced_first_line():
    canvas = Image.new("RGB", (1920, 1080))
    assert place_caption(canvas, "MMMMMM iiiiii", [], preferred="upper_right") is None
    assert place_caption(canvas, "MMMMMMM", [], preferred="upper_right") is None


def test_wrapped_caption_requires_one_ink_with_contrast_on_both_lines():
    canvas = Image.new("RGB", (1920, 1080))
    canvas.paste((255, 255, 255), (0, 200, canvas.width, canvas.height))
    assert place_caption(canvas, "summer narrow", [], preferred="upper_right") is None


@pytest.mark.parametrize("text", ["", "Four separate small words", "uncharacteristically long", "MIRRORS", "Hidden\nClue"])
def test_invalid_caption(text):
    with pytest.raises(CaptionError):
        validate_caption(text, "Look at the Mirror", "")


def test_three_word_echo_is_allowed_but_hyphenating_cannot_hide_extra_words():
    assert validate_caption("Hidden in plain", "", "Hidden in plain sight") == "Hidden in plain"
    with pytest.raises(CaptionError):
        validate_caption("Hidden-in-plain-sight", "", "Hidden in plain sight")


def test_missing_inputs_report_each_image(tmp_path):
    result = render_project(tmp_path, caption_reason="caption_template_missing")
    assert {name: item["reason"] for name, item in result["variants"].items()} == {
        "whole": "main_painting_missing", "detail": "main_painting_missing", "caption": "main_painting_missing"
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
