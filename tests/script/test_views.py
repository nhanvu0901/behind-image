import pytest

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
    o.chapters[1].facts.append('f99')
    n = make_narration()
    b = n.chapters[1].beats[0]
    b.text = 'I read that fold of green as the way a small child is held.'
    b.facts = [o.facts[0].id, 'f02']
    issues = voice_issues(n, o)
    assert any(x['code'] == 'i_without_view' and x['beat'] == b.id for x in issues)
    unused = [x for x in issues if x['code'] == 'view_unused']
    assert len(unused) == 1 and unused[0]['level'] == 'warning' and (unused[0]['chapter'], unused[0]['fact']) == ('c02', 'f99')
    assert unused[0]['message'] == ('c02: view f99 is listed for this chapter but no beat says it. Say it there once, in one sentence, as the opinion it is '
                                    'and at its author\'s own distance: "A reading"')
    b.facts.append('f99')
    issues = voice_issues(n, o)
    assert not any(x['code'] in ('i_without_view', 'view_unused', 'i_too_few') for x in issues)


def test_view_unused_is_measured_per_chapter_and_never_for_the_closing():
    o = make_outline()
    o.facts.append(Fact('f99', 'A reading', ['PAY-09'], 'view'))
    o.chapters[0].facts.append('f99')
    o.chapters[1].facts.append('f99')
    o.chapters[2].facts.append('f98')
    o.facts.append(Fact('f98', 'What the picture holds', ['PAY-09'], 'view'))
    n = make_narration()
    n.chapters[1].beats[0].text = 'I think the image is tender.'
    n.chapters[1].beats[0].facts = ['f99', 'f02']
    unused = [i for i in voice_issues(n, o) if i['code'] == 'view_unused']
    assert [(i['chapter'], i['fact']) for i in unused] == [('c01', 'f99')]        # the closing's view is checked by closing_last_not_view


def test_a_listed_fact_no_beat_of_its_chapter_cites_is_untold():
    o = make_outline()
    n = make_narration()                                       # every beat cites f01; c02 lists f02
    untold = [i for i in voice_issues(n, o) if i['code'] == 'fact_untold']
    assert [(i['chapter'], i['fact'], i['level']) for i in untold] == [('c02', 'f02', 'warning')]
    assert untold[0]['message'] == ('c02: fact f02 is listed for this chapter but no beat cites it. Tell it there, the thing together with what it is or meant, '
                                    'or cite it in the beat that already tells it: "The couple may be the Arnolfinis."')
    n.chapters[1].beats[1].facts = ['f02']
    assert not [i for i in voice_issues(n, o) if i['code'] == 'fact_untold']
    o.chapters[2].facts.append('f02')                          # never for the closing
    n.chapters[1].beats[0].facts = ['f02']
    assert not [i for i in voice_issues(n, o) if i['code'] == 'fact_untold']
    n.chapters[1].beats.clear()                                # a chapter with no beats has its own error
    assert not [i for i in voice_issues(n, o) if i['code'] == 'fact_untold' and i['chapter'] == 'c02']


def test_the_closing_lists_one_view_and_up_to_three_facts_with_earlier_homes():
    o = make_outline()
    o.facts += [Fact('f03', 'The mirror is convex.', ['PAY-09'], 'established'),
                Fact('f04', 'The candle is lit.', ['PAY-09'], 'established'),
                Fact('f98', 'The room was made for a meeting.', ['PAY-09'], 'view'),
                Fact('f99', 'The room keeps a promise.', ['PAY-09'], 'view')]
    o.chapters[1].facts.append('f03')
    close = o.chapters[2]
    close.facts = ['f99', 'f01', 'f02', 'f03']
    def issues():
        return [i for i in validate_outline(o) if i['code'] in ('closing_extra_facts', 'ground_fact_late')]
    assert not issues()
    close.facts.remove('f99')
    assert not issues()
    close.facts = ['f99', 'f04']
    missing, = issues()
    assert missing['level'] == 'warning' and missing['chapter'] == close.id and 'f04' in missing['message']
    close.facts = ['f99', 'f98']
    assert len(issues()) == 1
    o.chapters[1].facts.append('f04')
    close.facts = ['f99', 'f01', 'f02', 'f03', 'f04']
    assert len(issues()) == 1


def test_the_video_ends_on_the_view_kept_for_the_close():
    o = make_outline()
    o.facts.append(Fact('f99', 'The room keeps a promise.', ['PAY-09'], 'view'))
    o.chapters[2].facts = ['f99']
    n = make_narration()
    first, last = n.chapters[2].beats
    first.facts, last.facts = ['f99'], ['f01']                 # the view is said, but not last
    found = [i for i in voice_issues(n, o) if i['code'] == 'closing_last_not_view']
    assert len(found) == 1 and found[0]['level'] == 'warning'
    assert (found[0]['chapter'], found[0]['beat'], found[0]['fact']) == ('c03', last.id, 'f99')
    assert found[0]['message'] == ('c03: the close must end on the view kept for it (f99). Make it the last sentence, in a beat that cites it, '
                                   'and put nothing after it: "The room keeps a promise."')
    last.facts = ['f99']
    assert not [i for i in voice_issues(n, o) if i['code'] == 'closing_last_not_view']
    o.chapters[2].facts = ['f01']                              # no view kept for the close: nothing to check
    last.facts = ['f01']
    assert not [i for i in voice_issues(n, o) if i['code'] == 'closing_last_not_view']


def test_the_gate_stops_on_a_close_that_does_not_end_on_its_view_and_tolerates_the_rest():
    from bti.auto_run.checks import STOPS, TOLERATED
    assert STOPS['narration']['closing_last_not_view'] == ('the close does not end on its reserved view', 'đoạn kết chưa khép lại bằng nhận định dành cho nó')
    assert 'closing_last_not_view' not in TOLERATED['narration']
    assert {'view_unused', 'fact_untold'} <= TOLERATED['narration'] and 'closing_extra_facts' in TOLERATED['outline']
    assert '20%' in STOPS['narration']['words_off_target'][0] and 'lệch quá 20%' in STOPS['narration']['words_off_target'][1]


def test_a_listed_fact_and_view_left_untold_reach_the_repair_round(tproj):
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
    src = o.facts[0].sources
    o.facts += [Fact('f90', 'The picture may keep a promise.', src, 'view'), Fact('f91', 'The mirror is convex.', src, 'established')]
    answer = o.chapters[-3]                                    # the answer chapter: the mock writes one beat citing its first two facts
    answer.facts += ['f90', 'f91']
    store.save_outline(tproj, o)
    o = store.load_outline(tproj)
    store.approve(tproj, 'outline', o.rev())
    mock.CALLS.clear()
    wait(jobs.start('narration', tproj.name, 'mock', lambda j: generate.run_narration(j, tproj, spec)))
    retries = [c['user'] for c in mock.CALLS if c['retry'] and f'Chapters to write now: {answer.id}' in c['user']]
    assert any(f'{answer.id}: view f90 is listed for this chapter but no beat says it.' in t and f'{answer.id}: fact f91 is listed for this chapter but no beat cites it.' in t
               for t in retries)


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
    answer.word_budget, close.word_budget = 60, 80
    assert not {'answer_budget_high', 'closing_budget_high'} & {i['code'] for i in validate_outline(o)}
    answer.word_budget, close.word_budget = 61, 81
    issues = {i['code']: i for i in validate_outline(o)}
    assert issues['answer_budget_high']['chapter'] == answer.id
    assert issues['closing_budget_high']['chapter'] == close.id
    assert issues['answer_budget_high']['level'] == issues['closing_budget_high']['level'] == 'warning'


@pytest.mark.parametrize("role, text, expected", [
    ("cold_open", "What are they doing? Come into their house with me, and look at the two of them.", set()),
    ("cold_open", "I think they are leaving. What are they doing? Come into their house with me.", {"i_without_view"}),
    ("ground", "Come into their house with me, and look at the two of them.", {"i_without_view", "i_in_ground"}),
    ("ground", "Two men stand out there, about where you and I stand as we look at the painting.", set()),
    ("ground", "The painter puts you and me opposite the window.", set()),
    ("ground", "In English it reads, Petrus Christus made me in the year 1449.", set()),
    ("ground", "In English it reads Petrus Christus made me in the year 1449.", set()),
    ("ground", "Munch wrote, I cannot decide.", set()),
    ("ground", "The inscription says, I do not know.", set()),
    ("ground", "The inscription says I do not know.", set()),
    ("ground", 'She wrote, “I am not sure. I cannot tell.”', set()),
    ("ground", 'She wrote, “I cannot tell.” I think she finished the letter.',
     {"i_without_view", "i_in_ground"}),
    ("ground", "You and I stand there, but I cannot tell what the dog means.",
     {"i_without_view", "i_in_ground", "i_concludes_nothing"}),
    ("ground", "I think the dog is a tomb dog.", {"i_without_view", "i_in_ground"}),
    ("chapter", "For Dutch viewers, I believe this king could be the king of Spain.", {"i_without_view"}),
    ("ground", "I cannot tell what the inscription says, but a date is visible.",
     {"i_without_view", "i_in_ground", "i_concludes_nothing"}),
])
def test_narrator_i_distinguishes_views_from_bridges_shared_looking_and_quotes(role, text, expected):
    o = make_outline()
    n = make_narration(per_chapter=1)
    chapter = n.chapters[0 if role == "cold_open" else 1]
    chapter.role = o.chapter(chapter.id).role = role
    beat = chapter.beats[0]
    beat.text = text
    codes = {"i_without_view", "i_in_ground", "i_concludes_nothing"}
    assert {i["code"] for i in voice_issues(n, o) if i.get("beat") == beat.id} & codes == expected
