"""Local, cookie-consent-aware screenshot capture via a real headless
Chromium instance (Playwright).

Standalone and separate from the PSI-based Lighthouse audit pipeline
(`lighthouse_client.py`) — see the README for why. PSI is a hosted,
non-interactive API: there's no way to click an "Accept" button before it
captures. This module exists specifically to do that, at the cost of
running a real local browser.
"""

import asyncio
from typing import Optional

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

VIEWPORTS = {
    "mobile": {
        "viewport": {"width": 412, "height": 823},
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        ),
        "is_mobile": True,
    },
    "desktop": {
        "viewport": {"width": 1350, "height": 940},
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "is_mobile": False,
    },
}

# Selectors for known consent-management platforms, tried before the generic
# text-matching fallback — these are exact and avoid accidentally clicking
# the wrong thing on a page that happens to have a button reading "OK".
CONSENT_SELECTORS = [
    "#onetrust-accept-btn-handler",  # OneTrust
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",  # Cookiebot
    ".qc-cmp2-summary-buttons button[mode='primary']",  # Quantcast / IAB TCF
    "#didomi-notice-agree-button",  # Didomi
    "#truste-consent-button",  # TrustArc
]

# Fallback text match against visible buttons/links when no known CMP
# selector hits. Real-world CMP copy varies a lot in wording around "cookie"
# (e.g. BBC's "Accept additional cookies" doesn't contain the substring
# "accept cookies"), so beyond a few exact phrasings this also accepts any
# short text combining an accept-like verb with the word "cookie"/"all".
_ACCEPT_PHRASES = ["i agree", "agree to all", "got it", "i understand"]
_ACCEPT_VERBS = ["accept", "allow", "agree"]
_ACCEPT_NOUNS = ["cookie", "all"]

# Phrasing that must never be clicked even though it appears on consent
# banners — clicking these would narrow/reject consent rather than dismiss
# the banner with an "accept" action.
_REJECT_PHRASES = ["reject", "decline", "necessary only", "manage", "settings", "preferences", "customi"]


def _looks_like_consent_accept(text: str) -> bool:
    """True if button/link text reads like a cookie-consent "accept"
    action. Pure string logic, kept separate from Playwright so it's
    unit-testable without a browser."""
    normalized = " ".join(text.strip().lower().split())
    if not normalized:
        return False
    if any(phrase in normalized for phrase in _REJECT_PHRASES):
        return False
    if any(phrase in normalized for phrase in _ACCEPT_PHRASES):
        return True
    has_verb = any(verb in normalized for verb in _ACCEPT_VERBS)
    has_noun = any(noun in normalized for noun in _ACCEPT_NOUNS)
    return has_verb and has_noun


async def _dismiss_cookie_consent(page, timeout_ms: int = 4000) -> bool:
    """Best-effort: try known CMP selectors, then fall back to scanning
    visible buttons/links for accept-like text — across the main frame AND
    any child iframes, since several major CMPs (e.g. Sourcepoint, used by
    theguardian.com) render the consent UI in a cross-origin iframe that a
    plain `page.locator()` never sees. Never raises — a banner that can't be
    found or clicked just means the screenshot may still show it, which is
    no worse than not trying."""
    frames = page.frames

    for frame in frames:
        for selector in CONSENT_SELECTORS:
            try:
                locator = frame.locator(selector).first
                await locator.click(timeout=timeout_ms)
                return True
            except PlaywrightError:
                continue

    for frame in frames:
        try:
            candidates = frame.locator("button, a[role='button'], [role='button'], input[type='button']")
            count = await candidates.count()
        except PlaywrightError:
            continue
        for i in range(min(count, 50)):
            el = candidates.nth(i)
            try:
                text = await el.inner_text(timeout=500)
            except PlaywrightError:
                continue
            if _looks_like_consent_accept(text):
                try:
                    await el.click(timeout=timeout_ms)
                    return True
                except PlaywrightError:
                    continue

    return False


async def capture_screenshot(page, url: str, timeout_ms: int = 20000) -> bytes:
    """Navigates to `url`, dismisses any cookie-consent banner, and returns
    a full-page JPEG screenshot."""
    await page.goto(url, wait_until="load", timeout=timeout_ms)
    dismissed = await _dismiss_cookie_consent(page)
    if dismissed:
        await page.wait_for_timeout(500)  # let the overlay's close animation finish
    return await page.screenshot(full_page=True, type="jpeg", quality=85)


class ScreenshotClient:
    """Async context manager around one shared Chromium instance. Opens a
    fresh, isolated browser context per `capture()` call (separate cookies
    per site) but reuses the browser process itself."""

    def __init__(self, timeout_ms: int = 20000):
        self.timeout_ms = timeout_ms
        self._playwright = None
        self._browser = None

    async def __aenter__(self) -> "ScreenshotClient":
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def capture(self, url: str, strategy: str = "mobile") -> dict:
        """Returns {"screenshot": bytes, "mime": str, "error": None} on
        success, or {"screenshot": None, "mime": None, "error": str} on
        failure — never raises for a single site's failure so a batch of
        many URLs can keep going."""
        profile = VIEWPORTS[strategy]
        context = None
        try:
            context = await self._browser.new_context(
                viewport=profile["viewport"],
                user_agent=profile["user_agent"],
                is_mobile=profile["is_mobile"],
            )
            page = await context.new_page()
            data = await capture_screenshot(page, url, timeout_ms=self.timeout_ms)
            return {"screenshot": data, "mime": "image/jpeg", "error": None}
        except PlaywrightError as exc:
            return {"screenshot": None, "mime": None, "error": str(exc)}
        except asyncio.TimeoutError as exc:
            return {"screenshot": None, "mime": None, "error": f"Timeout: {exc}"}
        finally:
            if context:
                await context.close()
