"""Conservative region provenance and references for a visual re-plan."""
from __future__ import annotations


def apply_region_fallbacks(visual, missing_boxes, candidate_boxes):
    """Replace missing views while omitting marks that require the exact target."""
    from collections import Counter

    def area(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    def contains(outer, inner):
        return outer[0] <= inner[0] <= inner[2] <= outer[2] and outer[1] <= inner[1] <= inner[3] <= outer[3]

    candidates = sorted(candidate_boxes, key=lambda name: (area(candidate_boxes[name][0]), name))
    targets = {}
    for name, box in missing_boxes.items():
        targets[name] = next((n for n in candidates if all(contains(b, box) for b in candidate_boxes[n])), None)

    def replace_view(view):
        region = view.get('region')
        if region in targets:
            target = targets[region]
            return {'region': target} if target else {'whole': True}
        if 'else' in view:
            return {**view, 'else': replace_view(view['else'])}
        if 'pair' in view:
            return {'pair': [replace_view(part) for part in view['pair']]}
        return view

    lost_depictions = {}
    for member in visual['cast']:
        places = []
        for place in member['shown_by']:
            view = replace_view(place)
            if 'whole' in view:
                lost_depictions.setdefault(member['id'], []).append(place)
            elif view not in places:
                places.append(view)
        member['shown_by'] = places

    wants = {want['id']: want for want in visual['wanted']}

    def uses_lost_depiction(show, places):
        if 'pair' in show:
            return any(uses_lost_depiction(part, places) for part in show['pair'])
        if 'want' in show and wants[show['want']]['status'] == 'none':
            show = show['else']
        elif 'map' in show and not show['map'].get('picture'):
            show = show['else']
        return show in places

    removed_marks = Counter()
    for moment in visual['moments']:
        show = moment['show']
        moment['show'] = replace_view(show)
        places = lost_depictions.get(moment['about'])
        if places and uses_lost_depiction(show, places):
            moment.setdefault('about_not_shown', 'Không tìm thấy vùng thể hiện chủ thể trong tranh.')
        start = moment['from']
        if start in targets:
            moment['from'] = targets[start] or 'whole'
        intents = []
        for intent in moment['say']:
            if 'point' in intent or 'labels' in intent:
                kind = 'point' if 'point' in intent else 'labels'
                marks = [mark for mark in intent[kind] if mark['region'] not in targets]
                removed_marks.update(mark['region'] for mark in intent[kind] if mark['region'] in targets)
                if marks:
                    intents.append({kind: marks})
            elif 'read' in intent and intent['read']['region'] in targets:
                removed_marks[intent['read']['region']] += 1
            else:
                intents.append(intent)
        moment['say'] = intents

    return [
        f"Không tìm thấy vùng {name}; dùng {target or 'toàn cảnh tranh'}"
        + (f'; bỏ {removed_marks[name]} dấu chỉ hoặc nhãn' if removed_marks[name] else '')
        for name, target in targets.items()
    ]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def region_references(visual, storyboard, names):
    # A matching string is deliberately conservative: ambiguous data keeps a region.
    refs = set(_strings(visual)) & set(names)
    for shot in (storyboard or {}).get('shots', []):
        if shot.get('locked') or shot.get('source') != 'agent' or any(o.get('locked') or o.get('source') != 'agent' for o in shot.get('overlays', []) if isinstance(o, dict)):
            refs.update(set(_strings(shot)) & set(names))
    return refs


def cleanup_names(regions, visual, storyboard, agent_names):
    return set(regions) & set(agent_names) - region_references(visual, storyboard, regions)


def agent_regions(log, asset, current):
    """Only regions proved created by an agent and unchanged by people are eligible.

    Missing historical snapshots or an unlogged edit make provenance unknown.
    """
    known = {}
    for record in log.records('picks'):
        if 'regions:' + asset not in record.get('touched', []):
            continue
        copies = log.copies(record['batch'])
        if not copies:
            known.clear()
            continue
        before, after = copies
        old = before.get('assets', {}).get(asset, {}).get('regions', {})
        new = after.get('assets', {}).get(asset, {}).get('regions', {})
        for name in set(old) | set(new):
            if old.get(name) == new.get(name):
                continue
            if name not in old and name in new and str(record.get('actor', '')).startswith('agent:'):
                known[name] = new[name]
            elif name in known and old.get(name) == known[name] and str(record.get('actor', '')).startswith('agent:') and name in new:
                known[name] = new[name]
            else:
                known.pop(name, None)
    return {name for name, value in known.items() if current.get(name) == value}


def replacement_batch(current, asset, removed, additions, projection, *, keep_beats=None):
    """Keep region and affected line changes in the same undoable batch."""
    affected = {bid for bid, beat in current.get('beats', {}).items()
                if (keep_beats is None or bid in keep_beats)
                and any(item.get('asset') == asset and item.get('region') in removed
                        for item in beat.get('items', []))}
    # Subject changes must be paired with the final line so the batch validates
    # and a later projection does not make its undo conflict.
    for op in projection:
        if op.get('op') == 'set_about':
            beat = current.get('beats', {}).get(op['beat'], {})
            if (beat.get('about') or []) != op.get('about', []):
                affected.add(op['beat'])
    available = {op.get('beat') for op in projection if op.get('op') == 'set_picks'}
    if affected - available:
        raise ValueError('Cannot replace regions referenced by lines absent from the new script.')
    has_stale_cleanup = any(op.get('op') == 'remove_stale_beats' for op in projection)
    batch = ([{'op': 'remove_stale_beats'}] if has_stale_cleanup else []) + [
        {'op': 'remove_region', 'asset': asset, 'region': name} for name in sorted(removed)] + additions
    rest = []
    for op in projection:
        if op.get('op') == 'remove_stale_beats':
            continue
        if op['op'] == 'set_subjects' or op.get('beat') in affected:
            batch.append(op)
        else:
            rest.append(op)
    return batch, rest
