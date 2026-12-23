"""Sample one shard's candidates per source through the local reader API.

Read-only: only calls /api/chapter on a small sample and prints a JSON summary.
"""
import collections
import json
import random
import sys
import time
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8765"
MANIFEST = Path(sys.argv[1] if len(sys.argv) > 1 else "comic-audit-manifests/shard-0001.jsonl")
PER_SOURCE = int(sys.argv[2]) if len(sys.argv) > 2 else 5
SEED = 20261209

rows = MANIFEST.read_text(encoding="utf-8").splitlines()[1:]
by_source = collections.defaultdict(list)
for line in rows:
    job = json.loads(line)
    for candidate in job["candidates"]:
        by_source[candidate["source"]].append((job["title_key"], candidate))

random.seed(SEED)
out = {}
for source in sorted(by_source):
    samples = random.sample(by_source[source], min(PER_SOURCE, len(by_source[source])))
    records = []
    for title_key, cand in samples:
        target = cand["target"]
        started = time.time()
        if not target:
            records.append({"title_key": title_key, "state": "catalog_only", "seconds": 0})
            continue
        try:
            response = requests.get(BASE + "/api/chapter", params={"source": source, "url": target}, timeout=120)
            elapsed = round(time.time() - started, 1)
            body = response.json() if response.headers.get("Content-Type", "").startswith("application/json") else {}
            records.append({
                "title_key": title_key, "url": target, "status": response.status_code,
                "mode": body.get("mode"), "chapters": len(body.get("chapters") or []),
                "error": str(body.get("error"))[:160], "seconds": elapsed,
            })
        except Exception as exc:  # local probe only
            records.append({"title_key": title_key, "url": target, "status": "EXC",
                            "error": f"{type(exc).__name__}: {str(exc)[:100]}",
                            "seconds": round(time.time() - started, 1)})
    out[source] = {"candidates": len(by_source[source]), "samples": records}
    print(json.dumps({source: {"candidates": len(by_source[source]),
                               "states": dict(collections.Counter(
                                   str(r.get("status")) + "/" + str(r.get("mode")) for r in records))}},
                     ensure_ascii=False), flush=True)

Path("audit-probe.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("written audit-probe.json")