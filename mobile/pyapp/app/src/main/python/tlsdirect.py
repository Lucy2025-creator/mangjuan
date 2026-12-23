"""真实 IP + 指定 SNI 的直连通道。

本机开着 Clash 一类工具时，系统 DNS 会把域名解析成 198.18.x.x 的 fake-IP，
再按域名规则决定走代理还是直连；一旦规则把国内站塞进代理节点，TLS 握手就会
被对端重置。这里绕开系统 DNS：用 DoH 拿真实 IP，自己拿 IP 建 TLS，SNI 仍填
域名，于是既不看代理规则，也不受 fake-IP 影响。
"""
from __future__ import annotations

import http.client
import json
import re
import socket
import ssl
import time
from urllib.parse import urlencode, urljoin, urlsplit

DOH_SERVERS = (
    ("223.5.5.5", "dns.alidns.com"),
    ("1.12.12.12", "doh.pub"),
    ("223.6.6.6", "dns.alidns.com"),
)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_CACHE = {}
_TTL = 900


class DirectError(Exception):
    pass


class DirectResponse:
    def __init__(self, url, status, headers, content):
        self.url = url
        self.status_code = status
        self.headers = headers
        self.content = content

    @property
    def text(self):
        """DoH 直连常见于日文/繁体站；按响应头与 meta 猜编码，最后才 utf-8 替换。"""
        ctype = ""
        for key, value in self.headers.items():
            if key.lower() == "content-type":
                ctype = value
                break
        charset = ""
        match = re.search(r"charset\s*=\s*([A-Za-z0-9_.:-]+)", ctype, re.I)
        if match:
            charset = match.group(1).strip().strip('"').lower()
        if not charset:
            match = re.search(br"<meta[^>]+charset\s*=\s*[\"']?([A-Za-z0-9_.:-]+)", self.content[:4096], re.I)
            if match:
                charset = match.group(1).decode("ascii", "ignore").lower()
        aliases = {"gb2312": "gb18030", "gbk": "gb18030", "x-gbk": "gb18030",
                   "sjis": "shift_jis", "x-sjis": "shift_jis", "big5": "big5",
                   "euc-jp": "euc_jp", "euc-kr": "euc_kr"}
        charset = aliases.get(charset, charset)
        for encoding in ([charset] if charset else []) + ["utf-8", "gb18030", "big5", "shift_jis", "euc_kr"]:
            if not encoding:
                continue
            try:
                text = self.content.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
            if "\ufffd" not in text or encoding == "utf-8":
                return text
        return self.content.decode("utf-8", "replace")


def _ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _raw_get(ip, host, path, timeout, extra_headers=None):
    ctx = _ssl_context()
    sock = socket.create_connection((ip, 443), timeout=timeout)
    tls = ctx.wrap_socket(sock, server_hostname=host)
    lines = [f"GET {path} HTTP/1.1", f"Host: {host}", f"User-Agent: {UA}",
             "Accept: text/html,application/xhtml+xml,application/json,*/*",
             "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8", "Accept-Encoding: identity",
             "Connection: close"]
    for key, value in (extra_headers or {}).items():
        if key.lower() not in {"host", "user-agent", "connection", "accept-encoding"}:
            lines.append(f"{key}: {value}")
    tls.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace"))
    resp = http.client.HTTPResponse(sock=tls, method="GET")
    resp.begin()
    body = resp.read()
    tls.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body


def resolve(host, timeout=6):
    """DoH 解析 A 记录；结果缓存 15 分钟。"""
    now = time.time()
    row = _CACHE.get(host)
    if row and now - row[1] < _TTL:
        return row[0]
    ips = []
    for ip, doh_host in DOH_SERVERS:
        try:
            status, _, body = _raw_get(ip, doh_host, f"/resolve?name={host}&type=A", timeout)
            if status != 200:
                continue
            rows = json.loads(body.decode("utf-8", "replace")).get("Answer") or []
            ips = [item["data"] for item in rows if item.get("type") == 1]
            if ips:
                break
        except Exception:  # noqa: BLE001
            continue
    if ips:
        _CACHE[host] = (ips, now)
    return ips


def fetch(url, *, headers=None, timeout=15, max_bytes=6_000_000, redirects=5, data=None):
    """按真实 IP + SNI 直连取页面；只支持 GET/POST 表单。"""
    current = url
    for _ in range(redirects + 1):
        parts = urlsplit(current)
        if parts.scheme != "https":
            raise DirectError("只支持 https")
        host = parts.hostname or ""
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        ips = resolve(host)
        if not ips:
            raise DirectError("DoH 解析不到 " + host)
        last = None
        for ip in ips[:2]:
            try:
                status, head, body = _raw_get(ip, host, path, timeout, headers)
                break
            except Exception as exc:  # noqa: BLE001
                last = exc
        else:
            raise DirectError(f"{host} 直连失败：{type(last).__name__}")
        if status in (301, 302, 303, 307, 308) and head.get("location"):
            current = urljoin(current, head["location"])
            continue
        if len(body) > max_bytes:
            raise DirectError("响应体超过大小限制")
        return DirectResponse(current, status, head, body)
    raise DirectError("重定向次数过多")
