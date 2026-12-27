"""How easy a narration is on the ear: the years it says and the people it names (BRIEF-1 C.6).

A listener cannot scroll back. The Fortune Teller said 18 years (16 distinct, 6 of them earlier than the one before) and named nine people
besides the painter, six in its last four chapters; the owner could not follow it. These measures are reported on the narration page and in
the run log. Every video over the limits for years or named people gets a warning that never stops a run. Only case videos have a limit
on steps back in time.

The people count is a heuristic on the text alone (no model, no list of the story's people exists in the outline): a run of two or more
capitalized words that is not a place, an institution, an event or a title of a work, joined with its later mentions by surname, plus a single
capitalized word after "named", "called", "by" or a title such as "Sir". Measured on the material of BRIEF-1 it finds the nine people of the
Fortune Teller narration. Expect it to be off by one or two on other texts; it is a measure for the eye, not a gate.
"""
from __future__ import annotations

import re

YEAR_RE = re.compile(r"(?<![\w.,])(1[0-9]{3}|20[0-9]{2})(?![\w’'])(?!s\b)")
CASE_MAX_YEARS = 10          # years as numbers at most ten in any video
CASE_MAX_PEOPLE = 5          # BRIEF-1 C.1.5: at most five named people besides the painter
CASE_MAX_STEPS_BACK = 2      # BRIEF-1 F: at most two steps back in time
EAR_COUNTS = ("years_said", "years_distinct", "steps_back", "people_named")
EAR_LIMITS = {"years_said": CASE_MAX_YEARS, "people_named": CASE_MAX_PEOPLE}
CASE_LIMITS = {**EAR_LIMITS, "steps_back": CASE_MAX_STEPS_BACK}

# a name run holding one of these words is a place, an institution, an event or a work, not a person
_NOT_PERSON = frozenset("""
museum museums gallery galleries louvre prado uffizi metropolitan national royal academy institute university college school library archive archives
church cathedral abbey chapel basilica monastery convent palace castle house court courts council parliament senate
war wars battle revolution crusade peace treaty plague empire kingdom republic duchy county state states union city town
street road river sea ocean lake mountain mountains island islands bay valley north south east west eastern western northern southern
new york london paris rome venice florence madrid amsterdam berlin vienna lorraine france italy spain england germany netherlands flanders
bruges ghent antwerp brussels america europe africa asia america's god christ virgin child saint st madonna holy bible gospel
company bank society foundation trust exhibition fair biennale press times review journal magazine
portrait painting picture panel altarpiece triptych teller years year century centuries age ages thirty hundred thousand
january february march april may june july august september october november december
monday tuesday wednesday thursday friday saturday sunday
""".split())
_TITLES = frozenset({"sir", "lady", "lord", "king", "queen", "duke", "duchess", "prince", "princess", "pope", "emperor", "count", "countess",
                     "baron", "dr", "doctor", "professor", "father", "brother", "sister", "master", "mr", "mrs", "madame", "monsieur", "don", "dona"})
_NOT_PERSON_PHRASES = frozenset({"raking light"})
_PARTICLES = frozenset({"de", "da", "del", "della", "der", "di", "du", "la", "le", "van", "von", "ten", "ter", "den", "dos", "y", "al", "bin", "ibn"})
_CUES = frozenset({"named", "called", "by"})
_SIGNED = frozenset({"fecit", "pinxit", "pinx", "invenit", "inv", "faciebat"})  # a run after these is a signature inscription
_TOKEN = re.compile(r"[^\W\d_]+(?:[’'-][^\W\d_]+)*|[.!?;:]|\S")
_FUNCTION = frozenset({"the", "a", "an", "and", "of", "in", "on", "at", "to", "for", "with", "from", "this", "that", "these", "those", "his", "her",
                       "its", "their", "our", "my", "your", "it", "he", "she", "they", "we", "i", "you", "but", "so", "yet", "then", "if", "when",
                       "while", "after", "before", "once", "now", "here", "there", "both", "all", "one", "two", "three", "what", "who", "why",
                       "how", "where", "look", "and", "or", "not", "no", "as", "like", "just", "even", "still", "only", "every", "each"})


def years_said(text: str) -> list[int]:
    """The years spoken as numbers, in order ("1630", not "the 1630s" nor "1,600")."""
    return [int(m.group(1)) for m in YEAR_RE.finditer(text or "")]


def steps_back(years: list[int]) -> int:
    """How often a year said is earlier than the one said before it."""
    return sum(1 for a, b in zip(years, years[1:]) if b < a)


def _cap(token: str) -> bool:
    return token[:1].isupper() and not token.isupper() or (len(token) == 1 and token.isupper() and token not in ("I", "A"))


def _runs(text: str):
    """(tokens of a capitalized run, the word before it, whether it starts a sentence)."""
    tokens = _TOKEN.findall(text or "")
    i, before, start = 0, "", True
    while i < len(tokens):
        t = tokens[i]
        if _cap(t):
            j, run = i, []
            while j < len(tokens) and (_cap(tokens[j]) or (tokens[j].casefold() in _PARTICLES and j + 1 < len(tokens) and _cap(tokens[j + 1]))):
                run.append(tokens[j])
                j += 1
            yield run, before, start
            before, start, i = run[-1], False, j
            continue
        start = t in (".", "!", "?", ":", ";")
        before = t if t not in (".", "!", "?", ";", ":", ",") else before
        i += 1


def _clean(run: list[str]) -> list[str]:
    words = [re.sub(r"[’']s$", "", w) for w in run]
    while words and words[0].casefold() in _FUNCTION:
        words = words[1:]
    return words


def people_named(text: str, exclude: tuple[str, ...] = ()) -> list[str]:
    """The people the text names, each once by its fullest form, in order of first mention; `exclude` drops a name (the painter) and its surname."""
    people: list[str] = []
    surnames: dict[str, str] = {}
    banned = {str(name).split()[-1].casefold() for name in exclude if str(name).split()}  # the painter by surname only

    def add(words):
        key = " ".join(words)
        if not words or any(w.casefold() in banned for w in words if w.casefold() not in _PARTICLES and w.casefold() not in _TITLES):
            return
        last = words[-1].casefold()
        if last in surnames:
            return
        for w in words:
            if w.casefold() in surnames:
                return
        people.append(key)
        surnames[last] = key

    pending: list[tuple[list[str], str, bool]] = []
    for run, before, start in _runs(text):
        if run[0] == "The" or before.casefold() in _SIGNED:  # "The Fortune Teller", "The Louvre"; "fecit Luneuilla Lothar"
            continue
        words = _clean(run)
        if not words or any(w.casefold() in _NOT_PERSON for w in words):
            continue
        core = [w for w in words if w.casefold() not in _TITLES]
        if " ".join(w.casefold() for w in core) in _NOT_PERSON_PHRASES or " ".join(w.casefold() for w in words) in _NOT_PERSON_PHRASES:
            continue
        if len(core) >= 2 or (len(core) == 1 and len(words) >= 2):
            add(core if len(core) >= 2 else words)
        elif len(words) == 1:
            pending.append((words, before, start))
    for words, before, start in pending:
        w = words[0]
        if "-" in w and not w.split("-")[-1][:1].isupper():  # "Card-sharper", a title
            continue
        if w.casefold() in surnames or w.casefold() in banned:
            continue
        if before.casefold() in _CUES and not start:
            add(words)
    return people


def ear_measures(text: str, exclude: tuple[str, ...] = ()) -> dict:
    years = years_said(text)
    people = people_named(text, exclude)
    return {"years_said": len(years), "years_distinct": len(set(years)), "steps_back": steps_back(years),
            "years": years, "people_named": len(people), "people": people}
