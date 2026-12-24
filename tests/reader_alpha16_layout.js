// 5.0.0-alpha.16 阅读器离线契约（无真实 DOM，vm 加载 reader.js 保证可解析）。
// 复核 alpha.16 新增修复的静态契约：
// - 空章 / 零页图章：不渲染幻影页、翻页按钮禁用、页码 0/0、空态提示；
// - 空 / 空白正文章：空态提示段落，不留空白 <p>；
// - 全局阅读方向默认值持久化，作为章节未指定方向时的兜底；
// - 既有 alpha.15 手势 / 显示模式 / reduced-motion 契约不回退。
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

// --- 1) 空章 / 零页图章守卫 ---
assert(source.includes('暂时没有可读页面'), '空图章缺少空态提示文案');
assert(/total <= 0/.test(source), '缺少 count<=0 空章守卫');
assert(source.includes("'0 / 0'"), '空章页码应为 0 / 0');
assert(/pages\.replaceChildren\(\)/.test(source), '空章应清空页面占位');

// --- 2) 空 / 空白正文章空态 ---
assert(css.includes('text-empty-note'), '缺少 .text-empty-note 样式');
assert(source.includes('没有可读正文'), '空正文章缺少空态提示');
assert(source.includes('rawText.trim()'), '空白正文应先 trim 判空，不留下空白段落');

// --- 3) 全局阅读方向持久化兜底 ---
assert(/setting\('direction:' \+ chapter\.provider\) \|\| chapter\.direction \|\| setting\('direction'\)/.test(source),
  '方向兜底优先级应为：按来源保存 > 章节方向 > 全局默认');
assert(/addEventListener\('change', \(\) => setting\('direction'/.test(source),
  '书架方向选择变更未持久化到全局默认');

// --- 4) 既有契约不回退 ---
assert(html.includes('id="display-mode"'), '缺少 #display-mode 控件');
assert(html.includes('非硬件 HDR') || html.includes('模拟'), '显示模式需标注模拟/非硬件 HDR');
assert(/data-display-mode="vivid"/.test(css), '缺少 vivid CSS 规则');
assert(/@media\s*\(prefers-reduced-motion:\s*reduce\)/.test(css), '缺少 reduced-motion 媒体查询');
assert(source.includes('classifyPageGesture'), '手势纯函数 classifyPageGesture 丢失');
assert(source.includes('setPointerCapture'), '把手 pointer capture 丢失');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}

const evidence = {
  alpha16: 'ok',
  emptyChapterGuard: 'ok',
  emptyTextNote: 'ok',
  directionPersistence: 'ok',
  legacyContracts: 'ok',
  note: 'headless 无真实合成器；窄屏溢出/帧率与真机手势需 WebView 复核，本数据为静态契约与可解析性断言。',
};
const evDir = path.join(root, 'audit-loop', 'work-5.0.0-alpha.16', 'reader', 'evidence');
fs.mkdirSync(evDir, { recursive: true });
fs.writeFileSync(path.join(evDir, 'layout-benchmark.json'), JSON.stringify(evidence, null, 2));
console.log(JSON.stringify(evidence));
