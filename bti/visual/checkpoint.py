"""The completed stages of a visual plan, separate from the project documents."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bti.script import store


def path_for(project: Path) -> Path:
    return project / 'cache' / 'visual_plan' / 'checkpoint.json'


def read(project: Path) -> dict:
    try:
        data = json.loads(path_for(project).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def discard(project: Path) -> None:
    path_for(project).unlink(missing_ok=True)


def narration_hash(project: Path, fallback=None) -> str | None:
    path = project / 'script' / 'narration.json'
    if not path.is_file():
        path = project / 'narration.json'
    return hashlib.sha1(path.read_bytes()).hexdigest() if path.is_file() else fallback


def hashes(project: Path, timing: dict, narration_rev: str, *, estimated=False) -> dict:
    path = project / 'timing.json'
    timing_bytes = path.read_bytes() if path.is_file() and not estimated else store.canonical_json(timing).encode('utf-8')
    return {'narration': narration_hash(project, narration_rev), 'timing': hashlib.sha1(timing_bytes).hexdigest()}


def key_for(inp, hashes, *, model, web, storyboard, templates: Path, sources: str) -> str:
    from bti.picks.context import project_json
    from bti.visual.workspace import render_plan

    picture = inp.painting
    stat = picture.file.stat()
    project = project_json(inp.pdir)
    style = storyboard.get('style', 'gae')
    instructions = {name: (templates / (name + '.template.md')).read_bytes() for name in ('PLAN', 'CHOOSE', 'REPAIR')}
    instructions['rendered PLAN'] = render_plan(instructions['PLAN'].decode('utf-8'), style).encode('utf-8')
    return store.revision({
        'version': 1, 'hashes': hashes,
        'painting': inp.picks['assets'][picture.key], 'painting_file': [stat.st_size, stat.st_mtime_ns],
        'pipeline': project.get('pipeline', 'legacy'), 'style': style, 'model': model,
        'web': {field: web[field] for field in ('on', 'max')},
        'facts': inp.facts, 'sources': sources, 'dossier': [inp.identity, inp.details],
        'instructions': {name: hashlib.sha1(raw).hexdigest() for name, raw in instructions.items()},
    })


def save(project: Path, data: dict, *, cancelled) -> None:
    with store.script_lock(project):
        # A narration save removes this cache while holding the same lock.
        # A still-running part must not put the former narration back.
        if not cancelled() and data['narration'] == narration_hash(project):
            store.write_json_atomic(path_for(project), data, levels=2)


def invalidate_narration(project: Path) -> None:
    if path_for(project).exists() and read(project).get('narration') != narration_hash(project):
        discard(project)


def files_available(project: Path, files) -> bool:
    if not isinstance(files, list):
        return False
    for name in files:
        if not isinstance(name, str):
            return False
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or not (project / path).is_file():
            return False
    return True


def picture_files(visual: dict, picks: dict) -> list[str]:
    """The imported pool pictures already referenced by the plan."""
    def references(value):
        if isinstance(value, dict):
            if isinstance(value.get('picture'), str):
                yield value['picture']
            for item in value.values():
                yield from references(item)
        elif isinstance(value, list):
            for item in value:
                yield from references(item)

    assets = picks['assets']
    keys = set(references(visual)) | set(visual.get('captions') or {})
    return sorted({assets[key]['file'] for key in keys if key in assets and assets[key].get('file')})


def search_files(state: dict) -> list[str]:
    return sorted({cand['thumb'] for want in state['wants'].values() for cand in want['candidates'] if cand.get('thumb')})
