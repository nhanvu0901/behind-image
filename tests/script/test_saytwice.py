import pytest

from bti.script.store import Beat, NChapter, Narration, OChapter, Outline
from bti.script.validate import repetition_issues, validate_outline, validate_narration
from script_helpers import make_outline, make_narration


def test_fact_in_three_chapters_is_error():
    o = make_outline()
    for c in o.chapters:
        c.facts = ['f01']
    issues = [i for i in validate_outline(o) if i['code'] == 'fact_in_too_many_chapters']
    assert len(issues) == 1 and issues[0]['level'] == 'error' and issues[0]['chapters'] == ['c01', 'c02', 'c03']


def test_repeated_fact_and_words_are_reported():
    o = make_outline(True)
    n = make_narration(per_chapter=1)
    texts = ['The little dog lies beside her feet.', 'THE LITTLE DOG lies beside her feet!', 'The little dog lies beside her feet.']
    for c, text in zip(n.chapters, texts):
        c.beats[0].text = text
    issues = validate_narration(n, o)
    for code in ('fact_said_too_often', 'return_same_words', 'sentence_repeated'):
        assert any(i['code'] == code for i in issues)


def test_dog_telling_can_span_two_beats_before_its_planned_return():
    n = Narration(chapters=[
        NChapter('c06', 'chapter', 'The dog', True, [
            Beat('b0553', 'But on late medieval tombs, a small dog was often carved lying at the feet '
                 'of the woman buried there. People believed it would follow her.', ['f53'], []),
            Beat('b0554', 'This little dog may stand where those carved dogs lay, at the feet of the dead.', ['f53'], []),
        ]),
        NChapter('c09', 'closing', 'Closing', False, [
            Beat('b0521', 'The dog beside her could be keeping her company beyond death.', ['f53'], []),
        ]),
    ])
    o = Outline(chapters=[OChapter(c.id, c.role, c.title, c.card, facts=['f53']) for c in n.chapters])
    assert repetition_issues(n, outline=o) == []


def test_cold_open_question_can_echo_the_scene():
    cold = NChapter('c01', 'cold_open', 'Opening', False, [
        Beat('b0487', 'They stand hand in hand in their home, as if on their wedding day.', ['f01'], []),
        Beat('b0489', 'Is this a couple on their wedding day, or a husband beside a wife already dead?', ['f01'], []),
    ])
    assert repetition_issues(Narration(chapters=[cold])) == []


def test_same_chapter_still_warns_for_a_copied_full_sentence():
    chapter = NChapter('c06', 'chapter', 'The dog', True, [
        Beat('b0553', 'There is a dog at her feet. It faces the door.', ['f53'], []),
        Beat('b0554', 'There is a dog at her feet. It could be waiting.', ['f53'], []),
    ])
    issues = repetition_issues(Narration(chapters=[chapter]))
    assert [(i['code'], i['words']) for i in issues] == [
        ('sentence_repeated', 'there is a dog at her feet'),
    ]


def test_inscription_return_in_another_chapter_still_warns():
    n = Narration(chapters=[
        NChapter('c01', 'cold_open', 'Opening', False, [
            Beat('b0488', 'Above the mirror the painter wrote the year 1434.', ['f05'], []),
        ]),
        NChapter('c02', 'ground', 'Ground', True, [
            Beat('b0525', 'Above the mirror the painter wrote in Latin.', ['f05'], []),
        ]),
    ])
    issues = repetition_issues(n)
    assert any(i['code'] == 'return_same_words' and i['beats'] == ['b0488', 'b0525'] for i in issues)
    n.chapters[1].beats[0].text = 'Above the mirror the year is written in Latin.'
    assert repetition_issues(n) == []  # Only the location phrase is shared.


def test_third_chapter_still_warns_and_repairs_only_that_chapter():
    from bti.script.generate import repetition_repairs

    n = make_narration(per_chapter=1)
    for c, text in zip(n.chapters, ['They face us.', 'The pair stands upright.', 'Both stay on their feet.']):
        c.beats[0].text = text
    n.chapters[0].beats.append(Beat('b0489', 'Their eyes meet ours.', ['f01'], []))
    issue, = repetition_issues(n)
    assert issue['code'] == 'fact_said_too_often'
    assert issue['chapters'] == ['c01', 'c02', 'c03']
    assert issue['beat'] == n.chapters[2].beats[0].id
    assert set(repetition_repairs(n, None)) == {'c03'}


def test_repair_plan_targets_later_chapters_with_specific_evidence():
    from bti.script.generate import repetition_repairs
    n = make_narration(per_chapter=1)
    for c in n.chapters:
        c.beats[0].text = 'The little dog lies beside her feet.'
    plan = repetition_repairs(n, None)
    assert set(plan) == {'c02', 'c03'}
    assert 'f01' in plan['c03'] and 'b0001' in plan['c03'] and 'little dog' in plan['c03']


@pytest.mark.parametrize('text', [
    'Giovanni di Arnolfini The Arnolfini Portrait.',
    'Giovanni di Arnolfini, 1433.',
    'Costanza, 12 June 1433.',
    'Costanza, June 12th, 1433.',
    '1433.',
])
def test_names_and_dates_alone_are_not_repetition(text):
    n = make_narration(per_chapter=1)
    n.chapters = n.chapters[:2]
    for c in n.chapters:
        c.beats[0].text = text
    brief = {'painting': {'title': 'The Arnolfini Portrait'},
             'cast': [{'name': 'Giovanni di Arnolfini'}, {'name': 'Costanza'}]}
    assert repetition_issues(n, brief) == []


@pytest.mark.parametrize('later, code, run', [
    ('By the time Costanza died in 1433, the painting was still unfinished.',
     'return_same_words', 'costanza died in 1433'),
    ('Records survive. His first wife, Costanza, died in 1433.',
     'sentence_repeated', 'his first wife costanza died in 1433'),
])
def test_cold_open_turn_repair_quotes_the_earlier_sentence_for_the_later_chapter(later, code, run):
    from bti.script.generate import repetition_repairs

    n = make_narration(per_chapter=1)
    n.chapters = n.chapters[:2]
    cold, ground = n.chapters
    turn = 'His first wife, Costanza, died in 1433.'
    cold.beats[0].text = f'The painter signed the panel. {turn}'
    ground.beats[0].text = later
    if code == 'sentence_repeated':
        ground.beats[0].facts = ['f02']
    brief = {'cast': [{'name': 'Costanza'}]}
    assert [(i['code'], i['words']) for i in repetition_issues(n, brief)] == [(code, run)]
    plan = repetition_repairs(n, brief)
    assert set(plan) == {ground.id}
    assert f'"{turn}"' in plan[ground.id] and f'"{run}"' in plan[ground.id]
    assert 'The painter signed the panel.' not in plan[ground.id]
    assert 'in new words' in plan[ground.id]
    assert 'adds no new fact or consequence, remove it' in plan[ground.id]
    assert 'vague synonyms' in plan[ground.id]


def test_repeated_sentence_inside_cold_open_does_not_target_a_cold_open_repair():
    from bti.script.generate import repetition_repairs

    n = make_narration(per_chapter=1)
    n.chapters = n.chapters[:1]
    first = n.chapters[0].beats[0]
    first.text = 'His first wife, Costanza, died in 1433.'
    n.chapters[0].beats.append(Beat(n.new_beat_id(), first.text, first.facts))
    assert any(i['code'] == 'sentence_repeated' for i in repetition_issues(n))
    assert repetition_repairs(n, None) == {}


def test_planned_closing_return_only_repairs_copied_sentences_and_extra_mentions():
    from bti.script.generate import repetition_repairs

    o = make_outline()
    o.chapters[0].facts = []
    o.chapters[1].role = 'ground'
    o.chapters[2].facts = ['f02']
    n = make_narration(per_chapter=1)
    cold, home, close = n.chapters
    cold.beats[0].text, cold.beats[0].facts = 'The painter chose this room.', []
    home.beats[0].text = 'Here the mirror on the far wall holds two people.'
    home.beats[0].facts = close.beats[0].facts = ['f02']
    close.beats[0].text = ('Now the mirror on the wall holds their promise. '
                           'Two people who came together will remain joined in this little room '
                           'even after everyone who saw them has gone home.')
    assert close.id not in repetition_repairs(n, None, o)

    o.chapters[2].facts = []
    assert close.id in repetition_repairs(n, None, o)
    o.chapters[2].facts = ['f02']
    for sentence in (home.beats[0].text, 'That glass still shines.'):
        home.beats[0].text = sentence
        close.beats[0].text = sentence
        assert 'repeat' in repetition_repairs(n, None, o)[close.id]

    cold.beats[0].facts = ['f02']
    close.beats[0].text = 'The glass keeps their promise in sight.'
    counts = [i for i in validate_narration(n, o) if i['code'] == 'fact_said_too_often']
    count, = counts
    assert count['chapter'] == close.id and count['beat'] == close.beats[0].id
    assert close.id in repetition_repairs(n, None, o)


def test_job_repairs_repetition_with_evidence(tproj):
    import time
    from bti.script import generate, store
    from bti.script.providers import mock
    from bti.script.runner import ScriptJobs
    spec = {'id': 'mock', 'provider': 'mock', 'model': 'mock', 'key_env': None}
    jobs = ScriptJobs()
    def wait(job):
        deadline = time.time() + 30
        while job.state not in ('done', 'error', 'cancelled') and time.time() < deadline:
            time.sleep(.02)
        assert job.state == 'done', job.error
        return job
    wait(jobs.start('outline', tproj.name, 'mock', lambda j: generate.run_outline(j, tproj, spec)))
    o = store.load_outline(tproj)
    store.approve(tproj, 'outline', o.rev())
    mock.CALLS.clear()
    job = wait(jobs.start('narration', tproj.name, 'mock', lambda j: generate.run_narration(j, tproj, spec)))
    assert not [c for c in mock.CALLS if c['retry']]
    prompt, = [c['user'] for c in mock.CALLS if c['user'].startswith('PHASE: narration_editor')]
    n = store.load_narration(tproj)
    assert job.result['rev'] == n.rev()
    issues = repetition_issues(n, outline=o)
    assert issues
    for issue in issues:
        assert issue["code"] in prompt and all(bid in prompt for bid in issue["beats"])
        if "words" in issue:
            assert issue["words"] in prompt


def test_brief_uses_known_visual_cast_for_name_exemption(tproj):
    import json
    from bti.script.brief import build_brief
    (tproj / 'visual.json').write_text(json.dumps({'cast': [{'name': 'Giovanni di Arnolfini', 'also': []}]}), encoding='utf-8')
    assert build_brief(tproj)['cast'][0]['name'] == 'Giovanni di Arnolfini'


def test_possessive_painting_and_artist_names_stay_exempt_from_same_word_returns():
    from bti.script.validate import repetition_issues
    n = make_narration(per_chapter=1)
    n.chapters = n.chapters[:2]
    n.chapters[0].beats[0].text = "Rembrandt van Rijn's Belshazzar’s Feast."
    n.chapters[1].beats[0].text = "Rembrandt van Rijn’s Belshazzar's Feast."
    brief = {'painting': {'title': 'Belshazzar’s Feast', 'artist': 'Rembrandt van Rijn'}, 'cast': []}
    assert not [i for i in repetition_issues(n, brief) if i['code'] == 'return_same_words']


@pytest.mark.parametrize("run, expected", [
    ("model of the planets", set()),
    ("the scream of nature", set()),
    ("hands to its head", set()),
    ("on the counter in front of", set()),
    ("the woman at the cliff edge", set()),
    ("the man by the tree on", set()),
    ("the room in that age a", set()),
    ("the brothers paid for a picture of their", {"sentence_repeated", "return_same_words"}),
    ("three walkers in old fashioned clothes stand at the", {"sentence_repeated", "return_same_words"}),
    ("died in 1433 and", {"return_same_words"}),
])
def test_shared_runs_distinguish_short_names_from_repeated_claims(run, expected):
    n = Narration(chapters=[
        NChapter('c01', 'chapter', 'First', True, [Beat('b0001', f'Before {run} begins.', ['f01'], [])]),
        NChapter('c02', 'chapter', 'Second', True, [Beat('b0002', f'After {run} ends.', ['f01'], [])]),
    ])
    assert {i['code'] for i in repetition_issues(n)} == expected


@pytest.mark.parametrize("same_chapter", [True, False])
def test_even_a_short_whole_sentence_repeated_between_beats_warns(same_chapter):
    first = Beat('b0001', 'A green dress. The woman stands back.', ['f01'], [])
    second = Beat('b0002', 'Her face is still. A green dress.', ['f01'], [])
    chapters = [NChapter('c01', 'chapter', 'First', True, [first])]
    if not same_chapter:
        chapters.append(NChapter('c02', 'chapter', 'Second', True, []))
    chapters[-1].beats.append(second)
    assert any(i['code'] == 'sentence_repeated' and i['words'] == 'a green dress'
               for i in repetition_issues(Narration(chapters=chapters)))
