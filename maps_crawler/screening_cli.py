import argparse
import sys

from dotenv import load_dotenv

from .config import ConfigError, get_openai_api_key
from .lighthouse_storage import LighthouseStorage
from .screening import screen_websites
from .screening_client import (
    DEFAULT_MODEL,
    DEFAULT_PROMPT,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_TEMPERATURE,
    ScreeningClient,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="maps-crawler-screening",
        description=(
            "Screen saved Lighthouse screenshots through an OpenAI vision model, "
            "flagging websites whose design looks bad for manual review."
        ),
    )

    p.add_argument(
        "--db", default="lighthouse.db",
        help="SQLite db written by the lighthouse audit step (default: lighthouse.db)",
    )
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"OpenAI vision model (default: {DEFAULT_MODEL})")
    p.add_argument("--prompt", default=DEFAULT_PROMPT, help="Screening prompt sent alongside each screenshot")
    p.add_argument(
        "--temperature", type=float, default=DEFAULT_TEMPERATURE,
        help=f"Sampling temperature for chat-style models (default: {DEFAULT_TEMPERATURE}). "
             "Automatically dropped if --reasoning-effort is set, since gpt-5.x reasoning "
             "models reject temperature.",
    )
    p.add_argument(
        "--reasoning-effort", default=DEFAULT_REASONING_EFFORT,
        help="Reasoning effort for gpt-5.x models: low/medium/high. Only meaningful if you "
             "switch --model to a gpt-5.x tier — setting this also drops --temperature.",
    )
    p.add_argument("--qps", type=float, default=5.0, help="Max OpenAI requests/second (default: 5)")
    p.add_argument("--max-workers", type=int, default=5, help="Concurrent in-flight requests (default: 5)")
    p.add_argument(
        "--force", action="store_true",
        help="Re-screen screenshots that already have a result on file",
    )
    p.add_argument("--api-key", default=None, help="OpenAI API key (else OPENAI_API_KEY env var)")

    return p


def main(argv=None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)

    try:
        api_key = get_openai_api_key(args.api_key)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    storage = LighthouseStorage(args.db)
    jobs = storage.rows_needing_screening(force=args.force)

    if not jobs:
        print("Nothing to screen — run the lighthouse audit first (it saves the screenshots), "
              "or pass --force to re-screen everything.")
        storage.close()
        return 0

    print(f"Screening {len(jobs)} screenshot(s) with {args.model} (qps={args.qps}, workers={args.max_workers})")

    reasoning_effort = args.reasoning_effort or None
    client = ScreeningClient(
        api_key, model=args.model, prompt=args.prompt,
        temperature=None if reasoning_effort else args.temperature,
        reasoning_effort=reasoning_effort,
        qps=args.qps,
    )

    done = 0

    def on_progress(website, strategy, needs_review, error):
        nonlocal done
        done += 1
        if error:
            status = f"ERROR ({error})"
        else:
            status = "NEEDS REVIEW" if needs_review else "ok"
        print(f"  [{done}/{len(jobs)}] {strategy:7} {website} — {status}")

    try:
        screen_websites(storage, client, jobs, max_workers=args.max_workers, on_progress=on_progress)
    except KeyboardInterrupt:
        print("\nInterrupted — progress so far is saved in the database.")

    errors = storage.count_screened(errors_only=True)
    flagged = storage.websites_needing_review()

    print(f"\n{storage.count_screened()} screened, {errors} error(s).")
    print(f"{len(flagged)} website(s) flagged as needing review:")
    for site in flagged:
        print(f"  {site}")

    storage.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
