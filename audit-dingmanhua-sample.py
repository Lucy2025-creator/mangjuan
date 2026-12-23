"""Sample two chapters of one Dingmanhua work: per-page outcome and elapsed time."""
import json
import time

import requests

BASE = "http://127.0.0.1:8765"
SERIES = "https://www.dingmanhua.com/comic/367.html"  # 一人之下

contents = requests.get(BASE + "/api/contents", params={"source": "dingmanhua", "url": SERIES}, timeout=90).json()
chapters = (contents.get("chapters") or [])[:2]
print(json.dumps({"series": contents.get("title"), "chapters": len(contents.get("chapters") or []),
                  "first_two": [c["title"] for c in chapters]}, ensure_ascii=False), flush=True)

for chapter in chapters:
    info = requests.get(BASE + "/api/chapter", params={"source": "dingmanhua", "url": chapter["url"]}, timeout=60).json()
    total = info.get("count")
    rows = []
    for page in (1, 2, total or 3):
        started = time.time()
        try:
            answer = requests.get(BASE + "/api/image",
                                  params={"source": "dingmanhua", "url": chapter["url"],
                                          "id": info.get("id", ""), "page": page - 1}, timeout=30)
            rows.append({"page": page, "status": answer.status_code,
                         "bytes": len(answer.content), "seconds": round(time.time() - started, 1),
                         "note": "" if answer.ok else answer.text[:60]})
        except Exception as exc:
            rows.append({"page": page, "status": type(exc).__name__, "seconds": round(time.time() - started, 1)})
    print(json.dumps({"chapter": chapter["title"], "url": chapter["url"], "count": total, "pages": rows},
                     ensure_ascii=False), flush=True)