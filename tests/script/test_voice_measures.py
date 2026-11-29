from script_helpers import make_narration
from bti.script.stats import narration_stats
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


def test_echo_and_belief_identify_original_sentences():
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
        assert {i['chapter'] for i in issues if i['code'] == 'belief_twice'} == {'c01', 'c02'}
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

