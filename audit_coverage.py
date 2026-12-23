"""Check search and actual reader payloads against fixed publisher release records."""

import argparse
import gzip
import hashlib
import json
import math
import random
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

from providers import sf_reading_order
from server import CATALOGS, SOURCES, load_index, normalize, searched
from publisher_catalogs import KADOKAWA_LABELS

ROOT = Path(__file__).resolve().parent
PAGE_CHECKS = ThreadPoolExecutor(max_workers=8)
MILESTONES = (
    ("废柴风纪委员和迷你裙JK", "comic"), ("一拳超人", "comic"), ("终末的女武神", "comic"),
    ("少女终末旅行", "comic"), ("怪怪守护神", "comic"), ("神之塔", "comic"),
    ("葬送的芙莉莲", "comic"), ("间谍过家家", "comic"), ("链锯人", "comic"), ("进击的巨人", "comic"),
    ("今天的魔女小姐也在努力活着", "novel"), ("想要成为影之实力者", "novel"),
    ("小书痴的下克上", "novel"), ("狼与香辛料", "novel"), ("无职转生", "novel"), ("药屋少女的呢喃", "novel"),
)


def sample(per_period, catalog_keys=None):
    catalog = json.loads(gzip.decompress((ROOT / "publisher-catalogs.json.gz").read_bytes()))
    milestones = MILESTONES if catalog_keys is None else (
        ("游戏人生", "novel"), ("游戏人生", "comic"), ("游戏人生 第二章 东部联合篇", "comic"),
    )
    selection = [{"label": "回归样本", "query": q, "kind": kind, "period": ""} for q, kind in milestones]
    rng = random.Random(20261206)
    seen = set()
    for source, rows in sorted(catalog.items()):
        if catalog_keys is not None and source not in catalog_keys:
            continue
        buckets = {}
        for title, url, kind, _, date, *_ in rows:
            if date and date > "2026-12":
                continue
            period = f"{int(date[:4]) // 5 * 5}–{int(date[:4]) // 5 * 5 + 4}" if date else "目录未列年份"
            buckets.setdefault(period, []).append((title, url, kind, date))
        for period, entries in sorted(buckets.items()):
            choices = sorted(entries)
            rng.shuffle(choices)
            added = 0
            for title, url, kind, date in choices:
                key = normalize(title)
                if key in seen:
                    continue
                seen.add(key)
                selection.append({"label": CATALOGS[source][0], "query": title, "kind": kind,
                                  "period": period, "released": date, "evidence": url})
                added += 1
                if added == per_period:
                    break
    return selection


def search(base, test):
    items, failures = [], []
    with requests.get(base + "/api/search", params={"q": test["query"], "catalog": 1}, stream=True,
                      timeout=(5, 55)) as response:
        response.raise_for_status()
        for raw in response.iter_lines(chunk_size=1024):
            event = json.loads(raw)
            if event["type"] == "source":
                if event.get("error"):
                    failures.append(event["source"] + " " + event["error"])
                items.extend(item for item in event["items"] if item["kind"] == test["kind"])
    return items, failures


def verify_series(base, source, url, item, chapters, public_archive, checkpoints, chapter_budget, retry_unread):
    chapter_urls = [chapter["url"] for chapter in chapters]
    if len(set(chapter_urls)) != len(chapter_urls):
        raise ValueError("目录包含重复章节链接")
    saved = {}
    if checkpoints is not None:
        saved = {target: json.loads(evidence) for target, evidence in checkpoints.execute(
            "SELECT chapter,evidence FROM series_checks WHERE source=? AND work=? ORDER BY rowid", (source, url))}
    neighbours = {target: [chapter_urls[index - 1] if index else "",
                           chapter_urls[index + 1] if index + 1 < len(chapter_urls) else ""]
                  for index, target in enumerate(chapter_urls)}
    verify_order = public_archive or source in {"nami", "zaimanhua"}
    completed = {target: proof for target, proof in saved.items() if target in neighbours
                 and "fingerprint" in proof and (not verify_order or proof.get("adjacent") == neighbours[target])}
    targets = [target for target in chapter_urls if target not in saved]
    retries = [target for target in saved if target in neighbours and target not in completed]
    targets = retries + targets if retry_unread else targets + retries
    failed = ""
    for target in targets[:chapter_budget or None]:
        try:
            proof = verify(base, source, target, all_pages=True, expected_work=url)
            if verify_order and proof["adjacent"] != neighbours[target]:
                raise ValueError(f"前后章节与同一版本的目录顺序不符（{target}）")
            completed[target] = proof
        except (requests.RequestException, KeyError, ValueError, OSError, Image.DecompressionBombError) as exc:
            if checkpoints is None:
                raise
            failed = failed or str(exc)
            proof = {"error": str(exc)}
        if checkpoints is not None:
            checkpoints.execute("INSERT OR REPLACE INTO series_checks VALUES (?,?,?,?)",
                                (source, url, target, json.dumps(proof, ensure_ascii=False)))
            checkpoints.commit()
    if len(completed) != len(chapter_urls):
        progress = {"decoded_chapters": len(completed), "total_chapters": len(chapter_urls),
                    "public_archive": public_archive, "error": failed}
        first = next((completed[target] for target in chapter_urls if target in completed), None)
        if first:
            return {**{key: value for key, value in first.items() if key not in {"fingerprint", "adjacent"}},
                    "series_progress": progress}, None
        return None, progress
    proofs = [completed[target] for target in chapter_urls]
    if len({proof["fingerprint"] for proof in proofs}) != len(proofs):
        raise ValueError("目录含内容完全相同的章节")
    return {"url": proofs[0]["url"], "type": "image",
            "scope": "chapter" if public_archive else "complete-series", "work": url,
            "public_archive": public_archive, "language": item.get("language"), "chapter_count": len(proofs),
            "total_pages": sum(proof["decoded"] for proof in proofs),
            "chapters": [{k: v for k, v in proof.items() if k not in {"fingerprint", "adjacent"}} for proof in proofs]}, None


def verify_wuxia_archive(base, url, first, checkpoints, chapter_budget):
    volumes = []
    chapters = []
    for number in first["directory_pages"]:
        directory = first
        if number != first["directory_page"]:
            try:
                response = requests.get(base + "/api/contents", params={"source": "wuxia", "url": url, "page": number},
                                        timeout=(5, 65))
                directory = response.json()
                if not response.ok:
                    raise ValueError(directory.get("error", f"HTTP {response.status_code}"))
            except (requests.RequestException, ValueError) as exc:
                volumes.append({"page": number, "directory_complete": False, "error": str(exc)})
                continue
        rows = directory["chapters"]
        volumes.append({"page": number, "listed_open": len(rows), "restricted": directory["restricted_count"],
                        "directory_complete": directory.get("directory_complete") is True})
        chapters.extend(row["url"] for row in rows)
    if len(chapters) != len(set(chapters)):
        raise ValueError("分卷目录包含重复的章节链接")
    saved = {}
    if checkpoints is not None:
        saved = {target: json.loads(evidence) for target, evidence in checkpoints.execute(
            "SELECT chapter,evidence FROM series_checks WHERE source='wuxia' AND work=?", (url,))}
    pending = [target for target in chapters if target not in saved]
    pending.extend(target for target in chapters if target in saved and "fingerprint" not in saved[target])
    for target in pending[:chapter_budget or None]:
        try:
            proof = verify(base, "wuxia", target, expected_work=url)
        except (requests.RequestException, KeyError, ValueError, OSError) as exc:
            proof = {"error": str(exc)}
        saved[target] = proof
        if checkpoints is not None:
            checkpoints.execute("INSERT OR REPLACE INTO series_checks VALUES ('wuxia',?,?,?)",
                                (url, target, json.dumps(proof, ensure_ascii=False)))
            checkpoints.commit()
    decoded = {target: saved[target] for target in chapters if "fingerprint" in saved.get(target, {})}
    if not decoded:
        raise ValueError("分卷目录没有通过正文核验的公开章节")
    first_proof = next(iter(decoded.values()))
    links_match = True
    for i, target in enumerate(chapters):
        if target not in decoded:
            continue
        expected = (chapters[i - 1] if i else "", chapters[i + 1] if i + 1 < len(chapters) else "")
        # A locked chapter may interrupt the public sequence.
        links_match &= all(not actual or actual == neighbour for actual, neighbour in zip(decoded[target]["adjacent"], expected))
    return {**{k: v for k, v in first_proof.items() if k not in {"fingerprint", "adjacent"}}, "work": url,
            "archive": {"decoded_chapters": len(decoded), "listed_open": len(chapters), "volumes": volumes,
                        "links_match": links_match, "all_public_decoded": len(decoded) == len(chapters)
                        and all(row["directory_complete"] for row in volumes)
                        and len({proof["fingerprint"] for proof in decoded.values()}) == len(decoded)}}


def verify(base, source, url, *, one_shot=False, all_pages=False, complete_series=False, expected_work="",
           checkpoints=None, chapter_budget=0, retry_unread=False):
    endpoint = url.replace("/reader?local=", "/api/local?id=", 1) if source == "local" else "/api/chapter"
    params = None if source == "local" else {"source": source, "url": url}
    manifest_timeout = {"dm5": 75, "jisu": 75, "manhuaren": 70, "manwa": 110}.get(source, 45)
    response = requests.get(base + endpoint, params=params, timeout=(5, manifest_timeout))
    item = response.json()
    if not response.ok:
        raise ValueError(item.get("error", f"HTTP {response.status_code}"))
    if item["mode"] == "chapters":
        incomplete = ""
        series_progress = None
        if source == "wuxia" and complete_series and item.get("directory_pages"):
            try:
                return verify_wuxia_archive(base, url, item, checkpoints, chapter_budget)
            except (requests.RequestException, KeyError, ValueError, OSError) as exc:
                incomplete = str(exc)
        complete_chapters = item["chapters"] if item.get("complete_directory") is True else item.get("complete_chapters")
        public_archive = not complete_chapters and item.get("public_archive") is True
        if public_archive:
            complete_chapters = item["chapters"]
        if complete_series and complete_chapters:
            try:
                proof, series_progress = verify_series(base, source, url, item, complete_chapters, public_archive,
                                                       checkpoints, chapter_budget, retry_unread)
                if proof:
                    return proof
            except (requests.RequestException, KeyError, ValueError, OSError, Image.DecompressionBombError) as exc:
                incomplete = str(exc)
        complete = (one_shot and item["chapters"] and item.get("feed_complete") is True
                    and all(chapter["number"] in {None, "", "1"} for chapter in item["chapters"]))
        errors = []
        preview = None
        chapters = sf_reading_order(item["chapters"]) if source == "sf" else item["chapters"]
        for chapter in chapters[:3]:
            try:
                proof = verify(base, source, chapter["url"], all_pages=complete or all_pages)
                if complete and proof["type"] == "image" and proof["scope"] == "chapter":
                    proof.update(scope="complete-series", language=chapter["lang"], work=url)
                if incomplete:
                    proof["complete_series_error"] = incomplete
                if series_progress:
                    proof["series_progress"] = series_progress
                if proof["scope"] == "preview":
                    if preview is None:
                        preview = proof
                    continue
                return proof
            except (requests.RequestException, KeyError, ValueError, OSError) as exc:
                errors.append(str(exc))
        if preview:
            return preview
        raise ValueError("；".join(errors) or "目录没有章节")
    expected_mode, expected_scope = ("text", "novel-chapter") if source == "wuxia" else ("image", "chapter")
    if expected_work and (item["mode"] != expected_mode or item.get("series_url") != expected_work
                          or item.get("scope") != expected_scope):
        raise ValueError(f"该章节未返回同一版本的正文（{url}）")
    if item["mode"] == "text":
        if len(item["text"].strip()) < 150:
            raise ValueError("正文不足 150 个字符")
        scope = "web-original" if source in {"kaku", "kakupublished", "estar"} else "text"
        proof = {"url": item["url"], "type": "text", "characters": len(item["text"]), "scope": item.get("scope") or scope}
        if expected_work:
            proof["fingerprint"] = hashlib.sha256(item["text"].strip().encode()).hexdigest()
            proof["adjacent"] = [item.get("previous") or "", item.get("next") or ""]
        return proof
    count = item["count"]
    if count < 1:
        raise ValueError("章节没有图像页面")
    if item.get("page_repeats"):
        pages = "、".join(map(str, item["page_repeats"][:8]))
        raise ValueError(f"原站返回重复图页（第 {pages} 页，{url}）")
    full_chapter = all_pages or count <= 3

    def decode_page(page):
        result = requests.get(base + "/api/image", params={"id": item["id"], "page": page,
                              "source": source, "url": item["url"]}, timeout=(5, 35))
        if not result.ok:
            detail = ""
            if result.headers.get("Content-Type", "").startswith("application/json"):
                detail = result.json().get("error", "")
            raise ValueError(f"第 {page + 1} 页（{item['url']}）：{detail or f'HTTP {result.status_code}'}")
        with Image.open(BytesIO(result.content)) as image:
            if (image.width if item.get("layout") == "scroll" else min(image.size)) < 160:
                raise ValueError("图像尺寸过小")
            image.load()
        if full_chapter:
            return hashlib.sha256(result.content).digest()

    indexes = range(count) if full_chapter else (0, count // 2, count - 1)
    proof = {"url": item["url"], "type": "image", "total_pages": count, "decoded": len(indexes),
             "scope": item.get("scope") or "chapter"}
    if full_chapter:
        digests = []
        for start in range(0, count, 6):
            digests.extend(PAGE_CHECKS.map(decode_page, indexes[start:start + 6]))
        if len(set(digests)) != count:
            raise ValueError(f"逐页核验发现重复图像（{url}）")
        if expected_work:
            proof["fingerprint"] = hashlib.sha256(b"".join(digests)).hexdigest()
            proof["adjacent"] = [item.get("previous") or "", item.get("next") or ""]
    else:
        for page in indexes:
            decode_page(page)
    return proof


def check(base, test):
    started = time.monotonic()
    result = dict(test, found=False, read=None, errors=[])
    try:
        items, failures = search(base, test)
        result["source_errors"] = failures
        exact = [item for item in items if item["url"] == test.get("evidence") or
                 (item["score"] >= 99 and not item.get("related") and not item.get("volume_match")
                  and not item["source"].startswith("pixiv"))]
        result["found"] = bool(exact)
        result["candidates"] = len(exact)
        for item in exact:
            if not item["reader"] and not item.get("compatible"):
                continue
            source = item["source"]
            try:
                proof = {"source": source, **verify(base, source, item["read"] or item["url"])}
                if proof["scope"] != "preview":
                    result["read"] = proof
                    break
                if not result["read"]:
                    result["read"] = proof
            except (requests.RequestException, KeyError, ValueError, OSError) as exc:
                result["errors"].append(f"{source} {exc}")
    except (requests.RequestException, ValueError) as exc:
        result["errors"].append(str(exc))
    result["seconds"] = round(time.monotonic() - started, 2)
    return result


def summarize(tests):
    counts = Counter()
    for item in tests:
        for group in ("all", item["kind"], item["label"]):
            counts[group, "count"] += 1
            counts[group, "found"] += bool(item["found"])
            counts[group, "readable"] += bool(item["read"])
            if item["read"]:
                counts[group, item["read"]["scope"]] += 1
    groups = {}
    for (group, key), count in counts.items():
        groups.setdefault(group, {})[key] = count
    return groups


def publisher_years(db):
    dated = defaultdict(Counter)
    undated = Counter()
    for source, year, count in db.execute("SELECT source,substr(released,1,4),count(*) FROM records GROUP BY 1,2"):
        if source not in CATALOGS or source in {"narou", "kakupublished"}:
            continue
        if re.fullmatch(r"[12]\d{3}", year or ""):
            dated[source][int(year)] = count
        else:
            undated[source] += count
    results = {}
    for source in sorted(dated.keys() | undated.keys()):
        years = dated[source]
        first, last = (min(years), max(years)) if years else (None, None)
        results[source] = {"catalog_url": CATALOGS[source][1], "first_recorded_year": first,
                           "last_recorded_year": last, "records_by_year": dict(sorted(years.items())),
                           "years_without_records": [year for year in range(first, last + 1) if year not in years] if years else [],
                           "undated_records": undated[source]}
    return results


def fully_decoded_image_chapter(proof):
    return (proof.get("type") == "image" and proof.get("scope") in {"chapter", "complete-series"}
            and (proof.get("total_pages") or 0) > 0 and proof.get("decoded") == proof["total_pages"])


def title_evidence(db):
    scopes = defaultdict(set)
    body = defaultdict(set)
    sampled = defaultdict(set)
    public = defaultdict(set)
    rows = db.execute("""SELECT kind,title,status,evidence FROM records
        WHERE found=1 AND target<>'' AND status IN
            ('chapter','novel-chapter','web-original','preview','full-text','complete-series','full-volume')""")
    for kind, title, status, evidence in rows:
        key = normalize(title)
        if not key:
            continue
        if kind == "comic" and status in {"chapter", "complete-series"}:
            proof = json.loads(evidence) if evidence else {}
            chapters = proof.get("chapters") or [proof]
            if any(fully_decoded_image_chapter(chapter) for chapter in chapters):
                body[kind].add(key)
                if (status == "complete-series" or proof.get("public_archive")) and all(
                        fully_decoded_image_chapter(chapter) for chapter in chapters):
                    public[kind].add(key)
                elif status == "complete-series":
                    status = "chapter"
            elif any(chapter.get("scope") == "chapter" and (chapter.get("decoded") or 0) > 0
                     for chapter in chapters):
                status = "sampled-chapter"
                sampled[kind].add(key)
            else:
                continue
        elif kind == "novel" and status in {"novel-chapter", "web-original", "full-volume"}:
            body[kind].add(key)
            proof = json.loads(evidence) if evidence else {}
            if status == "full-volume" or proof.get("archive", {}).get("all_public_decoded") is True:
                public[kind].add(key)
        scopes[kind, status].add(key)
    return scopes, {kind: len(keys) for kind, keys in body.items()}, {
        kind: len(keys - body[kind]) for kind, keys in sampled.items()
    }, {kind: len(keys) for kind, keys in public.items()}


def audit_catalogs(base, output, collections, limit, refresh_unread=False, inventory_only=False, titles=(), recheck=False,
                   complete_series=False, freeze_baseline=False, chapter_budget=0, nami_completed=False):
    inventory = {}
    candidates = {}
    one_shots = set()
    finished_nami = set()
    requested_titles = {normalize(title) for title in titles}
    for source, entries in load_index().items():
        if source not in SOURCES or collections and source not in collections:
            continue
        for key, row in entries:
            title, url, kind = row[:3]
            inventory[source, url] = (title, kind, row[4] if source in CATALOGS or source == "dex" else "")
            if source == "dex" and row[5] in {None, "", "1"}:
                one_shots.add(url)
            if source == "nami" and len(row) >= 6 and row[5] is True:
                finished_nami.add(url)
            if (source, key) not in candidates:
                candidates[source, key] = {item["url"]: item for item in searched(source, title, {key}, exact=True)["items"]}

    with sqlite3.connect(output) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS records (
            source TEXT, url TEXT, title TEXT, kind TEXT, released TEXT, found INTEGER, target TEXT,
            status TEXT DEFAULT 'pending', checked_at TEXT, evidence TEXT, PRIMARY KEY (source, url))""")
        if chapter_budget:
            db.execute("""CREATE TABLE IF NOT EXISTS series_checks (
                source TEXT, work TEXT, chapter TEXT, evidence TEXT, PRIMARY KEY (source, work, chapter))""")
        selected = []
        for (source, url), (title, kind, released) in inventory.items():
            row = candidates.get((source, normalize(title)), {}).get(url)
            target = (row["read"] or url) if row and row["reader"] else ""
            selected.append((source, url, title, kind, released, int(bool(row)), target))
        db.executemany("""INSERT INTO records (source,url,title,kind,released,found,target) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT (source,url) DO UPDATE SET title=excluded.title, kind=excluded.kind, released=excluded.released,
            found=excluded.found, target=excluded.target,
            status=CASE WHEN records.target=excluded.target THEN records.status ELSE 'pending' END,
            checked_at=CASE WHEN records.target=excluded.target THEN records.checked_at END,
            evidence=CASE WHEN records.target=excluded.target THEN records.evidence END""", selected)
        active_keys = set(inventory)
        stale_keys = [(source, url) for source, url in db.execute("SELECT source,url FROM records")
                      if (not collections or source in collections) and (source, url) not in active_keys]
        db.executemany("DELETE FROM records WHERE source=? AND url=?", stale_keys)
        db.commit()
        statuses = {(s, u): (status, checked or "") for s, u, status, checked in db.execute(
            "SELECT source,url,status,checked_at FROM records")}
        eligible = {status for status, _ in statuses.values()} - {"pending"} if recheck else {"pending"}
        if refresh_unread:
            eligible.add("unread")
        resumable = set()
        if chapter_budget:
            eligible.difference_update({"complete-series", "full-volume"})
            if not recheck:
                resumable = set(db.execute("""SELECT DISTINCT checks.source,checks.work FROM series_checks checks
                    JOIN records ON records.source=checks.source AND records.url=checks.work
                    WHERE coalesce(json_extract(records.evidence,'$.public_archive'),0) <> 1
                    AND coalesce(json_extract(records.evidence,'$.archive.all_public_decoded'),0) <> 1"""))
        if nami_completed and not recheck:
            eligible.add("chapter")
        if complete_series and titles:
            eligible.update({"chapter", "novel-chapter"})
        pending = [row for row in selected if row[-1]
                   and (not requested_titles or normalize(row[2]) in requested_titles)
                   and (not nami_completed or row[1] in finished_nami)
                   and (statuses[row[:2]][0] in eligible
                        or (row[:2] in resumable and statuses[row[:2]][0] in {"chapter", "novel-chapter"}))]
        # Spread checks across catalogs and release years, including directories without dates.
        buckets = {}
        for row in sorted(pending, key=lambda x: (x[0], x[4], x[1])):
            retry = statuses[row[:2]][0] == "unread"
            buckets.setdefault((retry, row[0], row[4][:4]), []).append(row)
        rng = random.Random(20261206)
        for rows in buckets.values():
            rng.shuffle(rows)
            if nami_completed:
                rows.sort(key=lambda row: statuses[row[:2]][1], reverse=True)
        jobs = []
        if not inventory_only:
            for retry in (True, False):
                groups = {key: rows for key, rows in buckets.items() if key[0] == retry}
                while groups and (not limit or len(jobs) < limit):
                    for key in list(groups):
                        jobs.append(groups[key].pop())
                        if not groups[key]:
                            del groups[key]
                        if limit and len(jobs) >= limit:
                            break
        print(json.dumps({"catalog_records": len(selected), "remaining_with_reader": len(pending),
                          "queued_now": len(jobs)}, ensure_ascii=False), flush=True)

        def probe(row):
            source, url, _, kind, _, _, target = row
            try:
                options = {"one_shot": source == "dex" and url in one_shots,
                           "complete_series": complete_series, "all_pages": kind == "comic"}
                if chapter_budget:
                    with sqlite3.connect(output, timeout=30) as checkpoints:
                        proof = verify(base, source, target, **options, checkpoints=checkpoints,
                                       chapter_budget=chapter_budget, retry_unread=refresh_unread)
                else:
                    proof = verify(base, source, target, **options)
                status = proof["scope"]
                if status == "text" and kind == "classic":
                    status = "full-text"
            except (requests.RequestException, ValueError, KeyError, OSError, Image.DecompressionBombError) as exc:
                status, proof = "unread", {"error": str(exc)}
            return status, json.dumps(proof, ensure_ascii=False), source, url

        with ThreadPoolExecutor(max_workers=4) as pool:
            # Only enqueue a small number at once so cancellation leaves useful checkpoints.
            for start in range(0, len(jobs), 16):
                batch = [pool.submit(probe, row) for row in jobs[start:start + 16]]
                for future in as_completed(batch):
                    db.execute("UPDATE records SET status=?, checked_at=datetime('now'), evidence=? WHERE source=? AND url=?",
                               future.result())
                    db.commit()
        summary = {}
        for source, key, count in db.execute("""SELECT source, CASE
            WHEN found=0 THEN 'not-found' WHEN target='' THEN 'catalog-only' ELSE status END AS access, count(*)
            FROM records GROUP BY source,access"""):
            summary.setdefault(source, {})[key] = count
        totals = Counter()
        publisher_totals = Counter()
        for source, counts in summary.items():
            totals.update(counts)
            if source in CATALOGS:
                publisher_totals.update(counts)
        verified_titles, body_titles, sampled_titles, public_titles = title_evidence(db)
        work_records = db.execute("""SELECT kind, count(*),
            sum(CASE WHEN status IN ('complete-series','full-volume') THEN 1 ELSE 0 END)
            FROM records WHERE kind IN ('comic','novel')
                AND (released='' OR substr(released,1,7)<=strftime('%Y-%m','now')) GROUP BY kind""")
        complete = {kind: {"catalog_records": total, "verified_complete": verified,
                           "verified_percent": round(100 * verified / total, 3),
                           "needed_for_95_percent": math.ceil(total * .95)} for kind, total, verified in work_records}
        db.execute("""CREATE TABLE IF NOT EXISTS coverage_baseline (
            kind TEXT, title_key TEXT, PRIMARY KEY (kind, title_key)) WITHOUT ROWID""")
        if freeze_baseline and not db.execute("SELECT 1 FROM coverage_baseline LIMIT 1").fetchone():
            published = db.execute("""SELECT source,kind,title FROM records WHERE kind IN ('comic','novel')
                AND (released='' OR substr(released,1,7)<=strftime('%Y-%m','now'))""")
            publishers = CATALOGS.keys() - {"narou", "kakupublished"}
            baseline = {(kind, key) for source, kind, title in published
                        if (kind == "comic" or source in publishers) and (key := normalize(title))}
            db.executemany("INSERT INTO coverage_baseline VALUES (?,?)", sorted(baseline))
            db.commit()
        baseline_totals = Counter()
        baseline_verified = Counter()
        for kind, key in db.execute("SELECT kind,title_key FROM coverage_baseline"):
            baseline_totals[kind] += 1
            status = "complete-series" if kind == "comic" else "full-volume"
            if key in verified_titles.get((kind, status), ()):
                baseline_verified[kind] += 1
        fixed_coverage = {kind: {"titles": total, "verified_complete": baseline_verified[kind],
                                 "verified_percent": round(100 * baseline_verified[kind] / total, 4),
                                 "needed_for_95_percent": math.ceil(total * .95)}
                          for kind, total in baseline_totals.items()}
        report = {"records": sum(totals.values()), "status": totals, "publisher_records": sum(publisher_totals.values()),
                  "publisher_status": publisher_totals,
                  "publisher_release_years": publisher_years(db),
                  "verified_body_titles": body_titles, "sampled_only_titles": sampled_titles,
                  "verified_all_public_titles": public_titles,
                  "verified_title_counts": {kind: {status: len(titles) for (group, status), titles in verified_titles.items()
                                                    if group == kind} for kind in sorted({k for k, _ in verified_titles})},
                  "complete_coverage": complete, "fixed_title_coverage": fixed_coverage, "sources": summary}
        evidence_rows = db.execute("""SELECT source,title,evidence FROM records WHERE
            json_extract(evidence, '$.series_progress') IS NOT NULL OR json_extract(evidence, '$.public_archive') = 1
            OR json_extract(evidence, '$.archive') IS NOT NULL""")
        report["public_archives"] = []
        report["series_in_progress"] = []
        for source, title, evidence in evidence_rows:
            proof = json.loads(evidence)
            if archive := proof.get("archive"):
                report["public_archives"].append({"source": source, "title": title, **archive})
            elif progress := proof.get("series_progress"):
                report["series_in_progress"].append({"source": source, "title": title, **progress})
            elif proof.get("public_archive"):
                report["public_archives"].append({"source": source, "title": title, "chapters": proof["chapter_count"],
                                                   "pages": proof["total_pages"]})
        report_url = output.with_suffix(".summary.json")
        with tempfile.NamedTemporaryFile(dir=report_url.parent, suffix=".tmp", mode="w", encoding="utf-8",
                                         delete=False) as temporary:
            json.dump(report, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
        temporary_path = Path(temporary.name)
        try:
            temporary_path.replace(report_url)
        finally:
            temporary_path.unlink(missing_ok=True)
        print(json.dumps(report, ensure_ascii=False), flush=True)


def run():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--per-period", type=int, default=5)
    parser.add_argument("--kadokawa", action="store_true", help="生成四套角川文库与游戏人生的固定样本")
    parser.add_argument("--sample", type=Path, default=ROOT / "audit-sample.json")
    parser.add_argument("--output", type=Path, default=ROOT / "audit-results.json")
    parser.add_argument("--all-catalogs", action="store_true", help="清点完整索引并逐条核验已接通的内读入口")
    parser.add_argument("--db", type=Path, default=ROOT / "catalog-audit.sqlite3")
    parser.add_argument("--collection", nargs="+", help="指定目录键，省略时涵盖完整索引")
    parser.add_argument("--title", action="append", help="只核验目录中的指定题名，可重复指定")
    parser.add_argument("--limit", type=int, default=0, help="最多核验多少条正文，0 表示持续到队列处理完")
    parser.add_argument("--retry-unread", action="store_true", help="优先复测上次读取失败的记录")
    parser.add_argument("--recheck", action="store_true", help="使用当前适配器复测已核验的记录")
    parser.add_argument("--inventory-only", action="store_true", help="登记目录并刷新汇总，不请求正文")
    parser.add_argument("--complete-series", action="store_true", help="逐页核验章节，目录可确认完结时逐话核验同一版本")
    parser.add_argument("--chapter-budget", type=int, default=0, help="每部每轮最多检查的新章节数，自动续核上轮进度")
    parser.add_argument("--nami-completed", action="store_true", help="优先核验 NamiComi 目录标记为完结的作品")
    parser.add_argument("--freeze-baseline", action="store_true", help="首次登记全目录时固定已发行书目的规范化题名")
    args = parser.parse_args()
    if args.chapter_budget < 0 or (args.chapter_budget and not (args.all_catalogs and args.complete_series)):
        parser.error("--chapter-budget 需要 --all-catalogs --complete-series 和正整数上限")
    if args.nami_completed and not (args.all_catalogs and args.complete_series and args.collection == ["nami"]):
        parser.error("--nami-completed 需要 --all-catalogs --complete-series --collection nami")
    if args.all_catalogs:
        if args.limit < 0:
            parser.error("--limit 必须为非负整数")
        unknown = set(args.collection or ()) - load_index().keys()
        if unknown:
            parser.error("索引尚未收录这些目录：" + "、".join(sorted(unknown)))
        if args.freeze_baseline and (args.collection or not args.inventory_only):
            parser.error("--freeze-baseline 需要不指定目录的 --all-catalogs --inventory-only")
        audit_catalogs(args.base, args.db, args.collection, args.limit, args.retry_unread,
                       args.inventory_only, args.title or (), recheck=args.recheck, complete_series=args.complete_series,
                       freeze_baseline=args.freeze_baseline, chapter_budget=args.chapter_budget,
                       nami_completed=args.nami_completed)
        return
    if args.title or args.recheck or args.freeze_baseline:
        parser.error("--title、--recheck 和 --freeze-baseline 需要 --all-catalogs")
    if args.sample.exists():
        frozen = json.loads(args.sample.read_text(encoding="utf-8"))
    else:
        frozen = sample(args.per_period, KADOKAWA_LABELS if args.kadokawa else None)
        args.sample.write_text(json.dumps(frozen, ensure_ascii=False, indent=2), encoding="utf-8")
    outcomes = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs = {executor.submit(check, args.base, test): i for i, test in enumerate(frozen)}
        for job in as_completed(jobs):
            result = job.result()
            outcomes[jobs[job]] = result
            print(f"{len(outcomes):03}/{len(frozen)} {result['query']} " +
                  ("可内读" if result["read"] else "有目录" if result["found"] else "未命中"), flush=True)
    results = [outcomes[index] for index in range(len(frozen))]
    summary = summarize(results)
    args.output.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    run()
