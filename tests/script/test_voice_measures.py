import pytest

from script_helpers import make_narration
from bti.script.stats import count_words, narration_stats, voice_counts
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


def test_five_scattered_so_openers_do_not_warn():
    n = make_narration()
    for beat in [b for c in n.chapters for b in c.beats][:5]:
        beat.text = 'So the light falls on the floor. The room is still.'
    assert not any(i['code'] == 'opener_repeated' for i in voice_issues(n))


@pytest.mark.parametrize('opener', ['And', 'But', 'So', 'Now'])
def test_repeated_opener_warns_once_on_the_third_sentence(opener):
    n = make_narration()
    c = n.chapters[0]
    c.beats[0].text = f'{opener} the door opens. {opener.upper()} the light comes in.'
    third = f'{opener} the room grows brighter.'
    c.beats[1].text = f'{third} {opener} the shadows recede.'

    warnings = [i for i in voice_issues(n) if i['code'] == 'opener_repeated']
    assert [(i['chapter'], i['beat'], i['sentence']) for i in warnings] == [
        (c.id, c.beats[1].id, third),
    ]


def test_repeated_opener_resets_at_a_chapter_boundary():
    n = make_narration()
    n.chapters[0].beats[-1].text = 'So the door opens. So the light comes in.'
    n.chapters[1].beats[0].text = 'So the room grows brighter. So the shadows recede.'
    assert not any(i['code'] == 'opener_repeated' for i in voice_issues(n))


def test_or_opener_warns_on_its_sentence():
    n = make_narration()
    beat = n.chapters[0].beats[0]
    sentence = 'Or the room is darker than it looks.'
    beat.text = f'Ordinary light fills the room. {sentence}'
    warnings = [i for i in voice_issues(n) if i['code'] == 'opener_repeated']
    assert [(i['beat'], i['sentence']) for i in warnings] == [(beat.id, sentence)]


def test_look_invites_warn_only_past_the_script_limit():
    from bti.auto_run.checks import TOLERATED

    n = make_narration()
    opening, body, outro = n.chapters
    outro.role = 'outro'
    opening.beats[0].text = 'Now look up. The painter asked us to notice the gold.'
    opening.beats[-1].text = 'Why does it shine? Look across to the window.'
    body.beats[0].text = ('And turn to the door. But come back to the figure. '
                          'So go back to the frame. Then follow the line of light.')
    outro.beats[0].text = 'Watch the window.'

    def warnings():
        return [i for i in voice_issues(n) if i['code'] == 'look_invites']

    assert warnings() == []
    excess = ['Notice the candle.', 'See where the floor ends.', 'Watch the shadow disappear.']
    body.beats[1].text = ' '.join(excess)
    assert [(i['chapter'], i['beat'], i['sentence'], i['level']) for i in warnings()] == [
        (body.id, body.beats[1].id, sentence, 'warning') for sentence in excess
    ]
    assert 'look_invites' in TOLERATED['narration']


@pytest.mark.parametrize('sentence', [
    'Numbered, weighed, divided.',
    "He had weighed the king and found he wasn't good enough.",
    'God counts the days of the kingdom.',
    'A merchant weighs coins on brass scales.',
    'A weight hangs from the scale beside her.',
    'The scales are empty.',
    'The scale tips under the sack.',
])
def test_ledger_words_allow_literal_details_and_story_actions(sentence):
    n = make_narration()
    n.chapters[0].beats[0].text = sentence
    assert voice_counts(sentence)[1] == narration_stats(n)['ledger_words'] == 0
    assert not any(i['code'] == 'ledger_words' for i in voice_issues(n))


@pytest.mark.parametrize('sentence', [
    'This tips the scale toward a wedding.',
    'The evidence leans the other way.',
    'The mirror weighs against that reading.',
    'The inscription leans in favour of a wedding.',
    'The missing seal tips the balance against a contract.',
    'The painter sides with the first reading.',
    'The detail weighs both ways.',
    'The verdict is still open.',
    'On balance, it looks like a wedding.',
    'The scales tip.',
])
def test_ledger_words_flag_the_narrators_weighing_of_readings(sentence):
    n = make_narration()
    beat = n.chapters[0].beats[0]
    beat.text = sentence
    warnings = [i for i in voice_issues(n) if i['code'] == 'ledger_words']
    assert [(i['beat'], i['sentence']) for i in warnings] == [(beat.id, sentence)]
    assert voice_counts(sentence)[1] == narration_stats(n)['ledger_words'] >= 1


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


def test_cold_open_commas_do_not_imply_too_many_things():
    n = make_narration()
    n.chapters[0].beats[0].text = 'Inside it, two tiny visitors stand in the doorway, exactly where we stand.'
    n.chapters[0].beats[0].show = ['mirror']
    assert not any(i['code'] == 'too_many_things' for i in voice_issues(n))


def test_nine_short_beats_warn_once_without_too_many_things():
    from bti.script.store import Beat
    n = make_narration()
    lines = ["On the right stands a woman in a green dress.",
             "Around them stretches a richly furnished room in a wealthy home.",
             "A small dog stands between them.", "A chandelier hangs above the couple.",
             "A mirror reflects the room.", "Two visitors appear in the doorway.",
             "Shoes lie on the floor.", "The window admits daylight.", "What does this scene mean?"]
    n.chapters[0].beats = [Beat(f'open{i}', line, [], ['painting']) for i, line in enumerate(lines)]
    issues = voice_issues(n)
    assert not any(i['code'] == 'too_many_things' for i in issues)
    thin = [i for i in issues if i['code'] == 'beats_too_thin']
    assert len(thin) == 1 and thin[0]['chapter'] == 'c01' and thin[0]['level'] == 'info'
    assert not any(i['code'] == 'beats_too_thin' and i['level'] == 'warning' for i in issues)
    from bti.auto_run.checks import TOLERATED
    assert 'beats_too_thin' in TOLERATED['narration']


def test_thin_beats_strict_boundaries_and_show_parts_warning():
    from bti.script.store import Beat
    n = make_narration()
    c = n.chapters[0]
    c.beats = [Beat('a', 'One short sentence.', [], ['a', 'b']),
               Beat('b', ' '.join(['word'] * 14) + '.', [], ['a'])]
    issues = voice_issues(n)
    assert not any(i['code'] == 'beats_too_thin' for i in issues)
    warning = next(i for i in issues if i['code'] == 'too_many_things')
    assert warning['beat'] == 'a' and 'separate sentences' not in warning['message']
    c.beats.append(Beat('c', 'Another short sentence.', [], ['a']))
    assert any(i['code'] == 'beats_too_thin' for i in voice_issues(n))
    c.beats[0].text = 'One sentence. Another sentence.'
    assert not any(i['code'] == 'beats_too_thin' for i in voice_issues(n))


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
    b.text = 'I think so. I believe so. "I agree. I see." The image is mine.'
    from script_helpers import make_outline
    from bti.script.store import Fact
    o = make_outline()
    for i in range(6):
        fid = f"f{90+i}"
        o.facts.append(Fact(fid, "A view", ["PAY-09"], "view"))
        o.chapters[-1].facts.append(fid)
    issues = voice_issues(n, o)
    warning = next(i for i in issues if i['code'] == 'i_too_few')
    assert warning['level'] == 'warning' and warning['count'] == 2
    assert warning['minimum'] == 3
    from bti.auto_run.checks import TOLERATED
    assert {'i_too_few', 'closing_too_long', 'i_in_ground', 'i_concludes_nothing'} <= TOLERATED['narration']
    b.text += ' I\'ve noticed this.'
    assert not any(i['code'] == 'i_too_few' for i in voice_issues(n, o))


def test_i_too_few_skips_cold_open_and_either_or_answer():
    from script_helpers import make_outline
    from bti.script.store import Fact

    o = make_outline()
    o.thesis = "Is this a wedding portrait, or a memorial?"
    o.facts.append(Fact("f90", "A view in answer.", ["PAY-09"], "view"))
    o.chapters[1].facts.append("f90")  # c02 is the answer chapter before closing c03
    n = make_narration()
    for c in n.chapters:
        for b in c.beats:
            b.text = "Plain fact."
    # Either-or answer chapter views are excluded, so i_too_few does not fire.
    assert not any(i["code"] == "i_too_few" for i in voice_issues(n, o))
    # When views are in a permitted chapter, i_too_few attaches to a valid body chapter, never cold_open.
    o.thesis = "Why does the mirror matter?"
    o.facts += [Fact("f91", "View two.", ["PAY-09"], "view"), Fact("f92", "View three.", ["PAY-09"], "view")]
    o.chapters[1].facts += ["f91", "f92"]
    warning = next(i for i in voice_issues(n, o) if i["code"] == "i_too_few")
    assert warning["chapter"] == "c02" and warning["chapter"] != "c01"


def test_month_may_and_would_are_not_counted_as_softeners():
    assert voice_counts("It was painted in May 1533.")[0] == 0
    assert voice_counts("May 1533 brought a sudden change.")[0] == 0
    assert voice_counts("That would make this painting a warning.")[0] == 0
    assert voice_counts("It may be painted in May.")[0] == 1
    assert voice_counts("May we look closer at the mirror?")[0] == 1


def test_ending_length_boundaries_and_year():
    n = make_narration()
    answer, close = n.chapters[-2:]
    close.role = 'closing'
    for c in (answer, close):
        for b in c.beats:
            b.text = ''
    def codes():
        return {i['code']: i for i in voice_issues(n)}
    answer.beats[0].text = ' '.join(['word'] * 80)
    close.beats[0].text = (' '.join(['Word'] * 20) + '. ') * 4
    assert not {'closing_too_long', 'answer_too_long', 'ending_too_long'} & codes().keys()
    assert codes()['ending_length']['level'] == 'info'
    answer.beats[0].text += ' extra'
    assert codes()['answer_too_long']['level'] == 'warning'
    assert codes()['ending_too_long']['level'] == 'warning'
    answer.beats[0].text = ' '.join(['word'] * 80)
    close.beats[0].text = 'Extra ' + close.beats[0].text
    assert 'closing_too_long' in codes()
    close.beats[0].text = 'One. Two. Three.'
    assert 'closing_too_long' not in codes()
    close.beats[0].text = ' '.join(['word'] * 31) + '.'
    assert 'closing_too_long' in codes()
    close.beats[0].text = 'The year was 1434.'
    assert 'closing_too_long' in codes()
    close.beats[0].text = ' '.join(['Word'] * 15) + '. ' + ' '.join(['Word'] * 15) + '.'
    answer.beats[0].text = ' '.join(['word'] * 60)
    assert codes()['ending_length']['words'] == 90
    answer.beats[0].text = ' '.join(['word'] * 59)
    assert 'ending_length' not in codes() and 'ending_too_long' not in codes()


def test_ground_narrator_i_and_non_conclusion_warn_on_rejected_sentence():
    n = make_narration()
    ground = n.chapters[1]
    ground.role = 'ground'
    sentence = 'I have looked at that calm, pale face for a long time, and it does not tell me which woman this is.'
    ground.beats[0].text = sentence
    issues = voice_issues(n)
    for code in ('i_in_ground', 'i_concludes_nothing'):
        warning = next(i for i in issues if i['code'] == code and i['beat'] == ground.beats[0].id)
        assert warning['level'] == 'warning' and warning['sentence'] == sentence
    assert 'The ground is record: tell it plainly, without I.' in next(i['message'] for i in issues if i['code'] == 'i_in_ground')


def test_non_conclusions_and_quoted_i_are_distinguished():
    n = make_narration()
    chapter = n.chapters[1]
    chapter.role = 'ground'
    beat = chapter.beats[0]
    for phrase in ('I cannot decide', "I can't decide", 'I am not sure', "I'm not sure", 'I cannot tell', 'I do not know', "I don't know", 'It does not tell me', 'I cannot make up my mind'):
        beat.text = phrase + '.'
        assert any(i['code'] == 'i_concludes_nothing' and i['beat'] == beat.id for i in voice_issues(n)), phrase
    beat.text = 'She said "I cannot decide." The painting is vivid.'
    assert not any(i['code'] in ('i_in_ground', 'i_concludes_nothing') and i['beat'] == beat.id for i in voice_issues(n))
    beat.text = 'I see a red dress.'
    chapter.role = 'chapter'
    assert not any(i['code'] in ('i_in_ground', 'i_concludes_nothing') and i['beat'] == beat.id for i in voice_issues(n))
