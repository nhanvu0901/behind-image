"""Cold-open cut-out cues and their whole-painting layout."""
from bti.textfold import words_no_possessive
from bti.engine.viewchecks import region_point_box, whole_painting_frame
from bti.engine.vfx import H, W

TEASER_CUTOUTS_ENABLED = True
TEASER_TECHNIQUE = "AN-TEASE-01"
MAX_CUTOUTS = 3
DIAMETER = 224
COLUMN_WIDTH = 324
FRAME_MARGIN = 48


def _label_word(row, item, words):
    """Legacy label rows have no word index. Use their first exact spoken occurrence."""
    name = words_no_possessive(row.get("text", ""))
    if name:
        for index in range(item["w0"], item["w1"] - len(name) + 1):
            if words_no_possessive(" ".join(w["w"] for w in words[index:index + len(name)])) == name:
                return index
    return None


def take_cues(items, cold_lines, regions, words, start, end):
    """Take timed point and label rows off the normal marking path."""
    cues = []
    for item in items:
        if item["line"] not in cold_lines or item.get("_original_show", item["show"]).get("whole") is not True:
            continue
        intents = []
        for intent in item.get("say", []):
            cue_type = "point" if "point" in intent else "labels" if "labels" in intent else None
            if cue_type is None:
                intents.append(intent)
                continue
            remaining = []
            for row in intent[cue_type]:
                word = row.get("word")
                if word is None and cue_type == "labels":
                    word = _label_word(row, item, words)
                region = row["region"]
                box = region_point_box(regions.get(region))
                if (box and box[0] < box[2] and box[1] < box[3]
                        and type(word) is int and item["w0"] <= word < item["w1"]
                        and start <= float(words[word]["s"]) < end):
                    cues.append((word, region, item["id"]))
                else:
                    remaining.append(row)
            if remaining:
                intents.append({**intent, cue_type: remaining})
        item["say"] = intents
    return sorted(cues, key=lambda cue: cue[0])


def layout(width, height, count):
    """Fit the entire image and reserve a column outside it for the discs."""
    cx, cy, zoom = whole_painting_frame(width, height)
    if (W - width * zoom) / 2 < COLUMN_WIDTH:
        zoom = min(zoom, (W - COLUMN_WIDTH - FRAME_MARGIN) / width)
        painting_centre = min(W / 2, W - COLUMN_WIDTH - width * zoom / 2)
        cx = width / 2 + (W / 2 - painting_centre) / zoom
    key = {"at": {"rel": 0.0}, "cx": cx, "cy": cy, "zoom": zoom, "ease": "linear"}
    x = W - COLUMN_WIDTH // 2
    step = DIAMETER + 24
    first_y = H // 2 - 65 - (count - 1) * step // 2
    radius = DIAMETER // 2
    boxes = [[x - radius, y - radius, x + radius, y + radius]
             for y in range(first_y, first_y + count * step, step)]
    return key, boxes
