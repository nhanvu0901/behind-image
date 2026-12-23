"""One repair turn on the visual script after picture selection and tightening."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from bti.ops import OpError
from bti.picks import doc
from bti.picks.auto import write
from bti.picks.doc import caption_fields, caption_value_valid, picture_caption_value
from bti.visual import check, workspace
from bti.visual.helpers import CLOSING_VIEW_GUIDANCE


def send_caption_batch(writer, ops, note, *, refused, prefetched=None):
    """Retry an atomic batch after dropping only a refused caption operation."""
    options = {} if prefetched is None else {'prefetched': prefetched}
    while ops:
        try:
            return writer.send(ops, note, **options)
        except OpError as exc:
            index = exc.op_index
            paths = {field.get('path') for field in (exc.fields or [])}
            if (exc.code != 'invalid_field' or index is None or not 0 <= index < len(ops)
                    or ops[index]['op'] != 'set_caption'
                    or not paths or not paths <= {f'ops[{index}].caption', f'ops[{index}].caption_by'}):
                raise
            refused(ops[index]['asset'])
            ops = ops[:index] + ops[index + 1:]


def captioned_picks(visual: dict, picks: dict, *, refused=None) -> tuple[dict, list[dict]]:
    """Apply the proposed picture captions to the validation input and make their write operations."""
    assets = picks['assets']
    ops = []
    for key, value in (visual.get('captions') or {}).items():
        if key in assets:
            record = assets[key]
            proposed = picture_caption_value(record, value)
            if proposed == picture_caption_value(record):
                continue
            if caption_value_valid(proposed, key):
                ops.append({'op': 'set_caption', 'asset': key, **caption_fields(proposed)})
            elif refused is not None:
                refused(key)
    if not ops:
        return picks, ops
    picks = copy.deepcopy(picks)
    for op in ops:
        record = picks['assets'][op['asset']]
        record.pop('caption_by', None)
        record.update({field: op[field] for field in ('caption', 'caption_by') if field in op})
    return picks, ops


def build_workspace(inp, timing, visual, picks, issues, *, sources, style, root=None) -> Path:
    templates = workspace.REPO / 'skills/visual_plan'
    if root is None:
        root = workspace.build_plan(inp, timing, sources=sources)
    missing = {want['id']: {'want': want['id'], 'search': want['search'], 'moments': []}
               for want in visual['wanted'] if want['status'] == 'none'}
    for moment in visual['moments']:
        show = moment['show']
        for part in show.get('pair', [show]):
            if part.get('want') in missing:
                missing[part['want']]['moments'].append({'id': moment['id'], 'line': moment['line'], 'else': part['else']})
    for name, value in (
        ('inputs/context.json', {'mode': 'repair', 'made_from': visual['made_from'], 'style': style, 'require_heads': True}),
        ('inputs/visual.json', visual),
        ('inputs/timing.json', timing),
        ('inputs/facts.json', inp.facts),
        ('inputs/issues.json', [{k: i[k] for k in ('rule', 'code', 'moment', 'message', 'moments', 'args') if k in i} for i in issues]),
        ('inputs/unfound_wants.json', list(missing.values())),
        ('out/visual.json', with_settled_shows(visual)),
        ('out/regions.json', picks['assets'][picks['main_asset']]['regions']),
    ):
        workspace._json(root / name, value, compact=name in ('inputs/timing.json', 'inputs/picks.json'))
    (root / 'inputs/sources.md').write_text(sources, encoding='utf-8')
    workspace.write_picks_inputs(root, inp.pdir, picks)
    workspace.write_catalogue(root, inp.pdir, captioned_picks(visual, picks)[0])
    for name, template in (('TASK.md', 'REPAIR'), ('inputs/PLAN.md', 'PLAN')):
        instruction = (templates / f'{template}.template.md').read_text(encoding='utf-8')
        if template == 'REPAIR':
            instruction += '\n' + CLOSING_VIEW_GUIDANCE + '\n'
            if any(issue.get('code') in ('region_repeat', 'whole_repeat') for issue in issues):
                instruction += ('\nFor a repeated view, the issue’s moments list names all moments in that visit. '
                                'Read inputs/unfound_wants.json to see which requests fell back to those views.\n')
        (root / name).write_text(workspace.render_instruction(instruction, style), encoding='utf-8')
    return root


def settled_shows(visual: dict) -> dict:
    from bti.visual.helpers import resolve_animation, resolve_want, visible_pair_parts

    wanted = {entry['id']: entry for entry in visual['wanted']}
    animations = {entry['id']: entry for entry in visual.get('animations') or []}
    changed = {}
    for moment in visual['moments']:
        show = moment['show']
        if 'animation' in show:
            resolved = resolve_animation(show, animations)
        else:
            resolved = resolve_want(show, wanted)
        if 'pair' in show:
            parts = [view for _, view in visible_pair_parts(show['pair'], wanted)]
            resolved = {'pair': parts} if len(parts) == 2 else parts[0]
        elif 'map' in show and not show['map'].get('picture'):
            resolved = show['else']
        if resolved != show:
            changed[moment['id']] = (show, resolved)
    return changed


def with_settled_shows(visual: dict) -> dict:
    out = copy.deepcopy(visual)
    changes = settled_shows(out)
    for moment in out['moments']:
        if moment['id'] in changes:
            moment['show'] = changes[moment['id']][1]
    return out


def _cast_without_text(cast):
    if not isinstance(cast, list):
        return cast
    return [{k: v for k, v in c.items() if k not in ('sub', 'strip')} if isinstance(c, dict) else c for c in cast]


def evaluate(root: Path, before: dict, timing: dict, picks: dict, *, facts, sources, style=None,
             region_changes: list[str] | None = None) -> tuple[dict, list[dict], list[dict]]:
    """Check the repair answer and return the script and new region operations."""
    issues = []
    visual = before
    additions = []

    def refuse(message, rule='repair'):
        issues.append({'rule': rule, 'moment': None, 'message': message})

    try:
        key = picks['main_asset']
        main = picks['assets'][key]
        old = main['regions']
        visual, regions, changes = check.read_plan_answer(root, picks, before=before, repair=True)
        if region_changes is not None:
            region_changes.extend(changes)
        for field in ('wanted', 'made_from'):
            if visual.get(field) != before[field]:
                refuse(f'Keep {field} unchanged during repair.')
        # A name's second line and its strip flag can only be fixed in the cast (V6, V7), so those two may change.
        if _cast_without_text(visual.get('cast')) != _cast_without_text(before['cast']):
            refuse('Keep the cast unchanged during repair, except a sub or strip that an issue names.')
        changed = sorted(name for name, row in old.items() if regions.get(name) != row)
        if changed:
            refuse('Keep the stored region boxes and labels unchanged: ' + ', '.join(changed) + '.', 'region')
        extra = {name: row for name, row in regions.items() if name not in old}
        if len(old) + len(extra) > doc.MAX_REGIONS:
            raise ValueError(f'{len(old)} kept regions + {len(extra)} new regions exceeds {doc.MAX_REGIONS}; reuse existing regions.')
        extra, _ = write.final_regions({'regions': extra}, {})
        additions, names, _ = write.region_ops(key, main, extra, main['width'], main['height'])
        for name, stored_name in names.items():
            if stored_name != name:
                refuse(f'{name}: use a free region name and a box inside the painted area.', 'region')
        picks = copy.deepcopy(picks)
        picks['assets'][key]['regions'].update((op['region'], stored_region(op)) for op in additions)
        # Keep the original request or map linkage when a repair keeps its
        # resolved view, so projection and missing-picture reporting still work.
        changes = settled_shows(before)
        for moment in visual.get('moments') or []:
            original = changes.get(moment.get('id')) if isinstance(moment, dict) else None
            if original and moment.get('show') == original[1]:
                moment['show'] = original[0]
        refused_captions = set()
        picks, _ = captioned_picks(visual, picks, refused=refused_captions.add)

        ctx_path = root / 'inputs/context.json'
        require_heads = ctx_path.is_file() and _read(ctx_path).get('require_heads', False)

        def validate_answer(answer):
            if refused_captions:
                answer = {**answer, 'captions': {key: value for key, value in answer['captions'].items()
                                                 if key not in refused_captions}}
            return check.validate(answer, timing, picks, facts=facts, sources=sources, style=style, block_repeats=True,
                                  require_heads=require_heads)

        visual, found = keep_found_clips(before, visual, validate_answer)
        issues.extend(found)
    except check.RegionErrors as exc:
        issues.extend(exc.issues)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        refuse(str(exc), 'shape')
    return visual, additions, issues


def stored_region(op: dict) -> dict:
    return doc._region({key: value for key, value in op.items() if key not in ('op', 'asset', 'region')})


def _read(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError(f'{path.name}: use a regular file.')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'{path.name} must be an object.')
    return data


def check_workspace(root: Path) -> dict:
    changes = []
    _, _, issues = evaluate(
        root, _read(root / 'inputs/visual.json'), _read(root / 'inputs/timing.json'), workspace.read_picks_inputs(root),
        facts=json.loads((root / 'inputs/facts.json').read_text(encoding='utf-8')),
        sources=(root / 'inputs/sources.md').read_text(encoding='utf-8'),
        style=_read(root / 'inputs/context.json').get('style'), region_changes=changes,
    )
    return {'ok': not check.blocking_issues(issues), 'issues': issues, 'region_changes': changes}


def cannot_fix(root: Path) -> list[dict] | None:
    path = root / 'out/cannot_fix.json'
    try:
        if path.stat().st_size > 2_000_000:
            return None
        items = _read(path)['items']
        fields = ('moment', 'rule', 'why')
        if isinstance(items, list) and all(isinstance(i, dict) and all(isinstance(i.get(k), str) for k in fields) for i in items):
            return [{key: item[key] for key in fields} for item in items]
    except (OSError, ValueError, KeyError):
        pass
    return None


def keep_found_clips(before: dict, after: dict, validate) -> tuple[dict, list[dict]]:
    """Keep valid clip links and include any removal findings alongside validation issues."""
    from bti.visual.helpers import relink_found_clips

    relinked = copy.deepcopy(after)
    findings = relink_found_clips(before, relinked)
    issues = validate(after)
    if relinked != after:
        linked_issues = validate(relinked)
        if len(check.blocking_issues(linked_issues)) <= len(check.blocking_issues(issues)):
            return relinked, linked_issues + findings
    return after, issues + findings
