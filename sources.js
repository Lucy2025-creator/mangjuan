const find = id => document.getElementById(id);
const input = find('source-query');
const auditInput = find('source-audit-query');
const language = find('source-language');
const status = find('source-status');
const confidence = find('source-confidence');
const previous = find('sites-previous');
const next = find('sites-next');
const list = find('site-list');
const pageSize = 48;
const number = new Intl.NumberFormat('zh-CN');
const languageNames = new Intl.DisplayNames(['zh-CN'], { type: 'language', fallback: 'code' });
let inventory;
let registry = {};
let page = 1;

function chineseLanguage(code) {
  return code === 'hant' || /^zh(?:-|$)/i.test(code);
}

function languageName(code) {
  if (code === 'hant') return '繁体中文';
  if (code === 'multi' || code === 'all') return '多语';
  try {
    return languageNames.of(code);
  } catch {
    return code;
  }
}

function element(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function external(label, address) {
  const link = element('a', label);
  link.href = address;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function sourceCard(source) {
  const integrated = source.active.find(entry => registry[entry.id]);
  const detail = integrated ? registry[integrated.id] : null;
  const card = element('li', '', 'side-card inventory-site' + (detail?.preferred ? ' preferred' : ''));
  const title = element('h2', '');
  title.append(external(source.names[0] || source.host, source.urls[0]));
  if (detail?.confidence?.score) {
    const badge = element('span', String(detail.confidence.score), 'source-confidence inventory-confidence');
    badge.title = `来源置信度 ${detail.confidence.score}/100 · ${detail.confidence.evidence || ''}`;
    title.append(badge);
  }
  const caption = detail?.auto_dead ? '自动隔离：连续两轮实测失败'
    : detail?.dead ? '已剔除：上游不可读'
    : detail?.reader_state === 'down' ? '内读最近失败'
    : detail?.reader_state === 'degraded' ? '内读待复核'
    : detail?.last_audit && !detail.last_audit.ok ? '最近实测未通过'
    : detail?.reader ? '支持内读'
    : source.active.length ? '已接入搜索' : '候选站点';
  if (detail?.dead) card.classList.add('dead');
  if (detail) {
    const pin = element('button', detail.preferred ? '★ 优先' : '☆ 优先', 'inventory-pin');
    pin.type = 'button';
    pin.title = detail.preferred ? '取消优先搜索' : '设为优先搜索';
    pin.addEventListener('click', () => togglePreferred(integrated.id));
    title.append(pin);
    if (!detail.dead && detail.searched) {
      const audit = detail.audit || detail.last_audit;
      // 3.9.25：靠“站点自取作品”补测通过的来源单独标出来，不和搜索命中的通过混在一起。
      // 3.9.28：另外标出“阅读器实测”——按阅读器链路（目录→首话→首图）复跑过。
      // 3.9.31：站点首页能正常返回、只是站内没有我们用来探测的那部作品，
      // 以前一律显示「未通过」，看起来像站点坏了。现在单独标成「站点正常」。
      const alive = !audit?.ok && !audit?.needs_proxy && audit?.reachable;
      const label = audit?.ok
        ? (audit.reader_verified ? '✓ 阅读器实测'
          : audit.seed === 'site' ? '✓ 可读（站点自取）' : '✓ 四段通过')
        : audit?.needs_proxy ? '⚠ 需代理' : alive ? '○ 站点正常' : audit ? '未通过' : '实测';
      const test = element('button', label, 'inventory-test'
        + (audit?.ok ? ' ok' : audit ? (audit.needs_proxy ? ' proxy' : alive ? ' alive' : ' bad') : ''));
      test.type = 'button';
      test.title = audit
        ? `最近实测：${audit.query || '自动'} · ${audit.ok
          ? (audit.reader_verified ? '已按阅读器链路（目录→首话→首图）复跑通过'
            : audit.seed === 'site' ? '站内搜不到该词，改用站点首页作品实测通过' : '四段通过')
          : alive ? '首页可正常访问，只是探测词这本书站内没有；换本书仍可能读到'
            : (audit.detail ? `${audit.error || '未通过'}（${audit.detail}）` : audit.error || audit.stage || '未通过')}`
        : '用“实测词”跑搜索→目录→首话→首图';
      test.addEventListener('click', () => testSource(integrated.id, test));
      title.append(test);
    }
  }
  card.append(title, element('span', caption, 'inventory-state'));
  card.append(element('p', source.host, 'inventory-host'));
  if (detail?.last_audit) {
    const audit = detail.last_audit;
    const text = audit.ok
      ? `最近实测通过：${audit.query || '自动'} · ${audit.pages || 0} 页 · ${(audit.ms || 0) / 1000}s`
      : `最近实测未通过：${audit.query || '自动'} · ${audit.error || audit.stage || '未知原因'}`;
    const line = element('p', text, 'inventory-health' + (audit.ok ? '' : ' warn'));
    if (audit.error) line.title = audit.error;
    card.append(line);
  }
  if (detail?.health?.samples) {
    const health = detail.health;
    const text = health.state === 'down'
      ? `连续失败 ${health.fail_streak} 次 · 已暂停宽搜，可点测试恢复`
      : health.success_rate != null
      ? `运行健康 ${Math.round(health.success_rate * 100)}% · ${health.samples} 次`
      : `运行 ${health.samples} 次`;
    const line = element('p', text, 'inventory-health' + (health.fail_streak >= 2 ? ' warn' : ''));
    if (health.last_error) line.title = health.last_error;
    card.append(line);
  }
  const aliases = source.names.slice(1, 4);
  if (aliases.length) card.append(element('p', aliases.join(' · ')));
  const languages = [...new Set(source.languages.map(languageName))];
  card.append(element('p', [...languages, ...source.references].join(' · ')));
  if (source.observation) card.append(element('p', source.observation, 'inventory-evidence'));
  else if (source.probe?.state === 'HTTP 200') card.append(element('p', '首页响应 HTTP 200'));
  else if (source.probe?.state.startsWith('HTTP ')) card.append(element('p', source.probe.state));
  if (source.ratings.includes('CONTENT_WARNING_NSFW')) card.append(element('p', '上游标注成人向'));
  return card;
}

async function testSource(id, button) {
  const query = (auditInput?.value || '').trim() || '海贼王';
  const label = button.textContent;
  button.disabled = true;
  button.textContent = '实测中…';
  try {
    const response = await fetch('/api/sources/audit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ id, query })
    });
    const data = await response.json();
    if (!response.ok || !data) throw new Error(data?.error || '实测失败');
    const detail = registry[id];
    if (detail) detail.audit = data;
    if (data.ok) {
      button.textContent = data.reader_verified ? '✓ 阅读器实测'
        : data.seed === 'site' ? '✓ 可读（站点自取）' : '✓ 四段通过';
      button.classList.add('ok');
      find('inventory-count').textContent = data.seed === 'site'
        ? `站内搜不到「${query}」，改用站点首页作品实测通过 · ${data.pages || 0} 页 · ${(data.ms || 0) / 1000}s`
        : `实测通过：${query} · ${data.pages || 0} 页 · ${(data.ms || 0) / 1000}s`;
    } else {
      button.textContent = data.stage === 'search' ? '搜不到' : '未通过';
      button.classList.add('bad');
      button.title = data.error || '';
      find('inventory-count').textContent =
        `实测未通过：${query} · ${data.error || '未知原因'}`;
    }
  } catch (error) {
    button.textContent = '重试';
    button.disabled = false;
    find('inventory-count').textContent = error.message;
  } finally {
    button.disabled = false;
    if (button.textContent === '实测中…') button.textContent = label;
  }
}

const bulkRun = find('audit-all-run');
const bulkFull = find('audit-all-full');
const bulkState = find('audit-all-state');
let bulkTimer = 0;
let bulkLimit = 120;

function bulkSay(message, tone) {
  if (!bulkState) return;
  bulkState.textContent = message;
  bulkState.dataset.tone = tone || '';
}

async function pollBulkAudit() {
  try {
    const response = await fetch('/api/sources/audit-all/status', { cache: 'no-store' });
    if (!response.ok) throw new Error('进度接口不可用');
    const job = await response.json();
    if (job.state === 'running') {
      const percent = job.total ? Math.round(job.done / job.total * 100) : 0;
      bulkSay(`后台实测 ${job.done}/${job.total}（${percent}%） · 通过 ${job.passed} · 失败 ${job.failed}`);
      bulkTimer = setTimeout(pollBulkAudit, 2000);
      return;
    }
    bulkRun.disabled = false;
    bulkFull.disabled = false;
    bulkRun.textContent = '再测一轮';
    bulkFull.textContent = '再全量巡检一次';
    if (job.state === 'done') {
      const failed = (job.recent || []).filter(row => !row.ok).slice(-2)
        .map(row => `${row.source}: ${row.error || row.stage || '未通过'}`).join('；');
      bulkSay(`批量实测完成：通过 ${job.passed} / 失败 ${job.failed}${failed ? ` · ${failed}` : ''}`,
        job.failed ? 'warn' : 'ok');
      setTimeout(() => location.reload(), 1600);
    } else if (job.state === 'idle') {
      bulkSay('服务刚重启，上一轮进度已丢失；可以重新开始。', 'warn');
    } else {
      bulkSay(job.error || '批量实测未启动', 'warn');
    }
  } catch (error) {
    bulkTimer = setTimeout(pollBulkAudit, 3000);
    bulkSay(`等待后台进度：${error.message}`, 'warn');
  }
}

async function runBulkAudit(limit = 120) {
  if (bulkTimer) clearTimeout(bulkTimer);
  bulkLimit = limit;
  bulkRun.disabled = true;
  bulkFull.disabled = true;
  bulkRun.textContent = limit ? '正在启动…' : '全量启动中…';
  bulkFull.textContent = limit ? '批量实测前 120 个优先源' : '全量启动中…';
  bulkSay(limit ? '正在挑选有内读入口的来源，随后后台逐源跑四段…'
    : '正在建立全量清单（会包含所有有内读入口的来源），耗时较长但可继续浏览…', 'busy');
  try {
    const response = await fetch('/api/sources/audit-all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({
        query: (auditInput?.value || '').trim() || 'auto',
        limit
      })
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data?.error || '启动失败');
    bulkSay(`已启动 ${data.job.total} 个来源；可继续浏览，结果会自动刷新。`, 'busy');
    bulkTimer = setTimeout(pollBulkAudit, 1500);
  } catch (error) {
    bulkRun.disabled = false;
    bulkFull.disabled = false;
    bulkRun.textContent = '批量实测前 120 个优先源';
    bulkFull.textContent = '全量巡检全部来源';
    bulkSay(`启动失败：${error.message}`, 'warn');
  }
}

if (bulkRun) bulkRun.addEventListener('click', () => runBulkAudit(120));
if (bulkFull) bulkFull.addEventListener('click', () => runBulkAudit(0));
if (bulkState) fetch('/api/sources/audit-all/status', { cache: 'no-store' })
  .then(response => response.json())
  .then(job => {
    if (job.state === 'running') {
      bulkRun.disabled = true;
      bulkFull.disabled = true;
      bulkRun.textContent = '实测进行中…';
      bulkFull.textContent = '全量实测进行中…';
      pollBulkAudit();
    } else if (job.state === 'done' && job.total) {
      bulkSay(`上一轮：通过 ${job.passed} / ${job.failed} 失败 · ${new Date(job.finished * 1000).toLocaleString('zh-CN')}`,
        job.failed ? 'warn' : 'ok');
    }
  }).catch(() => {});

async function togglePreferred(id) {  const current = registry[id];
  if (!current) return;
  try {
    const response = await fetch('/api/sources/preferred', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ id, preferred: !current.preferred })
    });
    if (!response.ok) throw new Error('保存失败');
    const data = await response.json();
    const preferred = new Set(data.preferred || []);
    for (const [key, row] of Object.entries(registry)) row.preferred = preferred.has(key);
    render();
  } catch (error) {
    find('inventory-count').textContent = error.message;
  }
}

function render() {
  if (!inventory) return;
  const query = input.value.trim().normalize('NFKC').toLowerCase();
  const results = inventory.sources.filter(source => {
    if (language.value === 'chinese' && !source.languages.some(chineseLanguage)) return false;
    if (language.value && language.value !== 'chinese' && !source.languages.includes(language.value)) return false;
    if (status.value === 'reader' && !source.active.some(entry => entry.reader)) return false;
    if (status.value === 'search' && !source.active.length) return false;
    if (status.value === 'candidate' && source.active.length) return false;
    if (status.value === 'preferred' && !source.active.some(entry => registry[entry.id]?.preferred)) return false;
    if (status.value === 'healthy') {
      const entry = source.active.find(row => registry[row.id]?.health?.samples >= 2);
      if (!entry || registry[entry.id].health.success_rate < 0.8) return false;
    }
    if (status.value === 'failing') {
      const entry = source.active.find(row => registry[row.id]?.health?.fail_streak >= 2);
      if (!entry) return false;
    }
    if (confidence.value) {
      const entry = source.active.find(row => registry[row.id]);
      if (!entry || registry[entry.id]?.confidence?.tier !== confidence.value) return false;
    }
    return !query || [source.host, ...source.names, ...source.references].some(value =>
      value.normalize('NFKC').toLowerCase().includes(query));
  });
  const pages = Math.max(1, Math.ceil(results.length / pageSize));
  page = Math.min(page, pages);
  const first = (page - 1) * pageSize;
  const cards = results.slice(first, first + pageSize).map(sourceCard);
  list.replaceChildren(...cards);
  find('inventory-count').textContent = results.length ? `共 ${number.format(results.length)} 个域名` : '没有匹配的站点';
  find('inventory-pagination').hidden = pages <= 1;
  find('sites-page').textContent = `${page} / ${pages}`;
  previous.disabled = page === 1;
  next.disabled = page === pages;
}

function resetPage() {
  page = 1;
  render();
}

input.addEventListener('input', resetPage);
language.addEventListener('change', resetPage);
status.addEventListener('change', resetPage);
confidence.addEventListener('change', resetPage);
for (const [button, delta] of [[previous, -1], [next, 1]]) {
  button.addEventListener('click', () => {
    page += delta;
    render();
    find('inventory-count').scrollIntoView({ block: 'start' });
  });
}

async function init() {
  const [inventoryResponse, registryResponse] = await Promise.all([
    fetch('/api/manga-sources'),
    fetch('/api/sources', { headers: { 'X-Mangjuan': 'reader' } })
  ]);
  if (!inventoryResponse.ok) throw new Error('清单暂时无法加载');
  inventory = await inventoryResponse.json();
  registry = registryResponse.ok ? await registryResponse.json() : {};
  const knownIds = new Set(inventory.sources.flatMap(source => source.active.map(entry => entry.id)));
  const extraSources = Object.entries(registry)
    .filter(([id, row]) => id.startsWith('ws-') && row.candidate && !row.catalog && !knownIds.has(id))
    .map(([id, row]) => ({
      host: (row.url || '').replace(/^https?:\/\//, '').split('/')[0],
      names: [row.name || id],
      urls: [row.url],
      languages: [row.lang || 'zh'],
      references: ['站内搜索实测'],
      active: [{ id, reader: false }],
      ratings: [],
      observation: row.confidence?.evidence || '站内搜索实测通过'
    }));
  if (extraSources.length) inventory.sources.push(...extraSources);
  inventory.sources.sort((a, b) => {
    const aDetail = a.active.map(entry => registry[entry.id]).find(Boolean);
    const bDetail = b.active.map(entry => registry[entry.id]).find(Boolean);
    return Number(b.active.length > 0) - Number(a.active.length > 0)
      || Number(bDetail?.preferred || false) - Number(aDetail?.preferred || false)
      || (bDetail?.confidence?.score || 0) - (aDetail?.confidence?.score || 0)
      || a.host.localeCompare(b.host);
  });
  const readerHosts = Object.values(registry).filter(row => row.reader && !row.dead).length;
  const scores = Object.values(registry).filter(row => row.confidence?.score);
  const high = scores.filter(row => row.confidence.tier === 'high').length;
  const preferred = scores.filter(row => row.preferred).length;
  const activeCount = Object.values(registry).filter(row => row.searched && !row.catalog && !row.dead).length;
  const catalogCount = Object.values(registry).filter(row => row.catalog).length;
  const deadCount = Object.values(registry).filter(row => row.dead).length;
  const autoDeadCount = Object.values(registry).filter(row => row.auto_dead).length;
  const paused = Object.values(registry).filter(row => row.health?.fail_streak >= 3).length;
  find('inventory-summary').textContent =
    `${new Date().toLocaleDateString('zh-CN')} · ${Object.keys(registry).length} 个已接入源 · ${activeCount} 个可搜索 · ${catalogCount} 个书目 · 已剔除 ${deadCount} 个不可读源`
    + (autoDeadCount ? `（其中自动隔离 ${autoDeadCount} 个）` : '')
    + ` · ${readerHosts} 个有内读入口`
    + (scores.length ? ` · 高置信 ${high} 个 · 优先 ${preferred} 个` : '');
  const healthActions = find('inventory-health-actions');
  // 3.9.35：把最近一次全量实测的通过数写进顶部摘要，避免「页面说接了 381 个源」和
  // 「实际能读几个」两套口径各说各话。
  fetch('/api/sources/audit-summary', { cache: 'no-store' })
    .then(response => (response.ok ? response.json() : null))
    .then(data => {
      if (!data || !data.total) return;
      const verified = data.reader_verified ?? data.passed;
      // 审计文件的 generated 是 "2026-12-15 17:21:55" 字符串；以前当 Unix 秒乘 1000，
      // 页面会显示（Invalid Date）。直接取日期前缀即可。
      const when = data.generated ? String(data.generated).slice(0, 10) : '';
      find('inventory-summary').textContent +=
        ` · 全量实测 ${verified}/${data.total} 可读${when ? `（${when}）` : ''}`;
    })
    .catch(() => {});
  if (autoDeadCount && healthActions) {
    const button = element('button', `恢复 ${autoDeadCount} 个自动隔离源`, 'action-button');
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const response = await fetch('/api/sources/quarantine/reset', {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
          body: '{}'
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data?.error || '恢复失败');
        find('inventory-summary').textContent = `已恢复 ${data.reset} 个自动隔离源，剩余 ${data.remaining} 个；重新进入搜索池`;
        setTimeout(() => location.reload(), 900);
      } catch (error) {
        button.disabled = false;
        find('inventory-summary').textContent = error.message;
      }
    });
    healthActions.prepend(button);
    healthActions.hidden = false;
  }
  if (paused && healthActions) {
    const button = element('button', `恢复 ${paused} 个暂停源`, 'action-button');
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const response = await fetch('/api/sources/health/reset', {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
          body: '{}'
        });
        if (!response.ok) throw new Error('恢复失败');
        button.textContent = '已恢复，正在刷新…';
        location.reload();
      } catch (error) {
        button.disabled = false;
        button.textContent = error.message;
      }
    });
    healthActions.replaceChildren(element('span', '连续失败 3 轮以上的来源暂停宽搜；恢复后会重新参与，若仍失败会再次暂停。'), button);
    healthActions.hidden = false;
  }
  const references = find('inventory-references');
  references.append(document.createTextNode('来源清单基于公开扩展索引及出版平台。'));
  for (const [name, url] of Object.entries(inventory.references)) {
    references.append(external(name, url));
  }
  references.append(external('清单 JSON', '/api/manga-sources'));
  const chineseSites = inventory.sources.filter(source => source.languages.some(chineseLanguage)).length;
  language.replaceChildren(new Option('全部', ''));
  const chineseOption = element('option', `中文全部（${number.format(chineseSites)}）`);
  chineseOption.value = 'chinese';
  language.append(chineseOption);
  for (const [code, count] of Object.entries(inventory.languages).sort((a, b) => b[1] - a[1])) {
    const option = element('option', `${languageName(code)}（${number.format(count)}）`);
    option.value = code;
    language.append(option);
  }
  for (const site of inventory.requested) {
    const row = element('li', '');
    row.append(site.url ? external(site.name, site.url) : element('strong', site.name));
    row.append(element('span', site.status));
    find('requested-sites').append(row);
  }
  render();
}

async function showCoverage() {
  const response = await fetch('/api/coverage');
  if (!response.ok) return;
  const { fixed_title_coverage: coverage, verified_body_titles: body,
    sampled_only_titles: sampled, verified_all_public_titles: publicTitles } = await response.json();
  if (!coverage?.comic || !coverage.novel) return;
  const panel = find('inventory-coverage');
  const heading = element('h2', '固定历史书目 · 完整内读');
  const details = element('dl', '');
  for (const [label, entry] of [['整部漫画', coverage.comic], ['出版轻小说整卷', coverage.novel]]) {
    const percent = entry.verified_percent.toLocaleString('zh-CN', { maximumFractionDigits: 4 });
    const count = number.format(entry.verified_complete);
    details.append(element('dt', label), element('dd', `${count} / ${number.format(entry.titles)} · ${percent}%`));
  }
  details.append(element('dt', '至少一话／一章正文'), element('dd',
    `漫画 ${number.format(body?.comic || 0)} · 小说 ${number.format(body?.novel || 0)}`));
  if (publicTitles) {
    details.append(element('dt', '全部公开章节'), element('dd',
      `漫画 ${number.format(publicTitles.comic || 0)} · 小说 ${number.format(publicTitles.novel || 0)}`));
  }
  if (sampled) {
    details.append(element('dt', '仅通过图页抽查'), element('dd', `漫画 ${number.format(sampled.comic || 0)}`));
  }
  panel.replaceChildren(heading, details, element('p', '章节指标涵盖全索引，按题名去重。'), external('核验台账', '/api/coverage'));
  panel.hidden = false;
}

init().catch(error => {
  find('inventory-summary').textContent = error.message;
});
showCoverage().catch(() => {});

const discoverHost = find('discover-host');
const discoverRun = find('discover-run');
const discoverState = find('discover-state');

function say(message, tone) {
  discoverState.textContent = message;
  discoverState.dataset.tone = tone || '';
  discoverState.hidden = false;
}

async function runDiscover() {
  const host = discoverHost.value.trim();
  if (!host) {
    say('先填一个域名，例如 mangakomi.com', 'warn');
    discoverHost.focus();
    return;
  }
  discoverRun.disabled = true;
  discoverRun.textContent = '探测中…';
  say('正在跑四关，慢站可能要十几秒…', 'busy');
  try {
    const response = await fetch('/api/sources/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ host }),
    });
    const result = await response.json();
    if (result.ok) {
      say(`${result.message}。已刷新列表。`, 'ok');
      discoverHost.value = '';
      await init();
    } else {
      say(result.message || '探测没通过', 'warn');
    }
  } catch (error) {
    say(`探测失败：${error.message}`, 'warn');
  } finally {
    discoverRun.disabled = false;
    discoverRun.textContent = '探测并接入';
  }
}

discoverRun.addEventListener('click', runDiscover);
discoverHost.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
    event.preventDefault();
    runDiscover();
  }
});

const importFile = find('import-file');
const importQuery = find('import-query');
const importLang = find('import-lang');
const importRun = find('import-run');
const importState = find('import-state');

function sayImport(message, tone) {
  importState.textContent = message;
  importState.dataset.tone = tone || '';
  importState.hidden = false;
}

async function runImport() {
  const file = importFile.files[0];
  if (!file) {
    sayImport('先选择一个 Legado JSON 文件', 'warn');
    return;
  }
  importRun.disabled = true;
  importRun.textContent = '逐源实测中…';
  sayImport('正在逐条跑搜索验证，最多取前 40 条，可能要一两分钟…', 'busy');
  try {
    const text = await file.text();
    const response = await fetch('/api/sources/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({
        text,
        query: importQuery.value.trim() || '斗破',
        lang: importLang.value,
      }),
    });
    const result = await response.json();
    if (result.ok) {
      sayImport(`实测通过 ${result.added} 个新来源，已写入来源表。`, 'ok');
      importFile.value = '';
      await init();
    } else {
      const rejected = result.rejected?.[0];
      sayImport(`${result.error || '没有可用书源'}${rejected ? `：${rejected.name}（${rejected.reason}）` : ''}`, 'warn');
    }
  } catch (error) {
    sayImport(`导入失败：${error.message}`, 'warn');
  } finally {
    importRun.disabled = false;
    importRun.textContent = '验证并导入';
  }
}

importRun.addEventListener('click', runImport);

// 3.10.0：来源包面板 — 版本、契约分层、启停、导入/导出。
const packList = find('source-packs-list');
const packSummary = find('source-packs-summary');
const packFile = find('source-pack-file');
const packImport = find('source-pack-import');
const packState = find('source-pack-state');

function packSay(message, tone) {
  if (!packState) return;
  packState.textContent = message;
  packState.dataset.tone = tone || '';
  packState.hidden = false;
}

async function toggleSourcePack(id, enabled) {
  try {
    const response = await fetch('/api/source-packs/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify({ id, enabled }),
    });
    const result = await response.json();
    if (!result.ok) throw new Error(result.error || '启停失败');
    packSay(`${id} 已${enabled ? '启用' : '停用'}`, 'ok');
    await init();
    await loadSourcePacks();
  } catch (error) {
    packSay(`启停失败：${error.message}`, 'warn');
  }
}

async function exportSourcePack(id) {
  try {
    const response = await fetch(`/api/source-packs?id=${encodeURIComponent(id)}`);
    const data = await response.json();
    const pack = (data.packs || [])[0];
    if (!pack) throw new Error('来源包不存在');
    const keep = ['id', 'version', 'name', 'lang', 'home', 'theme', 'adapter', 'enabled',
      'capabilities', 'fixtures', 'tier', 'novel', 'search_url', 'charset', 'adapter_file'];
    const canonical = Object.fromEntries(keep.filter(key => pack[key] !== undefined)
      .map(key => [key, pack[key]]));
    const blob = new Blob([JSON.stringify({ schema: 1, packs: [canonical] }, null, 2)],
      { type: 'application/json' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = `${id}-v${pack.version || 1}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } catch (error) {
    packSay(`导出失败：${error.message}`, 'warn');
  }
}

async function loadSourcePacks() {
  if (!packList || !packSummary) return;
  const response = await fetch('/api/source-packs');
  if (!response.ok) throw new Error('来源包清单暂时无法加载');
  const data = await response.json();
  const packs = data.packs || [];
  const tierCount = { S: 0, A: 0, B: 0, C: 0 };
  for (const pack of packs) tierCount[pack.tier] = (tierCount[pack.tier] || 0) + 1;
  const custom = packs.filter(pack => pack.source === 'custom' || !pack.enabled);
  packSummary.textContent = `共 ${packs.length} 个来源包 · S ${tierCount.S} · A ${tierCount.A} · `
    + `B ${tierCount.B} · C ${tierCount.C} · 自定义/停用 ${custom.length}`
    + (data.errors && Object.keys(data.errors).length ? ` · 错误 ${Object.keys(data.errors).length}` : '');
  packList.textContent = '';
  if (!custom.length) {
    packList.append(element('li', '暂无自定义或已停用的来源包', 'inventory-hint'));
    return;
  }
  for (const pack of custom) {
    const item = element('li', '', 'inventory-site');
    const title = element('h2', '');
    title.append(element('span', `${pack.name || pack.id} · ${pack.tier || 'C'}`, ''));
    const meta = element('p', `${pack.id} · v${pack.version || 1} · ${pack.adapter || ''} · `
      + `${pack.enabled ? '启用中' : '已停用'}` + (pack.source === 'custom' ? ' · 来源包' : ''),
      'inventory-host');
    item.append(title, meta);
    const actions = element('div', '', 'inventory-filters');
    const toggle = element('button', pack.enabled ? '停用' : '启用', 'inventory-test');
    toggle.type = 'button';
    toggle.addEventListener('click', () => toggleSourcePack(pack.id, !pack.enabled));
    const exportButton = element('button', '导出', 'inventory-test');
    exportButton.type = 'button';
    exportButton.addEventListener('click', () => exportSourcePack(pack.id));
    actions.append(toggle, exportButton);
    item.append(actions);
    packList.append(item);
  }
}

async function importSourcePack() {
  const file = packFile?.files?.[0];
  if (!file) {
    packSay('先选择一个来源包 JSON 文件', 'warn');
    return;
  }
  packImport.disabled = true;
  packImport.textContent = '导入中…';
  try {
    const payload = JSON.parse(await file.text());
    const response = await fetch('/api/source-packs/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!result.imported?.length) {
      throw new Error(result.errors?.[0]?.error || result.error || '来源包未通过校验');
    }
    packFile.value = '';
    packSay(`已导入 ${result.imported.length} 个来源包；请到来源页用「实测」跑严格四段。`, 'ok');
    await init();
    await loadSourcePacks();
  } catch (error) {
    packSay(`导入失败：${error.message}`, 'warn');
  } finally {
    packImport.disabled = false;
    packImport.textContent = '导入来源包';
  }
}

if (packImport) packImport.addEventListener('click', importSourcePack);
loadSourcePacks().catch(error => {
  if (packSummary) packSummary.textContent = error.message;
});
