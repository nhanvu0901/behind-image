// brief 7: two narrations per run, on the script page ("Kịch bản"): one line under the toolbar with the option (1 or 2 versions), the agent of
// the step `narration_judge` while the option is on, and, when the narration on the page was chosen between two, how it was chosen and a
// read-only dialog with the judge's reasons. Mounted by views/script.js into #versions-host:
//   const box = mountVersionsPanel(host, { pid, scope, versions: () => ST.narr.versions });   box.repaint() after the narration was read again
// The option is a field of the project's agent document (PUT /api/projects/{pid}/agent, `narration_versions`), so it uses agentpick.js's
// putProjectAgent (same revision, one retry when stale). The decisions are in versionslogic.js (pure, tested); the words are in labels.js
// (VERSIONS_LABELS). The judge's reasons are English, as the model wrote them, and are shown as they are. There is no swap: the version that
// was not picked can be read at GET /api/projects/{pid}/narration/alt.
import { MOCK } from './config.js';
import { h, kids, toast, errorToast, modal } from './util.js';
import { VERSIONS_LABELS as L, AGENT_LABELS as AL } from './labels.js';
import { mountAgentPick, loadProjectAgent, putProjectAgent, onAgentChange } from './agentpick.js';
import { STEP_NARRATION_JUDGE } from './agentlogic.js';
import { stripView, versionsBody } from './versionslogic.js';

const STYLE_ID = 'versions-panel-style';
const CSS = `
.v-scr .versions-host { flex: 1 0 100%; }
.versions-strip { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 1px 0; min-width: 0; }
.versions-strip .name { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .07em; }
.versions-strip .meta { color: var(--muted); font-size: 12px; }
.versions-strip .agent-pick { display: inline-flex; gap: 6px; align-items: center; }
.versions-strip .agent-pick .agent-line { display: none; }
.versions-dlg .body { max-width: 680px; }
.versions-dlg h4 { margin: 14px 0 6px; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }
`;

function ensureStyle() {
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const st = document.createElement('style');
  st.id = STYLE_ID;
  st.textContent = CSS;
  document.head.append(st);
}

let seq = 0;
export function mountVersionsPanel(host, { pid, scope, versions = () => null }) {
  ensureStyle();
  let dead = false, doc = null, busy = false, pick = null;
  const uid = ++seq;
  const root = h('div', { class: 'versions-strip', 'data-versions': '' });
  const sel = h('select', { id: `versions-select-${uid}`, class: 'versions-select', 'aria-label': L.name, title: L.hint, onchange: () => choose(Number(sel.value)) });
  const pickHost = h('span', { class: 'versions-agent' });
  host.replaceChildren(root);

  function paint() {
    if (dead) return;
    const v = stripView(doc, versions(), { busy });
    sel.replaceChildren(...v.options.map((o) => h('option', { value: o.value, text: o.text })));
    sel.value = v.value;
    sel.disabled = v.disabled;
    root.dataset.value = v.value;
    if (v.judge && !pick) pick = mountAgentPick(pickHost, { pid, step: STEP_NARRATION_JUDGE, scope, label: AL.judgeStep });
    pickHost.hidden = !v.judge;
    root.replaceChildren(...kids(
      h('label', { class: 'name', for: sel.id, text: L.name, title: L.hint }),
      sel,
      pickHost,
      v.hint ? h('span', { class: 'meta', id: 'versions-hint', text: v.hint }) : null,
      v.sentence ? h('span', { class: 'meta', id: 'versions-picked', text: v.sentence }) : null,
      v.canOpen ? h('button', { class: 'small', id: 'versions-open', text: L.open, onclick: () => openDialog(v) }) : null));
  }

  async function load() {
    try { doc = await loadProjectAgent(pid); }
    catch (e) { if (!MOCK && !dead) errorToast(e, L.loadFail); }
    paint();
  }

  async function choose(n) {
    if (busy || !doc) { paint(); return; }
    busy = true; paint();
    try {
      doc = await putProjectAgent(pid, (rev) => versionsBody(n, rev), doc);
      toast(n === 2 ? L.setTwo : L.setOne, 'ok', 5000);
    } catch (e) { errorToast(e, L.changeFail, 8000); await load(); }
    busy = false; paint();
  }

  function openDialog(v) {
    const list = (items) => h('ul', {}, ...items.map((s) => h('li', { text: s })));
    const body = h('div', { class: 'body', 'data-versions-dialog': '' }, ...kids(
      h('div', { text: v.sentence }),
      h('div', { class: 'hint', text: L.englishNote }),
      v.reasons.length ? h('h4', { text: L.reasons }) : null,
      v.reasons.length ? list(v.reasons) : null,
      v.weak.length ? h('h4', { text: L.weak }) : null,
      v.weak.length ? list(v.weak) : null,
      h('div', { class: 'hint', text: L.altNote })));
    modal({ title: L.dialogTitle, cls: 'v-scr versions-dlg', body, backdrop: false });
  }

  // another select of the page stored a choice: the document's revision moved, read it again
  const off = onAgentChange((d) => { if (d.pid === pid && !busy) load(); });
  scope?.add?.(() => { dead = true; off(); root.remove(); });
  const ready = load();
  return { ready, root, repaint: paint, refresh: load, value: () => stripView(doc).value };
}
