(() => {
  const grid = document.querySelector('#season-grid');
  const select = document.querySelector('#season-select');
  const meta = document.querySelector('#season-meta');
  const stats = document.querySelector('#season-stats');
  const refresh = document.querySelector('#season-refresh');
  let current = { season: '', year: '', items: [], options: [] };
  let kind = 'all';

  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const kindLabel = value => value === 'NOVEL' ? '轻小说' : value === 'ONE_SHOT' ? '短篇' : '漫画';

  function skeleton() {
    grid.innerHTML = '<div class="season-loading">正在读取这一季的动画与原作…</div>';
    stats.textContent = '';
  }

  function fillSelect(options) {
    if (!select || !options?.length) return;
    select.replaceChildren(...options.map(row => {
      const option = document.createElement('option');
      option.value = `${row.year}-${row.season}`;
      option.textContent = row.label;
      option.selected = row.year === current.year && row.season === current.season;
      return option;
    }));
  }

  function render(payload) {
    current = { ...current, ...payload, items: payload.items || [] };
    fillSelect(payload.options || []);
    if (payload.error) {
      meta.textContent = payload.error;
      meta.classList.add('season-error');
      grid.innerHTML = `<div class="season-empty season-error">${esc(payload.error)}</div>`;
      return;
    }
    meta.classList.remove('season-error');
    const originalTotal = current.items.reduce((sum, item) => sum + (item.originals?.length || 0), 0);
    meta.textContent = `${payload.label || ''} · 数据来自 AniList · 点原作可直接回漫卷搜索`;
    stats.innerHTML = `<strong>${current.items.length}</strong> 部改编动画 · <strong>${originalTotal}</strong> 部原作`;
    const rows = current.items.filter(item => kind === 'all' || (item.originals || []).some(original => original.format === kind));
    if (!rows.length) {
      grid.innerHTML = `<div class="season-empty">这一类暂时没有可列出的原作，换一个筛选或季度。</div>`;
      return;
    }
    grid.replaceChildren(...rows.map(item => {
      const card = document.createElement('article');
      card.className = 'season-card';
      const cover = item.cover ? `<img src="${esc(item.cover)}" alt="${esc(item.title)}" loading="lazy" referrerpolicy="no-referrer">` : '';
      const originals = (item.originals || []).filter(original => kind === 'all' || original.format === kind);
      card.innerHTML = `
        <div class="season-cover"><div class="season-cover-fallback"><span>${esc((item.title || '?').slice(0, 1))}</span><small>${esc(payload.label || '')}</small></div>${cover}<span class="season-badge">${esc(item.format || 'ANIME')}</span>${item.score ? `<span class="season-score">${item.score}</span>` : ''}</div>
        <div class="season-card-body">
          <h3 class="season-anime-title">${esc(item.title)}</h3>
          <div class="season-anime-sub"><span>${esc(payload.label || '')}</span><span>原作 ${originals.length} 部</span></div>
          <div class="season-original-label">ORIGINAL WORKS · 原作</div>
          <div class="season-originals">${originals.map(original => `
            <a class="season-original" href="/?q=${encodeURIComponent(original.zh || original.title)}&catalog=1" data-title="${esc(original.title)}">
              ${original.cover ? `<img src="${esc(original.cover)}" alt="${esc(original.title)}" loading="lazy" referrerpolicy="no-referrer">` : '<span class="no-cover"></span>'}
              <strong>${esc(original.zh || original.title)}</strong>
              <span class="season-kind">${esc(kindLabel(original.format))}${original.score ? ` · ${original.score}` : ''}</span>
            </a>`).join('')}</div>
        </div>`;
      return card;
    }));
    grid.querySelectorAll('.season-cover img').forEach(img => {
      img.addEventListener('error', () => img.remove(), { once: true });
    });
    grid.querySelectorAll('.season-original').forEach(link => link.addEventListener('click', () => {
      fetch('/api/events', {
        method: 'POST', keepalive: true,
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ event: 'seasonal' }),
      }).catch(() => {});
    }));
  }

  async function load(season = '', year = '', force = false) {
    skeleton();
    const params = new URLSearchParams();
    if (season) params.set('season', season);
    if (year) params.set('year', year);
    if (force) params.set('refresh', '1');
    try {
      const response = await fetch('/api/season?' + params, { cache: 'no-store' });
      render(await response.json());
    } catch (error) {
      meta.textContent = '季度接口暂时不可用';
      grid.innerHTML = `<div class="season-empty season-error">读取失败：${esc(error.message)}。请确认本地服务正在运行。</div>`;
    }
  }

  select?.addEventListener('change', () => {
    const [year, season] = String(select.value || '').split('-');
    load(season, year, false);
  });
  refresh?.addEventListener('click', () => load(current.season, current.year, true));
  document.querySelectorAll('[data-kind]').forEach(button => {
    button.addEventListener('click', () => {
      kind = button.dataset.kind;
      document.querySelectorAll('[data-kind]').forEach(node => node.classList.toggle('active', node === button));
      render(current);
    });
  });
  // 先在本地填出 12 个季度，网络慢时下拉也不会空白。
  const now = new Date();
  const seasons = ['WINTER', 'SPRING', 'SUMMER', 'FALL'];
  const labels = { WINTER: '冬', SPRING: '春', SUMMER: '夏', FALL: '秋' };
  let index = Math.min(3, Math.floor(now.getMonth() / 3));
  let year = now.getFullYear();
  const defaults = [];
  for (let i = 0; i < 12; i++) {
    defaults.push({ season: seasons[index], year, label: `${year} ${labels[seasons[index]]}季` });
    index -= 1;
    if (index < 0) { index = 3; year -= 1; }
  }
  fillSelect(defaults);
  load();
})();
