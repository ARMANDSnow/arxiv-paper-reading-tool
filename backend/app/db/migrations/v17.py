from __future__ import annotations

import sqlite3

from .runner import Migration


def migrate_v16_to_v17(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_l1_overviews (
            paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
            source_hash TEXT NOT NULL,
            overview TEXT,
            status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed')),
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
            max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts >= 1),
            error_code TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_paper_l1_overviews_status
        ON paper_l1_overviews(status, updated_at, paper_id)
        """
    )


MIGRATION = Migration(
    version=17,
    name="paper-global-l1-overviews",
    apply=migrate_v16_to_v17,
)
