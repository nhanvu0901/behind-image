from script_helpers import make_narration
from bti.script.stats import count_words, narration_stats
from bti.script.validate import voice_issues


def test_voice_measures_find_places_and_leave_warnings():
    n = make_narration()
    n.chapters[0].beats[0].text = 'Perhaps it could be true. So the evidence is thin, the candle is out, the dog is small.'
    n.chapters[0].beats[0].show = ['candle', 'dog', 'window', 'mirror']
    n.chapters[1].beats[0].text = 'In our view this might be true. Or it seems likely.'
    issues = voice_issues(n)
    codes = {i['code'] for i in issues}
    assert {'softener_density', 'softener_stack', 'ledger_words', 'too_many_things', 'opener_repeated'} <= codes
    assert all(i['level'] == 'warning' and i.get('chapter') and i.get('beat') for i in issues)
    from bti.auto_run.checks import TOLERATED
    assert codes <= TOLERATED["narration"]
    st = narration_stats(n)
    assert st['softeners_per_1000'] > 9 and st['ledger_words'] >= 2


def test_echo_identifies_original_sentence_and_beliefs_are_allowed():
    n = make_narration()
    n.chapters[0].beats[0].text = 'I believe the paint layer shows what happened.'
    n.chapters[1].beats[0].text = 'In our view this is where the story begins.'
    from bti.script.validate import _instruction_runs
    words = 'the paint layer shows what happened'.split()
    index = _instruction_runs()
    key = tuple(words)
    previous = index.get(key)
    index[key] = [(words, 0)]
    try:
        issues = voice_issues(n)
        assert any(i['code'] == 'instruction_echo' and i['found'] == 'the paint layer shows what happened' for i in issues)
        assert not any('belief' in i['code'] for i in issues)
    finally:
        if previous is None:
            del index[key]
        else:
            index[key] = previous


def test_cold_open_three_objects_with_long_first_clause_is_flagged():
    n = make_narration()
    sentence = 'But a round mirror shows two more people at the door, one candle burns in broad daylight, and two pairs of shoes lie taken off.'
    n.chapters[0].beats[0].text = sentence
    n.chapters[0].beats[0].show = ['mirror', 'candle', 'shoes']
    assert any(i['code'] == 'too_many_things' and i['sentence'] == sentence for i in voice_issues(n))



def test_softener_density_ranks_only_actual_hedges():
    n = make_narration()
    text = ('Two more people appear in the glass. Inside it, Giovanni appears from behind. '
            'Perhaps it might be true. It could be true. ' + ' '.join(f'Maybe detail {i}.' for i in range(12)))
    n.chapters[0].beats[0].text = text
    density = [i for i in voice_issues(n) if i['code'] == 'softener_density']
    assert len(density) == 10
    assert density[0]['sentence'] == 'Perhaps it might be true.'
    assert [i['count'] for i in density] == [2] + [1] * 9
    assert all('appear' not in i['sentence'].lower() for i in density)
    assert narration_stats(n)['softeners_per_1000'] == round(1000 * 15 / sum(count_words(b.text) for c in n.chapters for b in c.beats), 1)


def test_narrator_i_counts_sentences_outside_quotes_and_at_word_boundaries():
    n = make_narration()
    for c in n.chapters:
        for b in c.beats:
            b.text = ''
    b = n.chapters[0].beats[0]
    b.text = 'I think so. I believe so. My view holds. Me too. I\'m here. "I agree. I see." The image is mine.'
    issues = voice_issues(n)
    warning = next(i for i in issues if i['code'] == 'i_too_few')
    assert warning['level'] == 'warning' and warning['count'] == 5
    assert 'six to ten' in warning['message']
    from bti.auto_run.checks import TOLERATED
    assert {'i_too_few', 'closing_too_long'} <= TOLERATED['narration']
    b.text += ' I\'ve noticed this.'
    assert not any(i['code'] == 'i_too_few' for i in voice_issues(n))


def test_closing_warns_only_over_sixty_words_or_a_four_digit_year():
    n = make_narration()
    closing = n.chapters[-1]
    closing.role = 'closing'
    for b in closing.beats:
        b.text = ''
    closing.beats[0].text = ' '.join(['word'] * 60)
    assert not any(i['code'] == 'closing_too_long' for i in voice_issues(n))
    closing.beats[0].text += ' extra'
    warning = next(i for i in voice_issues(n) if i['code'] == 'closing_too_long')
    assert warning['level'] == 'warning' and 'two or three sentences' in warning['message']
    assert 'no recap or new history' in warning['message']
    closing.beats[0].text = 'I think this matters in 1434.'
    assert any(i['code'] == 'closing_too_long' for i in voice_issues(n))
    closing.role = 'chapter'
    assert not any(i['code'] == 'closing_too_long' for i in voice_issues(n))
