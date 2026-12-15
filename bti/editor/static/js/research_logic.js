// Web research of a painting (brief 2): pure functions of the page #/library/research (no DOM), tested in
// tests/editor_frontend/research_logic.test.mjs. The page itself is views/research.js.

export const PASSES = ['look', 'gate', 'pages', 'overview', 'write', 'check'];
export const PASS_LABEL = {
  look: 'Xem tranh', gate: 'Cổng: có đủ tư liệu không', pages: 'Đọc thêm trang', overview: 'Tổng quan (một lần Research)',
  write: 'Viết bài nghiên cứu', check: 'Kiểm tra trong phiên mới',
};
export const STATUS_LABEL = {
  running: 'Đang chạy', rerun: 'Sắp chạy lại', needs_owner: 'Chờ anh trả lời', ready: 'Xong, chờ duyệt', accepted: 'Đã nhận vào thư viện',
  rejected: 'Đã bỏ', replaced: 'Đã thay bằng lần mới', not_enough_material: 'Không đủ tư liệu', failed: 'Lỗi', cancelled: 'Đã dừng',
};
export const STATUS_TONE = {
  running: 'busy', rerun: 'busy', needs_owner: 'warn', ready: 'ok', accepted: 'ok', rejected: 'muted', replaced: 'muted',
  not_enough_material: 'warn', failed: 'bad', cancelled: 'muted',
};
// Why a run stopped, by its code: the sentence the owner reads (never the server's own text).
export const STOP_LABEL = {
  research_budget: 'Lần chạy đã dùng hết số lần gọi hoặc số tiền cho phép.',
  spend_cap: 'You.com báo tài khoản đã hết tiền hoặc chạm hạn mức chi; lần chạy dừng và không thử lại.',
  web_off: 'Tìm kiếm web đang tắt (công tắc trên trang cài đặt).',
  web_no_key: 'Máy chưa có YDC_API_KEY nên không đọc được web.',
  real_models_off: 'Công tắc an toàn đang chặn mọi lần gọi trả tiền.',
  not_enough_material: 'Trên web không đủ tư liệu đáng tin về bức tranh này.',
  research_no_picture: 'Không tìm được ảnh của cả bức tranh. Hãy dán địa chỉ một ảnh rồi chạy lại.',
  research_picture_not_whole: 'Ảnh chỉ là một phần của bức tranh. Hãy dán địa chỉ ảnh cả bức rồi chạy lại.',
  research_picture_download: 'Không tải được ảnh. Hãy chạy lại hoặc dán địa chỉ ảnh khác.',
  research_prompt_missing: 'Chưa có bản hướng dẫn cho phiên nghiên cứu (skills/research/).',
  research_no_output: 'Phiên mô hình không trả lời hợp lệ. Hãy chạy lại bước này.',
  research_tampered: 'Phiên mô hình ghi ra ngoài thư mục của nó nên không giữ gì.',
  interrupted: 'Máy chủ khởi động lại giữa chừng. Hãy chạy lại từ bước đang dở.',
  busy: 'Đang có một lần nghiên cứu khác chạy.',
};
export const stopText = (code) => STOP_LABEL[code] || (code ? `Lần chạy dừng (mã ${code}).` : 'Lần chạy dừng.');

/** The fields of the start form -> { body, problems }. Title and painter are needed; the rest is sent only when filled. */
export function startBody(form) {
  const t = (v) => String(v ?? '').trim();
  const body = { title: t(form.title), painter: t(form.painter) };
  const problems = [];
  if (!body.title) problems.push('Cần tên bức tranh.');
  if (!body.painter) problems.push('Cần tên họa sĩ.');
  for (const k of ['year', 'museum', 'picture', 'note']) if (t(form[k])) body[k] = t(form[k]);
  if (body.picture && !/^https?:\/\/\S+$/i.test(body.picture) && !/^File:/i.test(body.picture)) problems.push('Ảnh phải là một địa chỉ http(s) hoặc tên tệp Commons (File:...).');
  if (body.title.length > 200) problems.push('Tên tranh dài quá 200 ký tự.');
  if ((body.note || '').length > 1000) problems.push('Ghi chú dài quá 1000 ký tự.');
  body.confirm_paid = !!form.confirm_paid;
  if (!body.confirm_paid) problems.push('Hãy đánh dấu đồng ý chi phí trước khi chạy.');
  return { body, problems };
}

export const dollars = (v) => `$${(Number(v) || 0).toFixed(2)}`;
/** The line under the start button: what a run costs. */
export const costLine = (est) => est ? `Khoảng ${dollars(est.planned_usd)} một lần chạy, tối đa ${dollars(est.cap_usd)} (cộng hai phiên mô hình).` : '';

/** One row per pass: its label and state (done | running | todo | stopped), from the run's `passes` and `pass`. */
export function passRows(run) {
  const done = run?.passes || {};
  const stoppedAt = ['failed', 'not_enough_material', 'needs_owner', 'cancelled'].includes(run?.status) ? run.pass : null;
  return PASSES.map((p) => {
    const st = done[p]?.state;
    let state = 'todo';
    if (st === 'done') state = 'done';
    else if (st === 'stopped' || p === stoppedAt) state = 'stopped';
    else if (run?.status === 'running' && run.pass === p) state = 'running';
    return { pass: p, label: PASS_LABEL[p], state };
  });
}

/** The buttons the page shows, from the server's next_actions: { id, label, kind, needsOwner, body, path }. */
export function buttons(nextActions) {
  return (nextActions || []).map((a) => ({
    id: a.id, path: a.path, body: a.body || {}, label: a.label, needsOwner: !a.ready,
    kind: a.id === 'research.accept' ? 'primary' : a.id === 'research.reject' || a.id === 'research.cancel' ? 'danger' : 'normal',
    paid: !!a.cost, rerunFrom: a.id === 'research.rerun' ? (a.body || {}).from : null,
  }));
}

const CITE = /\[((?:\s*(?:P\d{2}§\d+|EYE)\s*,?)+)\]/g;
/** A paragraph of the text -> parts: { text } and { cite: 'P01§2' | 'EYE', page, para }. */
export function citeParts(par) {
  const out = [];
  let last = 0;
  for (const m of String(par).matchAll(CITE)) {
    if (m.index > last) out.push({ text: par.slice(last, m.index) });
    for (const c of m[1].split(',').map((x) => x.trim()).filter(Boolean)) {
      const mm = /^(P\d{2})§(\d+)$/.exec(c);
      out.push(mm ? { cite: c, page: mm[1], para: Number(mm[2]) } : { cite: 'EYE' });
    }
    last = m.index + m[0].length;
  }
  if (last < String(par).length) out.push({ text: String(par).slice(last) });
  return out;
}

/** The text (markdown with `## n. TITLE` headings) -> [{ heading, paragraphs[] }]; text before the first heading goes in a section without heading. */
export function sections(text) {
  const out = [];
  let cur = null;
  for (const block of String(text || '').split(/\n\s*\n/)) {
    const b = block.trim();
    if (!b) continue;
    const m = /^##\s+(.+)$/.exec(b.split('\n')[0]);
    if (m) {
      cur = { heading: m[1].trim(), paragraphs: [] };
      out.push(cur);
      const rest = b.split('\n').slice(1).join('\n').trim();
      if (rest) cur.paragraphs.push(rest);
    } else {
      if (!cur) { cur = { heading: null, paragraphs: [] }; out.push(cur); }
      cur.paragraphs.push(b);
    }
  }
  return out;
}

/** The rows of the list, newest first, with the ones that wait on the owner on top. */
export function sortRuns(rows) {
  const rank = (r) => (r.status === 'needs_owner' ? 0 : r.status === 'ready' ? 1 : r.status === 'running' ? 2 : 3);
  return [...(rows || [])].sort((a, b) => rank(a) - rank(b) || String(b.started_at || '').localeCompare(String(a.started_at || '')));
}

/** Whether the page should look again in a moment (a run that is working). */
export const stillWorking = (run) => ['running', 'rerun'].includes(run?.status);
