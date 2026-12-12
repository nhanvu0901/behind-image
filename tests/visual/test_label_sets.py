"""Fix 2-A: a finding on one label of a set of labels on one view is judged with the set.

The case is synthetic (a folding screen in three leaves: the left leaf, the middle leaf, the right leaf), never a painting the pipeline
is being fixed for."""
from bti.visual.review import LABEL_SET_BROKEN, _rows, review_and_repair

LEAVES = [{'moment': 'm1', 'region': 'LEFT_LEAF', 'text': 'Spring'},
          {'moment': 'm2', 'region': 'MIDDLE_LEAF', 'text': 'Summer'},
          {'moment': 'm3', 'region': 'RIGHT_LEAF', 'text': 'Winter'}]
WORDS = 'On the left leaf is Spring, in the middle Summer, and on the right Winter.'
CENTRE_UNNEEDED = {'code': 'mark_unneeded', 'moment': 'm2', 'thing': 'Summer',
                   'detail': 'The middle leaf is large and plain to see; the label Summer lies over the right leaf.'}


class Screen:
    """One joined view (one shot over m1..m3) whose labels an edit may change."""

    def __init__(self, labels=LEAVES):
        self.labels = [dict(lb) for lb in labels]
        self.version = 0

    def rows(self):
        return [{'id': 's1', 'moment': 'm1', 'moments': ['m1', 'm2', 'm3'], 'words': WORDS,
                 'labels': [dict(lb) for lb in self.labels], 'fingerprint': f'v{self.version}'}]

    def drop(self, text):
        self.labels = [lb for lb in self.labels if lb['text'] != text]
        self.version += 1

    def put_back(self, label):
        self.labels.append(dict(label))
        self.labels.sort(key=lambda lb: lb['moment'])
        self.version += 1


def review_once(problem):
    calls = []

    def review(ids):
        calls.append(ids)
        return {'shots': [{'id': sid, 'problems': [problem] if len(calls) == 1 else []} for sid in ids]}
    return review, calls


def test_a_finding_on_one_label_of_a_set_hands_the_edit_the_whole_set_and_says_so():
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)
    sent = []

    def edit(ids, instruction):
        sent.append((ids, instruction))
        return {'changed': []}
    review_and_repair(screen.rows, review, edit)
    ids, instruction = sent[0]
    assert ids == ['m1', 'm2', 'm3']
    assert 'bộ nhãn' in instruction and all(f'"{t}"' in instruction for t in ('Spring', 'Summer', 'Winter'))
    assert 'cannot_fix' in instruction                   # a reason of placement is a drawing fault, not a reason to remove


def test_a_single_label_gets_no_set_scope():
    screen = Screen(LEAVES[1:2])
    review, _ = review_once(CENTRE_UNNEEDED)
    sent = []
    review_and_repair(screen.rows, review, lambda ids, instruction: sent.append(instruction) or {'changed': []})
    assert 'bộ nhãn' not in sent[0]


def test_a_finding_on_a_pointer_beside_a_set_gets_no_set_scope():
    screen = Screen()
    review, _ = review_once({'code': 'mark_unneeded', 'moment': 'm1', 'thing': 'the ring round the bird',
                             'detail': 'The bird is plain to see.'})
    sent = []
    review_and_repair(screen.rows, review, lambda ids, instruction: sent.append(instruction) or {'changed': []})
    assert 'bộ nhãn' not in sent[0]


def test_replay_an_edit_that_drops_the_centre_label_ends_with_three_labels():
    """The replay of fix 2's done-when: three labels asked, a mark_unneeded finding on the centre label. The first edit removes it (the
    old behaviour); the loop asks the next edit to make the set whole, and the run ends with three labels."""
    screen = Screen()
    review, calls = review_once(CENTRE_UNNEEDED)
    sent = []

    def edit(ids, instruction):
        sent.append(instruction)
        if len(sent) == 1:
            screen.drop('Summer')
        elif 'đã bỏ nhãn "Summer"' in instruction:
            screen.put_back(LEAVES[1])
        return {'changed': ['s1']}
    result = review_and_repair(screen.rows, review, edit)
    assert [lb['text'] for lb in screen.labels] == ['Spring', 'Summer', 'Winter']
    assert len(sent) == 2 and result['rounds'] == 2
    assert not any(w['code'] == LABEL_SET_BROKEN for w in result['warnings'])
    assert not result['cannot_fix']


def test_replay_an_edit_that_keeps_dropping_the_centre_label_ends_with_a_cannot_fix_entry_never_two_labels_silently():
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)

    def edit(ids, instruction):
        if any(lb['text'] == 'Summer' for lb in screen.labels):
            screen.drop('Summer')
        return {'changed': ['s1']}
    result = review_and_repair(screen.rows, review, edit)
    assert len(screen.labels) == 2
    broken = [w for w in result['warnings'] if w['code'] == LABEL_SET_BROKEN]
    assert len(broken) == 1 and broken[0]['level'] == 'info' and '"Summer"' in broken[0]['message']
    notes = [n for n in result['cannot_fix'] if n.get('code') == LABEL_SET_BROKEN]
    assert len(notes) == 1 and notes[0]['moment'] in ('m1', 'm2', 'm3')
    assert all(isinstance(notes[0][k], str) for k in ('moment', 'finding', 'drawn', 'rule', 'tried'))


def test_an_edit_that_writes_cannot_fix_for_the_set_gets_no_second_note():
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)

    def edit(ids, instruction):
        if any(lb['text'] == 'Summer' for lb in screen.labels):
            screen.drop('Summer')
        return {'changed': ['s1'], 'cannot_fix': [{'moment': 'm2', 'finding': 'label lies over the right leaf', 'drawn': 'two labels',
                                                   'rule': 'labels stay inside their part', 'tried': 'another view'}]}
    result = review_and_repair(screen.rows, review, edit)
    assert not any(n.get('code') == LABEL_SET_BROKEN for n in result['cannot_fix'])
    assert [n['moment'] for n in result['cannot_fix']] == ['m2']


def test_removing_the_whole_set_is_allowed_and_reported_as_nothing():
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)

    def edit(ids, instruction):
        for text in ('Spring', 'Summer', 'Winter'):
            screen.drop(text)
        return {'changed': ['s1']}
    result = review_and_repair(screen.rows, review, edit)
    assert not any(w['code'] == LABEL_SET_BROKEN for w in result['warnings']) and not result['cannot_fix']


def test_a_dropped_label_whose_word_is_no_longer_spoken_is_not_a_broken_set():
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)
    words = {'w': WORDS}

    def rows():
        return [{**row, 'words': words['w']} for row in screen.rows()]

    def edit(ids, instruction):
        screen.drop('Summer')
        words['w'] = 'On the left leaf is Spring and on the right Winter.'
        return {'changed': ['s1']}
    result = review_and_repair(rows, review, edit)
    assert not any(w['code'] == LABEL_SET_BROKEN for w in result['warnings'])


def test_the_broken_set_is_report_only_for_an_automatic_run():
    from bti.auto_run.checks import judge
    screen = Screen()
    review, _ = review_once(CENTRE_UNNEEDED)

    def edit(ids, instruction):
        if any(lb['text'] == 'Summer' for lb in screen.labels):
            screen.drop('Summer')
        return {'changed': ['s1']}
    result = review_and_repair(screen.rows, review, edit)
    verdict = judge('storyboard', [w for w in result['warnings'] if w['code'] == LABEL_SET_BROKEN])
    assert verdict['errors'] == [] and verdict['stopping'] == []


def test_rows_carry_the_labels_the_visual_script_asks_for_on_each_shot():
    class Project:
        def timing(self):
            return {'words': [{'w': 'Spring', 's': 0.5, 'e': 0.9}]}

        def resolve(self):
            return {'shots': [{'id': 's1', 'moment': 'm1', '_t0': 0.0, '_t1': 4.0}], 'assets': {}}
    visual = {'moments': [{'id': 'm1', 'say': [{'labels': [{'region': 'LEFT_LEAF', 'text': 'Spring', 'word': 4}]},
                                               {'point': [{'region': 'BIRD', 'word': 2}]}]}]}
    rows = _rows(Project(), visual)
    assert rows[0]['labels'] == [{'moment': 'm1', 'region': 'LEFT_LEAF', 'text': 'Spring'}]
