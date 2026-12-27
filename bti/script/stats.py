"""Word counts, estimated minutes, per-chapter budgets, sentence-length profile."""
from __future__ import annotations

import re
import statistics

from .limits import MAX_SENTENCE_WORDS
from .measures import ear_measures, people_named
from .store import Narration, Outline

WPS_DEFAULT = 2.41          # words per second, measured for this voice

# style targets for the sentence profile. They follow the writer's prompt (prompts/rules_voice.md, rule 4: "most sentences 10 to 20 words",
# and LONG, THEN SHORT: aim for rhythmic variety with short beats of two to eight words breaking up longer explanations). The longest
# sentence is not a target: it is the limit above, and every sentence over it is a `long_sentence` warning of its line.
STYLE_TARGETS = {"median": (10, 20), "max": MAX_SENTENCE_WORDS, "share_under_4_max": 0.10}

_ABBREV = {"mr", "mrs", "ms", "dr", "st", "vs", "c", "no", "vol", "fig", "ca", "jr", "sr", "prof", "e.g", "i.e"}
_SPLIT = re.compile(r"(?<=[.!?])[\"”’')\]]*\s+(?=[\"“‘'(\[]*[A-Z0-9])")


def count_words(text: str) -> int:
    return sum(1 for t in text.split() if re.search(r"\w", t))


def minutes(words: int, wps: float = WPS_DEFAULT) -> float:
    return round(words / wps / 60.0, 2) if wps > 0 else 0.0


def sentences(text: str) -> list[str]:
    parts, buf = [], ""
    for chunk in _SPLIT.split(text.strip()):
        buf = (buf + " " + chunk).strip() if buf else chunk
        last = re.sub(r"[^\w.]", "", buf.split()[-1]).rstrip(".").lower() if buf.split() else ""
        if last in _ABBREV and buf.rstrip().endswith("."):
            continue
        parts.append(buf)
        buf = ""
    if buf:
        parts.append(buf)
    return [p for p in parts if count_words(p)]


def _pct(sorted_vals: list[int], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def sentence_profile(texts: list[str]) -> dict:
    all_sents = [s for t in texts for s in sentences(t)]
    raw_lens = [count_words(s) for s in all_sents]
    lens = sorted(raw_lens)
    n = len(lens)
    over_key = f"share_over_{MAX_SENTENCE_WORDS}"
    if not n:
        return {"sentences": 0, "median": 0, "mean": 0, "p90": 0, "max": 0, over_key: 0.0,
                "share_under_4": 0.0, "share_short_8": 0.0, "share_long_20": 0.0, "max_run_over_8": 0, "questions": 0,
                "targets": STYLE_TARGETS, "notes": []}
    max_run = cur = 0
    for w in raw_lens:
        if w > 8:
            cur += 1
            if cur > max_run:
                max_run = cur
        else:
            cur = 0
    questions = sum(1 for s in all_sents if s.rstrip("\"'”’)]").endswith("?"))
    prof = {"sentences": n, "median": statistics.median(lens), "mean": round(sum(lens) / n, 1),
            "p90": round(_pct(lens, 0.9), 1), "max": lens[-1],
            over_key: round(sum(1 for x in lens if x > MAX_SENTENCE_WORDS) / n, 3),
            "share_under_4": round(sum(1 for x in lens if x < 4) / n, 3),
            "share_short_8": round(sum(1 for x in lens if x <= 8) / n, 3),
            "share_long_20": round(sum(1 for x in lens if x >= 20) / n, 3),
            "max_run_over_8": max_run,
            "questions": questions,
            "targets": STYLE_TARGETS}
    t, notes = STYLE_TARGETS, []
    if not (t["median"][0] <= prof["median"] <= t["median"][1]):
        notes.append(f"median sentence length {prof['median']} words is outside {t['median'][0]}-{t['median'][1]}")
    if prof[over_key] > 0:
        notes.append(f"{prof[over_key]:.0%} of the sentences are longer than {MAX_SENTENCE_WORDS} words (the limit; each one is a warning of its line)")
    if prof["share_under_4"] > t["share_under_4_max"]:
        notes.append(f"{prof['share_under_4']:.0%} of the sentences are shorter than 4 words (target {t['share_under_4_max']:.0%} at most)")
    if n >= 8 and prof["max"] - lens[0] < 6:
        notes.append("the sentences are almost all the same length; vary short and long")
    if n >= 12 and prof["max_run_over_8"] >= 12:
        notes.append(f"{prof['max_run_over_8']} sentences in a row are longer than 8 words; break long stretches with shorter beats")
    if n >= 12 and prof["share_long_20"] > 0.30:
        notes.append(f"{prof['share_long_20']:.0%} of the sentences are 20 words or longer; split dense multi-clause sentences")
    prof["notes"] = notes
    return prof


def narration_stats(n: Narration, outline: Outline | None = None, wps: float = WPS_DEFAULT, *, painter: str = "") -> dict:
    chapters, total = [], 0
    for c in n.chapters:
        w = sum(count_words(b.text) for b in c.beats)
        total += w
        oc = outline.chapter(c.id) if outline else None
        budget = oc.word_budget if oc else 0
        chapters.append({"id": c.id, "title": c.title, "role": c.role, "beats": len(c.beats), "words": w,
                         "minutes": minutes(w, wps), "budget": budget,
                         "ratio": round(w / budget, 3) if budget else None})
    target = outline.budget_total if outline else 0
    texts = [b.text for c in n.chapters for b in c.beats]
    spoken = "\n".join(texts)
    from . import cold_open
    cold = cold_open.find_cold_open(n, outline)
    opening = cold_open.opening_sentences(cold) if cold is not None else []
    bridge_at = cold_open.bridge_index([s for _, s in opening])
    bridge_beat, bridge_text = opening[bridge_at] if bridge_at is not None else (None, "")
    if bridge_beat is not None and bridge_text:
        people_parts = []
        for c in n.chapters:
            for b in c.beats:
                if b is bridge_beat:
                    kept = [s for s in sentences(b.text) if s != bridge_text]
                    if kept:
                        people_parts.append(" ".join(kept))
                else:
                    people_parts.append(b.text)
        ear = ear_measures(spoken, (painter,))
        people = people_named("\n".join(people_parts), (painter,))
        ear["people"] = people
        ear["people_named"] = len(people)
    else:
        ear = ear_measures(spoken, (painter,))
    softeners, ledger = voice_counts(spoken)
    return {"words": total, "minutes": minutes(total, wps), "wps": wps, "beats": sum(len(c.beats) for c in n.chapters),
            "target_words": target, "target_minutes": minutes(target, wps), "target_ratio": round(total / target, 3) if target else None,
            "chapters": chapters, "softeners_per_1000": round(1000 * softeners / total, 1) if total else 0, "ledger_words": ledger,
            "sentence_profile": sentence_profile(texts), "ear": ear}

# narrcheck: one vocabulary for the counters and the warnings.
SOFTENERS = frozenset('probably could may might seems seem seemed perhaps maybe possibly possible likely unlikely suggests suggest suggested apparent apparently presumably uncertain uncertainty'.split())
LEDGER_RE = re.compile(
    r"\b(?:the\s+(?:evidence|verdict|scales\s+tip(?:ped)?)|on\s+balance|in\s+our\s+view"
    r"|(?:weigh(?:s|ed|ing)?|lean(?:s|ed|ing|t)?|sid(?:e[sd]?|ing)"
    r"|tip(?:s|ped|ping)?(?:\s+the\s+(?:scales?|balance))?)"
    r"\s+(?:towards?|against|in\s+favou?r\s+of|(?:the\s+(?:other|same)|both)\s+ways?)"
    r"|sid(?:e[sd]?|ing)\s+with\s+(?:the|a|an)\s+(?:(?:first|second|other)\s+)?(?:reading|interpretation))\b",
    re.I,
)
WORD_RE = re.compile(r"\b[\w]+(?:['’][\w]+)?\b")
_MAY_DATE_AFTER = re.compile(r"^(?:\d{1,2}(?:st|nd|rd|th)?\b|\d{4}\b)")
_MAY_MONTH_BEFORE = re.compile(r"\b(?:in|on|by|until|till|since|from|before|after|of|during|early|late|mid|next|last|this|that)\s*$", re.I)


def _is_month_may(text: str, match: re.Match) -> bool:
    if match.group(0) != "May":
        return False
    after = text[match.end():].lstrip()
    if _MAY_DATE_AFTER.match(after):
        return True
    before = text[:match.start()].rstrip()
    if _MAY_MONTH_BEFORE.search(before):
        return True
    if before and before[-1] not in ".!?\"“‘'(\n":
        return True
    return False


def voice_counts(text: str) -> tuple[int, int]:
    soft = sum(1 for m in WORD_RE.finditer(text) if m.group(0).lower() in SOFTENERS and not _is_month_may(text, m))
    return soft, len(LEDGER_RE.findall(text))
