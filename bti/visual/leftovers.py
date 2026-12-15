"""Review leftovers and owner acceptance for a storyboard revision."""
from __future__ import annotations

import json
import re
from pathlib import Path

from bti.draft.review import _revision, load_report
from bti.engine.storyboard import write_atomic


def _norm_text(text) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _label_prefixes() -> tuple[str, ...]:
    from bti.visual.review import LABELS
    return tuple(dict.fromkeys([*LABELS.values(), 'Hình chưa rõ nội dung lời dẫn']))


def _finding_key(item: dict) -> str:
    raw = _norm_text(item.get('detail') or item.get('finding') or '')
    for prefix in _label_prefixes():
        head = prefix + ': '
        if raw.startswith(head):
            raw = raw[len(head):].strip()
            break
    return raw.casefold()


def partial_main_finding(item: dict) -> bool:
    """Recognize the structured crop finding and old reviews of a cropped main reproduction."""
    code = item.get("code")
    if code in ("main_painting_partial", "review_main_painting_partial"):
        return True
    if code not in ("picture_mismatch", "named_not_seen", "review_picture_mismatch", "review_named_not_seen"):
        return False
    return bool(re.search(
        r"\bthis cropped painting\b|\bcropped (?:main painting|reproduction of the painting)\b|"
        r"\bmain (?:painting|image)\b[^.!?]{0,60}\b(?:is cropped|only (?:shows|contains) part)\b|"
        r"\b(?:ảnh tranh chính|ảnh gốc của tranh chính)\b[^.!?]{0,60}\b(?:chỉ chụp một phần|bị cắt mất)\b",
        _finding_key(item) or _norm_text(item.get("message")).casefold(),
    ))


def _item_moments(item: dict) -> list[str]:
    row = item.get('row') if isinstance(item.get('row'), dict) else {}
    raw = [item.get('moment'), row.get('moment'), *(row.get('moments') or [])]
    return list(dict.fromkeys(m for m in raw if isinstance(m, str) and m))


def merge_items(items: list[dict]) -> list[dict]:
    """Merge duplicate leftovers for the same moment and finding, keeping the newest drawn/rule text."""
    findings = [dict(i) for i in items if isinstance(i, dict) and i.get('kind') != 'cannot_fix']
    cannot_fix = [
        (idx, dict(i))
        for idx, i in enumerate(items)
        if isinstance(i, dict) and i.get('kind') == 'cannot_fix'
    ]
    cannot_fix.sort(key=lambda pair: (pair[1].get('round') if isinstance(pair[1].get('round'), int) else -1, pair[0]))
    merged: list[dict] = list(findings)
    for _idx, note in cannot_fix:
        moment = note.get('moment')
        key = _finding_key(note)
        target = None
        for existing in merged:
            existing_moments = _item_moments(existing)
            same_moment = (moment in existing_moments) if (moment and existing_moments) else (not moment and not existing_moments)
            if same_moment and _finding_key(existing) == key:
                target = existing
                break
        if target is None:
            merged.append(note)
            continue
        if note.get('drawn') is not None:
            target['drawn'] = note['drawn']
        if note.get('rule') is not None:
            target['rule'] = note['rule']
        if note.get('round') is not None:
            target['round'] = note['round']
        if not target.get('detail') and note.get('finding'):
            target['finding'] = note['finding']
        if (not target.get('tried') or target.get('tried') == 'Repair details unavailable') and note.get('tried'):
            target['tried'] = note['tried']
        for field in ('shot', 'words', 'time', 'still', 'still_missing'):
            if not target.get(field) and note.get(field):
                target[field] = note[field]
        if not target.get('_dir') and note.get('_dir'):
            target['_row'] = note.get('_row')
            target['_dir'] = note.get('_dir')
    return merged


def separate_legacy_fallbacks(report: dict) -> dict:
    """Read older reports whose missing search results were stored as review warnings."""
    if 'pictures_not_found' in report:
        return report
    prefix = 'Không tìm thấy hình cho '
    missing = {}
    warnings = []
    for warning in report.get('warnings', []):
        message = warning.get('message', '') if isinstance(warning, dict) else ''
        if (isinstance(message, str) and message.startswith(prefix)
                and warning.get('code') in ('review_picture_mismatch', 'review_context_missing') and warning.get('shot')):
            missing[warning['shot']] = message[len(prefix):].removesuffix('.')
        else:
            warnings.append(warning)
    if not missing:
        return report

    standing = []
    removed_moments = set()
    pictures = {shot: {'shot': shot, 'search': query} for shot, query in missing.items()}
    for finding in report.get('standing', []):
        shot = finding.get('shot')
        if (shot in missing and finding.get('code') in ('picture_mismatch', 'context_missing', 'named_not_seen')
                and not partial_main_finding(finding)):
            moments = _item_moments(finding)
            removed_moments.update(moments)
            if moments:
                pictures[shot]['moment'] = moments[0]
        else:
            standing.append(finding)
    kept_moments = {mid for finding in standing for mid in _item_moments(finding)}
    cannot_fix = [note for note in report.get('cannot_fix', []) if note.get('moment') not in removed_moments - kept_moments]
    return {**report, 'warnings': warnings, 'standing': standing, 'cannot_fix': cannot_fix,
            'pictures_not_found': list(pictures.values())}


def items_for_report(report: dict | None) -> list[dict]:
    """Return merged leftover items directly from a saved visual review report."""
    if not isinstance(report, dict):
        return []
    raw: list[dict] = []
    for finding in report.get('standing', []) or []:
        if not isinstance(finding, dict):
            continue
        row = finding.get('row') if isinstance(finding.get('row'), dict) else {}
        mid = finding.get('moment') or row.get('moment')
        raw.append({**finding, 'kind': 'finding', **({'moment': mid} if mid else {})})
    for note in report.get('cannot_fix', []) or []:
        if isinstance(note, dict):
            raw.append({**note, 'kind': 'cannot_fix'})
    return merge_items(raw)


def review_output_folder(project_dir: Path, output_root=None) -> Path | None:
    from bti.editor.pipeline_api import project_meta
    from bti.output import hooks
    from bti.output.paths import folder_key

    root = Path(output_root) if output_root is not None else hooks.output_root_of(project_dir)
    if root is None:
        return None
    return root / folder_key(project_meta(project_dir, strict=True), project_dir.name)


def project_review(project_dir, *, report: dict | None = None, output_root=None) -> tuple[list[dict], str | None]:
    """Return the project's own leftovers and the output folder owner when it belongs to another project."""
    from bti.output import publish as output_publish

    d = Path(project_dir)
    if report is None:
        try:
            rev = _revision(d)
            report = load_report(d, rev)
        except (OSError, ValueError, TypeError):
            report = None
    owner = None
    try:
        folder = review_output_folder(d, output_root)
        if folder is not None:
            with output_publish.folder_lock(folder):
                state = output_publish.read_state(folder) or {}
                owner = state.get('project')
                if owner == d.name and isinstance(report, dict):
                    doc = json.loads((folder / 'review_leftovers.json').read_text(encoding='utf-8'))
                    if (isinstance(doc, dict) and doc.get('revision') == report.get('revision')
                            and doc.get('run_id') == report.get('run_id')
                            and doc.get('pictures_not_found', []) == report.get('pictures_not_found', [])
                            and isinstance(doc.get('items'), list)):
                        return merge_items(doc['items']), None
    except (OSError, ValueError, TypeError):
        pass
    items = items_for_report(report)
    run_id = report.get('run_id') if isinstance(report, dict) else None
    if isinstance(run_id, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', run_id):
        run_dir = d / 'cache' / 'visual_review' / run_id
        try:
            if run_dir.is_dir():
                items = _items_with_evidence(report, run_dir)
                for item in items:
                    _take_evidence(item)
        except (OSError, ValueError, TypeError):
            items = items_for_report(report)
    return items, owner if isinstance(owner, str) and owner != d.name else None


def items_for_project(project_dir, *, report: dict | None = None, output_root=None) -> list[dict]:
    return project_review(project_dir, report=report, output_root=output_root)[0]


def acceptance_of(project_dir) -> dict | None:
    """Return {by, at, stands} for the current leftovers acceptance, or None if never accepted."""
    d = Path(project_dir)
    try:
        accepted = json.loads((d / 'review_leftovers_acceptance.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(accepted, dict) or not (accepted.get('revision') or accepted.get('at')):
        return None
    try:
        rev = _revision(d)
        report = load_report(d, rev)
        review_run = report.get('run_id') if report and report.get('review_kind') == 'visual' else None
        stands = accepted.get('revision') == rev and accepted.get('review_run') == review_run
    except (OSError, ValueError, TypeError):
        stands = False
    by = accepted.get('by')
    return {'by': by if isinstance(by, str) and by else None, 'at': accepted.get('at'), 'stands': bool(stands)}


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


def accept_detail(project_dir, *, actor: str = 'human', output_root=None) -> dict:
    from bti.ops.log import ChangeLog
    from bti.script.store import now_iso

    d = Path(project_dir)
    rev = _revision(d)
    report = load_report(d, rev)
    review_run = report.get('run_id') if report and report.get('review_kind') == 'visual' else None
    items, owner = project_review(d, report=report, output_root=output_root)
    count = len(items)
    try:
        prev = json.loads((d / 'review_leftovers_acceptance.json').read_text(encoding='utf-8'))
        if not isinstance(prev, dict):
            prev = {}
    except (OSError, ValueError, UnicodeError):
        prev = {}
    at = now_iso()
    acceptance = {'revision': rev, 'review_run': review_run, 'by': actor, 'at': at, 'count': count}
    write_atomic(d / 'review_leftovers_acceptance.json', json.dumps(acceptance))
    record = {
        'doc': 'leftovers',
        'time': at,
        'actor': actor,
        'note': f'Accepted {count} review leftover(s) for storyboard {rev[:12]}',
        'ops': [{'op': 'accept_leftovers', 'revision': rev, 'count': count}],
        'applied': 1,
        'changes': [{'target': {'revision': rev}, 'time': None, 'what': f'Cho phép xuất dù còn {count} điểm chưa sửa'}],
        'created': {'shots': [], 'overlays': [], 'assets': [], 'refs': {}},
        'rev_before': prev.get('revision'),
        'rev_after': rev,
        'items_count': count,
        'touched': [],
        'undo_of': None,
        'scope': None,
    }
    ChangeLog(d).write(record, prev, acceptance)
    result = {'revision': rev, 'by': actor, 'at': at, 'count': count, 'leftovers': items}
    if owner:
        result['output_folder_owner'] = owner
    return result


def accept(project_dir, *, actor: str = 'human', output_root=None):
    return accept_detail(project_dir, actor=actor, output_root=output_root)['revision']


def _items_with_evidence(report, run_dir: Path) -> list[dict]:
    """Attach the project's own reviewed rows and frame locations to the findings."""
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
    for finding in report.get('standing', []):
        row, directory = rows.get(finding.get('shot'), (finding.get('row') or {}, None))
        run_id = finding.get('evidence_run_id')
        if directory is None and isinstance(run_id, str) and re.fullmatch(r'[0-9a-f]{32}', run_id):
            original_run = run_dir.parent / run_id
            if original_run.is_dir():
                for part in sorted((p for p in original_run.iterdir() if p.is_dir() and p.name.isdigit()),
                                   key=lambda p: int(p.name), reverse=True):
                    try:
                        records = json.loads((part / 'shots.json').read_text(encoding='utf-8'))
                    except (OSError, ValueError, UnicodeError):
                        continue
                    original = next((r for r in records if isinstance(r, dict) and r.get('id') == finding.get('shot')), None)
                    if original is not None:
                        row, directory = original, part
                        break
        mid = finding.get('moment') or row.get('moment')
        attempts = finding.get('repair_attempts') or [r for r in report.get('repairs', []) if mid in r.get('moments', [])]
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
    return merge_items(items)


def _take_evidence(item: dict) -> tuple[dict, Path | None]:
    row, directory = item.pop('_row', {}), item.pop('_dir', None)
    frames = row.get('frames') or []
    frame = next((f for f in frames if f.get('moment') == item.get('moment')), frames[0] if frames else {})
    seconds = frame.get('time')
    if isinstance(seconds, (int, float)):
        sec = max(0, int(seconds))
        item['time'] = f'{sec // 60}:{sec % 60:02d}'
    else:
        item.setdefault('time', None)
    return frame, directory


def publish(report, run_dir, output):
    """Rebuild owner-readable findings from the exact sheets seen by the reviewer."""
    import datetime
    import io
    from PIL import Image
    from bti.output import fsutil

    run_dir, output = Path(run_dir), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    items = _items_with_evidence(report, run_dir)
    written = []
    for n, item in enumerate(items, 1):
        frame, directory = _take_evidence(item)
        name = re.sub(r'[^A-Za-z0-9_-]', '_', str(item.get('moment') or 'unknown'))[:80]
        if directory and frame.get('sheet') and isinstance(frame.get('number'), int):
            source = directory / Path(frame['sheet']).name
            if source.is_file():
                target = output / 'review_leftovers' / f'{n}_{name}.jpg'
                target.parent.mkdir(parents=True, exist_ok=True)
                with Image.open(source) as sheet:
                    if frame.get('box'):
                        x, y, w, h = frame['box']
                    else:  # an old report: the two-column grid of 640x392 tiles, six to a sheet
                        index = (frame['number'] - 1) % 6
                        x, y, w, h = (index % 2) * 640, (index // 2) * 392 + 32, 640, 360
                    buffer = io.BytesIO()
                    sheet.crop((x, y, x + w, y + h)).save(buffer, format='JPEG', quality=90)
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
    data = {'revision': report.get('revision'), 'run_id': report.get('run_id'), 'items': items, 'edit_notes': report.get('edit_notes', []),
            'carried_over_shots': report.get('carried_over_shots', 0),
            'pictures_not_found': report.get('pictures_not_found', [])}
    if fsutil.write_json(output / 'review_leftovers.json', data):
        written.append('review_leftovers.json')
    lines = ['# Review leftovers', '', f"Storyboard revision: {data['revision']}",
             f"Reviewed shots carried over: {data['carried_over_shots']}", '']
    for note in data['edit_notes']:
        moment = f" ({note['moment']})" if note.get('moment') else ''
        lines.extend([f"- Edit round {note['round']}{moment}: {note['note']}", ''])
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
    if data['pictures_not_found']:
        lines.extend(['## Pictures not found', ''])
        for item in data['pictures_not_found']:
            where = ' / '.join(x for x in (item.get('shot'), item.get('moment')) if x)
            lines.append(f"- {where}: {item['search']}" if where else f"- {item['search']}")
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
    from bti.visual.review import _validate_answer
    run_dir = Path(run_dir)
    standing, first, history = {}, {}, []
    directories = sorted((p for p in run_dir.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name))
    for round_no, directory in enumerate(directories, 1):
        answer = json.loads((directory / 'out' / 'review.json').read_text(encoding='utf-8'))
        ids = [s['id'] for s in answer['shots']]
        found = _validate_answer(ids, answer)
        history.append(found)
        for sid, problems in found.items():
            if not problems:
                standing.pop(sid, None)
                continue
            problem = problems[0]
            key = (sid, problem['code'])
            first.setdefault(key, round_no)
            standing[sid] = {**problem, 'shot': sid, 'first_round': first[key]}
    reviewed_at = datetime.fromtimestamp((directories[-1] / 'out' / 'review.json').stat().st_mtime, timezone.utc).isoformat() if directories else None
    return {'review_kind': 'visual', 'run_id': run_dir.name, 'reviewed_at': reviewed_at, 'history': history,
            'standing': list(standing.values()), 'cannot_fix': [], 'repairs': [],
            'warnings': [{'level': 'warn', 'code': 'review_' + item['code'], 'shot': item['shot'], 'message': item['detail']} for item in standing.values()]}
