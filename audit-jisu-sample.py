"""Sample Jisu works: first chapter page count, duplicate pages and elapsed time."""
import json
import pathlib
import sys
import time

import requests

BASE = "http://127.0.0.1:8765"
rows = [json.loads(line) for line in
        pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()[1:]]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 3
pairs = [(job["title_key"], cand["target"]) for job in rows for cand in job["candidates"]
         if cand["source"] == "jisu" and cand["target"]][:limit]
for key, url in pairs:
    started = time.time()
    contents = requests.get(BASE + "/api/contents", params={"source": "jisu", "url": url}, timeout=90).json()
    chapters = contents.get("chapters") or []
    if not chapters:
        print(json.dumps({"title_key": key, "url": url, "error": str(contents.get("error"))[:80]}, ensure_ascii=False))
        continue
    chapter = chapters[0]
    info = requests.get(BASE + "/api/chapter", params={"source": "jisu", "url": chapter["url"]}, timeout=180).json()
    print(json.dumps({"title_key": key, "url": url, "chapters": len(chapters),
                      "chapter": chapter.get("title"), "chapter_url": chapter["url"],
                      "count": info.get("count"), "repeats": info.get("page_repeats"),
                      "error": str(info.get("error"))[:80], "seconds": round(time.time() - started, 1)},
                     ensure_ascii=False), flush=True)