(() => {
  const state = { loaded: false, queue: [], showing: false };
  let modal = null;

  function mount() {
    if (document.querySelector('#achievement-layer')) return;
    const layer = document.createElement('div');
    layer.id = 'achievement-layer';
    layer.innerHTML = `
      <div class="ach-modal-backdrop" id="ach-modal" hidden>
        <div class="ach-modal" role="dialog" aria-modal="true" aria-labelledby="ach-title">
          <button type="button" class="ach-close" id="ach-close" aria-label="关闭">×</button>
          <div class="ach-head">
            <span class="section-kicker">HIDDEN BADGES</span>
            <h2 id="ach-title">我的勋章</h2>
            <p id="ach-sub">只展示已经获得的隐藏成就</p>
          </div>
          <div class="ach-grid" id="ach-grid" aria-live="polite"></div>
          <div class="ach-empty" id="ach-empty" hidden role="status">还没有解锁成就。去读一章、打个卡，勋章会自己出现。</div>
        </div>
      </div>
      <div class="ach-toast-layer" id="ach-toast-layer" aria-live="polite"></div>`;
    document.body.appendChild(layer);
    modal = layer.querySelector('#ach-modal');
    layer.querySelector('#ach-close').addEventListener('click', () => { modal.hidden = true; });
    modal.addEventListener('click', event => { if (event.target === modal) modal.hidden = true; });
    document.addEventListener('keydown', event => { if (event.key === 'Escape' && !modal.hidden) modal.hidden = true; });
  }

  function icon(row) {
    return `<span class="ach-icon ach-${row.tier || 'bronze'}" aria-hidden="true">${row.icon || '✦'}</span>`;
  }

  function card(row, options = {}) {
    const date = row.at ? new Date(row.at * 1000).toLocaleDateString('zh-CN') : '';
    return `<article class="ach-card ${row.tier === 'rainbow' ? 'ach-special' : ''}">
      ${icon(row)}
      <div class="ach-copy"><strong>${escapeHtml(row.name)}</strong><p>${escapeHtml(row.desc)}</p>
      ${date ? `<small>${date} 获得</small>` : ''}</div>
    </article>`;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  }

  function updateCount(count, total = 100) {
    document.querySelectorAll('#achievement-count').forEach(node => { node.textContent = String(count); });
    document.querySelectorAll('#achievement-total').forEach(node => { node.textContent = String(total); });
  }

  async function fetchState() {
    const response = await fetch('/api/achievements?ts=' + Date.now(), { cache: 'no-store' });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    return response.json();
  }

  async function refresh(options = {}) {
    try {
      const data = await fetchState();
      updateCount(data.count || 0, data.total || 100);
      state.loaded = true;
      if (options.showNew !== false && Array.isArray(data.new)) {
        data.new.forEach(row => enqueue(row));
      }
      return data;
    } catch {
      return null;
    }
  }

  function enqueue(row) {
    if (!row || state.queue.some(item => item.id === row.id)) return;
    state.queue.push(row);
    if (!state.showing) nextToast();
    state.queue.length && document.dispatchEvent(new CustomEvent('mj-achievement', { detail: row }));
  }

  function nextToast() {
    const row = state.queue.shift();
    if (!row) { state.showing = false; return; }
    state.showing = true;
    const layer = document.querySelector('#ach-toast-layer');
    if (!layer) { state.showing = false; return; }
    const toast = document.createElement('div');
    toast.className = 'ach-toast';
    toast.innerHTML = `${icon(row)}<div><span>ACHIEVEMENT UNLOCKED</span><strong>${escapeHtml(row.name)}</strong><small>${escapeHtml(row.desc)}</small></div>`;
    layer.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('in'));
    setTimeout(() => {
      toast.classList.remove('in');
      setTimeout(() => { toast.remove(); state.showing = false; nextToast(); }, 450);
    }, 4300);
  }

  async function open() {
    mount();
    modal.hidden = false;
    const grid = modal.querySelector('#ach-grid');
    grid.innerHTML = '<div class="ach-loading">正在读取勋章墙…</div>';
    try {
      const data = await fetchState();
      updateCount(data.count || 0, data.total || 100);
      const rows = Array.isArray(data.unlocked) ? data.unlocked : [];
      grid.innerHTML = rows.map(row => card(row)).join('');
      modal.querySelector('#ach-empty').hidden = rows.length > 0;
      modal.querySelector('#ach-sub').textContent = `已获得 ${rows.length} / ${data.total || 100} 枚隐藏勋章`;
      if (Array.isArray(data.new)) data.new.forEach(row => enqueue(row));
    } catch (error) {
      grid.innerHTML = `<div class="ach-loading">勋章墙读取失败：${escapeHtml(error.message)}</div>`;
    }
  }

  async function record(eventName) {
    try {
      const response = await fetch('/api/events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ event: eventName }),
      });
      const data = await response.json();
      if (Array.isArray(data.new)) {
        data.new.forEach(row => enqueue(row));
        refresh({ showNew: false });
      }
    } catch { /* 成就不影响主流程 */ }
  }

  function showRows(rows) {
    mount();
    modal.hidden = false;
    const grid = modal.querySelector('#ach-grid');
    grid.innerHTML = (rows || []).map(row => card(row)).join('');
    modal.querySelector('#ach-empty').hidden = Boolean(rows && rows.length);
    modal.querySelector('#ach-sub').textContent = `本次解锁 ${rows?.length || 0} 枚隐藏勋章`;
  }

  function bind() {
    mount();
    document.querySelectorAll('#achievement-button, #me-achievements').forEach(button => {
      if (button.dataset.bound) return;
      button.dataset.bound = '1';
      button.addEventListener('click', open);
    });
    document.addEventListener('mj-achievements-refresh', () => refresh({ showNew: true }));
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh({ showNew: true }); });
  }

  window.MjAchievements = { refresh, open, record, showRows, enqueue };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => { bind(); refresh({ showNew: false }); });
  else { bind(); refresh({ showNew: false }); }
})();
