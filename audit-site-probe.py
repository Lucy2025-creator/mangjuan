"""Check whether the original site shows the image in a real browser."""
import asyncio
import sys
import time

from playwright.async_api import async_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.dingmanhua.com/chapter/6223-2081689.html"
WAIT = int(sys.argv[2]) if len(sys.argv) > 2 else 45


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge")
        tab = await browser.new_page()
        started = time.time()
        try:
            response = await tab.goto(URL, wait_until="domcontentloaded", timeout=40000)
            print("status", response.status if response else None, "url", tab.url, flush=True)
        except Exception as exc:
            print("goto failed", type(exc).__name__, str(exc)[:120], flush=True)
        deadline = time.time() + WAIT
        seen = None
        while time.time() < deadline:
            try:
                info = await tab.evaluate("""() => {
                    const imgs = [...document.images].filter(i => i.naturalWidth > 100);
                    return {count: imgs.length,
                            first: imgs[0] ? {src: imgs[0].currentSrc || imgs[0].src,
                                              w: imgs[0].naturalWidth, h: imgs[0].naturalHeight} : null,
                            text: (document.body.innerText || '').slice(0, 200)};
                }""")
            except Exception as exc:
                info = {"error": type(exc).__name__}
            if info.get("count"):
                seen = info
                break
            await tab.wait_for_timeout(2000)
        print("elapsed", round(time.time() - started, 1), "images", (seen or {}).get("count"), flush=True)
        if seen:
            print("first", seen["first"], flush=True)
            print("text", seen["text"].replace("\n", " ")[:200], flush=True)
        else:
            print("no image loaded", flush=True)
        scroll = await tab.evaluate("() => [document.body.scrollHeight, window.innerHeight]")
        print("scrollHeight/innerHeight", scroll, flush=True)
        await browser.close()


asyncio.run(main())