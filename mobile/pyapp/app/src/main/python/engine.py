# -*- coding: utf-8 -*-
"""漫卷手机端引擎：把仓库原版 server.py 原封不动跑在手机进程里。

和电脑上唯一的差别是「三个外部包」：
- requests：Chaquopy 直接用阿里云镜像 pip 装（已打通）
- lxml / Pillow：手机装不了，用本项目自带的纯 Python 兼容层（lxml/ 与 PIL/）
所以源适配器、阅读器、翻译面板、书架全都是原版那一套，不另写阉割版。
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path

PORT = int(os.environ.get("MJ_PORT") or 8765)
STATE = {"server": None, "warm": None, "started": time.time()}


def _banner(text):
    sys.stderr.write(f"[mangjuan] {text}\n")
    sys.stderr.flush()


def _restore_catalogs(root):
    # aapt 解压 .gz 资源，因此 APK 里使用 .gzdata。新包覆盖安装时也要刷新书目。
    for base in ("catalog", "publisher-catalogs"):
        target = root / f"{base}.json.gz"
        packed = root / f"{base}.gzdata"
        if packed.is_file():
            try:
                os.replace(packed, target)
            except OSError as exc:
                _banner(f"书目更新失败，保留资源供下次启动重试 {base}: {exc}")
                if not target.is_file():
                    raise


def start(web_dir="", data_dir=""):
    """由 MainActivity 调用：web_dir/data_dir 指向私有目录里已拷好的资源。"""
    root = Path(data_dir or web_dir or Path(__file__).parent)
    os.environ["MJ_ROOT"] = str(root)
    os.environ["MJ_HOST"] = "127.0.0.1"
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)  # chdir 之后仍要能 import 同目录模块
    try:
        os.chdir(str(root))  # library/、index-cache/、translation-cache/ 都是相对 cwd
    except OSError:
        pass

    if STATE["server"] is not None:
        return STATE["server"]

    _restore_catalogs(root)

    import server as backend  # 原版服务端

    from http.server import ThreadingHTTPServer

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", PORT), backend.Handler)
    except OSError as exc:
        _banner(f"端口 {PORT} 已被占用，沿用旧实例（{exc}）")
        return None
    httpd.daemon_threads = True
    STATE["server"] = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _banner(f"原版引擎已就绪 127.0.0.1:{PORT} · 来源 {len(backend.SOURCES)} 个 · ROOT={root}")

    def warm():
        try:
            backend.load_index()
            _banner("书目索引已载入")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    STATE["warm"] = threading.Thread(target=warm, daemon=True)
    STATE["warm"].start()
    return httpd


def status():
    return {
        "sources": None if STATE["warm"] is None else "warming",
        "uptime": int(time.time() - STATE["started"]),
        "port": PORT,
    }
