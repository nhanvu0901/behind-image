"""Caption validation and persistence, shared by the agent and manual entry."""
from __future__ import annotations

import re
import unicodedata

from bti.output.fsutil import write_json
from bti.script.store import now_iso

from .inputs import document, thumbnail_dir, video_title, writable_thumbnail_dir

WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
MAX_WORDS, MAX_CHARS = 3, 22
IRREGULAR = {"men": "man", "women": "woman", "people": "person", "children": "child",
             "feet": "foot", "teeth": "tooth", "mice": "mouse", "geese": "goose",
             "wives": "wife", "lives": "life", "knives": "knife", "leaves": "leaf",
             "wolves": "wolf", "thieves": "thief", "indices": "index", "analyses": "analysis"}


class CaptionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def words(text):
    folded = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return WORD.findall(folded)


def singular(word):
    if word.endswith("'s"):
        word = word[:-2]
    if word in IRREGULAR:
        return IRREGULAR[word]
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes", "zzes")):
        return word[:-2]
    if len(word) > 2 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def validate_caption(text, title, narration):
    if not isinstance(text, str) or "\n" in text or "\r" in text or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text):
        raise CaptionError("caption_invalid", "Enter the caption on one line.")
    text = text.strip()
    if len(text) > MAX_CHARS:
        raise CaptionError("caption_length", "Use 1 to 3 words and at most 22 characters.")
    parts = words(text)
    if len(parts) > MAX_WORDS:
        spoken = words(narration)
        window = MAX_WORDS + 1
        quotes = {tuple(spoken[i:i + window]) for i in range(len(spoken) - MAX_WORDS)}
        if any(tuple(parts[i:i + window]) in quotes for i in range(len(parts) - MAX_WORDS)):
            raise CaptionError("caption_narration_quote", "Do not quote more than three words of the narration.")
    if not 1 <= len(parts) <= MAX_WORDS:
        raise CaptionError("caption_length", "Use 1 to 3 words and at most 22 characters.")
    if {singular(w) for w in parts} & {singular(w) for w in words(title)}:
        raise CaptionError("caption_title_overlap", "Use words that do not appear in the video title.")
    return text


def read_caption(pdir):
    return document(thumbnail_dir(pdir) / "caption.json")


def validated_caption(pdir, text, *, narration=None):
    if narration is None:
        narration = document(pdir / "script" / "narration.json")
    lines = " ".join(b["text"] for c in narration.get("chapters", []) for b in c["beats"])
    return validate_caption(text, video_title(pdir), lines)


def has_caption(pdir):
    text = read_caption(pdir).get("text")
    if text == "":
        return True
    try:
        validated_caption(pdir, text)
    except CaptionError:
        return False
    return True


def save_caption(pdir, text, *, by):
    text = validated_caption(pdir, text)
    data = {"text": text, "by": by, "at": now_iso()}
    write_json(writable_thumbnail_dir(pdir) / "caption.json", data)
    return data
