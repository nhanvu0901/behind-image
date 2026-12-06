"""Work-folder check for a visual script; review findings do not block."""
from __future__ import annotations
import json
from pathlib import Path
from bti.visual.validate import validate


def sync_tighten(root: Path) -> None:
    """Copy the session's latest region answers into the tighten helper's workspace."""
    from bti.fsio import atomic_replace
    source = root / 'out/tighten.json'
    destination = root / 'tighten/out/tighten.json'
    if source.is_file() and destination.parent.is_dir():
        part = destination.with_name(destination.name + '.part')
        part.write_bytes(source.read_bytes())
        atomic_replace(part, destination)


def read_plan_regions(root: Path) -> dict:
    regions_file = root / 'out/regions.json'
    if not regions_file.exists():
        return {}
    regions = json.loads(regions_file.read_text(encoding='utf-8'))
    if not isinstance(regions, dict):
        raise ValueError('out/regions.json must be an object')
    return check_plan_regions(regions)


def check_plan_regions(regions: dict) -> dict:
    from bti.picks.auto.shapes import clean_box, NAME_RE
    for name, row in regions.items():
        if not NAME_RE.fullmatch(name) or not isinstance(row, dict) or not isinstance(row.get('what'), str) or not row['what'].strip():
            raise ValueError(f'{name}: supply a region name, box and description')
        _, problem = clean_box(row.get('box'), name)
        if problem:
            raise ValueError(problem)
    return regions


def removable_plan_regions(regions, visual, storyboard, agent_regions, *, timing_lines, names, beats):
    """Find unused agent regions while preserving legacy picks on current lines."""
    from bti.visual.regions import _strings, cleanup_names

    removable = cleanup_names(regions, visual, storyboard, agent_regions)
    legacy_names = [n for n in names if isinstance(n, dict) and n.get('line') in timing_lines]
    removable -= set(_strings(legacy_names))
    moments = visual.get('moments', []) if isinstance(visual, dict) else []
    new_lines = {m.get('line') for m in moments if isinstance(m, dict)} if isinstance(moments, list) else set()
    for bid, beat in beats.items():
        if bid in timing_lines and bid not in new_lines:
            removable -= set(_strings(beat))
    return removable


def require_valid(doc: dict, timing: dict, picks: dict, **kwargs) -> None:
    """Validate the final picks and keep the findings if saving must stop."""
    issues = validate(doc, timing, picks, **kwargs)
    if blocking_issues(issues):
        reject_issues(issues)


def blocking_issues(issues: list[dict]) -> list[dict]:
    return [issue for issue in issues if issue.get('level') != 'review']


def reject_issues(issues: list[dict], *, extra: dict | None = None, agent_error: str | None = None) -> None:
    from bti.longjob import PartError

    detail = [
        f"{issue['rule']} {issue['moment'] or '-'} " + ' '.join(issue['message'].splitlines())
        for issue in blocking_issues(issues)[:10]
    ]
    if agent_error:
        detail.insert(0, agent_error)
    raise PartError(
        'validation_failed', 'Kịch bản hình không hợp lệ sau khi tìm hình.',
        detail='\n'.join(detail), fix='Correct the listed visual script issues before retrying.', retry='after_fix',
        result={'issues': issues, **(extra or {})},
    )


def run_check(root: Path, *, edit_scope: tuple[dict, list[str]] | None = None) -> dict:
    root = Path(root)
    try:
        context = root / 'inputs/context.json'
        context_data = json.loads(context.read_text(encoding='utf-8')) if context.exists() else {}
        mode = context_data.get('mode', 'plan')
        if mode == 'repair':
            from bti.visual.repair import check_workspace
            return check_workspace(root)
        if mode == 'choose':
            from bti.visual.job import choice_errors
            choice = json.loads((root / 'out/choice.json').read_text(encoding='utf-8'))
            visual = json.loads((root / 'inputs/visual.json').read_text(encoding='utf-8'))
            search = json.loads((root / 'inputs/search.json').read_text(encoding='utf-8'))
            issues = [{'rule': 'choice', 'moment': None, 'message': e} for e in choice_errors(choice, visual, search)]
            extra_file = root / 'out/regions.json'
            if extra_file.exists():
                from bti.picks.doc import MAX_REGIONS
                extra = json.loads(extra_file.read_text(encoding='utf-8'))
                if not isinstance(extra, dict):
                    raise ValueError('out/regions.json must be an object')
                existing = set(context_data.get('existing_regions', []))
                planned = set(context_data.get('planned_regions', []))
                new = len((planned | set(extra)) - existing)
                kept = context_data.get('kept_regions', len(existing))
                if kept + new > MAX_REGIONS:
                    issues.append({'rule': 'region', 'moment': None, 'message': f'{kept} kept regions + {new} new regions exceeds {MAX_REGIONS}; reuse existing regions.'})
                elif extra:
                    issues.append({'rule': 'region', 'moment': None, 'message': 'Add regions during planning, not choosing; reuse the planned regions.'})
            tighten_file = root / 'out/tighten.json'
            if tighten_file.exists() and 'kept_regions' in context_data:
                from bti.picks.doc import MAX_REGIONS
                response = json.loads(tighten_file.read_text(encoding='utf-8'))
                rows = response.get('regions', []) if isinstance(response, dict) else []
                extra_names = {row['name'] for row in rows if isinstance(row, dict) and isinstance(row.get('name'), str) and row.get('action') != 'drop'}
                existing = set(context_data.get('existing_regions', []))
                planned = set(context_data.get('planned_regions', []))
                kept = context_data['kept_regions']
                new = len((planned | extra_names) - existing)
                if kept + new > MAX_REGIONS:
                    issues.append({'rule': 'region', 'moment': None, 'message': f'{kept} kept regions + {new} new regions exceeds {MAX_REGIONS}; reuse existing regions.'})
            if tighten_file.exists() and not (root / 'tighten').is_dir():
                issues.append({'rule': 'region', 'moment': None, 'message': 'No regions were supplied for tightening; add them during planning.'})
            if (root / 'tighten').is_dir():
                from bti.picks.auto import helper
                try:
                    sync_tighten(root)
                    report = helper.run_check(root / 'tighten')
                    issues.extend({'rule': 'region', 'moment': None, 'message': e.replace('look/', 'tighten/look/')} for e in report.errors)
                except SystemExit as e:
                    issues.append({'rule': 'region', 'moment': None, 'message': str(e).replace('look/', 'tighten/look/')})
            return {'ok': not issues, 'issues': issues}
        doc = json.loads((root / 'out/visual.json').read_text(encoding='utf-8'))
        timing = json.loads((root / 'inputs/timing.json').read_text(encoding='utf-8'))
        picks = json.loads((root / 'inputs/picks.json').read_text(encoding='utf-8'))
        input_picks = picks
        regions = read_plan_regions(root)
        editing = 'repair_regions' in context_data
        if regions or (context_data.get('agent_regions') and not editing):
            from bti.picks.doc import MAX_REGIONS
            from bti.picks.auto.write import final_regions, region_ops
            from bti.visual.repair import stored_region

            main_key = picks['main_asset']
            main = picks['assets'][main_key]
            existing = main.get('regions') or {}
            if editing:
                if existing.keys() & regions.keys():
                    raise ValueError('Use a new region name; regions already on the painting cannot be changed in a repair.')
                regions, _ = final_regions({'regions': regions}, {})
                removable = set()
            else:
                timing_lines = {b.get('id') for b in (timing.get('beats') or []) if isinstance(b, dict) and isinstance(b.get('id'), str)}
                removable = removable_plan_regions(
                    existing, doc, context_data.get('storyboard'), context_data.get('agent_regions', []),
                    timing_lines=timing_lines, names=context_data.get('legacy_names', []),
                    beats=context_data.get('old_beats', {}),
                )
            surviving = {name: region for name, region in existing.items() if name not in removable}
            kept = len(surviving)
            new = len(regions.keys() - surviving.keys())
            if kept + new > MAX_REGIONS:
                raise ValueError(f'{kept} kept regions + {new} new regions exceeds {MAX_REGIONS}; reuse existing regions.')
            main = {**main, 'regions': surviving}
            picks = {**picks, 'assets': {**picks['assets'], main_key: main}}
            if regions:
                additions, names, _ = region_ops(main_key, main, regions, int(main['width']), int(main['height']))
                for name, final_name in names.items():
                    if final_name != name:
                        raise ValueError(f'{name}: use a free region name and a box inside the painted area.')
                surviving.update((op['region'], stored_region(op)) for op in additions)
        facts_file = root / 'inputs/facts.json'
        facts = json.loads(facts_file.read_text(encoding='utf-8')) if facts_file.is_file() else None
        sources = root / 'inputs/sources.md'
        validation = {'timing': timing, 'style': context_data.get('style'), 'facts': facts,
                      'sources': sources.read_text(encoding='utf-8') if sources.is_file() else ''}
        if edit_scope is None:
            issues = validate(doc, picks=picks, **validation)
        else:
            from bti.visual.edit import validate_edit
            before, ids = edit_scope
            issues = validate_edit(before, doc, ids, input_picks=input_picks, picks=picks, **validation)
        if context_data.get('made_from') and doc.get('made_from') != context_data['made_from']:
            issues.append({'rule': 'shape', 'moment': None, 'message': 'Copy made_from from inputs/context.json.'})
    except (OSError, ValueError, TypeError, KeyError) as e:
        issues = [{'rule': 'shape', 'message': str(e), 'moment': None}]
    return {'ok': not any(i.get('level') != 'review' for i in issues), 'issues': issues}


def main():
    report = run_check(Path.cwd())
    for issue in report['issues']:
        code_tag = f" ({issue['code']})" if issue.get('code') else ''
        print(f"{'REPORT' if issue.get('level') == 'review' else 'ERROR'} {issue['rule']}{code_tag}: {issue['message']}")
    print('OK' if report['ok'] else 'Please repair the errors and check again.')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
