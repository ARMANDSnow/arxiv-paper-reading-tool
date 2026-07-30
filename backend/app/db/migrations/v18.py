from __future__ import annotations

import sqlite3

from .runner import Migration


def migrate_v17_to_v18(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        ALTER TABLE paper_l1_overviews
        ADD COLUMN priority INTEGER NOT NULL DEFAULT 0
        """
    )
    conn.execute(
        """
        ALTER TABLE paper_l1_overviews
        ADD COLUMN lease_owner TEXT
        """
    )
    conn.execute(
        """
        ALTER TABLE paper_l1_overviews
        ADD COLUMN lease_generation INTEGER NOT NULL DEFAULT 0
        """
    )
    conn.execute(
        """
        ALTER TABLE paper_l1_overviews
        ADD COLUMN lease_expires_at TEXT
        """
    )
    conn.execute(
        """
        UPDATE paper_l1_overviews
        SET status = 'queued',
            lease_owner = NULL,
            lease_expires_at = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE status = 'running'
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_paper_l1_overviews_queue
        ON paper_l1_overviews(status, priority DESC, updated_at, paper_id)
        """
    )


MIGRATION = Migration(
    version=18,
    name="paper-l1-queue-leases-and-priority",
    apply=migrate_v17_to_v18,
)
