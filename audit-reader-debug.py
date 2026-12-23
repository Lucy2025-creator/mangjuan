"""Debug reader interactions: jump form, navigation click, keyboard paging."""
import asyncio
import json
import time

from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8765"
URL = f"{BASE}/reader?source=dongmanla&url=https%3A%2F%2Fwww.dongman.la%2Fmanhua%2Fchapter%2F13696%2F149984%2F"


async def state(tab):
    return await tab.evaluate("""() => ({
      page: document.querySelector('#page-number')?.value,
      loading: document.querySelector('#page-loading')?.textContent || '',
      busy: document.querySelector('#pages')?.getAttribute('aria-busy'),
      figs: [...document.querySelectorAll('#pages figure[data-page]')].map(f => ({p: +f.dataset.page,
             w: (f.querySelector('img')?.naturalWidth || 0)})),
      navs: [...document.querySelectorAll('#chapters > *')].map(b => ({tag: b.tagName,
             text: b.textContent.trim(), href: b.getAttribute('href')})),
      ui: {form: !!document.querySelector('#jump-form'),
           formHidden: document.querySelector('#jump-form')?.offsetParent === null,
           jumpMax: document.querySelector('#jump-page')?.max,
           jumpVal: document.querySelector('#jump-page')?.value,
           pagerHidden: document.querySelector('#pager')?.hidden},
    })""")


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge")
        tab = await browser.new_page(viewport={"width": 1440, "height": 900})
        await tab.goto(URL, wait_until="load", timeout=90000)
        await tab.wait_for_timeout(4000)
        print("open", json.dumps(await state(tab), ensure_ascii=False), flush=True)

        # 通过表单提交跳页
        await tab.evaluate("""() => {
            const input = document.querySelector('#jump-page');
            input.value = '8';
            document.querySelector('#jump-form').requestSubmit();
        }""")
        for _ in range(20):
            await tab.wait_for_timeout(500)
            s = await state(tab)
            if s["page"] and s["page"].startswith("8"):
                break
        print("after submit 8", json.dumps(await state(tab), ensure_ascii=False), flush=True)

        # 键盘翻页
        await tab.click("#pages")
        before = (await state(tab))["page"]
        await tab.keyboard.press("ArrowRight")
        await tab.wait_for_timeout(2500)
        print("after ArrowRight", before, "->", (await state(tab))["page"], flush=True)

        # 点击「下一话」
        navs = (await state(tab))["navs"]
        print("navs", navs, flush=True)
        if navs:
            target = [n for n in navs if "下一话" in n["text"]]
            if target:
                await tab.evaluate("""(href) => {
                    const link = [...document.querySelectorAll('#chapters a')].find(a => a.getAttribute('href') === href);
                    if (link) link.click();
                }""", target[0]["href"])
                await tab.wait_for_timeout(6000)
                print("after next-chapter click", json.dumps(await state(tab), ensure_ascii=False), flush=True)
                print("url", tab.url, flush=True)
        await browser.close()


asyncio.run(main())