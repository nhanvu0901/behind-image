"""Headline validation and persistence, shared by the agent and manual entry."""
from __future__ import annotations

import re
import unicodedata

from bti.output.fsutil import write_json
from bti.script.store import now_iso

from .inputs import document, thumbnail_dir, video_title, writable_thumbnail_dir

WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
MIN_WORDS, MAX_WORDS, MAX_CHARS = 3, 6, 34
STOP_WORDS = frozenset("""
    a an the and or but if then than that as at by for from in into of on onto out over to up with without
    am are be been being is was were has have had do does did can could may might must shall should will would
    i you he she it we they me him her us them my your his its our their mine yours hers ours theirs
    this these those who whom whose what which when where why how no not nor there here also
    don't doesn't didn't isn't aren't wasn't weren't couldn't shouldn't wouldn't won't can't hasn't hadn't haven't
    i'm you're he's she's it's we're they're i've you've we've they've i'd you'd he'd she'd we'd they'd
    i'll you'll he'll she'll we'll they'll that's what's who's there's
    một những các và hoặc là của có trong trên dưới từ đến với cho vì đã đang sẽ bị được nào gì ai
""".split())
PHRASE_JOINERS = frozenset("a an the my his her their its on at by for from in into of to with without".split())
IRREGULAR = {"men": "man", "women": "woman", "people": "person", "children": "child",
             "feet": "foot", "teeth": "tooth", "mice": "mouse", "geese": "goose",
             "wives": "wife", "lives": "life", "knives": "knife", "leaves": "leaf",
             "wolves": "wolf", "thieves": "thief", "indices": "index", "analyses": "analysis"}


class CaptionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def words(text):
    normalized = unicodedata.normalize("NFKC", text)
    return [token.casefold().replace("’", "'") for token in WORD.findall(normalized)]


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


def content_words(text):
    return [w for w in words(text) if w not in STOP_WORDS]


def validate_caption(text, title):
    if not isinstance(text, str) or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text):
        raise CaptionError("caption_invalid", "Enter the headline on one line.")
    text = unicodedata.normalize("NFKC", text).strip()
    for index, character in enumerate(text):
        if character.isalpha():
            text = text[:index] + character.upper() + text[index + 1:]
            break
    parts = words(text)
    if len(text) > MAX_CHARS or not MIN_WORDS <= len(parts) <= MAX_WORDS:
        raise CaptionError("caption_length", "Use 3 to 6 words and at most 34 characters.")
    if {singular(w) for w in content_words(text)} & {singular(w) for w in content_words(title)}:
        raise CaptionError("caption_title_overlap", "Use content words that do not appear in the video title.")
    return text


def split_text(text, index):
    """Count the same words as validation and keep punctuation with its phrase."""
    end = list(WORD.finditer(text))[index].start()
    return text[:end].rstrip(), text[end:]


def phrase_breaks(text):
    parts = list(WORD.finditer(text))

    def cost(index):
        first, second = split_text(text, index)
        separator = text[parts[index - 1].end():parts[index].start()]
        return (not any(c.isspace() for c in separator)
                or words(parts[index - 1][0])[0] in PHRASE_JOINERS,
                abs(len(first) - len(second)), index)

    return sorted(range(1, len(parts)), key=cost)


def headline_fields(text, title, *, key=None, line_break=None):
    text = validate_caption(text, title)
    content = content_words(text)
    if key is None:
        key = max(content, key=len, default="")
    else:
        normalized = unicodedata.normalize("NFKC", key).strip() if isinstance(key, str) else ""
        key = words(normalized)[0] if WORD.fullmatch(normalized) else ""
    if key not in content:
        raise CaptionError("caption_invalid", "The key must be a content word in the headline.")
    if line_break is None:
        line_break = phrase_breaks(text)[0]
    elif type(line_break) is not int or not 1 <= line_break < len(words(text)):
        raise CaptionError("caption_invalid", "The break must count the words before the second line.")
    return {"text": text, "key": key, "break": line_break}


def read_caption(pdir):
    return document(thumbnail_dir(pdir) / "caption.json")


def validated_caption(pdir, text, *, key=None, line_break=None):
    return headline_fields(text, video_title(pdir), key=key, line_break=line_break)


def caption_fields(pdir, record):
    return validated_caption(pdir, record.get("text"), key=record.get("key"), line_break=record.get("break"))


def has_caption(pdir):
    record = read_caption(pdir)
    if record.get("text") == "":
        return True
    try:
        caption_fields(pdir, record)
    except CaptionError:
        return False
    return True


def save_caption(pdir, text, *, by, key=None, line_break=None):
    fields = {} if text == "" and key is None and line_break is None else validated_caption(
        pdir, text, key=key, line_break=line_break)
    data = {"text": "", **fields, "by": by, "at": now_iso()}
    write_json(writable_thumbnail_dir(pdir) / "caption.json", data)
    return data
