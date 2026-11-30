"""Review leftovers and owner acceptance for a storyboard revision."""
from __future__ import annotations

import json
from pathlib import Path

from bti.draft.review import _revision, load_report
from bti.engine.storyboard import write_atomic


def wait_reason(project_dir):
    d = Path(project_dir)
    rev = _revision(d)
    report = load_report(d, rev)
    review_run = report.get('run_id') if report and report.get('review_kind') == 'visual' else None
    try:
        accepted = json.loads((d / 'review_leftovers_acceptance.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        accepted = {}
    if isinstance(accepted, dict) and accepted.get('revision') == rev and accepted.get('review_run') == review_run:
        return None
    if not report or report.get('review_kind') != 'visual' or any(w.get('code') == 'review_incomplete' for w in report.get('warnings', []) if isinstance(w, dict)):
        return 'not_reviewed'
    if report.get('standing') or report.get('cannot_fix'):
        return 'leftovers'
    return None


def accept(project_dir):
    d = Path(project_dir)
    rev = _revision(d)
    report = load_report(d, rev)
    review_run = report.get('run_id') if report and report.get('review_kind') == 'visual' else None
    write_atomic(d / 'review_leftovers_acceptance.json', json.dumps({'revision': rev, 'review_run': review_run}))
    return rev


def publish(report, run_dir, output):
    """Rebuild owner-readable findings from the exact sheets seen by the reviewer."""
    import datetime
    import io
    import re
    from PIL import Image
    from bti.output import fsutil

    run_dir, output = Path(run_dir), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    rows = {}
    round_rows = {}
    for directory in sorted((p for p in run_dir.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name)):
        try:
            records = json.loads((directory / 'shots.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            continue
        round_rows[int(directory.name)] = []
        for row in records:
            if isinstance(row, dict) and row.get('id'):
                rows[row['id']] = (row, directory)
                round_rows[int(directory.name)].append((row, directory))
    items = []
    written = []
    for finding in report.get('standing', []):
        row, directory = rows.get(finding.get('shot'), (finding.get('row') or {}, None))
        mid = row.get('moment')
        attempts = [r for r in report.get('repairs', []) if mid in r.get('moments', [])]
        tried = [{'round': r.get('round'), 'request': r.get('instruction'),
                  'changes': r.get('changes', {}).get(mid) or 'No moment change recorded'} for r in attempts]
        items.append({**finding, 'kind': 'finding', 'moment': mid, 'words': row.get('words', ''), 'tried': tried or 'Repair details unavailable', '_row': row, '_dir': directory})
    for note in report.get('cannot_fix', []):
        number = note.get('round')
        evidence = round_rows.get(number - 1, []) if isinstance(number, int) else []
        evidence = evidence or list(rows.values())
        pair = next(((row, directory) for row, directory in evidence if note.get('moment') in (row.get('moments') or [row.get('moment')])), ({}, None))
        row, directory = pair
        items.append({**note, 'kind': 'cannot_fix', 'shot': row.get('id'), 'words': row.get('words', ''), '_row': row, '_dir': directory})
    for n, item in enumerate(items, 1):
        row, directory = item.pop('_row'), item.pop('_dir')
        frames = row.get('frames') or []
        frame = next((f for f in frames if f.get('moment') == item.get('moment')), frames[0] if frames else {})
        seconds = frame.get('time')
        if isinstance(seconds, (int, float)):
            sec = max(0, int(seconds))
            item['time'] = f'{sec // 60}:{sec % 60:02d}'
        else:
            item['time'] = None
        name = re.sub(r'[^A-Za-z0-9_-]', '_', str(item.get('moment') or 'unknown'))[:80]
        if directory and frame.get('sheet') and isinstance(frame.get('number'), int):
            source = directory / Path(frame['sheet']).name
            if source.is_file():
                index = (frame['number'] - 1) % 6
                target = output / 'review_leftovers' / f'{n}_{name}.jpg'
                target.parent.mkdir(parents=True, exist_ok=True)
                with Image.open(source) as sheet:
                    x, y = (index % 2) * 640, (index // 2) * 392 + 32
                    buffer = io.BytesIO()
                    sheet.crop((x, y, x + 640, y + 360)).save(buffer, format='JPEG', quality=90)
                    if fsutil.write_bytes(target, buffer.getvalue()):
                        written.append(target.relative_to(output).as_posix())
                item['still'] = target.relative_to(output).as_posix()
        if not item.get('still'):
            item['still_missing'] = 'The frame from the review is unavailable.'
    for round_no in (1, 2):
        original = run_dir / f'edit_notes_round{round_no}.md'
        if original.is_file():
            name = f'review_leftovers_edit_notes_round{round_no}.md'
            if fsutil.write_bytes(output / name, original.read_bytes()):
                written.append(name)
    data = {'revision': report.get('revision'), 'run_id': report.get('run_id'), 'items': items, 'edit_notes': report.get('edit_notes', [])}
    if fsutil.write_json(output / 'review_leftovers.json', data):
        written.append('review_leftovers.json')
    lines = ['# Review leftovers', '', f"Storyboard revision: {data['revision']}", '']
    for note in data['edit_notes']:
        lines.extend([f"- Edit round {note['round']}: {note['note']}", ''])
    for n, item in enumerate(items, 1):
        lines.extend([f"## {n}. {item.get('shot') or 'Unknown shot'} / {item.get('moment') or 'unknown moment'} ({item.get('time') or 'time unavailable'})", ''])
        for key in ('words', 'code', 'detail', 'first_round', 'finding', 'drawn', 'rule', 'round'):
            if item.get(key) is not None:
                lines.append(f"- {key.replace('_', ' ').capitalize()}: {item[key]}")
        tried = item.get('tried')
        if isinstance(tried, list) and tried:
            lines.append('- Repair attempts:')
            for attempt in tried:
                request = str(attempt.get('request') or '').replace('\n', ' / ')
                changes = json.dumps(attempt.get('changes'), ensure_ascii=False)
                lines.append(f"  - Round {attempt.get('round')}: {request}; changes: {changes}")
        elif tried:
            lines.append(f'- Tried: {tried}')
        if item.get('still'):
            lines.append(f"- [Still]({item['still']})")
        elif item.get('still_missing'):
            lines.append(f"- {item['still_missing']}")
        lines.append('')
    if fsutil.write_text(output / 'review_leftovers.md', '\n'.join(lines)):
        written.append('review_leftovers.md')
    history = output / 'review_leftovers_history.jsonl'
    seen = set()
    if history.exists():
        for line in history.read_text(encoding='utf-8').splitlines():
            try:
                seen.add(json.loads(line).get('run_id'))
            except (ValueError, AttributeError):
                continue
    if not items and not history.exists():
        if fsutil.write_text(history, ''):
            written.append('review_leftovers_history.jsonl')
    elif items and data['run_id'] not in seen:
        with history.open('a', encoding='utf-8') as f:
            for item in items:
                f.write(json.dumps({'date': report.get('reviewed_at') or datetime.datetime.now(datetime.timezone.utc).isoformat(), 'revision': data['revision'], 'run_id': data['run_id'], 'item': item}, ensure_ascii=False) + '\n')
        written.append('review_leftovers_history.jsonl')
    return {**data, 'written': written}


def recover_run(run_dir):
    """Recover incremental review answers from a retained run without invoking a model."""
    from datetime import datetime, timezone
    from bti.draft.review import _validate
    from bti.visual.review import VISUAL_CODES, canonical_code
    run_dir = Path(run_dir)
    standing, first, history = {}, {}, []
    directories = sorted((p for p in run_dir.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name))
    for round_no, directory in enumerate(directories, 1):
        answer = json.loads((directory / 'out' / 'review.json').read_text(encoding='utf-8'))
        ids = [s['id'] for s in answer['shots']]
        found = _validate(ids, answer, codes=VISUAL_CODES)
        for problems in found.values():
            for problem in problems:
                problem['code'] = canonical_code(problem['code'])
        history.append(found)
        for sid, problems in found.items():
            if not problems:
                standing.pop(sid, None)
                continue
            problem = {**problems[0], 'code': canonical_code(problems[0]['code'])}
            key = (sid, problem['code'])
            first.setdefault(key, round_no)
            standing[sid] = {**problem, 'shot': sid, 'first_round': first[key]}
    reviewed_at = datetime.fromtimestamp((directories[-1] / 'out' / 'review.json').stat().st_mtime, timezone.utc).isoformat() if directories else None
    return {'review_kind': 'visual', 'run_id': run_dir.name, 'reviewed_at': reviewed_at, 'history': history,
            'standing': list(standing.values()), 'cannot_fix': [], 'repairs': [],
            'warnings': [{'level': 'warn', 'code': 'review_' + item['code'], 'shot': item['shot'], 'message': item['detail']} for item in standing.values()]}
