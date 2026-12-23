"""在本机（Windows）跑手机端引擎，用来在打包前验证接口，不用真机。

数据目录模拟手机：dev-data/ 里放源清单副本，和 App 拷到 filesDir 的行为一致。
"""
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE / "app" / "src" / "main" / "python"))

import engine  # noqa: E402

web = HERE / "app" / "src" / "main" / "assets" / "web"
data = HERE / "dev-data"
data.mkdir(exist_ok=True)
for name in ("sources-extra.json", "sources-extra-readable.json", "sources-extra-priority.json"):
    target = data / name
    source = HERE / "app" / "src" / "main" / "assets" / name
    if source.is_file() and (not target.is_file() or target.stat().st_mtime < source.stat().st_mtime):
        shutil.copy2(source, target)

engine.start(web_dir=str(web), data_dir=str(data))
print("sources:", len(engine.STATE["sources"]))
for row in engine.STATE["sources"][:8]:
    print(" ", row["id"], row["name"], row["pri"], row["home"])
while True:
    time.sleep(3600)
