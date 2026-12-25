const form = document.querySelector('#search-form');
const queryInput = document.querySelector('#query');
const suggestList = document.querySelector('#suggest-list');
const catalogToggle = document.querySelector('#catalog-toggle');
const wideToggle = document.querySelector('#wide-toggle');
const readerOnly = document.querySelector('#reader-only');
const turboToggle = document.querySelector('#turbo-toggle');
const resultSort = document.querySelector('#result-sort');
const sourceScope = document.querySelector('#source-scope');
const searchProgress = document.querySelector('#search-progress');
const searchProgressBar = document.querySelector('#search-progress-bar');
const searchProgressLabel = document.querySelector('#search-progress-label');
const searchProgressPercent = document.querySelector('#search-progress-percent');
const searchProgressCount = document.querySelector('#search-progress-count');
const searchProgressDetail = document.querySelector('#search-progress-detail');
const searchCoverage = document.querySelector('#search-coverage');
const aliasRow = document.querySelector('#alias-row');
const resultGrid = document.querySelector('#results');
const sourceList = document.querySelector('#source-list');
const sourceCard = document.querySelector('.source-card');
const statusText = document.querySelector('#status');
const sourceToggle = document.querySelector('#toggle-sources');
const sourceMore = document.querySelector('#source-more');
const explorer = document.querySelector('.explorer');
const discoverPanel = document.querySelector('#discover-panel');

function raiseExplorer() {
  // 一搜索就把结果区提到推荐上方；没搜索时推荐仍在首页主位。
  if (!explorer || !discoverPanel) return;
  discoverPanel.parentNode.insertBefore(explorer, discoverPanel);
  document.body.classList.add('search-active');
}

// 立即绑定，避免 /api/sources 与设置还在初始化时点搜索无反应
if (form) form.addEventListener('submit', event => {
  event.preventDefault();
  if (suggestList) suggestList.hidden = true;
  search(queryInput.value);
});

function showRecentChapter() {
  try {
    const [entry] = JSON.parse(localStorage.getItem('mangjuan:recent') || '[]');
    if (!entry || !/^[a-f0-9]{32}$/.test(entry.id)) return;
    const query = entry.provider === 'local'
      ? new URLSearchParams({ local: entry.id })
      : new URLSearchParams({ source: entry.provider, url: entry.url, title: entry.series });
    const card = document.querySelector('#resume-reading');
    const saved = Number(localStorage.getItem('mangjuan:' + entry.id)) || 0;
    const position = Math.max(0, Math.min(saved, entry.count - 1)) + 1;
    document.querySelector('#resume-title').textContent = entry.series || entry.title;
    document.querySelector('#resume-position').textContent = [entry.series !== entry.title && entry.title,
      entry.count && `第 ${position} / ${entry.count} 页`].filter(Boolean).join(' · ');
    card.href = '/reader?' + query;
    card.hidden = false;
  } catch {
    // Browsers may disable local storage.
  }
}

window.addEventListener('pageshow', showRecentChapter);

const kinds = { comic: '漫画', novel: '小说', classic: '公版文学', unknown: '漫画或小说' };
const languages = { zh: '简中', hant: '繁中', ja: '日文', en: '英文', ko: '韩文', es: '西语',
  fr: '法语', de: '德语', it: '意大利语', id: '印尼语', th: '泰语', pt: '葡语', ru: '俄语', vi: '越南语', multi: '多语' };
const access = {
  start: '原站首章入口', preview: '官方试读', work: '原站作品页', public: '公版全文', catalog: '作品资料', original: '公开网文原作', local: '已保存', posted: '平台投稿',
};
const recommended = ['days', 'dex', 'dongman', 'sf', 'tonari', 'kaku', 'jump', 'webtoon'];
const sources = {};
const sourceStates = new Map();
let items = [];
let filter = 'all';
let controller;
let currentQuery = '';
let active = 0;
let finished = 0;
let pending = false;
let startedAt = 0;
let networkProxy = '';
let failedSources = [];
let failedKeys = [];
let lastSearchEnd = null;
let lastOutcome = '';
let preferredMissing = false;
let skippedDown = 0;

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content) node.textContent = content;
  return node;
}

function safeUrl(href) {
  try {
    const url = new URL(href);
    return url.protocol === 'https:' ? url.href : '';
  } catch {
    return '';
  }
}

function safeMediaUrl(href) {
  try {
    const url = new URL(href);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
  } catch {
    return '';
  }
}

function mediaSrc(href) {
  const safe = safeMediaUrl(href);
  return safe ? '/api/image?url=' + encodeURIComponent(safe) : '';
}

// alpha.14：幂等 GET 双层缓存（内存 + sessionStorage）+ 并发去重；独立暴露给 discover.js 复用。
(() => {
  if (window.MjUXCache) return;
  const STORE = 'mangjuan:ux-cache';
  const mem = new Map();
  const inflight = new Map();
  const MAX_ENTRIES = 12;

  function readSession() {
    try { return JSON.parse(sessionStorage.getItem(STORE) || '{}'); }
    catch { return {}; }
  }
  function writeSession(obj) {
    try { sessionStorage.setItem(STORE, JSON.stringify(obj)); } catch { /* 存储不可用 */ }
  }
  function cacheGet(key, ttl) {
    const now = Date.now();
    const m = mem.get(key);
    if (m && now - m.t < ttl) return m.v;
    const s = readSession()[key];
    if (s && now - s.t < ttl) {
      mem.set(key, { t: s.t, v: s.v });
      return s.v;
    }
    return undefined;
  }
  function cacheSet(key, v) {
    const entry = { t: Date.now(), v };
    mem.set(key, entry);
    const s = readSession();
    s[key] = entry;
    const keys = Object.keys(s).slice(-MAX_ENTRIES);
    const trimmed = {};
    for (const k of keys) trimmed[k] = s[k];
    writeSession(trimmed);
  }
  async function getJSON(url, opts = {}) {
    const ttl = Number.isFinite(opts.ttl) ? opts.ttl : 60_000;
    const cached = cacheGet(url, ttl);
    if (cached !== undefined) return cached;
    if (inflight.has(url)) return inflight.get(url);
    const p = fetch(url, { cache: opts.cache || 'no-store', headers: opts.headers })
      .then(async response => {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const v = await response.json();
        cacheSet(url, v);
        inflight.delete(url);
        return v;
      })
      .catch(error => { inflight.delete(url); throw error; });
    inflight.set(url, p);
    return p;
  }
  function prefetch(url) {
    if (!url) return;
    try {
      if (document.querySelector(`link[rel="prefetch"][href="${CSS.escape(url)}"]`)) return;
      const link = document.createElement('link');
      link.rel = 'prefetch';
      link.href = url;
      link.as = 'document';
      document.head.append(link);
    } catch { /* 旧浏览器忽略 */ }
  }
  window.MjUXCache = { getJSON, prefetch, invalidate: () => { mem.clear(); inflight.clear(); try { sessionStorage.removeItem(STORE); } catch { /* 忽略 */ } } };
})();

// alpha.14：幂等 GET 走双层缓存；缓存不可用时退回普通 fetch。
async function cachedJSON(url, ttl = 60_000, opts = {}) {
  if (window.MjUXCache) return window.MjUXCache.getJSON(url, { ttl, headers: opts.headers });
  const response = await fetch(url, { cache: 'no-store', headers: opts.headers });
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
}

// alpha.14：非关键初始化放到空闲时段，避免首屏主线程被同步布局/请求阻塞。
function whenIdle(callback, timeout = 1200) {
  const run = () => { try { callback(); } catch { /* 空闲任务失败不影响主流程 */ } };
  if ('requestIdleCallback' in window) window.requestIdleCallback(run, { timeout });
  else window.setTimeout(run, 200);
}

// alpha.14：流式结果期间合并 renderResults，避免每条来源事件都触发一次整杯布局回流。
let resultsRenderQueued = false;
function scheduleRenderResults() {
  if (resultsRenderQueued) return;
  resultsRenderQueued = true;
  requestAnimationFrame(() => {
    resultsRenderQueued = false;
    renderResults();
  });
}

// 封面补抓：很多书源搜索页只给标题和链接，不给封面。
// 看到卡片才抓，最多 6 路并发；900px 预取让滚动时下一屏封面已经就位。
const coverQueue = [];
let coverRunning = 0;
const coverObserver = 'IntersectionObserver' in window
  ? new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        coverObserver.unobserve(entry.target);
        const job = entry.target.__coverJob;
        if (job && !job.item.__coverRequested) {
          job.item.__coverRequested = true;
          coverQueue.push(job);
        }
      }
      pumpCoverQueue();
    }, { rootMargin: '900px 0px' })
  : null;

function paintCover(cover, item, image) {
  const src = mediaSrc(image);
  if (!src) {
    cover.classList.add('empty');
    cover.textContent = (item.title || '漫').trim().slice(0, 1);
    return;
  }
  cover.replaceChildren();
  cover.classList.remove('empty');
  const img = element('img');
  img.src = src;
  img.loading = 'lazy';
  img.alt = '';
  img.addEventListener('error', () => {
    cover.classList.add('empty');
    cover.textContent = (item.title || '漫').trim().slice(0, 1);
  }, { once: true });
  cover.append(img);
}

function applyCover(item, image) {
  item.__coverUrl = image;
  item.image = image;
  const key = `${item.source}:${item.url}`;
  for (const card of resultGrid.querySelectorAll('[data-cover-key]')) {
    if (card.dataset.coverKey === key) paintCover(card.querySelector('.search-cover'), item, image);
  }
}

function pumpCoverQueue() {
  while (coverRunning < 6 && coverQueue.length) {
    const job = coverQueue.shift();
    coverRunning += 1;
    fetch('/api/cover?url=' + encodeURIComponent(job.item.url), { headers: { 'X-Mangjuan': 'reader' } })
      .then(response => response.json())
      .then(data => {
        if (data && data.url) {
          job.item.__coverLoaded = true;
          applyCover(job.item, data.url);
        } else {
          job.item.__coverFailed = true;
        }
      })
      .catch(() => { job.item.__coverFailed = true; })
      .finally(() => {
        coverRunning -= 1;
        setTimeout(pumpCoverQueue, 60);
      });
  }
}

function registerCover(card, item, cover) {
  if (!item.url || item.__coverFailed) return;
  if (item.__coverUrl) {
    paintCover(cover, item, item.__coverUrl);
    return;
  }
  const key = `${item.source}:${item.url}`;
  card.dataset.coverKey = key;
  card.__coverJob = { card, item, cover };
  if (item.__coverLoaded || item.__coverRequested || item.__coverFailed) return;
  if (coverObserver) coverObserver.observe(card);
  else {
    item.__coverRequested = true;
    coverQueue.push(card.__coverJob);
    pumpCoverQueue();
  }
}

function link(label, href, primary = false, local = false) {
  const anchor = element('a', 'action-link' + (primary ? ' primary' : ''), label);
  anchor.href = local ? href : safeUrl(href) || '#';
  if (!local || href.startsWith('/read?')) anchor.target = '_blank';
  anchor.rel = 'noopener noreferrer';
  return anchor;
}

function ratingRow(item) {
  const row = element('div', 'rc-meta search-ratings');
  const ratings = item.ratings || [];
  if (ratings.length) {
    for (const rating of ratings.slice(0, 5)) {
      const chip = element('span', 'rc-score', `${rating.short || rating.source} ${rating.score}`);
      chip.title = `${rating.source} 评分 ${rating.score}`;
      row.append(chip);
    }
  }
  return row;
}

function makeCard(item) {
  const source = sources[item.source] || { name: item.source, lang: 'multi', catalog: 0, confidence: null, preferred: false, proxy: false, deferred: false };
  const card = element('article', 'recommend-card result-card search-card');
  const cover = element('div', 'rc-cover search-cover');
  const titleText = (item.title || '未命名作品').trim();
  const coverUrl = mediaSrc(item.__coverUrl || item.image);
  if (coverUrl) {
    paintCover(cover, item, item.__coverUrl || item.image);
  } else {
    cover.classList.add('empty');
    cover.textContent = titleText.slice(0, 1);
  }
  registerCover(card, item, cover);

  if (!item.title) item.title = titleText;

  const body = element('div', 'rc-body search-body');
  const badges = element('div', 'search-badges');
  const badgeKind = item.kind === 'classic' ? 'novel' : item.kind;
  const sourcePill = element('span', 'source-pill', source.name);
  const rankReasons = item.rank?.reasons;
  if (Array.isArray(rankReasons) && rankReasons.length) {
    sourcePill.title = `排序依据：${rankReasons.join(' · ')}`;
  }
  badges.append(element('span', `badge badge-${badgeKind}`, kinds[item.kind]), sourcePill);
  const confidence = source.confidence?.score;
  if (source.proxy && item.verified === false) {
    const proxy = element('span', 'source-proxy-card', '需代理');
    proxy.title = '该来源位于境外，直连可能超时；可在设置里开启代理';
    badges.append(proxy);
  }
  if (confidence) {
    const score = element('span', 'card-confidence', String(confidence));
    score.title = `来源置信度 ${confidence}/100 · ${source.confidence.evidence || ''}`;
    badges.append(score);
  }
  if (item.source.startsWith('ws-')) {
    const extended = element('span', 'source-new', '新源');
    extended.title = '本轮扩展接入的来源';
    badges.append(extended);
  }
  body.append(badges);

  const title = element('h3', 'rc-title search-title', item.title);
  title.title = item.title;
  body.append(title);
  const ratings = ratingRow(item);
  if (ratings.childElementCount) body.append(ratings);

  const meta = element('div', 'rc-meta search-meta');
  meta.append(element('span', 'search-lang', languages[source.lang] || source.lang));
  if (item.author) meta.append(element('span', 'search-author', item.author));
  if (item.released) meta.append(element('span', 'search-author', item.released));
  body.append(meta);

  if (item.related) body.append(element('p', 'rc-desc search-note', '题名相关 · 请核对作品'));
  const alias = (item.aliases || []).find(name => name !== item.title);
  if (source.catalog && alias) body.append(element('p', 'rc-desc search-note', alias));

  const accessLabel = item.local && item.access !== 'preview' ? '已保存'
    : item.related ? access[item.access]
    : item.verified === false ? '本次未验证到正文'
    : item.verified && ['complete-series', 'full-volume'].includes(item.scope) ? '已核验全文'
    : (item.verified || item.local) && (item.access === 'preview' || item.scope === 'preview') ? '已验证试读'
    : item.full_chapter && item.verified ? '至少一话逐页通过'
    : item.verified ? (item.kind === 'comic' ? '图页抽查通过' : '已验证正文入口')
    : item.official_directory ? '章节目录 · 原站阅读'
    : item.reader ? `${item.access === 'posted' ? '平台投稿' : '内读入口'} · 待验证` : access[item.access];
  body.append(element('p', 'search-access', accessLabel));

  const actions = element('div', 'rc-actions search-actions');
  if (item.download) actions.append(link('下载', item.download));
  if (item.official_directory) {
    const params = new URLSearchParams({ source: item.official_directory, url: item.url, title: item.title, q: currentQuery });
    actions.append(link('查看章节目录 →', '/reader?' + params, true, true));
    actions.append(link('查看原站 ↗', item.url));
  } else if (item.reader) {
    const params = new URLSearchParams(item.local
      ? { local: item.local, q: currentQuery }
      : { source: item.source, url: item.read || item.url, title: item.title, q: currentQuery });
    const label = item.verified === false ? '重试内读 →'
      : item.related && !item.local ? '打开相关作品 →' : item.access === 'preview' || item.scope === 'preview' ? '内读试读 →' : source.contents && !source.deferred
      ? '选择章节 →' : item.access === 'original' ? '打开原作 →' : '立即阅读 →';
    if (item.chapter && item.chapter !== (item.read || item.url)) {
      const direct = new URLSearchParams(params);
      direct.set('url', item.chapter);
      actions.append(link(item.access === 'preview' || item.scope === 'preview' ? '阅读试读 →' : '直接阅读 →', '/reader?' + direct, true, true));
    }
    actions.append(link(label, '/reader?' + params, !item.chapter || item.chapter === (item.read || item.url), true));
    if (item.access === 'original' || item.verified === false) actions.append(link('查看来源 ↗', item.url));
  } else if (!item.related && (item.read || (source.deferred && item.source !== 'estar'))) {
    const label = item.access === 'preview' ? '打开试读 ↗' : '开始阅读 ↗';
    const href = '/read?' + new URLSearchParams({ source: item.source, url: item.url });
    actions.append(item.read ? link(label, item.read, true) : link(label, href, true, true));
  } else {
    actions.append(link(source.catalog ? '查看资料 ↗' : '打开作品 ↗', item.url, !source.catalog));
  }
  const extra = element('div', 'card-extra search-extra');
  if (item.kind === 'comic' && !item.local && !item.related) {
    const mergeLink = element('a', 'mini-link', '跨源聚合 ⇄');
    mergeLink.href = '/merge?' + new URLSearchParams({ title: item.title });
    mergeLink.title = '把多个来源的可读章节拼成完整目录';
    extra.append(mergeLink);
  }
  if (!item.local && item.url) {
    const fav = element('button', 'mini-link fav-btn', '☆ 收藏/书架');
    fav.type = 'button';
    fav.addEventListener('click', () => toggleFavorite(item, fav));
    extra.append(fav);
  }
  if (extra.childElementCount) actions.append(extra);
  body.append(actions);
  card.append(cover, body);
  return card;
}

function empty(title, detail) {
  const box = element('div', 'empty-state');
  box.append(element('div', 'empty-icon', '◈'), element('h3', '', title), element('p', '', detail));
  return box;
}

function typeMatches(item, kind) {
  return kind === 'all' || item.kind === kind || (kind === 'novel' && item.kind === 'classic');
}

function renderResults() {
  if (!currentQuery) {
    resultGrid.replaceChildren(empty('搜索一本想看的书', '输入书名，或点击上方的示例。'));
    return;
  }
  const available = readerOnly.checked ? items.filter(item => item.local || item.verified) : items;
  const normalizedQuery = String(currentQuery || '').toLowerCase().replace(/\s+/g, '');
  const exactTitle = item => {
    const title = String(item.title || '').toLowerCase().replace(/\s+/g, '');
    if (!normalizedQuery) return false;
    if (title === normalizedQuery) return true;
    return (item.aliases || []).some(alias => String(alias || '').toLowerCase().replace(/\s+/g, '') === normalizedQuery);
  };
  const relevance = (a, b) =>
    (Number(exactTitle(b)) - Number(exactTitle(a))) ||
    ((sources[a.source]?.catalog || 0) - (sources[b.source]?.catalog || 0)) || (Number(a.related) - Number(b.related)) ||
    (Boolean(b.local) - Boolean(a.local)) || (Number(Boolean(b.verified)) - Number(Boolean(a.verified))) ||
    (Number(b.reader && b.verified !== false) - Number(a.reader && a.verified !== false)) ||
    (Number(Boolean(sources[b.source]?.preferred)) - Number(Boolean(sources[a.source]?.preferred))) ||
    (b.score - a.score) ||
    (Number(a.access === 'work') - Number(b.access === 'work')) ||
    (Object.keys(sources).indexOf(a.source) - Object.keys(sources).indexOf(b.source));
  const mode = resultSort?.value || 'relevance';
  const comparator = mode === 'confidence'
    ? (a, b) => (sources[b.source]?.confidence?.score || 0) - (sources[a.source]?.confidence?.score || 0) || relevance(a, b)
    : mode === 'source'
      ? (a, b) => (sources[a.source]?.name || a.source).localeCompare(sources[b.source]?.name || b.source, 'zh-CN')
      : mode === 'title'
        ? (a, b) => (a.title || '').localeCompare(b.title || '', 'zh-CN')
        : relevance;
  const ordered = available.filter(item => typeMatches(item, filter)).sort(comparator);
  const counts = ['all', 'comic', 'novel'];
  for (const kind of counts) {
    document.querySelector(`#${kind}-count`).textContent = available.filter(item => typeMatches(item, kind)).length;
  }
  const existing = new Map([...resultGrid.querySelectorAll('[data-work]')].map(card => [card.dataset.work, card]));
  for (const placeholder of resultGrid.querySelectorAll('.empty-state')) placeholder.remove();
  const visible = new Set();
  let nextCard = resultGrid.firstElementChild;
  for (const item of ordered) {
    const key = `${item.source}:${item.url}`;
    visible.add(key);
    let card = existing.get(key);
    const proof = String(item.verified);
    if (card && card.dataset.verified !== proof) {
      const replacement = makeCard(item);
      card.replaceWith(replacement);
      if (nextCard === card) nextCard = replacement;
      card = replacement;
    }
    card ||= makeCard(item);
    card.dataset.work = key;
    card.dataset.verified = proof;
    if (card !== nextCard) resultGrid.insertBefore(card, nextCard);
    nextCard = card.nextElementSibling;
  }
  for (const [key, card] of existing) {
    if (!visible.has(key)) card.remove();
  }
  if (!ordered.length) {
    const netFailed = !pending && lastOutcome === 'network_failed';
    resultGrid.replaceChildren(pending
      ? empty('正在查询各来源…', '结果会随各来源响应逐步出现。')
      : netFailed
        ? empty('来源暂时连不上', failedSources.length
          ? `${failedSources.slice(0, 6).join('、')} 等来源本轮未返回，可稍后重试，或检查代理/网络。`
          : '本轮各来源均未返回，可稍后重试，或检查代理/网络。')
        : empty('没有匹配的作品', readerOnly.checked ? '可关闭「只看已验证」查看目录、试读和待验证入口。'
          : filter === 'all'
            ? `已在 ${active} 个来源里查过「${currentQuery}」。可换日文原名、英文名，或直接粘贴作品页链接。`
            : '试试「全部」查看其他类型。'));
  }
}

function renderSources() {
  const keys = [...new Set([...recommended, ...Object.keys(sources)])]
    .filter(key => sources[key] && (!sources[key].candidate || sources[key].searched))
    .sort((a, b) => Number(sources[b].preferred) - Number(sources[a].preferred)
      || (sources[b].confidence?.score || 0) - (sources[a].confidence?.score || 0)
      || Number(a.startsWith('ws-')) - Number(b.startsWith('ws-')));
  const shown = keys.slice(0, 84);
  sourceList.replaceChildren(...shown.map(key => {
    const source = sources[key];
    const state = sourceStates.get(key);
    const extra = key.startsWith('ws-');
    const score = source.confidence?.score || 0;
    const line = element('div', 'source-line' + (state ? ` ${state.status}` : '') + (extra ? ' extra' : '')
      + (source.preferred ? ' preferred' : ''));
    const label = element('a', 'source-name', extra ? `新源 · ${source.name}` : source.name);
    label.href = source.url;
    label.target = '_blank';
    label.rel = 'noopener noreferrer';
    const suffix = source.reader ? ' · 内读' : source.contents ? ' · 原站目录' : source.catalog ? ' · 资料' : source.index ? ' · 索引' : '';
    line.append(element('span', 'source-dot'), label);
    if (source.proxy) {
      const proxy = element('span', 'source-proxy', '代理');
      proxy.title = '该来源位于境外，直连可能超时；建议在设置里开启代理或 VPN';
      line.append(proxy);
    }
    if (score) {
      const badge = element('span', 'source-confidence', String(score));
      const health = source.health?.samples
        ? ` · 运行 ${Math.round((source.health.success_rate || 0) * 100)}%（${source.health.samples} 次）`
        : '';
      badge.title = `来源置信度 ${score}/100 · ${source.confidence.evidence || ''}${health}`;
      line.append(badge);
    }
    line.append(element('span', 'source-lang', languages[source.lang] + suffix));
    if (state?.detail) {
      line.append(element('span', `source-state source-state-${state.status}`, state.label || state.detail));
      line.append(element('span', 'source-time', state.detail));
      line.title = state.title || state.detail;
    }
    const pin = element('button', 'source-pin', source.preferred ? '★' : '☆');
    pin.type = 'button';
    pin.title = source.preferred ? '取消优先搜索' : '设为优先搜索';
    pin.setAttribute('aria-label', pin.title);
    pin.addEventListener('click', event => {
      event.preventDefault();
      event.stopPropagation();
      togglePreferred(key);
    });
    line.append(pin);
    return line;
  }));
  if (keys.length > shown.length) {
    const rest = element('a', 'source-all-link', `还有 ${keys.length - shown.length} 个来源 · 查看来源页 ↗`);
    rest.href = '/sources';
    sourceList.append(rest);
  }
}

async function togglePreferred(key) {
  const source = sources[key];
  if (!source) return;
  const wanted = !source.preferred;
  try {
    const response = await fetch('/api/sources/preferred', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ id: key, preferred: wanted })
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const preferred = new Set(data.preferred || []);
    for (const [name, row] of Object.entries(sources)) row.preferred = preferred.has(name);
    renderSources();
  } catch (error) {
    statusText.textContent = `常用源保存失败：${error.message}`;
  }
}

function showAliases(aliases = [], corrected = '', translations = {}) {
  aliasRow.replaceChildren();
  const translated = Object.entries(translations || {});
  aliasRow.hidden = !aliases.length && !corrected && !translated.length;
  if (aliasRow.hidden) return;
  aliasRow.append(element('span', '', '也搜了：'));
  if (corrected) {
    aliasRow.append(element('span', 'alias-label', '纠错'));
    const fixed = element('button', 'alias-chip', corrected);
    fixed.type = 'button';
    fixed.addEventListener('click', () => search(corrected));
    aliasRow.append(fixed);
  }
  for (const name of new Set(aliases)) {
    if (!name || name === currentQuery) continue;
    const button = element('button', 'alias-chip', name);
    button.type = 'button';
    button.addEventListener('click', () => search(name));
    aliasRow.append(button);
  }
  for (const [language, name] of translated) {
    if (!name || name === currentQuery) continue;
    aliasRow.append(element('span', 'alias-label', `译名 ${language}`));
    const button = element('button', 'alias-chip', name);
    button.type = 'button';
    button.addEventListener('click', () => search(name));
    aliasRow.append(button);
  }
}

function renderNetworkTip() {
  const tip = document.querySelector('#network-tip');
  if (!tip) return;
  const names = [...new Set(failedSources)].slice(0, 5);
  if (!names.length) {
    tip.hidden = true;
    tip.replaceChildren();
    return;
  }
  const title = element('strong', '', networkProxy ? '代理已启用，但仍有站点失败' : '部分站点可能需要 VPN / 代理');
  const detail = element('span', '',
    `${failedSources.length} 个来源连接失败：${names.join('、')}${failedSources.length > names.length ? ' 等' : ''}。`);
  detail.append(document.createTextNode(networkProxy
    ? '当前代理仍不通，可能是节点被站点拦截；可以换节点后重试。'
    : '境外漫画站从国内直连常会超时，可先一键扫描本机代理，或去设置里填写代理地址。'));
  const actions = element('div', 'network-tip-actions');
  if (!networkProxy) {
    const auto = element('button', 'network-tip-link', '一键检测代理');
    auto.type = 'button';
    auto.addEventListener('click', async () => {
      auto.disabled = true;
      auto.textContent = '检测中…';
      try {
        const response = await fetch('/api/network', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
          body: JSON.stringify({ auto: true }),
        });
        const data = await response.json();
        if (data.proxy) {
          networkProxy = data.proxy;
          auto.textContent = '代理已启用';
          renderNetworkTip();
        } else {
          auto.textContent = '没有找到本机代理';
          auto.disabled = false;
        }
      } catch {
        auto.textContent = '检测失败';
        auto.disabled = false;
      }
    });
    actions.append(auto);
  }
  const link = element('a', 'network-tip-link', '去设置代理 →');
  link.href = '/settings#network';
  actions.append(link);
  tip.replaceChildren(title, detail, actions);
  tip.hidden = false;
}

const sourceStateLabels = {
  loading: '查询中',
  ok: '有结果',
  empty: '搜索不到作品',
  timeout: '网络未响应',
  error: '网络解析失败',
  skipped: '语种不匹配',
  deferred: '低置信延后',
};

function sourceStateCounts() {
  const counts = { loading: 0, ok: 0, empty: 0, timeout: 0, error: 0, skipped: 0, deferred: 0 };
  for (const state of sourceStates.values()) {
    if (counts[state.status] !== undefined) counts[state.status] += 1;
  }
  return counts;
}

function updateSearchProgress(stage, detail) {
  const counts = sourceStateCounts();
  const done = counts.ok + counts.empty + counts.timeout + counts.error + counts.skipped + counts.deferred;
  const percent = active ? Math.min(100, Math.round((done / active) * 100)) : 0;
  if (searchProgressBar) searchProgressBar.style.width = `${stage === 'done' ? 100 : Math.min(97, Math.max(4, percent))}%`;
  if (searchProgressPercent) searchProgressPercent.textContent = `${stage === 'done' ? 100 : percent}%`;
  if (searchProgressCount) searchProgressCount.textContent = `${items.length} 条结果`;
  if (searchProgressLabel) searchProgressLabel.textContent = stage === 'done'
    ? '扫描完成' : stage === 'start' ? `开始扫描 ${active} 个来源${skippedDown ? ` · 跳过 ${skippedDown} 个连续失败源` : ''}` : `已扫描 ${done} / ${active} 个来源`;
  if (searchProgressDetail) {
    const parts = [`${sourceStateLabels.ok} ${counts.ok}`, `${sourceStateLabels.empty} ${counts.empty}`,
      `${sourceStateLabels.timeout} ${counts.timeout}`, `${sourceStateLabels.error} ${counts.error}`,
      `${sourceStateLabels.skipped} ${counts.skipped}`, `${sourceStateLabels.deferred} ${counts.deferred}`];
    searchProgressDetail.textContent = detail || parts.join(' · ');
  }
}

function renderCoverage() {
  if (!searchCoverage) return;
  if (!sourceStates.size) {
    searchCoverage.hidden = true;
    searchCoverage.replaceChildren();
    return;
  }
  const counts = sourceStateCounts();
  const total = sourceStates.size;
  const allSources = total + skippedDown;
  const head = element('div', 'coverage-head');
  head.append(element('strong', '', skippedDown ? `覆盖 ${total} / ${allSources} 个来源` : `覆盖 ${total} 个来源`));
  head.append(element('small', '', lastSearchEnd
    ? `${items.length} 条结果 · ${lastSearchEnd.verified || 0} 条已验证入口 · ${lastSearchEnd.elapsed || 0} 秒`
    : '本轮查询结果'));
  const chips = element('div', 'coverage-chips');
  const definitions = [
    ['ok', '有结果', 'coverage-ok'],
    ['empty', '搜索不到作品', 'coverage-empty'],
    ['timeout', '网络未响应', 'coverage-timeout'],
    ['error', '网络解析失败', 'coverage-error'],
    ['skipped', '语种不匹配', 'coverage-skipped'],
  ];
  if (skippedDown) definitions.push(['paused', '连续失败暂停', 'coverage-skipped']);
  for (const [key, label, className] of definitions) {
    const chip = element('span', `coverage-chip ${className}`, `${label} ${key === 'paused' ? skippedDown : counts[key]}`);
    chip.title = key === 'empty' ? '站点已响应，但没有匹配作品；可换译名或稍后重试'
      : key === 'timeout' ? '请求超过本轮时间预算，通常是网络或代理问题'
        : key === 'error' ? '站点拒绝、超时或返回了无法解析的页面'
          : key === 'paused' ? '连续 3 轮以上失败，已暂停宽搜；6 小时后自动重试，也可到来源页单独测试'
            : key === 'skipped' ? '该来源语种与当前查询不匹配，已跳过' : '该来源返回了作品';
    chips.append(chip);
  }
  searchCoverage.replaceChildren(head, chips);
  searchCoverage.hidden = false;
}

function handleEvent(event) {
  if (event.type === 'start') {
    active = event.sources.length;
    skippedDown = event.skipped || 0;
    preferredMissing = !!event.preferred_missing;
    failedSources = [];
    failedKeys = [];
    lastSearchEnd = null;
    lastOutcome = '';
    networkProxy = event.proxy ? 'auto' : '';
    if (searchProgress) searchProgress.hidden = false;
    if (searchCoverage) searchCoverage.hidden = true;
    if (searchProgressBar) searchProgressBar.style.width = '4%';
    renderNetworkTip();
    for (const key of event.sources) sourceStates.set(key, { status: 'loading', detail: '…', label: '查询中' });
    showAliases(event.aliases, event.corrected, event.translations);
    updateSearchProgress('start');
    statusText.textContent = event.preferred_missing
      ? '优先来源为空 · 请到来源页把常用站标成 ★ 优先'
      : event.priority
      ? `优先查询 ${event.priority} 个常用/高置信源 · 共 ${active} 个${skippedDown ? ` · 跳过 ${skippedDown} 个连续失败源` : ''}`
      : `${active} 个来源查询中${skippedDown ? ` · 跳过 ${skippedDown} 个连续失败源` : ''}`;
  } else if (event.type === 'source') {
    // 3.9.36：超时补搜会对同一来源再发一次事件，别把它算成“多查了一个来源”。
    if (!sourceStates.has(event.source)) finished += 1;
    const status = event.status || (event.timeout ? 'timeout' : event.error ? 'error' : event.skipped ? 'skipped' : 'empty');
    const sourceItems = Array.isArray(event.items) ? event.items : [];
    const count = sourceItems.length;
    const detail = status === 'ok' ? `${count} 条` : status === 'empty' ? '0 条' : sourceStateLabels[status] || '—';
    sourceStates.set(event.source, {
      status, detail, label: sourceStateLabels[status] || '—',
      title: event.error || (status === 'timeout' ? '本轮时间内未返回' : `${event.ms || 0} ms`),
    });
    if ((status === 'error' || status === 'timeout') && !failedKeys.includes(event.source)) {
      failedSources.push((sources[event.source] || {}).name || event.source);
      failedKeys.push(event.source);
    }
    if (sourceItems.length) items.push(...sourceItems);
    updateSearchProgress('run');
    statusText.textContent = `${finished}/${active} 个来源 · ${items.length} 条${finished === active ? ' · 正在抽查阅读入口' : ''}`;
    scheduleRenderResults();
  } else if (event.type === 'reading') {
    const item = items.find(row => row.source === event.source && row.url === event.url);
    if (item) {
      item.verified = event.verified;
      item.chapter = event.chapter;
      item.scope = event.scope;
      scheduleRenderResults();
    }
  } else if (event.type === 'end') {
    pending = false;
    const counts = sourceStateCounts();
    const failures = counts.error + counts.timeout;
    const elapsed = ((performance.now() - startedAt) / 1000).toFixed(1);
    const verified = items.filter(item => item.local || item.verified);
    const previews = verified.filter(item => item.access === 'preview' || item.scope === 'preview').length;
    const extended = new Set(items.filter(item => item.source.startsWith('ws-')).map(item => item.source)).size;
    lastSearchEnd = { verified: verified.length, elapsed };
    lastOutcome = event.outcome || lastOutcome;
    updateSearchProgress('done');
    setTimeout(() => { if (searchProgress) searchProgress.hidden = true; }, 1100);
    const queryNote = document.querySelector('#search-query');
    if (queryNote) queryNote.textContent = `${items.length} 条 · ${verified.length} 已验证 · ${active}${skippedDown ? `/${active + skippedDown}` : ''} 源${skippedDown ? ` · 跳过 ${skippedDown}` : ''} · ${elapsed}s`;
    if (!items.length && document.querySelector('#results-heading')) {
      document.querySelector('#results-heading').textContent = `「${currentQuery}」 · 暂无结果`;
    }
    statusText.textContent = `${items.length} 条结果 · ${verified.length - previews} 条正文入口 · ${previews} 条试读`
      + ` · ${sourceStateLabels.empty} ${counts.empty} · ${sourceStateLabels.timeout} ${counts.timeout} · ${sourceStateLabels.error} ${counts.error}`
      + (extended ? ` · 新源命中 ${extended}` : '')
      + ` · ${elapsed} 秒`;
    if (preferredMissing) {
      statusText.textContent = '优先来源为空 · 到来源页把常用站标成 ★ 优先后即可只搜这些站';
      if (queryNote) queryNote.textContent = '范围：优先来源 · 0 个站点被选中';
    }
    renderCoverage();
    renderResults();
    saveSearchState();
    renderNetworkTip();
    document.dispatchEvent(new CustomEvent('mj-search-end'));
  }
  renderSources();
}

const RECENT_KEY = 'mangjuan:queries';
function recentQueries() {
  try {
    const list = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    return Array.isArray(list) ? list.filter(item => typeof item === 'string' && item) : [];
  } catch {
    return [];
  }
}

function renderRecent() {
  const row = document.getElementById('recent-row');
  if (!row) return;
  const list = recentQueries();
  row.textContent = '';
  row.hidden = !list.length;
  if (!list.length) return;
  const label = document.createElement('span');
  label.textContent = '最近';
  row.append(label);
  for (const query of list) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = query;
    button.addEventListener('click', () => search(query));
    row.append(button);
  }
}

function rememberQuery(query) {
  if (!query || /^https?:\/\//i.test(query)) return;
  const list = [query, ...recentQueries().filter(item => item !== query)].slice(0, 6);
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(list));
  } catch {
    return;
  }
  renderRecent();
}

// ---- 返回保态：把搜索结果存进 sessionStorage，从阅读器返回时直接恢复，不重搜 ----
const STATE_KEY = 'mangjuan:search-state';
function saveSearchState() {
  try {
    if (!currentQuery) return;
    sessionStorage.setItem(STATE_KEY, JSON.stringify({
      q: currentQuery, items, filter, readerOnly: readerOnly.checked,
      wide: wideToggle?.checked, catalog: catalogToggle.checked, scope: sourceScope?.value || 'all',
      states: [...sourceStates.entries()], pending: pending,
      scrollY: Math.round(window.scrollY || 0), ts: Date.now(),
    }));
  } catch { /* 存储满了就算了 */ }
}
function restoreSearchState(query) {
  try {
    const raw = sessionStorage.getItem(STATE_KEY);
    if (!raw) return false;
    const state = JSON.parse(raw);
    // alpha.14：返回首页时即使 URL 没带 q 也沿用缓存关键词恢复结果。
    if (!query) query = state.q;
    if (state.q !== query || !Array.isArray(state.items) || !state.items.length) return false;
    if (Date.now() - state.ts > 30 * 60 * 1000) return false;  // 半小时过期
    currentQuery = state.q;
    items = state.items;
    filter = state.filter || 'all';
    readerOnly.checked = !!state.readerOnly;
    if (wideToggle) wideToggle.checked = !!state.wide;
    if (sourceScope) sourceScope.value = state.scope === 'preferred' ? 'preferred' : 'all';
    catalogToggle.checked = !!state.catalog;
    queryInput.value = state.q;
    sourceStates.clear();
    for (const [key, value] of state.states || []) sourceStates.set(key, value);
    active = sourceStates.size;
    finished = active;
    pending = false;
    statusText.textContent = `${items.length} 条结果（已恢复，未重新搜索）`;
    renderResults();
    renderSources();
    const restoreY = Number(state.scrollY) || 0;
    if (restoreY) requestAnimationFrame(() => window.scrollTo(0, restoreY));
    return true;
  } catch {
    return false;
  }
}
window.addEventListener('pagehide', saveSearchState);
window.addEventListener('beforeunload', saveSearchState);

// ---- 我的面板：续读 / 收藏 / 最近搜索 / 统计 ----
async function loadMe() {
  const panel = document.querySelector('#me-panel');
  if (!panel) return;
  try {
    const data = await cachedJSON('/api/me', 60_000);
    if (!data) return;
    const stats = data.stats || {};
    document.querySelector('#me-stats').textContent =
      `搜索 ${stats.searches || 0} · 阅读 ${stats.reads || 0} · 收藏 ${stats.favorite_count || 0}`;
    const cont = document.querySelector('#me-continue');
    cont.replaceChildren(...(data.continue || []).slice(0, 6).map(row => {
      const a = element('a', 'me-item');
      const params = new URLSearchParams({ source: row.provider, url: row.url, title: row.series || row.title });
      a.href = '/reader?' + params;
      a.append(element('strong', '', row.series || row.title),
        element('small', '', `${row.title || ''} · 第 ${(row.page || 0) + 1}/${row.count || '?'} 页`));
      return a;
    }));
    if (!cont.childElementCount) cont.append(element('span', 'me-empty', '还没有阅读记录'));
    const fav = document.querySelector('#me-favorites');
    fav.replaceChildren(...(data.favorites || []).slice(0, 6).map(row => {
      const a = element('a', 'me-item');
      a.href = '/reader?' + new URLSearchParams({ source: row.provider, url: row.url, title: row.title });
      a.append(element('strong', '', row.title));
      return a;
    }));
    if (!fav.childElementCount) fav.append(element('span', 'me-empty', '还没有收藏'));
    const hist = document.querySelector('#me-history');
    hist.replaceChildren(...(data.history || []).slice(0, 8).map(query => {
      const button = element('button', 'me-chip', query);
      button.type = 'button';
      button.addEventListener('click', () => search(query));
      return button;
    }));
    if (!hist.childElementCount) hist.append(element('span', 'me-empty', '还没有搜索'));
    panel.hidden = false;
  } catch { /* 个人数据不可用时静默 */ }
}

async function toggleFavorite(item, button) {
  try {
    const response = await fetch('/api/favorites', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ title: item.title, url: item.url, provider: item.source, image: item.image, kind: item.kind }),
    });
    const data = await response.json();
    if (data.ok) {
      button.textContent = data.favorited ? '★ 已收藏' : '☆ 收藏';
      button.classList.toggle('active', data.favorited);
      document.dispatchEvent(new CustomEvent('mj-favorite', { detail: { favorited: data.favorited } }));
    }
  } catch { /* 忽略 */ }
}

async function search(query) {
  currentQuery = query.trim();
  if (!currentQuery) return;
  window.__mjSearchStarted = true;
  if (suggestList) suggestList.hidden = true;
  rememberQuery(currentQuery);
  raiseExplorer();
  failedSources = [];
  renderNetworkTip();
  if (/^https?:\/\//i.test(currentQuery)) {
    let target = currentQuery;
    try {
      const original = new URL(target);
      original.protocol = 'https:';
      original.hash = '';
      if (['www.dm5.com', 'www.manhuaren.com'].includes(original.hostname)) original.searchParams.delete('from');
      target = original.href;
    } catch {
      // The reader reports unsupported or malformed addresses.
    }
    location.assign('/reader?' + new URLSearchParams({ url: target }));
    return;
  }
  queryInput.value = currentQuery;
  const resultHeading = document.querySelector('#results-heading');
  const searchQueryNote = document.querySelector('#search-query');
  if (resultHeading) resultHeading.textContent = `「${currentQuery}」`;
  if (searchQueryNote) searchQueryNote.textContent = '正在查询各来源，结果会按置信度和可读性排序';
  window.dispatchEvent(new CustomEvent('mj-search-start', { detail: currentQuery }));
  controller?.abort();
  const request = new AbortController();
  controller = request;
  const page = new URL(location.href);
  page.searchParams.set('q', currentQuery);
  if (catalogToggle.checked) page.searchParams.set('catalog', '1');
  else page.searchParams.delete('catalog');
  history.replaceState(null, '', page);
  startedAt = performance.now();
  sourceStates.clear();
  showAliases([]);
  items = [];
  active = 0;
  skippedDown = 0;
  finished = 0;
  pending = true;
  statusText.textContent = '正在连接来源…';
  // 先给用户一个即时反馈：书名纠错和机器译名会在来源开始返回前完成。
  if (searchProgressLabel) searchProgressLabel.textContent = '正在解析书名 / 纠错 / 译名…';
  if (searchProgressPercent) searchProgressPercent.textContent = '·';
  if (searchProgressCount) searchProgressCount.textContent = '等待来源响应';
  if (searchProgressDetail) searchProgressDetail.textContent = '智能检索会先确认同一作品的中外文写法';
  if (document.querySelector('#search-progress')) document.querySelector('#search-progress').hidden = false;
  renderResults();
  renderSources();

  try {
    const params = new URLSearchParams({ q: currentQuery, catalog: catalogToggle.checked ? '1' : '0', verify: '1' });
    params.set('wide', wideToggle?.checked ? '1' : '0');
    if (wideToggle?.checked) window.MjAchievements?.record?.('wide_search');
    if (sourceScope?.value === 'preferred') params.set('preferred', '1');
    if (turboToggle?.checked) params.set('turbo', '1');
    const response = await fetch('/api/search?' + params, { signal: request.signal });
    if (!response.ok) throw new Error((await response.json()).error || `HTTP ${response.status}`);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done || request.signal.aborted) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) if (line) handleEvent(JSON.parse(line));
    }
    if (!request.signal.aborted && pending) throw new Error('检索连接提前关闭');
  } catch (error) {
    if (request.signal.aborted) return;
    pending = false;
    statusText.textContent = '搜索请求失败';
    if (items.length) renderResults();
    else resultGrid.replaceChildren(empty('搜索请求失败', error.message));
  }
}

function setSourceFold(folded) {
  sourceCard.classList.toggle('folded', folded);
  sourceMore.replaceChildren(document.createTextNode(folded ? '查看全部来源 ' : '收起来源 '), element('span', '', '↓'));
  sourceToggle.setAttribute('aria-expanded', String(!folded));
  sourceMore.setAttribute('aria-expanded', String(!folded));
}

async function loadCoverage() {
  try {
    const response = await cachedJSON('/api/coverage', 5 * 60_000);
    const { verified_body_titles: titles, complete_coverage: coverage, fixed_title_coverage: baseline } = response;
    const count = value => (value || 0).toLocaleString('zh-CN');
    const results = document.querySelector('#coverage-counts');
    const full = (kind, label) => {
      const entry = baseline?.[kind] || coverage?.[kind];
      const percent = entry?.verified_percent?.toLocaleString('zh-CN', { maximumFractionDigits: 4 });
      return `${label} ${count(entry?.verified_complete)} / ${count(entry?.titles ?? entry?.catalog_records)}`
        + (percent === undefined ? '' : `（${percent}%）`);
    };
    results.replaceChildren(
      document.createTextNode(`至少一话／一章正文 · 漫画 ${count(titles.comic)} · 小说 ${count(titles.novel)}`),
      element('br'), document.createTextNode(baseline?.comic ? '固定书目覆盖' : '已登记书目覆盖'),
      element('br'), document.createTextNode(full('comic', '整部漫画')),
      element('br'), document.createTextNode(full('novel', '出版小说整卷')),
    );
    document.querySelector('#coverage-count').hidden = false;
  } catch {
    // Search can run while the last audit report is unavailable.
  }
}

function applyPersonal(personal) {
  const data = personal || {};
  document.documentElement.dataset.accent = data.accent || 'mint';
  document.documentElement.dataset.density = data.density || 'comfortable';
  document.documentElement.dataset.mjFont = data.font || 'sans';
  try { localStorage.setItem('mangjuan:app-font', data.font || 'sans'); } catch { /* 忽略本地存储不可用 */ }
  document.documentElement.style.setProperty('--glass-strength', String(data.glass ?? 72));
  try { window.MjAppearance?.fromPersonal?.(data); } catch { /* 外观增强模块不可用时保留基础主题 */ }
  const tags = (data.tags || []).slice(0, 6);
  const strip = document.querySelector('#profile-strip');
  const row = document.querySelector('#profile-tags');
  if (!strip || !row) return;
  if (!tags.length) { strip.hidden = true; return; }
  strip.hidden = false;
  row.replaceChildren(...tags.map(tag => {
    const chip = element('button', 'profile-tag', tag);
    chip.type = 'button';
    chip.addEventListener('click', () => window.dispatchEvent(new CustomEvent('mj-recommend-tag', { detail: tag })));
    return chip;
  }));
}

async function initialize() {
  renderResults();  try {
    const data = await cachedJSON('/api/sources', 5 * 60_000);
    Object.assign(sources, data);
  } catch (error) {
    resultGrid.replaceChildren(empty('本地服务连接失败', error.message));
    return;
  }
  const total = Object.values(sources).filter(source => !source.candidate || source.searched).length;
  document.querySelector('#source-total').textContent = total;
  const readerCount = Object.values(sources).filter(source => source.reader).length;
  document.querySelector('#reader-total').textContent = readerCount;
  const extraIds = Object.keys(sources).filter(key => key.startsWith('ws-'));
  const extraReader = extraIds.filter(key => sources[key].reader).length;
  const extraNote = document.querySelector('#source-extra');
  if (extraNote) {
    extraNote.textContent = extraIds.length ? `扩展来源 ${extraIds.length} 个 · 其中 ${extraReader} 个可内读` : '';
    extraNote.hidden = !extraIds.length;
  }
  document.querySelector('#all-count').textContent = '—';
  statusText.textContent = `${total} 个来源`;
  sourceMore.classList.toggle('visible', total > 8);
  setSourceFold(true);
  renderSources();
  whenIdle(loadCoverage);

  const params = new URLSearchParams(location.search);
  // alpha.16：返回保态先于设置/个性化请求恢复，避免慢接口拖住上次搜索结果与关键词。
  const startQuery = params.get('q');
  const restored = restoreSearchState(startQuery);
  if (restored) {
    raiseExplorer();
    const page = new URL(location.href);
    if (startQuery) page.searchParams.set('q', startQuery);
    else page.searchParams.set('q', currentQuery);
    history.replaceState(null, '', page);
  }
  catalogToggle.checked = params.get('catalog') === '1';
  try {
    const saved = await cachedJSON('/api/settings', 60_000, { headers: { 'X-Mangjuan': 'reader' } });
    if (wideToggle && saved.search && saved.search.wide !== false) wideToggle.checked = true;
    networkProxy = (saved.network && saved.network.proxy) || '';
    applyPersonal(saved.personal);
  } catch { /* 设置读不到就按默认开启候选源 */ }
  if (wideToggle && params.get('wide') !== '0') wideToggle.checked = true;
  catalogToggle.addEventListener('change', () => { if (currentQuery) search(currentQuery); });
  if (wideToggle) wideToggle.addEventListener('change', () => { if (currentQuery) search(currentQuery); });
  if (turboToggle) turboToggle.addEventListener('change', () => { if (currentQuery) search(currentQuery); });
  if (sourceScope) sourceScope.addEventListener('change', () => { if (currentQuery) search(currentQuery); });
  if (resultSort) resultSort.addEventListener('change', renderResults);
  renderRecent();
  whenIdle(loadMe);
  readerOnly.addEventListener('change', renderResults);
  document.querySelectorAll('[data-query]').forEach(button =>
    button.addEventListener('click', () => search(button.dataset.query)));
  document.querySelectorAll('[data-filter]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.filter === filter));
    button.addEventListener('click', () => {
      filter = button.dataset.filter;
      document.querySelectorAll('[data-filter]').forEach(option => {
        const selected = option.dataset.filter === filter;
        option.classList.toggle('active', selected);
        option.setAttribute('aria-pressed', String(selected));
      });
      renderResults();
    });
  });
  [sourceToggle, sourceMore].forEach(button => button.addEventListener('click', () =>
    setSourceFold(!sourceCard.classList.contains('folded'))));
  if (!restored && startQuery) {
    search(startQuery);
  }
}

// 网页端也享受"热更新"：服务端资源一改，前端提示刷新，不必重装 App。
// App 版本提醒：清单来自 /api/app-update；下载由原生桥执行，进度回传到这张卡片。
function watchAppUpdate() {
  if (window.__mjAppUpdateWatch) return;
  window.__mjAppUpdateWatch = true;
  const panel = document.getElementById('app-update');
  if (!panel) return;
  const nameNode = document.getElementById('app-update-name');
  const noteNode = document.getElementById('app-update-note');
  const track = document.getElementById('app-update-track');
  const bar = document.getElementById('app-update-bar');
  const percentNode = document.getElementById('app-update-percent');
  const installButton = document.getElementById('app-update-install');
  const laterButton = document.getElementById('app-update-later');
  let remote = null;
  let dismissed = '';
  try { dismissed = localStorage.getItem('mj-app-update-dismissed') || ''; } catch { /* 忽略无存储环境 */ }

  // 引擎在拉不到 GitHub main 清单时会回退内置清单；此时不能只显示“已是最新”，
  // 否则无代理的模拟器/受限网络用户会误以为更新检查成功。仅在确认远端不可达或
  // 清单非法时展示一条降级说明；remote_stale（远端可达但版本不更新）不提示。
  const renderCheckNotice = data => {
    const check = data && data.updateCheck;
    const degraded = !!(check && check.fallback
      && (check.reason === 'remote_unreachable' || check.reason === 'manifest_invalid'));
    let note = document.getElementById('app-update-check');
    if (!degraded) {
      if (note) note.remove();
      return;
    }
    if (!note) {
      note = document.createElement('p');
      note.id = 'app-update-check';
      note.className = 'app-update-check';
      note.setAttribute('role', 'status');
      panel.insertAdjacentElement('afterend', note);
    }
    note.textContent = '未能连接更新服务器，当前仅显示内置版本信息。无代理的模拟器或受限网络可能无法访问 GitHub，请检查网络或代理后重试。';
  };

  const currentCode = () => {
    try {
      if (window.MjUpdate && typeof window.MjUpdate.getVersion === 'function') {
        return Number(window.MjUpdate.getVersion()) || 0;
      }
    } catch { /* 桥不可用时退回页面版本 */ }
    const meta = document.querySelector('meta[name="mj-version"]');
    return Number((meta && meta.content || '').split('.').reduce((sum, part, index) =>
      sum + (Number(part) || 0) * Math.pow(10, 2 - index), 0));
  };

  const showRemote = data => {
    remote = data;
    const code = Number(data.versionCode) || 0;
    if (!code || !data.apkUrl) return;
    if (code <= currentCode()) return;
    if (dismissed === String(code)) return;
    if (nameNode) nameNode.textContent = `漫卷 ${data.versionName || code} 已发布`;
    if (noteNode) noteNode.textContent = String(data.changelog || '有新的功能与修复，下载后即可使用。')
      .replace(/\s+/g, ' ').slice(0, 180);
    panel.hidden = false;
    document.body.classList.add('has-update');
    let pill = document.querySelector('.topbar-update');
    if (!pill) {
      pill = document.createElement('a');
      pill.className = 'topbar-update';
      pill.href = '#app-update';
      pill.innerHTML = '<i></i>新版本';
      pill.addEventListener('click', event => {
        event.preventDefault();
        panel.hidden = false;
        panel.scrollIntoView({ behavior: 'smooth', block: 'center' });
      });
      document.querySelector('.topbar-right')?.prepend(pill);
    }
  };

  const check = async () => {
    try {
      const data = await cachedJSON('/api/app-update', 5 * 60_000);
      renderCheckNotice(data);
      showRemote(data);
    } catch { /* 离线时保留上一次提醒 */ }
  };

  installButton?.addEventListener('click', () => {
    if (!remote || !remote.apkUrl) return;
    if (installButton.classList.contains('busy')) return;
    installButton.classList.add('busy');
    installButton.textContent = '准备下载…';
    if (track) track.hidden = false;
    panel.classList.add('downloading');
    try {
      if (window.MjUpdate && typeof window.MjUpdate.downloadUpdate === 'function') {
        window.MjUpdate.downloadUpdate(remote.apkUrl, remote.versionName || '');
      } else {
        window.open(remote.apkUrl, '_blank', 'noopener');
        installButton.textContent = '已打开下载';
      }
    } catch {
      installButton.classList.remove('busy');
      installButton.textContent = '重新下载';
      if (noteNode) noteNode.textContent = '下载未能开始，可点击「重新下载」重试；无代理环境可能无法访问 GitHub。';
    }
  });

  laterButton?.addEventListener('click', () => {
    if (remote) {
      try { localStorage.setItem('mj-app-update-dismissed', String(remote.versionCode || '')); } catch { /* 忽略 */ }
    }
    panel.hidden = true;
  });

  window.addEventListener('mj-update-progress', event => {
    const detail = event.detail || {};
    const percent = Math.max(0, Math.min(100, Number(detail.percent) || 0));
    const status = detail.status || '下载中';
    panel.hidden = false;
    if (track) track.hidden = false;
    if (bar) bar.style.width = `${percent}%`;
    if (percentNode) percentNode.textContent = status === '安装中' ? '安装中' : `${percent}%`;
    if (noteNode && detail.message) noteNode.textContent = detail.message;
    if (status === '失败') {
      panel.classList.remove('downloading');
      panel.classList.add('failed');
      installButton?.classList.remove('busy');
      if (installButton) installButton.textContent = '重新下载';
      if (noteNode && !detail.message) noteNode.textContent = '下载失败，可点击「重新下载」重试；无代理环境可能无法访问 GitHub，请检查网络或代理。';
    } else if (status === '安装中') {
      panel.classList.remove('downloading');
      installButton?.classList.add('busy');
      if (installButton) installButton.textContent = '正在安装…';
    } else {
      panel.classList.add('downloading');
      installButton?.classList.add('busy');
      if (installButton) installButton.textContent = `下载中 ${percent}%`;
    }
  });

  check();
  setInterval(check, 15 * 60 * 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
}

initialize();
watchAppUpdate();


