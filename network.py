"""网络出口：直连 / 本机代理 / 局域网代理，以及连通性体检。

为什么需要这一层：大量境外漫画站从国内直连会超时，但本机常驻的代理
（Clash / v2ray 之类，默认 7897 / 7890 等端口）却能通。统一在这里决定
"这次请求走不走代理"，其余模块只需要拿 `proxies()` 的返回值。

手机端没有 127.0.0.1 上的代理，所以默认只探测局域网地址；设置页可填
`http://192.168.x.x:7897`（代理软件开 allow-lan 即可）。
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import urlsplit

import requests

import settings

# 本机代理的常见端口，按命中概率排
LOCAL_PORTS = (7897, 7890, 7891, 10809, 10808, 1080, 2080, 8080, 8889)
PROBE_HOST = "https://api.github.com/rate_limit"
CACHE_SECONDS = 60

_LOCK = Lock()
_CACHE = {"at": 0.0, "proxy": "", "probe": None}


_CRED_RE = re.compile(r"(?i)((?:https?|socks5h?)://)([^/@\s]+:[^/@\s]+@)")
MODES = {"auto", "direct", "system", "http", "socks5"}
_MASK_CHARS = set("•*·○◦●※✱xX　")


def redact(text):
    """3.12.0：任何返回前端/日志/诊断的文本都不能带代理账密。"""
    return _CRED_RE.sub(r"\1***@", str(text or ""))


def _is_mask_placeholder(raw, current: str = "") -> bool:
    """提交值为空/脱敏串/纯掩码占位时，按“未填新代理”处理，回退本机已存代理。"""
    value = str(raw or "").strip()
    if not value:
        return True
    if "***@" in value:
        return True
    if current and value == redact(current):
        return True
    return all(ch in _MASK_CHARS for ch in value)


def normalize_proxy(value, mode=""):
    value = str(value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        scheme = "socks5h" if str(mode).lower() == "socks5" else "http"
        value = f"{scheme}://{value}"
    if value.lower().startswith("socks5://"):
        value = "socks5h://" + value.split("://", 1)[1]
    if value.lower().startswith("http://127.0.0.1:10808"):
        value = "socks5h" + value[len("http"):]
    return _proxy_url(value)


def _proxy_url(value):
    """requests 的 SOCKS 支持需要 socks5h 才能把 DNS 也交给代理解析。"""
    value = str(value or "").strip()
    if value.lower().startswith("socks5://"):
        return "socks5h://" + value.split("://", 1)[1]
    return value


def _proxy_kw(proxy):
    value = _proxy_url(proxy)
    return {"proxies": {"http": value, "https": value}} if value else {}


def _session(proxy=""):
    """3.12.0：显式控制代理。直连必须 trust_env=False，否则 Windows 系统代理会被
    requests 自动带上，导致“直连”和“代理”测出的其实是同一条线路。"""
    session = requests.Session()
    session.trust_env = False
    value = _proxy_url(proxy)
    if value:
        session.proxies.update({"http": value, "https": value})
    return session


def _proxy_alive(proxy):
    """loopback 代理先看端口；端口已关就别让每条请求先撞一次 ConnectTimeout。"""
    try:
        host = (urlsplit(proxy).hostname or "").lower()
        port = urlsplit(proxy).port
    except ValueError:
        return False
    if host in {"127.0.0.1", "localhost", "::1"} and port:
        return _port_open(host, port)
    return True


def _port_open(host, port, timeout=0.35):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _windows_listener_ports():
    """只返回由 Clash/V2Ray/Xray/sing-box 等代理进程监听的本地端口。

    3.9.12：固定端口扫不到时，V2RayN/Clash Verge 可能改到 20801、7899
    或随机端口。用 netstat + tasklist 找代理进程，避免盲目扫 65535 个口。
    """
    if os.name != "nt":
        return []
    try:
        netstat = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                                 text=True, timeout=3.5, encoding="oem", errors="ignore")
        tasks = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                               text=True, timeout=3.5, encoding="oem", errors="ignore")
    except (OSError, subprocess.SubprocessError):
        return []
    names = {}
    for line in tasks.stdout.splitlines():
        match = re.match(r'"([^"]+)","(\d+)"', line.strip())
        if match:
            names[int(match[2])] = match[1].lower()
    keywords = ("clash", "v2ray", "xray", "sing-box", "singbox", "mihomo", "verge",
                "nekoray", "nekobox", "shadow", "ssr", "trojan", "proxy", "warp")
    ports = []
    for line in netstat.stdout.splitlines():
        if "LISTENING" not in line:
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        local, pid = parts[1], parts[-1]
        if not pid.isdigit() or int(pid) not in names:
            continue
        if any(word in names[int(pid)] for word in keywords):
            match = re.search(r":(\d+)$", local)
            if match:
                ports.append(int(match[1]))
    return sorted(set(port for port in ports if 0 < port < 65536))


def _windows_system_proxy():
    """读取 Windows 系统代理（V2RayN/Clash 的“系统代理”模式）。

    V2RayN 的 TUN 模式没有本地监听端口，但“系统代理”模式会把
    HKCU\\...\\Internet Settings\\ProxyServer 改成 127.0.0.1:xxxx。
    只读注册表，不修改用户设置；只接受 loopback，避免把公司代理误当节点。
    """
    if os.name != "nt":
        return ""
    try:
        import winreg  # noqa: PLC0415
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            enabled = int(winreg.QueryValueEx(key, "ProxyEnable")[0] or 0)
            server = str(winreg.QueryValueEx(key, "ProxyServer")[0] or "").strip()
        finally:
            winreg.CloseKey(key)
    except (OSError, ValueError, TypeError):
        return ""
    if not enabled or not server:
        return ""
    # 可能是 "host:port" 或 "http=host:port;https=host:port" 或带协议前缀。
    for item in re.split(r"[;,]", server):
        item = item.split("=", 1)[-1].strip()
        if not item:
            continue
        try:
            value = item if "://" in item else "http://" + item
            parts = urlsplit(value)
            host = (parts.hostname or "").lower()
            port = parts.port
        except ValueError:
            continue
        if host in {"127.0.0.1", "localhost", "::1"} and port:
            return f"http://127.0.0.1:{port}"
    return ""


def _windows_tunnel_adapters():
    """Windows 上 TUN/Wintun/WireGuard/VPN 网卡名，用于识别“无端口但已接管流量”。"""
    if os.name != "nt":
        return []
    try:
        output = subprocess.run(["ipconfig"], capture_output=True, text=True,
                                timeout=4, encoding="oem", errors="ignore").stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    keywords = ("tun", "wintun", "wireguard", "tailscale", "v2ray", "clash",
                "openvpn", "tap-windows", "vpn")
    for line in output.splitlines():
        text = line.strip()
        if not text or ":" not in text:
            continue
        name = text.split(":", 1)[0].strip().lower()
        if any(word in name for word in keywords):
            found.append(text[:120])
    return sorted(set(found))


def proxy_candidates():
    """本机代理候选端口：常见端口 + 环境变量 + 系统代理 + 监听进程。"""
    ports = list(LOCAL_PORTS)
    env = (os.environ.get("MANGJUAN_PROXY") or os.environ.get("HTTPS_PROXY")
           or os.environ.get("ALL_PROXY") or "")
    if env:
        try:
            value = env if "://" in env else "http://" + env
            port = urlsplit(value.replace("socks5h://", "socks5://")).port
            if port:
                ports.insert(0, int(port))
        except ValueError:
            pass
    system = _windows_system_proxy()
    if system:
        try:
            ports.insert(0, int(urlsplit(system).port))
        except ValueError:
            pass
    ports.extend(_windows_listener_ports())
    return list(dict.fromkeys(port for port in ports if 0 < port < 65536))


def _proxy_works(proxy, timeout=5.0):
    """3.10.0：端口开着不等于代理 —— 必须真发一次请求验证。

    线上案例：本机 8080 上跑着 steamwebhelper，旧 discover() 只看端口打开
    就把它当 HTTP 代理，结果所有来源都变成 ProxyError / 连接超时。
    代理节点可能较慢（实测 github 10s），先试 204 轻量地址，再试 PROBE_HOST。
    """
    kw = _proxy_kw(proxy)
    for url, limit in (("http://www.gstatic.com/generate_204", min(timeout, 4.0)),
                       ("https://www.gstatic.com/generate_204", min(timeout, 4.0)),
                       (PROBE_HOST, timeout * 2)):
        try:
            response = requests.get(url, timeout=limit,
                                    headers={"User-Agent": "MangjuanNet/1.0"}, **kw)
            if response.status_code < 500:
                return True
        except requests.RequestException:
            continue
    return False


def discover():
    """扫本机 loopback 上的代理端口；按端口识别 HTTP / SOCKS，而不是一律写 http。

    3.10.0：候选端口按「环境变量/系统代理 → 代理进程监听端口 → 常见端口」排序，
    每个端口都要过一次真实请求验证，验证不过的端口直接跳过。
    """
    candidates = proxy_candidates()
    # 代理进程监听的端口优先于固定常见端口（避免 8080 这类被别的程序占用的端口插队）
    process_ports = set(_windows_listener_ports())
    ordered = ([p for p in candidates if p in process_ports]
               + [p for p in candidates if p not in process_ports])
    for port in ordered:
        if not _port_open("127.0.0.1", port):
            continue
        scheme = "socks5h" if port in (10808, 1080, 2080) else "http"
        proxy = f"{scheme}://127.0.0.1:{port}"
        if _proxy_works(proxy):
            return proxy
    return ""


def configured():
    block = settings.load().get("network") or {}
    return str(block.get("proxy") or "").strip()


def _system_proxy():
    env = os.environ.get("MANGJUAN_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("ALL_PROXY")
    value = normalize_proxy(env) if env else _windows_system_proxy()
    return normalize_proxy(value) if value else ""


def resolve(force=False):
    """当前应使用的代理；空串表示直连。

    3.12.0：支持直连 / 系统代理 / HTTP / SOCKS5 / 自动发现五种模式。
    自动发现只能作为建议，并且每个候选都要发真实请求验证（discover）。
    """
    with _LOCK:
        now = time.time()
        if not force and now - _CACHE["at"] < CACHE_SECONDS:
            return _CACHE["proxy"]
    block = settings.load().get("network") or {}
    mode = str(block.get("mode") or "auto").lower()
    if mode == "direct":
        proxy = ""
    elif mode == "system":
        proxy = _system_proxy()
        if proxy and not _proxy_alive(proxy):
            proxy = ""
        if proxy and not _proxy_works(proxy):
            proxy = ""
    elif mode in ("http", "socks5"):
        proxy = normalize_proxy(block.get("proxy") or "", mode)
        if proxy and not _proxy_alive(proxy):
            proxy = ""
    else:
        configured_proxy = normalize_proxy(block.get("proxy") or "", "")
        if configured_proxy:
            proxy = configured_proxy
        elif block.get("auto", True):
            proxy = _system_proxy() or discover()
        else:
            proxy = ""
    if proxy and not _proxy_alive(proxy):
        proxy = ""
    proxy = _proxy_url(proxy)
    with _LOCK:
        _CACHE.update(at=time.time(), proxy=proxy)
    return proxy


def auto_suggestions(limit=8):
    """自动发现结果只作为建议返回：每个候选必须真实请求验证通过。"""
    found = []
    for port in proxy_candidates()[:limit]:
        if not _port_open("127.0.0.1", port):
            continue
        scheme = "socks5h" if port in (10808, 1080, 2080) else "http"
        proxy = f"{scheme}://127.0.0.1:{port}"
        if _proxy_works(proxy):
            pg = probe(proxy, timeout=6)
            found.append({"proxy": redact(proxy), "port": port, "scheme": scheme,
                          "verified": bool(pg.get("ok")), "ms": pg.get("ms", 0),
                          "status": pg.get("status", 0), "error": redact(pg.get("error", ""))})
    return {"candidates": found, "recommended": found[0]["proxy"] if found else "",
            "note": "自动发现只做建议，点击应用后才会保存；每个候选都经过真实请求验证。"}


def configure(payload):
    """保存网络模式并真实验证（HTTP/SOCKS5/系统代理都必须通过一次请求）。"""
    if not isinstance(payload, dict):
        raise ValueError("网络配置格式错误")
    current = settings.load().get("network") or {}
    mode = str(payload.get("mode") or current.get("mode") or "auto").strip().lower()
    if mode not in MODES:
        raise ValueError("代理模式只能是 直连/系统代理/HTTP/SOCKS5/自动")
    raw_proxy = payload.get("proxy") if "proxy" in payload else current.get("proxy") or ""
    if _is_mask_placeholder(raw_proxy, str(current.get("proxy") or "")):
        # 前端回传空/掩码/占位串表示“不改代理”，回退本机已存代理，不拿掩码去验证。
        raw_proxy = str(current.get("proxy") or "").strip()
    else:
        raw_proxy = str(raw_proxy or "").strip()
    auto = bool(payload.get("auto", mode == "auto"))
    verified = None
    stored_proxy = normalize_proxy(raw_proxy, mode if mode in ("http", "socks5") else "")
    if mode == "direct":
        proxy = ""
        auto = False
    elif mode == "system":
        proxy = ""
        candidate = _system_proxy()
        if not candidate:
            raise ValueError("没有检测到系统代理或代理环境变量")
        verified = probe(candidate, timeout=10)
        if not verified.get("ok"):
            raise ValueError("系统代理真实请求验证失败：" + (verified.get("error") or "出口不通"))
    elif mode in ("http", "socks5"):
        proxy = normalize_proxy(raw_proxy, mode)
        if not proxy or not re.match(r"^(?:https?|socks5h?)://[^\s/]+$", proxy, re.I):
            raise ValueError("请填写有效的代理地址，例如 http://127.0.0.1:7897 或 socks5://127.0.0.1:10808")
        verified = probe(proxy, timeout=10)
        if not verified.get("ok"):
            raise ValueError("代理真实请求验证失败：" + (verified.get("error") or "出口不通"))
        stored_proxy = proxy
        auto = False
    else:
        mode = "auto"
        proxy = normalize_proxy(raw_proxy, "")
        if proxy:
            verified = probe(proxy, timeout=10)
            if not verified.get("ok"):
                raise ValueError("代理真实请求验证失败：" + (verified.get("error") or "出口不通"))
            stored_proxy = proxy
        elif auto:
            suggestion = auto_suggestions(limit=6)
            if suggestion["recommended"]:
                proxy = suggestion["recommended"]
                verified = probe(proxy, timeout=10)
                stored_proxy = proxy
                auto = True
    settings.save({"network": {"mode": mode, "proxy": stored_proxy, "auto": auto}})
    invalidate()
    result = status()
    result.update({"ok": True, "mode": mode, "verified": verified})
    return result


def proxies(force=False):
    """给 requests 用的 proxies 参数；直连时返回 None。"""
    value = resolve(force)
    return {"http": value, "https": value} if value else None


def invalidate():
    with _LOCK:
        _CACHE.update(at=0.0, proxy="", probe=None)


def probe(proxy="", timeout=10):
    """测一次出口是否真的通，返回 {ok, ms, proxy, status, error, via_socks}。

    3.10.0：先试 204 轻量地址（很多节点连 github 要 10s，4s 超时会误判成不通），
    再退回 PROBE_HOST。状态码 200/204 都算通。
    3.12.0：返回的 proxy/error 一律脱敏，代理账密不会出现在诊断或界面。
    """
    public_proxy = redact(proxy) if proxy else "直连"
    started = time.monotonic()
    last_error = ""
    session = _session(proxy)
    try:
        for url, limit in (("https://www.gstatic.com/generate_204", min(timeout, 6.0)),
                           (PROBE_HOST, timeout)):
            try:
                response = session.get(url, timeout=limit,
                                       headers={"User-Agent": "MangjuanNet/1.0"})
                if response.status_code in (200, 204):
                    return {"ok": True, "ms": int((time.monotonic() - started) * 1000),
                            "proxy": public_proxy, "status": response.status_code, "error": "",
                            "via_socks": proxy.lower().startswith("socks")}
                last_error = f"HTTP {response.status_code}"
            except requests.RequestException as exc:
                last_error = redact(type(exc).__name__ + ": " + str(exc))[:160]
    finally:
        session.close()
    return {"ok": False, "ms": int((time.monotonic() - started) * 1000),
            "proxy": public_proxy, "status": 0, "error": last_error,
            "via_socks": proxy.lower().startswith("socks")}


def status():
    """设置页展示用的整体状态：当前出口 + 直连/代理各测一次。"""
    block = settings.load().get("network") or {}
    proxy = resolve(force=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        current = pool.submit(probe, proxy)
        direct = pool.submit(probe, "")
        current, direct = current.result(), direct.result()
    with _LOCK:
        _CACHE["probe"] = current
    return {"proxy": redact(proxy), "mode": str(block.get("mode") or "auto"),
            "configured_proxy": redact(str(block.get("proxy") or "")),
            "auto": bool(block.get("auto", True)),
            "current": current, "direct": direct}


def test(name, url, timeout=10):
    """单点连通性测试（设置页"测试站点"用）。"""
    proxy = resolve(force=True)
    via = redact(proxy) if proxy else "直连"
    started = time.monotonic()
    session = _session(proxy)
    try:
        response = session.get(url, timeout=timeout, headers={"User-Agent": "MangjuanNet/1.0"})
        return {"name": name, "ok": response.status_code < 400, "ms": int((time.monotonic() - started) * 1000),
                "status": response.status_code, "via": via}
    except requests.RequestException as exc:
        return {"name": name, "ok": False, "ms": int((time.monotonic() - started) * 1000),
                "status": 0, "via": via, "error": redact(type(exc).__name__ + ": " + str(exc))[:160]}
    finally:
        session.close()

# ---- V2Ray / 出口体检：只做诊断和建议，不尝试控制 VPN ----
V2RAY_PORTS = (10808, 10809, 1080, 7890, 7891, 7897, 2080)
DIAGNOSTIC_SITES = (
    ("MangaDex", "https://api.mangadex.org/manga?limit=1", ("US", "EU")),
    ("NAVER Webtoon", "https://comic.naver.com/index", ("KR", "JP")),
    ("KakaoPage", "https://page.kakao.com/", ("KR",)),
    ("BookWalker", "https://bookwalker.jp/", ("JP",)),
    ("KADOKAWA", "https://www.kadokawa.co.jp/", ("JP",)),
    ("Webnovel", "https://www.webnovel.com/", ("US", "SG")),
    ("MangaKakalot", "https://mangakakalot.com/", ("US", "SEA")),
    ("Bilibili Manga", "https://manga.bilibili.com/", ("CN",)),
)
REGION_NAMES = {"JP": "日本", "KR": "韩国", "US": "美国", "EU": "欧洲", "SG": "新加坡",
                "SEA": "东南亚", "CN": "中国大陆", "HK": "香港", "TW": "台湾"}
REGION_HINTS = {"JP": "日区节点", "KR": "韩区节点", "US": "美区节点", "EU": "欧洲节点",
                "SG": "新加坡节点", "SEA": "东南亚节点", "CN": "国内直连", "HK": "香港节点", "TW": "台湾节点"}

_HOST_REGION_HINTS = (
    ("kakao", "KR"), ("naver", "KR"), ("bomtoon", "KR"), ("lezhin", "KR"), ("ridibooks", "KR"),
    ("bookwalker", "JP"), ("kadokawa", "JP"), ("gangan", "JP"), ("shonenmagazine", "JP"),
    ("shinchosha", "JP"), ("square-enix", "JP"), ("over-lap", "JP"), ("kakuyomu", "JP"),
    ("syosetu", "JP"), ("nicovideo", "JP"), ("pixiv", "JP"), ("linovel", "JP"),
    ("webtoons", "KR"), ("wattpad", "US"), ("tapas", "US"), ("mangadex", "EU"),
    ("webnovel", "US"), ("globalcomix", "US"), ("imagecomics", "US"),
    ("bilibili", "CN"), ("qq.com", "CN"), ("dm5", "CN"), ("manhuagui", "CN"), ("manhuaren", "CN"),
    ("baozimh", "CN"), ("manwa", "CN"), ("jisu", "CN"), ("sfacg", "CN"), ("linovelib", "CN"),
)


def _region_for(source="", link="", lang=""):
    host = (urlsplit(link).hostname or "").lower() if link else ""
    key = (source or "").lower()
    for needle, region in _HOST_REGION_HINTS:
        if needle in key or needle in host:
            return [region]
    if host.endswith(".jp"):
        return ["JP"]
    if host.endswith(".kr"):
        return ["KR"]
    if host.endswith(".cn"):
        return ["CN"]
    if host.endswith(".tw"):
        return ["TW"]
    if host.endswith(".hk"):
        return ["HK"]
    by_lang = {"ja": ["JP"], "ko": ["KR"], "zh": ["CN"], "hant": ["TW"], "en": ["US", "EU"],
               "es": ["EU", "US"], "fr": ["EU"], "de": ["EU"], "it": ["EU"], "ru": ["EU"],
               "pt": ["EU", "US"], "id": ["SEA"], "th": ["SEA"], "vi": ["SEA"]}
    return by_lang.get(lang, ["US", "EU"])


def source_region_hint(source, link, lang):
    """按来源域名/语种推断地区，用于设置页和来源详情。"""
    regions = _region_for(source, link, lang)
    return {"regions": regions, "labels": [REGION_NAMES.get(code, code) for code in regions],
            "hint": " / ".join(REGION_HINTS.get(code, code + "节点") for code in regions)}


def scan_v2ray(force=False):
    """扫描本地 V2Ray / Clash 入口，并做真实出站测试（不只判断端口 open）。

    3.9.12 的真实联动分两种情况：
    - Android：V2RayNG 用 VpnService 接管全机流量，没有本地端口。读系统
      VPN 状态，直连出口其实就是 VPN 出口，不能再显示“未检测”。
    - 桌面：端口不固定，先按代理进程找监听口，再对 HTTP/SOCKS 做真实出口测试。
    """
    vpn = {}
    try:
        import webview_bridge  # noqa: PLC0415
        if webview_bridge.available():
            vpn = webview_bridge.vpn_status()
    except Exception:  # noqa: BLE001
        vpn = {}
    direct = egress("")
    ports = [port for port in proxy_candidates() if _port_open("127.0.0.1", port)]
    system_proxy = _windows_system_proxy()
    tunnel_adapters = _windows_tunnel_adapters()

    def check(port):
        primary = "socks5h" if port in (10808, 1080, 2080) else "http"
        candidates = [primary]
        # 10808/10809 常被 V2RayN 同时开成 mixed 入口；端口 open 不等于协议正确。
        if primary == "socks5h":
            candidates.append("http")
        item = {"port": port, "scheme": primary, "proxy": redact(f"{primary}://127.0.0.1:{port}"),
                "open": True, "probe": None, "egress": None, "reachable": False,
                "mode": "port", "vpn": False}
        for scheme in candidates:
            candidate = f"{scheme}://127.0.0.1:{port}"
            probe_result = probe(candidate, timeout=10)
            egress_result = egress(candidate, timeout=8)
            if probe_result.get("ok") or egress_result.get("ok"):
                item.update(scheme=scheme, proxy=redact(candidate), probe=probe_result,
                            egress=egress_result, reachable=True)
                break
            if scheme == primary:
                item["probe"] = probe_result
                item["egress"] = egress_result
        item["country"] = (item.get("egress") or {}).get("country", "")
        item["latency_ms"] = (item.get("probe") or {}).get("ms") or (item.get("egress") or {}).get("ms", 0)
        return item

    if ports:
        with ThreadPoolExecutor(max_workers=min(8, len(ports))) as pool:
            found = list(pool.map(check, ports))
        found.sort(key=lambda row: (not row.get("reachable"), row.get("latency_ms") or 9999))
    else:
        found = []

    active_vpn = bool(vpn.get("active"))
    # 桌面 TUN/Wintun/系统代理模式没有本地监听端口，但流量已经被节点接管。
    # 以前只扫端口，用户会看到“未发现本地端口”，误以为 V2Ray 没联动。
    tunnel_active = bool(not active_vpn and tunnel_adapters
                         and not any(row.get("reachable") and row.get("port", 0) > 0
                                     for row in found))
    if active_vpn:
        found.insert(0, {
            "port": 0, "scheme": "vpn", "proxy": "系统 VPN", "open": True,
            "reachable": bool(direct.get("ok")), "probe": None, "egress": direct,
            "mode": "vpn", "vpn": True, "country": direct.get("country", ""),
            "latency_ms": direct.get("ms", 0), "transport": vpn.get("transport", ""),
            "interface": vpn.get("interface", ""),
        })
    elif tunnel_active:
        found.insert(0, {
            "port": 0, "scheme": "tun",
            "proxy": redact(system_proxy) or "系统 TUN", "open": True,
            "reachable": bool(direct.get("ok")), "probe": None, "egress": direct,
            "mode": "tun", "vpn": False, "country": direct.get("country", ""),
            "latency_ms": direct.get("ms", 0), "transport": "tun",
            "interface": (tunnel_adapters[0] if tunnel_adapters else redact(system_proxy)),
        })

    reachable = sum(1 for row in found if row.get("reachable"))
    if active_vpn:
        mode, message = "vpn", "已检测到系统 VPN，出口流量由 V2RayNG/Clash 接管"
    elif tunnel_active:
        mode, message = "tun", "已检测到系统 TUN/系统代理，直连出口就是节点出口"
    elif reachable:
        mode, message = "port", "已连接本机代理端口"
    else:
        mode, message = "direct", "未发现本机代理端口，当前直连"
    return {"found": found, "count": len(found), "reachable": reachable,
            "direct": direct, "vpn": vpn, "mode": mode, "message": message,
            "system_proxy": redact(system_proxy), "tunnel_adapters": tunnel_adapters,
            "checked": "系统 VPN + Windows 系统代理 + TUN 网卡 + 代理进程端口 + 真实出口 IP/国家 + 延迟"}


def egress(proxy="", timeout=6):
    """读取当前出口的 IP / 国家；手机开 VPN 时也算直连出口。"""
    session = _session(proxy)
    started = time.monotonic()
    providers = (
        ("https://ifconfig.co/json", "country_iso", "country"),
        ("https://ipinfo.io/json", "country", "region"),
    )
    last_error = "unknown"
    try:
        for url, country_key, region_key in providers:
            try:
                response = session.get(url, timeout=timeout, headers={"User-Agent": "MangjuanNet/1.0"})
                payload = response.json()
                return {"ok": True, "ip": payload.get("ip") or "",
                        "country": (payload.get(country_key) or "").upper(),
                        "region": payload.get(region_key) or "", "city": payload.get("city") or "",
                        "ms": int((time.monotonic() - started) * 1000),
                        "via": redact(proxy) if proxy else "直连"}
            except (requests.RequestException, ValueError, TypeError) as exc:
                last_error = redact(type(exc).__name__ + ": " + str(exc))[:120]
        try:
            response = session.get("https://api.ipify.org", params={"format": "json"}, timeout=timeout,
                                   headers={"User-Agent": "MangjuanNet/1.0"})
            ip = response.json().get("ip") or ""
            country = region = city = ""
            try:
                # ipify 只给 IP；再用轻量 GeoIP 补国家/城市，VPN 模式下也能看出实际出口。
                geo_session = _session("")
                geo = geo_session.get(f"http://ip-api.com/json/{ip}",
                                      params={"fields": "status,country,countryCode,regionName,city,isp"},
                                      timeout=min(timeout, 4), headers={"User-Agent": "MangjuanNet/1.0"})
                geo_session.close()
                payload = geo.json()
                if payload.get("status") == "success":
                    country = (payload.get("countryCode") or "").upper()
                    region = payload.get("regionName") or ""
                    city = payload.get("city") or ""
            except (requests.RequestException, ValueError, TypeError):
                pass
            return {"ok": True, "ip": ip, "country": country, "region": region, "city": city,
                    "ms": int((time.monotonic() - started) * 1000),
                    "via": redact(proxy) if proxy else "直连"}
        except (requests.RequestException, ValueError, TypeError) as exc:
            last_error = redact(type(exc).__name__ + ": " + str(exc))[:120]
    finally:
        session.close()
    return {"ok": False, "ip": "", "country": "", "region": "", "city": "",
            "ms": int((time.monotonic() - started) * 1000),
            "via": redact(proxy) if proxy else "直连", "error": last_error}


def _timing_direct(url, timeout=5):
    """3.12.0：直连时单独量 DNS / TCP / TLS 耗时（毫秒），失败也不抛异常。"""
    import ssl  # noqa: PLC0415
    result = {"dns_ms": None, "tcp_ms": None, "tls_ms": None}
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        https = parts.scheme == "https"
        port = parts.port or (443 if https else 80)
        started = time.monotonic()
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        result["dns_ms"] = int((time.monotonic() - started) * 1000)
        started = time.monotonic()
        raw = socket.create_connection((host, port), timeout=timeout)
        result["tcp_ms"] = int((time.monotonic() - started) * 1000)
        try:
            if https:
                started = time.monotonic()
                context = ssl.create_default_context()
                with context.wrap_socket(raw, server_hostname=host):
                    result["tls_ms"] = int((time.monotonic() - started) * 1000)
        except (ssl.SSLError, OSError):
            pass
        finally:
            try:
                raw.close()
            except OSError:
                pass
    except OSError:
        pass
    return result


def _cdn_of(headers):
    text = " ".join(str(headers.get(key) or "") for key in (
        "server", "via", "x-cache", "x-served-by", "cf-ray", "cf-cache-status",
        "x-amz-cf-pop", "x-vercel-id", "x-fastly-request-id")).lower()
    for name, needle in (("Cloudflare", "cloudflare"), ("Fastly", "fastly"), ("Akamai", "akamai"),
                         ("CloudFront", "cloudfront"), ("Vercel", "vercel"), ("CloudFront", "x-amz-cf")):
        if needle in text:
            return name
    return ""


_CF_COLO = {"HKG": "HK", "NRT": "JP", "KIX": "JP", "FUK": "JP", "LAX": "US", "SJC": "US",
            "DFW": "US", "IAD": "US", "SEA": "US", "SIN": "SG", "EWR": "US"}


def _suggest_region(url, headers, regions, via_country="", direct=False):
    """结合响应头/CF 机房/节点出口给出 JP/US/HK/SG 地区建议。"""
    cf = str(headers.get("cf-ray") or "")
    match = re.search(r"-([A-Z]{3})$", cf.strip())
    if match and match.group(1) in _CF_COLO:
        code = _CF_COLO[match.group(1)]
        return {"code": code, "label": REGION_NAMES.get(code, code),
                "hint": REGION_HINTS.get(code, code + "节点"),
                "basis": f"响应头 cf-ray 机房 {match.group(1)}"}
    node_country = str(via_country or "").upper()
    if node_country in {"JP", "US", "HK", "SG"}:
        return {"code": node_country, "label": REGION_NAMES.get(node_country, node_country),
                "hint": REGION_HINTS.get(node_country, node_country + "节点"),
                "basis": f"实测节点出口 {node_country}"}
    mapped = {"JP": "JP", "KR": "JP", "US": "US", "EU": "US", "SG": "SG",
              "SEA": "SG", "HK": "HK", "TW": "HK", "CN": "HK"}
    for code in list(regions or []):
        if code in mapped:
            target = mapped[code]
            return {"code": target, "label": REGION_NAMES.get(target, target),
                    "hint": REGION_HINTS.get(target, target + "节点"),
                    "basis": ("域名/语种推断：" + code) + ("（建议直连）" if direct else "")}
    return {"code": "US", "label": REGION_NAMES["US"], "hint": REGION_HINTS["US"], "basis": "默认建议"}


def _classify_site(direct, through):
    d, p = bool(direct.get("ok")), bool(through.get("ok"))
    if d and p:
        return "可直连", "直连与代理都可用"
    if d and not p:
        return "可直连", "直连可用，代理失败；可先关代理或换节点"
    if not d and p:
        return "需代理", "直连不可用，需走代理；当前代理可用"
    statuses = {int(direct.get("status") or 0), int(through.get("status") or 0)}
    headers = (direct.get("headers") or {}) | (through.get("headers") or {})
    challenge = str(headers.get("cf-mitigated") or "").lower() == "challenge"
    if statuses & {403, 451} or challenge:
        return "地区受限", "直连与代理都失败（403/451/盾），疑似地区受限或站点封锁"
    return "站点故障", "直连与代理都失败；可能站点故障、超时或当前节点被拦"


def _site_ok(proxy, url, timeout=5):
    """完整站点探测：DNS / TCP / TLS / 首字节 / HTTP 状态 / CDN 响应头（3.12.0）。"""
    kw = _proxy_kw(proxy)
    timing = _timing_direct(url, timeout) if not proxy else {"dns_ms": None, "tcp_ms": None, "tls_ms": None}
    started = time.monotonic()
    session = _session(proxy)
    try:
        response = session.get(url, timeout=timeout, allow_redirects=True, stream=True,
                               headers={"User-Agent": "MangjuanNet/1.0"})
        ttfb = int((time.monotonic() - started) * 1000)
        headers = {}
        for key in ("server", "via", "x-cache", "x-served-by", "cf-ray", "cf-cache-status",
                    "x-amz-cf-pop", "x-vercel-id", "content-type"):
            value = response.headers.get(key)
            if value:
                headers[key] = str(value)[:120]
        status = response.status_code
        try:
            response.close()
        except Exception:  # noqa: BLE001
            pass
        base = (timing["dns_ms"] or 0) + (timing["tcp_ms"] or 0) + (timing["tls_ms"] or 0)
        return {"ok": status < 400, "status": status, "ms": ttfb, "ttfb_ms": ttfb,
                "dns_ms": timing["dns_ms"], "tcp_ms": timing["tcp_ms"], "tls_ms": timing["tls_ms"],
                "http_ms": max(0, ttfb - base) if not proxy else ttfb,
                "dns_by": "proxy" if proxy else "local",
                "headers": headers, "cdn": _cdn_of(headers), "error": ""}
    except requests.RequestException as exc:
        return {"ok": False, "status": 0, "ms": int((time.monotonic() - started) * 1000),
                "ttfb_ms": None, "dns_ms": timing["dns_ms"], "tcp_ms": timing["tcp_ms"],
                "tls_ms": timing["tls_ms"], "http_ms": None, "dns_by": "proxy" if proxy else "local",
                "headers": {}, "cdn": "", "error": redact(type(exc).__name__ + ": " + str(exc))[:140]}
    finally:
        session.close()


def _rep_sites():
    """至少 20 个代表域名（日/韩/中/美/欧/东南亚/聚合站）。"""
    base = list(DIAGNOSTIC_SITES)
    extra = (
        ("MANGA Plus", "https://mangaplus.shueisha.co.jp/", ("JP", "US")),
        ("Pixiv", "https://www.pixiv.net/", ("JP",)),
        ("Syosetu", "https://syosetu.com/", ("JP",)),
        ("Kakuyomu", "https://kakuyomu.jp/", ("JP",)),
        ("ComicWalker", "https://comic-walker.com/", ("JP",)),
        ("Line Manga", "https://manga.line.me/", ("JP",)),
        ("Comico", "https://www.comico.jp/", ("JP", "KR")),
        ("Webtoons", "https://www.webtoons.com/", ("KR", "US")),
        ("Lezhin", "https://www.lezhin.com/", ("KR", "US")),
        ("Bomtoon", "https://www.bomtoon.tw/", ("KR", "TW")),
        ("Tapas", "https://tapas.io/", ("US",)),
        ("GlobalComix", "https://globalcomix.com/", ("US",)),
        ("Comick", "https://comick.io/", ("US", "JP")),
        ("MangaPill", "https://mangapill.com/", ("US",)),
        ("Toonily", "https://toonily.com/", ("US",)),
        ("NovelFull", "https://novelfull.com/", ("US",)),
        ("Qidian", "https://www.qidian.com/", ("CN",)),
        ("Manhuagui", "https://www.manhuagui.com/", ("CN",)),
        ("DM5", "https://www.dm5.com/", ("CN",)),
        ("Jisu", "https://www.1kkk.com/", ("CN",)),
    )
    seen = {row[1] for row in base}
    for row in extra:
        if row[1] not in seen and len(base) < 20:
            base.append(row)
            seen.add(row[1])
    return tuple(base)


def diagnose(proxy="", sites=None):
    """按真实来源域名做直连/代理双测，记录 DNS/TLS/HTTP/首字节并给出地区建议。

    3.12.0：分类为 可直连 / 需代理 / 地区受限 / 站点故障；所有代理地址脱敏输出。
    """
    v2ray_state = scan_v2ray()
    vpn_active = bool((v2ray_state.get("vpn") or {}).get("active"))
    tunnel_active = v2ray_state.get("mode") == "tun"
    route_active = vpn_active or tunnel_active
    # 有系统 VPN/TUN 时，请求实际上已经经过节点；没有本地代理端口也必须测。
    effective_proxy = proxy or ("" if route_active else resolve(force=True))
    proxy_via = ("系统 VPN" if vpn_active and not effective_proxy
                 else "系统 TUN" if tunnel_active and not effective_proxy
                 else redact(effective_proxy) or "直连")
    proxy_scheme = ("vpn" if vpn_active and not effective_proxy
                    else "tun" if tunnel_active and not effective_proxy
                    else "socks5h" if effective_proxy.lower().startswith("socks")
                    else ("http" if effective_proxy else "直连"))
    direct_egress = egress("")
    proxy_egress = (egress("") if route_active and not effective_proxy
                    else egress(effective_proxy) if effective_proxy
                    else {"ok": False, "via": "未配置代理", "error": "no_proxy"})
    rows = sites or _rep_sites()
    tests = []
    for entry in rows:
        name, url, regions = entry[:3]
        source = entry[3] if len(entry) > 3 else ""
        tests.append((name, url, list(regions or []), source))
    result_sites = []
    recommendations = {}
    categories = {"可直连": 0, "需代理": 0, "地区受限": 0, "站点故障": 0}
    proxy_country = str((proxy_egress or {}).get("country") or "") if proxy_egress.get("ok") else ""
    with ThreadPoolExecutor(max_workers=10) as pool:
        direct_jobs = {index: pool.submit(_site_ok, "", row[1]) for index, row in enumerate(tests)}
        proxy_jobs = ({index: pool.submit(_site_ok, effective_proxy, row[1])
                       for index, row in enumerate(tests)} if effective_proxy else {})
        for index, (name, url, regions, source) in enumerate(tests):
            direct = direct_jobs[index].result()
            if route_active and not effective_proxy:
                # VPN/TUN 模式下“直连”就是节点出口，代理行复用同一次真实测试。
                through = dict(direct)
                through["via"] = "系统 VPN" if vpn_active else "系统 TUN"
            elif effective_proxy:
                through = proxy_jobs[index].result()
            else:
                through = {"ok": False, "status": 0, "error": "no_proxy", "via": "未配置代理",
                           "headers": {}, "cdn": "", "ms": 0, "ttfb_ms": None}
            if route_active and not effective_proxy:
                if direct["ok"]:
                    category, conclusion = "需代理", "系统 VPN/TUN 节点出口可用"
                else:
                    hdr = direct.get("headers") or {}
                    category = "地区受限" if int(direct.get("status") or 0) in (403, 451) else "站点故障"
                    conclusion = ("系统 VPN 已开启，但该站点仍不可达；换节点或检查分应用代理"
                                  if vpn_active else "系统 TUN 已开启，但该站点仍不可达；检查节点或分应用代理")
            else:
                category, conclusion = _classify_site(direct, through)
            categories[category] = categories.get(category, 0) + 1
            if not regions:
                regions = _region_for(source, url, "")
            for region in regions:
                recommendations.setdefault(region, []).append(name)
            suggested = _suggest_region(url, through.get("headers") or direct.get("headers") or {},
                                        regions, proxy_country, bool(direct.get("ok")))
            result_sites.append({
                "name": name, "url": url, "source": source,
                "regions": list(regions),
                "region_hint": " / ".join(REGION_HINTS.get(code, code + "节点") for code in regions),
                "direct": direct, "proxy": through, "category": category, "conclusion": conclusion,
                "dns_ms": direct.get("dns_ms"), "tcp_ms": direct.get("tcp_ms"),
                "tls_ms": direct.get("tls_ms"), "http_ms": direct.get("http_ms"),
                "ttfb_ms": (through.get("ttfb_ms") if through.get("ok") else direct.get("ttfb_ms")),
                "cdn": through.get("cdn") or direct.get("cdn") or "",
                "suggested_region": suggested,
                "region": suggested.get("code", "US"),
            })
    return {
        "proxy": proxy_via,
        "proxy_scheme": proxy_scheme,
        "v2ray": v2ray_state,
        "vpn_active": vpn_active,
        "system_route": route_active,
        "route_mode": "vpn" if vpn_active else "tun" if tunnel_active else proxy_scheme,
        "direct_egress": direct_egress,
        "proxy_egress": proxy_egress,
        "sites": result_sites,
        "source_sites": len(result_sites),
        "dual_tested": len(result_sites),
        "categories": categories,
        "recommendations": [
            {"region": region, "label": REGION_NAMES.get(region, region),
             "hint": REGION_HINTS.get(region, region + "节点"), "sites": names}
            for region, names in recommendations.items()
        ],
    }
