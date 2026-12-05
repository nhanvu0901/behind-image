// worker endcard: the pure parts of the ending card on the script page (endcardlogic.js) and the agent select's word for a step's own default agent.
import test from 'node:test';
import assert from 'node:assert/strict';
import { stripView, cardRows, warningText, doneToast, outlineWithoutCard, shortTime, jobRunning } from '../../bti/editor/static/js/endcardlogic.js';
import { sourceView, STEP_ENDING_CARD } from '../../bti/editor/static/js/agentlogic.js';
import { ENDCARD_LABELS as L, SETTINGS_LABELS, CODE } from '../../bti/editor/static/js/labels.js';
import { issueText, cardJobErrorText } from '../../bti/editor/static/js/errmsg.js';

const VI = /[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]/i;
const CARD = {
  questions: [{ question: 'Who are the two people?', kind: 'who', answer_thing: 'the mirror', answer_paragraphs: ['PAY-01'], view: { text: 'It may be a promise.', paragraphs: ['PAY-02'] },
    first_sight: 'Two people stand in a room.', opening: { kind: 'clash', fact: 'The dates do not fit.', paragraphs: ['PAY-01'] },
    close_subject: 'the couple', close_view: { text: 'The room keeps a promise.', paragraphs: ['PAY-03'] }, close_look: 'the two of them standing together',
    needs: [{ fact: 'The mirror shows two people.', paragraphs: ['PAY-01'] }],
    ending: 'An ending of seventy words.', same_subject: 'yes' }],
  do_not_use: [{ paragraphs: ['PAY-09', 'HOD-03'], why: 'a caption' }],
};

test('the strip is hidden for a project that is not made from a library painting', () => {
  assert.equal(stripView(null).visible, false);
  assert.equal(stripView({ state: 'no_painting' }).visible, false);
});

test('the strip says the state of the card in Vietnamese, and what the button does', () => {
  const cur = stripView({ state: 'current', questions: ['a', 'b'], made_at: '2026-12-03T14:20:00-0400', agent: { label: 'Sonnet 5.5 High' }, card: CARD });
  assert.equal(cur.text, L.current(2));
  assert.equal(cur.meta, 'Sonnet 5.5 High · 03/12 14:20');
  assert.equal(cur.canOpen, true);
  assert.equal(cur.write.label, L.makeAgain);
  assert.equal(cur.warn, false);
  const none = stripView({ state: 'none', questions: [] });
  assert.equal(none.text, L.none);
  assert.equal(none.write.label, L.make);
  assert.equal(none.canOpen, false);
  assert.equal(stripView({ state: 'stale', card: CARD }).warn, true);
  assert.equal(stripView({ state: 'failed' }).text, L.failed);
  const run = stripView({ state: 'none' }, { job: { state: 'running' } });
  assert.equal(run.text, L.making);
  assert.equal(run.write.disabled, true);
  for (const s of ['none', 'current', 'stale', 'failed']) assert.match(stripView({ state: s, questions: [] }).text, VI);
});

test('the dialog rows keep the English text of the card and the paragraph ids', () => {
  const r = cardRows(CARD);
  assert.equal(r.questions.length, 1);
  const q = r.questions[0];
  assert.equal(q.question, 'Who are the two people?');
  assert.equal(q.head, 'Câu hỏi 1 (là ai)');
  assert.equal(q.answerIds, 'PAY-01');
  assert.equal(q.view, 'It may be a promise.');
  assert.equal(q.closeView, 'The room keeps a promise.');
  assert.equal(q.closeViewIds, 'PAY-03');
  assert.equal(q.closeLook, 'the two of them standing together');
  assert.equal('closeThing' in q, false);
  const none = cardRows({ questions: [{ question: 'q', close_view: null }] }).questions[0];
  assert.equal(none.closeView, '');
  assert.equal(none.closeLook, '');
  const older = cardRows({ questions: [{ question: 'q', close_thing: 'their hands', close_paragraphs: ['PAY-02'] }] }).questions[0];       // a stored older card
  assert.equal(older.closeView, '');
  assert.deepEqual(q.needs, [{ fact: 'The mirror shows two people.', ids: 'PAY-01' }]);
  assert.deepEqual(r.dnu, [{ ids: 'PAY-09, HOD-03', why: 'a caption', scope: 'ending' }]);
  assert.deepEqual(cardRows(null), { questions: [], dnu: [] });
  assert.equal(cardRows({ questions: [{ question: 'q', view: null }] }).questions[0].view, '');
});

test('the close is shown as the view of the whole picture and the last look, in Vietnamese labels', () => {
  assert.equal(L.closeView, 'Ý kết (câu cuối của video)');
  assert.equal(L.noCloseView, 'Sách không có nhận định về cả bức tranh.');
  assert.equal(L.closeLook, 'Hình cuối');
  assert.equal(L.closeThing, undefined);
  for (const code of ['card_close_no_view', 'card_close_look_missing', 'card_no_book_answers']) {
    assert.ok(L.warning[code], code);
    assert.notEqual(warningText({ code }), L.warningOther, code);
    assert.match(warningText({ code, message: 'English' }), VI, code);
  }
});

test('the dialog shows the first sight, opening kind and evidence', () => {
  const q = cardRows(CARD).questions[0];
  assert.equal(q.firstSight, 'Two people stand in a room.');
  assert.equal(q.openingFact, 'The dates do not fit.');
  assert.equal(q.openingIds, 'PAY-01');
  assert.equal(q.openingKind, 'không khớp');
  assert.equal(L.firstSight, 'Người xem thấy đầu tiên');
  assert.equal(L.opening, 'Dữ kiện mở đầu');
  assert.deepEqual(L.openingKind, { clash: 'không khớp', hidden: 'nhìn lại', consequence: 'hệ quả', unknown: 'khoảng trống', none: 'không có' });
  assert.equal(cardRows({ questions: [{ opening: { kind: 'none' } }] }).questions[0].openingKind, 'không có');
  assert.equal(cardRows({ questions: [{ question: 'old' }] }).questions[0].openingKind, '');
});

test('opening card warnings have Vietnamese titles and messages', () => {
  for (const code of ['card_first_sight_missing', 'card_opening_kind_unknown', 'card_opening_none_has_fact',
    'card_opening_missing_evidence', 'card_opening_unknown_paragraph', 'card_opening_is_answer']) {
    const warning = { code, question: 1, paragraphs: ['PAY-99'], message: 'English' };
    assert.match(CODE[code], VI, code);
    const result = issueText(warning);
    assert.equal(result.generic, undefined, code);
    assert.match(result.text, VI, code);
    assert.equal(warningText(warning), result.text, code);
  }
});

test('warnings, toasts and failures are Vietnamese sentences, never the server text', () => {
  assert.match(warningText({ code: 'card_close_off_subject', message: 'English' }), VI);
  assert.match(warningText({ code: 'something_new' }), VI);
  assert.deepEqual(doneToast({ result: { questions: 2 } }), [L.done(2), 'ok']);
  assert.match(cardJobErrorText({ error_kind: 'validation', error: 'The model ending card was refused twice' }).text, VI);
  assert.match(cardJobErrorText({ error_kind: 'timeout' }).text, VI);
  assert.equal(outlineWithoutCard({ result: { warnings: [{ code: 'ending_card_failed' }] } }), true);
  assert.equal(outlineWithoutCard({ result: { issues: [] } }), false);
  assert.equal(shortTime('x'), '');
  assert.equal(jobRunning({ state: 'queued' }), true);
});

test('the two checks of the close have a title and a sentence', () => {
  for (const code of ['closing_on_do_not_use', 'close_on_do_not_use', 'closing_extra_facts', 'closing_last_not_view', 'fact_untold']) {
    assert.ok(CODE[code], code);
    const t = issueText({ level: 'warning', code, message: 'English text', chapter: 'c07', fact: 'f12', paragraphs: ['PAY-30'], beat: 'b0040' }).text;
    assert.match(t, VI, code);
    assert.doesNotMatch(t, /English text/, code);
  }
});

test('the agent select says when a step uses its own default agent, and the settings name the role', () => {
  assert.equal(STEP_ENDING_CARD, 'ending_card');
  assert.deepEqual(sourceView({ id: 'sonnet', label: 'Sonnet 5.5 High', model: 'claude:claude-sonnet-5-5@high', source: 'step_default' }),
    { key: 'step_default', text: 'Mặc định của bước này', whole: false });
  assert.match(SETTINGS_LABELS.role.ending_card, VI);
});
