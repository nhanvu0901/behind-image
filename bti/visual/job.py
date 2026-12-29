"""Building blocks of the visual planning job."""
from __future__ import annotations

import copy
import hashlib
import math

from bti.picks.doc import caption_fields, caption_value_valid


_HISTORICAL_CONTEXT_KINDS = frozenset(('portrait', 'work', 'place', 'object', 'document'))


def _normalize_wider(w: dict, subject_name: str) -> list[dict]:
    """Normalize optional `wider` entries into webround's `{step, search, kind, what}` shape."""
    raw = w.get('wider')
    out: list[dict] = []
    alt = [' '.join(q.split()) for q in (w.get('alt') or []) if isinstance(q, str) and q.strip()]
    primary_cf = {' '.join(str(w.get('search') or '').split()).casefold()}
    if alt:
        primary_cf.add(alt[0].casefold())
    if isinstance(raw, list):
        for entry in raw:
            if len(out) >= 2:
                break
            if isinstance(entry, str):
                q = ' '.join(entry.split())
                step = 2 + len(out)
                kind = w['kind']
                what = subject_name
            elif isinstance(entry, dict):
                raw_search = entry.get('search')
                if not isinstance(raw_search, str):
                    continue
                q = ' '.join(raw_search.split())
                raw_step = entry.get('step')
                try:
                    step = int(raw_step) if raw_step is not None and not isinstance(raw_step, bool) else (2 + len(out))
                except (TypeError, ValueError):
                    step = 2 + len(out)
                if step not in (2, 3):
                    step = 2 + len(out)
                kind = entry.get('kind') if isinstance(entry.get('kind'), str) else w['kind']
                what = entry.get('what') if isinstance(entry.get('what'), str) and entry.get('what').strip() else subject_name
            else:
                continue
            if not q or q.casefold() in primary_cf or q.casefold() in {x['search'].casefold() for x in out}:
                continue
            out.append({'step': step, 'search': q, 'kind': kind, 'what': what})
        return out
    # No explicit `wider`: for historical context wants, synthesize a clean step-2 fallback
    # from a second alt query or a distinct concise subject name (avoiding duplicates with search/alt[0]).
    if w.get('kind') in _HISTORICAL_CONTEXT_KINDS and w.get('period', 'then') == 'then':
        cand_queries = []
        if len(alt) >= 2:
            cand_queries.append(alt[1])
        subj = ' '.join(str(subject_name or '').split())
        if subj and len(subj.split()) <= 6:
            cand_queries.append(subj)
        for q in cand_queries:
            if len(out) >= 2:
                break
            if q.casefold() not in primary_cf and q.casefold() not in {x['search'].casefold() for x in out}:
                out.append({'step': 2 + len(out), 'search': q, 'kind': w['kind'], 'what': subject_name})
    return out


def search_requests(visual: dict) -> list[dict]:
    """Translate each wanted picture once to the existing search vocabulary."""
    members = {c['id']: c for c in visual['cast']}
    out = []
    for n, w in enumerate(visual['wanted'], 1):
        line = next((m['line'] for m in visual['moments'] if any(part.get('want') == w['id'] for part in [m['show'], *m['show'].get('pair', [])])), '')
        subject_name = members[w['subject']]['name']
        row = {'id': w['id'], 'beat': line, 'n': n, 'type': 'clip' if w['kind'] == 'clip' else 'context', 'kind': w['kind'],
               'what': subject_name, 'entity': subject_name,
               'search': w['search'], 'alt': w['alt'], 'period': w['period'], 'kinds': ['outside']}
        wider = _normalize_wider(w, subject_name)
        if wider:
            row['wider'] = wider
        if w['kind'] == 'clip' and w.get('refused'):
            row['refused'] = list(w['refused'])
        out.append(row)
    return out


def apply_choices(visual: dict, choices: dict, search: dict) -> dict:
    out = copy.deepcopy(visual)
    for w in out['wanted']:
        result = choices.get(w['id'], {})
        found = result.get('status') == 'found' and result.get('picture') and not lacks_required_detail(w, result)
        w['status'] = 'found' if found else 'none'
        w['picture'] = result['picture'] if found else None
        w.pop('part_region', None)
        if found and result.get('part_region'):
            w['part_region'] = result['part_region']
        w['tried'] = list(search.get('wants', {}).get(w['id'], {}).get('tried_queries') or [])
    wants = {w['id']: w for w in out['wanted']}
    cast = {c['id']: c for c in out.get('cast', [])}
    for moment in out.get('moments', []):
        show = moment.get('show', {})
        member = cast.get(moment.get('about'), {})
        parts = show.get('pair', [show])
        places = member.get('shown_by', [])
        visible = any(part in places or (part.get('want') in wants and wants[part['want']]['status'] == 'found'
                      and wants[part['want']]['subject'] == moment.get('about')) or part.get('else') in places for part in parts)
        for part in parts:
            want = wants.get(part.get('want'))
            if want and want['status'] == 'none' and moment.get('about') == want['subject'] and not visible:
                moment.setdefault('about_not_shown', 'Chưa có hình dùng được; dùng hình dự phòng.')
    return out


def missing_sentences(visual: dict) -> list[str]:
    return [f"Chưa có hình dùng được cho {w.get('search', w['id'])}. Đã thử: {', '.join(w.get('tried') or []) or 'chưa có từ khóa'}."
            for w in visual['wanted'] if w.get('status') == 'none']


def lacks_required_detail(want: dict, choice: dict) -> bool:
    return bool(want.get('must_show')) and choice.get('shows_it') is False


def usable_choices(visual: dict, choices: dict) -> dict:
    """Turn a candidate that explicitly lacks the required detail into a missing choice before search or import."""
    wants = {want['id']: want for want in visual['wanted']}
    return {wid: {**row, 'pick': None} if lacks_required_detail(wants.get(wid, {}), row) else row
            for wid, row in choices.items()}


def store_choice_region(writer, want, choice, key, asset, log):
    """Store an optional chooser box through the picks region check and typed operations."""
    from bti.picks import service
    from bti.picks.auto.shapes import region_name
    from bti.visual.schema import PART_REGION_PREFIX, PART_VIEW_KINDS

    if 'box' not in choice:
        return None
    box = choice['box']
    wid = want['id']
    if (want.get('kind') not in PART_VIEW_KINDS or not want.get('must_show')
            or choice.get('shows_it') is not True or asset.get('kind') == 'video'):
        return None
    width, height = asset.get('width'), asset.get('height')
    if not width or not height:
        log(f'{wid}: Bỏ box vì chưa biết kích thước ảnh.')
        return None
    x0, y0, x1, y1 = box
    region = {'x': (x0 + x1) * width / 2, 'y': (y0 + y1) * height / 2,
              'rx': (x1 - x0) * width / 2, 'ry': (y1 - y0) * height / 2, 'label': ''}
    if not region['rx'] or not region['ry']:
        log(f'{wid}: detail_insufficient_pixels; vùng ảnh quá nhỏ, dùng ảnh toàn cảnh.')
        return None
    # Include the geometry so a changed choice never overwrites a previous region.
    digest = hashlib.sha256(repr((wid, region)).encode()).hexdigest()[:11].upper()
    base = PART_REGION_PREFIX + digest
    existing = asset.get('regions') or {}
    name = next((n for n, value in existing.items()
                 if (n == base or n.startswith(base + '_')) and value == region), None)
    if name:
        return name
    name = region_name(base, set(existing))
    try:
        checked = service.check_regions({**existing, name: region}, asset)[name]
    except service.PicksError:
        log(f'{wid}: Bỏ box vì vùng ảnh không hợp lệ.')
        return None
    writer.send([{'op': 'set_region', 'asset': key, 'region': name, **checked}],
                'Agent viết kịch bản hình: vùng trên ảnh mượn')
    return name


def _clip_choice_errors(wid: str, row: dict, candidates: list[dict]) -> list[str]:
    from bti.picks.auto.clips import MIN_SPAN, MAX_SPAN

    errors = []
    candidate = next((c for c in candidates if type(row['pick']) is int and c['n'] == row['pick']), None)
    if not candidate or not candidate.get('clip_window'):
        errors.append(f'{wid}: choose a clip candidate number on its sheet')
    start, end = row.get('start'), row.get('end')
    if not (type(start) in (int, float) and type(end) in (int, float)
            and 0 <= start < end < math.inf and MIN_SPAN - 1e-6 <= end - start <= MAX_SPAN + 1e-6):
        errors.append(f'{wid}: choose a clip span of 4 to 10 seconds in source time')
    elif candidate and candidate.get('clip_window'):
        first, last = candidate['clip_window']
        if start < first - 1e-6 or end > last + 1e-6:
            errors.append(f'{wid}: keep the span inside the candidate’s preview window')
    if not caption_value_valid(row.get('caption')):
        errors.append(f'{wid}: supply a short title and, if known, a distinct maker or place and date line')
    return errors


def duplicate_choices(visual: dict, choices: dict, search: dict) -> dict[str, str]:
    """Map each later want to the earlier want selecting the same source picture for its subject."""
    used = {}
    duplicates = {}
    for want in visual["wanted"]:
        wid = want["id"]
        choice = choices.get(wid)
        pick = choice.get("pick") if isinstance(choice, dict) else None
        if pick is None or lacks_required_detail(want, choice):
            continue
        candidates = search.get("wants", {}).get(wid, {}).get("candidates", [])
        candidate = next((row for row in candidates if row["n"] == pick), {})
        if not candidate.get("source_id"):
            continue
        key = (want.get("subject"), candidate.get("source"), candidate["source_id"])
        previous = used.setdefault(key, wid)
        if previous != wid:
            duplicates[wid] = previous
    return duplicates


def choice_errors(choice: dict, visual: dict, search: dict) -> list[str]:
    if not isinstance(choice, dict):
        return ['choice must be an object keyed by wanted id']
    errors = []
    ids = {c['id'] for c in visual['cast']}
    for w in visual['wanted']:
        wid = w['id']
        row = choice.get(wid)
        if not isinstance(row, dict) or 'pick' not in row:
            errors.append(f'{wid}: supply a choice or null')
            continue
        if 'shows_it' in row and not isinstance(row['shows_it'], bool):
            errors.append(f'{wid}: shows_it must be true or false')
        if row['pick'] is None or lacks_required_detail(w, row):
            continue
        candidates = search.get('wants', {}).get(wid, {}).get('candidates', [])
        if w.get('kind') == 'clip':
            errors.extend(_clip_choice_errors(wid, row, candidates))
        else:
            if not any(c['n'] == row['pick'] for c in candidates):
                errors.append(f'{wid}: choose a candidate number on its sheet')
            if not caption_value_valid(row.get('caption')):
                errors.append(f'{wid}: supply a short picture title and, if known, a distinct maker or place and date line')
        if not isinstance(row.get('shows'), list) or any(i not in ids for i in row['shows']):
            errors.append(f'{wid}: shows must list known cast ids')
        if row.get('period') not in ('then', 'later', 'today', None) or 'period' not in row:
            errors.append(f'{wid}: period must be then, later, today or null')
    for wid, previous in duplicate_choices(visual, choice, search).items():
        errors.append(f"{wid}: choose a different source picture from {previous} for the same subject, or choose null.")
    if set(choice) - {w['id'] for w in visual['wanted']}:
        errors.append('remove unrecognized wanted ids')
    return errors


def map_requests(visual: dict) -> list[dict]:
    out = []
    for m in visual['moments']:
        show = m['show']
        if 'map' not in show or show['map'].get('picture'):
            continue
        places = show['map']['places']
        out.append({'id': 'map_' + m['id'], 'beat': m['line'], 'n': 1, 'type': 'map', 'places': places,
                    'place': places[0], 'what': places[0]})
    return out


def apply_maps(visual: dict, keys: dict) -> dict:
    out = copy.deepcopy(visual)
    for m in out['moments']:
        if 'map' in m['show'] and keys.get('map_' + m['id']):
            m['show']['map']['picture'] = keys['map_' + m['id']]
    return out


def _trim_caption_line(text: str, limit: int) -> str:
    clean = ' '.join(str(text or '').split()).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(' ', 1)[0].strip()
    return (cut or clean[:limit]).rstrip(' ,;:-—–')


def _animation_caption(anim: dict) -> dict | str:
    """Build a short English caption dict/string for an imported generated animation."""
    from bti.compose.text_guard import has_vietnamese
    from bti.picks.doc import CAPTION_BY_MAX, CAPTION_MAX, caption_valid, caption_value_valid

    title = _trim_caption_line(anim.get('title') or '', CAPTION_MAX)
    if not title or has_vietnamese(title) or not caption_valid(title):
        return ''
    sub = _trim_caption_line(anim.get('subtitle') or '', CAPTION_BY_MAX)
    if sub and not has_vietnamese(sub) and caption_value_valid({'title': title, 'by': sub}):
        return {'title': title, 'by': sub}
    return title


ANIMATION_DURATION_CUSHION_S = 0.6


def _valid_word_span(moment: object, n_words: int) -> tuple[int, int] | None:
    if not isinstance(moment, dict):
        return None
    w0, w1 = moment.get('w0'), moment.get('w1')
    if (
        isinstance(w0, int) and isinstance(w1, int)
        and not isinstance(w0, bool) and not isinstance(w1, bool)
        and 0 <= w0 < w1 <= n_words
    ):
        return w0, w1
    return None


def _animation_runs(visual: dict, timing: dict, anim_id: str) -> list[tuple[float, float, int, int]]:
    """Return contiguous runs `(run_start_s, slot_end_s, first_w0, last_w1)` for `anim_id`."""
    words = timing.get('words') or []
    moments = visual.get('moments') or []
    n_words = len(words)
    lead_starts = sorted(
        float(ch['lead']['start'])
        for ch in (timing.get('chapters') or [])
        if isinstance(ch, dict)
        and isinstance(ch.get('lead'), dict)
        and isinstance(ch['lead'].get('start'), (int, float))
        and not isinstance(ch['lead'].get('start'), bool)
    )

    def _matches(moment: object) -> bool:
        if not isinstance(moment, dict):
            return False
        show = moment.get('show')
        return isinstance(show, dict) and show.get('animation') == anim_id

    runs: list[tuple[float, float, int, int]] = []
    idx = 0
    while idx < len(moments):
        if not _matches(moments[idx]):
            idx += 1
            continue
        start_idx = idx
        while idx + 1 < len(moments) and _matches(moments[idx + 1]):
            idx += 1
        end_idx = idx
        idx += 1

        spans = [sp for m in moments[start_idx:end_idx + 1] if (sp := _valid_word_span(m, n_words)) is not None]
        if not spans:
            continue
        run_start = float(words[spans[0][0]]['s'])
        speech_end = float(words[spans[-1][1] - 1]['e'])
        slot_end = speech_end
        if end_idx + 1 < len(moments):
            nxt_span = _valid_word_span(moments[end_idx + 1], n_words)
            if nxt_span is not None:
                slot_end = max(speech_end, float(words[nxt_span[0]]['s']))
        for ls in lead_starts:
            if speech_end <= ls < slot_end:
                slot_end = ls
                break
        if slot_end > run_start:
            runs.append((run_start, slot_end, spans[0][0], spans[-1][1]))
    return runs


def animation_duration(visual: dict, timing: dict, anim_id: str) -> float:
    """Compute true timeline duration across contiguous runs referencing `anim_id`.

    For each contiguous run `[start_idx .. end_idx]`, spans from the start of
    `moments[start_idx]` to the start of the next moment `moments[end_idx + 1]`
    (respecting any chapter lead mark in between), or the final word end when
    `end_idx` is the last moment. Includes inter-moment silence pauses plus a
    small safety cushion so slight rounding/retimes never under-render.
    """
    total = sum(max(0.0, slot_end - run_start) for run_start, slot_end, _, _ in _animation_runs(visual, timing, anim_id))
    if total <= 0.0:
        return 0.0
    return total + ANIMATION_DURATION_CUSHION_S


def animation_timeline(visual: dict, timing: dict, anim_id: str):
    """Compute exact 3-act `AnimationTimeline` before `ANIMATION_DURATION_CUSHION_S`."""
    from bti.visual.animations.common import AnimationTimeline

    runs = _animation_runs(visual, timing, anim_id)
    if not runs:
        return None
    content_s = sum(max(0.0, slot_end - run_start) for run_start, slot_end, _, _ in runs)
    if content_s <= 0.0:
        return None

    fallback = (0.0, content_s / 3.0, 2.0 * content_s / 3.0)
    anim = next((a for a in (visual.get('animations') or []) if isinstance(a, dict) and a.get('id') == anim_id), None)
    words = timing.get('words') or []
    cues = anim.get('cues') if isinstance(anim, dict) else None
    if not isinstance(cues, list) or len(cues) != 3 or not words:
        return AnimationTimeline(content_s=content_s, act_starts_s=fallback)

    cue_words = [c.get('word') for c in cues if isinstance(c, dict)]
    if (
        len(cue_words) != 3
        or any(not isinstance(w, int) or isinstance(w, bool) or not (0 <= w < len(words)) for w in cue_words)
        or not (cue_words[0] < cue_words[1] < cue_words[2])
    ):
        return AnimationTimeline(content_s=content_s, act_starts_s=fallback)

    def _word_rel_time(word_idx: int) -> float | None:
        offset = 0.0
        for run_start, slot_end, w0, w1 in runs:
            if w0 <= word_idx < w1:
                return offset + (float(words[word_idx]['s']) - run_start)
            offset += max(0.0, slot_end - run_start)
        return None

    raw1 = _word_rel_time(cue_words[1])
    raw2 = _word_rel_time(cue_words[2])
    if raw1 is None or raw2 is None:
        return AnimationTimeline(content_s=content_s, act_starts_s=fallback)

    if content_s >= 2.4:
        act1 = max(0.8, min(content_s - 1.6, raw1))
        act2 = max(act1 + 0.8, min(content_s - 0.8, raw2))
    else:
        step = content_s / 3.0
        act1 = max(step * 0.5, min(content_s - step, raw1))
        act2 = max(act1 + step * 0.5, min(content_s - step * 0.25, raw2))
    return AnimationTimeline(content_s=content_s, act_starts_s=(0.0, act1, act2))


def _pixel_box_from_region(reg: object) -> tuple[float, float, float, float] | None:
    """Convert a picks.json ellipse region {x, y, rx, ry} into a pixel bbox (x0, y0, x1, y1)."""
    if not isinstance(reg, dict):
        return None
    x, y, rx, ry = reg.get('x'), reg.get('y'), reg.get('rx'), reg.get('ry')
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (x, y, rx, ry)):
        return None
    fx, fy, frx, fry = float(x), float(y), float(rx), float(ry)
    if not all(math.isfinite(v) for v in (fx, fy, frx, fry)) or frx <= 0.0 or fry <= 0.0:
        return None
    return (fx - frx, fy - fry, fx + frx, fy + fry)


def _extract_main_heads(visual: dict, main_asset: dict, main_image) -> list[tuple[float, float, float, float]]:
    """Extract normalized [0..1] head boxes for the main painting from visual.json and picks.json."""
    from PIL import Image
    from bti.visual.views import annotated_heads

    if not isinstance(main_asset, dict):
        return []
    w, h = main_asset.get('width'), main_asset.get('height')
    valid_dims = (
        not isinstance(w, bool) and isinstance(w, (int, float)) and math.isfinite(w) and w > 0
        and not isinstance(h, bool) and isinstance(h, (int, float)) and math.isfinite(h) and h > 0
    )
    if not valid_dims:
        if main_image is None:
            return []
        try:
            with Image.open(main_image) as im:
                w, h = im.size
        except Exception:
            return []
        if not w or not h:
            return []
    img_w, img_h = float(w), float(h)

    regions = main_asset.get('regions')
    if not isinstance(regions, dict):
        regions = {}

    raw_boxes: list[tuple[float, float, float, float]] = []
    vis_heads = visual.get('heads') if isinstance(visual, dict) else None
    if isinstance(vis_heads, (list, tuple)) and vis_heads:
        for name in vis_heads:
            if isinstance(name, str) and name in regions:
                box = _pixel_box_from_region(regions[name])
                if box is not None:
                    raw_boxes.append(box)
    if not raw_boxes:
        for box in annotated_heads(main_asset).values():
            if isinstance(box, (tuple, list)) and len(box) == 4:
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
                    continue
                vals = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
                if all(math.isfinite(v) for v in vals) and vals[2] > vals[0] and vals[3] > vals[1]:
                    raw_boxes.append(vals)

    out: list[tuple[float, float, float, float]] = []
    for x0, y0, x1, y1 in raw_boxes:
        nx0 = max(0.0, min(1.0, x0 / img_w))
        ny0 = max(0.0, min(1.0, y0 / img_h))
        nx1 = max(0.0, min(1.0, x1 / img_w))
        ny1 = max(0.0, min(1.0, y1 / img_h))
        if nx1 > nx0 and ny1 > ny0:
            norm = (nx0, ny0, nx1, ny1)
            if norm not in out:
                out.append(norm)
    return out


def render_planned_animations(pdir, visual: dict, timing: dict, main_key: str, writer, *, log=None, cancelled=None, use_real_models=None, renderer=None, only_ids: set[str] | frozenset[str] | None = None) -> dict:
    """Render every used animation explicitly planned in `visual['animations']` (Cách A).

    Never invents fallback animations for failed single-image `wanted` searches.
    On any render/import failure, marks the entry `status='none'` and `picture=None`
    so moments cleanly fall back to `show['else']`.
    """
    import inspect
    import json
    import os
    import tempfile
    from pathlib import Path
    from bti.media import clips as media_clips
    from bti.picks import doc
    from bti.visual import animate, repair

    animations = visual.get('animations') or []
    if not animations:
        return visual
    pdir = Path(pdir)
    out = copy.deepcopy(visual)
    log_fn = log or (lambda _msg: None)
    cancel_fn = cancelled or (lambda: False)
    if use_real_models is None:
        use_real_models = os.environ.get('BTI_NO_REAL_MODELS') != '1'
    render_fn = renderer or animate.render_animation

    wants_by_id = {w['id']: w for w in out.get('wanted') or [] if isinstance(w, dict) and w.get('id')}
    cache_root = pdir / 'cache' / 'animations'

    for anim in out['animations']:
        if cancel_fn():
            break
        aid = anim.get('id')
        if not aid:
            continue
        if only_ids is not None and aid not in only_ids:
            continue
        duration_s = animation_duration(out, timing, aid)
        if duration_s <= 0.0:
            continue
        current = doc.load_or_new(pdir)
        assets = current.get('assets') or {}
        main_asset = assets.get(main_key) or {}
        main_rel = main_asset.get('file')
        main_image = (pdir / main_rel) if main_rel and (pdir / main_rel).is_file() else None
        main_heads = _extract_main_heads(out, main_asset, main_image)

        pool_images: list[Path] = []
        seen_paths: set[str] = set()

        def add_image(asset_key: str) -> None:
            rec = assets.get(asset_key) or {}
            if rec.get('kind') == 'video':
                return
            rel = rec.get('file')
            if not rel:
                return
            cand = pdir / rel
            if not cand.is_file():
                return
            norm = str(cand.resolve())
            if norm not in seen_paths:
                seen_paths.add(norm)
                pool_images.append(cand)

        for ref in anim.get('picture_keys') or []:
            if ref in wants_by_id:
                w = wants_by_id[ref]
                if w.get('status') == 'found' and w.get('picture'):
                    add_image(w['picture'])
            elif ref in assets:
                add_image(ref)

        if anim.get('style') in ('gallery_wall', 'sketchbook_folio') and len(pool_images) < 2:
            for k in assets:
                if k == main_key:
                    continue
                add_image(k)
                if len(pool_images) >= 4:
                    break

        try:
            cache_root.mkdir(parents=True, exist_ok=True)
            timeline = animation_timeline(out, timing, aid)
            with tempfile.TemporaryDirectory(prefix=f'{aid}-', dir=cache_root) as td:
                tmp_mp4 = Path(td) / f'{aid}.mp4'
                render_kwargs = {
                    'project_dir': pdir,
                    'main_image': main_image,
                    'pool_images': pool_images,
                    'main_heads': main_heads,
                    'use_real_models': bool(use_real_models),
                }
                sig = inspect.signature(render_fn)
                if 'timeline' in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    render_kwargs['timeline'] = timeline
                log_fn(f'{aid}: Đang dựng hoạt họa ({anim.get("style")})...')
                render_fn(anim, duration_s, tmp_mp4, **render_kwargs)
                timeline_sig = (
                    {
                        'content_s': round(timeline.content_s, 2),
                        'act_starts_s': [round(x, 2) for x in timeline.act_starts_s],
                    }
                    if timeline is not None else None
                )
                sig_payload = json.dumps({
                    'renderer_version': 2,
                    'id': aid,
                    'style': anim.get('style'),
                    'title': anim.get('title'),
                    'subtitle': anim.get('subtitle'),
                    'scene': anim.get('scene'),
                    'beats': anim.get('beats'),
                    'cues': anim.get('cues'),
                    'lines': anim.get('lines'),
                    'highlight': anim.get('highlight'),
                    'picture_keys': anim.get('picture_keys'),
                    'timeline': timeline_sig,
                    'dur': round(duration_s, 1),
                }, sort_keys=True)
                ident = f'anim:{aid}:{hashlib.sha256(sig_payload.encode()).hexdigest()[:12]}'
                cap_value = _animation_caption(anim)
                cap_title = cap_value['title'] if isinstance(cap_value, dict) else (cap_value or str(anim.get('title') or aid))
                credit = {
                    'title': cap_title,
                    'author': 'Behind the Image Studio',
                    'source': 'animation',
                    'by': cap_value['by'] if isinstance(cap_value, dict) else '',
                    'style': anim.get('style'),
                    'flag': None,
                }
                stored = media_clips.store_clip(pdir, ident, tmp_mp4, credit, require_root=False)
            ops = [{'op': 'import', 'source': 'web', 'source_id': ident, 'ref': 'anim'}]
            if cap_value:
                ops.append({'op': 'set_caption', 'asset': '$anim', **caption_fields(cap_value)})
            res = repair.send_caption_batch(
                writer,
                ops,
                f'Agent viết kịch bản hình: hoạt họa {aid}',
                prefetched={0: stored},
                refused=lambda _: log_fn(f'{aid}: Bỏ chú thích hoạt họa không hợp lệ.'),
            )
            asset_key = res['created']['refs']['anim']
            anim['status'] = 'ready'
            anim['picture'] = asset_key
            log_fn(f'{aid}: Đã dựng xong hoạt họa -> {asset_key}.')
        except Exception as exc:
            log_fn(f'{aid}: Không thể dựng hoạt họa ({exc}); dùng hình dự phòng.')
            anim['status'] = 'none'
            anim['picture'] = None
    return out


def start(pid, pdir, *, model=None, manager=None, by_run=False, afresh=False, **seams):
    """Start a visual-script job using the project's picks agent."""
    import json
    import time
    from pathlib import Path
    from bti.draft import run as draft_run
    from bti.longjob import Part, PartError
    from bti.picks.auto import clips, inputs, session, search, write
    from bti.picks import doc
    from bti.visual import check, checkpoint, projection, repair, store, workspace
    from bti.script.store import read_object
    from bti.voice.files import read_manifest
    from bti.visual.timing_est import estimate_timing, voice_plan

    pdir = Path(pdir)
    inp = inputs.load(pdir, redo=True, need_targets=False)
    if manager is None:
        from bti.longjob import manager
    voice_active = manager.active(pid, 'voice')

    def current_manifest():
        manifest = read_manifest(pdir) or {}
        sig = (manifest.get('assembled') or {}).get('sig')
        if not (sig and (manifest.get('timing') or {}).get('sig') == sig
                and manifest.get('narration_rev') == inp.narration_rev):
            return False
        saved_plan = manifest.get('plan')
        if saved_plan:
            # Timing also becomes stale when the owner's voice settings or
            # pronunciation change without editing the narration.
            return voice_plan(pdir, saved_plan.get('provider')).assemble_sig == sig
        return True

    using_estimated_timing = voice_active is not None
    if using_estimated_timing:
        timing = estimate_timing(pdir)
    else:
        timing = read_object(pdir / 'timing.json', 'timing')
        # Older projects may have timing without a voice manifest.
        stale = bool(read_manifest(pdir)) and not current_manifest()
        if not timing or stale:
            raise inputs.AutoError('timing_missing', 'Timing is required before planning.', 409)
    timing_box = {'timing': timing, 'estimated': using_estimated_timing}
    timing_lines = {b['id'] for b in (timing.get('beats') or []) if isinstance(b, dict) and isinstance(b.get('id'), str)}
    resolved = draft_run._resolve(pdir, 'picks', model)
    session.check_installed(resolved.model)
    other = draft_run.other_agent_job(pid, 'picks', manager, run_ok=by_run)
    if other:
        raise inputs.AutoError('agent_job_running', 'Another agent is working on this project.', 409, job_id=other.get('id'))
    before = store.load(pdir)
    base_rev = store.revision(before) if before else None
    from bti.picks import websettings
    web_config = seams.get('web') if isinstance(seams.get('web'), dict) else websettings.for_run()
    web_budget = search.Web(**web_config)
    state = {}
    evidence = workspace.source_text(pdir)
    storyboard = read_object(pdir / 'storyboard.json', 'storyboard') or {}
    input_hashes = checkpoint.hashes(pdir, timing, inp.narration_rev, estimated=using_estimated_timing)
    cache_key = checkpoint.key_for(inp, input_hashes, model=resolved.model, web=web_budget.public(),
                                   storyboard=storyboard, templates=workspace.REPO / 'skills/visual_plan',
                                   sources=evidence)
    cache = {'key': cache_key, 'narration': input_hashes['narration'], 'parts': {}}
    limits_plan = session.Limits(minutes=30, steps=140, repairs=2)
    limits_choose = session.Limits(minutes=30, steps=200, repairs=2)

    def run_session(root, ctx, limits, label, problems, *, allow=None):
        from bti.draft.inputs import DraftError
        try:
            outcome = session.run_session(root, model=resolved.model, project_dir=pdir, ctx=ctx, label=label,
                                          limits=limits, check_fn=problems, python=seams.get('python'),
                                          guard_factory=seams.get('guard_factory'), allow=allow)
        except DraftError as e:
            raise PartError(e.code, session.refuse_text(e)) from e
        if outcome.retry_after_seconds:
            ctx.meta.update(draft_run.rate_limit_fields(outcome.retry_after_seconds))
        return outcome

    def invoke(root, ctx, limits, label):
        def problems():
            return '\n'.join(i['message'] for i in check.blocking_issues(check.run_check(root)['issues'])) or None
        outcome = run_session(root, ctx, limits, label, problems)
        # Recover unambiguous misplaced outputs only after the session has ended.
        from bti.fsio import atomic_replace
        mode = json.loads((root / 'inputs/context.json').read_text(encoding='utf-8'))['mode']
        paths = [('visual.json', 'out/visual.json'), ('regions.json', 'out/regions.json')] if mode == 'plan' else [('choice.json', 'out/choice.json'), ('tighten/out/choice.json', 'out/choice.json'), ('out/tighten.json', 'tighten/out/tighten.json')]
        notes = []
        for source, destination in paths:
            src, dest = root / source, root / destination
            if dest.parent.is_dir() and not dest.exists() and src.is_file():
                atomic_replace(src, dest)
                notes.append(f'Moved {source} to {destination}.')
        if outcome.status != 'ok' or problems():
            raise PartError(outcome.code or 'picks_auto_no_output', outcome.message or problems() or 'Agent không viết được kết quả.')
        return notes

    def run_plan(ctx):
        ws = workspace.build_plan(inp, timing_box["timing"], sources=evidence, estimated=timing_box["estimated"])
        state['plan_workspace'] = ws
        notes = invoke(ws, ctx, limits_plan, 'Agent đang viết kịch bản hình')
        state['visual'], state['regions'], _ = check.read_plan_answer(ws, inp.picks)
        return {'moments': len(state['visual']['moments']), 'notes': notes}

    def run_search(ctx):
        visual = state['visual']
        requests = search_requests(visual) + map_requests(visual)
        from bti.picks import service
        web = web_budget if web_budget.on else None
        result = search.new_state()
        clip_thumb = seams.get('fetch_clip_sheet')
        clock = seams.get('clock') or time.time
        deadline = clock() + search.SEARCH_SECONDS

        def free_sheet(project, candidate, limited, now):
            return clips.free_sheet(project, candidate, limited, now, log=ctx.log,
                                    time_left=lambda: deadline - clock())

        for req in requests:
            tried = []
            def track(fn):
                def call(project, query, *args, **kwargs):
                    if query not in tried:
                        tried.append(query)
                    return fn(project, query, *args, **kwargs)
                return call
            result = search.run(pdir, {}, result, [req], main_key=inp.painting.key, cancelled=ctx.cancelled,
                                progress=ctx.progress, save=lambda _: None,
                                search=track(seams.get('search') or service.search),
                                wiki_search=track(seams.get('wiki_search') or service.search),
                                fetch_thumb=((clip_thumb or free_sheet) if req['type'] == 'clip' else seams.get('fetch_thumb')),
                                clock=clock, web=web)
            row = result['wants'][req['id']]
            row['tried_queries'] = list(dict.fromkeys(tried + row.get('tried_queries', [])))
            if row.get('status') == 'pending' and not ctx.cancelled():
                raise PartError('picks_auto_no_output', 'Việc tìm hình chưa hoàn tất; hãy chạy lại.')
        state['search'] = result
        return {'wanted': len(requests), 'web': web_budget.public()}

    def run_choose(ctx):
        visual, found = state['visual'], state['search']
        state.update(choice={}, region_context={}, region_choices={})
        if not visual['wanted'] and not state['regions']:
            return {'chosen': 0}
        from bti.ops.log import ChangeLog
        from bti.visual.regions import agent_regions
        asset = inp.picks['assets'][inp.painting.key]
        existing = asset.get('regions') or {}
        story = read_object(pdir / 'storyboard.json', 'storyboard') or {}
        removable = check.removable_plan_regions(
            existing, visual, story, agent_regions(ChangeLog(pdir), inp.painting.key, existing),
            timing_lines=timing_lines, names=inp.picks.get('names', []), beats=inp.picks.get('beats', {}),
        )
        kept = set(existing) - removable
        region_context = {'kept_regions': len(kept), 'existing_regions': sorted(kept), 'planned_regions': sorted(state['regions'])}
        state['region_context'] = region_context
        ws = workspace.build_choose(pdir, visual, found, timing=timing_box["timing"], main=asset, regions=state['regions'], limits=limits_choose, region_context=region_context)
        notes = invoke(ws, ctx, limits_choose, 'Agent đang chọn hình')
        state['choice'] = usable_choices(visual, json.loads((ws / 'out/choice.json').read_text(encoding='utf-8')))
        if state['regions']:
            from bti.picks.auto import helper
            check.sync_tighten(ws)
            rep = helper.run_check(ws / 'tighten')
            state['region_choices'] = rep.value['regions']
        return {'chosen': len(state['choice']), 'notes': notes}

    def run_web(ctx):
        from bti.picks.auto import webround
        web = web_budget
        if not web.usable():
            return {'searched': 0}
        visual, found = state['visual'], state['search']
        requests = search_requests(visual)
        clock = seams.get('clock') or time.time
        first = {'wants': {wid: {'pick': row.get('pick')} for wid, row in state['choice'].items()}}
        open_image_wants = [
            req for req in requests
            if req['type'] == 'context' and (
                not found['wants'].get(req['id'], {}).get('candidates')
                or (first['wants'].get(req['id']) or {}).get('pick') is None
            )
        ]
        open_clip_wants = [
            req for req in requests
            if req['type'] == 'clip' and (
                not found['wants'].get(req['id'], {}).get('candidates')
                or (state['choice'].get(req['id']) or {}).get('pick') is None
            )
        ]
        saved_max = web.max
        reserve = min(6, 2 * len(open_clip_wants), web.left() - 1) if (open_image_wants and open_clip_wants and web.left() > 4) else 0
        if reserve:
            web.max = max(web.spent, saved_max - reserve)
        try:
            found = webround.search_round_two(pdir, requests, found, first, main_key=inp.painting.key,
                         web=web, fetch_thumb=seams.get('fetch_thumb') or search.default_fetch_thumb,
                         clock=clock, cancelled=ctx.cancelled, progress=ctx.progress,
                         save=lambda _: None, search=seams.get('search'), wiki_search=seams.get('wiki_search'))
        finally:
            if reserve:
                web.max = saved_max
                found['web'] = web.public()
        def save_budget():
            # A paid request can finish just after cancellation. Keep its count for a resumed job.
            cache['web'] = web.public()
            checkpoint.save(pdir, cache, cancelled=lambda: False)

        clip_deadline = clock() + search.SEARCH_SECONDS
        clips.search_round_two(pdir, requests, found, state['choice'], web=web, clock=clock,
                               cancelled=ctx.cancelled, log=ctx.log, paid_search=seams.get('clip_search'),
                               time_left=lambda: clip_deadline - clock(), progress=ctx.progress, save_budget=save_budget)
        for row in found['wants'].values():
            row['tried_queries'] = list(dict.fromkeys(row.get('tried_queries', []) + (row.get('web') or {}).get('queries', [])))
        state['search'] = found
        return {'searched': web.spent, 'web': web.public()}

    def run_choose2(ctx):
        from bti.picks.auto import webround
        visual, found = state['visual'], state['search']
        new_ids = webround.second_wants(found)
        if not new_ids:
            return {'chosen': 0}
        first = {'wants': {wid: {'pick': row.get('pick')} for wid, row in state['choice'].items()}}
        second_view = webround.second_search_view(found, first)
        second_visual = {**visual, 'wanted': [w for w in visual['wanted'] if w['id'] in new_ids]}
        ws = workspace.build_choose(pdir, second_visual, second_view, timing=timing_box["timing"], region_context=state.get('region_context'))
        notes = invoke(ws, ctx, limits_choose, 'Agent đang chọn hình tìm thêm')
        second = usable_choices(second_visual, json.loads((ws / 'out/choice.json').read_text(encoding='utf-8')))
        for wid, row in second.items():
            if row['pick'] is not None:
                row['pick'] = found['round2']['map'][wid][row['pick'] - 1]
                state['choice'][wid] = row
        return {'chosen': len(second), 'notes': notes}

    def require_current(picks):
        from bti.picks import context
        current_visual = store.load(pdir)
        if (store.revision(current_visual) if current_visual is not None else None) != base_rev:
            raise PartError('picks_auto_stale', 'Kịch bản hình đã thay đổi trong lúc agent làm việc.')
        latest_timing = read_object(pdir / 'timing.json', 'timing')
        latest_narration = context.narration_view(pdir)
        if latest_timing != timing or latest_narration.get('rev') != inp.narration_rev or not latest_narration.get('approved'):
            raise PartError('picks_auto_stale', 'Lời dẫn hoặc thời gian đã thay đổi trong lúc agent làm việc.')
        if doc.revision(doc.load_or_new(pdir)) != doc.revision(picks):
            raise PartError('picks_auto_stale', 'Chọn hình đã thay đổi trong lúc agent làm việc.')

    def retry_dropped_regions(ctx):
        from tempfile import TemporaryDirectory
        from bti.picks.auto import helper, workspace as picks_workspace

        choices = state['region_choices']
        entries = [
            {'name': name, 'raw': {'rough': row['rough_px']}, 'label': row['what'], 'thing': row['thing']}
            for name, row in choices.items() if row['action'] == 'drop'
        ]
        if not entries or ctx.cancelled():
            return
        chosen = cache['parts'].get('choose', {})
        if 'wider_choices' in chosen:
            choices.update(chosen['wider_choices'])
            return

        asset = inp.picks['assets'][inp.painting.key]
        limits = session.Limits(minutes=10, steps=80, repairs=2)
        label = 'Agent đang tìm lại vùng trong ảnh cắt rộng hơn'
        ctx.progress(0, label)
        ctx.log(label)
        recovered = {}
        try:
            with TemporaryDirectory(prefix='bti-visual-wider-') as root:
                ws, _ = picks_workspace.build_tighten(pdir, asset, entries, limits, root=Path(root), retry_wider=True)
                outcome = run_session(ws.root, ctx, limits, label, lambda: helper.run_check(ws.root).problems(),
                                      allow=session.allow_rules(helpers=('check',)))
                if outcome.status == 'tampered':
                    raise PartError(outcome.code, outcome.message)
                report = helper.run_check(ws.root)
                if report.ok and not ctx.cancelled():
                    recovered = {name: row for name, row in report.value['regions'].items()
                                 if row['action'] == 'tight' and row['confirmed']}
                elif outcome.message:
                    ctx.log(outcome.message)
        except (OSError, picks_workspace.WorkspaceError) as exc:
            ctx.log(f'Không thể mở lượt tìm vùng trong ảnh cắt rộng hơn: {exc}')
        except PartError as exc:
            if exc.code == 'picks_auto_tampered':
                raise
            ctx.log(exc.message)
        if chosen and not ctx.cancelled():
            chosen['wider_choices'] = recovered
            checkpoint.save(pdir, cache, cancelled=ctx.cancelled)
        choices.update(recovered)

    def wait_for_timing(ctx):
        nonlocal timing, timing_lines
        if not timing_box['estimated']:
            return
        ctx.progress(0.0, 'Đợi giọng đọc hoàn tất để lưu kịch bản hình...')
        window = time.monotonic()
        while not ctx.cancelled():
            active = manager.active(pid, 'voice')
            if active is None:
                real = read_object(pdir / 'timing.json', 'timing')
                if not real or not current_manifest():
                    raise PartError('timing_missing', 'Giọng đọc chưa hoàn tất nên chưa thể lưu kịch bản hình.')
                def indices(value):
                    return ([w['w'] for w in value['words']],
                            [(b['id'], b['w0'], b['w1']) for b in value['beats']])
                if indices(real) != indices(timing):
                    raise PartError('picks_auto_stale', 'Lời dẫn hoặc thời gian đã thay đổi trong lúc agent làm việc.')
                timing = real
                timing_box.update(timing=real, estimated=False)
                timing_lines = {b['id'] for b in real['beats']}
                hashes = checkpoint.hashes(pdir, real, inp.narration_rev)
                state['visual']['made_from'] = hashes
                require_current(inp.picks)
                # Re-key the completed stages for a retry using the real
                # timing. The write stage still validates all durations.
                cache['key'] = checkpoint.key_for(inp, hashes, model=resolved.model, web=web_budget.public(),
                                                 storyboard=storyboard, templates=workspace.REPO / 'skills/visual_plan',
                                                 sources=evidence)
                cache['parts']['plan']['state']['visual']['made_from'] = hashes
                checkpoint.save(pdir, cache, cancelled=ctx.cancelled)
                ctx.new_window()
                return
            if time.monotonic() - window >= 15 * 60:
                ctx.new_window()
                window = time.monotonic()
            time.sleep(1.0)

    def prepare_write(ctx):
        wait_for_timing(ctx)
        if ctx.cancelled():
            return
        require_current(inp.picks)
        retry_dropped_regions(ctx)
        if ctx.cancelled():
            return
        require_current(inp.picks)
        writer = write.Writer(pdir, 'agent:' + resolved.model, redo=True)
        visual = state['visual']
        from bti.media.http import MediaHTTPError
        from bti.ops import OpError
        choices = {}
        clock = seams.get('clock') or time.time
        limited = state['search']['limited']
        wants = {want['id']: want for want in visual['wanted']}
        clip_ids = {wid for wid, want in wants.items() if want['kind'] == 'clip'}
        selected = usable_choices(visual, state['choice'])
        from bti.visual.validate import valid_choice_box
        for wid, row in selected.items():
            if 'box' in row and not valid_choice_box(row['box']):
                ctx.log(f'{wid}: Bỏ box không hợp lệ; cần bốn tọa độ từ 0 đến 1 theo thứ tự x0, y0, x1, y1.')
                selected[wid] = {k: v for k, v in row.items() if k != 'box'}
        duplicates = duplicate_choices(visual, selected, state['search'])
        for wid, choice in selected.items():
            if wid in duplicates:
                ctx.log(f'{wid}: Hình đã được chọn cho {duplicates[wid]}, cần hình khác cho cùng chủ thể.')
                continue
            if ctx.cancelled():
                return
            if choice['pick'] is None:
                continue
            cand = next(c for c in state['search']['wants'][wid]['candidates'] if c['n'] == choice['pick'])
            caption = choice['caption']
            source = cand['source']
            prefetched = None
            if wid in clip_ids:
                if limited.get(source, 0) > clock():
                    ctx.log(f'{wid}: Nguồn clip đang giới hạn lượt tải ({source}).')
                    continue
                try:
                    importer = seams.get('import_clip') or clips.import_choice
                    prefetched = {0: importer(pdir, cand, choice['start'], choice['end'])}
                except clips.CLIP_ERRORS as e:
                    if isinstance(e, MediaHTTPError) and e.rate_limited:
                        limited[source] = clock() + (e.retry_after or search.DEFAULT_WAIT)
                    ctx.log(f'{wid}: Không thể nhập clip ({e}).')
                    continue
                if ctx.cancelled():
                    return
                if source == 'youtube':
                    source = 'web'
            ops = [{'op': 'import', 'source': source, 'source_id': cand['source_id'], 'ref': 'pic'},
                   {'op': 'set_caption', 'asset': '$pic', **caption_fields(caption)}]
            try:
                note = 'Agent viết kịch bản hình: nhập ' + ('clip' if prefetched is not None else 'ảnh')
                result = repair.send_caption_batch(writer, ops, note, prefetched=prefetched,
                                                   refused=lambda _: ctx.log(f'{wid}: Bỏ chú thích ảnh không hợp lệ.'))
            except OpError as e:
                if e.code not in ('import_failed', 'source_rate_limited'):
                    raise
                continue
            key = result['created']['refs']['pic']
            from bti.picks import reproductions

            pool = reproductions.mark_pool(doc.load_or_new(pdir), pdir)
            asset = pool['assets'].get(key) or {}
            # A preview may be unavailable or differ from the delivered image.
            check_record = {**cand, **asset}
            if reproductions.blocked(key, {**pool, 'assets': {key: check_record}},
                                     reproductions.matches_want(visual, timing, wid)):
                ctx.log(f'{wid}: Ảnh trùng với tranh chính, dùng khung dự phòng.')
                continue
            existing = asset.get('shows') or []
            shows = list(dict.fromkeys(existing + choice['shows']))
            period = choice['period'] if choice['period'] is not None else asset.get('period')
            writer.send([{'op': 'set_picture_info', 'asset': key, 'shows': shows, 'period': period}], 'Agent viết kịch bản hình: thông tin ảnh')
            choices[wid] = {'status': 'found', 'picture': key}
            part_region = store_choice_region(writer, wants[wid], choice, key, asset, ctx.log)
            if part_region:
                choices[wid]['part_region'] = part_region
        if clip_ids:
            clips.clear_previews(pdir)
        visual = apply_choices(visual, choices, state['search'])
        maps = {}
        map_notes = []
        for req in map_requests(visual):
            from bti.visual.maps import resolve_record
            from bti.media.sources.osm import OsmSource
            source = seams.get('map_source') or OsmSource(cache_dir=pdir / 'cache' / 'osm')
            key, missing = resolve_record(writer, req, state['search']['wants'][req['id']]['candidates'], source)
            map_notes.extend('Chưa tìm thấy địa điểm: ' + name for name in missing)
            if not key:
                map_notes.append('Chưa đủ địa điểm cho bản đồ ' + req['id'] + '.')
            if key:
                maps[req['id']] = key
        visual = apply_maps(visual, maps)
        visual = render_planned_animations(
            pdir, visual, timing, inp.painting.key, writer,
            log=ctx.log, cancelled=ctx.cancelled,
            use_real_models=seams.get('use_real_models'),
            renderer=seams.get('render_animation'),
        )
        current = doc.load_or_new(pdir)
        from bti.ops.log import ChangeLog
        from bti.visual import regions as region_cleanup
        key = inp.painting.key
        asset = current['assets'][key]
        old_regions = asset.get('regions') or {}
        storyboard = read_object(pdir / 'storyboard.json', 'storyboard') or {}
        eligible = region_cleanup.agent_regions(ChangeLog(pdir), key, old_regions)
        removed = check.removable_plan_regions(
            old_regions, visual, storyboard, eligible,
            timing_lines=timing_lines, names=current.get('names', []), beats=current.get('beats', {}),
        )
        region_choices = state.get('region_choices', {})
        rough_heads = {name for name in visual.get('heads', []) if name in state['regions']
                       and region_choices.get(name, {}).get('action') == 'drop'}
        for name in sorted(rough_heads):
            ctx.log(f'Không siết được vùng đầu {name}; giữ khung thô.')
        keep, dropped = write.final_regions({'regions': state['regions']},
                                            {'regions': {name: row for name, row in region_choices.items()
                                                         if name not in rough_heads}})
        without = {**asset, 'regions': {n: r for n, r in old_regions.items() if n not in removed}}
        additions, names, _ = write.region_ops(key, without, keep, inp.painting.width, inp.painting.height)
        if any(names.get(k) != k for k in keep):
            raise PartError('picks_auto_stale', 'Tên vùng đã thay đổi; hãy chạy lại.')
        simulated = copy.deepcopy(current)
        for name in removed:
            simulated['assets'][key]['regions'].pop(name, None)
        for op in additions:
            simulated['assets'][key]['regions'][op['region']] = repair.stored_region(op)
        fallback_notes = []
        if dropped:
            from bti.engine.viewchecks import region_point_box
            candidates = {}
            for name in state['regions'].keys() & keep.keys():
                stored = keep[name].get('stored_box') or region_point_box(simulated['assets'][key]['regions'][name])
                rough = region_choices.get(name, {}).get('rough_px') or stored
                # Tightening can shift a box over an unrelated detail, or away
                # from a detail it was supposed to contain.
                candidates[name] = (rough, stored)
            missing_boxes = {name: region_choices[name]['rough_px'] for name in dropped}
            fallback_notes = region_cleanup.apply_region_fallbacks(visual, missing_boxes, candidates)
        state['write'] = (writer, visual, current, key, removed, additions, simulated, map_notes, fallback_notes)
        if fallback_notes:
            notes = [note for part in cache['parts'].values() for note in part['result'].get('notes', [])]
            return {'notes': notes + fallback_notes}

    def run_write(ctx):
        from bti.visual import regions as region_cleanup

        writer, visual, current, key, removed, additions, simulated, map_notes, fallback_notes = state['write']
        require_current(current)
        validation_inputs = workspace.project_validation_inputs(
            pdir, timing, evidence={'facts': inp.facts, 'sources': evidence})
        validation_inputs['style'] = storyboard.get('style', 'gae')
        with_captions, _ = repair.captioned_picks(visual, simulated)
        issues = check.blocking_issues(check.validate(visual, picks=with_captions, block_repeats=True, **validation_inputs))
        result = {}
        if issues:
            label = 'Sửa kịch bản hình sau khi tìm hình'
            ctx.progress(0, label)
            ctx.log(label)
            ws = repair.build_workspace(inp, validation_inputs['timing'], visual, simulated, issues, sources=evidence,
                                        style=storyboard.get('style', 'gae'), root=state.get('plan_workspace'))

            def evaluate():
                return repair.evaluate(ws, visual, picks=simulated, **validation_inputs)

            def problems():
                return '\n'.join(i['message'] for i in check.blocking_issues(evaluate()[2])) or None

            started = time.monotonic()
            agent_error = None
            try:
                outcome = run_session(ws, ctx, session.Limits(limits_plan.minutes, limits_plan.steps, repairs=0),
                                      label, problems)
                if outcome.status != 'ok':
                    agent_error = outcome.message or 'Agent không hoàn tất lượt sửa kịch bản hình.'
            except PartError as exc:
                agent_error = exc.message
            except OSError as exc:
                ctx.log(f'Repair session could not run: {exc}')
                agent_error = 'Không chạy được agent để sửa kịch bản hình.'
            fixed, added, remaining = evaluate()
            result['repair'] = {'issues_before': len(issues), 'issues_after': len(check.blocking_issues(remaining)),
                                'seconds': round(time.monotonic() - started, 3)}
            cannot_fix = repair.cannot_fix(ws)
            if cannot_fix is not None:
                result['cannot_fix'] = cannot_fix
            if check.blocking_issues(remaining) or agent_error:
                check.reject_issues(remaining, extra=result, agent_error=agent_error)
            require_current(current)
            if ctx.cancelled():
                return result
            clip_findings = [issue for issue in remaining if issue.get('code') == 'clip_taken_out']
            if clip_findings:
                result['issues'] = clip_findings
            visual = fixed
            additions += added
        wants_by_picture = {w['picture']: w['id'] for w in visual['wanted'] if w['status'] == 'found'}

        def refuse_caption(key):
            visual['captions'].pop(key, None)
            ctx.log(f'{wants_by_picture.get(key, key)}: Bỏ chú thích ảnh không hợp lệ.')

        refused_captions = []
        _, caption_ops = repair.captioned_picks(visual, simulated, refused=refused_captions.append)
        for picture in refused_captions:
            refuse_caption(picture)
        if caption_ops:
            repair.send_caption_batch(writer, caption_ops, 'Agent viết kịch bản hình: chú thích ảnh', refused=refuse_caption)
            current = doc.load_or_new(pdir)
        proj = projection.project(visual, timing, key)
        ops = projection.operations(proj)
        fallback_note = '. '.join(fallback_notes)
        projection_note = 'Agent viết kịch bản hình: chọn hình theo đoạn'
        replacement_note = 'Agent viết kịch bản hình: thay vùng chi tiết'
        if fallback_note:
            projection_note += '. ' + fallback_note
            replacement_note += '. ' + fallback_note
        if removed:
            region_ops, rest = region_cleanup.replacement_batch(current, key, removed, additions, ops, keep_beats=timing_lines)
            if len(region_ops) + len(rest) <= 200:
                writer.send(region_ops + rest, replacement_note, expected_rev=doc.revision(current))
            else:
                if len(region_ops) > 200:
                    raise PartError('validation_failed', 'Quá nhiều thay đổi vùng để lưu trong một lô; hãy dùng lại các vùng hiện có.')
                writer.send(region_ops, replacement_note, expected_rev=doc.revision(current))
                for offset in range(0, len(rest), 200):
                    writer.send(rest[offset:offset + 200], projection_note)
        elif additions and len(additions) + len(ops) <= 200:
            writer.send([ops[0]] + additions + ops[1:], projection_note)
        else:
            if additions:
                writer.send(additions, 'Agent viết kịch bản hình: vùng chi tiết')
            projection.send_projection(writer, ops, current, projection_note)
        note_fields = {'note': fallback_note} if fallback_note else {}
        store.save(pdir, visual, base_rev=base_rev, actor='agent:' + resolved.model, **note_fields)
        for issue in result.get('issues', []):
            ctx.log(issue['message'])
        checkpoint.discard(pdir)
        if any(want['kind'] == 'clip' for want in visual['wanted']):
            clips.clear_previews(pdir, sheets=True)
        missing = missing_sentences(visual) + map_notes
        return {'sentence': 'Đã viết kịch bản hình.', 'missing': missing, **result}

    stages = [
        ('plan', 'Viết kịch bản hình', run_plan, ('visual', 'regions')),
        ('search', 'Tìm hình', run_search, ('search',)),
        ('choose', 'Chọn hình', run_choose, ('choice', 'region_context', 'region_choices')),
    ]
    if web_budget.on:
        stages += [
            ('web', 'Tìm thêm trên web', run_web, ('search',)),
            ('choose2', 'Chọn hình tìm thêm', run_choose2, ('choice',)),
        ]

    def restore():
        saved = checkpoint.read(pdir)
        if afresh or saved.get('key') != cache_key or not isinstance(saved.get('parts'), dict):
            checkpoint.discard(pdir)
            return
        records = cache['parts']
        for name, _, _, fields in stages:
            row = saved['parts'].get(name)
            if not isinstance(row, dict) or not isinstance(row.get('state'), dict):
                break
            if (row['state'].keys() != set(fields) or not isinstance(row.get('result'), dict)
                    or not checkpoint.files_available(pdir, row.get('files'))):
                break
            records[name] = row
        if records:
            state['resumed_from'] = next(reversed(records))
        # Preserve the web budget even if a missing file forces a new search.
        old_web = saved.get('web')
        if isinstance(old_web, dict):
            spent, stopped = old_web.get('searches'), old_web.get('stopped')
            if type(spent) is int and spent >= 0:
                web_budget.spent = spent
            if isinstance(stopped, str):
                web_budget.stopped = stopped

    def stage_part(name, title, run, fields):
        def finished(ctx):
            if name == 'plan':
                restore()
            row = cache['parts'].get(name)
            if row is not None:
                state.update(copy.deepcopy(row['state']))
                note = f'Tiếp tục kịch bản hình: đã xong bước {title.lower()}.'
                ctx.progress(1, note)
                ctx.log(note)
                return {**row['result'], 'resumed_from': state['resumed_from'], 'web': web_budget.public()}
            result = run(ctx)
            if not ctx.cancelled():
                files = []
                if name == 'plan':
                    files = checkpoint.picture_files(state['visual'], inp.picks)
                elif name in ('search', 'web'):
                    files = checkpoint.search_files(state['search'])
                cache['parts'][name] = {
                    'state': copy.deepcopy({key: state[key] for key in fields}),
                    'files': files, 'result': result,
                }
                cache['web'] = web_budget.public()
                checkpoint.save(pdir, cache, cancelled=ctx.cancelled)
            return result
        return Part(name, title, finished)

    parts = [stage_part(*stage) for stage in stages]
    # Keep imports and the full model budget for the repair under separate part limits.
    parts += [Part('prepare', 'Chuẩn bị hình để lưu kịch bản', prepare_write), Part('write', 'Lưu kịch bản hình', run_write)]
    return manager.start(kind='picks', pid=pid, project_dir=pdir, parts=parts,
                         meta={'action': 'auto', 'visual_action': 'plan', 'model': resolved.model, 'agent': resolved.public()})
