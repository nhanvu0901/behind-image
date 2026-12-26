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

const LOOKUP_SPACING_MS = 220;
const ALWAYS_BAD_RE = /(?:^|[\s_\-.,()[\]/])(?:detail|details|crop|cropped|fragment|signature|frame|framed|book|page|pages|grave|tomb|statue|bust|stamp|coin|postcard|plaque|map|interior|exterior)(?:$|[\s_\-.,()[\]/])/i;
const MUSEUM_RE = /(?:^|[\s_\-.,()[\]/])museum(?:$|[\s_\-.,()[\]/])/i;
const SKETCH_RE = /(?:^|[\s_\-.,()[\]/])(?:sketch|study)(?:$|[\s_\-.,()[\]/])/i;
const PRINT_RE = /(?:^|[\s_\-.,()[\]/])(?:engraving|etching)(?:$|[\s_\-.,()[\]/])/i;
const TITLE_PRINT_RE = /\b(?:engraving|etching|print)\b/i;

const commonsUrl = (file, width) => `https://commons.wikimedia.org/wiki/Special:FilePath/${enc(file)}?width=${width}`;
const isLocalProjectThumb = (url) => typeof url === 'string' && url.startsWith('/api/projects/');
const isBookPageUrl = (url) => typeof url === 'string' && /^\/api\/library\/works\/.+\/page\//.test(url);

// Module-level cache & single throttled lookup queue so scrolling/filtering never spams Wikimedia.
const commonsCache = new Map(); // cacheKey -> { thumb, full } | null
const inflightLookups = new Map(); // cacheKey -> Promise<{ thumb, full } | null>
const lookupQueue = [];
let queueRunning = false;
let lastLookupAt = 0;

function cacheKeyFor(item) {
  if (item.key) return item.key;
  return `${fold(item.title || '').trim()}|${fold(item.artist || '').trim()}`;
}

function uniqueUrls(list) {
  const seen = new Set();
  const out = [];
  for (const u of list) {
    if (typeof u === 'string' && u && !isBookPageUrl(u) && !seen.has(u)) {
      seen.add(u);
      out.push(u);
    }
  }
  return out;
}

function buildSources(item, { lightbox = false } = {}) {
  const localThumb = lightbox ? item.full_thumb_url : item.thumb_url;
  const live = commonsCache.get(cacheKeyFor(item));
  const urls = [];

  if (isLocalProjectThumb(localThumb)) urls.push(localThumb);
  if (live) urls.push(lightbox ? (live.full || live.thumb) : (live.thumb || live.full));
  if (item.commons_file) urls.push(commonsUrl(item.commons_file, lightbox ? 2000 : 900));
  if (item.image_url) urls.push(item.image_url);
  if (localThumb && !isLocalProjectThumb(localThumb)) urls.push(localThumb);

  return uniqueUrls(urls);
}

function tokenize(text) {
  return fold(text || '')
    .split(/[^a-z0-9]+/)
    .filter((w) => w.length >= 3 && !['the', 'and', 'for', 'with', 'from', 'van', 'der', 'von', 'del', 'della', 'saint'].includes(w));
}

function scoreCommonsCandidate(page, item) {
  const ii = page?.imageinfo?.[0];
  if (!ii) return -Infinity;
  const mime = ii.mime || '';
  if (mime !== 'image/jpeg' && mime !== 'image/png') return -Infinity;
  const w = Number(ii.width) || 0;
  const ht = Number(ii.height) || 0;
  if (w < 400 || ht < 300) return -Infinity;
  const url = ii.thumburl || ii.url;
  if (!url) return -Infinity;

  const fname = String(page.title || '').replace(/^File:/i, '');
  const fNorm = fold(fname);
  const titleNorm = fold(item.title || '');

  if (ALWAYS_BAD_RE.test(fNorm)) return -Infinity;
  if (SKETCH_RE.test(fNorm) && !SKETCH_RE.test(titleNorm)) return -Infinity;
  if (PRINT_RE.test(fNorm) && !TITLE_PRINT_RE.test(titleNorm)) return -Infinity;

  let score = 0;
  if (MUSEUM_RE.test(fNorm)) score -= 12;
  if (/google art project/i.test(fname)) score += 10;

  const titleWords = tokenize(item.title);
  let titleHits = 0;
  for (const tw of titleWords) {
    if (fNorm.includes(tw)) {
      titleHits += 1;
      score += 4;
    }
  }
  if (titleWords.length > 0 && titleHits === 0) return -Infinity;
  if (titleWords.length > 0 && titleHits === titleWords.length) score += 8;

  const artistWords = tokenize(item.artist);
  let artistHits = 0;
  for (const aw of artistWords) {
    if (fNorm.includes(aw)) {
      artistHits += 1;
      score += 3;
    }
  }
  if (artistWords.length > 0 && artistHits === artistWords.length) score += 4;

  // Mild preference for higher-resolution full reproductions.
  if (w >= 1200 && ht >= 900) score += 3;
  else if (w >= 800 && ht >= 600) score += 1;

  return score;
}

async function fetchCommonsFallback(item) {
  const query = [item.title, item.artist].filter(Boolean).join(' ').trim() || String(item.key || '').trim();
  if (!query) return null;
  const apiUrl = `https://commons.wikimedia.org/w/api.php?action=query&format=json&origin=*&generator=search&gsrnamespace=6&gsrlimit=10&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=900&gsrsearch=${enc(query)}`;
  try {
    const res = await fetch(apiUrl);
    if (!res.ok) return null;
    const data = await res.json();
    const pages = Object.values(data?.query?.pages || {});
    let best = null;
    let bestScore = -Infinity;
    for (const page of pages) {
      const s = scoreCommonsCandidate(page, item);
      if (s > bestScore) {
        bestScore = s;
        best = page;
      }
    }
    if (!best || bestScore < 0) return null;
    const ii = best.imageinfo[0];
    const full = ii.url || ii.thumburl || '';
    const thumb = ii.thumburl || ii.url || '';
    return full || thumb ? { thumb, full } : null;
  } catch {
    return null;
  }
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function drainLookupQueue() {
  if (queueRunning) return;
  queueRunning = true;
  (async () => {
    try {
      while (lookupQueue.length) {
        const job = lookupQueue.shift();
        const key = cacheKeyFor(job.item);
        if (commonsCache.has(key)) {
          job.resolve(commonsCache.get(key));
          continue;
        }
        const wait = LOOKUP_SPACING_MS - (Date.now() - lastLookupAt);
        if (wait > 0) await delay(wait);
        lastLookupAt = Date.now();
        const result = await fetchCommonsFallback(job.item);
        commonsCache.set(key, result);
        inflightLookups.delete(key);
        job.resolve(result);
      }
    } finally {
      queueRunning = false;
      if (lookupQueue.length) drainLookupQueue();
    }
  })();
}

function requestCommonsLookup(item) {
  const key = cacheKeyFor(item);
  if (commonsCache.has(key)) return Promise.resolve(commonsCache.get(key));
  if (inflightLookups.has(key)) return inflightLookups.get(key);
  const p = new Promise((resolve) => {
    lookupQueue.push({ item, resolve });
    drainLookupQueue();
  });
  inflightLookups.set(key, p);
  return p;
}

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

function createCascadeImg(sources, alt, idx, onExhausted) {
  if (!sources.length) return null;
  let pos = 0;
  const img = h('img', { src: sources[0], alt: alt || 'Tranh' });
  if (idx !== null) {
    if (idx < 2) img.setAttribute('fetchpriority', 'high');
    else img.setAttribute('loading', 'lazy');
  }
  img.addEventListener('error', () => {
    pos += 1;
    if (pos < sources.length) {
      img.src = sources[pos];
    } else {
      onExhausted(img);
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

  let activeKey = null;
  const failEl = () => h('div', { class: 'queue-lb-fail', text: 'Không tải được ảnh phóng to.' });
  const missingEl = () => h('div', { class: 'queue-lb-fail', text: 'Chưa có ảnh cho tranh này.' });

  const renderLiveIntoLightbox = (item, resolved) => {
    if (!dlg.open || activeKey !== cacheKeyFor(item)) return;
    const url = resolved?.full || resolved?.thumb;
    if (!url) {
      imgHost.replaceChildren(missingEl());
      return;
    }
    const urls = uniqueUrls([url, resolved.thumb]);
    const img = createCascadeImg(urls, item.title || item.key || 'Tranh', null, (el) => {
      el.replaceWith(failEl());
    });
    imgHost.replaceChildren(...kids(img || failEl()));
  };

  const triggerLiveForLightbox = (item, key) => {
    if (commonsCache.has(key)) {
      const hit = commonsCache.get(key);
      if (hit) renderLiveIntoLightbox(item, hit);
      else imgHost.replaceChildren(missingEl());
      return;
    }
    imgHost.replaceChildren(h('div', { class: 'queue-lb-fail', text: 'Đang tìm ảnh tranh trên Wikimedia Commons…' }));
    requestCommonsLookup(item).then((resolved) => {
      renderLiveIntoLightbox(item, resolved);
    });
  };

  closeBtn.addEventListener('click', () => dlg.close());
  dlg.addEventListener('close', () => {
    activeKey = null;
    imgHost.replaceChildren();
  });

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
      const key = cacheKeyFor(item);
      activeKey = key;
      titleEl.textContent = item.title || item.key || 'Xem ảnh';
      subEl.textContent = [item.artist, item.year].filter(Boolean).join(' · ');
      const sources = buildSources(item, { lightbox: true });
      if (!sources.length) {
        dlg.showModal();
        triggerLiveForLightbox(item, key);
        return;
      }
      const img = createCascadeImg(sources, item.title || item.key || 'Tranh', null, (el) => {
        if (!commonsCache.has(key)) {
          triggerLiveForLightbox(item, key);
        } else {
          el.replaceWith(failEl());
        }
      });
      imgHost.replaceChildren(...kids(img || missingEl()));
      dlg.showModal();
    },
    onResolved(key, item, resolved) {
      if (resolved) renderLiveIntoLightbox(item, resolved);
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

function renderCard(item, idx, lightbox, observeLookup) {
  const st = STATUS_META[item.effective_status] || STATUS_META.unstarted;
  const mediaBtn = h('button', {
    type: 'button',
    class: 'qcard-media',
    title: 'Bấm để phóng to ảnh',
    'aria-label': `Phóng to ${item.title || item.key || 'tranh'}`,
    onclick: () => lightbox.open(item),
  });

  const applyResolved = (resolved) => {
    if (!mediaBtn.isConnected || !resolved?.thumb) return;
    const urls = uniqueUrls([resolved.thumb, resolved.full]);
    const liveImg = createCascadeImg(urls, item.title || item.key || 'Tranh', idx, (el) => {
      el.replaceWith(buildPlaceholder(item.title));
    });
    if (liveImg) mediaBtn.replaceChildren(liveImg);
  };

  const sources = buildSources(item, { lightbox: false });
  const key = cacheKeyFor(item);
  const img = createCascadeImg(sources, item.title || item.key || 'Tranh', idx, (el) => {
    el.replaceWith(buildPlaceholder(item.title));
    if (!commonsCache.has(key)) observeLookup(mediaBtn, item, applyResolved);
  });
  if (img) {
    mediaBtn.append(img);
  } else {
    mediaBtn.append(buildPlaceholder(item.title));
    if (!commonsCache.has(key)) observeLookup(mediaBtn, item, applyResolved);
  }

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

  let observer = null;
  let observedTargets = new WeakMap();
  const disconnectObserver = () => {
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    observedTargets = new WeakMap();
  };
  scope.add(disconnectObserver);

  const ensureObserver = () => {
    if (observer || typeof IntersectionObserver === 'undefined') return observer;
    observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const target = entry.target;
        const meta = observedTargets.get(target);
        observer.unobserve(target);
        observedTargets.delete(target);
        if (!meta) continue;
        const key = cacheKeyFor(meta.item);
        requestCommonsLookup(meta.item).then((resolved) => {
          if (resolved) {
            meta.apply(resolved);
            lightbox.onResolved(key, meta.item, resolved);
          }
        });
      }
    }, { rootMargin: '300px' });
    return observer;
  };

  const observeLookup = (el, item, apply) => {
    const io = ensureObserver();
    if (!io) {
      const key = cacheKeyFor(item);
      requestCommonsLookup(item).then((resolved) => {
        if (resolved) {
          apply(resolved);
          lightbox.onResolved(key, item, resolved);
        }
      });
      return;
    }
    observedTargets.set(el, { item, apply });
    io.observe(el);
  };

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
    disconnectObserver();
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
    gridEl.replaceChildren(...visible.map((it, idx) => renderCard(it, idx, lightbox, observeLookup)));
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
