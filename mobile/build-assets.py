"""把扩展源注册表压成 App 内置的 sources.js —— 手机端不依赖电脑，源清单必须打进 APK。

只收"可内读"的源（sources-extra-readable.json），按语言与是否优先排序。
每个源给出三类地址模板：
  search  —— 站点自己的搜索页（兜底，一定可用）
  api     —— WordPress REST 搜索接口（有 CORS，能直接在 WebView 里 fetch）
  reader  —— 目录/作品页前缀，用于判断是否已经在站内
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOBILE = ROOT / "mobile"
OUT = MOBILE / "app" / "assets" / "sources.js"

registry = json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))
readable = set(json.loads((ROOT / "sources-extra-readable.json").read_text(encoding="utf-8")))
priority_path = ROOT / "sources-extra-priority.json"
priority = []
if priority_path.exists():
    priority = json.loads(priority_path.read_text(encoding="utf-8"))

rows = []
for src in registry:
    if src.get("id") not in readable:
        continue
    home = (src.get("home") or "").rstrip("/")
    if not home.startswith("http"):
        continue
    theme = (src.get("theme") or "").lower()
    rows.append({
        "id": src["id"],
        "name": src.get("name") or src.get("host") or home,
        "lang": src.get("lang") or "",
        "home": home,
        "theme": theme,
        "api": f"{home}/wp-json/wp/v2/search?search={{q}}&per_page=8" if theme in {"wordpress", "madara"} else "",
        "search": f"{home}/?s={{q}}" + ("&post_type=wp-manga" if theme == "madara" else ""),
        "prio": src["id"] in priority,
    })

rows.sort(key=lambda r: (not r["prio"], r["lang"], r["name"]))
payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("window.MJ_SOURCES=" + payload + ";\n", encoding="utf-8")
print(f"写出 {len(rows)} 个源 -> {OUT} ({OUT.stat().st_size} 字节)")
print("有 wp-json 接口的:", sum(1 for r in rows if r["api"]))
