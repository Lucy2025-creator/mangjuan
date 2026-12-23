"""Browser acceptance walkthrough v2: search → directory → cold load → jump → slow network
→ chapter end/continuation → back → reload → single-chapter work (all 16 pages)."""
import asyncio
import json
import pathlib
import time
from urllib.parse import quote, unquote

from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8765"
SHOTS = pathlib.Path("audit-shots")
SHOTS.mkdir(exist_ok=True)
REPORT = []

STATE = """() => ({
  page: (document.querySelector('#page-number')?.value || ''),
  loading: (document.querySelector('#page-loading')?.textContent || ''),
  busy: document.querySelector('#pages')?.getAttribute('aria-busy'),
  figures: [...document.querySelectorAll('#pages figure[data-page]')]
      .map(f => ({p: +f.dataset.page, w: (f.querySelector('img')?.naturalWidth || 0)})),
  navs: [...document.querySelectorAll('#chapters > *')].map(b => b.textContent.trim()),
  pager: (document.querySelector('#next')?.textContent || '').trim(),
  status: (document.querySelector('#status')?.textContent || '').trim(),
})"""


def save():
    pathlib.Path("audit-browser.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")


def reader(source, url, title=""):
    suffix = f"&title={quote(title)}" if title else ""
    return f"{BASE}/reader?source={source}&url={quote(url, safe='')}{suffix}"


async def snap(tab):
    return await tab.evaluate(STATE)


async def submit_jump(tab, page_number):
    await tab.evaluate("""(n) => {
        const input = document.querySelector('#jump-page');
        input.value = String(n);
        document.querySelector('#jump-form').requestSubmit();
    }""", page_number)


async def wait_settled(tab, prefix="", limit=120):
    deadline = time.time() + limit
    last = await snap(tab)
    while time.time() < deadline:
        last = await snap(tab)
        if last["busy"] != "true" and not last["loading"] and any(f["w"] for f in last["figures"]):
            if not prefix or last["page"].startswith(prefix):
                return last
        await tab.wait_for_timeout(300)
    return last


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge")
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        tab = await context.new_page()
        images = []
        tab.on("request", lambda r: images.append((round(time.time(), 1), r.url)) if "/api/image" in r.url else None)

        # ---------- 1. 搜索 ----------
        entry = {"step": "1-搜索", "at": time.strftime("%H:%M:%S")}
        await tab.goto(f"{BASE}/?q=%E4%B8%80%E4%BA%BA%E4%B9%8B%E4%B8%8B", wait_until="load", timeout=60000)
        await tab.wait_for_timeout(12000)
        entry["links"] = await tab.evaluate("""() => [...document.querySelectorAll('a[href*="reader?source="]')]
            .map(a => a.textContent.trim() + ' | ' + decodeURIComponent(a.getAttribute('href')).slice(0, 110))""")
        entry["dongmanla_entry"] = [x for x in entry["links"] if "dongmanla" in x]
        entry["passed"] = bool(entry["dongmanla_entry"])
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "01-search.png"), full_page=False)

        # ---------- 2. 冷加载 + 目录 ----------
        chapter1 = "https://www.dongman.la/manhua/chapter/13696/149984/"
        entry = {"step": "2-冷加载与目录", "at": time.strftime("%H:%M:%S")}
        started = time.time()
        await tab.goto(reader("dongmanla", chapter1, "一人之下"), wait_until="load", timeout=90000)
        cold = await wait_settled(tab)
        entry["cold_load_s"] = round(time.time() - started, 1)
        entry["first_page"] = cold["page"]
        await tab.click("#contents")
        await tab.wait_for_timeout(1500)
        entry["directory"] = await tab.evaluate("""() => {
            const box = document.querySelector('#contents-items');
            if (!box) return {error: 'no panel'};
            const links = [...box.querySelectorAll('a,button')];
            const current = box.querySelector('[aria-current]');
            return {entries: links.length, first: links[0]?.textContent.trim().slice(0, 20),
                    last: links[links.length - 1]?.textContent.trim().slice(0, 20),
                    current: current ? current.textContent.trim().slice(0, 20) : '',
                    filter: document.querySelector('#contents-filter')?.value || ''};
        }""")
        entry["panel_header"] = (await tab.evaluate("""() => (document.querySelector('#contents-panel')?.innerText || '')
            .replace(/\\n+/g, ' / ').slice(0, 160)"""))
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "02-contents.png"))
        await tab.keyboard.press("Escape")
        total = int(cold["page"].split("/")[1])

        # ---------- 3. 跳页 ----------
        entry = {"step": "3-跳页", "at": time.strftime("%H:%M:%S"), "target": 8}
        await submit_jump(tab, 8)
        state = await wait_settled(tab, "8")
        entry["page"] = state["page"]
        entry["decoded"] = [f for f in state["figures"] if f["w"]]
        entry["passed"] = state["page"].startswith("8") and bool(entry["decoded"])
        REPORT.append(entry); save()

        # ---------- 4. 受控慢网：等待期间旧页是否保留 ----------
        entry = {"step": "4-慢网跳页", "at": time.strftime("%H:%M:%S")}
        cdp = await context.new_cdp_session(tab)
        await cdp.send("Network.enable")
        await cdp.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 600,
            "downloadThroughput": 200 * 1024 // 8, "uploadThroughput": 80 * 1024 // 8})
        entry["before"] = (await snap(tab))["page"]
        started = time.time()
        await submit_jump(tab, 14)
        samples, landed, kept = [], None, False
        for _ in range(120):
            state = await snap(tab)
            samples.append({"t": round(time.time() - started, 1), "page": state["page"],
                            "loading": state["loading"], "old_visible": any(f["w"] for f in state["figures"])})
            if state["loading"] and any(f["w"] for f in state["figures"]):
                kept = True
            if state["page"].startswith("14") and not state["loading"]:
                landed = state["page"]
                break
            await tab.wait_for_timeout(250)
        entry["old_page_kept_during_wait"] = kept
        entry["wait_seconds"] = round(time.time() - started, 1)
        entry["landed"] = landed
        entry["trace"] = samples[:3] + ([{"...": len(samples) - 4}] if len(samples) > 4 else []) + samples[-1:]
        await tab.screenshot(path=str(SHOTS / "03-slownet.png"))
        await cdp.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
        entry["passed"] = kept and landed == "14 / %d" % total
        REPORT.append(entry); save()

        # ---------- 5. 章末 → 下一话 ----------
        entry = {"step": "5-章末续读", "at": time.strftime("%H:%M:%S")}
        await submit_jump(tab, total)
        end = await wait_settled(tab, str(total))
        entry["last_page"] = end["page"]
        entry["pager_label_at_end"] = end["pager"]
        entry["before_url"] = unquote(tab.url)
        images.clear()
        await tab.wait_for_timeout(800)
        entry["prefetch_requests_before_click"] = [
            unquote(u).split("url=")[-1][:70] for _, u in images]
        await tab.evaluate("""() => [...document.querySelectorAll('#chapters a')]
              .find(a => a.textContent.includes('下一话'))?.click()""")
        await tab.wait_for_timeout(1200)
        nxt = await wait_settled(tab, "1 ")
        entry["after_url"] = unquote(tab.url)
        entry["after_page"] = nxt["page"]
        entry["after_navs"] = nxt["navs"]
        entry["passed"] = "149985" in entry["after_url"] and nxt["page"].startswith("1 ")
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "04-next-chapter.png"))

        # ---------- 6. 浏览器返回 ----------
        entry = {"step": "6-浏览器返回", "at": time.strftime("%H:%M:%S")}
        await tab.go_back(wait_until="load", timeout=60000)
        await tab.wait_for_timeout(1200)
        back = await wait_settled(tab)
        entry["url"] = unquote(tab.url)
        entry["page"] = back["page"]
        entry["navs"] = back["navs"]
        entry["passed"] = "149984" in entry["url"] and back["page"].startswith(str(total))
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "05-back.png"))

        # ---------- 7. 刷新恢复 ----------
        entry = {"step": "7-刷新恢复", "at": time.strftime("%H:%M:%S")}
        await tab.reload(wait_until="load", timeout=60000)
        await tab.wait_for_timeout(1000)
        again = await wait_settled(tab)
        entry["url"] = unquote(tab.url)
        entry["page"] = again["page"]
        entry["passed"] = again["page"] == back["page"]
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "06-reload.png"))

        # ---------- 8. 《150公斤的女友》：唯一一话 16 页逐页解码 + 章末行为 ----------
        entry = {"step": "8-150公斤的女友整话", "at": time.strftime("%H:%M:%S")}
        chapter = "https://www.wmanhua.com/chapter/4335-299273.html"
        await tab.goto(reader("wmanhua", chapter, "150公斤的女友"), wait_until="load", timeout=90000)
        first = await wait_settled(tab)
        entry["page"] = first["page"]
        entry["navs"] = first["navs"]
        if not first["page"]:
            deadline = time.time() + 60
            while time.time() < deadline and not first["page"]:
                await tab.wait_for_timeout(1000)
                first = await snap(tab)
            entry["recovered_page"] = first["page"]
            entry["status"] = first["status"]
        try:
            pages_total = int(first["page"].split("/")[1])
        except (IndexError, ValueError):
            entry["passed"] = False
            entry["error"] = "章节未加载"
            REPORT.append(entry); save()
            await tab.screenshot(path=str(SHOTS / "07-single-work-fail.png"))
            await browser.close()
            return
        decoded_pages, sizes = [], []
        for page in range(1, pages_total + 1):
            await submit_jump(tab, page)
            state = await wait_settled(tab, str(page), limit=60)
            figure = next((f for f in state["figures"] if f["p"] == page - 1), {})
            decoded_pages.append(bool(figure.get("w")))
            if figure.get("w"):
                sizes.append(figure["w"])
            if page == pages_total:
                entry["last_page"] = state["page"]
                entry["last_pager"] = state["pager"]
                entry["last_navs"] = state["navs"]
        entry["decoded_pages"] = sum(decoded_pages)
        entry["pages_total"] = pages_total
        entry["widths"] = sorted(set(sizes))
        entry["has_next_link"] = any("下一话" in n for n in entry["last_navs"])
        await tab.evaluate("() => document.querySelector('#next')?.click()")
        await tab.wait_for_timeout(1500)
        after = await snap(tab)
        entry["status_after_last_page_click"] = after["status"]
        entry["url_unchanged"] = unquote(tab.url).endswith("4335-299273.html&title=150公斤的女友") or "4335-299273" in tab.url
        entry["passed"] = (entry["decoded_pages"] == pages_total and not entry["has_next_link"]
                           and "最后一话" in after["status"])
        REPORT.append(entry); save()
        await tab.screenshot(path=str(SHOTS / "07-single-work-end.png"))

        await browser.close()

    pathlib.Path("audit-browser.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
    for item in REPORT:
        print(json.dumps(item, ensure_ascii=False, default=str)[:800], flush=True)


asyncio.run(main())
