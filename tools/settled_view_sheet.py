"""Draw settled main-painting frames in story order from local project records."""
from __future__ import annotations

import argparse
import json
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from bti.engine.camera_motion import frame_rect
from bti.engine.registry import load_bundle
from bti.media.contentbox import box_of
from bti.output.words import clock
from bti.scorecard.metrics import _ctx_for
from bti.visual.views import painting_frames, painting_visits


def draw_frame(source, pose, size, painting, cell):
    width, height = size
    left, top, right, bottom = frame_rect(pose)
    if source is not None:
        sx, sy = source.width / width, source.height / height
        return source.transform(
            cell, Image.Transform.AFFINE,
            ((right - left) * sx / cell[0], 0, left * sx, 0, (bottom - top) * sy / cell[1], top * sy),
            resample=Image.Resampling.BICUBIC, fillcolor="#17191b",
        )
    panel = Image.new("RGB", cell, "#17191b")
    paint_width, paint_height = painting[2] - painting[0], painting[3] - painting[1]
    factor = min((cell[0] - 16) / paint_width, (cell[1] - 16) / paint_height)
    x = (cell[0] - paint_width * factor) / 2
    y = (cell[1] - paint_height * factor) / 2
    draw = ImageDraw.Draw(panel)
    draw.rectangle((x, y, x + paint_width * factor, y + paint_height * factor), fill="#454a50")
    visible = (max(left, painting[0]), max(top, painting[1]), min(right, painting[2]), min(bottom, painting[3]))
    x0, y0 = painting[:2]
    draw.rectangle((x + (visible[0] - x0) * factor, y + (visible[1] - y0) * factor,
                    x + (visible[2] - x0) * factor, y + (visible[3] - y0) * factor),
                   fill="#bacad1", outline="#e5f3f8", width=2)
    return panel


def render_sheet(project, storyboard, output, painting_path=None, *, endpoints=False):
    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    timing = read(project / "timing.json")
    visual = read(project / "visual.json")
    main = read(project / "picks.json")["main_asset"]
    board = read(storyboard)
    ctx = _ctx_for(project, board, timing, load_bundle(board["style"]))
    asset = board["assets"][main]
    size = asset["width"], asset["height"]
    painting = box_of(asset, project) or (0, 0, *size)
    frames = list(painting_frames(ctx, main, painting, timing, visual, include_teasers=True))
    groups = {id(row): index for index, group in enumerate(painting_visits(frames))
              for visit in group["visits"] for row in visit}
    frames = [row for row in frames if row is not None]
    if endpoints:
        from bti.engine.viewchecks import camera_at
        from bti.engine.techniques.layout import LocatorMagnifier
        from bti.engine.viewchecks import region_point_box

        frames = []
        for index, shot in enumerate(ctx.shots):
            image = (shot.get("slots") or {}).get("image") or {}
            span = ctx.spans[index]
            if image.get("asset") != main or span is None:
                continue
            keys = ctx.keys_of(index, span)
            box = region_point_box(asset.get("regions", {}).get(shot.get("params", {}).get("at"))) if (
                shot.get("technique") == "X-LAY-02" and isinstance(shot.get("params", {}).get("at"), str)) else None
            detail = bool(box and box[2] > box[0] and box[3] > box[1])
            if keys or detail:
                for at, phase in zip(span, ("start", "end")):
                    if keys:
                        pose = camera_at(keys, at)
                    else:
                        pose = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2,
                                LocatorMagnifier.detail_zoom(box, 1920, 1080, float(phase == "end")))
                    frames.append({"shot": shot["id"], "time": at, "pose": pose, "phase": phase})
    if not frames:
        raise ValueError(f"No settled painting views in {storyboard}")
    source = None
    if painting_path:
        with Image.open(painting_path) as im:
            source = im.convert("RGB")

    cols, gap, top = 6, 8, 52
    cell = (256, 144)
    tile_h = cell[1] + 24
    sheet = Image.new("RGB", (cols * (cell[0] + gap) + gap, top + ceil(len(frames) / cols) * (tile_h + gap)), "#101214")
    draw = ImageDraw.Draw(sheet)
    title = ImageFont.load_default(size=23)
    caption = ImageFont.load_default(size=15)
    draw.text((gap, 10), f"{project.name}  |  {len(frames)}", font=title, fill="white")
    for i, row in enumerate(frames):
        x, y = gap + i % cols * (cell[0] + gap), top + i // cols * (tile_h + gap)
        sheet.paste(draw_frame(source, row["pose"], size, painting, cell), (x, y))
        group = groups.get(id(row))
        label = row.get("phase") or ("W" if group == 0 else f"D{group:02}" if group is not None else "-")
        draw.text((x, y + cell[1] + 2), f"{row['shot']}   {clock(row['time'])}   {label}", font=caption, fill="white")
    sheet.save(output, quality=91, subsampling=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Folder with timing, picks and visual JSON")
    parser.add_argument("storyboard", type=Path)
    parser.add_argument("output", type=Path, help="Path to the output JPEG")
    parser.add_argument("--painting", type=Path, help="Source painting file. Omit to draw camera rectangles")
    parser.add_argument("--endpoints", action="store_true", help="Show both camera endpoints for every painting shot")
    args = parser.parse_args()
    render_sheet(args.project, args.storyboard, args.output, args.painting, endpoints=args.endpoints)


if __name__ == "__main__":
    main()
