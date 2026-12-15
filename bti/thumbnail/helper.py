"""Validate the thumbnail prompt JSON in the agent's work folder."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from bti.picks.auto.shapes import read_json_file
from bti.title.check import VIETNAMESE, _is_emoji, content_words

OUT_FILE = "out/thumbnail_prompt.json"
MIN_WORDS, MAX_WORDS, MAX_CHARS = 3, 6, 44                                  # the headline: set large, on two lines, one key word larger
KICKER_MIN_WORDS, KICKER_MAX_WORDS, KICKER_MAX_CHARS = 2, 6, 40             # the kicker: a small second text beside it (a date, a place, a name, a number); optional
PROMPT_MIN_WORDS, PROMPT_MAX_WORDS = 90, 220
WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*")
BAIT = re.compile(r"\b(?:shocking|secret|hidden truth|you won['’]t believe|explained)\b", re.I)
TEXT_FIELDS = ("detail", "detail_words", "headline", "key", "prompt", "why")
OPTIONAL_TEXT_FIELDS = ("kicker",)                                          # missing or "" = none
QUOTES = (('"', '"'), ("“", "”"))


class PromptError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def check_answer(answer, lines: dict, thumbnail: dict) -> dict:
    def invalid(message):
        return PromptError("thumbnail_prompt_invalid", message)

    if not isinstance(answer, dict) or any(not isinstance(answer.get(k), str) for k in TEXT_FIELDS):
        raise invalid("Supply detail, detail_words, headline, key, prompt and why as text.")
    if any(not isinstance(answer.get(k, ""), str) for k in OPTIONAL_TEXT_FIELDS):
        raise invalid("Supply kicker as text, or leave it empty.")
    clean = {k: answer[k].strip() for k in TEXT_FIELDS}
    clean.update({k: answer.get(k, "").strip() for k in OPTIONAL_TEXT_FIELDS})
    if clean["detail"] not in {r["name"] for r in thumbnail["regions"]} or not clean["detail_words"]:
        raise invalid("Use a named region from inputs/thumbnail.json and describe its location.")
    if not VIETNAMESE.search(clean["why"]):
        raise invalid("Give the reason in Vietnamese.")
    citations = answer.get("lines")
    if not isinstance(citations, list) or any(not isinstance(line, str) or line not in lines for line in citations):
        raise invalid("Use only line IDs from inputs/narration.json.")

    headline, key, kicker, prompt = clean["headline"], clean["key"], clean["kicker"], clean["prompt"]
    title = thumbnail["youtube_title"]

    def numbers(text):
        return set(re.findall(r"\d+", text))

    def quoted(text):
        return any(f"{left}{text}{right}" in prompt for left, right in QUOTES)

    if headline:
        if not citations:
            raise invalid("Cite the narration lines that support the headline.")
        tokens = [w.casefold() for w in WORD.findall(headline)]
        if (len(headline.splitlines()) != 1 or len(headline) > MAX_CHARS
                or not MIN_WORDS <= len(tokens) <= MAX_WORDS):
            raise invalid(f"Use one line with {MIN_WORDS} to {MAX_WORDS} words and at most {MAX_CHARS} characters.")
        if BAIT.search(headline) or "!" in headline or any(_is_emoji(ch) for ch in headline):
            raise invalid("Use a headline without bait, exclamation marks or emoji.")
        if content_words(headline) & content_words(title) or numbers(headline) & numbers(title):
            raise invalid("Use headline content words that do not appear in the chosen YouTube title.")
        if key.casefold() not in tokens:
            raise invalid("Make key one word of the headline.")
        cited = " ".join(lines[line] for line in citations)
        if numbers(headline) - numbers(cited):
            raise invalid("Use only numbers supported by the cited narration lines.")
        if not quoted(headline):
            raise invalid("Quote the headline exactly in the prompt.")
        if kicker:                                                              # a second fact beside the headline: the headline's own rules, and never the headline again
            words = WORD.findall(kicker)
            if (len(kicker.splitlines()) != 1 or len(kicker) > KICKER_MAX_CHARS
                    or not KICKER_MIN_WORDS <= len(words) <= KICKER_MAX_WORDS):
                raise invalid(f"Use one line with {KICKER_MIN_WORDS} to {KICKER_MAX_WORDS} words and at most {KICKER_MAX_CHARS} characters for the kicker, or leave it empty.")
            if BAIT.search(kicker) or "!" in kicker or any(_is_emoji(ch) for ch in kicker):
                raise invalid("Use a kicker without bait, exclamation marks or emoji.")
            if content_words(kicker) & content_words(title) or numbers(kicker) & numbers(title):
                raise invalid("Use kicker content words that do not appear in the chosen YouTube title.")
            if content_words(kicker) & content_words(headline) or numbers(kicker) & numbers(headline):
                raise invalid("Give the kicker a fact the headline lacks: no content word or number of the headline again.")
            if numbers(kicker) - numbers(cited):
                raise invalid("Use only kicker numbers supported by the cited narration lines.")
            if not quoted(kicker):
                raise invalid("Quote the kicker exactly in the prompt.")
    elif key:
        raise invalid("Leave key empty when there is no headline.")
    elif kicker:
        raise invalid("Leave kicker empty when there is no headline.")

    if " ".join(clean["detail_words"].casefold().split()) not in " ".join(prompt.casefold().split()):
        raise invalid("Describe the chosen detail in the prompt using detail_words.")
    if not PROMPT_MIN_WORDS <= len(prompt.split()) <= PROMPT_MAX_WORDS:
        raise invalid(f"Use {PROMPT_MIN_WORDS} to {PROMPT_MAX_WORDS} words for the prompt.")
    if not re.search(r"\battach\b", prompt.splitlines()[0], re.I):
        raise invalid("Ask the owner to attach a photograph on the first line.")
    if not re.search(r"\b1280\s*[x×]\s*720\b", prompt, re.I) or not re.search(r"\b16\s*:\s*9\b", prompt):
        raise invalid("Specify 1280 x 720 pixels and a 16:9 aspect ratio.")
    return {**clean, "lines": citations}


def run_check(root: Path) -> dict:
    answer, problem = read_json_file(root / OUT_FILE, OUT_FILE)
    if problem:
        raise PromptError("thumbnail_prompt_no_output", problem)
    narr, problem = read_json_file(root / "inputs" / "narration.json", "inputs/narration.json")
    thumb, thumb_problem = read_json_file(root / "inputs" / "thumbnail.json", "inputs/thumbnail.json")
    if problem or thumb_problem:
        raise PromptError("thumbnail_prompt_invalid", problem or thumb_problem)
    try:
        lines = {b["id"]: b["text"] for c in narr["chapters"] for b in c["lines"]}
        return check_answer(answer, lines, thumb)
    except (KeyError, TypeError) as exc:
        raise PromptError("thumbnail_prompt_invalid", "The workspace inputs have the wrong shape.") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check",))
    parser.parse_args(argv)
    try:
        run_check(Path.cwd())
    except PromptError as exc:
        print(f"ERROR {exc}\n1 error(s)")
        return 1
    print("0 error(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
