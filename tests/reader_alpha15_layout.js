// 5.0.0-alpha.15 阅读器布局/交互/外观离线契约（无真实 DOM，vm 加载 reader.js）。
// 复核：
// - 译文框在窄屏 320/360/390 宽度下不越界、两两不高重叠；
// - 边缘点按翻页方向（含 RTL 对调）、滑动手势纯判定口径保留；
// - 显示模式归一化、面板高度/滚动比例夹取、文字章断点校验边界；
// - 静态契约：vivid 仅 CSS 模拟（非硬件 HDR）、reduced-motion 退场动画、把手 32px 命中、
//   折叠/拖高持久化键保留；alpha.14 已有手势纯函数/rAF/视口缓存不回退。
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
  requestAnimationFrame: (fn) => { fn(); return 1; },
  cancelAnimationFrame: () => {},
  fetch: () => Promise.resolve({ ok: true }),
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const MJ = sandbox.window.MJReader3;
const errors = [];
function assert(cond, msg) { if (!cond) errors.push(msg); }

assert(MJ && typeof MJ.layoutTranslationBoxes === 'function', 'layoutTranslationBoxes 未暴露');
assert(MJ && typeof MJ.zoneTapDirection === 'function', 'zoneTapDirection 未暴露');
assert(MJ && typeof MJ.classifyPageGesture === 'function', 'classifyPageGesture 未暴露');
assert(MJ && typeof MJ.normalizeDisplayMode === 'function', 'normalizeDisplayMode 未暴露');
assert(MJ && typeof MJ.clampPanelHeight === 'function', 'clampPanelHeight 未暴露');
assert(MJ && typeof MJ.clampScrollRatio === 'function', 'clampScrollRatio 未暴露');
assert(MJ && typeof MJ.validTextCheckpoint === 'function', 'validTextCheckpoint 未暴露');

// --- 1) 译文框窄屏布局：320/360/390 不越界、不高重叠 ---
const narrowWidths = [320, 360, 390];
const layoutReport = {};
if (MJ) {
  for (const width of narrowWidths) {
    const height = 480;
    const lines = [];
    for (let i = 0; i < 6; i += 1) {
      const y = 80 + i * 130;
      lines.push({ zh: '译文第' + (i + 1) + '句', box: [70, y, 360, y + 95] });
    }
    const placements = MJ.layoutTranslationBoxes(lines, width, height);
    const rects = placements.map(p => p.rect).filter(Boolean);
    let oob = 0;
    for (const r of rects) {
      if (r.left < -1e-6 || r.top < -1e-6 || r.right > width + 1e-6 || r.bottom > height + 1e-6) oob += 1;
    }
    let highIoU = 0;
    for (let i = 0; i < rects.length; i += 1) {
      for (let j = i + 1; j < rects.length; j += 1) {
        if (MJ.rectIou(rects[i], rects[j]) > 0.35) highIoU += 1;
      }
    }
    layoutReport[width] = { placements: placements.length, rects: rects.length, oob, highIoU };
    assert(oob === 0, `width=${width} 存在越界译文框 ${oob} 个`);
    assert(highIoU === 0, `width=${width} 存在高重叠译文框 ${highIoU} 对`);
  }
}

// --- 2) 边缘点按方向：RTL 对调、空矩形兜底 ---
if (MJ) {
  const rect = { left: 100, width: 300 };
  assert(MJ.zoneTapDirection(120, rect, false) === -1, '左边缘应翻上一页');
  assert(MJ.zoneTapDirection(380, rect, false) === 1, '右边缘应翻下一页');
  assert(MJ.zoneTapDirection(250, rect, false) === 0, '中部不翻页');
  assert(MJ.zoneTapDirection(120, rect, true) === 1, 'RTL 左边缘方向对调');
  assert(MJ.zoneTapDirection(380, rect, true) === -1, 'RTL 右边缘方向对调');
  assert(MJ.zoneTapDirection(50, null, false) === 0, '空矩形返回 0');
  assert(MJ.zoneTapDirection(50, { left: 0, width: 0 }, false) === 0, '零宽矩形返回 0');

  // 手势纯判定矩阵（alpha.14 口径保留）
  const g = [
    [{ x: 100, y: 300 }, { x: 200, y: 300 }, false, true, -1],
    [{ x: 200, y: 300 }, { x: 100, y: 300 }, false, true, 1],
    [{ x: 100, y: 300 }, { x: 200, y: 300 }, true, true, 1],
    [{ x: 100, y: 300 }, { x: 110, y: 300 }, false, false, 0],
    [{ x: 100, y: 300 }, { x: 120, y: 400 }, false, false, 0],
    [{ x: 100, y: 300 }, { x: 130, y: 320 }, false, false, 0],
  ];
  g.forEach(([s, e, rtl, active, dir], i) => {
    const res = MJ.classifyPageGesture(s, e, { rtl });
    assert(res.active === active, `手势 case ${i} active=${res.active}`);
    if (active) assert(res.direction === dir, `手势 case ${i} direction=${res.direction}`);
  });

  // 显示模式归一化：非法/空/undefined 回退 standard，不声称硬件 HDR
  assert(MJ.normalizeDisplayMode('vivid') === 'vivid', 'vivid 保留');
  assert(MJ.normalizeDisplayMode('standard') === 'standard', 'standard 保留');
  assert(MJ.normalizeDisplayMode('hdr') === 'standard', '非法值回退 standard');
  assert(MJ.normalizeDisplayMode('') === 'standard', '空值回退 standard');
  assert(MJ.normalizeDisplayMode(undefined) === 'standard', 'undefined 回退 standard');

  // 夹取边界
  assert(MJ.clampPanelHeight(100, 600) === 120, '面板高度下限 120');
  assert(MJ.clampPanelHeight(9999, 600) === Math.round(600 * 0.72), '面板高度上限 72% 视口');
  assert(MJ.clampPanelHeight(300, 600) === 300, '面板高度中间值保留');
  assert(MJ.clampPanelHeight(Number.NaN, 600) === 120, '面板高度非法值回退 120');
  assert(MJ.clampScrollRatio(0.5) === 0.5, '滚动比例中间值保留');
  assert(MJ.clampScrollRatio(-1) === 0, '滚动比例下限 0');
  assert(MJ.clampScrollRatio(1.5) === 1, '滚动比例上限 1');
  assert(MJ.clampScrollRatio(Number.NaN) === 0, '滚动比例非法值回退 0');

  // 文字章断点校验：缺字段/越界/hash 不一致/NaN 段落回退 null
  const cp = MJ.validTextCheckpoint(
    { provider: 'p', url: 'u', checkpoint: { paragraph: 2 }, text_hash: 'h1' }, 4);
  assert(cp && cp.paragraph === 2, '合法断点应保留段落');
  assert(MJ.validTextCheckpoint({ provider: 'p', url: 'u' }, 4) === null, '缺断点返回 null');
  assert(MJ.validTextCheckpoint(
    { provider: 'p', url: 'u', checkpoint: { paragraph: 99 }, text_hash: 'h1' }, 4)?.paragraph === 3,
    '段落越界应夹到 count-1');
  assert(MJ.validTextCheckpoint(
    { provider: 'p', url: 'u', checkpoint: { paragraph: 1, text_hash: 'h2' }, text_hash: 'h1' }, 4) === null,
    'hash 不一致应返回 null');
  assert(MJ.validTextCheckpoint(
    { provider: 'p', url: 'u', checkpoint: { paragraph: Number.NaN } }, 4) === null,
    'NaN 段落返回 null');
}

// --- 3) 静态契约：外观/动画/把手/持久化 ---
assert(html.includes('id="display-mode"'), 'reader.html 缺少 #display-mode 控件');
assert(html.includes('非硬件 HDR') || html.includes('模拟'), '显示模式需标注为模拟/非硬件 HDR');
assert(/data-display-mode="vivid"/.test(css), '缺少 vivid 模式 CSS 规则');
assert(/saturate\(1\.12\)/.test(css), 'vivid 仅为 CSS 饱和度/对比/亮度模拟');
assert(/mjPageIn/.test(css), '缺少入场关键帧 mjPageIn');
assert(/will-change:\s*opacity,\s*transform/.test(css), '入场合成层未声明 will-change');
assert(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.page\.mj-reveal/.test(css),
  'reduced-motion 下退场/入场动画未关闭');
// 把手 M9 不变量保留
assert(/\.translation-grip\s*\{[^}]*touch-action:\s*none/.test(css), '把手 touch-action:none 丢失');
assert(/\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px/.test(css), '把手命中区 <32px');
assert(source.includes('setPointerCapture'), '把手 pointer capture 丢失');
assert(source.includes('translation-panel-height'), '拖高高度持久化丢失');
assert(source.includes('translation-collapsed'), '折叠状态持久化丢失');
// alpha.14 手势纯函数 / rAF 合并 / 视口 500ms 缓存不回退
assert(source.includes('classifyPageGesture'), '手势纯函数 classifyPageGesture 丢失');
assert(/requestAnimationFrame/.test(source), 'touchmove rAF 合并丢失');
assert(source.includes('500'), '视口矩形 500ms 缓存丢失');
// 译文面板窄屏不溢出
assert(/\.translations\s*\{[^}]*overflow:\s*hidden/.test(css), '译文面板未限溢出');
assert(/\.translation-marker\.side\s*\{[^}]*max-width:\s*46%/.test(css), '侧边译文框未限最大宽度');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}

const evidence = {
  alpha15: 'ok',
  narrowLayout: layoutReport,
  tapDirection: 'ok',
  gestureMatrix: 'ok',
  displayModeNormalize: 'ok',
  clampBounds: 'ok',
  checkpointGuard: 'ok',
  staticContracts: 'ok',
  note: 'headless 无真实合成器；窄屏视觉溢出/帧率需真机 WebView 复核，本数据仅为纯函数边界与布局断言。',
};
const evDir = path.join(root, 'audit-loop', 'work-5.0.0-alpha.15', 'reader', 'evidence');
fs.mkdirSync(evDir, { recursive: true });
fs.writeFileSync(path.join(evDir, 'layout-benchmark.json'), JSON.stringify(evidence, null, 2));
console.log(JSON.stringify(evidence));
