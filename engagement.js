(() => {
  let state = null;

  function toast(message) {
    let layer = document.querySelector('#engagement-toast-layer');
    if (!layer) {
      layer = document.createElement('div');
      layer.id = 'engagement-toast-layer';
      layer.className = 'engagement-toast-layer';
      document.body.appendChild(layer);
    }
    const node = document.createElement('div');
    node.className = 'engagement-toast';
    node.textContent = message;
    layer.appendChild(node);
    requestAnimationFrame(() => node.classList.add('in'));
    setTimeout(() => {
      node.classList.remove('in');
      setTimeout(() => node.remove(), 350);
    }, 2600);
  }

  function syncUnlocks(unlocked) {
    const set = new Set(unlocked || []);
    const accent = document.querySelector('#personal-accent');
    const font = document.querySelector('#personal-font');
    accent?.querySelector('option[value="molten"]')?.removeAttribute('disabled');
    font?.querySelector('option[value="hand"]')?.removeAttribute('disabled');
    if (accent && !set.has('accent-gold')) accent.querySelector('option[value="molten"]')?.setAttribute('disabled', '');
    if (font && !set.has('font-hand')) font.querySelector('option[value="hand"]')?.setAttribute('disabled', '');
  }

  function renderRewards(data) {
    const list = document.querySelector('#reward-list');
    if (!list) return;
    const points = Math.max(0, Number(data.points || 0));
    const balance = document.querySelector('#reward-points');
    if (balance) balance.textContent = `${points} 积分`;
    const unlocked = new Set(data.unlocked_rewards || []);
    syncUnlocks([...unlocked]);
    list.replaceChildren();
    for (const item of data.rewards || []) {
      const row = document.createElement('div');
      row.className = 'reward-item';
      const icon = document.createElement('span');
      icon.className = 'reward-icon';
      icon.textContent = item.icon || '◇';
      const copy = document.createElement('div');
      copy.className = 'reward-copy';
      const title = document.createElement('strong');
      title.textContent = item.name || item.id;
      if (item.id === 'makeup') {
        const stock = document.createElement('span');
        stock.className = 'reward-stock';
        stock.textContent = `×${Math.max(0, Number(data.makeup || 0))}`;
        title.appendChild(stock);
      }
      const desc = document.createElement('small');
      desc.textContent = item.desc || '';
      copy.append(title, desc);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'reward-buy';
      button.dataset.reward = item.id;
      const permanent = item.kind === 'permanent';
      if (permanent && unlocked.has(item.id)) {
        button.textContent = '已解锁';
        button.disabled = true;
      } else if (points < Number(item.cost || 0)) {
        button.textContent = `${item.cost} 分`;
        button.disabled = true;
        button.title = `还差 ${Number(item.cost || 0) - points} 积分`;
      } else {
        button.textContent = `${item.cost} 分兑换`;
      }
      row.append(icon, copy, button);
      list.appendChild(row);
    }
  }

  async function redeem(itemId) {
    const button = document.querySelector(`#reward-list .reward-buy[data-reward="${itemId}"]`);
    if (button) { button.disabled = true; button.textContent = '兑换中…'; }
    try {
      const response = await fetch('/api/rewards/redeem', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ id: itemId }),
      });
      const data = await response.json();
      if (!data.ok) {
        const message = data.error === 'not_enough_points' ? '积分还不够，先去读几页吧。'
          : data.error === 'already_unlocked' ? '这个奖励已经解锁了。' : '兑换失败，请稍后再试。';
        toast(message);
        if (state) renderRewards(state);
        return;
      }
      toast(data.redeemed === 'makeup' ? '补签卡已放入口袋。' : '奖励已永久解锁。');
      render(data);
      document.dispatchEvent(new CustomEvent('mj-rewards-refresh'));
    } catch {
      toast('兑换失败，请检查本地服务');
      if (state) renderRewards(state);
    }
  }

  // 连续天数状态：中断/补签可续/距下一档进度；节点按需动态创建，不依赖入口 HTML。
  function renderStreakStatus(data) {
    let status = document.querySelector('#checkin-status');
    const anchor = document.querySelector('#checkin-streak');
    if (!status) {
      if (!anchor) return;
      status = document.createElement('p');
      status.id = 'checkin-status';
      status.className = 'checkin-status';
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const host = anchor.closest('.checkin-row, .checkin-card, div') || anchor.parentElement;
      host?.append(status);
    }
    if (data.checked) { status.textContent = '今日已打卡，继续保持。'; return; }
    if (data.streak_broken) {
      status.textContent = data.makeup_saveable ? '有补签卡可续上连续天数。' : '连续已中断，下次打卡重新累计。';
      return;
    }
    const toTarget = Number(data.streak_to_target || 0);
    if (toTarget > 0) status.textContent = `距下一档连续 ${data.next_streak_target} 天还差 ${toTarget} 天。`;
    else status.textContent = '已达成最高连续里程碑。';
  }

  function render(data) {
    state = data;
    const pages = Math.max(0, Number(data.pages || 0));
    const seconds = Math.max(0, Number(data.seconds || 0));
    const targetPages = Number(data.target_pages || 30);
    const targetSeconds = Number(data.target_seconds || 900);
    const streak = Number(data.streak || 0);
    const points = Number(data.points || 0);
    const checked = Boolean(data.checked);
    const set = (selector, value) => { const node = document.querySelector(selector); if (node) node.textContent = value; };
    set('#checkin-streak', `连续 ${streak} 天`);
    renderStreakStatus(data);
    set('#checkin-points', `${points} 积分`);
    set('#checkin-pages', `今日 ${pages} / ${targetPages} 页`);
    set('#checkin-time', `今日 ${Math.floor(seconds / 60)} / ${Math.floor(targetSeconds / 60)} 分钟`);
    const pageBar = document.querySelector('#checkin-pages-bar');
    const timeBar = document.querySelector('#checkin-time-bar');
    if (pageBar) pageBar.style.width = Math.min(100, Math.round(pages / targetPages * 100)) + '%';
    if (timeBar) timeBar.style.width = Math.min(100, Math.round(seconds / targetSeconds * 100)) + '%';
    const button = document.querySelector('#checkin-button');
    if (button) {
      button.disabled = checked;
      button.textContent = checked ? '今日已打卡' : '今日打卡';
      button.classList.toggle('is-checked', checked);
    }
    if (document.querySelector('#achievement-count')) {
      const count = Number(data.achievements?.count || 0);
      document.querySelector('#achievement-count').textContent = String(count);
    }
    renderRewards(data);
  }

  async function load() {
    try {
      const response = await fetch('/api/checkin?ts=' + Date.now(), { cache: 'no-store' });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      render(await response.json());
    } catch { /* 打卡卡片离线时保持隐藏状态 */ }
  }

  async function checkin() {
    const button = document.querySelector('#checkin-button');
    if (button) { button.disabled = true; button.textContent = '打卡中…'; }
    try {
      const response = await fetch('/api/checkin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: '{}',
      });
      const data = await response.json();
      render(data);
      if (data.already) toast('今天已经打过卡了，明天再来。');
      else {
        toast(`打卡成功 · +${data.reward || 3} 积分${data.streak >= 7 ? ` · 连续 ${data.streak} 天` : ''}`);
        (data.new || []).forEach(row => window.MjAchievements?.enqueue?.(row));
        document.dispatchEvent(new CustomEvent('mj-achievements-refresh'));
      }
    } catch {
      toast('打卡失败，请检查本地服务');
      if (button) { button.disabled = false; button.textContent = '今日打卡'; }
    }
  }

  function bind() {
    const button = document.querySelector('#checkin-button');
    if (button && !button.dataset.bound) {
      button.dataset.bound = '1';
      button.addEventListener('click', checkin);
    }
    document.addEventListener('click', (event) => {
      const target = event.target.closest?.('#reward-list .reward-buy[data-reward]');
      if (!target || target.disabled) return;
      redeem(target.dataset.reward);
    });
    document.addEventListener('mj-search-end', () => {
      window.MjAchievements?.refresh?.({ showNew: true });
    });
    document.addEventListener('mj-favorite', () => window.MjAchievements?.refresh?.({ showNew: true }));
    document.addEventListener('mj-progress', () => {
      window.MjAchievements?.refresh?.({ showNew: true });
      if (document.querySelector('#checkin-pages')) load();
    });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  }

  window.MjCheckin = { load, checkin, get state() { return state; } };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => { bind(); load(); });
  else { bind(); load(); }
})();
