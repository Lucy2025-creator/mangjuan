# -*- coding: utf-8 -*-
"""本机模拟"App 启动"：把已拷到私有目录的资源当 ROOT，跑 engine.start()。

用法：python boot_app.py <数据目录> [端口]
"""
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent / "app" / "src" / "main" / "python"
sys.path.insert(0, str(HERE))

root = sys.argv[1]
if len(sys.argv) > 2:
    os.environ["MJ_PORT"] = sys.argv[2]

import engine  # noqa: E402

engine.start(root, root)
print("ready", flush=True)
while True:
    time.sleep(3600)
