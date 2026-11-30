"""Standalone CLI: captures cookie-consent-free, full-page screenshots for a
list of websites using a local headless Chromium instance (Playwright).

Deliberately independent of the Lighthouse/PSI audit pipeline
(lighthouse_client.py, lighthouse.py, lighthouse_cli.py,
lighthouse_storage.py) — see the README for why. This tool only writes
screenshot files to disk; it doesn't touch lighthouse.db.
"""

import argparse
import asyncio
import csv
import hashlib
import sys
from pathlib import Path

from .screenshot_client import ScreenshotClient


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="maps-crawler-screenshot",
        description=(
            "Capture full-page screenshots for a list of websites using a local "
            "headless Chromium instance, auto-dismissing cookie-consent banners "
            "before capturing."
        ),
    )

    inp = p.add_argument_group("input")
    inp.add_argument(
        "--input-csv", default="results.csv",
        help="CSV containing a website column (default: results.csv)",
    )
    inp.add_argument(
        "--website-column", default="website",
        help="Name of the column holding the URL (default: website)",
    )

    cap = p.add_argument_group("capture behavior")
    cap.add_argument(
        "--strategy", choices=["mobile", "desktop", "both"], default="both",
        help="Device strategy to capture (default: both)",
    )
    cap.add_argument(
        "--max-concurrency", type=int, default=4,
        help="Concurrent captures against the shared local browser (default: 4)",
    )
    cap.add_argument(
        "--timeout", type=float, default=20.0,
        help="Per-site navigation timeout in seconds (default: 20)",
    )
    cap.add_argument(
        "--force", action="store_true",
        help="Recapture sites that already have a screenshot file on disk",
    )

    out = p.add_argument_group("output")
    out.add_argument(
        "--screenshot-dir", default="local_screenshots",
        help="Directory to save full-page screenshots to (default: local_screenshots)",
    )

    return p


def _load_websites(path: str, column: str) -> list[str]:
    seen = set()
    websites = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if column not in (reader.fieldnames or []):
            raise ValueError(f"Column '{column}' not found in {path}. Columns: {reader.fieldnames}")
        for row in reader:
            url = (row.get(column) or "").strip()
            if url and url not in seen:
                seen.add(url)
                websites.append(url)
    return websites


def _screenshot_filename(url: str, strategy: str) -> str:
    digest = hashlib.sha1(f"{url}|{strategy}".encode()).hexdigest()[:16]
    return f"{digest}_{strategy}.jpg"


async def _capture_one(client: ScreenshotClient, sem: asyncio.Semaphore, url: str, strategy: str, out_path: Path):
    async with sem:
        result = await client.capture(url, strategy)
    if result["error"] is None:
        out_path.write_bytes(result["screenshot"])
    return url, strategy, result["error"]


async def _run(jobs, screenshot_dir: str, max_concurrency: int, timeout: float, on_progress):
    Path(screenshot_dir).mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(max_concurrency)

    async with ScreenshotClient(timeout_ms=int(timeout * 1000)) as client:
        tasks = []
        for url, strategy, out_path in jobs:
            tasks.append(asyncio.create_task(_capture_one(client, sem, url, strategy, out_path)))

        for coro in asyncio.as_completed(tasks):
            url, strategy, error = await coro
            if on_progress:
                on_progress(url, strategy, error is None, error)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    try:
        websites = _load_websites(args.input_csv, args.website_column)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not websites:
        print("No websites found.", file=sys.stderr)
        return 1

    strategies = ["mobile", "desktop"] if args.strategy == "both" else [args.strategy]
    screenshot_dir = Path(args.screenshot_dir)

    jobs = []
    skipped = 0
    for url in websites:
        for strategy in strategies:
            out_path = screenshot_dir / _screenshot_filename(url, strategy)
            if out_path.exists() and not args.force:
                skipped += 1
                continue
            jobs.append((url, strategy, out_path))

    print(f"{len(websites)} unique website(s) x {len(strategies)} strategy(ies)")
    print(
        f"{len(jobs)} capture(s) to run"
        + (f" ({skipped} already on disk, skipping — use --force to redo)" if skipped else "")
        + f" (max-concurrency={args.max_concurrency})"
    )

    if not jobs:
        return 0

    done = 0
    ok = 0

    def on_progress(url, strategy, success, error):
        nonlocal done, ok
        done += 1
        ok += success
        status = "ok" if success else f"FAILED ({error})"
        print(f"  [{done}/{len(jobs)}] {strategy:7} {url} — {status}")

    try:
        asyncio.run(_run(jobs, args.screenshot_dir, args.max_concurrency, args.timeout, on_progress))
    except KeyboardInterrupt:
        print("\nInterrupted — screenshots captured so far are saved on disk.")

    print(f"\n{ok}/{done} captured successfully. Screenshots saved under {args.screenshot_dir}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
