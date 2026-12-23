"""探测手机端可直接 fetch 的搜索接口：只留下真的带 CORS 的源。"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import providers as p  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
registry = {s["id"]: s for s in json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))}
readable = json.loads((ROOT / "sources-extra-readable.json").read_text(encoding="utf-8"))


def probe(sid: str) -> dict:
    home = (registry[sid].get("home") or "").rstrip("/")
    url = f"{home}/wp-json/wp/v2/search?search=one%20piece&per_page=2"
    try:
        r = p.fetch(url, timeout=(5, 9), headers={"Origin": "http://localhost", "Accept": "application/json"})
        cors = r.headers.get("access-control-allow-origin", "")
        ok = r.status_code == 200 and "json" in r.headers.get("content-type", "") and cors
        return {"id": sid, "home": home, "ok": bool(ok), "cors": cors, "status": r.status_code}
    except Exception as exc:  # noqa: BLE001
        return {"id": sid, "home": home, "ok": False, "cors": "", "status": type(exc).__name__}


rows = [probe(sid) for sid in readable]
good = [r for r in rows if r["ok"]]
print(f"可 CORS 搜索 {len(good)} / {len(rows)}")
for r in good:
    print("  OK", r["id"], r["home"], r["cors"])
(ROOT / "audit-loop" / "cors-sources.json").write_text(json.dumps(good, ensure_ascii=False, indent=1), encoding="utf-8")
