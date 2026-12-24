(() => {
  const categoryEl = document.querySelector('#feedback-category');
  const messageEl = document.querySelector('#feedback-message');
  const contactEl = document.querySelector('#feedback-contact');
  const countEl = document.querySelector('#feedback-count');
  const metaEl = document.querySelector('#feedback-meta');
  const statusEl = document.querySelector('#feedback-status');
  const submitEl = document.querySelector('#feedback-submit');
  const retryEl = document.querySelector('#feedback-retry');
  const historyEl = document.querySelector('#feedback-history');

  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));

  const versionMeta = document.querySelector('meta[name="mj-version"]');
  const version = versionMeta ? versionMeta.content : '';
  const page = location.pathname || '/';
  metaEl.textContent = `版本：${version || '—'} · 页面：${page}`;

  const CATEGORY_LABELS = { bug: '问题反馈', suggestion: '功能建议', source: '来源问题', other: '其他' };

  function setStatus(text, kind) {
    statusEl.textContent = text || '';
    statusEl.className = 'feedback-status' + (kind ? ` feedback-${kind}` : '');
  }

  function refreshCount() {
    const len = messageEl.value.length;
    countEl.textContent = `${len} / 2000`;
  }
  messageEl.addEventListener('input', refreshCount);
  refreshCount();

  async function postJSON(url, payload) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify(payload),
    });
    let data = {};
    try { data = await resp.json(); } catch (_) { data = {}; }
    return { status: resp.status, data };
  }

  async function submitFeedback() {
    const message = messageEl.value.trim();
    if (!message) {
      setStatus('请先填写反馈内容。', 'warn');
      messageEl.focus();
      return;
    }
    submitEl.disabled = true;
    setStatus('正在提交…', '');
    try {
      const payload = {
        category: categoryEl.value,
        message,
        contact: contactEl.value.trim(),
        page,
        version,
      };
      const { data } = await postJSON('/api/feedback', payload);
      if (data.ok) {
        setStatus('反馈已发送，感谢！', 'ok');
        messageEl.value = '';
        contactEl.value = '';
        refreshCount();
      } else if (data.queued) {
        setStatus('公网渠道暂不可用，已保存到本机待重试。', 'warn');
      } else {
        setStatus(data.error || '提交失败，请稍后再试。', 'warn');
      }
    } catch (err) {
      setStatus('网络异常，反馈已保留在本机待重试。', 'warn');
    } finally {
      submitEl.disabled = false;
      loadHistory();
    }
  }

  function formatTime(iso) {
    if (!iso) return '—';
    try {
      const d = new Date(iso);
      return d.toLocaleString();
    } catch (_) { return iso; }
  }

  function renderHistory(items) {
    if (!items || !items.length) {
      historyEl.innerHTML = '<div class="feedback-empty">还没有反馈记录。</div>';
      return;
    }
    historyEl.replaceChildren(...items.map(row => {
      const item = document.createElement('div');
      item.className = 'feedback-item' + (row.status === 'pending' ? ' feedback-pending' : '');
      const label = CATEGORY_LABELS[row.category] || row.category || '其他';
      const state = row.status === 'pending' ? '待发送' : '已发送';
      const meta = `#${esc(row.id)} · ${esc(label)} · ${esc(state)} · ${esc(formatTime(row.updated_at || row.created_at))}`;
      const contact = row.contact ? `<div class="feedback-contact">联系方式：${esc(row.contact)}</div>` : '';
      const note = row.status === 'pending' && row.last_error
        ? `<div class="feedback-last-error">上次失败：${esc(row.last_error)}</div>` : '';
      item.innerHTML = `
        <div class="feedback-item-meta">${meta}</div>
        <div class="feedback-item-message">${esc(row.message)}</div>
        ${contact}${note}`;
      return item;
    }));
  }

  async function loadHistory() {
    try {
      const resp = await fetch('/api/feedback/outbox?limit=100');
      const data = await resp.json();
      renderHistory(data.items || []);
    } catch (_) {
      historyEl.innerHTML = '<div class="feedback-empty">读取本地历史失败。</div>';
    }
  }

  async function retryPending() {
    retryEl.disabled = true;
    setStatus('正在重试待发送记录…', '');
    try {
      const { data } = await postJSON('/api/feedback/retry', {});
      if (data.ok) {
        setStatus(`重试完成：成功 ${data.sent} 条，失败 ${data.failed} 条。`, data.failed ? 'warn' : 'ok');
      } else {
        setStatus('重试失败，请稍后再试。', 'warn');
      }
    } catch (_) {
      setStatus('网络异常，重试未完成。', 'warn');
    } finally {
      retryEl.disabled = false;
      loadHistory();
    }
  }

  submitEl.addEventListener('click', submitFeedback);
  retryEl.addEventListener('click', retryPending);
  loadHistory();
})();
