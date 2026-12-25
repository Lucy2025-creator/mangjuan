# -*- coding: utf-8 -*-
"""mtu_service.py — Manga Translator UI（MTU）sidecar 发现、健康检查与启动管理。

本模块只负责"外部 MTU Web 服务"的本机生命周期：定位安装目录 / Python 解释器、
探测端口是否在监听、做 HTTP 健康检查、在需要时以独立子进程拉起上游 ``web``
模式服务。它不拷贝上游 GPL 源码，也不内嵌上游进程；与上游仅通过公开 HTTP API
通信（协议契约由 ``mtu_bridge.py`` 实现）。

边界说明：
- 不负责翻译 LLM 后端：上游翻译器（openai/gemini/sakura/...）所需的 API Key、
  本地 Ollama / 本地 LLM 服务由用户在 MTU 侧或环境变量配置；本模块只保证 MTU Web
  进程本身被找到并可达。
- 不在 Android/APK 内启动任何东西：sidecar 启动仅适用于桌面/服务器本机。
- 健康检查结果可短时间缓存，避免每页翻译都重复探测网络。

公开 API：
- detect_install() -> str | None
- venv_python(install) -> str | None
- default_base() -> str
- is_listening(host, port) -> bool
- health(base, token, timeout=5) -> dict
- launch_command(install, host, port) -> list[str] | None
- start_sidecar(install=None, host=None, port=None, timeout=20) -> dict
- describe() -> dict
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

import mtu_bridge

#: 上游安装目录环境变量（优先级最高）。
ENV_INSTALL = "MANGJUAN_MTU_INSTALL"
#: 上游服务地址环境变量（覆盖默认回环）。
ENV_BASE = "MANGJUAN_MTU"

#: 常见本机安装候选（按优先级，仅作兜底探测；真实路径以环境变量为准）。
_CANDIDATE_INSTALLS = [
    r"D:\DSH\mtu-runtime\manga-translator-ui",
    r"D:\DSH\manga-translator-ui",
    r"D:\manga-translator-ui",
]

#: 健康检查短 TTL（秒）。
_HEALTH_TTL = 8.0

#: 进程句柄引用，避免被 GC 回收。
_PROCESS: Optional[subprocess.Popen] = None

#: 进程内健康检查缓存：{base|token: (ts, result)}。
_HEALTH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def default_base() -> str:
    """返回 MTU 服务基址：环境变量 > 默认回环 127.0.0.1:8000。"""
    raw = os.environ.get(ENV_BASE) or mtu_bridge.DEFAULT_BASE
    try:
        return mtu_bridge.normalize_base(raw)
    except ValueError:
        return str(raw).rstrip("/")


def detect_install() -> Optional[str]:
    """定位本机 MTU 安装目录；找不到返回 None。

    判定标准：目录存在且包含 ``manga_translator`` 包（上游源码/便携包布局）。
    """
    explicit = os.environ.get(ENV_INSTALL)
    candidates = [explicit] + list(_CANDIDATE_INSTALLS)
    for raw in candidates:
        if not raw:
            continue
        path = Path(raw)
        if (path / "manga_translator").is_dir():
            return str(path)
    return None


def venv_python(install: Optional[str] = None) -> Optional[str]:
    """返回安装目录内可用的 Python 解释器路径；找不到返回 None。

    优先使用项目 ``.venv``，其次打包目录内 ``packaging/python/python.exe``，
    最后回退系统 PATH 上的 ``python``（仅作存在性检查）。
    """
    root = Path(install or detect_install() or "")
    if not root.is_dir():
        return None
    candidates = [
        root / ".venv" / "Scripts" / "python.exe",
        root / "packaging" / "python" / "python.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    found = shutil.which("python")
    return found


def runtime_description(install: Optional[str] = None) -> dict[str, Any]:
    """汇总安装目录的静态信息（许可证、模型/虚拟环境体积），仅供报告与诊断。

    统计失败不抛异常，对应字段为 None。
    """
    root = Path(install or detect_install() or "")
    desc: dict[str, Any] = {
        "install": str(root) if root.is_dir() else None,
        "has_license": None,
        "license_name": None,
        "models_mb": None,
        "venv_mb": None,
        "python": venv_python(str(root) if str(root) else None),
    }
    if not root.is_dir():
        return desc
    license_file = root / "LICENSE.txt"
    if license_file.is_file():
        desc["has_license"] = True
        head = license_file.read_text(encoding="utf-8", errors="ignore")[:120]
        desc["license_name"] = "GPL-3.0" if "GNU GENERAL PUBLIC LICENSE" in head else "unknown"
    else:
        desc["has_license"] = False

    def _dir_mb(folder: Path) -> Optional[float]:
        if not folder.is_dir():
            return None
        total = 0
        try:
            for f in folder.rglob("*"):
                if f.is_file():
                    total += f.stat().st_size
            return round(total / (1024 * 1024), 1)
        except OSError:
            return None

    desc["models_mb"] = _dir_mb(root / "models")
    desc["venv_mb"] = _dir_mb(root / ".venv")
    return desc


def _split_host_port(base: str) -> tuple[str, int]:
    """从基址解析 (host, port)；非法时返回 (127.0.0.1, 8000)。"""
    parsed = mtu_bridge.normalize_base(base)
    from urllib.parse import urlparse
    parts = urlparse(parsed)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 8000
    return host, port


def is_listening(host: str, port: int, timeout: float = 1.5) -> bool:
    """探测本机 TCP 端口是否在监听（不发 HTTP 请求）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _norm_target(base: str) -> str:
    """规范化基址用于缓存键；非法地址退回去斜杠原值，保证键稳定可复现。

    只取 scheme + 主机（含端口），去掉路径/尾斜杠；不调用 bridge 的完整校验，
    以便在 bridge 被整体 mock 的单测里也能得到稳定键。
    """
    text = str(base or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    scheme, rest = text.split("://", 1)
    if scheme not in ("http", "https"):
        return str(base).rstrip("/")
    host = rest.split("/", 1)[0].lower()
    return f"{scheme}://{host}"


def health(base: Optional[str] = None, token: str = "", timeout: float = 5) -> dict[str, Any]:
    """健康检查（带短 TTL 缓存），结果结构与 ``mtu_bridge.health`` 一致。

    缓存仅在 ``ok`` 状态下复用；不可达结果不缓存，以便服务恢复后立即感知。
    """
    target = _norm_target(base or default_base())
    # 缓存键纳入令牌：令牌更换后不能复用旧会话的 ok 结果。
    cache_key = f"{target}|{token or ''}"
    now = time.monotonic()
    cached = _HEALTH_CACHE.get(cache_key)
    if cached is not None:
        ts, result = cached
        if result.get("ok") and now - ts < _HEALTH_TTL:
            return dict(result)

    result = mtu_bridge.health(target, token=token, timeout=timeout)
    if result.get("ok"):
        _HEALTH_CACHE[cache_key] = (now, result)
    return dict(result)


def invalidate_cache(base: Optional[str] = None) -> None:
    """清除健康检查缓存（测试 / 手动刷新用）。

    按规范化基址 + 令牌段精确前缀匹配（``base|token``），避免
    ``http://host:8000`` 误删 ``http://host:8000-evil`` 等同前缀键。
    """
    if base is None:
        _HEALTH_CACHE.clear()
        return
    norm = _norm_target(base)
    stale = [k for k in _HEALTH_CACHE if k == norm or k.startswith(norm + "|")]
    for key in stale:
        _HEALTH_CACHE.pop(key, None)


def launch_command(install: Optional[str] = None, host: str = "127.0.0.1",
                   port: int = 8000) -> Optional[list[str]]:
    """构造拉起上游 web 服务的命令；解释器/安装目录缺失时返回 None。"""
    root = install or detect_install()
    python = venv_python(root)
    if not root or not python:
        return None
    return [python, "-m", "manga_translator", "web", "--host", host, "--port", str(port)]


def active_child() -> Optional[subprocess.Popen]:
    """返回由本模块拉起的 sidecar 子进程句柄（未拉起或已回收为 None）。"""
    return _PROCESS


def start_sidecar(install: Optional[str] = None, host: Optional[str] = None,
                  port: Optional[int] = None, timeout: float = 20.0,
                  log_file: Optional[str] = None) -> dict[str, Any]:
    """尽力拉起本机 MTU sidecar（桌面/服务器；不在 APK 内调用）。

    行为：
    1. 若目标端口已在监听，直接返回 ``already_running``；
    2. 否则尝试定位安装目录与解释器，用独立子进程启动 ``web`` 模式；
    3. 在 ``timeout`` 内轮询健康检查；超时不视为致命错误，如实回传状态。

    ``log_file`` 可选：给出路径时把子进程 stdout/stderr 落盘，便于排查 early-exit；
    缺省丢弃到 DEVNULL。子进程若提前退出会被回收，避免残留句柄。

    返回::

        {"started": bool, "state": "already_running" | "launched" | "missing" | "failed",
         "host": str, "port": int, "install": str | None, "detail": str}
    """
    root = install or detect_install()
    base = default_base()
    host = host or _split_host_port(base)[0]
    port = port or _split_host_port(base)[1]

    status: dict[str, Any] = {
        "started": False, "state": "missing", "host": host, "port": port,
        "install": root, "detail": "",
    }

    if is_listening(host, port):
        status["state"] = "already_running"
        status["detail"] = "MTU 端口已在监听"
        status["started"] = True
        return status

    cmd = launch_command(root, host, port)
    if cmd is None:
        status["state"] = "missing"
        status["detail"] = "未找到 MTU 安装目录或 Python 解释器"
        return status

    env = dict(os.environ)
    # sidecar 子进程继承当前环境；确保 UTF-8 与工作目录可被上游读取。
    env.setdefault("PYTHONUTF8", "1")
    log_handle = None
    global _PROCESS
    try:
        if log_file:
            Path(log_file).parent.mkdir(parents=True, exist_ok=True)
            log_handle = open(log_file, "a", encoding="utf-8", errors="ignore")
        _PROCESS = subprocess.Popen(
            cmd,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle if log_handle else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if log_handle else subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        if log_handle:
            log_handle.close()
        status["state"] = "failed"
        status["detail"] = f"启动子进程失败: {type(exc).__name__}: {exc}"
        return status

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _PROCESS.poll() is not None:
            code = _PROCESS.returncode
            _PROCESS = None
            if log_handle:
                log_handle.close()
            status["state"] = "failed"
            status["detail"] = f"子进程提前退出，code={code}"
            return status
        if is_listening(host, port):
            status["state"] = "launched"
            status["started"] = True
            status["detail"] = "MTU sidecar 已启动并监听端口"
            return status
        time.sleep(0.5)

    status["state"] = "failed"
    status["detail"] = "等待端口监听超时（上游仍可能在加载模型）"
    return status


def describe(token: str = "", health_timeout: float = 5) -> dict[str, Any]:
    """汇总当前 MTU 集成状态，供设置/诊断接口与报告使用。"""
    base = default_base()
    host, port = _split_host_port(base)
    info = runtime_description()
    healthy = health(base, token=token, timeout=health_timeout)
    return {
        "available_install": info["install"] is not None,
        "install": info["install"],
        "python": info["python"],
        "license_name": info["license_name"],
        "models_mb": info["models_mb"],
        "venv_mb": info["venv_mb"],
        "base": base,
        "host": host,
        "port": port,
        "listening": is_listening(host, port),
        "health": healthy,
        "mtu_ready": bool(healthy.get("ok")),
    }


def _main(argv: Optional[list[str]] = None) -> int:
    """命令行入口：`status`（默认，健康检查快照）或 `start`（尽力拉起 sidecar）。

    仅桌面/服务器使用；不下载模型、不修改上游配置。
    """
    import argparse
    import json

    parser = argparse.ArgumentParser(description="MTU sidecar 状态 / 启动管理")
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("status", help="输出健康检查与安装快照（默认）")
    sub.add_parser("start", help="端口未监听时尽力拉起本地 sidecar")
    args = parser.parse_args(argv)

    if args.action == "start":
        result = start_sidecar()
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("started") else 1

    print(json.dumps(describe(), ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(_main())
