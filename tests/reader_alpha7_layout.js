// 5.0.0-alpha.7 阅读器 Android WebView 兼容加固静态校验（无 DOM 环境，vm 加载 reader.js 纯函数）。
// 覆盖：译文面板高度夹取、滚动比例夹取、边缘点按方向、alpha6 既有纯函数未丢失。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const readerPath = path.join(__dirname, '..', 'reader.js');
const source = fs.readFileSync(readerPath, 'utf8');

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
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const MJ = sandbox.window.MJReader3;
const errors = [];

function assert(cond, msg) { if (!cond) errors.push(msg); }

// --- A) 译文面板高度夹取 ---
assert(MJ && typeof MJ.clampPanelHeight === 'function', 'MJReader3.clampPanelHeight 未暴露');
assert(MJ.clampPanelHeight(300, 800) === 300, '合法高度应保留');
assert(MJ.clampPanelHeight(80, 800) === 120, '低于下限应夹到 120');
assert(MJ.clampPanelHeight(900, 800) === Math.round(800 * 0.72), '高于上限应夹到 72% 视口');
assert(MJ.clampPanelHeight(NaN, 800) === 120, '非法高度应回退 120');
assert(MJ.clampPanelHeight(300, 0) === 300, '视口非法时使用兜底上限，高度不被压到下限');

// --- B) 滚动位置比例夹取（alpha6 回归） ---
assert(typeof MJ.clampScrollRatio === 'function', 'MJReader3.clampScrollRatio 未暴露');
assert(MJ.clampScrollRatio(0.4) === 0.4, '合法比例应保留');
assert(MJ.clampScrollRatio(1.9) === 1, '超上限应夹到 1');
assert(MJ.clampScrollRatio(-0.2) === 0, '低于下限应夹到 0');
assert(MJ.clampScrollRatio(NaN) === 0, '非法比例应回退 0');

// --- C) 边缘点按翻页方向（alpha6 回归） ---
assert(typeof MJ.zoneTapDirection === 'function', 'MJReader3.zoneTapDirection 未暴露');
const rect = { left: 0, width: 360 };
assert(MJ.zoneTapDirection(20, rect, false) === -1, '左边缘应判定上一页');
assert(MJ.zoneTapDirection(340, rect, false) === 1, '右边缘应判定下一页');
assert(MJ.zoneTapDirection(180, rect, false) === 0, '中部不应翻页');
assert(MJ.zoneTapDirection(20, rect, true) === 1, 'rtl 左边缘应下一页');
assert(MJ.zoneTapDirection(340, rect, true) === -1, 'rtl 右边缘应上一页');

// --- D) alpha6 既有布局纯函数不得丢失 ---
for (const fn of ['layoutTranslationBoxes', 'boxToPx', 'rectIou', 'estimateTranslationBox', 'findFreeSlot']) {
  assert(typeof MJ[fn] === 'function', `MJReader3.${fn} 丢失`);
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  panelHeight: 'ok', scrollRatio: 'ok', tap: 'ok',
  pureFns: Object.keys(MJ),
}));
