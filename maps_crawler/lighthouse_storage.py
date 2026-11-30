"""SQLite persistence for Lighthouse (PageSpeed Insights) audit results."""

import csv
import sqlite3
from contextlib import closing
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS lighthouse_audits (
    website TEXT NOT NULL,
    strategy TEXT NOT NULL,
    final_url TEXT,
    performance_score INTEGER,
    accessibility_score INTEGER,
    best_practices_score INTEGER,
    seo_score INTEGER,
    first_contentful_paint_ms REAL,
    largest_contentful_paint_ms REAL,
    speed_index_ms REAL,
    total_blocking_time_ms REAL,
    cumulative_layout_shift REAL,
    time_to_interactive_ms REAL,
    screenshot_path TEXT,
    error TEXT,
    needs_review INTEGER,
    review_reason TEXT,
    screening_error TEXT,
    screened_at TEXT,
    audited_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (website, strategy)
);
"""

# Columns added after the initial release. Applied via ALTER TABLE for
# existing databases created before this column existed; harmless (and
# skipped) on a fresh database where SCHEMA above already defines them.
_MIGRATION_COLUMNS = [
    ("needs_review", "INTEGER"),
    ("review_reason", "TEXT"),
    ("screening_error", "TEXT"),
    ("screened_at", "TEXT"),
]

COLUMNS = [
    "website", "strategy", "final_url", "performance_score", "accessibility_score",
    "best_practices_score", "seo_score", "first_contentful_paint_ms",
    "largest_contentful_paint_ms", "speed_index_ms", "total_blocking_time_ms",
    "cumulative_layout_shift", "time_to_interactive_ms", "screenshot_path",
    "error", "needs_review", "review_reason", "screening_error", "screened_at",
    "audited_at",
]


class LighthouseStorage:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        for name, coltype in _MIGRATION_COLUMNS:
            try:
                self.conn.execute(f"ALTER TABLE lighthouse_audits ADD COLUMN {name} {coltype}")
            except sqlite3.OperationalError:
                pass  # column already exists

    def has_audit(self, website: str, strategy: str) -> bool:
        """True if a *successful* audit is already on file (failed audits
        are retried on the next run unless skipped explicitly)."""
        cur = self.conn.execute(
            "SELECT 1 FROM lighthouse_audits WHERE website = ? AND strategy = ? AND error IS NULL",
            (website, strategy),
        )
        return cur.fetchone() is not None

    def upsert_audit(
        self,
        website: str,
        strategy: str,
        parsed: Optional[dict],
        screenshot_path: Optional[str],
        error: Optional[str],
    ):
        parsed = parsed or {}
        self.conn.execute(
            """INSERT INTO lighthouse_audits
                (website, strategy, final_url, performance_score, accessibility_score,
                 best_practices_score, seo_score, first_contentful_paint_ms,
                 largest_contentful_paint_ms, speed_index_ms, total_blocking_time_ms,
                 cumulative_layout_shift, time_to_interactive_ms, screenshot_path, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(website, strategy) DO UPDATE SET
                final_url=excluded.final_url,
                performance_score=excluded.performance_score,
                accessibility_score=excluded.accessibility_score,
                best_practices_score=excluded.best_practices_score,
                seo_score=excluded.seo_score,
                first_contentful_paint_ms=excluded.first_contentful_paint_ms,
                largest_contentful_paint_ms=excluded.largest_contentful_paint_ms,
                speed_index_ms=excluded.speed_index_ms,
                total_blocking_time_ms=excluded.total_blocking_time_ms,
                cumulative_layout_shift=excluded.cumulative_layout_shift,
                time_to_interactive_ms=excluded.time_to_interactive_ms,
                screenshot_path=excluded.screenshot_path,
                error=excluded.error,
                audited_at=CURRENT_TIMESTAMP
            """,
            (
                website, strategy, parsed.get("final_url"),
                parsed.get("performance_score"), parsed.get("accessibility_score"),
                parsed.get("best_practices_score"), parsed.get("seo_score"),
                parsed.get("first_contentful_paint_ms"), parsed.get("largest_contentful_paint_ms"),
                parsed.get("speed_index_ms"), parsed.get("total_blocking_time_ms"),
                parsed.get("cumulative_layout_shift"), parsed.get("time_to_interactive_ms"),
                screenshot_path, error,
            ),
        )

    def commit(self):
        self.conn.commit()

    def count_audits(self, errors_only: bool = False) -> int:
        query = "SELECT COUNT(*) FROM lighthouse_audits"
        if errors_only:
            query += " WHERE error IS NOT NULL"
        return self.conn.execute(query).fetchone()[0]

    def rows_needing_screening(self, force: bool = False) -> list[dict]:
        """Rows with a saved screenshot that haven't been screened yet (or
        errored last time — those get retried automatically)."""
        query = "SELECT website, strategy, screenshot_path FROM lighthouse_audits WHERE screenshot_path IS NOT NULL"
        if not force:
            query += " AND needs_review IS NULL"
        cur = self.conn.execute(query)
        return [
            {"website": row[0], "strategy": row[1], "screenshot_path": row[2]}
            for row in cur.fetchall()
        ]

    def update_review(
        self,
        website: str,
        strategy: str,
        needs_review: Optional[bool],
        reason: Optional[str],
        error: Optional[str],
    ):
        self.conn.execute(
            """UPDATE lighthouse_audits
               SET needs_review = ?, review_reason = ?, screening_error = ?, screened_at = CURRENT_TIMESTAMP
               WHERE website = ? AND strategy = ?""",
            (None if needs_review is None else int(needs_review), reason, error, website, strategy),
        )

    def count_screened(self, errors_only: bool = False) -> int:
        query = "SELECT COUNT(*) FROM lighthouse_audits WHERE screened_at IS NOT NULL"
        if errors_only:
            query += " AND screening_error IS NOT NULL"
        return self.conn.execute(query).fetchone()[0]

    def websites_needing_review(self) -> list[str]:
        cur = self.conn.execute(
            "SELECT DISTINCT website FROM lighthouse_audits WHERE needs_review = 1 ORDER BY website"
        )
        return [row[0] for row in cur.fetchall()]

    def export_csv(self, path: str):
        query = f"SELECT {', '.join(COLUMNS)} FROM lighthouse_audits ORDER BY website, strategy"
        with closing(self.conn.execute(query)) as cur, open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(COLUMNS)
            writer.writerows(cur)

    def close(self):
        self.conn.close()
