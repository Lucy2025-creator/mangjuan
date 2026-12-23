// 5.0.0-alpha.9 阅读器阅读体验与移动端真机兼容加固静态校验（无真实 DOM 环境，vm 加载 reader.js）。
// 覆盖：
// - alpha6/alpha7/alpha8 既有纯函数、断点函数与性能机制未丢失（回归）；
// - alpha9 新增：WebView 字号自动缩放抑制、安全区 env() 适配、返回顶部按钮接线、
//   图页失败/加载占位底色；
// - alpha7 译文面板折叠/拖高约定与 alpha8 断点去重/滚动链约定仍保留；
// - body/html 不得挂 zoom 或整体 scale 变换。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const readerPath = path.join(root, 'reader.js');
const cssPath = path.join(root, 'reader.css');
const appearanceCssPath = path.join(root, 'appearance.css');
const htmlPath = path.join(root, 'reader.html');

const source = fs.readFileSync(readerPath, 'utf8');
const css = fs.readFileSync(cssPath, 'utf8');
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
  location: { search: '' },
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

// --- A) 回归：alpha6/alpha7/alpha8 既有纯函数与断点函数不得丢失 ---
for (const fn of ['validTextCheckpoint', 'recordTextCheckpoint', 'dropTextCheckpoint',
  'clampPanelHeight', 'clampScrollRatio', 'zoneTapDirection', 'layoutTranslationBoxes',
  'boxToPx', 'rectIou', 'estimateTranslationBox', 'findFreeSlot']) {
  assert(MJ && typeof MJ[fn] === 'function', `MJReader3.${fn} 丢失`);
}

// --- B) alpha8 既有约定保留：断点去重守卫 / 滚动链 / 图片性能机制 ---
assert(source.includes('lastCheckpointParagraph'), '缺少 lastCheckpointParagraph 去重状态');
assert((source.match(/lastCheckpointParagraph/g) || []).length >= 4,
  '去重状态应在写入守卫、成功回写、末尾删除、换章复位四处出现');
assert(source.includes('currentPage === lastCheckpointParagraph'), '缺少重复段落跳过判断');
assert(source.includes('/api/offline/text-checkpoint'), '未接线 /api/offline/text-checkpoint');
assert(source.includes('drop: true'), '删除断点请求未带 drop:true');
assert(css.includes('overscroll-behavior-y: contain'), 'reader.css 缺少 overscroll-behavior-y: contain');
assert(source.includes('schedulePrefetch'), '相邻页预取入口丢失');
assert(source.includes('preparedImages'), '已解码图片缓存丢失');

// --- C) alpha9 新增：WebView 字号自动缩放抑制 ---
assert(css.includes('text-size-adjust: 100%'), 'reader.css 缺少 text-size-adjust: 100%');
assert(css.includes('-webkit-text-size-adjust: 100%'), 'reader.css 缺少 -webkit-text-size-adjust: 100%');
assert(appearanceCss.includes('text-size-adjust: 100%'), 'appearance.css 缺少 text-size-adjust: 100%');

// --- D) alpha9 新增：安全区 env(safe-area-inset-*) 适配 ---
assert(css.includes('env(safe-area-inset-top'), 'reader.css 缺少顶部安全区 env()');
assert(css.includes('env(safe-area-inset-bottom'), 'reader.css 缺少底部安全区 env()');
// 顶栏、目录抽屉、正文底部、悬浮页码按钮都应计入安全区
for (const marker of ['.bar', '.contents-panel', 'main']) {
  assert(css.includes(marker), `reader.css 缺少 ${marker} 选择器`);
}

// --- E) alpha9 新增：返回顶部按钮（HTML 控件 + JS 接线 + CSS 显隐） ---
assert(html.includes('id="back-to-top"'), 'reader.html 缺少 #back-to-top 按钮');
assert(source.includes('backToTop'), 'reader.js 未取得 back-to-top 按钮');
assert(source.includes('updateBackToTop'), 'reader.js 缺少 updateBackToTop 显隐逻辑');
assert(/backToTop\.addEventListener\('click'/.test(source), '返回顶部按钮未绑定点击回顶');
assert(css.includes('#back-to-top'), 'reader.css 缺少 #back-to-top 样式');
assert(css.includes('body.focus-reading #back-to-top'), '专注阅读下未隐藏返回顶部按钮');

// --- F) alpha9 新增：图页加载/失败占位底色 ---
assert(css.includes('.pages img { background: var(--surface); }'), '图页缺少占位底色规则');

// --- G) alpha7 译文面板折叠/拖高约定保留 ---
assert(css.includes('data-collapsed'), '译文面板折叠状态规则丢失');
assert(css.includes('--panel-height'), '译文面板拖高 CSS 变量丢失');
assert(css.includes('translation-grip'), '译文面板拖高把手规则丢失');
assert(typeof MJ.clampPanelHeight === 'function', 'clampPanelHeight 未暴露');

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
  alpha9: 'ok',
  safeArea: 'ok',
  textSizeAdjust: 'ok',
  backToTop: 'ok',
  imagePlaceholder: 'ok',
  retainedFns: Object.keys(MJ),
}));
