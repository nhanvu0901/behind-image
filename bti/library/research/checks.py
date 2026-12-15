"""The checks of what the model sessions write (the same code runs as `./check` inside the work folder and in the job afterwards).

    look    out/look.json + out/picture.md      is it the whole work; nudity or gore; the crops to enlarge; what the picture shows
    gate    out/gate.json                        the four gate answers with the pages behind each yes; the plan of further searches
    write   out/text.md                          the research text: nine sections, every paragraph ending with its sources or EYE
    check   out/check.json                       the sentences to cut (quoted exactly) with the reason, and pages found wrong

Nothing here reads outside the folder it is given, and nothing is fetched or run.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTIONS = (
    (1, "THE WORK"), (2, "WHAT IS ON THE PICTURE"), (3, "WHO AND WHAT IT SHOWS"), (4, "THE PAINTER AT THAT TIME"), (5, "HOW IT WAS MADE"),
    (6, "WHAT HAPPENED TO IT"), (7, "WHAT IS DISPUTED"), (8, "LETTERS, DOCUMENTS AND TRUE STORIES"), (9, "WHAT COULD NOT BE FOUND"),
)
PICTURE_SECTION = 2
UNKNOWN_SECTION = 9
GATE_QUESTIONS = ("museum", "substantial", "stories", "picture")
CUT_KINDS = ("picture", "source", "version", "other")
KINDS = ("reading", "case", "event", "life", "making", "idea")
_HEADING = re.compile(r"^##\s*(\d)\.\s*(.+?)\s*$")
_CITE_END = re.compile(r"\[([^\[\]]+)\]\s*$")
_CITE_ID = re.compile(r"(P\d{2})§(\d+)$")
_CITE_ANY = re.compile(r"\[(?:\s*(?:P\d{2}§\d+|EYE)\s*,?)+\]")
MIN_LOOK_WORDS = 150
MAX_CROPS = 8


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    value: dict | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def text(self) -> str:
        lines = ["ERROR " + e for e in self.errors] + ["WARNING " + w for w in self.warnings]
        lines.append("%d error(s), %d warning(s)" % (len(self.errors), len(self.warnings)))
        return "\n".join(lines)

    def problems(self) -> str | None:
        return None if self.ok else self.text()


def words(text: str) -> int:
    return len(_CITE_ANY.sub(" ", str(text or "")).split())


def _yes_no(v) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("yes", "no"):
        return v.strip().lower() == "yes"
    return None


# ---------------------------------------------------------------------------------------------------------------- look
def check_look(obj, picture_md: str | None) -> Report:
    rep = Report()
    if not isinstance(obj, dict):
        rep.errors.append("out/look.json must be an object")
        return rep
    whole = _yes_no(obj.get("whole"))
    nude = _yes_no(obj.get("nudity_or_gore"))
    if whole is None:
        rep.errors.append('"whole" must be "yes" or "no": does the picture show the WHOLE work, with its edges?')
    if not str(obj.get("whole_why") or "").strip():
        rep.errors.append('"whole_why" must say in a sentence what shows it (the edges, the frame, a part missing)')
    if nude is None:
        rep.errors.append('"nudity_or_gore" must be "yes" or "no"')
    crops = obj.get("crops")
    boxes = []
    if not isinstance(crops, list) or not crops:
        rep.errors.append('"crops" must list 1 to %d parts to enlarge: {"box": [x0, y0, x1, y1] as fractions 0..1, "what": "..."}' % MAX_CROPS)
    else:
        for i, c in enumerate(crops[:MAX_CROPS], 1):
            box = c.get("box") if isinstance(c, dict) else None
            ok = isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box)
            if ok:
                x0, y0, x1, y1 = (float(v) for v in box)
                ok = 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 and (x1 - x0) * (y1 - y0) >= 0.005
            if not ok:
                rep.errors.append(f"crop {i}: \"box\" must be [x0, y0, x1, y1], fractions of the picture with x0 < x1 and y0 < y1, not a tiny speck")
                continue
            boxes.append({"box": [round(float(v), 4) for v in box], "what": str(c.get("what") or "")[:200]})
        if len(crops) > MAX_CROPS:
            rep.warnings.append(f"only the first {MAX_CROPS} crops are made")
    n = words(picture_md or "")
    if picture_md is None:
        rep.errors.append("out/picture.md is missing: write everything visible on the picture")
    elif n < MIN_LOOK_WORDS:
        rep.errors.append(f"out/picture.md has {n} words: describe everything visible (at least {MIN_LOOK_WORDS} words)")
    if rep.ok:
        rep.value = {"whole": whole, "whole_why": str(obj.get("whole_why")).strip()[:500], "nudity_or_gore": nude,
                     "nudity_why": str(obj.get("nudity_why") or "").strip()[:500], "crops": boxes, "words": n,
                     "cannot_make_out": [str(x)[:200] for x in (obj.get("cannot_make_out") or []) if isinstance(x, str)][:20]}
    return rep


# ---------------------------------------------------------------------------------------------------------------- gate
def check_gate(obj, ctx: dict) -> Report:
    """ctx: {"pages": {"P01": n_paragraphs}, "addresses": [allowed extract addresses], "max_queries": n, "max_extracts": n}."""
    rep = Report()
    if not isinstance(obj, dict):
        rep.errors.append("out/gate.json must be an object")
        return rep
    pages = ctx.get("pages") or {}
    answers = obj.get("answers")
    out_answers = {}
    if not isinstance(answers, dict):
        rep.errors.append('"answers" must hold the four questions: ' + ", ".join(GATE_QUESTIONS))
        answers = {}
    for q in GATE_QUESTIONS:
        a = answers.get(q)
        if not isinstance(a, dict):
            rep.errors.append(f'answers.{q} is missing: {{"yes": true or false, "why": "...", "pages": ["P01"]}}')
            continue
        yes = _yes_no(a.get("yes"))
        cited = [p for p in a.get("pages") or [] if isinstance(p, str)]
        if yes is None:
            rep.errors.append(f'answers.{q}.yes must be true or false')
            continue
        unknown = [p for p in cited if p not in pages]
        if unknown:
            rep.errors.append(f"answers.{q} cites pages that are not in pages/: {', '.join(unknown[:5])}")
        if yes and not cited:
            rep.errors.append(f"answers.{q} is yes: name the page or pages that make it yes")
        out_answers[q] = {"yes": yes, "why": str(a.get("why") or "")[:500], "pages": cited[:10]}
    queries = [" ".join(str(q).split()) for q in obj.get("queries") or [] if isinstance(q, str) and str(q).strip()]
    if len(queries) > int(ctx.get("max_queries", 4)):
        rep.errors.append(f'"queries" may hold at most {ctx.get("max_queries", 4)} searches')
    for q in queries:
        if not 3 <= len(q) <= 360:
            rep.errors.append(f"query too short or too long: {q[:60]!r}")
    allowed = set(ctx.get("addresses") or [])
    extracts = [str(u).strip().split("#", 1)[0].rstrip("/") for u in obj.get("extracts") or [] if isinstance(u, str) and u.strip()]
    if len(extracts) > int(ctx.get("max_extracts", 8)):
        rep.errors.append(f'"extracts" may hold at most {ctx.get("max_extracts", 8)} addresses')
    for u in extracts:
        if u not in allowed:
            rep.errors.append(f"extract address not found in any page you read (copy it exactly from a page): {u[:120]}")
    kind = obj.get("kind")
    if kind is not None and kind not in KINDS:
        rep.errors.append(f'"kind" must be one of {", ".join(KINDS)} or null')
    if rep.ok:
        rep.value = {"answers": out_answers, "yes": sum(1 for a in out_answers.values() if a["yes"]), "queries": queries,
                     "extracts": list(dict.fromkeys(extracts)),
                     "versions": [str(v)[:300] for v in obj.get("versions") or [] if isinstance(v, str)][:12],
                     "museum_site": str(obj.get("museum_site") or "").strip().lower()[:120] or None, "kind": kind,
                     "size": str(obj.get("size") or "").strip()[:120] or None}
    return rep


# ---------------------------------------------------------------------------------------------------------------- write
def split_sections(text: str) -> tuple[list[tuple[int, str, list[str]]], list[str]]:
    """[(number, heading, [paragraphs])] and the problems of the headings."""
    out: list[tuple[int, str, list[str]]] = []
    problems = []
    cur = None
    buf: list[str] = []

    def flush():
        if cur is not None:
            paras = [p.strip() for p in re.split(r"\n\s*\n", "\n".join(buf)) if p.strip()]
            out.append((cur[0], cur[1], paras))

    for line in str(text or "").splitlines():
        m = _HEADING.match(line)
        if m:
            flush()
            cur, buf = (int(m.group(1)), m.group(2).strip()), []
        elif line.startswith("#") and not line.startswith("##"):
            continue                                    # a title line above the sections
        else:
            buf.append(line)
    flush()
    numbers = [n for n, _, _ in out]
    if numbers != [n for n, _ in SECTIONS]:
        problems.append("the text must have the nine sections in order, each a line '## N. HEADING': "
                        + "; ".join(f"## {n}. {h}" for n, h in SECTIONS))
    return out, problems


def citations(paragraph: str) -> list[str] | None:
    """The ids a paragraph ends with (`P03§12`, `EYE`), or None when it does not end with them."""
    m = _CITE_END.search(paragraph)
    if not m:
        return None
    ids = [x.strip() for x in m.group(1).split(",") if x.strip()]
    if not ids or not all(x == "EYE" or _CITE_ID.match(x) for x in ids):
        return None
    return ids


def check_text(text: str | None, ctx: dict) -> Report:
    """ctx: {"pages": {"P01": n_paragraphs}, "min_words", "max_words", "min_picture_words"}."""
    rep = Report()
    if text is None or not text.strip():
        rep.errors.append("out/text.md is missing or empty")
        return rep
    sections, problems = split_sections(text)
    rep.errors += problems
    pages = ctx.get("pages") or {}
    cited_pages: set[str] = set()
    picture_words = 0
    for n, heading, paras in sections:
        if not paras and n != UNKNOWN_SECTION:
            rep.warnings.append(f"section {n} ({heading}) is empty")
        for i, p in enumerate(paras, 1):
            ids = citations(p)
            if ids is None:
                if n == UNKNOWN_SECTION:
                    continue
                rep.errors.append(f"section {n}, paragraph {i} does not end with its sources, like [P03§12, P07§2] or [EYE]: "
                                  f"\"{p[-80:]}\"")
                continue
            for x in ids:
                m = _CITE_ID.match(x)
                if m:
                    pid, num = m.group(1), int(m.group(2))
                    if pid not in pages:
                        rep.errors.append(f"section {n}, paragraph {i} cites {x}: there is no page {pid}")
                    elif not 1 <= num <= int(pages[pid]):
                        rep.errors.append(f"section {n}, paragraph {i} cites {x}: {pid} has paragraphs §1 to §{pages[pid]}")
                    else:
                        cited_pages.add(pid)
            if n == PICTURE_SECTION:
                picture_words += words(p)
    total = words(text)
    if total < int(ctx.get("min_words", 2500)):
        rep.warnings.append(f"{total} words: under {ctx.get('min_words', 2500)} (never pad: say in section 9 what could not be found)")
    if total > int(ctx.get("max_words", 4000)):
        rep.warnings.append(f"{total} words: over {ctx.get('max_words', 4000)}")
    if picture_words < int(ctx.get("min_picture_words", 1500)):
        rep.warnings.append(f"section 2 has {picture_words} words about the picture: under {ctx.get('min_picture_words', 1500)}")
    if rep.ok:
        rep.value = {"words": total, "picture_words": picture_words, "cited_pages": sorted(cited_pages)}
    return rep


# ---------------------------------------------------------------------------------------------------------------- check
def check_cuts(obj, text: str) -> Report:
    rep = Report()
    if not isinstance(obj, dict):
        rep.errors.append("out/check.json must be an object")
        return rep
    cuts = obj.get("cuts")
    if not isinstance(cuts, list):
        rep.errors.append('"cuts" must be a list (empty when nothing fails): {"sentence": "<copied exactly>", "why": "...", "kind": "picture"}')
        cuts = []
    out = []
    for i, c in enumerate(cuts, 1):
        if not isinstance(c, dict):
            rep.errors.append(f"cut {i} must be an object")
            continue
        s = str(c.get("sentence") or "").strip()
        kind = c.get("kind") or "other"
        if len(s.split()) < 3:
            rep.errors.append(f"cut {i}: copy the whole sentence to cut (at least three words)")
        elif text.count(s) != 1:
            rep.errors.append(f"cut {i}: the sentence must appear exactly once in inputs/text.md, copied character for character: {s[:80]!r}")
        if kind not in CUT_KINDS:
            rep.errors.append(f"cut {i}: \"kind\" must be one of {', '.join(CUT_KINDS)}")
        if not str(c.get("why") or "").strip():
            rep.errors.append(f"cut {i}: say why it fails")
        out.append({"sentence": s, "why": str(c.get("why") or "").strip()[:500], "kind": kind})
    wrong = []
    for w in obj.get("wrong_pages") or []:
        if isinstance(w, dict) and re.fullmatch(r"P\d{2}", str(w.get("page") or "")):
            wrong.append({"page": w["page"], "why": str(w.get("why") or "")[:300]})
    if rep.ok:
        rep.value = {"cuts": out, "wrong_pages": wrong, "notes": str(obj.get("notes") or "")[:2000]}
    return rep


def apply_cuts(text: str, cuts: list[dict]) -> str:
    """The text without the cut sentences. A paragraph left with nothing but its sources goes; nothing is rewritten."""
    for c in cuts:
        text = text.replace(c["sentence"], "", 1)
    out = []
    for block in re.split(r"(\n\s*\n)", text):
        if block.strip() and not _HEADING.match(block.strip()) and not _CITE_ANY.sub("", block).strip():
            continue
        out.append(re.sub(r"[ \t]{2,}", " ", block).replace(" ]", "]").replace(" .", "."))
    joined = "".join(out)
    return re.sub(r"\n{3,}", "\n\n", joined).strip() + "\n"
