// 5.0.0-alpha.8 阅读器性能加固与断点去重静态校验（无真实 DOM 环境，vm 加载 reader.js）。
// 覆盖：
// - alpha7/alpha6 既有纯函数与断点函数未丢失（回归）；
// - 断点重复段落跳过写入的去重守卫已接线（lastCheckpointParagraph）；
// - 滚动链隔离（overscroll-behavior-y）在 CSS 中存在；
// - 图片懒加载/异步解码/相邻页预取机制未被移除。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const readerPath = path.join(root, 'reader.js');
const cssPath = path.join(root, 'reader.css');
const source = fs.readFileSync(readerPath, 'utf8');
const css = fs.readFileSync(cssPath, 'utf8');

const stubEl = () => new Proxy(function () {}, {
  get(t, k) {
    if (k === 'value') return '';
    if (k === 'checked' || k === 'hidden' || k === 'disabled') return false;
    if (k === 'classList') return { add() {}, remove() {}, toggle() {} };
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

// --- A) 回归：断点函数与 alpha6/alpha7 纯函数不得丢失 ---
for (const fn of ['validTextCheckpoint', 'recordTextCheckpoint', 'dropTextCheckpoint',
  'clampPanelHeight', 'clampScrollRatio', 'zoneTapDirection', 'layoutTranslationBoxes',
  'boxToPx', 'rectIou', 'estimateTranslationBox', 'findFreeSlot']) {
  assert(MJ && typeof MJ[fn] === 'function', `MJReader3.${fn} 丢失`);
}

// --- B) 断点去重守卫：同一段落不重复 POST；换章/末尾复位 ---
assert(source.includes('lastCheckpointParagraph'), '缺少 lastCheckpointParagraph 去重状态');
assert((source.match(/lastCheckpointParagraph/g) || []).length >= 4,
  '去重状态应在写入守卫、成功回写、末尾删除、换章复位四处出现');
assert(source.includes('currentPage === lastCheckpointParagraph'), '缺少重复段落跳过判断');
assert(source.includes('/api/offline/text-checkpoint'), '未接线 /api/offline/text-checkpoint');
assert(source.includes('drop: true'), '删除断点请求未带 drop:true');

// --- C) 滚动链隔离：长文在 WebView 内不把滚动链传给浏览器外壳 ---
assert(css.includes('overscroll-behavior-y: contain'), 'reader.css 缺少 overscroll-behavior-y: contain');

// --- D) 既有图片性能机制未被移除 ---
assert(source.includes("loading = lazy") || source.includes("loading: 'lazy'") || source.includes('.loading = \'lazy\''),
  '封面/图页懒加载属性丢失');
assert(source.includes('decoding = \'async\'') || source.includes('decoding = "async"'),
  '图片异步解码设置丢失');
assert(source.includes('schedulePrefetch'), '相邻页预取入口丢失');
assert(source.includes('preparedImages'), '已解码图片缓存丢失');

// --- E) 既有禁止规则：body/html 不得挂 zoom 或整体 scale 变换 ---
for (const bad of ['body { zoom', 'body{zoom', 'html { zoom', 'html{zoom',
  'body { transform: scale', 'html { transform: scale']) {
  assert(!css.includes(bad), `reader.css 出现禁止规则 ${bad}`);
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  alpha8: 'ok',
  checkpointDedup: 'ok',
  scrollChain: 'ok',
  imagePerf: 'ok',
  retainedFns: Object.keys(MJ),
}));
