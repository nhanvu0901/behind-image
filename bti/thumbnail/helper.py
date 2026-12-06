"""Validate the caption agent's output within its work folder."""
from __future__ import annotations

import argparse
from pathlib import Path

from bti.picks.auto.shapes import read_json_file

from .caption import CaptionError, headline_fields
from .inputs import document

OUT_FILE = "out/caption.json"


def check_answer(answer, lines, title):
    if not isinstance(answer, dict) or not isinstance(answer.get("text"), str):
        raise CaptionError("caption_invalid", "out/caption.json must contain a text field.")
    citations = answer.get("lines")
    if not isinstance(citations, list) or any(not isinstance(line, str) or line not in lines for line in citations):
        raise CaptionError("caption_line_unknown", "Use only line IDs from inputs/narration.json.")
    why = answer.get("why")
    candidates = answer.get("candidates")
    if (not isinstance(why, str) or not why.strip() or not isinstance(candidates, list)
            or any(not isinstance(c, dict) or not isinstance(c.get("text"), str) or not isinstance(c.get("struck"), str) for c in candidates)):
        raise CaptionError("caption_invalid", "Supply why and candidates in the requested format.")
    if answer["text"] == "":
        return {"text": ""}
    if not citations:
        raise CaptionError("caption_line_unknown", "Cite the narration lines that support these words.")
    if answer.get("key") is None or answer.get("break") is None:
        raise CaptionError("caption_invalid", "Supply the key and break for a nonempty headline.")
    return headline_fields(answer["text"], title, key=answer["key"], line_break=answer["break"])


def run_check(root):
    place = Path(root)
    answer, problem = read_json_file(place / OUT_FILE, OUT_FILE)
    if problem:
        raise CaptionError("caption_no_output", problem)
    narr = document(place / "inputs" / "narration.json")
    thumb = document(place / "inputs" / "thumbnail.json")
    if not narr.get("chapters") or "video_title" not in thumb:
        raise CaptionError("caption_invalid", "The caption workspace inputs are missing.")
    lines = {b["id"]: b["text"] for c in narr["chapters"] for b in c["lines"]}
    return {**check_answer(answer, lines, thumb["video_title"]), "why": answer["why"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check",))
    parser.parse_args(argv)
    try:
        run_check(Path.cwd())
    except CaptionError as exc:
        print(f"ERROR {exc}\n1 error(s)")
        return 1
    print("0 error(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
