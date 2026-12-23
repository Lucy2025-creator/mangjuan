// 5.0.0-alpha.11 阅读器返回键接线 / 译文面板约定静态校验（无真实 DOM 环境，vm 加载 reader.js）。
// 本轮 Java 侧把系统返回键接到 window.MJReaderBack.handleBack()；本 harness 复核：
// - MJReaderBack 钩子契约未变：先退出框选 → 再关浮层（含译文面板）→ 未处理返回 false；
// - readerPanelOpen 判定覆盖译文面板 #translations；closeReaderPanels 走 close-translation；
// - 译文面板折叠/展开/拖高绑定与夹取函数保留（alpha6/7/10 回归）；
// - alpha10 面板历史条目与 popstate 守卫、主题色同步、断点去重等既有约定未丢失；
// - body/html 不得挂 zoom 或整体 scale 变换（禁止规则回归）。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const readerPath = path.join(root, 'reader.js');
const cssPath = path.join(root, 'reader.css');
const styleCssPath = path.join(root, 'style.css');
const htmlPath = path.join(root, 'reader.html');

const source = fs.readFileSync(readerPath, 'utf8');
const css = fs.readFileSync(cssPath, 'utf8');
const styleCss = fs.readFileSync(styleCssPath, 'utf8');
const html = fs.readFileSync(htmlPath, 'utf8');

const stubEl = () => new Proxy(function () {}, {
  get(t, k) {
    if (k === 'value') return '';
    if (k === 'checked' || k === 'hidden' || k === 'disabled') return false;
    if (k === 'classList') return { add() {}, remove() {}, toggle() {}, contains: () => false };
    if (k === 'style') return { setProperty() {}, removeProperty() {} };
    if (k === 'dataset') return {};
    if (k === 'children') return [];
    return stubEl();
  },
  set() { return true; },
  apply() { return stubEl(); }
});

const sandbox = {
  window: { addEventListener() {} },
  document: {
    documentElement: stubEl(),
    body: stubEl(),
    getElementById: () => stubEl(),
    querySelectorAll: () => [],
    querySelector: () => stubEl(),
    createElement: () => stubEl(),
    addEventListener() {},
  },
  location: { search: '', href: '' },
  history: { pushState() {}, replaceState() {}, state: null },
  URLSearchParams,
  console,
  setTimeout,
  clearTimeout,
  fetch: () => Promise.resolve({ ok: true }),
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const MJ = sandbox.window.MJReader3;
const errors = [];

function assert(cond, msg) { if (!cond) errors.push(msg); }

// --- A) 既有纯函数保留（alpha6/7/8 回归） ---
for (const fn of ['validTextCheckpoint', 'recordTextCheckpoint', 'dropTextCheckpoint',
  'clampPanelHeight', 'clampScrollRatio', 'zoneTapDirection', 'layoutTranslationBoxes',
  'boxToPx', 'rectIou', 'estimateTranslationBox', 'findFreeSlot']) {
  assert(MJ && typeof MJ[fn] === 'function', `MJReader3.${fn} 丢失`);
}

// --- B) MJReaderBack 钩子契约（Java 侧返回键在退章前先调它） ---
assert(source.includes('window.MJReaderBack'), '未暴露 window.MJReaderBack 返回钩子');
assert(source.includes('handleBack()'), 'MJReaderBack 缺少 handleBack');
const hookBody = (source.match(/handleBack\(\)\s*\{([\s\S]*?)\n\s*\}/) || [])[1] || '';
assert(/setPicking\(false\)/.test(hookBody), 'handleBack 未先退出框选状态');
assert(/readerPanelOpen\(\)/.test(hookBody), 'handleBack 未判定浮层是否打开');
assert(/closeReaderPanels\(\)/.test(hookBody), 'handleBack 未在浮层打开时关闭浮层');
assert(/return false/.test(hookBody), 'handleBack 未处理时未返回 false（应回落既有退章/退出）');

// --- C) 浮层判定覆盖译文面板；关闭时走 close-translation ---
assert(/readerPanelOpen\(\)\s*\{[\s\S]*?\$\('translations'\)/.test(source),
  'readerPanelOpen 未把译文面板 #translations 计入打开状态');
assert(/closeReaderPanels\(\)\s*\{[\s\S]*?\$\('close-translation'\)\.click\(\)/.test(source),
  'closeReaderPanels 未通过 close-translation 关闭译文面板');

// --- D) 译文面板折叠/展开/拖高绑定保留（alpha6/7/10 回归） ---
assert(html.includes('id="translation-collapse"'), 'reader.html 缺少 #translation-collapse');
assert(html.includes('id="translation-grip"'), 'reader.html 缺少 #translation-grip');
assert(css.includes('data-collapsed'), '译文面板折叠状态规则丢失');
assert(css.includes('--panel-height'), '译文面板拖高 CSS 变量丢失');
assert(css.includes('translation-grip'), '译文面板拖高把手规则丢失');
assert(source.includes("setting('translation-collapsed'"), '折叠状态未持久化');
assert(source.includes("setting('translation-panel-height'"), '拖高高度未持久化');
assert(source.includes('clampPanelHeight('), '把手拖动未走夹取函数 clampPanelHeight');

// --- E) alpha10 面板历史条目与 popstate 守卫保留 ---
assert(source.includes('panelHistoryEntry'), '缺少面板历史条目状态 panelHistoryEntry');
assert(source.includes('READER_PANEL_IDS'), '缺少阅读器面板 id 清单');
assert(/if \(panelHistoryEntry\)\s*\{[\s\S]*closeReaderPanels/.test(source),
  'popstate 未先关闭面板即返回（面板历史条目守卫缺失）');
assert(source.includes('panelHistoryEntry = false'), '换章后未作废旧面板历史条目');

// --- F) 断点去重 / 滚动链 / 图片性能 / 返回顶部既有约定保留 ---
assert(source.includes('lastCheckpointParagraph'), '缺少 lastCheckpointParagraph 去重状态');
assert(source.includes('/api/offline/text-checkpoint'), '未接线 /api/offline/text-checkpoint');
assert(source.includes('drop: true'), '删除断点请求未带 drop:true');
assert(css.includes('overscroll-behavior-y: contain'), 'reader.css 缺少 overscroll-behavior-y: contain');
assert(html.includes('id="back-to-top"'), 'reader.html 缺少 #back-to-top');

// --- G) 共享样式：顶栏顶部安全区 ---
assert(styleCss.includes('safe-area-inset-top'), 'style.css 顶栏缺少顶部安全区 env()');

// --- H) 禁止规则：body/html 不得挂 zoom 或整体 scale 变换 ---
for (const bad of ['body { zoom', 'body{zoom', 'html { zoom', 'html{zoom',
  'body { transform: scale', 'html { transform: scale']) {
  assert(!css.includes(bad), `reader.css 出现禁止规则 ${bad}`);
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  alpha11: 'ok',
  backHookContract: 'ok',
  panelCovered: 'ok',
  panelDrag: 'ok',
  panelHistory: 'ok',
  retainedFns: Object.keys(MJ),
}));
