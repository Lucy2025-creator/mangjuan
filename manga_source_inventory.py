"""Build a source inventory from published extension metadata and local evidence."""

import argparse
import ipaddress
import json
import re
import socket
import tarfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from lxml import html

import providers as p


ROOT = Path(__file__).resolve().parent
KEIYOUSHI = "https://raw.githubusercontent.com/keiyoushi/extensions/repo/index.json"
KOTATSU = "https://codeload.github.com/KotatsuApp/kotatsu-parsers/tar.gz/refs/heads/master"
RAW_GITHUB = "https://raw.githubusercontent.com"
SUPPLEMENTAL = {
    "Hyperion Mihon": ("HyperionHXH/Mihon-Extensions", "main/repo/index.json", "mihon", ""),
    "Bilalmesk Mihon": ("Bilalmesk/mihon-extensions", "repo/index.min.json", "tachiyomi", ""),
    "Paperback 中文": ("BFG7274/paperback-extensions-cn", "gh-pages/master/versioning.json", "paperback", "zh"),
    "Paperback Nouun": ("nouun/paperback-extensions", "gh-pages/master/versioning.json", "paperback", ""),
    "Paperback Ivan": ("Ivanmatthew/ivans-paperback-extensions", "gh-pages/paperback-0.8/versioning.json", "paperback", ""),
    "Aidoku Community": ("Aidoku-Community/sources", "gh-pages/index.min.json", "aidoku", ""),
}
REFERENCES = {
    "Keiyoushi": "https://github.com/keiyoushi/extensions",
    "Kotatsu": "https://github.com/KotatsuApp/kotatsu-parsers",
    **{name: f"https://github.com/{spec[0]}" for name, spec in SUPPLEMENTAL.items()},
}
PUBLISHERS = (
    ("MANGA Plus", "https://mangaplus.shueisha.co.jp/", "multi"),
    ("VIZ / Shonen Jump", "https://www.viz.com/shonenjump", "en"),
    ("K MANGA", "https://kmanga.kodansha.com/", "en"),
    ("Kadokawa / BOOK☆WALKER", "https://bookwalker.jp/", "ja"),
    ("BOOK☆WALKER Global", "https://global.bookwalker.jp/", "en"),
    ("MANGA UP! Global", "https://global.manga-up.com/", "en"),
    ("Comikey", "https://comikey.com/", "en"),
    ("Azuki", "https://www.azuki.co/", "en"),
    ("Manga Planet", "https://mangaplanet.com/", "en"),
    ("Manga Mirai", "https://mangamirai.com/", "en"),
    ("MangaPlaza", "https://mangaplaza.com/", "en"),
    ("Manga Hot", "https://mangahot.jp/", "ja"),
    ("ebookjapan", "https://ebookjapan.yahoo.co.jp/", "ja"),
    ("Renta!", "https://renta.papy.co.jp/", "ja"),
    ("Renta! Global", "https://www.ebookrenta.com/", "en"),
    ("めちゃコミック", "https://mechacomic.jp/", "ja"),
    ("まんが王国", "https://comic.k-manga.jp/", "ja"),
    ("INKR", "https://comics.inkr.com/", "en"),
    ("Tappytoon", "https://www.tappytoon.com/", "multi"),
    ("Lezhin", "https://www.lezhinus.com/", "en"),
    ("Lezhin Comics", "https://www.lezhin.com/ko", "ko"),
    ("Toomics", "https://toomics.com/en", "multi"),
    ("Bomtoon", "https://www.bomtoon.com/", "ko"),
    ("Manta", "https://manta.net/", "multi"),
    ("Piccoma", "https://piccoma.com/web/", "ja"),
    ("LINEマンガ", "https://manga.line.me/", "ja"),
    ("コミックシーモア", "https://www.cmoa.jp/", "ja"),
    ("マンガワン", "https://manga-one.com/", "ja"),
    ("マガジンポケット", "https://pocket.shonenmagazine.com/", "ja"),
    ("マンガPark", "https://manga-park.com/", "ja"),
    ("マンガMee", "https://manga-mee.jp/", "ja"),
    ("りぼん", "https://ribon.shueisha.co.jp/", "ja"),
    ("別冊マーガレット", "https://betsuma.shueisha.co.jp/", "ja"),
    ("となりのヤングジャンプ", "https://tonarinoyj.jp/", "ja"),
    ("ヤンマガWeb", "https://yanmaga.jp/", "ja"),
    ("ガンガンコミックス", "https://magazine.jp.square-enix.com/", "ja"),
    ("COMIC FUZ", "https://comic-fuz.com/", "ja"),
    ("COMICポラリス", "https://comic-polaris.jp/", "ja"),
    ("コミックブリーゼ", "https://www.comic-brise.com/", "ja"),
    ("COMICリュエル＆COMICジャルダン", "https://comic.j-n.co.jp/", "ja"),
    ("Ruelle / Jardin", "https://j-nbooks.jp/comic/", "ja"),
    ("pixivコミック", "https://comic.pixiv.net/", "ja"),
    ("Champion Cross", "https://championcross.jp/", "ja"),
    ("ふらっとヒーローズ", "https://viewer.heros-web.com/", "ja"),
    ("Kakao Webtoon", "https://webtoon.kakao.com/", "ko"),
    ("Ridibooks", "https://ridibooks.com/", "ko"),
    ("東立電子書城", "https://ebook.tongli.com.tw/", "hant"),
    ("東立出版", "https://www.tongli.com.tw/", "hant"),
    ("台灣角川", "https://www.kadokawa.com.tw/", "hant"),
    ("台灣 BOOK☆WALKER", "https://www.bookwalker.com.tw/", "hant"),
    ("CCC 追漫台", "https://www.creative-comic.tw/", "hant"),
    ("Readmoo 讀墨", "https://readmoo.com/", "hant"),
    ("Kobo 漫畫", "https://www.kobo.com/tw/zh/ebooks/comics-graphic-novels", "multi"),
    ("快看漫画", "https://www.kuaikanmanhua.com/", "zh"),
    ("哔哩哔哩漫画", "https://manga.bilibili.com/", "zh"),
    ("泰拉记事社", "https://comic.hypergryph.com/", "zh"),
    ("崩坏3 官方漫画", "https://comic.bh3.com/", "zh"),
    ("原神官方漫画", "https://genshin.hoyoverse.com/zh-tw/manga", "hant"),
    ("Digital Comic Museum", "https://digitalcomicmuseum.com/", "en"),
    ("Comic Book Plus", "https://comicbookplus.com/", "en"),
)
REQUESTED = (
    ("图库漫画", "", "尚未确认与该名称一致的漫画目录"),
    ("漫蛙AI", "", "manwa.ai 为同名企业 AI 服务，尚未确认漫画站入口；漫蛙漫画另有已接通的网页"),
    ("松子漫画", "", "尚未确认入口"),
    ("CC178漫画", "", "尚未确认入口"),
    ("非麻瓜漫画", "", "尚未确认入口"),
    ("卡拉漫画", "", "尚未确认入口"),
    ("漫画1234", "https://m.wmh1234.com/", "已接入，整话图页抽测通过"),
    ("W漫画", "https://www.wmanhua.com/", "已接入，整话图页抽测通过"),
    ("我爱漫画", "https://www.woimh.com/", "扩展清单有记录，2026-12-09 复测主页仍超时"),
    ("猕猴桃漫画", "", "尚未确认入口"),
    ("顶漫画", "https://www.dingmanhua.com/", "搜索和目录已接入，测试样章的原图服务器超时"),
    ("可漫画", "", "尚未确认入口"),
    ("大魔兔", "", "尚未确认入口"),
    ("漫本", "https://www.manben.com/", "已接入，整话图页抽测通过"),
    ("看漫画", "https://www.kanman.com/", "已接入，整话图页抽测通过"),
    ("嬉皮漫画", "https://m.hipmh.com/", "已接入，整话图页抽测通过"),
    ("动漫啦", "https://www.dongman.la/", "已接入，整部作品抽测通过"),
    ("神漫画", "", "尚未确认漫画入口；2026-12-09 检查 shenmanhua.com 时首页为电影网站"),
    ("爱优漫", "", "候选域名 TLS 校验未通过，尚未确认入口"),
    ("爱飒漫画", "https://www.kaimanhua.com/", "已接入，整话图页抽测通过"),
    ("奇漫画", "", "奇漫屋为近名候选，2026-12-09 检查 qimanwu.com 时主页请求超时"),
    ("啵乐漫画", "", "尚未确认入口；香香腐宅页面为另一品牌"),
)
PROVIDED_URLS = (
    ("再漫画", "https://manhua.zaimanhua.com/"),
    ("动漫屋 DM5", "https://www.dm5.com/search?title=%E6%9E%81%E9%80%9F&language=1"),
    ("极速漫画同名站", "https://jisumanhuaa.com.cn/"),
    ("漫画人", "https://www.manhuaren.com/search/"),
    ("漫蛙漫画候选", "https://manwawanga.com.cn/"),
    ("香香漫画候选", "https://m.xxiangmh.com.cn/"),
    ("漫画台候选", "https://manhuatai.net.cn/"),
    ("看漫画", "https://www.kanman.com/sort/"),
    ("新新漫画候选", "https://www.xin-xmh.com.cn/"),
    ("XX 漫画候选", "https://www.xxcomic.cn/"),
    ("拷贝漫画", "http://www.kaobei.org/tag/26/"),
    ("菠萝包轻小说", "https://book.sfacg.com/"),
    ("国漫站候选", "https://www.gzhanmanh.com.cn/"),
)
OBSERVED = (
    ("包子漫画", "https://www.baozimh.com/", "hant", "本次请求 HTTP 403"),
    ("包子漫画网页", "https://www.webmota.com/", "hant", "公开总目录抽取 180 / 2,319 页，收录 6,478 条。《死靈法師！我即是天災》第 1、2 话跨 12 个原站子页，共 531 张切片逐页解码"),
    ("包子漫画简体", "https://cn.webmota.com/", "zh", "《妖神记》搜索响应 HTTP 200"),
    ("包子漫画站点地图", "https://tw.webmota.com/sitemap_index.xml", "hant", "发现 84 份作品地图，已检查首、末两份返回作品链接"),
    ("包子漫画章节", "https://www.twbzmg.com/", "hant", "作品目录跳转到该域名，章节图页可载入"),
    ("漫画柜", "https://www.manhuagui.com/", "zh", "《废柴风纪委员和迷你裙JK》目录 108 项，第 1、2 话共 44 页均已解码"),
    ("Weeb Central", "https://weebcentral.com/", "en", "本次测试章节与完整目录返回 HTTP 403"),
    ("G社漫画", "https://m.g-mh.org/", "zh", "公开列表 100 页收录 1,668 条记录。章节目录接口返回 HTTP 403"),
    ("CCC 追漫台", "https://www.creative-comic.tw/", "hant", "主页和漫画列表可访问，匿名会话显示找不到相关作品"),
    ("泰拉记事社", "https://comic.hypergryph.com/terra-historicus/", "zh", "泰拉与塔卫二共 28 部官方作品通过章节核验。《火与路》上下篇及《溯始先声：缘起》逐页解码"),
    ("塔卫二记事社", "https://comic.hypergryph.com/talos-ii-historicus/", "zh", ""),
    ("崩坏3 官方漫画", "https://comic.bh3.com/book", "zh", "官方目录 23 部作品通过章节核验。《新春旅行》《双子：起源》《雾都假日》《绀海篇》共 432 页整部通过"),
    ("漫画狗", "https://dogemanga.com/", "zh", "《废柴风纪委员和迷你裙JK》样本列出 107 个目录条目，前两话共 42 页均已解码"),
    ("漫画社", "https://www.311s.com/", "zh", "公开分类目录抽取 93 / 4,608 页，累计收录 2,258 条。《一人之下》列出 800 个目录条目，前两话共 36 页均已解码"),
    ("Comic Earth Star", "https://comic-earthstar.com/", "ja", "已收录 271 条连载、完结和单篇目录，样本章节返回 HTTP 403"),
    ("Comic Gardo", "https://comic-gardo.com/", "ja", "已收录 179 条连载、完结和选集目录，样本章节返回 HTTP 403"),
    ("Awkward Zombie", "https://www.awkwardzombie.com/awkward-zombie/archive", "en", "官网列出 1,009 篇，篇号横跨 1 至 1,077。Edge 实测第 1、2 篇图页解码和篇末续读"),
    ("Dinosaur Comics", "https://www.qwantz.com/archive.php", "en", "从 2003 年起的公开档案列出 4,534 篇。首两篇及末篇已解码，Edge 验证篇末续读"),
    ("カドコミ", "https://comic-walker.com/", "ja", "原站站点地图列出 8,361 个作品链接。漫卷显示公开话、停止公开话和试读，正文在官方播放器打开"),
    ("Tapas", "https://tapas.io/", "en", "已接入作品目录分页和话末续读。《10 Years Later》公开 8 话、17 页已解码。《The Beginning After the End》目录 16 页含 58 话公开、244 话需解锁"),
    ("嗶哩漫畫", "https://www.bilimanga.net/", "hant", "目录 HTTP 200，搜索出现验证页，桌面阅读页要求手机访问"),
    ("拷貝漫畫", "https://www.mangacopy.com/", "hant", "搜索和样本目录可打开，整话图页尚未核验"),
    ("漫畫160", "https://www.mh160mh.com/", "zh", "公开总目录 50 页收录 551 条记录。《杜鹃的婚约》第 1、2 话共 100 页均已解码"),
    ("原神官方漫画", "https://genshin.hoyoverse.com/ja/manga", "ja", "12 个语言版本支持内读。日文版公开目录 17 话、558 页均已解码"),
    ("GANMA!", "https://ganma.jp/web", "ja", "检查首页和八个连载与完结标签的延迟加载书目，合并 565 部。样本五话共 137 页逐页解码"),
    ("NamiComi", "https://namicomi.com/en/", "en", "公共目录 3,302 部，3,155 部漫画接入内读。14 部完结漫画的 19 话、663 页已逐页解码"),
    ("Lackadaisy", "https://lackadaisy.com/archive.php", "en", "官网公开档案 174 个章节入口全部逐页解码，已核对前后话顺序"),
    ("Pepper&Carrot", "https://www.peppercarrot.com/ja/webcomics/peppercarrot.html", "ja", "简中、日文、英文的公开目录各 39 话、363 页，全部逐页解码，支持同语言续读"),
    ("哔哩哔哩漫画", "https://manga.bilibili.com/", "zh", "本次请求 HTTP 412"),
    ("极速漫画同名站", "https://jisumanhuaa.com.cn/", "zh", "本次主页返回宣传内容及站内锚点，未发现网页版作品目录"),
    ("漫蛙漫画同名站", "https://manwawanga.com.cn/", "zh", "本次主页返回宣传内容及站内锚点，未发现网页版作品目录"),
    ("香香漫画候选", "https://m.xxiangmh.com.cn/", "zh", "本次主页返回宣传内容及站内锚点，未发现网页版作品目录"),
    ("漫画台候选", "https://manhuatai.net.cn/", "zh", "本次主页返回应用下载介绍"),
    ("新新漫画候选", "https://www.xin-xmh.com.cn/", "zh", "本次主页返回宣传内容及站内锚点，未发现网页版作品目录"),
    ("XX 漫画候选", "https://www.xxcomic.cn/", "zh", "本次主页返回软件下载介绍"),
    ("国漫站候选", "https://www.gzhanmanh.com.cn/", "zh", "本次主页返回宣传内容及站内锚点，未发现网页版作品目录"),
)


def public_host(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    host = parts.hostname or ""
    if (parts.scheme not in {"http", "https"} or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]+", host)
            or parts.netloc != host or host.endswith((".local", ".localhost", ".internal", ".test", ".invalid", ".example"))):
        return ""
    return host.removeprefix("www.")


def mihon_sources(url):
    data = p.retry_temporary(p.api, url, max_bytes=5_000_000, timeout=(5, 20), redirects=False)
    return [(entry["name"], entry.get("homeUrl", ""), entry.get("language", ""), extension.get("contentWarning", ""))
            for extension in data["extensionList"]["extensions"] for entry in extension.get("sources", [])]


def supplemental_sources(spec):
    repo, path, format_name, language = spec
    url = f"{RAW_GITHUB}/{repo}/{path}"
    if format_name == "mihon":
        return mihon_sources(url)
    data = p.retry_temporary(p.api, url, max_bytes=1_000_000, timeout=(5, 12), redirects=False)
    if format_name == "tachiyomi":
        return [(entry["name"], entry.get("baseUrl", ""), entry.get("lang", ""),
                 "CONTENT_WARNING_NSFW" if extension.get("nsfw") == 1 else "")
                for extension in data for entry in extension.get("sources", ())]
    if format_name == "aidoku":
        return [(entry["name"], entry.get("baseURL", ""), locale,
                 "CONTENT_WARNING_NSFW" if entry.get("contentRating") == 2 else "")
                for entry in data["sources"] for locale in entry.get("languages") or [""]]
    return [(entry["name"], entry.get("websiteBaseURL", ""), language,
             "CONTENT_WARNING_NSFW" if entry.get("contentRating") == "ADULT" else "")
            for entry in data["sources"]]


def kotatsu_sources():
    data = p.retry_temporary(p.fetch, KOTATSU, max_bytes=5_000_000, timeout=(5, 20), redirects=False)
    rows = []
    annotations = 0
    domains_extracted = 0
    domain = r'"([a-zA-Z0-9][a-zA-Z0-9.-]*\.[a-zA-Z][a-zA-Z0-9-]+)"'
    with tarfile.open(fileobj=BytesIO(data.content), mode="r:gz") as archive:
        for member in archive:
            if not (member.isfile() and "/parsers/site/" in member.name and member.name.endswith(".kt")):
                continue
            with archive.extractfile(member) as stream:
                source = stream.read().decode("utf-8")
            metadata = list(re.finditer(
                r'@MangaSourceParser\(\s*"(?P<id>[^"]+)"\s*,\s*"(?P<name>[^"]+)"'
                r'(?:\s*,\s*"(?P<language>[^"]+)")?(?P<options>[^)]*)\)', source))
            for i, item in enumerate(metadata):
                annotations += 1
                definition = source[item.end():metadata[i + 1].start() if i + 1 < len(metadata) else len(source)]
                declared = re.search(r'ConfigKey\.Domain\(\s*(?:defaultValue\s*=\s*)?' + domain, definition)
                if not declared:
                    inherited = rf'MangaParserSource\.{re.escape(item["id"])}\s*,\s*(?:domain\s*=\s*)?'
                    declared = re.search(inherited + domain, definition)
                if not declared:
                    continue
                domains_extracted += 1
                rating = "CONTENT_WARNING_NSFW" if "ContentType.HENTAI" in item["options"] else ""
                rows.append((item["name"], "https://" + declared[1].lower(), item["language"] or "multi", rating))
    return rows, {"annotated": annotations, "domain_extracted": domains_extracted}


def probe(url):
    parts = urlsplit(url)
    try:
        addresses = socket.getaddrinfo(parts.hostname, None, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(address[4][0]).is_global for address in addresses):
            return {"state": "DNS 未返回可直接探测的公网地址"}
        with requests.get(f"{parts.scheme}://{parts.netloc}/", headers={"User-Agent": p.USER_AGENT},
                          timeout=(4, 6), allow_redirects=False, stream=True) as response:
            state = f"HTTP {response.status_code}"
            if response.is_redirect:
                return {"state": state, "redirect": urlsplit(urljoin(url, response.headers["Location"])).hostname or ""}
            if response.ok and "html" in response.headers.get("Content-Type", "").lower():
                sample = next(response.iter_content(131072), b"")
                tree = html.fromstring(sample or b"<html/>")
                return {"state": state, "title": p.value(tree, "//title")[:120]}
            return {"state": state}
    except (requests.RequestException, OSError, ValueError) as exc:
        return {"state": type(exc).__name__}


def build(probe_languages):
    from server import CANDIDATE_SOURCES, SOURCES, load_index, r

    comic_both = {"pixivcomic", "qq", "kanman", "sfcomic", "dex", "nico", "boost", "yawa", "magapoke",
                  "kado", "gangan", "days", "anilist", "kitsu", "updates", "kadokawa"}
    index = load_index()
    summary = json.loads((ROOT / "catalog-audit.summary.json").read_text(encoding="utf-8"))["sources"]
    records = {}

    def add(name, url, language, reference, rating=""):
        domain = public_host(url)
        if not domain:
            return
        row = records.setdefault(domain, {"host": domain, "names": [], "urls": [], "languages": [],
                                          "references": [], "ratings": [], "active": []})
        for key, value in (("names", name), ("urls", url.rstrip("/")), ("languages", language),
                           ("references", reference), ("ratings", rating)):
            if value and value not in row[key]:
                row[key].append(value)
        return row

    upstream_errors = {}
    with ThreadPoolExecutor(max_workers=7) as pool:
        keiyoushi = pool.submit(mihon_sources, KEIYOUSHI)
        kotatsu = pool.submit(kotatsu_sources)
        extra = {name: pool.submit(supplemental_sources, spec) for name, spec in SUPPLEMENTAL.items()}
        kotatsu_rows, kotatsu_stats = kotatsu.result()
        incoming = {"Keiyoushi": keiyoushi.result(), "Kotatsu": kotatsu_rows}
        for name, job in extra.items():
            try:
                incoming[name] = job.result()
            except (p.SourceError, KeyError, TypeError, ValueError) as exc:
                upstream_errors[name] = str(exc)
    for reference, entries in incoming.items():
        for row in entries:
            add(*row[:3], reference, row[3])
    for name, url, language in PUBLISHERS:
        add(name, url, language, "出版及连载平台")
    for name, url, _ in REQUESTED:
        if url:
            add(name, url, "zh", "用户指定")
    for name, url in PROVIDED_URLS:
        add(name, url, "zh", "用户给出的链接")
    for name, url, language, evidence in OBSERVED:
        if (row := add(name, url, language, "本轮网页检查")) and evidence:
            row["observation"] = evidence
    for key, (name, language, _, url) in SOURCES.items():
        if key in CANDIDATE_SOURCES:
            add(name, url, language, "扩展候选")
            continue
        counts = summary.get(key, {})
        titles = sum(row[2] == "comic" for _, row in index.get(key, ()))
        if not (titles or key in comic_both or key in r.GIGA or key in r.CHINESE_COMIC_READERS or key in {"dm5", "jisu"}):
            continue
        record = add(name, url, language, "漫卷")
        if record:
            if not record["active"]:
                canonical = url.rstrip("/")
                record["urls"].remove(canonical)
                record["urls"].insert(0, canonical)
            record["active"].append({"id": key, "name": name, "catalog_records": titles,
                                     "chapters": counts.get("chapter", 0),
                                     "complete": counts.get("complete-series", 0),
                                     "reader": key in r.CHAPTER_RULES and key not in r.GIGA and key not in r.DIRECTORY_ONLY})

    if probe_languages:
        queue = [row for row in records.values()
                 if any(language.split("-")[0] in probe_languages for language in row["languages"])
                and "CONTENT_WARNING_NSFW" not in row["ratings"]]
        with ThreadPoolExecutor(max_workers=12) as pool:
            for row, diagnosis in zip(queue, pool.map(probe, (row["urls"][0] for row in queue)), strict=True):
                row["probe"] = diagnosis
    ordered = sorted(records.values(), key=lambda row: (not row["active"], row["host"]))
    return {"date": datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
            "references": {key: REFERENCES[key] for key in incoming},
            "input_rows": {key: len(rows) for key, rows in incoming.items()}, "upstream_errors": upstream_errors,
            "kotatsu": kotatsu_stats,
            "host_count": len(ordered), "active_hosts": sum(bool(row["active"]) for row in ordered),
            "languages": Counter(language for row in ordered for language in row["languages"]),
            "probed": Counter(row["probe"]["state"] for row in ordered if "probe" in row),
            "requested": [{"name": name, "url": url, "status": status} for name, url, status in REQUESTED],
            "sources": ordered}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", nargs="+", default=[], help="Optional language prefixes for homepage probes")
    args = parser.parse_args()
    inventory = build(set(args.probe))
    output = ROOT / "manga-sources.json"
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(inventory, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({key: inventory[key] for key in ("host_count", "active_hosts", "input_rows", "probed")},
                     ensure_ascii=False))
