"""Scope handling for edits to a visual script."""
from __future__ import annotations

from bti.picks.doc import caption_fields
from bti.visual.helpers import CLOSING_VIEW_GUIDANCE


def scope_ids(visual: dict, scope: dict) -> list[str]:
    """Resolve a single explicit scope to moment ids in script order."""
    if not isinstance(scope, dict) or len(scope) != 1:
        raise ValueError('supply one scope')
    moments = visual['moments']
    if scope == {'all': True}:
        return [m['id'] for m in moments]
    key = next(iter(scope))
    if key not in ('moments', 'lines'):
        raise ValueError('unknown scope')
    values = scope[key]
    if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v for v in values):
        raise ValueError('scope must be a nonempty list of ids')
    field = 'id' if key == 'moments' else 'line'
    available = {m[field] for m in moments}
    if not set(values) <= available:
        raise ValueError('unknown scope id')
    return [m['id'] for m in moments if m[field] in values]


def check_scope(before: dict, after: dict, ids: list[str]) -> list[str]:
    """Return violations when moments outside the selection change or move."""
    selected = set(ids)
    old = [m for m in before['moments'] if m['id'] not in selected]
    new = [m for m in after['moments'] if m['id'] not in selected and m['id'] in {x['id'] for x in old}]
    issues = [] if old == new else ['Moments outside the requested scope must remain unchanged.']

    def introduced(moments):
        return {intent['intro'] for m in moments for intent in m.get('say', [])
                if isinstance(intent, dict) and 'intro' in intent}

    outside_intros = introduced(old)
    inside_intros = introduced(m for doc in (before, after) for m in doc['moments'] if m['id'] in selected)
    local_subtitles = inside_intros - outside_intros
    referenced = {m.get('about') for m in old} | outside_intros

    def held_cast(doc):
        return {c['id']: {k: v for k, v in c.items() if k != 'sub' or c['id'] not in local_subtitles}
                for c in doc.get('cast', []) if c.get('id') in referenced}

    if held_cast(before) != held_cast(after):
        issues.append('Cast used outside the requested scope must remain unchanged.')
    return issues


def changed_marks(before, after):
    """Keep older mark choices valid while enforcing the current rules for edited views."""
    old = {m['id']: (m.get('show'), m.get('say', [])) for m in before['moments']}
    return {m['id'] for m in after['moments'] if old.get(m['id']) != (m.get('show'), m.get('say', []))}


def _person_region_change(target, before, after, input_picks, picks):
    from bti.engine.viewchecks import region_point_box
    from bti.visual.helpers import person_region_matches

    def main_regions(picks):
        main = picks.get('assets', {}).get(picks.get('main_asset')) or {}
        return main.get('regions') or {}

    old_regions, new_regions = main_regions(input_picks), main_regions(picks)
    old_cast = {member['id']: member for member in before['cast']}
    added = {}
    new_people, changed_boxes = set(), set()
    for member_id, region in person_region_matches(target, after['cast'], new_regions):
        member = old_cast.get(member_id, {})
        if {'region': region} not in member.get('shown_by', []):
            added.setdefault(region, set()).add(member_id)
        elif member.get('kind') != 'person':
            new_people.add(member_id)
        else:
            changed_boxes.update(name for name in (target, region)
                                 if region_point_box(old_regions.get(name)) != region_point_box(new_regions.get(name)))
    changes = [f"{region} added to shown_by of {', '.join(sorted(members))}"
               for region, members in sorted(added.items())]
    if new_people:
        changes.append(f"classifying {', '.join(sorted(new_people))} as person")
    if changed_boxes:
        changes.append(f"changing the bounds of {', '.join(sorted(changed_boxes))}")
    if changes:
        return f"{' and '.join(changes)} {'makes' if len(changes) == 1 else 'make'} {target} count as part of a person. "
    return ''


def validate_edit(before, after, ids, *, input_picks, picks, **validation):
    """Allow inherited findings outside the edit while rejecting new ones there."""
    from bti.visual import check

    selected = set(ids)
    original = {m['id']: m for m in before['moments'] if m['id'] not in selected}
    untouched = {m['id'] for m in after['moments'] if original.get(m['id']) == m}

    def identity(issue):
        # Uncoded findings of the same rule can describe distinct failures at one moment.
        return issue['rule'], issue['moment'], issue.get('code') or issue['message']

    inherited = {identity(i) for i in check.blocking_issues(check.validate(before, picks=input_picks, **validation))}
    issues = check.validate(after, picks=picks, mark_scope=changed_marks(before, after), **validation)
    scoped = []
    for issue in issues:
        affected = issue.get('moments') or [issue.get('moment')]
        if set(affected) <= untouched and issue.get('level') not in check.NON_BLOCKING and issue['rule'] != 'shape':
            if identity(issue) in inherited:
                issue = {**issue, 'level': 'review', 'outside_scope': True}
            else:
                target = issue.get('person_region')
                cause = _person_region_change(target, before, after, input_picks, picks) if target else ''
                fix = 'Revise the edit to resolve this error and leave the out-of-scope moments unchanged.'
                location = (f'Moment {affected[0]} is' if len(affected) == 1
                            else f"Moments {', '.join(affected)} are")
                message = f"{issue['message']} {location} outside the edit scope. The edit introduced this error. {cause}{fix}"
                issue = {**issue, 'message': message, 'fix': fix, 'outside_scope': True}
        scoped.append(issue)
    return scoped


def build_workspace(inp, timing, visual, ids, instruction, *, root=None, repair_regions=False, allow_wanted=True):
    """Prepare the same evidence and checks as planning, plus the edit request."""
    import json
    from bti.visual import workspace
    template = workspace.REPO / 'skills/visual_plan/EDIT.template.md'
    text = template.read_text(encoding='utf-8') if template.exists() else (
        'Edit the visual script in inputs/visual.json for inputs/scope.json. '
        'Follow the planner principles in PLAN.template.md. Write the complete '
        'script to out/visual.json and run {{CHECK_CMD}}.\n')
    if repair_regions:
        text = text.replace('Do not create regions here.', 'When a detail has no region, create it in out/regions.json as described in inputs/PLAN.md. Give it a new name and use that name in the repaired moments.')
    if not allow_wanted:
        text = text.replace('Use existing regions or pool pictures, or add an open wanted picture with a sensible fallback.',
                            'Use existing regions or pool pictures only: this edit cannot add wanted pictures.')
    text += ('\nInspect a detail with `{{CROP_CMD}} --box 0.1,0.1,0.5,0.5 -o look/detail.jpg` '
             'or use `{{CROP_CMD}} --grid -o look/grid.jpg`.\n')
    text += '\n' + CLOSING_VIEW_GUIDANCE + '\n'
    text += '\nOwner request:\n' + instruction + '\n'
    root = workspace.build_plan(inp, timing, root=root, instruction=text)
    workspace._json(root / 'inputs/visual.json', visual)
    workspace._json(root / 'inputs/scope.json', ids)
    import sys
    plan = (workspace.REPO / 'skills/visual_plan/PLAN.template.md').read_text(encoding='utf-8')
    from bti.script.store import read_object
    plan = workspace.render_instruction(plan, (read_object(inp.pdir / 'storyboard.json', 'storyboard') or {}).get('style', 'gae'))
    (root / 'inputs/PLAN.md').write_text(plan, encoding='utf-8')
    context_path = root / 'inputs/context.json'
    context_data = json.loads(context_path.read_text(encoding='utf-8'))
    context_data['made_from'] = visual.get('made_from')
    context_data['repair_regions'] = repair_regions
    context_data['allow_wanted'] = allow_wanted
    context_path.write_text(json.dumps(context_data, ensure_ascii=False), encoding='utf-8')
    # Keep the command the model runs identical to the programmatic gate.
    import stat
    windows = sys.platform == 'win32'
    command = root / ('check.cmd' if windows else 'check')
    if windows:
        command.write_text(f'@echo off\r\nset "PYTHONPATH={workspace.REPO}"\r\n"{sys.executable}" -m bti.visual.edit %*\r\n', encoding='utf-8')
    else:
        command.write_text(f"#!/bin/sh\nPYTHONPATH='{workspace.REPO}' exec '{sys.executable}' -m bti.visual.edit \"$@\"\n", encoding='utf-8')
        command.chmod(command.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return root


_ANIMATION_SPEC_FIELDS = (
    'style', 'title', 'subtitle', 'scene', 'beats', 'cues', 'lines', 'highlight', 'picture_keys',
)


def _animation_spans(visual: dict, aid: str) -> list[tuple[str, int, int]]:
    return [
        (m['id'], m['w0'], m['w1'])
        for m in visual.get('moments') or []
        if isinstance(m, dict) and isinstance(m.get('show'), dict) and m['show'].get('animation') == aid
    ]


def _animations_to_render(before: dict, after: dict) -> set[str]:
    """Return animation IDs in `after` that are new, open, missing a picture, or modified."""
    before_anims = {
        a['id']: a
        for a in before.get('animations') or []
        if isinstance(a, dict) and a.get('id')
    }
    to_render: set[str] = set()
    for anim in after.get('animations') or []:
        if not isinstance(anim, dict):
            continue
        aid = anim.get('id')
        if not aid:
            continue
        prev = before_anims.get(aid)
        if prev is None:
            to_render.add(aid)
            continue
        spec_changed = any(anim.get(field) != prev.get(field) for field in _ANIMATION_SPEC_FIELDS)
        spans_changed = _animation_spans(before, aid) != _animation_spans(after, aid)
        status = anim.get('status')
        if status == 'none' and prev.get('status') == 'none' and not spec_changed and not spans_changed:
            continue
        if status == 'open' or not anim.get('picture') or spec_changed or spans_changed:
            to_render.add(aid)
    return to_render


def scope_issues(root, before, after, ids, context):
    issues = [{'rule': 'scope', 'moment': None, 'message': msg} for msg in check_scope(before, after, ids)]
    old_words = {i for m in before['moments'] if m['id'] in ids for i in range(m['w0'], m['w1'])}
    old_ids = {m['id'] for m in before['moments']}
    for m in after['moments']:
        if m['id'] in ids or m['id'] not in old_ids:
            if not set(range(m['w0'], m['w1'])) <= old_words:
                issues.append({'rule': 'scope', 'moment': m['id'], 'message': 'New or changed moments must stay inside the requested scope.'})
    old_wants = {w['id']: w for w in before.get('wanted', [])}
    if (root / 'out/regions.json').exists() and not context.get('repair_regions'):
        issues.append({'rule': 'scope', 'moment': None, 'message': 'Use an existing region or a wanted picture; new regions are not supported by this edit.'})
    if any(w.get('status') != 'open' or w.get('picture') is not None for w in after.get('wanted', []) if w['id'] not in old_wants):
        issues.append({'rule': 'scope', 'moment': None, 'message': 'New wanted entries must be open with a null picture.'})
    if context.get('allow_wanted') is False and any(w['id'] not in old_wants for w in after.get('wanted', [])):
        issues.append({'rule': 'scope', 'moment': None, 'message': 'This edit cannot add wanted pictures; use an existing region or a pool picture.'})
    new_wants = {w['id']: w for w in after.get('wanted', [])}
    if any(new_wants.get(k) != v for k, v in old_wants.items()):
        issues.append({'rule': 'scope', 'moment': None, 'message': 'Existing wanted entries must remain unchanged.'})
    selected = set(ids)
    old_anims = {a['id']: a for a in before.get('animations', []) if isinstance(a, dict) and a.get('id')}
    new_anims = {a['id']: a for a in after.get('animations', []) if isinstance(a, dict) and a.get('id')}
    inside_anims = {
        m['show']['animation']
        for m in before['moments']
        if m['id'] in selected and isinstance(m.get('show'), dict) and m['show'].get('animation')
    }
    outside_only_anims = {
        m['show']['animation']
        for m in before['moments']
        if m['id'] not in selected and isinstance(m.get('show'), dict) and m['show'].get('animation')
    } - inside_anims
    if any(new_anims.get(aid) != old_anims.get(aid) for aid in outside_only_anims if aid in old_anims):
        issues.append({'rule': 'scope', 'moment': None, 'message': 'Animations used outside the requested scope must remain unchanged.'})
    return issues


def edit_check(root):
    """Run the planner check and enforce the selected edit boundary."""
    import json
    from pathlib import Path
    from bti.visual import check
    root = Path(root)
    try:
        before = json.loads((root / 'inputs/visual.json').read_text(encoding='utf-8'))
        ids = json.loads((root / 'inputs/scope.json').read_text(encoding='utf-8'))
        return check.run_check(root, edit_scope=(before, ids))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {'ok': False, 'issues': [{'rule': 'scope', 'moment': None, 'message': str(exc)}]}


def missing_by_moment(visual, ids, *, before=None):
    """Associate unresolved wants with the original selected moments, including splits."""
    missing = {w['id']: w.get('search', w['id']) for w in visual.get('wanted', []) if w.get('status') == 'none'}
    originals = {m['id']: m for m in (before or visual)['moments'] if m['id'] in ids}
    result = {}
    for moment in visual['moments']:
        show = moment.get('show') or {}
        subjects = [missing[part['want']] for part in show.get('pair', [show]) if part.get('want') in missing]
        if not subjects:
            continue
        for mid, old in originals.items():
            overlaps = (moment.get('line') == old.get('line') and isinstance(moment.get('w0'), int)
                        and isinstance(moment.get('w1'), int) and isinstance(old.get('w0'), int)
                        and isinstance(old.get('w1'), int) and moment['w0'] < old['w1'] and old['w0'] < moment['w1'])
            if moment['id'] == mid or overlaps:
                result[mid] = subjects[0]
    return result


def restore_unreplaced_views(before, visual, fresh_wants):
    """Keep a moment's earlier view if the repair could not find its replacement."""
    from .helpers import resolve_want

    originals = {m['id']: m for m in before['moments']}
    prior_wants = {w['id']: w for w in before['wanted']}
    found = {wid for wid, w in prior_wants.items() if w['status'] == 'found' and w.get('picture')}
    prior_cast = {member['id']: member for member in before['cast']}
    cast = {member['id']: member for member in visual['cast']}
    missing = {wid: w for wid, w in fresh_wants.items() if w['status'] == 'none'}
    kept = []
    for moment in visual['moments']:
        old = originals.get(moment['id'])
        if old is None:
            continue
        show = old['show']
        if not any('picture' in part or 'region' in part or part.get('want') in found for part in show.get('pair', [show])):
            continue
        replacement = moment['show']
        failed = [part['want'] for part in replacement.get('pair', [replacement]) if part.get('want') in missing]
        if not failed:
            continue
        for field in ('show', 'about', 'move', 'from', 'say', 'why', 'about_not_shown'):
            if field in old:
                moment[field] = old[field]
            else:
                moment.pop(field, None)
        places = [resolve_want(part, prior_wants) for part in show.get('pair', [show])]
        # The repair may have removed the depiction that backed the old moment.
        for subject in dict.fromkeys([old.get('about'), *(intent.get('intro') for intent in old['say'])]):
            prior = prior_cast.get(subject)
            if prior is None:
                continue
            if subject not in cast:
                cast[subject] = {**prior, 'shown_by': list(prior['shown_by'])}
                visual['cast'].append(cast[subject])
            else:
                shown = cast[subject]['shown_by']
                shown.extend(place for place in prior['shown_by'] if place in places and place not in shown)
        for place in places:
            picture = place.get('picture')
            if picture in (before.get('captions') or {}):
                visual.setdefault('captions', {}).setdefault(picture, before['captions'][picture])
        for wid in failed:
            query = missing[wid]['search']
            kept.append({'moment': moment['id'], 'want': wid, 'search': query,
                         'note': f'Đã tìm “{query}” nhưng chưa thấy hình phù hợp, nên giữ hình trước đó.'})
    referenced = {part.get('want') for m in visual['moments'] for part in m['show'].get('pair', [m['show']])}
    dropped = {record['want'] for record in kept} - referenced
    visual['wanted'] = [w for w in visual['wanted'] if w['id'] not in dropped]
    return kept


def read_cannot_fix_report(workspace):
    """Read the optional editor report and retain why an answer is unavailable."""
    import json
    import logging
    from pathlib import Path
    try:
        path = Path(workspace) / 'out' / 'cannot_fix.json'
        if path.is_symlink() or path.stat().st_size > 2_000_000:
            raise ValueError('invalid report file')
        doc = json.loads(path.read_text(encoding='utf-8'))
        items = doc['items']
        fields = ('moment', 'finding', 'drawn', 'rule', 'tried')
        if not isinstance(items, list) or any(not isinstance(i, dict) or any(not isinstance(i.get(k), str) for k in fields) for i in items):
            raise ValueError('invalid items')
        return items, None
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        note = 'The edit session did not provide a valid cannot_fix.json.'
        logging.getLogger(__name__).warning(note)
        return [], note


def read_cannot_fix(workspace):
    return read_cannot_fix_report(workspace)[0]


def run_edit(pid, pdir, instruction, scope, *, model, ctx, base_rev=None, repair_regions=False, web_budget=None,
             allow_wanted=True, limits=None, **seams):
    """Run an edit in an existing agent job, including search, save and compose."""
    import json
    from pathlib import Path
    from bti.visual import check, job, projection, repair, store, workspace
    from bti.picks.auto import inputs, search, session, write
    from bti.picks import context, doc, service, websettings
    from bti.script.store import read_object
    from bti.longjob import PartError
    from bti.draft import run as draft_run
    from bti.draft.inputs import DraftError
    from bti.ops import OpError

    pdir = Path(pdir)
    inp = inputs.load(pdir, redo=True, need_targets=False)
    timing = read_object(pdir / 'timing.json', 'timing')
    before = store.load(pdir)
    if not before or not timing:
        raise PartError('validation_failed', 'Cần kịch bản hình và thời gian lời dẫn.')
    timing_lines = {b.get('id') for b in (timing.get('beats') or []) if isinstance(b, dict) and isinstance(b.get('id'), str)}
    if timing_lines and any(m.get('line') not in timing_lines for m in before.get('moments', [])):
        raise PartError('validation_failed', 'Kịch bản hình đang thuộc lời dẫn cũ; hãy viết lại kịch bản hình.')
    rev = store.revision(before)
    if base_rev is not None and base_rev != rev:
        raise PartError('picks_auto_stale', 'Kịch bản hình đã thay đổi.')
    ids = scope_ids(before, scope)
    ws = build_workspace(inp, timing, before, ids, instruction, repair_regions=repair_regions, allow_wanted=allow_wanted)
    limits = session.Limits(**{'minutes': 30, 'steps': 140, 'repairs': 2, **(limits or {})})

    def invoke(root, checker, label):
        def problems():
            report = checker(root)
            return '\n'.join(i['message'] for i in check.blocking_issues(report['issues'])) or None
        try:
            outcome = session.run_session(root, model=model, project_dir=pdir, ctx=ctx, label=label,
                                          limits=limits, check_fn=problems, python=seams.get('python'),
                                          guard_factory=seams.get('guard_factory'), **draft_run.review_lock_options(ctx))
        except DraftError as exc:
            raise PartError(exc.code, session.refuse_text(exc)) from exc
        if outcome.status != 'ok' or problems():
            raise PartError(outcome.code or 'picks_auto_no_output', outcome.message or problems() or 'Agent không viết được kết quả.')

    invoke(ws, edit_check, 'Agent đang sửa kịch bản hình')
    cannot_fix, cannot_fix_note = read_cannot_fix_report(ws)
    visual, planned_regions, _ = check.read_plan_answer(ws, inp.picks, before=before)
    old_ids = {w['id'] for w in before['wanted']}
    fresh = [w for w in visual['wanted'] if w['id'] not in old_ids]
    if any(w.get('status') != 'open' or w.get('picture') is not None for w in fresh):
        raise PartError('validation_failed', 'Hình mới phải có trạng thái open.')
    view = {**visual, 'wanted': fresh}
    found = search.new_state()
    requests = job.search_requests(view) + [r for r in job.map_requests(view) if r['id'][4:] in ids or r['id'][4:] not in {m['id'] for m in before['moments']}]
    if web_budget is None:
        web_cfg = seams.get('web') if isinstance(seams.get('web'), dict) else websettings.for_run()
        web_budget = search.Web(**web_cfg)
    web = web_budget if web_budget.on else None
    for req in requests:
        tried = []
        def track(fn):
            def call(project, query, *args, **kwargs):
                if query not in tried:
                    tried.append(query)
                return fn(project, query, *args, **kwargs)
            return call
        found = search.run(pdir, {}, found, [req], main_key=inp.painting.key, cancelled=ctx.cancelled,
                           progress=ctx.progress, save=lambda _: None,
                           search=track(seams.get('search') or service.search),
                           wiki_search=track(seams.get('wiki_search') or service.search),
                           fetch_thumb=seams.get('fetch_thumb'), web=web)
        row = found['wants'][req['id']]
        row['tried_queries'] = list(dict.fromkeys(tried + row.get('tried_queries', [])))
        if row.get('status') == 'pending' and not ctx.cancelled():
            raise PartError('picks_auto_no_output', 'Việc tìm hình chưa hoàn tất.')
    choices = {}
    if fresh:
        choose_ws = __import__('bti.visual.workspace', fromlist=['build_choose']).build_choose(pdir, view, found, timing=timing)
        invoke(choose_ws, check.run_check, 'Agent đang chọn hình')
        choices = job.usable_choices(view, json.loads((choose_ws / 'out/choice.json').read_text(encoding='utf-8')))
        if web is not None and web.usable():
            import time
            from bti.picks.auto import webround
            first = {'wants': {wid: {'pick': row.get('pick')} for wid, row in choices.items()}}
            found = webround.search_round_two(pdir, job.search_requests(view), found, first,
                     main_key=inp.painting.key, web=web, fetch_thumb=seams.get('fetch_thumb') or search.default_fetch_thumb,
                     clock=seams.get('clock') or time.time, cancelled=ctx.cancelled, progress=ctx.progress,
                     save=lambda _: None, search=seams.get('search'), wiki_search=seams.get('wiki_search'))
            for row in found['wants'].values():
                row['tried_queries'] = list(dict.fromkeys(row.get('tried_queries', []) + (row.get('web') or {}).get('queries', [])))
            new_ids = webround.second_wants(found)
            if new_ids:
                second_view = webround.second_search_view(found, first)
                second_visual = {**view, 'wanted': [w for w in fresh if w['id'] in new_ids]}
                second_ws = __import__('bti.visual.workspace', fromlist=['build_choose']).build_choose(pdir, second_visual, second_view, timing=timing)
                invoke(second_ws, check.run_check, 'Agent đang chọn hình tìm thêm')
                second = job.usable_choices(second_visual, json.loads((second_ws / 'out/choice.json').read_text(encoding='utf-8')))
                for wid, row in second.items():
                    if row['pick'] is not None:
                        row['pick'] = found['round2']['map'][wid][row['pick'] - 1]
                        choices[wid] = row
    if store.revision(store.load(pdir)) != rev or read_object(pdir / 'timing.json', 'timing') != timing or doc.revision(doc.load_or_new(pdir)) != doc.revision(inp.picks):
        raise PartError('picks_auto_stale', 'Dữ liệu đã thay đổi trong lúc agent làm việc.')
    latest = context.narration_view(pdir)
    if latest.get('rev') != inp.narration_rev or not latest.get('approved'):
        raise PartError('picks_auto_stale', 'Lời dẫn đã thay đổi trong lúc agent làm việc.')
    from bti.visual.review import capture_review_baseline
    capture_review_baseline(pdir, visual=before)
    writer = write.Writer(pdir, 'agent:' + model, redo=True)
    resolved = {}
    duplicates = job.duplicate_choices(view, choices, found)
    for wid, choice in choices.items():
        if wid in duplicates:
            ctx.log(f'{wid}: Hình đã được chọn cho {duplicates[wid]}, cần hình khác cho cùng chủ thể.')
            continue
        if choice['pick'] is None:
            continue
        cand = next(c for c in found['wants'][wid]['candidates'] if c['n'] == choice['pick'])
        try:
            ops = [{'op': 'import', 'source': cand['source'], 'source_id': cand['source_id'], 'ref': 'pic'},
                   {'op': 'set_caption', 'asset': '$pic', **caption_fields(choice['caption'])}]
            result = repair.send_caption_batch(writer, ops, 'Agent sửa kịch bản hình: nhập ảnh',
                                               refused=lambda _: ctx.log(f'{wid}: Bỏ chú thích ảnh không hợp lệ.'))
        except OpError as exc:
            if exc.code not in ('import_failed', 'source_rate_limited'):
                raise
            continue
        key = result['created']['refs']['pic']
        from bti.picks import reproductions

        pool = reproductions.mark_pool(doc.load_or_new(pdir), pdir)
        asset = pool['assets'].get(key) or {}
        if reproductions.blocked(key, {**pool, 'assets': {key: {**cand, **asset}}},
                                 reproductions.matches_want(view, timing, wid)):
            ctx.log(f'{wid}: Ảnh trùng với tranh chính, dùng khung dự phòng.')
            continue
        shows = list(dict.fromkeys((asset.get('shows') or []) + choice['shows']))
        writer.send([{'op': 'set_picture_info', 'asset': key, 'shows': shows,
                      'period': choice['period'] if choice['period'] is not None else asset.get('period')}], 'Agent sửa kịch bản hình: thông tin ảnh')
        resolved[wid] = {'status': 'found', 'picture': key}
    updated_fresh = job.apply_choices(view, resolved, found)
    by_id = {w['id']: w for w in updated_fresh['wanted']}
    visual['wanted'] = [by_id.get(w['id'], w) for w in visual['wanted']]
    for index, moment in enumerate(updated_fresh['moments']):
        visual['moments'][index] = moment
    kept_pictures = restore_unreplaced_views(before, visual, by_id)
    maps = {}
    map_notes = []
    for req in requests:
        if not req['id'].startswith('map_'):
            continue
        from bti.visual.maps import resolve_record
        from bti.media.sources.osm import OsmSource
        source = seams.get('map_source') or OsmSource(cache_dir=pdir / 'cache' / 'osm')
        candidates = found.get('wants', {}).get(req['id'], {}).get('candidates', [])
        key, missing = resolve_record(writer, req, candidates, source)
        map_notes.extend('Chưa tìm thấy địa điểm: ' + name for name in missing)
        if not key:
            map_notes.append('Chưa đủ địa điểm cho bản đồ ' + req['id'] + '.')
        if key:
            maps[req['id']] = key
    visual = job.apply_maps(visual, maps)
    rerender_anims = _animations_to_render(before, visual)
    if rerender_anims:
        visual = job.render_planned_animations(
            pdir, visual, timing, inp.painting.key, writer,
            log=ctx.log, cancelled=ctx.cancelled,
            use_real_models=seams.get('use_real_models'),
            renderer=seams.get('render_animation'),
            only_ids=rerender_anims,
        )
    picks = doc.load_or_new(pdir)
    from copy import deepcopy
    key = inp.painting.key
    keep, _ = write.final_regions({'regions': planned_regions}, {})
    region_ops, names, _ = (write.region_ops(key, picks['assets'][key], keep, inp.painting.width, inp.painting.height)
                            if keep else ([], {}, 0))
    if any(name != names.get(name) for name in planned_regions):
        raise PartError('validation_failed', 'Tên vùng trùng hoặc vùng nằm ngoài phần tranh.')
    simulated = deepcopy(picks)
    for op in region_ops:
        simulated['assets'][key].setdefault('regions', {})[op['region']] = repair.stored_region(op)
    validation = workspace.project_validation_inputs(
        pdir, timing, evidence={'facts': inp.facts, 'sources': (ws / 'inputs/sources.md').read_text(encoding='utf-8')})
    def checked(doc):
        return validate_edit(before, doc, ids, input_picks=inp.picks, picks=simulated, **validation)

    if allow_wanted:
        issues = checked(visual)
    else:
        # Preserve links for clip views kept by the review and report the clips it took out.
        visual, issues = repair.keep_found_clips(before, visual, checked)
    if check.blocking_issues(issues):
        check.reject_issues(issues)
    operations = projection.operations(projection.project(visual, timing, key))
    note = 'Agent sửa kịch bản hình: chọn hình theo đoạn'
    if region_ops and len(region_ops) + len(operations) <= 200:
        writer.send(region_ops + operations, note, expected_rev=doc.revision(picks))
    else:
        if region_ops:
            writer.send(region_ops, 'Agent sửa kịch bản hình: thêm vùng chi tiết', expected_rev=doc.revision(picks))
            picks = doc.load_or_new(pdir)
        projection.send_projection(writer, operations, picks, note)
    saved_rev = store.save(pdir, visual, base_rev=rev, actor='agent:' + model, compose=False)
    from bti.compose.api import compose_project
    composed = compose_project(pdir, visual_edit=(saved_rev, before, ids, inp.picks))
    missing_moments = missing_by_moment(visual, ids, before=before)
    missing_moments.update(missing_by_moment(visual, [m['id'] for m in visual['moments']]))
    remaining_wants = [w for w in visual['wanted'] if w['id'] in by_id]
    return {'sentence': 'Đã sửa kịch bản hình và dựng lại storyboard.',
            'missing': job.missing_sentences({'wanted': remaining_wants}) + map_notes + [record['note'] for record in kept_pictures],
            'kept_pictures': kept_pictures, 'web': web_budget.public(),
            'missing_moments': missing_moments, 'compose': composed, 'cannot_fix': cannot_fix, 'cannot_fix_note': cannot_fix_note,
            'issues': [issue for issue in issues if issue.get('outside_scope') or issue.get('code') == 'clip_taken_out']}


def start(pid, pdir, *, instruction, scope, model=None, manager=None, by_run=False, **seams):
    """Start a project-exclusive agent job for a visual edit."""
    from pathlib import Path
    from bti.draft import run as draft_run
    from bti.picks.auto import inputs, session
    from bti.longjob import Part
    from bti.visual import store
    from bti.script.store import read_object
    pdir = Path(pdir)
    if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 2000:
        raise inputs.AutoError('invalid_request', 'Supply an instruction of at most 2000 characters.', 422)
    visual = store.load(pdir)
    if not visual:
        raise inputs.AutoError('validation_failed', 'Visual script is missing.', 409)
    timing = read_object(pdir / 'timing.json', 'timing')
    if timing:
        timing_lines = {b.get('id') for b in (timing.get('beats') or []) if isinstance(b, dict) and isinstance(b.get('id'), str)}
        if timing_lines and any(m.get('line') not in timing_lines for m in visual.get('moments', [])):
            raise inputs.AutoError('validation_failed', 'Visual script references lines from an old narration; run visual.plan again.', 409)
    try:
        scope_ids(visual, scope)
    except (ValueError, KeyError) as exc:
        raise inputs.AutoError('invalid_request', str(exc), 422) from exc
    resolved = draft_run._resolve(pdir, 'picks', model)
    session.check_installed(resolved.model)
    if manager is None:
        from bti.longjob import manager
    other = draft_run.other_agent_job(pid, 'picks', manager, run_ok=by_run)
    if other:
        raise inputs.AutoError('agent_job_running', 'Another agent is working on this project.', 409, job_id=other.get('id'))
    rev = store.revision(visual)
    def run(ctx):
        return run_edit(pid, pdir, instruction, scope, model=resolved.model, ctx=ctx, base_rev=rev, **seams)
    return manager.start(kind='picks', pid=pid, project_dir=pdir,
                         parts=[Part('edit', 'Sửa kịch bản hình', run)],
                         meta={'action': 'edit', 'visual_action': 'edit', 'model': resolved.model, 'agent': resolved.public()})


def main():
    from pathlib import Path
    from bti.visual.check import print_report

    return print_report(edit_check(Path.cwd()))


if __name__ == '__main__':
    raise SystemExit(main())


from fastapi import APIRouter, Body, Request
router = APIRouter(prefix='/api/projects/{pid}/visual')


@router.post('/edit')
def post_edit(pid: str, request: Request, body: dict = Body(...)):
    from bti.editor.common import ApiError
    from bti.editor.picks_api import _pdir
    from bti.picks.auto.inputs import AutoError
    from bti.draft.inputs import DraftError
    from bti.longjob import Busy
    try:
        result = start(pid, _pdir(request, pid), instruction=body.get('instruction'), scope=body.get('scope'),
                       model=body.get('model'), manager=getattr(request.app.state, 'longjob_manager', None))
    except AutoError as exc:
        raise ApiError(exc.status, exc.message, code=exc.code, **exc.extra) from exc
    except DraftError as exc:
        raise ApiError(409, exc.message, code=exc.code) from exc
    except Busy as exc:
        raise ApiError(409, 'An agent job is already running.', code='busy', job_id=exc.job_id) from exc
    return {'job_id': result['id'], 'model': (result.get('meta') or {}).get('model'), 'agent': (result.get('meta') or {}).get('agent')}
