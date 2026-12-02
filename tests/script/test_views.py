from script_helpers import make_narration, make_outline
from bti.script.parse import _parse_fact_line, ParseResult
from bti.script.prompting import render_outline
from bti.script.store import Fact, Outline, doc_problem
from bti.script.validate import validate_outline, voice_issues


def test_view_round_trip_and_outline_checks():
    f = _parse_fact_line('f04 | view | PAY-09 | The green fold holds the child.', 'f99', ParseResult(False), None)
    assert f.certainty == 'view' and f.claim == 'The green fold holds the child.'
    o = make_outline()
    assert any(x['code'] == 'views_none' and x['level'] == 'info' for x in validate_outline(o))
    assert not any(x['code'] == 'i_too_few' for x in voice_issues(make_narration(), o))
    o.facts.append(f)
    o.chapters[0].facts.append(f.id)
    assert 'f04 | view | PAY-09' in render_outline(o)
    assert Outline.from_dict(o.to_dict()).facts[-1].certainty == 'view'
    assert doc_problem('outline', o.to_dict()) is None
    codes = {x['code'] for x in validate_outline(o)}
    assert {'view_in_ground', 'closing_no_view'} <= codes
    o.chapters[0].facts.remove(f.id)
    o.chapters[-1].facts.append(f.id)
    assert not {'views_none', 'view_in_ground', 'closing_no_view'} & {x['code'] for x in validate_outline(o)}


def test_i_requires_a_cited_view_and_tracks_unused():
    o = make_outline()
    o.facts.append(Fact('f99', 'A reading', ['PAY-09'], 'view'))
    o.chapters[-1].facts.append('f99')
    n = make_narration()
    b = n.chapters[-1].beats[0]
    b.text = 'I read that fold of green as the way a small child is held.'
    b.facts = [o.facts[0].id]
    issues = voice_issues(n, o)
    assert any(x['code'] == 'i_without_view' and x['beat'] == b.id for x in issues)
    assert any(x['code'] == 'view_unused' for x in issues)
    b.facts.append('f99')
    issues = voice_issues(n, o)
    assert not any(x['code'] in ('i_without_view', 'view_unused', 'i_too_few') for x in issues)


def test_view_unused_is_measured_per_chapter():
    o = make_outline()
    o.facts.append(Fact('f99', 'A reading', ['PAY-09'], 'view'))
    o.chapters[1].facts.append('f99')
    o.chapters[2].facts.append('f99')
    n = make_narration()
    n.chapters[1].beats[0].text = 'I think the image is tender.'
    n.chapters[1].beats[0].facts = ['f99']
    unused = [i for i in voice_issues(n, o) if i['code'] == 'view_unused']
    assert [(i['chapter'], i['fact']) for i in unused] == [('c03', 'f99')]


def test_plain_cited_view_counts_and_bookish_form_is_flagged():
    o = make_outline()
    o.facts.append(Fact('f99', 'A reading', ['PAY-09'], 'view'))
    o.chapters[-1].facts.append('f99')
    n = make_narration()
    b = n.chapters[-1].beats[0]
    b.facts = ['f99']
    b.text = 'This shows a tender scene.'
    assert not any(x['code'] == 'view_unused' and x.get('fact') == 'f99' for x in voice_issues(n, o))
    b.text = 'I read the green dress as a sign of grief.'
    assert any(x['code'] == 'i_bookish' and x['beat'] == b.id for x in voice_issues(n, o))


def test_fourth_opinion_opening_is_flagged():
    n = make_narration()
    for c in n.chapters:
        for b in c.beats:
            b.text = ''
    b = n.chapters[-1].beats[0]
    b.text = 'I think this matters. I think the light matters. I think the colour matters. I think the pose matters.'
    found = [x for x in voice_issues(n) if x['code'] == 'view_form_repeated']
    assert len(found) == 1 and found[0]['count'] == 4


def test_repeated_plain_facts_do_not_count_as_opinion_openings():
    o = make_outline()
    n = make_narration()
    b = n.chapters[-1].beats[0]
    b.text = 'This shows a red cloth. This shows a tree. This shows a room. This shows a window.'
    assert not any(x['code'] == 'view_form_repeated' for x in voice_issues(n, o))


def test_ending_outline_budgets_are_warnings_at_limits():
    o = make_outline()
    answer, close = o.chapters[-2:]
    close.role = 'closing'
    answer.word_budget, close.word_budget = 60, 40
    assert not {'answer_budget_high', 'closing_budget_high'} & {i['code'] for i in validate_outline(o)}
    answer.word_budget, close.word_budget = 61, 41
    issues = {i['code']: i for i in validate_outline(o)}
    assert issues['answer_budget_high']['chapter'] == answer.id
    assert issues['closing_budget_high']['chapter'] == close.id
    assert issues['answer_budget_high']['level'] == issues['closing_budget_high']['level'] == 'warning'
