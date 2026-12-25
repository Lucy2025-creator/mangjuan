/* 站点登录页（5.0.0-alpha.15）：读取 /api/site-login/*，调用 MjLogin 内嵌桥。 */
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

if (!BRIDGE) bridgeNote.hidden = false;
queryInput.addEventListener("input", render);
statusInput.addEventListener("change", render);
refresh();
