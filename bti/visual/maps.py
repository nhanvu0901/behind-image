"""Resolve the place names of a visual-script map using OpenStreetMap."""
from __future__ import annotations


def resolve_places(names, source):
    places, missing = [], []
    for index, query in enumerate(names):
        # Network failures must propagate, not masquerade as an unknown place.
        if hasattr(source, "resolve_coordinates"):
            hit = source.resolve_coordinates(query)
        else:
            hits = source.search(query)
            hit = hits[0] if hits else None
        try:
            lon, lat = float(hit['_lon']), float(hit['_lat'])
            if not (-180 <= lon <= 180 and -85 <= lat <= 85):
                raise ValueError('coordinates outside map bounds')
        except (KeyError, TypeError, ValueError):
            missing.append(query)
            continue
        places.append({'id': 'p%d' % (index + 1), 'name': query.split(',', 1)[0].strip(), 'lonlat': [lon, lat]})
    return places, missing


def resolve_record(writer, request, candidates, source):
    """Resolve every script place, import one map asset, then store the journey."""
    from bti.ops import OpError
    places, missing = resolve_places(request['places'], source)
    if len(places) < 2:
        return None, missing
    candidate = candidates[0] if candidates else None
    if not candidate:
        for query in request['places']:
            if query in missing:
                continue
            hits = source.search(query)
            if hits and hits[0].get('source_id'):
                candidate = {'source': 'osm', 'source_id': hits[0]['source_id']}
                break
    if not candidate:
        return None, missing
    try:
        result = writer.send([{'op': 'import', 'source': candidate['source'], 'source_id': candidate['source_id'], 'ref': 'map'}], 'Nhập bản đồ')
    except OpError as exc:
        if exc.code not in ('import_failed', 'source_rate_limited'):
            raise
        return None, missing
    result = writer.send([{'op': 'set_map_places', 'asset': result['created']['refs']['map'],
                           'places': places, 'missing': missing, 'ref': 'journey'}], 'Lưu địa điểm bản đồ')
    return result['created']['refs']['journey'], missing


def unresolved(visual, picks):
    """Return maps whose referenced pool record lacks a usable journey."""
    for moment in visual.get('moments', []):
        spec = moment.get('show', {}).get('map')
        if not isinstance(spec, dict):
            continue
        record = picks.get('assets', {}).get(spec.get('picture'), {})
        if len(record.get('places') or []) < 2:
            yield moment


def resolve_project(project, actor, *, source=None):
    """Resolve existing script maps through the normal picks operations and recompose."""
    from bti.visual import store
    from bti.picks import doc
    from bti.picks.auto.write import Writer
    from bti.media.sources.osm import OsmSource
    from bti.compose.api import compose_project
    visual = store.load(project)
    if visual is None:
        raise ValueError('visual script is missing')
    revision = store.revision(visual)
    picks = doc.load_or_new(project)
    source = source or OsmSource(cache_dir=project / 'cache' / 'osm')
    writer = Writer(project, actor, redo=True)
    notes = []
    for moment in list(unresolved(visual, picks)):
        spec = moment['show']['map']
        places, missing = resolve_places(spec['places'], source)
        notes.extend('%s: %s not found' % (moment['id'], name) for name in missing)
        if len(places) < 2:
            notes.append('%s: fewer than two places; used fallback' % moment['id'])
            spec.pop('picture', None)
            continue
        key = spec.get('picture')
        if key not in picks['assets']:
            hits = next((found for query in spec['places'] if query not in missing for found in [source.search(query)] if found), [])
            if not hits:
                notes.append('%s: map record unavailable' % moment['id'])
                continue
            result = writer.send([{'op': 'import', 'source': 'osm', 'source_id': hits[0]['source_id'], 'ref': 'map'}], 'Tìm bản đồ')
            key = result['created']['refs']['map']
        result = writer.send([{'op': 'set_map_places', 'asset': key, 'places': places, 'missing': missing, 'ref': 'journey'}], 'Lưu địa điểm bản đồ')
        spec['picture'] = result['created']['refs']['journey']
        picks = doc.load_or_new(project)
    store.save(project, visual, base_rev=revision, actor=actor, compose=False)
    composed = compose_project(project)
    return {'notes': notes, 'compose': composed}
