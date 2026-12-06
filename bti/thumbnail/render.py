"""Render painting thumbnails and publish their manifest after the JPEGs."""
from __future__ import annotations

import hashlib
import io
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageCms, ImageEnhance, ImageOps

from bti.output.fsutil import write_bytes, write_json

from .caption import CaptionError, caption_fields, content_words, read_caption, words
from .crop import Box, Crop, FRAME, SIZE, detail_crops, head_regions, mark_boxes, whole_crop
from .inputs import answer_chapter, answer_thing, detail_regions, document, main_painting, regions_of, thumbnail_dir, writable_thumbnail_dir
from .layouts import (
    HEADLINE_TOP, MIN_KEY_SCALE, PREVIEW, TEXT_VARIANTS, apply_position, positions_for, split_crop, styles_for,
    text_crops, typeset,
)
from .lettering import dark_field, mark, mark_mask, swatches
from .surface import painted_surface

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
MAX_BYTES = 2_000_000
VARIANTS = (*TEXT_VARIANTS, "whole", "detail")
CURRENT_FILES = frozenset(f"{key}{suffix}.jpg" for key in VARIANTS for suffix in ("", "_4k"))
FILES = CURRENT_FILES | {"caption.jpg", "caption_4k.jpg"}
MANIFEST = "thumbnails.json"


def _rgb(path):
    with Image.open(path) as source:
        im = ImageOps.exif_transpose(source)
        profile = im.info.get("icc_profile")
        if profile:
            try:
                return ImageCms.profileToProfile(im, io.BytesIO(profile), SRGB, outputMode="RGB")
            except (OSError, ValueError, ImageCms.PyCMSError):
                pass
        return im.convert("RGB")


def _darkest(im):
    preview = im.copy()
    preview.thumbnail((256, 256), Image.Resampling.LANCZOS)
    quantized = preview.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette()
    colors = [tuple(palette[i * 3:i * 3 + 3]) for _, i in quantized.getcolors()]
    luma = lambda rgb: .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2]
    dark = min(colors, key=luma)
    scale = min(1, 40 / max(1, luma(dark)))
    return tuple(int(channel * scale) for channel in dark)


def _canvas(painting, crop, size, fill, *, grade=True):
    w, h = size
    frame = crop.frame
    x0, y0, x1, y1 = (round(v * extent) for v, extent in zip(frame.coords(), (w, h, w, h)))
    picture = painting.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=crop.box.coords())
    if grade:
        picture = ImageEnhance.Contrast(picture).enhance(1.04)
    if frame == FRAME:
        return picture
    canvas = Image.new("RGB", size, fill)
    vertical = frame.height < 1
    extent = picture.height if vertical else picture.width
    feather = max(1, min(round((.03 if crop.mode == "split" else .04) * w), extent // 2))
    line = Image.new("L", (extent, 1))
    if crop.mode == "split":
        # Only the edge adjoining the flat field is feathered. The outside
        # edge of an upright painting reaches the right edge of the frame.
        if vertical:
            mask = Image.new("L", picture.size, 255)
            if frame.width < 1:
                side = [round(255 * min(1, i / feather, (picture.width - 1 - i) / feather))
                        for i in range(picture.width)]
                side_strip = Image.new("L", (picture.width, 1))
                side_strip.putdata(side)
                mask = side_strip.resize(picture.size, Image.Resampling.NEAREST)
            for y in range(feather):
                mask.paste(mask.crop((0, y, picture.width, y + 1)).point(lambda a: round(a * y / feather)),
                           (0, y))
        else:
            line.putdata([round(255 * min(1, i / feather)) for i in range(extent)])
            mask = line.resize(picture.size, Image.Resampling.NEAREST)
    else:
        line.putdata([round(255 * min(1, min(i, extent - 1 - i) / feather)) for i in range(extent)])
        mask = line.transpose(Image.Transpose.ROTATE_90) if vertical else line
        mask = mask.resize(picture.size, Image.Resampling.NEAREST)
    canvas.paste(picture, (x0, y0), mask)
    return canvas

def _regions_at(crop, regions):
    people = [r for r in regions if r.person and crop.box.overlaps(r.box)]
    if crop.region:
        # A group box may include scenery between separately marked heads.
        # The individual person boxes still protect the people in that space.
        people = [r for r in people if not (r.group and _has_individual_heads(r.box, regions))]
    return [crop.project(r.box) for r in people]


def _has_individual_heads(group, regions):
    heads = [r.box for r in regions if r.face and group.overlap_area(r.box) >= .70 * r.box.area]
    return any(left.overlap_area(right) < .50 * min(left.area, right.area)
               for i, left in enumerate(heads) for right in heads[i + 1:])


def _marked_canvas(painting, crop, regions, size, fill, corner=None):
    canvas = _canvas(painting, crop, size, fill)
    avoid = _regions_at(crop, regions)
    if crop.region:
        avoid.append(crop.project(crop.region.box))
    return canvas, mark(canvas, avoid, preferred=corner)


def _pick_detail(painting, regions, candidates):
    mask = mark_mask(SIZE[1])
    logo_size = mask.width / SIZE[0], mask.height / SIZE[1]
    reason = "detail_region_missing" if not candidates else "detail_crop_impossible"
    uncertain = None
    for region in candidates:
        for crop in detail_crops(painting.size, region, regions, logo_size):
            obstruct = [*_regions_at(crop, regions), crop.project(region.box)]
            if not all(any(box.overlaps(person) for person in obstruct) for box in mark_boxes(logo_size)):
                canvas, logo = _marked_canvas(painting, crop, regions, SIZE, None)
                if logo:
                    if crop.head_edge_overlap <= .05:
                        return crop, canvas, logo, None
                    # An estimated head can extend further than its proxy.
                    # Try the next region for a frame with more clearance.
                    if uncertain is None:
                        uncertain = (crop, canvas, logo, None)
                    break
            reason = "mark_no_safe_contrast"
    if uncertain:
        return uncertain
    return None, None, None, reason


def detail_layout(pdir, surface, picks, asset_key, asset, visual, outline, narration):
    regions = regions_of(asset, asset_key, picks, visual, surface.source_size, surface=surface.box)
    clue = answer_thing(pdir, outline.get("thesis") or "")
    candidates = detail_regions(regions, visual, document(pdir / "timing.json"),
                                answer_chapter(outline, narration), narration, clue, surface.image.size)
    return regions, candidates, clue


def caption_subject(pdir, outline, narration):
    """Describe the actual detail framing the renderer will use, when it can be made."""
    picks = document(pdir / "picks.json")
    path, key, asset = main_painting(pdir, picks)
    if path:
        try:
            painting = _rgb(path)
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
        else:
            surface = painted_surface(painting, asset)
            regions, choices, clue = detail_layout(pdir, surface, picks, key, asset, document(pdir / "visual.json"), outline, narration)
            crop, _, _, _ = _pick_detail(surface.image, regions, choices)
            if crop:
                return crop.region.words.strip() or crop.region.name.replace("_", " "), clue
            return "the whole painting", clue
    return "the whole painting", answer_thing(pdir, outline.get("thesis") or "")


def _encode(canvas):
    options = [(92, False), (92, True)]
    if canvas.width >= 3840:
        options.extend((quality, True) for quality in (88, 84, 80))
    for quality, progressive in options:
        data = io.BytesIO()
        canvas.save(data, "JPEG", quality=quality, optimize=True, progressive=progressive, icc_profile=SRGB.tobytes())
        if data.tell() < MAX_BYTES:
            return data.getvalue()
    return None


def _variant(key, crop, canvas, channel_mark, make_large, surface, typography=None):
    regular = _encode(canvas)
    if regular is None:
        return {"reason": "jpeg_size_limit"}, {}
    name = f"{key}.jpg"
    data = {name: regular}
    meta = {"file": name, "bytes": len(regular), "sha256": hashlib.sha256(regular).hexdigest(),
            "crop": surface.source_fractions(crop.box), "art_box": crop.frame.coords(),
            "mode": crop.mode, "region": crop.region.name if crop.region else None, "slot": key if typography else None,
            "mark_corner": channel_mark.corner, "mark_box": channel_mark.box(canvas.size).coords(),
            "notes": list(crop.notes), **(typography or {})}
    if channel_mark.corner == "top_right":
        meta["notes"].append("mark_moved_right")
    large_size = (3840, 2160)
    if crop.upscale(large_size) > 1.25:
        meta["reason_4k"] = "source_resolution"
    else:
        large = make_large(large_size)
        if large is None:
            meta["reason_4k"] = "layout_4k"
        elif (encoded := _encode(large)) is None:
            meta["reason_4k"] = "jpeg_size_limit"
        else:
            filename = f"{key}_4k.jpg"
            meta.update(file_4k=filename, bytes_4k=len(encoded), sha256_4k=hashlib.sha256(encoded).hexdigest())
            data[filename] = encoded
    return meta, data


def render_project(pdir: Path, *, caption_reason=None):
    pdir = Path(pdir)
    folder = writable_thumbnail_dir(pdir)
    picks = document(pdir / "picks.json")
    image_path, asset_key, asset = main_painting(pdir, picks)
    visual = document(pdir / "visual.json")
    outline = document(pdir / "script" / "outline.json")
    narration = document(pdir / "script" / "narration.json")
    chapter = answer_chapter(outline, narration)
    record = read_caption(pdir)
    text = record.get("text")
    caption = None
    if not caption_reason and text:
        try:
            caption = caption_fields(pdir, record)
        except CaptionError as exc:
            caption_reason = exc.code
    elif not caption_reason:
        caption_reason = "caption_declined" if text == "" else "caption_missing"
    result = {"schema": "bti.thumbnails/1", "main_asset": asset_key, "answer_chapter": chapter,
              "caption": caption["text"] if caption else None, "caption_reason": caption_reason,
              "key": caption["key"] if caption else None, "break": caption["break"] if caption else None,
              "variants": {}}
    variants, images = result["variants"], {}
    if image_path is None:
        variants.update({key: {"reason": "main_painting_missing"} for key in VARIANTS})
    else:
        try:
            painting = _rgb(image_path)
        except (OSError, ValueError, Image.DecompressionBombError):
            variants.update({key: {"reason": "main_painting_unreadable"} for key in VARIANTS})
        else:
            _render_variants(pdir, painted_surface(painting, asset), picks, asset, result, images, visual, outline, narration)
    for filename, data in images.items():
        write_bytes(folder / filename, data)
    write_json(folder / MANIFEST, result)
    for stale in FILES - images.keys():
        (folder / stale).unlink(missing_ok=True)
    return result


def _render_variants(pdir, surface, picks, asset, result, images, visual, outline, narration):
    painting = surface.image
    result["painted_surface"] = surface.source_fractions(Box(0, 0, *painting.size))
    regions, candidates, _ = detail_layout(pdir, surface, picks, result["main_asset"], asset, visual, outline, narration)
    heads = head_regions(regions)
    fill = _darkest(painting)

    def save(key, crop, canvas, logo, make_large, typography=None):
        meta, files = _variant(key, crop, canvas, logo, make_large, surface, typography)
        result["variants"][key] = meta
        images.update(files)

    def save_extra(key, crop, canvas, logo):
        logo.paint(canvas, .85)

        def large(output):
            canvas, new_logo = _marked_canvas(painting, crop, regions, output, fill, logo.corner)
            if new_logo:
                new_logo.paint(canvas, .85)
                return canvas

        save(key, crop, canvas, logo, large)

    whole = whole_crop(painting.size, regions)
    canvas, logo = _marked_canvas(painting, whole, regions, SIZE, fill)
    if logo:
        save_extra("whole", whole, canvas, logo)
    else:
        result["variants"]["whole"] = {"reason": "mark_no_safe_contrast"}

    detail, canvas, logo, reason = _pick_detail(painting, regions, candidates)
    if detail:
        if detail.region != candidates[0]:
            result["detail_fallback_from"] = candidates[0].name
        save_extra("detail", detail, canvas, logo)
    else:
        result["variants"]["detail"] = {"reason": reason}

    if not result["caption"]:
        result["variants"].update({kind: {"reason": result["caption_reason"]} for kind in TEXT_VARIANTS})
        return

    caption = {"text": result["caption"], "key": result["key"], "break": result["break"]}
    for kind in TEXT_VARIANTS:
        checks = dict(crops=0, geometry=0, contrast=0, preview=0)
        design = _text_variant(kind, painting, detail, whole, candidates, regions, heads, caption, fill, checks)
        if kind == "accent":
            checks["minimum_key_scale"] = MIN_KEY_SCALE
        if design is None:
            placement_reason = next((code for key, code in (
                ("crops", "no_safe_crop"),
                ("geometry", "no_fitting_text"),
                ("contrast", "insufficient_text_contrast"),
                ("preview", "no_safe_mark"),
            ) if not checks[key]), "final_size_placement")
            result["variants"][kind] = {"reason": "caption_no_quiet_slot",
                                        "layout_check": {"reason": placement_reason, **checks}}
            continue
        crop, (canvas, logo, typography), make_large = design
        if kind != "split":
            typography["layout_check"] = {"reason": "fit", **checks}
        save(kind, crop, canvas, logo, make_large, typography)


def _answer_box(subject, regions):
    # A broad answer annotation can include surrounding decor. A contained
    # annotation with the same named detail is the more precise keep-clear box.
    terms = set(content_words(subject.words))
    named = [region.box for region in regions if region != subject and subject.box.contains(region.box)
             and region.words and set(content_words(region.words)) <= terms
             and len(set(content_words(region.words))) >= 2]
    return min(named, key=lambda box: box.area, default=subject.box)


def _accent_subjects(detail, subject, regions, heads, key):
    # A nearby face can anchor a broad answer region. The precise answer
    # remains a separate keep-clear box even when another subject is used.
    near = [head for head in heads if detail and not head.inferred_head and detail.box.contains(head.box)]
    near.sort(key=lambda head: (-head.box.center[0], -head.box.area))
    named = [region for region in regions if key in words(region.name.replace("_", " ") + " " + region.words)]
    enclosing = [region for region in regions if not region.person and region.box.contains(subject.box)
                 and region.box.area <= 6 * subject.box.area]
    enclosing.sort(key=lambda region: region.box.area)
    return list(dict.fromkeys([*named, *near, *enclosing, subject]))


def _text_framings(kind, size, detail, whole, subjects, regions, heads, caption):
    setups = []
    for wrapped in (False, True) if kind == "headline" else (False,):
        styles = [entry for style in styles_for(kind, caption, wrapped)
                  if (entry := (style, *typeset(kind, caption, style, PREVIEW)))[2]]
        if kind == "headline":
            styles = [entry for entry in styles if max(line.mask.width for line in entry[1]) <= round(.86 * PREVIEW[0])]
        if styles:
            setups.append((wrapped, styles))
    if kind == "split":
        for _, styles in setups:
            yield split_crop(size), styles, 1
        return
    subject_groups = (subjects[:1], subjects[1:]) if kind == "headline" else (subjects,)
    for group in filter(None, subject_groups):
        for wrapped, styles in setups:
            # Derive the minimum head clearance from the actual line masks.
            # Each candidate then tests its own available room at placement.
            head_top = .24 if kind == "headline" else .04
            if wrapped:
                shortest = min(offsets[-1] + layers[-1].mask.height for _, layers, offsets in styles)
                head_top = max(head_top, HEADLINE_TOP + (shortest + 1) / PREVIEW[1])
            crops = text_crops(size, detail, group, heads, regions, kind, head_top)
            for crop in _review_crop_order(crops):
                yield crop, styles, .31 if wrapped else .24
    # The same safe cover/contain framing used by the text-free whole
    # thumbnail is also usable with text. Try contain if cover left no room.
    note = ("caption_whole_fallback",)
    fallbacks = [replace(whole, notes=(*whole.notes, *note))]
    if whole.mode == "cover":
        fallbacks.append(Crop(Box(0, 0, *size), "contain", notes=note))
    for crop in fallbacks:
        for wrapped, styles in setups:
            yield crop, styles, .31 if wrapped else .24


def _text_variant(kind, painting, detail, whole, candidates, regions, heads, caption, fill, checks):
    subject = detail.region if detail else next(iter(candidates), None)
    painting_palette = swatches(painting) if kind == "accent" else ()
    if kind == "accent" and subject:
        subjects = _accent_subjects(detail, subject, regions, heads, caption["key"])
        answer = _answer_box(subject, regions)
    else:
        subjects = list(dict.fromkeys([subject, *candidates])) if subject else []
        answer = None

    if kind == "split":
        fill = dark_field(painting)
    for crop, styles, head_top in _text_framings(kind, painting.size, detail, whole, subjects, regions, heads, caption):
        checks["crops"] += 1
        projected = [crop.project(head.box) for head in heads if crop.box.overlaps(head.box)]
        preview = _canvas(painting, crop, PREVIEW, fill)
        crop_palette = ()
        neutral = None
        for index, position in enumerate(positions_for(kind, crop, preview, projected, answer,
                                                       styles, head_top, checks)):
            if kind == "accent" and not crop_palette:
                palette_crop = Crop(crop.box)
                ungraded = _canvas(painting, palette_crop, PREVIEW, fill, grade=False)
                color_subject = crop.region.box if crop.region else answer
                crop_palette = swatches(ungraded, palette_crop.project(color_subject) if color_subject else None)
            if neutral is not None:
                if index > 32:
                    break
                measured = apply_position(kind, crop, preview.copy(), position, caption, projected,
                                          crop_palette, painting_palette, answer)
                if not measured or not measured[2]["accent"]:
                    continue

            def compose(output, crop=crop, position=position, projected=projected, palette=crop_palette):
                canvas = _canvas(painting, crop, output, fill)
                return apply_position(kind, crop, canvas, position, caption, projected, palette, painting_palette, answer)

            finished = compose(SIZE)
            if not finished:
                continue

            def large(output, compose=compose):
                made = compose(output)
                return made[0] if made else None

            if kind != "accent" or finished[2]["accent"]:
                return crop, finished, large
            if neutral is None:
                neutral = finished, large
        if neutral:
            return crop, *neutral
    return None


def _review_crop_order(crops):
    # Keep nearby origin and zoom variations, without repeatedly measuring
    # near-identical paintings before other options. Review them before
    # falling back to the whole work if the first pass found nothing.
    tested = set()
    nearby = []
    for crop in crops:
        w, h = crop.box.width, crop.box.height
        bucket = (crop.region, round(crop.box.x0 / w * 18), round(crop.box.y0 / h * 18), round(h / 82))
        if bucket not in tested:
            tested.add(bucket)
            yield crop
        else:
            nearby.append(crop)
    yield from nearby


def available_files(pdir, manifest=None):
    """Only generated names actually advertised by the current manifest."""
    folder = thumbnail_dir(pdir)
    if folder.is_symlink():
        return []
    if manifest is None:
        manifest = document(folder / MANIFEST)
    names = {item.get(k) for item in (manifest.get("variants") or {}).values() if isinstance(item, dict)
             for k in ("file", "file_4k") if isinstance(item.get(k), str)}
    return [name for name in sorted(names & CURRENT_FILES) if (folder / name).is_file() and not (folder / name).is_symlink()]
