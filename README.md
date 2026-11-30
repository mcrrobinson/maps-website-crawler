# maps-website-crawler

Crawls businesses outward from a starting location using the official
**Google Places API (New)**, collecting name, address, and website for each
place it finds. Search starts at a single point and expands ring-by-ring in
a grid of overlapping tiles until a radius/result cap is hit or a ring of
tiles turns up nothing new.

Results are stored in a local SQLite database (deduplicated by place ID, so
re-running a crawl is cheap — already-searched tiles are skipped) and can be
exported to CSV.

## Setup

1. **Get an API key** (Google Cloud Console):
   - Create/select a project.
   - Enable **Places API (New)** and **Geocoding API**.
   - If you also want to run Lighthouse audits (see below), enable
     **PageSpeed Insights API** on the same project — it's free and, unlike
     Places API (New), doesn't require billing to be enabled.
   - Create an API key under *APIs & Services > Credentials*.
   - Billing must be enabled on the project for the Places/Geocoding APIs —
     Google's free tier covers a meaningful amount of usage, but this app
     can burn through it quickly on large crawls (see **Cost** below).

2. **Install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Configure your API key and (optionally) a default starting location:**
   ```bash
   cp .env.example .env
   ```
   Then edit `.env`:
   ```
   GOOGLE_MAPS_API_KEY=your-key-here
   ADDRESS=1600 Amphitheatre Parkway, Mountain View, CA
   # ...or instead of ADDRESS, set LAT and LNG
   ```
   `.env` is loaded automatically and is gitignored, so it's safe to put a
   real key in it. Values in `.env` are just defaults — passing `--address`,
   `--lat`/`--lng`, or `--api-key` on the command line always overrides them.
   (You can also skip `.env` entirely and use `export GOOGLE_MAPS_API_KEY=...`
   instead.)

## Usage

With `GOOGLE_MAPS_API_KEY` and `ADDRESS` (or `LAT`/`LNG`) set in `.env`, you can
just run:
```bash
python -m maps_crawler --tile-radius 500 --max-rings 5 --csv results.csv
```

Or override the location per run without touching `.env`:

Start from an address:
```bash
python -m maps_crawler --address "1600 Amphitheatre Parkway, Mountain View, CA" \
  --tile-radius 500 --max-rings 5 --csv results.csv
```

Start from your current coordinates (get these from your phone's GPS, or any
"what's my location" tool — this app does not auto-detect it):
```bash
python -m maps_crawler --lat 37.4220 --lng -122.0841 \
  --tile-radius 500 --max-rings 5 --db mountain_view.db --csv results.csv
```

Only export businesses that actually have a website on file:
```bash
python -m maps_crawler --lat 37.4220 --lng -122.0841 \
  --csv with_sites.csv --with-website-only
```

Restrict to certain business types ([full type list](https://developers.google.com/maps/documentation/places/web-service/place-types)):
```bash
python -m maps_crawler --address "Austin, TX" --types restaurant,cafe,bar
```

### Key options

| Flag | Default | Meaning |
|---|---|---|
| `--tile-radius` | 700 | Search radius per tile, in meters |
| `--max-rings` | 6 | How many rings to expand outward (ring 0 = origin tile) |
| `--early-stop-empty-rings` | 2 | Stop early after N consecutive rings with zero *new* places |
| `--max-places` | none | Hard cap on total places collected |
| `--qps` | 8 | Max requests/second to the Places API |
| `--types` | all | Comma-separated included place types |
| `--force` | off | Re-search tiles already marked visited in the DB |
| `--db` | `places.db` | SQLite database path |
| `--csv` | none | Export path; only written if set |
| `--with-website-only` | off | Filter CSV export to places with a website |

Re-running the same command with the same `--db` resumes/extends the crawl
without re-paying for tiles already searched (bump `--max-rings` to grow the
covered area).

## Cost

Each tile is one Nearby Search (New) call. A crawl with `--max-rings 6`
covers roughly `1 + 8 + 16 + 24 + 32 + 40 + 48 = 169` tiles. Nearby Search
(New) is billed per request under Google's Places API pricing — check the
[current pricing](https://mapsplatform.google.com/pricing/) and your
project's quota before running large crawls. Use `--max-places` or a smaller
`--max-rings` to bound spend on a first run.

## Lighthouse audits

Once you have a `results.csv` (or any CSV with a `website` column), you can
run every site through Google's hosted Lighthouse — the **PageSpeed
Insights API** — to get performance/accessibility/best-practices/SEO
scores, core web vitals, and a full-page screenshot for each.

This runs entirely against Google's infrastructure (no local Chrome
needed), which matters at this scale: hundreds of arbitrary small-business
sites include plenty that are slow, broken, or misconfigured, and letting
Google's servers absorb that instead of a local headless Chrome instance is
far more reliable than running Lighthouse locally.

```bash
python -m maps_crawler.lighthouse_cli --input-csv results.csv
```

This audits every unique website in `results.csv` on **both mobile and
desktop** (911 sites -> ~1,822 audits), storing results in `lighthouse.db`,
exporting a summary to `lighthouse_results.csv`, and saving one full-page
screenshot per (site, strategy) under `screenshots/` — handy for feeding
into an LLM afterward for visual review.

Progress is checkpointed as it runs (each result is committed to
`lighthouse.db` immediately), and re-running the same command skips sites
that already have a successful audit — so an interrupted run can just be
resumed.

### Key options

| Flag | Default | Meaning |
|---|---|---|
| `--input-csv` | `results.csv` | CSV with a website column to audit |
| `--website-column` | `website` | Column name holding the URL |
| `--strategy` | `both` | `mobile`, `desktop`, or `both` |
| `--qps` | 3 | Max PageSpeed Insights requests/second (stay under your project's quota) |
| `--max-workers` | 8 | Concurrent in-flight requests (audits are latency-bound, so this matters more than `--qps` for wall-clock time — but too many *simultaneous* in-flight requests can trip PSI's abuse guard, so raise gradually) |
| `--force` | off | Re-audit sites that already have a successful result |
| `--db` | `lighthouse.db` | SQLite database path |
| `--out-csv` | `lighthouse_results.csv` | CSV export path |
| `--screenshot-dir` | `screenshots` | Where full-page screenshots are saved |

Each row in the exported CSV has: `website`, `strategy`, `final_url`,
`performance_score`, `accessibility_score`, `best_practices_score`,
`seo_score`, `first_contentful_paint_ms`, `largest_contentful_paint_ms`,
`speed_index_ms`, `total_blocking_time_ms`, `cumulative_layout_shift`,
`time_to_interactive_ms`, `screenshot_path`, `error`, `needs_review`,
`review_reason`, `screening_error`, `screened_at`, `audited_at`.

PageSpeed Insights' default quota is 25,000 queries/day and ~400
queries/100s per project — the default `--qps 3` stays comfortably under
that. If you see 429s, lower `--qps`; if audits feel slow, raise
`--max-workers` (each individual audit takes Google ~15-30s to run, so
concurrency — not request rate — is what determines wall-clock time).

## Local, cookie-consent-aware screenshots (experimental)

Lighthouse screenshots come from Google's hosted PageSpeed Insights API,
which is a black box — there's no way to interact with the page (click an
"Accept" button, set a cookie) before it captures, so a lot of screenshots
end up with a cookie-consent banner covering the page.

This is a **separate, standalone tool** — not wired into the Lighthouse or
screening pipeline above — that drives a real local headless Chromium
instance via [Playwright](https://playwright.dev/python/), auto-dismisses
common cookie-consent banners (OneTrust, Cookiebot, Quantcast/IAB TCF,
Didomi, TrustArc, plus a generic "Accept all"/"Allow all"/"I agree" text
fallback), and saves a full-page screenshot per site. It only writes
screenshot files to disk — it doesn't touch `lighthouse.db`.

It deliberately doesn't replace the PSI-based audit pipeline: running
hundreds of arbitrary business sites through a local browser unattended is
less reliable than letting Google's infrastructure absorb the slow/broken
ones (see **Lighthouse audits** above). This is for smaller, targeted runs
where cookie-free screenshots matter more than that reliability trade-off.

**Setup** (in addition to `pip install -r requirements.txt`):
```bash
playwright install chromium
```

**Usage:**
```bash
python -m maps_crawler.screenshot_cli --input-csv results.csv
```

### Key options

| Flag | Default | Meaning |
|---|---|---|
| `--input-csv` | `results.csv` | CSV with a website column to capture |
| `--website-column` | `website` | Column name holding the URL |
| `--strategy` | `both` | `mobile`, `desktop`, or `both` |
| `--max-concurrency` | 4 | Concurrent captures against the shared local browser |
| `--timeout` | 20 | Per-site navigation timeout, in seconds |
| `--force` | off | Recapture sites that already have a screenshot file on disk |
| `--screenshot-dir` | `local_screenshots` | Where full-page screenshots are saved |

Re-running the same command skips sites that already have a screenshot file
on disk, so an interrupted run can just be resumed (use `--force` to
recapture).

## Screening screenshots for bad design (OpenAI)

Once the lighthouse audit step has saved screenshots, run them through an
OpenAI vision model to flag sites whose design looks bad for manual review:

```bash
export OPENAI_API_KEY=your-key-here   # or set it in .env
python -m maps_crawler.screening_cli
```

Each screenshot on file (from `lighthouse.db`, one per site/strategy pair)
is sent to the model with the prompt *"You are assessing website visual
design quality from a screenshot. Consider clutter, color scheme, layout,
professionalism, and modernity. Does this website's design look bad or
amateurish? Answer with only 'yes' or 'no'."* The raw response is parsed —
a reply starting with "yes" sets `needs_review = 1` on that row — and
written back into the same `lighthouse_audits` table alongside the
Lighthouse scores, so `lighthouse_results.csv` (re-export with
`--out-csv` on the lighthouse CLI) carries both.

The prompt asks explicitly for a verdict in both directions ("bad" -> yes,
"fine" -> no) and the client pins `temperature=0`. Both matter in practice:
an earlier one-sided phrasing ("if it looks bad, say yes") biased
`gpt-4o-mini` toward answering "yes" for almost everything, including
clearly well-designed sites — see `tests/test_screening_live.py` for the
live check this was tuned against.

Like the audit step, this is resumable: re-running skips screenshots that
already have a result, and only errored/unscreened rows are retried unless
`--force` is passed.

### Key options

| Flag | Default | Meaning |
|---|---|---|
| `--db` | `lighthouse.db` | SQLite db written by the lighthouse audit step |
| `--model` | `gpt-4o-mini` | OpenAI vision model |
| `--prompt` | *(see above)* | Prompt sent alongside each screenshot |
| `--temperature` | 0 | Sampling temperature (0 for consistent yes/no verdicts) |
| `--qps` | 5 | Max OpenAI requests/second |
| `--max-workers` | 5 | Concurrent in-flight requests |
| `--force` | off | Re-screen screenshots that already have a result |
| `--api-key` | none | OpenAI API key (else `OPENAI_API_KEY` env var) |

At the end it prints the list of websites flagged as needing review. To
query them directly: `sqlite3 lighthouse.db "SELECT DISTINCT website FROM lighthouse_audits WHERE needs_review = 1"`.

## Project layout

```
maps_crawler/
  cli.py                argument parsing / entrypoint for the crawler
  crawler.py            ring-by-ring crawl orchestration
  grid.py                expanding-tile grid math
  places_client.py      Places API (New) HTTP client (retries, QPS throttling)
  geocode.py              address -> lat/lng via Geocoding API
  storage.py              SQLite persistence + CSV export for places
  lighthouse_cli.py      argument parsing / entrypoint for Lighthouse audits
  lighthouse.py            concurrent audit orchestration
  lighthouse_client.py    PageSpeed Insights API HTTP client + response parsing
  lighthouse_storage.py   SQLite persistence + CSV export for audits and screening results
  screenshot_cli.py      argument parsing / entrypoint for local cookie-consent-aware screenshots
  screenshot_client.py     Playwright-driven local browser capture + consent-banner dismissal
  screening_cli.py       argument parsing / entrypoint for screenshot screening
  screening.py             concurrent screening orchestration
  screening_client.py     OpenAI vision API HTTP client + response parsing
tests/
  test_grid.py             unit tests for the grid math
```

## Tests

```bash
pytest
```
