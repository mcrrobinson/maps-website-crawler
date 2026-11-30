"""Live end-to-end check against the real PageSpeed Insights and OpenAI
APIs: fetch real full-page screenshots for a spread of genuinely
well-designed and genuinely rough-looking sites, run them through the
actual screening prompt, and confirm the model's verdicts match common
perception.

This costs a small amount of real API usage, so it's skipped unless both
GOOGLE_MAPS_API_KEY and OPENAI_API_KEY are set — it will NOT run as part of
a normal `pytest` invocation in CI or for contributors without keys.
Run explicitly with:
    pytest tests/test_screening_live.py -v -s
"""

import base64
import os
import sys
from pathlib import Path

import pytest
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv()

from maps_crawler.lighthouse import _MIME_EXTENSIONS
from maps_crawler.lighthouse_client import LighthouseClient, parse_lighthouse_result
from maps_crawler.screening_client import ScreeningClient, parse_screening_response

GOOGLE_KEY = os.environ.get("GOOGLE_MAPS_API_KEY")
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")

pytestmark = pytest.mark.skipif(
    not (GOOGLE_KEY and OPENAI_KEY),
    reason="live test requires GOOGLE_MAPS_API_KEY and OPENAI_API_KEY to be set",
)

# (url, expect_flagged) — a spread of genuinely rough vs. genuinely polished
# real sites, not joke/gag pages, picked to match common perception.
SITES = [
    # lingscars.com: real, long-running UK car leasing business, famous for
    # a deliberately garish, cluttered design.
    ("https://www.lingscars.com/", True),
    # craigslist: functional but famously plain/dated visual design.
    ("https://www.craigslist.org", True),
    # stripe.com: widely-cited example of clean, modern web design.
    ("https://stripe.com/", False),
    ("https://www.wikipedia.org", False),
    ("https://www.apple.com", False),
]


def _fetch_screenshot(tmp_path: Path, url: str, name: str) -> Path:
    lh_client = LighthouseClient(GOOGLE_KEY, qps=2, max_retries=2, timeout=90)
    payload = lh_client.run_audit(url, "mobile")
    parsed = parse_lighthouse_result(payload)
    assert parsed["screenshot_base64"], f"no screenshot returned for {url}"

    ext = _MIME_EXTENSIONS.get(parsed["screenshot_mime"] or "", "img")
    path = tmp_path / f"{name}.{ext}"
    path.write_bytes(base64.b64decode(parsed["screenshot_base64"]))
    return path


@pytest.mark.parametrize("url,expect_flagged", SITES)
def test_screening_matches_common_perception(tmp_path, url, expect_flagged):
    shot = _fetch_screenshot(tmp_path, url, "shot")
    client = ScreeningClient(OPENAI_KEY, qps=2, max_retries=2)

    response = client.screen_image(str(shot))
    print(f"\n{url} -> {response!r}")

    assert response.strip(), f"expected a non-empty response for {url}"

    flagged = parse_screening_response(response)
    assert flagged is expect_flagged, (
        f"expected needs_review={expect_flagged} for {url}, got response: {response!r}"
    )
