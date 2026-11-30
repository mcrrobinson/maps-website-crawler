"""Manual, visual debug tool for the cookie-consent dismissal logic in
maps_crawler/screenshot_client.py: opens a real (non-headless) Chromium
window, navigates to a URL, pauses so you can see the banner, attempts
dismissal, then pauses again so you can see the result before closing.

Not part of the screenshot_cli pipeline — just for eyeballing the dismiss
logic live against a specific site.

Usage:
    python scripts/debug_consent_dismiss.py <url> [mobile|desktop] [pause_seconds]
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.async_api import async_playwright

from maps_crawler.screenshot_client import VIEWPORTS, _dismiss_cookie_consent


async def main():
    if len(sys.argv) < 2:
        print(f"Usage: python {sys.argv[0]} <url> [mobile|desktop] [pause_seconds]")
        return 1

    url = sys.argv[1]
    strategy = sys.argv[2] if len(sys.argv) > 2 else "mobile"
    pause_seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 4.0
    profile = VIEWPORTS[strategy]

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=300)
        context = await browser.new_context(
            viewport=profile["viewport"],
            user_agent=profile["user_agent"],
            is_mobile=profile["is_mobile"],
        )
        page = await context.new_page()

        print(f"Navigating to {url} ...")
        await page.goto(url, wait_until="load", timeout=20000)
        print(f"Loaded. Watching for {pause_seconds:.0f}s before attempting dismissal...")
        await page.wait_for_timeout(int(pause_seconds * 1000))

        dismissed = await _dismiss_cookie_consent(page)
        print(f"Dismissal attempted — clicked something: {dismissed}")
        print(f"Watching for {pause_seconds:.0f}s after dismissal...")
        await page.wait_for_timeout(int(pause_seconds * 1000))

        await browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
