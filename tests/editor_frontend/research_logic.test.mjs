import test from 'node:test';
import assert from 'node:assert/strict';
import { startBody, costLine, passRows, buttons, citeParts, sections, sortRuns, stillWorking, stopText, STATUS_LABEL } from '../../bti/editor/static/js/research_logic.js';
import { parseHash, formatHash } from '../../bti/editor/static/js/router.js';

test('the start form needs title, painter and the cost agreed; only filled fields are sent', () => {
  let r = startBody({ title: ' ', painter: '', confirm_paid: false });
  assert.equal(r.problems.length, 3);
  r = startBody({ title: ' The Painting ', painter: 'Jan Painter', year: '', museum: 'Museum', picture: 'File:The Painting.jpg', confirm_paid: true });
  assert.deepEqual(r.problems, []);
  assert.deepEqual(r.body, { title: 'The Painting', painter: 'Jan Painter', museum: 'Museum', picture: 'File:The Painting.jpg', confirm_paid: true });
  assert.equal(startBody({ title: 'a', painter: 'b', picture: 'not an address', confirm_paid: true }).problems.length, 1);
});

test('cost line and stop sentences', () => {
  assert.match(costLine({ planned_usd: 0.25, cap_usd: 1.5 }), /\$0\.25.*\$1\.50/);
  assert.equal(costLine(null), '');
  assert.match(stopText('spend_cap'), /You\.com/);
  assert.match(stopText('something_new'), /something_new/);
  for (const s of ['running', 'needs_owner', 'ready', 'accepted', 'rejected', 'replaced', 'not_enough_material', 'failed', 'cancelled']) assert.ok(STATUS_LABEL[s]);
});

test('pass rows: done, running, stopped and still to do', () => {
  const rows = passRows({ status: 'running', pass: 'pages', passes: { look: { state: 'done' }, gate: { state: 'done' }, pages: { state: 'running' } } });
  assert.deepEqual(rows.map((r) => r.state), ['done', 'done', 'running', 'todo', 'todo', 'todo']);
  const stopped = passRows({ status: 'not_enough_material', pass: 'gate', passes: { look: { state: 'done' }, gate: { state: 'stopped' } } });
  assert.deepEqual(stopped.map((r) => r.state), ['done', 'stopped', 'todo', 'todo', 'todo', 'todo']);
});

test('buttons come from next_actions; one that needs the owner says so', () => {
  const b = buttons([{ id: 'research.accept', path: '/x/accept', ready: false, label: 'Nhận' }, { id: 'research.rerun', path: '/x/rerun', ready: true, body: { from: 'write' }, cost: { kind: 'paid' } }]);
  assert.equal(b[0].kind, 'primary');
  assert.equal(b[0].needsOwner, true);
  assert.equal(b[1].rerunFrom, 'write');
  assert.equal(b[1].paid, true);
});

test('citations split from the text', () => {
  const parts = citeParts('The hat is red. [P01§2, EYE] Then sold. [P03§1]');
  assert.deepEqual(parts, [{ text: 'The hat is red. ' }, { cite: 'P01§2', page: 'P01', para: 2 }, { cite: 'EYE' }, { text: ' Then sold. ' }, { cite: 'P03§1', page: 'P03', para: 1 }]);
  assert.deepEqual(citeParts('No source.'), [{ text: 'No source.' }]);
});

test('sections of the text', () => {
  const s = sections('Intro line.\n\n## 1. THE WORK\nFirst. [P01§1]\n\nSecond.\n\n## 2. WHAT IS ON THE PICTURE\n\nA hat. [EYE]\n');
  assert.deepEqual(s.map((x) => x.heading), [null, '1. THE WORK', '2. WHAT IS ON THE PICTURE']);
  assert.deepEqual(s[1].paragraphs, ['First. [P01§1]', 'Second.']);
});

test('runs that wait on the owner come first; working runs are polled', () => {
  const rows = sortRuns([{ id: 'a', status: 'failed', started_at: '2026-12-15T10:00:00Z' }, { id: 'b', status: 'ready', started_at: '2026-12-14T10:00:00Z' },
    { id: 'c', status: 'needs_owner', started_at: '2026-12-13T10:00:00Z' }]);
  assert.deepEqual(rows.map((r) => r.id), ['c', 'b', 'a']);
  assert.equal(stillWorking({ status: 'running' }), true);
  assert.equal(stillWorking({ status: 'ready' }), false);
});

test('research routes', () => {
  assert.deepEqual(parseHash('#/library/research'), { name: 'library', sub: 'research' });
  const rid = 'painter-the-painting--run-20261215-1';
  assert.deepEqual(parseHash('#/library/research/' + rid), { name: 'library', sub: 'research', rid });
  assert.equal(parseHash('#/library/research/../etc').name, 'notfound');
  assert.equal(formatHash({ name: 'library', sub: 'research', rid }), '#/library/research/' + rid);
  assert.equal(formatHash({ name: 'library', sub: 'research' }), '#/library/research');
});
