// worker endcard: the pure parts of the ending card on the script page (endcardpanel.js draws them): what the strip says, the rows of the read-only dialog,
// the words of a finished job. No DOM, no network. Tested in tests/editor_frontend/endcard.test.mjs. The words are in labels.js (ENDCARD_LABELS).
// The answer read here is GET /api/projects/{pid}/ending-card: {state: current | stale | failed | none | no_painting, made_at, model, agent, questions, card, ...}.
import { CODE, ENDCARD_LABELS as L, ENDCARD_SCOPE_LABELS as SCOPES } from './labels.js';
import { issueText } from './errmsg.js';

export const jobRunning = (j) => !!j && ['queued', 'running'].includes(j.state);

/** "03/12 14:20" from an ISO time ('' when there is none or it cannot be read). */
export function shortTime(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(iso || ''));
  return m ? `${m[3]}/${m[2]} ${m[4]}:${m[5]}` : '';
}

/** What the strip shows. `visible` false for a project that is not made from a painting of the library (it has no card). */
export function stripView(data, { job = null, busy = false } = {}) {
  if (!data || data.state === 'no_painting') return { visible: false };
  const running = jobRunning(job);
  const state = data.state || 'none';
  const n = Array.isArray(data.questions) ? data.questions.length : 0;
  const text = running ? L.making : state === 'current' ? L.current(n) : state === 'stale' ? SCOPES.stale : state === 'failed' ? L.failed : L.none;
  const who = (data.agent && data.agent.label) || '';
  return {
    visible: true, running, state, text,
    meta: state === 'current' || state === 'stale' ? L.madeBy(who, shortTime(data.made_at)) : '',
    warn: !running && (state === 'stale' || state === 'failed'),
    canOpen: !!data.card,
    write: { label: state === 'none' ? L.make : L.makeAgain, disabled: running || busy, primary: !running && state !== 'current' },
  };
}

const kindWord = (k) => L.kind[k] || '';
const ids = (list) => (Array.isArray(list) ? list.filter((x) => typeof x === 'string') : []);

/** The rows of the dialog: the questions (the English text as it is, the labels Vietnamese) and the paragraphs an ending must not rest on. */
export function cardRows(card) {
  const qs = Array.isArray(card?.questions) ? card.questions.filter((q) => q && typeof q === 'object') : [];
  const questions = qs.map((q, i) => ({
    n: i + 1,
    head: L.question(i + 1) + (kindWord(q.kind) ? ` (${kindWord(q.kind)})` : ''),
    question: String(q.question || ''),
    firstSight: String(q.first_sight || ''),
    openingKind: Object.hasOwn(L.openingKind, q.opening?.kind) ? L.openingKind[q.opening.kind] : '',
    openingFact: String(q.opening?.fact || ''), openingIds: ids(q.opening?.paragraphs).join(', '),
    answerThing: String(q.answer_thing || ''), answerIds: ids(q.answer_paragraphs).join(', '),
    view: q.view && typeof q.view === 'object' && q.view.text ? String(q.view.text) : '', viewIds: ids(q.view?.paragraphs).join(', '),
    closeSubject: String(q.close_subject || ''),
    closeView: q.close_view && typeof q.close_view === 'object' && q.close_view.text ? String(q.close_view.text) : '', closeViewIds: ids(q.close_view?.paragraphs).join(', '),
    closeLook: String(q.close_look || ''),
    needs: (Array.isArray(q.needs) ? q.needs : []).filter((x) => x && x.fact).map((x) => ({ fact: String(x.fact), ids: ids(x.paragraphs).join(', ') })),
    ending: String(q.ending || ''),
    sameSubject: String(q.same_subject || ''),
  }));
  const dnu = (Array.isArray(card?.do_not_use) ? card.do_not_use : []).filter((x) => x && ids(x.paragraphs).length)
    .map((x) => ({ ids: ids(x.paragraphs).join(', '), why: String(x.why || ''), scope: x.scope === 'all' ? 'all' : 'ending' }));
  return { questions, dnu };
}

/** The Vietnamese sentence of a warning kept with the card (never its English message). */
export const warningText = (w) => L.warning[w?.code] || (Object.hasOwn(CODE, w?.code) ? issueText(w).text : L.warningOther);

/** The toast of a finished card job: [text, kind]. */
export function doneToast(job) {
  const n = Number(job?.result?.questions) || 0;
  return [L.done(n), 'ok'];
}

/** Does the result of an outline job say it was made without a card? */
export const outlineWithoutCard = (job) => Array.isArray(job?.result?.warnings) && job.result.warnings.some((w) => /^ending_card_/.test(String(w?.code || '')));
