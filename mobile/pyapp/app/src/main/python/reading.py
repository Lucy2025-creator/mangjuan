import hashlib
import json
import os
import posixpath
import re
import tempfile
import time

import requests
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Lock
from urllib.parse import quote, unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from lxml import etree
from PIL import Image

import providers as p
import generic_reader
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
import globalcomix
import weebcentral
import flamecomics
import dm5_reader
import chinese_comics as chinese
import webcomics
import comick

GIGA = {
    "jump": ("少年 Jump+", "shonenjumpplus.com", "cdn-ak-img.shonenjumpplus.com"),
    "sunday": ("Sunday Webry", "www.sunday-webry.com", "cdn-img.www.sunday-webry.com"),
    "days": ("Comic DAYS", "comic-days.com", "cdn-img.comic-days.com"),
    "tonari": ("隔壁的 Young Jump", "tonarinoyj.jp", "cdn-img.tonarinoyj.jp"),
    "zenon": ("Zenon Plus", "comic-zenon.com", "cdn-img.comic-zenon.com"),
    "kurage": ("Kurage Bunch", "kuragebunch.com", "cdn-img.kuragebunch.com"),
    "trail": ("Comic Trail", "comic-trail.com", "cdn-img.comic-trail.com"),
    "action": ("Web Action", "comic-action.com", "cdn-img.comic-action.com"),
    "magcomi": ("MAGCOMI", "magcomi.com", "cdn-img.magcomi.com"),
    "gardo": ("Comic Gardo", "comic-gardo.com", "cdn-img.comic-gardo.com"),
    "earthstar": ("Comic Earth Star", "comic-earthstar.com", "cdn-img.comic-earthstar.com"),
    "ogyaaa": ("Comic OGYAAA!!", "comic-ogyaaa.com", "cdn-img.comic-ogyaaa.com"),
    "border": ("Comic Border", "comicborder.com", "cdn-img.comicborder.com"),
}
DIRECTORY_ONLY = {"kado"}
WEBTOON = r"/(?:[\w%-]+/){3}viewer\?title_no=\d+&episode_no=\d+"
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
OVERLAP_SOURCES = {"overlapbunko", "overlapnovels", "overlapnovelsf"}
CHAPTER_RULES = {
    **{key: (host, r"/(?:episode|volume)/\d+") for key, (_, host, _) in GIGA.items()},
    "dongman": ("www.dongmanmanhua.cn", WEBTOON),
    **{key: ("www.webtoons.com", rf"/{locale}/(?:[\w%-]+/){{3}}viewer\?title_no=\d+&episode_no=\d+")
       for key, locale in p.WEBTOON_LOCALES.items()},
    "wuxia": ("www.wuxiaworld.com", p.WUXIA_WORK + "|" + p.WUXIA_CHAPTER),
    "naver": ("m.comic.naver.com", p.NAVER_CHAPTER),
    "tapas": ("tapas.io", p.TAPAS_WORK + "|" + p.TAPAS_EPISODE),
    globalcomix.SOURCE: (globalcomix.HOST, globalcomix.WORK + "|" + globalcomix.CHAPTER),
    "kado": ("comic-walker.com", p.KADO_WORK),
    "sf": ("book.sfacg.com", r"/Novel/\d+/(?:\d+/\d+/?|MainIndex/)"),
    "kaku": ("kakuyomu.jp", p.KAKU_WORK + "|" + p.KAKU_EPISODE),
    "narou": ("ncode.syosetu.com", p.NAROU_WORK + "|" + p.NAROU_CHAPTER),
    "kakupublished": ("kakuyomu.jp", p.KAKU_WORK + "|" + p.KAKU_EPISODE),
    "estar": ("estar.jp", r"/novels/\d+/viewer\?page=[1-9]\d{0,4}"),
    "linovel": ("www.linovelib.com", r"/novel/\d+(?:\.html|/catalog|/\d+(?:_\d+)?\.html)"),
    "biquge365": (biquge365.HOST, rf"(?:{biquge365.WORK}|{biquge365.CHAPTER})"),
    "wysc": (wysc.HOST, rf"(?:{wysc.WORK}|{wysc.CHAPTER})"),
    "jnc": ("j-novel.club", r"/(?:series|read)/[a-z0-9-]+"),
    "aozora": ("www.aozora.gr.jp", r"/cards/\d+/files/\d+_\d+\.html"),
    "standard": ("standardebooks.org", r"/ebooks/(?:[a-z0-9-]+/){2,4}text/single-page/?"),
    "gutenberg": ("www.gutenberg.org", r"/cache/epub/(\d+)/pg\1-images\.html"),
    "dex": ("mangadex.org", rf"/(?:title|chapter)/{UUID}"),
    comick.SOURCE: (comick.HOST, rf"(?:{comick.WORK}|{comick.CHAPTER})"),
    "yawa": ("yawaspi.com", r"/[a-zA-Z0-9_-]+/comic/\d{3,4}_\d{3}\.html"),
    "essay": ("www.comic-essay.com", p.ESSAY_WORK + "|" + p.ESSAY_CHAPTER),
    **{key: ("over-lap.co.jp", p.OVERLAP_WORK + "|" + p.OVERLAP_SAMPLE) for key in OVERLAP_SOURCES},
    "sqexnovel": ("magazine.jp.square-enix.com", p.SQEX_SAMPLE),
    "pixivcomic": ("www.pixiv.net", r"/artworks/[1-9]\d*"),
    "pixivnovel": ("www.pixiv.net", r"/novel/show\.php\?id=[1-9]\d*"),
    "saizensen": ("sai-zen-sen.jp", p.SAI_WORK + "|" + p.SAI_EPISODE),
    "shincho-nex": ("www.shinchosha.co.jp", p.SHINCHO_SAMPLE),
    "dm5": ("www.dm5.com", p.DM5_WORK + "|" + p.DM5_CHAPTER),
    "jisu": ("www.1kkk.com", dm5_reader.JISU_WORK + "|" + dm5_reader.JISU_CHAPTER),
    "zaimanhua": ("manhua.zaimanhua.com", chinese.ZAIMANHUA_WORK + "|" + chinese.ZAIMANHUA_CHAPTER),
    "kanman": ("www.kanman.com", chinese.KANMAN_WORK + "|" + chinese.KANMAN_CHAPTER),
    "kaobei": ("www.kaobei.org", chinese.KAOBEI_WORK + "|" + chinese.KAOBEI_CHAPTER),
    "manhuaren": ("www.manhuaren.com", chinese.MANHUAREN_WORK + "|" + p.DM5_CHAPTER),
    "dongmanla": ("www.dongman.la", chinese.DONGMANLA_WORK + "|" + chinese.DONGMANLA_CHAPTER),
    "dingmanhua": ("www.dingmanhua.com", chinese.NUMBERED_WORK + "|" + chinese.NUMBERED_CHAPTER),
    "wmanhua": ("www.wmanhua.com", chinese.NUMBERED_WORK + "|" + chinese.NUMBERED_CHAPTER),
    "aisamanhua": ("www.kaimanhua.com", chinese.KANMAN_WORK + "|" + chinese.KANMAN_CHAPTER),
    "manben": ("www.manben.com", chinese.MANBEN_WORK + "|" + chinese.MANBEN_CHAPTER),
    "manwa": ("manwa.me", chinese.MANWA_WORK + "|" + chinese.MANWA_CHAPTER),
    "wmh1234": ("m.wmh1234.com", chinese.WMH1234_WORK + "|" + chinese.WMH1234_CHAPTER),
    "hipmh": ("m.hipmh.com", chinese.HIPMH_WORK),
    "baozi": ("www.webmota.com", chinese.BAOZI_WORK),
    "bzmh": ("baozimh.org", chinese.BZMH_WORK + "|" + chinese.BZMH_CHAPTER),
    "manhuagui": ("www.manhuagui.com", chinese.MANHUAGUI_WORK + "|" + chinese.MANHUAGUI_CHAPTER),
    "dogemanga": ("dogemanga.com", chinese.DOGEMANGA_WORK + "|" + chinese.DOGEMANGA_CHAPTER),
    "mangashe": ("www.311s.com", chinese.MANGASHE_WORK + "|" + chinese.MANGASHE_CHAPTER),
    **{key: ("comic.hypergryph.com", rf"/{topic}/comic/\d{{4}}(?:/episode/\d{{4}})?")
       for key, topic in zip(("terra", "talos"), chinese.HYPERGRYPH_TOPICS, strict=True)},
    "bh3": ("comic.bh3.com", chinese.BH3_WORK + "|" + chinese.BH3_CHAPTER),
    "mh160": ("www.mh160mh.com", chinese.MH160_WORK + "|" + chinese.MH160_CHAPTER),
    "ganma": ("ganma.jp", webcomics.GANMA_WORK + "|" + webcomics.GANMA_CHAPTER),
    "nami": ("namicomi.com", webcomics.NAMI_WORK + "|" + webcomics.NAMI_CHAPTER),
    "lackadaisy": ("lackadaisy.com", re.escape(webcomics.LACKADAISY_WORK) + "|" + webcomics.LACKADAISY_CHAPTER),
    **{key: (config["host"], re.escape(config["work"]) + "|" + config["chapter"])
       for key, config in webcomics.OFFICIAL_ARCHIVES.items()},
    **{f"genshin-{locale}": ("genshin.hoyoverse.com", rf"/{locale}/manga(?:/detail/[1-9]\d{{0,7}}(?:\?mute=1)?)?")
       for locale in chinese.GENSHIN_EDITIONS},
    **{f"peppercarrot-{locale}": ("www.peppercarrot.com", f"/{locale}" +
                                 f"(?:{re.escape(chinese.PEPPERCARROT_WORK)}|{chinese.PEPPERCARROT_CHAPTER})")
       for locale in chinese.PEPPERCARROT_EDITIONS},
}
CHINESE_COMIC_READERS = {
    **{source: reader for source, (_, reader) in chinese.DIRECTORIES.items()},
    "manhuaren": chinese.manhuaren_read,
    "hipmh": chinese.hipmh_read,
}
BROWSER_IMAGE_READERS = {"dm5", "manhuaren", "jisu", "manwa"}
BROWSER_READERS = {*BROWSER_IMAGE_READERS, "hipmh", "manhuagui", globalcomix.SOURCE}
WORK_READERS = {"sf", "dongman", "naver", "tapas", "yawa", "estar", "shincho-nex",
                *p.WEBTOON_LOCALES}
IMAGE_HOSTS = {
    **{key: {cdn, f"cdn-img.{host}"} for key, (_, host, cdn) in GIGA.items()},
    **{key: {"webtoon-phinf.pstatic.net"} for key in p.WEBTOON_LOCALES},
    "naver": {"image-comic.pstatic.net"},
    "dongman": {"cdn.dongmanmanhua.cn"},
    "tapas": {"us-a.tapas.io"},
    "yawa": {"cdn.yawaspi.com"},
    "essay": {"www.comic-essay.com"},
    **{key: {"over-lap.co.jp"} for key in OVERLAP_SOURCES},
    "sqexnovel": {"magazine.jp.square-enix.com"},
    "pixivcomic": {"i.pximg.net"},
    "saizensen": {"sai-zen-sen.jp"},
    "shincho-nex": {"www.shinchosha.co.jp"},
    "zaimanhua": {"images.zaimanhua.com"},
    "kaobei": {"tukaobei.haotu90.top"},
    mkzhan.SOURCE: {mkzhan.IMAGE_HOST},
    **{key: set(cfg["image_hosts"]) for key, cfg in mangafamily.CONFIG.items()},
}
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
               "image/avif": "avif"}
IMAGE_HEADERS = {
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "cross-site",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}
LIBRARY = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent) / "library"
IMAGE_CACHE = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent) / "image-cache"
IMAGE_CACHE_LIMIT = 2 * 1024 * 1024 * 1024  # 磁盘图页缓存上限 2 GB，超了按最旧删
MANIFESTS = OrderedDict()
MANIFEST_AT = {}
MANIFEST_LOCK = Lock()
SAVES = Lock()
IMAGE_SLOTS = BoundedSemaphore(8)
RECENT_IMAGES = OrderedDict()
RECENT_IMAGES_LOCK = Lock()
RECENT_IMAGES_BYTES = 0
# 3.9.32：图页里的站方广告。AD_ADS 记录确认是广告的下标（用于计数/调试），
# AD_USED 记录"已经顶给别的页码用了"的下标，避免同一张图在一话里出现两次。
AD_ADS = set()
AD_USED = {}
RECENT_IMAGES_LIMIT = 64 * 1024 * 1024
MAX_PAGES = 500
MAX_IMAGE = 18 * 1024 * 1024
GENSHIN_IMAGE_LIMIT = 64 * 1024 * 1024
MAX_CHAPTER = 256 * 1024 * 1024

CHAPTER_RULES.update({source: (host, rf"(?:{mghcomics.WORK}|{mghcomics.CHAPTER})")
                      for source, (_, host) in mghcomics.SOURCES.items()})

CHAPTER_RULES[mangaworld.SOURCE] = (mangaworld.HOST, rf"(?:{mangaworld.WORK}|{mangaworld.CHAPTER})")
CHAPTER_RULES[mangataro.SOURCE] = (mangataro.HOST, rf"(?:{mangataro.WORK}|{mangataro.CHAPTER})")
CHAPTER_RULES[weebcentral.SOURCE] = (weebcentral.HOST, rf"(?:{weebcentral.WORK}|{weebcentral.CHAPTER})")
CHAPTER_RULES[flamecomics.SOURCE] = (flamecomics.HOST, rf"(?:{flamecomics.WORK}|{flamecomics.CHAPTER})")
CHAPTER_RULES[mkzhan.SOURCE] = (mkzhan.HOST, rf"(?:{mkzhan.WORK}|{mkzhan.CHAPTER})")
for _source, _cfg in mangafamily.CONFIG.items():
    CHAPTER_RULES[_source] = (_cfg["host"], mangafamily.CHAPTER)

CHAPTER_RULES[mangapill.SOURCE] = (mangapill.HOST, rf"(?:{mangapill.WORK}|{mangapill.CHAPTER})")
CHAPTER_RULES[novelfull.SOURCE] = (novelfull.HOST, rf"(?:{novelfull.WORK}|{novelfull.CHAPTER})")
CHAPTER_RULES[mangaread.SOURCE] = (mangaread.HOST, rf"(?:{mangaread.WORK}|{mangaread.CHAPTER})")
CHAPTER_RULES[toonily.SOURCE] = (toonily.HOST, rf"(?:{toonily.WORK}|{toonily.CHAPTER})")

def valid_chapter(source, url):
    if generic_reader.supports(source) and generic_reader.valid(source, url):
        # 通用来源允许 www / 裸域两种写法；手写规则仍然优先处理已知来源。
        return True
    if source not in CHAPTER_RULES:
        # 通用兜底：没有手写规则的 ws-* / Legado 来源，只要求 URL 仍在
        # 该来源登记的站点 host 内，具体页面类型交给 generic_reader 判断。
        return generic_reader.valid(source, url)
    if len(url) > 2048:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host, path_pattern = CHAPTER_RULES[source]
    if source == "hipmh" and parts.netloc == "reader.hipmh.top":
        host, path_pattern = "reader.hipmh.top", chinese.HIPMH_CHAPTER
    if source == "baozi" and parts.netloc == urlsplit(chinese.BAOZI_READER).netloc:
        host, path_pattern = parts.netloc, chinese.BAOZI_CHAPTER
    path = parts.path + ("?" + parts.query if parts.query else "")
    return (parts.scheme == "https" and parts.netloc == host and not parts.fragment
            and bool(re.fullmatch(path_pattern, path)))


def valid_image(source, url):
    if source == comick.SOURCE:
        return comick.valid_image(url)
    if source == mangapill.SOURCE:
        return mangapill.valid_image(url)
    if source == mangaread.SOURCE:
        return mangaread.valid_image(url)
    if source == toonily.SOURCE:
        return toonily.valid_image(url)
    if source == mangaworld.SOURCE:
        return mangaworld.image_url(url)
    if source == mangataro.SOURCE:
        return mangataro.valid_image(url)
    if source == weebcentral.SOURCE:
        return weebcentral.valid_image(url)
    if source == flamecomics.SOURCE:
        return flamecomics.valid_image(url)
    if source == mkzhan.SOURCE:
        return mkzhan.valid_image(url)
    if source in mangafamily.CONFIG:
        return mangafamily.valid_image(source, url)
    if source == globalcomix.SOURCE:
        return globalcomix.image_url(url)
    if generic_reader.supports(source):
        return generic_reader.valid_image(url)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.fragment or len(url) > 4096:
        return False
    if source == "dex":
        return (bool(re.fullmatch(r"[a-z0-9]+\.mangadex\.network|uploads\.mangadex\.org", parts.netloc))
                and bool(re.fullmatch(r"/data/[a-f0-9]+/[a-zA-Z0-9_.-]+", parts.path)))
    if source == "essay":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/archives/(?:\d+/\d+|data/hash|files/[\w-]+/[\w-]+)"
                                      r"/[a-zA-Z0-9_.-]+\.(?:jpe?g|png|webp)", parts.path, re.ASCII)))
    if source == "pixivcomic":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/img-master/img/(?:\d+/){6}\d+_p\d+_master1200\.(?:jpe?g|png|webp)", parts.path)))
    if source == "naver":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/(?:mobilewebimg|webtoon)/\d+/\d+/[\w.-]+\.(?:jpe?g|png|webp)", parts.path, re.ASCII)))
    if source in OVERLAP_SOURCES:
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/Contents/Reader/\d{13}/\d{2,3}\.jpe?g", parts.path, re.IGNORECASE)))
    if source == "sqexnovel":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(p.SQEX_SAMPLE + r"img/\d{3}\.jpg", parts.path)))
    if source == "saizensen":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(p.SAI_IMAGE, parts.path)))
    if source == "shincho-nex":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/images_v2/book/browsing/(\d{6})/\1_\d+\.jpg", parts.path)))
    if source in {"dm5", "jisu"}:
        return (bool(re.fullmatch(r"[a-z0-9-]+\.cdndm5\.com", parts.netloc))
                and bool(re.fullmatch(r"/[^?#]+\.(?:jpe?g|png|webp)", parts.path, re.I)))
    if source == "zaimanhua":
        path = unquote(parts.path)
        return (parts.netloc in IMAGE_HOSTS[source] and ".." not in path.split("/")
                and bool(re.fullmatch(r"/[^?#]+\.(?:jpe?g|png|webp|gif)", path, re.IGNORECASE)))
    if source in {"kanman", "aisamanhua"}:
        return (bool(re.fullmatch(r"hw-chapter\d+\.kaimanhua\.com", parts.netloc))
                and bool(re.fullmatch(r"/comic/(?:[a-zA-Z0-9_.%-]+/)+\d+\.(?:jpe?g|png|webp)", parts.path))
                and bool(re.fullmatch(r"auth_key=[0-9]+-[0-9a-f]+-0-[0-9a-f]+", parts.query)))
    if source == "dongmanla":
        return (parts.netloc == "img.dongman.la"
                and bool(re.fullmatch(chinese.DONGMANLA_IMAGE_FOLDER + r"\d{4}\.(?:jpe?g|png|webp)", parts.path))
                and (not parts.query or bool(re.fullmatch(r"v=[\w-]+", parts.query))))
    if source in {"dingmanhua", "wmanhua"}:
        folder = unquote(parts.path).split("/")[-2] if parts.path.count("/") >= 2 else ""
        return (bool(re.fullmatch(rf"image[1-9]\d?\.{source}\.com", parts.netloc))
                and not parts.query and folder not in {".", ".."}
                and bool(re.fullmatch(r"/mh/[a-f0-9]{32}/[\w.%()-]+/[1-9]\d*\.webp", parts.path)))
    if source == "manben":
        return (bool(re.fullmatch(r"[a-z0-9-]+\.cdndm5\.com", parts.netloc))
                and bool(re.fullmatch(r"/\d+/\d+/\d+/[a-zA-Z0-9_-]+\.(?:jpe?g|png|webp)", parts.path))
                and bool(re.fullmatch(r"cid=\d+&key=[0-9a-f]+", parts.query)))
    if source == "manwa":
        return (parts.netloc == "mwappimgs.cc" and bool(re.fullmatch(chinese.MANWA_IMAGE, parts.path))
                and (not parts.query or bool(re.fullmatch(r"v=[0-9]+", parts.query))))
    if source == "wmh1234":
        return (parts.netloc == "wmh1234.wszwhg.net" and ".." not in unquote(parts.path).split("/")
                and bool(re.fullmatch(r"/(?:[\w%-]+/)+[\w.%-]+\.(?:webp|png|jpe?g|gif)", parts.path, re.ASCII))
                and bool(re.fullmatch(r"st=[a-f0-9]{32}&e=\d{10}", parts.query)))
    if source == "hipmh":
        return (bool(re.fullmatch(r"hip-(?:tx|cf)-s?1\.s3imgs\.top", parts.netloc)) and not parts.query
                and bool(re.fullmatch(r"/i/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+\.[a-z0-9]+\.(?:webp|png|jpe?g)", parts.path)))
    if source == "kaobei":
        return (parts.netloc in IMAGE_HOSTS[source] and not parts.query
                and bool(re.fullmatch(r"/images/comic/\d+/\d+/[A-Za-z0-9_-]+\.(?:jpe?g|png|webp|gif)", parts.path)))
    if source == "manhuaren":
        return chinese.manhuaren_image(url)
    if source == "manhuagui":
        return chinese.manhuagui_image(url)
    if source == "baozi":
        return chinese.baozi_image(url)
    if source == "bzmh":
        return chinese.bzmh_image(url)
    if source == "dogemanga":
        return parts.netloc == "dogemanga.com" and not parts.query and bool(re.fullmatch(chinese.DOGEMANGA_IMAGE, parts.path))
    if source == "mangashe":
        return chinese.mangashe_image(url)
    if source in {"terra", "talos"}:
        return (parts.netloc == "res01.hycdn.cn" and not parts.query
                and bool(re.fullmatch(chinese.HYPERGRYPH_IMAGE, parts.path)))
    if source == "bh3":
        return (parts.netloc == "act-webstatic.mihoyo.com" and not parts.query
                and bool(re.fullmatch(chinese.BH3_IMAGE, parts.path)))
    if source.startswith("genshin-"):
        return chinese.genshin_image(url)
    if source.startswith("peppercarrot-"):
        return chinese.peppercarrot_image(url)
    if source == "mh160":
        return chinese.mh160_image(url)
    if source == "ganma":
        return webcomics.ganma_image(url)
    if source == "nami":
        return webcomics.nami_image(url)
    if source == "lackadaisy":
        return webcomics.lackadaisy_image(url)
    if source in webcomics.OFFICIAL_ARCHIVES:
        return webcomics.archive_image(source, url)
    if source in mghcomics.SOURCES:
        return mghcomics.valid_image(url)
    return parts.netloc in IMAGE_HOSTS.get(source, ()) and bool(parts.path.strip("/"))


def chapter_id(source, url):
    # Older Baozi archives may contain only the first subpage. Keep them in the shelf.
    namespace = "baozi-complete" if source == "baozi" else source
    return hashlib.sha256(f"{namespace}\n{url}".encode("utf-8")).hexdigest()[:32]


def directory_work(source, url):
    path = urlsplit(url).path
    if source in mghcomics.SOURCES and (match := re.fullmatch(mghcomics.CHAPTER, path)):
        return f"{mghcomics.base(source)}/manga/{match[1]}"
    if source == "essay" and (match := re.fullmatch(p.ESSAY_CHAPTER, path)):
        return f"{p.ESSAY}/episode/{match[1]}/"
    if source == "saizensen" and re.fullmatch(p.SAI_EPISODE, path):
        prefix = "/comics/twi4/" if path.startswith("/comics/twi4/") else "/comics/"
        return p.SAIZENSEN + prefix + p.saizensen_slug(url) + "/"
    if source == "linovel" and (match := re.match(r"/novel/(\d+)(?=[/.])", path)):
        return f"{p.LINOVEL}/novel/{match[1]}/catalog"
    return url


def archive_path(key):
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise p.SourceError("章节编号无效")
    return LIBRARY / f"{key}.cbz"


def archived(key):
    path = archive_path(key)
    if not path.is_file():
        return None
    try:
        with ZipFile(path) as book:
            item = json.loads(book.read("mangjuan.json"))
            if item.get("provider") in GIGA and item.get("mode") == "image" and not item.get("displayable"):
                return None
            if item.get("provider") == "sf" and not item.get("series_url"):
                item["series_url"] = p.sf_directory_url(item.get("url", ""))
            if item.get("provider") in {"kaku", "kakupublished"} and not item.get("series_url"):
                item["series_url"] = item.get("url", "").split("/episodes/", 1)[0]
            return item
    except (BadZipFile, OSError, KeyError, ValueError) as exc:
        raise p.SourceError("本地章节文件无法打开") from exc


def shelf():
    entries = []
    for path in LIBRARY.glob("*.cbz"):
        try:
            item = archived(path.stem)
            if item:
                entries.append({**{k: item[k] for k in ("id", "provider", "url", "series", "title", "mode", "count")},
                                "scope": item.get("scope", ""), "image_kind": item.get("image_kind", "")})
        except (p.SourceError, KeyError):
            continue
    return entries


def manifest(source, url):
    if not valid_chapter(source, url):
        # 3.9.14：不再把“来源域名/手写正则没匹配上”当成格式错误。
        # 搜索层的站点入口形态太多（改版、子域、短链、带 query），这里只拦
        # 非 http(s) 和本机地址；真正的页面错误由对应 reader / 通用阅读器说明。
        try:
            parts = urlsplit(url)
        except ValueError:
            raise p.SourceError("阅读地址无效") from None
        host = (parts.hostname or "").lower()
        if parts.scheme not in {"http", "https"} or not host or host in {
                "127.0.0.1", "localhost", "0.0.0.0", "[::1]"}:
            raise p.SourceError("这个来源的阅读地址无效（不是网页链接）")

    if source.startswith("genshin-") and "/detail/" in url and "?" not in url:
        url += "?mute=1"
    if source == "baozi" and (match := re.fullmatch(chinese.BAOZI_CHAPTER, urlsplit(url).path)):
        url = chinese.baozi_chapter_url(*match.groups()[:3])
    key = chapter_id(source, url)
    saved = archived(key)
    if saved:
        return {**saved, "saved": True}
    # 同一话在阅读器里会被重复请求（打开、重试、预取）。10 分钟内直接复用解析结果，
    # 避免为了同一张图页重新抓一次目录和章节页。
    with MANIFEST_LOCK:
        entry = MANIFESTS.get(key)
        if entry and time.time() - MANIFEST_AT.get(key, 0) < 600:
            MANIFESTS.move_to_end(key)
            cached = entry[0].copy()
            cached["saved"] = False
            return cached

    if source in GIGA:
        item = p.gigaviewer_reader(url)
    elif source in {"dongman", *p.WEBTOON_LOCALES}:
        item = p.webtoon_reader(url)
    elif source == "wuxia":
        item = (p.wuxia_directory(url) if re.fullmatch(p.WUXIA_WORK, urlsplit(url).path)
                else p.wuxia_reader(url))
    elif source == "naver":
        item = p.naver_reader(url)
    elif source == "kado":
        item = p.kadocomi_directory(url)
    elif source == "tapas":
        if re.fullmatch(p.TAPAS_WORK, urlsplit(url).path):
            item = p.tapas_directory(url)
            item.pop("pages")
        else:
            item = p.tapas_reader(url)
    elif source == "dex":
        item = p.mangadex_reader(url)
    elif source == comick.SOURCE:
        item = comick.read(url)
    elif source == "ganma":
        item = webcomics.ganma_read(url)
    elif source == "nami":
        item = webcomics.nami_read(url)
    elif source == "lackadaisy":
        item = webcomics.lackadaisy_read(url)
    elif source in webcomics.OFFICIAL_ARCHIVES:
        item = webcomics.archive_read(source, url)
    elif source == "yawa":
        item = p.yawa_reader(url)
    elif source == "essay":
        item = p.essay_reader(url)
    elif source in OVERLAP_SOURCES:
        item = p.overlap_preview(url)
        item["image_kind"] = "novel"
    elif source == "sqexnovel":
        item = p.sqex_preview(url)
    elif source == "saizensen":
        item = p.saizensen_reader(url)
    elif source == "shincho-nex":
        item = p.shincho_preview(url)
    elif source in {"dm5", "jisu"}:
        item = dm5_reader.read(url)
    elif source in CHINESE_COMIC_READERS:
        item = CHINESE_COMIC_READERS[source](url)
    elif source in {"pixivcomic", "pixivnovel"}:
        item = p.pixiv_reader(url, "comic" if source == "pixivcomic" else "novel")
    elif source == "jnc":
        item = p.jnovel_reader(url)
    elif source == "narou":
        item = p.narou_reader(url)
    elif source in {"kaku", "kakupublished"}:
        item = p.kaku_directory(url) if re.fullmatch(p.KAKU_WORK, urlsplit(url).path) else p.text_reader(url, "kaku")
    elif source == "estar":
        item = p.estar_reader(url)
    elif source == "linovel":
        item = p.linovel_reader(url)
    elif source in mghcomics.SOURCES:
        item = mghcomics.read(source, url)
    elif source == mangaworld.SOURCE:
        item = mangaworld.read(url)
    elif source == mangataro.SOURCE:
        item = mangataro.read(url)
    elif source == weebcentral.SOURCE:
        item = weebcentral.read(url)
    elif source == flamecomics.SOURCE:
        item = flamecomics.read(url)
    elif source == mkzhan.SOURCE:
        item = mkzhan.read(url)
    elif source in mangafamily.CONFIG:
        item = mangafamily.read(source, url)
    elif source == mangapill.SOURCE:
        item = mangapill.read(url)
    elif source == novelfull.SOURCE:
        item = novelfull.read(url)
    elif source == biquge365.SOURCE:
        item = biquge365.read(url)
    elif source == wysc.SOURCE:
        item = wysc.read(url)
    elif source == mangaread.SOURCE:
        item = mangaread.read(url)
    elif source == toonily.SOURCE:
        item = toonily.read(url)
    elif source == globalcomix.SOURCE:
        item = globalcomix.read(url)
    elif source == "sf" and url.endswith("/MainIndex/"):
        item = p.sf_directory(url)
    elif generic_reader.supports(source):
        item = generic_reader.read(source, url)
    else:
        # 3.9.17：任何有真实网页地址的来源都不再直接落进“格式不受支持”。
        # 未登记 home 的源按当前 URL 的 origin 临时注册给通用阅读器，让改版/
        # 镜像域/新接入源也有目录、图页、正文兜底；解析失败时再返回具体原因。
        scheme = urlsplit(url).scheme
        host = urlsplit(url).netloc
        if scheme in {"http", "https"} and host:
            generic_reader.register(source, f"{scheme}://{host}/")
            item = generic_reader.read(source, url)
        else:
            item = p.text_reader(url, source)

    pages = item.pop("pages", [])
    captured_images = item.pop("captured_images", {})
    if item["mode"] == "image" and pages:
        pages = p.clean_pages(pages)
    if item["mode"] == "image" and (not 1 <= len(pages) <= MAX_PAGES or
                                   not all(valid_image(source, image) for image in pages)):
        raise p.SourceError("这一话的漫画页数量或图片地址不受支持")
    for direction in ("previous", "next", "free"):
        if not valid_chapter(source, item.get(direction, "")):
            item[direction] = ""
    item.update(id=key, provider=source, url=url, count=len(pages), series=item.get("series") or "",
                saved=False, displayable=True)
    if source == "baozi" and pages:
        item["previous_id"] = hashlib.sha256(f"{source}\n{url}".encode("utf-8")).hexdigest()[:32]
    for page, data in captured_images.items():
        if data[0] not in IMAGE_TYPES or not 0 < len(data[1]) <= MAX_IMAGE:
            raise p.SourceError("浏览器未返回受支持的漫画图片")
        cache_image((key, page), data)
    if pages or item["mode"] == "text":
        with MANIFEST_LOCK:
            MANIFESTS[key] = (item.copy(), pages)
            MANIFEST_AT[key] = time.time()
            MANIFESTS.move_to_end(key)
            if len(MANIFESTS) > 128:
                old, _ = MANIFESTS.popitem(last=False)
                MANIFEST_AT.pop(old, None)
    return item


def live(key):
    with MANIFEST_LOCK:
        entry = MANIFESTS.get(key)
        if entry:
            MANIFESTS.move_to_end(key)
            return entry
    raise p.SourceError("请刷新阅读器后重试")


def cache_adapter_manifest(source, url, item):
    """3.10：把来源包 Python 适配器返回的章节页表写入阅读器缓存。

    普通 manifest() 的缓存键和 id 在这里复现，图页接口才能按 id 找到这一话。
    """
    if not isinstance(item, dict) or item.get("mode") not in {"image", "text"}:
        raise p.SourceError("来源包章节格式异常")
    pages = item.pop("pages", None) or []
    if item["mode"] == "image":
        pages = p.clean_pages(pages)
        if not pages or not all(valid_image(source, image) for image in pages):
            raise p.SourceError("来源包返回的图页地址不受支持")
    key = chapter_id(source, url)
    item.update(id=key, provider=source, url=url, count=len(pages),
                series=item.get("series") or "", saved=False, displayable=True)
    if pages or item["mode"] == "text":
        with MANIFEST_LOCK:
            MANIFESTS[key] = (item.copy(), pages)
            MANIFEST_AT[key] = time.time()
            MANIFESTS.move_to_end(key)
            if len(MANIFESTS) > 128:
                old, _ = MANIFESTS.popitem(last=False)
                MANIFEST_AT.pop(old, None)
    return item


_IMAGE_PROXY_STATE = {"ok": True}


def _image_via_proxy(url, timeout=(4, 12)):
    """通过公共图片代理取一次图；失败返回 None，不抛异常。

    代理在本机网络常被整段拦截，第一次连不通就记住，避免每张图都白等 12 秒。
    """
    if not _IMAGE_PROXY_STATE["ok"]:
        return None
    target = quote(str(url), safe="")
    response = None
    for template in ("https://wsrv.nl/?url={0}&n=-1", "https://images.weserv.nl/?url={0}&n=-1"):
        try:
            response = requests.get(template.format(target), timeout=timeout,
                                    headers={"User-Agent": IMAGE_HEADERS.get("User-Agent", "Mozilla/5.0")})
        except requests.RequestException:
            response = None
            continue
        if response.status_code == 200 and len(response.content) >= 200 \
                and response.content.lstrip()[:1] != b"<":
            _IMAGE_PROXY_STATE["ok"] = True
            return response
    _IMAGE_PROXY_STATE["ok"] = False
    return None


def get_image(url, referer, source):
    limit = GENSHIN_IMAGE_LIMIT if source.startswith("genshin-") else MAX_IMAGE
    with IMAGE_SLOTS:
        if source == "gunnerkrigg":
            referer, url = url, webcomics.gunnerkrigg_image(url)
        if source == "dingmanhua":
            response = p.fetch(url, timeout=(4, 12), max_bytes=limit, referer=referer,
                               redirects=True, allow_cross_site=True, extra_headers=IMAGE_HEADERS)
        elif source == "flamecomics":
            # 4.2.1：图床偶发握手/读取超时，直连短重试两次；仍失败再走公共图片代理兜底。
            headers = dict(IMAGE_HEADERS)
            if referer:
                headers["Referer"] = p.header_value(referer)
            response = None
            for attempt in range(3):
                try:
                    response = requests.get(url, headers=headers, timeout=(6, 40))
                    if response.status_code == 200 and len(response.content) >= 200:
                        break
                    response = None
                except requests.RequestException:
                    response = None
                if attempt < 2:
                    time.sleep(0.8 * (attempt + 1))
            if response is None:
                response = _image_via_proxy(url)
            if response is None:
                raise p.SourceError("图页 CDN 超时，请开代理或换源")
        elif source in {"mangapill", "ws-weebcentral"}:
            # 这两站的图页 CDN 在国内直连可能 30-80 秒；先走一次纯直连，
            # 避免 p.fetch 的代理/DoH 回退把 5 秒的图拖成 100 秒。
            headers = dict(IMAGE_HEADERS)
            if referer:
                headers["Referer"] = p.header_value(referer)
            try:
                response = requests.get(url, headers=headers,
                                        timeout=(5, 90 if source == "ws-weebcentral" else 45))
                if response.status_code != 200:
                    raise p.SourceError(f"图页 HTTP {response.status_code}")
            except requests.Timeout as exc:
                raise p.SourceError("图页 CDN 超时，请开代理或换源") from exc
            except requests.RequestException:
                response = p.fetch(url, timeout=(5, 60), max_bytes=limit, referer=referer,
                                   redirects=True, allow_cross_site=True,
                                   extra_headers=IMAGE_HEADERS, failover=False)
        else:
            # 3.9.32：不少站（例如 kaobei）只认站点根域名作 Referer，拿章节页地址去取会 403。
            # 403/401 时依次换「图片所在域名的根」「不带 Referer」再试，别让一张防盗链把整站判死。
            tries = [referer]
            origin = "{0.scheme}://{0.netloc}/".format(urlsplit(url))
            if origin and origin != referer:
                tries.append(origin)
            tries.append(None)
            last = None
            response = None
            for ref in tries:
                try:
                    response = p.retry_temporary(p.fetch, url, timeout=(5, 18), max_bytes=limit, referer=ref,
                                                 redirects=True, allow_cross_site=True,
                                                 extra_headers=IMAGE_HEADERS)
                    break
                except p.SourceError as exc:
                    last = exc
                    if not re.search(r"HTTP 40[13]", str(exc)):
                        raise
            if response is None:
                # 有的站只认「直连 + 根域名 Referer」，走代理/DoH 出口会被判成盗链。
                try:
                    direct = dict(IMAGE_HEADERS)
                    direct["Referer"] = origin
                    attempt = requests.get(url, headers=direct, timeout=(5, 25))
                    if attempt.status_code == 200:
                        response = attempt
                except requests.RequestException:
                    pass
            if response is None:
                proxied = _image_via_proxy(url)
                if proxied is not None:
                    response = proxied
            if response is None:
                raise last or p.SourceError("图页取不到")
    types = {part.split(";", 1)[0].strip().lower()
             for part in response.headers.get("Content-Type", "").split(",")}
    body = response.content
    if body.lstrip()[:1] == b"<":
        # 3.9.38：原站直接回 200 + 防盗链网页（Cloudflare 挑战页、热链拦截页）时，
        # 借图片代理再要一次；wsrv.nl 服务端取图，没有浏览器指纹，很多防盗链会放行。
        proxied = _image_via_proxy(url)
        if proxied is not None:
            body, response = proxied.content, proxied
        else:
            raise p.SourceError("来源返回了网页而不是漫画图（可能需要代理或原站已失效）")
    # 很多 CDN 把图片标成 application/octet-stream，或者中间层返回 text/html 错误页。
    # 先看文件头再判断，避免把真实图片误判成「无法解码」。
    if not types.issubset(IMAGE_TYPES) or len(body) < 200:
        if types & {"text/html", "application/xhtml+xml"}:
            raise p.SourceError("来源返回了网页而不是漫画图（可能需要代理或原站已失效）")
        try:
            with Image.open(BytesIO(body)) as image:
                if image.width * image.height > 30_000_000:
                    raise p.SourceError("漫画原图尺寸过大")
                image.load()
                media = Image.MIME.get(image.format, "")
            if media in IMAGE_TYPES:
                types = {media}
        except p.SourceError:
            raise
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise p.SourceError("来源返回的图页格式异常，无法识别") from exc
    if len(types) != 1 or not types.issubset(IMAGE_TYPES):
        raise p.SourceError("来源未返回受支持的漫画图片")
    if len(body) > MAX_IMAGE:
        try:
            with Image.open(BytesIO(response.content), formats=("PNG", "JPEG", "WEBP")) as image:
                if image.width * image.height > 75_000_000:
                    raise p.SourceError("漫画原图尺寸过大")
                image.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
                output = BytesIO()
                image.save(output, format="WEBP", quality=92)
            if output.tell() > MAX_IMAGE:
                raise p.SourceError("漫画图页缩放后仍超过大小限制")
            return "image/webp", output.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise p.SourceError("来源返回的大尺寸漫画原图无法解码") from exc
    return types.pop(), response.content


def cache_image(cache_key, data, persist=True):
    global RECENT_IMAGES_BYTES
    with RECENT_IMAGES_LOCK:
        prior = RECENT_IMAGES.pop(cache_key, None)
        if prior:
            RECENT_IMAGES_BYTES -= len(prior[1])
        RECENT_IMAGES[cache_key] = data
        RECENT_IMAGES_BYTES += len(data[1])
        while RECENT_IMAGES_BYTES > RECENT_IMAGES_LIMIT:
            _, old = RECENT_IMAGES.popitem(last=False)
            RECENT_IMAGES_BYTES -= len(old[1])
    if persist:
        disk_cache_put(cache_key[0], cache_key[1], data)


def disk_cache_put(key, page, data):
    """图页落盘：重启后仍可秒开、断网也能读已看过的页。"""
    try:
        folder = IMAGE_CACHE / key
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{page:04d}.img"
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(data[0].encode("ascii") + b"\n" + data[1])
        temporary.replace(target)
    except OSError:
        return
    _trim_disk_cache()


def sync_page_signature(key, pages):
    """3.9.32：图页列表变了（过滤掉了广告）之后，按旧下标存下的缓存会把页码对错。

    只存一个页数指纹，对不上就把这一话的落盘缓存清掉重取。
    """
    folder = IMAGE_CACHE / key
    stamp = folder / ".pages"
    signature = str(len(pages))
    try:
        if stamp.read_text(encoding="ascii").strip() == signature:
            return
    except OSError:
        pass
    try:
        if folder.is_dir():
            for path in folder.glob("*.img"):
                path.unlink(missing_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        stamp.write_text(signature, encoding="ascii")
    except OSError:
        pass


def disk_cache_get(key, page):
    try:
        raw = (IMAGE_CACHE / key / f"{page:04d}.img").read_bytes()
        head, _, body = raw.partition(b"\n")
        media = head.decode("ascii")
        if media in IMAGE_TYPES and body:
            return media, body
    except (OSError, ValueError):
        pass
    return None


_DISK_TRIM_LOCK = Lock()
_DISK_TRIM_AT = 0.0


def _trim_disk_cache():
    global _DISK_TRIM_AT
    import time as _time
    now = _time.monotonic()
    if now - _DISK_TRIM_AT < 60 or not _DISK_TRIM_LOCK.acquire(blocking=False):
        return
    try:
        _DISK_TRIM_AT = now
        files = []
        total = 0
        for path in IMAGE_CACHE.glob("*/*.img"):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((stat.st_mtime, stat.st_size, path))
            total += stat.st_size
        if total <= IMAGE_CACHE_LIMIT:
            return
        files.sort()
        for _, size, path in files:
            if total <= IMAGE_CACHE_LIMIT * 0.85:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                continue
    finally:
        _DISK_TRIM_LOCK.release()


def prefetch_images(key, pages, source="", url=""):
    """后台把接下来的页提前取进内存+磁盘缓存，翻到即秒开。"""
    import threading

    def worker():
        for page in pages:
            try:
                image(key, page, source=source, url=url)
            except (p.SourceError, OSError, ValueError):
                continue

    threading.Thread(target=worker, daemon=True).start()


def image(key, page, *, source="", url=""):
    saved = archived(key)
    if saved:
        files = saved.get("files", [])
        if not 0 <= page < len(files):
            raise p.SourceError("页码超出范围")
        name, media = files[page]
        try:
            with ZipFile(archive_path(key)) as book:
                return media, book.read(name)
        except (BadZipFile, OSError, KeyError) as exc:
            raise p.SourceError("本地漫画页无法打开") from exc
    cache_key = (key, page)
    with RECENT_IMAGES_LOCK:
        if cache_key in RECENT_IMAGES:
            RECENT_IMAGES.move_to_end(cache_key)
            hit = RECENT_IMAGES[cache_key]
            # 3.9.32：旧版把广告横幅当成图页写进了缓存，命中缓存也要重新判一次
            if not p.looks_like_banner(hit[1]):
                return hit
    disk = disk_cache_get(key, page)
    if disk and not p.looks_like_banner(disk[1]):
        cache_image(cache_key, disk, persist=False)
        return disk
    recoverable = source and url and valid_chapter(source, url) and chapter_id(source, url) == key
    try:
        item, pages = live(key)
    except p.SourceError:
        if not recoverable:
            raise
        manifest(source, url)
        item, pages = live(key)
        sync_page_signature(key, pages)
        with RECENT_IMAGES_LOCK:
            if cache_key in RECENT_IMAGES:
                RECENT_IMAGES.move_to_end(cache_key)
                return RECENT_IMAGES[cache_key]
    sync_page_signature(key, pages)
    if not 0 <= page < len(pages):
        raise p.SourceError("页码超出范围")
    # 3.9.32：有些站把自站广告横幅也挂进图页列表，取回来是合法图片，
    # 于是每一话开头都是广告。宽而矮的一律按广告跳过，最多往后找三页。
    # 被顶上来的那一页记进 AD_USED，后面顺序翻到它时自动再往后让一格，避免同一张图出现两次。
    used = AD_USED.setdefault(key, set())
    cursor = page
    for _ in range(8):
        while cursor in used and cursor < len(pages) - 1 and cursor < page + 6:
            cursor += 1
        if not 0 <= cursor < len(pages):
            break
        index = cursor
        current = pages[index]
        if item["provider"] == globalcomix.SOURCE:
            data = globalcomix.navigate(item["url"], only_page=index)
            cache_image((key, index), data)
            if index != page:
                used.add(index)
            return data
        if recoverable and source in BROWSER_IMAGE_READERS:
            manifest(source, url)
            with RECENT_IMAGES_LOCK:
                if (key, index) in RECENT_IMAGES:
                    RECENT_IMAGES.move_to_end((key, index))
                    data = RECENT_IMAGES[(key, index)]
                    if index != page:
                        used.add(index)
                    return data
        try:
            data = get_image(current, item["url"], item["provider"])
        except p.SourceError as exc:
            text = str(exc)
            if recoverable and text in {"HTTP 401", "HTTP 403", "HTTP 404", "HTTP 410"}:
                manifest(source, url)
                item, updated = live(key)
                pages = updated
                if index < len(updated) and updated[index] != current:
                    data = get_image(updated[index], item["url"], item["provider"])
                else:
                    raise
            else:
                # 3.9.15：通用源常遇到 CDN 只认站点首页 Referer 的防盗链；
                # 用章节页失败后，再用来源首页 Referer 重试一次（仅通用阅读器来源）。
                home = generic_reader.HOMES.get(item["provider"])
                if not home or home == item["url"]:
                    raise
                try:
                    data = get_image(current, home.rstrip("/") + "/", item["provider"])
                except p.SourceError:
                    raise exc from None
        if p.looks_like_banner(data[1]):
            AD_ADS.add((key, index))
            cursor = index + 1
            continue
        # 3.9.32：有些站（truyentvn、mangamura）把缩略图/海报当图页返回。
        # 单页就这么小的话跳过（不是正片），整话都这样才会在循环末尾报错换源。
        if p.looks_like_thumbnail(data[1]):
            AD_ADS.add((key, index))
            cursor = index + 1
            continue
        cache_image((key, index), data)
        if index != page:
            used.add(index)
            cache_image((key, page), data, persist=False)
        return data
    raise p.SourceError("这一页只有站方广告图")


def local_manifest(key):
    item = archived(key)
    if item is None:
        raise p.SourceError("书架中没有这一章节")
    return {**item, "saved": True}


def import_local(stream, filename):
    filename = Path(filename).name
    extension = Path(filename).suffix.lower()
    if extension not in {".cbz", ".zip", ".txt", ".epub"}:
        raise p.SourceError("支持 CBZ、ZIP、EPUB 和 TXT")
    LIBRARY.mkdir(exist_ok=True)
    digest = hashlib.sha256()
    digest.update(extension.encode("ascii"))
    with tempfile.TemporaryFile() as original:
        while block := stream.read(1024 * 1024):
            original.write(block)
            digest.update(block)
        key = digest.hexdigest()[:32]
        with SAVES:
            saved = archived(key)
            if not saved or (extension == ".epub" and "epub" not in saved):
                original.seek(0)
                write_import(original, key, Path(filename).stem, extension)
    return local_manifest(key)


def unpack_text(archive):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    container = etree.fromstring(archive.read("META-INF/container.xml"), parser)
    package = container.xpath('string(//*[local-name()="rootfile"]/@full-path)')
    document = etree.fromstring(archive.read(package), parser)
    manifest = document.xpath('//*[local-name()="manifest"]/*')
    entries = {entry.get("id"): entry for entry in manifest}
    structure = document.xpath('//*[local-name()="spine"]/*[not(@linear="no")]/@idref')
    dc = {"dc": "http://purl.org/dc/elements/1.1/"}
    metadata = './*[local-name()="metadata"]'
    title = document.xpath(f"normalize-space(({metadata}/*[local-name()='title'])[1])")
    edition = {}
    for field, tag in (("creators", "creator"), ("publishers", "publisher"),
                       ("languages", "language"), ("identifiers", "identifier")):
        values = dict.fromkeys(value.strip() for value in document.xpath(f"{metadata}/dc:{tag}/text()", namespaces=dc)
                              if value.strip())
        edition[field] = list(values)
    if unique_id := document.get("unique-identifier"):
        edition["primary_identifier"] = document.xpath(
            f"normalize-space(({metadata}/dc:identifier[@id=$ref])[1])", namespaces=dc, ref=unique_id)
    edition["isbns"] = sorted({isbn for value in edition["identifiers"] if (isbn := epub_isbn(value))})
    edition["spine"] = []
    paragraphs = []
    offsets = {}
    headings = {}
    for identifier in structure:
        name = epub_target(package, entries[identifier].get("href"))[0]
        tree = p.html.fromstring(archive.read(name), parser=p.html.HTMLParser(encoding="utf-8"))
        for elem in tree.xpath('//script | //style'):
            elem.drop_tree()
        blocks = tree.xpath('//body//*[self::p or self::h1 or self::h2 or self::h3 or self::blockquote]')
        start = len(paragraphs)
        for block in blocks or tree.xpath('//body'):
            text = p.value(block, ".")
            if not text:
                continue
            offset = len(paragraphs)
            for node in (*block.iterancestors(), *block.iter()):
                if anchor := node.get("id"):
                    offsets.setdefault((name, anchor), offset)
            if block.tag in {"h1", "h2", "h3"}:
                headings[offset] = text
            paragraphs.append(text)
        if len(paragraphs) > start:
            offsets.setdefault((name, ""), start)
        edition["spine"].append({"path": name, "paragraphs": len(paragraphs) - start})

    contents = {}
    for name, label, href in epub_navigation(archive, document, manifest, package):
        target = epub_target(name, href)
        index = offsets.get(target, offsets.get((target[0], "")))
        if index is not None and label:
            contents.setdefault(index, label)
    sections = [{"paragraph": i, "title": label} for i, label in sorted((contents or headings).items())]
    return title, "\n".join(paragraphs), sections, edition


def epub_isbn(value):
    candidate = re.sub(r"[\s-]", "", re.sub(r"^(?:urn:)?isbn(?:-1[03])?\s*:?\s*", "", value, flags=re.I)).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", candidate) and sum(
            i * (10 if digit == "X" else int(digit)) for i, digit in enumerate(candidate, 1)) % 11 == 0:
        return candidate
    if re.fullmatch(r"97[89][0-9]{10}", candidate) and sum(
            (1, 3)[i % 2] * int(digit) for i, digit in enumerate(candidate)) % 10 == 0:
        return candidate
    return ""


def epub_target(name, href):
    parts = urlsplit(href)
    if parts.scheme or parts.netloc:
        return "", ""
    path = unquote(parts.path)
    target = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
    return target, unquote(parts.fragment)


def epub_navigation(archive, document, manifest, package):
    nav = next((entry for entry in manifest if "nav" in entry.get("properties", "").split()), None)
    try:
        if nav is not None:
            name = epub_target(package, nav.get("href"))[0]
            tree = p.html.fromstring(archive.read(name), parser=p.html.HTMLParser(encoding="utf-8"))
            for anchor in tree.xpath('//nav'):
                if "toc" in anchor.get("epub:type", "").split() or anchor.get("role") == "doc-toc":
                    return [(name, p.value(link, "."), link.get("href")) for link in anchor.xpath('.//a[@href]')]
        ncx_id = document.xpath('string(//*[local-name()="spine"]/@toc)')
        ncx = next((entry for entry in manifest if entry.get("id") == ncx_id), None)
        if ncx is not None:
            name = epub_target(package, ncx.get("href"))[0]
            tree = etree.fromstring(archive.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
            return [(name, p.value(point, './*[local-name()="navLabel"]'),
                     point.xpath('string(./*[local-name()="content"]/@src)'))
                    for point in tree.xpath('//*[local-name()="navMap"]//*[local-name()="navPoint"]')]
    except (KeyError, etree.LxmlError, ValueError):
        pass
    return []


def checked_members(archive):
    infos = [item for item in archive.infolist() if not item.is_dir()]
    if (len(infos) > 2000 or sum(x.file_size for x in infos) > MAX_CHAPTER
            or len({x.filename for x in infos}) != len(infos)
            or any(x.flag_bits & 1 for x in infos)):
        raise p.SourceError("压缩包的尺寸、文件条目或加密格式不受支持")
    return infos


def write_import(original, key, title, extension):
    item = {"provider": "local", "id": key, "title": title, "series": "", "url": "",
            "count": 0, "mode": "text", "files": [], "direction": "rtl"}
    with tempfile.NamedTemporaryFile(dir=LIBRARY, suffix=".partial", delete=False) as temporary:
        scratch = Path(temporary.name)
    try:
        with ZipFile(scratch, "w") as out:
            if extension == ".txt":
                raw = original.read(12_000_001)
                if len(raw) > 12_000_000:
                    raise p.SourceError("TXT 正文超过 12 MB")
                if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                    item["text"] = raw.decode("utf-16")
                else:
                    try:
                        item["text"] = raw.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        item["text"] = raw.decode("gb18030")
            else:
                with ZipFile(original) as archive:
                    infos = checked_members(archive)
                    if extension == ".epub":
                        title, item["text"], item["text_contents"], item["epub"] = unpack_text(archive)
                        if title:
                            item["title"] = title
                        language = next(iter(item["epub"]["languages"]), "")
                        if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
                            item["language"] = language
                    else:
                        def natural(info):
                            return [int(piece) if piece.isdigit() else piece.casefold()
                                    for piece in re.split(r"(\d+)", info.filename)]

                        image_infos = sorted((info for info in infos if
                            Path(info.filename).suffix.lower().removeprefix(".") in {*IMAGE_TYPES.values(), "jpeg"}
                            and "__MACOSX/" not in info.filename), key=natural)
                        if not 1 <= len(image_infos) <= MAX_PAGES:
                            raise p.SourceError("图包的图片数量不受支持")
                        for index, info in enumerate(image_infos, 1):
                            if info.file_size > MAX_IMAGE:
                                raise p.SourceError("图包内有图片超过 18 MB")
                            data = archive.read(info)
                            with Image.open(BytesIO(data)) as image:
                                media = Image.MIME.get(image.format)
                                image.verify()
                            if media not in IMAGE_TYPES:
                                raise p.SourceError("图包内有不受支持的图像")
                            name = f"{index:04d}.{IMAGE_TYPES[media]}"
                            out.writestr(name, data)
                            item["files"].append((name, media))
                        item.update(mode="image", count=len(image_infos))
            if item["mode"] == "text":
                item["text"] = "\n".join(line.strip() for line in item["text"].splitlines() if line.strip())
                if not item["text"]:
                    raise p.SourceError("文件内没有可阅读的正文")
                content = item["text"].encode("utf-8")
                if len(content) > 12_000_000:
                    raise p.SourceError("正文超过 12 MB")
                out.writestr("chapter.txt", content)
            out.writestr("mangjuan.json", json.dumps(item, ensure_ascii=False))
        scratch.replace(archive_path(key))
    except (etree.LxmlError, BadZipFile, KeyError, ValueError, OSError, RuntimeError) as exc:
        raise p.SourceError("文件已损坏，或编码与格式不受支持") from exc
    finally:
        scratch.unlink(missing_ok=True)


def save(key):
    path = archive_path(key)
    with SAVES:
        if archived(key):
            return
        item, pages = live(key)
        LIBRARY.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=LIBRARY, suffix=".partial", delete=False) as temporary:
            scratch = Path(temporary.name)
        try:
            files = []
            total = 0
            with ZipFile(scratch, "w") as book, ThreadPoolExecutor(max_workers=4) as pool:
                def load_page(page):
                    return image(key, page, source=item["provider"], url=item["url"])

                for start in range(0, len(pages), 4):
                    stop = min(start + 4, len(pages))
                    results = pool.map(load_page, range(start, stop))
                    for number in range(start + 1, stop + 1):
                        try:
                            media, content = next(results)
                        except p.SourceError as exc:
                            raise p.SourceError(f"第 {number} 页保存失败：{exc}") from exc
                        total += len(content)
                        if total > MAX_CHAPTER:
                            raise p.SourceError("章节超过 256 MB，无法保存")
                        name = f"{number:04d}.{IMAGE_TYPES[media]}"
                        book.writestr(name, content)
                        files.append((name, media))
                if item["mode"] == "text":
                    book.writestr("chapter.txt", item["text"].encode("utf-8"))
                book.writestr("mangjuan.json", json.dumps({**item, "files": files}, ensure_ascii=False))
            scratch.replace(path)
        finally:
            scratch.unlink(missing_ok=True)


