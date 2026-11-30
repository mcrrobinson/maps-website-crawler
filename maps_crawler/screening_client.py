"""Thin client around the OpenAI Responses API for vision-based screenshot
screening.

Docs: https://developers.openai.com/api/docs/guides/images-vision
"""

import base64
import threading
import time
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"

# gpt-4o-mini was chosen empirically, not by default preference: gpt-5.6
# (tested across all three tiers — sol/terra/luna — and multiple reasoning
# efforts) was inconsistent on this exact "does this look bad" judgment call,
# sometimes answering "no" for both a deliberately garish site and a
# polished one in the same run. gpt-4o-mini was reproducibly correct across
# 5 real test sites (see tests/test_screening_live.py). Override with
# --model/--reasoning-effort if you want to try a gpt-5.6 tier again.
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_PROMPT = (
    "You are assessing website visual design quality. Consider clutter, color "
    "scheme, layout, professionalism, and modernity. Does this website's design "
    "look bad or amateurish? Answer with only 'yes' or 'no'."
)
# Only sent if set. Chat-style models (gpt-4o-mini, ...) don't use this;
# gpt-5.x reasoning models reject `temperature` instead and need this.
DEFAULT_REASONING_EFFORT = None
# Chat-style models use this for consistent yes/no verdicts; omitted
# entirely for reasoning models, which reject the parameter.
DEFAULT_TEMPERATURE = 0.0

# A full page can be much taller than it is wide (a long page renders as
# e.g. 400x16000px). Sending that as one image reads as garbled/broken to a
# vision model regardless of the site's actual design — tested this
# directly and it produced unreliable verdicts even with an explicit prompt
# note about the aspect ratio. Slicing into roughly-square tiles and
# sending all of them in one request keeps every bit of content in front of
# the model (nothing below the fold is skipped) while keeping each
# individual image legible.
MAX_TILE_ASPECT_RATIO = 2.0
MAX_TILES = 30

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class ScreeningApiError(RuntimeError):
    pass


class _RateLimiter:
    """Thread-safe pacing so concurrent callers stay under a shared QPS cap."""

    def __init__(self, qps: float):
        self.min_interval = 1.0 / qps if qps > 0 else 0.0
        self._lock = threading.Lock()
        self._last_request_at = 0.0

    def wait(self):
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
            self._last_request_at = time.monotonic()


def _tile_full_page(
    image_bytes: bytes,
    max_aspect_ratio: float = MAX_TILE_ASPECT_RATIO,
    max_tiles: int = MAX_TILES,
) -> list[bytes]:
    """Slices a (possibly very tall) full-page screenshot into top-to-bottom
    JPEG tiles, each capped at `max_aspect_ratio` (height:width). A page
    that's already within that ratio comes back as a single tile."""
    with Image.open(BytesIO(image_bytes)) as img:
        img = img.convert("RGB")
        width, height = img.size
        tile_height = max(1, int(width * max_aspect_ratio))

        tiles = []
        y = 0
        while y < height and len(tiles) < max_tiles:
            crop = img.crop((0, y, width, min(y + tile_height, height)))
            buf = BytesIO()
            crop.save(buf, format="JPEG", quality=85)
            tiles.append(buf.getvalue())
            y += tile_height
        return tiles


def _extract_output_text(payload: dict) -> str:
    """Walks the Responses API `output` array for the assistant message's
    text. The raw JSON has no flat `output_text` field (that's an SDK-only
    convenience) — items can include non-message entries like `reasoning`
    first, so this can't assume output[0]."""
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                return content.get("text", "")
    return ""


class ScreeningClient:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        prompt: str = DEFAULT_PROMPT,
        temperature: float | None = DEFAULT_TEMPERATURE,
        reasoning_effort: str | None = DEFAULT_REASONING_EFFORT,
        max_output_tokens: int = 500,
        qps: float = 5.0,
        max_retries: int = 3,
        timeout: float = 90.0,
        session: requests.Session | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.prompt = prompt
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens
        self.limiter = _RateLimiter(qps)
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = session or requests.Session()

    def screen_image(self, image_path: str) -> str:
        """Tiles the full-page screenshot at `image_path` and sends every
        tile to the model in one request alongside the screening prompt.
        Returns the raw text response. Thread-safe."""
        data = Path(image_path).read_bytes()
        tiles = _tile_full_page(data)

        prompt = (
            f"{self.prompt}\n\n"
            f"Note: the following {len(tiles)} image(s) are vertical slices of ONE "
            "full-page website screenshot, in order from top to bottom (the first "
            "image is the top of the page) — together they show the entire page, "
            "not just what's visible on first load. Judge the design across all "
            "of them as a single page."
        )

        content = [{"type": "input_text", "text": prompt}]
        for tile in tiles:
            b64 = base64.b64encode(tile).decode("ascii")
            content.append({"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}"})

        body = {
            "model": self.model,
            "input": [{"role": "user", "content": content}],
            "max_output_tokens": self.max_output_tokens,
        }
        if self.reasoning_effort:
            body["reasoning"] = {"effort": self.reasoning_effort}
        if self.temperature is not None:
            body["temperature"] = self.temperature

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        backoff = 2.0
        last_error = None
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            try:
                resp = self.session.post(
                    OPENAI_RESPONSES_URL, json=body, headers=headers, timeout=self.timeout
                )
            except requests.RequestException as exc:
                last_error = exc
            else:
                if resp.status_code == 200:
                    text = _extract_output_text(resp.json()).strip()
                    if not text:
                        raise ScreeningApiError(
                            f"OpenAI response had no output text for {image_path}: {resp.text[:300]}"
                        )
                    return text
                if resp.status_code not in RETRYABLE_STATUS_CODES:
                    raise ScreeningApiError(
                        f"OpenAI request failed ({resp.status_code}) for {image_path}: {resp.text[:300]}"
                    )
                last_error = ScreeningApiError(
                    f"OpenAI request failed ({resp.status_code}) for {image_path}: {resp.text[:300]}"
                )

            if attempt < self.max_retries:
                time.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

        raise ScreeningApiError(
            f"OpenAI request failed after {self.max_retries + 1} attempts for {image_path}"
        ) from last_error


def parse_screening_response(response_text: str) -> bool:
    """True if the model flagged the screenshot as needing review."""
    return response_text.strip().lower().startswith("yes")
