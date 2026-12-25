/* 站点登录页（5.0.0-alpha.19）：读取 /api/site-login/*，调用 MjLogin 内嵌桥；
 * 附「真实站点 / 本地合成桩」四段自助复测。凭据仅存会话内存，不写日志、不明文持久化。 */
"use strict";

const list = document.getElementById("login-site-list");
const summary = document.getElementById("login-summary");
const count = document.getElementById("login-count");
const queryInput = document.getElementById("login-query");
const statusInput = document.getElementById("login-status");
const bridgeNote = document.getElementById("login-bridge-note");

const BRIDGE = (typeof window.MjLogin === "object" && window.MjLogin &&
  typeof window.MjLogin.openLogin === "function") ? window.MjLogin : null;
let sites = [];

/* 与 audit-loop/.../scripts/login_sites.py 保持一致的 6 个需登录站点清单；
 * 后端 /api/site-login/sites 由内置来源注册表生成，不内置这些站点，故在此镜像展示。 */
const REAL_SITES = [
  { id: "ws-im-c3dcb9fe39", name: "QQ 阅读", home: "https://h5.reader.qq.com", kind: "multi",
    hint: "H5 阅读站：登录后从浏览器开发者工具复制 Cookie 串；localStorage 可留空。" },
  { id: "known-ciweimao.com", name: "刺猬猫 / 菠萝包轻小说", home: "https://ciweimao.com", kind: "novel",
    hint: "轻小说站：复制登录后的 Cookie；VIP 章节不尝试绕过，命中付费墙只记录现象。" },
  { id: "known-bilibili.com", name: "哔哩哔哩漫画", home: "https://bilibili.com", kind: "manga",
    hint: "漫画站：复制登录后的 Cookie；章节若为会员限定，不尝试解锁。" },
  { id: "known-m.reader.qq.com", name: "QQ 阅读（移动站）", home: "https://m.reader.qq.com", kind: "multi",
    hint: "移动站：复制登录后的 Cookie 串；与 H5 站互不通用。" },
  { id: "known-kuaikanmanhua.com", name: "快看漫画", home: "https://kuaikanmanhua.com", kind: "manga",
    hint: "漫画站：复制登录后的 Cookie；付费 / 会员章节不尝试解锁。" },
  { id: "known-pixiv.net", name: "pixiv 插画/漫画", home: "https://pixiv.net", kind: "manga",
    hint: "插画站：复制登录后的 Cookie；成人 / 会员限定内容不尝试绕过。" }
];

const STUB_SITE = {
  id: "stub-synthetic-local",
  name: "本地合成站点（非真实站点）",
  home: "https://example.invalid",
  kind: "multi",
  hint: "合成桩：仅用于浏览器内自测，不访问任何真实站点，四段结果均为本地模拟。"
};

/* 会话内存凭据：只在本次页面会话内保留，绝不写入 localStorage / 会话日志。 */
let sessionCreds = null;
let lastReport = null;

function esc(text) {
  return String(text == null ? "" : text).replace(/[&<>"']/g, ch => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

/* 仅放行 http/https 链接，避免 javascript:/data: 等 scheme 造成 DOM/导航注入。 */
function safeHttpUrl(u) {
  if (typeof u !== "string") return "";
  const m = /^https?:\/\/[^\s/$.?#][^\s]*$/i.exec(u.trim());
  return m ? u.trim() : "";
}

async function postJson(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Mangjuan": "reader" },
    body: JSON.stringify(body || {})
  });
  return res.json().catch(() => ({ ok: false, error: "响应解析失败" }));
}

function matches(site) {
  const q = (queryInput.value || "").trim().toLowerCase();
  if (q && !(site.name || "").toLowerCase().includes(q) && !(site.home || "").toLowerCase().includes(q)) return false;
  const st = statusInput.value;
  if (st === "in" && !site.logged_in) return false;
  if (st === "out" && site.logged_in) return false;
  return true;
}

function rowTemplate(site) {
  const li = document.createElement("li");
  li.className = "login-row";

  const top = document.createElement("div");
  top.className = "login-row-top";
  const title = document.createElement("div");
  title.className = "login-title";
  title.textContent = site.name || site.id;
  const home = document.createElement("a");
  home.className = "login-home";
  const homeUrl = safeHttpUrl(site.home);
  home.href = homeUrl || "#";
  if (homeUrl) {
    home.target = "_blank";
    home.rel = "noopener";
  }
  home.textContent = site.home || "无地址";
  top.append(title, home);

  const meta = document.createElement("div");
  meta.className = "login-meta";
  const badge = document.createElement("span");
  badge.className = "login-badge " + (site.logged_in ? "ok" : "muted");
  badge.textContent = site.logged_in ? "已登录" : "未登录";
  meta.append(badge);
  if (site.logged_in) {
    const info = document.createElement("span");
    info.textContent = `Cookie ${site.cookie_count} · 存储 ${site.storage_keys}` +
      (site.updated_at ? ` · ${site.updated_at}` : "");
    meta.append(info);
  }
  if (site.probe && site.probe.checked_at) {
    const probe = document.createElement("span");
    probe.textContent = site.probe.http ? `探测 HTTP ${site.probe.http}` : (site.probe.error ? "探测不可达" : "");
    meta.append(probe);
  }
  li.append(top, meta);

  const actions = document.createElement("div");
  actions.className = "login-actions";

  const openBtn = document.createElement("button");
  openBtn.type = "button";
  openBtn.className = "action-button";
  openBtn.textContent = BRIDGE ? "打开登录" : "内嵌登录不可用";
  openBtn.disabled = !BRIDGE;
  openBtn.addEventListener("click", () => {
    if (!BRIDGE) return;
    const target = safeHttpUrl(site.home);
    if (!target) {
      openBtn.title = "站点地址无效，无法打开内嵌登录";
      return;
    }
    BRIDGE.openLogin(site.id, site.name, target, site.kind, target);
  });

  const logoutBtn = document.createElement("button");
  logoutBtn.type = "button";
  logoutBtn.className = "action-button";
  logoutBtn.textContent = "退出";
  logoutBtn.disabled = !site.logged_in;
  logoutBtn.addEventListener("click", async () => {
    logoutBtn.disabled = true;
    if (BRIDGE && typeof BRIDGE.logout === "function") BRIDGE.logout(site.id);
    await postJson("/api/site-login/logout", { id: site.id });
    refresh();
  });

  actions.append(openBtn, logoutBtn);

  const imp = document.createElement("details");
  imp.className = "login-import";
  const impSum = document.createElement("summary");
  impSum.textContent = "手动导入 Cookie";
  imp.append(impSum);
  const impArea = document.createElement("textarea");
  impArea.rows = 3;
  impArea.placeholder = "Cookie 串，例如 sid=abc; token=xyz";
  impArea.setAttribute("aria-label", `粘贴 Cookie 串（${site.name || site.id}）`);
  const impRow = document.createElement("div");
  const impBtn = document.createElement("button");
  impBtn.type = "button";
  impBtn.className = "action-button";
  impBtn.textContent = "保存";
  const impState = document.createElement("span");
  impState.className = "discover-state";
  impBtn.addEventListener("click", async () => {
    impBtn.disabled = true;
    const r = await postJson("/api/site-login/import", {
      id: site.id, name: site.name, home: site.home, kind: site.kind,
      cookies: impArea.value.trim()
    });
    impState.textContent = r.ok ? "已保存" : (r.error || "保存失败");
    impBtn.disabled = false;
    if (r.ok) refresh();
  });
  impRow.append(impBtn, impState);
  imp.append(impArea, impRow);
  li.append(actions, imp);
  return li;
}

function render() {
  list.innerHTML = "";
  const visible = sites.filter(matches);
  visible.forEach(site => list.append(rowTemplate(site)));
  count.textContent = `共 ${sites.length} 个站点，当前显示 ${visible.length} 个`;
  summary.textContent = sites.length ? "选择站点完成登录；会话仅保存在本机。" : "暂无可跟踪的站点。";
}

async function refresh() {
  try {
    const res = await fetch("/api/site-login/sites?ts=" + Date.now(), { cache: "no-store" });
    const data = await res.json();
    sites = data.sites || [];
  } catch (e) {
    summary.textContent = "读取站点清单失败：" + e.message;
    sites = [];
  }
  render();
}

/* --------------------------------------------------------------------------- *
 * 自助复测面板
 * --------------------------------------------------------------------------- */
const selPanel = document.getElementById("selftest-panel");
const siteSelect = document.getElementById("selftest-site");
const siteHint = document.getElementById("selftest-site-hint");
const cookieArea = document.getElementById("selftest-cookies");
const storageArea = document.getElementById("selftest-storage");
const runBtn = document.getElementById("selftest-run");
const openBtn = document.getElementById("selftest-open");
const clearBtn = document.getElementById("selftest-clear");
const exportBtn = document.getElementById("selftest-export");
const stageList = document.getElementById("selftest-stages");
const resultBox = document.getElementById("selftest-result");
const modeBadge = document.getElementById("selftest-mode-badge");

function currentMode() {
  const checked = document.querySelector('input[name="selftest-mode"]:checked');
  return checked ? checked.value : "real";
}

function currentSite() {
  const id = siteSelect.value;
  const pool = currentMode() === "stub" ? [STUB_SITE] : REAL_SITES;
  return pool.find(s => s.id === id) || pool[0];
}

function fillSiteOptions() {
  const pool = currentMode() === "stub" ? [STUB_SITE] : REAL_SITES;
  siteSelect.replaceChildren();
  pool.forEach(s => {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = s.name;
    siteSelect.append(opt);
  });
  const site = pool[0];
  siteSelect.value = site.id;
  siteHint.textContent = site.hint;
  openBtn.hidden = !(BRIDGE && currentMode() === "real");
}

function parseStorage(raw) {
  const text = (raw || "").trim();
  if (!text) return { ok: true, value: {} };
  let parsed;
  try { parsed = JSON.parse(text); } catch { return { ok: false, reason: "localStorage 不是合法 JSON" }; }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, reason: "localStorage 必须是 JSON 对象" };
  }
  return { ok: true, value: parsed };
}

function stageEl(stage) {
  const li = document.createElement("li");
  li.className = "stage";
  const top = document.createElement("div");
  top.className = "stage-top";
  const name = document.createElement("span");
  name.className = "stage-name";
  name.textContent = stage.name;
  const badge = document.createElement("span");
  badge.className = "login-badge muted";
  badge.textContent = "待测";
  top.append(name, badge);
  const detail = document.createElement("p");
  detail.className = "stage-detail";
  const advice = document.createElement("p");
  advice.className = "stage-advice";
  advice.hidden = true;
  li.append(top, detail, advice);
  stageList.append(li);
  return { li, badge, detail, advice };
}

function setStage(view, stage) {
  const map = { running: "muted", ok: "ok", fail: "fail", skip: "skip" };
  view.badge.className = "login-badge " + (map[stage.status] || "muted");
  view.badge.textContent = { running: "进行中", ok: "通过", fail: "失败", skip: "跳过" }[stage.status] || "待测";
  view.detail.className = "stage-detail " + (stage.status === "ok" ? "ok" : stage.status === "fail" ? "fail" : "");
  view.detail.textContent = stage.detail || "";
  if (stage.advice) {
    view.advice.hidden = false;
    view.advice.textContent = "建议：" + stage.advice;
  } else {
    view.advice.hidden = true;
  }
}

function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function runSelftest() {
  const mode = currentMode();
  const site = currentSite();
  const cookies = cookieArea.value.trim();
  const storage = parseStorage(storageArea.value);

  sessionCreds = { site, cookies, storage: storage.ok ? storage.value : null };
  stageList.replaceChildren();
  resultBox.hidden = true;
  exportBtn.hidden = true;
  modeBadge.className = "login-badge muted";
  modeBadge.textContent = mode === "stub" ? "本地合成桩" : "真实站点";

  const stages = [];
  const v1 = stageEl({ name: "① 凭据校验（本地，不联网）" });
  const v2 = stageEl({ name: "② 会话录入（本机私有目录）" });
  const v3 = stageEl({ name: "③ 会话回读与可达性探测" });
  const v4 = stageEl({ name: "④ 阅读链路抽查（首页 → 搜索 → 目录 → 章节）" });

  /* 阶段 1：前端校验 */
  const s1 = { key: "validate", status: "running", detail: "正在校验凭据格式…" };
  setStage(v1, s1);
  if (!cookies) {
    s1.status = "fail";
    s1.detail = "Cookie 串为空；未录入任何站点会话。";
    s1.advice = "登录目标站点后，从浏览器开发者工具复制 Cookie 串；不要填写站点密码。";
  } else if (!safeHttpUrl(site.home)) {
    s1.status = "fail";
    s1.detail = "站点地址不是合法的公网 http/https 地址。";
    s1.advice = "请在站点清单中重新选择站点；回环 / 内网 / file / javascript 地址一律拒绝。";
  } else if (!storage.ok) {
    s1.status = "fail";
    s1.detail = storage.reason;
    s1.advice = "localStorage 留空即可；如填写需为 {\"key\": \"value\"} 形式的 JSON 对象。";
  } else {
    s1.status = "ok";
    s1.detail = `站点「${site.name}」地址合法，Cookie ${cookies.split(";").filter(Boolean).length} 项，存储 ${Object.keys(storage.value).length} 项。`;
  }
  setStage(v1, s1);
  stages.push(s1);
  if (s1.status === "fail") {
    finishReport(mode, site, stages, null);
    return;
  }

  /* 阶段 2：会话录入 */
  const s2 = { key: "save", status: "running", detail: "正在录入本机会话…" };
  setStage(v2, s2);
  let saved = null;
  if (mode === "stub") {
    await delay(220);
    saved = { ok: true, source: "stub", cookie_count: cookies.split(";").filter(Boolean).length };
    s2.status = "ok";
    s2.detail = "合成桩模拟：会话已在内存中保存（未写入本机目录，也未访问真实站点）。";
  } else {
    const r = await postJson("/api/site-login/import", {
      id: site.id, name: site.name, home: site.home, kind: site.kind,
      cookies, localStorage: storage.value
    });
    saved = r;
    if (r.ok) {
      s2.status = "ok";
      s2.detail = `会话已保存到本机私有目录（Cookie ${r.cookie_count ?? "?"} 项 · 存储 ${r.storage_keys ?? "?"} 项）；不记录密码。`;
    } else {
      s2.status = "fail";
      s2.detail = "会话录入失败：" + (r.error || "未知错误");
      s2.advice = "检查 Cookie 是否完整、是否已在站点重新登录；失败不清空既有会话，可稍后重试。";
    }
  }
  setStage(v2, s2);
  stages.push(s2);
  if (s2.status === "fail") {
    finishReport(mode, site, stages, null);
    return;
  }

  /* 阶段 3：回读 + 首页可达性探测 */
  const s3 = { key: "readback", status: "running", detail: "正在回读会话并探测首页…" };
  setStage(v3, s3);
  let statusInfo = null;
  if (mode === "stub") {
    await delay(220);
    statusInfo = { logged_in: true, cookie_count: saved.cookie_count, probe: { http: 200, reachable: true, checked_at: new Date().toISOString() } };
    s3.status = "ok";
    s3.detail = "合成桩模拟：会话回读在线，首页可达（HTTP 200，本地模拟）。";
  } else {
    try {
      const st = await fetch(`/api/site-login/status?id=${encodeURIComponent(site.id)}`, { cache: "no-store" });
      statusInfo = await st.json();
      const pr = await fetch(`/api/site-login/probe?id=${encodeURIComponent(site.id)}`, { cache: "no-store" });
      const probe = await pr.json();
      statusInfo.probe = probe.probe || null;
      if (statusInfo.logged_in && statusInfo.probe && statusInfo.probe.reachable) {
        s3.status = "ok";
        s3.detail = `会话回读在线；首页探测 HTTP ${statusInfo.probe.http || "?"}，可达。`;
      } else if (statusInfo.logged_in) {
        s3.status = "skip";
        s3.detail = "会话在线，但首页探测不可达：" + (statusInfo.probe?.error || "站点未响应");
        s3.advice = "检查本机代理 / 网络后重试；不可达不清空会话，可能只是临时网络问题。";
      } else {
        s3.status = "fail";
        s3.detail = "会话回读为未登录；Cookie 可能已过期或未被站点接受。";
        s3.advice = "重新登录站点后复制最新 Cookie，再跑一次复测。";
      }
    } catch (e) {
      s3.status = "fail";
      s3.detail = "回读 / 探测请求异常：" + e.message;
      s3.advice = "确认本机阅读器服务在运行后重试；该失败不代表站点账号本身被封。";
    }
  }
  setStage(v3, s3);
  stages.push(s3);

  /* 阶段 4：链路抽查（首页 / 搜索 / 目录 / 章节） */
  const s4 = { key: "chain", status: "running", detail: "正在抽查阅读链路…", chain: [] };
  setStage(v4, s4);
  const chainLabels = [
    ["home", "首页"], ["search", "搜索"], ["catalog", "目录"], ["chapter", "章节正文"]
  ];
  for (const [key, label] of chainLabels) {
    let cell;
    if (mode === "stub") {
      cell = { key, name: label, status: "ok", detail: "合成桩模拟通过（未访问真实站点）。" };
    } else if (key === "home") {
      const ok = statusInfo && statusInfo.probe && statusInfo.probe.reachable;
      cell = { key, name: label, status: ok ? "ok" : "skip",
        detail: ok ? "首页探测可达，Cookie 已随请求发送。" : "首页未探通，未取得有效页面。" };
    } else {
      cell = { key, name: label, status: "skip",
        detail: "浏览器内未复测该段：请在搜索页 / 阅读器内打开本站作品核对。",
        advice: "四段完整链路以本机向导 real_login_four_stage.py 实测为准；浏览器面板仅做录入与首页探测。" };
    }
    s4.chain.push(cell);
  }
  const chainOk = s4.chain.filter(c => c.status === "ok").length;
  s4.status = chainOk === s4.chain.length ? "ok" : (chainOk > 0 ? "skip" : "fail");
  s4.detail = `链路 ${chainOk}/${s4.chain.length} 段通过；其余段落需在阅读器内打开作品核对。`;
  renderChain(v4, s4.chain);
  setStage(v4, s4);
  stages.push(s4);

  finishReport(mode, site, stages, statusInfo);
}

function renderChain(view, chain) {
  const grid = document.createElement("div");
  grid.className = "chain-grid";
  chain.forEach(cell => {
    const c = document.createElement("div");
    c.className = "chain-cell";
    const b = document.createElement("b");
    b.textContent = cell.name;
    const d = document.createElement("p");
    d.className = "stage-detail " + (cell.status === "ok" ? "ok" : cell.status === "fail" ? "fail" : "");
    d.textContent = cell.detail;
    c.append(b, d);
    if (cell.advice) {
      const a = document.createElement("p");
      a.className = "stage-advice";
      a.textContent = "建议：" + cell.advice;
      c.append(a);
    }
    grid.append(c);
  });
  view.li.append(grid);
}

function redactedReport(mode, site, stages, statusInfo) {
  return {
    redacted: true,
    mode: mode === "stub" ? "synthetic-stub" : "real-site",
    site: { id: site.id, name: site.name, home: safeHttpUrl(site.home), kind: site.kind },
    started_at: lastReport ? lastReport.started_at : new Date().toISOString(),
    finished_at: new Date().toISOString(),
    note: mode === "stub"
      ? "本地合成桩自测：未访问任何真实站点，四段结果为浏览器内模拟。"
      : "真实站点结论需本人合法账号；本报告不含 Cookie / localStorage / 密码值。",
    stages: stages.map(s => ({
      key: s.key, status: s.status, detail: s.detail, advice: s.advice || null,
      chain: (s.chain || []).map(c => ({ key: c.key, name: c.name, status: c.status, detail: c.detail }))
    })),
    session: statusInfo ? {
      logged_in: !!statusInfo.logged_in,
      cookie_count: statusInfo.cookie_count ?? null,
      storage_keys: statusInfo.storage_keys ?? null,
      probe: statusInfo.probe || null
    } : null
  };
}

function finishReport(mode, site, stages, statusInfo) {
  if (!lastReport) lastReport = { started_at: new Date().toISOString() };
  const report = redactedReport(mode, site, stages, statusInfo);
  lastReport = report;
  resultBox.hidden = false;
  resultBox.textContent = JSON.stringify(report, null, 2);
  exportBtn.hidden = false;
  const allOk = stages.every(s => s.status === "ok" || s.status === "skip");
  modeBadge.className = "login-badge " + (allOk ? "ok" : "fail");
  modeBadge.textContent = mode === "stub" ? "合成桩自测完成" : (allOk ? "复测完成" : "复测存在失败项");
}

function clearSessionCreds() {
  const mode = currentMode();
  const site = currentSite();
  if (mode === "real" && site && site.id !== STUB_SITE.id) {
    postJson("/api/site-login/logout", { id: site.id }).catch(() => {});
  }
  sessionCreds = null;
  lastReport = null;
  cookieArea.value = "";
  storageArea.value = "";
  stageList.replaceChildren();
  resultBox.hidden = true;
  exportBtn.hidden = true;
  modeBadge.className = "login-badge muted";
  modeBadge.textContent = "未开始";
}

function exportReport() {
  if (!lastReport) return;
  const blob = new Blob([JSON.stringify(lastReport, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `login-selftest-${currentSite().id}-${Date.now()}.json`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 400);
}

document.querySelectorAll('input[name="selftest-mode"]').forEach(r =>
  r.addEventListener("change", fillSiteOptions));
siteSelect.addEventListener("change", () => {
  siteHint.textContent = currentSite().hint;
  openBtn.hidden = !(BRIDGE && currentMode() === "real");
});
runBtn.addEventListener("click", runSelftest);
clearBtn.addEventListener("click", clearSessionCreds);
exportBtn.addEventListener("click", exportReport);
openBtn.addEventListener("click", () => {
  if (!BRIDGE) return;
  const site = currentSite();
  const target = safeHttpUrl(site.home);
  if (target) BRIDGE.openLogin(site.id, site.name, target, site.kind, target);
});

if (!BRIDGE) bridgeNote.hidden = false;
queryInput.addEventListener("input", render);
statusInput.addEventListener("change", render);
fillSiteOptions();
refresh();
