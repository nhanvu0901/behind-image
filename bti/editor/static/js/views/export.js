// "Xuất video" step: what will be made, the long job with its parts, and the result (player, report card, description, files).
// Mounted by the shell at #/project/<id>/export. Words on screen are Vietnamese; errors go through errmsg.js (describeError);
// the entries below that errmsg.js and labels.js do not have yet are kept in the local tables EXPORT_ERRORS / EXPORT_LABELS
// until CORE merges them (docs/qa/BUILD_export.md, "Needs another agent").
import { api } from '../api.js';
import { describeError, isVietnamese, stageJobErrorText, STAGE_CODES } from '../errmsg.js';
import { EXPORT_LABELS, MUSIC_LABELS, SCORECARD_LABELS, LEFTOVERS_LABELS } from '../labels.js';
import { musicRows } from '../musiclogic.js';
import { scorecardRows, scorecardSummaryText, formatClock } from '../scorecardlogic.js';
import { h, kids, toast, errorToast, errorInto, detailFold, confirmDialog } from '../util.js';
import { watchIdle, jobWatcher } from '../idlewatch.js';
import { projectHash } from '../router.js';
import { exportRow } from '../identitylogic.js';

const POLL_MS = 2000;

// ------------------------------------------------------------------ local tables
export const EXPORT_ERRORS = { ...STAGE_CODES.longjob, ...STAGE_CODES.export };
export { EXPORT_LABELS };

export function errText(e) {
  const c = e?.body?.code;
  if (typeof c === 'string' && EXPORT_ERRORS[c]) return { text: EXPORT_ERRORS[c], detail: e.body.detail || '' };
  return describeError(e);
}

// ------------------------------------------------------------------ small helpers (pure, exported for tests)
export function fmtDuration(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const m = Math.floor(sec / 60), s = sec % 60;
  if (m >= 60) return `${Math.floor(m / 60)} giờ ${m % 60} phút`;
  return m ? `${m} phút${s ? ` ${s} giây` : ''}` : `${s} giây`;
}
export function fmtEstimate(sec) {
  sec = Number(sec) || 0;
  if (sec < 90) return 'dưới 2 phút';
  const m = Math.round(sec / 60);
  return m >= 90 ? `khoảng ${(m / 60).toFixed(1).replace('.', ',')} giờ` : `khoảng ${m} phút`;
}
export function fmtSize(n) {
  n = Number(n) || 0;
  return n >= 1073741824 ? (n / 1073741824).toFixed(2) + ' GB' : n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
}
export const isActive = (j) => !!j && ['queued', 'waiting', 'running'].includes(j.state);
export function jobMessage(job) {
  const code = job?.error_code, raw = String(job?.error || '');
  if (job?.state === 'cancelled') return 'Đã hủy. Những đoạn đã dựng xong được giữ lại; bấm "Xuất video" để làm tiếp.';
  if (job?.state === 'interrupted') return 'Việc xuất bị gián đoạn vì máy chủ khởi động lại. Bấm "Xuất video" để làm tiếp: những đoạn đã dựng xong được giữ lại.';
  if (code && EXPORT_ERRORS[code]) return EXPORT_ERRORS[code];
  return isVietnamese(raw) ? raw : 'Việc xuất video bị lỗi. Xem "chi tiết".';
}

// ------------------------------------------------------------------ view
let root = null, scope = null, shell = null, S = null, seen = jobWatcher();

function ensureCss() {
  if (document.querySelector('link[data-export-css]')) return;
  const l = h('link', { rel: 'stylesheet', href: new URL('../../css/export.css', import.meta.url).href });
  l.dataset.exportCss = '1';
  document.head.append(l);
}

const P = () => `/api/projects/${encodeURIComponent(S.pid)}`;
const $ = (s) => root?.querySelector(s);

async function load() {
  S.data = await api.get(`${P()}/export`);
  try { S.short = await api.get(`${P()}/export/short`); } catch { S.short = null; }
  if (!S.shortJob && isActive(S.short?.job)) S.shortJob = S.short.job;
  if (S.shortJob) startShortPolling();
  try { S.music = await api.get(`${P()}/music`); } catch { S.music = null; }
  if (!S.musicJob && isActive(S.music?.job)) S.musicJob = S.music.job;
  if (S.musicJob) startMusicPolling();
  try { S.identity = await api.get(`${P()}/identity`); } catch { S.identity = null; }       // the style of the opening and the chapter marks (a line of the plan)
  try { S.scorecard = await api.get(`${P()}/scorecard`); } catch { S.scorecard = null; }
  if (!S.job && isActive(S.data.job)) S.job = S.data.job;
  if (!S.job && !S.last) {
    // a failed or stopped run that left nothing behind: say what happened
    try {
      const list = await api.get(`${P()}/longjobs?kind=export`);
      const last = (Array.isArray(list) ? list : list?.items || list?.jobs || []).slice().sort((a, b) => (b.created || 0) - (a.created || 0))[0];
      S.last = last && ['error', 'cancelled', 'interrupted'].includes(last.state) && S.data.state !== 'done' ? last : null;
    } catch { S.last = null; }
  }
  paint();
  if (isActive(S.job)) startPolling();
}

function startPolling() {
  seen.know(S.job?.id);
  if (S.timer) return;
  S.timer = scope.interval(poll, POLL_MS);
  poll();
}
async function poll() {
  if (!S?.job || S.busyPoll) return;                  // the interval is registered once; with no job it does nothing
  S.busyPoll = true;
  try {
    const j = await api.get(`/api/longjobs/${encodeURIComponent(S.job.id)}`);
    if (isActive(j)) { S.job = j; paintJob(); return; }
    S.job = null;
    S.last = j.state === 'done' ? null : j;
    await load();
    shell?.refreshPipeline?.();
    scope.timeout(() => shell?.refreshPipeline?.(), 1000);       // once more a moment later: the stepper must not keep saying "Đang chạy"
    if (j.state === 'done') toast('Xuất video xong.', 'ok');
    else toast(jobMessage(j), j.state === 'error' ? 'err' : 'warn', 9000);
  } catch (e) {
    if (e?.status === 404) { S.job = null; await load().catch(() => {}); }
  } finally { if (S) S.busyPoll = false; }
}

function startShortPolling() {
  if (S.shortTimer) return;
  S.shortTimer = scope.interval(pollShort, POLL_MS);
  pollShort();
}
async function pollShort() {
  if (!S?.shortJob || S.shortPolling) return;
  S.shortPolling = true;
  try {
    const j = await api.get(`/api/longjobs/${encodeURIComponent(S.shortJob.id)}`);
    if (isActive(j)) {
      S.shortJob = j;
      if (S.short) { S.short.state = j.state; S.short.progress = j.progress || 0; }
      paintShort();
      return;
    }
    S.shortJob = null;
    try { S.short = await api.get(`${P()}/export/short`); } catch { /* keep existing */ }
    paintShort();
    if (j.state === 'done') toast('Short đã sẵn sàng.', 'ok');
    else if (j.state === 'error') toast('Tạo Short bị lỗi. Video chính không bị ảnh hưởng.', 'err', 9000);
    else if (j.state === 'cancelled') toast('Đã dừng tạo Short.', 'warn');
  } catch (e) {
    if (e?.status === 404) S.shortJob = null;
  } finally { if (S) S.shortPolling = false; }
}
async function startShort(force = false) {
  if (S.shortBusy || S.shortJob) return;
  S.shortBusy = true; paintShort();
  try {
    const r = await api.post(`${P()}/export/short/generate`, { force });
    if (r.reused && r.state === 'done') {
      S.short = await api.get(`${P()}/export/short`);
      toast('Short hiện hành đã có sẵn.', 'ok');
    } else if (r.job_id) {
      S.shortJob = r.job && r.job.id ? r.job : { id: r.job_id, state: 'queued', progress: 0 };
      startShortPolling();
    }
  } catch (e) { toast(errText(e).text, 'err', 9000); }
  finally { if (S) { S.shortBusy = false; paintShort(); } }
}
async function startShortAzure() {
  if (S.shortBusy || S.shortJob) return;
  const ok = await confirmDialog('Tạo lại Short bằng giọng Azure có phí? Video chính không bị ảnh hưởng.', {
    title: 'Dùng giọng Azure có phí',
    ok: 'Xác nhận tạo Short',
    cancel: 'Hủy',
    danger: false,
  });
  if (!ok) return;
  S.shortBusy = true; paintShort();
  try {
    const r = await api.post(`${P()}/export/short/generate-final`, { confirm_paid: true, force: true });
    if (r.job_id) {
      S.shortJob = r.job && r.job.id ? r.job : { id: r.job_id, state: 'queued', progress: 0 };
      startShortPolling();
    }
  } catch (e) { toast(errText(e).text, 'err', 9000); }
  finally { if (S) { S.shortBusy = false; paintShort(); } }
}
async function cancelShort() {
  if (!S.shortJob) return;
  try { await api.post(`/api/longjobs/${encodeURIComponent(S.shortJob.id)}/cancel`, {}); toast('Đang dừng tạo Short...', 'warn'); pollShort(); }
  catch (e) { toast(errText(e).text, 'err', 9000); }
}
function paintShort() {
  const host = $('#ex-short');
  if (!host) return;
  const el = shortBox(S.data);
  host.replaceChildren(...kids(el));
}
function shortBox(d) {
  const sh = S.short;
  const canShow = (d.manifest && (d.state === 'done' || d.state === 'stale')) || (sh && sh.state && sh.state !== 'none');
  if (!canShow) return null;
  const running = isActive(S.shortJob) || (sh && ['queued', 'waiting', 'running'].includes(sh.state));
  const pct = Math.round(((S.shortJob?.progress ?? sh?.progress) || 0) * 100);
  const provLabel = (sh?.provider === 'azure_omni_vc') ? 'Giọng Azure' : 'Giọng Chatterbox';
  const body = [];
  if (running) {
    body.push(
      h('div', { class: 'muted', text: `Đang dựng hình · ${pct}%` }),
      h('div', { class: 'bar' }, h('i', { style: { width: pct + '%' } })),
      h('div', { class: 'muted', text: provLabel }),
      h('div', { class: 'ex-acts' }, h('button', { type: 'button', class: 'danger', text: 'Dừng tạo Short', onclick: cancelShort }))
    );
  } else if (sh?.state === 'done' && sh.video_url) {
    const dur = sh.duration ? ` · ${Math.round(sh.duration)} giây` : '';
    const copyBtn = h('button', { type: 'button', text: 'Sao chép nội dung' });
    copyBtn.onclick = () => copyText(sh.text_content || '', copyBtn, 'Sao chép nội dung');
    body.push(
      h('div', { class: 'ok', text: `✓ Short đã sẵn sàng${dur}` }),
      h('div', { class: 'muted', text: sh.warnings?.includes('voice_provider_fallback') ? 'Giọng Chatterbox (video chính dùng Azure)' : provLabel }),
      h('div', { class: 'ex-acts' },
        h('a', { class: 'lnk', href: api.url(sh.video_url) + '?download=1', text: 'Tải short.mp4' }),
        sh.text_content ? copyBtn : null,
        h('button', { type: 'button', text: 'Tạo lại', disabled: S.shortBusy || null, onclick: () => startShort(true) }),
        h('button', { type: 'button', text: 'Dùng giọng Azure có phí', disabled: S.shortBusy || null, onclick: startShortAzure }))
    );
  } else if (sh?.state === 'error' || sh?.state === 'needs_owner') {
    const err = sh.error || {};
    body.push(
      h('div', { class: 'hint warn', text: `Chưa tạo được Short (${err.code || sh.state}). Video chính vẫn sẵn sàng bình thường.` }),
      err.detail ? h('div', { class: 'muted', text: String(err.detail) }) : null,
      h('div', { class: 'ex-acts' },
        h('button', { type: 'button', text: 'Thử lại Short', disabled: S.shortBusy || null, onclick: () => startShort(true) }),
        h('button', { type: 'button', text: 'Dùng giọng Azure có phí', disabled: S.shortBusy || null, onclick: startShortAzure }))
    );
  } else {
    body.push(
      h('div', { class: 'muted', text: sh?.state === 'stale' ? 'Short cũ không còn khớp video chính mới.' : 'Chưa tạo Short dọc 9:16 cho bản xuất này.' }),
      h('div', { class: 'ex-acts' },
        h('button', { type: 'button', text: 'Tạo Short', disabled: S.shortBusy || null, onclick: () => startShort(false) }),
        h('button', { type: 'button', text: 'Dùng giọng Azure có phí', disabled: S.shortBusy || null, onclick: startShortAzure }))
    );
  }
  return h('div', { class: 'box ex-short' }, h('h4', { text: 'Short · 9:16' }), ...kids(...body));
}

function startMusicPolling() {
  if (S.musicTimer) return;
  S.musicTimer = scope.interval(pollMusic, POLL_MS);
  pollMusic();
}
async function pollMusic() {
  if (!S?.musicJob || S.musicPolling) return;
  S.musicPolling = true;
  try {
    const j = await api.get(`/api/longjobs/${encodeURIComponent(S.musicJob.id)}`);
    if (isActive(j)) return;
    S.musicJob = null;
    await load();
    shell?.refreshPipeline?.();
    toast(j.state === 'done' ? MUSIC_LABELS.chosen : MUSIC_LABELS.failed, j.state === 'done' ? 'ok' : 'err');
  } catch (e) {
    if (e?.status === 404) S.musicJob = null;
  } finally { if (S) S.musicPolling = false; }
}
async function chooseMusic() {
  if (S.musicBusy || S.musicJob) return;
  S.musicBusy = true; paint();
  try {
    const r = await api.post(`${P()}/music/auto`, {});
    S.musicJob = { id: r.job_id, state: 'queued' };
    startMusicPolling();
  } catch (e) { toast(errText(e).text, 'err', 9000); }
  finally { if (S) { S.musicBusy = false; paint(); } }
}
async function clearMusic() {
  if (!S.music || S.musicBusy || S.musicJob) return;
  S.musicBusy = true; paint();
  try {
    await api.post(`${P()}/music/clear`, { base_rev: S.music.rev });
    await load();
    shell?.refreshPipeline?.();
    toast(MUSIC_LABELS.cleared, 'ok');
  } catch (e) { toast(errText(e).text, 'err', 9000); await load().catch(() => {}); }
  finally { if (S) { S.musicBusy = false; paint(); } }
}

async function start() {
  const btn = $('#ex-start');
  if (btn) btn.disabled = true;
  try {
    const r = await api.post(`${P()}/export/start`, {});
    S.last = null;
    S.job = r.job && r.job.id ? r.job : { id: r.job_id, state: 'queued', progress: 0, parts: [] };
    paint();
    startPolling();
    shell?.refreshPipeline?.();
  } catch (e) {
    toast(errText(e).text, 'err', 9000);
    if (btn) btn.disabled = false;
    if (e?.body?.code) await load().catch(() => {});
  }
}

async function cancel() {
  if (!S.job) return;
  const ok = await confirmDialog('Dừng việc xuất video? Những đoạn đã dựng xong được giữ lại, lần sau sẽ làm tiếp từ chỗ đó.', { title: 'Hủy xuất video', ok: 'Dừng lại', cancel: 'Tiếp tục xuất', danger: true });
  if (!ok) return;
  try { await api.post(`/api/longjobs/${encodeURIComponent(S.job.id)}/cancel`, {}); toast('Đang dừng...', 'warn'); poll(); } catch (e) { toast(errText(e).text, 'err', 9000); }
}

async function copyText(text, btn, label) {
  const viewScope = scope;
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
    else {
      const ta = h('textarea', { value: text, style: { position: 'fixed', opacity: 0 } });
      document.body.append(ta);
      try { ta.select(); if (!document.execCommand('copy')) throw new Error('Copy failed'); }
      finally { ta.remove(); }
    }
    btn.textContent = 'Đã chép';
    viewScope.timeout(() => { btn.textContent = label; }, 2000);
  } catch { toast('Không chép được. Hãy bôi đen và chép tay.', 'warn'); }
}

async function makeScorecard() {
  if (S.scorecardBusy) return;
  S.scorecardBusy = true; paint();
  try {
    S.scorecard = await api.post(`${P()}/scorecard/make`, {});
    toast(SCORECARD_LABELS.doneToast, 'ok');
  } catch (e) { toast(errText(e).text, 'err', 9000); }
  finally { if (S) { S.scorecardBusy = false; paint(); } }
}

// ------------------------------------------------------------------ painting
function paint() {
  if (!root) return;
  const d = S.data;
  root.replaceChildren(...kids(
    h('h1', { text: '6. Xuất video' }),
    h('div', { class: 'ex-sub muted', text: 'Dựng bản cuối từ storyboard đã duyệt và giọng đọc: video MP4, mô tả và mục lục.' }),
    staleBox(d), blockedBox(d), leftoversBox(d), lastErrorBox(), musicBox(), planBox(d), h('div', { id: 'ex-job' }), resultBox(d), h('div', { id: 'ex-short' }), h('div', { id: 'ex-publishing' }), scorecardBox()));
  paintJob();
  paintShort();
  paintPublishing();
}

async function acceptLeftovers() {
  if (S.leftoversBusy) return;
  S.leftoversBusy = true;
  paint();
  try {
    await api.post(`${P()}/export/accept-leftovers`, { base_rev: S.data.review_leftovers.revision });
    await load();
    shell?.refreshPipeline?.();
    toast(LEFTOVERS_LABELS.accepted, 'ok');
    if (S.data.plan && !S.data.review_leftovers?.reason) await start();
  } catch (e) { toast(errText(e).text, 'err', 9000); await load().catch(() => {}); }
  finally { if (S) { S.leftoversBusy = false; paint(); } }
}

function leftoversBox(d) {
  const review = d.review_leftovers;
  if (!review) return null;
  return h('div', { class: 'box ex-leftovers' }, h('h4', { text: LEFTOVERS_LABELS.title }),
    !review.reviewed ? h('p', { text: LEFTOVERS_LABELS.unreviewed }) : null,
    review.reason === 'leftovers' ? h('p', { text: LEFTOVERS_LABELS.wait }) : null,
    !review.items?.length && review.reviewed ? h('p', { text: LEFTOVERS_LABELS.none }) : null,
    !review.reason && (!review.reviewed || review.items?.length) ? h('p', { text: LEFTOVERS_LABELS.acceptedBy(review.acceptance?.by) }) : null,
    (review.items || []).map(item => h('div', { class: 'ex-leftover' },
      h('b', { text: [item.shot, item.moment, item.time].filter(Boolean).join(' · ') }),
      item.still_url ? h('div', null, h('img', { src: api.url(item.still_url), alt: LEFTOVERS_LABELS.stillAlt, style: { maxWidth: '100%' } })) :
        item.still_missing ? h('p', { text: LEFTOVERS_LABELS.stillMissing }) : null,
      h('p', { text: item.detail || item.finding || '' }),
      item.words ? h('p', { text: item.words }) : null,
      item.rule ? h('p', { text: `${LEFTOVERS_LABELS.rule}: ${item.rule}` }) : null,
      item.drawn ? h('p', { text: `${LEFTOVERS_LABELS.drawn}: ${item.drawn}` }) : null,
      item.tried ? h('p', { text: `${LEFTOVERS_LABELS.tried}: ${typeof item.tried === 'string' ? item.tried : JSON.stringify(item.tried)}` }) : null)),
    review.reason ? h('button', { text: LEFTOVERS_LABELS.accept, disabled: S.leftoversBusy || null, onclick: acceptLeftovers }) : null);
}

function musicBox() {
  const data = S.music;
  if (!data) return null;
  const rows = musicRows(data.cues);
  const busy = S.musicBusy || isActive(S.musicJob);
  return h('div', { class: 'box ex-music' }, h('h4', { text: MUSIC_LABELS.title }),
    data.problem ? h('div', { class: 'hint warn', text: MUSIC_LABELS.invalid }) :
      rows.length ? h('ol', { class: 'ex-music-list' }, rows.map(row => h('li', null,
        h('div', null, h('b', { text: row.time }), ` · ${row.title} — ${row.composer} · ${row.role}`),
        row.url ? h('audio', { controls: true, preload: 'metadata', src: api.url(row.url) }) : null))) :
      h('div', { class: 'muted', text: MUSIC_LABELS.empty }),
    !data.ready && !data.music ? h('div', { class: 'hint', text: MUSIC_LABELS.unavailable }) : null,
    busy ? h('div', { class: 'hint', text: MUSIC_LABELS.choosing }) : null,
    h('div', { class: 'ex-acts' },
      h('button', { text: MUSIC_LABELS.choose, disabled: busy || !data.ready || null, onclick: chooseMusic }),
      h('button', { text: MUSIC_LABELS.clear, disabled: busy || !data.music || null, onclick: clearMusic })));
}

function staleBox(d) {
  if (d.state !== 'stale') return null;
  return h('div', { class: 'box warn ex-stale' }, h('b', { text: 'Cần xuất lại. ' }), EXPORT_LABELS.stale[d.reason] || d.detail || '', ' Bản cũ vẫn xem được bên dưới.');
}
function blockedBox(d) {
  if (!d.blocked || isActive(S.job)) return null;
  const c = d.blocked.code;
  const back = ['not_approved', 'approval_stale', 'no_storyboard', 'plan_failed', 'storyboard_unreadable'].includes(c) ? 'edit' : ['no_audio', 'no_timing'].includes(c) ? 'voice' : null;
  const step = (S.pipeline?.steps || []).find((s) => s.id === back);
  return h('div', { class: 'box warn ex-blocked' }, h('b', { text: 'Chưa xuất được. ' }), EXPORT_ERRORS[c] || 'Dự án chưa sẵn sàng để xuất.',
    back ? h('div', { style: { marginTop: '6px' } }, h('button', { text: back === 'edit' ? 'Mở bước Dựng hình' : 'Mở bước Giọng đọc', onclick: () => shell.go(projectHash(S.pid, back)), disabled: step?.state === 'locked' || null })) : null);
}
function lastErrorBox() {
  if (!S.last || isActive(S.job)) return null;
  const box = h('div', { class: `box ${S.last.state === 'error' ? 'err' : 'warn'} ex-last` }, h('b', { text: 'Lần xuất trước chưa xong. ' }), jobMessage(S.last));
  if (S.last.error && !isVietnamese(S.last.error)) box.append(detailFold(S.last.error));
  return box;
}
function planBox(d) {
  const p = d.plan, running = isActive(S.job);
  const rows = [];
  if (p) {
    rows.push(['Độ dài video', fmtDuration(p.duration)]);
    rows.push(['Chia thành', `${p.parts} đoạn dựng${p.parts_done ? ` (đã có sẵn ${p.parts_done})` : ''}`]);
    rows.push(['Thời gian dự kiến', p.parts_done === p.parts ? 'ngắn: chỉ ghép lại' : `${fmtEstimate(p.estimate_seconds)} (máy chủ dựng bằng bộ xử lý, khoảng 2 phút máy cho 1 phút video)`]);
    rows.push(['Hình có trong video', `${p.assets_used} hình, mỗi hình có dòng ghi nguồn trong mô tả`]);
  }
  const idRow = exportRow(S.identity);                    // which style of opening and chapter marks the video is exported with (chosen in step 5)
  return h('div', { class: 'box ex-plan' }, h('h4', { text: 'Sẽ làm ra' }),
    p ? h('table', { class: 'ex-kv' }, rows.map(([k, v]) => h('tr', null, h('th', { text: k }), h('td', { text: v })))) : h('div', { class: 'muted', text: 'Chưa có kế hoạch vì dự án chưa sẵn sàng.' }),
    idRow ? h('div', { class: 'ex-identity muted', 'data-identity-line': '', style: { margin: '6px 0' } }, h('b', { text: idRow[0] + ': ' }), idRow[1]) : null,
    p?.flagged?.length ? h('div', { class: 'hint warn', text: `Có ${p.flagged.length} hình chưa rõ giấy phép: mô tả video sẽ có ghi chú để bạn kiểm tra trước khi đăng. Việc xuất không bị chặn.` }) : null,
    h('div', { class: 'ex-acts' },
      h('button', { id: 'ex-start', class: 'primary', text: d.state === 'done' ? 'Xuất lại video' : 'Xuất video', disabled: running || !p || !!d.review_leftovers?.reason || null, onclick: start }),
      running ? h('button', { id: 'ex-cancel', class: 'danger', text: 'Hủy', onclick: cancel }) : null,
      h('span', { class: 'hint', text: 'Việc này chạy nền: bạn có thể đóng trang, máy chủ vẫn làm tiếp.' })));
}

function paintJob() {
  const host = $('#ex-job');
  if (!host) return;
  const j = S.job;
  if (!j) { host.replaceChildren(); return; }
  const pct = Math.round((j.progress || 0) * 100);
  host.replaceChildren(h('div', { class: 'box ex-prog' },
    h('h4', { text: `Tiến độ: ${EXPORT_LABELS.job[j.state] || j.state}` }),
    h('div', { class: 'bar' }, h('i', { style: { width: pct + '%' } })), h('div', { class: 'muted', text: `${pct}%` }),
    h('ol', { class: 'ex-parts' }, (j.parts || []).map((p) => h('li', { class: 'st-' + p.state },
      h('span', { class: 'ttl', text: p.title }),
      h('span', { class: 'pst', text: EXPORT_LABELS.parts[p.state] || p.state }),
      p.state === 'running' ? h('span', { class: 'muted', text: ` ${Math.round((p.progress || 0) * 100)}%` }) : null,
      p.note ? h('span', { class: 'muted note', text: ' ' + (isVietnamese(p.note) ? p.note : '') }) : null)))));
}

function resultBox(d) {
  if (!d.manifest || !(d.state === 'done' || d.state === 'stale')) return null;
  const m = d.manifest, files = d.files || [], video = files.find((f) => f.key === 'video');
  const card = (m.report || []).map((it) => {
    const help = EXPORT_LABELS.reportHelp[it.key];
    const val = it.key === 'size' ? fmtSize(it.value) : it.value === null || it.value === undefined ? '—' : String(it.value);
    return h('tr', { class: 'rp-' + it.status },
      h('th', { text: EXPORT_LABELS.report[it.key] || it.key }), h('td', { class: 'mono', text: val }),
      h('td', { class: 'muted', text: help && it.expected !== null && it.expected !== undefined && it.status !== 'ok' ? `${help} (cần: ${it.expected})` : help || '' }),
      h('td', null, h('span', { class: 'badge ' + (it.status === 'ok' ? 'ok' : it.status === 'warn' ? 'warn' : 'bad'), text: EXPORT_LABELS.status[it.status] || it.status })));
  });
  const desc = d.description ?? '';
  const copyBtn = h('button', { text: 'Chép mô tả' });
  copyBtn.onclick = () => copyText(desc, copyBtn, 'Chép mô tả');
  return h('div', { class: 'ex-result' },
    h('div', { class: 'box' }, h('h4', { text: 'Video đã xuất' }),
      video ? h('video', { class: 'ex-video', controls: true, preload: 'metadata', src: api.url(video.url) }) : h('div', { class: 'muted', text: 'Không còn tệp video.' }),
      h('div', { class: 'muted', text: `${fmtDuration(m.duration)} · ${m.chapters} mục lục · xuất lúc ${String(m.created || '').replace('T', ' ').slice(0, 16)}` })),
    h('div', { class: 'box' }, h('h4', { text: 'Phiếu kiểm tra' }), h('table', { class: 'ex-card' }, card),
      (m.notes || []).length ? h('div', { class: 'hint warn', text: 'Có hình cần kiểm tra giấy phép trước khi đăng (xem ghi chú trong mô tả).' }) : null),
    h('div', { class: 'box' }, h('h4', { text: 'Mô tả video' }), h('textarea', { class: 'ex-desc', readOnly: true, rows: 14, value: desc }),
      h('div', { class: 'ex-acts' }, copyBtn)),
    h('div', { class: 'box' }, h('h4', { text: 'Tệp' }),
      h('div', { class: 'files' }, files.map((f) => h('div', { class: 'file' },
        h('span', { text: EXPORT_LABELS.files[f.key] || f.name }), h('code', { text: `projects/${S.pid}/export/${f.name}` }), h('span', { class: 'muted', text: fmtSize(f.size) }),
        h('a', { class: 'lnk', href: api.url(f.url), target: '_blank', rel: 'noopener', text: 'Mở' }),
        h('a', { class: 'lnk', href: api.url(f.url) + '?download=1', text: 'Tải về' }))))));
}

function paintPublishing() {
  const panel = $('#ex-publishing');
  if (panel) panel.replaceChildren(...kids(youtubeTitleBox(S.data.publishing_title), thumbnailPromptBox(S.data)));
}

async function chooseYouTubeTitle(data, choice) {
  const view = S;
  if (view.titleBusy) return;
  view.titleBusy = true;
  paintPublishing();
  try {
    const title = await api.put(`${P()}/title/choose`, { base_rev: data.rev, ...choice });
    if (view === S) {
      if (data.youtube_title?.text !== title.youtube_title.text) view.data.thumbnail_prompt = null;
      view.data.publishing_title = title;
      view.titleDraft = null;
      toast('Đã lưu tựa YouTube.', 'ok');
    }
  } catch (e) {
    if (view === S) {
      errorToast(e);
      if (e?.status === 409) await load().catch(() => {});
    }
  } finally {
    if (view === S) { view.titleBusy = false; paintPublishing(); }
  }
}

function youtubeTitleBox(data) {
  if (!data) return null;
  const chosen = data.youtube_title?.text;
  const input = h('input', { type: 'text', maxLength: 60, placeholder: 'Nhập tựa YouTube',
    'aria-label': 'Tựa YouTube', value: S.titleDraft ?? chosen ?? '', disabled: S.titleBusy });
  const save = h('button', { type: 'submit', text: 'Lưu tựa', disabled: S.titleBusy || !input.value.trim() });
  input.oninput = () => { S.titleDraft = input.value; save.disabled = !input.value.trim(); };
  const form = h('form', { class: 'ex-acts' }, input, save);
  form.onsubmit = (e) => {
    e.preventDefault();
    if (input.value.trim()) chooseYouTubeTitle(data, { text: input.value.trim() });
  };
  return h('div', { class: 'box' }, h('h4', { text: 'Tựa YouTube' }),
    chosen ? h('p', { text: `Đã chọn: ${chosen}` }) : null,
    h('div', { class: 'ex-acts' }, (data.suggestions || []).map((item, i) => {
      const button = h('button', { type: 'button', text: item.title, title: item.why, disabled: S.titleBusy });
      button.onclick = () => chooseYouTubeTitle(data, { option: i + 1 });
      return button;
    })),
    form);
}

async function startThumbnailPrompt() {
  const view = S;
  if (view.promptBusy || isActive(view.data.thumbnail_prompt_job)) return;
  view.promptBusy = true;
  paintPublishing();
  try {
    const { job_id } = await api.post(`${P()}/export/thumbnail-prompt`, {});
    if (view === S) view.data.thumbnail_prompt_job = { id: job_id, state: 'queued' };
  } catch (e) {
    if (view === S) errorToast(e);
  } finally {
    if (view === S) { view.promptBusy = false; paintPublishing(); }
  }
}

async function refreshPublishing(view) {
  const path = P();
  const current = await api.get(`${path}/export/thumbnail-prompt`);
  if (view !== S || view.titleBusy || view.promptBusy) return;
  const previousJob = view.data.thumbnail_prompt_job;
  if (previousJob && !current.thumbnail_prompt_job) {
    const job = await api.get(`/api/longjobs/${encodeURIComponent(previousJob.id)}`).catch(() => null);
    if (view !== S || view.titleBusy || view.promptBusy) return;
    if (job?.state === 'error') {
      const error = stageJobErrorText('export', job);
      toast(error.text, 'err', 8000, error.detail);
    }
  }
  if (current.thumbnail_prompt !== view.data.thumbnail_prompt ||
      current.publishing_title.rev !== view.data.publishing_title?.rev ||
      current.thumbnail_prompt_job?.id !== previousJob?.id) {
    Object.assign(view.data, current);
    paintPublishing();
  }
}

function thumbnailPromptBox(data) {
  const prompt = data.thumbnail_prompt;
  const working = S.promptBusy || isActive(data.thumbnail_prompt_job);
  const start = h('button', { type: 'button', disabled: working || !data.publishing_title?.youtube_title,
    text: working ? 'Đang viết prompt…' : prompt ? 'Viết lại prompt' : 'Viết prompt' });
  start.onclick = startThumbnailPrompt;
  const copy = h('button', { type: 'button', text: 'Chép prompt' });
  copy.onclick = () => copyText(prompt, copy, 'Chép prompt');
  return h('div', { class: 'box' }, h('h4', { text: 'Prompt ảnh bìa' }),
    data.publishing_title?.youtube_title ? null : h('p', { class: 'muted', text: 'Chọn tựa YouTube trước khi viết prompt.' }),
    prompt ? h('textarea', { class: 'ex-desc', readOnly: true, rows: 9, value: prompt, 'aria-label': 'Prompt ảnh bìa' }) : null,
    h('div', { class: 'ex-acts' }, start, prompt ? copy : null));
}

function scorecardBox() {
  const data = S.scorecard;
  if (!data) return null;
  const sc = data.scorecard;
  const rows = sc ? scorecardRows(sc) : [];
  const sheets = data.sheets || [];
  const busy = !!S.scorecardBusy;
  const btnText = busy ? SCORECARD_LABELS.making : (data.exists ? SCORECARD_LABELS.remake : SCORECARD_LABELS.make);
  return h('div', { class: 'box ex-scorecard-box' },
    h('div', { class: 'ex-score-head' },
      h('h4', { text: SCORECARD_LABELS.title }),
      h('button', { id: 'ex-scorecard-make', text: btnText, disabled: busy || !data.ready || null, onclick: makeScorecard })),
    data.stale ? h('div', { class: 'hint warn', text: SCORECARD_LABELS.stale }) : null,
    !data.ready && !data.exists ? h('div', { class: 'muted', text: SCORECARD_LABELS.notReady }) : null,
    sc ? h('div', { class: 'muted', style: { marginBottom: '6px' }, text: scorecardSummaryText(sc) }) :
      (data.ready ? h('div', { class: 'muted', text: SCORECARD_LABELS.empty }) : null),
    sc?.screen_audit ? h('details', null, h('summary', { text: sc.screen_audit.error ? SCORECARD_LABELS.screenAuditUnavailable : SCORECARD_LABELS.screenAudit((sc.screen_audit.items || []).length) }), ...(sc.screen_audit.items || []).map((item) => h('div', { text: `${formatClock(item.time)} · ${item.words} · ${item.thing} · ${SCORECARD_LABELS.screenAuditKind[item.kind] || item.kind}${Number.isFinite(item.value) ? ` · ${item.value} giây` : ''}` }))) : null,
    rows.length ? h('table', { class: 'ex-card ex-scorecard' },
      h('thead', null, h('tr', null,
        h('th', { text: SCORECARD_LABELS.col.metric }),
        h('th', { text: SCORECARD_LABELS.col.value }),
        h('th', { text: SCORECARD_LABELS.col.target }),
        h('th', { text: SCORECARD_LABELS.col.status }))),
      h('tbody', null, rows.map((r) => h('tr', { class: 'sc-' + r.status },
        h('th', null, h('div', { text: r.label }), r.detail ? h('div', { class: 'muted ex-score-detail', text: r.detail }) : null),
        h('td', { text: r.valueText }),
        h('td', { class: 'muted', text: r.targetText }),
        h('td', null, h('span', { class: 'badge ' + r.status, text: r.statusText })))))) : null,
    sheets.length ? h('div', { style: { marginTop: '12px' } },
      h('h4', { text: SCORECARD_LABELS.sheetsTitle }),
      h('div', { class: 'muted', text: SCORECARD_LABELS.sheetsHint }),
      h('div', { class: 'ex-sheets' }, sheets.map((sh, i) => {
        const href = api.url(sh.url);
        const cap = SCORECARD_LABELS.sheetTile(i + 1, sh.shots?.[0], sh.shots?.[1]);
        return h('a', { class: 'ex-sheet', href, target: '_blank', rel: 'noopener', title: cap },
          h('img', { src: href, loading: 'lazy', alt: cap }),
          h('span', { text: cap }));
      }))) : null);
}

// ------------------------------------------------------------------ mount
export async function mount(host, ctx) {
  ensureCss();
  scope = ctx.scope; shell = ctx.shell;
  seen = jobWatcher();
  S = { pid: ctx.pipeline.project, pipeline: ctx.pipeline, data: null, short: null, shortJob: null, shortTimer: null, shortBusy: false, shortPolling: false, music: null, musicJob: null, musicTimer: null, musicBusy: false, musicPolling: false, scorecard: null, scorecardBusy: false, job: null, last: null, timer: null, busyPoll: false };
  root = h('div', { class: 'infov v-exp', 'data-step': 'export' });
  host.append(root);
  try { await load(); } catch (e) { errorInto(root, e); }
  // an export started in another tab shows up here within a few seconds (one cheap GET: the list of export jobs)
  watchIdle(scope, { root: () => root, idle: () => !!S && !isActive(S.job),
    check: async () => {
      const list = await api.get(`${P()}/longjobs?kind=export`);
      const what = seen(list);
      if (!S || isActive(S.job)) return;
      if (!what) {
        await refreshPublishing(S);
        return;
      }
      const act = (Array.isArray(list) ? list : list?.items || list?.jobs || []).find(isActive);
      if (act) { S.job = act; S.last = null; }
      await load(); shell?.refreshPipeline?.();                                                 // a job runs, or ran and ended, elsewhere
    } });
  return {
    pipelineChanged: () => { if (!isActive(S?.job)) load().catch(() => {}); },
    unmount() { root = null; S = null; },
  };
}
