// brief 7: two narrations per run. The pure parts of the strip on the script page (versionslogic.js), its words, and the Vietnamese text of
// the three warnings a two-version job can leave.
import test from 'node:test';
import assert from 'node:assert/strict';
import { secondWriterBody, stripView, versionsOf, versionsBody, pickSentence, VALUES } from '../../bti/editor/static/js/versionslogic.js';
import { STEP_NARRATION_JUDGE, STEP_SCRIPT_SECOND } from '../../bti/editor/static/js/agentlogic.js';
import { VERSIONS_LABELS as L, AGENT_LABELS, SETTINGS_LABELS } from '../../bti/editor/static/js/labels.js';
import { issueText } from '../../bti/editor/static/js/errmsg.js';
import { mockApi } from '../../bti/editor/static/js/mockapi.js';

const VI = /[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]/i;
const JUDGED = { judged: true, current: true, picked: 'second', picked_by: 'judge', pick_reasons: ['B holds the question open longer.', ''], weak_points_of_pick: ['Chapter 3 repeats a claim.'], alt_rev: 'r1' };

test('the option is 1 unless the document says 2; the body carries the revision', () => {
  assert.deepEqual(VALUES, [1, 2]);
  assert.equal(versionsOf(null), 1);
  assert.equal(versionsOf({}), 1);
  assert.equal(versionsOf({ narration_versions: 1 }), 1);
  assert.equal(versionsOf({ narration_versions: 2 }), 2);
  assert.equal(versionsOf({ narration_versions: 3 }), 1);
  assert.equal(versionsOf({ narration_versions: '2' }), 1);
  assert.deepEqual(versionsBody(2, 'rev-9'), { narration_versions: 2, base_rev: 'rev-9' });
  assert.deepEqual(versionsBody(1, 'rev-9'), { narration_versions: 1, base_rev: 'rev-9' });
  assert.deepEqual(versionsBody(7, 'rev-9'), { narration_versions: 1, base_rev: 'rev-9' });
});

test('the strip: disabled while loading or busy, the judge and the time hint only with two versions', () => {
  const loading = stripView(null);
  assert.equal(loading.disabled, true);
  assert.equal(loading.value, '1');
  const one = stripView({ narration_versions: 1 });
  assert.equal(one.disabled, false);
  assert.equal(one.judge, false);
  assert.equal(one.hint, '');
  assert.deepEqual(one.options.map((o) => o.value), ['1', '2']);
  const two = stripView({ narration_versions: 2 });
  assert.equal(two.value, '2');
  assert.equal(two.judge, true);
  assert.equal(two.hint, L.hintTwo);
  assert.equal(stripView({ narration_versions: 2 }, null, { busy: true }).disabled, true);
});

test('how the narration on the page was chosen: one sentence, only for the narration the job stored', () => {
  assert.equal(pickSentence(null), '');
  assert.equal(pickSentence({ ...JUDGED, judged: false }), '');
  assert.equal(pickSentence({ ...JUDGED, current: false }), '');           // the narration was changed since: the sentence would no longer be true
  assert.equal(pickSentence(JUDGED), L.picked(L.second, L.by.judge));
  assert.equal(pickSentence({ ...JUDGED, picked: 'first', picked_by: 'errors' }), L.picked(L.first, L.by.errors));
  assert.equal(pickSentence({ ...JUDGED, picked_by: 'something_new' }), L.picked(L.second, L.by.judge));
  const v = stripView({ narration_versions: 2 }, JUDGED);
  assert.equal(v.canOpen, true);
  assert.deepEqual(v.reasons, ['B holds the question open longer.']);
  assert.deepEqual(v.weak, ['Chapter 3 repeats a claim.']);
  const failed = stripView({ narration_versions: 2 }, { ...JUDGED, picked: 'first', picked_by: 'judge_failed', pick_reasons: [], weak_points_of_pick: [] });
  assert.equal(failed.sentence, L.picked(L.first, L.by.judge_failed));
  assert.equal(failed.canOpen, false);
  assert.equal(stripView({ narration_versions: 1 }, { ...JUDGED, current: false }).canOpen, false);
});

test('the words are Vietnamese; the step and its labels exist', () => {
  assert.equal(STEP_NARRATION_JUDGE, 'narration_judge');
  for (const t of [L.name, L.hint, L.option[1], L.option[2], L.hintTwo, L.setOne, L.setTwo, L.loadFail, L.changeFail, L.open, L.dialogTitle, L.englishNote, L.reasons, L.weak, L.altNote,
    AGENT_LABELS.judgeStep, SETTINGS_LABELS.role.narration_judge, ...Object.values(L.by)]) assert.match(t, VI);
  for (const by of ['judge', 'errors', 'fewer_errors', 'judge_failed', 'owner_edit']) assert.ok(L.by[by], by);
});

test('the three warnings of a two-version job are said in Vietnamese, the English text stays as the detail', () => {
  for (const code of ['judge_failed', 'second_version_failed', 'judge_pick_not_stored', 'second_writer_unavailable']) {
    const t = issueText({ level: 'warning', code, message: 'Two versions of the narration were written, but ...' });
    assert.match(t.text, VI, code);
    assert.ok(!t.generic, code);
    assert.equal(t.detail, 'Two versions of the narration were written, but ...');
  }
});

test('the second writer switch needs two versions and exposes its agent when enabled', async () => {
  assert.deepEqual(stripView({ narration_versions: 1, narration_second_writer: true }).secondWriter,
    { checked: true, disabled: true, showAgent: false });
  assert.deepEqual(stripView({ narration_versions: 2 }).secondWriter,
    { checked: false, disabled: false, showAgent: false });
  const path = '/api/projects/mock/agent';
  const initial = await mockApi.get(path);
  assert.equal(initial.effective[STEP_SCRIPT_SECOND].id, 'solmed');
  const two = await mockApi.put(path, { ...secondWriterBody(true, initial.rev), narration_versions: 2 });
  assert.deepEqual(stripView(two).secondWriter, { checked: true, disabled: false, showAgent: true });
  assert.equal(stripView(two).hint, L.hintTwoWriters);
  const off = await mockApi.put(path, secondWriterBody(false, two.rev));
  assert.equal(stripView(off).secondWriter.showAgent, false);
});

test('the mock agent route exposes the judge default and saves the step choice', async () => {
  const path = '/api/projects/mock/agent';
  const initial = await mockApi.get(path);
  assert.equal(initial.effective.narration_judge.id, 'opuslow');
  const updated = await mockApi.put(path, {
    base_rev: initial.rev, narration_versions: 2, steps: { narration_judge: 'opus' },
  });
  assert.equal(updated.narration_versions, 2);
  assert.equal(updated.effective.narration_judge.id, 'opus');
});
