"""Fix 1-B: an opening of a crowded multi-panel painting composes into whole, a whole part, a travel to the turn, whole."""
import pytest

from bti.compose import compose
from bti.visual.validate import validate

W, H = 3000, 1650
REGIONS = {'LEFT_WING': {'x': 300, 'y': 825, 'rx': 300, 'ry': 825, 'label': 'left wing'},
           'LOWER_LEFT': {'x': 300, 'y': 1250, 'rx': 280, 'ry': 260, 'label': 'lower left wing'},
           'CREATURE': {'x': 305, 'y': 1300, 'rx': 50, 'ry': 35, 'label': 'creature'}}
SENTENCES = ['At first sight this is a crowded garden of tiny figures.',
             'The left wing shows a quiet field at dawn below.',
             'Down there, a small creature swallows a frog whole.',
             'So what is this whole painting really about here?',
             'The painter worked in a small town for many years.']


def _opening(*, from_mode='previous', with_invitation=False, heads=None, extra_regions=None, m4_move='pull'):
    sentences = list(SENTENCES)
    cold_last = 3
    if with_invitation:
        sentences.insert(4, 'Come closer and let us look together here.')
        cold_last = 4
    words, beats, t = [], [], 2.0
    for i, s in enumerate(sentences):
        w0 = len(words)
        for tok in s.split():
            words.append({'w': tok, 's': round(t, 2), 'e': round(t + 0.55, 2)})
            t += 0.62
        t += 0.4
        beats.append({'id': f'b{i+1}', 'chapter': 'c01' if i <= cold_last else 'c02', 'text': s, 'w0': w0, 'w1': len(words)})
    timing = {'duration': round(t + 1.0, 2), 'words': words, 'beats': beats,
              'chapters': [{'id': 'c01', 'role': 'cold_open', 'w0': 0, 'w1': beats[cold_last]['w1']},
                           {'id': 'c02', 'role': 'ground', 'w0': beats[cold_last + 1]['w0'], 'w1': len(words)}]}
    timing['beats'][2]['turn'] = True
    creature = next(i for i in range(beats[2]['w0'], beats[2]['w1']) if words[i]['w'] == 'creature')

    def moment(i, show, move, from_='previous', say=()):
        b = beats[i]
        return {'id': f'm{i+1}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None, 'show': show,
                'move': move, 'from': from_, 'say': list(say), 'why': 'test'}

    moments = [moment(0, {'whole': True}, 'hold'),
               moment(1, {'region': 'LEFT_WING'}, 'push', from_=from_mode),
               moment(2, {'region': 'LOWER_LEFT'}, 'travel', from_=from_mode,
                      say=[{'point': [{'region': 'CREATURE', 'word': creature}]}]),
               moment(3, {'whole': True}, m4_move, from_=from_mode)]
    if with_invitation:
        moments.append(moment(4, {'whole': True}, 'hold'))
        moments.append(moment(5, {'whole': True}, 'hold'))
    else:
        moments.append(moment(4, {'whole': True}, 'hold'))
    visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'}, 'cast': [], 'wanted': [],
              'moments': moments}
    if heads is not None:
        visual['heads'] = heads
    regions = {**REGIONS, **(extra_regions or {})}
    picks = {'schema': 'bti.picks/1', 'main_asset': 'A',
             'assets': {'A': {'kind': 'image', 'file': 'media/painting.png', 'width': W, 'height': H, 'regions': regions}}}
    return visual, timing, picks


def _assert_no_cold_open_hard_cuts(sb, cold_ids, main='A'):
    from bti.compose import detail
    shots = sb['shots']
    for prev, cur in zip(shots, shots[1:]):
        if prev.get('moment') not in cold_ids or cur.get('moment') not in cold_ids:
            continue
        prev_img = (prev.get('slots') or {}).get('image') or {}
        cur_img = (cur.get('slots') or {}).get('image') or {}
        if prev_img.get('asset') != main or cur_img.get('asset') != main:
            continue
        if prev.get('technique') not in detail.PAINTING_CAMERAS or cur.get('technique') not in detail.PAINTING_CAMERAS:
            continue
        prev_cam = (prev.get('params') or {}).get('camera') or []
        cur_cam = (cur.get('params') or {}).get('camera') or []
        assert prev_cam and cur_cam
        seamless = (abs(float(prev_cam[-1]['cx']) - float(cur_cam[0]['cx'])) <= 0.1
                    and abs(float(prev_cam[-1]['cy']) - float(cur_cam[0]['cy'])) <= 0.1
                    and abs(float(prev_cam[-1]['zoom']) - float(cur_cam[0]['zoom'])) <= 1e-4)
        tr = cur.get('transition_in') or {}
        assert seamless or tr.get('technique') == 'TR-01', f'hard cut from {prev["id"]} to {cur["id"]}'


def test_opening_views_are_not_joined_back_into_one():
    visual, timing, picks = _opening()
    assert not [i for i in validate(visual, timing, picks) if i.get('level') != 'review']
    sb, notes = compose(visual, timing, picks, {'id': 'gae'})
    by_moment = {s.get('moment'): s for s in sb['shots'] if s.get('moment')}
    assert [m for m in ('m1', 'm2', 'm3', 'm4') if m in by_moment] == ['m1', 'm2', 'm3', 'm4']
    assert by_moment['m2']['slots']['image'].get('region') == 'LEFT_WING'
    assert by_moment['m3']['slots']['image'].get('region') == 'LOWER_LEFT'
    assert any(o['technique'] == 'AN-01' for o in by_moment['m3']['overlays'])      # the ring on the small turn
    assert not any(n['rule'] == 'C1' and n['moment'] in ('m2', 'm3', 'm4') for n in notes)
    # The travel reaches the turn: the settled view of m3 is much closer than the whole painting.
    zoom = lambda s: s['params']['camera'][-1]['zoom']
    assert zoom(by_moment['m3']) > 2 * zoom(by_moment['m1'])
    _assert_no_cold_open_hard_cuts(sb, {'m1', 'm2', 'm3', 'm4'})


def test_cold_open_has_zero_hard_cuts_for_previous_whole_and_invitation_hold():
    from bti.visual.tier1 import run_tier1_checks

    for from_mode, with_invitation, cold_ids in (
        ('previous', False, {'m1', 'm2', 'm3', 'm4'}),
        ('whole', False, {'m1', 'm2', 'm3', 'm4'}),
        ('previous', True, {'m1', 'm2', 'm3', 'm4', 'm5'}),
        ('whole', True, {'m1', 'm2', 'm3', 'm4', 'm5'}),
    ):
        visual, timing, picks = _opening(from_mode=from_mode, with_invitation=with_invitation)
        sb, _ = compose(visual, timing, picks, {'id': 'gae'})
        _assert_no_cold_open_hard_cuts(sb, cold_ids)
        assert [f for f in run_tier1_checks(sb, picks=picks, visual=visual) if f['code'] == 'camera_restless'] == []


def test_cold_open_falls_back_to_tr01_when_static_jump_or_head_cut_blocks_handoff():
    from bti.visual.tier1 import run_tier1_checks

    # Case 1: m4 is a STATIC-01 hold jumping from LOWER_LEFT back to whole -> cannot mutate 1-keyframe camera, must use TR-01.
    visual, timing, picks = _opening(from_mode='whole', m4_move='hold')
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    by_moment = {s.get('moment'): s for s in sb['shots'] if s.get('moment')}
    assert by_moment['m4']['technique'] == 'STATIC-01'
    assert (by_moment['m4'].get('transition_in') or {}).get('technique') == 'TR-01'
    _assert_no_cold_open_hard_cuts(sb, {'m1', 'm2', 'm3', 'm4'})
    assert [f for f in run_tier1_checks(sb, picks=picks, visual=visual) if f['code'] == 'camera_restless'] == []

    # Case 2: head inside the left-wing crop edge causes settled_head_cuts to reject handoff -> still zero hard cuts via TR-01.
    extra_regions = {'FIGURE_HEAD': {'x': 1480, 'y': 300, 'rx': 80, 'ry': 80, 'label': 'figure'}}
    visual_h, timing_h, picks_h = _opening(from_mode='whole', heads=['FIGURE_HEAD'], extra_regions=extra_regions)
    sb_h, _ = compose(visual_h, timing_h, picks_h, {'id': 'gae'})
    _assert_no_cold_open_hard_cuts(sb_h, {'m1', 'm2', 'm3', 'm4'})
    assert [f for f in run_tier1_checks(sb_h, picks=picks_h, visual=visual_h) if f['code'] == 'camera_restless'] == []


def test_cold_open_invitation_hold_runs_before_dissolve(monkeypatch):
    from bti.compose import composer
    from bti.visual.tier1 import run_tier1_checks

    visual, timing, picks = _opening(from_mode='whole', with_invitation=True)
    # Trigger hold_at inside m3 so the move is compressed to finish at the invitation
    # BEFORE continuity/handoff/TR-01 runs.
    bridge_word = timing['beats'][2]['w0'] + 2
    bridge_t = timing['words'][bridge_word]['s']
    monkeypatch.setattr(composer, 'opening_bridge_start', lambda _timing: bridge_word)
    sb, _ = compose(visual, timing, picks, {'id': 'gae'})
    by_moment = {s.get('moment'): s for s in sb['shots'] if s.get('moment')}
    m3_shot = by_moment['m3']
    m3_idx = sb['shots'].index(m3_shot)
    m3_end = sb['shots'][m3_idx + 1]['start']['t']
    expected_rel = round((bridge_t - m3_shot['start']['t']) / (m3_end - m3_shot['start']['t']), 6)
    assert m3_shot['params']['camera'][-1]['at']['rel'] == pytest.approx(expected_rel, abs=1e-5)
    _assert_no_cold_open_hard_cuts(sb, {'m1', 'm2', 'm3', 'm4', 'm5'})
    assert [f for f in run_tier1_checks(sb, picks=picks, visual=visual) if f['code'] == 'camera_restless'] == []
