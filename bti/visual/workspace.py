"""Build isolated visual-planning work folders from current source data."""
from __future__ import annotations

import json
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from bti.identity.artwork import asset_title
from bti.picks.auto import images

REPO = Path(__file__).resolve().parents[2]


def _json(path, obj, *, compact=False):
    # Large machine-read inputs (timing, picks) are written compactly: indentation alone doubled their size in
    # every agent session that reads them.
    text = json.dumps(obj, ensure_ascii=False, separators=(',', ':')) if compact else json.dumps(obj, ensure_ascii=False, indent=2)
    path.write_text(text, encoding='utf-8')


CHECK_CONTEXT = '.check/plan_context.json'


def check_context(root: Path, context_data: dict) -> dict:
    """The checker-only plan inputs (old storyboard, legacy names and beats), kept out of the agent's inputs."""
    path = Path(root) / CHECK_CONTEXT
    if path.exists():
        return {**context_data, **json.loads(path.read_text(encoding='utf-8'))}
    return context_data


def source_text(project: Path) -> str:
    """Give visual agents the same source block and paragraph IDs as the outline agent."""
    from bti.script.brief import build_brief, render_brief
    brief = build_brief(project)
    return render_brief(brief) + '\n' if brief['sources'] else 'No sources for this project.\n'


def project_evidence(project: Path) -> dict:
    from bti.script.store import load_outline
    outline = load_outline(project)
    return {'facts': {fact.id: fact.claim for fact in outline.facts} if outline is not None else None,
            'sources': source_text(project)}


def project_validation_inputs(project: Path, timing: dict, *, evidence: dict | None = None) -> dict:
    """Prepare timing and evidence for validation, allowing a job's captured evidence."""
    from .helpers import timing_with_chapter_roles
    return {'timing': timing_with_chapter_roles(timing, project),
            **(project_evidence(project) if evidence is None else evidence)}


def plan_numbers() -> dict:
    """Numbers of the checks that the plan template still writes by hand (REVIEW-main B7, B8), offered as `{{NAME}}` placeholders so a
    template can name them instead. A name no template uses is not filled."""
    from bti.compose.detail import CLOSE_HOLD_S, CLOSE_REGION_AREA_SHARE, MAGNIFY_REGION_AREA_SHARE
    from bti.picks.auto.shapes import CLIP_SECONDS
    from bti.picks.doc import CAPTION_MAX, MAX_REGIONS
    from .validate import CLIPS_PER_VIDEO, SUBTITLE_MAX_WORDS
    return {"CLOSE_REGION_MAX_PCT": round(CLOSE_REGION_AREA_SHARE * 100), "CLOSE_HOLD_S": f"{CLOSE_HOLD_S:g}",
            "MAGNIFY_REGION_MAX_PCT": round(MAGNIFY_REGION_AREA_SHARE * 100), "CAPTION_MAX_CHARS": CAPTION_MAX,
            "SUBTITLE_MAX_WORDS": SUBTITLE_MAX_WORDS, "MAX_REGIONS": MAX_REGIONS,
            "CLIP_MIN_S": f"{CLIP_SECONDS[0]:g}", "CLIP_MAX_S": f"{CLIP_SECONDS[1]:g}",
            "CLIPS_PER_VIDEO_MIN": CLIPS_PER_VIDEO[0], "CLIPS_PER_VIDEO_MAX": CLIPS_PER_VIDEO[1]}


def render_plan(text: str, style: str = "gae") -> str:
    """Fill planner limits from the same style and quality targets used by checks."""
    from bti.engine.registry import load_bundle
    from bti.scorecard.targets import load_targets
    from .helpers import OPENING_REGION_MIN_AREA, OPENING_REGION_MIN_SPAN, OPENING_VIEW_MIN_S
    cfg = load_bundle(style).style["compose"]
    targets = load_targets(style)
    values = {"OPENING_VIEW_MIN_S": OPENING_VIEW_MIN_S, "SHOT_MIN_S": cfg["shot_min_s"], "BORROWED_MIN_S": cfg["borrowed_min_s"],
              "OPENING_REGION_MIN_PCT": round(OPENING_REGION_MIN_AREA * 100),
              "OPENING_REGION_MIN_SPAN_PCT": round(OPENING_REGION_MIN_SPAN * 100),
              "CLOSING_REGION_MIN_PCT": round(float(cfg.get("closing_region_min_area", 0.10)) * 100),
              "LABEL_MAX_WORDS": cfg["label_max_words"], "REGION_REPEAT_MAX": targets["region_repeat_max"],
              "WHOLE_REPEAT_MAX": targets["whole_repeat_max"], "PAINTING_HOLD_MAX_S": targets["painting_hold_max_s"], **plan_numbers()}
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def render_instruction(text: str, style: str) -> str:
    windows = sys.platform == 'win32'
    return (render_plan(text, style)
            .replace('{{CHECK_CMD}}', '.\\check.cmd' if windows else './check')
            .replace('{{CROP_CMD}}', './crop.cmd' if windows else './crop'))


def read_picks_inputs(root):
    hidden = root / '.check/picks.json'
    return json.loads((hidden if hidden.is_file() else root / 'inputs/picks.json').read_text(encoding='utf-8'))


def write_picks_inputs(root, pdir, picks):
    from bti.picks import reproductions

    checked = reproductions.mark_pool(picks, pdir)
    # Keep verdicts for validation without offering those records as pool images.
    (root / '.check').mkdir(exist_ok=True)
    _json(root / '.check/picks.json', checked, compact=True)
    eligible = {key: row for key, row in checked['assets'].items()
                if key == picks['main_asset'] or not reproductions.blocked(key, checked,
                   ' '.join(str(row.get(field) or '') for field in ('title', 'description', 'caption')))}
    _json(root / 'inputs/picks.json', {'main_asset': picks['main_asset'], 'assets': eligible}, compact=True)


def write_catalogue(root: Path, pdir: Path, picks: dict) -> None:
    from bti.picks import reproductions

    picks = reproductions.mark_pool(picks, pdir)
    catalogue = []
    subject_names = {s.get('id'): s.get('name') for s in picks.get('subjects', []) if isinstance(s, dict) and s.get('id') and s.get('name')}
    for index, (key, asset) in enumerate(picks['assets'].items()):
        if reproductions.blocked(key, picks, ' '.join(str(asset.get(field) or '') for field in ('title', 'description', 'caption'))):
            continue
        thumb = f'images/pool_{index}.jpg'
        try:
            images.save_scaled(pdir / asset['file'], root / thumb, 640, 85)
        except (images.ImageError, KeyError, OSError):
            thumb = None
        catalogue.append({'key': key, 'thumbnail': thumb, 'caption': asset.get('caption', ''),
                          'title': asset.get('title', ''), 'description': asset.get('description', ''),
                          'source_url': asset.get('source_url') or asset.get('credit', {}).get('source_url', ''),
                          'shows': [subject_names.get(i, i) for i in asset.get('shows', [])], 'period': asset.get('period')})
        if 'caption_by' in asset:
            catalogue[-1]['caption_by'] = asset['caption_by']
    _json(root / 'inputs/catalogue.json', catalogue)


def build_plan(inp, timing: dict, *, root: Path | None = None, instruction: str | None = None, sources: str | None = None, estimated=False) -> Path:
    root = Path(root) if root else Path(tempfile.mkdtemp(prefix='bti-visual-'))
    for part in ('inputs', 'images', 'out', 'look'):
        (root / part).mkdir(parents=True, exist_ok=True)
    p = inp.painting
    sw, sh, cw, ch = images.save_scaled(p.file, root / 'images/main.jpg', images.VIEW_SIDE, 90)
    images.save_scaled(p.file, root / 'inputs/main_large.jpg', images.LARGE_SIDE, 90)
    images.grid(root / 'images/main.jpg', root / 'images/grid.jpg')
    regions = {}
    for index, (name, region) in enumerate(p.regions.items()):
        thumbnail = f'images/region_{index}.jpg'
        images.crop(p.file, region['box'], root / thumbnail, 640)
        regions[name] = {'box': region['box'], 'label': region['label'], 'thumbnail': thumbnail}
    ident = inp.identity
    title = ident.get('title') or asset_title({'title': p.title, 'artist': p.artist, 'year': p.year})
    _json(root / 'inputs/painting.json', {'key': p.key, 'title': title, 'artist': ident.get('artist') or p.artist, 'year': ident.get('year') or p.year,
          'source_size': [sw, sh], 'image': 'images/main.jpg', 'image_size': [cw, ch], 'large': 'inputs/main_large.jpg',
          'regions': regions})
    write_catalogue(root, inp.pdir, inp.picks)
    validation = project_validation_inputs(
        inp.pdir, timing, evidence={'facts': inp.facts, 'sources': source_text(inp.pdir) if sources is None else sources})
    from .helpers import lines_in_role, opening_bridge_start, turn_lines
    outro_lines = lines_in_role(validation['timing'], 'outro')
    bridge_start = opening_bridge_start(validation['timing'])
    turns = turn_lines(validation['timing'])
    words = timing['words']
    sentences = []
    for beat in timing['beats']:
        start = beat['w0']
        for i in range(beat['w0'], beat['w1']):
            if re.search(r'[.!?][\"\u2019\u201d)]*$', words[i]['w']) or i == beat['w1'] - 1:
                sentence = {'line': beat['id'], 'w0': start, 'w1': i + 1,
                            'text': ' '.join(w['w'] for w in words[start:i+1])}
                if beat['id'] in outro_lines:
                    sentence['role'] = 'outro'
                elif start == bridge_start:
                    sentence['role'] = 'bridge'
                elif beat['id'] in turns:
                    sentence['role'] = 'turn'
                sentences.append(sentence)
                start = i + 1
    timing_beats = {b['id']: b for b in timing['beats']}
    _json(root / 'inputs/narration.json', {'lines': [{'id': b['id'], 'text': b['text'], 'w0': timing_beats[b['id']]['w0'], 'w1': timing_beats[b['id']]['w1']} for b in inp.beats], 'sentences': sentences})
    _json(root / 'inputs/timing.json', validation['timing'], compact=True)
    write_picks_inputs(root, inp.pdir, inp.picks)
    _json(root / 'inputs/facts.json', validation['facts'])
    (root / 'inputs/sources.md').write_text(validation['sources'], encoding='utf-8')
    _json(root / 'inputs/dossier.json', {'identity': inp.identity, 'details': inp.details})
    from .checkpoint import hashes
    made_from = hashes(inp.pdir, timing, inp.narration_rev, estimated=estimated)
    from bti.ops.log import ChangeLog
    from bti.script.store import read_object
    from bti.visual.regions import agent_regions
    timing_lines = set(timing_beats)
    current_regions = inp.picks['assets'][p.key].get('regions', {})
    storyboard = read_object(inp.pdir / 'storyboard.json', 'storyboard') or {}
    eligible = sorted(agent_regions(ChangeLog(inp.pdir), p.key, current_regions))
    legacy_names = [n for n in inp.picks.get('names', []) if isinstance(n, dict) and (not timing_lines or n.get('line') in timing_lines)]
    old_beats = {bid: beat for bid, beat in inp.picks.get('beats', {}).items() if not timing_lines or bid in timing_lines}
    _json(root / 'inputs/context.json', {'mode': 'plan', 'made_from': made_from, 'agent_regions': eligible})
    (root / CHECK_CONTEXT).parent.mkdir(parents=True, exist_ok=True)
    _json(root / CHECK_CONTEXT, {'storyboard': storyboard, 'legacy_names': legacy_names, 'old_beats': old_beats, 'require_heads': True}, compact=True)
    windows = sys.platform == 'win32'
    for command in ('check', 'crop'):
        module = 'bti.visual.check' if command == 'check' else 'bti.picks.auto.helper'
        arg = '' if command == 'check' else ' crop'
        f = root / (command + ('.cmd' if windows else ''))
        if windows:
            f.write_text(f'@echo off\r\nset "PYTHONPATH={REPO}"\r\n"{sys.executable}" -m {module}{arg} %*\r\n', encoding='utf-8')
        else:
            f.write_text(f'#!/bin/sh\nPYTHONPATH=\'{REPO}\' exec \'{sys.executable}\' -m {module}{arg} "$@"\n', encoding='utf-8')
            f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    text = instruction if instruction is not None else (REPO / 'skills/visual_plan/PLAN.template.md').read_text(encoding='utf-8')
    (root / 'TASK.md').write_text(render_instruction(text, storyboard.get('style', 'gae')), encoding='utf-8')
    return root


def build_choose(pdir: Path, visual: dict, search: dict, *, timing: dict | None = None, root: Path | None = None, main: dict | None = None, regions: dict | None = None, limits=None, region_context: dict | None = None) -> Path:
    from .helpers import sentence_for_word

    root = Path(root) if root else Path(tempfile.mkdtemp(prefix='bti-visual-choose-'))
    for part in ('inputs', 'images', 'out'):
        (root / part).mkdir(parents=True, exist_ok=True)
    words = (timing or {}).get('words', [])
    sentences = {}
    for moment in visual.get('moments', []):
        show = moment['show']
        ids = {part.get('want') for part in show.get('pair', [show])} - {None}
        if not ids or not 0 <= moment['w0'] < moment['w1'] <= len(words):
            continue
        word = moment['w0']
        while word < moment['w1']:
            w0, w1 = sentence_for_word(timing, word)
            sentence = {'line': moment['line'], 'w0': w0, 'w1': w1, 'text': ' '.join(w['w'] for w in words[w0:w1])}
            for wid in ids:
                sentences.setdefault(wid, {}).setdefault((w0, w1), sentence)
            word = w1
    from bti.picks import doc, reproductions

    picks = doc.load_or_new(pdir) if main is None else {'main_asset': 'main', 'assets': {'main': main}}
    search = reproductions.filter_search(pdir, search, picks,
                                         {key: ' '.join(row['text'] for row in group.values())
                                          for key, group in sentences.items()})
    rows = []
    for index, want in enumerate(visual['wanted']):
        state = search.get('wants', {}).get(want['id'], {})
        candidates = state.get('candidates') or []
        sheet = None
        cards = [{k: v for k, v in c.items() if k not in ('thumb', 'clip_info')} for c in candidates]
        if want.get('kind') == 'clip':
            for card, candidate in zip(cards, candidates):
                original = Path(pdir) / (candidate.get('thumb') or '')
                if candidate.get('clip_window') and original.is_file():
                    card['sheet'] = f'images/want_{index}_clip_{card["n"]}.jpg'
                    shutil.copyfile(original, root / card['sheet'])
        elif candidates:
            sheet = f'images/want_{index}.jpg'
            images.contact_sheet([(str(c['n']), Path(pdir) / c['thumb'] if c.get('thumb') else None) for c in candidates], root / sheet)
        rows.append({**want, 'sentences': list(sentences.get(want['id'], {}).values()),
                     'sheet': sheet, 'tried': state.get('tried_queries', []), 'candidates': cards})
    _json(root / 'inputs/wants.json', rows)
    _json(root / 'inputs/visual.json', visual)
    _json(root / 'inputs/search.json', search)
    _json(root / 'inputs/context.json', {'mode': 'choose', **(region_context or {})})
    windows = sys.platform == 'win32'
    f = root / ('check.cmd' if windows else 'check')
    if windows:
        f.write_text(f'@echo off\r\nset "PYTHONPATH={REPO}"\r\n"{sys.executable}" -m bti.visual.check %*\r\n', encoding='utf-8')
    else:
        f.write_text(f"#!/bin/sh\nPYTHONPATH='{REPO}' exec '{sys.executable}' -m bti.visual.check \"$@\"\n", encoding='utf-8')
        f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if regions:
        from bti.picks.auto import workspace as old_workspace, shapes
        entries = []
        for name, region in regions.items():
            raw = shapes.box_to_region(region['box'], main['width'], main['height'])
            entries.append({'name': name, 'raw': raw, 'label': region['what'], 'thing': region.get('thing', ''), 'lines': [], 'line_texts': {}})
        old_workspace.build_tighten(pdir, main, entries, limits, root=root / 'tighten')
        (root / 'tighten/TASK.md').write_text('Follow the region instructions in ../TASK.md; write out/tighten.json relative to the choose folder.\n', encoding='utf-8')
    instruction = (REPO / 'skills/visual_plan/CHOOSE.template.md').read_text(encoding='utf-8')
    instruction = instruction.replace('{{CHECK_CMD}}', '.\\check.cmd' if windows else './check')
    for key, value in plan_numbers().items():           # the caption and clip numbers of the checks (REVIEW-main B7)
        instruction = instruction.replace('{{' + key + '}}', str(value))
    if regions:
        instruction += '\nThe check covers choices and region bounds together.\n'
    (root / 'TASK.md').write_text(instruction, encoding='utf-8')
    return root
