# -*- coding: utf-8 -*-
"""发现层：搜索联想（含错别字纠正）、标签推荐、追更检测。

三块都只做「轻」的事：
- 联想走百度/360 的公开 suggest 接口，再叠加本地书目纠错；
- 推荐走 AniList 的公开 GraphQL，按标签取趋势榜，点一下就用标题回站内搜索；
- 追更只比对「章节目录有没有变长」，基线落在 updates.json，不抓正文。
"""
from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
import urllib3

import network
import providers as p
import recommend_cache
import settings as prefs

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
UPDATES_FILE = ROOT / "updates.json"
HOT_FILE = ROOT / "hot-updates.json"
RECOMMEND_FILE = ROOT / "recommend-cache.json"
LOCK = threading.Lock()

SUGGEST_TTL = 600
_TITLE_CACHE = {"at": 0.0, "rows": []}
_SUGGEST_CACHE = {}
_ALIAS_CACHE = {"at": 0.0, "by_name": {}}
# 5.0.0-alpha.1：推荐缓存分层（内存 LRU + 磁盘 JSON），兼容旧 recommend-cache.json。
_RECOMMEND_CACHE = recommend_cache.RecommendCache(RECOMMEND_FILE)
_UPDATES_CACHE = {"at": 0.0, "payload": None}
_HOT_CACHE = {"at": 0.0, "payload": None}
_RECOMMEND_LOCK = threading.Lock()
_REFRESHING = set()
_WARMED = False
HOT_TITLES = ["海贼王", "火影忍者", "进击的巨人", "咒术回战", "鬼灭之刃", "我推的孩子"]
HOT_ALIASES = {
    "海贼王": ["航海王"],
    "链锯人": ["电锯人"],
    "我推的孩子": ["【我推的孩子】"],
    "进击的巨人": ["进击的巨人 漫画"],
}

TAGS = [
    ("热血", "Action", "行动"),
    ("冒险", "Adventure", "冒险"),
    ("奇幻", "Fantasy", "奇幻"),
    ("恋爱", "Romance", "恋爱"),
    ("喜剧", "Comedy", "喜剧"),
    ("悬疑", "Mystery", "悬疑"),
    ("科幻", "Sci-Fi", "科幻"),
    ("日常", "Slice of Life", "日常"),
    ("治愈", "Slice of Life", "治愈"),
    ("校园", "Drama", "校园"),
    ("战斗", "Action", "战斗"),
    ("推理", "Mystery", "推理"),
    ("恐怖", "Horror", "恐怖"),
    ("音乐", "Music", "音乐"),
    ("体育", "Sports", "体育"),
    ("美食", "Slice of Life", "美食"),
    ("后宫", "Harem", "后宫"),
    ("纯爱", "Romance", "纯爱"),
    ("女性向", "Romance", "女性向"),
    ("异世界", "Fantasy", "异世界"),
    ("转生", "Fantasy", "转生"),
    ("复仇", "Thriller", "复仇"),
    ("犯罪", "Thriller", "犯罪"),
    ("青春", "Drama", "青春"),
    ("职场", "Drama", "职场"),
    ("历史", "Drama", "历史"),
    ("机战", "Mecha", "机战"),
    ("魔法", "Fantasy", "魔法"),
    ("超能力", "Supernatural", "超能力"),
    ("生存", "Thriller", "生存"),
    ("末日", "Sci-Fi", "末日"),
    ("吸血鬼", "Supernatural", "吸血鬼"),
    ("妖怪", "Supernatural", "妖怪"),
    ("恋爱喜剧", "Romance", "恋爱喜剧"),
    ("百合", "Romance", "百合"),
    ("耽美", "Romance", "耽美"),
]
TAG_LOOKUP = {name: (en, desc) for name, en, desc in TAGS}
TAG_NAMES = [row[0] for row in TAGS]
# AniList 的英文题材反查成中文标签，卡片上显示的每个标签都能在标签栏里找到
GENRE_CN = {
    "Action": "热血", "Adventure": "冒险", "Comedy": "喜剧", "Drama": "校园",
    "Fantasy": "奇幻", "Horror": "恐怖", "Mecha": "机战", "Music": "音乐",
    "Mystery": "悬疑", "Psychological": "悬疑", "Romance": "恋爱", "Sci-Fi": "科幻",
    "Slice of Life": "日常", "Sports": "体育", "Supernatural": "超能力",
    "Thriller": "犯罪",
}
LANGS = [
    {"code": "all", "label": "全部", "bangumi": "", "anilist": ""},
    {"code": "ja", "label": "日语", "bangumi": "日本", "anilist": "JP"},
    {"code": "ko", "label": "韩语", "bangumi": "韩国", "anilist": "KR"},
    {"code": "zh", "label": "中文", "bangumi": "中国", "anilist": "CN"},
    {"code": "hant", "label": "繁中", "bangumi": "中国", "anilist": "TW"},
    {"code": "en", "label": "英语", "bangumi": "欧美", "anilist": "US"},
    {"code": "es", "label": "西语", "bangumi": "欧美", "anilist": "ES"},
    {"code": "fr", "label": "法语", "bangumi": "欧美", "anilist": "FR"},
    {"code": "de", "label": "德语", "bangumi": "欧美", "anilist": "DE"},
    {"code": "it", "label": "意语", "bangumi": "欧美", "anilist": "IT"},
    {"code": "pt", "label": "葡语", "bangumi": "欧美", "anilist": "BR"},
    {"code": "ru", "label": "俄语", "bangumi": "欧美", "anilist": "RU"},
    {"code": "id", "label": "印尼", "bangumi": "其他", "anilist": "ID"},
    {"code": "th", "label": "泰语", "bangumi": "其他", "anilist": "TH"},
    {"code": "vi", "label": "越南", "bangumi": "其他", "anilist": "VN"},
]
LANG_LOOKUP = {row["code"]: row for row in LANGS}
_RATING_CACHE = {}
_RATING_LOCK = threading.Lock()


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _alias_key(value):
    """别名归一化：去空白、大小写折叠、保留字母数字与 CJK，供精确命中。"""
    text = str(value or "").casefold().replace("&", "and")
    return "".join(c for c in text if c.isalnum())


def _alias_groups():
    """懒读 aliases.json（600s 缓存）；坏文件退化为空表，不阻断联想。"""
    now = time.time()
    if now - _ALIAS_CACHE["at"] < SUGGEST_TTL and _ALIAS_CACHE["by_name"]:
        return _ALIAS_CACHE["by_name"]
    by_name = {}
    try:
        raw = json.loads((ROOT / "aliases.json").read_text(encoding="utf-8"))
        groups = raw if isinstance(raw, list) else []
        for group in groups:
            if not isinstance(group, dict):
                continue
            names = [n for n in (group.get("zh"), group.get("hant"), group.get("ja"),
                                  group.get("en"), *(group.get("other") or [])) if n]
            for name in names:
                key = _alias_key(name)
                if key:
                    by_name.setdefault(key, group)
    except (OSError, ValueError, TypeError, AttributeError):
        by_name = {}
    _ALIAS_CACHE.update({"at": now, "by_name": by_name})
    return by_name


def _alias_canonical_names(group):
    """按 zh / ja / en / hant / other 顺序取出可读规范名，去空去重。"""
    out, seen = [], set()
    for name in (group.get("zh"), group.get("ja"), group.get("en"), group.get("hant"),
                 *(group.get("other") or [])):
        clean = _clean(name)
        if clean and _alias_key(clean) not in seen:
            seen.add(_alias_key(clean))
            out.append(clean)
    return out


def _titles():
    """本地书目里的标题池，用来做错别字纠正（首次调用后常驻）。"""
    if time.time() - _TITLE_CACHE["at"] < 3600 and _TITLE_CACHE["rows"]:
        return _TITLE_CACHE["rows"]
    rows = []
    try:
        import server  # noqa: PLC0415
        for source, items in server.load_index().items():
            for name, row in items[:400]:
                title = _clean(row[0] if row else "")
                if 2 <= len(title) <= 48:
                    rows.append(title)
    except Exception:  # noqa: BLE001
        rows = []
    # 去重但保持顺序
    seen, unique = set(), []
    for title in rows:
        if title not in seen:
            seen.add(title)
            unique.append(title)
    _TITLE_CACHE.update({"at": time.time(), "rows": unique[:60000]})
    return _TITLE_CACHE["rows"]


def _baidu(query):
    try:
        response = p.fetch("https://suggestion.baidu.com/su",
                           params={"wd": query, "cb": "cb", "ie": "utf-8"},
                           referer="https://www.baidu.com/", timeout=(2, 4), max_bytes=200_000)
        raw = response.content.decode("utf-8", "ignore")
        if "\ufffd" in raw or not re.search(r'[\u4e00-\u9fff]', raw):
            raw = response.content.decode("gb18030", "ignore")
        block = re.search(r"s\s*:\s*\[(.*?)\]", raw, re.S)
        if not block:
            return []
        return [_clean(x) for x in re.findall(r'"([^"]+)"', block.group(1)) if _clean(x)]
    except Exception:  # noqa: BLE001
        return []


def _so360(query):
    try:
        response = p.fetch("https://sug.so.360.cn/suggest",
                           params={"word": query, "encodein": "utf-8", "encodeout": "utf-8"},
                           referer="https://www.so.com/", timeout=(2, 4), max_bytes=200_000)
        data = json.loads(response.content.decode("utf-8", "ignore"))
        return [_clean(x.get("word")) for x in data.get("s", []) if isinstance(x, dict)][:10]
    except Exception:  # noqa: BLE001
        return []


def suggest(query):
    query = _clean(query)[:80]
    if not query:
        return {"query": "", "items": [], "corrected": ""}
    hit = _SUGGEST_CACHE.get(query)
    if hit and time.time() - hit[0] < SUGGEST_TTL:
        return hit[1]

    external = []
    external_errors = 0
    suggest_pool = ThreadPoolExecutor(max_workers=2)
    external_futures = [suggest_pool.submit(_baidu, query), suggest_pool.submit(_so360, query)]

    titles = _titles()
    corrected = ""
    local = []
    if titles:
        lookup = {t.lower(): t for t in titles}
        close = difflib.get_close_matches(query.lower(), list(lookup), n=6, cutoff=0.72)
        local = [lookup[key] for key in close]
        if local:
            corrected = local[0]

    # aliases.json 精确别名/译名命中：给出规范名（中/日/英），不做模糊猜测。
    # 本地书目命中若就是查询本身（别名已在书目里），也用规范名覆盖。
    alias_group = _alias_groups().get(_alias_key(query))
    alias_names = _alias_canonical_names(alias_group) if alias_group else []
    if alias_names and (not corrected or _alias_key(corrected) == _alias_key(query)):
        corrected = alias_names[0]

    # 同音字错别字：链剧人 → 链锯人。先用本地书目精确命中，再让 Bangumi
    # 对少量同音变体做一次在线核对，避免把普通联想词硬当成纠错。
    if not corrected and len(query) >= 3:
        variants = _homophone_variants(query, 14)
        for variant in variants:
            hit = lookup.get(variant.lower()) if titles else None
            if hit:
                corrected, local = hit, [hit]
                break
        if not corrected and variants:
            # 先核对「最可能的同音字」；不对再核对原词。两次单发请求，
            # 比并发十几个变体更不容易触发 Bangumi 限流。
            try:
                rows = _bangumi_keyword(variants[0], 2)
            except Exception:  # noqa: BLE001
                rows = []
            if any(shown.casefold() == variants[0].casefold() for shown, _ in rows):
                corrected, local = variants[0], [variants[0]]
            else:
                try:
                    rows = _bangumi_keyword(query, 2)
                except Exception:  # noqa: BLE001
                    rows = []
                if any(shown.casefold() == query.casefold() for shown, _ in rows):
                    corrected = ""

    # 本地书目没命中时，用联网联想做一次近似纠错：长度接近、相似度高才采用，
    # 避免把「海贼王」强行改成「海贼王蛋糕」这类补全词。
    # 外部联想与上面的同音核对并行，避免两次网络等待串行叠加。
    try:
        for future in as_completed(external_futures, timeout=0.8 if corrected else 3.0):
            try:
                external.extend(future.result())
            except Exception:  # noqa: BLE001
                external_errors += 1
    except TimeoutError:
        external_errors += len(external_futures)
    finally:
        suggest_pool.shutdown(wait=False, cancel_futures=True)
    if not corrected and external:
        candidates = []
        for value in external:
            clean = _clean(value)
            if not clean or clean.casefold() == query.casefold():
                continue
            ratio = difflib.SequenceMatcher(None, query.casefold(), clean.casefold()).ratio()
            if ratio >= 0.86 and abs(len(clean) - len(query)) <= 3:
                candidates.append((ratio, clean))
        if candidates:
            corrected = max(candidates, key=lambda row: row[0])[1]

    items, seen = [], set()
    for value in [*external, *alias_names, *local]:
        value = _clean(value)
        if not value or value.lower() == query.lower() or value.lower() in seen:
            continue
        seen.add(value.lower())
        items.append(value)
        if len(items) >= 10:
            break
    payload = {"query": query, "items": items,
               "corrected": corrected if corrected.lower() != query.lower() else "",
               "degraded": bool(external_errors)}
    _SUGGEST_CACHE[query] = (time.time(), payload)
    if len(_SUGGEST_CACHE) > 300:
        _SUGGEST_CACHE.clear()
    return payload


HOMOPHONE_GROUPS = (
    "锯剧据局巨聚拒距",
    "链连联炼恋",
    "人仁忍认任",
    "王汪亡往网",
    "贼则泽",
    "神申深伸",
    "拳权全泉",
    "击激机基鸡",
    "进近禁劲",
    "海害还",
    "贼则",
    "魔模摩",
    "剑箭健",
    "龙笼隆",
    "爱艾哀",
    "花华画",
)
HOMOPHONES = {}
HOMOPHONE_ORDER = {}
for _group in HOMOPHONE_GROUPS:
    for _char in _group:
        HOMOPHONES.setdefault(_char, set()).update(set(_group) - {_char})
        HOMOPHONE_ORDER.setdefault(_char, [other for other in _group if other != _char])


def _homophone_variants(query, limit=18):
    """生成同音/近音替换候选，专治「链剧人 → 链锯人」这类错别字。

    先替换同音字选择最多、最可能出错的字，让首个候选就有较大概率命中。
    """
    out = []
    indexes = sorted(range(len(query)),
                     key=lambda i: -len(HOMOPHONE_ORDER.get(query[i], ())))
    for index in indexes:
        for other in HOMOPHONE_ORDER.get(query[index], ()):
            variant = query[:index] + other + query[index + 1:]
            if variant != query and variant not in out:
                out.append(variant)
                if len(out) >= limit:
                    return out
    return out


def _bangumi_keyword(name, limit=5):
    data = _post_json(BANGUMI, {"keyword": name, "sort": "match",
                                "filter": {"type": [1], "nsfw": False}}, timeout=(2, 4))
    rows = []
    for item in data.get("data") or []:
        shown = _clean(item.get("name_cn") or item.get("name") or "")
        original = _clean(item.get("name") or "")
        if shown:
            rows.append((shown, original))
    return rows[:limit]
BANGUMI = "https://api.bgm.tv/v0/search/subjects"
ANILIST = "https://graphql.anilist.co"


def _post_json(url, payload, timeout=(4, 8)):
    """推荐接口直接请求：不走 providers 的多出口重试，避免首屏等十几秒。

    代理设置仍然生效；统一关闭证书校验，避开部分代理链路的证书替换问题。
    """
    proxies = network.proxies()
    headers = {"Accept": "application/json", "User-Agent": "Mangjuan/3.7.4"}
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout,
                                 proxies=proxies, verify=False)
    except requests.exceptions.RequestException as exc:
        raise p.SourceError(type(exc).__name__) from exc
    if response.status_code != 200:
        raise p.SourceError(f"HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise p.SourceError("响应不是 JSON") from exc
ANILIST_QUERY = """
query ($genre: [String], $country: CountryCode) {
  Page(page: 1, perPage: 20) {
    media(type: MANGA, genre_in: $genre, countryOfOrigin: $country,
          sort: TRENDING_DESC, isAdult: false) {
      id
      title { native romaji english }
      coverImage { large }
      description(asHtml: false)
      genres
      averageScore
      status
    }
  }
}
"""
ANILIST_SCORE_QUERY = """
query ($search: String) {
  Media(search: $search, type: MANGA) { averageScore meanScore popularity }
}
"""


def _clean_genres(values, fallback=""):
    out = []
    for value in values or []:
        text = str(value or "").strip()
        name = GENRE_CN.get(text, "") or (text if text in TAG_LOOKUP else "")
        if name and name not in out:
            out.append(name)
    if fallback in TAG_LOOKUP and fallback not in out:
        out.insert(0, fallback)
    return out[:5]


def _bangumi(tag, limit, country=""):
    """Bangumi 的标签检索：中文书名、封面、评分都齐，优先用它。

    country 是 Bangumi 的地区标签（日本/韩国/中国/欧美），与题材标签是 AND 关系。
    """
    tags = [tag] + ([country] if country else [])
    body = {"keyword": "", "sort": "heat",
            "filter": {"type": [1], "tag": tags, "nsfw": False}}
    data = None
    last = None
    for attempt in range(3):
        try:
            data = _post_json(BANGUMI, body, timeout=(4, 13))
            break
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.35 + attempt * 0.45)
    if data is None:
        raise last
    print(f"[rec] bangumi {tag}/{country} -> {len(data.get('data') or [])}", file=__import__('sys').stderr, flush=True)
    rows, seen = [], set()
    for item in data.get("data") or []:
        name = _clean(item.get("name_cn") or item.get("name") or "")
        original = _clean(item.get("name") or "")
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        rating = item.get("rating") or {}
        summary = re.sub(r"<[^>]+>", "", item.get("summary") or "").replace("\n", " ")
        genres = _clean_genres([row.get("name") for row in (item.get("tags") or [])
                                if isinstance(row, dict)], tag)
        score = rating.get("score")
        ratings = [{"source": "Bangumi", "short": "BGM", "score": round(float(score), 1)}] if score else []
        rows.append({"title": name, "native": original if original != name else "",
                     "cover": (item.get("images") or {}).get("large") or (item.get("images") or {}).get("common") or "",
                     "desc": summary[:180], "score": score, "status": item.get("platform") or "",
                     "genres": genres, "ratings": ratings, "search": name})
        if len(rows) >= limit:
            break
    return rows


def _anilist(tag, limit, country=""):
    english, _ = TAG_LOOKUP.get(tag, ("Action", ""))
    variables = {"genre": [english]}
    if country:
        variables["country"] = country
    data = _post_json(ANILIST, {"query": ANILIST_QUERY, "variables": variables}, timeout=(4, 9))
    rows = []
    for row in (data.get("data", {}).get("Page", {}).get("media") or [])[:limit]:
        title = row.get("title") or {}
        shown = title.get("english") or title.get("romaji") or title.get("native") or ""
        if not shown:
            continue
        summary = re.sub(r"<[^>]+>", "", row.get("description") or "").replace("\n", " ")
        score = row.get("averageScore")
        ratings = [{"source": "AniList", "short": "ANI", "score": round(float(score) / 10, 1)}] if score else []
        rows.append({"title": _clean(shown), "native": _clean(title.get("native") or ""),
                     "cover": (row.get("coverImage") or {}).get("large") or "",
                     "desc": summary[:180], "score": round(float(score) / 10, 1) if score else None,
                     "status": row.get("status") or "",
                     "genres": _clean_genres(row.get("genres"), tag), "ratings": ratings,
                     "search": title.get("romaji") or shown})
    return rows


def _cached_score(source, title, loader):
    key = f"{source}|{title.casefold()}"
    now = time.time()
    with _RATING_LOCK:
        hit = _RATING_CACHE.get(key)
    if hit and now - hit[0] < 6 * 3600:
        return hit[1]
    try:
        value = loader(title)
    except Exception:  # noqa: BLE001
        value = None
    with _RATING_LOCK:
        _RATING_CACHE[key] = (now, value)
        if len(_RATING_CACHE) > 2000:
            _RATING_CACHE.clear()
    return value


def _anilist_score(title):
    data = _post_json(ANILIST, {"query": ANILIST_SCORE_QUERY, "variables": {"search": title}},
                      timeout=(4, 7))
    row = (data.get("data") or {}).get("Media") or {}
    score = row.get("averageScore") or row.get("meanScore")
    return round(float(score) / 10, 1) if score else None


MU_SEARCH = "https://api.mangaupdates.com/v1/series/search"
MAL_SEARCH = "https://api.jikan.moe/v4/manga"


def _get_json(url, params=None, timeout=(4, 7)):
    proxies = network.proxies()
    headers = {"Accept": "application/json", "User-Agent": "Mangjuan/3.7.6"}
    try:
        response = requests.get(url, params=params, headers=headers, timeout=timeout,
                                proxies=proxies, verify=False)
    except requests.exceptions.RequestException as exc:
        raise p.SourceError(type(exc).__name__) from exc
    if response.status_code != 200:
        raise p.SourceError(f"HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise p.SourceError("响应不是 JSON") from exc


def _mal_score(title):
    """MyAnimeList 的漫画评分，经 Jikan 公共接口读取，作为第四个对比来源。"""
    data = _get_json(MAL_SEARCH, {"q": title[:80], "limit": 3, "type": "manga"}, timeout=(4, 7))
    wanted = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", title.casefold())
    for row in data.get("data") or []:
        name = _clean(row.get("title") or row.get("title_english") or "")
        if not name:
            continue
        if re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", name.casefold()) != wanted:
            continue
        score = row.get("score")
        if score and float(score) > 0:
            return round(float(score), 1)
    return None


def _mangaupdates_score(title):
    data = _post_json(MU_SEARCH, {"search": title[:80], "perpage": 12}, timeout=(4, 7))
    wanted = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", title.casefold())
    for row in data.get("results") or []:
        record = row.get("record") or {}
        name = _clean(record.get("title") or "")
        if not name or re.search(r"\bdj\b|doujin|fanbook", name, re.I):
            continue
        if re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", name.casefold()) != wanted:
            continue
        score = record.get("bayesian_rating")
        if score and float(score) > 0:
            return round(float(score), 1)
    return None


def _enrich_ratings(items, limit):
    """给每张推荐卡补齐评分来源：Bangumi / AniList / MangaUpdates / MyAnimeList。

    只补缺失项，结果按标题缓存 6 小时；网络失败就少一个来源，不编造分数。
    """
    jobs = []
    for item in items[:limit]:
        have = {row.get("short") for row in item.get("ratings") or []}
        title = item.get("native") or item.get("title") or ""
        if not title:
            continue
        if "ANI" not in have:
            jobs.append((item, "ANI", "AniList", _anilist_score, title))
        if "MU" not in have:
            jobs.append((item, "MU", "MangaUpdates", _mangaupdates_score, title))
        if "MAL" not in have:
            jobs.append((item, "MAL", "MyAnimeList", _mal_score, title))
    if not jobs:
        return items[:limit]

    def work(job):
        item, short, source, loader, title = job
        score = _cached_score(source, title, loader)
        return item, short, source, score

    pool = ThreadPoolExecutor(max_workers=24)
    futures = [pool.submit(work, job) for job in jobs]
    try:
        for future in as_completed(futures, timeout=3.2):
            try:
                item, short, source, score = future.result()
            except Exception:  # noqa: BLE001
                continue
            if not score:
                continue
            ratings = item.setdefault("ratings", [])
            if any(row.get("short") == short for row in ratings):
                continue
            ratings.append({"source": source, "short": short, "score": score})
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    for item in items[:limit]:
        item["ratings"] = (item.get("ratings") or [])[:5]
        item["genres"] = (item.get("genres") or [])[:5]
    return items[:limit]


def _merge_recommend(batches, limit):
    """按地区轮转合并，避免「全部」里只剩某一个语种。"""
    out, seen = [], set()
    index = 0
    while len(out) < limit and any(index < len(batch) for batch in batches):
        for batch in batches:
            if index >= len(batch):
                continue
            item = batch[index]
            key = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (item.get("title") or "").casefold())
            if key and key not in seen:
                seen.add(key)
                out.append(item)
                if len(out) >= limit:
                    break
        index += 1
    return out


# ------------------------------------------------------------------ 搜索排序元数据
# 5.0.0-alpha.1：结果排序可解释。只做离线账本读取与打分，不改既有搜索返回结构；
# 服务端接入方式见 audit-loop/work-5.0.0-alpha.1/search2/report.md。

_SOURCE_SIGNALS = {"at": 0.0, "confidence": {}, "readable": set()}
_SOURCE_SIGNALS_LOCK = threading.Lock()
_SIGNALS_TTL = 1800
# 目录完整度打分参考：40 章及以上视为完整。
_COMPLETENESS_FULL_CHAPTERS = 40


def _load_source_signals(force=False):
    """懒读来源账本：严格四段可读集合 + 置信度分数/层级。

    任何账本缺失/解析失败都回退为空集合，搜索排序不因本地账本问题中断。
    """
    now = time.time()
    with _SOURCE_SIGNALS_LOCK:
        if not force and now - _SOURCE_SIGNALS["at"] < _SIGNALS_TTL:
            return
        confidence, readable = {}, set()
        try:
            rows = json.loads((ROOT / "source-confidence.json").read_text(encoding="utf-8"))
            for row in rows.get("sources") or []:
                sid = str(row.get("id") or "")
                if sid:
                    confidence[sid] = {"score": int(row.get("score") or 0),
                                       "tier": str(row.get("tier") or "unknown"),
                                       "verified": bool(row.get("verified")),
                                       "checks": int(row.get("checks") or 0)}
        except (OSError, ValueError, TypeError, AttributeError):
            confidence = {}
        try:
            readable = set(json.loads(
                (ROOT / "sources-extra-readable.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            readable = set()
        try:
            audit = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
            for row in audit.get("results") or []:
                if row.get("ok"):
                    readable.add(str(row.get("source") or ""))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        _SOURCE_SIGNALS.update({"at": now, "confidence": confidence, "readable": readable})


def _detect_lang(title):
    """从标题文字粗判语种：ja / ko / zh / en；无法判断返回 None。"""
    text = str(title or "")
    if not text:
        return None
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    if re.search(r"[가-힯]", text):
        return "ko"
    if re.search(r"[一-鿿]", text):
        return "zh"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return None


def annotate_rank(items, query="", lang="all"):
    """为搜索结果附可解释排序元数据（保持原顺序，不排序）。

    返回新列表；每条追加 ``rank``：
    - ``readable``：严格四段可读（来自审计结果/可读账本）；
    - ``source``：来源 id；
    - ``confidence``：``{score, tier, verified, checks}``；
    - ``completeness``：``{chapters, ratio}``（无目录信息时 ratio 为 None）；
    - ``lang_match``：1 匹配 / 0 不匹配 / None 未知；
    - ``rank_score``：0–100 综合分；
    - ``reasons``：卡片可直接展示的人读说明。
    """
    _load_source_signals()
    with _SOURCE_SIGNALS_LOCK:
        confidence = dict(_SOURCE_SIGNALS["confidence"])
        readable = set(_SOURCE_SIGNALS["readable"])

    annotated = []
    for item in items or []:
        row = dict(item)
        source = str(row.get("provider") or row.get("source") or "")
        conf = confidence.get(source, {"score": 50, "tier": "unknown",
                                        "verified": False, "checks": 0})
        chapters = row.get("chapters")
        if isinstance(chapters, list):
            n = len(chapters)
            ratio = min(1.0, n / _COMPLETENESS_FULL_CHAPTERS)
        else:
            n, ratio = None, None
        item_lang = row.get("lang") or row.get("language") or _detect_lang(row.get("title") or "")
        if lang and lang != "all":
            lang_match = 1 if item_lang == lang else 0
        else:
            lang_match = None

        score = 0.0
        reasons = []
        if source in readable:
            score += 40
            reasons.append("严格四段可读")
        else:
            score += 12
        score += (conf["score"] / 100.0) * 25
        reasons.append(f"来源置信度 {conf['tier']}（{conf['score']}）")
        if ratio is not None:
            score += ratio * 20
            reasons.append(f"目录完整度 {n} 章")
        else:
            score += 10
        if lang_match == 1:
            score += 15
            reasons.append(f"语言匹配 {lang}")
        elif lang_match == 0:
            score += 4

        row["rank"] = {"readable": source in readable, "source": source,
                       "confidence": conf, "completeness": {"chapters": n, "ratio": ratio},
                       "lang_match": lang_match, "rank_score": round(score, 2),
                       "reasons": reasons}
        annotated.append(row)
    return annotated


def rank_search_results(items, query="", lang="all"):
    """为搜索结果附排序元数据并按综合分降序（行为与 alpha.1 起保持一致）。"""
    ranked = annotate_rank(items, query, lang)
    ranked.sort(key=lambda r: r["rank"]["rank_score"], reverse=True)
    return ranked


#: 搜索结局分类：无结果 / 部分命中 / 网络整体失败。
SEARCH_OUTCOMES = ("no_results", "partial", "network_failed")


def classify_search_outcome(*, searched, items_total, failed=0, timed_out=0,
                            skipped=0, deferred=0):
    """根据各来源结局统计，区分「没搜到」与「来源都连不上」。

    - ``network_failed``：本轮有来源参与，但全部以错误/超时/延后结束，且一条结果都没有；
    - ``no_results``：至少有来源正常返回，结果为空；
    - ``partial``：拿到了结果（无论是否有部分失败）。

    返回 ``{"outcome": ..., "counts": {...}}``，计数字段向后兼容、可直接进 NDJSON 事件。
    """
    failed = int(failed or 0)
    timed_out = int(timed_out or 0)
    skipped = int(skipped or 0)
    deferred = int(deferred or 0)
    items_total = int(items_total or 0)
    searched = int(searched or 0)
    hard_fail = failed + timed_out + deferred
    counts = {"searched": searched, "items": items_total, "failed": failed,
              "timed_out": timed_out, "skipped": skipped, "deferred": deferred}
    if items_total == 0 and searched > 0 and hard_fail >= max(1, searched - skipped):
        outcome = "network_failed"
    elif items_total == 0:
        outcome = "no_results"
    else:
        outcome = "partial"
    return {"outcome": outcome, "counts": counts}


def dedupe_search_results(items, query=""):
    """按作品身份归并去重：同标题（+作者）只保留综合分最高的一条。"""
    try:
        import content_graph as cg
    except Exception:  # noqa: BLE001
        cg = None
    groups: Dict[str, list] = {}
    order = []
    for row in items or []:
        title = str(row.get("title") or "")
        author = str(row.get("author") or "")
        if cg is not None:
            key = cg.identity_key(title, author) if author else cg.normalize_title(title)
        else:
            key = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", title.casefold())
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)

    out = []
    for key in order:
        rows = groups[key]
        if len(rows) == 1:
            out.append(rows[0])
            continue
        rows.sort(key=lambda r: (r.get("rank") or {}).get("rank_score", 0), reverse=True)
        best = dict(rows[0])
        aliases = set(best.get("aliases") or [])
        for other in rows[1:]:
            aliases.update(other.get("aliases") or [])
        best["aliases"] = sorted(a for a in aliases if a)
        out.append(best)
    return out


def explain_rank(item):
    """返回单条结果的排序说明（无 rank 元数据时返回 None），供服务端/卡片展示。"""
    if not isinstance(item, dict):
        return None
    rank = item.get("rank")
    return dict(rank) if isinstance(rank, dict) else None


def _refresh_recommend(key, tag, limit, lang, enrich):
    with _RECOMMEND_LOCK:
        if key in _REFRESHING:
            return
        _REFRESHING.add(key)
    try:
        recommend(tag, limit, lang, enrich, refresh=False, _force=True)
    finally:
        with _RECOMMEND_LOCK:
            _REFRESHING.discard(key)


def warm_recommendations():
    """启动后预热：先把磁盘缓存升入内存，仅对缺失/陈旧标签后台刷新，不阻塞首屏。"""
    global _WARMED
    if _WARMED:
        return
    _WARMED = True
    # 把全部已落盘条目提前升入内存 LRU（limit=64，覆盖常用标签组合），切 tag 首屏不碰磁盘。
    _RECOMMEND_CACHE.prime(_RECOMMEND_CACHE.keys())

    def job(tag):
        key = f"{tag}:all:12:1"
        meta = _RECOMMEND_CACHE.peek(key)
        if meta is not None and not meta.get("stale"):
            return
        try:
            _refresh_recommend(key, tag, 12, "all", True)
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(job, TAG_NAMES))


def recommend(tag="", limit=12, lang="all", enrich=True, refresh=False, _force=False):
    tag = _clean(tag)
    name = tag if tag in TAG_LOOKUP else "热血"
    english, desc = TAG_LOOKUP[name]
    lang = lang if lang in LANG_LOOKUP else "all"
    key = f"{name}:{lang}:{limit}:{1 if enrich else 0}"
    hit, meta = _RECOMMEND_CACHE.get(key, refresh=refresh, force=_force)
    if hit and not _force:
        if refresh:
            # 显式刷新：先立即返回缓存，后台重取；下次切回这个标签就是新结果。
            threading.Thread(target=_refresh_recommend,
                             args=(key, name, limit, lang, enrich),
                             name="recommend-refresh", daemon=True).start()
            return hit
        # 自动 SWR：缓存已过期也先返回旧值，后台刷新，不阻塞首屏。
        if _RECOMMEND_CACHE.needs_revalidate(meta):
            threading.Thread(target=_refresh_recommend,
                             args=(key, name, limit, lang, enrich),
                             name="recommend-revalidate", daemon=True).start()
        return hit

    spec = LANG_LOOKUP[lang]
    items = []
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        if lang == "all":
            future_b = pool.submit(_bangumi, name, limit, "")
            future_a = pool.submit(_anilist, name, limit, "")
            try:
                items = future_b.result(timeout=13)
            except Exception:  # noqa: BLE001
                items = []
            if len(items) < max(4, limit // 2):
                try:
                    extra = future_a.result(timeout=2.5)
                except Exception:  # noqa: BLE001
                    extra = []
                if extra:
                    items = _merge_recommend([items, extra], limit)
        else:
            future_b = pool.submit(_bangumi, name, limit, spec["bangumi"])
            future_a = pool.submit(_anilist, name, limit, spec["anilist"])
            try:
                items = future_b.result(timeout=13)
            except Exception:  # noqa: BLE001
                items = []
            if len(items) < max(4, limit // 2):
                try:
                    extra = future_a.result(timeout=2.5)
                except Exception:  # noqa: BLE001
                    extra = []
                if extra:
                    items = _merge_recommend([items, extra], limit)
    except Exception:  # noqa: BLE001
        items = []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if not items:
        try:
            items = _anilist(name, limit, spec["anilist"])
        except Exception:  # noqa: BLE001
            items = []

    if not items and hit:
        # 刷新失败时保留上一次真实结果，不能让首页因为一次超时突然空白。
        payload = dict(hit)
        payload["stale"] = True
        return payload

    if enrich:
        items = _enrich_ratings(items, limit)
    payload = {"tag": name, "lang": lang, "desc": desc, "tags": TAG_NAMES,
               "languages": LANGS, "items": items,
               "cache_meta": {"sources": ["bangumi", "anilist"]}}
    if items:
        _RECOMMEND_CACHE.put(key, payload, source="live")
    return payload


def personal_recommend(limit=12, lang="all", refresh=False):
    """按用户自己勾选的口味标签和语言做推荐，不把“热门”硬塞成“为你推荐”。"""
    personal = prefs.load().get("personal") or {}
    tags = [str(tag) for tag in (personal.get("tags") or []) if str(tag) in TAG_LOOKUP][:3]
    if not tags:
        tags = ["热血", "悬疑"]
    languages = [str(language) for language in (personal.get("languages") or [])
                 if str(language) in {"zh", "hant", "ja", "ko", "en", "es", "fr", "de", "it", "id", "th", "pt", "ru", "vi"}]
    selected = lang if lang in {"zh", "hant", "ja", "ko", "en", "es", "fr", "de", "it", "id", "th", "pt", "ru", "vi"} else "all"
    # 先用「全部」保证跨地区混排，再按用户选中的语种补两路，避免首页只剩韩语。
    jobs = [(tag, "all") for tag in tags]
    if selected != "all":
        jobs.append((tags[0], selected))
    else:
        jobs.extend((tags[0], language) for language in languages[:2] if language != "all")

    def fetch(job):
        tag, language = job
        try:
            return tag, language, (recommend(tag, max(6, limit), language, enrich=False,
                                             refresh=refresh).get("items") or [])
        except Exception:  # noqa: BLE001
            return tag, language, []

    batches = []
    with ThreadPoolExecutor(max_workers=min(5, len(jobs))) as pool:
        futures = [pool.submit(fetch, job) for job in jobs]
        for future in as_completed(futures, timeout=12):
            try:
                tag, language, batch = future.result()
            except Exception:  # noqa: BLE001
                continue
            if not batch:
                continue
            tagged = []
            for item in batch:
                row = dict(item)
                suffix = "" if language == "all" else f" · {LANG_LOOKUP.get(language, {}).get('label', language)}"
                row["because"] = f"因为你喜欢「{tag}」{suffix}"
                tagged.append(row)
            if tagged:
                batches.append(tagged)
    items = _merge_recommend(batches, limit)
    # 不足时用同一批标签的“全部语种”补位，仍然带原因。
    if len(items) < max(4, limit // 2):
        for tag in tags[:2]:
            try:
                extra = recommend(tag, limit, "all", refresh=refresh).get("items") or []
            except Exception:  # noqa: BLE001
                extra = []
            if extra:
                rows = [{**dict(row), "because": f"因为你喜欢「{tag}」"} for row in extra]
                items = _merge_recommend([items, rows], limit)
    items = _enrich_ratings(items, min(8, limit))
    return {"tag": "为你推荐", "lang": selected, "tags": TAG_NAMES, "languages": LANGS,
            "personal": {"tags": tags, "languages": languages},
            "items": items}


def _load_updates():
    try:
        data = json.loads(UPDATES_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_updates(data):
    try:
        UPDATES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    except OSError:
        pass


def _directory(provider, url):
    import merge  # noqa: PLC0415
    import server  # noqa: PLC0415
    return merge._directory(server, provider, url)  # noqa: SLF001


def _watch_items():
    """追更对象：收藏 + 续读里出现过的同一部作品，按 url 去重。"""
    import userdata  # noqa: PLC0415
    rows = []
    try:
        for item in userdata.favorites():
            rows.append({"title": item.get("title", ""), "provider": item.get("provider", ""),
                         "url": item.get("url", ""), "image": item.get("image", ""),
                         "kind": item.get("kind", "comic"), "from": "收藏"})
    except Exception:  # noqa: BLE001
        pass
    try:
        for item in userdata.continue_reading(40):
            if item.get("series_url"):
                rows.append({"title": item.get("series") or item.get("title", ""),
                             "provider": item.get("provider", ""), "url": item.get("series_url", ""),
                             "image": item.get("image", ""), "kind": item.get("kind", ""), "from": "续读"})
    except Exception:  # noqa: BLE001
        pass
    seen, unique = set(), []
    for row in rows:
        key = (row["provider"], row["url"])
        if not row["url"] or not row["provider"] or key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique[:16]


def updates(limit=12, force=False):
    now = time.time()
    if not force and _UPDATES_CACHE["payload"] and now - _UPDATES_CACHE["at"] < 1800:
        return _UPDATES_CACHE["payload"]

    watch = _watch_items()
    baseline = _load_updates()
    results, checked = [], 0

    def probe(row):
        chapters = _directory(row["provider"], row["url"])
        return row, chapters

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(probe, row) for row in watch]
        try:
            for future in as_completed(futures, timeout=28):
                try:
                    row, chapters = future.result()
                except Exception:  # noqa: BLE001
                    continue
                if not chapters:
                    continue
                checked += 1
                key = f'{row["provider"]}|{row["url"]}'
                total = len(chapters)
                latest = chapters[-1].get("title", "") if chapters else ""
                old = baseline.get(key) or {}
                previous = int(old.get("total") or total)
                has_update = bool(old) and total > previous
                baseline[key] = {"total": total, "latest": latest, "title": row["title"],
                                 "provider": row["provider"], "url": row["url"], "at": now}
                results.append({**row, "total": total, "previous": previous,
                                "latest": latest, "has_update": has_update,
                                "delta": max(0, total - previous)})
        except TimeoutError:
            pass

    with LOCK:
        _save_updates(baseline)
    results.sort(key=lambda row: (not row["has_update"], row["title"]))
    payload = {"items": results[:limit], "checked": checked, "watched": len(watch),
               "updated": sum(1 for row in results if row["has_update"]), "at": now}
    _UPDATES_CACHE.update({"at": now, "payload": payload})
    return payload

def _load_hot():
    try:
        data = json.loads(HOT_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _hot_titles():
    """热门榜：优先用 Bangumi 当前热度，取不到就用固定名单。"""
    try:
        payload = recommend("热血", 8)
        rows = [row["title"] for row in payload.get("items", []) if row.get("title")]
        if len(rows) >= 4:
            return rows[:6]
    except Exception:  # noqa: BLE001
        pass
    return list(HOT_TITLES)


def hot_updates(limit=6, force=False):
    """热门更新：直接读 dm5 首页的「最近更新」板块，一次请求就能拿到作品与最新话。

    比逐个书名反查目录可靠得多，也不会把同名作品认错。
    """
    now = time.time()
    if not force and _HOT_CACHE["payload"] and now - _HOT_CACHE["at"] < 1800:
        return _HOT_CACHE["payload"]

    items = []
    seen = set()
    try:
        tree = p.page("https://www.dm5.com/", timeout=(5, 10), max_bytes=3_000_000)
        blocks = tree.xpath('//*[starts-with(@id,"index-update-")]')
        for block in blocks:
            anchors = block.xpath('.//a[@href]')
            title = chapter = time_text = ""
            work_url = chapter_url = ""
            for anchor in anchors:
                href = anchor.get("href") or ""
                text = _clean(anchor.text_content())
                if not text:
                    continue
                if "/manhua-" in href and not title:
                    title = text[:80]
                    work_url = "https://www.dm5.com" + href
                elif (href.startswith("/m") or "/m" in href) and not chapter:
                    chapter = text[:80]
                    chapter_url = "https://www.dm5.com" + href
            raw = _clean(block.text_content())
            matched = re.search(r"(今天|昨天|前天|\d+\s*(?:分钟|小时|天)前|\d{1,2}:\d{2})[^|]{0,8}更新", raw)
            if matched:
                time_text = matched.group(0)
            if title and work_url:
                if work_url in seen:
                    continue
                seen.add(work_url)
                items.append({"title": title, "provider": "dm5", "url": work_url,
                              "chapter_url": chapter_url, "latest": chapter,
                              "total": 0, "previous": 0, "has_update": True,
                              "delta": 0, "badge": time_text or "最近更新", "from": "热门"})
            if len(items) >= max(limit, 8):
                break
    except Exception:  # noqa: BLE001
        items = []

    payload = {"items": items[:limit], "updated": len(items[:limit]), "at": now}
    _HOT_CACHE.update({"at": now, "payload": payload})
    return payload
