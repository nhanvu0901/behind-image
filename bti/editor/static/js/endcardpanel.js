// worker endcard: the ending card of the painting on the script page ("Kịch bản"): one line under the toolbar (its state, who made it and when, "Xem thẻ kết",
// "Làm thẻ kết / Làm lại thẻ kết", the agent of the step `ending_card`) and a read-only dialog with the questions, the model endings and the paragraphs an ending
// must not rest on, with their reasons. Mounted by views/script.js into #endcard-host:
//   const box = mountEndcardPanel(host, { pid, scope });   box.refresh() reads the card again (the page calls it when an outline job ends)
// The routes are GET /api/projects/{pid}/ending-card and POST .../ending-card/generate (a script job of kind `ending_card`, followed at GET /api/jobs/{id});
// the decisions are in endcardlogic.js (pure, tested); the words are in labels.js (ENDCARD_LABELS) and errmsg.js (cardJobErrorText). The card's own text is
// English, as the model wrote it from the books, and is shown as it is.
import { api } from './api.js';
import { MOCK } from './config.js';
import { h, kids, toast, errorToast, modal } from './util.js';
import { ENDCARD_LABELS as L, AGENT_LABELS as AL, ENDCARD_SCOPE_LABELS as SCOPES } from './labels.js';
import { cardJobErrorText } from './errmsg.js';
import { mountAgentPick } from './agentpick.js';
import { STEP_ENDING_CARD } from './agentlogic.js';
import * as EL from './endcardlogic.js';

const STYLE_ID = 'endcard-panel-style';
const CSS = `
.v-scr .endcard-host { flex: 1 0 100%; }
.endcard-strip { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 1px 0; min-width: 0; }
.endcard-strip .name { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .07em; }
.endcard-strip .meta { color: var(--muted); font-size: 12px; }
.endcard-strip .warn { color: var(--warn, #e0a030); }
.endcard-strip .agent-pick { display: inline-flex; gap: 6px; align-items: center; }
.endcard-strip .agent-pick .agent-line { display: none; }
.endcard-dlg .body { max-width: 760px; }
.endcard-dlg h4 { margin: 14px 0 6px; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }
.endcard-dlg .q { border: 1px solid var(--border); border-radius: var(--radius); padding: 8px 10px; margin-bottom: 8px; }
.endcard-dlg .q .qt { font-weight: 600; margin: 2px 0 6px; }
.endcard-dlg dl { margin: 0; display: grid; grid-template-columns: max-content 1fr; gap: 3px 10px; font-size: 13px; }
.endcard-dlg dt { color: var(--muted); }
.endcard-dlg dd { margin: 0; }
.endcard-dlg .ids { color: var(--muted); font-size: 11px; margin-left: 4px; }
.endcard-dlg .ending { font-style: italic; }
`;

function ensureStyle() {
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const st = document.createElement('style');
  st.id = STYLE_ID;
  st.textContent = CSS;
  document.head.append(st);
}

export function mountEndcardPanel(host, { pid, scope }) {
  ensureStyle();
  const P = `/api/projects/${encodeURIComponent(pid)}`;
  let dead = false, data = null, job = null, jobId = null, busy = false, polling = false, dlg = null, pick = null;
  const root = h('div', { class: 'endcard-strip', 'data-endcard': '' });
  const pickHost = h('span', { class: 'endcard-agent' });
  host.replaceChildren(root);

  function paint() {
    if (dead) return;
    const v = EL.stripView(data, { job, busy });
    host.hidden = !v.visible;
    if (!v.visible) { root.replaceChildren(); return; }
    root.dataset.state = v.running ? 'running' : v.state;
    root.replaceChildren(...kids(
      h('span', { class: 'name', text: L.name, title: SCOPES.hint }),
      h('span', { class: 'text' + (v.warn ? ' warn' : ''), id: 'endcard-text', text: v.text }),
      v.meta ? h('span', { class: 'meta', text: v.meta }) : null,
      v.running ? h('progress', { max: 1, value: job?.progress ?? 0 }) : null,
      v.running && jobId ? h('button', { class: 'small', id: 'endcard-cancel', text: L.cancel, onclick: cancel }) : null,
      v.canOpen ? h('button', { class: 'small', id: 'endcard-open', text: L.open, onclick: openDialog }) : null,
      h('button', { class: 'small' + (v.write.primary ? ' primary' : ''), id: 'endcard-make', text: v.write.label, title: L.makeHint, disabled: v.write.disabled, onclick: generate }),
      pickHost));
    if (dlg) paintDialog();
  }

  async function load() {
    try {
      data = await api.get(`${P}/ending-card`);
      if (data?.state !== 'no_painting' && !pick) pick = mountAgentPick(pickHost, { pid, step: STEP_ENDING_CARD, scope, label: AL.endingCardStep });
      if (!jobId) {
        const jobs = await api.get(`${P}/script/jobs`).catch(() => []);
        const run = (Array.isArray(jobs) ? jobs : []).find((j) => j.kind === 'ending_card' && EL.jobRunning(j));
        if (run) { jobId = run.id; job = run; }
      }
    } catch (e) { if (!MOCK) errorToast(e, L.loadFail); data = data || null; }
    paint();
  }

  async function generate() {
    if (busy || EL.jobRunning(job)) return;
    busy = true; paint();
    try {
      const r = await api.post(`${P}/ending-card/generate`, {});
      jobId = r.job_id; job = { state: 'queued', progress: 0 };
      toast(L.started, '', 4000);
      await poll();
    } catch (e) { errorToast(e, L.startFail, 9000); }
    busy = false; paint();
  }
  async function cancel() {
    if (!jobId) return;
    try { await api.post(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {}); await poll(); }
    catch (e) { errorToast(e, L.cancelFail, 9000); }
  }
  async function poll() {
    if (dead || !jobId || polling) return;
    polling = true;
    let j;
    try { j = await api.get(`/api/jobs/${encodeURIComponent(jobId)}`); } catch { polling = false; return; }
    polling = false;
    if (dead) return;
    job = j;
    if (EL.jobRunning(j)) { paint(); return; }
    jobId = null; job = null;
    if (j.state === 'done') { const [text, kind] = EL.doneToast(j); toast(text, kind, 6000); }
    else if (j.state === 'cancelled') toast(L.cancelled, '', 4000);
    else { const t = cardJobErrorText(j); toast(L.jobFail + t.text, 'err', 10000, t.detail); }
    await load();
  }

  // ---------------------------------------------------------------- the dialog (read only)
  function openDialog() {
    if (dlg || !data?.card) return;
    dlg = modal({ title: L.dialogTitle, cls: 'v-scr endcard-dlg', body: h('div', { class: 'body', 'data-endcard-dialog': '' }), backdrop: false, onClose: () => { dlg = null; } });
    paintDialog();
  }
  const withIds = (text, idText) => h('dd', null, text || '-', idText ? h('span', { class: 'ids mono', text: idText }) : null);
  function paintDialog() {
    const body = dlg?.el?.querySelector('[data-endcard-dialog]');
    if (!body || !data) return;
    const rows = EL.cardRows(data.card);
    const warns = Array.isArray(data.warnings) ? data.warnings : [];
    body.replaceChildren(...kids(
      h('p', { class: 'hint', text: SCOPES.hint }),
      h('p', { class: 'hint', text: L.englishNote }),
      data.state === 'stale' ? h('p', { class: 'hint warn', text: SCOPES.stale }) : null,
      h('h4', { text: L.questions }),
      ...rows.questions.map((q) => h('div', { class: 'q', 'data-q': String(q.n) },
        h('div', { class: 'meta hint', text: q.head }),
        h('div', { class: 'qt', text: q.question }),
        h('dl', null,
          q.firstSight ? h('dt', { text: L.firstSight }) : null, q.firstSight ? withIds(q.firstSight, '') : null,
          q.openingKind || q.openingFact ? h('dt', { text: L.opening + (q.openingKind && q.openingFact ? ` (${q.openingKind})` : '') }) : null,
          q.openingKind || q.openingFact ? withIds(q.openingFact || q.openingKind, q.openingIds) : null,
          h('dt', { text: L.answerThing }), withIds(q.answerThing, q.answerIds),
          h('dt', { text: L.view }), q.view ? withIds(q.view, q.viewIds) : h('dd', { class: 'hint', text: L.noView }),
          h('dt', { text: L.close }), withIds(q.closeSubject, ''),
          h('dt', { text: L.closeView }), q.closeView ? withIds(q.closeView, q.closeViewIds) : h('dd', { class: 'hint', text: L.noCloseView }),
          h('dt', { text: L.closeLook }), withIds(q.closeLook, ''),
          ...(q.needs.length ? [h('dt', { text: L.needs }), h('dd', null, h('ul', null, ...q.needs.map((x) => h('li', null, x.fact, x.ids ? h('span', { class: 'ids mono', text: x.ids }) : null))))] : []),
          h('dt', { text: L.ending }), h('dd', { class: 'ending', text: q.ending }),
          q.sameSubject ? h('dt', { text: L.sameSubject }) : null, q.sameSubject ? h('dd', { text: q.sameSubject }) : null))),
      ...['all', 'ending'].flatMap((scope) => {
        const entries = rows.dnu.filter((x) => x.scope === scope);
        return entries.length ? [h('h4', { text: SCOPES[scope] }),
          h('ul', null, ...entries.map((x) => h('li', null, h('span', { class: 'mono', text: x.ids }), ' · ', x.why || '-')))] : [];
      }),
      warns.length ? h('h4', { text: L.warningsTitle }) : null,
      warns.length ? h('ul', null, ...warns.map((w) => h('li', { class: 'hint warn', text: EL.warningText(w) }))) : null));
  }

  scope.interval(() => { if (jobId) poll(); }, 1500);
  scope.interval(() => { if (!jobId && !busy && !dlg && !(typeof document !== 'undefined' && document.hidden)) load(); }, 10000);      // a card made by itself (a new project, the outline job, the automatic run) shows up
  scope.add?.(() => { dead = true; dlg?.close?.(); });
  load();
  paint();
  return { refresh: load, repaint: paint };
}
