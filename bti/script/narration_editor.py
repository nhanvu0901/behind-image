"""One whole-script edit proposal. No provider or project writes in this module."""
from __future__ import annotations

import copy
import json
import re
from collections import Counter

from . import cold_open, context_check, endcard, ops, prompting, reader, validate
from .stats import MAX_SENTENCE_WORDS, count_words, sentence_profile, sentences
from .store import Narration, Outline

SYSTEM = "Edit spoken English for Raking Light. Return only the requested JSON object."
_QUOTES = re.compile(r'''"[^"]*"|“[^”]*”|«[^»]*»|(?<!\w)['‘](?:[^'’]|(?<=\w)['’](?=\w))*['’](?!\w)''')
_NUMBERS = re.compile(r"\d+(?:[.,]\d+)*")
_QUALIFIERS = re.compile(r"\b(?:probably|likely|possibly|perhaps|may|might|could|would|if)\b")
_QUALIFIER_BUCKET = {
    "if": "if",
    "would": "would",
    "probably": "likely",
    "likely": "likely",
    "possibly": "possibility",
    "perhaps": "possibility",
    "may": "possibility",
    "might": "possibility",
    "could": "possibility",
}
# These warnings would compromise the story even though a manual save permits them.
_GUARDED = {
    "source_talk", "source_author_named", "attribution_phrase", "instruction_echo",
    "return_same_words", "sentence_repeated", "ground_told_again", "spoken_chars",
    "i_without_view", "i_in_ground", "closing_last_not_view", "close_on_do_not_use",
    "answer_too_long", "closing_too_long", "ending_too_long", "beat_too_long",
}


def protected_beats(n: Narration, outline: Outline, want: set[str]) -> dict[str, str]:
    protected = {}
    cold = cold_open.find_cold_open(n, outline)
    if cold:
        for beat, _ in cold_open.opening_sentences(cold)[-2:]:
            protected[beat.id] = "protected question/bridge"
    for chapter in n.chapters:
        for beat in chapter.beats:
            if chapter.role == "outro":
                protected[beat.id] = "protected outro"
            if chapter.id not in want:
                protected[beat.id] = "out of scope"
            if beat.locked:
                protected[beat.id] = "locked"
    return protected


def _rhythm(n: Narration) -> dict:
    beats = [b for c in n.chapters for b in c.beats]
    profile = sentence_profile([b.text for b in beats])
    longest = profile["max_run_over_8"]
    run = 0
    spans = []
    for b in beats:
        for sentence in sentences(b.text):
            if count_words(sentence) <= 8:
                run = 0
                continue
            if run == 0:
                start = b.id
            run += 1
            if run == longest:
                spans.append((start, b.id))
    return {"max_run_over_8": longest, "longest_runs": spans, "share_short_8": profile["share_short_8"],
            "max": profile["max"], "median": profile["median"]}


def build_prompt(n: Narration, outline: Outline, want: set[str], issues: list[dict], *, card=None, kind="", notes="") -> str:
    protected = protected_beats(n, outline, want)
    lines = []
    number = 0
    for c in n.chapters:
        oc = outline.chapter(c.id)
        lines.append(f"{c.role} {prompting.task_line(outline, oc)}" if oc else f"{c.id} {c.role} {c.title}")
        for b in c.beats:
            number += 1
            lines.append(f"[{number}] {b.id} {protected.get(b.id, 'editable')} | facts: {', '.join(b.facts) or 'none'}"
                         f" | show: {'; '.join(b.show)}\n{b.text}")
    plan = [f"Question: {outline.thesis}", *prompting.outline_kind_lines(outline)]
    if kind and not outline.kind:
        plan.append(f"KIND: {kind}")
    plan += [f"{c.id} ({', '.join(c.facts)}): {c.purpose}" for c in outline.chapters]
    plan.append(f"Answer chapter: {prompting.answer_id(outline)}. Turn: {validate._steps_turn(outline)[0]}")
    if card:
        plan.append(endcard.render_for_narration(card, outline.thesis, *endcard.answer_and_closing(outline)))
    if notes:
        plan.append(notes)
    findings = [json.dumps(_rhythm(n))]
    for issue in issues:
        code = issue["code"]
        if issue.get("level") == "info" or code.startswith("reader_"):
            continue
        where = ",".join(issue.get("beats") or [issue.get("beat") or issue.get("chapter") or "script"])
        # Never forward the old style quotas as instructions.
        detail = "" if code in {"softener_density", "softener_stack", "i_too_few", "view_form_repeated",
                                 "too_many_things", "beats_too_thin"} else issue["message"]
        if code in {"sentence_repeated", "return_same_words"}:
            detail = issue["words"]
        findings.append(f"{where} {code} {detail}".strip())
    return prompting._fill(prompting._read("narration_editor.md"), {
        **prompting.number_placeholders(), "NARRATION": "\n".join(lines), "PLAN": "\n".join(plan),
        "FACTS": context_check.render_facts_for_context(outline), "FINDINGS": "\n".join(findings),
    })


def parse(text: str) -> dict:
    """Refuse a malformed envelope. Bad individual ops are isolated during application."""
    data = json.loads(text)
    if not isinstance(data, dict) or set(data) != {"ops", "unresolved", "review"}:
        raise ValueError("expected an editor response")
    review = data["review"]
    if (not isinstance(data["ops"], list) or not isinstance(data["unresolved"], list)
            or not isinstance(review, dict) or type(review.get("follows")) is not bool
            or not isinstance(review.get("missing"), str) or not isinstance(review.get("lost"), list)):
        raise ValueError("invalid editor review")
    return data


def _risks(issues: list[dict]) -> Counter:
    risks = Counter()
    for i in issues:
        code = i["code"]
        if i.get("level") != "error" and code not in _GUARDED and not code.startswith("cold_open_"):
            continue
        key = (code, i.get("chapter"), i.get("beat"), tuple(i.get("beats", [])))
        if code in {"sentence_repeated", "return_same_words"}:
            # A shorter remnant of an existing overlap is not a new repetition.
            words = i["words"].split()
            for j in range(max(1, len(words) - 3)):
                risks[key + (tuple(words[j:j+4]),)] = 1
        else:
            risks[key + (tuple(i.get("found", [])), tuple(i.get("names", [])))] += 1
    return risks


def _check_text(before: str, after: str) -> None:
    if not count_words(after) or not after.isprintable():
        raise ValueError("expected one nonempty spoken paragraph")
    if _QUOTES.findall(before) != _QUOTES.findall(after):
        raise ValueError("direct quotation changed")
    if Counter(_NUMBERS.findall(before)) != Counter(_NUMBERS.findall(after)):
        raise ValueError("number changed")
    # A word count cannot prove scope, but an edit must never silently remove
    # an explicit qualification or transfer one from a quotation into prose.
    prose_before, prose_after = (_QUOTES.sub("", text) for text in (before, after))
    before_q = Counter(_QUALIFIER_BUCKET[w] for w in _QUALIFIERS.findall(prose_before.lower()))
    after_q = Counter(_QUALIFIER_BUCKET[w] for w in _QUALIFIERS.findall(prose_after.lower()))
    if before_q["if"] != after_q["if"] or before_q["would"] != after_q["would"]:
        raise ValueError("certainty marker changed")
    sent_drop = max(0, len(sentences(before)) - len(sentences(after)))
    for group in ("likely", "possibility"):
        b_count, a_count = before_q[group], after_q[group]
        if b_count == 0:
            ok = a_count == 0
        else:
            ok = a_count >= 1 and (a_count == b_count or (a_count < b_count and b_count - a_count <= sent_drop))
        if not ok:
            raise ValueError("certainty marker changed")
    if cold_open._INSCRIPTION_QUOTE.findall(prose_before) != cold_open._INSCRIPTION_QUOTE.findall(prose_after):
        raise ValueError("inscription changed")
    if len(sentences(after)) > max(3, len(sentences(before))):
        raise ValueError("too many sentences in one beat")

    def long(text):
        return Counter(s for s in sentences(text) if count_words(s) > MAX_SENTENCE_WORDS)
    if long(after) - long(before):
        raise ValueError("new or changed overlong sentence")


def _structure(n):
    return [(c.id, c.role, c.title, c.card, [(b.id, b.facts, b.show, b.locked, b.note) for b in c.beats])
            for c in n.chapters]


def apply(n: Narration, outline: Outline, want: set[str], proposal: dict, *, brief=None, card=None,
          baseline=None) -> tuple[Narration, dict, dict]:
    """Try independent patches against the original revision, keeping only safe changes."""
    candidate = copy.deepcopy(n)
    protected = protected_beats(n, outline, want)
    original = {b.id: b.text for c in n.chapters for b in c.beats}

    def risks(doc):
        return _risks(validate.validate_narration(doc, outline, brief=brief, card=card))

    initial = current = _risks(baseline) if baseline is not None else risks(n)
    unresolved = list(proposal["unresolved"])
    accepted = []
    for index, patch in enumerate(proposal["ops"]):
        try:
            if (not isinstance(patch, dict) or set(patch) != {"op", "beat", "old", "new"}
                    or patch["op"] != "replace_text" or not all(isinstance(v, str) for v in patch.values())):
                raise ValueError("invalid replace_text")
            bid, old, new = patch["beat"], patch["old"], patch["new"]
            if bid in protected:
                raise ValueError(protected[bid])
            source = original.get(bid, "")
            if not old.strip() or old not in source or source.find(old) != source.rfind(old):
                raise ValueError("old must match exactly once in the original beat")
            trial = copy.deepcopy(candidate)
            change = ops.replace_text(trial, bid, old, new)
            if change["before"] == change["after"]:
                continue
            if "—" in _QUOTES.sub("", new):
                raise ValueError("new em dash")
            _check_text(change["before"], change["after"])
            if _structure(trial) != _structure(n):
                raise ValueError("structure changed")
            updated = risks(trial)
            if added := updated - current:
                raise ValueError(next(iter(added))[0])
        except (ValueError, ops.OpError) as error:
            unresolved.append({"index": index, "beat": patch.get("beat") if isinstance(patch, dict) else None,
                               "reason": str(error)})
            continue
        candidate, current = trial, updated
        accepted.append(patch)

    if accepted and (_structure(candidate) != _structure(n) or risks(candidate) - initial):
        candidate, accepted = copy.deepcopy(n), []
        unresolved.append("Final integrity check failed")
    rev = candidate.rev()
    raw = proposal["review"]
    answer = reader.parse_reader(json.dumps(raw), candidate)
    # Legacy 'rewritten' relaxes missing-fact warnings. Text-only patches never earn that exemption.
    review = {"rev": rev, "answer": answer, "ops": accepted, "unresolved": unresolved}
    context = context_check.parse_context_check(json.dumps(raw.get("context") or {"needed": False}), candidate)
    record = {"rev": rev, "answer": context}
    if context["needed"]:
        chapter = candidate.chapter(context["chapter"])
        if any(p["beat"] == b.id and context["explain"] in p["new"] and context["explain"] in b.text
               for b in chapter.beats for p in accepted):
            record.update(rewritten=chapter.id, rev_after=rev)
    return candidate, review, record
