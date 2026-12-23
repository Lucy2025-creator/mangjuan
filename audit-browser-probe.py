"""Probe the DM5/Jisu viewer: report the image URL each page actually loads."""
import asyncio
import sys

from playwright.async_api import async_playwright

URLS = sys.argv[1:] or [
    "https://www.1kkk.com/other1307030/",
    "https://www.1kkk.com/other1307030-p2/",
    "https://www.1kkk.com/other1307030-p7/",
]


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge")
        context = await browser.new_context()
        for url in URLS:
            tab = await context.new_page()
            try:
                await tab.goto(url, wait_until="domcontentloaded", timeout=25000)
                await tab.wait_for_function(
                    "() => { const i = document.getElementById('cp_image');"
                    " return i && i.complete && i.naturalWidth > 160 && i.currentSrc; }", timeout=20000)
                info = await tab.evaluate("""() => {
                    const i = document.getElementById('cp_image');
                    return {src: i.currentSrc, w: i.naturalWidth, h: i.naturalHeight,
                            count: window.DM5_IMAGE_COUNT,
                            number: Number(document.querySelector('.view-paging .current')?.textContent)};
                }""")
                print(url, info, flush=True)
            except Exception as exc:
                print(url, "ERR", type(exc).__name__, str(exc)[:120], flush=True)
            finally:
                await tab.close()
        await browser.close()


asyncio.run(main())