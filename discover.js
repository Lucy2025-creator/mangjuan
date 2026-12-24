// 发现层：联想搜索、标签推荐、追更提醒。与 app.js 解耦，只借用搜索表单。
(() => {
  const $ = id => document.getElementById(id);
  const form = $('search-form');
  const input = $('query');
  const suggestList = $('suggest-list');
  const tagRow = $('tag-row');
  const tagAll = $('tag-all');
  const langRow = $('lang-row');
  const grid = $('recommend-grid');
  const updatesPanel = $('updates-panel');
  const updatesList = $('updates-list');
  const updatesRefresh = $('updates-refresh');

  const FALLBACK_TAGS = ['热血','冒险','奇幻','恋爱','喜剧','悬疑','科幻','日常','治愈','校园','战斗','推理','恐怖','音乐','体育','美食','后宫','纯爱','女性向','异世界','转生','复仇','犯罪','青春','职场','历史','机战','魔法','超能力','生存','末日','吸血鬼','妖怪','恋爱喜剧','百合','耽美'];
  // alpha.14：只保留主流语种；西/法/德/意/葡/俄/印尼/泰/越等冷门语种不在分类与卡片中展示。
  const MAIN_LANGS = new Set(['zh', 'hant', 'ja', 'ko', 'en', 'multi']);
  const FALLBACK_LANGS = [{code:'all',label:'全部'},{code:'ja',label:'日语'},{code:'ko',label:'韩语'},{code:'zh',label:'中文'},{code:'hant',label:'繁中'},{code:'en',label:'英语'}]

  const isMainLang = code => !code || code === 'all' || MAIN_LANGS.has(code);

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  const mediaSrc = url => /^https:\/\//i.test(url || '')
    ? '/api/image?url=' + encodeURIComponent(url)
    : '';

  const goSearch = title => {
    if (!input || !form || !title) return;
    window.__mjSearchStarted = true;
    input.value = title;
    hideSuggest();
    form.requestSubmit();
  };

  // ---- 联想：300ms 防抖，键盘上下选择，错别字给出「你是不是要找」 ----
  let suggestTimer = 0;
  let suggestSeq = 0;
  let suggestItems = [];
  let activeIndex = -1;

  function hideSuggest() {
    if (!suggestList) return;
    suggestList.hidden = true;
    suggestList.replaceChildren();
    suggestItems = [];
    activeIndex = -1;
  }

  function paintSuggest(payload) {
    if (!suggestList || window.__mjSearchStarted) return;
    const rows = [];
    if (payload.corrected && payload.corrected !== payload.query) {
      const fix = el('button', 'suggest-item suggest-fix');
      fix.type = 'button';
      fix.setAttribute('role', 'option');
      fix.dataset.value = payload.corrected;
      fix.append(el('span', 'suggest-fix-label', '你是不是要找'));
      fix.append(el('strong', '', payload.corrected));
      rows.push(fix);
    }
    for (const value of payload.items || []) {
      const item = el('button', 'suggest-item');
      item.type = 'button';
      item.setAttribute('role', 'option');
      item.dataset.value = value;
      item.append(el('span', 'suggest-text', value));
      item.append(el('span', 'suggest-go', '↗'));
      rows.push(item);
    }
    if (payload.degraded) rows.push(el('div', 'suggest-degraded', '联网联想暂不可用，仅本地纠错'));
    suggestItems = rows.map(row => row.dataset.value);
    activeIndex = -1;
    suggestList.replaceChildren(...rows);
    suggestList.hidden = rows.length === 0;
  }

  function highlight(index) {
    if (!suggestList) return;
    const rows = [...suggestList.querySelectorAll('.suggest-item')];
    if (!rows.length) return;
    activeIndex = (index + rows.length) % rows.length;
    rows.forEach((row, i) => row.classList.toggle('active', i === activeIndex));
  }

  async function askSuggest(query) {
    const seq = ++suggestSeq;
    try {
      const response = await fetch('/api/suggest?q=' + encodeURIComponent(query));
      const data = await response.json();
      if (seq !== suggestSeq || !input.value.trim()) return;
      paintSuggest(data);
    } catch {
      hideSuggest();
    }
  }

  if (input && suggestList) {
    input.addEventListener('input', () => {
      window.__mjSearchStarted = false;
      clearTimeout(suggestTimer);
      const query = input.value.trim();
      if (!query) { hideSuggest(); return; }
      suggestTimer = setTimeout(() => askSuggest(query), 280);
    });
    input.addEventListener('keydown', event => {
      if (suggestList.hidden) return;
      if (event.key === 'ArrowDown') { event.preventDefault(); highlight(activeIndex + 1); }
      else if (event.key === 'ArrowUp') { event.preventDefault(); highlight(activeIndex - 1); }
      else if (event.key === 'Enter' && activeIndex >= 0 && suggestItems[activeIndex]) {
        event.preventDefault();
        goSearch(suggestItems[activeIndex]);
      } else if (event.key === 'Escape') hideSuggest();
    });
    suggestList.addEventListener('click', event => {
      const row = event.target.closest('.suggest-item');
      if (row) goSearch(row.dataset.value);
    });
    document.addEventListener('click', event => {
      if (!event.target.closest('.suggest-wrap')) hideSuggest();
    });
    input.addEventListener('focus', () => {
      if (!window.__mjSearchStarted && suggestItems.length) suggestList.hidden = false;
    });
  }

  // ---- 推荐：标签 + 语言分类都来自后端，点标签/语言即换一批 ----
  let currentTag = '为你推荐';
  let currentLang = 'all';
  let recommendSeq = 0;
  // alpha.16：最后一批成功渲染的推荐兜底；快切 tag 时最新请求失败/空响应，
  // 不再把骨架屏或空态留在界面上，而是回退到上一批可用卡片。
  let lastGood = null;
  // alpha.14：内存 + localStorage SWR 双层缓存，同 key 并发请求去重；命中先渲染后台再刷新。
  const localRecCache = new Map();
  const inflight = new Map();
  const REC_STORE = 'mangjuan:recommend-swr';
  const SWR_TTL = 10 * 60_000;
  const PERSONAL_TAG = '为你推荐';

  function swrRead(key) {
    try {
      const saved = JSON.parse(localStorage.getItem(REC_STORE) || '{}');
      const entry = saved[key];
      if (entry && Date.now() - entry.t < SWR_TTL) return entry.v;
    } catch { /* 存储不可用 */ }
    return undefined;
  }
  function swrWrite(key, value) {
    try {
      const saved = JSON.parse(localStorage.getItem(REC_STORE) || '{}');
      saved[key] = { t: Date.now(), v: value };
      const keys = Object.keys(saved).slice(-10);
      const trimmed = {};
      for (const k of keys) trimmed[k] = saved[k];
      localStorage.setItem(REC_STORE, JSON.stringify(trimmed));
    } catch { /* 存储满了就算了 */ }
  }
  const tagChoices = tags => [{ code: PERSONAL_TAG, label: '为你' },
    ...(tags || []).map(name => ({ code: name, label: name }))];

  function skeletonGrid(count = 6) {
    grid.replaceChildren(...Array.from({ length: count }, () => {
      const card = el('div', 'recommend-card skeleton-card');
      card.append(el('div', 'rc-cover skeleton'));
      const body = el('div', 'rc-body');
      body.append(el('div', 'rc-line skeleton'), el('div', 'rc-line short skeleton'));
      card.append(body);
      return card;
    }));
  }

  function renderChoiceRow(row, rows, current, className, onPick, ariaLabel) {
    if (!row) return;
    row.replaceChildren(...rows.map(entry => {
      const chip = el('button', className + (entry.code === current ? ' active' : ''), entry.label);
      chip.type = 'button';
      chip.setAttribute('role', 'tab');
      chip.setAttribute('aria-selected', String(entry.code === current));
      chip.setAttribute('aria-label', `${ariaLabel}：${entry.label}`);
      chip.addEventListener('click', () => onPick(entry.code));
      return chip;
    }));
  }

  // 推荐接口有时要等十几秒；先把标签栏和语言栏画出来，避免首页空一块。
  renderChoiceRow(tagRow, tagChoices(FALLBACK_TAGS), currentTag, 'tag-chip',
    tag => loadRecommend(tag === PERSONAL_TAG ? PERSONAL_TAG : tag, currentLang, true), '推荐标签');
  if (tagAll) {
    const options = [PERSONAL_TAG, ...FALLBACK_TAGS].map(name => {
      const option = el('option', '', name === PERSONAL_TAG ? '为你推荐' : name);
      option.value = name;
      option.selected = name === currentTag;
      return option;
    });
    tagAll.replaceChildren(...options);
  }
  renderChoiceRow(langRow, FALLBACK_LANGS, currentLang, 'lang-chip',
    lang => loadRecommend(currentTag, lang, true), '推荐语言');

  function renderRecommend(payload) {
    currentTag = payload.tag || currentTag;
    currentLang = payload.lang || currentLang;
    // alpha.14：冷门语种卡片不展示；语种分类只保留主流语种。
    const items = (payload.items || []).filter(item => isMainLang(item.lang || item.language));
    // 卡片上出现过的题材也必须出现在标签栏/全部标签里，不能出现“看得到却点不到”。
    const tagNames = [];
    for (const name of payload.tags || []) {
      if (name && !tagNames.includes(name)) tagNames.push(name);
    }
    for (const item of items) {
      for (const name of item.genres || []) {
        if (name && !tagNames.includes(name)) tagNames.push(name);
      }
    }
    const tags = tagChoices(tagNames);
    const langs = (payload.languages || []).filter(row => isMainLang(row.code))
      .map(row => ({ code: row.code, label: row.label }));
    renderChoiceRow(tagRow, tags, currentTag === PERSONAL_TAG ? PERSONAL_TAG : currentTag, 'tag-chip',
      tag => loadRecommend(tag === PERSONAL_TAG ? PERSONAL_TAG : tag, currentLang, true), '推荐标签');
    renderChoiceRow(langRow, langs, currentLang, 'lang-chip', lang => loadRecommend(currentTag, lang, true), '推荐语言');
    if (tagAll) {
      tagAll.replaceChildren(...tagNames.map(name => {
        const option = el('option', '', name);
        option.value = name;
        option.selected = name === currentTag;
        return option;
      }));
      const personal = el('option', '', '为你推荐');
      personal.value = PERSONAL_TAG;
      personal.selected = currentTag === PERSONAL_TAG;
      tagAll.prepend(personal);
    }

    if (!items.length) {
      grid.replaceChildren(el('p', 'discover-empty', '这个标签暂时取不到推荐，换一个试试。'));
      return;
    }
    lastGood = payload;
    grid.replaceChildren(...items.map(item => {
      const card = el('article', 'recommend-card');
      const cover = el('div', 'rc-cover');
      if (item.cover) {
        const img = new Image();
        img.src = mediaSrc(item.cover);
        img.alt = item.title;
        img.loading = 'lazy';
        img.referrerPolicy = 'no-referrer';
        img.addEventListener('error', () => { cover.classList.add('empty'); cover.textContent = '漫'; });
        cover.append(img);
      } else {
        cover.classList.add('empty');
        cover.textContent = '漫';
      }
      const body = el('div', 'rc-body');
      body.append(el('h3', 'rc-title', item.title));
      const meta = el('div', 'rc-meta');
      const ratings = item.ratings || [];
      if (ratings.length) {
        for (const rating of ratings.slice(0, 3)) {
          const chip = el('span', 'rc-score', `${rating.short || rating.source} ${rating.score}`);
          chip.title = `${rating.source} 评分 ${rating.score}`;
          meta.append(chip);
        }
      } else if (item.score) {
        meta.append(el('span', 'rc-score', String(item.score)));
      }
      if (item.native && item.native !== item.title) meta.append(el('span', 'rc-native', item.native));
      body.append(meta);
      if (item.genres && item.genres.length) {
        const genres = el('div', 'rc-tags');
        // alpha.14：卡片只保留前 3 个题材标签，避免 tag 堆叠。
        for (const genre of item.genres.slice(0, 3)) {
          const chip = el('button', 'rc-tag', genre);
          chip.type = 'button';
          chip.title = `按「${genre}」推荐`;
          chip.addEventListener('click', () => loadRecommend(genre, currentLang, true));
          genres.append(chip);
        }
        body.append(genres);
      }
      if (item.because) body.append(el('p', 'rc-reason', item.because));
      if (item.desc) body.append(el('p', 'rc-desc', item.desc));
      const actions = el('div', 'rc-actions');
      const find = el('button', 'mini-primary', '全源搜索');
      find.type = 'button';
      find.addEventListener('click', () => goSearch(item.search || item.title));
      actions.append(find);
      body.append(actions);
      card.append(cover, body);
      return card;
    }));
  }

  function recommendParams(tag, lang, withRefresh) {
    const params = new URLSearchParams({ tag: tag || '热血', lang: lang || 'all', limit: '12' });
    if (tag === PERSONAL_TAG) params.set('personal', '1');
    if (withRefresh) params.set('refresh', '1');
    return params;
  }

  async function fetchRecommend(tag, lang, withRefresh) {
    // 同 key 并发去重：刷新标记只影响本次请求，不参与去重键。
    const dedupKey = '/api/recommend?' + recommendParams(tag, lang, false) + '|' + (withRefresh ? 'refresh' : 'quick');
    if (inflight.has(dedupKey)) return inflight.get(dedupKey);
    const p = fetch('/api/recommend?' + recommendParams(tag, lang, withRefresh), { cache: 'no-store' })
      .then(async response => {
        if (!response.ok) throw new Error('recommend http ' + response.status);
        const data = await response.json();
        inflight.delete(dedupKey);
        return data;
      })
      .catch(error => {
        inflight.delete(dedupKey);
        throw error;
      });
    inflight.set(dedupKey, p);
    return p;
  }

  async function loadRecommend(tag = currentTag, lang = currentLang, refresh = false) {
    if (!grid) return;
    const seq = ++recommendSeq;
    const cacheKey = tag + '|' + lang;
    // 切 tag：先把内存/localStorage 缓存首屏画出来，不阻塞等待网络；冷启动/无缓存才走骨架。
    const cached = localRecCache.get(cacheKey) || swrRead(cacheKey);
    if (cached) {
      localRecCache.set(cacheKey, cached);
      renderRecommend(cached);
    } else if (lastGood) {
      // 无本地缓存但有上一批可用卡片：切换标签时保留旧卡片，只标记加载中，
      // 避免新一批响应较慢/失败时把骨架屏或空态留在界面上。
      grid.classList.add('loading');
    } else {
      skeletonGrid();
      grid.classList.add('loading');
    }
    try {
      // 后端 SWR：先返回热缓存/磁盘缓存，再后台刷新；前端缓存命中时连这一跳都省掉。
      const quickData = await fetchRecommend(tag, lang, false);
      if (seq !== recommendSeq) return;
      if ((quickData.items || []).length) {
        localRecCache.set(cacheKey, quickData);
        swrWrite(cacheKey, quickData);
        renderRecommend(quickData);
      }
      if (!refresh) {
        if (!(quickData.items || []).length) renderRecommend(quickData);
        return;
      }
      const data = await fetchRecommend(tag, lang, true);
      if (seq !== recommendSeq) return;
      if ((data.items || []).length || !(quickData.items || []).length) {
        localRecCache.set(cacheKey, data);
        swrWrite(cacheKey, data);
        renderRecommend(data);
      }
      if (tag !== PERSONAL_TAG) window.MjAchievements?.record?.('tag');
    } catch {
      if (seq === recommendSeq) {
        // 最新一批失败：优先回退上一批成功卡片；没有历史兜底时才放空态。
        if (lastGood) renderRecommend(lastGood);
        else if (!grid.querySelector('.recommend-card')) {
          grid.replaceChildren(el('p', 'discover-empty', '推荐服务暂时不可用，稍后再试。'));
        }
      }
    } finally {
      if (seq === recommendSeq) {
        grid.classList.remove('loading');
        // 双响应都为空且无历史兜底时，避免骨架屏残留。
        if (!grid.querySelector('article.recommend-card') && lastGood) renderRecommend(lastGood);
      }
    }
  }

  window.addEventListener('mj-recommend-tag', event => {
    if (event.detail) loadRecommend(event.detail, currentLang, true);
  });

  tagAll?.addEventListener('change', () => {
    const value = tagAll.value || PERSONAL_TAG;
    loadRecommend(value, currentLang, true);
  });

  // 搜索一开始就收起联想面板，避免结果页顶部被下拉框盖住。
  window.addEventListener('mj-search-start', () => {
    suggestSeq += 1;
    hideSuggest();
    if (input) input.blur();
  });

  // ---- 追更：收藏/续读目录变长就提醒；热门榜单独拉，6 小时缓存 ----
  let userUpdates = [];
  let hotUpdates = [];

  function renderUpdates() {
    if (!updatesPanel || !updatesList) return;
    const seen = new Set();
    const items = [...userUpdates, ...hotUpdates].filter(item => {
      const key = `${item.provider}|${item.url}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    const fresh = items.filter(item => item.has_update);
    document.querySelectorAll('[data-updates-badge]').forEach(node => {
      node.textContent = fresh.length ? String(fresh.length) : '';
      node.hidden = !fresh.length;
    });
    if (!items.length) {
      updatesPanel.hidden = true;
      return;
    }
    updatesPanel.hidden = false;
    const head = updatesPanel.querySelector('.updates-head h2');
    if (head) head.textContent = fresh.length ? `追更提醒 · ${fresh.length} 部有更新` : '追更提醒';
    updatesList.replaceChildren(...items.slice(0, 10).map(item => {
      const link = el('a', 'update-card' + (item.has_update ? ' fresh' : '') + (item.from === '热门' ? ' hot' : ''));
      const query = new URLSearchParams({ source: item.provider, url: item.chapter_url || item.url, title: item.title });
      link.href = '/reader?' + query;
      const badge = el('span', 'update-badge', item.badge
        || (item.has_update ? `+${item.delta} 话` : (item.from === '热门' ? '热门' : '已追平')));
      const title = el('strong', 'update-title', item.title || '未命名');
      const note = el('small', 'update-note',
        item.from === '热门'
          ? `${item.from} · ${item.latest || '最近更新'}`
          : `${item.from} · ${item.total} 话${item.latest ? ' · 最新 ' + item.latest : ''}`);
      link.append(badge, title, note);
      return link;
    }));
  }

  async function loadUpdates(force = false) {
    if (!updatesList) return;
    updatesRefresh?.classList.add('spin');
    try {
      const url = '/api/updates?limit=12' + (force ? '&force=1' : '');
      const data = window.MjUXCache
        ? await window.MjUXCache.getJSON(url, { ttl: force ? 0 : 5 * 60_000 })
        : await (await fetch(url)).json();
      userUpdates = data.items || [];
      renderUpdates();
    } catch {
      userUpdates = [];
      renderUpdates();
    } finally {
      updatesRefresh?.classList.remove('spin');
    }
  }

  async function loadHot(force = false) {
    if (!updatesList) return;
    try {
      const url = '/api/hot?limit=6' + (force ? '&force=1' : '');
      const data = window.MjUXCache
        ? await window.MjUXCache.getJSON(url, { ttl: force ? 0 : 5 * 60_000 })
        : await (await fetch(url)).json();
      hotUpdates = data.items || [];
      renderUpdates();
    } catch {
      hotUpdates = [];
    }
  }

  updatesRefresh?.addEventListener('click', () => { loadUpdates(true); loadHot(true); });
  // alpha.14：首屏只拉推荐；追更/热门榜空闲再加载，避免首屏并发请求堆叠。
  loadRecommend(currentTag, currentLang, false);
  const deferUpdates = () => { loadUpdates(false); loadHot(false); };
  if ('requestIdleCallback' in window) window.requestIdleCallback(deferUpdates, { timeout: 1500 });
  else window.setTimeout(deferUpdates, 250);
  window.addEventListener('pageshow', () => { if (updatesPanel?.hidden) loadUpdates(false); });
})();

