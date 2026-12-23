// 5.0.0-alpha.6 阅读器体验优化静态校验（无 DOM 环境，vm 加载 reader.js 纯函数）。
// 覆盖：边缘点按翻页方向判定、滚动位置比例夹取、窄屏译文框不越界/不重叠/不超宽。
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

// --- A) 边缘点按翻页方向判定 ---
assert(MJ && typeof MJ.zoneTapDirection === 'function', 'MJReader3.zoneTapDirection 未暴露');
const rect = { left: 0, width: 360 };
// ltr：左边缘上一页，右边缘下一页，中部不翻页
assert(MJ.zoneTapDirection(20, rect, false) === -1, '左边缘应判定上一页');
assert(MJ.zoneTapDirection(340, rect, false) === 1, '右边缘应判定下一页');
assert(MJ.zoneTapDirection(180, rect, false) === 0, '中部不应翻页');
// rtl：左右对调
assert(MJ.zoneTapDirection(20, rect, true) === 1, 'rtl 左边缘应下一页');
assert(MJ.zoneTapDirection(340, rect, true) === -1, 'rtl 右边缘应上一页');
// 空矩形安全返回 0
assert(MJ.zoneTapDirection(10, { left: 0, width: 0 }, false) === 0, '空矩形不应翻页');

// --- A) 滚动位置比例夹取 ---
assert(typeof MJ.clampScrollRatio === 'function', 'MJReader3.clampScrollRatio 未暴露');
assert(MJ.clampScrollRatio(0.4) === 0.4, '合法比例应保留');
assert(MJ.clampScrollRatio(1.9) === 1, '超上限应夹到 1');
assert(MJ.clampScrollRatio(-0.2) === 0, '低于下限应夹到 0');
assert(MJ.clampScrollRatio(NaN) === 0, '非法比例应回退 0');
assert(MJ.clampScrollRatio('abc') === 0, '字符串非法比例应回退 0');

// --- D) 窄屏译文框：360x640，全部不越界、两两不重叠、侧边框不超宽 ---
const W = 360, H = 640;
const lines = [
  { jp: '本を読む', zh: '读书', box: [60, 80, 220, 260] },
  { jp: '山に行く', zh: '去爬山', box: [200, 120, 330, 300] },
  { jp: '飯を食べる', zh: '吃饭', box: [80, 380, 260, 540] },
  { jp: '空を見る', zh: '看天空', box: [210, 400, 340, 580] },
  { jp: '海', zh: '大海', box: [140, 590, 200, 630] },
];
const placements = MJ.layoutTranslationBoxes(lines, W, H);
const placed = placements.filter(p => p.rect);
for (const p of placed) {
  if (p.rect.left < -0.01 || p.rect.top < -0.01 || p.rect.right > W + 0.01 || p.rect.bottom > H + 0.01) {
    errors.push(`窄屏译文框越界: ${JSON.stringify(p.rect)}`);
  }
  if (p.mode === 'side') {
    const w = p.rect.right - p.rect.left;
    if (w > W * 0.46 + 0.01) errors.push(`侧边译文框超宽: ${w}px / ${W}px`);
  }
}
for (let i = 0; i < placed.length; i++) {
  for (let j = i + 1; j < placed.length; j++) {
    const iou = MJ.rectIou(placed[i].rect, placed[j].rect);
    if (iou > 0.18) errors.push(`窄屏译文框重叠 IoU=${iou.toFixed(2)}: #${i} #${j}`);
  }
}

// 长译文在窄屏必须被压回页面内，不能横向溢出
const long = MJ.layoutTranslationBoxes([
  { jp: '長い对白', zh: '这是一段非常长的译文，用来验证窄屏下列文框会被约束在页面宽度以内而不是横向撑开压住相邻框', box: [20, 20, 340, 300] },
], W, H);
for (const p of long) {
  if (p.rect && (p.rect.right > W + 0.01 || p.rect.left < -0.01)) {
    errors.push(`长译文窄屏越界: ${JSON.stringify(p.rect)}`);
  }
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  tap: 'ok', scrollRatio: 'ok',
  narrow: { width: W, height: H, placed: placed.length, modes: placements.map(p => p.mode) },
}));
