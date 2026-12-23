# -*- coding: utf-8 -*-
"""手机端 WebView 安全桥（Java 侧 com.mangjuan.reader.WebBridge）的 Python 封装。

安全口径与 spa_bridge.py 一致：

- 导航前过白名单（协议 + host）：非 http(s)、不在登记名单内直接拒绝，不把未知站点
  交给 WebBridge；
- 新代码只走固定只读提取器（title_text / links / images），按注册表名索引，
  不开放任意 JS 入口，不接受调用方传入的脚本字符串；
- 桥接视图为临时上下文：不注册 JavascriptInterface，关第三方 cookie / 表单 / 密码，
  会话结束清缓存 / cookie / 存储并销毁视图；
- 结果分类 blocked / timeout / unreachable / challenge / empty / ready，
  超时与挑战如实归类，不伪造证据。

桌面上没有 Java 时 available() 返回 False，所有用到它的地方退回原来的 HTTP 分支，
所以这份代码在电脑上跑不会有副作用。

和 Playwright 的对应关系（够 dm5 / 漫画人 / 漫画柜这批站用）：
    page.goto(url)                 -> fetch / fetchFixed 里的 loadUrl（先过白名单）
    page.wait_for_function(cond)   -> 在 js 里自己 while 轮询
    page.evaluate(expr)            -> 固定提取器注册表内的函数
    response.body() 拦截原图        -> 不拦；拿到带 key 的图 URL 后由 Python 直接下载
"""
import json
import threading

import spa_bridge

BRIDGE_CLASS = "com.mangjuan.reader.WebBridge"
# 只有一个 WebView：跨来源串行；漫蛙「加载→逐页截图」这种多步操作要整段持有锁
_SESSION = threading.RLock()

#: 固定只读提取器封闭集合（与 Java 侧 WebBridge 注册表一致）。
EXTRACTOR_NAMES = spa_bridge.extractor_names()


# ---------------------------------------------------------------- 白名单判定

def allow_hosts():
    """桥接白名单：复用 spa_bridge 的已登记来源 host 集合。"""
    return spa_bridge.load_allowlist()


def guard_url(url):
    """导航前校验：不在白名单则直接拒绝，不把未知站点交给 WebBridge 加载。

    返回 (allowed: bool, reason: str)。非 http(s) / 不在登记来源名单内都拒。
    """
    if spa_bridge.is_allowed(url, allow_hosts()):
        return True, ""
    return False, "域名不在桥接白名单"


def session():
    """多步桥操作（fetch 后接若干 eval_current）用 with webview_bridge.session() 包住。"""
    return _SESSION


def _bridge():
    from java import jclass  # noqa: PLC0415  (只在 Android 运行时可用)
    return jclass(BRIDGE_CLASS)


def available():
    try:
        return bool(_bridge().isReady())
    except Exception:  # noqa: BLE001
        return False


def _probe_hosts(extra_hosts=None):
    """合并登记白名单与探针显式传入的固定候选 host（小写、去空）。"""
    return set(allow_hosts()) | {h.strip().lower() for h in (extra_hosts or []) if h.strip()}


def _ensure_allowlist(extra_hosts=None):
    """把 Python 侧登记白名单推给 Java（Java 本地仍独立做协议 + host 校验）；失败静默。"""
    try:
        hosts = sorted(_probe_hosts(extra_hosts))
        if hosts:
            _bridge().registerAllowHosts(",".join(hosts))
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 结果解析

def _parse(raw):
    try:
        data = json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "桥返回了无法解析的结果"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "桥返回结构异常"}
    return data


def _classify_error(error):
    reason = str(error or "")
    low = reason.lower()
    if "超时" in reason or "timeout" in low:
        return "timeout"
    unreachable_keys = ("不可达", "unreachable", "proxyerror", "connectionerror",
                        "newconnectionerror", "refused", "无法连接", "网络不可达")
    if any(key in low for key in unreachable_keys):
        return "unreachable"
    return "blocked"


def _fixed_envelope(url, raw, extractor):
    """把 Java 固定提取器返回包装成统一分类信封。

    信封字段：ok / status / url / title / text_len / snippet / links / images / reason。
    status ∈ blocked / timeout / unreachable / challenge / empty / ready。
    """
    env = {
        "ok": False, "status": "blocked", "url": url,
        "title": "", "text_len": 0, "snippet": "",
        "links": [], "images": [], "paragraphs": [], "text": "", "para_len": 0,
        "reason": "",
    }
    data = _parse(raw)
    if not data.get("ok", False):
        env["reason"] = data.get("error", "桥调用失败")
        env["status"] = _classify_error(env["reason"])
        return env
    value = data.get("value")
    if not isinstance(value, (dict, list)):
        value = {}
    if extractor == "title_text":
        if not isinstance(value, dict):
            value = {}
        title = str(value.get("title", "") or "")
        snippet = str(value.get("snippet", "") or "")
        env["title"] = title
        env["text_len"] = int(value.get("text_len", 0) or 0)
        env["snippet"] = snippet
        env["status"] = spa_bridge.classify_body(title, snippet)
    elif extractor == "links":
        env["links"] = value if isinstance(value, list) else []
        env["status"] = "ready" if env["links"] else "empty"
    elif extractor == "images":
        env["images"] = value if isinstance(value, list) else []
        env["status"] = "ready" if env["images"] else "empty"
    elif extractor == "body_text":
        paragraphs = value.get("paragraphs") if isinstance(value, dict) else []
        if not isinstance(paragraphs, list):
            paragraphs = []
        env["paragraphs"] = paragraphs
        env["text"] = str(value.get("text", "") or "") if isinstance(value, dict) else ""
        env["para_len"] = len(paragraphs)
        env["status"] = "ready" if paragraphs else "empty"
    env["ok"] = True
    return env


# ---------------------------------------------------------------- 安全新接口

def _java_bridge():
    """取 Java 桥实例；桌面/无 Java 环境返回 None，不抛异常、无副作用。"""
    try:
        return _bridge()
    except Exception:  # noqa: BLE001
        return None


def fetch_fixed(url, extractor, timeout_ms=30000, extra_hosts=None):
    """安全接口：打开白名单站点，跑注册表内只读提取器并归类。

    extractor 必须是 title_text / links / images；未知提取器返回 blocked，
    不调用任意 JS。extra_hosts 仅用于显式登记的固定候选 host，不放行任意 host。
    Android 走 Java fetchFixed；桌面无 Java 时降级到 spa_bridge 的 Playwright
    临时上下文，同一套白名单与封闭提取器，不产生持久化凭据。
    返回结构见 _fixed_envelope。
    """
    hosts = _probe_hosts(extra_hosts)
    if not spa_bridge.is_allowed(url, hosts):
        return {"ok": False, "status": "blocked", "reason": "域名不在桥接白名单", "url": url,
                "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}
    if extractor not in EXTRACTOR_NAMES:
        return {"ok": False, "status": "blocked", "reason": f"未知提取器 {extractor}",
                "url": url, "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}
    bridge = _java_bridge()
    if bridge is None:
        # 桌面无 Java 安全降级：Playwright 临时上下文，过同一套白名单/提取器。
        return spa_bridge.probe(url, allow_hosts=list(hosts), extract=extractor,
                                goto_timeout=min(timeout_ms, spa_bridge.DEFAULT_GOTO_TIMEOUT),
                                eval_timeout=min(timeout_ms, spa_bridge.DEFAULT_EVAL_TIMEOUT))
    with _SESSION:
        try:
            _ensure_allowlist(extra_hosts)
            raw = str(bridge.fetchFixed(url, extractor, int(timeout_ms)))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "unreachable",
                    "reason": f"桥调用失败：{type(exc).__name__}", "url": url,
                    "title": "", "text_len": 0, "snippet": "",
                    "links": [], "images": []}
    env = _fixed_envelope(url, raw, extractor)
    # 与桌面口径一致：标题正文 ready 时再补链接 / 图，避免挑战页白跑。
    if env["status"] == "ready" and extractor == "title_text":
        env["links"] = eval_fixed("links", timeout_ms).get("links", [])
        env["images"] = eval_fixed("images", timeout_ms).get("images", [])
    return env


def eval_fixed(extractor, timeout_ms=20000):
    """安全接口：不重新加载页面，在当前页面跑注册表内只读提取器。

    仅 Android Java 桥可用；桌面无桥接页面时返回 blocked 信封，不伪造结果。
    """
    if extractor not in EXTRACTOR_NAMES:
        return {"ok": False, "status": "blocked", "reason": f"未知提取器 {extractor}",
                "url": "", "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}
    bridge = _java_bridge()
    if bridge is None:
        return {"ok": False, "status": "blocked", "reason": "桌面无桥接页面，无法在当前页求值",
                "url": "", "title": "", "text_len": 0, "snippet": "",
                "links": [], "images": []}
    with _SESSION:
        try:
            _ensure_allowlist()
            raw = str(bridge.evalFixed(extractor, int(timeout_ms)))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "unreachable",
                    "reason": f"桥调用失败：{type(exc).__name__}", "url": "",
                    "title": "", "text_len": 0, "snippet": "",
                    "links": [], "images": []}
    return _fixed_envelope("", raw, extractor)


def diagnostics():
    """读取 Java 桥当前视图的诊断快照（readyState/href/title/正文/拦截资源/错误）。

    桌面无 Java 桥时返回结构化 blocked，不抛异常。
    """
    bridge = _java_bridge()
    if bridge is None:
        return {"ok": False, "status": "blocked", "reason": "桌面无 Android WebView 桥"}
    try:
        return json.loads(str(bridge.diagnostics()))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- 旧兼容通道

def fetch(url, js, timeout_ms=60000):
    """旧通道：执行一段函数表达式，返回 {"ok": bool, "value": ..., "error": ...}。

    保留给既有适配器使用；导航前同样先过 host + 协议白名单校验。
    """
    allowed, reason = guard_url(url)
    if not allowed:
        return {"ok": False, "error": reason}
    with _SESSION:
        try:
            _ensure_allowlist()
            raw = str(_bridge().fetch(url, js, int(timeout_ms)))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"桥调用失败：{type(exc).__name__}"}
    return _parse(raw)


def eval_current(js, timeout_ms=30000):
    """旧通道：不重新加载页面，在当前页面再跑一段 JS（漫蛙逐页截图用）。"""
    with _SESSION:
        try:
            raw = str(_bridge().evalCurrent(js, int(timeout_ms)))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"桥调用失败：{type(exc).__name__}"}
    return _parse(raw)


def self_test():
    try:
        return json.loads(str(_bridge().selfTest()))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def vpn_status():
    """Android 系统级 VPN 状态；桌面没有 Java 桥时返回 active=False。"""
    try:
        return json.loads(str(_bridge().vpnStatus()))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "active": False, "reason": f"{type(exc).__name__}"}


# ---------------------------------------------------------------- 站点脚本

HIPMH_CHAPTER_JS = r"""
function(){
  var section = document.querySelector('#chapcontent');
  if (!section) { return {pages: [], title: document.title}; }
  var links = [].slice.call(document.querySelectorAll('a[href]'));
  var href = function(labels) {
    for (var i = 0; i < links.length; i++) {
      if (labels.indexOf(links[i].textContent.trim()) >= 0) { return links[i].href; }
    }
    return '';
  };
  var pages = [].slice.call(section.querySelectorAll('img.chapter-image'))
    .map(function(img) { return img.dataset.src || ''; })
    .filter(function(s) { return s.indexOf('http') === 0; });
  return {pages: pages, title: document.title.split(' - ')[0],
          series: section.dataset.mangaTitle || '', seriesUrl: section.dataset.mangaPath || '',
          previous: href(['上一話', '上一话']), next: href(['下一話', '下一话'])};
}
"""


DM5_PAGES_JS = r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var deadline = Date.now() + 30000;
  while (Date.now() < deadline && !(window.DM5_IMAGE_COUNT > 0)) { await sleep(300); }
  var total = window.DM5_IMAGE_COUNT || 0;
  var meta = {
    total: total,
    title: (document.querySelector('meta[property="og:title"]') || {}).content || document.title,
    series: (document.querySelector('a.view-btn-back') || {}).href || '',
    previous: '',
    next: '',
    locked: String(window.DM5_ISNEED).toLowerCase() !== 'false'
  };
  var nav = [].slice.call(document.querySelectorAll('.view-paging a[href]'));
  for (var i = 0; i < nav.length; i++) {
    var text = (nav[i].textContent || '').trim();
    if (text === '上一章') meta.previous = nav[i].href;
    if (text === '上一页') meta.previousPage = nav[i].href;
  }
  var nextBtn = document.querySelector('a.view-btn-next');
  if (nextBtn) meta.next = nextBtn.href;
  if (!total || meta.locked) { return {meta: meta, pages: []}; }
  var pages = [];
  var last = '';
  var guard = 0;
  var stop = Date.now() + 90000;
  while (pages.length < total && guard < total * 6 && Date.now() < stop) {
    guard++;
    var node = document.getElementById('cp_image');
    var src = node ? (node.currentSrc || node.src || '') : '';
    if (src.indexOf('http') === 0 && src !== last) { pages.push(src); last = src; }
    if (pages.length >= total) break;
    if (typeof window.ShowNext === 'function') { try { window.ShowNext(); } catch (e) {} }
    await sleep(240);
  }
  return {meta: meta, pages: pages};
}
"""

BAOZI_SEARCH_JS = r"""
function(){
  var links = [].slice.call(document.querySelectorAll('a[href*="/comic/"], a[href*="/info/"]'));
  return links.slice(0, 30).map(function(a){
    return {title: (a.textContent || '').trim().slice(0, 60), url: a.href, image: ''};
  }).filter(function(x){ return x.title && x.url.indexOf('http') === 0; });
}
"""

MANHUAGUI_PAGES_JS = r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var sel = document.querySelector('#pageSelect');
  if (!sel) { return {pages: [], total: 0, title: document.title}; }
  var opts = [].slice.call(sel.options).map(function(o){ return o.value; });
  var pages = [];
  var last = '';
  for (var i = 0; i < opts.length; i++) {
    sel.value = opts[i];
    sel.dispatchEvent(new Event('change', {bubbles: true}));
    var deadline = Date.now() + 9000;
    var got = false;
    while (Date.now() < deadline) {
      var img = document.querySelector('#mangaFile');
      var src = img ? (img.currentSrc || img.src || '') : '';
      if (src && src !== last && (img.naturalWidth > 0 || Date.now() > deadline - 5000)) {
        pages.push(src); last = src; got = true; break;
      }
      await sleep(200);
    }
    if (!got) break;
  }
  return {pages: pages, total: opts.length, title: document.title};
}
"""

# 漫蛙：图是站点 JS 解码后的 blob，必须等它画完再用 canvas 重新编码带回。
MANWA_LOAD_JS = r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    var img = document.querySelector('img.content-img[data-sort="1"]');
    if (img && img.complete && img.naturalWidth >= 160) {
      return {ready: true, total: document.querySelectorAll('img.content-img').length};
    }
    await sleep(300);
  }
  return {ready: false, total: document.querySelectorAll('img.content-img').length};
}
"""


def manwa_page_js(number, address):
    """第 number 页（1 起）：滚到可见→等解码完→canvas 转 webp dataURL。"""
    return r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var selector = 'img.content-img[data-sort="%d"]';
  var address = %s;
  var img = document.querySelector(selector);
  if (!img) { return ''; }
  img.scrollIntoView({block: 'center'});
  var deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    if (img.complete && img.getAttribute('data-r-src') === address && img.naturalWidth >= 160
        && (img.currentSrc.indexOf('blob:') === 0 || img.currentSrc === address)) {
      var canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      if (canvas.width * canvas.height > 30000000) { return ''; }
      canvas.getContext('2d').drawImage(img, 0, 0);
      return canvas.toDataURL('image/webp', 0.94);
    }
    await sleep(250);
  }
  return '';
}
""" % (number, json.dumps(address))


def globalcomix_pages_js(count):
    """GlobalComix 播放器：等 count 张正文图挂出来，按 alt 序号取 src。"""
    return r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var count = %d;
  var deadline = Date.now() + 25000;
  var images = [];
  while (Date.now() < deadline) {
    images = [].slice.call(document.querySelectorAll('img[alt^="Image for page "]'));
    if (images.length === count) { break; }
    await sleep(300);
  }
  return {pages: images.map(function(img){ return {alt: img.alt, src: img.src}; }),
          url: location.href};
}
""" % count
