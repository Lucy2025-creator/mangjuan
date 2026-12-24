# -*- coding: utf-8 -*-
"""安全可控的 SPA / JS 站点桥（桌面 Playwright 侧）。

设计目标：承接那些必须执行 JS、静态 HTTP 取不到正文的站点（mangafire /
manhuamanhwa 这类前端壳），但在桥接层做硬性安全约束，避免退化成任意脚本执行。

安全约束（与 webview_bridge.py 共用同一套白名单判定）：

1. 域名白名单：只允许导航到已登记来源的 host（含其同级子域）；不在名单内的
   页面 / 第三方追踪 / 广告域名，路由层一律 abort，不加载、不发凭据。
2. 固定提取器：对外只暴露登记在册的只读 DOM 提取函数；不接受调用方传入的
   任意 JS，也不开放通用 evaluate 出口。提取只读 DOM（标题、锚点、图地址、
   可见文本片段），不写页面、不触发登录/付费流程。
3. 临时上下文：每次会话新开浏览器上下文，不挂持久化 storage，不保存 cookie /
   凭据 / 表单；会话结束关闭上下文与浏览器。不做验证码、Cloudflare、付费墙
   绕过，遇到这些情况如实返回 blocked / challenge。
4. 超时：导航与求值都有上限；超时按 unreachable / timeout 归类，不伪造证据。

注意：桌面（Python + Playwright）与 Android（com.mangjuan.reader.WebBridge）共用
本模块同一套白名单判定、固定提取器名与状态归类；alpha.9 起 Android 侧已落地
白名单 / 固定提取器 / 凭据隔离 / 导航守卫（见 webview_bridge.py 与 WebBridge.java）。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)

# 固定只读提取器注册表：key 是提取器名，value 是一段浏览器端函数表达式。
# 只允许读取 DOM，不允许修改页面或发起写操作。
EXTRACTORS: dict[str, str] = {
    # 页面标题 + 可见正文片段（用于判断 SPA 是否真的渲染出内容）。
    "title_text": r"""
function(){
  var text = (document.body ? document.body.innerText : '') || '';
  return {
    title: document.title || '',
    text_len: text.length,
    snippet: text.replace(/\s+/g, ' ').trim().slice(0, 240)
  };
}
""",
    # 收集页内作品 / 章节锚点（只读 href 与文本）。
    "links": r"""
function(){
  var links = [].slice.call(document.querySelectorAll('a[href]'));
  return links.slice(0, 80).map(function(a){
    return {title: (a.textContent || '').trim().slice(0, 60),
            url: a.href,
            image: (a.querySelector('img') || {}).src || ''};
  }).filter(function(x){ return x.title && x.url.indexOf('http') === 0; });
}
""",
    # 收集已挂出的正文图地址（data-src / src / currentSrc）。
    "images": r"""
function(){
  var imgs = [].slice.call(document.querySelectorAll('img'));
  return imgs.map(function(img){
    return img.dataset.src || img.src || img.currentSrc || '';
  }).filter(function(s){ return s.indexOf('http') === 0; }).slice(0, 50);
}
""",
    # 小说章节正文（只读 DOM）：取正文容器内段落，去重并剔除父子包含的重复段。
    "body_text": r"""
function(){
  var root = document.querySelector('.md-content') || document.querySelector('.reading-content')
      || document.querySelector('.entry-content') || document.body;
  var raw = [].slice.call(root.querySelectorAll('p, div[dir]'));
  var seen = {}, rawParas = [];
  for (var i = 0; i < raw.length; i++) {
    var t = (raw[i].textContent || '').replace(/\s+/g, ' ').trim();
    if (t && !seen[t]) { seen[t] = 1; rawParas.push(t); }
  }
  var out = [];
  for (var j = 0; j < rawParas.length; j++) {
    var nested = false;
    for (var k = 0; k < rawParas.length; k++) {
      if (k !== j && rawParas[k].length > rawParas[j].length
          && rawParas[k].indexOf(rawParas[j]) >= 0) { nested = true; break; }
    }
    if (!nested) { out.push(rawParas[j]); }
  }
  if (!root) { return {title: document.title || '', paragraphs: [], text: '', para_len: 0}; }
  return {title: document.title || '', paragraphs: out,
          text: out.join('\n'), para_len: out.length};
}
""",
}

# 站点级挑战 / 登录 / 验证码特征（只做识别归类，不做绕过）。
_CHALLENGE = re.compile(
    r"cloudflare|just a moment|please wait|checking your browser|"
    r"captcha|验证一下|人机验证|安全验证|登录后|sign in to|log in to|"
    r"please login|subscribe|unlock|付费|付费墙", re.I)

#: 广告 / 统计 / 寄生 / 停放 / 占位落地域名：即便误登进 sources-extra，也不进桥白名单。
_BLOCK_HOST_PARTS = (
    "doubleclick.net", "googlesyndication.com", "adservice.google.com",
    "taboola.com", "outbrain.com", "popads.net", "propellerads.com",
    "adsterra.com", "exoclick.com", "juicyads.com", "histats.com",
    "statcounter.com", "parklogic.com", "parking", "for-sale",
    "godaddy.com", "uniregistry.com", "bodis.com", "dan.com",
)

#: 停放 / 即将上线 / 跳转壳 / 默认建站样板页特征（识别为空壳，不算 ready 证据）。
_PARKING_BODY = re.compile(
    r"coming soon|站点创建成功|恭喜，站点|parking|for sale|domain is for sale|"
    r"redirecting\.\.\.|loading\.\.\.|this domain is|buy this domain|"
    r"欢迎来到|默认页|parklogic", re.I)

DEFAULT_GOTO_TIMEOUT = 12_000
DEFAULT_EVAL_TIMEOUT = 8_000

#: 允许导航的协议（file:/javascript:/data:/content: 等一律拒绝）。
ALLOWED_SCHEMES = ("http", "https")


def extractor_names() -> tuple[str, ...]:
    """固定只读提取器注册表名（封闭集合，不接受调用方任意 JS 名）。"""
    return tuple(EXTRACTORS.keys())


# ---------------------------------------------------------------- 白名单判定

def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _host_blocked(host: str) -> bool:
    """host 是否命中广告 / 寄生 / 停放域黑名单（按子串匹配主域部分）。"""
    host = (host or "").lower()
    return any(part in host for part in _BLOCK_HOST_PARTS)


def _parent(host: str) -> str:
    """取主域级别：a.b.c.example.com -> example.com（粗略，供子域匹配用）。"""
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _bare_domain(entry: str) -> str:
    """www.mingzw.net -> mingzw.net（剥掉最左子域标签；两级域名保持不变）。"""
    parts = entry.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 3 else entry


def host_allowed(host: str, allow_hosts) -> bool:
    """host 是否在白名单：完全相等、属于名单内主域子域，或等于其裸域。"""
    host = (host or "").lower()
    if not host:
        return False
    for entry in allow_hosts or []:
        entry = (entry or "").lower()
        if not entry:
            continue
        bare = _bare_domain(entry)
        if host == entry or host.endswith("." + entry):
            return True
        if host == bare or host.endswith("." + bare):
            return True
        if _parent(host) == entry:
            return True
    return False


def is_allowed(url: str, allow_hosts=None) -> bool:
    """导航目标是否被允许；非 http(s) 协议一律拒绝。"""
    parts = urlsplit(url or "")
    if parts.scheme not in ALLOWED_SCHEMES:
        return False
    return host_allowed(parts.hostname or "", allow_hosts)


def load_allowlist(extra_path: str = "sources-extra.json") -> set[str]:
    """从 sources-extra.json 读取已登记来源的 host 作为白名单基线。

    这里只读 home 域名，不引入搜索/广告站点；内置候选 SPA host 由调用方在
    probe 时显式传入，避免把未验收站点悄悄放进白名单。
    """
    hosts: set[str] = set()
    try:
        rows = json.loads((ROOT / extra_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    if isinstance(rows, dict):
        rows = list(rows.values())
    for row in rows:
        if isinstance(row, dict) and row.get("home"):
            host = _host(str(row["home"]))
            if host and not _host_blocked(host):
                hosts.add(host)
    return hosts


# ---------------------------------------------------------------- 状态归类

def classify_body(title: str, snippet: str) -> str:
    """把探测到的页面归类为 ready / challenge / empty / blocked。

    停放 / 即将上线 / 跳转壳 / 默认建站样板页归入 empty，不作为 ready 证据。
    """
    blob = f"{title}\n{snippet}"
    if _CHALLENGE.search(blob):
        return "challenge"
    if not snippet.strip() or _PARKING_BODY.search(blob):
        return "empty"
    return "ready"


# ---------------------------------------------------------------- 浏览器桥

def available() -> bool:
    """桌面侧 Playwright 是否可导入（不启动浏览器，避免重依赖）。"""
    try:
        import playwright.sync_api  # noqa: PLC0415, F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _playwright_proxy():
    """复用 network.proxies() 的本地代理；没有则返回 None。"""
    try:
        import network  # noqa: PLC0415
        proxies = network.proxies()
        if proxies:
            return {"server": proxies.get("http") or proxies.get("https")}
    except Exception:  # noqa: BLE001
        pass
    return None


def probe(url: str, allow_hosts=None, goto_timeout: int = DEFAULT_GOTO_TIMEOUT,
          eval_timeout: int = DEFAULT_EVAL_TIMEOUT, extract: str = "title_text") -> dict:
    """在临时上下文里打开一个已白名单站点，做只读提取并归类。

    返回结构：{ok, status, title, text_len, snippet, links, images, reason, url}
    - ok=True 仅表示桥接流程正常完成；status 才是页面真实状态。
    - 不在白名单 / 浏览器不可用 / 超时 / 挑战，都如实返回，不抛假证据。
    """
    allow = list(allow_hosts) if allow_hosts else list(load_allowlist())
    if not is_allowed(url, allow):
        return {"ok": False, "status": "blocked", "reason": "域名不在白名单",
                "url": url, "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}
    if extract not in EXTRACTORS:
        return {"ok": False, "status": "blocked", "reason": f"未知提取器 {extract}",
                "url": url, "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}

    try:
        from playwright.sync_api import sync_playwright  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "blocked", "reason": f"Playwright 不可用：{type(exc).__name__}",
                "url": url, "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": [], "paragraphs": [], "text": "",
                "para_len": 0}

    proxy = _playwright_proxy()
    result: dict = {"ok": False, "status": "blocked", "reason": "", "url": url,
                    "title": "", "text_len": 0, "snippet": "", "links": [], "images": [],
                    "paragraphs": [], "text": "", "para_len": 0}
    try:
        with sync_playwright() as pw:
            options = {"channel": "msedge"} if __import__("os").name == "nt" else {}
            if proxy:
                options["proxy"] = proxy
            browser = pw.chromium.launch(**options)
            try:
                # 临时上下文：不挂持久 storage，关闭时清空 cookie / 缓存。
                context = browser.new_context(
                    ignore_https_errors=False,
                    permissions=[],
                    locale="zh-CN")
                page = context.new_page()

                async_route = None

                def allow_route(route):
                    target = route.request.url
                    if is_allowed(target, allow):
                        route.continue_()
                    else:
                        route.abort()

                page.route("**/*", allow_route)
                try:
                    resp = page.goto(url, wait_until="commit", timeout=goto_timeout)
                    page.wait_for_timeout(3000)
                except Exception as exc:  # noqa: BLE001
                    result["reason"] = f"导航超时/失败：{type(exc).__name__}"
                    result["status"] = "timeout" if "Timeout" in type(exc).__name__ else "unreachable"
                    return result

                try:
                    data = page.evaluate(EXTRACTORS[extract])
                except Exception as exc:  # noqa: BLE001
                    result["reason"] = f"求值失败：{type(exc).__name__}: {str(exc)[:80]}"
                    result["status"] = "timeout"
                    return result

                if extract in ("links", "images"):
                    # links / images 提取器返回数组，不是标题字典。
                    items = data if isinstance(data, list) else []
                    if extract == "links":
                        result["links"] = items
                    else:
                        result["images"] = items
                    result["status"] = "ready" if items else "empty"
                    result["ok"] = True
                    if resp is not None:
                        result["http_status"] = resp.status
                    return result

                if extract == "body_text":
                    paras = data.get("paragraphs") if isinstance(data, dict) else []
                    if not isinstance(paras, list):
                        paras = []
                    result["paragraphs"] = paras
                    result["text"] = str(data.get("text", "") or "") if isinstance(data, dict) else ""
                    result["para_len"] = len(paras)
                    result["title"] = (data or {}).get("title", "") or ""
                    result["status"] = "ready" if paras else "empty"
                    result["ok"] = True
                    if resp is not None:
                        result["http_status"] = resp.status
                    return result

                title = (data or {}).get("title", "") or ""
                snippet = (data or {}).get("snippet", "") or ""
                result["title"] = title
                result["text_len"] = int((data or {}).get("text_len", 0) or 0)
                result["snippet"] = snippet
                result["status"] = classify_body(title, snippet)
                result["ok"] = True
                if resp is not None:
                    result["http_status"] = resp.status
                # 链接 / 图只在 ready 时再补取，避免挑战页白跑。
                if result["status"] == "ready":
                    try:
                        result["links"] = page.evaluate(EXTRACTORS["links"])
                    except Exception:  # noqa: BLE001
                        result["links"] = []
                    try:
                        result["images"] = page.evaluate(EXTRACTORS["images"])
                    except Exception:  # noqa: BLE001
                        result["images"] = []
                context.close()
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        result["reason"] = f"桥接异常：{type(exc).__name__}: {str(exc)[:120]}"
        result["status"] = "unreachable"
    return result
