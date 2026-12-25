import argparse
import base64
import difflib
import gzip
import html
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import traceback
import unicodedata
import webbrowser
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from contextlib import closing
from functools import lru_cache, partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests
from PIL import Image

import chinese_comics as chinese
import webcomics
import providers as p
import mghcomics
import mangaworld
import mangataro
import mkzhan
import mangafamily
import mangapill
import novelfull
import biquge365
import wysc
import mangaread
import toonily
import comick
import globalcomix
import weebcentral
import flamecomics
import wpsites
import legado
import source_health
import account
import site_login
import feedback
import search_recall
import webbridge
import webview_bridge
import spa_sources
import generic_reader
import reading as r
import network
import settings as prefs
import translation as t
import userdata
import storage
import discovery
import achievements
import engagement
import season
import mergedbooks
import sourcepack
import reader2
from dm5_reader import JISU, JISU_WORK, jisu_search, paged_directory as dm5_directory
from publisher_catalogs import CATALOGS, ENGLISH_CATALOGS, KADOKAWA, kadokawa_search

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)


class _RequestError(Exception):
    """可映射为 HTTP 响应的请求侧错误（400/405/413 等）。"""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


IMAGE_CACHE = {}
IMAGE_LOCK = threading.Lock()
OPEN_MANIFEST_CACHE = {}
OPEN_MANIFEST_LOCK = threading.Lock()
#: 桥探针临时固定候选 host：两个 SPA 候选及其在真机日志中观测到的静态资源 CDN；
#: 探针不放行任意 host，新增条目必须来自已观测来源并在此登记。
PROBE_FIXED_HOSTS = frozenset({
    "mangafire.to", "manhuamanhwa.com",
    "s.mfcdn.nl",  # mangafire.to 静态资源 CDN（2026-12-21 日志观测）
    # alpha.10：与 spa_sources.REGISTRY 显式登记的 home/自有 CDN 对齐，不额外放开任意 host。
    *{host for cfg in spa_sources.REGISTRY.values() for host in cfg["hosts"]},
})
SEARCH_EPOCH = 0
SEARCH_EPOCH_LOCK = threading.Lock()
HISTORY_PATH = ROOT / "publisher-catalogs.json.gz"
PUBLISHER_RECORDS = {}
if HISTORY_PATH.is_file():
    with gzip.open(HISTORY_PATH, "rt", encoding="utf-8") as history:
        PUBLISHER_RECORDS = json.load(history)
SOURCES = {
    "local": ("本机书架", "multi", None, "/reader"),
    "qq": ("腾讯动漫", "zh", p.qq, "https://ac.qq.com/"),
    "comick": ("ComicK", "en", comick.search, comick.BASE + "/"),
    "dongman": ("咚漫", "zh", p.dongman, p.DM),
    "sf": ("菠萝包轻小说", "zh", p.sf, p.SF_BOOK),
    "kaku": ("Kakuyomu", "ja", p.kakuyomu, p.KAKU),
    "narou": ("小説家になろう", "ja", p.narou_search, p.NAROU),
    "pixivcomic": ("Pixiv 漫画投稿", "multi", partial(p.pixiv_search, kind="comic"), p.PIXIV + "/"),
    "pixivnovel": ("Pixiv 小说投稿", "multi", partial(p.pixiv_search, kind="novel"), p.PIXIV + "/novel/"),
    "linovel": ("哔哩轻小说", "zh", lambda _: p.linovel_catalog(), p.LINOVEL),
    **{key: (name, "ja", {"ogyaaa": p.ogyaaa, "border": p.comicborder}.get(key, partial(p.giga, base=f"https://{host}")), f"https://{host}/")
       for key, (name, host, _) in r.GIGA.items()},
    "boost": ("Comic Boost", "ja", p.boost, p.BOOST),
    "yawa": ("柔软 Spirits", "ja", p.yawaspi, p.YAWA),
    "magapoke": ("Magazine Pocket", "ja", p.magapoke, p.MAGA),
    "kado": ("KadoComi", "ja", p.kadocomi, p.KADO),
    "gangan": ("Gangan ONLINE", "ja", p.gangan, p.GANGAN),
    "jnc": ("J-Novel Club", "en", p.jnovel, p.JNC),
    **{key: (name, lang, partial(p.webtoon_search, locale=p.WEBTOON_LOCALES[key]),
             f"{p.WEBTOONS}/{p.WEBTOON_LOCALES[key]}/")
       for key, name, lang in (
           ("webtoon", "WEBTOON", "en"), ("webtoon-tw", "LINE WEBTOON", "hant"),
           ("webtoon-es", "WEBTOON Español", "es"), ("webtoon-fr", "WEBTOON Français", "fr"),
           ("webtoon-de", "WEBTOON Deutsch", "de"), ("webtoon-id", "WEBTOON Indonesia", "id"),
           ("webtoon-th", "WEBTOON Thailand", "th"),
       )},
    "wuxia": ("Wuxiaworld", "en", None, p.WUXIA + "/novels"),
    "globalcomix": ("GlobalComix", "en", None, "https://globalcomix.com/"),
    "naver": ("NAVER WEBTOON", "ko", None, p.NAVER + "/"),
    "tapas": ("Tapas", "en", None, "https://tapas.io/"),
    "nami": ("NamiComi", "en", None, "https://namicomi.com/en/"),
    "aozora": ("青空文库", "ja", None, "https://www.aozora.gr.jp/"),
    "dex": ("MangaDex", "multi", p.mangadex, p.DEX),
    "nico": ("Niconico 漫画", "ja", p.nicomanga, p.NICO),
    "dm5": ("动漫屋 DM5", "zh", p.dm5, p.DM5),
    "jisu": ("极速漫画", "zh", jisu_search, JISU),
    "zaimanhua": ("再漫画", "zh", chinese.zaimanhua_search, chinese.ZAIMANHUA),
    "kanman": ("看漫画", "zh", chinese.kanman_search, chinese.KANMAN + "/sort/"),
    "dongmanla": ("动漫啦", "zh", partial(chinese.web_comic_search, chinese.DONGMANLA), chinese.DONGMANLA),
    "dingmanhua": ("顶漫画", "zh", partial(chinese.web_comic_search, chinese.DINGMANHUA), chinese.DINGMANHUA),
    "wmanhua": ("W漫画", "zh", partial(chinese.web_comic_search, chinese.WMANHUA), chinese.WMANHUA),
    "aisamanhua": ("爱飒漫画", "zh", partial(chinese.kanman_search, base=chinese.AISAMANHUA), chinese.AISAMANHUA),
    "manben": ("漫本", "zh", partial(chinese.web_comic_search, chinese.MANBEN), chinese.MANBEN),
    "manwa": ("漫蛙漫画", "zh", chinese.manwa_search, chinese.MANWA),
    "wmh1234": ("漫画1234", "zh", chinese.wmh1234_search, chinese.WMH1234),
    "hipmh": ("嬉皮漫画", "zh", chinese.hipmh_search, chinese.HIPMH),
    "baozi": ("包子漫画", "hant", chinese.baozi_search, chinese.BAOZI),
    "bzmh": ("包子漫画（新）", "hant", chinese.bzmh_search, chinese.BZMH),
    "manhuagui": ("漫画柜", "zh", chinese.manhuagui_search, chinese.MANHUAGUI),
    "dogemanga": ("漫画狗", "zh", chinese.dogemanga_search, chinese.DOGEMANGA),
    "mangashe": ("漫画社", "zh", chinese.mangashe_search, chinese.MANGASHE),
    "terra": ("泰拉记事社", "zh", None, chinese.HYPERGRYPH + "/terra-historicus/"),
    "talos": ("塔卫二记事社", "zh", None, chinese.HYPERGRYPH + "/talos-ii-historicus/"),
    "bh3": ("崩坏3官方漫画", "zh", None, chinese.BH3 + "/book"),
    **{f"genshin-{locale}": ("原神官方漫画", language, None, f"{chinese.GENSHIN}/{locale}/manga")
       for locale, (_, language, _) in chinese.GENSHIN_EDITIONS.items()},
    **{f"peppercarrot-{locale}": ("Pepper&Carrot 官网", language, None,
                                 f"{chinese.PEPPERCARROT}/{locale}{chinese.PEPPERCARROT_WORK}")
       for locale, (language, _) in chinese.PEPPERCARROT_EDITIONS.items()},
    "gshe": ("G社漫画", "zh", None, chinese.GSHE + "/manga"),
    "mh160": ("漫画160", "zh", None, chinese.MH160 + "/kanmanhua/all/"),
    "ganma": ("GANMA!", "ja", None, webcomics.GANMA + "/web"),
    "lackadaisy": ("Lackadaisy 官网", "en", None, webcomics.LACKADAISY + webcomics.LACKADAISY_WORK),
    **{key: (config["title"] + " 官网", "en", None, "https://" + config["host"] + config["work"])
       for key, config in webcomics.OFFICIAL_ARCHIVES.items()},
    "kaobei": ("拷贝漫画", "zh", chinese.kaobei_search, chinese.KAOBEI + "/tag/26/"),
    "manhuaren": ("漫画人", "zh", chinese.manhuaren_search, chinese.MANHUAREN + "/search/"),
    "sfcomic": ("菠萝包漫画", "zh", chinese.sf_comics_search, chinese.SF_COMICS + "/"),
    "standard": ("Standard Ebooks", "en", p.standard, p.STANDARD),
    "gutenberg": ("Project Gutenberg", "en", p.gutenberg, p.GUTENBERG),
    "kadokawa": ("角川出版书目", "ja", kadokawa_search, KADOKAWA),
    **{key: (name, "en" if key in ENGLISH_CATALOGS else "ja", None, url)
       for key, (name, url) in CATALOGS.items() if key in PUBLISHER_RECORDS and key != "narou"},
    "anilist": ("AniList", "en", p.anilist, "https://anilist.co/"),
    "kitsu": ("Kitsu", "en", p.kitsu, "https://kitsu.io/"),
    "updates": ("MangaUpdates", "en", p.manga_updates, "https://www.mangaupdates.com/"),
    "openlibrary": ("Open Library 书目", "en", p.openlibrary, "https://openlibrary.org/"),
    "internetarchive": ("Internet Archive 书目", "en", p.internetarchive, "https://archive.org/"),
    "shikimori": ("Shikimori 漫画目录", "ru", p.shikimori, "https://shikimori.io/"),
    "bookwalker": ("BOOK☆WALKER", "ja", p.bookwalker, "https://bookwalker.jp/"),
    "wattpad": ("Wattpad 小说", "en", p.wattpad, "https://www.wattpad.com/"),
    "lezhin": ("Lezhin 韩漫", "ko", p.lezhin, "https://www.lezhin.com/"),
    "kakao_page": ("KakaoPage", "ko", p.kakao_page, "https://page.kakao.com/"),
    "bomtoon": ("Bomtoon", "ko", p.bomtoon, "https://www.bomtoon.com/"),
    **{key: (name, "en", partial(mghcomics.search, key), mghcomics.base(key))
       for key, (name, _) in mghcomics.SOURCES.items()},
    mangaworld.SOURCE: ("MangaWorld", "it", mangaworld.search, mangaworld.BASE),
    mangataro.SOURCE: ("MangaTaro", "en", mangataro.search, mangataro.BASE),
    weebcentral.SOURCE: ("Weeb Central", "en", weebcentral.search, weebcentral.BASE),
        mkzhan.SOURCE: ("漫客栈", "zh", mkzhan.search, mkzhan.BASE),
    mangapill.SOURCE: ("MangaPill", "en", mangapill.search, mangapill.BASE),
    novelfull.SOURCE: ("NovelFull", "en", novelfull.search, novelfull.BASE),
    biquge365.SOURCE: ("笔趣阁365", "zh", biquge365.search, biquge365.BASE + "/"),
    wysc.SOURCE: ("无忧书城", "zh", wysc.search, wysc.BASE + "/"),
    mangaread.SOURCE: ("MangaRead", "en", mangaread.search, mangaread.BASE),
    toonily.SOURCE: ("Toonily", "en", toonily.search, toonily.BASE),
    **{key: (cfg["name"], "en", partial(mangafamily.search, key),
             f"https://{cfg['host']}") for key, cfg in mangafamily.CONFIG.items()},
}
CANDIDATE_SOURCES = set()
# sources-extra.json 的原始元数据，供来源包导出/启停接口使用。
EXTRA_META = {}
# 3.10：来源包可选 Python 适配器（search/directory/chapter），运行时按 source 调度。
SOURCE_ADAPTERS = {}
# 「默认语种范围」：设置页可切，None 表示不筛
LANGUAGE_SCOPE = {
    "all": None,
    "zh": {"zh", "hant"},
    "ja": {"ja"},
    "en": {"en"},
    "zh-ja-en": {"zh", "hant", "ja", "en"},
}
try:
    for _extra in json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8")):
        key = _extra["id"]
        EXTRA_META[key] = dict(_extra)
        if key not in SOURCES:
            fast = _extra.get("theme") == "inventory"
            if _extra.get("theme") == "legado":
                lookup = partial(legado.search, home=_extra["home"], search_url=_extra.get("search_url", ""),
                                 charset=_extra.get("charset", "utf-8"))
            else:
                lookup = partial(wpsites.search, home=_extra["home"], fast=fast,
                                 search_url=_extra.get("search_url", ""))
            SOURCES[key] = (_extra["name"], _extra["lang"], lookup, _extra["home"])
            CANDIDATE_SOURCES.add(key)
except (OSError, ValueError):
    pass
# alpha.10：安全桥 SPA 适配器（搜索/目录/章节/首图走固定提取器封闭通道，不开放任意 JS/host）。
for _spa_id, _spa_cfg in spa_sources.REGISTRY.items():
    if _spa_id not in SOURCES:
        SOURCES[_spa_id] = (_spa_cfg["name"], "en",
                            partial(spa_sources.search, _spa_id), _spa_cfg["home"])
        CANDIDATE_SOURCES.add(_spa_id)
    SOURCE_ADAPTERS[_spa_id] = spa_sources.Adapter(_spa_id)
    # 仅把 home 注册给通用阅读器做章节/图页格式校验；正文取页仍走安全桥固定通道。
    generic_reader.register(_spa_id, _spa_cfg["home"])
# 4.0.0：站点目录（仅注册，不参与搜索/阅读，不计入可读）。只收录真实公开站点，
# 排除 NSFW 与元数据站；host 与现有 SOURCES 重复的自动跳过。
SOURCE_DIRECTORY = {}
try:
    _known_hosts = set()
    for _n, _l, _lookup, _link in SOURCES.values():
        try:
            _known_hosts.add((urlsplit(_link).hostname or "").lower().removeprefix("www."))
        except ValueError:
            continue
    for _row in json.loads((ROOT / "sources-directory.json").read_text(encoding="utf-8")):
        _host = str(_row.get("host") or "").lower().removeprefix("www.")
        _key = str(_row.get("id") or "").strip()
        if not _key or not _host or _host in _known_hosts or _key in SOURCES:
            continue
        if _row.get("theme") != "directory":
            continue
        _known_hosts.add(_host)
        SOURCE_DIRECTORY[_key] = _row
except (OSError, ValueError, AttributeError):
    SOURCE_DIRECTORY = {}
METADATA = {"anilist", "kitsu", "updates"}
# 来源置信度：由 audit-loop/build_confidence.py 按逐源实测结果生成。
# 没进文件的来源给一个保守基线，绝不凭空写成高分。
try:
    _confidence_rows = json.loads((ROOT / "source-confidence.json").read_text(encoding="utf-8"))
    CONFIDENCE = {str(row.get("id")): row for row in _confidence_rows.get("sources", [])}
except (OSError, ValueError, AttributeError):
    CONFIDENCE = {}


def _confidence_base(key):
    row = CONFIDENCE.get(key)
    if row:
        return {"score": int(row.get("score", 70)), "tier": row.get("tier", "medium"),
                "verified": bool(row.get("verified")), "checks": int(row.get("checks", 0)),
                "evidence": str(row.get("evidence") or ""), "health": source_health.snapshot(key)}
    if key == "local":
        return {"score": 99, "tier": "high", "verified": True, "checks": 0, "evidence": "本机书架",
                "health": source_health.snapshot(key)}
    if key in mghcomics.SOURCES:
        return {"score": 90, "tier": "high", "verified": True, "checks": 0, "evidence": "官方/平台目录",
                "health": source_health.snapshot(key)}
    if key in METADATA:
        return {"score": 82, "tier": "medium", "verified": True, "checks": 0, "evidence": "元数据索引",
                "health": source_health.snapshot(key)}
    if key in CANDIDATE_SOURCES:
        return {"score": 72, "tier": "medium", "verified": True, "checks": 0, "evidence": "已通过站内搜索验证",
                "health": source_health.snapshot(key)}
    if key in r.CHAPTER_RULES or key in r.GIGA or key in webbridge.READABLE:
        return {"score": 86, "tier": "high", "verified": True, "checks": 0, "evidence": "内置可内读来源",
                "health": source_health.snapshot(key)}
    return {"score": 76, "tier": "medium", "verified": True, "checks": 0, "evidence": "内置来源",
            "health": source_health.snapshot(key)}


def confidence_of(key):
    base = _confidence_base(key)
    base["score"] = source_health.adjust(key, base["score"])
    base["tier"] = "high" if base["score"] >= 85 else "medium" if base["score"] >= 70 else "low"
    return base


DEGRADED_SOURCES = {
    "ws-mgread", "wmanhua", "ws-legado-2026-cn-webmota-com",
    "ws-legado-2026-guoman8-cc", "comick",
}
# 已确认上游没有作品页/图页、或长期 Cloudflare 403 的来源：搜索阶段直接跳过。
# 它们仍保留在来源页，方便以后站点恢复时手动打开/重新探测。
DEAD_SEARCH_SOURCES = {
    "ws-mgread", "wmanhua", "ws-legado-2026-cn-webmota-com",
    "ws-legado-2026-guoman8-cc", "comick",
}
# 3.9.21：批量实测连续两轮在同一阶段失败，自动进入隔离；与人工 quarantine 分开，
# 方便来源页恢复按钮只恢复自动隔离、不误删历史人工证据。
AUTO_QUARANTINE = {}
try:
    _auto_quarantine_rows = json.loads((ROOT / "source-quarantine-auto.json").read_text(encoding="utf-8"))
    AUTO_QUARANTINE = {str(row["id"]): row for row in _auto_quarantine_rows.get("sources", [])
                       if row.get("id")}
    DEAD_SEARCH_SOURCES |= set(AUTO_QUARANTINE)
except (OSError, ValueError, AttributeError):
    pass
# 逐源扫描证据：>50 次尝试仍 0 次成功、且无法稳定内读的来源，默认不再进搜索池。
# 名单由 audit-loop/build_quarantine.py 从 sweep.sqlite3 生成；来源页仍保留记录。
QUARANTINE = {}
try:
    _quarantine_rows = json.loads((ROOT / "source-quarantine.json").read_text(encoding="utf-8"))
    QUARANTINE = {str(row["id"]): row for row in _quarantine_rows.get("sources", [])
                  if row.get("id")}
    DEAD_SEARCH_SOURCES |= set(QUARANTINE)
except (OSError, ValueError, AttributeError):
    pass
# 这些源是中文/常用阅读链路的主力，偶发超时不能被“连续失败”直接整轮跳过，
# 否则用户搜一部作品时会出现“明明有源却完全没结果”。
TRUSTED_SEARCH_SOURCES = {
    "jisu", "manhuaren", "dm5", "kaobei", "dex", "ws-weebcentral",
    "sf", "kaku", "sunday", "manhuagui", "zaimanhua",
}


def source_rank(key, preferred=None):
    preferred = preferred or set()
    score = confidence_of(key)["score"]
    # 3.9.15：这些源在真实链路里已确认是上游死页/风控页（不是“缺手写规则”）：
    # 搜索仍保留结果，但不让它们排在最前面冒充可读源。
    if key in DEGRADED_SOURCES:
        score = min(score, 45)
    # 3.10：S/A 级进入首屏；B 级补搜；C 级延后/手动。层级来自统一契约与最近审计。
    try:
        tier = current_source_tiers().get(key, "C")
    except Exception:  # noqa: BLE001
        tier = "C"
    tier_rank = {"S": 0, "A": 1, "B": 2, "C": 3}.get(tier, 3)
    return (key not in preferred, tier_rank, -score, key not in mghcomics.SOURCES,
            key.startswith("ws-"), key)


def source_diagnostic_sites(limit=28):
    """把真实来源主页按域名去重，交给 V2Ray 体检；不拿假站点凑数。"""
    preferred = set(prefs.load()["search"].get("preferred") or [])
    rows, seen = [], set()
    ordered = sorted(SOURCES, key=lambda key: source_rank(key, preferred))
    for key in ordered:
        if (key in METADATA or key in CANDIDATE_SOURCES or key in DEAD_SEARCH_SOURCES
                or key in DISABLED_SOURCES):
            continue
        name, lang, _lookup, link = SOURCES[key]
        if not link or not link.startswith(("http://", "https://")):
            continue
        try:
            host = (urlsplit(link).hostname or "").lower()
        except ValueError:
            continue
        if not host or host in seen:
            continue
        seen.add(host)
        hint = network.source_region_hint(key, link, lang)
        rows.append((name, link, hint["regions"], key))
        if len(rows) >= limit:
            break
    return rows


@lru_cache(maxsize=1)
def _readable_extras():
    """已验证可内读的候选源集合（用来在扩大搜索时优先排前面）。"""
    try:
        rows = json.loads((ROOT / "sources-extra-readable.json").read_text(encoding="utf-8"))
        if isinstance(rows, dict):
            return set(rows)
        if isinstance(rows, list):
            return {row.get("id") or row.get("source") for row in rows if isinstance(row, dict)} - {None}
    except (OSError, ValueError):
        pass
    return set()
ADULT_WORDS = re.compile(
    r"(porn|hentai|manhwa18|manga18|xxx|nsfw|smut|lewd|erotic|babes|nude|naked"
    r"|onlyfans|fansly|camgirl|escort|milf|adult"
    r"|po18|p18|18禁|🔞|御书屋|肉文|h小说|成人小说网|hxspp|crxs|litu100|rule34"
    r"|禁漫|里番|无码|幼女|萝莉|人妻|乱伦|调教|海棠|寂寞书屋|情人游戏|耽美小说"
    r"|danmeirouwen|jmshuwu|qingrenyouxi)", re.I)


def _lookup_for_pack(item):
    """来源包 → 可调用的 search；新增来源不需要改核心搜索代码。"""
    fast = item.get("theme") == "inventory"
    adapter = str(item.get("adapter") or "").strip().lower()
    if adapter == "python":
        return sourcepack.load_python_adapter(item).search
    if item.get("theme") == "legado" or adapter == "legado":
        return partial(legado.search, home=item["home"], search_url=item.get("search_url", ""),
                       charset=item.get("charset", "utf-8"))
    return partial(wpsites.search, home=item["home"], fast=fast,
                   search_url=item.get("search_url", ""))


def register_extra(item):
    """把一个通过探测/来源包导入的站点挂进当前进程的来源表，免重启生效。"""
    key = item["id"]
    if key not in SOURCES:
        if str(item.get("adapter") or "").strip().lower() == "python":
            SOURCE_ADAPTERS[key] = sourcepack.load_python_adapter(item)
            lookup = SOURCE_ADAPTERS[key].search
        else:
            lookup = _lookup_for_pack(item)
        SOURCES[key] = (item["name"], item["lang"], lookup, item["home"])
        CANDIDATE_SOURCES.add(key)
    return key


CUSTOM_PACKS = {}
PACK_ERRORS = {}


def _apply_custom_packs():
    """3.10.0：加载 source-packs/custom.json 里通过导入写入的本地来源包。"""
    try:
        rows = sourcepack.read_custom_packs()
    except Exception as exc:  # noqa: BLE001
        PACK_ERRORS["_custom"] = str(exc)[:200]
        return
    for raw in rows:
        try:
            pack = sourcepack.normalize_pack(raw)
            key = pack["id"]
            CUSTOM_PACKS[key] = pack
            if key not in SOURCES:
                register_extra(pack)
        except Exception as exc:  # noqa: BLE001
            PACK_ERRORS[str(raw.get("id") or "?")] = str(exc)[:200]


_apply_custom_packs()
DISABLED_SOURCES = {key for key in sourcepack.disabled_ids() if key in SOURCES}


def discover_source(raw):
    """四关探测：首页可读 → 站内搜索有结果 → 目录有章节 → 首话有正文图。"""
    value = (raw or "").strip()
    if not value:
        return {"ok": False, "stage": "input", "message": "先填一个站点域名"}
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    host = (parts.hostname or "").lower().removeprefix("www.")
    if not host or "." not in host or " " in host:
        return {"ok": False, "stage": "input", "message": "域名格式不正确"}
    if ADULT_WORDS.search(host):
        return {"ok": False, "stage": "reject", "message": "这个站点属于成人内容，漫卷不接入"}
    home = f"https://{host}"
    key = "ws-" + host.replace(".", "-")
    if key in SOURCES:
        return {"ok": False, "stage": "exists", "message": "这个站点已经在来源表里了"}
    for _name, _lang, _lookup, _link in SOURCES.values():
        try:
            if urlsplit(_link).hostname in {host, "www." + host}:
                return {"ok": False, "stage": "exists", "message": f"「{_name}」已经在来源表里了"}
        except ValueError:
            continue

    try:
        landing = p.fetch(home, timeout=(5, 25), max_bytes=4_000_000, referer=home).content.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "stage": "home", "message": f"首页打不开（{exc}）"}
    if not landing:
        return {"ok": False, "stage": "home", "message": "首页没有返回内容"}

    hits = []
    for probe in ("one piece", "manga"):
        try:
            hits = wpsites.search(probe, home=home) or []
        except Exception:  # noqa: BLE001
            hits = []
        if hits:
            break
    if not hits:
        return {"ok": False, "stage": "search", "message": "站内搜不到作品，通用适配器读不了这个站"}

    work = hits[0]["url"]
    try:
        chapters = wpsites.directory(work, home=home) or []
    except Exception:  # noqa: BLE001
        chapters = []
    if not chapters:
        return {"ok": False, "stage": "directory", "message": "作品页收不到章节链接"}

    try:
        pages = wpsites.read(chapters[0]["url"], home=home) or []
    except Exception:  # noqa: BLE001
        pages = []
    if not pages:
        return {"ok": False, "stage": "pages", "message": "章节页收不到正文图"}

    title = re.search(r"<title[^>]*>([^<]{2,80})</title>", landing, re.I)
    name = re.sub(r"\s*[-|–—].*$", "", (title[1] if title else host)).strip() or host
    lang = "multi"
    if re.search(r"[\u3040-\u30ff]", landing):
        lang = "ja"
    elif re.search(r"[\uac00-\ud7af]", landing):
        lang = "ko"
    elif re.search(r"[\u4e00-\u9fff]", landing):
        lang = "zh"
    elif re.search(r'\blang=["\']en', landing, re.I):
        lang = "en"
    item = {"id": key, "name": name, "lang": lang, "home": home, "host": host, "theme": "generic"}
    path = ROOT / "sources-extra.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            rows = []
    except (OSError, ValueError):
        rows = []
    if not any(row.get("id") == key for row in rows):
        rows.append(item)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(path)
    register_extra(item)
    ensure_generic_source(key, home)
    return {"ok": True, "source": key, "name": name, "lang": lang, "home": home,
            "sample_work": work, "chapters": len(chapters), "pages": len(pages),
            "message": f"已接入「{name}」：目录 {len(chapters)} 话、首话 {len(pages)} 页"}


def import_legado_sources(text, query="斗破", lang="zh"):
    """导入 Legado JSON 书源：只接受 GET 搜索，逐源实测至少命中 2 条作品页后写入。
    这是给用户补源用的，不把没验证过的书源塞进来源表。"""
    if not isinstance(text, str) or len(text) > 2_000_000:
        return {"ok": False, "error": "文件太大或内容为空"}
    query = (query or "斗破").strip()[:80]
    lang = lang if lang in {"zh", "hant", "ja", "ko", "en", "th", "fr", "id", "es", "pt", "ru"} else "zh"
    try:
        payload = json.loads(text)
    except ValueError:
        return {"ok": False, "error": "不是合法 JSON"}
    rows = payload.get("sources") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        rows = [payload] if isinstance(payload, dict) else []
    rows = [row for row in rows if isinstance(row, dict)][:40]
    if not rows:
        return {"ok": False, "error": "没有找到书源对象"}

    path = ROOT / "sources-extra.json"
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(existing, list):
            existing = []
    except (OSError, ValueError):
        existing = []
    existing_ids = {str(row.get("id") or "") for row in existing}
    existing_hosts = set()
    for _name, _lang, _lookup, link in SOURCES.values():
        try:
            host = (urlsplit(link).hostname or "").lower().removeprefix("www.")
            if host:
                existing_hosts.add(host)
        except ValueError:
            continue

    def prepare(row):
        name = str(row.get("bookSourceName") or "").strip()[:60]
        home = str(row.get("bookSourceUrl") or "").strip().rstrip("/")
        raw = str(row.get("searchUrl") or "").strip()
        if not name or not home.startswith("http") or not raw:
            return None, "缺少 bookSourceName/bookSourceUrl/searchUrl"
        # 3.10：支持 Legado 的简单 GET/POST 搜索；含 JS 脚本或复杂自定义函数的仍跳过。
        if re.search(r"@js|<js>|java\.|\bJavaScript\b", raw, re.I):
            return None, "暂不支持 JS 搜索"
        method_match = re.search(r"['\"]?method['\"]?\s*:\s*['\"](\w+)['\"]", raw, re.I)
        if method_match and method_match.group(1).upper() not in {"GET", "POST"}:
            return None, "暂不支持该搜索方法"
        charset = "utf-8"
        match = re.search(r"charset\s*['\"]?\s*:\s*['\"]([^'\"]+)", raw, re.I)
        if match:
            charset = match[1]
        # 不再截断 `url,{options}`：legado.search 会解析 method/body/charset。
        raw = raw.strip().strip("'\"")
        if not raw:
            return None, "searchUrl 为空"
        raw = raw.replace("{{key}}", "{query}").replace("{key}", "{query}")
        if "{query}" not in raw.replace("{{key}}", "{query}").replace("{key}", "{query}"):
            return None, "searchUrl 没有 {query} 占位符"
        try:
            host = (urlsplit(home).hostname or "").lower().removeprefix("www.")
        except ValueError:
            return None, "bookSourceUrl 格式错误"
        if not host or "." not in host or ADULT_WORDS.search(name + " " + host):
            return None, "域名无效或属于成人站点"
        key = "ws-im-" + hashlib.sha1((home + name).encode("utf-8")).hexdigest()[:10]
        return {"id": key, "name": name, "lang": lang, "home": home, "host": host,
                "theme": "legado", "search_url": raw, "charset": charset}, ""

    prepared = []
    rejected = []
    for row in rows:
        item, why = prepare(row)
        if item:
            if item["id"] in existing_ids:
                rejected.append({"name": item["name"], "reason": "已经导入过"})
            elif item["host"] in existing_hosts:
                rejected.append({"name": item["name"], "reason": "该域名已经在来源表里"})
            else:
                existing_hosts.add(item["host"])
                prepared.append(item)
        else:
            rejected.append({"name": str(row.get("bookSourceName") or "未命名")[:60], "reason": why})

    def probe(item):
        try:
            hits = legado.search(query, home=item["home"], search_url=item["search_url"],
                                 charset=item.get("charset", "utf-8"))
            if len(hits) >= 2:
                return item, len(hits)
        except Exception:
            pass
        return item, 0

    accepted = []
    if prepared:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for item, hits in pool.map(probe, prepared):
                if hits >= 2:
                    accepted.append((item, hits))
                else:
                    rejected.append({"name": item["name"], "reason": "搜索实测不足 2 条作品页"})

    if not accepted:
        return {"ok": False, "error": "没有通过实测的书源", "rejected": rejected[:20]}

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for item, _hits in accepted:
        existing.append(item)
        existing_ids.add(item["id"])
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)

    confidence_path = ROOT / "source-confidence.json"
    try:
        confidence = json.loads(confidence_path.read_text(encoding="utf-8"))
        if not isinstance(confidence, dict):
            confidence = {"total": 0, "sources": []}
    except (OSError, ValueError):
        confidence = {"total": 0, "sources": []}
    known = {row.get("id") for row in confidence.get("sources", []) if isinstance(row, dict)}
    for item, hits in accepted:
        register_extra(item)
        if item["id"] not in known:
            confidence.setdefault("sources", []).append({
                "id": item["id"], "score": 78, "tier": "medium", "verified": True, "checks": 1,
                "evidence": f"导入实测「{query}」命中 {hits} 条作品页 · {now}"})
    confidence["total"] = len(confidence.get("sources", []))
    temp = confidence_path.with_suffix(".tmp")
    temp.write_text(json.dumps(confidence, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(confidence_path)
    return {"ok": True, "added": len(accepted), "rejected": rejected[:20],
            "sources": [{"id": item["id"], "name": item["name"]} for item, _ in accepted]}


UPDATE_MANIFEST_CACHE = {"at": 0.0, "data": {}}
# 负缓存（远端不可达/清单非法/过期而回退内置清单）只保留 30 秒，避免一次冷启瞬时失败
# 被 300 秒正缓存放大；正缓存（远端清单）保持 300 秒。
UPDATE_MANIFEST_TTL = 300
UPDATE_MANIFEST_FALLBACK_TTL = 30
UPDATE_MANIFEST_RAW_URL = ("https://raw.githubusercontent.com/Lucy2025-creator/mangjuan/"
                          "main/app-manifest.json")
UPDATE_MANIFEST_API_URL = ("https://api.github.com/repos/Lucy2025-creator/mangjuan/"
                           "contents/app-manifest.json")


def _load_local_manifest() -> dict:
    try:
        local = json.loads((ROOT / "app-manifest.json").read_text(encoding="utf-8"))
        return local if isinstance(local, dict) else {}
    except (OSError, ValueError):
        return {}


def _remote_manifest_from_raw() -> dict:
    """优先读 raw.githubusercontent.com：无 GitHub API 60 次/小时匿名限流。"""
    payload = json.loads(p.fetch(
        UPDATE_MANIFEST_RAW_URL + f"?ts={int(time.time())}",
        timeout=(3, 8), max_bytes=300_000,
        referer="https://github.com/").content.decode("utf-8", "replace"))
    if not isinstance(payload, dict):
        raise ValueError("远端清单不是对象")
    # 兼容代理/旧端点返回 Contents API 信封（含 base64 content），避免重复请求。
    if "versionCode" not in payload and isinstance(payload.get("content"), str):
        decoded = json.loads(base64.b64decode(payload["content"]).decode("utf-8", "replace"))
        if not isinstance(decoded, dict):
            raise ValueError("远端清单不是对象")
        return decoded
    return payload


def _remote_manifest_from_api() -> dict:
    """API Contents 回退路径（兼容旧行为与 raw 不可达网络）。"""
    payload = json.loads(p.fetch(
        UPDATE_MANIFEST_API_URL + f"?ref=main&ts={int(time.time())}",
        timeout=(4, 12), max_bytes=300_000,
        referer="https://github.com/").content.decode("utf-8", "replace"))
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        raise ValueError("远端清单响应结构无效")
    raw_content = base64.b64decode(payload["content"]).decode("utf-8", "replace")
    remote = json.loads(raw_content)
    if not isinstance(remote, dict):
        raise ValueError("远端清单不是对象")
    return remote


def app_update_manifest():
    """优先读 GitHub main 上的清单，装到手机后不用等下一次打包也能看到新版本。
    线上取不到时退回 App 内置清单，保证离线至少能检查当前版本。

    兼容契约：原有 ``versionCode/versionName/apkUrl/mirrorUrl/sha256/size/changelog``
    等键保持不变；额外附带 ``updateCheck`` 诊断块，供前端区分“远端有新版”与
    “远端不可达、仅回退内置清单”（旧客户端忽略未知字段，不受影响）。
    """
    local = _load_local_manifest()
    now = time.monotonic()
    cached = UPDATE_MANIFEST_CACHE
    if cached["data"]:
        check = cached["data"].get("updateCheck") or {}
        transient = bool(check.get("fallback")) and str(check.get("reason") or "") in {
            "remote_unreachable", "manifest_invalid", "local_fallback"}
        ttl = UPDATE_MANIFEST_FALLBACK_TTL if transient else UPDATE_MANIFEST_TTL
        if now - cached["at"] < ttl:
            return cached["data"]

    remote = None
    reason = "remote_unreachable"
    last_error = ""
    for fetcher in (_remote_manifest_from_raw, _remote_manifest_from_api):
        try:
            candidate = fetcher()
            if int(candidate.get("versionCode") or 0) < int(local.get("versionCode") or 0):
                reason = "remote_stale"
                remote = None
                break
            if int(candidate.get("versionCode") or 0) <= 0:
                last_error = "manifest_invalid"
                continue
            remote = candidate
            reason = "remote_ok"
            version = str(remote.get("versionName") or "")
            if version:
                # 旧清单可能把 apkUrl 写成上一版的下载地址；下载地址必须跟清单版本一致，
                # 否则更新提示会下载 404 或旧包。
                expected = (f"https://github.com/Lucy2025-creator/mangjuan/releases/download/"
                            f"v{version}/mangjuan-{version}.apk")
                remote["apkUrl"] = expected
                remote["mirrorUrl"] = expected
            break
        except Exception:  # noqa: BLE001  单个端点任何失败都尝试下一个端点
            continue
    if remote is None and reason == "remote_unreachable" and last_error == "manifest_invalid":
        reason = "manifest_invalid"

    if remote is not None:
        manifest = dict(remote)
        manifest["updateCheck"] = {"remote": True, "fallback": False, "reason": reason}
    else:
        manifest = dict(local)
        manifest["updateCheck"] = {"remote": False, "fallback": True,
                                   "reason": reason or "local_fallback"}
    UPDATE_MANIFEST_CACHE.update(at=now, data=manifest)
    return manifest


DEFERRED_READ = {"qq", "dongman", "sf", "gangan", "jnc", "naver", "tapas", "yawa", "kakupublished",
                 "estar", "wuxia", "shincho-nex", *p.WEBTOON_LOCALES}
def inline_directory(source, url, page):
    if page != 1:
        raise p.SourceError("目录页码无效")
    item = r.manifest(source, r.directory_work(source, url))
    if item["mode"] != "chapters":
        raise p.SourceError("来源没有返回章节目录")
    return item


def single_page_directory(loader, name=""):
    """适配只提供单页目录的手写适配器；/api/contents 会把 page 作为第二个参数传入。"""
    def read(url, page=1):
        if int(page or 1) != 1:
            raise p.SourceError(f"{name or '该来源'}只有一页目录")
        return loader(url)
    return read


PAGED_CONTENTS = {**dict.fromkeys(p.WEBTOON_LOCALES, p.webtoon_directory),
                  "dongman": p.webtoon_directory, "naver": p.naver_directory,
                  "narou": p.narou_directory, "kaku": p.kaku_directory, "kakupublished": p.kaku_directory,
                  "wuxia": p.wuxia_directory,
                  "tapas": p.tapas_directory,
                  globalcomix.SOURCE: globalcomix.directory,
                  "kado": p.kadocomi_directory,
                  "dm5": dm5_directory, "jisu": dm5_directory, "sf": p.sf_directory,
                  "dex": p.dex_directory, "hipmh": chinese.hipmh_directory,
                  comick.SOURCE: comick.directory,
                  **{key: partial(webcomics.directory, key)
                     for key in ("ganma", "nami", "lackadaisy", *webcomics.OFFICIAL_ARCHIVES)},
                  **{key: partial(inline_directory, key)
                     for key in ("essay", "saizensen", "linovel", *mghcomics.SOURCES)},
                  **{key: partial(chinese.directory, key) for key in chinese.DIRECTORIES},
                  mangaworld.SOURCE: mangaworld.directory, mangataro.SOURCE: mangataro.directory,
                  weebcentral.SOURCE: weebcentral.directory, mkzhan.SOURCE: mkzhan.directory,
                  biquge365.SOURCE: single_page_directory(biquge365.directory, "笔趣阁365"),
                  wysc.SOURCE: single_page_directory(wysc.directory, "无忧书城"),
                  # 这些站原先只有 read() 注册在 CHAPTER_RULES，没有目录入口；
                  # 搜索结果一旦是作品页，/api/contents 就会报“这个来源没有可用的章节目录”。
                  "mangapill": lambda url, page: mangapill.directory(url),
                  "mangaread": lambda url, page: mangaread.directory(url),
                  "toonily": lambda url, page: toonily.directory(url),
                  "novelfull": lambda url, page: novelfull.directory(url),
                  **{key: partial(mangafamily.directory, key) for key in mangafamily.CONFIG}}
WORK_PATTERNS = {
    "mangapill": mangapill.WORK,
    "mangaread": mangaread.WORK,
    "toonily": toonily.WORK,
    "novelfull": novelfull.WORK,
    mangaworld.SOURCE: mangaworld.WORK,
    mangataro.SOURCE: mangataro.WORK,
    weebcentral.SOURCE: weebcentral.WORK,
    mkzhan.SOURCE: mkzhan.WORK,
    biquge365.SOURCE: biquge365.WORK,
    wysc.SOURCE: wysc.WORK,
    **{key: mangafamily.WORK for key in mangafamily.CONFIG},
    **{key: mghcomics.WORK for key in mghcomics.SOURCES},
}
# 3.9.14：搜索层 519 个来源里，只有 114 个手写了 CHAPTER_RULES；剩下 405 个
# 一旦点搜索结果就会统一报“此链接的格式不受内置阅读器支持”。
# 这里给所有带有效站点 home 的来源注册通用网页阅读器，保留手写规则优先。
GENERIC_SOURCES = set()
for _key, (_name, _lang, _lookup, _home) in SOURCES.items():
    if _key != "local":
        generic_reader.register(_key, _home)
    if _key == "local" or _key in r.CHAPTER_RULES:
        continue
    if not generic_reader.supports(_key):
        continue
    _host = urlsplit(generic_reader.HOMES[_key]).netloc
    r.CHAPTER_RULES[_key] = (_host, r".*")
    PAGED_CONTENTS[_key] = partial(generic_reader.directory, _key)
    GENERIC_SOURCES.add(_key)
# 这些有手写阅读器、但没有作品目录入口的来源，单独补通用目录。
for _key in ("estar",):
    if generic_reader.supports(_key) and _key not in PAGED_CONTENTS:
        PAGED_CONTENTS[_key] = partial(generic_reader.directory, _key)
        GENERIC_SOURCES.add(_key)
# 3.9.15：有手写章节规则、但没有作品目录处理器的来源（yawa/jnc/
# standardebooks/gutenberg 等），过去在 /api/contents 会被“没有可用目录”
# 直接挡住。这里只补目录入口，不覆盖它们已有的手写章节阅读器。
for _key in SOURCES:
    if _key != "local" and _key not in PAGED_CONTENTS and generic_reader.supports(_key):
        PAGED_CONTENTS[_key] = partial(generic_reader.directory, _key)


def ensure_generic_source(key, home):
    """运行时导入/发现的新来源立刻具备通用目录与章节入口，不必等重启。"""
    if not key or key in {"local", *METADATA}:
        return
    generic_reader.register(key, home)
    if key in r.CHAPTER_RULES:
        return
    host = urlsplit(generic_reader.HOMES.get(key, "")).netloc
    if not host:
        return
    r.CHAPTER_RULES[key] = (host, r".*")
    if key not in PAGED_CONTENTS:
        PAGED_CONTENTS[key] = partial(generic_reader.directory, key)
    GENERIC_SOURCES.add(key)


ALIASES = json.loads((ROOT / "aliases.json").read_text(encoding="utf-8"))
NETWORK = ThreadPoolExecutor(max_workers=64)
READER_CHECKS = ThreadPoolExecutor(max_workers=6)


KNOWN_WORK_SEEDS = (
    {"source": weebcentral.SOURCE, "title": "86--EIGHTY-SIX",
     "url": "https://weebcentral.com/series/01J76XYE69JBEP9HR46RX7WQKN/86-EIGHTYSIX",
     "aliases": ["86-不存在的战区", "86—EIGHTY-SIX", "86 Eitishikkusu", "86"],
     "image": "https://temp.compsci88.com/cover/fallback/01J76XYE69JBEP9HR46RX7WQKN.jpg",
     "kind": "comic", "access": "work"},
    {"source": weebcentral.SOURCE,
     "title": "BanG Dream! It's MyGO!!!!! Swaying in the Rain, Looking for the Sunshine",
     "url": "https://weebcentral.com/series/01JYPAX7H7PASVATC068MRT8KD/bang-dream-its-mygo-swaying-in-the-rain-looking-for-the-sunshine",
     "aliases": ["雨中祈晴", "BanG Dream! It's MyGO!!!!! 雨中祈晴",
                 "BanG Dream! It's MyGO!!!!! Ame ni Soyoide Hare wo Kou",
                 "BanG Dream! It's MyGO!!!!! 雨にそよいで晴れを請う", "MyGO 雨中祈晴"],
     "image": "https://temp.compsci88.com/cover/fallback/01JYPAX7H7PASVATC068MRT8KD.jpg",
     "kind": "comic", "access": "work"},
)


def known_work_rows(source, variants):
    rows = []
    for seed in KNOWN_WORK_SEEDS:
        if seed["source"] != source:
            continue
        if not any(normalize(name) in variants for name in seed["aliases"]):
            continue
        rows.append({**seed, "aliases": list(seed["aliases"]), "read": ""})
    return rows


def known_seed_event(source, variants):
    rows = known_work_rows(source, variants)
    if not rows:
        return None
    return {"source": source, "items": [{**row, "source": source, "score": 100,
                                         "reader": True, "related": False} for row in rows],
            "ms": 0, "known": True}


def normalize(value):
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", "and")
    return "".join(c for c in text if c.isalnum())


def alias_values(group):
    return [name for name in (group.get("zh"), group.get("hant"), group.get("ja"),
                              group.get("en"), *(group.get("other") or []))
            if name and normalize(name)]


ALIAS_BY_NAME = {normalize(name): group for group in ALIASES for name in alias_values(group)}


def matching_alias(key):
    exact = ALIAS_BY_NAME.get(key)
    if exact or len(key) < 4:
        return exact
    matches = {group["ja"]: group for name, group in ALIAS_BY_NAME.items() if key in name}
    return next(iter(matches.values())) if len(matches) == 1 else None


def title_score(name, queries):
    if not name:
        return 0
    score = 0
    for query in queries:
        if query == name:
            return 100
        if len(query) >= 2 and query in name:
            score = max(score, 62 + 24 * len(query) / len(name))
    return score


def numbered_title(title):
    return re.sub(r"\s*(?:第\s*)?\d+(?:巻|卷)?(?:\s+.*)?$", "",
                  unicodedata.normalize("NFKC", title)).strip()


def catalog_title(source, title):
    if source == "sevenseas":
        return re.sub(r"\s*\((?:Light Novel|Novel|Manga)\)$", "", title, flags=re.IGNORECASE)
    return numbered_title(title)


@lru_cache(maxsize=1)
def load_index():
    with gzip.open(ROOT / "catalog.json.gz", "rt", encoding="utf-8") as file:
        data = json.load(file)
    data.update(PUBLISHER_RECORDS)
    return {key: [(normalize(row[0]), row) for row in rows] for key, rows in data.items()}


@lru_cache(maxsize=None)
def exact_index(source):
    titles = {}
    for name, row in load_index().get(source, []):
        names = {name, *map(normalize, row[3])} if source in mghcomics.SOURCES else {name}
        for alias in names:
            titles.setdefault(alias, []).append(row)
    return titles


def indexed(source, queries, exact=False):
    if source == "local":
        rows = []
        for item in r.shelf():
            series = item["series"] or item["title"]
            title = " · ".join(dict.fromkeys(filter(None, (series, item["title"]))))
            kind = item["image_kind"] or ("comic" if item["mode"] == "image" else "novel")
            rows.append({**p.result(title, "/reader?local=" + item["id"], kind,
                                    aliases=[series], access="preview" if item["scope"] == "preview" else "local"),
                         "local": item["id"]})
        return rows
    candidates = []
    records = ((name, row) for name in queries for row in exact_index(source).get(name, ())) if exact else load_index().get(source, [])
    for name, row in records:
        names = [name]
        if not exact and source in CATALOGS:
            names.append(normalize(catalog_title(source, row[0])))
        if source == "aozora":
            names.extend(normalize(x) for x in row[5:8] if x)
        elif source == "dex" or source in mghcomics.SOURCES:
            names.extend(map(normalize, row[3]))
        elif source == "nami" and len(row) >= 5:
            names.extend(map(normalize, row[4]))
        score = max(title_score(candidate, queries) for candidate in names)
        if score:
            candidates.append((score, row))
    candidates.sort(key=lambda item: (-item[0], item[1][4] or "9999") if source in CATALOGS else (-item[0], ""))
    rows = []
    for _, row in (candidates if exact else candidates[:20]):
        title, url, kind = row[:3]
        if source == "aozora":
            read, download, author, kana, subtitle = row[3:]
            shown_title = f"{title} · {subtitle}" if subtitle else title
            rows.append(p.result(shown_title, url, kind, read=read, download=download,
                                 author=author, aliases=[title, kana, subtitle], access="public"))
        elif source in CATALOGS:
            image, released, author, *extras = row[3:]
            trial = extras[0] if extras else ""
            access = "original" if source in {"kakupublished", "narou"} or (source == "estar" and kind == "novel") else "work"
            rows.append({**p.result(title, url, kind, author=author, image=image, read=trial,
                                    access="preview" if trial or source in r.OVERLAP_SOURCES or source == "shincho-nex" else access),
                         "released": released})
        elif source == "jnc":
            rows.append(p.result(title, url, kind, image=row[3], access="preview"))
        elif source == "dex":
            rows.append({**p.result(title, url, kind, aliases=row[3]), "released": row[4]})
        elif source in mghcomics.SOURCES:
            rows.append(p.result(title, url, kind, aliases=row[3]))
        elif source in {"naver", "wuxia"}:
            author, image = row[3:]
            rows.append(p.result(title, url, kind, author=author, image=image))
        elif source in {"earthstar", "gardo"}:
            rows.append(p.result(title, url, kind, author=row[3], access="catalog"))
        elif source == "nami":
            readable, aliases = row[3:5] if len(row) >= 5 else (False, [])
            rows.append(p.result(title, url, kind, aliases=aliases, access="work" if readable else "catalog"))
        else:
            rows.append(p.result(title, url, kind, access="work"))
    return rows


FUZZY_POOL_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def fuzzy_title_pool():
    """给错别字纠正用的书名池；只取 catalog/publisher 索引，不额外抓网。"""
    with FUZZY_POOL_LOCK:
        names = {}
        for rows in load_index().values():
            for name, _row in rows:
                raw = str(name or "").strip()
                key = normalize(raw)
                if 2 <= len(key) <= 80:
                    names.setdefault(key, raw)
        return names


@lru_cache(maxsize=256)
def translate_query(query, target):
    """查询词翻译：只用于扩展搜索，不进入阅读翻译的费用/缓存。"""
    proxy = network.proxies()
    # 先走 MyMemory：国内通常可达，返回快；失败再试 Google gtx。
    if re.search(r"[\u3040-\u30ff]", query):
        pair = "ja-JP|" + ("zh-CN" if target == "zh" else target)
    elif re.search(r"[A-Za-z]", query):
        pair = "en-US|" + ("zh-CN" if target == "zh" else target)
    else:
        pair = "zh-CN|" + ("ja-JP" if target == "ja" else target)
    try:
        response = requests.get("https://api.mymemory.translated.net/get",
                                params={"q": query, "langpair": pair},
                                timeout=(1, 2.5), proxies=proxy,
                                headers={"User-Agent": "MangjuanSearch/1.0"})
        payload = response.json()
        text = str((payload.get("responseData") or {}).get("translatedText") or "").strip()
        if response.status_code == 200 and text and "MYMEMORY WARNING" not in text.upper():
            return text
    except (requests.RequestException, ValueError, TypeError):
        pass
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": query},
            timeout=(0.8, 1.8), proxies=proxy,
            headers={"User-Agent": "MangjuanSearch/1.0"})
        if response.status_code != 200:
            return ""
        payload = response.json()
        return "".join(str(part[0]) for part in (payload[0] or []) if part and part[0]).strip()
    except (requests.RequestException, ValueError, TypeError):
        return ""


def series_base(query):
    """把「游戏人生零」「进击的巨人 第2季」「Fate/stay night 剧场版」削成系列名。

    只在削完还剩 2 个字以上时返回，避免把正常书名切坏。
    """
    text = re.sub(r"\s+", " ", str(query or "")).strip()
    for pattern in (
            r"(?:剧场版|劇場版|电影版|真人版|动画版|動畫版|TV版|OVA|OAD|特别篇|特別篇)$",
            r"(?:第\s*[0-9一二三四五六七八九十]+\s*[季期部]|season\s*\d+|final\s*season)$",
            r"(?:[0-9]+(?:st|nd|rd|th))\s*(?:&\s*[0-9]+(?:st|nd|rd|th)\s*)?season$",
            r"(?:[0-9]+(?:st|nd|rd|th)|第\s*[0-9]+\s*期)$",
            r"(?:the\s+movie|movie|zero|0)$",
            r"(?:零|序|破|Q|终|終|篇|编|編)$"):
        trimmed = re.sub(pattern, "", text, flags=re.I).strip(" -·:：/／")
        if trimmed and len(normalize(trimmed)) >= 2 and normalize(trimmed) != normalize(text):
            return trimmed
    return ""


def series_loose(query):
    """再退一步：去掉「第七部」这类分部标记，必要时只留主标题前半段。

    「JoJo的奇妙冒险 第七部 飙马野郎」在聚合站里通常只登记成「JoJo的奇妙冒险」。
    """
    text = re.sub(r"\s+", " ", str(query or "")).strip()
    text = re.sub(r"第\s*[0-9一二三四五六七八九十]+\s*[部季期篇章]", " ", text)
    text = re.sub(r"\b(?:part|season|vol\.?)\s*\d+\b", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" -·:：/／")
    if len(normalize(text)) < 2:
        return ""
    head = re.split(r"[\s·:：/／\-—]+", text)[0]
    if len(normalize(head)) >= 3 and normalize(head) != normalize(text):
        return head
    return text if normalize(text) != normalize(str(query or "")) else ""


SERIES_MARKER_RE = re.compile(r"(?:第\s*\d+\s*[季期部]|(?<![a-z])(?:[0-9]+(?:st|nd|rd|th)|season\s*\d+)\s*(?:season)?)",
                              re.I)


@lru_cache(maxsize=1)
def trimmed_title_pool():
    """书名池去掉季/期后缀后的版本，供机翻对齐用（只算一次）。"""
    rows = {}
    for norm_name, raw in fuzzy_title_pool().items():
        short = SERIES_MARKER_RE.sub("", norm_name)
        if len(short) >= 3:
            rows.setdefault(short, raw)
    return rows


def align_translation(translated, limit=2):
    """把机器译文在本地书名池里对齐成真实站内书名。

    机翻经常把「アオアシ」译成「蓝脚」、把「薬屋のひとりごと」译成「药屋少女的独语」，
    直接拿去各大站搜索一条都搜不到。这里用书名池做模糊对齐，命中就换成池里的真名。
    季/期后缀（第2季、Season 3）先削掉再比，否则「夢無岸第2季」这种纯靠后缀蹭分的能混进来。
    """
    key = SERIES_MARKER_RE.sub("", normalize(translated))
    if len(key) < 3:
        return []
    hits = difflib.get_close_matches(key, list(trimmed_title_pool()), n=limit, cutoff=0.5)
    trimmed = trimmed_title_pool()
    return [trimmed[hit] for hit in hits]


def smart_query_variants(query):
    """返回 (variants, corrected, translations)。

    - 已知别名组直接复用多语言别名；
    - 未知词用书名池做错别字纠正；
    - 中文/日文/英文互译只作为补充检索词，翻译失败不影响原搜索。
    """
    key = normalize(query)
    group = matching_alias(key)
    corrected = ""
    translations = {}
    if group:
        variants = {key, *map(normalize, alias_values(group))}
    elif 3 <= len(key) <= 8:
        pool = fuzzy_title_pool()
        # 同一首字的候选才做模糊匹配，避免每次拿 30 万书名跑 difflib。
        first = key[:1]
        candidates = [raw for norm, raw in pool.items() if norm[:1] == first]
        normalized = [normalize(raw) for raw in candidates]
        wanted = difflib.get_close_matches(key, normalized, n=2, cutoff=0.9)
        if wanted:
            corrected = candidates[normalized.index(wanted[0])]
            variants = {key, normalize(corrected)}
        else:
            variants = {key}
    else:
        variants = {key}
    # 3.9.32：剧场版/续作标题（游戏人生零、某科学的超电磁炮T、第2季）在聚合站里
    # 往往只登记了系列名，直接搜全名一条都搜不到，补一个去掉副标题的检索词。
    stripped = series_base(query)
    if stripped:
        variants.add(normalize(stripped))
    loose = series_loose(query)
    if loose:
        variants.add(normalize(loose))
    # 别名组已经覆盖常见中/日/韩/英写法，不再额外调用机器翻译，避免拖慢首屏。
    if group:
        return variants, corrected, translations
    has_han = bool(re.search(r"[\u3400-\u9fff]", query))
    has_kana = bool(re.search(r"[\u3040-\u30ff]", query))
    has_latin = bool(re.search(r"[A-Za-z]", query))
    targets = []
    if has_han and not has_kana:
        targets = ["en"]
    elif has_kana:
        targets = ["zh"]
    elif has_latin:
        targets = ["zh"]
    for target in targets:
        translated = translate_query(query, target)
        if translated and normalize(translated) not in variants:
            translations[target] = translated
            variants.add(normalize(translated))
            # 3.9.34：机翻名词对不上站内书名时，用书名池把译文对齐成真名再搜。
            for aligned in align_translation(translated):
                variants.add(normalize(aligned))
    return variants, corrected, translations


def upstream_query(query, group, source, language):
    if not group:
        return query
    chinese_editions = {"dm5", "jisu", "manhuaren", "zaimanhua", "kaobei", "dingmanhua", "wmanhua",
                        "dongmanla", "manwa", "wmh1234", "hipmh", "manhuagui", "dogemanga"}
    if source in chinese_editions and group.get("zh") == "废柴风纪委员和迷你裙JK":
        return "一根筋的风纪委员"
    if source == "dex" and str(group.get("zh") or "").startswith("游戏人生"):
        return group.get("ja") or query
    if source.startswith("pixiv"):
        return group.get("ja") or query
    # 3.9.34：别名组里某一语言留空时回落到中文名/原词，否则会拿空词或日文名
    # 去搜中文站，整条来源「搜不到」（链锯人、来自深渊都栽在这）。
    picked = str(group.get("en" if language == "multi" else language) or "").strip()
    if not picked:
        picked = str(group.get("zh") or "").strip()
    return picked or query


FETCH_CACHE = {}
FETCH_LOCK = threading.Lock()


def fetch_results(source, query, _cache_window):
    """按 (来源, 词, 时间窗) 缓存实时搜索。空结果不缓存——站点偶发超时不该把词锁死 15 分钟。"""
    key = (source, query, _cache_window)
    with FETCH_LOCK:
        cached = FETCH_CACHE.get(key)
    if cached is not None:
        return cached
    p.set_fast(True)
    try:
        rows = SOURCES[source][2](query)
    finally:
        p.set_fast(False)
    if rows:
        with FETCH_LOCK:
            if len(FETCH_CACHE) > 1024:
                FETCH_CACHE.clear()
            FETCH_CACHE[key] = rows
    return rows


@lru_cache(maxsize=128)
def reading_link(source, url, _cache_window):
    if source in {"kakupublished", "estar"}:
        return p.first_public_text(url, source)
    if source == "shincho-nex":
        return p.shincho_preview(url)
    return p.resolve(source, url)


def searched(source, query, variants, exact=False):
    started = time.monotonic()
    lookup = SOURCES[source][2]
    try:
        cache_window = int(time.time() // 900)
        if exact:
            rows = indexed(source, variants, exact=True)
        elif lookup:
            rows = indexed(source, variants) if source in {"webtoon-tw", "jnc", "narou", "dex", "dm5", "jisu",
                                                            "sf", "hipmh", "mangashe", "earthstar", "gardo",
                                                            mangaworld.SOURCE, mangataro.SOURCE, mkzhan.SOURCE,
                                                            *mangafamily.CONFIG,
                                                            *mghcomics.SOURCES,
                                                            *chinese.DIRECTORIES} else []
            if source == "dex" or not any(normalize(name) in variants for item in rows
                                          for name in (item["title"], *item["aliases"])):
                try:
                    live = fetch_results(source, "" if source in {"gangan", "ogyaaa", "border", "yawa", "linovel"} else query, cache_window)
                    rows = live + rows
                except p.SourceError:
                    if not rows:
                        raise
        else:
            rows = indexed(source, variants, exact)
        rows = known_work_rows(source, variants) + rows
        matches = []
        seen = set()
        for item in rows:
            # 3.9.15：少数适配器返回相对链接或 javascript:，会让阅读器在
            # manifest() 里直接报“格式不受支持”。在搜索结果出口统一补全，
            # 补不成 http(s) 的结果不进入结果列表。
            raw_url = (item.get("url") or "").strip()
            if raw_url and not raw_url.startswith(("http://", "https://")):
                raw_url = urljoin(SOURCES[source][3], raw_url)
                item["url"] = raw_url
            if not item["title"] or not item["url"] or not item["url"].startswith(("http://", "https://")) or item["url"] in seen:
                continue
            # 3.9.15：个别站内搜索把首页/频道页当作品返回（例如 book.sina.cn/），
            # 这类结果没有作品 ID，点进去只能看到导航。没有 query 的根路径直接丢弃。
            parts = urlsplit(item["url"])
            if parts.path in {"", "/"} and not parts.query and source not in CATALOGS:
                continue
            names = [item["title"], *item["aliases"]]
            score = max(title_score(normalize(name), variants) for name in names)
            if not score and source in {"bomtoon", "kakao_page"}:
                # 韩文标题常有助词/空格差异，官方搜索 API 已做过相关度排序；
                # 这里用两字片段兜底，避免“신의탑”搜不到“신의 여인”这类近义结果。
                compact = normalize(query)
                if any(compact[index:index + 2] in normalize(item["title"])
                       for index in range(max(0, len(compact) - 1))):
                    score = 42
            volume_match = (score < 100 and (source == "kadokawa" or source in CATALOGS)
                            and normalize(catalog_title(source, item["title"])) in variants)
            if volume_match:
                score = 100
            if not score:
                continue
            seen.add(item["url"])
            reader = (source == "local" or r.valid_chapter(source, item["read"] or item["url"])
                      or (source in webbridge.READABLE and item.get("kind") != "novel")
                      or (source in r.WORK_READERS and allowed_work(source, item["url"])
                          and (source != "estar" or item["kind"] == "novel")))
            if source == "jnc" and item["kind"] == "comic":
                reader = False
            if source == "nami" and item["access"] == "catalog":
                reader = False
            if source == "dex" and item.get("compatible_languages") is False:
                reader = False
            official_directory = ("kado" if item["kind"] == "comic" and r.valid_chapter("kado", item["url"])
                                  else "")
            if source == "ws-comicwalker":
                item = {**item, "kind": "comic"}
            matches.append({**item, "source": source, "score": round(score, 1),
                            "volume_match": volume_match,
                            "reader": reader and source not in r.GIGA and source not in r.DIRECTORY_ONLY,
                            "official_directory": official_directory,
                            "compatible": reader and source in r.GIGA and item["access"] != "catalog"})
        matches.sort(key=lambda item: -item["score"])
        # 3.9.30：搜索落在镜像域上（国内小说站常态）时把这个域记给来源，
        # 否则 /api/contents 会把镜像域的作品页当站外链接，目录直接解析空。
        for item in matches:
            if item.get("url"):
                generic_reader.allow_host(source, item["url"])
        if source in webbridge.READABLE:
            matches = [row for row in matches
                       if not webbridge.ADULT.search(row["title"]) and not webbridge.ADULT.search(row["url"])]
        limit = 20 if source in CATALOGS else 12
        return {"source": source, "items": matches if exact else matches[:limit],
                "ms": round(1000 * (time.monotonic() - started))}
    except p.SourceError as exc:
        return {"source": source, "items": [], "error": str(exc), "ms": round(1000 * (time.monotonic() - started))}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        return {"source": source, "items": [], "error": f"来源数据格式变化（{type(exc).__name__}）",
                "ms": round(1000 * (time.monotonic() - started))}


def add_audit_evidence(source, items):
    targets = {item["url"]: item for item in items if item["reader"] and not item["related"] and not item.get("local")}
    if not targets:
        return
    file = ROOT / "catalog-audit.sqlite3"
    placeholders = ",".join("?" for _ in targets)
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=1)) as database:
            proofs = database.execute(f"SELECT url,target,status,evidence FROM records WHERE source=? AND url IN ({placeholders})",
                                      (source, *targets)).fetchall()
        for url, target, scope, evidence in proofs:
            if scope not in {"chapter", "novel-chapter", "web-original", "preview", "full-text",
                             "complete-series", "full-volume"} or not target or not evidence:
                continue
            row = targets[url]
            proof = json.loads(evidence)
            direct = proof.get("url", "")
            if direct and r.valid_chapter(source, direct) and (row["read"] or url) == target:
                full_chapter = scope == "chapter" and proof.get("decoded", 0) >= proof.get("total_pages", 1)
                row.update(verified=True, scope=scope, chapter=direct, full_chapter=full_chapter)
    except (sqlite3.Error, OSError, ValueError):
        return


def begin_search():
    """每次新搜索让旧搜索在下一个来源事件处退出，避免服务端越积越卡。"""
    global SEARCH_EPOCH
    with SEARCH_EPOCH_LOCK:
        SEARCH_EPOCH += 1
        return SEARCH_EPOCH


def search_is_current(epoch):
    return epoch is None or epoch == SEARCH_EPOCH


def is_searchable(key):
    """能真正进入搜索池的来源：有站内搜索适配，或本地索引里已有该源作品。"""
    if key in SOURCES and SOURCES[key][2]:
        return True
    try:
        return bool(load_index().get(key))
    except (OSError, ValueError):
        return False


def source_reader_flag(key):
    return key == "local" or (key in r.CHAPTER_RULES and key not in r.GIGA
                              and key not in r.DIRECTORY_ONLY) or key in webbridge.READABLE


def source_reader_state(key):
    if key in DEAD_SEARCH_SOURCES:
        return "dead"
    health = source_health.snapshot(key)
    if not health.get("samples"):
        return "untested"
    if health.get("fail_streak", 0) >= 3:
        return "down"
    if health.get("success_rate") is not None and health["success_rate"] >= 0.8:
        return "verified"
    return "degraded"


def _is_loopback_error(error):
    """本机接口自调用失败（并发下自己把自己挤超时）不算上游问题，不能据此隔离来源。"""
    text = str(error or "").lower()
    return "127.0.0.1" in text or "localhost" in text


def _is_timeout_error(error):
    """超时类失败在并发巡检里大量出现，属于“这次没测准”，不能据此隔离来源。"""
    text = str(error or "").lower()
    return any(token in text for token in (
        "timeout", "timed out", "read timed", "connect timed",
    ))


def _is_ambiguous_error(error):
    return _is_loopback_error(error) or _is_timeout_error(error)


def _is_transient_error(error):
    """瞬时故障：值得原地再取一次。403/404/格式错误这类确定性失败不重试。"""
    text = str(error or "").lower()
    if _is_timeout_error(text):
        return True
    return any(token in text for token in (
        "connection aborted", "connection reset", "connection broken",
        "remote end closed", "max retries exceeded", "temporary failure",
        "name or service not known", "failed to resolve",
        "http 500", "http 502", "http 503", "http 504", "http 520", "http 522", "http 524",
    ))


SEED_SKIP_TITLES = {
    "首页", "home", "home page", "untitled", "无题", "test", "blog", "website",
    "all comics", "all manga", "manga list", "lista de mangás", "lista de mangas",
    "漫画列表", "全部漫画", "最新", "latest", "更新", "updates", "アプリ", "app",
    "我的书架", "login", "登录", "register", "注册", "search", "搜索", "更多", "more",
    "下一页", "next", "上一页", "prev", "categories", "分类", "genres", "类型",
}
# 3.9.25：站点首页上的导航链接不是作品页。这些路径的「作品」即使能读出图，
# 也不是漫画目录，必须排除，否则会把首页/联系页算成“可读来源”。
SEED_SKIP_PATHS = re.compile(
    r"/(?:contact|contact-us|about|about-us|privacy|privacy-policy|terms|tos|"
    r"copyright|dmca|faq|help|news|notice|announce|search|login|signin|sign-in|"
    r"register|signup|sign-up|account|profile|cart|checkout|policy|sitemap|"
    r"rss|feed|tag|tags|category|categories|genre|genres|author|authors|"
    r"archive|archives|page|donate|support|advertise|disclaimer|settings|"
    r"user-settings|account-settings|profile|shop|product|products|store|"
    r"how-to|wiki|article|articles|blog|auth|bookmark|premium|wp-admin|"
    r"wp-json|wp-content|feed|rss)(?:/|$)",
    re.I,
)


SEED_GENERIC_WORDS = {
    "manga", "mangas", "comic", "comics", "manhwa", "manhuas", "manhua",
    "webtoon", "webtoons", "series", "list", "lists", "listing", "directory",
    "collection", "collections", "genre", "genres", "tag", "tags", "category",
    "categories", "ranking", "rankings", "rank", "popular", "latest", "new",
    "update", "updates", "updated", "free", "cast", "castpage", "policy",
    "policies", "terms", "privacy", "copyright", "contact", "about", "news",
    "notice", "search", "login", "signin", "register", "signup", "account",
    "cart", "faq", "help", "dmca", "sitemap", "archive", "archives", "browse",
    "library", "catalog", "catalogue", "all", "top", "hot", "index", "home",
    "donate", "support", "disclaimer", "advertise", "az", "page", "pages",
    "aspx", "php", "html", "htm", "author", "authors", "artist", "artists",
    "uncensored", "novel", "novels", "coin", "coins", "character", "characters",
    "esp", "recent", "trending", "completed", "ongoing", "status", "random", "az",
    # 法语/西语/意语的“最新/热门/分类”也都是栏目页，不是作品
    "nouveautes", "nouveaux", "nouvelles", "actualites", "novedades", "noticias",
    "lista", "listas", "categorias", "generos", "populares", "ultimos", "ultimas",
    "novita", "aggiornamenti", "hentai", "adult", "blog", "wiki", "article",
    "articles", "settings", "shop", "store",
}


def _seed_plausible(title, full, home, hosts):
    """判断首页上的一个链接像不像“作品页”。

    只看最后一段路径：作品页是 slug（如 /manga/one-piece/），
    而 /manga-genre/manhwa/、/ranking、/copyright-notice/ 这类栏目页
    最后一段本身就是一个通用词，必须排除——否则会出现“首页/条款页也算可读”。
    """
    try:
        parts = urlsplit(full)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return False
    if hosts and (parts.hostname or "").lower() not in hosts:
        return False
    path = parts.path or "/"
    if path.rstrip("/") == (urlsplit(home).path or "").rstrip("/"):
        return False
    # 3.9.26：/tag/508/、/genre/action/ 这类聚合页最后一段可能是数字或通用词，
    # 单看词表挡不住，直接按路径禁词排除。
    if SEED_SKIP_PATHS.search(path):
        return False
    if len(title) < 2 or title.lower() in SEED_SKIP_TITLES:
        return False
    segments = [seg for seg in path.split("/") if seg]
    if not segments:
        return False
    last = segments[-1].lower()
    # 纯数字结尾基本是评论区/标签/页码，不是作品 slug
    if not last or last.isdigit():
        return False
    words = [word for word in re.split(r"[-_.]", last) if word]
    if any(word in SEED_GENERIC_WORDS for word in words):
        return False
    return True


SITEMAP_PATHS = ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml",
                 "/sitemap/sitemap.xml", "/sitemap1.xml")
SITEMAP_INDEX_HINTS = ("manga", "comic", "manhua", "manhwa", "series", "title",
                       "work", "post", "book", "novel")
# 3.9.27：sitemap 里同时有作品页和博客文章/静态页。作品页几乎都落在这些路径下，
# 先挑这类，再退回其它候选——否则会拿 /hello-world/ 这种 WP 默认文章当作品。
WORK_PATH_HINT = re.compile(
    r"/(?:manga|manhua|manhwa|comic|comics|serie|series|book|books|title|webtoon)/[^/]+/?$",
    re.I)


def _sitemap_locs(source, url):
    """取一个 sitemap 里的 <loc> 列表；不是 sitemap 就返回空。"""
    try:
        response = p.fetch(url, timeout=(6, 14), max_bytes=3_000_000)
    except Exception:  # noqa: BLE001
        return "", []
    try:
        text = p.decode_html(response.content, dict(response.headers))
    except Exception:  # noqa: BLE001
        return "", []
    if "<loc" not in text.lower():
        return "", []
    locs = [html.unescape(match).strip()
            for match in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text, re.I)]
    return text, locs


def sitemap_work_urls(source, limit=8):
    """3.9.26：首页是 JS 渲染、静态抓不到作品链接的站，用 sitemap 找作品页。

    上一轮巡检里 171 个来源失败在“站内搜索没有匹配作品”，其中很多站的首页
    整个是前端渲染的，静态 HTML 里一个作品链接都没有；但它们的 sitemap 里
    往往把每部作品都列了出来。这是第二条自取路径，不是放宽判定——找到的
    链接仍然要过目录/章节/首图三段实测。
    """
    row = SOURCES.get(source)
    home = (row[3] if row else "") or ""
    if not home.startswith(("http://", "https://")):
        return []
    hosts = generic_reader._hosts(source)
    base = home.rstrip("/")

    def collect(locs, out, seen):
        for loc in locs:
            if len(out) >= 400:
                return
            if loc in seen:
                continue
            seen.add(loc)
            if generic_reader.is_chapter_like(loc):
                continue
            name = urlsplit(loc).path.rstrip("/").rsplit("/", 1)[-1]
            title = re.sub(r"[-_]+", " ", name).strip()
            if _seed_plausible(title, loc, home, hosts):
                out.append((title[:60] or loc[:60], loc))

    works, seen, children = [], set(), []
    for path in SITEMAP_PATHS:
        text, locs = _sitemap_locs(source, base + path)
        if not locs:
            continue
        low = text.lower()
        is_index = "<sitemapindex" in low or sum(
            1 for loc in locs[:8] if loc.lower().endswith(".xml")) >= max(1, len(locs[:8]) - 1)
        if is_index:
            for loc in locs:
                if any(hint in loc.lower() for hint in SITEMAP_INDEX_HINTS):
                    children.append(loc)
            if not children:
                children.extend(locs[:3])
            break
        collect(locs, works, seen)
        if works:
            break
    for child in children[:4]:
        _, locs = _sitemap_locs(source, child)
        collect(locs, works, seen)
    # 作品路径优先：/manga/x/、/series/x/ 一旦存在，就不再拿博客文章/静态页凑数
    preferred = [row for row in works if WORK_PATH_HINT.search(urlsplit(row[1]).path)]
    if preferred:
        works = preferred
    return works[:limit]


def seeded_work_urls(source, limit=6):
    """站内搜索搜不到探测词时，从站点首页自取真实作品链接。

    3.9.25：上一轮全量巡检里有 238 个来源死在“搜索 0 条”，抽样实测其中约 15%
    其实完全可读——只是站内搜索不支持我们的探测词。站点首页上的作品链接是
    站点自己给的真实入口，用它实测才不会把“搜不到”误判成“不能用”。
    """
    row = SOURCES.get(source)
    home = (row[3] if row else "") or ""
    if not home.startswith(("http://", "https://")):
        return []
    try:
        tree = generic_reader._page(source, home)
    except Exception:  # noqa: BLE001
        return []
    if tree is None:
        return []
    hosts = generic_reader._hosts(source)
    out, seen = [], set()
    for node in tree.iter("a"):
        href = (node.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(home, href)
        parts = urlsplit(full)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            continue
        if hosts and (parts.hostname or "").lower() not in hosts:
            continue
        if generic_reader.is_chapter_like(full) or full in seen:
            continue
        # 3.9.42：站点首页会链到 /f-a-q/、/about 这类固定页，它们不是作品页；
        # 以前会拿它当种子，解析出一串导航链接还判成可读。
        if generic_reader.UTILITY_PATH.search(parts.path):
            continue
        title = generic_reader._text(node).strip()
        if not _seed_plausible(title, full, home, hosts):
            continue
        seen.add(full)
        out.append((title[:60], full))
        if len(out) >= limit:
            break
    if len(out) < 2:
        # 首页是 JS 渲染的站，静态 HTML 里没有作品链接；改走 sitemap。
        for title, url in sitemap_work_urls(source, limit=limit):
            if url in seen:
                continue
            seen.add(url)
            out.append((title, url))
            if len(out) >= limit:
                break
    return out


def index_work_seeds(source, limit=4):
    """从本地索引里取这个来源自己的真实作品当补测种子。

    3.9.36：105 个来源死在「站内搜索没有匹配作品」，其中一批是官方平台（咚漫、Gangan、
    Lezhin、菠萝包漫画），它们本来就不收《海贼王》《斗破苍穹》这类探测词，站点首页又是
    JS 渲染、静态 HTML 里没有作品链接，于是补测无米下锅。索引里明明存着这些站自己的
    书名和作品地址，直接拿来当种子才不会把可读的站点误判成坏的。
    """
    rows = []
    for _name, row in load_index().get(source, []):
        try:
            title, url = str(row[0] or "").strip(), str(row[1] or "").strip()
        except (IndexError, TypeError):
            continue
        if not url.startswith(("http://", "https://")) or not title or len(title) > 80:
            continue
        rows.append((title, url))
    # 短标题优先：长标题多半是番外/合集，目录结构更容易出岔子。
    rows.sort(key=lambda item: len(item[0]))
    seen, out = set(), []
    for title, url in rows:
        if url in seen:
            continue
        seen.add(url)
        out.append((title, url))
        if len(out) >= limit:
            break
    return out


NAV_CHAPTER_WORDS = ("上一章", "下一章", "上一回", "下一回", "上一话", "下一话",
                     "目录", "返回目录", "章节目录", "作品详情", "简介", "封面", "首页")


def nav_only_chapters(item):
    """桥接规则把「上一章/目录」当成子章节返回时，识别出这种假目录。"""
    if str(item.get("mode") or "") != "chapters":
        return False
    chapters = item.get("chapters") or []
    if not chapters:
        return False
    titles = [str(chapter.get("title") or "").strip() for chapter in chapters]
    nav = sum(1 for title in titles if any(word in title for word in NAV_CHAPTER_WORDS))
    return nav >= max(1, (len(titles) + 1) // 2)


def generic_chapter_alt(source, target):
    """桥接规则误判时，用通用阅读器直接读这一页，成功才返回。"""
    try:
        if not generic_reader.supports(source):
            parts = urlsplit(target)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                return None
            generic_reader.register(source, f"{parts.scheme}://{parts.netloc}/")
        item = generic_reader.read(source, target)
    except (p.SourceError, OSError, ValueError, TypeError):
        return None
    if str(item.get("mode") or "") == "text" and len(item.get("text") or "") >= 800:
        return item
    if str(item.get("mode") or "") == "image" and len(item.get("pages") or []) >= 2:
        return item
    return None


def work_root(url):
    text = str(url or "").strip()
    for pattern in (r"/c\d+/?$", r"/chapter[-_/]?\d+/?$", r"/[0-9]+-\d+/?$"):
        trimmed = re.sub(pattern, "", text, flags=re.I)
        if trimmed and trimmed != text:
            return trimmed
    return text


def audit_source_seeded(source, query, base, record_health=True, quick=False):
    """搜索阶段拿不到作品时，用站点自取的作品链接补测目录→首话→首图。"""
    started = time.monotonic()
    seeds = seeded_work_urls(source)
    known = {url for _title, url in seeds}
    for title, url in index_work_seeds(source):
        if url in known:
            continue
        known.add(url)
        seeds.append((title, url))
    seeds = [(title, work_root(url)) for title, url in seeds]
    if not seeds:
        return None
    directory_timeout = 20 if quick else 35
    chapter_timeout = 30 if quick else 55
    image_timeout = 20 if quick else 35
    # 批量巡检是 quick 模式：只试 2 个自取作品，并给整个补测一个时间预算，
    # 避免一个搜不到探测词的站在补测上拖掉整轮巡检。
    tries = 2 if quick else 3
    budget = 45 if quick else 120
    session = requests.Session()
    session.trust_env = False

    def local_get(path, params, timeout, stream=False):
        last = None
        for scale in (1, 2):
            try:
                return session.get(base + path, params=params, stream=stream,
                                   headers={"X-Mangjuan": "reader", "X-Mangjuan-Audit": "1"},
                                   timeout=timeout * scale)
            except (requests.RequestException, OSError) as exc:
                last = exc
                if not _is_loopback_error(str(exc)):
                    raise
        raise p.SourceError(f"本机接口超时（重试后仍失败）：{last}"[:160])

    def local_json(path, params, timeout):
        response = local_get(path, params, timeout)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            raise p.SourceError(str(payload.get("error") or f"HTTP {response.status_code}")[:160])
        if not isinstance(payload, dict):
            raise p.SourceError("接口返回格式异常")
        if payload.get("error"):
            raise p.SourceError(str(payload["error"])[:160])
        return payload

    last_error = ""
    for title, work_url in seeds[:tries]:
        if time.monotonic() - started > budget:
            last_error = last_error or "站点自取补测超出时间预算"
            break
        stages = [{"name": "search", "ok": False, "label": "站内无结果",
                   "detail": f"改用站点自取作品「{title}」"}]
        try:
            directory = local_json("/api/contents", {"source": source, "url": work_url},
                                   directory_timeout)
            chapters = directory.get("chapters") or []
            if len(chapters) < 2:
                raise p.SourceError("自取作品页没有可识别的章节目录")
            # 作品页的目录必须是“章节链接”。栏目页/排行榜的链接是别的作品，
            # 用它们当证据等于把浏览页冒充成可读作品。
            chapter_like = sum(
                1 for chapter in chapters
                if generic_reader.is_chapter_like(str(chapter.get("url") or ""))
            )
            if chapter_like < 2:
                raise p.SourceError("自取作品页的链接不像章节目录")
            stages.append({"name": "contents", "ok": True, "label": "目录可读",
                           "detail": f"{len(chapters)} 章"})
            chapter_url = first_chapter_url(chapters, work_url)
            if not chapter_url.startswith(("http://", "https://")):
                raise p.SourceError("首话链接格式无效")
            manifest = local_json("/api/chapter", {"source": source, "url": chapter_url},
                                  chapter_timeout)
            if manifest.get("mode") == "chapters":
                nested = manifest.get("chapters") or []
                if not nested:
                    raise p.SourceError("首话没有可用章节")
                chapter_url = str(nested[0].get("url") or chapter_url)
                manifest = local_json("/api/chapter", {"source": source, "url": chapter_url},
                                      chapter_timeout)
            if manifest.get("mode") == "text":
                # 3.9.26：漫画站的“文字”经常只是简介/说明，150 字就放行会把
                # 作品介绍页算成可读。补测一律按长篇正文的标准卡 800 字。
                if len(manifest.get("text") or "") < 800:
                    raise p.SourceError("正文内容过短（疑似作品简介）")
                stages.append({"name": "chapter", "ok": True, "label": "正文可读",
                               "detail": "文字作品"})
                if record_health:
                    source_health.record(source, True,
                                         int((time.monotonic() - started) * 1000))
                return {"ok": True, "source": source, "stages": stages, "mode": "text",
                        "seed": "site", "work": work_url, "chapter": chapter_url, "pages": 0,
                        "ms": round(1000 * (time.monotonic() - started)), "query": query}
            page_count = len(manifest.get("pages") or []) or int(manifest.get("count") or 0)
            if page_count <= 0:
                raise p.SourceError("首话没有返回图片")
            stages.append({"name": "chapter", "ok": True, "label": "首话可读",
                           "detail": f"{page_count} 页"})
            image = local_get("/api/image",
                              {"source": source, "url": chapter_url,
                               "id": str(manifest.get("id") or ""), "page": "0", "prefetch": "0"},
                              image_timeout, stream=True)
            if image.status_code >= 400:
                try:
                    error_payload = image.json()
                except ValueError:
                    error_payload = {}
                raise p.SourceError(str(error_payload.get("error")
                                        or f"HTTP {image.status_code}")[:160])
            sample = next(image.iter_content(2048), b"")
            image.close()
            if len(sample) < 512:
                raise p.SourceError("首图返回内容过小")
            if p.looks_like_banner(sample):
                raise p.SourceError("首图是站方广告横幅")
            if p.looks_like_thumbnail(sample):
                raise p.SourceError("首图是缩略图，正片需要浏览器渲染")
            stages.append({"name": "image", "ok": True, "label": "首图可读",
                           "detail": f"{len(sample)}+ B"})
        except (p.SourceError, OSError, ValueError, TypeError) as exc:
            last_error = str(exc)[:160]
            continue
        if record_health:
            source_health.record(source, True, int((time.monotonic() - started) * 1000))
        return {"ok": True, "source": source, "stages": stages, "seed": "site",
                "work": work_url, "chapter": chapter_url, "pages": page_count,
                "ms": round(1000 * (time.monotonic() - started)), "query": query}
    return {"ok": False, "seed": "site", "error": last_error or "站点自取作品页不可读",
            "ms": round(1000 * (time.monotonic() - started)), "query": query}


def first_chapter_url(chapters, work_url=""):
    """挑「第一话」，同时避开被误当成章节的作品页本身。

    3.9.31：一批站的目录里第一条就是作品页（/manga/one-piece/），拿它当首话只能读到
    简介，巡检于是报「正文内容过短（疑似作品简介）」，用户点进去也只是一张封面。
    """
    base = str(work_url or "").rstrip("/")
    rows = [row for row in chapters or [] if isinstance(row, dict)]
    candidates = [row for row in rows if str(row.get("url") or "").rstrip("/") != base]
    for row in candidates:
        if generic_reader.is_chapter_like(str(row.get("url") or "")):
            return str(row.get("url") or "")
    source_rows = candidates or rows
    return str(source_rows[0].get("url") or "") if source_rows else ""


def audit_source(source, query, base, record_health=True, quick=False, seed=True):
    """对一个来源现场跑搜索→目录→首话→首图四段，给出来源页可操作的真实结果。

    只读探测，不把“某部作品被版权屏蔽”误记成整站失败；网络级错误才写健康度。
    """
    started = time.monotonic()
    directory_timeout = 20 if quick else 35
    chapter_timeout = 30 if quick else 55
    image_timeout = 20 if quick else 35
    stages = []
    last_error = ""
    if source not in SOURCES:
        return {"ok": False, "source": source, "stages": stages, "error": "来源不存在",
                "ms": 0, "query": query}
    if source in DEAD_SEARCH_SOURCES:
        return {"ok": False, "source": source, "stages": stages,
                "error": "该来源已在隔离名单中", "ms": 0, "query": query}
    variants, corrected, _translations = smart_query_variants(query)
    if not variants:
        variants = {normalize(query)}
    try:
        result = searched(source, query, variants)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "source": source, "stages": stages,
                "error": f"搜索异常（{type(exc).__name__}）", "ms": round(1000 * (time.monotonic() - started)),
                "query": query}
    search_items = result.get("items") or []
    if result.get("error"):
        if record_health:
            source_health.record(source, False, int((time.monotonic() - started) * 1000),
                                 str(result.get("error") or "搜索失败"), stage="search")
        stages.append({"name": "search", "ok": False, "label": "搜索失败",
                       "detail": str(result.get("error") or "")[:160]})
        return {"ok": False, "source": source, "stages": stages,
                "error": str(result.get("error") or "搜索失败")[:160],
                "ms": round(1000 * (time.monotonic() - started)), "query": query,
                "corrected": corrected}
    stages.append({"name": "search", "ok": bool(search_items),
                   "label": "搜到作品" if search_items else "站内无结果",
                   "detail": f"{len(search_items)} 条"})
    if not search_items:
        # 3.9.25：搜索 0 条不等于来源不可用。改用站点首页自取的作品链接补测一次，
        # 能读就按“可用”记，避免把只是搜不到探测词的站误判成死源。
        if seed:
            seeded = audit_source_seeded(source, query, base,
                                         record_health=record_health, quick=quick)
            if seeded and seeded.get("ok"):
                return seeded
            if seeded and seeded.get("error"):
                stages.append({"name": "seed", "ok": False, "label": "站点自取补测未通过",
                               "detail": str(seeded["error"])[:160]})
        # 3.9.29：wpsites.search 以前把所有网络异常吞成空列表，被 Cloudflare 拦掉的站
        # 和"站里真没有这本"在巡检里长得一样。现在取回真实原因，分开报。
        cause = wpsites.last_error(str((SOURCES.get(source) or ("", "", None, ""))[3] or ""))
        kind = wpsites.error_kind(cause)
        if kind == "blocked":
            return {"ok": False, "source": source, "stages": stages,
                    "error": "站点反爬拦截（HTTP 403/429，需要代理或浏览器兜底）",
                    "stage": "search", "needs_proxy": True,
                    "detail": cause[:120],
                    "ms": round(1000 * (time.monotonic() - started)),
                    "query": query, "corrected": corrected}
        if kind in ("timeout", "dns", "ssl", "server"):
            label = {"timeout": "站点连接超时", "dns": "域名解析失败",
                     "ssl": "站点 TLS 握手失败", "server": "站点返回 5xx"}[kind]
            return {"ok": False, "source": source, "stages": stages, "error": label,
                    "stage": "search", "detail": cause[:120],
                    "ms": round(1000 * (time.monotonic() - started)),
                    "query": query, "corrected": corrected}
        return {"ok": False, "source": source, "stages": stages, "error": "站内搜索没有匹配作品",
                "stage": "search", "ms": round(1000 * (time.monotonic() - started)),
                "query": query, "corrected": corrected}
    reader_items = [item for item in search_items if item.get("reader")]

    def _work_pick_score(item):
        """优先作品页而不是分类页/标签页/搜索页；话本等站会把 category 排在 book 前。"""
        path = urlsplit(str(item.get("url") or "")).path.lower()
        score = 0
        if re.search(r"/(?:book|novel|xiaoshuo|info|comic|manga|manhua|read|chapter|b)/", path):
            score += 20
        if re.search(r"/(?:category|categories|tag|tags|search|author|rank|top|list|sort)/", path):
            score -= 50
        title = str(item.get("title") or "").strip()
        wanted = {normalize(query)} | {normalize(v) for v in variants}
        if title and normalize(title) in wanted:
            score += 5
        return score

    work = max(reader_items, key=_work_pick_score) if reader_items else None
    if not work:
        return {"ok": False, "source": source, "stages": stages,
                "error": "能搜到作品，但没有可用的阅读入口", "stage": "search",
                "ms": round(1000 * (time.monotonic() - started)), "query": query,
                "corrected": corrected}
    work_url = str(work.get("url") or "").strip()
    if not work_url.startswith(("http://", "https://")):
        return {"ok": False, "source": source, "stages": stages,
                "error": "作品链接格式无效", "stage": "search",
                "ms": round(1000 * (time.monotonic() - started)), "query": query}

    session = requests.Session()
    session.trust_env = False

    def local_get(path, params, timeout, stream=False):
        """本机接口自调用；并发批量实测时会被自己的线程池挤超时，失败重试一次并放宽超时。"""
        last = None
        for scale in (1, 2):
            try:
                return session.get(base + path, params=params, stream=stream,
                                   headers={"X-Mangjuan": "reader", "X-Mangjuan-Audit": "1"},
                                   timeout=timeout * scale)
            except (requests.RequestException, OSError) as exc:
                last = exc
                if not _is_loopback_error(str(exc)):
                    raise
        raise p.SourceError(f"本机接口超时（重试后仍失败）：{last}"[:160])

    def local_json(path, params, timeout):
        response = local_get(path, params, timeout)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            raise p.SourceError(str(payload.get("error") or f"HTTP {response.status_code}")[:160])
        if not isinstance(payload, dict):
            raise p.SourceError("接口返回格式异常")
        if payload.get("error"):
            raise p.SourceError(str(payload["error"])[:160])
        return payload

    try:
        directory = local_json("/api/contents", {"source": source, "url": work_url}, directory_timeout)
        chapters = directory.get("chapters") or []
        if not chapters:
            raise p.SourceError("作品目录为空")
        stages.append({"name": "contents", "ok": True, "label": "目录可读",
                       "detail": f"{len(chapters)} 章"})
    except (p.SourceError, OSError, ValueError, TypeError) as exc:
        stages.append({"name": "contents", "ok": False, "label": "目录打不开",
                       "detail": str(exc)[:160]})
        if record_health:
            source_health.record(source, False, int((time.monotonic() - started) * 1000),
                                 str(exc)[:160], stage="directory")
        return {"ok": False, "source": source, "stages": stages,
                "error": str(exc)[:160], "stage": "contents", "work": work_url,
                "inconclusive": _is_loopback_error(exc),
                "ms": round(1000 * (time.monotonic() - started)), "query": query}
    chapter_url = first_chapter_url(chapters, work_url)
    if not chapter_url.startswith(("http://", "https://")):
        return {"ok": False, "source": source, "stages": stages,
                "error": "首话链接格式无效", "stage": "contents", "work": work_url,
                "ms": round(1000 * (time.monotonic() - started)), "query": query}
    chapter_candidates = []
    # 新站目录常按“最新章节”倒序排，目录头部是公告/新书/番外，正文从未章开始；
    # 先试目录前 4 条，再补最后 2 条（真正的第 1/2 章），最多 6 个候选。
    ordered_rows = [{"url": chapter_url}] + list(chapters)
    if len(chapters) > 4:
        ordered_rows += [chapters[-1], chapters[-2]]
    for row in ordered_rows:
        candidate = str(row.get("url") or "").strip()
        if (candidate.startswith(("http://", "https://")) and candidate != work_url
                and candidate not in chapter_candidates):
            chapter_candidates.append(candidate)
        if len(chapter_candidates) >= 6:
            break
    if not chapter_candidates:
        chapter_candidates = [chapter_url]
    manifest = None
    chapter_error = None
    provisional = None
    provisional_meta = None
    for candidate_url in chapter_candidates:
        chapter_url = candidate_url
        try:
            current = local_json("/api/chapter", {"source": source, "url": chapter_url}, chapter_timeout)
            # 有些目录接口把作品页放在 chapters 里，章节接口会再返回一层目录。
            if current.get("mode") == "chapters":
                nested = current.get("chapters") or []
                if not nested:
                    raise p.SourceError("首话没有可用章节")
                chapter_url = str(nested[0].get("url") or chapter_url)
                current = local_json("/api/chapter", {"source": source, "url": chapter_url}, chapter_timeout)
            pages = current.get("pages") or []
            page_count = len(pages) or int(current.get("count") or 0)
            if current.get("mode") == "text":
                # 3.9.27：作品简介/说明页不算正文，长篇才认。
                # 部分小说站第一卷开头是公告/短章，自动换下一章复测，避免整站被误判。
                if len(current.get("text") or "") < 800:
                    raise p.SourceError("正文内容过短（疑似作品简介）")
                manifest = current
                break
            elif page_count <= 0:
                raise p.SourceError("首话没有返回图片")
            elif page_count <= 3:
                # 中文小说站的新书公告/番外页常只有 1-3 张广告图；先记成候选，
                # 继续往后找真正的正文/正常漫画章。只有别无选择时才回退它。
                if provisional is None:
                    provisional = current
                    provisional_meta = (chapter_url, page_count)
                continue
            manifest = current
            break
        except (p.SourceError, OSError, ValueError, TypeError) as exc:
            chapter_error = exc
            manifest = None
            # 目录首个链接可能是最新章/预览章/分页异常；继续试候选，
            # 只要有一个真实章节通过即可。loopback 失败说明本机接口拥塞，不再重试。
            if _is_loopback_error(exc):
                break
    if manifest is None and provisional is not None:
        manifest = provisional
        chapter_url, page_count = provisional_meta
    try:
        if manifest is None:
            raise chapter_error or p.SourceError("首话打不开")
        if manifest.get("mode") == "text":
            stages.append({"name": "chapter", "ok": True, "label": "正文可读", "detail": "文字作品"})
            if record_health:
                source_health.record(source, True, int((time.monotonic() - started) * 1000))
            return {"ok": True, "source": source, "stages": stages, "mode": "text",
                    "work": work_url, "chapter": chapter_url, "pages": 0,
                    "ms": round(1000 * (time.monotonic() - started)), "query": query}
        stages.append({"name": "chapter", "ok": True, "label": "首话可读",
                       "detail": f"{page_count} 页"})
    except (p.SourceError, OSError, ValueError, TypeError) as exc:
        stages.append({"name": "chapter", "ok": False, "label": "首话打不开",
                       "detail": str(exc)[:160]})
        if record_health:
            source_health.record(source, False, int((time.monotonic() - started) * 1000),
                                 str(exc)[:160], stage="chapter")
        return {"ok": False, "source": source, "stages": stages,
                "error": str(exc)[:160], "stage": "chapter", "work": work_url,
                "chapter": chapter_url, "inconclusive": _is_loopback_error(exc),
                "ms": round(1000 * (time.monotonic() - started)),
                "query": query}
    image_id = str(manifest.get("id") or "")
    try:
        image = local_get("/api/image",
                          {"source": source, "url": chapter_url,
                           "id": image_id, "page": "0", "prefetch": "0"},
                          image_timeout, stream=True)
        if image.status_code >= 400:
            try:
                error_payload = image.json()
            except ValueError:
                error_payload = {}
            raise p.SourceError(str(error_payload.get("error") or f"HTTP {image.status_code}")[:160])
        sample = next(image.iter_content(2048), b"")
        image.close()
        if len(sample) < 512:
            raise p.SourceError("首图返回内容过小")
        # 3.9.32：字节数够不代表能看——不少站首图是 238x350 的缩略图或 728x90 的广告横幅。
        if p.looks_like_banner(sample):
            raise p.SourceError("首图是站方广告横幅")
        if p.looks_like_thumbnail(sample):
            raise p.SourceError("首图是缩略图，正片需要浏览器渲染")
        # 3.9.42：正片页的短边基本都在 500 以上（实测 naver 690、jsu 1024、
        # 官漫 800+）。短边不足 500 的多半是封面/占位图，不能算「这一话能读」。
        width, height = p.image_dimensions(sample)
        if width and height and (max(width, height) < 500 or min(width, height) < 160):
            # 横条漫（980×423）是正常内容，只有「整体就很小」才算封面/占位图。
            raise p.SourceError(f"首图分辨率过低（{width}×{height}，疑似封面或占位图）")
        stages.append({"name": "image", "ok": True, "label": "首图可读",
                       "detail": f"{len(sample)}+ B"})
    except (p.SourceError, OSError, ValueError, TypeError) as exc:
        stages.append({"name": "image", "ok": False, "label": "首图打不开",
                       "detail": str(exc)[:160]})
        if record_health:
            source_health.record(source, False, int((time.monotonic() - started) * 1000),
                                 str(exc)[:160], stage="image")
        return {"ok": False, "source": source, "stages": stages,
                "error": str(exc)[:160], "stage": "image", "work": work_url,
                "chapter": chapter_url, "inconclusive": _is_loopback_error(exc),
                "ms": round(1000 * (time.monotonic() - started)),
                "query": query}
    if record_health:
        source_health.record(source, True, int((time.monotonic() - started) * 1000))
    return {"ok": True, "source": source, "stages": stages, "work": work_url,
            "chapter": chapter_url, "pages": page_count,
            "ms": round(1000 * (time.monotonic() - started)), "query": query,
            "corrected": corrected}


# ---- 批量实测：按语种自动选实测词，逐源跑四段，结果落盘供下次升级对比 ----
SOURCE_AUDIT_JOB = {
    "id": 0, "state": "idle", "query": "auto", "total": 0, "done": 0,
    "passed": 0, "failed": 0, "started": 0, "finished": 0, "current": "",
    "recent": [], "error": "", "file": "", "reverify_total": 0, "reverify_done": 0,
}
# 并发巡检后串行复核的来源上限；超时类失败太多时不全量复核，避免一轮跑几个小时。
REVERIFY_LIMIT = 80
SOURCE_AUDIT_LOCK = threading.RLock()
SOURCE_AUDIT_FILE = ROOT / "source-audit-latest.json"
SOURCE_AUDIT_HISTORY_FILE = ROOT / "source-audit-history.json"
SOURCE_QUARANTINE_AUTO_FILE = ROOT / "source-quarantine-auto.json"
SOURCE_AUDIT_INDEX = {}
AUTO_AUDIT_QUERY = {
    "zh": "海贼王", "hant": "海賊王", "ja": "ワンピース", "ko": "원피스",
    "en": "One Piece", "es": "One Piece", "fr": "One Piece", "de": "One Piece",
    "it": "One Piece", "id": "One Piece", "th": "One Piece", "multi": "One Piece",
}
# 官方档案站/轻小说站没有《海贼王》，用它们自己的代表作做实测，
# 否则会把“这个站本来就不收海贼王”误判成“站不可用”。
AUDIT_SOURCE_QUERY = {
    "genshin-": {"zh": "原神", "hant": "原神", "ja": "原神", "ko": "원신",
                 "en": "Genshin Impact", "es": "Genshin Impact", "fr": "Genshin Impact",
                 "de": "Genshin Impact", "id": "Genshin Impact", "th": "Genshin Impact",
                 "pt": "Genshin Impact", "ru": "Genshin Impact", "vi": "Genshin Impact"},
    "peppercarrot-": "Pepper&Carrot",
    "lackadaisy": "Lackadaisy",
    "awkwardzombie": "Awkward Zombie",
    "existentialcomics": "Existential Comics",
    "broccolisoup": "Broccoli Soup",
    "gunnerkrigg": "Gunnerkrigg Court",
    "bh3": "崩坏3",
    "terra": "明日方舟",
    "talos": "明日方舟",
    "kaku": "無職転生",
    "narou": "転生したらスライムだった件",
    "linovel": "斗破苍穹",
    "yawa": "ゆるキャン",
    "ganma": "呪術廻戦",
    "boost": "呪術廻戦",
    "magapoke": "呪術廻戦",
    "kado": "呪術廻戦",
    "gangan": "呪術廻戦",
    "biquge365": "斗破苍穹",
    "wysc": "斗破苍穹",
    "novelfull": "Solo Leveling",
    "wuxia": "Shadow Slave",
    "jnc": "Cooking with Wild Game",
    "aozora": "吾輩は猫である",
    "standard": "Pride and Prejudice",
    "gutenberg": "Pride and Prejudice",
    "openlibrary": "Pride and Prejudice",
    "internetarchive": "Pride and Prejudice",
    "bookwalker": "呪術廻戦",
    "lezhin": "나 혼자만 레벨업",
    "kakao_page": "나 혼자만 레벨업",
    "bomtoon": "나 혼자만 레벨업",
    "wattpad": "Shadow Slave",
}
AUDIT_SECONDARY_QUERY = {
    "zh": "斗破苍穹", "hant": "鬥破蒼穹", "ja": "呪術廻戦", "ko": "나 혼자만 레벨업",
    "en": "Solo Leveling", "es": "Solo Leveling", "fr": "Solo Leveling", "de": "Solo Leveling",
    "it": "Solo Leveling", "id": "Solo Leveling", "th": "Solo Leveling", "multi": "Solo Leveling",
}
AUDIT_TERTIARY_QUERY = {
    "zh": "一人之下", "hant": "一人之下", "ja": "鬼滅の刃", "ko": "신의 탑",
    "en": "Attack on Titan", "es": "Attack on Titan", "fr": "Attack on Titan",
    "de": "Attack on Titan", "it": "Attack on Titan", "id": "Attack on Titan",
    "th": "Attack on Titan", "multi": "Attack on Titan",
}
# 3.9.36：官方平台不收《海贼王》这类通用探测词，逐站探出来的「它自己有的作品」存在
# audit-seeds.json（audit-loop/discover-seeds-3.9.36.py 生成），启动时并进探测词表。
try:
    _AUDIT_SEEDS = json.loads((ROOT / "audit-seeds.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    _AUDIT_SEEDS = {}
for _seed_source, _seed_query in (_AUDIT_SEEDS or {}).items():
    if isinstance(_seed_query, dict) and _seed_query:
        # 3.10：audit-seeds 是逐站实测出来的 fixture，必须覆盖旧的内置默认探测词；
        # 以前 setdefault 会让内置映射挡住真正搜得到的词，固定 fixture 巡检因此误杀。
        AUDIT_SOURCE_QUERY[_seed_source] = _seed_query


def load_last_source_audit():
    """把上一轮结果带回来源页；服务重启后仍能看到通过/失败数量。"""
    try:
        data = json.loads(SOURCE_AUDIT_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("generated"):
            return
        results = data.get("results") or []
        SOURCE_AUDIT_INDEX.clear()
        SOURCE_AUDIT_INDEX.update({
            str(row.get("source")): row for row in results
            if isinstance(row, dict) and row.get("source")
        })
        SOURCE_AUDIT_JOB.update({
            "state": "done", "query": str(data.get("query") or "auto"),
            "total": int(data.get("total") or len(results)),
            "done": int(data.get("done") or len(results)),
            "passed": int(data.get("passed") or 0), "failed": int(data.get("failed") or 0),
            "finished": int(SOURCE_AUDIT_FILE.stat().st_mtime), "current": "",
            "file": str(SOURCE_AUDIT_FILE), "error": "",
            "recent": [
                {"source": row.get("source"), "ok": bool(row.get("ok")),
                 "stage": row.get("stage") or "", "error": str(row.get("error") or "")[:100],
                 "pages": row.get("pages") or 0, "ms": row.get("ms") or 0}
                for row in results[-8:] if isinstance(row, dict)
            ],
        })
    except (OSError, ValueError, TypeError):
        pass


load_last_source_audit()


def indexed_audit_title(source):
    """用来源自己索引里的一个真实题名做实测，避免拿站点根本没收录的作品误判整站。"""
    try:
        rows = load_index().get(source) or []
    except (OSError, ValueError, TypeError):
        return ""
    skip = {"首页", "home", "untitled", "无题", "test"}
    for _name, row in rows[:80]:
        if not row:
            continue
        title = str(row[0] if isinstance(row, (list, tuple)) else row).strip()
        if len(title) >= 2 and title.lower() not in skip:
            return title[:80]
    return ""


def audit_query_for(source, query):
    """批量实测默认按来源语种/站点类型选作品名；用户填了非 auto 的词则全部用它。"""
    query = str(query or "").strip()
    if query and query.lower() not in {"auto", "自动"}:
        return query[:80]
    pack = CUSTOM_PACKS.get(source)
    if pack:
        fixture_query = str((pack.get("fixtures") or {}).get("query") or "").strip()
        if fixture_query:
            return fixture_query[:80]
    for prefix, mapped in AUDIT_SOURCE_QUERY.items():
        if source.startswith(prefix):
            if isinstance(mapped, dict):
                lang = str((SOURCES.get(source) or ("", "", None, ""))[1] or "en")
                return mapped.get(lang, mapped.get("en", "One Piece"))
            return mapped
    indexed = indexed_audit_title(source)
    if indexed and (SOURCES.get(source) or ("", "", None, ""))[2] is None:
        return indexed
    lang = str((SOURCES.get(source) or ("", "", None, ""))[1] or "en")
    return AUTO_AUDIT_QUERY.get(lang, AUTO_AUDIT_QUERY["en"])


def audit_source_best(source, query, base, record_health=True, quick=False):
    """按来源的语种代表作、索引题名和同语种热门词依次试，减少把慢站/窄站误杀。

    3.9.25：换词重试时不做“站点自取补测”，只有最后一个词也不中才补测一次，
    否则一个来源要重复抓 4 次首页，整轮巡检会拖到几个小时。
    """
    first_query = audit_query_for(source, query)
    result = audit_source(source, first_query, base, record_health=record_health,
                          quick=quick, seed=False)
    if result.get("ok") or result.get("stage") != "search":
        return result
    lang = str((SOURCES.get(source) or ("", "", None, ""))[1] or "en")
    attempts = [first_query]
    candidates = []
    for candidate in (AUDIT_SECONDARY_QUERY.get(lang, AUDIT_SECONDARY_QUERY["en"]),
                      indexed_audit_title(source),
                      AUDIT_TERTIARY_QUERY.get(lang, AUDIT_TERTIARY_QUERY["en"])):
        candidate = str(candidate or "").strip()[:80]
        if not candidate or any(normalize(candidate) == normalize(seen)
                                for seen in attempts + candidates):
            continue
        candidates.append(candidate)
    for index, candidate in enumerate(candidates):
        attempts.append(candidate)
        # 只有真正执行的最后一个词才做站点自取补测，避免一个来源重复抓 4 次首页。
        last = index == len(candidates) - 1
        retry = audit_source(source, candidate, base, record_health=record_health,
                             quick=quick, seed=last)
        if retry.get("ok"):
            retry["retried_from"] = first_query
            retry["retried_attempts"] = attempts[:-1]
            return retry
        result["alternate_query"] = candidate
        result["alternate_error"] = retry.get("error", "")
    if not candidates:
        # 没有任何备用词可试时，直接补测一次。
        seeded = audit_source(source, first_query, base, record_health=record_health,
                              quick=quick, seed=True)
        if seeded.get("ok"):
            seeded["retried_from"] = first_query
            return seeded
    result["retried_attempts"] = attempts
    return result


def audit_source_fixture(source, query, base, quick=False):
    """3.10 批量契约巡检：固定 fixture 查询一次，不再拿 4 个备用词轮番试。

    单个来源页的「实测」仍走 audit_source_best（多词重试）；批量巡检用这个入口，
    把「来源是否有可用 fixture」本身也变成契约的一部分，避免慢站把全量巡检拖到几小时。
    """
    probe = audit_query_for(source, query)
    return audit_source(source, probe, base, record_health=False, quick=quick, seed=True)


def _pack_capabilities(key, audit):
    """包级能力声明 + 严格审计的实测结果分开保存，不再把「有入口」当「已验证」。"""
    row = SOURCES.get(key)
    if not row:
        return {}, {}
    capabilities = {
        "search": bool(is_searchable(key)),
        "contents": bool(source_reader_flag(key)),
        "chapter": bool(source_reader_flag(key)),
        "image": bool(source_reader_flag(key)),
    }
    verified = {}
    if isinstance(audit, dict) and audit:
        verified["ok"] = bool(audit.get("ok"))
        verified["stage"] = str(audit.get("stage") or ("done" if audit.get("ok") else "search"))
        verified["error"] = str(audit.get("error") or "")[:180]
        for stage in audit.get("stages") or []:
            if isinstance(stage, dict) and stage.get("name"):
                verified[str(stage["name"])] = bool(stage.get("ok"))
        if audit.get("mode"):
            capabilities["text"] = audit.get("mode") == "text"
            capabilities["image"] = audit.get("mode") == "image"
    return capabilities, verified


def _fixture_for(key, audit):
    row = audit if isinstance(audit, dict) else {}
    lang = str((SOURCES.get(key) or ("", "en", None, ""))[1] or "en")
    query = ""
    seed = _AUDIT_SEEDS.get(key) if isinstance(_AUDIT_SEEDS, dict) else None
    if isinstance(seed, dict):
        query = str(seed.get(lang) or seed.get("en") or seed.get("zh") or "").strip()
    elif isinstance(seed, str):
        query = seed
    if not query:
        query = str(row.get("query") or "").strip()
    if not query:
        try:
            query = audit_query_for(key, "auto")
        except Exception:  # noqa: BLE001
            query = ""
    return {"query": query, "work": str(row.get("work") or ""), "chapter": str(row.get("chapter") or "")}


def source_pack_for(key, *, state=None, include_audit=True):
    """返回统一契约视图。内置、候选、来源包导入三种来源格式完全相同。"""
    row = SOURCES.get(key)
    if not row:
        return None
    state = state if isinstance(state, dict) else sourcepack.read_state()
    name, lang, _lookup, home = row
    custom = CUSTOM_PACKS.get(key)
    if custom:
        pack = dict(custom)
        pack["source"] = "custom"
    else:
        extra = EXTRA_META.get(key)
        if extra:
            theme = str(extra.get("theme") or "unknown")
            pack = {
                "id": key, "name": name, "lang": lang, "home": home,
                "theme": theme, "adapter": "legado" if theme == "legado" else "generic",
                "source": "candidate", "version": 1, "novel": bool(extra.get("kind") == "novel"),
            }
            for field in ("search_url", "charset", "kind", "category"):
                if extra.get(field) not in (None, ""):
                    pack[field] = str(extra[field])
        else:
            pack = {"id": key, "name": name, "lang": lang, "home": home, "theme": "builtin",
                    "adapter": "builtin", "source": "builtin", "version": 1, "novel": False}
    pack.setdefault("version", 1)
    if state.get("versions", {}).get(key):
        pack["version"] = int(state["versions"][key])
    audit = SOURCE_AUDIT_INDEX.get(key) if include_audit else None
    capabilities, verified = _pack_capabilities(key, audit)
    pack["capabilities"] = capabilities
    pack["enabled"] = key not in DISABLED_SOURCES
    stored_fixtures = pack.get("fixtures") if isinstance(pack.get("fixtures"), dict) else {}
    derived_fixtures = _fixture_for(key, audit)
    fixtures = {**stored_fixtures}
    for name, value in derived_fixtures.items():
        if value or not fixtures.get(name):
            fixtures[name] = value
    pack["fixtures"] = fixtures
    confidence = confidence_of(key)
    pack["tier"] = str(state.get("tiers", {}).get(key)
                       or sourcepack.tier_of(key, pack, audit, confidence))
    if state.get("versions", {}).get(key) and int(state["versions"][key]) != int(pack["version"]):
        pack["version"] = int(state["versions"][key])
    pack["verified"] = verified
    pack["confidence"] = {"score": confidence.get("score"), "tier": confidence.get("tier")}
    if include_audit and audit:
        pack["last_audit"] = {
            "ok": bool(audit.get("ok")), "stage": audit.get("stage") or "",
            "error": str(audit.get("error") or "")[:180],
            "generated": audit.get("generated") or "",
        }
    return pack


def source_packs_payload(ids=None):
    state = sourcepack.read_state()
    wanted = [key for key in (ids or SOURCES) if key in SOURCES]
    return {"schema": sourcepack.SCHEMA, "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "packs": [source_pack_for(key, state=state) for key in wanted],
            "errors": dict(PACK_ERRORS)}


def source_pack_test(source, query="", base=""):
    """按包内 fixture 或显式探测词跑严格四段；不改运行健康度，不虚标可读。"""
    pack = source_pack_for(source) if source in SOURCES else None
    if not pack:
        return {"ok": False, "error": "来源不存在"}
    probe = str(query or pack.get("fixtures", {}).get("query") or "").strip() or "auto"
    result = audit_source_best(source, probe, base or "http://127.0.0.1:8765",
                               record_health=False, quick=False)
    result["contract"] = {"schema": sourcepack.SCHEMA, "source": source,
                          "query": probe, "tier": pack.get("tier"),
                          "capabilities": pack.get("capabilities")}
    return result


_SOURCE_TIER_CACHE = {"at": 0.0, "tiers": {}}


def current_source_tiers():
    """短缓存的分层表；审计/导入/启停后一分钟内自动刷新。"""
    now = time.time()
    if now - _SOURCE_TIER_CACHE["at"] < 60 and _SOURCE_TIER_CACHE["tiers"]:
        return _SOURCE_TIER_CACHE["tiers"]
    state = sourcepack.read_state()
    tiers = {}
    for key in SOURCES:
        try:
            tiers[key] = source_pack_for(key, state=state).get("tier") or "C"
        except Exception:  # noqa: BLE001
            tiers[key] = "C"
    _SOURCE_TIER_CACHE.update({"at": now, "tiers": tiers})
    return tiers


def source_audit_candidates(limit=120):
    """只测“有内读入口且能搜索”的源；书目/元数据/已隔离源不占批次。"""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 120
    limit = max(0, min(500, limit))
    rows = []
    for key in sorted(SOURCES, key=lambda name: source_rank(name)):
        if (key == "local" or key in METADATA or key in DEAD_SEARCH_SOURCES
                or key in DISABLED_SOURCES):
            continue
        if not is_searchable(key) or not source_reader_flag(key):
            continue
        link = str((SOURCES.get(key) or ("", "", None, ""))[3] or "")
        if not link.startswith(("http://", "https://")):
            continue
        rows.append(key)
        if limit and len(rows) >= limit:
            break
    return rows


def source_audit_snapshot():
    with SOURCE_AUDIT_LOCK:
        data = {key: value for key, value in SOURCE_AUDIT_JOB.items() if key != "recent"}
        data["recent"] = list(SOURCE_AUDIT_JOB["recent"])
        return data


def start_source_audit(query="auto", limit=120, base="http://127.0.0.1:8765"):
    """启动后台批次；同一时间只允许一个批次，避免把手机/桌面 CPU 和上游打满。"""
    with SOURCE_AUDIT_LOCK:
        if SOURCE_AUDIT_JOB["state"] == "running":
            return {"ok": False, "error": "已有一轮批量实测在跑", "job": source_audit_snapshot()}
        candidates = source_audit_candidates(limit)
        SOURCE_AUDIT_JOB.update({
            "id": int(SOURCE_AUDIT_JOB.get("id") or 0) + 1,
            "state": "running", "query": str(query or "auto")[:80], "total": len(candidates),
            "done": 0, "passed": 0, "failed": 0, "started": int(time.time()),
            "finished": 0, "current": "", "recent": [], "error": "", "file": "",
            "reverify_total": 0, "reverify_done": 0,
        })
        job_id = SOURCE_AUDIT_JOB["id"]
    if not candidates:
        with SOURCE_AUDIT_LOCK:
            SOURCE_AUDIT_JOB.update({"state": "done", "finished": int(time.time())})
        return {"ok": True, "job": source_audit_snapshot()}
    threading.Thread(target=run_source_audit, args=(job_id, candidates, query, base),
                     name=f"source-audit-{job_id}", daemon=True).start()
    return {"ok": True, "job": source_audit_snapshot()}


def _audit_history():
    try:
        data = json.loads(SOURCE_AUDIT_HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _audit_hard_search_error(error):
    text = str(error or "").lower()
    return any(token in text for token in (
        "http 403", "http 404", "http 410", "http 5", "timeout", "timed out",
        "ssl", "tls", "connection", "connect", "name resolution", "dns",
    ))


def quarantine_candidates(payload):
    """算出“按连续两轮同阶段失败规则会被隔离”的来源，交给串行确认环节复核。

    只做筛选，不写文件；真正的隔离在 auto_quarantine_from_audit 里发生。
    """
    history = _audit_history()
    previous = history[-1] if history else {}
    previous_results = {
        str(row.get("source")): row for row in (previous.get("results") or [])
        if isinstance(row, dict) and row.get("source")
    }
    names = []
    for row in payload.get("results") or []:
        if not isinstance(row, dict) or row.get("ok"):
            continue
        source = str(row.get("source") or "")
        stage = str(row.get("stage") or "")
        if not source or source in TRUSTED_SEARCH_SOURCES or source in DEAD_SEARCH_SOURCES:
            continue
        if row.get("inconclusive") or _is_ambiguous_error(row.get("error")):
            continue
        if stage not in {"search", "contents", "chapter", "image"}:
            continue
        old = previous_results.get(source)
        if not old or old.get("ok") or str(old.get("stage") or "") != stage:
            continue
        if stage == "search" and not _audit_hard_search_error(row.get("error")):
            continue
        names.append(source)
    return names


def auto_quarantine_from_audit(payload):
    """连续两轮在同阶段失败才隔离；只隔离真正打不开的源，不把“站内没这部作品”误杀。

    搜索阶段只有出现 HTTP/网络级错误才计入；目录/首话/首图失败直接计入。
    隔离写入 source-quarantine-auto.json，来源页仍保留记录，可手动恢复。
    """
    history = _audit_history()
    previous = history[-1] if history else {}
    current_results = payload.get("results") or []
    previous_results = {
        str(row.get("source")): row for row in (previous.get("results") or [])
        if isinstance(row, dict) and row.get("source")
    }
    quarantined = []
    for row in current_results:
        if not isinstance(row, dict) or row.get("ok"):
            continue
        source = str(row.get("source") or "")
        stage = str(row.get("stage") or "")
        if not source or source in TRUSTED_SEARCH_SOURCES or source in DEAD_SEARCH_SOURCES:
            continue
        if row.get("inconclusive") or _is_ambiguous_error(row.get("error")):
            continue  # 本机接口自超时/上游超时都不算上游故障，不能据此隔离
        old = previous_results.get(source)
        if not old or old.get("ok") or str(old.get("stage") or "") != stage:
            continue
        if stage == "search" and not _audit_hard_search_error(row.get("error")):
            continue
        if stage not in {"search", "contents", "chapter", "image"}:
            continue
        entry = AUTO_QUARANTINE.get(source) or {
            "id": source, "auto": True, "runs": 2, "stage": stage,
            "since": time.strftime("%Y-%m-%d"), "reason": "",
        }
        entry.update({
            "auto": True, "runs": max(2, int(entry.get("runs") or 0) + 1),
            "stage": stage, "last_error": str(row.get("error") or "")[:160],
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        entry["reason"] = f"连续 {entry['runs']} 轮在 {stage} 阶段失败：{entry['last_error']}"
        AUTO_QUARANTINE[source] = entry
        DEAD_SEARCH_SOURCES.add(source)
        # 5.0.0-alpha.1：同步健康度 2.0 的阶段隔离记录（冷却后半开，成功即恢复）。
        source_health.quarantine(source, stage, entry["reason"])
        quarantined.append(source)
    if quarantined:
        try:
            tmp = SOURCE_QUARANTINE_AUTO_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "method": "连续两轮同阶段失败；搜索阶段仅网络/HTTP错误",
                "sources": sorted(AUTO_QUARANTINE.values(), key=lambda row: row.get("id") or ""),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(SOURCE_QUARANTINE_AUTO_FILE)
        except OSError:
            pass
    # 历史只保留最近 3 轮，避免文件无限增长。
    history.append({
        "generated": payload.get("generated"),
        "total": payload.get("total"),
        "passed": payload.get("passed"),
        "failed": payload.get("failed"),
        "results": [
            {"source": row.get("source"), "ok": bool(row.get("ok")),
             "stage": row.get("stage") or "", "error": str(row.get("error") or "")[:160]}
            for row in current_results if isinstance(row, dict)
        ],
    })
    try:
        tmp = SOURCE_AUDIT_HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(history[-3:], ensure_ascii=False), encoding="utf-8")
        tmp.replace(SOURCE_AUDIT_HISTORY_FILE)
    except OSError:
        pass
    return quarantined


def run_source_audit(job_id, candidates, query, base):
    started = time.monotonic()
    results = []
    workers = min(12 if len(candidates) > 200 else 6, max(1, len(candidates)))
    quick = len(candidates) > 200
    progress_file = ROOT / "source-audit-progress.json"

    def one(source):
        # 3.10：固定 fixture 单次四段；来源页手动「实测」仍保留多词重试。
        return audit_source_fixture(source, query, base, quick=quick)

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(one, source): source for source in candidates}
            for future in as_completed(futures):
                source = futures[future]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "source": source, "stages": [],
                              "error": f"实测异常（{type(exc).__name__}）",
                              "stage": "exception", "ms": 0, "query": query}
                result.setdefault("source", source)
                results.append(result)
                if len(results) % 10 == 0:
                    try:
                        temp = progress_file.with_suffix(".tmp")
                        temp.write_text(json.dumps({
                            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "state": "running", "total": len(candidates), "done": len(results),
                            "passed": sum(1 for row in results if row.get("ok")),
                            "failed": sum(1 for row in results if not row.get("ok")),
                            "results": results,
                        }, ensure_ascii=False, indent=1), encoding="utf-8")
                        temp.replace(progress_file)
                    except OSError:
                        pass
                with SOURCE_AUDIT_LOCK:
                    if SOURCE_AUDIT_JOB["id"] != job_id:
                        continue
                    SOURCE_AUDIT_JOB["done"] += 1
                    if result.get("ok"):
                        SOURCE_AUDIT_JOB["passed"] += 1
                    else:
                        SOURCE_AUDIT_JOB["failed"] += 1
                    SOURCE_AUDIT_JOB["current"] = source
                    SOURCE_AUDIT_JOB["recent"].append({
                        "source": source, "ok": bool(result.get("ok")),
                        "stage": result.get("stage") or "", "error": str(result.get("error") or "")[:100],
                        "pages": result.get("pages") or 0, "ms": result.get("ms") or 0,
                    })
                    SOURCE_AUDIT_JOB["recent"] = SOURCE_AUDIT_JOB["recent"][-8:]
    except Exception as exc:  # noqa: BLE001
        with SOURCE_AUDIT_LOCK:
            if SOURCE_AUDIT_JOB["id"] == job_id:
                SOURCE_AUDIT_JOB["error"] = f"{type(exc).__name__}: {exc}"[:160]
    finally:
        # 3.9.23：并发巡检会把慢站和本机回路一起拖到超时，这类“失败”不可信。
        # 只把超时/回路类失败拿出来串行复核（不并发、给足超时），用复核结果覆盖初筛结果。
        reverified = 0
        if quick:
            ambiguous = [row for row in results
                         if not row.get("ok") and _is_ambiguous_error(row.get("error"))]
            ambiguous = ambiguous[:REVERIFY_LIMIT]
            if ambiguous:
                with SOURCE_AUDIT_LOCK:
                    if SOURCE_AUDIT_JOB["id"] == job_id:
                        SOURCE_AUDIT_JOB["reverify_total"] = len(ambiguous)
                        SOURCE_AUDIT_JOB["reverify_done"] = 0
                for index, row in enumerate(ambiguous):
                    source = str(row.get("source") or "")
                    try:
                        again = audit_source_best(source, query, base, record_health=False, quick=False)
                    except Exception as exc:  # noqa: BLE001
                        again = {"ok": False, "source": source,
                                 "error": f"复核异常（{type(exc).__name__}）", "stage": "exception"}
                    again.setdefault("source", source)
                    again["reverified"] = True
                    again["first_pass_error"] = str(row.get("error") or "")[:160]
                    results[results.index(row)] = again
                    reverified += 1
                    with SOURCE_AUDIT_LOCK:
                        if SOURCE_AUDIT_JOB["id"] != job_id:
                            break
                        SOURCE_AUDIT_JOB["reverify_done"] = index + 1
                        SOURCE_AUDIT_JOB["current"] = f"复核 {source}"
        payload = {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "query": query, "total": len(candidates), "done": len(results),
            "reverified": reverified,
            "passed": sum(1 for row in results if row.get("ok")),
            "failed": sum(1 for row in results if not row.get("ok")),
            "duration_ms": round(1000 * (time.monotonic() - started)),
            "results": results,
        }
        # 3.9.23：准备隔离的来源必须再串行确认一次。并发巡检下同一来源可能
        # 选到不同的实测作品，结论会漂移；只有串行复核也失败才允许隔离。
        confirmed = []
        if quick:
            pending = quarantine_candidates(payload)[:REVERIFY_LIMIT]
            index_by_source = {
                str(row.get("source") or ""): position
                for position, row in enumerate(results) if isinstance(row, dict)
            }
            if pending:
                with SOURCE_AUDIT_LOCK:
                    if SOURCE_AUDIT_JOB["id"] == job_id:
                        SOURCE_AUDIT_JOB["reverify_total"] = len(pending)
                        SOURCE_AUDIT_JOB["reverify_done"] = 0
            for index, source in enumerate(pending):
                position = index_by_source.get(source)
                if position is None:
                    continue
                old_row = results[position]
                try:
                    again = audit_source_best(source, query, base, record_health=False, quick=False)
                except Exception as exc:  # noqa: BLE001
                    again = {"ok": False, "source": source,
                             "error": f"确认异常（{type(exc).__name__}）", "stage": "exception"}
                again.setdefault("source", source)
                again["reverified"] = True
                again["first_pass_error"] = str(old_row.get("error") or "")[:160]
                results[position] = again
                if again.get("ok"):
                    confirmed.append(source)
                    reverified += 1
                with SOURCE_AUDIT_LOCK:
                    if SOURCE_AUDIT_JOB["id"] != job_id:
                        break
                    SOURCE_AUDIT_JOB["reverify_done"] = index + 1
                    SOURCE_AUDIT_JOB["current"] = f"确认 {source}"
            payload["reverified"] = reverified
            payload["confirmed_alive"] = confirmed
            payload["passed"] = sum(1 for row in results if row.get("ok"))
            payload["failed"] = sum(1 for row in results if not row.get("ok"))
        payload["auto_quarantined"] = auto_quarantine_from_audit(payload)
        try:
            tmp = SOURCE_AUDIT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(SOURCE_AUDIT_FILE)
            SOURCE_AUDIT_INDEX.clear()
            SOURCE_AUDIT_INDEX.update({
                str(row.get("source")): row for row in results
                if isinstance(row, dict) and row.get("source")
            })
            try:
                progress_file.unlink(missing_ok=True)
            except OSError:
                pass
        except OSError:
            pass
        with SOURCE_AUDIT_LOCK:
            if SOURCE_AUDIT_JOB["id"] == job_id:
                SOURCE_AUDIT_JOB.update({
                    "state": "done", "finished": int(time.time()),
                    "passed": payload["passed"], "failed": payload["failed"],
                    "done": len(results), "current": "",
                    "file": str(SOURCE_AUDIT_FILE),
                })


def stream_search(query, include_catalogs, only="", verify=False, wide=False, turbo=False, epoch=None,
                  preferred_only=False):
    webbridge.refresh()
    key = normalize(query)
    recall_exp = search_recall.expand_query(query)
    group = recall_exp.get("group") or matching_alias(key)
    variants, corrected, translations = smart_query_variants(query)
    variants = set(variants) | set(recall_exp.get("variants") or [])
    if not corrected and recall_exp.get("match_level") == "fuzzy" and recall_exp.get("canonical"):
        corrected = recall_exp["canonical"][0]
    if recall_exp.get("translations"):
        translations = {**translations, **recall_exp["translations"]}
    scope = prefs.load()["search"]["languages"]
    preferred = set(prefs.load()["search"].get("preferred") or [])
    wanted_langs = LANGUAGE_SCOPE.get(scope)
    active = ([only] if only and only not in DISABLED_SOURCES else
              [] if only else [source for source in SOURCES if source not in CANDIDATE_SOURCES
                                  and source not in DEAD_SEARCH_SOURCES
                                  and source not in DISABLED_SOURCES
                                  and is_searchable(source)
                                  and (include_catalogs or source not in METADATA)
                                  and (wanted_langs is None or SOURCES[source][1] in wanted_langs
                                       or SOURCES[source][1] == "multi")])
    if not only:
        active = active + [source for source in webbridge.search_pool()[:30]
                           if source not in DISABLED_SOURCES]
    if wide and not only:
        # 扩大搜索：候选源全部纳入（单站仍按 fast 模式短超时，避免拖住整轮检索）
        readable = _readable_extras()
        extras = [source for source in CANDIDATE_SOURCES
                  if source not in DISABLED_SOURCES
                  and (wanted_langs is None or SOURCES[source][1] in wanted_langs
                       or SOURCES[source][1] == "multi")]
        extras.sort(key=lambda source: (source not in readable, source))
        active = list(dict.fromkeys(active + extras))
    if not only:
        # 用户点过「优先搜索」的源即使不在当前语种范围/候选开关里也要搜，
        # 否则设置里的选择在窄搜索时等于失效。
        for source in preferred:
            if (source in SOURCES and is_searchable(source) and source not in METADATA
                    and source not in DEAD_SEARCH_SOURCES and source not in DISABLED_SOURCES):
                active.append(source)
    active = sorted(dict.fromkeys(active), key=lambda name: source_rank(name, preferred))
    preferred_missing = bool(preferred_only and not [name for name in active if name in preferred])
    if preferred_only and not only:
        # 用户把范围切到「优先来源」时，只查自己标过 ★ 的站；不拿未选择的源凑数。
        active = [name for name in active if name in preferred]
    if turbo and not only:
        # 网络加速：只跑静态/运行置信度都高的源，避免为了几十个死站拖住首屏。
        active = [name for name in active if confidence_of(name)["score"] >= 85]
    # 连续失败 >=3 的源本轮先不进池；它们在来源页仍可单测/重试，成功一次就自动恢复。
    skipped_down = [name for name in active if name not in preferred and name not in TRUSTED_SEARCH_SOURCES
                    and (source_health.is_down(name) or source_health.is_quarantined(name))]
    if skipped_down and not only:
        active = [name for name in active if name not in set(skipped_down)]
    priority = sum(1 for name in active if name in preferred or confidence_of(name)["score"] >= 84)
    yield {"type": "start", "sources": active, "priority": priority, "turbo": bool(turbo),
           "skipped": len(skipped_down), "skipped_down": skipped_down[:80],
           "preferred_only": bool(preferred_only), "preferred_missing": preferred_missing,
           "proxy": bool(network.resolve()), "corrected": corrected, "translations": translations,
           "aliases": [name for name in alias_values(group) if name != query] if group else [],
           "smart": bool(corrected or translations)}
    pending = set()
    checks = {}
    deferred = []
    submitted = 0
    seen = set()
    attempted = set()
    futures_by_source = {}
    # 结局统计：用于区分「没搜到」与「来源都连不上」（alpha.12）。
    stats = {"items": 0, "failed": 0, "skipped": 0}

    def submit(row):
        nonlocal submitted
        if submitted < 2:
            check = READER_CHECKS.submit(check_readable, row["source"], row["read"] or row["url"],
                                         int(time.time() // 300))
            checks[check] = row["source"], row["url"]
            submitted += 1

    def schedule(items):
        if verify:
            for row in items:
                if not row["reader"] or row.get("local") or row.get("verified") or row["source"] in r.BROWSER_READERS:
                    continue
                if row["score"] == 100 and not row["related"]:
                    submit(row)
                elif not group:
                    deferred.append(row)

    def source_event(event):
        source = event.get("source") or ""
        if event.get("skipped"):
            event["status"] = "skipped"
            event["skip_reason"] = event.get("skip_reason") or "language"
            stats["skipped"] += 1
        elif event.get("error"):
            source_health.record(source, False, event.get("ms") or 0, event.get("error") or "",
                                  stage=event.get("stage") or "search")
            event["status"] = "error"
            stats["failed"] += 1
        else:
            source_health.record(source, True, event.get("ms") or 0)
            event["status"] = "ok" if event.get("items") else "empty"
        for row in event["items"]:
            row["related"] = bool(group and (row["source"].startswith("pixiv")
                                            or row["score"] < 100))
        # 可解释排序元数据：只追加 rank（可读/置信度/完整度/语言匹配），不改原字段。
        if event["items"]:
            event["items"] = discovery.annotate_rank(event["items"], query, lang=scope)
            try:
                readable_ids = _readable_extras()
                scored = []
                for row in event["items"]:
                    row = search_recall.score_result(
                        row, recall_exp, lang=scope,
                        readable=(row.get("source") or source) in readable_ids)
                    scored.append(row)
                scored.sort(key=lambda r: (r.get("recall", {}).get("score", 0),
                                           r.get("score", 0)), reverse=True)
                event["items"] = scored
            except Exception:  # noqa: BLE001 — 召回排序失败不影响原搜索
                pass
        stats["items"] += len(event["items"])
        add_audit_evidence(event["source"], event["items"])
        return {"type": "source", **event}
    # 极少数作品在站内搜索接口不可靠（例如 Weeb Central 的 86 / MyGO），
    # 用已经人工核验过的固定作品入口先给出可读结果，避免用户搜到作品却没有入口。
    for seed_source in (weebcentral.SOURCE,):
        event = known_seed_event(seed_source, variants)
        if event and seed_source in active and seed_source not in seen:
            seen.add(seed_source)
            yield source_event(event)
    # 3.9.7 分层调度：高置信/优先源先跑，中置信短延迟，低置信延后。
    # 让用户先看到靠谱结果，同时保留全部来源的召回；不是简单砍掉低置信源。
    skipped = []
    for source in active:
        lang = SOURCES[source][1]
        if SOURCES[source][2] and (not only and not group and not corrected and not translations
                                    and not likely_language(query, lang)
                                    and source not in (METADATA | mghcomics.SOURCES.keys())):
            skipped.append(source)
            seen.add(source)
            stats["skipped"] += 1
            yield {"type": "source", "source": source, "items": [], "skipped": True,
                   "status": "skipped", "skip_reason": "language", "ms": 0}

    def launch(source):
        attempted.add(source)
        lang = SOURCES[source][1]
        if SOURCES[source][2]:
            try:
                asked = upstream_query(query, group, source, lang)
            except (KeyError, LookupError):
                asked = query
            target = {"en": "en", "ja": "ja", "zh": "zh", "hant": "zh"}.get(lang)
            if not group and target and translations.get(target):
                asked = translations[target]
            future = NETWORK.submit(searched, source, asked, variants)
        else:
            future = NETWORK.submit(searched, source, query, variants)
        pending.add(future)
        futures_by_source[source] = future

    fast, medium, slow = [], [], []
    tier_map = current_source_tiers()
    for source in active:
        if source in seen:
            continue
        score = confidence_of(source)["score"]
        tier = tier_map.get(source, "C")
        if source in preferred or tier in {"S", "A"} or score >= 84:
            fast.append(source)
        elif tier == "B" or score >= 70:
            medium.append(source)
        else:
            slow.append(source)
    tiers = [(fast, 0.0), (medium, 0.9 if fast else 0.0), (slow, 2.2 if (fast or medium) else 0.0)]
    release_at = [time.monotonic() + delay for _group, delay in tiers]
    next_tier = 0

    def release_due():
        nonlocal next_tier
        now = time.monotonic()
        launched = 0
        while next_tier < len(tiers) and now >= release_at[next_tier]:
            group, _delay = tiers[next_tier]
            for source in group:
                if search_is_current(epoch):
                    launch(source)
                    launched += 1
            next_tier += 1
        return launched

    release_due()
    deadline = time.monotonic() + (12 if turbo else 30 if wide else 40)
    try:
        while pending or checks or deferred or next_tier < len(tiers):
            if not search_is_current(epoch) or time.monotonic() > deadline:
                break
            release_due()
            if not pending and deferred:
                for row in sorted(deferred, key=lambda row: -row["score"])[:8 - submitted]:
                    submit(row)
                deferred.clear()
                if not checks:
                    break
            if not pending and next_tier < len(tiers):
                # 中/低置信批次还没到点，短暂等待，不要空转。
                time.sleep(max(0.05, min(0.8, release_at[next_tier] - time.monotonic())))
                continue
            budget = max(0.1, min(5.0, deadline - time.monotonic()))
            done, _ = wait(pending.union(checks), timeout=budget, return_when=FIRST_COMPLETED)
            for future in done:
                if future in pending:
                    pending.remove(future)
                    event = future.result()
                    if event.get("source") in seen:
                        continue
                    seen.add(event.get("source", ""))
                    yield source_event(event)
                    schedule(event["items"])
                else:
                    source, url = checks.pop(future)
                    yield {"type": "reading", "source": source, "url": url, **future.result()}
    finally:
        for future in pending.union(checks):
            future.cancel()
    timed_out = []
    deferred_sources = []
    for source in active:
        if source not in seen:
            future = futures_by_source.get(source)
            if future is not None and future.running():
                timed_out.append(source)
                yield {"type": "source", "source": source, "items": [], "timeout": True,
                       "status": "timeout", "ms": 0}
            else:
                deferred_sources.append(source)
                yield {"type": "source", "source": source, "items": [], "timeout": False,
                       "status": "deferred", "skip_reason": "priority-window",
                       "ms": 0}
    source_health.record_many(timed_out, False, 30000, "本轮搜索超时未返回", soft=True)
    # 3.9.36：超时没回来的源再给一次机会。之前一次超时就直接算“没结果”，用户看到的
    # 是「明明刚才搜得到，现在一条都没有」；补一轮是因为大多数超时只是站点这一秒慢了。
    if timed_out:
        retry = timed_out[:14]
        retry_futures = {}
        for source in retry:
            if not SOURCES.get(source) or not SOURCES[source][2]:
                continue
            lang = SOURCES[source][1]
            try:
                asked = upstream_query(query, group, source, lang)
            except (KeyError, LookupError):
                asked = query
            retry_futures[NETWORK.submit(searched, source, asked, variants)] = source
        retry_deadline = time.monotonic() + 12
        waiting = set(retry_futures)
        while waiting and time.monotonic() < retry_deadline:
            done, waiting = wait(waiting, timeout=max(0.1, retry_deadline - time.monotonic()),
                                 return_when=FIRST_COMPLETED)
            for future in done:
                try:
                    event = future.result()
                except Exception:  # noqa: BLE001
                    continue
                if not event.get("items"):
                    continue
                source_health.record(event.get("source") or "", True, event.get("ms") or 0)
                yield source_event(event)
                schedule(event["items"])
        for future in waiting:
            future.cancel()
    outcome = discovery.classify_search_outcome(
        searched=len(active), items_total=stats["items"],
        failed=stats["failed"], timed_out=len(timed_out),
        skipped=stats["skipped"], deferred=len(deferred_sources))
    yield {"type": "end", "searched": len(active), "deferred": len(deferred_sources),
           "timed_out": len(timed_out), **outcome}


def likely_language(query, lang):
    has_kana = bool(re.search(r"[\u3040-\u30ff]", query))
    has_han = bool(re.search(r"[\u3400-\u9fff]", query))
    return not ((lang in {"zh", "hant"} and has_kana) or (lang == "en" and (has_han or has_kana)))


PLACEHOLDER_CHAPTER = re.compile(
    r"^(?:登录|登陆|注册|订阅|购买|充值|vip|会员|首页|上一页|下一章|下一话|开始阅读|"
    r"版权|已下架|敬请期待|广告|查看更多|展开全部)$", re.I)


def clean_directory(data, target=""):
    """过滤登录/购买/首页这类占位“章节”。

    不少中文站对匿名请求会返回一个标题为「登录」的伪章节，URL 就是作品页本身；
    旧接口把它当成正常章节，阅读器点开后必然 422。这里统一在 API 出口过滤，
    如果过滤后没有真实章节，直接给出可理解的错误，而不是让用户点进去再失败。
    """
    if not isinstance(data, dict):
        raise p.SourceError("作品目录格式异常")
    chapters = []
    for item in data.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
        address = html.unescape(str(item.get("url") or "")).strip()
        if not address.startswith(("http://", "https://")):
            continue
        if target and address.rstrip("/") == target.strip().rstrip("/"):
            continue
        if PLACEHOLDER_CHAPTER.fullmatch(title):
            continue
        # 3.9.42：页脚的 /help/reader、/about、/download 这类链接会被章节正则命中
        # （tadu 的「阅读器帮助」就这样变成第 1 话），在 API 出口统一挡掉。
        if generic_reader.UTILITY_PATH.search(urlsplit(address).path):
            continue
        if any(word in title for word in NAV_CHAPTER_WORDS) and len(title) <= 8:
            continue
        if not title:
            continue
        item["url"] = address
        chapters.append(item)
    data["chapters"] = chapters
    if not chapters:
        raise p.SourceError("原站只返回登录/购买占位页，没有公开的章节目录")
    return data


def clean_manifest(item, target=""):
    """章节接口如果返回的是目录（mode=chapters），同样过滤登录/购买占位章节。"""
    if isinstance(item, dict) and item.get("mode") == "chapters":
        return clean_directory(item, target)
    return item


def allowed_work(source, url):
    hosts = {"qq": "ac.qq.com", "dongman": "www.dongmanmanhua.cn", "sf": "book.sfacg.com",
             "gangan": "www.ganganonline.com", "jnc": "j-novel.club",
             **dict.fromkeys(p.WEBTOON_LOCALES, "www.webtoons.com"), "wuxia": "www.wuxiaworld.com",
             "naver": "m.comic.naver.com", "tapas": "tapas.io", "yawa": "yawaspi.com",
             "kakupublished": "kakuyomu.jp", "estar": "estar.jp", "shincho-nex": "www.shinchosha.co.jp"}
    paths = {"qq": r"/Comic/comicInfo/id/\d+", "dongman": r"/episodeList\?titleNo=\d+",
             "sf": r"/Novel/\d+/", "gangan": r"/title/\d+", "jnc": r"/series/[-\w]+",
             **{key: rf"/{locale}/[\w%-]+/[\w%-]+/list\?title_no=\d+" for key, locale in p.WEBTOON_LOCALES.items()},
             "wuxia": p.WUXIA_WORK, "tapas": p.TAPAS_WORK,
             "naver": p.NAVER_WORK,
             "yawa": r"/[a-zA-Z0-9_-]+/index\.html",
             "kakupublished": r"/works/\d+", "estar": r"/publications/\d+", "shincho-nex": r"/book/\d{6}/"}
    if source not in DEFERRED_READ or len(url) > 2048:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    path = parts.path + ("?" + parts.query if parts.query else "")
    return (parts.scheme == "https" and parts.netloc == hosts[source]
            and not parts.fragment and bool(re.fullmatch(paths[source], path)))


def reader_url(source, url):
    if source in r.WORK_READERS and allowed_work(source, url):
        url = reading_link(source, url, int(time.time() // 900))
    return url


def open_manifest(source, target):
    """同一个作品/章节在阅读器里会被连续打开多次；缓存 3 分钟，避免重复抓目录。"""
    key = (source, target)
    now = time.time()
    with OPEN_MANIFEST_LOCK:
        cached = OPEN_MANIFEST_CACHE.get(key)
        if cached and now - cached[1] < 180:
            return dict(cached[0])
    item = _open_manifest(source, target)
    with OPEN_MANIFEST_LOCK:
        if len(OPEN_MANIFEST_CACHE) >= 256:
            OPEN_MANIFEST_CACHE.pop(next(iter(OPEN_MANIFEST_CACHE)))
        OPEN_MANIFEST_CACHE[key] = (dict(item), time.time())
    return item


def work_directory(source, target):
    """作品页直接转成目录，别先拿作品页去当章节解析。

    3.9.12：搜索结果是作品页时，旧链路会先调 manifest() 再报“没有公开目录”，
    用户看到的是 422/一直转圈。这里按来源的 work 正则先走目录接口。
    """
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    path = parts.path + ("?" + parts.query if parts.query else "")
    if source == "dm5" and re.fullmatch(p.DM5_WORK, parts.path):
        return dm5_directory(target, 1)
    if source == "jisu" and re.fullmatch(JISU_WORK, parts.path):
        return dm5_directory(target, 1)
    if source == "hipmh" and re.fullmatch(chinese.HIPMH_WORK, parts.path):
        return chinese.hipmh_directory(target, 1)
    if source == comick.SOURCE and re.fullmatch(comick.WORK, parts.path):
        return comick.directory(target, 1)
    if source in chinese.DIRECTORIES:
        pattern = chinese.DIRECTORIES[source][0]
        if re.fullmatch(pattern, parts.path):
            return chinese.directory(source, target, 1)
    if source in GENERIC_SOURCES:
        if generic_reader.is_chapter_like(target):
            return None
        try:
            data = generic_reader.directory(source, target, 1)
        except (p.SourceError, AttributeError, IndexError, StopIteration, TypeError, ValueError):
            return None
        if data.get("chapters"):
            return data
    # 3.9.13：作品页先走目录，不要拿作品页去当章节解析。
    # 只对确认是作品页的路径调用，避免把章节页误当目录。
    pattern = WORK_PATTERNS.get(source)
    if pattern and source in PAGED_CONTENTS and re.fullmatch(pattern, parts.path):
        try:
            data = PAGED_CONTENTS[source](target, 1)
        except (p.SourceError, AttributeError, IndexError, StopIteration, TypeError, ValueError):
            return None
        if data.get("chapters"):
            return data
    return None


def _open_manifest(source, target):
    directory = work_directory(source, target)
    if directory and directory.get("chapters"):
        # 3.9.38：小说章节页里只有「上一章 / 目录 / 下一章」三个链接，以前会被当成
        # 作品目录返回，阅读器里于是显示一个空目录、点哪个都打不开。真正的目录至少
        # 要有三话，且标题不能全是这些导航词。
        real = [chapter for chapter in directory["chapters"]
                if not any(word in str(chapter.get("title") or "") for word in NAV_CHAPTER_WORDS)]
        if len(real) >= 2 and not generic_reader.is_chapter_like(target):
            return {**directory, "chapters": real, "mode": "chapters"}
    if source == "tapas" and r.valid_chapter(source, target):
        return r.manifest(source, target)
    if source == "sf" and allowed_work(source, target):
        directory = r.manifest(source, p.sf_directory_url(target))
        fallback = directory
        for option in p.sf_reading_order(directory["chapters"])[:4]:
            try:
                chapter = r.manifest(source, option["url"])
                if len(chapter["text"].strip()) >= 150:
                    return chapter
                if fallback is directory:
                    fallback = chapter
            except p.SourceError:
                continue
        return fallback
    if source == "wuxia" and allowed_work(source, target):
        try:
            return r.manifest(source, target)
        except p.SourceError as error:
            chapter = reading_link(source, target, int(time.time() // 900))
            if chapter == target:
                raise error
            return r.manifest(source, chapter)
    item = r.manifest(source, reader_url(source, target))
    if source == "naver" and allowed_work(source, target) and item.get("scope") == "preview" and item.get("next"):
        try:
            return r.manifest(source, item["next"])
        except p.SourceError:
            pass
    return item


@lru_cache(maxsize=256)
def verified_chapter(source, target, _cache_window):
    manifest = open_manifest(source, target)
    candidates = [manifest["url"]]
    if manifest["mode"] == "chapters":
        chapters = p.sf_reading_order(manifest["chapters"]) if source == "sf" else manifest["chapters"]
        candidates = [chapter["url"] for chapter in chapters[:2]]
    for url in candidates:
        try:
            item = manifest if manifest["mode"] != "chapters" else r.manifest(source, url)
            if item.get("page_repeats"):
                continue
            if item["mode"] == "text" and len(item["text"].strip()) >= 150:
                return item["url"], item.get("scope", "")
            if item["mode"] == "image":
                page = item["count"] // 2 if item.get("scope") == "preview" else 0
                _, raw = r.image(item["id"], page, source=source, url=item["url"])
                with Image.open(BytesIO(raw)) as image:
                    image.load()
                    if (image.width if item.get("layout") == "scroll" else min(image.size)) >= 160:
                        return item["url"], item.get("scope", "")
        except (p.SourceError, OSError, KeyError, TypeError, ValueError, Image.DecompressionBombError):
            continue
    raise p.SourceError("未验证到可读章节")


def check_readable(source, target, cache_window):
    try:
        chapter, scope = verified_chapter(source, target, cache_window)
        return {"verified": True, "chapter": chapter, "scope": scope}
    except (p.SourceError, OSError, KeyError, TypeError, ValueError):
        return {"verified": False}


def invalidate_recommend(source_id=None, *, all_sources=False):
    """来源集合变化后失效推荐缓存；任何异常都不阻断主流程。

    - ``all_sources``：来源偏好 / 来源包启停 / 导入删除等整体变更，全量失效并盖戳；
    - 否则按来源 id 精确失效；精确失效未命中条目时回退全量失效，避免陈旧推荐残留。
    """
    try:
        cache = discovery._RECOMMEND_CACHE
        if all_sources:
            cache.invalidate_all()
            return
        source_id = str(source_id or "").strip()
        if not source_id:
            return
        removed = cache.invalidate_source(source_id)
        if not removed:
            cache.invalidate_all()
    except Exception:  # noqa: BLE001
        pass


#: 翻译后端健康状态：短 TTL 缓存 + 单飞后台刷新，避免保存设置响应被同步网络探测拖住。
_STATE_LOCK = threading.Lock()
_STATE_CACHE = {"at": 0.0, "state": None, "busy": False}
_STATE_TTL = 30.0


def _state_pending():
    """缓存为空且后台尚未探完时的兜底状态：字段形状与 translate_state 保持一致。"""
    return {"ok": False, "message": "翻译后端探测中", "host": prefs.translate_host(),
            "catalog": {"provider": "", "models": [], "installed": [], "configured": "",
                        "default": "", "probe_error": ""}}


class Handler(BaseHTTPRequestHandler):
    def send_content_headers(self, media_type, length=None, status=200, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", cache)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def json(self, content, status=200):
        body = json.dumps(content, ensure_ascii=False).encode("utf-8")
        self.send_content_headers("application/json; charset=utf-8", len(body), status)
        self.wfile.write(body)

    def _arg_int(self, args, key, default, low, high):
        """解析并夹紧整型 query/body 参数；非法输入抛 400，不把 ValueError 泄漏成断连。"""
        raw = args.get(key)
        if raw is None or str(raw).strip() == "":
            return default
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            raise _RequestError(400, f"参数 {key} 不是有效整数")
        return max(low, min(high, value))

    def _method_not_allowed(self):
        body = json.dumps({"error": "方法不被允许"}, ensure_ascii=False).encode("utf-8")
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_OPTIONS(self):
        self._method_not_allowed()

    def do_HEAD(self):
        self._method_not_allowed()

    def do_GET(self):
        try:
            self._handle_get()
        except _RequestError as exc:
            self.json({"error": exc.message}, exc.status)
        except Exception:  # noqa: BLE001 未预期异常回 JSON 500，不允许直接断开连接
            traceback.print_exc()
            try:
                self.json({"error": "服务器内部错误"}, 500)
            except Exception:  # noqa: BLE001
                pass

    def _handle_get(self):
        if not self.local_host():
            return self.json({"error": "仅接受本地请求"}, 403)
        url = urlsplit(self.path)
        args = {k: values[0] for k, values in parse_qs(url.query).items()}
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/sources": ("sources.html", "text/html"), "/sources.js": ("sources.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css"), "/reader": ("reader.html", "text/html"), "/preview": ("mobile-preview.html", "text/html"), "/app.apk": ("mobile/mangjuan.apk", "application/vnd.android.package-archive"),
                  "/reader.js": ("reader.js", "text/javascript"), "/reader.css": ("reader.css", "text/css"),
                  "/dock.css": ("dock.css", "text/css"),
                  "/appearance.css": ("appearance.css", "text/css"),
                  "/appearance.js": ("appearance.js", "text/javascript"),
                  "/settings": ("settings.html", "text/html"), "/settings.js": ("settings.js", "text/javascript"),
                  "/settings.css": ("settings.css", "text/css"),
                  "/login": ("login.html", "text/html"), "/login.html": ("login.html", "text/html"),
                  "/login.js": ("login.js", "text/javascript"),
                  "/feedback": ("feedback.html", "text/html"), "/feedback.html": ("feedback.html", "text/html"),
                  "/feedback.js": ("feedback.js", "text/javascript"), "/feedback.css": ("feedback.css", "text/css"),
                  "/merge": ("merge.html", "text/html"), "/merge.js": ("merge.js", "text/javascript"),
                  "/book": ("book.html", "text/html"), "/book.js": ("book.js", "text/javascript"),
                  "/dock.js": ("dock.js", "text/javascript"),
                  "/discover.js": ("discover.js", "text/javascript"),
                  "/achievements.js": ("achievements.js", "text/javascript"),
                  "/engagement.js": ("engagement.js", "text/javascript"),
                  "/share.js": ("share.js", "text/javascript"),
                  "/season": ("season.html", "text/html"),
                  "/season.js": ("season.js", "text/javascript"),
                  "/season.css": ("season.css", "text/css"),
                  "/three.min.js": ("three.min.js", "text/javascript"),
                  "/splash.js": ("splash.js", "text/javascript")}
        if url.path in assets:
            filename, content_type = assets[url.path]
            try:
                body = (ROOT / filename).read_bytes()
            except OSError:
                return self.json({"error": "资源不存在"}, 404)
            self.send_content_headers(content_type + "; charset=utf-8", len(body))
            self.wfile.write(body)
        elif url.path.startswith("/api/feedback") and feedback.handle_feedback_request(
                self, url.path, None, method="GET", args=args):
            return
        elif url.path == "/api/settings":
            return self.settings(args, None)
        elif url.path == "/api/sources/audit-all/status":
            return self.json(source_audit_snapshot())
        elif url.path == "/api/source-packs":
            ids = [item.strip() for item in str(args.get("id") or "").split(",") if item.strip()]
            return self.json(source_packs_payload(ids or None))
        elif url.path == "/api/sources":
            webbridge.refresh()
            preferred = set(prefs.load()["search"].get("preferred") or [])
            indexed_keys = set(load_index())
            pack_index = {row["id"]: row for row in source_packs_payload()["packs"]}
            payload = {key: {"name": name, "lang": lang, "url": link, "index": lookup is None,
                            "candidate": key in CANDIDATE_SOURCES,
                            "catalog": key in METADATA, "deferred": key in DEFERRED_READ and key not in {"tapas", "wuxia"},
                            "reader": source_reader_flag(key),
                            "reader_state": source_reader_state(key),
                            "searched": bool(lookup is not None or key in indexed_keys),
                            "search_capable": bool(lookup is not None or key in indexed_keys),
                            "dead": key in DEAD_SEARCH_SOURCES,
                            "enabled": key not in DISABLED_SOURCES,
                            "disabled": key in DISABLED_SOURCES,
                            "tier": pack_index.get(key, {}).get("tier"),
                            "source": pack_index.get(key, {}).get("source"),
                            "pack_version": pack_index.get(key, {}).get("version"),
                            "contract": pack_index.get(key, {}).get("verified"),
                            "auto_dead": key in AUTO_QUARANTINE,
                            "auto_quarantine": AUTO_QUARANTINE.get(key),
                            "quarantine": QUARANTINE.get(key),
                            "verified": bool(confidence_of(key)["verified"] or key in CANDIDATE_SOURCES),
                            "validation": confidence_of(key)["evidence"],
                            "confidence": confidence_of(key),
                            "health": source_health.snapshot(key),
                            "last_audit": SOURCE_AUDIT_INDEX.get(key),
                            "preferred": key in preferred,
                            "proxy": lang not in {"zh", "hant", "multi"},
                            "contents": key in r.GIGA or key in PAGED_CONTENTS or key in webbridge.READABLE}
                       for key, (name, lang, lookup, link) in SOURCES.items()}
            for key, row in SOURCE_DIRECTORY.items():
                if key in payload:
                    continue
                payload[key] = {
                    "name": row.get("name") or key, "lang": row.get("lang") or "multi",
                    "url": row.get("home") or "", "index": False, "candidate": False,
                    "catalog": False, "deferred": False, "reader": False, "reader_state": "directory",
                    "searched": False, "search_capable": False, "dead": False, "enabled": True,
                    "disabled": False, "verified": False, "directory": True,
                    "validation": "站点目录收录（未完成四段契约，不参与搜索与阅读）",
                    "confidence": {"score": 0, "tier": "directory", "verified": False, "checks": 0,
                                   "evidence": "站点目录收录（仅注册）", "health": {}},
                    "health": {}, "preferred": False, "proxy": False, "contents": False,
                    "source": row.get("source") or "站点目录",
                }
            self.json(payload)
        elif url.path == "/api/sources/summary":
            # 4.0 口径：可搜索/可读只按最近一次严格审计的阶段结果统计，
            # 站点目录收录只计入注册来源，绝不充当可读。
            audit_searchable = audit_readable = audit_novel = 0
            audit_at = ""
            try:
                audit = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
                audit_at = str(audit.get("generated") or "")
                rows = [row for row in audit.get("results") or [] if isinstance(row, dict)]
                audit_searchable = sum(1 for row in rows if any(
                    stage.get("name") == "search" and stage.get("ok") for stage in row.get("stages") or []))
                passed = [row for row in rows if row.get("ok")]
                audit_readable = len(passed)
                audit_novel = sum(1 for row in passed if row.get("mode") == "text" or any(
                    stage.get("name") == "chapter" and stage.get("label") == "正文可读"
                    for stage in row.get("stages") or []))
            except (OSError, ValueError, AttributeError):
                pass
            self.json({"registered": len(SOURCES) + len(SOURCE_DIRECTORY),
                       "adapter_registered": len(SOURCES), "directory_registered": len(SOURCE_DIRECTORY),
                       "searchable": audit_searchable, "readable": audit_readable, "novel_readable": audit_novel,
                       "audit_generated": audit_at,
                       "targets": {"registered": 1000, "searchable": 400, "readable": 200, "novel_readable": 60}})
        elif url.path == "/api/app-version":
            stamps = {}
            for name in ("index.html", "app.js", "style.css", "reader.html", "reader.js", "reader.css"):
                try:
                    stamps[name] = int((ROOT / name).stat().st_mtime)
                except OSError:
                    stamps[name] = 0
            newest = max(stamps.values()) if stamps else 0
            self.json({"version": time.strftime("%Y%m%d-%H%M", time.localtime(newest)),
                       "stamp": newest, "assets": stamps})
        elif url.path == "/api/app-update":
            # 自更新清单：优先读 GitHub main 上的 app-manifest.json，离线退回内置清单。
            self.json(app_update_manifest())
        elif url.path == "/api/network":
            self.json(network.status())
        elif url.path == "/api/network/v2ray":
            self.json(network.scan_v2ray())
        elif url.path == "/api/bridge/probe":
            return self.bridge_probe(args)
        elif url.path == "/api/network/diagnose":
            limit = self._arg_int(args, "limit", 28, 8, 48)
            self.json(network.diagnose(args.get("proxy", ""), source_diagnostic_sites(limit)))
        elif url.path == "/api/network/suggest":
            self.json(network.auto_suggestions(self._arg_int(args, "limit", 8, 1, 12)))
        elif url.path == "/api/account":
            self.json(account.status())
        elif url.path == "/api/site-login/sites":
            registry = [(key, row[0], row[3], row[1])
                        for key, row in SOURCES.items()]
            self.json(site_login.list_sources(registry))
        elif url.path == "/api/site-login/status":
            self.json(site_login.status(args.get("id", "")))
        elif url.path == "/api/site-login/probe":
            self.json(site_login.probe(args.get("id", ""), args.get("proxy", "")))
        elif url.path == "/api/storage":
            self.json(storage.status())
        elif url.path == "/api/storage/export":
            if self.headers.get("X-Mangjuan") != "reader":
                return self.json({"error": "仅接受本地阅读器请求"}, 403)
            try:
                passphrase = (args.get("passphrase") or self.headers.get("X-Mangjuan-Passphrase") or "").strip() or None
                self.json({"ok": True, "bundle": storage.export_package(passphrase=passphrase), "status": storage.status()})
            except Exception as exc:  # noqa: BLE001
                self.json({"ok": False, "error": str(exc)}, 500)
        elif url.path == "/api/shelf":
            self.json(storage.list_shelf(self._arg_int(args, "limit", 200, 1, 500),
                                         self._arg_int(args, "offset", 0, 0, 10 ** 9)))
        elif url.path == "/api/graph":
            self.json(storage.graph_neighbors(args.get("id", "")) or {"error": "作品不存在"})
        elif url.path == "/api/account/pairing":
            host = self.headers.get("Host", "").lower()
            if not (host.startswith("127.0.0.1") or host.startswith("localhost") or host.startswith("[::1]")):
                self.json({"ok": False, "error": "配对码只允许在本机页面查看"}, 403)
                return
            port = self._arg_int(args, "port", self.server.server_address[1], 1, 65535)
            self.json(account.pairing_info(port))
        elif url.path == "/api/account/lan/ping":
            code = args.get("code", "")
            if not account.lan_verify_code(code):
                self.json({"ok": False, "error": "配对码不正确"}, 403)
                return
            st = account.status()
            self.json({"ok": True, "device_id": st.get("device_id"), "fingerprint": st.get("fingerprint"),
                       "app": "mangjuan"})
        elif url.path == "/api/account/lan/bundle":
            code = self.headers.get("X-Mangjuan-Pair", "") or args.get("code", "")
            if not account.lan_verify_code(code):
                self.json({"ok": False, "error": "配对码不正确"}, 403)
                return
            self.json(account.lan_export_envelope())
        elif url.path == "/api/network/sources":
            self.network_sources()
        elif url.path == "/api/cover":
            self.cover_lookup(args)
        elif url.path == "/api/image":
            self.image(args)
        elif url.path == "/api/search":
            self.search(args)
        elif url.path == "/api/fallback":
            self.fallback(args)
        elif url.path == "/api/suggest":
            try:
                self.json(discovery.suggest(args.get("q", "")))
            except (OSError, ValueError) as exc:
                self.json({"query": args.get("q", ""), "items": [], "error": str(exc)}, 200)
        elif url.path == "/api/recommend":
            try:
                if args.get("personal") == "1":
                    self.json(discovery.personal_recommend(
                        self._arg_int(args, "limit", 12, 4, 18),
                        args.get("lang", "all"), refresh=args.get("refresh") == "1"))
                else:
                    self.json(discovery.recommend(args.get("tag", ""),
                                                  self._arg_int(args, "limit", 12, 4, 18),
                                                  args.get("lang", "all"), refresh=args.get("refresh") == "1"))
            except (OSError, ValueError) as exc:
                self.json({"error": str(exc) or "推荐暂时取不到"}, 200)
        elif url.path == "/api/recommend/cache/stats":
            try:
                self.json({"ok": True, "stats": discovery._RECOMMEND_CACHE.stats()})
            except Exception as exc:  # noqa: BLE001
                self.json({"ok": False, "error": str(exc)}, 200)
        elif url.path == "/api/translate/glossary":
            try:
                import translation_glossary  # noqa: PLC0415
                self.json(translation_glossary.load())
            except Exception as exc:  # noqa: BLE001
                self.json({"error": str(exc) or "术语表读取失败"}, 200)
        elif url.path == "/api/translate/quality":
            try:
                import translation_policy  # noqa: PLC0415
                import translation_quality  # noqa: PLC0415
                import translation_glossary  # noqa: PLC0415
                glossary = translation_glossary.load()
                self.json({"ok": True, "policy": translation_policy.describe(),
                           "threshold": t._quality_threshold(),
                           "retries": t._quality_retries(),
                           "strategy": t._provider_strategy(),
                           "glossary_entries": len(glossary.get("entries") or []),
                           "issue_codes": list(translation_quality.ISSUE_CODES),
                           "issue_labels": translation_quality.ISSUE_LABELS,
                           "stats": t.translation_stats()})
            except Exception as exc:  # noqa: BLE001
                self.json({"ok": False, "error": str(exc)}, 200)
        elif url.path == "/api/translate/recommendation":
            try:
                self.json({"ok": True, **t.recommend_state(
                    preference=args.get("preference") or "auto")})
            except Exception as exc:  # noqa: BLE001
                self.json({"ok": False, "error": str(exc), "vram_free_mb": None}, 200)
        elif url.path == "/api/season":
            try:
                payload = season.season_payload(args.get("season", ""), args.get("year", ""),
                                                refresh=args.get("refresh") == "1")
                # 3.9.35：AniList 只给日文原名，季度页显示和搜索都用不上中文名。这里用别名表
                # 补 zh 字段，卡片能显示中文，点进去也能直接命中站内中文条目。
                for item in payload.get("items") or []:
                    group = matching_alias(normalize(item.get("title") or ""))
                    if group:
                        item["zh"] = group.get("zh") or ""
                    for original in item.get("originals") or []:
                        sub = matching_alias(normalize(original.get("title") or ""))
                        if sub:
                            original["zh"] = sub.get("zh") or ""
                self.json(payload)
            except (OSError, ValueError) as exc:
                self.json({"items": [], "error": str(exc)}, 200)
        elif url.path == "/api/updates":
            try:
                self.json(discovery.updates(self._arg_int(args, "limit", 12, 4, 24),
                                            force=args.get("force") == "1"))
            except (OSError, ValueError) as exc:
                self.json({"items": [], "error": str(exc)}, 200)
        elif url.path == "/api/hot":
            try:
                self.json(discovery.hot_updates(self._arg_int(args, "limit", 6, 3, 10),
                                               force=args.get("force") == "1"))
            except (OSError, ValueError) as exc:
                self.json({"items": [], "error": str(exc)}, 200)
        elif url.path == "/api/merged":
            self.json({"items": mergedbooks.summaries()})
        elif url.path == "/api/merged/book":
            book = mergedbooks.load(args.get("id", ""))
            if not book:
                return self.json({"error": "这本书不在书架里"}, 404)
            self.json(book)
        elif url.path == "/api/manga-sources":
            try:
                body = (ROOT / "manga-sources.json").read_bytes()
            except OSError:
                return self.json({"error": "漫画来源清单尚未生成"}, 503)
            self.send_content_headers("application/json; charset=utf-8", len(body))
            self.wfile.write(body)
        elif url.path == "/api/coverage":
            try:
                self.json(json.loads((ROOT / "catalog-audit.summary.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                self.json({"error": "书目核验汇总尚未生成"}, 503)
        elif url.path == "/api/sources/audit-summary":
            # 3.9.35：来源页顶部直接给出「最近全量实测 通过/总数」，不用再自己一个个点实测。
            try:
                audit = json.loads(SOURCE_AUDIT_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return self.json({"error": "还没有全量实测记录"}, 503)
            self.json({
                "total": audit.get("total"),
                "passed": audit.get("passed"),
                "reader_verified": audit.get("reader_verified"),
                "generated": audit.get("generated"),
            })
        elif url.path == "/read":
            self.read_link(args)
        elif url.path == "/api/chapter":
            self.chapter(args)
        elif url.path == "/api/tapas-navigation":
            try:
                self.json(p.tapas_navigation(args.get("url", ""), args.get("episode", ""), args.get("scene", "")))
            except p.SourceError as exc:
                self.json({"error": str(exc)}, 422)
        elif url.path == "/api/contents":
            source, target = args.get("source", ""), html.unescape(args.get("url", ""))
            if (source in DEAD_SEARCH_SOURCES
                    and self.headers.get("X-Mangjuan-Audit") != "1"):
                return self.json({"error": "该来源当前已失效（上游无作品页/图页或长期 403），请换源"}, 422)
            adapter = SOURCE_ADAPTERS.get(source)
            if adapter is not None and callable(getattr(adapter, "directory", None)):
                try:
                    page_raw = args.get("page", "1")
                    if not re.fullmatch(r"[1-9]\d{0,3}", str(page_raw)):
                        return self.json({"error": "目录页码无效"}, 400)
                    data = adapter.directory(target, int(page_raw))
                    if not isinstance(data, dict):
                        raise p.SourceError("适配器目录格式异常")
                    return self.json(clean_directory(data, target))
                except (p.SourceError, OSError, ValueError, TypeError) as exc:
                    return self.json({"error": str(exc) or "来源包目录读取失败"}, 422)
            if webbridge.is_extra(source):
                try:
                    data = webbridge.directory(source, target)
                    if generic_reader.supports(source) and len(data.get("chapters") or []) <= 1:
                        try:
                            fallback = generic_reader.directory(source, target, 1)
                            if len(fallback.get("chapters") or []) > len(data.get("chapters") or []):
                                data = fallback
                        except (p.SourceError, OSError, ValueError):
                            pass
                    for item in data.get("chapters") or []:
                        item["url"] = html.unescape(item.get("url", ""))
                    data["chapters"] = [item for item in (data.get("chapters") or [])
                                        if not generic_reader.BAD_LINK.search(item.get("url", ""))]
                    if generic_reader.supports(source) and (
                            not data["chapters"]
                            or sum(1 for item in data["chapters"]
                                   if any(word in str(item.get("title") or "").strip()
                                          for word in NAV_CHAPTER_WORDS)
                                   or not generic_reader.is_chapter_like(str(item.get("url") or "")))
                            * 2 >= len(data["chapters"])):
                        # 3.9.41：桥接规则有时把「上一章 / 推荐作品」当成目录，
                        # 返回几条点开就错的链接。这种情况改用通用阅读器再解析一次，
                        # 解析出来的章节更多就用它。
                        try:
                            fallback = generic_reader.directory(source, target, 1)
                        except (p.SourceError, OSError, ValueError):
                            fallback = None
                        if fallback and len(fallback.get("chapters") or []) > len(data["chapters"]):
                            data = fallback
                            for item in data["chapters"]:
                                item["url"] = html.unescape(item.get("url", ""))
                    return self.json(clean_directory(data, target))
                except (p.SourceError, OSError, ValueError) as exc:
                    if generic_reader.supports(source):
                        try:
                            data = generic_reader.directory(source, target, 1)
                            return self.json(clean_directory(data, target))
                        except (p.SourceError, OSError, ValueError):
                            pass
                    return self.json({"error": str(exc) or "扩展来源目录读取失败"}, 422)
                except Exception:  # noqa: BLE001
                    if generic_reader.supports(source):
                        try:
                            data = generic_reader.directory(source, target, 1)
                            return self.json(clean_directory(data, target))
                        except (p.SourceError, OSError, ValueError):
                            pass
                    return self.json({"error": "扩展来源目录读取异常，请重试或换源"}, 502)
            if (source not in r.GIGA and source not in PAGED_CONTENTS
                    and source not in chinese.DIRECTORIES and source != "hipmh"):
                # 3.9.17：未知/新接入来源不再直接判“没有目录”。按作品 URL 的
                # origin 临时注册给通用阅读器，能解析目录就直接返回。
                try:
                    target_parts = urlsplit(target)
                    if (target_parts.scheme in {"http", "https"} and target_parts.netloc):
                        generic_reader.register(source, f"{target_parts.scheme}://{target_parts.netloc}/")
                        data = generic_reader.directory(source, target, 1)
                        return self.json(clean_directory(data, target))
                except (p.SourceError, OSError, ValueError):
                    pass
                return self.json({"error": "这个来源没有可用的章节目录"}, 422)
            # 作品页 URL 不必先满足 CHAPTER_RULES；目录处理器会把它转换成章节。
            # 只有没有目录处理器、且既不是 GIGA 也不是中文目录的来源才要求
            # 先通过章节规则校验。
            if (source not in PAGED_CONTENTS and source not in chinese.DIRECTORIES
                    and source != "hipmh" and source not in r.GIGA
                    and not r.valid_chapter(source, target)):
                return self.json({"error": "这个来源没有可识别的章节目录，请换源或打开原站"}, 422)
            try:
                if source in chinese.DIRECTORIES:
                    data = chinese.directory(source, target, 1)
                elif source == "hipmh":
                    data = chinese.hipmh_directory(target, 1)
                elif source == "sf":
                    page = args.get("page", "1")
                    if not re.fullmatch(r"[1-9]\d{0,3}", page):
                        return self.json({"error": "目录页码无效"}, 400)
                    data = p.sf_directory(p.sf_directory_url(target), int(page))
                elif source in PAGED_CONTENTS:
                    page = args.get("page", "1")
                    if not re.fullmatch(r"[1-9]\d{0,3}", page):
                        return self.json({"error": "目录页码无效"}, 400)
                    data = PAGED_CONTENTS[source](target, int(page))
                    data["chapters"] = [item for item in data["chapters"] if r.valid_chapter(source, item["url"])]
                    for name in ("previous", "next", "series_url"):
                        if name in data and not r.valid_chapter(source, data[name]):
                            data.pop(name)
                else:
                    data = {"chapters": p.gigaviewer_directory(target)}
            except (p.SourceError, AttributeError, IndexError, StopIteration, TypeError, ValueError) as exc:
                if generic_reader.supports(source):
                    try:
                        data = generic_reader.directory(source, target, 1)
                    except (p.SourceError, OSError, ValueError):
                        pass
                    else:
                        for item in data.get("chapters") or []:
                            item["url"] = html.unescape(item.get("url", ""))
                        try:
                            data = clean_directory(data, target)
                        except p.SourceError as exc:
                            return self.json({"error": str(exc)}, 422)
                        return self.json(data)
                return self.json({"error": str(exc)}, 422)
            except Exception:  # noqa: BLE001
                if generic_reader.supports(source):
                    try:
                        data = generic_reader.directory(source, target, 1)
                    except (p.SourceError, OSError, ValueError):
                        pass
                    else:
                        for item in data.get("chapters") or []:
                            item["url"] = html.unescape(item.get("url", ""))
                        try:
                            data = clean_directory(data, target)
                        except p.SourceError as exc:
                            return self.json({"error": str(exc)}, 422)
                        return self.json(data)
                return self.json({"error": "目录读取异常，请重试或换源"}, 502)
            for item in data.get("chapters") or []:
                item["url"] = html.unescape(item.get("url", ""))
            try:
                data = clean_directory(data, target)
            except p.SourceError as exc:
                return self.json({"error": str(exc)}, 422)
            self.json(data)
        elif url.path == "/api/local":
            try:
                self.json(r.local_manifest(args.get("id", "")))
            except p.SourceError as exc:
                self.json({"error": str(exc)}, 404)
        elif url.path == "/api/image":
            self.image(args)
        elif url.path == "/api/library":
            self.json({"items": [*r.shelf(), *mergedbooks.summaries()]})
        elif url.path == "/api/me":
            self.json(userdata.overview())
        elif url.path == "/api/checkin":
            self.json(engagement.status())
        elif url.path == "/api/achievements":
            if args.get("event"):
                achievements.record_event(args.get("event", ""))
            payload = achievements.summary()
            payload["new"] = achievements.check()
            self.json(payload)
        elif url.path == "/api/progress":
            self.json({"items": userdata.continue_reading(self._arg_int(args, "limit", 20, 1, 500))})
        elif url.path == "/api/favorites":
            self.json({"items": userdata.favorites()})
        elif url.path == "/api/history":
            self.json({"items": userdata.search_history(self._arg_int(args, "limit", 20, 1, 500))})
        elif url.path == "/api/translate/prefetch-status":
            self.json(t.prefetch_status(args.get("id", "")))
        elif url.path == "/api/offline/status":
            self.json(reader2.status())
        elif url.path == "/api/offline/text-checkpoint":
            checkpoint = userdata.read_text_checkpoint(
                args.get("provider", ""), args.get("url", ""),
                args.get("series", ""), args.get("title", ""))
            self.json({"ok": True, "checkpoint": checkpoint})
        elif url.path == "/api/reader2/notes":
            try:
                self.json({"items": reader2.notes_list(args.get("id", ""))})
            except ValueError as exc:
                self.json({"error": str(exc)}, 400)
        elif url.path == "/api/merge":
            self.merge(args)
        elif url.path == "/api/archive":
            self.archive(args)
        elif url.path == "/health":
            self.json({"ok": True, "reader": True, "version": 2})
        else:
            self.json({"error": "页面不存在"}, 404)

    def local_host(self):
        """只接受本机与局域网私有地址的 Host，挡掉 DNS rebinding 又不至于把手机挡在门外。"""
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        if host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}:
            return True
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        allow = {h.strip().lower() for h in os.environ.get("MJ_PUBLIC_HOST", "").split(",") if h.strip()}
        if name and name in allow:
            return True
        if os.environ.get("MJ_ALLOW_TUNNEL") == "1" and name.endswith(
                (".trycloudflare.com", ".lhr.life", ".localhost.run")):
            return True
        return bool(re.fullmatch(
            r"(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})", name))

    def do_POST(self):
        try:
            self._handle_post()
        except _RequestError as exc:
            self.json({"error": exc.message}, exc.status)
        except Exception:  # noqa: BLE001 未预期异常回 JSON 500，不允许直接断开连接
            traceback.print_exc()
            try:
                self.json({"error": "服务器内部错误"}, 500)
            except Exception:  # noqa: BLE001
                pass

    def _handle_post(self):
        origin = self.headers.get("Origin")
        if (not self.local_host() or self.headers.get("X-Mangjuan") != "reader"
                or (origin and origin != f'http://{self.headers.get("Host")}')):
            return self.json({"error": "仅接受本地阅读器请求"}, 403)
        url = urlsplit(self.path)
        if url.path not in {"/api/save", "/api/translate", "/api/import", "/api/settings", "/api/sources/discover",
                            "/api/translate/models", "/api/translate/prefetch", "/api/translate/prefetch-cancel",
                            "/api/translate/glossary", "/api/recommend/cache/warm",
                            "/api/offline/enqueue", "/api/offline/bulk-enqueue", "/api/offline/cancel", "/api/offline/remove",
                            "/api/offline/retry", "/api/offline/retry-all", "/api/offline/pause",
                            "/api/offline/resume", "/api/offline/remove-many", "/api/offline/remove-series",
                            "/api/offline/delete-job", "/api/offline/network-mode",
                            "/api/offline/quota", "/api/offline/clear", "/api/reader2/notes",
                            "/api/offline/bulk-series", "/api/offline/text-checkpoint",
                            "/api/offline/checkpoints/clear-finished",
                            "/api/recommend/cache/invalidate",
                            "/api/progress", "/api/progress/drop", "/api/favorites", "/api/history/clear",
                            "/api/network", "/api/network/test", "/api/network/v2ray", "/api/network/diagnose",
                            "/api/network/suggest",
                            "/api/merged", "/api/sources/preferred",
                           "/api/sources/health/reset",
                           "/api/sources/quarantine/reset",
                            "/api/sources/audit",
                            "/api/sources/audit-all",
                            "/api/source-packs/import", "/api/source-packs/toggle",
                            "/api/source-packs/test", "/api/source-packs/delete",
                            "/api/sources/import", "/api/checkin", "/api/events",
                            "/api/rewards/redeem",
                            "/api/account/device/start", "/api/account/device/poll", "/api/account/token",
                            "/api/account/webdav", "/api/account/sync", "/api/account/logout",
                            "/api/account/auto", "/api/account/sync-key", "/api/account/lan/pair",
                            "/api/account/lan/sync", "/api/account/lan/bundle",
                            "/api/account/backups/restore", "/api/account/conflicts/resolve",
                            "/api/site-login/cookie", "/api/site-login/import",
                            "/api/site-login/logout", "/api/feedback", "/api/feedback/retry",
                            "/api/storage/migrate", "/api/storage/rollback", "/api/storage/import"}:
            return self.json({"error": "页面不存在"}, 404)
        if url.path in ("/api/feedback", "/api/feedback/retry"):
            body = self.read_json_body(65536) or {}
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "请求格式错误"}, 400)
            if feedback.handle_feedback_request(self, url.path, body, method="POST"):
                return
        if url.path.startswith("/api/site-login/"):
            body = self.read_json_body(32768) or {}
            sid = str(body.get("id") or "").strip()
            name = str(body.get("name") or "").strip()
            home = str(body.get("home") or "").strip()
            kind = str(body.get("kind") or "multi").strip()
            cookies = body.get("cookies")
            local_storage = body.get("localStorage") or body.get("local_storage") or {}
            try:
                if url.path == "/api/site-login/logout":
                    return self.json(site_login.clear_session(sid))
                if url.path == "/api/site-login/cookie":
                    return self.json(site_login.save_from_webview(
                        sid, name, home, cookies, local_storage, kind))
                if url.path == "/api/site-login/import":
                    return self.json(site_login.save_session(
                        sid, name, home, cookies, local_storage, source="manual", kind=kind))
                return self.json({"error": "未知站点登录操作"}, 404)
            except (RuntimeError, ValueError) as exc:
                return self.json({"error": str(exc)}, 400)
        key = parse_qs(url.query).get("id", [""])[0]
        if url.path.startswith("/api/account/"):
            return self.account_action(url.path)
        if url.path == "/api/sources/import":
            body = self.read_json_body(2_000_000) or {}
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "请求格式错误"}, 400)
            result = import_legado_sources(body.get("text", ""), body.get("query", "斗破"),
                                            body.get("lang", "zh"))
            return self.json(result, 200 if result.get("ok") else 422)
        if url.path == "/api/source-packs/import":
            body = self.read_json_body(2_000_000) or {}
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "请求格式错误"}, 400)
            raw_rows = body.get("packs") if isinstance(body.get("packs"), list) else [body.get("pack") or body]
            if len(raw_rows) > 80:
                return self.json({"ok": False, "error": "一次最多导入 80 个来源包"}, 400)
            saved_rows, errors = [], []
            for raw in raw_rows:
                try:
                    candidate = sourcepack.normalize_pack(raw)
                    key = candidate["id"]
                    if key in SOURCES and key not in CUSTOM_PACKS:
                        raise ValueError("来源 id 已存在，不能覆盖内置/候选来源")
                    lookup = _lookup_for_pack(candidate)
                    if key in SOURCES:
                        SOURCES[key] = (candidate["name"], candidate["lang"], lookup, candidate["home"])
                    else:
                        register_extra(candidate)
                    ensure_generic_source(key, candidate["home"])
                    saved = sourcepack.upsert_custom(candidate)
                    CUSTOM_PACKS[key] = saved
                    PACK_ERRORS.pop(key, None)
                    disabled = not bool(saved.get("enabled", True))
                    sourcepack.set_enabled(key, not disabled, saved)
                    if disabled:
                        DISABLED_SOURCES.add(key)
                    else:
                        DISABLED_SOURCES.discard(key)
                    _sync_storage_source(key, not disabled)
                    saved_rows.append(source_pack_for(key))
                except Exception as exc:  # noqa: BLE001
                    errors.append({"source": str((raw or {}).get("id") if isinstance(raw, dict) else "?"),
                                   "error": str(exc)[:200]})
            if saved_rows:
                invalidate_recommend(all_sources=True)
            return self.json({"ok": bool(saved_rows) and not errors, "imported": saved_rows,
                              "errors": errors}, 200 if saved_rows else 422)
        if url.path == "/api/source-packs/toggle":
            body = self.read_json_body(32768) or {}
            key = str(body.get("id") or "").strip()
            if key not in SOURCES:
                return self.json({"ok": False, "error": "来源不存在"}, 404)
            enabled = bool(body.get("enabled", True))
            sourcepack.set_enabled(key, enabled, CUSTOM_PACKS.get(key))
            if enabled:
                DISABLED_SOURCES.discard(key)
            else:
                DISABLED_SOURCES.add(key)
            _sync_storage_source(key, enabled)
            invalidate_recommend(key)
            return self.json({"ok": True, "id": key, "enabled": enabled,
                              "source_pack": source_pack_for(key)})
        if url.path == "/api/source-packs/test":
            body = self.read_json_body(16384) or {}
            key = str(body.get("id") or "").strip()
            if key not in SOURCES:
                return self.json({"ok": False, "error": "来源不存在"}, 404)
            query = str(body.get("query") or "").strip()[:80]
            return self.json(source_pack_test(key, query,
                           f"http://127.0.0.1:{self.server.server_address[1]}"))
        if url.path == "/api/source-packs/delete":
            body = self.read_json_body(32768) or {}
            key = str(body.get("id") or "").strip()
            if key not in CUSTOM_PACKS:
                return self.json({"ok": False, "error": "只能删除通过来源包导入的来源"}, 404)
            CUSTOM_PACKS.pop(key, None)
            SOURCES.pop(key, None)
            SOURCE_ADAPTERS.pop(key, None)
            r.CHAPTER_RULES.pop(key, None)
            PAGED_CONTENTS.pop(key, None)
            GENERIC_SOURCES.discard(key)
            generic_reader.HOMES.pop(key, None)
            CANDIDATE_SOURCES.discard(key)
            DISABLED_SOURCES.discard(key)
            DEAD_SEARCH_SOURCES.discard(key)
            SOURCE_AUDIT_INDEX.pop(key, None)
            PACK_ERRORS.pop(key, None)
            sourcepack.remove_custom(key)
            sourcepack.set_enabled(key, True)
            _sync_storage_source(key, True, deleted=True)
            invalidate_recommend(all_sources=True)
            return self.json({"ok": True, "deleted": key})
        if url.path == "/api/sources/health/reset":
            body = self.read_json_body(65536) or {}
            ids = body.get("ids") if isinstance(body.get("ids"), list) else None
            count = source_health.reset([str(item) for item in ids] if ids else None)
            return self.json({"ok": True, "reset": count})
        if url.path == "/api/sources/quarantine/reset":
            body = self.read_json_body(65536) or {}
            ids = body.get("ids") if isinstance(body.get("ids"), list) else None
            targets = [str(item) for item in ids] if ids else list(AUTO_QUARANTINE.keys())
            removed = 0
            for key in targets:
                if key in QUARANTINE:
                    continue  # 人工隔离不在这里恢复，避免把有证据的死源放回搜索池
                if AUTO_QUARANTINE.pop(key, None) is not None:
                    DEAD_SEARCH_SOURCES.discard(key)
                    source_health.release(key)
                    removed += 1
            try:
                tmp = SOURCE_QUARANTINE_AUTO_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({
                    "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "method": "连续两轮同阶段失败；搜索阶段仅网络/HTTP错误",
                    "sources": sorted(AUTO_QUARANTINE.values(), key=lambda row: row.get("id") or ""),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(SOURCE_QUARANTINE_AUTO_FILE)
            except OSError:
                pass
            return self.json({"ok": True, "reset": removed,
                              "remaining": len(AUTO_QUARANTINE)})
        if url.path == "/api/sources/audit":
            body = self.read_json_body(8192) or {}
            key = str(body.get("id") or "")[:80]
            query = str(body.get("query") or "海贼王").strip()[:80] or "海贼王"
            if key not in SOURCES:
                return self.json({"ok": False, "error": "来源不存在", "source": key}, 404)
            return self.json(audit_source(key, query, f"http://127.0.0.1:{self.server.server_address[1]}"))
        if url.path == "/api/sources/audit-all":
            body = self.read_json_body(8192) or {}
            query = str(body.get("query") or "auto").strip()[:80] or "auto"
            limit = self._arg_int(body, "limit", 120, 1, 500)
            result = start_source_audit(query, limit,
                                        f"http://127.0.0.1:{self.server.server_address[1]}")
            return self.json(result, 200 if result.get("ok") else 409)
        if url.path == "/api/sources/preferred":
            body = self.read_json_body(8192) or {}
            ids = body.get("ids")
            current = list(prefs.load()["search"].get("preferred") or [])
            if isinstance(ids, list):
                current = [str(item) for item in ids if str(item) in SOURCES][:80]
            else:
                key = str(body.get("id") or "")
                if key not in SOURCES or key in METADATA:
                    return self.json({"error": "这个来源不能设为优先搜索"}, 404)
                wanted = bool(body.get("preferred", True))
                current = [item for item in current if item != key]
                if wanted:
                    current.append(key)
            saved = prefs.save({"search": {"preferred": current}})
            invalidate_recommend(all_sources=True)
            return self.json({"ok": True, "preferred": saved["search"]["preferred"]})
        if url.path == "/api/settings":
            return self.settings({k: v[0] for k, v in parse_qs(url.query).items()}, self.read_json_body())
        if url.path == "/api/storage/migrate":
            body = self.read_json_body(8192) or {}
            try:
                return self.json(storage.migrate(sources=_storage_sources(), force=bool(body.get("force"))))
            except Exception as exc:  # noqa: BLE001
                return self.json({"ok": False, "error": str(exc)}, 400)
        if url.path == "/api/storage/rollback":
            body = self.read_json_body(8192) or {}
            try:
                return self.json(storage.rollback(str(body.get("name") or "") or None))
            except Exception as exc:  # noqa: BLE001
                return self.json({"ok": False, "error": str(exc)}, 400)
        if url.path == "/api/storage/import":
            body = self.read_json_body(8_000_000) or {}
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "导入请求格式无效"}, 400)
            bundle = body.get("bundle") if isinstance(body.get("bundle"), dict) else body
            try:
                result = storage.import_package(
                    bundle,
                    merge=body.get("merge", True) is not False,
                    choices=body.get("choices") if isinstance(body.get("choices"), dict) else None,
                    activate=bool(body.get("activate")),
                    passphrase=body.get("passphrase") or self.headers.get("X-Mangjuan-Passphrase") or None,
                    conflict_policy=body.get("conflict_policy") or "last_write_wins",
                    apply_sources=bool(body.get("apply_sources")),
                )
            except Exception as exc:  # noqa: BLE001
                return self.json({"ok": False, "error": str(exc)}, 400)
            if result.get("ok") and result.get("sources_applied"):
                invalidate_recommend(all_sources=True)
            return self.json(result, 200 if result.get("ok") else 400)
        if url.path == "/api/network":
            body = self.read_json_body() or {}
            if any(key in body for key in ("mode", "proxy", "auto")):
                try:
                    configured = network.configure({key: body[key] for key in ("mode", "proxy", "auto") if key in body})
                except ValueError as exc:
                    return self.json({"ok": False, "error": str(exc)}, 400)
                return self.json({"ok": True, "configured": configured, **network.status()})
            return self.json(network.status())
        if url.path == "/api/network/test":
            body = self.read_json_body() or {}
            return self.json(network.test(str(body.get("name") or "站点"),
                                          str(body.get("url") or "")))
        if url.path == "/api/network/v2ray":
            body = self.read_json_body(8192) or {}
            result = network.scan_v2ray()
            if body.get("save") and result["found"]:
                usable = next((item for item in result["found"]
                               if item.get("reachable") and item.get("port", 0) > 0), None)
                if usable:
                    raw_proxy = f"{usable['scheme']}://127.0.0.1:{usable['port']}"
                    prefs.save({"network": {"proxy": raw_proxy, "auto": False}})
                    network.invalidate()
                    result["saved"] = usable["proxy"]
                    result["saved_country"] = usable.get("country", "")
            return self.json(result)
        if url.path == "/api/network/diagnose":
            body = self.read_json_body(8192) or {}
            limit = self._arg_int(body, "limit", 28, 8, 48)
            return self.json(network.diagnose(str(body.get("proxy") or ""), source_diagnostic_sites(limit)))
        if url.path == "/api/translate":
            return self.translate()
        if url.path == "/api/translate/glossary":
            body = self.read_json_body(256_000)
            if not isinstance(body, dict) or not isinstance(body.get("entries"), list):
                return self.json({"ok": False, "error": "术语表格式无效（需要 entries 数组）"}, 400)
            try:
                import translation_glossary  # noqa: PLC0415
                saved = translation_glossary.save(body["entries"])
                return self.json({"ok": True, **saved})
            except (ValueError, OSError, TypeError) as exc:
                return self.json({"ok": False, "error": str(exc)}, 400)
        if url.path == "/api/recommend/cache/warm":
            body = self.read_json_body(2_000_000)
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "预热格式无效"}, 400)
            items = body.get("items") if isinstance(body.get("items"), (dict, list)) else body
            try:
                if isinstance(items, list):
                    pairs = [(str(row.get("key") or ""), row.get("payload")) for row in items if isinstance(row, dict)]
                    count = discovery._RECOMMEND_CACHE.warm([(k, v) for k, v in pairs if k and isinstance(v, dict)])
                elif isinstance(items, dict):
                    count = discovery._RECOMMEND_CACHE.warm(items)
                else:
                    count = 0
                return self.json({"ok": True, "warmed": count,
                                  "stats": discovery._RECOMMEND_CACHE.stats()})
            except (TypeError, ValueError) as exc:
                return self.json({"ok": False, "error": str(exc)}, 400)
        if url.path == "/api/recommend/cache/invalidate":
            body = self.read_json_body(32_768) or {}
            if not isinstance(body, dict):
                return self.json({"ok": False, "error": "失效格式无效"}, 400)
            cache = discovery._RECOMMEND_CACHE
            removed = {"source": 0, "tag": 0, "all": 0}
            try:
                if body.get("all"):
                    removed["all"] = cache.invalidate_all()
                else:
                    source = str(body.get("source") or "")
                    if source:
                        removed["source"] = cache.invalidate_source(source)
                    tag = str(body.get("tag") or "")
                    if tag:
                        removed["tag"] = cache.invalidate_tag(tag)
                return self.json({"ok": True, "removed": removed,
                                  "stats": cache.stats()})
            except (TypeError, ValueError) as exc:
                return self.json({"ok": False, "error": str(exc)}, 400)
        if url.path == "/api/sources/discover":
            return self.discover(self.read_json_body(8192))
        if url.path == "/api/translate/models":
            return self.translate_models()
        if url.path == "/api/translate/prefetch":
            return self.translate_prefetch()
        if url.path == "/api/translate/prefetch-cancel":
            body = self.read_json_body() or {}
            return self.json(t.cancel_prefetch(str(body.get("id", ""))))
        if url.path.startswith("/api/offline/"):
            return self.offline_action(url.path)
        if url.path == "/api/reader2/notes":
            return self.reader_notes_action()
        if url.path == "/api/progress":
            return self.save_progress()
        if url.path == "/api/progress/drop":
            body = self.read_json_body() or {}
            return self.json(userdata.drop_progress(str(body.get("key", ""))))
        if url.path == "/api/favorites":
            return self.json(userdata.toggle_favorite(self.read_json_body() or {}))
        if url.path == "/api/checkin":
            return self.json(engagement.checkin())
        if url.path == "/api/rewards":
            state = engagement.status()
            return self.json({"rewards": engagement.reward_catalog(),
                              "points": state.get("points", 0),
                              "makeup": state.get("makeup", 0)})
        if url.path == "/api/rewards/redeem":
            body = self.read_json_body(8192) or {}
            return self.json(engagement.redeem(str(body.get("id") or "")))
        if url.path == "/api/events":
            body = self.read_json_body() or {}
            event = str(body.get("event") or "")[:40]
            return self.json({"ok": True, "new": achievements.record_event(event)})
        if url.path == "/api/history/clear":
            return self.json(userdata.clear_history())
        if url.path == "/api/merged":
            body = self.read_json_body(4_000_000) or {}
            if body.get("delete"):
                return self.json(mergedbooks.remove(str(body.get("id") or "")))
            try:
                return self.json(mergedbooks.save(body))
            except ValueError as exc:
                return self.json({"error": str(exc)}, 400)
        if url.path == "/api/import":
            return self.import_file(url)
        try:
            r.save(key)
        except (p.SourceError, OSError) as exc:
            return self.json({"error": str(exc)}, 502)
        self.json({"ok": True})

    def account_action(self, path):
        body = self.read_json_body(8192) or {}
        try:
            if path == "/api/account/device/start":
                return self.json(account.device_start())
            if path == "/api/account/device/poll":
                return self.json(account.device_poll(str(body.get("flow_id") or "")))
            if path == "/api/account/token":
                provider = str(body.get("provider") or "github").lower()
                token = str(body.get("token") or "").strip()
                if provider == "gitlab":
                    result = account.login_gitlab_token(token)
                else:
                    result = account.login_github_token(token)
                return self.json({"ok": True, "account": result})
            if path == "/api/account/webdav":
                return self.json({"ok": True, "account": account.configure_webdav(
                    str(body.get("url") or ""), str(body.get("username") or ""),
                    str(body.get("password") or ""))})
            if path == "/api/account/sync":
                action = str(body.get("action") or "push")
                apply_sources = bool(body.get("apply_sources"))
                if action == "pull":
                    choices = body.get("choices") if isinstance(body.get("choices"), dict) else None
                    policy = str(body.get("conflict_policy") or "last_write_wins")
                    result = account.sync_pull(choices, policy, apply_sources)
                    if result.get("sources_applied"):
                        invalidate_recommend(all_sources=True)
                    return self.json(result)
                policy = str(body.get("conflict_policy") or "last_write_wins")
                return self.json(account.sync_push(policy, apply_sources))
            if path == "/api/account/sync-key":
                return self.json(account.set_sync_key(str(body.get("code") or "")))
            if path == "/api/account/lan/pair":
                return self.json(account.pair_device(
                    str(body.get("payload") or ""), str(body.get("code") or ""),
                    str(body.get("host") or ""), self._arg_int(body, "port", 0, 0, 65535)))
            if path == "/api/account/lan/sync":
                choices = body.get("choices") if isinstance(body.get("choices"), dict) else None
                policy = str(body.get("conflict_policy") or "last_write_wins")
                apply_sources = bool(body.get("apply_sources"))
                result = account.lan_sync(str(body.get("direction") or "pull"),
                                          str(body.get("peer") or ""), choices, policy,
                                          apply_sources)
                if result.get("sources_applied"):
                    invalidate_recommend(all_sources=True)
                return self.json(result)
            if path == "/api/account/lan/bundle":
                code = self.headers.get("X-Mangjuan-Pair", "") or str(body.get("code") or "")
                envelope = body.get("envelope") if isinstance(body.get("envelope"), dict) else body
                policy = self.headers.get("X-Mangjuan-Conflict-Policy") or body.get("conflict_policy") or "last_write_wins"
                apply_sources = (self.headers.get("X-Mangjuan-Apply-Sources") or
                                 str(body.get("apply_sources") or "0")) in {"1", "true", "yes"}
                result = account.lan_accept_envelope(envelope, code, str(policy), apply_sources)
                if result.get("sources_applied"):
                    invalidate_recommend(all_sources=True)
                return self.json(result)
            if path == "/api/account/backups/restore":
                result = account.restore_backup(str(body.get("name") or "") or None)
                if result.get("sources_applied"):
                    invalidate_recommend(all_sources=True)
                return self.json(result)
            if path == "/api/account/conflicts/resolve":
                result = account.resolve_conflicts(body.get("choices") if isinstance(body.get("choices"), dict) else {})
                if result.get("sources_applied"):
                    invalidate_recommend(all_sources=True)
                return self.json(result)
            if path == "/api/account/logout":
                return self.json(account.logout())
            if path == "/api/account/auto":
                return self.json({"ok": True, "account": account.set_auto(bool(body.get("auto")))})
            return self.json({"error": "未知账号操作"}, 404)
        except (RuntimeError, ValueError) as exc:
            return self.json({"error": str(exc)}, 400)

    def import_file(self, url):
        filename = parse_qs(url.query).get("name", [""])[0]
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= r.MAX_CHAPTER or not filename or len(filename) > 240:
                return self.json({"error": "请选择 256 MB 以内的文件"}, 413)
            self.connection.settimeout(35)
            # Avoid reading past this HTTP request's body into a following request.
            class Body:
                remaining = size

                def read(_, count):
                    data = self.rfile.read(min(count, _.remaining))
                    _.remaining -= len(data)
                    if not data and _.remaining:
                        raise OSError("文件上传中断")
                    return data
            self.json(r.import_local(Body(), filename))
        except (p.SourceError, OSError, ValueError) as exc:
            self.json({"error": str(exc)}, 422)

    def read_json_body(self, limit=4096):
        try:
            size = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            size = 0
        if size > limit:
            raise _RequestError(413, "请求体超过大小上限")
        if size <= 0:
            return None
        raw = self.rfile.read(size)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, TypeError) as exc:
            raise _RequestError(400, "请求体不是有效的 JSON") from exc

    def offline_action(self, path):
        """3.11.0 离线下载：入队/取消/删除/配额/清空。"""
        try:
            body = self.read_json_body(1_000_000) or {}
            if not isinstance(body, dict):
                return self.json({"error": "请求格式错误"}, 400)
            if path == "/api/offline/enqueue":
                if isinstance(body.get("tasks"), list):
                    tasks = body["tasks"]
                elif isinstance(body.get("chapters"), list):
                    tasks = body["chapters"]
                elif body.get("url"):
                    tasks = [body]
                else:
                    tasks = []
                added = reader2.enqueue(tasks)
                return self.json({"ok": True, "jobs": added, "status": reader2.status()})
            if path == "/api/offline/bulk-enqueue":
                tasks = body.get("tasks") if isinstance(body.get("tasks"), list) else body.get("chapters")
                if not isinstance(tasks, list):
                    return self.json({"ok": False, "error": "批量离线需要 tasks 数组"}, 400)
                result = reader2.bulk_enqueue(tasks)
                return self.json({"ok": True, **result, "status": reader2.status()})
            if path == "/api/offline/bulk-series":
                # alpha.7：按作品批量入队（多章/多作品），章节条目可继承作品默认值；
                # 非法条目进 skipped 明细，不影响其它章节入队。
                work = body.get("work") if isinstance(body.get("work"), dict) else {}
                chapters = body.get("chapters") if isinstance(body.get("chapters"), list) else body.get("tasks")
                if not isinstance(chapters, list) or not chapters:
                    return self.json({"ok": False, "error": "批量离线需要 chapters 数组"}, 400)
                if len(chapters) > 200:
                    return self.json({"ok": False, "error": "一次最多批量 200 个章节"}, 400)
                tasks, skipped = [], []
                for index, raw in enumerate(chapters):
                    if not isinstance(raw, dict):
                        skipped.append({"index": index, "reason": "任务格式错误"})
                        continue
                    provider = str(raw.get("source") or raw.get("provider")
                                   or work.get("provider") or work.get("source") or "").strip()
                    url = str(raw.get("url") or "").strip()
                    if not provider or not url.startswith(("http://", "https://")):
                        skipped.append({"index": index, "reason": "缺少来源或链接"})
                        continue
                    tasks.append({
                        "source": provider, "url": url,
                        "title": str(raw.get("title") or work.get("title") or "")[:200],
                        "series": str(raw.get("series") or work.get("series")
                                       or work.get("title") or "")[:200],
                        "wifi_only": bool(raw.get("wifi_only", work.get("wifi_only", False))),
                        "priority": raw.get("priority", work.get("priority", "normal"))})
                if not tasks:
                    return self.json({"ok": False, "error": "没有可入队的章节",
                                      "skipped": skipped}, 400)
                result = reader2.bulk_enqueue(tasks)
                return self.json({"ok": True, **result, "skipped": skipped,
                                  "status": reader2.status()})
            if path == "/api/offline/text-checkpoint":
                if body.get("drop"):
                    return self.json(userdata.drop_text_checkpoint(str(body.get("key") or "")))
                result = userdata.record_text_checkpoint(
                    str(body.get("provider") or body.get("source") or ""),
                    str(body.get("url") or ""),
                    body.get("paragraph", 0), body.get("paragraph_count", 0),
                    str(body.get("text_hash") or ""),
                    str(body.get("title") or ""), str(body.get("series") or ""))
                return self.json({**result, "status": reader2.status()})
            if path == "/api/offline/checkpoints/clear-finished":
                result = userdata.clear_finished_checkpoints()
                return self.json({**result, "status": reader2.status()})
            if path == "/api/offline/pause":
                result = reader2.pause()
                return self.json({**result, "status": reader2.status()})
            if path == "/api/offline/resume":
                result = reader2.resume()
                return self.json({**result, "status": reader2.status()})
            if path == "/api/offline/retry-all":
                result = reader2.retry_all()
                return self.json({"ok": True, **result, "status": reader2.status()})
            if path == "/api/offline/cancel":
                ok = reader2.cancel(str(body.get("id") or ""))
                return self.json({"ok": ok, "status": reader2.status()})
            if path == "/api/offline/remove":
                removed = reader2.remove(str(body.get("id") or body.get("key") or ""))
                return self.json({"ok": removed, "status": reader2.status()})
            if path == "/api/offline/retry":
                job = reader2.retry(str(body.get("id") or body.get("key") or ""))
                return self.json({"ok": bool(job), "job": job, "status": reader2.status()})
            if path == "/api/offline/remove-many":
                keys = body.get("keys") or body.get("ids") or []
                removed = reader2.remove_many(keys if isinstance(keys, list) else [])
                return self.json({"ok": True, "removed": removed, "status": reader2.status()})
            if path == "/api/offline/delete-job":
                job_id = str(body.get("job_id") or body.get("id") or "")
                if not job_id:
                    return self.json({"ok": False, "error": "删除离线任务需要 job_id"}, 400)
                removed = reader2.delete_job(job_id)
                return self.json({"ok": True, "removed": removed, "status": reader2.status()})
            if path == "/api/offline/network-mode":
                result = reader2.set_network_mode(str(body.get("mode") or ""))
                return self.json({**result, "status": reader2.status()}, 200 if result.get("ok") else 400)
            if path == "/api/offline/remove-series":
                series = str(body.get("series") or body.get("work") or body.get("source") or "")
                removed = reader2.remove_series(series)
                return self.json({"ok": True, "removed": removed, "status": reader2.status()})
            if path == "/api/offline/quota":
                result = reader2.set_quota(body.get("quota_mb") if body.get("quota_mb") is not None else body.get("mb"))
                return self.json({"ok": True, **result, "status": reader2.status()})
            if path == "/api/offline/clear":
                cleared = reader2.clear()
                return self.json({"ok": True, "removed": cleared, "status": reader2.status()})
            return self.json({"error": "页面不存在"}, 404)
        except ValueError as exc:
            return self.json({"error": str(exc)}, 400)
        except Exception:  # noqa: BLE001
            return self.json({"error": "离线操作失败，请重试"}, 500)

    def reader_notes_action(self):
        """3.11.0 小说批注/高亮/书签：增删改查。"""
        body = self.read_json_body(200_000)
        if not isinstance(body, dict):
            return self.json({"error": "请求格式错误"}, 400)
        chapter_id = str(body.get("chapter_id") or body.get("id") or "")
        action = str(body.get("action") or "add")
        try:
            if action == "add":
                row = reader2.add_note(chapter_id, body)
                return self.json({"ok": True, "item": row, "items": reader2.notes_list(chapter_id)})
            if action == "update":
                row = reader2.update_note(chapter_id, str(body.get("note_id") or ""), body)
                if not row:
                    return self.json({"error": "批注不存在"}, 404)
                return self.json({"ok": True, "item": row, "items": reader2.notes_list(chapter_id)})
            if action in {"delete", "remove"}:
                ok = reader2.delete_note(chapter_id, str(body.get("note_id") or ""))
                if not ok:
                    return self.json({"error": "批注不存在"}, 404)
                return self.json({"ok": True, "items": reader2.notes_list(chapter_id)})
            if action == "list":
                return self.json({"ok": True, "items": reader2.notes_list(chapter_id)})
            return self.json({"error": "未知操作"}, 400)
        except ValueError as exc:
            return self.json({"error": str(exc)}, 400)

    def translate_models(self):
        """端侧翻译：预下载离线语言包。"""
        try:
            import ondevice_translation as ondevice  # noqa: PLC0415
        except ImportError:
            return self.json({"ok": False, "error": "端侧翻译模块没打包进来"}, 200)
        if not ondevice.available():
            return self.json({"ok": False, "error": "端侧翻译只在手机 App 里可用"}, 200)
        self.connection.settimeout(600)
        return self.json(ondevice.download_models())

    def translate_prefetch(self):
        """预翻译：把整话/接下来的页提前翻好写进缓存。"""
        body = self.read_json_body(8192)
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            return self.json({"error": "预翻译请求格式无效"}, 400)
        key = body["id"]
        language = body.get("language", "ja")
        if language not in ("ja", "en", "ko", "auto"):
            language = "ja"
        source, url = str(body.get("source", "")), str(body.get("url", ""))
        pages = body.get("pages")
        if not isinstance(pages, list):
            start = self._arg_int(body, "from", 0, 0, 10 ** 6)
            stop = self._arg_int(body, "to", start + 6, 0, 10 ** 6)
            pages = list(range(max(0, start), min(stop, start + 60)))
        try:
            state = t.prefetch_pages(key, pages, source=source, url=url, language=language)
        except (ValueError, TypeError) as exc:
            return self.json({"error": f"预翻译启动失败：{exc}"}, 400)
        return self.json({"ok": True, **state})

    def save_progress(self):
        body = self.read_json_body()
        if not isinstance(body, dict):
            return self.json({"error": "进度格式无效"}, 400)
        try:
            result = userdata.record_progress(
                str(body.get("provider", "")), str(body.get("url", "")),
                body.get("page", 0), body.get("count", 0),
                title=str(body.get("title", "")), series=str(body.get("series", "")),
                series_url=str(body.get("series_url", "")), chapter_id=str(body.get("id", "")),
                seconds=body.get("seconds", 0))
        except (ValueError, TypeError) as exc:
            return self.json({"error": f"进度保存失败：{exc}"}, 400)
        return self.json(result)

    def merge(self, args):
        """跨源聚合：把同一部作品在不同来源的可读章节拼成完整目录。"""
        import merge  # noqa: PLC0415
        title = args.get("title", "").strip()
        if not 1 <= len(title) <= 120:
            return self.json({"error": "请提供作品名"}, 400)
        try:
            self.json(merge.build(title, sources=args.get("sources", "")))
        except (p.SourceError, OSError, ValueError) as exc:
            self.json({"error": str(exc) or "聚合失败"}, 422)

    def discover(self, body):
        """自助接入节点：把用户填的域名跑一遍四关探测。"""
        if not isinstance(body, dict):
            return self.json({"ok": False, "stage": "input", "message": "请求格式无效"}, 400)
        try:
            result = discover_source(str(body.get("host") or ""))
        except (p.SourceError, OSError, ValueError) as exc:
            return self.json({"ok": False, "stage": "error", "message": str(exc)[:160]}, 200)
        self.json(result, 200 if result.get("ok") else 200)

    def settings(self, args, body):
        """个人设置：GET 读、POST 存；顺带把翻译后端的连通性探一次。

        对外响应一律走 ``prefs.public_view``：translate 密钥脱敏为 set 标志 + 掩码，
        不回吐明文 api_key；保存时缺省/掩码/空占位保留原密钥，显式清除走 null 或
        clear_api_key 标志。
        """
        if self.command == "POST":
            if not isinstance(body, dict):
                return self.json({"error": "设置格式无效"}, 400)
            previous = set(prefs.load()["search"].get("preferred") or [])
            try:
                prefs.save(body)
            except (ValueError, OSError) as exc:
                return self.json({"error": f"保存失败：{exc}"}, 400)
            if set(prefs.load()["search"].get("preferred") or []) != previous:
                invalidate_recommend(all_sources=True)
            # 保存成功立即返回；旧后端状态作废，健康探测由后台单飞线程刷新，不阻塞响应。
            self._invalidate_translate_state()
            return self.json({"ok": True, "settings": prefs.public_view(),
                               "translate": self._cached_translate_state(background=True)})
        current = prefs.public_view()
        if args.get("probe") != "0":
            state = self._cached_translate_state(background=True)
            current = {**current, "translate": {**current["translate"], "state": state}}
        return self.json(current)

    def bridge_probe(self, args):
        """本机桥探针：仅固定提取器（title_text/links/images），默认登记白名单，
        另允许 PROBE_FIXED_HOSTS 内两个固定 SPA 候选；不接受任意 JS，异常不崩溃。
        返回结构化信封 ok/status/title/text_len/snippet/links/images/reason/url。
        """
        url = str(args.get("url") or "").strip()
        extractor = str(args.get("extractor") or "title_text").strip()
        empty = {"ok": False, "status": "blocked", "url": url, "title": "",
                 "text_len": 0, "snippet": "", "links": [], "images": [], "reason": ""}
        try:
            if not webview_bridge.available():
                empty["reason"] = "本机无 Android WebView 桥（桌面/无 Java 环境）"
                return self.json(empty)
            if extractor == "diagnostics":
                # 只读当前桥接视图快照：readyState/href/title/正文/拦截资源/错误，不接受任意 JS。
                return self.json(webview_bridge.diagnostics())
            result = webview_bridge.fetch_fixed(url, extractor, extra_hosts=PROBE_FIXED_HOSTS)
            return self.json(result)
        except Exception as exc:  # noqa: BLE001
            empty["reason"] = f"{type(exc).__name__}: {exc}"
            return self.json(empty)

    def translate_state(self):
        """给设置页显示用：连得上吗、模型在不在；附带模型目录与已安装探测。"""
        try:
            catalog = t.vision_model_catalog()
        except Exception as exc:  # noqa: BLE001
            catalog = {"provider": "", "models": [], "installed": [], "configured": "",
                        "default": "", "probe_error": f"{type(exc).__name__}: {exc}"}
        try:
            models = t.model_status()
        except t.Unavailable as exc:
            return {"ok": False, "message": str(exc), "host": prefs.translate_host(), "catalog": catalog}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}", "host": prefs.translate_host(), "catalog": catalog}
        return {"ok": True, "message": "翻译服务可用", "host": prefs.translate_host(), "models": models, "catalog": catalog}

    def _refresh_state_background(self):
        """后台单飞探测：结果写回缓存；异常不影响前台响应，busy 标志务必复位。"""
        with _STATE_LOCK:
            if _STATE_CACHE["busy"]:
                return
            _STATE_CACHE["busy"] = True
        try:
            state = self.translate_state()
            with _STATE_LOCK:
                _STATE_CACHE["state"] = state
                _STATE_CACHE["at"] = time.monotonic()
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _STATE_LOCK:
                _STATE_CACHE["busy"] = False

    def _cached_translate_state(self, background=True):
        """返回缓存的翻译后端状态；过期/缺失时后台刷新，不阻塞当前响应。

        - 缓存有效：直接返回；
        - 缓存失效且无在途探测：起一个 daemon 线程单飞刷新；
        - ``background=False`` 且缓存为空：才同步探一次（保留兼容路径）。
        """
        with _STATE_LOCK:
            state = _STATE_CACHE["state"]
            fresh = state is not None and time.monotonic() - _STATE_CACHE["at"] < _STATE_TTL
            busy = _STATE_CACHE["busy"]
        if state is None and not background:
            return self.translate_state()
        if not fresh and not busy:
            threading.Thread(target=self._refresh_state_background, daemon=True).start()
        return state if state is not None else _state_pending()

    def _invalidate_translate_state(self):
        """设置保存后清掉旧后端状态，避免过期 host/provider 对应的探测结果残留。"""
        with _STATE_LOCK:
            _STATE_CACHE["state"] = None
            _STATE_CACHE["at"] = 0.0

    def translate(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 4096:
                return self.json({"error": "翻译请求格式无效"}, 400)
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict) or type(args.get("page")) is not int:
                raise ValueError("invalid page")
            source, url = args.get("source", ""), args.get("url", "")
            if not isinstance(source, str) or not isinstance(url, str) or not isinstance(args.get("id"), str):
                raise ValueError("invalid chapter")
            language = args.get("language", "ja")
            if language not in ("ja", "en", "ko", "auto"):
                raise ValueError("invalid language")
            result = t.translate(args["id"], args["page"], args.get("region"),
                                 refresh=args.get("refresh") is True, source=source, url=url,
                                 language=language)
            return self.json(result)
        except (ValueError, TypeError, KeyError):
            return self.json({"error": "翻译请求格式无效", "kind": "invalid_request"}, 400)
        except t.Unavailable as exc:
            return self.json({"error": str(exc), "kind": "unavailable"}, 503)
        except t.QueueFull as exc:
            return self.json({"error": str(exc), "kind": "busy"}, 429)
        except t.InvalidTranslation as exc:
            return self.json({"error": str(exc), "kind": "invalid"}, 422)
        except (p.SourceError, OSError) as exc:
            return self.json({"error": str(exc), "kind": "upstream"}, 422)

    def chapter(self, args):
        source, target = args.get("source", ""), html.unescape(args.get("url", ""))
        if not source:
            source = next((key for key in webbridge.HOMES
                           if wpsites.is_chapter(target) and urlsplit(target).netloc.lower() == webbridge.HOMES[key].get("host")), "")
        if source and target:
            try:
                offline_item = reader2.chapter(source, target)
            except Exception:  # noqa: BLE001
                offline_item = None
            if offline_item:
                return self.json(clean_manifest(offline_item, target))
        if source and webbridge.is_extra(source):
            try:
                item = webbridge.open_chapter(source, target)
                # 3.9.38：小说站的章节页里只有「上一章/目录/下一章」这几个链接，
                # 桥接规则会把它们当成子章节返回，阅读器于是显示空目录、点开报错。
                # 这种情况改用通用阅读器直接抓正文。
                if nav_only_chapters(item):
                    alternative = generic_chapter_alt(source, target)
                    if alternative:
                        item = alternative
                return self.json(clean_manifest(item, target))
            except (p.SourceError, OSError, ValueError) as exc:
                if generic_reader.supports(source):
                    try:
                        return self.json(clean_manifest(open_manifest(source, target), target))
                    except (p.SourceError, OSError, ValueError):
                        pass
                return self.json({"error": str(exc) or "扩展来源章节读取失败"}, 422)
            except Exception:  # noqa: BLE001
                if generic_reader.supports(source):
                    try:
                        return self.json(clean_manifest(open_manifest(source, target), target))
                    except (p.SourceError, OSError, ValueError):
                        pass
                return self.json({"error": "扩展来源章节读取异常，请重试或换源"}, 502)
        if not source:
            source = next((key for key in r.CHAPTER_RULES if r.valid_chapter(key, target)
                           or (key in r.WORK_READERS and allowed_work(key, target))), "")
        adapter = SOURCE_ADAPTERS.get(source)
        if adapter is not None and callable(getattr(adapter, "chapter", None)):
            try:
                item = adapter.chapter(target)
                if not isinstance(item, dict):
                    raise p.SourceError("适配器章节格式异常")
                return self.json(clean_manifest(r.cache_adapter_manifest(source, target, item), target))
            except (p.SourceError, OSError, ValueError, TypeError) as exc:
                return self.json({"error": str(exc) or "来源包章节读取失败"}, 422)
        try:
            item = clean_manifest(open_manifest(source, target), target)
        except p.SourceError as exc:
            return self.json({"error": str(exc)}, 422)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            return self.json({"error": f"来源章节格式变化（{type(exc).__name__}）"}, 502)
        except Exception:  # noqa: BLE001
            return self.json({"error": "章节读取异常，请重试或换源"}, 502)
        self.json(item)

    def reader_image(self, args):
        # 3.11.0：离线包优先，断网时也能翻已下载章节的图页。
        try:
            offline_media = reader2.image(args.get("id", ""), int(args.get("page", "")))
        except (ValueError, TypeError):
            offline_media = None
        if offline_media:
            media, content = offline_media
            self.send_content_headers(media, len(content), cache="private, max-age=3600")
            self.write_media(content)
            return
        # 3.9.24：图页遇到超时/连接重置/5xx 这类瞬时故障时服务端再取一次，
        # 之前一次抖动就直接 502，表现成“每页都加载错误”。
        def fetch():
            img_source = args.get("source", "")
            if spa_sources.supports(img_source):
                return spa_sources.image(img_source, args.get("id", ""),
                                         int(args.get("page", "")))
            if webbridge.is_extra(img_source):
                return webbridge.image(args.get("id", ""), int(args.get("page", "")),
                                       source=img_source, url=args.get("url", ""))
            return r.image(args.get("id", ""), int(args.get("page", "")),
                           source=img_source, url=args.get("url", ""))

        try:
            try:
                media, content = fetch()
            except Exception as first:  # noqa: BLE001
                if not _is_transient_error(first):
                    raise
                media, content = fetch()
        except (p.SourceError, ValueError) as exc:
            return self.json({"error": str(exc)}, 422)
        except Exception:  # noqa: BLE001
            return self.json({"error": "图页读取异常（网络或格式），请重试或换源"}, 502)
        # 3.9.32：浏览器渲染类来源（webbridge）不经过 reading.image 的过滤，
        # 抓到的常常是站方横幅或缩略图。先按普通阅读器再取一次（它会自动跳过广告页），
        # 还是不行才报错，让用户换源，绝不放广告当正文。
        if p.looks_like_banner(content) or p.looks_like_thumbnail(content):
            try:
                media, content = r.image(args.get("id", ""), int(args.get("page", "")),
                                        source=args.get("source", ""), url=args.get("url", ""))
            except Exception:  # noqa: BLE001
                if p.looks_like_banner(content):
                    return self.json({"error": "这一页只有站方广告图，请换源"}, 422)
                return self.json({"error": "原站只返回了缩略图，这一话需要浏览器渲染才能读"}, 422)
        self.send_content_headers(media, len(content), cache="private, max-age=300")
        self.write_media(content)
        # 加速：把接下来两页提前取进缓存（仅阅读器请求，保存走 r.image 不经过这里）
        try:
            key, page = args.get("id", ""), int(args.get("page", ""))
            if key and args.get("prefetch") != "0":
                r.prefetch_images(key, [page + 1, page + 2], source=args.get("source", ""), url=args.get("url", ""))
        except (ValueError, TypeError):
            pass

    def archive(self, args):
        try:
            key = args.get("id", "")
            item = r.archived(key)
            if not item:
                return self.json({"error": "请先保存章节"}, 404)
            stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", " - ".join(filter(None, (item["series"], item["title"]))))[:100].strip(". ") or "mangjuan"
            download = ".txt" if item["mode"] == "text" else ".cbz"
            content_type = "text/plain; charset=utf-8" if download == ".txt" else "application/vnd.comicbook+zip"
            file = r.archive_path(key)
            with file.open("rb") as stream:
                body = item["text"].encode("utf-8") if download == ".txt" else None
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body) if body is not None else file.stat().st_size))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(stem + download, safe='')}")
                self.end_headers()
                if body is not None:
                    self.write_media(body)
                else:
                    try:
                        shutil.copyfileobj(stream, self.wfile)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
        except (OSError, p.SourceError):
            return self.json({"error": "本地章节文件无法打开"}, 404)

    def write_media(self, content):
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def network_sources(self):
        """批量体检：当前出口下每个来源的主页是否连得通，并给出地区节点建议。"""
        targets = [(name, link, key, lang)
                   for key, (name, lang, _lookup, link) in SOURCES.items()
                   if link and link.startswith("http") and key not in CANDIDATE_SOURCES]

        def check(row):
            result = network.test(row[0], row[1], timeout=9)
            result["source"] = row[2]
            result["regions"] = network.source_region_hint(row[2], row[1], row[3])
            return result

        results = list(NETWORK.map(check, targets[:90]))
        results.sort(key=lambda row: (not row["ok"], row["ms"]))
        groups = {}
        for row in results:
            for code in row["regions"].get("regions", []):
                groups.setdefault(code, []).append(row["name"])
        self.json({"via": network.resolve() or "直连", "tested": len(results),
                   "ok": sum(1 for row in results if row["ok"]), "results": results,
                   "recommendations": [
                       {"region": code, "label": network.REGION_NAMES.get(code, code),
                        "hint": network.REGION_HINTS.get(code, code + "节点"),
                        "sites": names}
                       for code, names in groups.items()
                   ]})

    def cover_lookup(self, args):
        """搜索卡缺封面时，按作品页补 OG/主图；只返回地址，图片仍走 /api/image。"""
        raw = (args.get("url") or "").strip()
        parts = urlsplit(raw)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return self.json({"url": "", "error": "作品地址无效"}, 400)
        host = parts.hostname or ""
        if any(token in host for token in ("127.0.0.1", "localhost", "0.0.0.0")):
            return self.json({"url": "", "error": "不允许读取本机地址"}, 400)
        try:
            self.json({"url": p.cover_from_page(raw), "source": parts.netloc})
        except Exception as exc:  # noqa: BLE001
            self.json({"url": "", "error": type(exc).__name__}, 200)

    def cover_image(self, args):
        """封面/插图代理：绕开原站防盗链、证书和 DNS 问题，统一由本机网络出口取图。"""
        raw = (args.get("url") or "").strip()
        parts = urlsplit(raw)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return self.json({"error": "图片地址无效"}, 400)
        host = parts.netloc.lower()
        if any(token in host for token in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]")):
            return self.json({"error": "不允许代理本机地址"}, 400)
        with IMAGE_LOCK:
            cached = IMAGE_CACHE.get(raw)
        if cached is None:
            referer = parts.scheme + "://" + parts.netloc + "/"
            if (parts.hostname or "").lower() in comick.IMAGE_HOSTS:
                referer = comick.BASE + "/"
            try:
                response = p.fetch(raw, timeout=(4, 10), max_bytes=8_000_000,
                                   referer=referer,
                                   allow_cross_site=True)
            except Exception as exc:  # noqa: BLE001
                return self.json({"error": f"封面获取失败（{type(exc).__name__}）"}, 502)
            ctype = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            body = response.content
            if not ctype.startswith("image/") or len(body) < 200:
                sniffed = webbridge._sniff_image(body)
                if sniffed:
                    ctype = sniffed
                else:
                    return self.json({"error": "原站返回的不是图片"}, 502)
            if len(body) > 2_000_000:
                return self.json({"error": "封面过大"}, 502)
            cached = (ctype, body)
            with IMAGE_LOCK:
                if len(IMAGE_CACHE) >= 300:
                    IMAGE_CACHE.pop(next(iter(IMAGE_CACHE)))
                IMAGE_CACHE[raw] = cached
        ctype, body = cached
        self.send_content_headers(ctype, len(body), cache="public, max-age=86400")
        self.wfile.write(body)

    def image(self, args):
        """图页与封面共用一个入口：带 id 的是阅读器图页，带 url 的才是封面代理。"""
        if args.get("id"):
            return self.reader_image(args)
        return self.cover_image(args)

    def fallback(self, args):
        """章节打不开时，给同一部作品找一个真实可读的其他来源。

        只收 reader=true 的结果，且排除当前来源；最多 8 条，预算 9 秒。
        这不是“全源搜索”页，失败时给用户一个能继续读的出口即可。
        """
        title = args.get("title", "").strip()
        exclude = args.get("source", "").strip()
        if not 1 <= len(title) <= 120 or not normalize(title):
            return self.json({"error": "缺少作品名"}, 400)
        items, seen = [], set()
        started = time.monotonic()
        try:
            for event in stream_search(title, False, turbo=True, epoch=None):
                if event.get("type") != "source":
                    continue
                for row in event.get("items") or []:
                    source = row.get("source") or ""
                    if source == exclude or source in seen or not row.get("reader"):
                        continue
                    if not row.get("url") or not row.get("title"):
                        continue
                    seen.add(source)
                    items.append({
                        "source": source,
                        "source_name": (SOURCES.get(source) or (source, "", None, ""))[0],
                        "title": row.get("title"),
                        "url": row.get("url"),
                        "cover": row.get("cover") or "",
                        "lang": row.get("lang") or "",
                        "kind": row.get("kind") or "comic",
                    })
                    if len(items) >= 8:
                        break
                if len(items) >= 8 or time.monotonic() - started > 9:
                    break
        except Exception:  # noqa: BLE001
            pass
        self.json({"query": title, "items": items})

    def search(self, args):
        query = args.get("q", "").strip()
        source = args.get("source", "")
        if not 1 <= len(query) <= 120 or not normalize(query) or (source and source not in SOURCES):
            return self.json({"error": "请输入 1 至 120 个字符的书名"}, 400)
        userdata.record_search(query)
        self.send_content_headers("application/x-ndjson; charset=utf-8")
        epoch = begin_search()
        try:
            for event in stream_search(query, args.get("catalog") == "1", source,
                                       args.get("verify") == "1", wide=args.get("wide", "1") == "1",
                                       turbo=args.get("turbo") == "1", epoch=epoch,
                                       preferred_only=args.get("preferred") == "1"):
                self.wfile.write(json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def read_link(self, args):
        source, work = args.get("source", ""), args.get("url", "")
        if not allowed_work(source, work):
            return self.json({"error": "阅读链接无效"}, 400)
        try:
            target = reading_link(source, work, int(time.time() // 900))
            status = "chapter" if target != work and not target.endswith("/MainIndex/") else "work"
        except (p.SourceError, ValueError, KeyError):
            target, status = work, "work"
        if args.get("inspect") == "1":
            return self.json({"target": target, "access": status})
        self.send_response(302)
        self.send_header("Location", quote(target, safe=":/?#[]@!$&'()*+,;=%"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", "0")
        self.end_headers()


def _storage_sources():
    """构造内容中枢 sources 表所需的来源清单（内置 + 目录），携带当前启停状态。"""
    sources = [{"id": key, "name": meta[0], "lang": meta[1], "home": meta[3] if len(meta) > 3 else "",
                "enabled": key not in DISABLED_SOURCES}
               for key, meta in list(SOURCES.items()) if isinstance(meta, (list, tuple)) and len(meta) >= 2]
    sources.extend({"id": key, "name": row.get("name") or key, "lang": row.get("lang") or "multi",
                    "home": row.get("home") or "", "directory": True,
                    "enabled": key not in DISABLED_SOURCES}
                   for key, row in SOURCE_DIRECTORY.items())
    return sources


def _sync_storage_source(key, enabled=True, *, deleted=False):
    """来源启停/删除时同步内容中枢镜像（JSON 模式也落盘），失败不阻断来源操作本身。"""
    try:
        meta = SOURCES.get(key)
        row = {"id": key, "enabled": bool(enabled)}
        if isinstance(meta, (list, tuple)) and len(meta) >= 2:
            row.update({"name": meta[0], "lang": meta[1], "home": meta[3] if len(meta) > 3 else ""})
        elif key in SOURCE_DIRECTORY:
            item = SOURCE_DIRECTORY[key]
            row.update({"name": item.get("name") or key, "lang": item.get("lang") or "multi",
                        "home": item.get("home") or ""})
        if deleted:
            row["deleted"] = True
        storage._apply_sources([row])
    except Exception:  # noqa: BLE001
        pass


class MangjuanHTTPServer(ThreadingHTTPServer):
    """默认 backlog=5 在并发页面加载/图片代理突发时会触发连接拒绝，扩大并开启地址复用。"""
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser(description="本地漫画与轻小说聚合搜索")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="在默认浏览器中打开")
    args = parser.parse_args()
    load_index()
    try:
        storage.ensure_enabled(sources=_storage_sources())
    except Exception as exc:  # noqa: BLE001 默认启用失败不得阻断服务启动，旧 JSON 模式仍可用
        print(f"storage ensure_enabled failed: {type(exc).__name__}: {exc}", flush=True)
    account.start_auto_sync()
    # 后台预热书名纠错池，避免第一次中文搜索额外卡 5–8 秒。
    threading.Thread(target=fuzzy_title_pool, name="title-pool-warmup", daemon=True).start()
    # 每次启动刷新一次标签推荐；先读磁盘缓存，不会卡首页。
    threading.Thread(target=discovery.warm_recommendations, name="recommend-warmup", daemon=True).start()
    with MangjuanHTTPServer((os.environ.get("MJ_HOST", "0.0.0.0"), args.port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"漫画与轻小说聚合搜索 · {url}", flush=True)
        if args.open:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
