"""Render painting thumbnails and publish their manifest after the JPEGs."""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageCms, ImageDraw, ImageEnhance, ImageOps

from bti.engine.vfx import cap_ratio, font
from bti.output.fsutil import write_bytes, write_json

from .caption import CaptionError, read_caption, validated_caption
from .crop import Box, FRAME, SIZE, detail_crops, head_regions, mark_boxes, whole_crop
from .inputs import answer_chapter, answer_thing, detail_regions, document, main_painting, regions_of, thumbnail_dir, writable_thumbnail_dir
from .surface import painted_surface

PAPER, INK = (242, 237, 228), (20, 18, 16)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
MAX_BYTES = 2_000_000
VARIANTS = ("whole", "detail", "caption")
FILES = frozenset(f"{key}{suffix}.jpg" for key in VARIANTS for suffix in ("", "_4k"))
MANIFEST = "thumbnails.json"


@dataclass(frozen=True)
class Lettering:
    mask: Image.Image
    xy: tuple[int, int]
    ink: tuple[int, int, int]
    corner: str

    def box(self, size):
        x, y = self.xy
        w, h = size
        return Box(x / w, y / h, (x + self.mask.width) / w, (y + self.mask.height) / h)

    def paint(self, canvas, opacity=1):
        mask = self.mask if opacity == 1 else self.mask.point(lambda a: round(a * opacity))
        canvas.paste(self.ink, self.xy, mask)


def _linear(value):
    v = value / 255
    return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4


LINEAR = tuple(_linear(i) for i in range(256))


def _luminance(rgb):
    r, g, b = (LINEAR[k] for k in rgb)
    return .2126 * r + .7152 * g + .0722 * b


def choose_ink(canvas, mask, xy):
    x, y = xy
    rgb = canvas.crop((x, y, x + mask.width, y + mask.height)).tobytes()
    pixels = zip(rgb[::3], rgb[1::3], rgb[2::3])
    bright, dark = _luminance(PAPER) + .05, _luminance(INK) + .05
    pale = black = total = 0
    for rgb, alpha in zip(pixels, mask.tobytes()):
        if alpha:
            bg = _luminance(rgb) + .05
            pale += bright / bg >= 4.5
            black += bg / dark >= 4.5
            total += 1
    if total and max(pale, black) >= .90 * total:
        return PAPER if pale >= black else INK
    return None


def _face(kind, cap):
    return font(kind, max(1, round(cap / cap_ratio(kind))))


def _trim_mask(mask):
    bounds = mask.getbbox()
    return mask.crop(bounds) if bounds else mask


def mark_mask(h):
    # Small capitals echo the channel card's uppercase treatment.
    large, small = (_face("eb_regular", h * cap) for cap in (.032, .025))
    mask = Image.new("L", (round(h * .38), round(h * .09)))
    draw, x, baseline = ImageDraw.Draw(mask), 4.0, round(h * .06)
    for word in ("Raking", "Light"):
        for i, ch in enumerate(word):
            face = large if i == 0 else small
            draw.text((round(x), baseline), ch.upper(), anchor="ls", font=face, fill=255)
            x += face.getlength(ch.upper())
        x += large.getlength(" ")
    return _trim_mask(mask)


def mark(canvas, people, *, preferred=None):
    w, h = canvas.size
    mask = mark_mask(h)
    specs = zip(("top_left", "top_right"), mark_boxes((mask.width / w, mask.height / h)))
    for corner, bounds in specs:
        if preferred and preferred != corner:
            continue
        xy = (round(bounds.x0 * w), round(bounds.y0 * h))
        actual = Box(xy[0] / w, xy[1] / h, (xy[0] + mask.width) / w, (xy[1] + mask.height) / h)
        if any(actual.overlaps(p) for p in people):
            continue
        if color := choose_ink(canvas, mask, xy):
            return Lettering(mask, xy, color, corner)
    return None


def _caption_line(text, face):
    x0, y0, x1, y1 = face.getbbox(text, anchor="ls")
    mask = Image.new("L", (x1 - x0, y1 - y0))
    ImageDraw.Draw(mask).text((-x0, -y0), text, anchor="ls", font=face, fill=255)
    if bounds := mask.getbbox():
        return mask.crop(bounds), y0 + bounds[1]
    return mask, y0


def _caption_layouts(text, height, *, wrap):
    words = text.split()
    splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    for cap in (.12, .115, .11, .105, .10, .095, .09):
        face = _face("eb_medium", height * cap)
        if not wrap:
            mask, _ = _caption_line(text, face)
            yield ((mask, 0),)
            continue
        pairs = [(_caption_line(first, face), _caption_line(second, face)) for first, second in splits]
        pairs.sort(key=lambda pair: abs(pair[0][0].width - pair[1][0].width))
        for (first, first_top), (second, second_top) in pairs:
            if first.width > 1.4 * second.width:
                continue
            for leading in (1.10, 1.05, 1.15):
                # Font size is the em in pixels, derived from the target cap height.
                offset = round(leading * face.size) + second_top - first_top
                if offset >= first.height:
                    yield ((first, 0), (second, offset))


def _caption_in_slot(canvas, lines, name, slot, avoid):
    w, h = canvas.size
    right = name == "upper_right"
    width_px = max(mask.width for mask, _ in lines)
    height_px = max(top + mask.height for mask, top in lines)
    width, height = width_px / w, height_px / h
    if width > slot.width or height > slot.height:
        return None
    x = slot.x1 - width if right else slot.x0
    y = (slot.y0 + slot.y1 - height) / 2
    xs = [x, slot.x0 + (slot.width - width) / 2, slot.x0 if right else slot.x1 - width]
    ys = [y, slot.y0, slot.y1 - height]
    xs += [edge for box in avoid for edge in (box.x0 - width, box.x1)]
    ys += [edge for box in avoid for edge in (box.y0 - height, box.y1)]
    positions = sorted({(round(left * w), round(top * h)) for left in xs for top in ys},
                       key=lambda p: (abs(p[0] - x * w) + abs(p[1] - y * h), p))
    rounded_slot = slot.grow(.5 / h)
    offsets = [(mask, width_px - mask.width if right else 0, top) for mask, top in lines]
    for xy in positions:
        bounds = Box(xy[0] / w, xy[1] / h, xy[0] / w + width, xy[1] / h + height)
        if not rounded_slot.contains(bounds) or any(bounds.overlaps(box) for box in avoid):
            continue
        colors = [choose_ink(canvas, mask, (xy[0] + dx, xy[1] + dy)) for mask, dx, dy in offsets]
        if colors[0] and all(color == colors[0] for color in colors):
            block = Image.new("L", (width_px, height_px))
            for mask, dx, dy in offsets:
                block.paste(mask, (dx, dy))
            return Lettering(block, xy, colors[0], name)
    return None


def place_caption(canvas, text, avoid, mark_box=None, *, preferred=None, detail_box=None):
    top = max(.10, mark_box.y1 + .025) if mark_box else .10
    slots = [("upper_right", Box(.54, .07, .94, .30)), ("middle_left", Box(.06, .34, .46, .57)),
             ("lower_left", Box(.06, .65, .46, .88)), ("upper_left", Box(.06, top, .46, .33))]
    avoid = [*avoid, *([mark_box] if mark_box else [])]
    detail = detail_box.grow(.03) if detail_box else None
    if detail:
        avoid.append(detail)
    bands = (("upper_band", Box(.06, .07, .94, .30)), ("lower_left_band", Box(.06, .65, .70, .88)))
    slots.extend((name, band) for name, band in bands if not detail or not band.overlaps(detail))
    for wrap in (False, True):
        layouts = tuple(_caption_layouts(text, canvas.height, wrap=wrap))
        for name, slot in slots:
            if preferred and preferred != name:
                continue
            local = [box for box in avoid if slot.overlaps(box)]
            for lines in layouts:
                if lettering := _caption_in_slot(canvas, lines, name, slot, local):
                    return lettering
    return None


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


def _canvas(painting, crop, size, fill):
    w, h = size
    frame = crop.frame
    x0, y0, x1, y1 = (round(v * extent) for v, extent in zip(frame.coords(), (w, h, w, h)))
    picture = painting.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=crop.box.coords())
    picture = ImageEnhance.Contrast(picture).enhance(1.04)
    if frame == FRAME:
        return picture
    canvas = Image.new("RGB", size, fill)
    vertical = frame.height < 1
    extent = picture.height if vertical else picture.width
    feather = max(1, min(round(.04 * w), extent // 2))
    line = Image.new("L", (extent, 1))
    line.putdata([round(255 * min(1, min(i, extent - 1 - i) / feather)) for i in range(extent)])
    mask = line.transpose(Image.Transpose.ROTATE_90) if vertical else line
    canvas.paste(picture, (x0, y0), mask.resize(picture.size, Image.Resampling.NEAREST))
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
    for progressive in (False, True):
        data = io.BytesIO()
        canvas.save(data, "JPEG", quality=92, optimize=True, progressive=progressive, icc_profile=SRGB.tobytes())
        if data.tell() < MAX_BYTES:
            return data.getvalue()
    return None


def _variant(key, crop, canvas, channel_mark, lettering, make_large, surface):
    regular = _encode(canvas)
    if regular is None:
        return {"reason": "jpeg_size_limit"}, {}
    name = f"{key}.jpg"
    data = {name: regular}
    meta = {"file": name, "bytes": len(regular), "sha256": hashlib.sha256(regular).hexdigest(),
            "crop": surface.source_fractions(crop.box),
            "mode": crop.mode, "region": crop.region.name if crop.region else None, "slot": lettering.corner if lettering else None,
            "mark_corner": channel_mark.corner, "notes": list(crop.notes)}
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
    text = read_caption(pdir).get("text")
    if not caption_reason and text:
        try:
            text = validated_caption(pdir, text, narration=narration)
        except CaptionError as exc:
            caption_reason = exc.code
    elif not caption_reason:
        caption_reason = "caption_declined" if text == "" else "caption_missing"
    result = {"schema": "bti.thumbnails/1", "main_asset": asset_key, "answer_chapter": chapter,
              "caption": None if caption_reason else text, "caption_reason": caption_reason, "variants": {}}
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
    size = painting.size
    result["painted_surface"] = surface.source_fractions(Box(0, 0, *size))
    regions, candidates, _ = detail_layout(pdir, surface, picks, result["main_asset"], asset, visual, outline, narration)
    heads = head_regions(regions)
    fill = _darkest(painting)
    variants = result["variants"]
    whole = whole_crop(size, regions)

    def base(crop, output, corner=None):
        return _marked_canvas(painting, crop, regions, output, fill, corner)

    def save(key, crop, canvas, logo, text=None):
        logo.paint(canvas, .85)
        if text:
            text.paint(canvas)

        def large(output):
            canvas, new_logo = base(crop, output, logo.corner)
            if not new_logo:
                return None
            if text:
                lettering = caption_at(crop, canvas, new_logo, text.corner)
                if not lettering:
                    return None
                lettering.paint(canvas)
            new_logo.paint(canvas, .85)
            return canvas

        meta, files = _variant(key, crop, canvas, logo, text, large, surface)
        variants[key] = meta
        images.update(files)

    def caption_at(crop, canvas, logo, slot=None):
        avoid = [crop.project(head.box) for head in heads if crop.box.overlaps(head.box)]
        focal = crop.project(detail.region.box) if detail else None
        return place_caption(canvas, result["caption"], avoid, logo.box(canvas.size),
                             preferred=slot, detail_box=focal)

    compositions = []
    canvas, logo = base(whole, SIZE)
    if logo:
        compositions.append((whole, canvas.copy(), logo))
        save("whole", whole, canvas, logo)
    else:
        variants["whole"] = {"reason": "mark_no_safe_contrast"}

    detail, canvas, logo, reason = _pick_detail(painting, regions, candidates)
    if detail:
        if detail.region != candidates[0]:
            result["detail_fallback_from"] = candidates[0].name
        compositions.insert(0, (detail, canvas.copy(), logo))
        save("detail", detail, canvas, logo)
    else:
        variants["detail"] = {"reason": reason}
    if result["caption"]:
        for crop, canvas, logo in compositions:
            text = caption_at(crop, canvas, logo)
            if text:
                save("caption", crop, canvas, logo, text)
                return
    variants["caption"] = {"reason": result["caption_reason"] or "caption_no_quiet_slot"}


def available_files(pdir, manifest=None):
    """Only generated names actually advertised by the current manifest."""
    folder = thumbnail_dir(pdir)
    if folder.is_symlink():
        return []
    if manifest is None:
        manifest = document(folder / MANIFEST)
    names = {item.get(k) for item in (manifest.get("variants") or {}).values() if isinstance(item, dict)
             for k in ("file", "file_4k") if isinstance(item.get(k), str)}
    return [name for name in sorted(names & FILES) if (folder / name).is_file() and not (folder / name).is_symlink()]
