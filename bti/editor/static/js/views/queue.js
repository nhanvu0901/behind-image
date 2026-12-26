// Local-only painting queue gallery (#/library/queue).
// Reads GET /api/library/queue (backed by gitignored library/painting_queue.json) enriched live with projects & output status.
import { api } from '../api.js';
import { h, kids, errorInto } from '../util.js';
import { fold } from '../text.js';
import { STAGE, shortBook } from '../labels.js';

const enc = encodeURIComponent;

const GROUP_FILTERS = [
  ['all', 'Tất cả', (c) => c.total ?? 0],
  ['active_or_done', 'Đang làm / Đã xuất', (c) => c.active_or_done ?? 0],
  ['priority', 'Hàng chờ ưu tiên (1–25)', (c) => c.priority ?? 0],
  ['rest', 'Tiếp theo (26–83)', (c) => c.rest ?? 0],
  ['new_books', 'Sách mới (Muse / Art Unpacked)', (c) => c.new_books ?? 0],
  ['excluded', 'Đã loại', (c) => c.excluded ?? 0],
];

const STATUS_META = {
  done: { label: 'Đã xuất', cls: 'qst-done' },
  in_progress: { label: 'Đang làm', cls: 'qst-progress' },
  excluded: { label: 'Đã loại', cls: 'qst-excluded' },
  unstarted: { label: 'Chưa làm', cls: 'qst-unstarted' },
};

const commonsUrl = (file, width) => `https://commons.wikimedia.org/wiki/Special:FilePath/${enc(file)}?width=${width}`;

function matchesGroup(it, group) {
  if (group === 'all') return true;
  if (group === 'active_or_done') {
    return it.effective_status === 'done' || it.effective_status === 'in_progress' || it.group === 'done' || it.group === 'active';
  }
  if (group === 'priority') return it.group === 'queue' && Number.isInteger(it.queue) && it.queue >= 1 && it.queue <= 25;
  if (group === 'rest') return (it.group === 'queue' && Number.isInteger(it.queue) && it.queue > 25) || it.group === 'other';
  if (group === 'new_books') return it.group === 'new_books' || Boolean(it.new_book);
  if (group === 'excluded') return it.effective_status === 'excluded' || it.group === 'excluded';
  return true;
}

function matchesQuery(it, foldedQ) {
  if (!foldedQ) return true;
  const hay = fold([it.title, it.artist, it.year, it.key, it.about, it.hook, it.note, it.yt].filter(Boolean).join(' '));
  return hay.includes(foldedQ);
}

function formatDuration(sec) {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const mins = Math.round(sec / 60);
  return mins >= 1 ? `${mins} phút` : `${Math.round(sec)} giây`;
}

function buildPlaceholder(title) {
  const ch = String(title || '?').trim().charAt(0).toUpperCase() || '?';
  return h('div', { class: 'qcard-ph', 'aria-hidden': 'true' },
    h('span', { class: 'qcard-ph-ch', text: ch }),
    h('span', { class: 'qcard-ph-lbl', text: 'Chưa có ảnh xem trước' }));
}

function createPreviewImg(item, width, idx, onErrorPlaceholder) {
  const primary = item.commons_file ? commonsUrl(item.commons_file, width) : (item.thumb_url || '');
  if (!primary) return null;
  const fallback = item.commons_file && item.thumb_url ? item.thumb_url : '';
  let usedFallback = false;
  const img = h('img', { src: primary, alt: item.title || item.key || 'Tranh' });
  if (idx !== null) {
    if (idx < 2) img.setAttribute('fetchpriority', 'high');
    else img.setAttribute('loading', 'lazy');
  }
  img.addEventListener('error', () => {
    if (fallback && !usedFallback) {
      usedFallback = true;
      img.src = fallback;
    } else {
      onErrorPlaceholder(img);
    }
  });
  return img;
}

function createLightbox(scope) {
  const imgHost = h('div', { class: 'queue-lb-media' });
  const titleEl = h('h2', { id: 'queue-lb-title', class: 'queue-lb-title' });
  const subEl = h('p', { class: 'queue-lb-sub' });
  const closeBtn = h('button', { type: 'button', class: 'queue-lb-close', text: 'Đóng' });
  closeBtn.setAttribute('autofocus', '');
  const dlg = h('dialog', { class: 'queue-lightbox', 'aria-labelledby': 'queue-lb-title' },
    h('div', { class: 'queue-lb-inner' },
      h('div', { class: 'queue-lb-head' },
        h('div', { class: 'queue-lb-meta' }, titleEl, subEl),
        closeBtn),
      imgHost));
  dlg.setAttribute('closedby', 'any');
  closeBtn.addEventListener('click', () => dlg.close());
  dlg.addEventListener('close', () => { imgHost.replaceChildren(); });

  // Safari fallback: `closedby="any"` is not supported there yet.
  if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
    let downOutside = false;
    const isOutside = (e) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    dlg.addEventListener('pointerdown', (e) => { downOutside = e.target === dlg && isOutside(e); });
    dlg.addEventListener('pointerup', (e) => {
      if (downOutside && e.target === dlg && isOutside(e)) dlg.close();
      downOutside = false;
    });
  }

  document.body.append(dlg);
  scope.add(() => { if (dlg.open) dlg.close(); dlg.remove(); });

  return {
    open(item) {
      titleEl.textContent = item.title || item.key || 'Xem ảnh';
      subEl.textContent = [item.artist, item.year].filter(Boolean).join(' · ');
      const img = createPreviewImg(item, 2000, null, (el) => {
        el.replaceWith(h('div', { class: 'queue-lb-fail', text: 'Không tải được ảnh phóng to.' }));
      });
      imgHost.replaceChildren(...kids(img || h('div', { class: 'queue-lb-fail', text: 'Chưa có ảnh cho tranh này.' })));
      dlg.showModal();
    },
  };
}

function emptyUnconfigured() {
  return h('div', null,
    h('h1', { class: 'lib-h', text: 'Hàng chờ tranh' }),
    h('div', { class: 'panel queue-empty' },
      h('h3', { text: 'Chưa cấu hình hàng chờ cục bộ trên máy này' }),
      h('p', { class: 'muted', text: 'Đây là trang chỉ chạy cục bộ. Tệp library/painting_queue.json không được đưa lên GitHub vì liên quan đến dữ liệu sách riêng.' }),
      h('p', null, 'Chạy lệnh sau trên máy cục bộ để tạo tệp hàng chờ:'),
      h('pre', { class: 'queue-cmd', text: 'python tools/build_painting_queue.py' }),
      h('p', { class: 'sub', text: 'Sau khi tạo xong (hoặc sao chép library/painting_queue.json vào thư mục library/), hãy tải lại trang này.' })));
}

function renderCard(item, idx, lightbox) {
  const st = STATUS_META[item.effective_status] || STATUS_META.unstarted;
  const mediaBtn = h('button', {
    type: 'button',
    class: 'qcard-media',
    title: 'Bấm để phóng to ảnh',
    'aria-label': `Phóng to ${item.title || item.key || 'tranh'}`,
    onclick: () => lightbox.open(item),
  });
  const img = createPreviewImg(item, 900, idx, (el) => {
    el.replaceWith(buildPlaceholder(item.title));
  });
  mediaBtn.append(...kids(img || buildPlaceholder(item.title)));

  const badges = h('div', { class: 'qcard-badges' },
    Number.isInteger(item.queue) ? h('span', { class: 'tag qnum', text: `#${item.queue}` }) : null,
    h('span', { class: `tag ${st.cls}`, text: st.label }),
    item.new_book || item.group === 'new_books' ? h('span', { class: 'tag qnew-book', text: 'Sách mới' }) : null,
    item.isNew ? h('span', { class: 'tag qnew-web', text: 'Web mới' }) : null);

  const metaChips = h('div', { class: 'qcard-chips' },
    item.latest_project?.stage ? h('span', { class: `tag stage ${item.latest_project.stage}`, text: STAGE[item.latest_project.stage] || item.latest_project.stage }) : null,
    item.output?.length_seconds ? h('span', { class: 'tag', text: formatDuration(item.output.length_seconds) }) : null,
    Array.isArray(item.books) && item.books.length ? item.books.map((b) => h('span', { class: 'tag also', text: shortBook(b) })) : null);

  const actions = h('div', { class: 'qcard-actions' },
    item.latest_project?.id ? h('a', { class: 'btn small primary', href: `#/project/${enc(item.latest_project.id)}`, text: 'Mở dự án' }) : null,
    item.in_library && item.key ? h('a', { class: 'btn small', href: `#/library/artwork/${enc(item.key)}`, text: 'Xem hồ sơ tranh' }) : null);

  return h('article', { class: `qcard qcard-${item.effective_status || 'unstarted'}` },
    mediaBtn,
    h('div', { class: 'qcard-body' },
      badges,
      h('h3', { class: 'qcard-title', text: item.title || item.key || '(không tên)' }),
      [item.artist, item.year].filter(Boolean).length ? h('div', { class: 'qcard-artist', text: [item.artist, item.year].filter(Boolean).join(' · ') }) : null,
      item.about ? h('p', { class: 'qcard-text', text: item.about }) : null,
      item.hook ? h('p', { class: 'qcard-hook', text: `Hook: ${item.hook}` }) : null,
      item.yt ? h('p', { class: 'qcard-yt', text: item.yt }) : null,
      item.note ? h('p', { class: 'qcard-note', text: item.note }) : null,
      metaChips.childElementCount ? metaChips : null,
      actions.childElementCount ? actions : null));
}

export async function queueView(setMain, scope) {
  let data;
  try {
    data = await api.get('/api/library/queue');
  } catch (e) {
    const box = h('div', { class: 'panel queue-empty' });
    errorInto(box, e, 'Không tải được hàng chờ tranh: ');
    setMain(h('h1', { class: 'lib-h', text: 'Hàng chờ tranh' }), box);
    return;
  }

  if (!data?.configured) {
    setMain(emptyUnconfigured());
    return;
  }

  const allItems = Array.isArray(data.items) ? data.items : [];
  const counts = data.counts || {};
  const state = { q: '', group: 'all', status: 'all' };
  const lightbox = createLightbox(scope);

  const countEl = h('span', { class: 'muted queue-count' });
  const gridEl = h('div', { class: 'queue-grid' });
  const pillEls = new Map();

  const updatePills = () => {
    for (const [id, btn] of pillEls) {
      const on = state.group === id;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  };

  const renderGrid = () => {
    const fq = fold(state.q).trim();
    const visible = allItems.filter((it) => {
      if (!matchesGroup(it, state.group)) return false;
      if (state.status !== 'all' && it.effective_status !== state.status) return false;
      return matchesQuery(it, fq);
    });
    countEl.textContent = `Hiển thị ${visible.length} / ${allItems.length} tranh`;
    if (!visible.length) {
      gridEl.replaceChildren(h('div', { class: 'empty queue-no-match', text: 'Không có tranh nào khớp bộ lọc.' }));
      return;
    }
    gridEl.replaceChildren(...visible.map((it, idx) => renderCard(it, idx, lightbox)));
  };

  const pillsBar = h('div', { class: 'queue-pills', role: 'group', 'aria-label': 'Lọc theo nhóm tranh' },
    GROUP_FILTERS.map(([id, label, countFn]) => {
      const btn = h('button', {
        type: 'button',
        class: 'queue-pill',
        onclick: () => { state.group = id; updatePills(); renderGrid(); },
      }, label, h('span', { class: 'count', text: String(countFn(counts)) }));
      pillEls.set(id, btn);
      return btn;
    }));

  const searchInput = h('input', {
    type: 'search',
    placeholder: 'Tìm tranh, họa sĩ, năm, ghi chú (có dấu hay không)',
    oninput: (e) => { state.q = e.target.value; renderGrid(); },
  });

  const statusSelect = h('select', {
    'aria-label': 'Lọc theo trạng thái',
    onchange: (e) => { state.status = e.target.value; renderGrid(); },
  },
    ...[['all', 'Mọi trạng thái'], ['done', 'Đã xuất video'], ['in_progress', 'Đang làm'], ['unstarted', 'Chưa làm']]
      .map(([v, label]) => h('option', { value: v, text: label })));

  const generated = data.generated_at ? ` · Cập nhật danh sách: ${String(data.generated_at).replace('T', ' ').slice(0, 16)} UTC` : '';

  setMain(
    h('h1', { class: 'lib-h', text: 'Hàng chờ tranh' }),
    h('div', { class: 'muted', text: `Theo dõi tranh đã xuất, đang làm và sắp làm (trạng thái dự án & video được đồng bộ trực tiếp)${generated}.` }),
    pillsBar,
    h('div', { class: 'toolbar queue-toolbar' }, searchInput, statusSelect, h('span', { class: 'grow' }), countEl),
    gridEl);

  updatePills();
  renderGrid();
}
