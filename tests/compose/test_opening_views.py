"""Fix 1-B: an opening of a crowded multi-panel painting composes into whole, a whole part, a travel to the turn, whole."""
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


def _opening():
    words, beats, t = [], [], 2.0
    for i, s in enumerate(SENTENCES):
        w0 = len(words)
        for tok in s.split():
            words.append({'w': tok, 's': round(t, 2), 'e': round(t + 0.55, 2)})
            t += 0.62
        t += 0.4
        beats.append({'id': f'b{i+1}', 'chapter': 'c01' if i < 4 else 'c02', 'text': s, 'w0': w0, 'w1': len(words)})
    timing = {'duration': round(t + 1.0, 2), 'words': words, 'beats': beats,
              'chapters': [{'id': 'c01', 'role': 'cold_open', 'w0': 0, 'w1': beats[3]['w1']},
                           {'id': 'c02', 'role': 'ground', 'w0': beats[4]['w0'], 'w1': len(words)}]}
    timing['beats'][2]['turn'] = True
    creature = next(i for i in range(beats[2]['w0'], beats[2]['w1']) if words[i]['w'] == 'creature')

    def moment(i, show, move, say=()):
        b = beats[i]
        return {'id': f'm{i+1}', 'line': b['id'], 'w0': b['w0'], 'w1': b['w1'], 'about': None, 'show': show,
                'move': move, 'from': 'previous', 'say': list(say), 'why': 'test'}
    visual = {'schema': 'bti.visual/1', 'made_from': {'narration': 'n', 'timing': 't'}, 'cast': [], 'wanted': [],
              'moments': [moment(0, {'whole': True}, 'hold'), moment(1, {'region': 'LEFT_WING'}, 'push'),
                          moment(2, {'region': 'LOWER_LEFT'}, 'travel', [{'point': [{'region': 'CREATURE', 'word': creature}]}]),
                          moment(3, {'whole': True}, 'pull'), moment(4, {'whole': True}, 'hold')]}
    picks = {'schema': 'bti.picks/1', 'main_asset': 'A',
             'assets': {'A': {'kind': 'image', 'file': 'media/painting.png', 'width': W, 'height': H, 'regions': REGIONS}}}
    return visual, timing, picks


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
