const params = new URLSearchParams(location.search);
const fromSearch = params.get('q');
const url = params.get('url');
const localId = params.get('local');
const $ = id => document.getElementById(id);
const viewer = $('viewer');
const pages = $('pages');
const prose = $('prose');
const status = $('status');
const languages = { zh: '简中', 'zh-hk': '繁中', hant: '繁中', en: '英文', ja: '日文', ko: '韩文', es: '西语',
  fr: '法语', de: '德语', it: '意大利语', id: '印尼语', th: '泰语', pt: '葡语', ru: '俄语', vi: '越南语' };
const translationLabels = { ja: ['日译中', '日语译文'], en: ['英译中', '英语译文'], ko: ['韩译中', '韩语译文'], auto: ['漫画翻译', '自动识别译文'] };
const orderedDirectories = new Set(['zaimanhua', 'dongmanla', 'wmanhua', 'wmh1234', 'manwa', 'saizensen', 'baozi', 'kaku', 'kakupublished']);
const directoryPageSize = 100;
let chapter;
let sources = {};
let currentPage = 0;
let progressClock = Date.now();
let readerEventSent = false;
let restoreUntil = 0;
let scrollFrame = 0;
let statusTimer;
let points = [];
let picking = false;
let selection;
let selectedLine = -1;
let translationPage = 0;
let activeTranslation;
let waitingTranslation;
let translateAfterPage = false;
const translations = new Map();
let translationLanguage = 'ja';
let aheadTimer;
let aheadSignature = '';
const preparedImages = new Map();
const preparedChapters = new Map();
let requestedPage = 0;
let pageTurn = 0;
let chapterTurn = 0;
let chapterSwitch;
let prefetchTimer;
let hoverTimer;
let chapterEvents;
let directoryFocus = false;
let adjacentRequest;
// 5.0.0-alpha.10：面板打开时压入一条历史记录，Android 返回键先关面板，不退章/退出。
let panelHistoryEntry = false;
const READER_PANEL_IDS = ['contents-panel', 'bookmarks-panel', 'page-index-panel', 'notes-panel', 'offline-panel'];
function readerPanelOpen() {
  if (READER_PANEL_IDS.some(id => { const el = $(id); return el && !el.hidden; })) return true;
  const tr = $('translations');
  return Boolean(tr && !tr.hidden);
}
function closeReaderPanels() {
  for (const id of READER_PANEL_IDS) { const panel = $(id); if (panel) panel.hidden = true; }
  for (const btn of ['contents', 'bookmarks', 'page-index', 'notes', 'offline']) {
    const b = $(btn); if (b) b.setAttribute('aria-expanded', 'false');
  }
  if ($('translations') && !$('translations').hidden) $('close-translation').click();
}
function syncPanelHistory() {
  if (readerPanelOpen() && !panelHistoryEntry) {
    try { history.pushState({ mjPanel: true }, '', location.href); panelHistoryEntry = true; }
    catch { /* 历史栈不可用（受限 WebView/文件协议）时忽略，不影响阅读 */ }
  }
}
// 3.9.24：单页自动重试仍失败时累计，连续 3 页失败就自动换源；最多自动换 2 次，防止来回跳。
let pageFailureStreak = 0;
let autoFallbackCount = 0;
const AUTO_FALLBACK_LIMIT = 2;
// 3.11.0：阅读状态机 idle → directory → chapter → image → ready / error
const READER_STATE_LABELS = { idle: '', directory: '读取目录', chapter: '解析章节', image: '加载图页', ready: '已就绪', error: '加载出错' };
let readerState = 'idle';
let stateChipTimer;
function setReaderState(state, detail = '') {
  readerState = state;
  viewer.dataset.state = state;
  window.__mjReaderState = { state, detail, at: Date.now() };
  const chip = $('state-chip');
  if (!chip) return;
  clearTimeout(stateChipTimer);
  chip.dataset.state = state;
  chip.textContent = detail || READER_STATE_LABELS[state] || '';
  chip.hidden = state === 'idle' || viewer.hidden || (!detail && state === 'ready');
  if (state === 'ready') {
    stateChipTimer = setTimeout(() => {
      if (readerState === 'ready' && chip.dataset.state === 'ready' && chip.dataset.kind !== 'offline') chip.hidden = true;
    }, 1800);
  }
}

function node(tag, className, text) {
  const result = document.createElement(tag);
  if (className) result.className = className;
  if (text) result.textContent = text;
  return result;
}

function readUrl(source, target, title = '') {
  const query = new URLSearchParams({ source, url: target });
  if (title) query.set('title', title);
  if (fromSearch) query.set('q', fromSearch);
  return '/reader?' + query;
}

function showStatus(message, brief = false) {
  clearTimeout(statusTimer);
  status.textContent = message;
  status.hidden = !message;
  if (brief) statusTimer = setTimeout(() => showStatus(''), 3300);
}

function friendlyError(error) {
  const message = String(error?.message || error || '');
  if (/failed to fetch|networkerror|load failed|network error/i.test(message)) return '连接漫卷服务失败，请重试；若持续出现，请换一个来源';
  if (/HTTP 301|HTTP 302|来源跳转到了其他站点/i.test(message)) return '原站已迁移或该作品已下架，换一个来源继续读';
  if (/已屏蔽|版权|没有公开的章节目录|没有向匿名|未公开/i.test(message)) return '原站限制或已屏蔽这部作品，换一个来源继续读';
  if (/HTTP 403|403 Forbidden|访问被拒绝/i.test(message)) return '原站拒绝了请求，可能需要开启代理后重试';
  if (/HTTP 429|too many requests/i.test(message)) return '原站暂时限流，请稍后再试';
  if (/HTTP 50[234]|bad gateway|service unavailable/i.test(message)) return '原站暂时不可用，请稍后重试';
  if (/timed? ?out|超时|timeout/i.test(message)) return '网络未响应，请重试或换一个来源';
  if (/无法解码|cannot decode/i.test(message)) return '图页格式异常，请重试或换一个来源';
  return message || '加载失败，请重试';
}

function offerAlternatives(title) {
  if (!title || localId) return null;
  const wrap = node('span', 'reader-fallback');
  const button = node('button', 'quiet', '查找可读替代');
  button.type = 'button';
  button.onclick = async () => {
    button.disabled = true;
    button.textContent = '正在查找可读来源…';
    try {
      const data = await getJson('/api/fallback?' + new URLSearchParams({
        title, source: params.get('source') || '',
      }), {}, 16_000);
      const items = (data.items || []).filter(item => item.url && item.source);
      if (!items.length) {
        button.textContent = '没有找到可读替代';
        return;
      }
      const list = node('span', 'reader-fallback-list');
      for (const item of items.slice(0, 6)) {
        const link = node('a', '', `${item.source_name || item.source} · ${item.title || title}`);
        link.href = readUrl(item.source, item.url, item.title || title);
        list.append(link);
      }
      wrap.replaceChildren(node('span', 'reader-fallback-label', '换源：'), list);
    } catch {
      button.disabled = false;
      button.textContent = '查找失败，重试';
    }
  };
  wrap.append(button);
  return wrap;
}

async function getJson(path, options = {}, timeout = 0) {
  const controller = new AbortController();
  let timedOut = false;
  let timer;
  const external = options.signal;
  const forwardAbort = () => controller.abort();
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener('abort', forwardAbort, { once: true });
  }
  if (timeout > 0) {
    timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeout);
  }
  try {
    let lastError;
    let networkFailures = 0;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const response = await fetch(path, { ...options, signal: controller.signal });
        const result = await response.json();
        if (!response.ok) {
          const error = new Error(result.error || `HTTP ${response.status}`);
          error.status = response.status;
          throw error;
        }
        return result;
      } catch (error) {
        lastError = error;
        if (timedOut) throw new Error('请求超时，请重试或换一个来源');
        // Android WebView 偶发把 keep-alive 连接直接断开，冷启动时后台也可能还没起来。
        // 只对真正的网络 TypeError 重试（600ms / 1500ms），不重试 4xx/5xx 或已取消的请求。
        if (error instanceof TypeError && !controller.signal.aborted) {
          networkFailures += 1;
          if (attempt < 2) {
            await new Promise(resolve => setTimeout(resolve, attempt === 0 ? 600 : 1500));
            continue;
          }
        }
        throw error;
      }
    }
    if (networkFailures >= 3) {
      // 「fail to fetch」几乎都是本机后台没响应，而不是原站坏了，要说清楚。
      throw new Error('本地服务无响应（127.0.0.1:8765）。请确认漫卷后台已启动；'
        + '开着 V2Ray 时把代理填成 127.0.0.1:10809，或改用 VPN 模式后重试');
    }
    throw lastError;
  } finally {
    clearTimeout(timer);
    external?.removeEventListener('abort', forwardAbort);
  }
}

function setting(name, value) {
  const key = 'mangjuan:' + name;
  try {
    if (value !== undefined) localStorage.setItem(key, String(value));
    else return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function isRead(url) {
  try {
    return Boolean(url && localStorage.getItem('mangjuan:read:' + url));
  } catch {
    return false;
  }
}

function markRead(url) {
  if (!url) return;
  try {
    localStorage.setItem('mangjuan:read:' + url, '1');
  } catch {
    // 存储被禁用时忽略，不影响阅读
  }
}

// 阅读节点上报：把当前页写进服务端进度，供首页「续读」和跨设备恢复。
let progressTimer;
function recordProgress() {
  if (!chapter || chapter.mode !== 'image' || !chapter.provider) return;
  clearTimeout(progressTimer);
  progressTimer = setTimeout(() => {
    const item = chapter;
    if (!item || item !== chapter) return;
    const seconds = Math.min(3600, Math.max(1, Math.round((Date.now() - progressClock) / 1000)));
    progressClock = Date.now();
    fetch('/api/progress', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({
        provider: item.provider, url: item.url, page: currentPage, count: item.count,
        title: item.title || '', series: item.series || '', series_url: item.series_url || '', id: item.id,
        seconds,
      }),
    }).then(() => {
      document.dispatchEvent(new CustomEvent('mj-progress'));
    }).catch(() => {});
  }, 800);
}

// ---- 文字章阅读断点（服务端 SQLite extra 持久化，与 localStorage 页码键并行）----
let textCheckpointTimer;
let textCheckpointCleared = false;
// 5.0.0-alpha.8：记录最近一次已回写的段落，避免滚动停顿/恢复后重复 POST 同一断点。
let lastCheckpointParagraph = -1;

// 校验章节携带的断点：段落合法、正文 hash 一致；无效返回 null（回退 localStorage）。
// count 可由测试传入；缺省时取正文段落数。
function validTextCheckpoint(item, count) {
  const cp = item && item.checkpoint;
  if (!cp || !item.provider || !item.url) return null;
  if (count === undefined || count === null) count = prose ? prose.childElementCount : 0;
  let para = Number(cp.paragraph);
  if (!Number.isFinite(para) || para < 0) return null;
  if (count > 0) para = Math.min(para, count - 1);
  if (cp.text_hash && item.text_hash && cp.text_hash !== item.text_hash) return null;
  return Object.assign({}, cp, { paragraph: para });
}

function _textCheckpointKey(item) {
  if (!item || !item.provider || !item.url) return '';
  return (item.checkpoint && item.checkpoint.key) || `${item.provider}|${item.url}`;
}

// 防抖写入文字章断点；失败静默降级，不阻塞滚动。
function recordTextCheckpoint() {
  if (!chapter || chapter.mode !== 'text' || !chapter.provider || !chapter.url) return;
  if (textCheckpointCleared) return;
  if (currentPage === lastCheckpointParagraph) return;
  clearTimeout(textCheckpointTimer);
  textCheckpointTimer = setTimeout(() => {
    const item = chapter;
    if (!item || item !== chapter || item.mode !== 'text' || textCheckpointCleared) return;
    if (currentPage === lastCheckpointParagraph) return;
    fetch('/api/offline/text-checkpoint', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({
        provider: item.provider, source: item.provider, url: item.url,
        paragraph: currentPage, paragraph_count: prose ? prose.childElementCount : 0,
        text_hash: item.text_hash || '', title: item.title || '', series: item.series || '',
      }),
    }).then(() => { lastCheckpointParagraph = currentPage; }).catch(() => {});
  }, 800);
}

// 读完 / 换章 / 关闭时删除断点；底层不可用静默忽略。
function dropTextCheckpoint(item) {
  if (!item || !item.provider || !item.url) return;
  const key = _textCheckpointKey(item);
  if (!key) return;
  fetch('/api/offline/text-checkpoint', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
    body: JSON.stringify({ drop: true, key }),
  }).catch(() => {});
}

// 5.0.0-alpha.6：离线/缓存命中徽章——展示缓存状态与离线包体积。
async function refreshOfflineChip() {
  if (!chapter) return;
  const chip = $('state-chip');
  if (!chip) return;
  if (!chapter.offline && !chapter.saved) {
    chip.dataset.kind = '';
    return;
  }
  chip.dataset.kind = 'offline';
  try {
    const status = await getJson('/api/offline/status');
    const item = (status.items || []).find(row => row.key === chapter.id);
    const mb = item ? (Number(item.bytes) || 0) / 1048576 : 0;
    chip.textContent = `离线缓存 ${mb.toFixed(1)} MB · ${chapter.count || 1} 页`;
  } catch {
    chip.textContent = '离线可用';
  }
  chip.hidden = false;
}

function imageUrl(id, page, item = chapter) {
  const query = new URLSearchParams({ id, page });
  if (item?.url && item.id === id && !item.saved) {
    query.set('source', item.provider);
    query.set('url', item.url);
  }
  return '/api/image?' + query;
}

function prepareImage(item, index, urgent = false) {
  const address = imageUrl(item.id, index, item);
  let entry = preparedImages.get(address);
  if (!entry) {
    const img = node('img');
    img.alt = `第 ${index + 1} 页`;
    img.decoding = 'async';
    img.draggable = false;
    img.fetchPriority = urgent ? 'high' : 'low';
    img.src = address;
    // 图页接口再慢也不能无限等：20 秒没有解码就交给页面显示「重试」。
    const ready = new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (preparedImages.get(address)?.img === img) preparedImages.delete(address);
        reject(new Error('图页加载超时'));
      }, 20_000);
      img.decode().then(() => {
        clearTimeout(timer);
        resolve(img);
      }).catch(error => {
        clearTimeout(timer);
        if (preparedImages.get(address)?.img === img) preparedImages.delete(address);
        reject(error);
      });
    });
    entry = { img, ready };
  } else if (urgent) {
    entry.img.fetchPriority = 'high';
  }
  preparedImages.delete(address);
  preparedImages.set(address, entry);
  if (preparedImages.size > 14) preparedImages.delete(preparedImages.keys().next().value);
  return entry.ready;
}

function chapterRequest(source, target) {
  const query = new URLSearchParams({ source, url: target });
  const key = query.toString();
  const cached = preparedChapters.get(key);
  if (cached && cached.expires > Date.now()) return cached.result;
  // 章节接口偶尔会在原站目录/图页之间反复回退。给它一个明确的预算，
  // 超时就报「打开超时」，不让页面无限转圈、用户不知道能不能打开。
  const controller = new AbortController();
  const timeout = ['dex', 'mangapill', 'ws-weebcentral', 'kaobei'].includes(source) ? 45_000 : 20_000;
  const timer = setTimeout(() => controller.abort(), timeout);
  const result = getJson('/api/chapter?' + query, { signal: controller.signal }).catch(error => {
    if (preparedChapters.get(key)?.result === result) preparedChapters.delete(key);
    if (error.name === 'AbortError') throw new Error('打开章节超时，请重试或换一个来源');
    throw error;
  }).finally(() => clearTimeout(timer));
  preparedChapters.set(key, { result, expires: Date.now() + 60_000 });
  if (preparedChapters.size > 12) preparedChapters.delete(preparedChapters.keys().next().value);
  return result;
}

async function openTarget(source, target) {
  try {
    return await chapterRequest(source, target);
  } catch (first) {
    // 有些来源的「作品页」不适合直接当章节打开；失败后自动走一次目录，
    // 取第一话再开，避免用户看到 Failed to fetch / HTTP 404 后就无路可走。
    if (!target || !source) throw first;
    try {
      const directory = await getJson('/api/contents?' + new URLSearchParams({ source, url: target }), {},
        ['dex', 'mangapill', 'ws-weebcentral', 'kaobei'].includes(source) ? 32_000 : 15_000);
      const chapters = Array.isArray(directory.chapters) ? directory.chapters : [];
      if (directory.mode === 'chapters' && chapters[0]?.url) {
        return await chapterRequest(source, chapters[0].url);
      }
    } catch {
      // 目录也失败时保留第一次的真实错误。
    }
    throw first;
  }
}

function startPage(item) {
  const saved = setting(item.id) ?? (item.previous_id ? setting(item.previous_id) : null);
  const total = Math.max(0, item.count || 0);
  let index = Math.max(0, Math.min(Number(saved ?? item.opening_page) || 0, total - 1));
  if (layoutFor(item) === 'spread' && index > 0) index -= (index - 1) % 2;
  return index;
}

function layoutFor(item) {
  const standard = item.layout === 'scroll' ? 'scroll' : 'page';
  return setting('layout:' + standard) || standard;
}

function openingPages(item) {
  const index = startPage(item);
  return layoutFor(item) === 'spread' && index > 0 && index + 1 < item.count ? [index, index + 1] : [index];
}

function warmChapter(source, target) {
  if (!target || document.hidden || navigator.connection?.saveData) return;
  chapterRequest(source, target).then(item => {
    if (item.count) return Promise.all(openingPages(item).map(index => prepareImage(item, index)));
  }).catch(() => {});
}

function warmNextChapter(item) {
  if (item.episode_number && (adjacentRequest || !item.tapasNavigationLoaded)) return;
  warmChapter(item.provider, item.next_locked ? item.next_public : item.next);
}

function schedulePrefetch() {
  clearTimeout(prefetchTimer);
  const item = chapter;
  const index = currentPage;
  const end = spreadEnd();
  prefetchTimer = setTimeout(() => {
    if (chapterSwitch || chapter !== item || index !== currentPage || document.hidden || navigator.connection?.saveData) return;
    const scroll = $('layout').value === 'scroll';
    // 5.0.0-alpha.6：除后方 2 页外，同时预取前一页，来回翻页都尽量命中缓存；
    // 滚动模式按懒加载就近补齐相邻页，不拉远端页。
    const indexes = scroll ? [index - 1, index + 1] : [index - 1, end + 1, end + 2];
    for (const page of indexes) {
      if (page >= 0 && page < item.count) prepareImage(item, page).catch(() => {});
    }
    if (end + 5 >= item.count) warmNextChapter(item);
  }, 130);
}

function action(label, href, className = 'quiet') {
  const link = node('a', className, label);
  link.href = href;
  return link;
}

function recentEntries() {
  try {
    const items = JSON.parse(setting('recent') || '[]');
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

function rememberChapter(title) {
  const entry = { id: chapter.id, provider: chapter.provider, url: chapter.url,
    series: title, title: chapter.title, count: chapter.count };
  setting('recent', JSON.stringify([entry, ...recentEntries().filter(item => item.id !== entry.id)].slice(0, 20)));
}

function shelfCard(item, saved) {
  const card = node('article', 'saved-item');
  const merged = item.provider === 'merged' || item.kind === 'merged';
  const href = merged ? item.url : (saved || item.provider === 'local' ? '/reader?local=' + encodeURIComponent(item.id)
    : readUrl(item.provider, item.url, item.series));
  const link = action('', href, 'saved-link');
  if (merged && item.cover) {
    const cover = node('img');
    cover.src = item.cover;
    cover.alt = '';
    cover.loading = 'lazy';
    cover.referrerPolicy = 'no-referrer';
    link.append(cover);
  } else if (saved && item.count) {
    const cover = node('img');
    cover.src = imageUrl(item.id, 0);
    cover.alt = '';
    cover.loading = 'lazy';
    cover.onerror = () => cover.remove();
    link.append(cover);
  }
  const description = node('div');
  const progress = Math.min(Number(setting(item.id)) || 0, Math.max(0, item.count - 1));
  description.append(node('strong', '', item.series || item.title));
  description.append(node('span', 'saved-meta', merged
    ? ['聚合书', `${item.count} 话`, item.sources ? `${item.sources} 个来源` : ''].filter(Boolean).join(' · ')
    : [item.series !== item.title ? item.title : '', sources[item.provider]?.name || '本机文件',
      item.count ? `第 ${progress + 1} / ${item.count} 页` : '正文'].filter(Boolean).join(' · ')));
  if (!merged && item.count > 1 && progress > 0) {
    const meter = node('progress', 'saved-progress');
    meter.max = item.count;
    meter.value = progress + 1;
    meter.setAttribute('aria-label', '章节阅读进度');
    description.append(meter);
  }
  link.append(description);
  card.append(link);
  if (saved && !merged) card.append(action(item.count ? 'CBZ' : 'TXT', '/api/archive?id=' + encodeURIComponent(item.id)));
  return card;
}

async function library() {
  $('shelf').hidden = false;
  const { items } = await getJson('/api/library');
  // 收藏与下载书架合并展示：搜索页点「收藏/书架」后，这里也能直接看到并继续读
  try {
    const me = await getJson('/api/me');
    const favorites = (me.favorites || []).filter(row => row && row.url);
    $('favorite-shelf').hidden = !favorites.length;
    $('favorite-items').replaceChildren(...favorites.slice(0, 18).map(row => {
      const card = node('article', 'saved-item');
      const params = new URLSearchParams({ source: row.provider || '', url: row.url, title: row.title || '' });
      const link = action('', '/reader?' + params.toString(), 'saved-link');
      if (row.image) {
        const cover = node('img');
        cover.src = '/api/image?url=' + encodeURIComponent(row.image);
        cover.alt = '';
        cover.loading = 'lazy';
        cover.referrerPolicy = 'no-referrer';
        cover.onerror = () => cover.remove();
        link.append(cover);
      }
      const description = node('div');
      description.append(node('strong', '', row.title || row.series || '未命名收藏'));
      description.append(node('span', 'saved-meta', `${row.kind === 'comic' ? '漫画' : '小说'} · 收藏 · 点击继续`));
      link.append(description);
      card.append(link);
      return card;
    }));
  } catch { /* 收藏接口失败不影响下载书架 */ }
  const recent = recentEntries();
  const savedIds = new Set(items.map(item => item.id));
  const recentToggle = $('show-recent');
  const renderRecent = expanded => {
    recentToggle.setAttribute('aria-expanded', String(expanded));
    recentToggle.textContent = expanded ? '收起记录' : `全部 ${recent.length} 条记录`;
    $('recent-items').replaceChildren(...recent.slice(0, expanded ? recent.length : 5)
      .map(item => shelfCard(item, savedIds.has(item.id))));
  };
  $('recent').hidden = !recent.length;
  recentToggle.hidden = recent.length <= 5;
  recentToggle.onclick = () => renderRecent(recentToggle.getAttribute('aria-expanded') === 'false');
  renderRecent(false);
  $('shelf-controls').hidden = !items.length;
  if (!items.length) {
    $('saved-items').replaceChildren(node('p', 'status', '书架还没有作品。打开一话漫画或小说，点击「保存到书架」。'));
    return;
  }
  const sort = $('shelf-sort');
  const search = $('shelf-query');
  const type = $('shelf-type');
  const normalizeTitle = value => value.normalize('NFKC').trim().toLowerCase();
  sort.value = setting('shelf-sort') || 'title';
  const positions = new Map(recent.map((item, index) => [item.id, index]));
  const populate = () => {
    setting('shelf-sort', sort.value);
    const query = normalizeTitle(search.value);
    const matching = items.filter(item => {
      const kind = item.image_kind || (item.mode === 'image' ? 'comic' : 'novel');
      return (!type.value || type.value === kind) && normalizeTitle(`${item.series} ${item.title}`).includes(query);
    });
    matching.sort((a, b) => (sort.value === 'recent' ? (positions.get(a.id) ?? 20) - (positions.get(b.id) ?? 20) : 0)
      || (a.series || a.title).localeCompare(b.series || b.title, 'zh-CN'));
    const groupKey = value => normalizeTitle(value).replace(/[\u200b-\u200f\ufeff\s\u3000·:：\-—_/、,，.。!！?？'"“”‘’]+/g, '');
    const groups = new Map();
    matching.forEach(item => {
      const key = groupKey(item.series || item.title);
      const group = groups.get(key);
      if (group) group.push(item); else groups.set(key, [item]);
    });
    const cardOf = group => {
      const lead = group.slice().sort((a, b) => (Number(b.count) || 0) - (Number(a.count) || 0))[0];
      const card = shelfCard(lead, true);
      if (group.length > 1) {
        const meta = card.querySelector('.saved-meta');
        if (meta) meta.append(node('span', 'source-count', `${group.length} 个来源`));
      }
      return card;
    };
    $('shelf-count').textContent = groups.size === matching.length
      ? `${matching.length} / ${items.length} 项`
      : `${groups.size} 部 / ${matching.length} 项`;
    const cards = [...groups.values()].map(cardOf);
    $('saved-items').replaceChildren(...(cards.length ? cards : [node('p', 'directory-empty', '没有符合条件的已保存章节。')]));
  };
  search.oninput = sort.onchange = type.onchange = populate;
  populate();
}

function showDirectory(title) {
  const work = chapter;
  const list = $('directory');
  const filter = $('work-chapter-filter');
  const language = $('work-chapter-language');
  const directories = new Map();
  let directoryTurn = 0;
  list.hidden = false;
  $('work-filter').hidden = false;
  filter.value = '';
  language.value = '';
  $('subtitle').textContent = chapter.scope === 'external-directory' ? '章节目录 · 在原站阅读'
    : chapter.scope === 'preview' ? '选择公开试读' : '选择章节';
  $('subtitle').hidden = false;

  async function load(page) {
    const turn = ++directoryTurn;
    list.setAttribute('aria-busy', 'true');
    showStatus(work.sections ? '正在读取分卷目录…' : '正在读取目录…');
    try {
      const directory = await requestDirectory(directories, work.provider, work.url, page);
      if (chapter !== work || turn !== directoryTurn) return;
      render(directory, page);
      list.scrollIntoView({ block: 'start' });
      showStatus('');
    } catch (error) {
      if (chapter !== work || turn !== directoryTurn) return;
      showStatus(friendlyError(error));
      const retry = node('button', 'quiet', '重试目录');
      retry.onclick = () => load(page);
      status.append(document.createTextNode(' '), retry);
    } finally {
      if (chapter === work && turn === directoryTurn) list.removeAttribute('aria-busy');
    }
  }

  function render(directory, page) {
    fillLanguages(language, directory.external_chapters || directory.chapters);
    const update = () => {
      const matches = directoryMatches(directory, filter.value, language.value);
      updateChapterCount('work-chapter-count', matches.filter(row => !row.locked).length, directory);
      renderChapterRows(list, matches, directory.pages, page, load, item => {
        if (item.external_kind) {
          const unavailable = item.external_kind === 'unavailable';
          const choice = unavailable ? node('div', 'chapter-choice') : action('', item.url, 'chapter-choice');
          if (!unavailable) {
            choice.target = '_blank';
            choice.rel = 'noopener';
          }
          const status = unavailable ? '原站已停止公开' : item.external_kind === 'preview' ? '原站试读 ↗' : '原站阅读 ↗';
          choice.append(node('span', '', item.title), node('span', 'language', status));
          return choice;
        }
        const choice = directoryLink(item, work.provider, title, 'chapter-choice');
        const readMark = isRead(item.url);
        if (readMark) choice.classList.add('read');
        choice.append(node('span', '', item.title),
          node('span', 'language', readMark ? '已读' : item.locked ? '原站解锁 ↗' : languages[item.lang] || item.lang));
        return choice;
      }, '', directory);
    };
    filter.oninput = language.onchange = update;
    filter.onkeydown = event => openSingleChapter(event, list, 'a.chapter-choice');
    update();
  }

  const page = chapter.directory_page || 1;
  const directory = { ...chapter, pages: chapter.directory_pages };
  directories.set(page, Promise.resolve(directory));
  list.removeAttribute('aria-busy');
  render(directory, page);
}

function requestDirectory(cache, source, target, page) {
  if (cache.has(page)) return cache.get(page);
  const query = new URLSearchParams({ source, url: target, page });
  const result = getJson('/api/contents?' + query, { signal: chapterEvents.signal }, 18_000).catch(error => {
    if (cache.get(page) === result) cache.delete(page);
    throw error;
  });
  cache.set(page, result);
  if (cache.size > 12) cache.delete(cache.keys().next().value);
  return result;
}

function fillLanguages(select, chapters) {
  const prior = select.value;
  const available = [...new Set(chapters.map(row => row.lang).filter(Boolean))];
  select.replaceChildren(new Option('全部语种', ''), ...available.map(value => new Option(languages[value] || value, value)));
  select.value = available.includes(prior) ? prior : '';
  select.hidden = available.length < 2;
}

function matchingChapters(chapters, input, language) {
  const query = input.normalize('NFKC').trim().toLowerCase();
  const rows = language ? chapters.filter(row => row.lang === language) : chapters;
  if (!query) return rows;
  const numeric = /^(?:第\s*)?(\d+(?:\.\d+)?)\s*[话話集回节節]?$/.exec(query);
  if (numeric) {
    const exact = rows.filter(row => {
      const number = row.number || row.title.normalize('NFKC').match(/(?:^|\s)(?:第\s*)?(\d+(?:\.\d+)?)\s*[话話集回节節]/)?.[1];
      return number && Number(number) === Number(numeric[1]);
    });
    if (exact.length) return exact;
  }
  return rows.filter(row => row.title.normalize('NFKC').toLowerCase().includes(query)
    || String(row.number ?? '').toLowerCase() === query);
}

function updateChapterCount(id, count, directory) {
  if (directory.external_chapters) {
    const rows = directory.external_chapters;
    const open = rows.filter(row => row.external_kind === 'public').length;
    const trials = rows.filter(row => row.external_kind === 'preview').length;
    const closed = rows.length - open - trials;
    const filtered = count === rows.length ? '' : ` · 匹配 ${count} 项`;
    const partial = directory.directory_complete === false ? ` · 原站共 ${directory.total_chapters} 话` : '';
    $(id).textContent = `${open} 话原站公开 · ${closed} 话停止公开 · ${trials} 项试读${filtered}${partial}`;
    return;
  }
  const total = directory.chapters.length;
  const scope = directory.sections ? '本卷 ' : directory.pages?.length > 1 ? '本页 ' : '';
  const unit = directory.sections ? '节' : '话';
  const restricted = directory.restricted_count ? ` · ${directory.restricted_count} ${unit}需在原站解锁` : '';
  const workTotal = directory.directory_pages?.length > 1 && directory.total_chapters
    ? ` · 全目录 ${directory.total_chapters} ${unit}` : '';
  $(id).textContent = scope + (count === total ? `${total} ${unit}` : `${count} / ${total} ${unit}`) + restricted + workTotal;
}

function directoryMatches(directory, query, language) {
  const rows = directory.external_chapters || (directory.restricted_chapters?.length
    ? [...directory.chapters, ...directory.restricted_chapters].sort((a, b) => a.number - b.number)
    : directory.chapters);
  return matchingChapters(rows, query, language);
}

function directoryLink(row, provider, title, className, label = '') {
  const link = action(label, row.locked ? row.url : readUrl(provider, row.url, title), className);
  if (row.locked) {
    link.target = '_blank';
    link.rel = 'noopener';
  }
  return link;
}

function openSingleChapter(event, container, selector) {
  if (event.key !== 'Enter' || event.isComposing || !event.currentTarget.value.trim()) return;
  if (container.dataset.matchCount !== '1') return;
  const match = container.querySelector(selector);
  if (!match) return;
  event.preventDefault();
  match.click();
}

function renderChapterRows(container, matches, remotePages, remotePage, load, createRow, currentUrl, directory) {
  container.dataset.matchCount = matches.length;
  const useLocalPages = !(remotePages?.length > 1) && matches.length > directoryPageSize;
  const localPages = useLocalPages && Array.from({ length: Math.ceil(matches.length / directoryPageSize) }, (_, i) => i + 1);
  function render(page) {
    const start = (page - 1) * directoryPageSize;
    const visible = useLocalPages ? matches.slice(start, start + directoryPageSize) : matches;
    const fragment = document.createDocumentFragment();
    const pageList = localPages || remotePages;
    if (pageList?.length > 1) fragment.append(directoryPager(pageList, page, useLocalPages ? render : load, directory.sections));
    for (const row of visible) fragment.append(createRow(row));
    if (!matches.length) {
      const locked = !directory.chapters.length && directory.restricted_count > 0;
      const message = node('p', 'directory-empty', locked && !directory.restricted_chapters?.length
        ? (directory.sections ? '本卷没有公开章节。' : '这一页没有公开章节。') : '没有匹配的章节。');
      if (locked && chapter.url?.startsWith('https://')) {
        message.append(' ', action('在原站查看', chapter.series_url || chapter.url));
      }
      fragment.append(message);
    }
    container.replaceChildren(fragment);
    container.scrollTop = 0;
  }
  const current = currentUrl ? matches.findIndex(row => row.url === currentUrl) : -1;
  render(useLocalPages ? Math.floor(Math.max(0, current) / directoryPageSize) + 1 : remotePage);
}

function directoryPager(pages, page, load, sections) {
  const pager = node('nav', 'toolbar-group directory-pager');
  pager.setAttribute('aria-label', '章节目录分页');
  const buttonFor = (label, target) => {
    const button = node('button', 'quiet', label);
    button.type = 'button';
    button.disabled = target == null || target === page;
    if (target === page) button.setAttribute('aria-current', 'page');
    button.onclick = () => load(target);
    return button;
  };
  if (pages.length <= 8 && !sections) {
    pager.append(...pages.map(number => buttonFor(String(number), number)));
  } else {
    const position = pages.indexOf(page);
    const select = node('select');
    select.setAttribute('aria-label', sections ? '选择卷册' : '跳到目录页');
    select.append(...pages.map(number => new Option(sections?.[number] || `第 ${number} 页`, String(number))));
    select.value = String(page);
    select.onchange = () => load(Number(select.value));
    pager.append(buttonFor(sections ? '上一卷' : '上一页目录', pages[position - 1]), select,
      buttonFor(sections ? '下一卷' : '下一页目录', pages[position + 1]));
  }
  return pager;
}

function setSaved(saved) {
  $('save').hidden = saved;
  $('export').hidden = !saved;
  if (saved) {
    $('export').textContent = chapter.mode === 'image' ? '导出 CBZ' : '导出 TXT';
    $('export').href = '/api/archive?id=' + encodeURIComponent(chapter.id);
  }
}

function adjacentChapters(title) {
  const nav = $('chapters');
  const textSteps = $('text-steps');
  nav.replaceChildren();
  textSteps.replaceChildren();
  textSteps.hidden = true;
  const seen = new Set();
  const links = [[chapter.previous, chapter.previous_locked ? '‹ 上一话 · 原站解锁' : chapter.previous_label || '‹ 上一话', chapter.previous_locked],
    [chapter.next, chapter.next_locked ? '下一话 · 原站解锁 ↗' : chapter.next_label || '下一话 ›', chapter.next_locked],
    [chapter.previous_public, '‹ 跳到上一公开话'], [chapter.next_public, '跳到下一公开话 ›'],
    [chapter.free, '其他公开章节 ↗']];
  for (const [link, label, locked] of chapter.episode_number && adjacentRequest ? [] : links) {
    if (link && !seen.has(link)) {
      seen.add(link);
      const text = chapter.mode === 'text' ? label.replace('话', '节') : label;
      nav.append(directoryLink({ url: link, locked }, chapter.provider, title, 'quiet', text));
      if (chapter.mode === 'text' && (link === chapter.previous || link === chapter.next)) {
        textSteps.append(directoryLink({ url: link, locked }, chapter.provider, title, 'quiet', text));
        textSteps.hidden = false;
      }
    }
  }
  if (!$('contents').hidden) {
    const contents = node('button', 'quiet', '章节目录');
    contents.type = 'button';
    contents.onclick = () => {
      if ($('contents-panel').hidden) $('contents').click();
      $('contents').focus();
      $('contents-panel').scrollIntoView({ block: 'center' });
    };
    nav.append(contents);
  } else if (chapter.series_url) {
    nav.append(action('返回章节目录', readUrl(chapter.provider, chapter.series_url, title)));
  }
  updateTextNavigation();
  nav.hidden = !nav.childElementCount;
}

function updateTextNavigation() {
  const sections = chapter.text_contents;
  if (!sections?.length) return;
  const position = sections.findLastIndex(section => section.paragraph <= currentPage);
  for (const id of ['text-steps', 'chapters']) {
    const nav = $(id);
    for (const button of nav.querySelectorAll('[data-section-jump]')) button.remove();
    for (const [label, section] of [['上一节', sections[position - 1]], ['下一节', sections[position + 1]]]) {
      if (!section) continue;
      const button = node('button', 'quiet', label);
      button.dataset.sectionJump = '';
      button.title = section.title;
      button.onclick = () => jumpText(section.paragraph);
      nav.prepend(button);
    }
    nav.hidden = !nav.childElementCount;
  }
  const links = $('contents-items').querySelectorAll('[data-paragraph]');
  for (const link of links) {
    if (Number(link.dataset.paragraph) === sections[position]?.paragraph) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }
}

function pageFigure(index, lazy, decoded, item = chapter) {
  const figure = node('figure', 'page');
  figure.dataset.page = index;
  const sheet = node('div', 'page-sheet');
  figure.append(sheet);
  // 5.0.0-alpha.14：入场只动画 opacity/transform 合成层，结束后摘除 will-change。
  figure.classList.add('mj-reveal');
  figure.addEventListener('animationend', () => figure.classList.remove('mj-reveal'), { once: true });
  if (decoded) {
    sheet.append(decoded);
    return figure;
  }
  figure.setAttribute('aria-busy', 'true');
  const img = node('img');
  img.alt = `第 ${index + 1} 页`;
  img.loading = lazy ? 'lazy' : 'eager';
  img.decoding = 'async';
  const size = item.page_dimensions?.[index];
  if (size?.[0] > 0 && size[1] > 0) {
    [img.width, img.height] = size;
    figure.classList.add('sized-page');
  }
  img.addEventListener('load', () => {
    figure.removeAttribute('aria-busy');
    pageFailureStreak = 0;
  }, { once: true });
  // 3.9.24：单页失败先自动重试两次（带缓存穿透参数和递增延迟），仍失败才给手动重试。
  // 之前任何一次网络抖动都会直接停在“加载失败”，表现为“每页都加载错误”。
  let attempts = 0;
  const maxAttempts = 2;
  const failPage = () => {
    if (attempts < maxAttempts) {
      attempts += 1;
      figure.removeAttribute('aria-busy');
      figure.dataset.bad = '1';
      const wait = 700 * attempts;
      setTimeout(() => {
        if (!figure.isConnected) return;
        figure.setAttribute('aria-busy', 'true');
        const base = imageUrl(item.id, index, item);
        img.src = base + (base.includes('?') ? '&' : '?') + 'retry=' + attempts;
      }, wait);
      return;
    }
    const retry = node('button', 'quiet page-message', `第 ${index + 1} 页加载失败 · 重试`);
    retry.addEventListener('click', () => figure.replaceWith(pageFigure(index, false, null, item)));
    figure.removeAttribute('aria-busy');
    figure.dataset.bad = '1';
    figure.replaceChildren(retry);
    notePageFailure(item, index);
  };
  img.addEventListener('load', () => {
    // 3.11.0：坏图（空白占位/缩略图/损坏）直接定位到页并走重试，不把坏图当正文。
    if (!img.naturalWidth || !img.naturalHeight || img.naturalWidth < 32 || img.naturalHeight < 32) {
      failPage();
      return;
    }
    figure.removeAttribute('aria-busy');
    delete figure.dataset.bad;
    pageFailureStreak = 0;
    if (index === requestedPage || index === currentPage) setReaderState('ready', '已就绪');
  });
  img.addEventListener('error', failPage);
  img.src = imageUrl(item.id, index, item);
  sheet.append(img);
  return figure;
}

function notePageFailure(item, index) {
  // 连续多页自动重试后仍然失败，说明这一话在当前来源整体不可读，
  // 直接给出换源入口，而不是让用户一页页点重试。
  pageFailureStreak += 1;
  if (pageFailureStreak < 3 || autoFallbackCount >= AUTO_FALLBACK_LIMIT) return;
  autoFallbackCount += 1;
  const title = item.series || item.title || chapter?.series || chapter?.title || '';
  if (!title || localId) return;
  showStatus('这一话在当前来源读不出来，正在查找可读替代…');
  getJson('/api/fallback?' + new URLSearchParams({
    title, source: params.get('source') || '',
  }), {}, 16_000).then(data => {
    const items = (data.items || []).filter(row => row.url && row.source);
    if (!items.length) {
      showStatus('这一话在当前来源读不出来，也没有找到可读替代');
      return;
    }
    const best = items[0];
    showStatus(`正在换到「${best.source_name || best.source}」继续读…`);
    navigateChapter(best.source, best.url, {
      href: readUrl(best.source, best.url, best.title || title),
      title: best.title || title,
    });
  }).catch(() => {
    showStatus('这一话在当前来源读不出来，换源查找失败');
  });
}

function setPage(index) {
  const oldPage = currentPage;
  const oldTranslationPage = translationPage;
  const total = Math.max(0, chapter.count || 0);
  currentPage = Math.max(0, Math.min(total - 1, index));
  if ($('layout').value === 'spread' && currentPage > 0) currentPage -= (currentPage - 1) % 2;
  const end = spreadEnd();
  $('translate-other').hidden = end === currentPage;
  if (translationPage > end || translationPage < currentPage) translationPage = currentPage;
  updatePager();
  $('scrub').value = total > 0 ? currentPage + 1 : 0;
  $('jump-page').value = total > 0 ? currentPage + 1 : 0;
  $('page-number').value = total > 0
    ? `${currentPage === end ? currentPage + 1 : (currentPage + 1) + '–' + (end + 1)} / ${total}`
    : '0 / 0';
  const bar = $('page-progress');
  if (bar) {
    const ratio = total > 1 ? (end + 1) / total : 0;
    bar.hidden = chapter.mode !== 'image' || total < 2;
    $('page-progress-fill').style.width = `${Math.min(100, Math.max(0, ratio * 100)).toFixed(2)}%`;
  }
  const sidePos = $('side-nav-pos');
  if (sidePos) sidePos.textContent = total > 0 ? `${currentPage + 1}/${total}` : '0/0';
  setting(chapter.id, currentPage);
  if (oldPage !== currentPage) {
    translationPage = currentPage;
    setPicking(false);
    renderBookmarks();
    renderPageIndex();
    recordProgress();
  }
  if (oldPage !== currentPage || oldTranslationPage !== translationPage) {
    selectedLine = -1;
    renderTranslation();
  }
}

function spreadEnd(index = currentPage) {
  return $('layout').value === 'spread' && index > 0 ? Math.min(chapter.count - 1, index + 1) : index;
}

function updatePager() {
  const total = Math.max(0, chapter.count || 0);
  const nextEdge = total <= 0 || spreadEnd() >= total - 1;
  for (const [id, atEdge, edgeLabel, pageLabel] of [
    ['previous', currentPage <= 0, '上一话', '上一页'],
    ['next', nextEdge, '下一话', '下一页'],
  ]) {
    const button = $(id);
    const adjacent = atEdge && chapter[id] && !(chapter.episode_number && adjacentRequest);
    const pending = atEdge && !adjacent && adjacentRequest;
    const label = adjacent ? (chapter[`${id}_locked`] ? `${edgeLabel}需解锁` : chapter[`${id}_label`] || edgeLabel)
      : pending ? `查找${edgeLabel}` : atEdge ? (id === 'next' ? '最后一页' : '第一页') : pageLabel;
    button.disabled = atEdge && !adjacent && !pending;
    button.toggleAttribute('data-chapter-edge', Boolean(adjacent || pending));
    button.setAttribute('aria-label', label);
    button.querySelector('span').textContent = label;
  }
}

async function stepPage(forward, scroll = false) {
  const position = requestedPage;
  const end = spreadEnd(position);
  const edge = forward ? end === chapter.count - 1 : position === 0;
  if (edge) {
    if (position !== currentPage) return;
    const item = chapter;
    const turn = chapterTurn;
    try {
      if (adjacentRequest && (item.episode_number || !(forward ? item.next : item.previous))) await adjacentRequest;
    } catch (error) {
      if (chapter === item) showStatus(error.message, true);
      return;
    }
    if (chapter !== item || turn !== chapterTurn || position !== requestedPage) return;
    const target = forward ? item.next : item.previous;
    if (target && item[forward ? 'next_locked' : 'previous_locked']) {
      $('chapters').scrollIntoView({ block: 'nearest' });
      $('chapters').querySelector(`a[href="${CSS.escape(target)}"]`)?.focus({ preventScroll: true });
      showStatus(forward ? '下一话需在原站解锁' : '上一话需在原站解锁', true);
    } else if (target) navigateChapter(item.provider, target);
    else showStatus(forward ? '已到这一版本的最后一话' : '已到这一版本的第一话', true);
    return;
  }
  showPage(forward ? end + 1 : position - 1, scroll);
}

async function showPage(index, scroll = false) {
  if (chapterSwitch?.canCancel) cancelChapterSwitch();
  if (chapterSwitch) return;
  const item = chapter;
  const layout = $('layout').value;
  const turn = ++pageTurn;
  const total = Math.max(0, item.count || 0);
  index = Math.max(0, Math.min(total - 1, index));
  if (total <= 0) {
    pages.replaceChildren();
    setPage(0);
    return;
  }
  if (layout === 'spread' && index > 0) index -= (index - 1) % 2;
  requestedPage = index;
  const missingScrollPage = layout === 'scroll' && scroll && !pages.children[index]?.querySelector('img')?.naturalWidth;
  if (layout !== 'scroll' || missingScrollPage) {
    const end = spreadEnd(index);
    const indexes = end === index ? [index] : [index, end];
    $('page-loading').textContent = `正在加载第 ${index + 1} 页`;
    pages.setAttribute('aria-busy', 'true');
    try {
      const images = await Promise.all(indexes.map(page => prepareImage(item, page, true)));
      if (turn !== pageTurn || item !== chapter) return;
      if (missingScrollPage) pages.children[index]?.replaceWith(pageFigure(index, false, images[0]));
      else pages.replaceChildren(...indexes.map((page, position) => pageFigure(page, false, images[position])));
    } catch {
      if (turn !== pageTurn || item !== chapter) return;
      const retry = node('button', 'quiet', `第 ${index + 1} 页加载失败 · 重试`);
      const retryTranslation = translateAfterPage;
      retry.onclick = () => {
        translateAfterPage = retryTranslation && !$('translations').hidden;
        showPage(index, scroll);
        if (translateAfterPage) renderTranslation();
      };
      status.replaceChildren(retry);
      status.hidden = false;
      requestedPage = currentPage;
      translateAfterPage = false;
      setReaderState('error', `第 ${index + 1} 页加载失败`);
      setPage(currentPage);
      renderTranslation();
      return;
    } finally {
      if (turn === pageTurn) {
        pages.removeAttribute('aria-busy');
        $('page-loading').textContent = '';
      }
    }
    showStatus('');
    if (turn === pageTurn && item === chapter && layout !== 'scroll') setReaderState('ready', '已就绪');
  } else if (pages.hasAttribute('aria-busy')) {
    pages.removeAttribute('aria-busy');
    $('page-loading').textContent = '';
  }
  if (scroll && layout === 'scroll') {
    restoreUntil = performance.now() + 450;
    pages.children[index]?.scrollIntoView({ block: 'start' });
  } else if (scroll) pages.scrollIntoView({ block: 'start' });
  const changed = index !== currentPage;
  setPage(index);
  renderMarkers();
  schedulePrefetch();
  const auto = $('auto-translate').checked;
  const translateOnArrival = translateAfterPage || (changed && auto);
  translateAfterPage = false;
  if (translateOnArrival) {
    if (auto) autoTranslateCurrent();
    else if (!$('translations').hidden) translatePage();
  }
}

function setLayout(restore) {
  setPicking(false);
  const layout = $('layout').value;
  pages.className = layout === 'scroll' ? `pages continuous${chapter.layout === 'scroll' ? ' strip' : ''}`
    : layout === 'spread' ? 'pages spread' : 'pages single';
  if (layout === 'scroll') {
    pages.removeAttribute('aria-busy');
    $('page-loading').textContent = '';
    const list = document.createDocumentFragment();
    for (let i = 0; i < chapter.count; i++) {
      const prepared = i === currentPage && preparedImages.get(imageUrl(chapter.id, i))?.img;
      list.append(pageFigure(i, i !== currentPage, prepared?.naturalWidth ? prepared : null));
    }
    pages.replaceChildren(list);
  }
  showPage(currentPage, restore);
  renderTranslation();
}

function scrollRatioKey() { return 'scroll:' + chapter.id; }

function saveScrollRatio() {
  if (!chapter || chapter.mode !== 'image') return;
  const max = document.documentElement.scrollHeight - window.innerHeight;
  setting(scrollRatioKey(), max > 0 ? clampScrollRatio(window.scrollY / max) : 0);
}

function restoreScrollRatio() {
  if (!chapter || chapter.mode !== 'image' || $('layout').value !== 'scroll') return;
  const ratio = clampScrollRatio(setting(scrollRatioKey()));
  if (ratio <= 0) return;
  const max = document.documentElement.scrollHeight - window.innerHeight;
  if (max <= 0) return;
  restoreUntil = performance.now() + 450;
  window.scrollTo({ top: ratio * max });
}

// 懒加载图片解码后页面高度会变化：延迟按已存比例再对位一次；
// 若用户在恢复窗口内已主动滚动（偏移 >40px）则不再覆盖。
function scheduleScrollRatioRestore() {
  if (!chapter || chapter.mode !== 'image' || $('layout').value !== 'scroll') return;
  const ratio = clampScrollRatio(setting(scrollRatioKey()));
  if (ratio <= 0) return;
  const restoredY = window.scrollY;
  setTimeout(() => {
    if (!chapter || chapter.mode !== 'image' || $('layout').value !== 'scroll') return;
    if (Math.abs(window.scrollY - restoredY) > 40) return;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    if (max > 0) window.scrollTo({ top: ratio * max });
  }, 300);
}

function updateOnScroll() {
  if (!chapter || chapterSwitch || viewer.hidden || scrollFrame) return;
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0;
    if (chapterSwitch || performance.now() < restoreUntil) return;
    saveScrollRatio();
    if (chapter.mode === 'text') {
      const paragraphs = prose.children;
      const position = nearestPage(paragraphs);
      if (position >= 0 && position !== currentPage) {
        currentPage = position;
        setting(chapter.id, currentPage);
        renderBookmarks();
        updateTextNavigation();
        if (position + 7 >= paragraphs.length) {
          warmNextChapter(chapter);
          // 读到末尾：删除断点并标记本章不再回写，避免滚回上方重新复活断点。
          if (!textCheckpointCleared) {
            textCheckpointCleared = true;
            lastCheckpointParagraph = -1;
            dropTextCheckpoint(chapter);
          }
        } else {
          recordTextCheckpoint();
        }
      }
    } else if (chapter.mode === 'image' && $('layout').value === 'scroll' && !pages.hasAttribute('aria-busy')) {
      const position = nearestPage(pages.children);
      if (position >= 0 && position !== currentPage) showPage(position);
    }
  });
}

function nearestPage(elements) {
  if (!elements.length) return -1;
  // Find the first page or paragraph below the reading line.
  const line = Math.min(innerHeight * .3, 180);
  let left = 0, right = elements.length - 1;
  if (elements[0].getBoundingClientRect().top > line) return 0;
  while (left < right) {
    const middle = Math.floor((left + right) / 2);
    if (elements[middle].getBoundingClientRect().bottom < line) left = middle + 1;
    else right = middle;
  }
  return left;
}

function showImages() {
  setReaderState('image', '加载图页');
  const layout = $('layout');
  const direction = $('direction');
  const options = { signal: chapterEvents.signal };
  const defaultLayout = chapter.layout === 'scroll' ? 'scroll' : 'page';
  layout.value = layoutFor(chapter);
  direction.value = setting('direction:' + chapter.provider) || chapter.direction || setting('direction') || 'ltr';
  pages.dataset.rtl = String(direction.value === 'rtl');
  $('pager').hidden = false;
  $('side-nav').hidden = false;
  const total = Math.max(0, chapter.count || 0);
  $('scrub').max = total;
  $('jump-page').max = total;
  currentPage = startPage(chapter);
  // 空章 / 损坏章（count 缺省或为 0）：不渲染幻影图页，翻页按钮全部禁用，给出空态提示。
  if (total <= 0) {
    pages.replaceChildren();
    translationPage = currentPage;
    showStatus('这一话暂时没有可读页面。');
    setReaderState('ready', '暂无页面');
    setPage(0);
    return;
  }
  translationPage = currentPage;
  $('translate').hidden = false;
  const originalLanguage = chapter.language || sources[chapter.provider]?.lang;
  translationLanguage = ['ja', 'en', 'ko'].includes(originalLanguage) ? originalLanguage : 'auto';
  // 设置页指定的默认原文语种优先于自动判断（仍可在阅读器里临时改）
  const preferredLanguage = setting('translation-language');
  if (['ja', 'en', 'ko', 'auto'].includes(preferredLanguage)) translationLanguage = preferredLanguage;
  $('translation-language').value = translationLanguage;
  $('translate').textContent = translationLabels[translationLanguage][0];
  setLayout(currentPage > 0 && layout.value === 'scroll');
  restoreScrollRatio();
  scheduleScrollRatioRestore();
  aheadSignature = '';
  syncAutoTranslateButton();
  if ($('auto-translate').checked) autoTranslateCurrent();
  $('brightness').value = setting('brightness') || '100';
  function brightness() {
    pages.style.setProperty('--brightness', Number($('brightness').value) / 100);
    setting('brightness', $('brightness').value);
  }
  $('brightness').addEventListener('input', brightness, options);
  brightness();
  $('fit').value = setting('fit') || 'page';
  pages.dataset.fit = $('fit').value;
  $('fit').addEventListener('change', () => {
    pages.dataset.fit = $('fit').value;
    setting('fit', $('fit').value);
  }, options);
  // 图页间距：设置页写的 gap 直接映射成 CSS 变量，滚动模式下按页生效
  pages.style.setProperty('--page-gap', (setting('gap') || 6) + 'px');
  const zoom = $('zoom');
  zoom.value = setting('zoom') || '100';
  const zoomPage = () => {
    pages.dataset.zoom = String(zoom.value !== '100');
    pages.style.setProperty('--zoom', Number(zoom.value) / 100);
    $('zoom-value').value = zoom.value + '%';
    setting('zoom', zoom.value);
  };
  zoom.oninput = zoomPage;
  zoomPage();
  layout.addEventListener('change', () => {
    setting('layout:' + defaultLayout, layout.value);
    setLayout(true);
  }, options);
  direction.addEventListener('change', () => {
    pages.dataset.rtl = String(direction.value === 'rtl');
    setting('direction:' + chapter.provider, direction.value);
  }, options);
  $('scrub').oninput = () => {
    const value = Number($('scrub').value);
    $('page-number').value = `${value} / ${chapter.count}`;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => {
      if (!navigator.connection?.saveData) prepareImage(chapter, value - 1).catch(() => {});
    }, 100);
  };
  $('scrub').onchange = () => {
    clearTimeout(hoverTimer);
    showPage(Number($('scrub').value) - 1, true);
  };
  $('jump-form').onsubmit = event => {
    event.preventDefault();
    const input = $('jump-page');
    if (input.reportValidity()) showPage(input.valueAsNumber - 1, true);
  };
  $('previous').onclick = () => stepPage(false, true);
  $('next').onclick = () => stepPage(true, true);
  pages.addEventListener('dblclick', event => {
    if (picking || !event.target.matches('img') || layout.value !== 'page') return;
    $('fit').value = $('fit').value === 'width' ? 'page' : 'width';
    $('fit').dispatchEvent(new Event('change'));
  }, options);
  document.addEventListener('keydown', event => {
    if (viewer.hidden || event.altKey || event.ctrlKey || event.metaKey || event.target.closest('input, select, textarea')) return;
    const scrolling = layout.value === 'scroll';
    if (scrolling) {
      const viewport = Math.round(window.innerHeight * 0.9);
      if (['PageDown', 'PageUp', 'Home', 'End'].includes(event.key) || (event.key === ' ' && !event.shiftKey) || (event.key === ' ' && event.shiftKey)) {
        event.preventDefault();
        if (event.key === 'Home') window.scrollTo({ top: 0, behavior: 'smooth' });
        else if (event.key === 'End') window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
        else window.scrollBy({ top: event.key === 'PageUp' || event.shiftKey ? -viewport : viewport, behavior: 'smooth' });
        return;
      }
    }
    if (!['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End', 'n', 'p'].includes(event.key)) return;
    if (scrolling) return;
    if (event.key === 'n' || event.key === 'p') {
      event.preventDefault();
      stepPage(event.key === 'n');
      return;
    }
    event.preventDefault();
    if (event.key === 'Home' || event.key === 'End') {
      showPage(event.key === 'Home' ? 0 : chapter.count - 1);
      return;
    }
    const forward = direction.value === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
    stepPage(event.key === forward || event.key === 'PageDown');
  }, options);
  // 5.0.0-alpha.6：边缘点击翻页 + 横向滑动翻页。命中判定只用坐标，不叠加
  // CSS zoom/transform，避免 Android WebView 触摸点与可视位置错位。
  // 5.0.0-alpha.14：手势判定抽成纯函数；touchmove 经 rAF 合并，视口矩形在
  // touchstart 缓存复用（500ms 内），避免每次移动/点击都读布局；点击/滑动/
  // 纵向滚动/长条漫判定口径与 alpha.12 一致，不叠加 zoom/transform 位移。
  let gestureStart = null;
  let gestureRect = null;
  let gestureRectAt = 0;
  let moveFrame = 0;
  let pendingMove = null;
  pages.addEventListener('touchstart', event => {
    gestureStart = !picking && event.touches.length === 1
      ? { x: event.touches[0].clientX, y: event.touches[0].clientY } : null;
    gestureRect = pages.getBoundingClientRect();
    gestureRectAt = performance.now();
    pendingMove = null;
    if (moveFrame) { cancelAnimationFrame(moveFrame); moveFrame = 0; }
  }, { ...options, passive: true });
  pages.addEventListener('touchmove', event => {
    if (!gestureStart || picking) return;
    pendingMove = { x: event.touches[0].clientX, y: event.touches[0].clientY };
    if (moveFrame) return;
    moveFrame = requestAnimationFrame(() => { moveFrame = 0; pendingMove = null; });
  }, { ...options, passive: true });
  pages.addEventListener('touchend', event => {
    if (!gestureStart || picking || layout.value === 'scroll' || zoom.value !== '100') return;
    const end = event.changedTouches[0];
    const res = classifyPageGesture(gestureStart, { x: end.clientX, y: end.clientY }, {
      rtl: direction.value === 'rtl',
    });
    gestureStart = null;
    pendingMove = null;
    if (moveFrame) { cancelAnimationFrame(moveFrame); moveFrame = 0; }
    if (!res.active) return;
    stepPage(res.direction > 0);
  }, { ...options, passive: true });
  // 漫画图页长按不呼出系统上下文菜单；正文选区操作不受影响。
  pages.addEventListener('contextmenu', event => {
    if (event.target.closest('img')) event.preventDefault();
  });
  // 点按左右边缘翻页：点到按钮/链接/输入框/译文标记时不拦截。
  pages.addEventListener('click', event => {
    if (picking || layout.value === 'scroll') return;
    if (event.target.closest('button, a, input, select, label, .region-box')) return;
    const fresh = gestureRect && performance.now() - gestureRectAt < 500
      ? gestureRect : pages.getBoundingClientRect();
    if (!fresh.width) return;
    const dir = zoneTapDirection(event.clientX, fresh, direction.value === 'rtl');
    if (dir !== 0) stepPage(dir > 0);
  }, options);
}

function showText() {
  const options = { signal: chapterEvents.signal };
  $('layout-label').hidden = $('direction-label').hidden = true;
  $('fit-label').hidden = true;
  $('zoom-label').hidden = true;
  $('brightness-label').hidden = $('page-index').hidden = true;
  $('font-label').hidden = $('theme-label').hidden = false;
  prose.hidden = false;
  const lines = document.createDocumentFragment();
  const rawText = String(chapter.text || '');
  if (!rawText.trim()) {
    // 空章 / 损坏章（正文缺省或全空白）：给一条空态提示，而不是留一个空白段落。
    lines.append(node('p', 'text-empty-note', '这一话没有可读正文。'));
  } else {
    for (const [i, line] of rawText.split('\n').entries()) {
      const paragraph = node('p', '', line);
      paragraph.dataset.paragraph = String(i);
      if (chapter.text_contents?.length) paragraph.id = `paragraph-${i + 1}`;
      lines.append(paragraph);
    }
  }
  prose.append(lines);
  $('theme').value = setting('theme') || 'paper';
  $('font').value = setting('font') || '18';
  function appearance() {
    prose.dataset.theme = $('theme').value;
    setting('theme', $('theme').value);
    setting('font', $('font').value);
    if (typeof applyReadingAppearance === 'function') applyReadingAppearance();
    else prose.style.setProperty('--reading-size', $('font').value + 'px');
  }
  $('theme').addEventListener('change', appearance, options);
  $('font').addEventListener('change', appearance, options);
  appearance();
  if (typeof loadChapterAnnotations === 'function') loadChapterAnnotations();
  const restoredCheckpoint = validTextCheckpoint(chapter);
  const savedPage = Number(setting(chapter.id)) || 0;
  // 服务端断点优先；无断点或正文已变化时回退既有 localStorage 页码键。
  currentPage = Math.max(0, Math.min(restoredCheckpoint ? restoredCheckpoint.paragraph : savedPage,
    prose.childElementCount - 1));
  if (chapter.text_contents?.length) showTextContents();
  if (currentPage) {
    const item = chapter;
    restoreUntil = performance.now() + 450;
    requestAnimationFrame(() => {
      if (chapter !== item) return;
      prose.children[currentPage]?.scrollIntoView();
    });
  }
  setReaderState('ready', '正文已就绪');
}

function jumpText(paragraph) {
  if (!prose.children[paragraph]) return;
  currentPage = paragraph;
  setting(chapter.id, paragraph);
  recordTextCheckpoint();
  restoreUntil = performance.now() + 450;
  prose.children[paragraph].scrollIntoView({ block: 'start' });
  renderBookmarks();
  updateTextNavigation();
}

function showTextContents() {
  const sections = chapter.text_contents;
  const panel = $('contents-panel');
  const container = $('contents-items');
  const filter = $('chapter-filter');
  const language = $('chapter-language');
  $('contents').hidden = false;
  filter.value = '';
  language.hidden = true;
  const render = () => {
    const rows = matchingChapters(sections, filter.value, '');
    $('chapter-count').textContent = rows.length === sections.length ? `${sections.length} 节` : `${rows.length} / ${sections.length} 节`;
    renderChapterRows(container, rows, [], 1, null, section => {
      const link = action(section.title, `#paragraph-${section.paragraph + 1}`, 'directory-link');
      link.dataset.paragraph = section.paragraph;
      link.onclick = event => {
        event.preventDefault();
        $('close-contents').click();
        jumpText(section.paragraph);
      };
      return link;
    }, '', { chapters: sections });
    updateTextNavigation();
  };
  filter.oninput = render;
  filter.onkeydown = event => openSingleChapter(event, container, 'a.directory-link');
  $('contents').onclick = () => {
    panel.hidden = !panel.hidden;
    $('contents').ariaExpanded = String(!panel.hidden);
    if (!panel.hidden) {
      render();
      container.querySelector('[aria-current="location"]')?.scrollIntoView({ block: 'nearest' });
      filter.focus({ preventScroll: true });
    }
  };
}

function openChapter(item, titleHint = '') {
  const retainTranslation = !$('translations').hidden;
  chapterEvents?.abort();
  chapterEvents = new AbortController();
  ++pageTurn;
  clearTimeout(prefetchTimer);
  clearTimeout(hoverTimer);
  clearTimeout(textCheckpointTimer);
  // 换章前删除上一话文字断点；复位「读到末尾」标记。
  if (chapter && chapter.mode === 'text') dropTextCheckpoint(chapter);
  textCheckpointCleared = false;
  lastCheckpointParagraph = -1;
  // 3.9.24：成功打开新章节后清空失败计数与换源标记，避免上一话的状态影响这一话。
  pageFailureStreak = 0;
  autoFallbackCount = 0;
  chapter = item;
  setReaderState(item.mode === 'chapters' ? 'directory' : 'chapter', item.mode === 'chapters' ? '章节目录' : '解析章节');
  progressClock = Date.now();
  if (!readerEventSent) {
    readerEventSent = true;
    window.MjAchievements?.record?.('reader_open');
  }
  markRead(item.url);
  adjacentRequest = undefined;
  translations.clear();
  waitingTranslation = undefined;
  translateAfterPage = false;
  aheadSignature = '';
  clearTimeout(aheadTimer);
  selectedLine = -1;
  restoreUntil = 0;
  setPicking(false);
  $('translation-language').disabled = false;
  pages.removeAttribute('aria-busy');
  $('page-loading').textContent = '';
  for (const id of ['subtitle', 'provider', 'directory', 'work-filter', 'prose', 'pager', 'translate', 'auto-translate-btn', 'translations', 'contents',
    'theme-label', 'font-label']) $(id).hidden = true;
  for (const id of ['layout-label', 'direction-label', 'fit-label', 'zoom-label', 'brightness-label', 'page-index']) $(id).hidden = false;
  for (const [button, panel] of [['contents', 'contents-panel'], ['bookmarks', 'bookmarks-panel'], ['page-index', 'page-index-panel'], ['notes', 'notes-panel'], ['offline', 'offline-panel']]) {
    $(panel).hidden = true;
    $(button).setAttribute('aria-expanded', 'false');
  }
  // 换章后旧面板历史条目作废，重新打开面板时再压新条目。
  panelHistoryEntry = false;
  $('text-actions').hidden = true;
  if (typeof window.clearAnnotations === 'function') window.clearAnnotations();
  window.__mjLoadedChapters = [];
  $('contents-items').replaceChildren();
  $('contents-items').removeAttribute('aria-busy');
  $('page-index-panel').replaceChildren();
  pages.replaceChildren();
  prose.replaceChildren();
  const title = titleHint || chapter.series || chapter.title;
  $('title').textContent = title;
  $('reading-title').textContent = chapter.title || title;
  const repeats = chapter.page_repeats?.length || 0;
  const warning = $('page-warning');
  warning.hidden = !repeats;
  warning.textContent = repeats ? `原站返回 ${repeats} 张重复图页，正文可能缺页` : '';
  document.title = title + ' · 漫卷';
  const source = sources[chapter.provider];
  if (source) {
    const language = languages[chapter.language || source.lang];
    $('provider').textContent = source.name + (language ? ' · ' + language : '') + (chapter.offline ? ' · 离线可用' : '');
    $('provider').hidden = false;
  } else if (chapter.provider === 'local') {
    $('provider').textContent = '本机文件';
    $('provider').hidden = false;
  }
  $('original').hidden = !chapter.url?.startsWith('https://');
  if (!$('original').hidden) $('original').href = chapter.url;
  showStatus('');
  if (chapter.mode === 'chapters') {
    viewer.hidden = true;
    $('save').hidden = $('export').hidden = true;
    return showDirectory(title);
  }
  rememberChapter(title);
  const lookupAdjacent = chapter.provider === 'dex';
  const useDirectoryOrder = orderedDirectories.has(chapter.provider);
  const tapasWork = chapter.provider === 'tapas' && chapter.series_url;
  const contentsUrl = tapasWork || (lookupAdjacent || chapter.directory_page ? chapter.url : chapter.series_url || chapter.url);
  if (source?.contents && contentsUrl) {
    $('contents').hidden = false;
    const panel = $('contents-panel');
    const container = $('contents-items');
    const filter = $('chapter-filter');
    const language = $('chapter-language');
    let contentsTurn = 0;
    const directories = new Map();
    function loadedPage(page) {
      return requestDirectory(directories, item.provider, contentsUrl, page).then(directory => {
        if (chapter !== item) return directory;
        const previous = chapter.previous;
        const next = chapter.next;
        if (lookupAdjacent) {
          chapter.previous = directory.previous || '';
          chapter.next = directory.next || '';
          chapter.previous_label = directory.previous_label;
          chapter.next_label = directory.next_label;
          chapter.series_url = directory.series_url || chapter.series_url;
        } else if (useDirectoryOrder) {
          const position = directory.chapters.findIndex(item => item.url === chapter.url);
          if (position >= 0) {
            chapter.previous ||= directory.chapters[position - 1]?.url || '';
            chapter.next ||= directory.chapters[position + 1]?.url || '';
          }
        }
        if (previous !== chapter.previous || next !== chapter.next) {
          adjacentChapters(title);
          if (chapter.mode === 'image') {
            updatePager();
            schedulePrefetch();
          }
        }
        return directory;
      });
    }
    async function loadContents(page = 1) {
      const turn = ++contentsTurn;
      container.setAttribute('aria-busy', 'true');
      const feedback = node('p', 'directory-empty', '正在读取目录…');
      feedback.setAttribute('role', 'status');
      container.querySelector('.directory-feedback')?.remove();
      feedback.classList.add('directory-feedback');
      container.prepend(feedback);
      try {
        const directory = await loadedPage(page);
        const { chapters, pages: directoryPages } = directory;
        if (chapter !== item || turn !== contentsTurn) return;
        fillLanguages(language, chapters);
        const render = () => {
          const rows = directoryMatches(directory, filter.value, language.value);
          // 3.11.0：暴露给离线下载面板，用于“离线已加载目录”。
          window.__mjLoadedChapters = rows.filter(row => !row.locked).map(row => ({
            source: item.provider, url: row.url, title: row.title || '', series: title
          }));
          updateChapterCount('chapter-count', rows.filter(row => !row.locked).length, directory);
          renderChapterRows(container, rows, directoryPages, page, loadContents, row => {
            const label = row.locked ? `${row.title} · 原站解锁 ↗`
              : lookupAdjacent && row.lang ? `${row.title} · ${languages[row.lang] || row.lang}` : row.title;
            const link = directoryLink(row, chapter.provider, title, 'directory-link', label);
            if (row.url === chapter.url) link.setAttribute('aria-current', 'page');
            return link;
          }, chapter.url, directory);
        };
        filter.oninput = language.onchange = render;
        render();
        const selected = container.querySelector('.directory-link[aria-current="page"]');
        if (selected) {
          container.scrollTop += selected.getBoundingClientRect().top - container.getBoundingClientRect().top - 12;
        }
        panel.dataset.loaded = 'true';
      } catch (error) {
        if (chapter !== item || turn !== contentsTurn) return;
        feedback.textContent = friendlyError(error);
        const retry = node('button', 'quiet', '重试目录');
        retry.onclick = () => loadContents(page);
        feedback.append(' ', retry);
        if (!feedback.isConnected) container.prepend(feedback);
      } finally {
        if (chapter === item && turn === contentsTurn) container.removeAttribute('aria-busy');
      }
    }
    panel.dataset.loaded = '';
    filter.value = '';
    filter.oninput = language.onchange = null;
    filter.onkeydown = event => openSingleChapter(event, container, 'a.directory-link');
    language.value = '';
    $('contents').onclick = () => {
      panel.hidden = !panel.hidden;
      $('contents').ariaExpanded = String(!panel.hidden);
      if (!panel.hidden) {
        if (!panel.dataset.loaded) loadContents(chapter.directory_page || 1);
        filter.focus({ preventScroll: true });
      }
    };
    if (tapasWork && item.episode_number && !item.tapasNavigationLoaded) {
      const episode = new URL(item.url).pathname.split('/').at(-1);
      const query = new URLSearchParams({ url: item.series_url, episode, scene: item.episode_number });
      const request = getJson('/api/tapas-navigation?' + query, { signal: chapterEvents.signal })
        .then(data => {
          if (chapter !== item) return;
          const previousDirectoryPage = item.directory_page || 1;
          item.directory_page = data.directory_page;
          for (const direction of ['previous', 'next']) {
            item[direction] = data[direction]?.url || '';
            item[`${direction}_locked`] = data[direction]?.locked || false;
            item[`${direction}_public`] = data[`${direction}_public`]?.url || '';
          }
          item.tapasNavigationLoaded = true;
          if (!panel.hidden && contentsTurn === 1 && item.directory_page !== previousDirectoryPage) {
            loadContents(item.directory_page);
          }
        });
      adjacentRequest = request;
      request.catch(() => {}).finally(() => {
        if (chapter !== item || adjacentRequest !== request) return;
        adjacentRequest = undefined;
        adjacentChapters(title);
        if (item.mode === 'image') {
          updatePager();
          schedulePrefetch();
        }
      });
    } else if (lookupAdjacent || (useDirectoryOrder && !chapter.next)) {
      const request = loadedPage(1);
      adjacentRequest = request;
      request.catch(() => {}).finally(() => {
        if (chapter !== item || adjacentRequest !== request) return;
        adjacentRequest = undefined;
        adjacentChapters(title);
        if (chapter.mode === 'image') {
          updatePager();
          schedulePrefetch();
        }
      });
    }
  }
  if (chapter.title && chapter.title !== title) {
    $('subtitle').textContent = chapter.title + (chapter.scope === 'preview' ? ' · 公开试读' : '');
    $('subtitle').hidden = false;
  } else if (chapter.scope === 'preview') {
    $('subtitle').textContent = '公开试读';
    $('subtitle').hidden = false;
  } else if (chapter.epub) {
    const edition = [
      ...(chapter.epub.creators || []),
      ...(chapter.epub.publishers || []),
      ...(chapter.epub.isbns || []).map(isbn => 'ISBN ' + isbn),
    ];
    if (edition.length) {
      $('subtitle').textContent = edition.join(' · ');
      $('subtitle').hidden = false;
    }
  }
  viewer.hidden = false;
  // 5.0.0-alpha.9：换章后按当前位置刷新返回顶部按钮显隐。
  updateBackToTop();
  setSaved(chapter.saved);
  if (chapter.mode === 'image') showImages();
  else showText();
  refreshOfflineChip();
  if (retainTranslation && chapter.mode === 'image' && !$('auto-translate').checked) {
    $('translations').hidden = false;
    renderTranslation();
  }
  try {
    const bookmarks = setting('bookmarks:' + chapter.id)
      ?? (chapter.previous_id ? setting('bookmarks:' + chapter.previous_id) : null);
    points = JSON.parse(bookmarks) || [];
  } catch {
    points = [];
  }
  renderBookmarks();
  adjacentChapters(title);
}

function finishChapterSwitch() {
  chapterSwitch = undefined;
  $('cancel-chapter').hidden = true;
  $('page-loading').textContent = '';
}

function cancelChapterSwitch() {
  if (!chapterSwitch?.canCancel) return;
  ++chapterTurn;
  directoryFocus = false;
  finishChapterSwitch();
  if (chapter.mode === 'image') schedulePrefetch();
}

$('cancel-chapter').onclick = cancelChapterSwitch;

async function navigateChapter(source, target, { href = '', historyMode = '', title = $('title').textContent } = {}) {
  const turn = ++chapterTurn;
  setReaderState('directory', `正在打开章节${chapterSwitch?.canCancel ? '（可取消）' : ''}`);
  ++pageTurn;
  chapterSwitch = { canCancel: historyMode !== 'pop' && !viewer.hidden };
  $('cancel-chapter').hidden = !chapterSwitch.canCancel;
  requestedPage = currentPage;
  if (translateAfterPage) {
    translateAfterPage = false;
    renderTranslation();
  }
  clearTimeout(prefetchTimer);
  pages.removeAttribute('aria-busy');
  showStatus('');
  const started = Date.now();
  let slowOffer = false;
  const paintLoading = () => {
    const seconds = Math.round((Date.now() - started) / 1000);
    const text = seconds ? `正在打开章节 · ${seconds}s` : '正在打开章节';
    $('page-loading').textContent = text;
    if (viewer.hidden) showStatus(text + (seconds >= 10 ? ' · 来源响应慢' : '') + '…');
    // 3.9.26：一个站卡住时不要让人干等。10 秒后直接给「换源打开」，
    // 不必等它超时报错才看到替代来源。
    if (seconds >= 10 && !slowOffer && turn === chapterTurn) {
      slowOffer = true;
      const button = node('button', 'quiet', '换源打开');
      button.type = 'button';
      button.onclick = async () => {
        button.disabled = true;
        button.textContent = '正在找可读来源…';
        try {
          const data = await getJson('/api/fallback?' + new URLSearchParams({
            title, source: source || '',
          }), {}, 16_000);
          const items = (data.items || []).filter(row => row.url && row.source && row.source !== source);
          if (!items.length) {
            button.textContent = '没有其他可读来源';
            return;
          }
          const best = items[0];
          navigateChapter(best.source, best.url, {
            href: readUrl(best.source, best.url, best.title || title),
            title: best.title || title,
          });
        } catch {
          button.textContent = '换源失败，请重试';
        }
      };
      status.append(document.createTextNode(' '), button);
    }
  };
  paintLoading();
  const loadingTimer = setInterval(paintLoading, 600);
  try {
    const item = await chapterRequest(source, target);
    if (turn !== chapterTurn) return;
    setReaderState('chapter', item.mode === 'chapters' ? '章节目录' : '解析章节');
    if (item.mode === 'image') {
      // 先把章节骨架显示出来，图页在后台加载；不要等所有图都回来才打开。
      // 这样即便第一张图慢，用户也能立即看到章节标题、页码和占位。
      openingPages(item).forEach(index => prepareImage(item, index, true).catch(() => {}));
    }
    if (turn !== chapterTurn) return;
    clearInterval(loadingTimer);
    if (historyMode !== 'pop') history.pushState({}, '', href || readUrl(item.provider, item.url, title));
    finishChapterSwitch();
    openChapter(item, title);
    if (directoryFocus) {
      directoryFocus = false;
      $('contents').focus({ preventScroll: true });
    }
    const startAtTop = item.mode === 'chapters' || (item.mode === 'text' && currentPage === 0)
      || (item.mode === 'image' && (layoutFor(item) !== 'scroll' || startPage(item) === 0));
    if (startAtTop) {
      (item.mode === 'chapters' ? $('heading') : viewer).scrollIntoView({ block: 'start' });
    }
  } catch (error) {
    if (turn !== chapterTurn) return;
    const retry = node('button', 'quiet', '重试打开');
    setReaderState('error', '章节加载失败');
    retry.onclick = () => navigateChapter(source, target, { href, historyMode, title });
    showStatus('章节加载失败 · ' + friendlyError(error));
    status.append(document.createTextNode(' '), retry);
    const alt = offerAlternatives(title || chapter?.title || chapter?.series || '');
    if (alt) status.append(document.createTextNode(' '), alt);
    // 3.9.24：章节直接打不开时自动换源（最多 2 次），不让用户卡在错误页。
    const wanted = title || chapter?.title || chapter?.series || '';
    if (wanted && !localId && autoFallbackCount < AUTO_FALLBACK_LIMIT) {
      autoFallbackCount += 1;
      try {
        const data = await getJson('/api/fallback?' + new URLSearchParams({
          title: wanted, source: source || '',
        }), {}, 16_000);
        const items = (data.items || []).filter(row => row.url && row.source && row.source !== source);
        if (items.length && turn === chapterTurn) {
          const best = items[Math.min(autoFallbackCount - 1, items.length - 1)];
          showStatus(`当前来源打不开这一话，正在换到「${best.source_name || best.source}」…`);
          navigateChapter(best.source, best.url, {
            href: readUrl(best.source, best.url, best.title || wanted),
            title: best.title || wanted,
          });
          return;
        }
      } catch {
        /* 自动换源失败时保留手动入口 */
      }
    }
  } finally {
    clearInterval(loadingTimer);
    if (turn === chapterTurn && chapterSwitch) finishChapterSwitch();
  }
}

function chapterLink(target) {
  const link = target.closest('#viewer a, #directory a');
  if (!link || link.origin !== location.origin || link.pathname !== '/reader') return;
  const query = new URLSearchParams(link.search);
  if (query.has('url') && query.has('source')) return { link, source: query.get('source'), target: query.get('url') };
}

document.addEventListener('click', event => {
  if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
  const choice = chapterLink(event.target);
  if (!choice) return;
  event.preventDefault();
  directoryFocus = Boolean(choice.link.closest('#contents-panel'));
  navigateChapter(choice.source, choice.target, { href: choice.link.href });
});

document.addEventListener('pointerover', event => {
  const choice = chapterLink(event.target);
  if (!choice || choice.link.contains(event.relatedTarget)) return;
  clearTimeout(hoverTimer);
  hoverTimer = setTimeout(() => {
    if (choice.link.matches(':hover')) warmChapter(choice.source, choice.target);
  }, 220);
});

window.addEventListener('popstate', () => {
  // 5.0.0-alpha.10：弹出的是面板历史条目时，关闭面板/译文框即返回，不触发退章重载。
  if (panelHistoryEntry) {
    panelHistoryEntry = false;
    closeReaderPanels();
    return;
  }
  const query = new URLSearchParams(location.search);
  if (!query.has('url')) return location.reload();
  navigateChapter(query.get('source') || '', query.get('url'), { historyMode: 'pop', title: query.get('title') || '' });
});

function renderBookmarks() {
  $('bookmark').ariaPressed = String(points.includes(currentPage));
  $('bookmark').textContent = points.includes(currentPage) ? '已加书签' : '加书签';
  $('bookmarks').textContent = points.length ? `书签 ${points.length}` : '查看书签';
  const panel = $('bookmarks-panel');
  if (panel.hidden) return;
  panel.replaceChildren();
  if (!points.length) panel.append(node('span', '', '这一话还没有书签。'));
  for (const point of points) {
    const jump = node('button', 'quiet', `第 ${point + 1} ${chapter.mode === 'image' ? '页' : '段'}`);
    jump.onclick = () => {
      if (chapter.mode === 'image') showPage(point, true);
      else jumpText(point);
    };
    panel.append(jump);
  }
}

function renderPageIndex() {
  const panel = $('page-index-panel');
  if (panel.hidden) return;
  if (!panel.childElementCount) {
    const buttons = document.createDocumentFragment();
    for (let index = 0; index < chapter.count; index++) {
      const button = node('button', 'quiet', String(index + 1));
      button.setAttribute('aria-label', `第 ${index + 1} 页`);
      button.onclick = () => {
        panel.hidden = true;
        $('page-index').ariaExpanded = 'false';
        $('page-index').focus({ preventScroll: true });
        showPage(index, true);
      };
      buttons.append(button);
    }
    panel.append(buttons);
  }
  panel.querySelector('[aria-current]')?.removeAttribute('aria-current');
  panel.children[currentPage]?.setAttribute('aria-current', 'page');
}

$('page-index').onclick = () => {
  const panel = $('page-index-panel');
  panel.hidden = !panel.hidden;
  $('page-index').ariaExpanded = String(!panel.hidden);
  renderPageIndex();
  if (!panel.hidden) {
    const button = panel.children[currentPage];
    button?.focus({ preventScroll: true });
    button?.scrollIntoView({ block: 'nearest' });
  }
};

$('bookmark').onclick = () => {
  if (points.includes(currentPage)) points = points.filter(point => point !== currentPage);
  else points = [...points, currentPage].sort((a, b) => a - b);
  setting('bookmarks:' + chapter.id, JSON.stringify(points));
  renderBookmarks();
};
$('bookmarks').onclick = () => {
  const panel = $('bookmarks-panel');
  panel.hidden = !panel.hidden;
  $('bookmarks').ariaExpanded = String(!panel.hidden);
  renderBookmarks();
};

function activeSheet() {
  return pages.querySelector(`[data-page="${translationPage}"] .page-sheet`);
}

// ---------- 阅读器 3.0：译文框定位与布局（纯函数，便于单测/静态检查） ----------
function clampRect(rect, width, height) {
  const left = Math.max(0, Math.min(width, rect.left));
  const top = Math.max(0, Math.min(height, rect.top));
  const right = Math.max(0, Math.min(width, rect.right));
  const bottom = Math.max(0, Math.min(height, rect.bottom));
  return { left, top, right: Math.max(left, right), bottom: Math.max(top, bottom) };
}

function boxToPx(box, width, height) {
  if (!Array.isArray(box) || box.length !== 4) return null;
  const [l, t, r, b] = box;
  if (![l, t, r, b].every(n => Number.isFinite(n))) return null;
  const rect = { left: l / 1000 * width, top: t / 1000 * height,
    right: r / 1000 * width, bottom: b / 1000 * height };
  return clampRect(rect, width, height);
}

function rectArea(rect) {
  return Math.max(0, rect.right - rect.left) * Math.max(0, rect.bottom - rect.top);
}

function overlapRect(a, b) {
  const left = Math.max(a.left, b.left);
  const top = Math.max(a.top, b.top);
  const right = Math.min(a.right, b.right);
  const bottom = Math.min(a.bottom, b.bottom);
  if (right <= left || bottom <= top) return null;
  return { left, top, right, bottom };
}

function rectIou(a, b) {
  const ov = overlapRect(a, b);
  if (!ov) return 0;
  const area = rectArea(a) + rectArea(b) - rectArea(ov);
  return rectArea(ov) / Math.max(1, area);
}

// 小译文框落进大气泡时 IoU 仍可能很小，但视觉上已经被遮住；按较小框面积计覆盖率。
function rectCover(a, b) {
  const ov = overlapRect(a, b);
  if (!ov) return 0;
  return rectArea(ov) / Math.max(1, Math.min(rectArea(a), rectArea(b)));
}

function estimateTranslationBox(text, source, width, height, targetWidth) {
  const sourceW = Math.max(0, source.right - source.left);
  const sourceH = Math.max(0, source.bottom - source.top);
  const fontSize = Math.max(8, Math.min(15, Math.floor((sourceH || 24) * 0.48)));
  const boxW = Math.max(48, Math.min(width, targetWidth || Math.max(sourceW, 110)));
  // 预留左右 5px 内边距与边框，避免把恰好等宽的文字挤出横向滚动条。
  const usableW = Math.max(20, boxW - 14);
  const charsPerLine = Math.max(3, Math.floor((usableW / Math.max(6, fontSize)) * 0.84));
  const textLen = Array.from(String(text || '')).length;
  const lines = Math.max(1, Math.ceil(textLen / charsPerLine));
  // 行高约 1.18~1.3 + 上下 4px 内边距 + 2px 边框；标点/英文词换行会比按字符估算更早，
  // 因此按 1.38 倍行高 + 14px 安全余量估算，宁可换槽位/编号也不裁切文字。
  const boxH = Math.min(height, lines * fontSize * 1.38 + 14);
  return { width: boxW, height: boxH, fontSize };
}

// 在源框周边寻找一个不与已放置译文框重叠的空闲槽位；找不到返回 null。
function findFreeSlot(source, estimate, placed, width, height) {
  const w = Math.min(estimate.width, width);
  const h = Math.min(estimate.height, height);
  const candidates = [
    { left: source.left, top: source.bottom + 4 },
    { left: source.left, top: Math.max(0, source.top - h - 4) },
    { left: Math.min(width - w, source.right + 4), top: source.top },
    { left: Math.max(0, source.left - w - 4), top: source.top },
  ];
  for (const base of candidates) {
    // 平移回页面内而不是让 clampRect 截短宽度：若候选槽越界导致宽度缩小，
    // 按原宽度估算的行数/高度会不够，长译文就会在框内被裁切。
    const left = Math.max(0, Math.min(width - w, base.left));
    const top = Math.max(0, Math.min(height - h, base.top));
    const rect = { left, top, right: left + w, bottom: top + h };
    if (rect.right - rect.left < w * 0.99 || rect.bottom - rect.top < h * 0.99) continue;
    const hits = placed.some(placedRect => rectIou(rect, placedRect) > 0.18
      || rectCover(rect, placedRect) > 0.12);
    if (!hits) return rect;
  }
  return null;
}

/**
 * 多译文框布局：把每条译文绑定到自己的原文框/段落区域。
 * 返回 placements: [{index, mode, source, rect, estimate}]
 * mode: inline（落在源框内）/ side（源框旁空闲槽位，不遮原文）/ number（回退编号圆点）/ none（无绑定区域）。
 * 保证：side/inline 译文框两两 IoU 不超过阈值，且不会被裁到页面外。
 */
function layoutTranslationBoxes(lines, width, height) {
  const inlineMin = { w: 54, h: 20 };
  const placements = [];
  const placed = [];
  (lines || []).forEach((line, index) => {
    const source = boxToPx(line.box, width, height);
    if (!source) {
      placements.push({ index, mode: 'none', source: null, rect: null, estimate: null });
      return;
    }
    const sourceW = source.right - source.left;
    const sourceH = source.bottom - source.top;
    const inlineEstimate = estimateTranslationBox(line.zh, source, width, height, sourceW);
    const sideEstimate = estimateTranslationBox(line.zh, source, width, height, Math.min(132, Math.max(96, width * 0.46)));
    let mode = 'number';
    let rect = null;
    let estimate = inlineEstimate;
    if (sourceW >= inlineMin.w && sourceH >= inlineMin.h && inlineEstimate.height <= sourceH + 2) {
      const inlineRect = clampRect(source, width, height);
      const clash = placed.some(pr => rectIou(inlineRect, pr) > 0.35
        || rectCover(inlineRect, pr) > 0.12);
      if (!clash) {
        mode = 'inline';
        rect = inlineRect;
      } else {
        const slot = findFreeSlot(source, sideEstimate, placed, width, height);
        if (slot) { mode = 'side'; rect = slot; estimate = sideEstimate; }
      }
    } else {
      const slot = findFreeSlot(source, sideEstimate, placed, width, height);
      if (slot) { mode = 'side'; rect = slot; estimate = sideEstimate; }
    }
    if (rect) placed.push(rect);
    placements.push({ index, mode, source, rect, estimate });
  });
  return placements;
}

function renderMarkers() {
  pages.querySelectorAll('.translation-marker').forEach(marker => marker.remove());
  const panelOpen = !$('translations').hidden;
  const auto = $('auto-translate').checked;
  // 自动翻译在后台跑时（面板收起），译文直接叠在漫画页上，这是自动译的主要看法。
  if (picking || (!panelOpen && !auto)) return;
  if (!$('show-boxes').checked && !$('inline-text').checked) return;
  const inline = $('inline-text').checked || (auto && !panelOpen);
  for (const [page, data] of translations) {
    if (!data.lines?.length) continue;
    const sheet = pages.querySelector(`[data-page="${page}"] .page-sheet`);
    if (!sheet) continue;
    const width = sheet.clientWidth || 1;
    const height = sheet.clientHeight || 1;
    const placements = layoutTranslationBoxes(data.lines, width, height);
    data.lines.forEach((line, index) => {
      const placement = placements[index];
      if (!placement || !placement.rect) return;
      const { mode, rect, source, estimate } = placement;
      const showInline = inline && (mode === 'inline' || mode === 'side');
      const cls = 'translation-marker' + (showInline ? ' inline' + (mode === 'side' ? ' side' : '') : ' numbered');
      const marker = node('button', cls, showInline ? line.zh : String(index + 1));
      marker.dataset.line = index;
      marker.dataset.box = JSON.stringify(line.box || null);
      marker.title = line.zh;
      marker.ariaLabel = `第 ${page + 1} 页译文 ${index + 1}，${line.zh}`;
      marker.ariaPressed = String(page === translationPage && index === selectedLine);
      if (showInline) {
        const fontSize = estimate?.fontSize || 12;
        const rw = Math.max(0, rect.right - rect.left);
        const rh = Math.max(0, rect.bottom - rect.top);
        marker.style.left = rect.left / width * 100 + '%';
        marker.style.top = rect.top / height * 100 + '%';
        // boxToPx 返回 {left, top, right, bottom}，没有 width/height 属性；
        // 之前用 rect.width/rect.height 得到 NaN，CSS 退化为 auto 宽度，长译文横向撑开并压住相邻框。
        marker.style.width = Math.max(12, rw / width * 100) + '%';
        marker.style.height = Math.max(12, rh) + 'px';
        marker.style.fontSize = fontSize + 'px';
        marker.style.lineHeight = Math.max(1.05, Math.min(1.3, rh / Math.max(1, fontSize * 1.18))) + '';
      } else {
        // 编号回退：圆点落在源框中心，碰撞由视觉层级兜底，不承载译文文本。
        const px = (source.left + source.right) / 2;
        const py = (source.top + source.bottom) / 2;
        const x = Math.max(14, Math.min(width - 14, px));
        const y = Math.max(14, Math.min(height - 14, py));
        marker.style.left = (x / width * 100) + '%';
        marker.style.top = (y / height * 100) + '%';
      }
      marker.addEventListener('click', () => {
        if (page !== translationPage) {
          translationPage = page;
          selectedLine = index;
          renderTranslation();
          activeSheet()?.querySelector(`[data-line="${index}"]`)?.focus({ preventScroll: true });
        }
        selectLine(index, true);
      });
      sheet.append(marker);
    });
  }
}

// 5.0.0-alpha.6：边缘点按翻页判定（纯函数，便于单测）。
// 返回 -1 上一页 / 1 下一页 / 0 中部不翻页；rtl 方向左右对调。
function zoneTapDirection(clientX, rect, rtl) {
  if (!rect || !rect.width) return 0;
  const ratio = (clientX - rect.left) / rect.width;
  const edge = Math.min(0.18, 72 / rect.width);
  let dir = 0;
  if (ratio < edge) dir = -1;
  else if (ratio > 1 - edge) dir = 1;
  return rtl ? -dir : dir;
}

// 5.0.0-alpha.14：翻页滑动手势纯判定（便于离线单测/基准）。
// 返回 {active, axis, direction, dx, dy}；axis 为 x/y，direction 1 下一页 / -1 上一页。
function classifyPageGesture(start, end, opts = {}) {
  const axisThreshold = Number(opts.axisThreshold ?? 8);
  const swipeThreshold = Number(opts.swipeThreshold ?? 45);
  if (!start || !end) return { active: false, axis: '', direction: 0, dx: 0, dy: 0 };
  const dx = end.x - start.x, dy = end.y - start.y;
  if (Math.abs(dx) < axisThreshold && Math.abs(dy) < axisThreshold) {
    return { active: false, axis: '', direction: 0, dx, dy };
  }
  const axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
  if (axis === 'y' || Math.abs(dx) < swipeThreshold || Math.abs(dy) > Math.abs(dx) / 2) {
    return { active: false, axis, direction: 0, dx, dy };
  }
  const forward = opts.rtl ? dx > 0 : dx < 0;
  return { active: true, axis, direction: forward ? 1 : -1, dx, dy };
}

// 显示模式：标准 SDR / 高动态（模拟色彩风格，WebView 无真 HDR 色调映射）。非法值回退标准。
const DISPLAY_MODES = new Set(['standard', 'vivid']);
function normalizeDisplayMode(raw) { return DISPLAY_MODES.has(raw) ? raw : 'standard'; }

// 滚动位置记忆：比例夹到 0~1，非法值回退 0。
function clampScrollRatio(ratio) {
  const n = Number(ratio);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(1, n));
}

// 译文面板可拖高度夹取：120px ~ 72% 视口高；非法值回退 120。
function clampPanelHeight(height, viewport) {
  const n = Number(height);
  const v = Number(viewport);
  const max = Number.isFinite(v) && v > 0 ? v * 0.72 : 500;
  if (!Number.isFinite(n)) return 120;
  return Math.max(120, Math.min(max, n));
}

window.MJReader3 = { layoutTranslationBoxes, boxToPx, rectIou, estimateTranslationBox, findFreeSlot,
  zoneTapDirection, classifyPageGesture, normalizeDisplayMode, clampScrollRatio, clampPanelHeight,
  validTextCheckpoint, recordTextCheckpoint, dropTextCheckpoint };

function selectLine(index, focusText) {
  selectedLine = index;
  [...$('translation-lines').children].forEach((item, position) => item.classList.toggle('selected', position === index));
  for (const [position, line] of (translations.get(translationPage)?.lines || []).entries()) {
    if (!line.box) continue;
    const marker = activeSheet()?.querySelector(`[data-line="${position}"]`);
    if (marker) marker.ariaPressed = String(position === index);
  }
  if (focusText) $('translation-lines').children[index]?.scrollIntoView({ block: 'nearest' });
}

function renderTranslation() {
  const panel = $('translations');
  const data = translations.get(translationPage);
  const parent = $('translation-lines');
  $('translate').ariaPressed = String(!panel.hidden);
  if (translateAfterPage) {
    $('translation-title').textContent = `第 ${requestedPage + 1} 页 · ${translationLabels[translationLanguage][1]}`;
    $('translation-state').textContent = '图页加载后开始翻译…';
    $('retry-translation').hidden = true;
    parent.replaceChildren();
    return;
  }
  $('translation-title').textContent = `第 ${translationPage + 1} 页 · ${translationLabels[translationLanguage][1]}`;
  $('translation-state').textContent = data?.note || (data?.lines?.length
    ? '点击编号对照原文，或框选小字重新识别。'
    : data ? '未识别到对白。可以重试、切换原文语言或框选。' : '点击工具栏翻译当前页。');
  $('retry-translation').hidden = data?.retry === undefined;
  parent.replaceChildren();
  for (const [index, line] of (data?.lines || []).entries()) {
    const entry = node('li', index === selectedLine ? 'selected' : '');
    const target = node('button', 'translation-line', line.zh);
    target.onclick = () => selectLine(index, false);
    entry.append(target, node('div', 'translation-original', line.jp));
    parent.append(entry);
  }
  renderMarkers();
}

function translatePage(region, refresh = false, background = false) {
  const page = translationPage;
  if (!background) $('translations').hidden = false;
  const cached = translations.get(page);
  if (!refresh && !region && cached?.complete && cached.lines.length && cached.retry === undefined) {
    waitingTranslation = undefined;
    if (!background) renderTranslation(); else renderMarkers();
    return;
  }
  if (activeTranslation) {
    const samePage = activeTranslation.visit === chapterEvents && activeTranslation.page === page;
    if (!samePage || region || refresh) {
      waitingTranslation = { page, region, refresh, background };
    } else if (waitingTranslation?.page !== page) {
      waitingTranslation = undefined;
    }
    if (!background) renderTranslation();
    if (waitingTranslation && !background) {
      $('translation-state').textContent = samePage ? '当前页已排队重新识别…' : '正在翻译另一页，当前页已排队…';
    }
    return;
  }
  runTranslation(page, region, refresh, background);
}

async function runTranslation(page, region, refresh, background = false) {
  const item = chapter;
  const visit = chapterEvents;
  const request = { page, visit };
  activeTranslation = request;
  $('translation-language').disabled = true;
  const cached = translations.get(page);
  const previous = cached?.lines || [];
  if (!background) {
    translations.set(page, { ...cached, lines: previous, retry: undefined,
      note: region ? '正在识别选区…' : '正在本机翻译，首次启动模型可能稍慢…' });
    renderTranslation();
  } else {
    markAutoState('busy');
  }
  try {
    const options = {
      method: 'POST', headers: { 'X-Mangjuan': 'reader', 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: item.id, page, region, refresh, source: item.provider,
        url: item.url || '', language: translationLanguage }),
    };
    let data;
    for (const delay of [1800, 4200, 0]) {
      try {
        data = await getJson('/api/translate', options);
        break;
      } catch (error) {
        if (error.status !== 429 || !delay) throw error;
        if (visit !== chapterEvents) return;
        translations.set(page, { ...cached, lines: previous, retry: undefined, note: '本机翻译繁忙，正在等待空位…' });
        if (!background) renderTranslation(); else markAutoState('busy');
        await new Promise(resolve => setTimeout(resolve, delay));
        if (visit !== chapterEvents) return;
        if (page !== translationPage || (!$('translations').hidden === false && !$('auto-translate').checked)) {
          if (cached) translations.set(page, cached);
          else translations.delete(page);
          return;
        }
      }
    }
    if (visit !== chapterEvents) return;
    if (!data.lines.length || data.retained) {
      const retained = data.retained && !previous.length ? data.lines : previous;
      translations.set(page, { ...cached, lines: retained, retry: region || null,
        note: retained.length ? '本次未识别到文字，正在显示上次译文。'
          : region ? '选区内未识别到可翻译的文字。' : '未识别到可翻译的对白。可以重试、切换原文语言或框选。' });
    } else {
      const lines = region ? previous.concat(data.lines.filter(line => !previous.some(prior =>
        prior.jp === line.jp && JSON.stringify(prior.box) === JSON.stringify(line.box)))) : data.lines;
      translations.set(page, { lines, complete: !region || cached?.complete });
    }
  } catch (error) {
    if (visit !== chapterEvents) return;
    translations.set(page, { ...cached, lines: previous, retry: region || null,
      note: error instanceof TypeError ? '连接漫卷失败，请重试。' : error.message });
    // 自动翻译遇到网络抖动时静默重试一次，避免翻页后空白。
    if (background && page === translationPage && $('auto-translate').checked) {
      setTimeout(() => {
        if (page === translationPage && $('auto-translate').checked) translatePage(undefined, true, true);
      }, 2600);
    }
  } finally {
    activeTranslation = undefined;
    $('translation-language').disabled = false;
    const waiting = waitingTranslation;
    waitingTranslation = undefined;
    if (!background || !$('translations').hidden) renderTranslation();
    renderMarkers();
    if (background) markAutoState(translations.get(page)?.complete ? 'ready' : 'busy');
    const canContinue = !$('translations').hidden || $('auto-translate').checked;
    if (waiting?.page === translationPage && canContinue) {
      translatePage(waiting.region, waiting.refresh, waiting.background ?? background);
    }
  }
}

function setPicking(active) {
  picking = active;
  selection?.box.remove();
  selection = null;
  for (const sheet of pages.querySelectorAll('.picking')) sheet.classList.remove('picking');
  if (active) activeSheet()?.classList.add('picking');
  $('pick-region').textContent = active ? '取消框选' : '框选翻译';
  renderMarkers();
}

// 5.0.0-alpha.10：返回键处理钩子。供 WebBridge/系统返回键在退章前先关闭浮层；
// 已处理浮层返回 true，未处理返回 false（保持既有退章/退出流程）。
window.MJReaderBack = {
  handleBack() {
    if (picking) { setPicking(false); renderTranslation(); renderMarkers(); return true; }
    if (readerPanelOpen()) { closeReaderPanels(); return true; }
    return false;
  }
};

window.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  if (chapterSwitch?.canCancel) {
    cancelChapterSwitch();
  } else if (picking) {
    setPicking(false);
    renderTranslation();
  } else if (!$('contents-panel').hidden) {
    $('close-contents').click();
  } else if (!document.fullscreenElement && !$('translations').hidden) {
    $('close-translation').click();
  }
});

function regionPoint(event, bounds) {
  return [event.clientX - bounds.left, event.clientY - bounds.top].map((point, index) =>
    Math.max(0, Math.min(1000, Math.round(point * 1000 / (index ? bounds.height : bounds.width)))));
}

// —— 翻页自动翻译 ——
// 自动译是独立于翻译面板的常驻状态：开启后翻到哪页就翻哪页，
// 译文直接叠在漫画页上（页内译文），不需要面板一直开着。

function markAutoState(state) {
  const button = $('auto-translate-btn');
  if (!button) return;
  button.dataset.state = state;
  button.title = state === 'busy' ? '正在翻译当前页…' : '翻页时自动翻译当前页，并提前翻好后面几页';
}

function syncAutoTranslateButton() {
  const button = $('auto-translate-btn');
  if (!button) return;
  const on = $('auto-translate').checked;
  button.hidden = !chapter || chapter.mode !== 'image';
  button.ariaPressed = String(on);
  button.textContent = on ? '自动译 · 开' : '自动译';
  button.dataset.on = on ? '1' : '0';
  if (!on) button.dataset.state = 'off';
}

function autoTranslateCurrent() {
  if (!chapter || chapter.mode !== 'image' || !$('auto-translate').checked) return;
  if (pages.hasAttribute('aria-busy')) { translateAfterPage = true; return; }
  const background = $('translations').hidden;
  // 双页排版时两页一起翻，否则右页会空着。
  const targets = $('layout').value === 'spread' ? [currentPage, spreadEnd()] : [currentPage];
  for (const target of targets) {
    translationPage = target;
    translatePage(undefined, false, background);
  }
  translationPage = currentPage;
  scheduleTranslationAhead();
}

// 翻页后把前方若干页丢给后台预翻译，翻到即命中缓存，几乎零等待。
function scheduleTranslationAhead(immediate = false) {
  clearTimeout(aheadTimer);
  if (!chapter || chapter.mode !== 'image' || !$('auto-translate').checked) return;
  const run = () => {
    const item = chapter;
    if (!item || item.mode !== 'image' || !$('auto-translate').checked) return;
    const start = Math.max(0, currentPage);
    if (start >= item.count - 1) return;
    const signature = `${item.id}:${Math.floor(start / 6)}:${translationLanguage}`;
    if (signature === aheadSignature) return;
    aheadSignature = signature;
    const pagesAhead = Array.from({ length: Math.min(18, item.count - start) }, (_, index) => start + index);
    getJson('/api/translate/prefetch', {
      method: 'POST', headers: { 'X-Mangjuan': 'reader', 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: item.id, source: item.provider, url: item.url || '',
        language: translationLanguage, pages: pagesAhead }),
    }).catch(() => {});
  };
  if (immediate) run();
  else aheadTimer = setTimeout(run, 900);
}

function translateCurrentPage() {
  if (pages.hasAttribute('aria-busy')) {
    translateAfterPage = true;
    $('translations').hidden = false;
    renderTranslation();
    return;
  }
  translatePage();
}
$('translate').onclick = translateCurrentPage;
$('translation-language').onchange = () => {
  translationLanguage = $('translation-language').value;
  $('translate').textContent = translationLabels[translationLanguage][0];
  translations.clear();
  selectedLine = -1;
  setPicking(false);
  translatePage();
};
$('retry-translation').onclick = () => translatePage(translations.get(translationPage)?.retry, true);
$('translate-other').onclick = () => {
  setPicking(false);
  translationPage = translationPage === currentPage ? spreadEnd() : currentPage;
  selectedLine = -1;
  translatePage();
};
$('show-boxes').onchange = renderMarkers;
$('inline-text').checked = setting('inline-text') === 'true';
$('inline-text').onchange = () => {
  setting('inline-text', $('inline-text').checked);
  renderMarkers();
};
$('auto-translate').checked = setting('auto-translate') === 'true';
$('auto-translate').onchange = () => {
  setting('auto-translate', $('auto-translate').checked);
  syncAutoTranslateButton();
  renderMarkers();
  if ($('auto-translate').checked) {
    aheadSignature = '';
    autoTranslateCurrent();
  } else {
    markAutoState('off');
  }
};
$('auto-translate-btn').onclick = () => {
  $('auto-translate').checked = !$('auto-translate').checked;
  $('auto-translate').onchange();
};

// 预翻译本话：把整话提前翻好写进缓存，翻到那一页秒出。
let prefetchPoll;
$('prefetch-translation').onclick = async () => {
  const item = chapter;
  if (!item || item.mode !== 'image') return;
  const button = $('prefetch-translation');
  button.disabled = true;
  const visit = chapterEvents;
  try {
    const pages = Array.from({ length: item.count }, (_, index) => index);
    const data = await getJson('/api/translate/prefetch', {
      method: 'POST', headers: { 'X-Mangjuan': 'reader', 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: item.id, source: item.provider, url: item.url || '',
        language: translationLanguage, pages }),
    });
    $('translation-state').textContent = `预翻译已启动：共 ${data.total} 页，后台逐页翻好缓存。`;
    clearInterval(prefetchPoll);
    prefetchPoll = setInterval(async () => {
      if (visit !== chapterEvents || $('translations').hidden) { clearInterval(prefetchPoll); button.disabled = false; return; }
      try {
        const state = await getJson('/api/translate/prefetch-status?id=' + encodeURIComponent(item.id));
        $('translation-state').textContent = `预翻译 ${state.done}/${state.total} 页`
          + (state.failed ? `（${state.failed} 页失败）` : '') + (state.running ? '…' : ' · 完成');
        if (!state.running) { clearInterval(prefetchPoll); button.disabled = false; }
      } catch { clearInterval(prefetchPoll); button.disabled = false; }
    }, 2500);
  } catch (error) {
    $('translation-state').textContent = '预翻译启动失败：' + error.message;
    button.disabled = false;
  }
};

// 侧边悬浮导航：连续滚动时随时呼出目录 / 查看阅读节点。
$('side-nav').onclick = () => {
  const contents = $('contents');
  if (!contents.hidden) contents.click();
  else $('bookmarks').click();
};
$('close-translation').onclick = () => {
  $('translations').hidden = true;
  // 收起面板不再顺带关掉自动译——两者是独立开关，面板只是对照原文用的。
  waitingTranslation = undefined;
  translateAfterPage = false;
  setPicking(false);
  renderTranslation();
  renderMarkers();
};

// 5.0.0-alpha.6：译文面板可折叠（状态跨翻页保留）、窄屏/触屏可拖动调高。
(() => {
  const panel = $('translations');
  const collapseBtn = $('translation-collapse');
  const grip = $('translation-grip');
  if (!panel || !collapseBtn) return;

  function syncCollapse() {
    const collapsed = panel.dataset.collapsed === '1';
    collapseBtn.textContent = collapsed ? '展开' : '收起';
    collapseBtn.setAttribute('aria-expanded', String(!collapsed));
  }
  panel.dataset.collapsed = setting('translation-collapsed') === '1' ? '1' : '0';
  syncCollapse();

  collapseBtn.onclick = () => {
    panel.dataset.collapsed = panel.dataset.collapsed === '1' ? '0' : '1';
    setting('translation-collapsed', panel.dataset.collapsed);
    syncCollapse();
  };

  const savedHeight = Number(setting('translation-panel-height'));
  if (savedHeight >= 120) {
    panel.style.setProperty('--panel-height', Math.round(savedHeight) + 'px');
    panel.dataset.panelHeight = '1';
  }

  // 5.0.0-alpha.12：把手命中/捕获加固；PointerEvent 不可用的旧 WebView 回落 touch 事件；
  // 空列表下面板走显式高度，拖高与拖低都能观测到 offsetHeight 变化。
  let drag = null;
  function startDrag(clientY, height) {
    drag = { startY: clientY, height };
  }
  function moveDrag(clientY) {
    if (!drag) return;
    const next = clampPanelHeight(drag.height + (drag.startY - clientY), window.innerHeight || 600);
    panel.style.setProperty('--panel-height', Math.round(next) + 'px');
    panel.dataset.panelHeight = '1';
  }
  function endDrag() {
    if (!drag) return;
    drag = null;
    setting('translation-panel-height', String(panel.offsetHeight));
  }
  if (grip) {
    if (typeof window.PointerEvent !== 'undefined') {
      grip.addEventListener('pointerdown', event => {
        event.preventDefault();
        startDrag(event.clientY, panel.offsetHeight);
        try { grip.setPointerCapture(event.pointerId); } catch (_) { /* 旧 WebView 无捕获 */ }
      });
      grip.addEventListener('pointermove', event => {
        if (!drag) return;
        event.preventDefault();
        moveDrag(event.clientY);
      });
      grip.addEventListener('pointerup', event => {
        try { grip.releasePointerCapture(event.pointerId); } catch (_) { /* 未捕获 */ }
        endDrag();
      });
      grip.addEventListener('pointercancel', () => { drag = null; });
    } else {
      grip.addEventListener('touchstart', event => {
        event.preventDefault();
        const t = event.touches[0];
        startDrag(t.clientY, panel.offsetHeight);
      }, { passive: false });
      grip.addEventListener('touchmove', event => {
        if (!drag) return;
        event.preventDefault();
        const t = event.touches[0];
        moveDrag(t.clientY);
      }, { passive: false });
      grip.addEventListener('touchend', endDrag);
      grip.addEventListener('touchcancel', () => { drag = null; });
    }
  }
})();
$('pick-region').onclick = () => {
  if (!picking && !activeSheet()?.querySelector('img')?.naturalWidth) {
    $('translation-state').textContent = '图片加载后即可框选对白。';
    return;
  }
  setPicking(!picking);
  if (picking) $('translation-state').textContent = '在当前漫画页上拖出对白范围。';
  else renderTranslation();
};
pages.addEventListener('pointerdown', event => {
  const sheet = event.target.closest('.page-sheet.picking');
  if (!sheet || event.button !== 0) return;
  event.preventDefault();
  const bounds = sheet.getBoundingClientRect();
  const coords = regionPoint(event, bounds);
  const box = node('div', 'region-box');
  sheet.append(box);
  sheet.setPointerCapture(event.pointerId);
  selection = { box, bounds, coords, pointer: event.pointerId };
});
pages.addEventListener('pointermove', event => {
  if (!selection || event.pointerId !== selection.pointer) return;
  const [x, y] = regionPoint(event, selection.bounds);
  const [left, top] = selection.coords;
  Object.assign(selection.box.style, {
    left: Math.min(x, left) / 10 + '%', top: Math.min(y, top) / 10 + '%',
    width: Math.abs(x - left) / 10 + '%', height: Math.abs(y - top) / 10 + '%',
  });
});
pages.addEventListener('pointerup', event => {
  if (!selection || event.pointerId !== selection.pointer) return;
  const [x, y] = regionPoint(event, selection.bounds);
  const [left, top] = selection.coords;
  setPicking(false);
  if (Math.abs(x - left) >= 10 && Math.abs(y - top) >= 10) {
    translatePage([Math.min(x, left), Math.min(y, top), Math.max(x, left), Math.max(y, top)]);
  } else {
    $('translation-state').textContent = '选区太小，请重新框选。';
  }
});
pages.addEventListener('pointercancel', () => setPicking(false));

$('save').addEventListener('click', async () => {
  const item = chapter;
  $('save').disabled = true;
  showStatus(chapter.count ? `正在保存 ${chapter.count} 页…` : '正在保存正文…');
  try {
    await getJson('/api/save?id=' + encodeURIComponent(chapter.id), {
      method: 'POST', headers: { 'X-Mangjuan': 'reader' },
    });
    if (chapter !== item) return;
    setSaved(true);
    showStatus('已保存到本机书架', true);
  } catch (error) {
    if (chapter === item) showStatus('保存失败 · ' + error.message, true);
  } finally {
    $('save').disabled = false;
  }
});

$('fullscreen').addEventListener('click', async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await viewer.requestFullscreen();
  } catch {
    showStatus('当前浏览器无法切换全屏', true);
  }
});
$('reader-theme').value = setting('reader-theme') || 'dark';
// 5.0.0-alpha.10：阅读器主题对应的状态栏/主题色，跟随纸色切换，避免深色页配浅色状态栏。
const READER_THEME_COLORS = { dark: '#141719', sepia: '#211a14', light: '#eff1ec', eye: '#dde8d6' };
function syncThemeColorMeta() {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (!meta) return;
  const color = READER_THEME_COLORS[$('reader-theme').value];
  if (color) meta.setAttribute('content', color);
}
function setReaderTheme() {
  document.documentElement.dataset.readerTheme = $('reader-theme').value;
  setting('reader-theme', $('reader-theme').value);
  syncThemeColorMeta();
}
$('reader-theme').onchange = setReaderTheme;
setReaderTheme();
syncThemeColorMeta();
$('reading-options').onclick = () => {
  const settings = $('reading-settings');
  settings.hidden = !settings.hidden;
  $('reading-options').ariaExpanded = String(!settings.hidden);
};
$('close-contents').onclick = () => {
  $('contents').click();
  $('contents').focus();
};
document.addEventListener('fullscreenchange', () => {
  $('fullscreen').textContent = document.fullscreenElement ? '退出全屏' : '全屏 ⛶';
  if (chapter?.mode === 'image' && $('layout').value === 'scroll') showPage(currentPage, true);
});
window.addEventListener('scroll', updateOnScroll, { passive: true });
viewer.addEventListener('scroll', updateOnScroll, { passive: true });
// 关闭 / 退出阅读器时尽力删除当前文字章断点；非阻塞、失败静默。
const dropCheckpointOnClose = () => {
  if (chapter && chapter.mode === 'text') dropTextCheckpoint(chapter);
};
window.addEventListener('pagehide', dropCheckpointOnClose);
window.addEventListener('beforeunload', dropCheckpointOnClose);

// 5.0.0-alpha.9：返回顶部悬浮按钮。滚动超过约一屏才显示；书架页、专注阅读、
// 切换章节后隐藏。按钮只做平滑回顶，不参与翻页/选区/译文手势，与断点回写互不干扰。
const backToTop = $('back-to-top');
function updateBackToTop() {
  if (!backToTop) return;
  const inReader = !viewer.hidden;
  const inFocus = document.body.classList.contains('focus-reading');
  const scrolled = window.scrollY > Math.max(240, window.innerHeight * 0.6);
  backToTop.hidden = !(inReader && !inFocus && scrolled);
}
window.addEventListener('scroll', updateBackToTop, { passive: true });
if (backToTop) {
  backToTop.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));
}
// 面板开合后同步历史条目：委托点击，在各面板按钮自身处理器之后执行。
document.addEventListener('click', syncPanelHistory);

$('open-link').addEventListener('submit', event => {
  event.preventDefault();
  location.href = readUrl('', $('link-input').value.trim());
});

$('import-file').onclick = async () => {
  const file = $('local-file').files[0];
  if (!file) {
    showStatus('请选择一个文件', true);
    return;
  }
  const button = $('import-file');
  button.disabled = true;
  showStatus('正在导入本机文件…');
  try {
    const item = await getJson('/api/import?' + new URLSearchParams({ name: file.name }), {
      method: 'POST', headers: { 'X-Mangjuan': 'reader', 'Content-Type': 'application/octet-stream' }, body: file,
    });
    location.href = '/reader?local=' + encodeURIComponent(item.id);
  } catch (error) {
    showStatus(friendlyError(error));
    button.disabled = false;
  }
};

async function initialize() {
  if (fromSearch) $('back').href = '/?' + new URLSearchParams({ q: fromSearch });
  if (url) {
    $('title').textContent = params.get('title') || '阅读器';
    if (url.startsWith('https://')) {
      $('original').href = url;
      $('original').hidden = false;
    }
  }
  try {
    const sourceList = getJson('/api/sources').then(rows => { sources = rows; }).catch(() => {});
    if (url || localId) {
      showStatus('正在读取章节…');
      const item = await (localId ? getJson('/api/local?id=' + encodeURIComponent(localId)) : openTarget(params.get('source') || '', url));
      // 目录/作品页接口回包可能不带 provider；回退到 URL 上的 source，否则目录行
      // 会生成 source=undefined 的链接，章节与目录抽屉（#contents）都拿不到来源。
      if (item && !item.provider) item.provider = params.get('source') || '';
      await sourceList;
      openChapter(item, params.get('title'));
    } else {
      await sourceList;
      await library();
    }
  } catch (error) {
    showStatus(friendlyError(error));
    if (url || localId) {
      const retry = node('button', 'quiet', '重新打开章节');
      retry.onclick = () => location.reload();
      status.append(document.createTextNode(' '), retry);
      const alt = offerAlternatives(params.get('title') || '');
      if (alt) status.append(document.createTextNode(' '), alt);
    }
  }
}

initialize();

// 3.7：右下角页码悬浮球可自由拖动，位置按视口比例保存，横竖屏都落在可见区域。
(() => {
  const ball = document.getElementById('side-nav');
  if (!ball) return;
  const KEY = 'mangjuan:side-nav-pos';
  const MARGIN = 8;
  let dragging = false;
  let moved = false;
  let startX = 0, startY = 0, originX = 0, originY = 0;
  let justDragged = 0;

  function clamp(x, y) {
    const maxX = window.innerWidth - ball.offsetWidth - MARGIN;
    const maxY = window.innerHeight - ball.offsetHeight - MARGIN;
    return [Math.min(Math.max(MARGIN, x), Math.max(MARGIN, maxX)),
            Math.min(Math.max(MARGIN, y), Math.max(MARGIN, maxY))];
  }

  function place(x, y, save = false) {
    const [left, top] = clamp(x, y);
    ball.style.left = left + 'px';
    ball.style.top = top + 'px';
    ball.style.right = 'auto';
    ball.style.bottom = 'auto';
    if (save && window.innerWidth && window.innerHeight) {
      try {
        localStorage.setItem(KEY, JSON.stringify({
          x: left / Math.max(1, window.innerWidth - ball.offsetWidth),
          y: top / Math.max(1, window.innerHeight - ball.offsetHeight),
        }));
      } catch { /* 本地存储不可用就不记 */ }
    }
  }

  function restore() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { saved = null; }
    if (!saved || typeof saved.x !== 'number' || typeof saved.y !== 'number') return;
    place(saved.x * Math.max(0, window.innerWidth - ball.offsetWidth),
          saved.y * Math.max(0, window.innerHeight - ball.offsetHeight));
  }

  ball.addEventListener('pointerdown', event => {
    if (event.button !== 0 && event.pointerType === 'mouse') return;
    dragging = true;
    moved = false;
    startX = event.clientX;
    startY = event.clientY;
    const rect = ball.getBoundingClientRect();
    originX = rect.left;
    originY = rect.top;
    ball.setPointerCapture?.(event.pointerId);
  });

  ball.addEventListener('pointermove', event => {
    if (!dragging) return;
    const dx = event.clientX - startX;
    const dy = event.clientY - startY;
    if (!moved && Math.hypot(dx, dy) < 5) return;
    if (!moved) ball.classList.add('dragging');
    moved = true;
    event.preventDefault();
    place(originX + dx, originY + dy);
  });

  function finish(event) {
    if (!dragging) return;
    dragging = false;
    ball.classList.remove('dragging');
    ball.releasePointerCapture?.(event.pointerId);
    if (moved) {
      const rect = ball.getBoundingClientRect();
      place(rect.left, rect.top, true);
      justDragged = Date.now();
    }
  }
  ball.addEventListener('pointerup', finish);
  ball.addEventListener('pointercancel', finish);

  // 拖动结束时浏览器仍会补一次 click，这里拦掉，避免误开目录。
  ball.addEventListener('click', event => {
    if (Date.now() - justDragged > 350) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  window.addEventListener('resize', () => {
    const rect = ball.getBoundingClientRect();
    if (rect.left || rect.top) place(rect.left, rect.top);
  });
  restore();
})();

// ---- 阅读专用模式：护眼暖度 / 专注 / 自动播放（区域、页码、速度） ----
(() => {
  const appFont = setting('app-font');
  if (appFont) document.documentElement.dataset.mjFont = appFont;
  const eye = $('eye-care');
  const speed = $('auto-speed');
  const autoButton = $('auto-play');
  const status = $('auto-status');
  const region = $('auto-region');
  const count = $('auto-count');
  let timer = null;
  let busy = false;
  let playing = false;
  let eyeSent = false;

  function eyeCare() {
    const amount = Math.max(0, Math.min(100, Number(eye.value) || 0)) / 100;
    for (const id of ['prose', 'pages']) {
      const target = $(id);
      target.style.setProperty('--eye-warmth', String(amount));
      target.dataset.eye = amount > 0 ? '1' : '0';
    }
    setting('eye-care', eye.value);
    if (amount > 0 && !eyeSent) {
      eyeSent = true;
      window.MjAchievements?.record?.('eyecare');
    }
  }
  eye.value = setting('eye-care') || '0';
  eye.addEventListener('input', eyeCare, { passive: true });
  eyeCare();

  speed.value = setting('auto-speed') || '5';
  const speedLabel = $('auto-speed-value');
  function paintSpeed() {
    speedLabel.textContent = speed.value;
    setting('auto-speed', speed.value);
  }
  speed.addEventListener('input', paintSpeed);
  paintSpeed();

  function delay() { return 1200 + (10 - Number(speed.value)) * 800; }

  function pageRegion() {
    const layout = $('layout').value;
    const total = Math.max(1, Number(chapter?.count) || 1);
    if (layout !== 'scroll') {
      return `第 ${Math.min(total, currentPage + 1)}/${total} 页`;
    }
    const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const ratio = Math.max(0, Math.min(1, window.scrollY / max));
    const page = Math.max(1, Math.min(total, Math.round(ratio * total) || 1));
    const zone = ratio < .34 ? '上部' : ratio < .68 ? '中部' : '下部';
    return `第 ${page}/${total} 页 · ${zone}区域 ${Math.round(ratio * 100)}%`;
  }

  function paintStatus() {
    status.hidden = !playing;
    if (!playing) return;
    region.textContent = '自动播放';
    count.textContent = pageRegion() + ` · ${(delay() / 1000).toFixed(1)} 秒/步`;
  }

  async function tick() {
    if (!playing || busy || document.hidden || !chapter) return;
    busy = true;
    try {
      if ($('layout').value === 'scroll') {
        const max = document.documentElement.scrollHeight - window.innerHeight;
        if (window.scrollY >= max - 24) {
          const next = $('next');
          if (next && !next.disabled) next.click();
        } else {
          const step = Math.max(120, Math.round(window.innerHeight * .78));
          window.scrollBy({ top: step, behavior: 'smooth' });
        }
      } else {
        await stepPage(true, true);
      }
    } finally {
      busy = false;
      paintStatus();
    }
  }

  function start() {
    playing = true;
    autoButton.setAttribute('aria-pressed', 'true');
    autoButton.classList.add('active');
    autoButton.textContent = '暂停播放';
    window.MjAchievements?.record?.('autoplay');
    clearInterval(timer);
    timer = setInterval(tick, delay());
    paintStatus();
  }

  function stop() {
    playing = false;
    clearInterval(timer);
    timer = null;
    autoButton.setAttribute('aria-pressed', 'false');
    autoButton.classList.remove('active');
    autoButton.textContent = '自动播放';
    paintStatus();
  }

  autoButton.addEventListener('click', () => (playing ? stop() : start()));
  speed.addEventListener('change', () => { if (playing) start(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });

  $('focus-mode').addEventListener('click', () => {
    const on = !document.body.classList.contains('focus-reading');
    document.body.classList.toggle('focus-reading', on);
    $('focus-mode').setAttribute('aria-pressed', String(on));
    $('focus-mode').classList.toggle('active', on);
    // 5.0.0-alpha.9：专注阅读切换后同步返回顶部按钮显隐（CSS 也会兜底隐藏）。
    updateBackToTop();
    if (on) window.MjAchievements?.record?.('focus');
  });

  // 滚动模式下用真实滚动位置刷新“第几页/哪一区域”，不是只按图片索引猜
  let scrollPaint = 0;
  window.addEventListener('scroll', () => {
    if (!playing || $('layout').value !== 'scroll') return;
    const now = Date.now();
    if (now - scrollPaint < 120) return;
    scrollPaint = now;
    paintStatus();
  }, { passive: true });
})();

/* ---- 3.11.0 阅读器 2.0 前端：外观配置 / 批注高亮书签 / 离线下载 ---- */
(function () {
  const FONTS = {
    serif: 'var(--serif, Georgia, "Songti SC", serif)',
    sans: '"Noto Sans SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif',
    kai: '"Kaiti SC", "KaiTi", "STKaiti", serif',
    round: '"Yuanti SC", "YouYuan", "PingFang SC", sans-serif',
    system: 'system-ui, -apple-system, "Segoe UI", sans-serif'
  };
  const NOTE_LABELS = { bookmark: '书签', highlight: '高亮', note: '批注' };
  const NOTE_COLORS = { yellow: '#ffd65a', green: '#8fe3a8', blue: '#8fc8ff', pink: '#ff9ec4' };
  const panelIds = ['contents', 'bookmarks', 'page-index', 'notes', 'offline'];
  function s(name, fallback) {
    const value = setting(name);
    return value === null || value === undefined || value === '' ? fallback : value;
  }
  async function getJsonSafe(url) {
    const response = await fetch(url, { headers: { 'X-Mangjuan': 'reader' } });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `请求失败 (${response.status})`);
    return data;
  }
  function postJson(path, payload) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify(payload)
    }).then(async response => {
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `请求失败 (${response.status})`);
      return data;
    });
  }
  function closeAllPanels() {
    for (const id of panelIds) {
      const panel = $(id + '-panel');
      const button = $(id);
      if (panel) panel.hidden = true;
      if (button) button.setAttribute('aria-expanded', 'false');
    }
  }

  // ---------- 阅读外观 ----------
  // 5.0.0-alpha.14：显示模式（标准 SDR / 高动态模拟），沿用既有 localStorage 口径；
  // WebView 无硬件 HDR 色调映射，vivid 仅为饱和度/对比/亮度的色彩风格模拟。
  const displayMode = $('display-mode');
  function applyDisplayMode() {
    const mode = normalizeDisplayMode(setting('display-mode'));
    if (displayMode) displayMode.value = mode;
    document.documentElement.dataset.displayMode = mode;
  }
  if (displayMode) {
    displayMode.value = normalizeDisplayMode(setting('display-mode'));
    displayMode.addEventListener('change', () => {
      setting('display-mode', normalizeDisplayMode(displayMode.value));
      applyDisplayMode();
    });
  }
  applyDisplayMode();

  // 全局默认阅读方向：书架上所选方向持久化，作为章节未指定方向时的兜底。
  const directionSelect = $('direction');
  if (directionSelect) {
    const savedDirection = setting('direction');
    if (savedDirection === 'rtl' || savedDirection === 'ltr') directionSelect.value = savedDirection;
    directionSelect.addEventListener('change', () => setting('direction', directionSelect.value));
  }

  const controls = {
    fontFamily: $('font-family'), lineHeight: $('line-height'), lineHeightValue: $('line-height-value'),
    fontWeight: $('font-weight'), contrast: $('contrast'), contrastValue: $('contrast-value'),
    bg: $('reading-bg'), bgReset: $('reading-bg-reset'), eye: $('eye-mode')
  };
  let contrastTimer = 0;
  function applyReadingAppearance() {
    const fontKey = s('font-family', 'serif');
    const leading = s('line-height', '1.95');
    const weight = s('font-weight', '400');
    const contrast = s('contrast', '100');
    const bg = s('reading-bg', '');
    const eye = s('eye-mode', '0') === '1';
    const root = document.documentElement;
    root.style.setProperty('--reading-font', FONTS[fontKey] || FONTS.serif);
    root.style.setProperty('--reading-leading', leading);
    root.style.setProperty('--reading-weight', weight);
    root.dataset.eyeMode = eye ? '1' : '0';
    if (prose) {
      if (bg) {
        prose.style.setProperty('--reading-bg', bg);
        prose.classList.add('custom-bg');
      } else {
        prose.style.removeProperty('--reading-bg');
        prose.classList.remove('custom-bg');
      }
      prose.style.filter = Number(contrast) !== 100 ? `contrast(${contrast}%)` : '';
    }
    if (controls.lineHeightValue) controls.lineHeightValue.textContent = Number(leading).toFixed(2);
    if (controls.contrastValue) controls.contrastValue.textContent = contrast + '%';
    if (controls.fontFamily) controls.fontFamily.value = fontKey;
    if (controls.lineHeight) controls.lineHeight.value = String(leading);
    if (controls.fontWeight) controls.fontWeight.value = String(weight);
    if (controls.contrast) controls.contrast.value = String(contrast);
    if (controls.eye) controls.eye.checked = eye;
  }
  if (controls.fontFamily) controls.fontFamily.addEventListener('change', () => {
    setting('font-family', controls.fontFamily.value);
    applyReadingAppearance();
  });
  if (controls.lineHeight) controls.lineHeight.addEventListener('input', () => {
    setting('line-height', controls.lineHeight.value);
    applyReadingAppearance();
  });
  if (controls.fontWeight) controls.fontWeight.addEventListener('change', () => {
    setting('font-weight', controls.fontWeight.value);
    applyReadingAppearance();
  });
  if (controls.contrast) controls.contrast.addEventListener('input', () => {
    setting('contrast', controls.contrast.value);
    if (controls.contrastValue) controls.contrastValue.textContent = controls.contrast.value + '%';
    clearTimeout(contrastTimer);
    contrastTimer = setTimeout(applyReadingAppearance, 40);
  });
  if (controls.bg) controls.bg.addEventListener('input', () => {
    setting('reading-bg', controls.bg.value);
    applyReadingAppearance();
  });
  if (controls.bgReset) controls.bgReset.addEventListener('click', () => {
    setting('reading-bg', '');
    if (controls.bg) controls.bg.value = '#efe4ce';
    applyReadingAppearance();
  });
  if (controls.eye) controls.eye.addEventListener('change', () => {
    setting('eye-mode', controls.eye.checked ? '1' : '0');
    if (controls.eye.checked) window.MjAchievements?.record?.('eye');
    applyReadingAppearance();
  });
  applyReadingAppearance();
  window.applyReadingAppearance = applyReadingAppearance;

  // ---------- 小说批注 / 高亮 / 书签 ----------
  let annotations = [];
  let annotationTurn = 0;
  let pendingSelection = null;
  function annotationChapterId() {
    const id = chapter && !chapter.offline ? chapter.id : chapter?.id;
    return typeof id === 'string' && /^[A-Za-z0-9_.:-]{1,96}$/.test(id) ? id : '';
  }
  function clearTextMarks() {
    if (!prose) return;
    for (const paragraph of prose.querySelectorAll('p')) {
      paragraph.classList.remove('para-highlight');
      delete paragraph.dataset.note;
      delete paragraph.dataset.bookmark;
    }
  }
  function applyTextAnnotations() {
    clearTextMarks();
    if (!prose) return;
    for (const row of annotations) {
      const index = Number(row.paragraph);
      if (!Number.isInteger(index) || index < 0 || index >= prose.children.length) continue;
      const paragraph = prose.children[index];
      if (!paragraph || paragraph.tagName !== 'P') continue;
      if (row.type === 'highlight' || row.type === 'note') paragraph.classList.add('para-highlight');
      if (row.type === 'note') paragraph.dataset.note = '1';
      if (row.type === 'bookmark') paragraph.dataset.bookmark = '1';
    }
  }
  function clearAnnotations() {
    annotationTurn += 1;
    annotations = [];
    clearTextMarks();
    renderNotesPanel();
  }
  async function loadChapterAnnotations() {
    const id = annotationChapterId();
    const turn = ++annotationTurn;
    annotations = [];
    applyTextAnnotations();
    if (!id || !chapter || chapter.mode !== 'text') { renderNotesPanel(); return; }
    try {
      const data = await getJsonSafe('/api/reader2/notes?id=' + encodeURIComponent(id));
      if (turn !== annotationTurn || annotationChapterId() !== id) return;
      annotations = Array.isArray(data.items) ? data.items : [];
      applyTextAnnotations();
      renderNotesPanel();
    } catch {
      renderNotesPanel();
    }
  }
  window.loadChapterAnnotations = loadChapterAnnotations;
  window.clearAnnotations = clearAnnotations;
  async function saveAnnotation(payload, flash = '已保存') {
    const id = annotationChapterId();
    if (!id) { showStatus('当前章节不支持保存批注'); return false; }
    try {
      const data = await postJson('/api/reader2/notes', { action: 'add', chapter_id: id, ...payload });
      annotations = Array.isArray(data.items) ? data.items : annotations;
      applyTextAnnotations();
      renderNotesPanel();
      showStatus(flash);
      return true;
    } catch (error) {
      showStatus('保存失败：' + (error.message || '请重试'));
      return false;
    }
  }
  async function deleteAnnotation(noteId) {
    const id = annotationChapterId();
    if (!id) return;
    try {
      const data = await postJson('/api/reader2/notes', { action: 'delete', chapter_id: id, note_id: noteId });
      annotations = Array.isArray(data.items) ? data.items : [];
      applyTextAnnotations();
      renderNotesPanel();
      showStatus('已删除');
    } catch (error) {
      showStatus('删除失败：' + (error.message || '请重试'));
    }
  }
  function jumpToAnnotation(row) {
    if (!chapter || chapter.mode !== 'text' || !prose) return;
    const index = Number(row.paragraph);
    if (!Number.isInteger(index) || index < 0 || index >= prose.children.length) return;
    const paragraph = prose.children[index];
    paragraph.scrollIntoView({ block: 'center', behavior: 'smooth' });
    const prev = paragraph.style.outline;
    paragraph.style.outline = '2px solid var(--gold)';
    paragraph.style.borderRadius = '6px';
    setTimeout(() => { paragraph.style.outline = prev; }, 1400);
  }
  function renderNotesPanel() {
    const panel = $('notes-panel');
    if (!panel) return;
    const fragment = document.createDocumentFragment();
    const bar = node('div', 'offline-bar');
    bar.append(node('strong', '', `批注与高亮 · ${annotations.length}`));
    if (chapter && (chapter.mode === 'text' || chapter.mode === 'image')) {
      const addBookmark = node('button', 'quiet', '书签当前位置');
      addBookmark.type = 'button';
      addBookmark.addEventListener('click', () => {
        const index = chapter.mode === 'text' ? currentPage : -1;
        const excerpt = chapter.mode === 'text' ? (prose?.children[currentPage]?.textContent || '').slice(0, 80) : (chapter.title || '');
        saveAnnotation({ type: 'bookmark', page: currentPage, paragraph: index, text: excerpt }, '已添加书签');
      });
      bar.append(addBookmark);
    }
    fragment.append(bar);
    if (!annotations.length) {
      const empty = node('p', 'offline-empty', chapter?.mode === 'text'
        ? '还没有批注。在正文中拖选文字即可高亮、写批注或复制。'
        : '还没有书签或批注。');
      fragment.append(empty);
    }
    for (const row of annotations) {
      const item = node('div', 'notes-item');
      const main = node('div', 'notes-item-main');
      const title = node('strong');
      const dot = node('span', 'notes-color-dot');
      dot.style.background = NOTE_COLORS[row.color] || NOTE_COLORS.yellow;
      title.append(dot, document.createTextNode(`${NOTE_LABELS[row.type] || row.type}${row.paragraph >= 0 ? ' · 第 ' + (Number(row.paragraph) + 1) + ' 段' : ''}`));
      main.append(title);
      if (row.note) main.append(node('p', '', row.note));
      if (row.text) main.append(node('p', '', row.text.length > 120 ? row.text.slice(0, 120) + '…' : row.text));
      item.append(main);
      if (chapter?.mode === 'text' && Number(row.paragraph) >= 0) {
        const jump = node('button', 'quiet', '查看');
        jump.type = 'button';
        jump.addEventListener('click', () => jumpToAnnotation(row));
        item.append(jump);
      }
      const del = node('button', 'quiet', '删除');
      del.type = 'button';
      del.addEventListener('click', () => deleteAnnotation(row.id));
      item.append(del);
      fragment.append(item);
    }
    panel.replaceChildren(fragment);
  }
  function selectionInfo() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount || !prose || !chapter || chapter.mode !== 'text') return null;
    const text = selection.toString().replace(/\s+/g, ' ').trim();
    if (!text) return null;
    const range = selection.getRangeAt(0);
    const start = range.startContainer;
    const startEl = start.nodeType === 1 ? start : start.parentElement;
    const paragraphEl = startEl?.closest?.('#prose p');
    if (!paragraphEl || !prose.contains(paragraphEl)) return null;
    const paragraph = Number(paragraphEl.dataset.paragraph);
    if (!Number.isInteger(paragraph)) return null;
    const rect = range.getBoundingClientRect();
    return { text: text.slice(0, 1200), paragraph, rect };
  }
  function hideTextActions() {
    const bar = $('text-actions');
    if (bar) bar.hidden = true;
  }
  function showTextActions() {
    const info = selectionInfo();
    const bar = $('text-actions');
    if (!bar) return;
    if (!info) { bar.hidden = true; pendingSelection = null; return; }
    pendingSelection = info;
    bar.hidden = false;
    const width = bar.offsetWidth || 180;
    const left = Math.max(8, Math.min(window.innerWidth - width - 8, info.rect.left + info.rect.width / 2 - width / 2));
    const top = info.rect.top - 48 >= 8 ? info.rect.top - 48 : info.rect.bottom + 10;
    bar.style.left = left + 'px';
    bar.style.top = top + 'px';
  }
  document.addEventListener('pointerup', event => {
    if (event.target.closest?.('#text-actions')) return;
    setTimeout(showTextActions, 10);
  }, { passive: true });
  document.addEventListener('keyup', event => {
    if (event.key === 'Shift' || event.key.startsWith('Arrow')) setTimeout(showTextActions, 10);
  });
  document.addEventListener('selectionchange', () => {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed) hideTextActions();
  });
  const highlightBtn = $('highlight-selection');
  if (highlightBtn) highlightBtn.addEventListener('click', async () => {
    const info = pendingSelection;
    if (!info) return;
    hideTextActions();
    await saveAnnotation({ type: 'highlight', color: 'yellow', paragraph: info.paragraph, page: currentPage, text: info.text }, '已高亮');
    window.getSelection()?.removeAllRanges();
  });
  const noteBtn = $('note-selection');
  if (noteBtn) noteBtn.addEventListener('click', async () => {
    const info = pendingSelection;
    if (!info) return;
    const value = window.prompt('写下你的批注：', '');
    hideTextActions();
    if (value === null) return;
    if (!value.trim()) { showStatus('批注内容不能为空'); return; }
    await saveAnnotation({ type: 'note', color: 'yellow', paragraph: info.paragraph, page: currentPage, text: info.text, note: value.trim() }, '已保存批注');
    window.getSelection()?.removeAllRanges();
  });
  const copyBtn = $('copy-selection');
  if (copyBtn) copyBtn.addEventListener('click', async () => {
    const info = pendingSelection;
    if (!info) return;
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(info.text);
      else {
        const area = document.createElement('textarea');
        area.value = info.text;
        document.body.append(area);
        area.select();
        document.execCommand('copy');
        area.remove();
      }
      showStatus('已复制所选文字');
    } catch {
      showStatus('复制失败，请长按文字手动复制');
    }
    hideTextActions();
  });

  const notesButton = $('notes');
  if (notesButton) notesButton.addEventListener('click', () => {
    const panel = $('notes-panel');
    const open = panel.hidden;
    closeAllPanels();
    if (open) {
      panel.hidden = false;
      notesButton.setAttribute('aria-expanded', 'true');
      renderNotesPanel();
      if (chapter?.mode === 'text') loadChapterAnnotations();
    }
  });

  // ---------- 离线下载队列 ----------
  let offlineStatus = null;
  let offlinePoll = 0;
  function formatMB(bytes) {
    return (Number(bytes || 0) / 1048576).toFixed(1);
  }
  async function refreshOfflineStatus() {
    try {
      const status = await getJsonSafe('/api/offline/status');
      offlineStatus = status;
      if (!$('offline-panel').hidden) renderOfflinePanel();
      return status;
    } catch {
      return null;
    }
  }
  function scheduleOfflinePoll() {
    clearTimeout(offlinePoll);
    const panel = $('offline-panel');
    if (!panel || panel.hidden || !offlineStatus) return;
    const active = !offlineStatus.paused && (offlineStatus.jobs || []).some(job => job.state === 'queued' || job.state === 'running');
    if (active) offlinePoll = setTimeout(async () => {
      const status = await refreshOfflineStatus();
      if (status && $('offline-panel') && !$('offline-panel').hidden) scheduleOfflinePoll();
    }, 1200);
  }
  async function offlineAction(path, payload, flash) {
    try {
      const data = await postJson(path, payload);
      if (data.status) offlineStatus = data.status;
      renderOfflinePanel();
      scheduleOfflinePoll();
      if (flash) showStatus(flash);
    } catch (error) {
      showStatus('离线操作失败：' + (error.message || '请重试'));
    }
  }
  function currentOfflineTasks() {
    if (!chapter || chapter.mode === 'chapters' || chapter.local || chapter.offline || !chapter.provider || !/^https?:/i.test(chapter.url || '')) return [];
    return [{ source: chapter.provider, url: chapter.url, title: chapter.title || '', series: chapter.series || '' }];
  }
  function renderOfflinePanel() {
    const panel = $('offline-panel');
    if (!panel) return;
    const status = offlineStatus;
    const fragment = document.createDocumentFragment();
    if (!status) {
      fragment.append(node('p', 'offline-empty', '正在读取离线状态…'));
      panel.replaceChildren(fragment);
      return;
    }
    const quotaMB = Math.round(Number(status.quota) / 1048576);
    const bar = node('div', 'offline-bar');
    const meter = document.createElement('meter');
    meter.min = 0;
    meter.max = Math.max(1, quotaMB);
    meter.value = Number(status.used || 0) / 1048576;
    meter.className = 'offline-meter';
    bar.append(meter, node('span', '', `${formatMB(status.used)} MB / ${quotaMB} MB · ${status.count || 0} 章${status.paused ? ' · 已暂停' : ''}`));
    fragment.append(bar);
    const networkLabels = { wifi: '仅 Wi-Fi', cellular: '蜂窝网络', offline: '离线（全部暂停）', any: '任意网络' };
    const currentNetwork = status.network || 'wifi';
    const summary = node('p', 'offline-summary', `队列：排队 ${status.queued || 0} · 运行 ${status.running_jobs || 0} · 失败 ${status.error_jobs || 0} · 完成 ${status.done_jobs || 0} · 断点续传跳过 ${status.skipped_pages || 0} 页 · 网络 ${networkLabels[currentNetwork] || currentNetwork}${status.waiting_network ? `（等待 ${status.waiting_network}）` : ''}`);
    fragment.append(summary);

    const quotaRow = node('div', 'offline-actions');
    const quotaInput = document.createElement('input');
    quotaInput.type = 'number';
    quotaInput.min = '64';
    quotaInput.max = '32768';
    quotaInput.step = '128';
    quotaInput.value = String(quotaMB);
    quotaInput.style.width = '110px';
    quotaInput.setAttribute('aria-label', '离线存储配额 MB');
    const quotaSave = node('button', 'quiet', '保存配额');
    quotaSave.type = 'button';
    quotaSave.addEventListener('click', () => offlineAction('/api/offline/quota', { quota_mb: Number(quotaInput.value) }, '离线配额已保存'));
    const networkSelect = document.createElement('select');
    networkSelect.id = 'offline-network-mode';
    networkSelect.setAttribute('aria-label', '离线下载网络模式');
    for (const [value, label] of Object.entries(networkLabels)) {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = '网络：' + label;
      option.selected = value === currentNetwork;
      networkSelect.append(option);
    }
    networkSelect.addEventListener('change', () => offlineAction('/api/offline/network-mode', { mode: networkSelect.value }, '已切换离线网络模式：' + (networkLabels[networkSelect.value] || networkSelect.value)));
    quotaRow.append(networkSelect, quotaInput, quotaSave);
    const clearButton = node('button', 'quiet', '清空离线');
    clearButton.type = 'button';
    clearButton.addEventListener('click', () => {
      if (window.confirm('确定清空所有离线章节吗？')) offlineAction('/api/offline/clear', {}, '已清空离线章节');
    });
    quotaRow.append(clearButton);
    const pauseButton = node('button', 'quiet', status.paused ? '恢复下载' : '暂停下载');
    pauseButton.type = 'button';
    pauseButton.addEventListener('click', () => offlineAction(status.paused ? '/api/offline/resume' : '/api/offline/pause', {}, status.paused ? '已恢复离线下载' : '已暂停离线下载'));
    quotaRow.append(pauseButton);
    if ((status.error_jobs || 0) + (status.cancelled_jobs || 0) > 0) {
      const retryAll = node('button', 'quiet', `重试失败（${(status.error_jobs || 0) + (status.cancelled_jobs || 0)}）`);
      retryAll.type = 'button';
      retryAll.addEventListener('click', () => offlineAction('/api/offline/retry-all', {}, '已重试全部失败任务'));
      quotaRow.append(retryAll);
    }
    fragment.append(quotaRow);

    const actions = node('div', 'offline-actions');
    const wifiBox = document.createElement('input');
    wifiBox.type = 'checkbox';
    wifiBox.id = 'offline-wifi';
    wifiBox.setAttribute('aria-label', '仅在 Wi-Fi 环境下载离线章节');
    const wifiLabel = node('label', '', '仅 Wi-Fi');
    wifiLabel.append(wifiBox);
    const withWifi = tasks => tasks.map(task => ({ ...task, wifi_only: wifiBox.checked }));
    const current = node('button', 'quiet', chapter?.offline ? '本话已离线' : '离线本话');
    current.type = 'button';
    current.disabled = chapter?.offline || !currentOfflineTasks().length;
    current.addEventListener('click', () => {
      const tasks = withWifi(currentOfflineTasks());
      if (!tasks.length) { showStatus('这一页没有可离线的章节'); return; }
      offlineAction('/api/offline/enqueue', { tasks }, '已加入离线队列');
    });
    const loaded = Array.isArray(window.__mjLoadedChapters) ? window.__mjLoadedChapters : [];
    const all = node('button', 'quiet', `离线已加载目录${loaded.length ? `（${Math.min(loaded.length, 60)}）` : ''}`);
    all.type = 'button';
    all.disabled = !loaded.length;
    all.addEventListener('click', () => {
      const tasks = withWifi(loaded.slice(0, 60).map(row => ({ source: row.source, url: row.url, title: row.title, series: row.series })));
      if (!tasks.length) { showStatus('请先展开章节目录'); return; }
      offlineAction('/api/offline/bulk-enqueue', { tasks }, `已提交 ${tasks.length} 章离线任务`);
    });
    actions.append(wifiLabel, current, all);
    fragment.append(actions);

    const jobs = (status.jobs || []).filter(job => job.state !== 'done');
    if (jobs.length) {
      for (const job of jobs.slice(0, 20)) {
        const row = node('div', 'offline-item');
        const main = node('div', 'notes-item-main');
        const label = job.state === 'running' ? `下载中 ${job.done || 0}/${job.total || '?'}${job.skipped ? ` · 续传跳过 ${job.skipped} 页` : ''}`
          : job.state === 'queued' ? '排队中' : job.state === 'error' ? `失败：${job.error || '未知错误'}`
          : job.state === 'cancelled' ? '已取消' : '已完成';
        main.append(node('strong', '', `${job.series || job.title || '章节'} · ${label}`));
        main.append(node('p', '', job.title || job.provider || ''));
        row.append(main);
        if (job.state === 'queued' || job.state === 'running') {
          const cancel = node('button', 'quiet', '取消');
          cancel.type = 'button';
          cancel.addEventListener('click', () => offlineAction('/api/offline/cancel', { id: job.id }, '已取消'));
          row.append(cancel);
        } else if (job.state === 'error' || job.state === 'cancelled') {
          const retryButton = node('button', 'quiet', '重试');
          retryButton.type = 'button';
          retryButton.addEventListener('click', () => offlineAction('/api/offline/retry', { id: job.id }, '已重新加入离线队列'));
          const removeJob = node('button', 'quiet', '移除记录');
          removeJob.type = 'button';
          removeJob.addEventListener('click', () => offlineAction('/api/offline/delete-job', { job_id: job.id }, '已移除任务记录'));
          row.append(retryButton, removeJob);
        }
        fragment.append(row);
      }
    }
    const items = status.items || [];
    if (!items.length) fragment.append(node('p', 'offline-empty', '还没有离线章节。打开任意章节后点“离线本话”即可断网阅读。'));
    for (const row of items.slice(0, 40)) {
      const item = node('div', 'offline-item');
      const main = node('div', 'notes-item-main');
      main.append(node('strong', '', row.series || row.title || '离线章节'));
      main.append(node('p', '', `${row.title || ''} · ${row.count || 1} 页 · ${formatMB(row.bytes)} MB`));
      item.append(main);
      const removeButton = node('button', 'quiet', '删除');
      removeButton.type = 'button';
      removeButton.addEventListener('click', () => offlineAction('/api/offline/remove', { id: row.key }, '已删除离线章节'));
      item.append(removeButton);
      if (row.series) {
        const seriesButton = node('button', 'quiet', '删除本作');
        seriesButton.type = 'button';
        seriesButton.addEventListener('click', () => offlineAction('/api/offline/remove-series', { series: row.series }, '已删除本作离线章节'));
        item.append(seriesButton);
      }
      fragment.append(item);
    }
    panel.replaceChildren(fragment);
  }
  window.renderOfflinePanel = renderOfflinePanel;
  const offlineButton = $('offline');
  if (offlineButton) offlineButton.addEventListener('click', async () => {
    const panel = $('offline-panel');
    const open = panel.hidden;
    closeAllPanels();
    if (open) {
      panel.hidden = false;
      offlineButton.setAttribute('aria-expanded', 'true');
      renderOfflinePanel();
      scheduleOfflinePoll();
      await refreshOfflineStatus();
      scheduleOfflinePoll();
    } else {
      clearTimeout(offlinePoll);
    }
  });
  window.addEventListener('mj:chapter-open', () => {
    renderNotesPanel();
    if (!$('offline-panel')?.hidden) renderOfflinePanel();
  });
})();
