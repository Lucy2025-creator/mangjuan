"""Distribute and verify manga reader coverage without writing to the catalog ledger."""

import argparse
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
from itertools import islice
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests
from PIL import Image

from server import normalize

ROOT = Path(__file__).resolve().parent
SCHEMA = "mangjuan-comic-audit/v1"
READ_ERRORS = (requests.RequestException, Image.DecompressionBombError, OSError, ValueError, KeyError, TypeError)
ACCESS_ERRORS = ("HTTP 401", "HTTP 403", "HTTP 429", "付费", "解锁", "登录", "下架", "不可用", "不公开")
TEMPORARY_ERRORS = ("timeout", "timed out", "http 429", "http 502", "http 503", "http 504",
                    "请求较多", "请稍后重试", "页面未加载")
DIRECTORY_FLAGS = ("complete_directory", "public_archive", "feed_complete", "directory_complete", "restricted",
                   "restricted_count", "listed_open", "available_chapters", "total_chapters")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest_bytes(value):
    return hashlib.sha256(value).hexdigest()


def temporary_error(message):
    return any(marker in message.casefold() for marker in TEMPORARY_ERRORS)


def make_shards(args):
    requested = {normalize(title) for title in args.title or []}
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        baseline = {row[0] for row in db.execute("SELECT title_key FROM coverage_baseline WHERE kind='comic'")}
        snapshot = digest_bytes("\n".join(sorted(baseline)).encode())
        if not baseline:
            raise ValueError("固定漫画基线为空")
        query = "SELECT source,url,title,target FROM records WHERE kind='comic'"
        params = args.source or []
        if params:
            query += " AND source IN (" + ",".join("?" for _ in params) + ")"
        query += " ORDER BY source,url"
        by_title = {}
        for source, url, title, target in db.execute(query, params):
            key = normalize(title)
            if key and (not requested or key in requested) and (key in baseline or args.include_new):
                by_title.setdefault(key, []).append({"source": source, "url": url,
                                                     "title": title, "target": target or ""})
        if not params and not requested:
            for key in baseline:
                by_title.setdefault(key, [])
        elif requested:
            for key in requested & baseline:
                by_title.setdefault(key, [])
    args.output.mkdir(parents=True, exist_ok=False)
    header = {"schema": SCHEMA, "type": "manifest", "generated_at": timestamp(), "baseline_total": len(baseline),
              "baseline_sha256": snapshot, "shards": args.shards, "sources": params, "include_new": args.include_new,
              "title_filter": sorted(requested)}
    partitions = [[] for _ in range(args.shards)]
    for key, candidates in sorted(by_title.items()):
        shard = int(digest_bytes(key.encode())[:8], 16) % args.shards
        partitions[shard].append({"title_key": key, "in_baseline": key in baseline, "candidates": candidates})
    for index, jobs in enumerate(partitions, 1):
        with (args.output / f"shard-{index:04d}.jsonl").open("x", encoding="utf-8", newline="\n") as file:
            file.write(encoded({**header, "shard": index, "titles": len(jobs)}) + "\n")
            for job in jobs:
                file.write(encoded(job) + "\n")
    print(encoded({"baseline_titles": len(baseline), "assigned_titles": len(by_title), "shards": args.shards,
                   "source_records": sum(map(len, by_title.values())), "output": str(args.output.resolve())}))


def init_results(path, header, manifest_hash):
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS results (
            title_key TEXT PRIMARY KEY, evidence TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS chapters (
            title_key TEXT, source TEXT, work TEXT, chapter TEXT, evidence TEXT NOT NULL,
            PRIMARY KEY (title_key,source,work,chapter))""")
        values = {"manifest": encoded(header), "manifest_sha256": manifest_hash}
        existing = dict(db.execute("SELECT key,value FROM metadata"))
        if existing and existing != values:
            raise ValueError("结果库属于另一份分片，请使用该分片原来的结果库")
        db.executemany("INSERT OR IGNORE INTO metadata VALUES (?,?)", values.items())


class Reader:
    def __init__(self, base, pages):
        parts = urlsplit(base)
        if (parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parts.username or parts.password or parts.path not in {"", "/"} or parts.query or parts.fragment):
            raise ValueError("--base 必须指向本机漫卷")
        self.base = base.rstrip("/")
        self.pages = pages

    def get(self, endpoint, **params):
        return self.request(endpoint, params).json()

    def request(self, endpoint, params):
        response = requests.get(self.base + endpoint, params=params, timeout=(5, 120), allow_redirects=False)
        if response.status_code != 200:
            detail = ""
            if response.headers.get("Content-Type", "").startswith("application/json"):
                detail = response.json().get("error", "")
            raise ValueError(f"HTTP {response.status_code} {detail}".strip())
        return response

    def image(self, item, index):
        try:
            response = self.request("/api/image", {"id": item["id"], "page": index, "source": item["provider"],
                                                   "url": item["url"]})
            media = response.headers.get("Content-Type", "").partition(";")[0]
            if not media.startswith("image/"):
                raise ValueError(f"返回类型 {media or 'unknown'}")
            with Image.open(BytesIO(response.content)) as image:
                image.load()
                width, height = image.size
            return [index + 1, width, height, digest_bytes(response.content)]
        except READ_ERRORS as error:
            return [index + 1, str(error)]

    def chapter(self, item):
        proof = {key: item.get(key) for key in ("id", "url", "title", "series_url", "language", "scope", "layout",
                                               "previous", "next", "previous_label", "next_label", "saved", "count")}
        if item.get("mode") != "image" or type(item.get("count")) is not int or item["count"] < 1:
            return {**proof, "state": "unread", "error": "章节接口未返回漫画图页"}
        if item.get("displayable") is False:
            return {**proof, "state": "unread", "error": "阅读器标记这个章节无法展示"}
        results = []
        for start in range(0, item["count"], 8):
            batch = list(self.pages.map(lambda n: self.image(item, n), range(start, min(item["count"], start + 8))))
            results.extend(batch)
            if len(batch) > 1 and all(len(row) == 2 and temporary_error(row[1]) for row in batch):
                break
        good = [page for page in results if len(page) == 4]
        seen = set()
        duplicates = set(item.get("page_repeats") or ())
        for index, _, _, digest in good:
            if digest in seen:
                duplicates.add(index)
            seen.add(digest)
        small = [index for index, w, h, _ in good if (w if item.get("layout") == "scroll" else min(w, h)) < 160]
        flags = {"small_pages": small, "duplicate_pages": sorted(duplicates),
                 "attempted_pages": len(results), "pending_pages": item["count"] - len(results)}
        all_decoded = len(good) == item["count"]
        state = ("preview" if item.get("scope") == "preview" else "decoded") if all_decoded and not duplicates else "unread"
        if state == "decoded" and item.get("saved"):
            state = "saved"
        return {**proof, "state": state, "pages": results, **flags}

    def directory(self, source, initial, working_url):
        items = []
        page_evidence = {}
        queued = {initial.get("directory_page") or 1}
        current = initial
        number = min(queued)
        while True:
            page_chapters = current.get("chapters", [])
            exposed = current.get("directory_pages") or current.get("pages") or []
            page_evidence[number] = {"chapters": len(page_chapters), "linked_pages": exposed,
                                     **{key: current[key] for key in DIRECTORY_FLAGS if key in current}}
            if current.get("restricted_chapters"):
                page_evidence[number]["restricted_chapters"] = current["restricted_chapters"]
            items.extend((number, chapter) for chapter in page_chapters)
            queued.update(page for page in exposed if type(page) is int and 1 <= page <= 9999)
            pending = queued - page_evidence.keys()
            if not pending:
                break
            number = min(pending)
            # Report failed directory pages and continue any other advertised pages.
            while pending:
                try:
                    current = self.get("/api/contents", source=source, url=working_url, page=number)
                    if current.get("page", current.get("directory_page", number)) != number:
                        raise ValueError("返回目录页码不符")
                    break
                except READ_ERRORS as error:
                    page_evidence[number] = {"error": str(error)}
                    pending.remove(number)
                    if pending:
                        number = min(pending)
            if not pending:
                break
        return items, page_evidence


def navigation(proofs):
    if len(proofs) < 2:
        return {"state": "single-entry" if proofs else "unknown", "mismatches": []}
    links = [proof.get("url") or proof["listed_url"] for proof in proofs]
    possible = []
    for seq in (proofs, proofs[::-1]):
        ids = [proof.get("url") or proof["listed_url"] for proof in seq]
        problems = []
        for n, proof in enumerate(seq):
            for step, field in ((-1, "previous"), (1, "next")):
                expected = ids[n + step] if 0 <= n + step < len(ids) else ""
                actual = proof.get(field) or ""
                if actual != expected:
                    problems.append({"chapter": ids[n], "link": field, "actual": actual, "expected": expected})
        possible.append(problems)
    if len(set(links)) != len(links):
        return {"state": "ambiguous", "mismatches": []}
    problems = min(possible, key=len)
    return {"state": "mismatch" if problems else "ok", "mismatches": problems}


def inspect_candidate(reader, db, title_key, candidate, retry):
    source, work, target = (candidate[key] for key in ("source", "url", "target"))
    report = {**candidate, "state": "catalog_only", "checked_at": timestamp()}
    if not target:
        return report
    try:
        item = reader.get("/api/chapter", source=source, url=target)
        direct = item.get("mode") == "image"
        directory = item
        directory_url = item.get("series_url") or work
        directory_error = ""
        if direct:
            try:
                directory = reader.get("/api/contents", source=source, url=directory_url, page=1)
            except READ_ERRORS as error:
                directory_error = str(error)
                directory = {}
        elif item.get("mode") != "chapters":
            return {**report, "state": "unread", "error": "作品接口未返回漫画章节目录"}
        else:
            directory_url = item.get("series_url") or item.get("url") or target
        if direct and not directory.get("chapters"):
            items, pages = [(0, {"url": target, "title": item.get("title"), "lang": item.get("language")})], {}
        else:
            items, pages = reader.directory(source, directory, directory_url)
    except READ_ERRORS as error:
        message = str(error)
        state = "restricted_or_unavailable" if any(marker in message for marker in ACCESS_ERRORS) else "unread"
        return {**report, "state": state, "error": message}

    cached = {chapter: json.loads(evidence) for chapter, evidence in db.execute(
        "SELECT chapter,evidence FROM chapters WHERE title_key=? AND source=? AND work=?", (title_key, source, work))}
    proofs = []
    seen = set()
    duplicate_links = []
    consecutive_timeouts = 0
    for page, entry in items:
        url = entry.get("url", "")
        if not url:
            proofs.append({"state": "unread", "directory_page": page, "listed_url": "", "error": "目录条目缺少地址"})
            continue
        if url in seen:
            duplicate_links.append(url)
            continue
        seen.add(url)
        expected = entry.get("expected_pages")
        if type(expected) is not int or expected < 1:
            expected = None
        prior = cached.get(url)
        if prior and (not retry or prior["state"] == "decoded" and not
                      (prior.get("small_pages") or prior.get("duplicate_pages")) and
                      (expected is None or prior.get("count") == expected)):
            proof = prior
        elif consecutive_timeouts >= 2:
            proof = {"state": "deferred", "error": "同一作品连续两话遇到临时错误，待复测"}
        else:
            try:
                current = item if direct and url == target else reader.get("/api/chapter", source=source, url=url)
                proof = reader.chapter(current)
            except READ_ERRORS as error:
                proof = {"state": "unread", "error": str(error)}
            db.execute("INSERT OR REPLACE INTO chapters VALUES (?,?,?,?,?)",
                       (title_key, source, work, url, encoded(proof)))
            db.commit()
        failures = [row[1] for row in proof.get("pages", []) if len(row) == 2]
        if proof["state"] != "deferred":
            timed_out = temporary_error(proof.get("error", "")) or (
                failures and len(failures) == len(proof["pages"]) and all(map(temporary_error, failures)))
            consecutive_timeouts = consecutive_timeouts + 1 if timed_out else 0
        if expected is not None:
            proof = {**proof, "expected_pages": expected}
            if proof["state"] in {"decoded", "preview", "saved"} and proof.get("count") != expected:
                proof.update(state="unread", error=f"原站目录标为 {expected} 页，漫卷返回 {proof.get('count')} 页")
        proofs.append({**proof, "directory_page": page, "listed_title": entry.get("title"),
                       "listed_language": entry.get("lang"), "listed_url": url,
                       **{key: entry[key] for key in ("number", "volume") if key in entry}})
    scopes = [proof["state"] for proof in proofs]
    body = sum(proof["state"] == "decoded" and not proof.get("duplicate_pages") for proof in proofs)
    hints = {key: directory[key] for key in DIRECTORY_FLAGS if key in directory}
    order = navigation(proofs)
    identities_match = all(
        proof.get("series_url") and proof["series_url"] in {work, directory_url, target}
        for proof in proofs)
    duplicates = any(proof.get("small_pages") or proof.get("duplicate_pages") for proof in proofs)
    canonical = [proof.get("url") or proof["listed_url"] for proof in proofs]
    chapter_images = [tuple(page[3] for page in proof.get("pages", []) if len(page) == 4) for proof in proofs]
    chapter_reuse = len(chapter_images) != len(set(chapter_images))
    editions = {proof.get("listed_language") or proof.get("language") for proof in proofs}
    chapter_identities_match = all(
        not proof.get("listed_title") or normalize(proof.get("title") or "") == normalize(proof["listed_title"])
        for proof in proofs)
    pages_ok = bool(pages) and not any("error" in page or page.get("directory_complete") is False
                                       or page.get("feed_complete") is False for page in pages.values())
    all_listed = body == len(proofs) and body > 0 and pages_ok and not duplicate_links and len(set(canonical)) == len(canonical)
    has_restricted = any(page.get("restricted_count") or page.get("restricted") for page in pages.values())
    complete = (all_listed and hints.get("complete_directory") is True and not hints.get("public_archive")
                and not has_restricted
                and len(editions) == 1 and identities_match and chapter_identities_match
                and not duplicates and not chapter_reuse and
                (order["state"] == "ok" or order["state"] == "single-entry" and
                 not proofs[0].get("previous") and not proofs[0].get("next")))
    state = ("complete_candidate" if complete else "all_listed_decoded" if all_listed else
             "chapter" if body else "preview" if "preview" in scopes else
             "saved_only" if "saved" in scopes else "deferred" if "deferred" in scopes else
             "restricted_or_unavailable" if has_restricted and not proofs else "unread")
    return {**report, "state": state, "directory_url": directory_url, "directory_error": directory_error,
            "directory_pages": pages, "directory_flags": hints, "duplicate_chapter_links": duplicate_links,
            "body_chapters": body, "chapter_count": len(proofs), "navigation": order,
            "series_identity_matches": identities_match, "chapter_titles_match": chapter_identities_match,
            "reused_chapter_images": chapter_reuse, "chapters": proofs}


def work_shard(args):
    file_data = args.manifest.read_bytes()
    rows = file_data.decode("utf-8").splitlines()
    header = json.loads(rows[0])
    if header.get("schema") != SCHEMA or header.get("type") != "manifest" or header["titles"] != len(rows) - 1:
        raise ValueError("分片格式不正确或条目不全")
    init_results(args.results, header, digest_bytes(file_data))
    with sqlite3.connect(args.results) as db:
        finished = {key for key, in db.execute("SELECT title_key FROM results")}
        if args.retry:
            for key, evidence in db.execute("SELECT title_key,evidence FROM results"):
                if any(result["target"] and not result["state"] == "complete_candidate"
                       for result in json.loads(evidence)["sources"]):
                    finished.discard(key)
    jobs = (job for job in map(json.loads, rows[1:]) if job["title_key"] not in finished)
    if args.limit:
        jobs = islice(jobs, args.limit)
    with ThreadPoolExecutor(max_workers=args.page_workers) as pages, ThreadPoolExecutor(max_workers=args.workers) as pool:
        reader = Reader(args.base, pages)
        reader.get("/health")
        def run(job):
            key = job["title_key"]
            with sqlite3.connect(args.results, timeout=60) as db:
                outputs = [inspect_candidate(reader, db, key, row, args.retry) for row in job["candidates"]]
                result = {"type": "title", "title_key": key, "in_baseline": job["in_baseline"], "sources": outputs}
                db.execute("INSERT OR REPLACE INTO results VALUES (?,?)", (key, encoded(result)))
            return result
        while batch := list(islice(jobs, args.workers)):
            for result in pool.map(run, batch):
                print(encoded({"title_key": result["title_key"], "sources": [
                    [source["source"], source["state"], source.get("body_chapters", 0)] for source in result["sources"]]}),
                      flush=True)


def export_results(args):
    with sqlite3.connect(args.results.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        header = json.loads(metadata["manifest"])
        count = db.execute("SELECT count(*) FROM results").fetchone()[0]
        with args.output.open("x", encoding="utf-8", newline="\n") as file:
            file.write(encoded({**header, "type": "results", "manifest_sha256": metadata["manifest_sha256"],
                                "exported_at": timestamp(), "finished_titles": count}) + "\n")
            for evidence, in db.execute("SELECT evidence FROM results ORDER BY title_key"):
                file.write(evidence + "\n")
    print(encoded({"exported_titles": count, "assigned_titles": header["titles"], "output": str(args.output.resolve())}))


def shard_status(args):
    for path in args.results:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            db.execute("BEGIN")
            metadata = dict(db.execute("SELECT key,value FROM metadata"))
            header = json.loads(metadata["manifest"])
            returned = db.execute("SELECT count(*) FROM results").fetchone()[0]
            chapter_states = dict(db.execute(
                "SELECT json_extract(evidence,'$.state'),count(*) FROM chapters GROUP BY 1"))
        print(encoded({"file": str(path), "shard": header["shard"], "manifest_sha256": metadata["manifest_sha256"],
                       "assigned_titles": header["titles"], "returned_titles": returned,
                       "pending_titles": header["titles"] - returned, "chapter_checkpoints": chapter_states}))


def summarize_results(args):
    counts = {"reports": 0, "assigned_titles": 0, "returned_titles": 0, "with_body": 0,
              "all_listed_decoded": 0, "complete_candidates": 0}
    checked = set()
    baseline_hash = None
    for path in args.reports:
        with path.open(encoding="utf-8") as file:
            report = json.loads(file.readline())
            index = report["shard"]
            raw = (args.manifests / f"shard-{index:04d}.jsonl").read_bytes()
            rows = iter(raw.decode("utf-8").splitlines())
            manifest = json.loads(next(rows))
            if (report.get("schema") != SCHEMA or report.get("type") != "results" or index in checked or
                    report.get("manifest_sha256") != digest_bytes(raw) or
                    any(report.get(key) != value for key, value in manifest.items() if key != "type") or
                    baseline_hash not in {None, manifest["baseline_sha256"]}):
                raise ValueError(f"分片重复或结果与快照不符：{path}")
            checked.add(index)
            baseline_hash = manifest["baseline_sha256"]
            counts["reports"] += 1
            counts["assigned_titles"] += manifest["titles"]
            jobs = {job["title_key"]: job for job in map(json.loads, rows)}
            returned = 0
            for result in map(json.loads, file):
                job = jobs.pop(result["title_key"], None)
                fields = ("source", "url", "target", "title")
                entries = result["sources"]
                if (not job or result.get("type") != "title" or job["in_baseline"] != result["in_baseline"] or
                        [{key: item[key] for key in fields} for item in entries] != job["candidates"]):
                    raise ValueError(f"返回了重复、未知或缺少来源记录的题名：{result['title_key']}")
                states = {item["state"] for item in entries}
                returned += 1
                counts["with_body"] += bool(states & {"chapter", "all_listed_decoded", "complete_candidate"})
                counts["all_listed_decoded"] += bool(states & {"all_listed_decoded", "complete_candidate"})
                counts["complete_candidates"] += "complete_candidate" in states
            if returned != report["finished_titles"]:
                raise ValueError(f"结果条数不符：{path}")
            counts["returned_titles"] += returned
    counts["baseline_sha256"] = baseline_hash
    counts["reports_missing"] = len(list(args.manifests.glob("shard-*.jsonl"))) - len(checked)
    print(encoded(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("make", help="生成固定题名分片")
    make.add_argument("output", type=Path)
    make.add_argument("--db", type=Path, default=ROOT / "catalog-audit.sqlite3")
    make.add_argument("--shards", type=int, default=128)
    make.add_argument("--source", action="append")
    make.add_argument("--title", action="append", help="只派发指定题名，可重复指定")
    make.add_argument("--include-new", action="store_true", help="同时分片基线外新增漫画")
    run = commands.add_parser("run", help="验证本机服务，续跑结果 SQLite")
    run.add_argument("manifest", type=Path)
    run.add_argument("results", type=Path)
    run.add_argument("--base", default="http://127.0.0.1:8765")
    run.add_argument("--workers", type=int, default=2)
    run.add_argument("--page-workers", type=int, default=4)
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--retry", action="store_true")
    export = commands.add_parser("export", help="导出可回传的 JSONL 证据")
    export.add_argument("results", type=Path)
    export.add_argument("output", type=Path)
    status = commands.add_parser("status", help="查看分片题名进度和已保存的章节检查点")
    status.add_argument("results", type=Path, nargs="+")
    summary = commands.add_parser("summarize", help="校验返回分片的归属并统计验收候选")
    summary.add_argument("manifests", type=Path)
    summary.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args()
    if args.command == "make" and not 1 <= args.shards <= 4096:
        parser.error("--shards 范围为 1–4096")
    if args.command == "run" and (not 1 <= args.workers <= 8 or not 1 <= args.page_workers <= 16 or args.limit < 0):
        parser.error("并发与上限参数超出允许范围")
    commands_by_name = {"make": make_shards, "run": work_shard, "export": export_results,
                        "status": shard_status, "summarize": summarize_results}
    commands_by_name[args.command](args)


if __name__ == "__main__":
    main()
