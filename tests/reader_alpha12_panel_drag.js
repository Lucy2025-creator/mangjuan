// 5.0.0-alpha.12 译文面板空列表拖高修复契约（无真实 DOM，vm 加载 reader.js）。
// 复核：
// - 把手命中区/触摸抑制：min-height≥32px、touch-action:none、禁选、z-index、pointer-events；
// - 显式高度：data-panel-height 同时给 height 与 max-height，空列表（ol:empty 隐藏）也能撑高；
// - 事件绑定：pointerdown/move/up/cancel 齐全，setPointerCapture/releasePointerCapture 有容错；
//   PointerEvent 缺失时回落 touchstart/touchmove/touchend/touchcancel；
// - 夹取函数 clampPanelHeight 行为保留（下限 120、上限 72% 视口）；高度/折叠状态持久化未丢。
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
  apply() { return stubEl(); }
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
  fetch: () => Promise.resolve({ ok: true }),
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const MJ = sandbox.window.MJReader3;
const errors = [];
function assert(cond, msg) { if (!cond) errors.push(msg); }

// --- A) 夹取函数行为保留 ---
assert(MJ && typeof MJ.clampPanelHeight === 'function', 'clampPanelHeight 丢失');
if (MJ) {
  assert(MJ.clampPanelHeight(100, 600) === 120, '下限夹取应为 120');
  assert(MJ.clampPanelHeight(9999, 600) === Math.round(600 * 0.72), '上限夹取应为 72% 视口');
  assert(MJ.clampPanelHeight(300, 600) === 300, '中间值不应被改写');
}

// --- B) HTML 把手/面板控件未丢 ---
assert(html.includes('id="translation-grip"'), 'reader.html 缺少 #translation-grip');
assert(html.includes('id="translations"'), 'reader.html 缺少 #translations');
assert(html.includes('id="translation-lines"'), 'reader.html 缺少 #translation-lines');

// --- C) CSS：显式高度 + 把手命中区 ---
const panelRule = /\.translations\[data-panel-height\]\s*\{[^}]*\}/.exec(css);
assert(panelRule, '缺少 .translations[data-panel-height] 规则');
if (panelRule) {
  assert(/height:\s*var\(--panel-height/.test(panelRule[0]), '面板高度应为显式 height（空列表可撑高）');
  assert(/max-height:\s*var\(--panel-height/.test(panelRule[0]), '面板上限应为 max-height');
}
const gripRule = /\.translation-grip\s*\{[^}]*\}/.exec(css);
assert(gripRule, '缺少 .translation-grip 规则');
if (gripRule) {
  assert(/min-height:\s*3[2-9]px|min-height:\s*4[0-9]px/.test(gripRule[0]), '把手命中区高度 ≥32px');
  assert(/touch-action:\s*none/.test(gripRule[0]), '把手缺少 touch-action:none');
  assert(/user-select:\s*none/.test(gripRule[0]), '把手未禁止文本选择');
  assert(/pointer-events:\s*auto/.test(gripRule[0]), '把手未显式 pointer-events:auto');
}
assert(/#translation-lines\s*\{[^}]*flex:\s*1/.test(css), '译文列表未参与面板剩余空间分配');

// --- D) JS：指针事件绑定 + 捕获容错 + touch 回落 ---
for (const ev of ['pointerdown', 'pointermove', 'pointerup', 'pointercancel']) {
  assert(source.includes(`addEventListener('${ev}'`), `缺少 ${ev} 绑定`);
}
assert(/setPointerCapture\([^)]*\)/.test(source), '缺少 setPointerCapture 调用');
assert(/try\s*\{[^}]*setPointerCapture/.test(source), 'setPointerCapture 未包容错 try/catch');
assert(/releasePointerCapture/.test(source), '缺少 releasePointerCapture 释放');
for (const ev of ['touchstart', 'touchmove', 'touchend', 'touchcancel']) {
  assert(source.includes(`addEventListener('${ev}'`), `缺少 ${ev} 回落绑定`);
}
assert(/typeof window\.PointerEvent !== 'undefined'/.test(source), '未按 PointerEvent 存在性分支回落');
assert(source.includes("setting('translation-panel-height'"), '拖高高度未持久化');
assert(source.includes('translation-collapsed'), '折叠状态未持久化');
assert(source.includes('clampPanelHeight('), '拖高未走夹取函数');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  alpha12: 'ok',
  panelDragExplicitHeight: 'ok',
  gripHitArea: 'ok',
  pointerCaptureGuarded: 'ok',
  touchFallback: 'ok',
  clampBounds: 'ok',
}));
