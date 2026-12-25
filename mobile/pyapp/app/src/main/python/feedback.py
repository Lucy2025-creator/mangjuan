# -*- coding: utf-8 -*-
"""软件内反馈（5.0.0-alpha.14）：免登录公网渠道 + 可选 GitHub Issues + 本地兜底队列。

设计要点
--------
- **公网主渠道 ntfy.sh**：公共 topic 上 POST JSON/文本消息，助手可直接 HTTP 轮询读回，
  终端用户无需注册、无需登录、无需填 token。topic 名首次启动随机生成并落盘到
  ``feedback-config.json``，可用环境变量 ``MJ_FEEDBACK_TOPIC`` 覆盖。
- **可选 GitHub Issues 渠道**：仅当运行时环境变量 ``GH_FEEDBACK_TOKEN`` 存在时启用，
  通过 GitHub API 建 issue；token 不硬编码、不入库、不入日志、不回传前端。
- **本地兜底**：公网渠道失败时写入本地队列 ``feedback-outbox.json``（含重试次数/时间戳/ID），
  支持手动/后台重试；成功后保留历史；坏队列文件自动备份并恢复为空队列。
- **接入方式（不改 server.py）**：``handle_feedback_request(handler, path, body, method, args)``
  为挂载 hook，由 server.py 的 do_GET/do_POST 分发调用；路由与静态页清单见 report.md。

隐私边界：只上报用户填写的反馈文本、类别、可选联系方式，以及前端自动采集的页面路径/版本；
不采集阅读历史、书架、书名、IP 与设备标识。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

try:  # 复用仓库已有的代理解析；独立测试/无 network 模块时降级为直连
    import network  # type: ignore
except Exception:  # noqa: BLE001
    network = None

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
HOME = Path(os.environ.get("MJ_FEEDBACK_HOME") or ROOT)

CATEGORIES = ("bug", "suggestion", "source", "other")
CATEGORY_LABELS = {
    "bug": "问题反馈",
    "suggestion": "功能建议",
    "source": "来源问题",
    "other": "其他",
}
MAX_MESSAGE = 2000
MAX_CONTACT = 200
MAX_META = 200
MAX_QUEUE = 500
TIMEOUT = float(os.environ.get("MJ_FEEDBACK_TIMEOUT", "10"))
REPO = "Lucy2025-creator/mangjuan"
NTFY_BASE = os.environ.get("MJ_FEEDBACK_NTFY", "https://ntfy.sh")

_LOCK = threading.RLock()
_QUEUE_FILE = HOME / "feedback-outbox.json"
_CONFIG_FILE = HOME / "feedback-config.json"

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")


# --------------------------------------------------------------------------- #
# 配置 / topic
# --------------------------------------------------------------------------- #

def _load_config() -> dict:
    try:
        if _CONFIG_FILE.is_file():
            data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _save_config(cfg: dict) -> None:
    try:
        tmp = _CONFIG_FILE.with_name(f"{_CONFIG_FILE.name}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        last = None
        for attempt in range(6):
            try:
                tmp.replace(_CONFIG_FILE)
                return
            except PermissionError as exc:  # noqa: PERF203 Windows 瞬时占用
                last = exc
                time.sleep(0.02 * (attempt + 1))
        if last is not None:
            raise last
    except OSError:
        pass


def _topic_from_config() -> str:
    cfg = _load_config()
    topic = str(cfg.get("topic") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", topic):
        return topic
    topic = f"mangjuan-feedback-{secrets.token_hex(3)}"
    cfg["topic"] = topic
    cfg["created_at"] = datetime.now(timezone.utc).isoformat()
    _save_config(cfg)
    return topic


TOPIC = os.environ.get("MJ_FEEDBACK_TOPIC") or _topic_from_config()


def channels_status() -> dict:
    """返回渠道可用性（不暴露任何凭据）。"""
    return {
        "ntfy": True,
        "ntfy_topic": TOPIC,
        "ntfy_base": NTFY_BASE,
        "github": bool(os.environ.get("GH_FEEDBACK_TOKEN")),
        "repo": REPO,
    }


# --------------------------------------------------------------------------- #
# 校验 / 清洗
# --------------------------------------------------------------------------- #

def _clean_text(value, limit: int) -> str:
    text = str(value or "")
    text = _CONTROL_RE.sub("", text)
    text = text.replace("\r", "\n").strip()
    text = _WS_RE.sub(lambda m: " " if "\n" not in m.group(0) else m.group(0), text)
    return text[:limit]


def validate_payload(raw: dict) -> tuple[dict, str | None]:
    """校验并清洗前端提交的 payload；返回 (clean, error)。"""
    if not isinstance(raw, dict):
        return {}, "请求格式错误"
    category = str(raw.get("category") or "other").strip()
    if category not in CATEGORIES:
        category = "other"
    raw_message = str(raw.get("message") or "")
    if len(raw_message) > MAX_MESSAGE:
        return {}, f"反馈内容过长（最多 {MAX_MESSAGE} 字）"
    message = _clean_text(raw_message, MAX_MESSAGE)
    if not message:
        return {}, "反馈内容不能为空"
    contact = redact_text(_clean_text(raw.get("contact"), MAX_CONTACT))
    page = redact_text(_clean_text(str(raw.get("page") or ""), MAX_META))
    version = redact_text(_clean_text(str(raw.get("version") or ""), MAX_META))
    clean = {
        "category": category,
        "message": message,
        "contact": contact,
        "page": page,
        "version": version,
    }
    return clean, None


# --------------------------------------------------------------------------- #
# 本地队列
# --------------------------------------------------------------------------- #

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_queue_locked() -> list[dict]:
    """读队列（调用方须持有 _LOCK）；坏文件备份后恢复为空队列。"""
    if not _QUEUE_FILE.is_file():
        return []
    try:
        data = json.loads(_QUEUE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        try:
            backup = _QUEUE_FILE.with_name(
                f"feedback-outbox.broken-{int(time.time())}.json")
            _QUEUE_FILE.replace(backup)
        except OSError:
            pass
        return []


def _load_queue() -> list[dict]:
    """读取队列；坏文件备份后恢复为空队列。"""
    with _LOCK:
        return _load_queue_locked()


def _save_queue_locked(records: list[dict]) -> None:
    """落盘队列（调用方须持有 _LOCK）；临时文件名带线程编号，避免并发共用句柄。"""
    tmp = _QUEUE_FILE.with_name(f"{_QUEUE_FILE.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    last = None
    for attempt in range(6):
        try:
            tmp.replace(_QUEUE_FILE)
            return
        except PermissionError as exc:  # noqa: PERF203 Windows 瞬时占用
            last = exc
            time.sleep(0.02 * (attempt + 1))
    if last is not None:
        raise last


def _save_queue(records: list[dict]) -> None:
    with _LOCK:
        _save_queue_locked(records)


def _index(records: list[dict], record_id: str) -> int:
    for idx, row in enumerate(records):
        if row.get("id") == record_id:
            return idx
    return -1


def list_history(limit: int = 100, status: str | None = None) -> list[dict]:
    records = _load_queue()
    if status:
        records = [r for r in records if r.get("status") == status]
    records = records[-max(1, limit):]
    records.reverse()
    return records


# --------------------------------------------------------------------------- #
# 公网渠道发送
# --------------------------------------------------------------------------- #

def _proxies() -> dict | None:
    if network is not None:
        try:
            return network.proxies()
        except Exception:  # noqa: BLE001
            return None
    return None


def _classify_exc(exc: Exception) -> tuple[str, str]:
    """把 requests 异常归为稳定类别，返回 (category, 安全文案)；不泄露 URL/凭据/堆栈。"""
    if isinstance(exc, requests.Timeout):
        return "timeout", "公网渠道响应超时"
    if isinstance(exc, requests.exceptions.SSLError):
        return "tls", "TLS 握手失败"
    if isinstance(exc, requests.ConnectionError):
        return "connection", "公网渠道连接失败（不可达/代理被拒）"
    if isinstance(exc, requests.exceptions.RequestException):
        return "http", f"公网渠道请求异常（{type(exc).__name__}）"
    return "unknown", "公网渠道未知错误"


# 敏感信息兜底脱敏：密钥样式串、Bearer/Basic 凭据、IPv4 不出现在上报内容/错误文案中
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]+|basic\s+[A-Za-z0-9+/=]+|"
    r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{10,})")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def redact_text(value: str) -> str:
    """脱敏：移除凭据样式串与 IPv4，避免误上报到公网 topic。"""
    text = str(value or "")
    text = _SECRET_RE.sub("[redacted]", text)
    text = _IP_RE.sub("[ip]", text)
    return text


def read_public(topic: str | None = None, timeout: float | None = None) -> list[dict]:
    """从公开无登录端点拉取 topic 最近消息（poll=1），返回解析后的记录列表。

    仅用于反馈通路自检 / E2E 回读；不携带任何凭据。解析失败返回空列表，不抛断连。
    """
    topic = topic or TOPIC
    try:
        resp = requests.get(
            f"{NTFY_BASE}/{topic}/json?poll=1",
            proxies=_proxies(), timeout=timeout or TIMEOUT,
            headers={"Cache-Control": "no-cache"})
        if resp.status_code != 200:
            return [{"_error": f"HTTP {resp.status_code}", "_category": "http"}]
        items: list[dict] = []
        for line in resp.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
        return items
    except requests.RequestException as exc:
        cat, _ = _classify_exc(exc)
        return [{"_error": _classify_exc(exc)[1], "_category": cat}]


def _record_payload(record: dict) -> dict:
    return {k: record.get(k) for k in ("category", "message", "contact", "page", "version")}


def send_ntfy(record: dict) -> tuple[bool, str | None, str | None]:
    """POST 到 ntfy.sh topic；返回 (ok, external_id, error)。"""
    payload = _record_payload(record)
    title = f"[漫卷反馈·{CATEGORY_LABELS.get(record['category'], record['category'])}] {record['id']}"
    body = {
        "topic": TOPIC,
        "title": title,
        "message": json.dumps(payload, ensure_ascii=False),
        "tags": ["speech_balloon", record["category"]],
        "priority": 3,
    }
    try:
        resp = requests.post(
            f"{NTFY_BASE}/{TOPIC}",
            json=body,
            headers={"Content-Type": "application/json"},
            proxies=_proxies(),
            timeout=TIMEOUT,
        )
        if resp.status_code in (200, 201, 204):
            external_id = resp.headers.get("ID") or record["id"]
            return True, external_id, None
        return False, None, f"ntfy http: HTTP {resp.status_code}"
    except requests.RequestException as exc:
        cat, msg = _classify_exc(exc)
        return False, None, f"ntfy {cat}: {msg}"


def send_github(record: dict) -> tuple[bool, str | None, str | None]:
    """可选 GitHub Issues 渠道；token 仅从环境变量运行时读取，不落盘/不打日志。"""
    token = os.environ.get("GH_FEEDBACK_TOKEN")
    if not token:
        return False, None, "未配置 GH_FEEDBACK_TOKEN"
    payload = _record_payload(record)
    title = f"[反馈·{CATEGORY_LABELS.get(record['category'], record['category'])}] {record['id']}"
    body = (
        f"类别：{CATEGORY_LABELS.get(record['category'], record['category'])}\n\n"
        f"页面：{record.get('page') or '—'}\n版本：{record.get('version') or '—'}\n\n"
        f"### 反馈内容\n\n{payload['message']}\n\n"
    )
    if payload.get("contact"):
        body += f"### 可选联系方式\n\n{payload['contact']}\n\n"
    body += f"\n---\n记录 ID：{record['id']}\n"
    try:
        resp = requests.post(
            f"https://api.github.com/repos/{REPO}/issues",
            json={"title": title, "body": body, "labels": ["feedback"]},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            proxies=_proxies(),
            timeout=TIMEOUT,
        )
        if resp.status_code in (200, 201):
            data = resp.json()
            return True, str(data.get("number")), str(data.get("html_url"))
        return False, None, f"github http: HTTP {resp.status_code}"
    except requests.RequestException as exc:
        cat, msg = _classify_exc(exc)
        return False, None, f"github {cat}: {msg}"


def _dispatch(channel: str, record: dict) -> tuple[str, bool, str | None, str | None]:
    """按渠道发送；返回 (channel, ok, external, error)。"""
    if channel == "github":
        ok, external, error = send_github(record)
        return "github", ok, external, error
    # 默认 auto / ntfy：优先 ntfy
    ok, external, error = send_ntfy(record)
    return "ntfy", ok, external, error


# --------------------------------------------------------------------------- #
# 对外操作
# --------------------------------------------------------------------------- #

def submit(raw: dict, channel: str = "auto") -> dict:
    """接收一条反馈：先尝试公网渠道，失败则入本地兜底队列。"""
    clean, error = validate_payload(raw)
    if error:
        return {"ok": False, "error": error, "queued": False}

    record_id = uuid.uuid4().hex[:12]
    record = {
        "id": record_id,
        "category": clean["category"],
        "message": clean["message"],
        "contact": clean["contact"],
        "page": clean["page"],
        "version": clean["version"],
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "retries": 0,
        "status": "pending",
        "channel": channel,
        "external_id": None,
        "external_url": None,
        "last_error": "",
    }

    channel_name, ok, external, error = _dispatch(channel, record)
    record["channel"] = channel_name
    record["updated_at"] = _now_iso()
    # 读-改-写全程持锁：并发提交/重试不得相互覆盖丢记录。
    with _LOCK:
        records = _load_queue_locked()
        if ok:
            record["status"] = "sent"
            record["external_id"] = external
            if len(records) >= MAX_QUEUE:
                records = records[-(MAX_QUEUE - 1):]
            records.append(record)
            _save_queue_locked(records)
            return {"ok": True, "queued": False, "channel": channel_name, "id": record_id,
                    "external_id": external, "message": "反馈已发送"}
        # 公网失败：入兜底队列
        record["last_error"] = error or ""
        if len(records) >= MAX_QUEUE:
            records.pop(0)
        records.append(record)
        _save_queue_locked(records)
    return {"ok": False, "queued": True, "channel": channel_name, "id": record_id,
            "error": error or "公网渠道不可用，已保存到本地待重试"}


def retry_pending(limit: int = 20) -> dict:
    """重试队列中所有 pending 记录；返回成功/失败统计。

    网络派发在锁外完成，回写阶段持锁重读队列按 id 对齐，避免并发重试相互覆盖。
    """
    with _LOCK:
        records = _load_queue_locked()
        pending = [r for r in records if r.get("status") == "pending"][:max(1, limit)]
    outcomes: list[tuple[str, str, bool, str | None, str]] = []
    sent = failed = 0
    failures: list[dict] = []
    for record in pending:
        channel_name, ok, external, error = _dispatch(record.get("channel") or "ntfy", record)
        outcomes.append((record["id"], channel_name, ok, external, error or "",
                         int(record.get("retries", 0)) + 1))
    with _LOCK:
        records = _load_queue_locked()
        by_id = {row["id"]: row for row in records}
        for rid, channel_name, ok, external, error, retries in outcomes:
            row = by_id.get(rid)
            if row is None:
                continue
            row["updated_at"] = _now_iso()
            row["retries"] = retries
            if ok:
                row["status"] = "sent"
                row["channel"] = channel_name
                row["external_id"] = external
                row["last_error"] = ""
                sent += 1
            else:
                row["last_error"] = error
                failed += 1
                failures.append({"id": rid, "error": error})
        _save_queue_locked(records)
    return {"ok": True, "sent": sent, "failed": failed, "failures": failures}


# --------------------------------------------------------------------------- #
# server.py 挂载 hook
# --------------------------------------------------------------------------- #

def handle_feedback_request(handler, path: str, body=None, *, method: str = "GET",
                            args: dict | None = None) -> bool:
    """server.py 分发调用的挂载点；返回 True 表示已由本模块处理。

    路由：
      - POST /api/feedback            提交反馈（公网优先，失败入兜底）
      - GET  /api/feedback/outbox     列出本地历史/兜底队列
      - POST /api/feedback/retry     手动重试待发送记录
      - GET  /api/feedback/config     渠道可用性与类别标签（不暴露凭据）
    静态页（/feedback.html、/feedback.js、/feedback.css）由现有静态服务按 assets 表提供，
    接入清单见 report.md「server / settings 接入 hook」。
    """
    args = args or {}
    if path == "/api/feedback" and method == "POST":
        result = submit(body if isinstance(body, dict) else {})
        handler.json(result, 200 if result.get("ok") else 422)
        return True
    if path == "/api/feedback/outbox" and method == "GET":
        handler.json({"ok": True, "items": list_history(
            limit=_safe_int(args.get("limit", "100"), 100, 1, 500), status=args.get("status"))})
        return True
    if path == "/api/feedback/retry" and method in ("POST", "GET"):
        handler.json(retry_pending(limit=_safe_int(args.get("limit", "20"), 20, 1, 200)))
        return True
    if path == "/api/feedback/config" and method == "GET":
        handler.json({"ok": True, "channels": channels_status(),
                      "categories": CATEGORY_LABELS})
        return True
    return False


def _safe_int(value, default: int, low: int, high: int) -> int:
    """query 整型参数兜底：非法/空值回退默认，上下限夹紧，避免 ValueError 穿透成断连。"""
    raw = str(value or "").strip()
    if not raw:
        return default
    try:
        return max(low, min(high, int(raw)))
    except (TypeError, ValueError):
        return default


def esc_html(value) -> str:
    """前端转义辅助（后端测试与纯文本渲染共用）。"""
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") \
        .replace('"', "&quot;").replace("'", "&#39;")
