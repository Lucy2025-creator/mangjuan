// 5.0.0-alpha.10 阅读器真机 / Android WebView 兼容加固静态校验（无真实 DOM 环境，vm 加载 reader.js）。
// 覆盖：
// - alpha6/7/8/9 既有纯函数、断点去重、滚动链、图片性能、译文面板约定未丢失（回归）；
// - alpha10 新增：dvh 视口回退、翻页栏底部安全区、内层面板惯性滚动/回弹隔离、
//   触屏目录行 44px 热区、窄屏输入 16px 防聚焦放大；
// - alpha10 JS：面板历史条目与返回键关闭浮层、主题色 meta 跟随纸色、MJReaderBack 返回钩子、
//   换章后历史条目作废；
// - body/html 不得挂 zoom 或整体 scale 变换（禁止规则回归）。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const readerPath = path.join(root, 'reader.js');
const cssPath = path.join(root, 'reader.css');
const styleCssPath = path.join(root, 'style.css');
const appearanceCssPath = path.join(root, 'appearance.css');
const htmlPath = path.join(root, 'reader.html');

const source = fs.readFileSync(readerPath, 'utf8');
const css = fs.readFileSync(cssPath, 'utf8');
const styleCss = fs.readFileSync(styleCssPath, 'utf8');
const appearanceCss = fs.readFileSync(appearanceCssPath, 'utf8');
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

// --- A) 回归：alpha6/7/8 既有纯函数与断点函数不得丢失 ---
for (const fn of ['validTextCheckpoint', 'recordTextCheckpoint', 'dropTextCheckpoint',
  'clampPanelHeight', 'clampScrollRatio', 'zoneTapDirection', 'layoutTranslationBoxes',
  'boxToPx', 'rectIou', 'estimateTranslationBox', 'findFreeSlot']) {
  assert(MJ && typeof MJ[fn] === 'function', `MJReader3.${fn} 丢失`);
}

// --- B) alpha8/9 既有约定保留：断点去重 / 滚动链 / 图片性能 / 返回顶部 ---
assert(source.includes('lastCheckpointParagraph'), '缺少 lastCheckpointParagraph 去重状态');
assert(source.includes('currentPage === lastCheckpointParagraph'), '缺少重复段落跳过判断');
assert(source.includes('/api/offline/text-checkpoint'), '未接线 /api/offline/text-checkpoint');
assert(source.includes('drop: true'), '删除断点请求未带 drop:true');
assert(css.includes('overscroll-behavior-y: contain'), 'reader.css 缺少 overscroll-behavior-y: contain');
assert(source.includes('schedulePrefetch'), '相邻页预取入口丢失');
assert(source.includes('preparedImages'), '已解码图片缓存丢失');
assert(html.includes('id="back-to-top"'), 'reader.html 缺少 #back-to-top');
assert(css.includes('#back-to-top'), 'reader.css 缺少 #back-to-top 样式');

// --- C) alpha10 CSS：视口 dvh 回退 / 翻页栏底部安全区 ---
assert(css.includes('min-height: 100dvh'), 'reader.css 缺少 100dvh 视口高度回退');
assert(/\.pager\s*\{[^}]*safe-area-inset-bottom/.test(css), '翻页栏 .pager 缺少底部安全区 env()');

// --- D) alpha10 CSS：内层面板惯性滚动 + 回弹链隔离 ---
assert(css.includes('-webkit-overflow-scrolling: touch'), '内层面板缺少惯性滚动 -webkit-overflow-scrolling');
assert(css.includes('overscroll-behavior: contain'), '内层面板缺少 overscroll-behavior: contain 隔离');

// --- E) alpha10 CSS：触屏目录行 44px 热区 / 窄屏输入 16px 防聚焦放大 ---
assert(css.includes('.directory-link'), 'reader.css 缺少 .directory-link 规则');
assert(/pointer:\s*coarse[\s\S]*min-height:\s*44px/.test(css), '触屏目录行缺少 44px 最小高度');
assert(/max-width:\s*700px[\s\S]*font-size:\s*16px/.test(css), '窄屏文本输入/下拉缺少 16px 字号规则');

// --- F) alpha10 JS：面板历史条目 + 返回键关闭浮层 ---
assert(source.includes('panelHistoryEntry'), '缺少面板历史条目状态 panelHistoryEntry');
assert(source.includes('READER_PANEL_IDS'), '缺少阅读器面板 id 清单');
assert(source.includes('readerPanelOpen'), '缺少 readerPanelOpen 判定');
assert(source.includes('closeReaderPanels'), '缺少 closeReaderPanels 关闭逻辑');
assert(source.includes('syncPanelHistory'), '缺少 syncPanelHistory 历史同步');
assert(source.includes('history.pushState'), '面板打开未压入历史条目');
assert(/if \(panelHistoryEntry\)\s*\{[\s\S]*closeReaderPanels/.test(source),
  'popstate 未先关闭面板即返回（面板历史条目守卫缺失）');
assert(source.includes('panelHistoryEntry = false'), '换章后未作废旧面板历史条目');

// --- G) alpha10 JS：主题色 meta 跟随纸色 ---
assert(source.includes('READER_THEME_COLORS'), '缺少阅读器主题色映射');
assert(source.includes('syncThemeColorMeta'), '缺少 syncThemeColorMeta 主题色同步');
assert(/setReaderTheme\(\)\s*\{[\s\S]*syncThemeColorMeta\(\)/.test(source),
  'setReaderTheme 未调用主题色同步');
assert(source.includes("meta[name=\"theme-color\"]"), '未选择 theme-color meta');

// --- H) alpha10 JS：返回键钩子（供 WebBridge/系统返回键先关浮层） ---
assert(source.includes('window.MJReaderBack'), '未暴露 window.MJReaderBack 返回钩子');
assert(source.includes('handleBack'), 'MJReaderBack 缺少 handleBack');
assert(/handleBack\(\)\s*\{[\s\S]*readerPanelOpen\(\)[\s\S]*closeReaderPanels/.test(source),
  'handleBack 未在面板打开时关闭浮层');

// --- I) alpha7 译文面板折叠/拖高约定保留 ---
assert(css.includes('data-collapsed'), '译文面板折叠状态规则丢失');
assert(css.includes('--panel-height'), '译文面板拖高 CSS 变量丢失');
assert(css.includes('translation-grip'), '译文面板拖高把手规则丢失');
assert(typeof MJ.clampPanelHeight === 'function', 'clampPanelHeight 未暴露');

// --- J) 共享样式：顶栏顶部安全区 ---
assert(styleCss.includes('safe-area-inset-top'), 'style.css 顶栏缺少顶部安全区 env()');

// --- K) 禁止规则：body/html 不得挂 zoom 或整体 scale 变换 ---
for (const bad of ['body { zoom', 'body{zoom', 'html { zoom', 'html{zoom',
  'body { transform: scale', 'html { transform: scale']) {
  assert(!css.includes(bad), `reader.css 出现禁止规则 ${bad}`);
}

// --- L) alpha9 字号抑制保留 ---
assert(css.includes('text-size-adjust: 100%'), 'reader.css 缺少 text-size-adjust: 100%');
assert(appearanceCss.includes('text-size-adjust: 100%'), 'appearance.css 缺少 text-size-adjust: 100%');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  alpha10: 'ok',
  safeArea: 'ok',
  panelHistory: 'ok',
  themeColor: 'ok',
  backHook: 'ok',
  nestedScroll: 'ok',
  retainedFns: Object.keys(MJ),
}));
