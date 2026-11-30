"""Orchestrates screening of saved Lighthouse screenshots through a vision
model, flagging websites whose screenshot looks bad for manual review."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional

from .lighthouse_storage import LighthouseStorage
from .screening_client import ScreeningApiError, ScreeningClient, parse_screening_response

Job = dict  # {"website": str, "strategy": str, "screenshot_path": str}
ProgressCallback = Callable[[str, str, Optional[bool], Optional[str]], None]


def _screen_one(client: ScreeningClient, job: Job):
    website, strategy, path = job["website"], job["strategy"], job["screenshot_path"]
    try:
        response_text = client.screen_image(path)
    except ScreeningApiError as exc:
        return website, strategy, None, None, str(exc)
    except OSError as exc:
        return website, strategy, None, None, f"Could not read screenshot: {exc}"

    needs_review = parse_screening_response(response_text)
    return website, strategy, needs_review, response_text, None


def screen_websites(
    storage: LighthouseStorage,
    client: ScreeningClient,
    jobs: list[Job],
    max_workers: int = 5,
    on_progress: Optional[ProgressCallback] = None,
) -> None:
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_screen_one, client, job) for job in jobs]
        for future in as_completed(futures):
            website, strategy, needs_review, reason, error = future.result()
            storage.update_review(website, strategy, needs_review, reason, error)
            storage.commit()

            if on_progress:
                on_progress(website, strategy, needs_review, error)
