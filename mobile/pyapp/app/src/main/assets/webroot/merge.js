const form = document.querySelector('#merge-form');
const titleInput = document.querySelector('#merge-title');
const statusBox = document.querySelector('#merge-status');
const covBox = document.querySelector('#merge-cov');
const listBox = document.querySelector('#merge-list');
const toolbar = document.querySelector('#merge-toolbar');
const countBox = document.querySelector('#merge-count');
const srcCount = document.querySelector('#merge-src-count');
const savebar = document.querySelector('#merge-savebar');
const saveNote = document.querySelector('#save-note');
const saveButton = document.querySelector('#save-book');
const savedLink = document.querySelector('#saved-link');
const langName = { zh: '简中', hant: '繁中', ja: '日文', en: '英文', ko: '韩文', multi: '多语', it: '意大利语' };

let data = null;
let selectedSources = new Set();
const excluded = new Set();
const overrides = new Map();

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};

function candidates(chapter) {
  return [
    { source: chapter.source, source_name: chapter.source_name, url: chapter.url, title: chapter.title },
    ...(chapter.alternatives || []),
  ].filter(row => selectedSources.has(row.source));
}

function chosen(chapter) {
  return overrides.get(chapter.number) || {
    source: chapter.source, source_name: chapter.source_name, url: chapter.url, title: chapter.title,
  };
}

function visibleChapters() {
  if (!data) return [];
  return data.chapters.filter(chapter => selectedSources.has(chosen(chapter).source));
}

function paintCoverage() {
  covBox.replaceChildren(...(data.sources || []).map(row => {
    const card = el('button', 'cov-card' + (selectedSources.has(row.source) ? '' : ' off'));
    card.type = 'button';
    card.dataset.source = row.source;
    card.append(el('span', 'tick', selectedSources.has(row.source) ? '✓' : ''));
    card.append(el('strong', '', row.name || row.source));
    const range = row.min != null ? `第 ${row.min}–${row.max} 话` : '无编号';
    card.append(el('small', '', `${row.source} · ${langName[row.lang] || row.lang || '多语'} · ${row.count} 话 · ${range}`));
    card.addEventListener('click', () => {
      if (selectedSources.has(row.source)) selectedSources.delete(row.source);
      else selectedSources.add(row.source);
      for (const [number, pick] of overrides) {
        if (!selectedSources.has(pick.source)) overrides.delete(number);
      }
      paintCoverage();
      paintList();
    });
    return card;
  }));
}

function paintList() {
  const rows = visibleChapters();
  const checkedCount = rows.filter(chapter => !excluded.has(chapter.number)).length;
  countBox.textContent = String(checkedCount);
  srcCount.textContent = ` / ${rows.length} 话 · 来自 ${selectedSources.size} 个来源`;
  toolbar.hidden = false;
  savebar.classList.toggle('show', rows.length > 0);

  if (!rows.length) {
    listBox.replaceChildren(el('p', 'merge-status', '当前勾选的来源没有可读章节，换几个来源试试。'));
    return;
  }

  listBox.replaceChildren(...rows.map(chapter => {
    const pick = chosen(chapter);
    const key = chapter.number;
    const row = el('div', 'merge-row' + (excluded.has(key) ? ' off' : ''));
    const check = el('input', 'merge-check');
    check.type = 'checkbox';
    check.checked = !excluded.has(key);
    check.setAttribute('aria-label', `选择第 ${chapter.number} 话`);
    check.addEventListener('change', () => {
      if (check.checked) excluded.delete(key);
      else excluded.add(key);
      paintList();
    });
    row.append(check);
    row.append(el('span', 'merge-num', chapter.number != null ? String(chapter.number) : '—'));
    row.append(el('span', 'merge-title', pick.title || chapter.title || '未命名'));
    row.append(el('span', 'merge-src', pick.source_name || pick.source));

    const alt = candidates(chapter);
    if (alt.length > 1) {
      const button = el('button', 'alt-btn', `换源 ${alt.length}`);
      button.type = 'button';
      button.title = alt.map(item => item.source_name || item.source).join(' / ');
      button.addEventListener('click', () => {
        const current = chosen(chapter);
        const index = Math.max(0, alt.findIndex(item => item.source === current.source && item.url === current.url));
        const next = alt[(index + 1) % alt.length];
        if (next.source === chapter.source && next.url === chapter.url) overrides.delete(key);
        else overrides.set(key, next);
        paintList();
      });
      row.append(button);
    }
    return row;
  }));
}

async function runMerge(title) {
  title = (title || '').trim();
  if (!title) return;
  titleInput.value = title;
  const url = new URL(location.href);
  url.searchParams.set('title', title);
  history.replaceState(null, '', url);

  statusBox.classList.remove('error');
  statusBox.textContent = '正在各来源查找并对齐章节…（最多约 1 分钟）';
  covBox.replaceChildren();
  listBox.replaceChildren();
  toolbar.hidden = true;
  savebar.classList.remove('show');
  savedLink.hidden = true;
  saveButton.disabled = false;

  try {
    const response = await fetch('/api/merge?' + new URLSearchParams({ title }));
    const payload = await response.json();
    if (!response.ok) {
      statusBox.textContent = payload.error || '聚合失败';
      statusBox.classList.add('error');
      return;
    }
    if (!payload.chapters || !payload.chapters.length) {
      statusBox.textContent = payload.message || '没有拼出可读章节';
      return;
    }
    data = payload;
    selectedSources = new Set((payload.sources || []).map(row => row.source));
    excluded.clear();
    overrides.clear();
    statusBox.textContent = payload.message || `拼出 ${payload.total} 话`;
    paintCoverage();
    paintList();
  } catch (error) {
    statusBox.textContent = '聚合请求失败：' + error.message;
    statusBox.classList.add('error');
  }
}

async function saveBook() {
  if (!data) return;
  const rows = visibleChapters().filter(chapter => !excluded.has(chapter.number));
  if (!rows.length) {
    saveNote.textContent = '至少选一话再保存';
    return;
  }
  const sources = (data.sources || []).filter(row => selectedSources.has(row.source));
  const cover = (sources.find(row => row.image) || {}).image || '';
  saveButton.disabled = true;
  saveNote.textContent = '正在写入书架…';
  try {
    const response = await fetch('/api/merged', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({
        title: data.title,
        cover,
        sources,
        chapters: rows.map(chapter => {
          const pick = chosen(chapter);
          return { source: pick.source, source_name: pick.source_name, url: pick.url,
                   title: pick.title || chapter.title, number: chapter.number };
        }),
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '保存失败');
    saveNote.textContent = `已保存《${result.title}》共 ${result.count} 话`;
    savedLink.href = '/book?id=' + result.id;
    savedLink.hidden = false;
    savebar.classList.add('show');
  } catch (error) {
    saveNote.textContent = error.message;
    saveButton.disabled = false;
  }
}

form.addEventListener('submit', event => { event.preventDefault(); runMerge(titleInput.value); });
document.querySelector('#select-all').addEventListener('click', () => {
  visibleChapters().forEach(chapter => excluded.delete(chapter.number));
  paintList();
});
document.querySelector('#select-none').addEventListener('click', () => {
  visibleChapters().forEach(chapter => excluded.add(chapter.number));
  paintList();
});
saveButton.addEventListener('click', saveBook);

const params = new URLSearchParams(location.search);
if (params.get('title')) runMerge(params.get('title'));
