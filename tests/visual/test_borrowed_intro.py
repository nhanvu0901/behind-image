import pytest

from bti.visual.validate import validate


def case(kind, show):
    doc = {'schema': 'bti.visual/1', 'made_from': {'narration': 'abc', 'timing': 'def'},
           'cast': [{'id': 'subject', 'name': 'Subject', 'kind': kind, 'also': [], 'sub': '', 'strip': True,
                     'shown_by': [{'picture': 'B'}]}],
           'wanted': [{'id': 'w1', 'subject': 'subject', 'kind': 'portrait', 'search': 'subject',
                       'alt': ['portrait'], 'period': None, 'status': 'found', 'picture': 'B', 'tried': []}],
           'moments': [{'id': 'm1', 'line': 'b1', 'w0': 0, 'w1': 2, 'about': 'subject', 'show': show,
                        'move': 'hold', 'from': 'whole', 'say': [{'intro': 'subject', 'word': 0}], 'why': 'test'}]}
    timing = {'words': [{'w': 'Subject', 's': 0, 'e': 1}, {'w': 'appears.', 's': 1, 'e': 6}],
              'beats': [{'id': 'b1', 'w0': 0, 'w1': 2}], 'duration': 6}
    picks = {'main_asset': 'A', 'assets': {'A': {}, 'B': {'title': 'Recorded subject'}, 'C': {'caption': 'Other picture'}}}
    return doc, timing, picks


@pytest.mark.parametrize('kind', ['person', 'place', 'work'])
@pytest.mark.parametrize('show', [{'picture': 'B'}, {'want': 'w1', 'else': {'whole': True}}, {'pair': [{'picture': 'B'}, {'picture': 'C'}]}])
def test_borrowed_intro_is_error_and_does_not_replace_caption(kind, show):
    doc, timing, picks = case(kind, show)
    issues = {i.get('code'): i for i in validate(doc, timing, picks)}
    issue = issues['intro_on_borrowed_picture']
    assert issue['rule'] == 'V6' and issue.get('level', 'error') == 'error'
    assert issue['args'] == {'moment': 'm1', 'subject': 'subject'}
    assert issue['fix'] == 'Remove the intro and set strip false.'
    assert 'intro_place_on_painting' not in issues
    assert 'picture_no_caption' in issues
    assert issues['strip_without_painting_view']['fix'] == "Set strip false: its picture's caption names it."
    doc['cast'][0]['strip'] = False
    doc['moments'][0]['say'] = []
    picks['assets']['B']['caption'] = 'Recorded subject'
    assert not {'intro_on_borrowed_picture', 'strip_without_painting_view', 'picture_no_caption'} & {i.get('code') for i in validate(doc, timing, picks)}


@pytest.mark.parametrize('kind', ['place', 'work'])
def test_place_or_work_on_painting_fix(kind):
    doc, timing, picks = case(kind, {'whole': True})
    issue = next(i for i in validate(doc, timing, picks) if i.get('code') == 'intro_place_on_painting')
    assert issue['fix'] == 'Remove the intro and set strip false: a place or another work is named by the caption of its picture.'


def test_person_introduced_on_painting_can_also_have_borrowed_depiction():
    doc, timing, picks = case('person', {'whole': True})
    doc['cast'][0]['shown_by'].append({'whole': True})
    issues = validate(doc, timing, picks)
    assert not {'intro_on_borrowed_picture', 'strip_without_painting_view'} & {i.get('code') for i in issues}
