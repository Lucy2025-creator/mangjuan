// 阅读器 3.0 译文框布局静态校验（无 DOM 环境，vm 加载 reader.js 纯函数）。
// 验证：多译文框两两不重叠（IoU 阈值内）、不越出页面、每条译文都绑定到源区域。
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
if (!MJ || typeof MJ.layoutTranslationBoxes !== 'function') {
  console.error('MJReader3.layoutTranslationBoxes 未暴露');
  process.exit(1);
}

const W = 800;
const H = 1200;
const lines = [
  { jp: '本を読む', zh: '读书', box: [60, 80, 220, 260] },
  { jp: '山に行く', zh: '去爬山', box: [300, 120, 460, 300] },
  { jp: '飯を食べる', zh: '吃饭', box: [120, 400, 300, 560] },
  { jp: '空を見る', zh: '看天空', box: [500, 420, 680, 600] },
  { jp: '海', zh: '大海', box: [200, 700, 260, 760] },
];
const placements = MJ.layoutTranslationBoxes(lines, W, H);
const errors = [];
const placed = placements.filter(p => p.rect);

for (const p of placed) {
  if (p.rect.left < -0.01 || p.rect.top < -0.01 || p.rect.right > W + 0.01 || p.rect.bottom > H + 0.01) {
    errors.push(`越界: ${JSON.stringify(p.rect)}`);
  }
  if (!p.source) errors.push('译文框缺少源区域绑定');
}
for (let i = 0; i < placed.length; i++) {
  for (let j = i + 1; j < placed.length; j++) {
    const iou = MJ.rectIou(placed[i].rect, placed[j].rect);
    if (iou > 0.18) errors.push(`重叠 IoU=${iou.toFixed(2)}: #${i} #${j}`);
  }
}
// 重复框（模型把同一气泡输出两次）必须被布局算法分流到侧边，不能叠在一起。
const dup = MJ.layoutTranslationBoxes([
  { jp: '同じ', zh: '同样', box: [100, 100, 260, 240] },
  { jp: '同じ', zh: '同样', box: [100, 100, 260, 240] },
], W, H);
const dupRects = dup.filter(p => p.rect);
if (dupRects.length === 2 && MJ.rectIou(dupRects[0].rect, dupRects[1].rect) > 0.18) {
  errors.push('重复译文框未分流，仍然重叠');
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({ modes: placements.map(p => p.mode), count: placed.length }));
