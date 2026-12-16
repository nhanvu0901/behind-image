"""Keep alternate reproductions of the main painting out of borrowed views."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

import cv2

from bti.picks import whole

_TECHNICAL = re.compile(r"\b(?:x[ -]?rays?|radiograph\w*|infra[ -]?red|reflectogra\w*|under\s*drawing)\b", re.I)


def technical(record):
    return bool(_TECHNICAL.search(" ".join(str(record.get(field) or "") for field in
                                           ("title", "description", "caption", "page_title", "snippet"))))


def technical_context(text):
    return bool(_TECHNICAL.search(text))


def set_main(picks, key):
    old = picks.get("main_asset")
    if old != key and old in picks["assets"]:
        picks["assets"][old]["former_main"] = True
    picks["main_asset"] = key


def former_main(record):
    # Older projects recorded the whole-painting comparison only on a main import.
    return record.get("former_main") or "whole_check" in record


def _signature(root, file):
    if not root or not file:
        return None
    root = Path(root).resolve()
    path = (root / file).resolve()
    try:
        path.relative_to(root)
        stat = path.stat()
    except (OSError, ValueError):
        return None
    return str(path), stat.st_size, stat.st_mtime_ns


@lru_cache(maxsize=12)
def _features(signature):
    return whole.features(signature[0])


def verdict(root, file, main_file):
    """Cache the verdict for the exact versions of the two project images."""
    a, b = _signature(root, file), _signature(root, main_file)
    if a is None or b is None:
        return None
    if a == b:
        return "whole"
    key = hashlib.sha256(repr((a, b)).encode()).hexdigest()
    path = Path(root) / "cache" / "reproductions" / (key + ".json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        result = whole.compare_features(_features(a), _features(b)).status
    except (OSError, ValueError, cv2.error):
        return None
    from bti.script.store import write_json_atomic
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, result)
    except OSError:
        pass
    return result


def mark_pool(picks, root=None):
    """Return records with the comparison available to check and compose."""
    main = picks.get("main_asset")
    records = picks.get("assets", {})
    main_file = records.get(main, {}).get("file")
    assets = {}
    for key, asset in records.items():
        status = asset.get("main_reproduction")
        if key != main and asset.get("kind", "image") == "image":
            status = ("former_main" if former_main(asset) else
                      status or verdict(root, asset.get("file"), main_file))
        assets[key] = dict(asset, main_reproduction=status) if status else asset
    return {**picks, "assets": assets}


def blocked(key, picks, sentence=""):
    asset = picks.get("assets", {}).get(key, {})
    status = asset.get("main_reproduction")
    if key == picks.get("main_asset"):
        return True
    if status == "former_main" or former_main(asset):
        return True
    if technical(asset):
        return not technical_context(sentence)
    return status in ("whole", "partial", "coverage")


def matches_want(visual, timing, wid):
    from bti.visual.helpers import sentence_for_word

    contexts = set()
    words = timing.get("words", [])
    for moment in visual["moments"]:
        show = moment["show"]
        if not any(part.get("want") == wid for part in show.get("pair", [show])):
            continue
        word = moment["w0"]
        while 0 <= word < min(moment["w1"], len(words)):
            lo, hi = sentence_for_word(timing, word)
            contexts.add(" ".join(row["w"] for row in words[lo:hi]))
            word = hi
    return " ".join(sorted(contexts))


def filter_search(root, search, picks, contexts):
    """Check local preview files before offering them to the chooser."""
    main = picks.get("assets", {}).get(picks.get("main_asset"), {})
    rows = {}
    for wid, state in search.get("wants", {}).items():
        candidates = []
        for card in state.get("candidates", []):
            status = None
            if not card.get("clip_window"):
                status = verdict(root, card.get("thumb"), main.get("file"))
            if technical(card):
                keep = technical_context(contexts.get(wid, ""))
            else:
                keep = status not in ("whole", "partial", "coverage")
            if keep:
                candidates.append(dict(card, main_reproduction=status) if status else card)
        rows[wid] = {**state, "candidates": candidates}
    return {**search, "wants": rows}
