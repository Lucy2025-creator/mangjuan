"""Collect public release records from publishers' historical catalogs."""

import gzip
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import providers as p
import requests

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
GAGA = "https://gagagabunko.jp/lineup/"
KOD = "https://lanove.kodansha.co.jp/books/"
DASH = "https://dash.shueisha.co.jp/library/index/"
ACE = "https://web-ace.jp/"
DRE = "https://drecom-media.jp/"
OVERLAP = "https://over-lap.co.jp/Form/Product/ProductList.aspx"
TOBOOKS = "https://www.tobooks.jp/contents"
KIRAPO = "https://kirapo.jp/titles"
WEB_RELEASES = "https://lightnovel.jp/n/"
KADOKAWA = "https://www.kadokawa.co.jp/product/search/"
ALIVE_PLUS = p.KADO + "/label/alive-plus"
IRIS = "https://www.ichijinsha.co.jp/iris/title/"
GC = "https://gcnovels.jp/book"
ES_NOVEL = "https://earthstar-novel.com/book/"
SHINCHO_NEX = p.SHINCHO + "/series/nex/index.html"
SEVEN_SEAS = "https://sevenseasentertainment.com"
KODANSHA_US = "https://kodansha.us"
YEN_PRESS = "https://yenpress.com"
YEN_NOVELS = YEN_PRESS + "/genres?category=light-novels"
YEN_SERIES = r"/series/[a-z0-9][a-z0-9-]*/?"
YEN_TITLE = r"/titles/(\d{13})-([a-z0-9][a-z0-9-]*)"
ENGLISH_CATALOGS = {
    "sevenseas": ("Seven Seas 英文出版目录", SEVEN_SEAS + "/series-list/"),
    "kodansha-us": ("讲谈社英文出版目录", KODANSHA_US + "/wp-sitemap.xml"),
    "yenpress-novels": ("Yen Press 英文轻小说", YEN_NOVELS),
}
KADOKAWA_LABELS = {
    "mfbunkoj": ("MF 文库 J", 55),
    "dengeki": ("电击文库", 330),
    "fantasia": ("Fantasia 文库", 344),
    "sneaker": ("角川 Sneaker 文库", 154),
    "mfbooks": ("MF Books", 53),
    "famitsu": ("Fami 通文库", 197),
    "beans": ("角川 Beans 文库", 114),
    "ruby": ("角川 Ruby 文库", 236),
    "bslog": ("B's-LOG 文库", 178),
    "dengeki-novels": ("电击新文艺", 10003),
    "dragon-novels": ("Dragon Novels", 10001),
    "kadokawa-ace": ("角川 Comics Ace", 106),
    "kadokawa-ace-extra": ("角川 Comics Ace Extra", 107),
    "dengeki-comics": ("电击 Comics", 321),
    "dengeki-comics-ex": ("电击 Comics EX", 322),
    "dengeki-comics-next": ("电击 Comics NEXT", 323),
    "mf-alive": ("MF Comics Alive", 47),
    "mf-gene": ("MF Comics Gene", 50),
    "mf-flapper": ("MF Comics Flapper", 52),
    "harta": ("Harta Comics", 411),
    "beam-comics": ("Beam Comics", 180),
    "dragon-age": ("Dragon Comics Age", 164),
    "asuka-dx": ("Asuka Comics DX", 87),
    "asuka": ("Asuka Comics", 84),
    "asuka-cldx": ("Asuka Comics CL-DX", 86),
    "sylph": ("Sylph Comics", 151),
    "fleur": ("Fleur Comics", 200),
    "hu-comics": ("Hu Comics", 10002),
    "vamp-comics": ("Vamp Comics", 10004),
    "aokishi": ("青骑士 Comics", 10005),
}
CATALOGS = {
    "gagaga": ("Gagaga 文库", GAGA),
    "kodlanove": ("讲谈社轻小说文库", KOD),
    "dash": ("Dash X／Super Dash 文库", DASH),
    "youngace": ("Young Ace UP", ACE + "youngaceup/lineup/"),
    "shonenace": ("少年 Ace Plus", ACE + "shonenaceplus/lineup/"),
    "comicnewtype": ("Comic Newtype", ACE + "comicnewtype/lineup/"),
    "drenovels": ("DRE Novels", DRE + "drenovels/product"),
    "drecomics": ("DRE Comics", DRE + "drecomics/product"),
    "overlapbunko": ("Overlap 文库", OVERLAP + "?cat=BNK"),
    "overlapnovels": ("Overlap Novels", OVERLAP + "?cat=NVL"),
    "overlapnovelsf": ("Overlap Novels f", OVERLAP + "?cat=NVF"),
    "overlapcomics": ("Overlap 漫画书目", OVERLAP + "?cat=COM"),
    "estar": ("エブリスタ书籍化目录", p.ESTAR + "/publications"),
    "kirapo": ("Kirapo 漫画作品目录", KIRAPO),
    "kakupublished": ("lightnovel.jp · Kakuyomu 书籍化", WEB_RELEASES),
    "tobooks": ("TO Books", TOBOOKS),
    "essay": ("角川 Comic Essay 剧场", p.ESSAY + "/comics/"),
    "iris": ("一迅社文库 Iris", IRIS),
    "irisneo": ("一迅社 Iris NEO", IRIS + "2026/irisneo"),
    "gcnovels": ("GC Novels", GC),
    "gcnbunko": ("GCN 文库", GC + "?tag=paperback"),
    "sqexnovel": ("SQEX Novel", p.SQEX + "/sqexnovel/"),
    "esnovel": ("Earth Star Novel", ES_NOVEL),
    "saizensen": ("星海社 最前線／ツイ4", p.SAIZENSEN + "/comics/twi4/"),
    "shincho-nex": ("新潮文库 nex", p.SHINCHO + "/nex/"),
    "narou": ("小説家になろう · 书籍化标记", "https://yomou.syosetu.com/"),
    "aliveplus": ("カドコミ · アライブ＋连载目录", ALIVE_PLUS + "/contents"),
    "aliveplus-releases": ("カドコミ · アライブ＋卷册发行目录", ALIVE_PLUS + "/release"),
    **ENGLISH_CATALOGS,
    **{key: (name, f"{KADOKAWA}?label={label}") for key, (name, label) in KADOKAWA_LABELS.items()},
}
LINK = re.compile(r"(?:\.\./lineup/)?(\d{4})(\d{2})\.html#\d+")


def release(title, url, *, image="", date="", author="", kind="novel"):
    return [title, url, kind, image, date, author]


def publication_date(text):
    found = re.search(r"(\d{4})年\s*(\d{1,2})月", text)
    return f"{found[1]}-{int(found[2]):02d}" if found else ""


def kadocomi_label_records(source, endpoint):
    start = CATALOGS[source][1]

    def fetch_page(number):
        url = start if number == 1 else f"{start}?p={number}"
        tree = p.retry_temporary(p.page, url, timeout=(5, 15), redirects=False)
        try:
            data = json.loads(tree.xpath('string(//script[@id="__NEXT_DATA__"])'))
            queries = data["props"]["pageProps"]["dehydratedState"]["queries"]
            query = next(query for query in queries if query["queryKey"][0] == endpoint)
            _, params = query["queryKey"]
            payload = query["state"]["data"]
            total, size = payload["total"], params["limit"]
            rows = payload["result"]
            offset = size * (number - 1)
            if size <= 0 or total <= offset or params["offset"] != offset or len(rows) != min(size, total - offset):
                raise ValueError("分页数量不一致")
            return (total, size, params["labelId"]), rows
        except (KeyError, StopIteration, TypeError, ValueError) as exc:
            raise p.SourceError(f"カドコミ第 {number} 页目录数据无效：{exc}") from exc

    metadata, rows = fetch_page(1)
    total, size, _ = metadata
    page_count = (total + size - 1) // size
    with ThreadPoolExecutor(3) as pool:
        for current, batch in pool.map(fetch_page, range(2, page_count + 1)):
            if current != metadata:
                raise p.SourceError("カドコミ目录在分页期间已变化")
            rows.extend(batch)
    if len({row.get("id") for row in rows if row.get("id")}) != total:
        raise p.SourceError("カドコミ目录缺少条目编号或含有重复条目")
    return rows


def aliveplus_series():
    rows = []
    for record in kadocomi_label_records("aliveplus", "/api/series/:labelId"):
        code, title = record.get("code", ""), record.get("title", "").strip()
        path = f"/detail/{code}"
        if not title or not re.fullmatch(p.KADO_WORK, path):
            raise p.SourceError("アライブ＋连载目录缺少题名或作品编号")
        authors = "、".join(author["name"] for author in record.get("authors", []) if author.get("name"))
        rows.append(release(title, p.KADO + path, image=record.get("thumbnail", ""), author=authors, kind="comic"))
    return rows


def aliveplus_releases():
    rows = []
    for record in kadocomi_label_records("aliveplus-releases", "/api/comics/:labelId/new"):
        title = record.get("title", "").strip()
        released = record.get("release", "")
        stores = {store["code"]: store["url"] for store in record.get("stores", [])}
        bookwalker = urlsplit(stores.get("book_walker", ""))
        code = parse_qs(bookwalker.query).get("ecode", [""])[0]
        dmm = urlsplit(stores.get("dmm_books", ""))
        product = parse_qs(dmm.query).get("lurl", [""])[0]
        kadokawa = urlsplit(stores.get("kadokawa_store", ""))
        if (bookwalker.scheme, bookwalker.netloc, bookwalker.path) == ("https", "bookwalker.jp", "/web_rd/") and re.fullmatch(r"[0-9A-Z]{20}", code):
            url = f"https://bookwalker.jp/web_rd/?ecode={code}"
        elif (dmm.scheme, dmm.netloc) == ("https", "al.dmm.com") and re.fullmatch(r"https://book\.dmm\.com/product/\d+/[a-z0-9]+/", product):
            url = product
        elif kadokawa.scheme in {"http", "https"} and kadokawa.netloc == "store.kadokawa.co.jp" and re.fullmatch(r"/shop/g/g[0-9]{12}/?", kadokawa.path):
            url = "https://store.kadokawa.co.jp" + kadokawa.path.rstrip("/") + "/"
        else:
            raise p.SourceError(f"アライブ＋没有给出卷册的具体商品页：{title}")
        if not title or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", released):
            raise p.SourceError("アライブ＋卷册目录缺少题名或发行日期")
        rows.append(release(title, url, image=record.get("thumbnail", ""), date=date.fromisoformat(released).isoformat(), kind="comic"))
    if len({row[1] for row in rows}) != len(rows):
        raise p.SourceError("アライブ＋卷册目录包含重复的商品链接")
    return rows


def seven_seas_catalog():
    novels = set()
    prefix = re.escape(SEVEN_SEAS) + r"/series/[a-z0-9-]+/"
    for imprint in ("airship", "danmei"):
        url = f"{SEVEN_SEAS}/series-{imprint}/"
        tree = p.retry_temporary(p.page, url, timeout=(5, 12), redirects=False)
        links = {href for href in tree.xpath('//a[@href]/@href') if re.fullmatch(prefix, href)}
        if not links:
            raise p.SourceError(f"Seven Seas 没有返回 {imprint} 的目录链接")
        novels.update(links)
    url = ENGLISH_CATALOGS["sevenseas"][1]
    tree = p.retry_temporary(p.page, url, timeout=(5, 12), redirects=False)
    rows = {}
    for link in tree.xpath('//table//a[@href]'):
        href = link.get("href")
        title = p.value(link, ".")
        if re.fullmatch(prefix, href) and title:
            is_novel = href in novels or re.search(r"\((?:Light )?Novel\)", title, re.IGNORECASE)
            rows[href] = release(title, href, kind="novel" if is_novel else "comic")
    return list(rows.values())


def kodansha_us_catalog():
    from index_sources import download, sitemap, title_from_slug

    maps = sitemap(download(ENGLISH_CATALOGS["kodansha-us"][1]))
    allowed = re.escape(KODANSHA_US) + r"/wp-sitemap-catalog-(?:series|volumes)-\d+\.xml"
    rows = {}
    for xml in (url for url in maps if re.fullmatch(allowed, url)):
        for url in sitemap(download(xml)):
            match = re.fullmatch(re.escape(KODANSHA_US) + r"/series/([a-z0-9-]+)/(?:volume-(\d+(?:-\d+)?)/)?", url)
            if not match:
                continue
            slug, volume = match.groups()
            kind = "novel" if re.search(r"(?:^|-)novels?(?:-|$)", slug) else "comic"
            title = title_from_slug(slug)
            rows[url] = release(f"{title} {volume}" if volume else title, url, kind=kind)
    return list(rows.values())


def yen_catalog_series():
    rows = {}
    with requests.Session() as session:
        tree = p.retry_temporary(p.page, YEN_NOVELS, session=session, timeout=(6, 18), redirects=False)
        session.headers["X-Requested-With"] = "XMLHttpRequest"
        cursors = set()
        while True:
            for card in tree.xpath('//a[contains(concat(" ",normalize-space(@class)," ")," hovered-p ")]'):
                parts = urlsplit(card.get("href", ""))
                title = p.value(card, ".")
                if (not parts.netloc and re.fullmatch(YEN_SERIES, parts.path) and title):
                    url = YEN_PRESS + parts.path.rstrip("/")
                    rows.setdefault(url, release(title, url, image=p.cover(card, YEN_PRESS)))
            next_page = p.value(tree, '//a[contains(concat(" ",normalize-space(@class)," ")," show-more ")]/@data-url')
            if not next_page:
                break
            if not re.fullmatch(r"/genres/get_more\?category=light-novels&next_ord=\d+", next_page) or next_page in cursors:
                raise p.SourceError("Yen Press 返回异常的书目分页")
            cursors.add(next_page)
            for attempt in range(3):
                try:
                    tree = p.page(YEN_PRESS + next_page, session=session, referer=YEN_NOVELS,
                                  timeout=(6, 15), redirects=False)
                    break
                except p.SourceError as exc:
                    if attempt == 2 or str(exc) not in {"SSLError", "ConnectionError", "ReadTimeout", "HTTP 500", "HTTP 502", "HTTP 503"}:
                        raise p.SourceError(f"Yen Press 在 {len(rows)} 个系列后无法继续分页：{exc}") from exc
    return list(rows.values())


def yen_novel_volumes(series):
    url = series[1]
    tree = p.retry_temporary(p.page, url, timeout=(6, 14), redirects=False)
    if " | Novels | Yen Press" not in p.value(tree, "//title"):
        raise p.SourceError("系列页面没有标为小说")
    rows = {}
    for card in tree.xpath('//a[contains(concat(" ",normalize-space(@class)," ")," hovered-shadow ")]'):
        address = card.get("href", "")
        title = p.value(card, ".//p")
        if not title or not re.fullmatch(YEN_TITLE, address):
            continue
        if re.search(r"(?:\bserial\b|\bchapter\s+\d|\b(?:prologue|epilogue)\b)", title, re.I):
            continue
        rows.setdefault(address, release(title, YEN_PRESS + address, image=p.cover(card, YEN_PRESS)))
    return list(rows.values())


def yen_press_novels():
    series = yen_catalog_series()
    if not series:
        raise p.SourceError("Yen Press 没有返回小说系列")
    print(f"Yen Press 轻小说系列：{len(series)}", flush=True)
    rows = {row[1]: row for row in series}
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {pool.submit(yen_novel_volumes, row): row[1] for row in series}
        for job in as_completed(jobs):
            try:
                for row in job.result():
                    rows[row[1]] = row
            except p.SourceError as exc:
                print(f"Yen Press {jobs[job]}: {exc}", flush=True)
    return list(rows.values())


def date_yen_volumes(path, limit):
    data = json.loads(gzip.decompress(path.read_bytes()))
    rows = data["yenpress-novels"]
    candidates = [row for row in rows if not row[4] and re.fullmatch(YEN_TITLE, urlsplit(row[1]).path)]
    candidates.sort(key=lambda row: (not bool(re.search(r"-vol-0?1(?:-|$)", row[1])), row[1]))

    def update_date(row):
        tree = p.retry_temporary(p.page, row[1], timeout=(6, 13), redirects=False)
        if not p.value(tree, "//h1") or not p.value(tree, "//title").endswith(" | Yen Press"):
            raise p.SourceError("出版社未返回小说卷册详情")
        isbn = urlsplit(row[1]).path.split("/")[-1].split("-", 1)[0]
        details = tree.xpath(f'//span[normalize-space(.)="ISBN"]/following-sibling::p[normalize-space(.)="{isbn}"]'
                             '/parent::div/parent::div')
        for panel in details:
            text = p.value(panel, './/span[normalize-space(.)="Release Date"]/following-sibling::p')
            if text:
                row[4] = datetime.strptime(text, "%b %d, %Y").date().isoformat()
                return
            for ancestor in list(panel.iterancestors())[:3]:
                dates = ancestor.xpath('.//span[normalize-space(.)="Release Date"]/following-sibling::p')
                if len(dates) == 1:
                    row[4] = datetime.strptime(p.value(dates[0], "."), "%b %d, %Y").date().isoformat()
                    return
        raise p.SourceError("该 ISBN 没有发行日期")

    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {pool.submit(update_date, row): row[1] for row in candidates[:limit]}
        for job in as_completed(jobs):
            try:
                job.result()
            except (p.SourceError, ValueError) as exc:
                print(f"Yen Press {jobs[job]}: {exc}", flush=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8")))
    temporary.replace(path)
    print(f"Yen Press 发行日期：{sum(bool(row[4]) for row in rows)} / {len(rows)} 条目录", flush=True)


def narou_catalog():
    filters = {"word": "書籍化", "keyword": 1, "order": "old", "lim": 500}
    count, first = p.narou_entries(**filters)
    if not 0 < count <= 2500:
        raise p.SourceError("小説家になろう的书籍化标记超出 API 可遍历范围")
    rows = list(first)
    for start in range(501, count + 1, 500):
        _, entries = p.narou_entries(**filters, st=start)
        rows.extend(entries)
    if len({row[1] for row in rows}) != count:
        raise p.SourceError("小説家になろう目录有遗漏或重复")
    _, highlights = p.narou_entries(ncode="n2267be-n9669bk-n4830bu-n6316bn-n3009bk-n0537fu-n8611bv-n4185ci-n6093en")
    return list({url: release(title, url, date=issued, author=author)
                 for title, url, author, issued in rows + highlights}.values())


def shincho_nex():
    rows = {}
    for offset in range(0, 2000, 20):
        params = {"query": "", "start": offset}
        tree = p.retry_temporary(p.page, SHINCHO_NEX, params=params, timeout=(5, 12), redirects=False)
        cards = tree.xpath('//div[@class="mod-itemA" and not(ancestor::section[@id="special"])]'
                           '/a[.//h3[@class="mod-itemA__title"]]')
        count = 0
        for card in cards:
            target = p.absolute(SHINCHO_NEX, card.get("href"))
            if not re.fullmatch(re.escape(p.SHINCHO) + r"/book/\d{6}/", target):
                continue
            title = p.value(card, './/h3[@class="mod-itemA__title"]')
            issued = re.match(r"\d{4}/\d{2}", p.value(card, './/*[@class="mod-date"]'))
            if target in rows:
                raise p.SourceError("新潮文库的分页出现重复书目")
            rows[target] = release(title, target, image=p.cover(card, SHINCHO_NEX),
                                   date=issued[0].replace("/", "-") if issued else "",
                                   author=p.value(card, './/*[@class="mod-itemA__name"]'))
            count += 1
        if not count:
            raise p.SourceError(f"新潮文库第 {offset // 20 + 1} 页没有书目")
        links = [parse_qs(p.urlsplit(href).query).get("start", []) for href in tree.xpath('//a[contains(@href,"#result-list")]/@href')]
        if [str(offset + 20)] not in links:
            return list(rows.values())
    raise p.SourceError("新潮文库分页超过预期")


def saizensen_catalog():
    from index_sources import sitemap

    urls = set()
    for suffix in ("sai-zen-sen_sitemap.xml", "diff_sitemap.xml"):
        map_url = p.SAIZENSEN + "/" + suffix
        raw = p.retry_temporary(p.fetch, map_url, timeout=(5, 15), max_bytes=12_000_000).content
        urls.update(url for url in sitemap(raw) if re.fullmatch(re.escape(p.SAIZENSEN) + p.SAI_WORK, url))
    rows = {}
    for path in ("/comics/", "/comics/twi4/"):
        tree = p.retry_temporary(p.page, p.SAIZENSEN + path)
        for anchor in tree.xpath('//h2[@class="work-nav__title"]/a | //a[@title and .//img]'):
            url = p.absolute(p.SAIZENSEN, anchor.get("href"))
            title = anchor.get("title") or p.value(anchor, ".")
            if url != p.SAIZENSEN + "/comics/twi4/" and title and re.fullmatch(re.escape(p.SAIZENSEN) + p.SAI_WORK, url):
                rows[url] = release(title, url, image=p.cover(anchor, p.SAIZENSEN), kind="comic")

    def archived_work(url):
        try:
            tree = p.retry_temporary(p.page, url, timeout=(5, 10))
        except p.SourceError as exc:
            if str(exc) in {"HTTP 404", "HTTP 410"}:
                return None
            raise
        title = p.value(tree, '//meta[@property="og:title"]/@content').split(" | ")[0]
        if title and p.saizensen_chapters(tree, url):
            return release(title, url, kind="comic", image=p.value(tree, '//meta[@property="og:image"]/@content'))
        return None

    failures = {}
    with ThreadPoolExecutor(4) as pool:
        jobs = {pool.submit(archived_work, url): url for url in sorted(urls - rows.keys())}
        for job in as_completed(jobs):
            try:
                row = job.result()
            except p.SourceError as exc:
                failures[jobs[job]] = str(exc)
            else:
                if row:
                    rows[row[1]] = row
    for url, error in failures.items():
        print(f"saizensen: 历史条目未返回页面 {url} ({error})", flush=True)
    return list(rows.values())


def iris_catalog(label):
    index = p.page(IRIS)
    archive = re.compile(re.escape(IRIS) + r"(\d{4})/iris/?")
    years = sorted({match[1] for href in index.xpath('//a[contains(@class,"c-taglist__link")]/@href')
                    if (match := archive.fullmatch(href))})
    if not years:
        raise p.SourceError("一迅社目录没有返回年度链接")
    rows = {}
    for year in years:
        prefix = f"{IRIS}{year}/{label}"
        url = prefix
        visited = set()
        while url:
            if url in visited:
                raise p.SourceError("一迅社目录分页出现循环")
            visited.add(url)
            tree = p.retry_temporary(p.page, url, timeout=(5, 12))
            for card in tree.xpath('//article[@class="c-title-card"]'):
                anchor = card.xpath('.//a[contains(@class,"c-title-card__visual")]')
                title = p.value(card, './/*[contains(@class,"c-title-card__title")]')
                if not anchor or not title:
                    continue
                target = anchor[0].get("href", "")
                if not re.fullmatch(re.escape(IRIS) + r"[a-zA-Z0-9_-]+/", target):
                    raise p.SourceError("一迅社目录的作品链接格式变化")
                day = re.match(r"(\d{4})\.(\d{1,2})\.\d{1,2}", p.value(card, './/*[@class="c-title-card__day"]'))
                date = f"{day[1]}-{int(day[2]):02d}" if day else ""
                author = p.value(card, '(.//*[contains(@class,"c-creators__link")])[1]')
                rows[target] = release(title, target, image=p.cover(anchor[0], IRIS), date=date, author=author)
            url = p.value(tree, '//a[@class="next page-numbers"]/@href')
            if url and not re.fullmatch(re.escape(prefix) + r"/page/[1-9]\d*/", url):
                raise p.SourceError("一迅社目录的下一页格式变化")
    return list(rows.values())


def kadokawa_page(page=1, size=100, **filters):
    data = {"pageno": page, "pageno_book": page, "pageno_media": page, "size": size, **filters}
    for attempt in range(3):
        try:
            with requests.post(KADOKAWA, data=data, timeout=(5, 18), allow_redirects=False,
                               headers={"X-Requested-With": "XMLHttpRequest", "Referer": KADOKAWA,
                                        "User-Agent": p.USER_AGENT}) as response:
                response.raise_for_status()
                payload = response.json()
                return payload["count_raw"]["all"], payload["result"]["all"]
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            if attempt == 2:
                raise p.SourceError(f"角川目录第 {page} 页读取失败（{type(exc).__name__}）") from exc


def kadokawa_product(record):
    category = record.get("category_id")
    if category not in (12, 13) or not re.fullmatch(r"\d{12}", str(record.get("itemCode", ""))):
        return None
    title = record.get("title", "").strip()
    if not title:
        return None
    url = f"https://www.kadokawa.co.jp/product/{record['itemCode']}/"
    released = record.get("release_date") or ""
    thumbnail = record.get("bookCoverUrl") or ""
    trial = record.get("trial_reading_url") or ""
    if not re.fullmatch(r"https://bookwalker\.jp/de[a-f0-9-]{36}/\?[^#]*\bsample=1(?:&[^#]*)?", trial):
        trial = ""
    return [*release(title, url, image=thumbnail, date=released[:7] if re.match(r"\d{4}-\d\d", released) else "",
                     author=record.get("person") or "", kind="novel" if category == 12 else "comic"), trial]


def kadokawa_catalog(key):
    label = KADOKAWA_LABELS[key][1]
    total, first = kadokawa_page(size=100, label=label)
    if not first or total < len(first):
        raise p.SourceError("角川目录没有返回有效的分页数据")
    size = len(first)
    count = (total + size - 1) // size
    rows = {record["itemCode"]: record for record in first}
    for page in range(2, count + 1):
        current_total, batch = kadokawa_page(page, size, label=label)
        if current_total != total or len(batch) != min(size, total - size * (page - 1)):
            raise p.SourceError(f"角川目录第 {page} 页数量不一致")
        rows.update((record["itemCode"], record) for record in batch)
    if len(rows) != total:
        raise p.SourceError("角川目录出现重复记录，请重新采集")
    return [row for record in rows.values() if (row := kadokawa_product(record))]


def kadokawa_search(query):
    _, records = kadokawa_page(kw=query, size=100)
    rows = []
    for record in records:
        product = kadokawa_product(record)
        if product:
            title, url, kind, image, released, author, trial = product
            rows.append({**p.result(title, url, kind, image=image, author=author, read=trial,
                                    access="preview" if trial else "work"), "released": released})
    return rows


def gagaga():
    rows = {}
    for path, encoding in (("indexOld.html", "cp932"), ("index.html", "utf-8")):
        data = p.fetch(GAGA + path, timeout=(6, 15)).content
        tree = p.html.fromstring(data, parser=p.html.HTMLParser(encoding=encoding))
        for a in tree.xpath('//a[@href]'):
            target = a.get("href")
            match = LINK.fullmatch(target)
            if not match:
                continue
            paragraph = a.find("p")
            title = " ".join((paragraph.text or "").split()) if paragraph is not None else p.value(a, ".")
            if title:
                year, month = match.groups()
                url = p.absolute(GAGA, target)
                rows[url] = release(title, url, image=p.cover(a, GAGA), date=f"{year}-{month}")
    return list(rows.values())


def kodansha():
    tree = p.page(KOD, timeout=(6, 15))
    years = sorted(set(tree.xpath('//input[@name="year"]/@value')))
    if not years or years[0] != "2011":
        raise p.SourceError("讲谈社历史年份目录发生变化")

    def from_year(year):
        page = p.page(KOD, params={"year": year}, timeout=(6, 15))
        rows = []
        for a in page.xpath('//a[.//p[@class="book-title"]]'):
            url = p.absolute(KOD, a.get("href"))
            match = re.search(r"/books/(\d{4})/(\d+)/\d+\.html$", url)
            if match and match[1] == year:
                title = p.value(a, './/p[@class="book-title"]')
                if not title:
                    detail = p.page(url, timeout=(5, 12))
                    heading = p.series_name(detail).split("｜")
                    title = heading[1].strip() if len(heading) >= 3 else ""
                if not title:
                    raise p.SourceError(f"讲谈社条目缺少书名 {url}")
                rows.append(release(title, url, image=p.cover(a, KOD),
                                    date=f"{year}-{int(match[2]):02d}", author=p.value(a, './/p[@class="author"]')))
        if not rows:
            raise p.SourceError(f"讲谈社 {year} 年目录没有条目")
        return rows

    with ThreadPoolExecutor(4) as pool:
        return [row for year in pool.map(from_year, years) for row in year]


def walk_catalog(start, next_link, extract, *, secure=False):
    url = start
    visited = set()
    rows = {}
    while url:
        if url in visited:
            raise p.SourceError(f"目录分页循环 {url}")
        visited.add(url)
        for attempt in range(3):
            try:
                tree = p.page(url, timeout=(6, 16))
                break
            except p.SourceError:
                if attempt == 2:
                    raise
        for row in extract(tree, url):
            rows[row[1]] = row
        link = p.value(tree, next_link)
        if secure and link.startswith("http://"):
            link = "https://" + link[7:]
        next_url = p.absolute(url, link)
        url = next_url if p.urlsplit(next_url).hostname == p.urlsplit(start).hostname else ""
    return list(rows.values())


def gc_catalog(start):
    def extract(tree, _):
        for card in tree.xpath('//div[@class="book-title"]'):
            target = p.value(card, "./h3/a/@href")
            title = p.value(card, "./h3/a")
            if not title or not re.fullmatch(re.escape(GC) + r"/\d+", target):
                continue
            published = p.value(card, "./time/@datetime")
            cover_url = p.value(card.getparent(), "(.//img/@src)[1]")
            yield release(title, target, date=published[:7], image=p.absolute(GC, cover_url),
                          author=p.value(card, "(./ul[@class='author']/li/a)[1]"))

    return walk_catalog(start, '//a[@rel="next"]/@href', extract)


def sqex_catalog():
    rows = {}
    for year in range(2021, date.today().year + 1):
        url = f"{p.SQEX}/sqexnovel/novel/{year}.html"
        tree = p.retry_temporary(p.page, url)
        for card in tree.xpath('//li[./div[@class="novel_body"]]'):
            title = p.value(card, ".//h4")
            image = p.value(card, './/div[@class="novel_img"]/img/@data-src')
            isbn = re.search(r"/(97[89]\d{10})\.jpg(?:\?|$)", image)
            if not title or not isbn:
                continue
            trial = p.absolute(url, p.value(card, './/a[starts-with(@href,"/sqexnovel/tameshiyomi/")]/@href'))
            if not re.fullmatch(re.escape(p.SQEX) + p.SQEX_SAMPLE, trial):
                trial = ""
            published = re.search(r"(\d{4})/(\d{1,2})/\d{1,2}",
                                  p.value(card, './/div[@class="sale_date"]/span[1]'))
            date_code = f"{published[1]}-{int(published[2]):02d}" if published else str(year)
            product = f"{p.SQEX}/top/comics/detail/{isbn[1]}/"
            rows[product] = [*release(title, product, date=date_code, image=p.absolute(url, image),
                                      author=p.value(card, './/p[@class="artist"]/text()[1]')), trial]
    return list(rows.values())


def earthstar_novel_catalog():
    def series(tree, _):
        return [(target, target) for target in tree.xpath('//a[contains(@class,"c-card06__main")]/@href')
                if re.fullmatch(re.escape(ES_NOVEL) + r"detail/[a-zA-Z0-9_-]+/", target)]

    books = walk_catalog(ES_NOVEL, '//a[contains(@href,"/book/page/") and normalize-space(.)="次のページ"]/@href', series)

    def volumes(entry):
        target = entry[1]
        try:
            tree = p.retry_temporary(p.page, target, timeout=(5, 13))
        except p.SourceError as exc:
            if str(exc) == "HTTP 404":
                return []
            raise
        rows = []
        for card in tree.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," c-card01 ")]'):
            url = p.value(card, './/a[contains(@class,"c-card01__main")]/@href')
            title = p.value(card, './/*[contains(@class,"c-card01__head")]')
            if not title or not re.fullmatch(r"https://earthstar-novel\.com/vol/detail/[a-zA-Z0-9_-]+/", url):
                continue
            rows.append(release(title, url, image=p.cover(card, target), date=publication_date(p.value(card, './/*[contains(@class,"c-card01__txt") and contains(.,"発売日")]')),
                                author=p.value(card, '(.//*[contains(@class,"c-card01__info-txt-in")])[1]')))
        return rows or [release(p.series_name(tree).split(" | ")[0], target)]

    with ThreadPoolExecutor(4) as pool:
        return list({row[1]: row for part in pool.map(volumes, books) for row in part}.values())


def dash():
    def extract(tree, url):
        rows = []
        for a in tree.xpath('//a[starts-with(@href,"/bookDetail/index/") and .//img[@alt]]'):
            title = p.value(a, './/img/@alt')
            detail = p.value(a.getparent().getparent(), './/p')
            author = p.value(a.getparent().getparent(), '(.//span[contains(normalize-space(.),"著者")])[1]')
            if title:
                rows.append(release(title, p.absolute(DASH, a.get("href")), image=p.cover(a, DASH),
                                    date=publication_date(detail), author=author))
        return rows

    return walk_catalog(DASH, '//a[contains(normalize-space(.),"次の20件")]/@href', extract)


def essay_catalog():
    start = CATALOGS["essay"][1]

    def extract(tree, url):
        rows = []
        for link in tree.xpath('//a[contains(@class,"thum-list__link")][.//img[@alt]]'):
            target = p.absolute(url, link.get("href"))
            if not re.fullmatch(re.escape(p.ESSAY) + p.ESSAY_WORK, target):
                continue
            title = p.value(link, ".//img/@alt")
            if title:
                rows.append(release(title, target, kind="comic", image=p.cover(link, p.ESSAY)))
        return rows

    return walk_catalog(start, '//li[contains(@class,"pager-btn__item _next")]/a/@href', extract)


def web_ace(slug):
    start = f"{ACE}{slug}/lineup/"

    def extract(tree, url):
        rows = []
        for a in tree.xpath('//a[starts-with(@href,"https://comic-walker.com/detail/")]'):
            title = (p.value(a, './/*[contains(@class,"title")]') or p.value(a, './/img/@alt')).strip()
            if title:
                rows.append(release(title, a.get("href"), image=p.cover(a, ACE), kind="comic"))
        return rows

    rows = {}
    tree = p.page(start)
    sections = {start + name + ".html" for name in re.findall(r'/lineup/(series(?:_ends)?|oneshot|other)\.html', p.html.tostring(tree, encoding="unicode"))}
    for section in sorted(sections or {start}):
        for row in walk_catalog(section, '//a[contains(@class,"c-pager__item--link") and contains(.,"次へ")]/@href', extract):
            rows[row[1]] = row
    return list(rows.values())


def dre_catalog(source, kind):
    url = CATALOGS[source][1]
    tree = p.page(url)
    years = sorted(set(tree.xpath('//select[@name="y"]/option/@value')))
    if not years or years[0] != "2022":
        raise p.SourceError("DRE 历史年份目录发生变化")
    rows = {}
    for year in years:
        page = p.page(url, params={"y": year}, timeout=(6, 16))
        for a in page.xpath('//a[contains(@class,"comicProductList_item")]'):
            title = p.value(a, './/*[contains(@class,"bookColumn__title")]')
            date = publication_date(p.value(a, './/*[contains(@class,"productColumn__infoValue")][1]'))
            target = p.absolute(url, a.get("href"))
            if title and target and date.startswith(year):
                rows[target] = release(title, target, image=p.cover(a, url), kind=kind,
                                       date=date, author=p.value(a, './/*[contains(@class,"comicProductList_author")][1]'))
    return list(rows.values())


def overlap_catalog(category, first_year, kind="novel"):
    start = f"{OVERLAP}?cat={category}"

    def from_list(year=""):
        filters = {"cat": category}
        if year:
            filters.update(sellfrom_y=year, sellfrom_m=1, sellto_y=year, sellto_m=12)
        root = p.page(OVERLAP, params=filters, timeout=(6, 16))
        last = max((int(parse_qs(p.urlsplit(link).query)["pno"][0])
                    for link in root.xpath('//a[contains(@href,"pno=")]/@href')), default=1)
        for number in range(1, last + 1):
            tree = root if number == 1 else p.page(OVERLAP, params={**filters, "pno": number}, timeout=(6, 16))
            for card in tree.xpath('//li[@class="product-card"]'):
                title = p.value(card, './/p[@class="product-card__title"]')
                match = re.search(r"/product/0/(\d{13})/", p.value(card, "./a/@href"))
                if title and match:
                    target = p.absolute(start, f"/Form/Product/ProductDetail.aspx?pid={match[1]}")
                    yield release(title, target, image=p.cover(card, start), date=str(year), kind=kind)

    rows = {row[1]: row for row in from_list()}
    for year in range(first_year, date.today().year + 1):
        for row in from_list(year):
            if row[1] in rows:
                rows[row[1]][4] = row[4]
    return list(rows.values())


def estar_catalog():
    start = CATALOGS["estar"][1]
    tree = p.page(start)
    years = sorted({match[1] for link in tree.xpath('//a[starts-with(@href,"/publications?year=")]/@href')
                    if (match := re.fullmatch(r"/publications\?year=(\d{4})", link))})
    if not years or years[0] != "2007":
        raise p.SourceError("エブリスタ历史年份目录发生变化")
    rows = {}
    for year in sorted(set(years) | {str(date.today().year)}):
        tree = p.page(start, params={"year": year}, timeout=(6, 16))
        for a in tree.xpath('//a[starts-with(@href,"/publications/") and .//h2]'):
            meta = p.value(a, './/div[@class="meta"]')
            match = re.fullmatch(r"(小説|コミック)・(\d{1,2})/\d{1,2}発売", meta)
            title = p.value(a, ".//h2")
            if match and title:
                url = p.absolute(start, a.get("href"))
                rows[url] = release(title, url, image=p.value(a, './/meta[@itemprop="url"]/@content'),
                                    date=f"{year}-{int(match[2]):02d}", kind="comic" if match[1] == "コミック" else "novel")
    return list(rows.values())


def kirapo_catalog():
    tree = p.page(KIRAPO)
    facets = tree.xpath('//a[contains(@href,"/titles?label=") or contains(@href,"/titles?category=") or contains(@href,"/titles?genre=")]/@href')
    rows = {}
    for url in dict.fromkeys(facets):
        tree = p.page(url, timeout=(6, 16))
        for a in tree.xpath('//a[contains(@href,"/titles/") and .//img[@alt]]'):
            target = p.absolute(url, a.get("href"))
            title = p.value(a, ".//img/@alt")
            if title and re.fullmatch(r"/[a-z]+/titles/[-\w]+", p.urlsplit(target).path):
                rows[target] = release(title, target, image=p.cover(a, url), kind="comic")
    return list(rows.values())


def kaku_published():
    tree = p.page(WEB_RELEASES)
    rows = {}
    for a in tree.xpath('//li//a[starts-with(@href,"https://kakuyomu.jp/works/")]'):
        url = a.get("href")
        title = re.sub(r"\s*\(カクヨム\)$", "", p.value(a, "."))
        if title == "カクヨム":
            title = p.value(a.getparent(), ".//img/@alt")
        if title and re.fullmatch(r"https://kakuyomu\.jp/works/\d+", url):
            rows[url] = release(title, url)
    return list(rows.values())


def to_books_catalog():
    def extract(tree, url):
        rows = []
        for card in tree.xpath('//a[contains(@class,"search_ul_a")]'):
            title = p.value(card, './/h2[@class="search_ul_ttl"]')
            target = p.absolute(url, card.get("href"))
            category = p.value(card, './/*[contains(@class,"search_ul_tag1")]')
            date_text = p.value(card, '(.//b[contains(.,"発売日")]/..)[1]')
            date = publication_date(date_text)
            if not date:
                m = re.search(r"(\d{4})[/.-](\d{1,2})[/.-]\d{1,2}", date_text)
                if m:
                    date = f"{m[1]}-{int(m[2]):02d}"
            if title and re.fullmatch(r"https://www\.tobooks\.jp/contents/\d+", target):
                rows.append(release(title, target, date=date, kind="comic" if "マンガ" in category or "コミック" in category else "novel"))
        return rows

    def collect(category):
        start = TOBOOKS + "?sp%5B" + category + "%5D=1"
        return walk_catalog(start, '//a[@rel="next"]/@href', extract, secure=True)

    with ThreadPoolExecutor(3) as pool:
        return list({row[1]: row for part in pool.map(collect, ("lightnovel", "comic", "bunko")) for row in part}.values())


def update(keys):
    collectors = {"gagaga": gagaga, "kodlanove": kodansha, "dash": dash,
                  "youngace": lambda: web_ace("youngaceup"), "shonenace": lambda: web_ace("shonenaceplus"),
                  "comicnewtype": lambda: web_ace("comicnewtype"),
                  "drenovels": lambda: dre_catalog("drenovels", "novel"),
                  "drecomics": lambda: dre_catalog("drecomics", "comic"),
                  "overlapbunko": lambda: overlap_catalog("BNK", 2013),
                  "overlapnovels": lambda: overlap_catalog("NVL", 2015),
                  "overlapnovelsf": lambda: overlap_catalog("NVF", 2019),
                  "overlapcomics": lambda: overlap_catalog("COM", 2016, "comic"),
                  "estar": estar_catalog, "kirapo": kirapo_catalog, "kakupublished": kaku_published,
                  "tobooks": to_books_catalog, "essay": essay_catalog,
                  "iris": lambda: iris_catalog("iris"), "irisneo": lambda: iris_catalog("irisneo"),
                  "gcnovels": lambda: gc_catalog(GC), "gcnbunko": lambda: gc_catalog(GC + "?tag=paperback"),
                  "sqexnovel": sqex_catalog, "esnovel": earthstar_novel_catalog,
                  "saizensen": saizensen_catalog, "shincho-nex": shincho_nex, "narou": narou_catalog,
                  "sevenseas": seven_seas_catalog, "kodansha-us": kodansha_us_catalog,
                  "yenpress-novels": yen_press_novels,
                  "aliveplus": aliveplus_series, "aliveplus-releases": aliveplus_releases,
                  **{key: lambda key=key: kadokawa_catalog(key) for key in KADOKAWA_LABELS}}
    path = ROOT / "publisher-catalogs.json.gz"
    data = json.loads(gzip.decompress(path.read_bytes())) if path.exists() else {}
    with ThreadPoolExecutor(4) as pool:
        jobs = {key: pool.submit(collectors[key]) for key in keys}
        for key, job in jobs.items():
            try:
                rows = job.result()
                if not rows:
                    raise p.SourceError("没有解析到作品")
            except (p.SourceError, ValueError) as exc:
                print(f"{key}: {exc}", flush=True)
                continue
            if key == "yenpress-novels":
                previous_dates = {row[1]: row[4] for row in data.get(key, []) if row[4]}
                for row in rows:
                    row[4] = row[4] or previous_dates.get(row[1], "")
                rows = list({row[1]: row for row in data.get(key, []) + rows}.values())
            data[key] = rows
            print(f"{key}: {len(rows)}", flush=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8")))
            temporary.replace(path)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="*", choices=[*CATALOGS, "all"])
    parser.add_argument("--yen-date-limit", type=int, default=0, help="复查指定数量的 Yen Press 卷册发行日期")
    args = parser.parse_args()
    if args.yen_date_limit < 0:
        parser.error("--yen-date-limit 必须为非负整数")
    if args.sources or not args.yen_date_limit:
        update(CATALOGS if not args.sources or "all" in args.sources else args.sources)
    if args.yen_date_limit:
        date_yen_volumes(ROOT / "publisher-catalogs.json.gz", args.yen_date_limit)

