# -*- coding: utf-8 -*-
"""站点登录会话本地持久化（5.0.0-alpha.15）。

口径（安全与边界）：
- 只在本机/私有目录持久化每站 cookie 与 localStorage 快照；**不记录密码**，不注入脚本窃取表单，
  不绕过验证码 / 付费墙 / DRM；不接成人站。
- 会话文件以 0600 受限权限、临时文件 + 原子替换写入；状态接口只返回 cookie/存储项数量与在线状态，
  **不回显任何凭据值**。
- 来源清单由 ``server.py`` 注入，模块自身不内置外站账号或凭据。
- 会话检测（``probe``）只访问站点首页记录可达性 / HTTP 状态，不据此绕过任何访问控制；
  仅允许公网 http/https，拒绝回环 / 内网 / 链路本地 / 保留地址与非 http(s) scheme。
- 容量上限：单站 cookie / localStorage 条目数、键值长度、全量序列化体积、会话总数均有限制，
  防止畸形 WebView 快照把会话文件撑爆。
"""
import ipaddress
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
FILE = ROOT / "site-login.json"
_LOCK = threading.Lock()

UA = "MangjuanSiteLogin/1.0"

# --- 容量与边界常量 ---
MAX_SESSIONS = 256
MAX_COOKIES_PER_SESSION = 128
MAX_STORAGE_KEYS = 128
MAX_KEY_LEN = 128
MAX_VALUE_LEN = 8192
MAX_TOTAL_BYTES = 256 * 1024
SESSION_TTL = 30 * 24 * 3600  # 秒；过期会话不再回灌 cookie

_BLOCKED_HOST_EXACT = {"localhost", "localhost.", "0.0.0.0", "::"}
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".lan")


# --------------------------------------------------------------------------- #
# 基础校验
# --------------------------------------------------------------------------- #
def _is_blocked_host(host):
    """回环 / 内网 / 链路本地 / 保留地址或本地域名判定。"""
    if not host:
        return True
    h = host.lower().rstrip(".")
    if h in _BLOCKED_HOST_EXACT:
        return True
    if h.endswith(_BLOCKED_HOST_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(h)
        if (ip.is_loopback or ip.is_private or ip.is_link_local
                or ip.is_reserved or ip.is_multicast):
            return True
    except ValueError:
        pass
    return False


def validate_url(url):
    """校验站点地址。

    返回 ``(ok, host, reason)``；仅允许公网 ``http`` / ``https``，拒绝回环、内网、
    链路本地、保留地址以及 ``file`` / ``javascript`` / ``ftp`` 等其他 scheme。
    """
    if not isinstance(url, str) or not url.strip():
        return False, "", "地址为空"
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        return False, "", "仅支持 http/https 地址"
    host = parts.hostname or ""
    if not host:
        return False, "", "缺少主机名"
    if _is_blocked_host(host):
        return False, "", "禁止回环/内网/保留地址"
    return True, host, ""


def _safe_id(value):
    return re.sub(r"[^A-Za-z0-9_.-]", "", str(value or ""))[:80]


def _host(url):
    try:
        return urlsplit(url).hostname or ""
    except Exception:
        return ""


def _scrub_text(text, cookie=False):
    """去掉控制字符与（cookie 值中）可注入分号/等号。"""
    text = str(text)
    text = "".join(ch for ch in text if ch not in "\r\n\t")
    if cookie:
        text = text.replace(";", "_").replace("=", "_")
    return text


def _sanitize_map(raw, max_items, cookie=False):
    """裁剪条目数 / 键值长度，丢弃空名空值与含控制字符的项。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, v in list(raw.items())[:max_items]:
        key = _scrub_text(k)[:MAX_KEY_LEN]
        value = _scrub_text(v, cookie=cookie)[:MAX_VALUE_LEN]
        if not key or not value:
            continue
        out[key] = value
    return out


# --------------------------------------------------------------------------- #
# 持久化（原子写 + 0600 + 损坏恢复）
# --------------------------------------------------------------------------- #
def _load():
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return {"sessions": {}}
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        return {"sessions": {}}
    sessions = {}
    for sid, sess in data["sessions"].items():
        if isinstance(sid, str) and isinstance(sess, dict):
            sessions[sid] = sess
    return {"sessions": sessions}


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if len(payload.encode("utf-8")) > MAX_TOTAL_BYTES:
        raise ValueError("会话数据超出容量上限")
    fd, tmp = tempfile.mkstemp(prefix="site-login.", suffix=".tmp",
                               dir=str(FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, FILE)
        try:
            os.chmod(FILE, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- #
# Cookie / 存储规范化
# --------------------------------------------------------------------------- #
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
        out[_scrub_text(name)] = _scrub_text(value, cookie=True)
    return out


def cookie_header(raw):
    """规范化后的 Cookie 请求头（name=value; …）；接受字符串或 dict。"""
    if isinstance(raw, dict):
        cookies = {str(k): str(v) for k, v in raw.items() if str(k)}
    else:
        cookies = normalize_cookies(raw)
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _expired(sess):
    ts = sess.get("updated_at_epoch")
    if not isinstance(ts, (int, float)):
        return False
    return (time.time() - ts) > SESSION_TTL


# --------------------------------------------------------------------------- #
# 状态 / 清单（脱敏，不含 cookie/存储值）
# --------------------------------------------------------------------------- #
def _row(sid, name, home, kind, sess):
    has = bool(sess)
    cookies = sess.get("cookies") if has else {}
    storage = sess.get("local_storage") if has else {}
    expired = has and _expired(sess)
    return {
        "id": sid,
        "name": name or sid,
        "home": home or "",
        "kind": kind or "multi",
        "logged_in": has and bool(cookies) and not expired,
        "expired": expired,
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
        return {"ok": True, "logged_in": False, "expired": False, "id": sid}
    return {"ok": True, **_row(sid, sess.get("name"), sess.get("home"),
                               sess.get("kind"), sess)}


# --------------------------------------------------------------------------- #
# 写操作
# --------------------------------------------------------------------------- #
def save_session(sid, name, home, cookies, local_storage,
                  source="manual", kind="multi"):
    """持久化一站会话。``cookies`` 为 cookie 字符串或 dict；``local_storage`` 为 dict。"""
    sid = _safe_id(sid)
    if not sid:
        raise ValueError("站点 id 无效")
    ok, _host, reason = validate_url(home)
    if not ok:
        raise ValueError(f"站点地址无效：{reason}")
    if isinstance(cookies, dict):
        cookie_map = _sanitize_map(cookies, MAX_COOKIES_PER_SESSION, cookie=True)
    else:
        cookie_map = _sanitize_map(normalize_cookies(cookies),
                                   MAX_COOKIES_PER_SESSION, cookie=True)
    storage = _sanitize_map(local_storage, MAX_STORAGE_KEYS)
    with _LOCK:
        data = _load()
        if sid not in data["sessions"] and len(data["sessions"]) >= MAX_SESSIONS:
            raise ValueError("会话数量超出上限，请先退出部分站点")
        sess = data["sessions"].setdefault(sid, {})
        sess.update({
            "name": name or sid,
            "home": home,
            "kind": kind or sess.get("kind", "multi"),
            "cookies": cookie_map,
            "local_storage": storage,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at_epoch": time.time(),
            "source": source,
        })
        _save(data)
    return status(sid)


def save_from_webview(sid, name, home, cookie_header_str, local_storage,
                      kind="multi"):
    """内嵌登录 WebView 回写：来源标记为 webview。"""
    return save_session(sid, name, home, cookie_header_str, local_storage,
                        source="webview", kind=kind)


def clear_session(sid):
    """退出某站会话；重复退出幂等（第二次 cleared=False，ok=True）。"""
    sid = _safe_id(sid)
    with _LOCK:
        data = _load()
        existed = data["sessions"].pop(sid, None) is not None
        _save(data)
    return {"ok": True, "cleared": existed, "id": sid}


def clear_expired():
    """清理所有已过期会话；返回清理数量。"""
    with _LOCK:
        data = _load()
        removed = 0
        for sid in [s for s, sess in data["sessions"].items() if _expired(sess)]:
            data["sessions"].pop(sid, None)
            removed += 1
        if removed:
            _save(data)
    return {"ok": True, "removed": removed}


# --------------------------------------------------------------------------- #
# 适配器接入
# --------------------------------------------------------------------------- #
def cookies_for(host):
    """供后续来源适配器接入：返回与 host 匹配且未过期站点的 Cookie 请求头。"""
    if not isinstance(host, str) or not host.strip():
        return ""
    host = host.strip().lower()
    if _is_blocked_host(host):
        return ""
    with _LOCK:
        data = _load()
    for sess in data["sessions"].values():
        if _expired(sess):
            continue
        ok, sess_host, _ = validate_url(sess.get("home", ""))
        if ok and sess_host.lower() == host:
            return cookie_header(sess.get("cookies"))
    return ""


def probe(sid, proxy=""):
    """访问站点首页记录可达性 / HTTP 状态；不绕过任何访问控制，失败不清会话。"""
    sid = _safe_id(sid)
    with _LOCK:
        data = _load()
        sess = data.get("sessions", {}).get(sid)
        if not sess:
            return {"ok": False, "error": "无会话"}
        home = sess.get("home")
        ok, _h, reason = validate_url(home)
        if not ok:
            info = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "error": f"站点地址无效：{reason}", "reachable": False}
            sess["probe"] = info
            _save(data)
            return {"ok": False, "probe": info, "error": info["error"]}
    try:
        import requests
        headers = {"User-Agent": UA,
                   "Cookie": cookie_header(sess.get("cookies"))}
        proxies = {"http": proxy, "https": proxy} if proxy else None
        resp = requests.get(home, headers=headers, proxies=proxies,
                            timeout=(6, 15), allow_redirects=True)
        info = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "http": resp.status_code, "reachable": resp.status_code < 500}
        with _LOCK:
            fresh = _load()
            fresh_sess = fresh["sessions"].setdefault(sid, {})
            fresh_sess["probe"] = info
            _save(fresh)
        return {"ok": True, "probe": info, "logged_in": bool(fresh_sess.get("cookies"))}
    except Exception as exc:  # noqa: BLE001
        info = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "error": str(exc)[:160], "reachable": False}
        with _LOCK:
            fresh = _load()
            fresh_sess = fresh["sessions"].setdefault(sid, {})
            fresh_sess["probe"] = info
            _save(fresh)
        return {"ok": False, "probe": info, "error": str(exc)[:160]}
