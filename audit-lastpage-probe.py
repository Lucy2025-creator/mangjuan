"""End-of-work button feedback and search coverage of dongmanla."""
import asyncio
import json
import time
from urllib.parse import quote

from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8765"
chapter = "https://www.wmanhua.com/chapter/4335-299273.html"
url = f"{BASE}/reader?source=wmanhua&url={quote(chapter, safe='')}&title={quote('150公斤的女友')}"


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge")
        tab = await browser.new_page(viewport={"width": 1440, "height": 900})

        await tab.goto(f"{BASE}/?q=%E4%B8%80%E4%BA%BA%E4%B9%8B%E4%B8%8B", wait_until="load", timeout=60000)
        await tab.wait_for_timeout(15000)
        total = await tab.evaluate("() => document.querySelectorAll('a[href*=\"reader?source=\"]').length")
        dong = await tab.evaluate("""() => [...document.querySelectorAll('a[href*="reader?source="]')]
              .filter(a => a.getAttribute('href').includes('dongmanla'))
              .map(a => decodeURIComponent(a.getAttribute('href')).slice(0, 120))""")
        print(json.dumps({"search_links": total, "dongmanla": dong}, ensure_ascii=False), flush=True)

        await tab.goto(url, wait_until="load", timeout=90000)
        await tab.wait_for_timeout(4000)
        await tab.evaluate("""() => { const i = document.querySelector('#jump-page');
              i.value = '16'; document.querySelector('#jump-form').requestSubmit(); }""")
        await tab.wait_for_timeout(3500)
        state = await tab.evaluate("""() => ({page: document.querySelector('#page-number').value,
              pager: document.querySelector('#next').textContent.trim()})""")
        await tab.evaluate("() => document.querySelector('#next').click()")
        trace = []
        for _ in range(20):
            trace.append(await tab.evaluate("""() => ({status: (document.querySelector('#status')?.textContent || '').trim(),
                  hidden: document.querySelector('#status')?.hidden, page: document.querySelector('#page-number').value})"""))
            await tab.wait_for_timeout(120)
        print(json.dumps({"at_last": state, "after_click": trace[:6], "final": trace[-1]}, ensure_ascii=False), flush=True)
        await tab.screenshot(path="audit-shots/08-last-page-status.png")
        await browser.close()


asyncio.run(main())
