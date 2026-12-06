from types import SimpleNamespace

from PIL import Image

from bti.editor.thumbnail_api import payload
from bti.output.fsutil import write_json
from bti.output.parts import write_export
from bti.thumbnail.caption import save_caption
from bti.thumbnail.render import render_project


def test_project_manifest_images_publish_and_remove_previous_caption(tmp_path):
    project, output = tmp_path / "painting", tmp_path / "output"
    (project / "export").mkdir(parents=True)
    image = Image.new("RGB", (3000, 2000), (18, 14, 12))
    image.save(project / "painting.jpg")
    write_json(project / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.jpg", "width": 3000, "height": 2000,
                                           "regions": {"FACE": {"x": 1500, "y": 1000, "rx": 180, "ry": 340}}}},
    })
    save_caption(project, "He was widowed", by="cli:test")
    result = render_project(project)
    assert {key for key, value in result["variants"].items() if value.get("file")} == {"whole", "detail", "split", "headline", "accent"}
    for name in ("whole.jpg", "detail.jpg", "split.jpg", "headline.jpg", "accent.jpg"):
        source = project / "export" / "thumbnails" / name
        with Image.open(source) as thumb:
            assert thumb.size == (1920, 1080)
            assert thumb.info["icc_profile"]
        assert source.stat().st_size < 2_000_000
        assert name in payload(project)["images"]
    (project / "export" / "painting.mp4").write_bytes(b"test video")
    facts = SimpleNamespace(pid="painting", pdir=project, export_manifest={"files": {"video": "painting.mp4"}})
    output_names = write_export(facts, output)["files"]
    assert {"thumbnails/" + key + ".jpg" for key in result["variants"]} <= set(output_names)
    for key in ("split", "headline", "accent"):
        row = result["variants"][key]
        assert sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in row["text_boxes"]) <= .24
        assert all(x1 <= .71 or y1 <= .73 for _, _, x1, y1 in row["text_boxes"])
    headline = result["variants"]["headline"]
    assert headline["mark_corner"] == "bottom_left"
    mark_x, mark_top, _, mark_bottom = headline["mark_box"]
    assert abs(mark_x - .04) <= .001
    assert abs(mark_bottom - .96) <= .001
    assert mark_top - max(box[3] for box in headline["text_boxes"]) >= 1.5 * (mark_bottom - mark_top)
    accent = result["variants"]["accent"]
    assert accent["accent_check"]["reason"] == "chroma_or_gamut"
    assert set(accent["accent_check"]["palettes"]) == {"crop", "whole"}

    for folder in (project / "export" / "thumbnails", output / "thumbnails"):
        (folder / "caption.jpg").write_bytes(b"legacy")
    result = render_project(project, caption_reason="caption_template_missing")
    output_names = write_export(facts, output)["files"]
    for key in ("split", "headline", "accent"):
        assert result["variants"][key]["reason"] == "caption_template_missing"
        assert f"{key}.jpg" not in payload(project)["images"]
        assert f"thumbnails/{key}.jpg" not in output_names
    for folder in (project / "export" / "thumbnails", output / "thumbnails"):
        assert not (folder / "caption.jpg").exists()


def test_detail_is_omitted_when_no_candidate_fits_the_area_limit(tmp_path):
    Image.new("RGB", (3000, 2000), (18, 14, 12)).save(tmp_path / "painting.jpg")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.jpg", "width": 3000, "height": 2000,
                                           "regions": {
                                               "FACE": {"x": 1500, "y": 1000, "rx": 200, "ry": 500},
                                           }}},
    })
    save_caption(tmp_path, "He was widowed", by="cli:test")
    result = render_project(tmp_path)
    detail, split = (result["variants"][key] for key in ("detail", "split"))
    assert detail["reason"] == "detail_crop_impossible"
    assert "file" not in detail
    assert not (tmp_path / "export" / "thumbnails" / "detail.jpg").exists()
    assert split["crop"] == [0, 0, 1, 1]
    headline = result["variants"]["headline"]
    assert headline["file"] == "headline.jpg"
    assert headline["crop"] == result["variants"]["whole"]["crop"]
    assert "caption_whole_fallback" in headline["notes"]
    accent = result["variants"]["accent"]
    assert accent["file"] == "accent.jpg"
    assert accent["region"] == "FACE"
    x0, y0, x1, y1 = accent["crop"]
    assert (x1 - x0) * (y1 - y0) <= .45 + 1e-8


def test_text_layouts_use_the_whole_painting_when_no_detail_is_annotated(tmp_path):
    Image.new("RGB", (1800, 2400), (18, 14, 12)).save(tmp_path / "painting.jpg")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.jpg"}},
    })
    save_caption(tmp_path, "He was widowed", by="cli:test")
    variants = render_project(tmp_path)["variants"]
    assert variants["detail"]["reason"] == "detail_region_missing"
    for kind in ("headline", "accent"):
        row = variants[kind]
        assert row["file"] == f"{kind}.jpg"
        assert row["mode"] == "contain"
        assert row["crop"] == [0, 0, 1, 1]
        assert "caption_whole_fallback" in row["notes"]


def test_long_headline_uses_two_lines_above_intact_heads(tmp_path):
    size = (3840, 5253)
    Image.new("RGB", size, (38, 30, 23)).save(tmp_path / "painting.jpg")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.jpg", "width": size[0], "height": size[1], "regions": {
            "VOW": {"x": 1974, "y": 1677, "rx": 385, "ry": 660, "thing": "joined hands below the signature"},
            "MAN_HEAD": {"x": 1094, "y": 998, "rx": 518, "ry": 473},
            "WOMAN_HEAD": {"x": 2995, "y": 1287, "rx": 461, "ry": 447},
        }}},
    })
    write_json(tmp_path / "script" / "outline.json", {"chapters": [{"id": "answer", "role": "answer"}]})
    write_json(tmp_path / "timing.json", {"beats": [{"id": "line", "chapter": "answer"}]})
    write_json(tmp_path / "visual.json", {"moments": [{"line": "line", "show": {"region": "VOW"}}]})
    save_caption(tmp_path, "His first marriage ended in 1433", by="cli:test", key="1433", line_break=3)
    result = render_project(tmp_path)
    assert result["variants"]["detail"]["region"] == "VOW"
    headline = result["variants"]["headline"]
    assert headline["mode"] == "cover"
    assert len(headline["text_lines"]) == 2
    assert min(headline["cap_heights"]) >= .09
    _, top, _, bottom = headline["crop"]
    assert top <= 525 / size[1] and bottom >= 1734 / size[1]
    assert max(box[3] for box in headline["text_boxes"]) < (525 / size[1] - top) / (bottom - top)
    accent = result["variants"]["accent"]
    assert 1.2 <= accent["key_scale"] <= 1.8
    x0, y0, x1, y1 = accent["crop"]
    assert (x1 - x0) * (y1 - y0) <= .45 or "caption_whole_fallback" in accent["notes"]


def test_all_crops_use_the_saved_painted_surface_and_shift_detail_inward(tmp_path):
    image = Image.new("RGB", (3200, 1800), (160, 100, 80))
    image.paste((38, 49, 55), (40, 30, 3000, 1750))
    image.save(tmp_path / "painting.png")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {
            "file": "painting.png", "width": 1600, "height": 900,
            "content_box": {"x0": 20, "y0": 15, "x1": 1500, "y1": 875, "how": "set"},
            "regions": {"FACE": {"x": 1375, "y": 400, "rx": 75, "ry": 125}},
        }},
    })
    save_caption(tmp_path, "He was widowed", by="cli:test")
    result = render_project(tmp_path)
    for kind in ("whole", "detail", "split", "headline", "accent"):
        row = result["variants"][kind]
        assert row["mode"] == ("split" if kind == "split" else "cover")
        x0, y0, x1, y1 = row["crop"]
        assert x0 >= 40 / 3200 - 1e-8 and x1 <= 3000 / 3200 + 1e-8
        assert y0 >= 30 / 1800 - 1e-8 and y1 <= 1750 / 1800 + 1e-8
    x0, _, x1, _ = result["variants"]["detail"]["crop"]
    assert abs((x1 - x0) * 3200 - 1000 * 16 / 9) < .001


def test_legacy_image_detects_a_uniform_near_black_band_on_one_side(tmp_path):
    image = Image.new("RGB", (3000, 1600), (38, 49, 55))
    image.paste((8, 10, 11), (2760, 0, 3000, 1600))
    image.save(tmp_path / "painting.png")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.png"}},
    })
    result = render_project(tmp_path)
    assert result["variants"]["whole"]["crop"][2] <= 2760 / 3000 + 1e-8


def test_dark_textured_edge_is_kept_as_part_of_the_painting(tmp_path):
    image = Image.new("RGB", (1920, 1080), (38, 49, 55))
    for y in range(1080):
        value = 16 * (y % 2)
        image.paste((value, value, value), (1720, y, 1920, y + 1))
    image.save(tmp_path / "painting.png")
    write_json(tmp_path / "picks.json", {
        "main_asset": "A", "assets": {"A": {"file": "painting.png"}},
    })
    result = render_project(tmp_path)
    assert result["variants"]["whole"]["crop"] == [0, 0, 1, 1]
