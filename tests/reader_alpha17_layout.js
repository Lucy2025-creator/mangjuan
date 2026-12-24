// 5.0.0-alpha.17 阅读器离线契约（无真实 DOM，vm 加载 reader.js 保证可解析）。
// 复核 alpha.17 专项契约：
// - 译文面板：展开/收起/拖高/关闭控件齐备，面板高度持久化；
// - 排版：单页 / 双页 / 连续滚动选项齐备；
// - 断点恢复：按章节 id 读取本地页码；
// - 显示模式：standard / vivid，vivid 标注为模拟（非硬件 HDR）；
// - 既有空章守卫 / reduced-motion / 手势契约不回退。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'reader.js'), 'utf8');
const css = fs.readFileSync(path.join(root, 'reader.css'), 'utf8');
const html = fs.readFileSync(path.join(root, 'reader.html'), 'utf8');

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
  apply() { return stubEl(); },
});

const sandbox = {
  window: { addEventListener() {}, innerHeight: 600 },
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
  requestAnimationFrame: (fn) => { fn(); return 1; },
  cancelAnimationFrame: () => {},
  fetch: () => Promise.resolve({ ok: true }),
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const errors = [];
function assert(cond, msg) { if (!cond) errors.push(msg); }

// --- 1) 译文面板控件齐备 + 高度持久化 ---
for (const id of ['translate', 'translations', 'translation-grip', 'translation-collapse',
  'close-translation', 'translation-lines']) {
  assert(html.includes(`id="${id}"`), `译文面板缺少控件 #${id}`);
}
assert(source.includes("setting('translation-panel-height')"), '译文面板高度未持久化');
assert(source.includes('translation-grip'), '缺少译文拖高把手绑定');

// --- 2) 排版选项齐备 ---
assert(html.includes('value="page"') && html.includes('value="spread"') &&
  html.includes('value="scroll"'), '排版缺少 单页/双页/连续滚动 选项');
assert(source.includes("setting('layout:' + defaultLayout"), '排版偏好未按来源持久化');

// --- 3) 断点恢复：按章节 id 读取本地页码 ---
assert(/setting\(chapter\.id\)/.test(source), '未按章节 id 恢复阅读断点');

// --- 4) 显示模式：vivid 为模拟，标准 SDR 保留 ---
assert(html.includes('id="display-mode"'), '缺少 #display-mode 控件');
assert(html.includes('standard') && html.includes('vivid'), '显示模式缺少 standard/vivid 选项');
assert(html.includes('模拟'), 'vivid 需标注为模拟（非硬件 HDR）');
assert(/data-display-mode="vivid"/.test(css), '缺少 vivid CSS 规则');

// --- 5) 既有契约不回退 ---
assert(/total <= 0/.test(source), '缺少 count<=0 空章守卫');
assert(source.includes("'0 / 0'"), '空章页码应为 0 / 0');
assert(/@media\s*\(prefers-reduced-motion:\s*reduce\)/.test(css), '缺少 reduced-motion 媒体查询');
assert(source.includes('classifyPageGesture'), '手势纯函数 classifyPageGesture 丢失');
assert(source.includes('renderTranslation'), '译文渲染函数丢失');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}

const evidence = {
  alpha17: 'ok',
  translationPanel: 'ok',
  layoutOptions: 'ok',
  checkpointResume: 'ok',
  displayMode: 'ok',
  legacyContracts: 'ok',
  note: 'headless 无真实合成器；真机手势/帧率/窄屏视觉需 WebView 复核，本数据为静态契约与可解析性断言。',
};
const evDir = path.join(root, 'audit-loop', 'work-5.0.0-alpha.17', 'reader', 'evidence');
fs.mkdirSync(evDir, { recursive: true });
fs.writeFileSync(path.join(evDir, 'layout-benchmark.json'), JSON.stringify(evidence, null, 2));
console.log(JSON.stringify(evidence));
