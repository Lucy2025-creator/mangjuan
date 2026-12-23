(() => {
  const params = new URLSearchParams(location.search);
  const id = params.get('id') || '';
  const cover = document.getElementById('book-cover');
  const title = document.getElementById('book-title');
  const meta = document.getElementById('book-meta');
  const list = document.getElementById('book-chapters');
  const filter = document.getElementById('chapter-search');
  const more = document.getElementById('book-more');
  const empty = document.getElementById('book-empty');
  const remove = document.getElementById('book-delete');
  const mergeLink = document.getElementById('book-merge');

  let book = null;
  let shown = 0;
  const PAGE = 240;

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  function filtered() {
    const keyword = filter.value.trim().toLowerCase();
    if (!book) return [];
    if (!keyword) return book.chapters;
    return book.chapters.filter(chapter =>
      (chapter.title || '').toLowerCase().includes(keyword) || String(chapter.number || '').includes(keyword));
  }

  function render(reset = true) {
    if (reset) { list.replaceChildren(); shown = 0; }
    const rows = filtered();
    const slice = rows.slice(shown, shown + PAGE);
    const fragment = document.createDocumentFragment();
    for (const chapter of slice) {
      const link = el('a', 'book-chapter');
      link.href = '/reader?' + new URLSearchParams({ source: chapter.source, url: chapter.url,
        title: chapter.title || book.title });
      link.append(el('span', 'num', chapter.number != null ? String(chapter.number) : '—'));
      link.append(el('span', 'name', chapter.title || '未命名'));
      link.append(el('span', 'src', chapter.source_name || chapter.source));
      fragment.append(link);
    }
    list.append(fragment);
    shown += slice.length;
    more.hidden = shown >= rows.length;
    empty.hidden = rows.length > 0;
    empty.textContent = filter.value.trim() ? '没有匹配的章节。' : '这本书还没有章节。';
  }

  async function load() {
    if (!/^[a-f0-9]{12}$/.test(id)) {
      title.textContent = '书籍编号无效';
      empty.hidden = false;
      return;
    }
    try {
      const response = await fetch('/api/merged/book?id=' + encodeURIComponent(id));
      if (!response.ok) throw new Error((await response.json()).error || '读取失败');
      book = await response.json();
      title.textContent = book.title;
      document.title = book.title + ' · 漫卷';
      if (book.cover) {
        const img = new Image();
        img.src = book.cover;
        img.alt = book.title;
        img.referrerPolicy = 'no-referrer';
        img.addEventListener('error', () => { cover.textContent = '漫'; });
        cover.replaceChildren(img);
      } else {
        cover.textContent = (book.title || '漫').slice(0, 1);
      }
      meta.replaceChildren(
        el('span', '', `${book.count || book.chapters.length} 话`),
        el('span', '', `${(book.sources || []).length} 个来源`),
        el('span', '', '聚合书'),
      );
      mergeLink.href = '/merge?title=' + encodeURIComponent(book.title);
      filter.disabled = false;
      render(true);
    } catch (error) {
      title.textContent = '这本书打不开';
      meta.replaceChildren(el('span', '', error.message));
      empty.hidden = false;
      empty.textContent = '它可能已经从书架移除。';
    }
  }

  filter.addEventListener('input', () => render(true));
  more.addEventListener('click', () => render(false));
  remove.addEventListener('click', async () => {
    if (!book) return;
    remove.disabled = true;
    try {
      const response = await fetch('/api/merged', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ id: book.id, delete: true }),
      });
      const result = await response.json();
      if (!response.ok || result.ok === false) throw new Error(result.error || '移除失败');
      location.href = '/reader';
    } catch (error) {
      remove.disabled = false;
      meta.replaceChildren(el('span', '', error.message));
    }
  });

  load();
})();
