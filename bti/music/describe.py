"""Describe known music works in the local catalogue and hide duplicate recordings."""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from bti.textfold import norm
from . import library


_KEYBOARDS = {"keyboard", "harpsichord", "piano"}
_EXCLUDED_FORCES = {"bassoon", "brass", "choir", "choral", "clarinet", "flute", "oboe", "organ",
                    "saxophone", "trombone", "trumpet", "tuba", "vocal", "voice", "wind", "winds", "woodwinds"}
_ORCHESTRAL = {"orchestra", "orchestral", "orchestrated", "orchestration"}


@lru_cache(maxsize=1)
def _works():
    table = json.loads(Path(__file__).with_name("characters.json").read_text(encoding="utf-8"))
    return {composer: {key: (row, [re.compile(r"(?<!\w)(?:" + pattern + r")(?!\w)")
                                  for pattern in (re.escape(key), *row.get("patterns", []))])
                       for key, row in works.items()} for composer, works in table.items()}


def work_description(composer, title):
    """Return a canonical (composer, work) and its description, if the title is recognizable."""
    title = norm(title)
    composers = _works()
    known = set(norm(composer).split()) & composers.keys()
    if not known:
        known = set(title.split()) & composers.keys()
    candidates = []
    for name in sorted(known or composers):
        for key, (row, patterns) in composers[name].items():
            match_length = max((len(match[0]) for pattern in patterns if (match := pattern.search(title))), default=0)
            if match_length:
                candidates.append(((key == title, match_length), (name, key), row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    best, key, row = candidates[0]
    if len(candidates) > 1 and best == candidates[1][0]:
        return None
    return key, row


def recording_description(row):
    found = work_description(row.get("composer"), row.get("title"))
    if found is None:
        return None
    key, details = found
    forces = details["forces"]
    title = set(norm(row.get("title")).split())
    if forces == "keyboard":
        if "harpsichord" in title:
            forces = "harpsichord"
        elif "piano" in title or "ishizaka" in title:
            forces = "piano"
        elif row.get("forces") in {"harpsichord", "piano"}:
            forces = row["forces"]
    # A recognizable work title can also name an arrangement with other forces.
    calm = (details["calm"] and not (title & _EXCLUDED_FORCES) and
            not (forces in _KEYBOARDS and title & _ORCHESTRAL))
    return key, {"forces": forces, "character": details["character"], "calm": calm}


def _duration(row):
    value = row.get("duration")
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def describe(directory):
    rows = library.read(directory)
    before = [dict(row) for row in rows]
    groups = defaultdict(list)
    for row in rows:
        if found := recording_description(row):
            key, fields = found
            row.update(fields)
        else:
            key = norm(row.get("composer")), norm(row.get("title"))
            row["calm"] = False
        if all(key):
            groups[key].append(row)
    for group in groups.values():
        if len(group) < 2:
            continue
        licensed = [row for row in group if row.get("license") in {"CC0", "Public domain"}]
        if not licensed:
            continue
        winner = max(licensed, key=lambda row: (row.get("calm") is True, _duration(row)))
        winner.pop("hidden", None)
        for row in group:
            if row is not winner:
                row["hidden"] = True
    changed = []
    for old, new in zip(before, rows):
        fields = [key for key in ("character", "forces", "hidden") if old.get(key) != new.get(key)]
        if old.get("calm") is not new["calm"]:
            fields.append("calm")
        if fields:
            details = ", ".join(f"{key}={new.get(key, False)!r}" for key in fields)
            changed.append(f"{new['id']} {new.get('title', '')}: {details}")
    if changed:
        library.write(rows, directory)
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=None)
    args = parser.parse_args(argv)
    changed = describe(args.directory or library.directory())
    for line in changed:
        print(line)
    print(f"Updated {len(changed)} recording(s).")


if __name__ == "__main__":
    main()
