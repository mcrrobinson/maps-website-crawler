import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maps_crawler.lighthouse_storage import LighthouseStorage

PARSED_OK = {"performance_score": 90}


def make_storage(tmp_path):
    return LighthouseStorage(str(tmp_path / "lighthouse.db"))


def test_rows_needing_screening_requires_screenshot(tmp_path):
    s = make_storage(tmp_path)
    s.upsert_audit("https://a.example", "mobile", PARSED_OK, "shots/a.jpg", None)
    s.upsert_audit("https://b.example", "mobile", PARSED_OK, None, None)  # no screenshot
    s.commit()

    jobs = s.rows_needing_screening()

    assert [j["website"] for j in jobs] == ["https://a.example"]
    s.close()


def test_update_review_marks_row_as_screened(tmp_path):
    s = make_storage(tmp_path)
    s.upsert_audit("https://a.example", "mobile", PARSED_OK, "shots/a.jpg", None)
    s.commit()

    s.update_review("https://a.example", "mobile", True, "yes", None)
    s.commit()

    assert s.rows_needing_screening() == []  # already screened, not re-queued
    assert s.websites_needing_review() == ["https://a.example"]
    s.close()


def test_failed_screening_is_retried_next_run(tmp_path):
    s = make_storage(tmp_path)
    s.upsert_audit("https://a.example", "mobile", PARSED_OK, "shots/a.jpg", None)
    s.commit()

    s.update_review("https://a.example", "mobile", None, None, "OpenAI request failed")
    s.commit()

    jobs = s.rows_needing_screening()
    assert [j["website"] for j in jobs] == ["https://a.example"]
    assert s.count_screened(errors_only=True) == 1
    assert s.websites_needing_review() == []
    s.close()


def test_force_rescreens_completed_rows(tmp_path):
    s = make_storage(tmp_path)
    s.upsert_audit("https://a.example", "mobile", PARSED_OK, "shots/a.jpg", None)
    s.update_review("https://a.example", "mobile", False, "no", None)
    s.commit()

    assert s.rows_needing_screening() == []
    assert len(s.rows_needing_screening(force=True)) == 1
    s.close()
