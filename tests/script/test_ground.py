import pytest

from bti.script.store import Outline, OChapter, NChapter, Narration, Beat, Fact
from bti.script.validate import validate_outline, validate_narration
from bti.script.parse import parse_outline
from bti.script.generate import repetition_repairs


def outline():
    return Outline(thesis='Question', target_words=1000, chapters=[
        OChapter('c01', 'cold_open', 'Open', False, '', 100, ['f1']),
        OChapter('c02', 'ground', 'Ground', True, '', 100, ['f1']),
        OChapter('c03', 'chapter', 'Middle', True, '', 300, []),
        OChapter('c04', 'chapter', 'Later', True, '', 300, []),
        OChapter('c05', 'closing', 'End', True, '', 200, [])])


def test_role_survives_store_and_parser():
    o = outline()
    assert Outline.from_dict(o.to_dict()).chapters[1].role == 'ground'
    text = 'THESIS: Question\n\n## c01 Opening\nROLE: cold_open\nCARD: no\nBUDGET: 100\n\n## c02 Ground\nROLE: ground\nCARD: yes\nBUDGET: 100\n'
    assert parse_outline(text).outline.chapters[1].role == 'ground'


def test_missing_budget_and_late_fact():
    o = outline()
    o.chapters[1].role = 'chapter'
    o.chapters[1].facts = []
    o.chapters[3].facts = ['f1']
    issues = validate_outline(o)
    assert any(i['code'] == 'ground_missing' and i['level'] == 'error' for i in issues)
    assert any(i['code'] == 'ground_fact_late' and i['fact'] == 'f1' for i in issues)
    o.approval = {'approved': True, 'sha1': o.rev()}
    assert next(i for i in validate_outline(o) if i['code'] == 'ground_missing')['level'] == 'warning'
    o.chapters[1].role = 'ground'
    o.chapters[1].word_budget = 78
    assert any(i['code'] == 'ground_budget' for i in validate_outline(o))


def test_cold_open_outline_limits_are_warnings():
    o = outline()
    o.facts = [Fact(f'f{i}', 'A fact.', [], 'established', does=mark)
               for i, mark in enumerate(('ground', 'step', 'other', 'aside', 'background'), 1)]
    cold = o.chapters[0]
    cold.facts = ['f1', 'f2', 'f3']
    cold.word_budget = 90
    assert not [i for i in validate_outline(o) if i['code'].startswith('cold_open_')]

    cold.facts += ['f4', 'f5']
    cold.word_budget = 91
    warnings = [i for i in validate_outline(o) if i['code'].startswith('cold_open_')]
    assert all(i['level'] == 'warning' and i['chapter'] == cold.id for i in warnings)
    assert {i['code'] for i in warnings} == {'cold_open_too_many_facts', 'cold_open_side_fact', 'cold_open_budget'}
    assert [i['fact'] for i in warnings if i['code'] == 'cold_open_side_fact'] == ['f4', 'f5']


def test_ground_return_and_repair():
    o = outline()
    n = Narration(chapters=[NChapter('c02', 'ground', 'Ground', True, [Beat('b1', 'Ground fact.', ['f1'], [])]),
                            NChapter('c03', 'chapter', 'Later', True, [Beat('b2', 'A short return.', ['f1'], []), Beat('b3', 'A new point.', ['f1', 'f2'], [])])])
    issues = [i for i in validate_narration(n, o) if i['code'] == 'ground_told_again']
    assert [i['beat'] for i in issues] == ['b2']
    assert 'c03' in repetition_repairs(n, None, o)


@pytest.fixture
def planned_ground_return():
    o = outline()
    o.chapters[1].facts = ['f07']
    o.chapters[3].facts = ['f07']
    n = Narration(chapters=[
        NChapter('c02', 'ground', 'Ground', True, [
            Beat('b1', 'Giovanni and Costanza had no recorded children.', ['f07'], []),
        ]),
        NChapter('c04', 'chapter', 'Later', True, [
            Beat('b1424', 'Yet the records name no child ever born to Giovanni and Costanza. '
                 'What came of all that hope for one?', ['f07'], []),
        ]),
    ])
    return o, n


def test_planned_short_ground_return_is_allowed(planned_ground_return):
    o, n = planned_ground_return
    assert not any(i['code'] == 'ground_told_again' for i in validate_narration(n, o))


def test_unplanned_short_ground_return_warns(planned_ground_return):
    o, n = planned_ground_return
    o.chapters[3].facts = []
    assert [i['beat'] for i in validate_narration(n, o) if i['code'] == 'ground_told_again'] == ['b1424']


def test_planned_ground_return_over_thirty_words_warns(planned_ground_return):
    o, n = planned_ground_return
    n.chapters[1].beats[0].text = ' '.join(['word'] * 31)
    assert [i['beat'] for i in validate_narration(n, o) if i['code'] == 'ground_told_again'] == ['b1424']


@pytest.mark.parametrize("role", ['chapter', 'closing'])
def test_second_planned_ground_return_in_a_later_chapter_warns(planned_ground_return, role):
    o, n = planned_ground_return
    o.chapters[4].role = role
    o.chapters[4].facts = ['f07']
    n.chapters.append(NChapter('c05', role, 'End', True, [
        Beat('b1425', 'Their hope for an heir went unanswered.', ['f07'], []),
    ]))
    issues = validate_narration(n, o)
    assert [i['beat'] for i in issues if i['code'] == 'fact_said_too_often'] == ['b1425']
    assert [i['beat'] for i in issues if i['code'] == 'ground_told_again'] == ([] if role == 'closing' else ['b1425'])


def test_ground_return_boundaries_and_unrelated_facts():
    o = outline()
    n = Narration(chapters=[NChapter('c02', 'ground', 'Ground', True, [Beat('b1', 'Known.', ['f1'], [])]),
                            NChapter('c03', 'chapter', 'Later', True, [
                                Beat('b2', ' '.join(['word'] * 30), ['f1', 'f2'], []),
                                Beat('b3', ' '.join(['word'] * 31), ['f1', 'f2'], []),
                                Beat('b4', ' '.join(['word'] * 31), ['f2'], []),
                            ])])
    assert [i['beat'] for i in validate_narration(n, o) if i['code'] == 'ground_told_again'] == ['b3']


def test_ground_budget_limits_and_fact_return_rule():
    o = outline()
    for budget in (80, 180):
        o.chapters[1].word_budget = budget
        o.chapters[2].word_budget = 400 - budget
        assert not any(i['code'] == 'ground_budget' for i in validate_outline(o))
    o.chapters[1].word_budget = 181
    o.chapters[2].word_budget = 219
    assert any(i['code'] == 'ground_budget' for i in validate_outline(o))
    o.chapters[1].facts = []
    o.chapters[2].facts = ['f1']
    o.chapters[3].facts = ['f1']
    assert not any(i['code'] == 'ground_fact_late' for i in validate_outline(o))


def test_ground_narration_roundtrip_preserves_card():
    n = Narration(chapters=[NChapter('c02', 'ground', 'Ground', True, [Beat('b1', 'A fact.', ['f1'], ['faces'])])])
    restored = Narration.from_dict(n.to_dict())
    assert restored.chapters[0].role == 'ground'
    assert restored.chapters[0].card is True


def test_late_fact_needs_a_cold_open():
    o = outline()
    o.chapters[0].role = 'chapter'
    o.chapters[1].facts = []
    o.chapters[3].facts = ['f1']
    assert not any(i['code'] == 'ground_fact_late' for i in validate_outline(o))


def test_return_uses_ground_outline_fact_assignments():
    o = outline()
    n = Narration(chapters=[NChapter('c02', 'ground', 'Ground', True, [Beat('b1', 'Ground.', [], [])]),
                            NChapter('c03', 'chapter', 'Later', True, [Beat('b2', 'A return.', ['f1'], [])])])
    assert [i['beat'] for i in validate_narration(n, o) if i['code'] == 'ground_told_again'] == ['b2']
