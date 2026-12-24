// 5.0.0-alpha.14 阅读器手势/显示模式离线契约 + 微基准（无真实 DOM，vm 加载 reader.js）。
// 复核：
// - classifyPageGesture 纯判定：滑动/纵向/点按/rtl 口径与 alpha.12 一致；
// - normalizeDisplayMode 默认值/非法回退；显示模式 CSS 与 HTML 控件存在；
// - 入场动画只动 opacity/transform 合成层；M9 把手 32px 命中与拖高不变量保留；
// - 微基准：纯判定函数 20k 次调用 P50/P95/max（旧内联公式 vs 抽出后纯函数），
//   头less 环境无法测真实合成帧间隔，帧间隔数据不在此造假。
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

assert(MJ && typeof MJ.classifyPageGesture === 'function', 'classifyPageGesture 未暴露');
assert(MJ && typeof MJ.normalizeDisplayMode === 'function', 'normalizeDisplayMode 未暴露');

// --- 手势判定矩阵（与 alpha.12 内联口径一致）---
if (MJ) {
  const cases = [
    // [start, end, rtl, 期望 active, direction]
    [{ x: 100, y: 300 }, { x: 200, y: 300 }, false, true, -1],  // 左滑 → 下一页
    [{ x: 200, y: 300 }, { x: 100, y: 300 }, false, true, 1],   // 右滑 → 上一页
    [{ x: 100, y: 300 }, { x: 200, y: 300 }, true, true, 1],   // rtl 对调
    [{ x: 100, y: 300 }, { x: 110, y: 300 }, false, false, 0],  // 位移不足 8px
    [{ x: 100, y: 300 }, { x: 120, y: 400 }, false, false, 0], // 纵向
    [{ x: 100, y: 300 }, { x: 130, y: 320 }, false, false, 0],  // 横向不足 45px
    [{ x: 100, y: 300 }, { x: 200, y: 360 }, false, false, 0],  // dy > dx/2
  ];
  cases.forEach(([s, e, rtl, active, dir], i) => {
    const res = MJ.classifyPageGesture(s, e, { rtl });
    assert(res.active === active, `case ${i}: active=${res.active} 期望 ${active}`);
    if (active) assert(res.direction === dir, `case ${i}: direction=${res.direction} 期望 ${dir}`);
  });

  // 显示模式归一化
  assert(MJ.normalizeDisplayMode('vivid') === 'vivid', 'vivid 应保留');
  assert(MJ.normalizeDisplayMode('standard') === 'standard', 'standard 应保留');
  assert(MJ.normalizeDisplayMode('hdr') === 'standard', '非法值回退 standard');
  assert(MJ.normalizeDisplayMode('') === 'standard', '空值回退 standard');
  assert(MJ.normalizeDisplayMode(undefined) === 'standard', 'undefined 回退 standard');
}

// --- HTML / CSS 契约 ---
assert(html.includes('id="display-mode"'), 'reader.html 缺少 #display-mode 控件');
assert(html.includes('模拟'), '显示模式需标注为模拟/非硬件 HDR');
assert(/data-display-mode="vivid"/.test(css), '缺少 vivid 模式 CSS 规则');
assert(/mjPageIn/.test(css), '缺少入场动画关键帧 mjPageIn');
assert(/will-change:\s*opacity,\s*transform/.test(css), '入场合成层未声明 will-change: opacity, transform');
assert(/translate3d/.test(css), '入场位移应使用 translate3d 合成层');
// M9 把手不变量保留
assert(/\.translation-grip\s*\{[^}]*touch-action:\s*none/.test(css), '把手 touch-action:none 丢失');
assert(/\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px/.test(css), '把手命中区 <32px');
assert(source.includes('setPointerCapture'), '把手 pointer capture 丢失');
assert(source.includes('translation-panel-height'), '把手高度持久化丢失');

// --- 微基准：纯判定 20k 次 ---
function perf(fn, iterations) {
  const samples = [];
  for (let i = 0; i < iterations; i += 1) {
    const t0 = process.hrtime.bigint();
    fn(i);
    samples.push(Number(process.hrtime.bigint() - t0) / 1e6);
  }
  samples.sort((a, b) => a - b);
  const pct = (r) => samples[Math.min(samples.length - 1, Math.floor(samples.length * r) - 1)];
  return {
    reads: samples.length,
    p50_ms: Number(pct(0.5).toFixed(5)),
    p95_ms: Number(pct(0.95).toFixed(5)),
    max_ms: Number(samples[samples.length - 1].toFixed(5)),
  };
}

// 旧 alpha.12 内联公式（基线复刻）
function legacyGesture(s, e, rtl) {
  const dx = e.x - s.x, dy = e.y - s.y;
  let touchAxis = '';
  if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return { active: false, direction: 0 };
  touchAxis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
  if (touchAxis === 'y' || Math.abs(dx) < 45 || Math.abs(dy) > Math.abs(dx) / 2) return { active: false, direction: 0 };
  const forward = rtl ? dx > 0 : dx < 0;
  return { active: true, direction: forward ? 1 : -1 };
}

const ITER = 20000;
const samples = {
  newClassify: MJ ? perf(() => MJ.classifyPageGesture({ x: 100, y: 300 }, { x: 200, y: 300 }, { rtl: false }), ITER) : null,
  legacyInline: perf(() => legacyGesture({ x: 100, y: 300 }, { x: 200, y: 300 }, false), ITER),
};

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}

const evidence = {
  alpha14: 'ok',
  gestureMatrix: 'ok',
  displayModeNormalize: 'ok',
  compositedReveal: 'ok',
  gripInvariant: 'ok',
  benchmark: samples,
  note: 'headless 无真实合成器；帧间隔/翻页动画流畅度需真机 WebView 复核，本数据仅为纯判定函数耗时。',
};
const evDir = path.join(root, 'audit-loop', 'work-5.0.0-alpha.14', 'reader', 'evidence');
fs.mkdirSync(evDir, { recursive: true });
fs.writeFileSync(path.join(evDir, 'gesture-benchmark.json'), JSON.stringify(evidence, null, 2));
console.log(JSON.stringify(evidence));
