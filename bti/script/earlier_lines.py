"""Read and compare bridges and outros from earlier projects."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import cold_open, store
from .. import textfold

HISTORY_LIMIT = 20
STOP_WORDS = cold_open._STOP_WORDS | frozenset("""
    again all along also am any back be been being below both but can come could did do does down each find
    get go had has have here how if just let lets let's look make may me might more must no not now of off
    one only other out over said say see shall she should so some take tell than then there they through
    today too up us very want was watch way we well went what when where which while who why will would you
""".split())


@dataclass(frozen=True)
class EarlierLines:
    project: str
    bridge: str = ""
    outro: str = ""
    ask: str = ""


def _load_entries(project_dir: Path, limit: int | None) -> list[EarlierLines]:
    """Read newest narration files first, opening outlines only to identify an outro's ask."""
    project_dir = Path(project_dir).resolve()
    candidates = []
    for file in project_dir.parent.glob("*/script/narration.json"):
        if file.parent.parent == project_dir:
            continue
        try:
            candidates.append((file.stat().st_mtime_ns, file))
        except OSError:
            continue
    result = []
    for _, file in sorted(candidates, reverse=True):
        previous = file.parent.parent
        try:
            n = store.read_object(file, "script")
            if n is None:
                continue
            narration = store.Narration.from_dict(n)
        except store.DocumentCorrupt:
            continue
        cold = cold_open.find_cold_open(narration, None)
        bridge = cold_open.bridge_sentence(cold) if cold else ""
        chapter = next((c for c in narration.chapters if c.role == "outro"), None)
        outro = " ".join(b.text.strip() for b in chapter.beats).strip() if chapter else ""
        if not (bridge or outro):
            continue
        ask = ""
        if outro:
            try:
                outline = store.load_outline(previous)
            except store.DocumentCorrupt:
                outline = None
            planned = outline.chapter(chapter.id) if outline else None
            match = re.search(r"\b(comment|subscribe)\b", planned.purpose, re.I) if planned else None
            ask = match[1].lower() if match else ""
        result.append(EarlierLines(previous.name, bridge, outro, ask))
        if limit is not None and len(result) == limit:
            break
    return result


def load(project_dir: Path) -> list[EarlierLines]:
    """Newest HISTORY_LIMIT eligible projects for prompt display."""
    return _load_entries(project_dir, HISTORY_LIMIT)


def load_history(project_dir: Path) -> list[EarlierLines]:
    """All eligible earlier projects for validator duplicate checks."""
    return _load_entries(project_dir, None)


def render(lines: list[EarlierLines]) -> str:
    if not lines:
        return ""
    rows = ["THE BRIDGES AND OUTROS OF EARLIER VIDEOS (never reuse their exact invitation or outro wording)"]
    for line in lines:
        rows.append(line.project)
        if line.bridge:
            rows.append(f"  Bridge: {line.bridge}")
        if line.outro:
            label = f"Outro ({line.ask})" if line.ask else "Outro"
            rows.append(f"  {label}: {line.outro}")
    return "\n".join(rows) + "\n"


def words(text: str) -> list[str]:
    return textfold.tokens(textfold.fold(text).replace("'", ""))


def repeated_bridge(text: str, history: list[EarlierLines]) -> str | None:
    """Return the project name if `text` matches an earlier project's closing invitation word-for-word after normalization."""
    tokens = tuple(words(text))
    if not tokens:
        return None
    for line in history:
        if line.bridge and tokens == tuple(words(line.bridge)):
            return line.project
    return None


def repeated_outro(text: str, history: list[EarlierLines]) -> str | None:
    """Check an outro against earlier bridges and outros for exact matches, repeated openings,
    distinctive three-word runs (at least two content words), or four-word content runs."""
    tokens = words(text)
    if not tokens:
        return None

    def runs3(seq):
        return {triple for triple in zip(seq, seq[1:], seq[2:]) if sum(w not in STOP_WORDS for w in triple) >= 2}

    def runs4(seq):
        return {quad for quad in zip(seq, seq[1:], seq[2:], seq[3:]) if any(w not in STOP_WORDS for w in quad)}

    current_tuple = tuple(tokens)
    current_r3 = runs3(tokens)
    current_r4 = runs4(tokens)
    latest = next((line for line in history if line.outro), None)
    if latest and len(tokens) >= 2 and tokens[:2] == words(latest.outro)[:2]:
        return latest.project
    for line in history:
        b_words = words(line.bridge)
        o_words = words(line.outro)
        if (o_words and current_tuple == tuple(o_words)) or (b_words and current_tuple == tuple(b_words)):
            return line.project
        if current_r3 & (runs3(b_words) | runs3(o_words)):
            return line.project
        if current_r4 & (runs4(b_words) | runs4(o_words)):
            return line.project
    return None


def repeated_from(text: str, role: str, history: list[EarlierLines]) -> str | None:
    if role == "bridge":
        return repeated_bridge(text, history)
    return repeated_outro(text, history)
