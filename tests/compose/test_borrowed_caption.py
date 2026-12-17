import pytest

from bti.compose import compose


def case(kind='person', *, sub='merchant banker', mode='picture'):
    words = [{'w': 'word.' if i % 6 == 5 else 'word', 's': i, 'e': i + .9} for i in range(18)]
    timing = {'words': words, 'duration': 18, 'beats': [
        {'id': f'b{i}', 'w0': i * 6, 'w1': (i + 1) * 6, 'start': i * 6, 'end': (i + 1) * 6}
        for i in range(3)]}
    member = {'id': 'subject', 'name': 'Subject', 'kind': kind, 'also': [], 'strip': True,
              'sub': sub, 'shown_by': [{'picture': 'B'}, {'region': 'FACE'}]}
    moments = [{'id': f'm{i}', 'line': f'b{i}', 'w0': i * 6, 'w1': (i + 1) * 6,
                'show': show, 'move': 'hold', 'about': None, 'say': []}
               for i, show in enumerate([{'whole': True}, {'picture': 'B'}, {'region': 'FACE'}])]
    moments[1].update(about='subject', say=[{'intro': 'subject', 'word': 9}])
    visual = {'cast': [member], 'wanted': [], 'moments': moments}
    if mode == 'want':
        moments[1]['show'] = {'want': 'w1', 'else': {'whole': True}}
        visual['wanted'] = [{'id': 'w1', 'subject': 'subject', 'status': 'found', 'picture': 'B'}]
        member['shown_by'] = []
    elif mode == 'shows':
        member['shown_by'] = []
    picks = {'main_asset': 'A', 'assets': {
        'A': {'file': 'a.jpg', 'width': 3000, 'height': 2000, 'regions': {'FACE': {'x': 800, 'y': 600, 'rx': 200, 'ry': 300}}},
        'B': {'file': 'b.jpg', 'kind': 'image', 'width': 800, 'height': 1000,
              'caption': 'Portrait (Self Portrait?)', 'caption_by': ''}}}
    if mode == 'shows':
        picks['assets']['B']['shows'] = ['subject']
    return visual, timing, picks


@pytest.mark.parametrize('mode', ['picture', 'want', 'shows'])
@pytest.mark.parametrize('kind', ['person', 'place'])
def test_borrowed_label_uses_cast_credit_from_first_frame(mode, kind):
    visual, timing, picks = case(kind, mode=mode)
    sb, notes = compose(visual, timing, picks, 'gae')
    shot = next(s for s in sb['shots'] if s['id'] == 's_m1')
    caption, = shot['overlays']
    assert caption['technique'] == 'X-ANN-02'
    assert caption['start'] == shot['start']
    assert caption['dur'] == pytest.approx(6)
    assert caption['params']['look'] == 'plain'
    assert caption['params']['title'] == 'Portrait (Self Portrait?)'
    assert caption['params']['artist_year'] == 'merchant banker'
    assert caption['params']['pop_in_s'] == caption['params']['fade_out_s'] == 0
    assert any(n['what'] == "intro subject not drawn: the picture's caption names it" for n in notes)
    assert any(n['what'] == 'caption second line taken from the cast' for n in notes)


@pytest.mark.parametrize('sub,expected', [
    ('probably', ''), ('probably; trader in silks and luxury fabrics', 'trader in silks and luxury fabrics'),
    ('Probably the sitter; merchant banker', 'merchant banker'),
    ('died about 1433, painter in the city', 'died about 1433, painter in the city'),
    ('possibly; perhaps, maybe; likely, presumably; supposedly, thought to be a sitter; said to be a sitter, believed to be a sitter; ?', ''),
    ('A' * 61, ''), ('Portrait (Self Portrait?)', ''), ('người thợ', '')])
def test_cast_credit_is_clean(sub, expected):
    visual, timing, picks = case(sub=sub)
    sb, _ = compose(visual, timing, picks, 'gae')
    caption, = next(s for s in sb['shots'] if s['id'] == 's_m1')['overlays']
    assert caption['params']['artist_year'] == expected


@pytest.mark.parametrize('override', [False, True])
def test_existing_credit_wins(override):
    visual, timing, picks = case()
    picks['assets']['B']['caption_by'] = 'Studio, 1600'
    if override:
        visual['captions'] = {'B': {'title': 'Recorded work', 'by': 'Workshop, 1601'}}
    sb, notes = compose(visual, timing, picks, 'gae')
    caption, = next(s for s in sb['shots'] if s['id'] == 's_m1')['overlays']
    assert caption['params']['artist_year'] == ('Workshop, 1601' if override else 'Studio, 1600')
    assert not any(n['what'] == 'caption second line taken from the cast' for n in notes)


def test_main_card_subtitle_hedge_removed_and_borrowed_intro_not_repeated():
    visual, timing, picks = case(sub='Probably; merchant banker')
    visual['moments'][2]['say'] = [{'intro': 'subject', 'word': 13}]
    sb, _ = compose(visual, timing, picks, 'gae')
    assert not any(o['technique'] == 'X-ANN-01' for s in sb['shots'] for o in s['overlays'])
    visual['moments'][1]['say'] = []
    sb, notes = compose(visual, timing, picks, 'gae')
    card, = [o for s in sb['shots'] for o in s['overlays'] if o['technique'] == 'X-ANN-01']
    assert card['params']['sub'] == 'merchant banker'
    assert any(n['what'] == 'subtitle hedge removed' for n in notes)


def test_clip_gets_caption_and_cast_credit():
    visual, timing, picks = case(kind='place')
    picks['assets']['B'].update(kind='video', file='b.mp4', duration=6)
    sb, notes = compose(visual, timing, picks, 'gae')
    shot = next(s for s in sb['shots'] if s['id'] == 's_m1')
    assert shot['technique'] == 'FOOT-01'
    caption, = shot['overlays']
    assert caption['technique'] == 'X-ANN-02'
    assert caption['start'] == shot['start']
    assert caption['params']['artist_year'] == 'merchant banker'
    assert any(n['what'] == "intro subject not drawn: the picture's caption names it" for n in notes)


def test_empty_override_uses_cast_credit_even_with_existing_record_credit():
    visual, timing, picks = case()
    picks['assets']['B']['caption_by'] = 'Studio, 1600'
    visual['captions'] = {'B': {'title': 'Recorded work', 'by': ''}}
    sb, notes = compose(visual, timing, picks, 'gae')
    caption, = next(s for s in sb['shots'] if s['id'] == 's_m1')['overlays']
    assert caption['params']['title'] == 'Recorded work'
    assert caption['params']['artist_year'] == 'merchant banker'
    assert any(n['what'] == 'caption second line taken from the cast' for n in notes)


@pytest.mark.parametrize('kind', ['person', 'work'])
def test_cast_credit_requires_a_depicted_person_or_place(kind):
    visual, timing, picks = case(kind)
    visual['cast'][0]['shown_by'] = [] if kind == 'person' else [{'picture': 'B'}]
    sb, _ = compose(visual, timing, picks, 'gae')
    caption, = next(s for s in sb['shots'] if s['id'] == 's_m1')['overlays']
    assert caption['params']['artist_year'] == ''


def test_saved_legacy_intro_compose_action_accepts_new_caption_rule(tmp_path, monkeypatch):
    import json
    from bti.compose.api import compose_project
    from bti.scorecard import build
    from bti.visual import check

    visual, timing, picks = case()
    from PIL import Image, ImageDraw
    for key, color in [('A', 'navy'), ('B', 'orange')]:
        asset = picks['assets'][key]
        picture = Image.new('RGB', (asset['width'], asset['height']), color)
        if key == 'B':
            ImageDraw.Draw(picture).ellipse((10, 10, 500, 500), fill='black')
        picture.save(tmp_path / asset['file'])
    for name, value in [('visual', visual), ('timing', timing), ('picks', picks)]:
        (tmp_path / f'{name}.json').write_text(json.dumps(value))
    # The validator's geometry checks are independent of this route test.
    monkeypatch.setattr(check, 'validate', lambda *args, **kwargs: [
        {'rule': 'V6', 'moment': 'm1', 'code': 'intro_on_borrowed_picture'},
        {'rule': 'V6', 'moment': None, 'code': 'strip_without_painting_view'},
    ])
    monkeypatch.setattr(build, 'make_for_project', lambda *args, **kwargs: None)
    compose_project(tmp_path)
    saved = json.loads((tmp_path / 'storyboard.json').read_text())
    shot = next(s for s in saved['shots'] if s['id'] == 's_m1')
    assert [o['technique'] for o in shot['overlays']] == ['X-ANN-02']
