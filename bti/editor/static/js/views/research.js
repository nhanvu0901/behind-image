// Web research of a painting (brief 2): the list of runs with the start form, and one run (its passes, its text with the pages it
// cites, accept / reject / run again). Mounted by views/library.js at #/library/research[/<run id>]. Pure parts: research_logic.js.
import { api } from '../api.js';
import { h, kids, toast, errorToast, errorInto, modal as uiModal, confirmDialog } from '../util.js';
import { go } from '../nav.js';
import { STATUS_LABEL, STATUS_TONE, PASS_LABEL, PASSES, stopText, startBody, costLine, dollars, passRows, buttons, citeParts, sections, sortRuns, stillWorking } from '../research_logic.js';

const BASE = '/api/library/research';
const modal = (o) => uiModal({ ...o, cls: (o.cls || '') + ' v-lib' });   // dialogs carry the scope class of the library view
const esc = encodeURIComponent;
const statusTag = (s) => h('span', { class: 'tag research-' + (STATUS_TONE[s] || 'muted'), text: STATUS_LABEL[s] || s });

// ------------------------------------------------------------------ the list and the start form
export async function researchList(setMain, scope) {
  const data = await api.get(BASE);
  const form = { title: '', painter: '', year: '', museum: '', picture: '', note: '', confirm_paid: false };
  const err = h('div', { class: 'err-box' });
  const field = (k, label, attrs = {}) => h('label', { class: 'research-field' }, h('span', { text: label }),
    h(attrs.textarea ? 'textarea' : 'input', { ...attrs, textarea: undefined, value: form[k], oninput: (e) => { form[k] = e.target.value; } }));
  const paid = h('input', { type: 'checkbox', onchange: (e) => { form.confirm_paid = e.target.checked; } });
  const btn = h('button', { class: 'primary', text: 'Bắt đầu nghiên cứu', onclick: async () => {
    const { body, problems } = startBody(form);
    if (problems.length) { err.replaceChildren(...problems.map((p) => h('div', { text: p }))); return; }
    err.replaceChildren();
    btn.disabled = true;
    try {
      const out = await api.post(BASE, body);
      toast('Đã bắt đầu nghiên cứu', 'ok');
      go('#/library/research/' + esc(out.run.id));
    } catch (e) { errorInto(err, e); } finally { btn.disabled = false; }
  } });
  const rows = sortRuns(data.runs);
  const renderRows = (items) => items.length ? runsTable(items) : h('div', { class: 'empty', text: 'Chưa có lần nghiên cứu nào.' });
  const list = h('div', null, renderRows(rows));
  // Refresh the runs without resetting the form for the next painting.
  const poll = (items) => {
    if (!items.some(stillWorking)) return;
    scope.timeout(async () => {
      if (!list.isConnected) return;
      try {
        const latest = sortRuns((await api.get(BASE)).runs);
        if (!list.isConnected) return;
        list.replaceChildren(renderRows(latest));
        poll(latest);
      } catch (e) { errorToast(e); poll(items); }
    }, 4000);
  };
  setMain(h('h1', { class: 'lib-h', text: 'Nghiên cứu tranh trên web' }),
    h('div', { class: 'muted', text: 'Cho một bức tranh không có trong sách: tìm trên web (You.com), mô hình xem tranh và viết, một mô hình khác kiểm tra lại. '
      + 'Anh duyệt bài trước khi nó vào thư viện.' }),
    h('div', { class: 'research-form' },
      field('title', 'Tên tranh'), field('painter', 'Họa sĩ'), field('year', 'Năm'), field('museum', 'Bảo tàng'),
      field('picture', 'Ảnh cả bức (địa chỉ, không bắt buộc)', { placeholder: 'https://... hoặc File:... trên Commons' }),
      field('note', 'Ghi chú cho người viết (không bắt buộc)', { textarea: true, rows: 2 }),
      h('label', { class: 'chk' }, paid, 'Tôi đồng ý chi phí: ' + costLine(data.estimate)),
      h('div', { class: 'row' }, btn), err),
    h('h2', { text: 'Các lần nghiên cứu' }),
    list);
  poll(rows);
}

function runsTable(rows) {
  return h('table', { class: 'lib-table research-runs' },
    h('thead', null, h('tr', null, ...['', 'Tranh', 'Trạng thái', 'Chữ', 'Trang', 'Chi', 'Người chạy', 'Bắt đầu'].map((t) => h('th', { text: t })))),
    h('tbody', null, rows.map((r) => h('tr', { class: 'clickable', onclick: () => go('#/library/research/' + esc(r.id)) },
      h('td', null, r.picture_url ? h('img', { class: 'thumb', src: r.picture_url, alt: '', loading: 'lazy' }) : ''),
      h('td', null, h('div', { class: 'ttl', text: r.title }), h('div', { class: 'sub', text: [r.painter, r.year].filter(Boolean).join(', ') })),
      h('td', null, statusTag(r.status)),
      h('td', { text: r.words ? String(r.words) : '' }), h('td', { text: r.pages ? String(r.pages) : '' }),
      h('td', { text: r.dollars ? dollars(r.dollars) : '' }), h('td', { text: actorText(r.actor) }),
      h('td', { text: (r.started_at || '').replace('T', ' ').slice(0, 16) })))));
}

const actorText = (a) => (!a || a === 'human' ? 'Anh (trên trang)' : a.startsWith('agent:') ? 'Agent ' + a.slice(6) : 'Dòng lệnh ' + a.slice(4));

// ------------------------------------------------------------------ one run
export async function researchDetail(setMain, rid, scope) {
  const data = await api.get(`${BASE}/${esc(rid)}`);
  const run = data.run;
  const id = run.identity || {};
  const head = h('div', { class: 'research-head' },
    run.picture?.file ? h('img', { class: 'research-pic', src: `${BASE}/${esc(rid)}/picture?w=480`, alt: id.title || '' }) : '',
    h('div', null,
      h('h1', { class: 'lib-h', text: id.title || rid }),
      h('div', { class: 'sub', text: [id.painter, id.year, id.museum].filter(Boolean).join(' · ') }),
      h('div', { class: 'tags' }, statusTag(run.status), run.kind ? h('span', { class: 'tag', text: 'Loại: ' + run.kind }) : '',
        h('span', { class: 'tag', text: 'Đã chi ' + dollars(run.ledger?.dollars) }), h('span', { class: 'tag', text: actorText(run.actor) })),
      run.error?.code ? h('div', { class: 'warn-box', text: stopText(run.error.code) }) : '',
      ...(run.warnings || []).map((w) => h('div', { class: 'muted', text: 'Lưu ý: ' + w }))));
  const passes = h('ol', { class: 'research-passes' }, passRows(run).map((p) => h('li', { class: 'pass-' + p.state },
    h('span', { text: p.label }), p.state === 'running' && run.job?.note ? h('span', { class: 'muted', text: ' · ' + run.job.note }) : '')));
  const err = h('div', { class: 'err-box' });
  const acts = h('div', { class: 'row research-actions' }, ...buttons(data.next_actions).map((b) => actionButton(b, run, err, () => researchDetail(setMain, rid, scope))));
  const question = run.question ? h('div', { class: 'warn-box' }, h('b', { text: 'Câu hỏi cho anh: ' }), questionText(run.question)) : '';
  const textBox = h('div', { class: 'research-text' });
  setMain(h('div', { class: 'crumb' }, h('a', { href: '#/library/research', text: 'Nghiên cứu web' }), ' / ', id.title || rid),
    head, question, acts, err, h('h2', { text: 'Các bước' }), passes, h('h2', { text: 'Bài nghiên cứu' }), textBox,
    (run.cut || []).length ? cutList(run.cut) : '');
  if (['ready', 'accepted', 'replaced', 'rejected'].includes(run.status) || run.passes?.write?.state === 'done') {
    try {
      const text = await api.get(`${BASE}/${esc(rid)}/text${run.passes?.check?.state === 'done' ? '' : '?which=draft'}`);
      textBox.replaceChildren(...renderText(String(text || ''), rid));
    } catch (e) { errorInto(textBox, e); }
  } else textBox.replaceChildren(h('div', { class: 'muted', text: 'Chưa có bài: bài có sau bước "' + PASS_LABEL.write + '".' }));
  if (stillWorking(run)) scope.timeout(() => { if (location.hash.includes(rid)) researchDetail(setMain, rid, scope).catch(errorToast); }, 3000);
}

const questionText = (q) => (q.kind === 'nudity' ? 'Mô hình thấy tranh có cảnh khỏa thân hoặc máu me. Anh có muốn tiếp tục nghiên cứu không?' : 'Lần chạy cần anh trả lời.');

function actionButton(b, run, err, reload) {
  const label = b.id === 'research.answer.continue' ? 'Tiếp tục' : b.id === 'research.answer.stop' ? 'Dừng' : b.label;
  return h('button', { class: b.kind === 'normal' ? '' : b.kind, text: label, onclick: async () => {
    err.replaceChildren();
    let body = { ...b.body };
    if (b.id === 'research.rerun') {
      const pick = await rerunDialog(run, b.rerunFrom);
      if (!pick) return;
      body = { ...body, ...pick, confirm_paid: true };
    } else if (b.id === 'research.reject') {
      if (!(await confirmDialog('Bỏ lần nghiên cứu này? Bài sẽ không vào thư viện.', { title: 'Bỏ nghiên cứu', ok: 'Bỏ', danger: true }))) return;
    } else if (b.id === 'research.cancel') {
      if (!(await confirmDialog('Dừng lần nghiên cứu này? Tiền đã chi không lấy lại được.', { title: 'Dừng', ok: 'Dừng', danger: true }))) return;
    } else if (b.id === 'research.accept') {
      if (!(await confirmDialog('Nhận bài này vào thư viện? Hồ sơ của bức tranh sẽ được dựng lại.', { title: 'Nhận vào thư viện', ok: 'Nhận' }))) return;
    }
    try {
      const out = await api.post(b.path, body);
      toast(b.id === 'research.accept' ? 'Đã nhận vào thư viện' : 'Đã gửi', 'ok');
      if (b.id === 'research.accept' && out.artwork_key) { go('#/library/artwork/' + esc(out.artwork_key)); return; }
      await reload();
    } catch (e) { errorInto(err, e); }
  } });
}

function rerunDialog(run, from) {
  return new Promise((resolve) => {
    let pick = from || 'write', note = run.note || '';
    const sel = h('select', { onchange: (e) => { pick = e.target.value; } }, ...PASSES.map((p) => h('option', { value: p, text: PASS_LABEL[p], selected: p === pick })));
    const ta = h('textarea', { rows: 3, value: note, oninput: (e) => { note = e.target.value; } });
    const m = modal({ title: 'Chạy lại từ một bước', onClose: () => resolve(null),
      body: h('div', { class: 'body' }, h('label', { class: 'research-field' }, h('span', { text: 'Chạy lại từ' }), sel),
        h('label', { class: 'research-field' }, h('span', { text: 'Ghi chú cho người viết' }), ta),
        h('div', { class: 'muted', text: 'Chạy lại tốn thêm tiền; tổng chi vẫn không vượt mức tối đa của lần chạy.' })),
      footer: h('footer', null, h('button', { text: 'Hủy', onclick: () => m.close() }),
        h('button', { class: 'primary', text: 'Chạy lại', onclick: () => { resolve({ from: pick, note: note.trim() || null }); m.close(); } })) });
  });
}

function renderText(text, rid) {
  return sections(text).map((s) => h('section', null, s.heading ? h('h3', { text: s.heading }) : '',
    ...s.paragraphs.map((p) => h('p', null, ...citeParts(p).map((x) => (x.text !== undefined ? x.text
      : x.cite === 'EYE' ? h('span', { class: 'cite eye', title: 'Nhìn thấy trên tranh', text: 'tranh' })
        : h('a', { class: 'cite', href: '#', text: x.cite, onclick: (e) => { e.preventDefault(); showPage(rid, x.page, x.para); } })))))));
}

async function showPage(rid, page, para) {
  let p;
  try { p = await api.get(`${BASE}/${esc(rid)}/pages/${esc(page)}`); } catch (e) { errorToast(e); return; }
  const paras = p.paragraphs || [];
  const m = modal({ title: `${page}: ${p.title || p.publisher || ''}`,
    body: h('div', { class: 'body research-page' },
      h('div', { class: 'muted' }, h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer', text: p.url })),
      ...paras.map((t, i) => h('p', { class: i + 1 === para ? 'hit' : '', text: `§${i + 1} ${t}` }))),
    footer: h('footer', null, h('button', { text: 'Đóng', onclick: () => m.close() })) });
  m.el?.querySelector?.('.hit')?.scrollIntoView?.({ block: 'center' });
}

const cutList = (cut) => h('details', { class: 'research-cut' }, h('summary', { text: `Đã cắt ${cut.length} câu khi kiểm tra` }),
  h('ul', null, cut.map((c) => h('li', null, h('span', { text: c.sentence || '' }), h('span', { class: 'muted', text: c.why ? ': ' + c.why : '' })))));

export const _test = { actorText, kids };
