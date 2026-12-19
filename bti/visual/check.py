"""Work-folder check for a visual script; review findings do not block."""
from __future__ import annotations
import json
from collections import defaultdict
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


class RegionErrors(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__('\n'.join(problems))
        self.issues = [{'rule': 'region', 'moment': None, 'message': problem} for problem in problems]


def check_plan_regions(regions: dict, *, existing=(), changes: list[str] | None = None) -> dict:
    from bti.picks.auto import shapes

    if changes is None:
        changes = []
    errors = []
    result = {}
    names = {name: shapes.canonical_region_name(name) for name in regions}
    spellings = defaultdict(list)
    for name, canonical in names.items():
        if canonical is not None:
            spellings[canonical].append(name)
    for canonical, originals in spellings.items():
        if len(originals) > 1:
            listed = ', '.join(repr(name) for name in originals)
            errors.append(f'{listed} all become {canonical}; give each region a distinct name.')
    for name, row in regions.items():
        canonical = names[name]
        if canonical is None:
            errors.append(shapes.region_name_problem(name, 'out/regions.json'))
        elif canonical != name:
            if name in existing or canonical in existing:
                errors.append(f'{name}: cannot rename to {canonical}; the painting already uses one of those names.')
            else:
                changes.append(f'name {name!r} -> {canonical!r}')
        if not isinstance(row, dict):
            errors.append(f'{name}: write an object with `box` and `what`')
            continue
        what = shapes.region_what(row, name, errors, changes)
        _, problem = shapes.clean_box(row.get('box'), name)
        if problem:
            errors.append(problem)
        cleaned = dict(row)
        if 'name' in cleaned:
            if cleaned['name'] != name:
                errors.append(f'{name}: remove `name` or make it match the region key {name!r}')
            else:
                changes.append(f'{name}: removed redundant `name`')
            del cleaned['name']
        cleaned.pop('description', None)
        if canonical is not None:
            result[canonical] = {**cleaned, 'what': what}
    if errors:
        raise RegionErrors(errors)
    return result


def read_plan_answer(root: Path, picks: dict, *, before: dict | None = None,
                     repair: bool = False) -> tuple[dict, dict, list[str]]:
    """Read one consistent answer for validation and saving, leaving the work files editable."""
    from bti.picks.auto import shapes

    def read_output(name):
        path = root / 'out' / name
        if path.is_symlink():
            raise ValueError(f'{name}: use a regular file.')
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError(f'out/{name} must be an object')
        return data

    visual = read_output('visual.json')
    region_file = root / 'out/regions.json'
    regions = (read_output('regions.json') if repair or region_file.exists() or region_file.is_symlink() else {})
    if before is None:
        if 'heads' in regions:
            visual['heads'] = regions['heads']
    else:
        head_lists = [doc['heads'] for doc in (before, visual, regions) if 'heads' in doc]
        for heads in head_lists:
            if not isinstance(heads, list):
                # Pass malformed fields to the visual schema, even if another file supplies a list.
                visual['heads'] = heads
                break
        else:
            if head_lists:
                visual['heads'] = [name for heads in head_lists for name in heads]
    regions.pop('heads', None)
    main = picks.get('assets', {}).get(picks.get('main_asset')) or {}
    existing = main.get('regions') or {}
    # Repairs also receive a copy of the stored regions in pixel coordinates.
    stored = {name: row for name, row in regions.items() if repair and name in existing}
    changes = []
    declared = check_plan_regions({name: row for name, row in regions.items() if name not in stored},
                                  existing=existing, changes=changes)

    def resolve(name):
        return shapes.region_reference(name, declared, existing, changes)

    if isinstance(visual.get('heads'), list):
        heads = [resolve(name) if isinstance(name, str) else name for name in visual['heads']]
        if before is not None and all(isinstance(name, str) for name in heads):
            heads = list(dict.fromkeys(heads))
        visual['heads'] = heads
    if declared:
        for field, keys in (('moments', ('show', 'say')), ('cast', ('shown_by',))):
            rows = visual.get(field)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    for key in keys:
                        if key in row:
                            row[key] = shapes.normalize_region_refs(row[key], resolve)
                    if field == 'moments' and 'from' in row and row['from'] not in ('whole', 'previous'):
                        row['from'] = resolve(row['from'])
    return visual, {**stored, **declared}, changes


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


NON_BLOCKING = ('review', 'warning')   # a finding to look at, and one the model is told about (wanted_unused) without failing the check


def blocking_issues(issues: list[dict]) -> list[dict]:
    return [issue for issue in issues if issue.get('level') not in NON_BLOCKING]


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
    changes = []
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
        from bti.visual.workspace import check_context
        context_data = check_context(root, context_data)
        timing = json.loads((root / 'inputs/timing.json').read_text(encoding='utf-8'))
        picks = json.loads((((root / '.check/picks.json') if (root / '.check/picks.json').is_file() else root / 'inputs/picks.json')).read_text(encoding='utf-8'))
        input_picks = picks
        doc, regions, changes = read_plan_answer(root, picks, before=edit_scope[0] if edit_scope is not None else None)
        editing = 'repair_regions' in context_data
        if regions or (context_data.get('agent_regions') and not editing):
            from bti.picks.doc import MAX_REGIONS
            from bti.picks.auto.write import final_regions, region_ops
            from bti.visual.repair import stored_region

            main_key = picks['main_asset']
            main = picks['assets'][main_key]
            existing = main.get('regions') or {}
            if editing:
                collisions = existing.keys() & regions.keys()
                if collisions:
                    raise RegionErrors([f'{name}: use a new region name; regions already on the painting cannot be changed in a repair.'
                                        for name in sorted(collisions)])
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
                problems = [f'{name}: use a free region name and a box inside the painted area.'
                            for name, final_name in names.items() if final_name != name]
                if problems:
                    raise RegionErrors(problems)
                surviving.update((op['region'], stored_region(op)) for op in additions)
        facts_file = root / 'inputs/facts.json'
        facts = json.loads(facts_file.read_text(encoding='utf-8')) if facts_file.is_file() else None
        sources = root / 'inputs/sources.md'
        validation = {'timing': timing, 'style': context_data.get('style'), 'facts': facts,
                      'sources': sources.read_text(encoding='utf-8') if sources.is_file() else ''}
        if edit_scope is None:
            issues = validate(doc, picks=picks, block_repeats=True,
                              require_heads=context_data.get('require_heads', False), **validation)
            # While planning, every want is still open: one that no moment shows would be searched for nothing, so the plan
            # must use it or drop it (brief 9). The video clip count (2 to 4) is also hard-enforced during planning; after the
            # search these stay warnings (repair, edits, refuse-clip, the page).
            plan_blocking = {'wanted_unused', 'clips_too_few', 'clips_too_many'}
            issues = [{k: v for k, v in i.items() if k != 'level'} if i.get('code') in plan_blocking else i for i in issues]
        else:
            from bti.visual.edit import scope_issues, validate_edit
            before, ids = edit_scope
            issues = validate_edit(before, doc, ids, input_picks=input_picks, picks=picks, **validation)
            issues.extend(scope_issues(root, before, doc, ids, context_data))
        if context_data.get('made_from') and doc.get('made_from') != context_data['made_from']:
            issues.append({'rule': 'shape', 'moment': None, 'message': 'Copy made_from from inputs/context.json.'})
    except RegionErrors as e:
        issues = e.issues
    except (OSError, ValueError, TypeError, KeyError) as e:
        issues = [{'rule': 'shape', 'message': str(e), 'moment': None}]
    return {'ok': not blocking_issues(issues), 'issues': issues, 'region_changes': changes}


def print_report(report):
    from bti.picks.auto.shapes import region_info

    if report.get('region_changes'):
        print(region_info(report['region_changes']))
    for issue in report['issues']:
        code_tag = f" ({issue['code']})" if issue.get('code') else ''
        label = {'review': 'REPORT', 'warning': 'WARNING'}.get(issue.get('level'), 'ERROR')
        print(f"{label} {issue['rule']}{code_tag}: {issue['message']}")
    print('OK' if report['ok'] else 'Please repair the errors and check again.')
    return 0 if report['ok'] else 1


def main():
    return print_report(run_check(Path.cwd()))


if __name__ == '__main__':
    raise SystemExit(main())
