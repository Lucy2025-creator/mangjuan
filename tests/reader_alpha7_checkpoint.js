// 5.0.0-alpha.7 文字章阅读断点前端逻辑静态校验（无真实 DOM 环境，vm 加载 reader.js）。
// 覆盖：断点校验（无断点/非法段落/正文 hash 不一致回退）、段落夹取、断点读写/删除函数已接线。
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
  fetch: () => Promise.resolve({ ok: true }),
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const MJ = sandbox.window.MJReader3;
const errors = [];

function assert(cond, msg) { if (!cond) errors.push(msg); }

// --- A) 断点校验：无断点 / 非法段落 / 缺来源链接 回退 null ---
assert(MJ && typeof MJ.validTextCheckpoint === 'function', 'MJReader3.validTextCheckpoint 未暴露');
assert(MJ.validTextCheckpoint(null, 10) === null, '空章节应返回 null');
assert(MJ.validTextCheckpoint({ provider: 'demo', url: '' }, 10) === null, '缺 url 应返回 null');
assert(MJ.validTextCheckpoint({ provider: 'demo', url: 'https://x/1', checkpoint: { paragraph: NaN } }, 10) === null,
  '非法段落应返回 null');
assert(MJ.validTextCheckpoint({ provider: 'demo', url: 'https://x/1', checkpoint: { paragraph: -3 } }, 10) === null,
  '负段落应返回 null');

// --- B) 段落夹取与 hash 一致性 ---
const ok = MJ.validTextCheckpoint(
  { provider: 'demo', url: 'https://x/1', text_hash: 'h1', checkpoint: { paragraph: 25, text_hash: 'h1' } }, 10);
assert(ok && ok.paragraph === 9, '段落超出范围应夹到末段');
const stale = MJ.validTextCheckpoint(
  { provider: 'demo', url: 'https://x/1', text_hash: 'h2', checkpoint: { paragraph: 3, text_hash: 'h1' } }, 10);
assert(stale === null, '正文 hash 不一致应视为旧断点并回退');

// --- C) 断点写入 / 删除函数已接线到离线断点接口 ---
assert(typeof MJ.recordTextCheckpoint === 'function', 'recordTextCheckpoint 未暴露');
assert(typeof MJ.dropTextCheckpoint === 'function', 'dropTextCheckpoint 未暴露');
assert(source.includes("/api/offline/text-checkpoint"), '未接线 /api/offline/text-checkpoint');
for (const field of ['paragraph', 'paragraph_count', 'text_hash', 'title', 'series']) {
  assert(source.includes(field), `断点上报字段 ${field} 缺失`);
}
assert(source.includes('drop: true'), '删除断点请求未带 drop:true');

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log(JSON.stringify({
  checkpoint: 'ok',
  validFns: Object.keys(MJ).filter(k => /Checkpoint/.test(k)),
}));
