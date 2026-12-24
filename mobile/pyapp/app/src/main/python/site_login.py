# -*- coding: utf-8 -*-
"""站点登录会话本地持久化（5.0.0-alpha.14）。

口径（安全与边界）：
- 只在本机/私有目录持久化每站 cookie 与 localStorage 快照；**不记录密码**，不注入脚本窃取表单，
  不绕过验证码 / 付费墙 / DRM；不接成人站。
- 会话文件以 0600 受限权限写入；状态接口只返回 cookie/存储项数量与在线状态，**不回显任何凭据值**。
- 来源清单由 ``server.py`` 注入，模块自身不内置外站账号或凭据。
- 会话检测（``probe``）只访问站点首页记录可达性 / HTTP 状态，不据此绕过任何访问控制。
"""
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
FILE = ROOT / "site-login.json"
_LOCK = threading.Lock()

UA = "MangjuanSiteLogin/1.0"


def _load():
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {"sessions": {}}


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(FILE)


def _safe_id(value):
    return re.sub(r"[^A-Za-z0-9_.-]", "", str(value or ""))[:80]


def _host(url):
    try:
        return urlsplit(url).hostname or ""
    except Exception:
        return ""


def normalize_cookies(raw):
    """把 cookie 字符串拆成 {name: value}，过滤空名/空值/属性段（HttpMaxAge 等）。"""
    out = {}
    if not raw:
        return out
    for part in str(raw).split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        if not name or name.lower() in {"path", "domain", "expires", "max-age",
                                        "httponly", "secure", "samesite"}:
            continue
        out[name] = value
    return out


def cookie_header(raw):
    """规范化后的 Cookie 请求头（name=value; …）；接受字符串或 dict。"""
    if isinstance(raw, dict):
        cookies = {str(k): str(v) for k, v in raw.items() if str(k)}
    else:
        cookies = normalize_cookies(raw)
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _row(sid, name, home, kind, sess):
    has = bool(sess)
    cookies = sess.get("cookies") if has else {}
    storage = sess.get("local_storage") if has else {}
    return {
        "id": sid,
        "name": name or sid,
        "home": home or "",
        "kind": kind or "multi",
        "logged_in": has and bool(cookies),
        "cookie_count": len(cookies) if has else 0,
        "storage_keys": len(storage) if has else 0,
        "source": sess.get("source") if has else "",
        "updated_at": sess.get("updated_at") if has else "",
        "probe": sess.get("probe") if has else None,
    }


def list_sources(registry):
    """合并注册来源与已存会话。

    registry 为可迭代的 ``(id, name, home, kind)``；返回值不含任何 cookie/存储值。
    """
    data = _load()["sessions"]
    rows, seen = [], set()
    for sid, name, home, kind in registry:
        sid = _safe_id(sid)
        if not sid:
            continue
        seen.add(sid)
        rows.append(_row(sid, name, home, kind, data.get(sid)))
    for sid, sess in data.items():
        if sid in seen:
            continue
        rows.append(_row(sid, sess.get("name"), sess.get("home"),
                         sess.get("kind", ""), sess))
    return {"sites": rows}


def status(sid):
    sid = _safe_id(sid)
    sess = _load()["sessions"].get(sid)
    if not sess:
        return {"ok": True, "logged_in": False, "id": sid}
    return {"ok": True, **_row(sid, sess.get("name"), sess.get("home"),
                               sess.get("kind"), sess)}


def save_session(sid, name, home, cookies, local_storage, source="manual", kind="multi"):
    """持久化一站会话。``cookies`` 为 cookie 字符串或 dict；``local_storage`` 为 dict。"""
    sid = _safe_id(sid)
    if not sid:
        raise ValueError("站点 id 无效")
    if isinstance(cookies, dict):
        cookie_map = {str(k): str(v) for k, v in cookies.items() if str(k)}
    else:
        cookie_map = normalize_cookies(cookies)
    if isinstance(local_storage, dict):
        storage = {str(k): str(v) for k, v in local_storage.items() if str(k)}
    else:
        storage = {}
    with _LOCK:
        data = _load()
        sess = data["sessions"].setdefault(sid, {})
        sess.update({
            "name": name or sid,
            "home": home or sess.get("home", ""),
            "kind": kind or sess.get("kind", "multi"),
            "cookies": cookie_map,
            "local_storage": storage,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
        })
        _save(data)
    return status(sid)


def save_from_webview(sid, name, home, cookie_header_str, local_storage, kind="multi"):
    """内嵌登录 WebView 回写：来源标记为 webview。"""
    return save_session(sid, name, home, cookie_header_str, local_storage,
                        source="webview", kind=kind)


def clear_session(sid):
    sid = _safe_id(sid)
    with _LOCK:
        data = _load()
        existed = data["sessions"].pop(sid, None) is not None
        _save(data)
    return {"ok": True, "cleared": existed, "id": sid}


def cookies_for(host):
    """供后续来源适配器接入：返回与 host 匹配站点的 Cookie 请求头。"""
    if not host:
        return ""
    for sess in _load()["sessions"].values():
        if _host(sess.get("home", "")) == host:
            return cookie_header(sess.get("cookies"))
    return ""


def probe(sid, proxy=""):
    """访问站点首页记录可达性 / HTTP 状态；不绕过任何访问控制，失败不清会话。"""
    sid = _safe_id(sid)
    data = _load()
    sess = data.get("sessions", {}).get(sid)
    if not sess:
        return {"ok": False, "error": "无会话"}
    home = sess.get("home")
    if not home:
        return {"ok": False, "error": "无站点地址"}
    try:
        import requests
        headers = {"User-Agent": UA, "Cookie": cookie_header(sess.get("cookies"))}
        proxies = {"http": proxy, "https": proxy} if proxy else None
        resp = requests.get(home, headers=headers, proxies=proxies,
                            timeout=(6, 15), allow_redirects=True)
        info = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "http": resp.status_code, "reachable": resp.status_code < 500}
        sess["probe"] = info
        with _LOCK:
            _save(data)
        return {"ok": True, "probe": info, "logged_in": bool(sess.get("cookies"))}
    except Exception as exc:  # noqa: BLE001
        info = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "error": str(exc)[:160], "reachable": False}
        sess["probe"] = info
        with _LOCK:
            _save(data)
        return {"ok": False, "probe": info, "error": str(exc)[:160]}
