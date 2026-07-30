from __future__ import annotations

import sqlite3
from typing import Any


BACKGROUND_PRIORITY = 0
INTERACTIVE_PRIORITY = 100


def serialize_paper_l1_overview(
    row: sqlite3.Row | dict[str, Any] | None,
) -> dict[str, Any]:
    if row is None:
        return {
            "status": "not_ready",
            "overview": None,
            "error_code": None,
            "error_message": None,
            "attempt_count": 0,
            "max_attempts": 3,
        }
    value = dict(row)
    return {
        "status": str(value["status"]),
        "overview": str(value["overview"]) if value.get("overview") else None,
        "error_code": str(value["error_code"]) if value.get("error_code") else None,
        "error_message": str(value["error_message"]) if value.get("error_message") else None,
        "attempt_count": int(value["attempt_count"]),
        "max_attempts": int(value["max_attempts"]),
        "source_hash": str(value["source_hash"]),
        "updated_at": str(value["updated_at"]),
        "completed_at": str(value["completed_at"]) if value.get("completed_at") else None,
    }


def get_paper_l1_overview(
    conn: sqlite3.Connection,
    paper_id: int,
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM paper_l1_overviews WHERE paper_id = ?",
        (paper_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def enqueue_paper_l1_overview(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    source_hash: str,
    priority: int = INTERACTIVE_PRIORITY,
    max_attempts: int = 3,
) -> dict[str, Any]:
    current = get_paper_l1_overview(conn, paper_id)
    if current is not None:
        same_source = str(current["source_hash"]) == source_hash
        status = str(current["status"])
        if same_source and status == "completed":
            return current
        if same_source and status == "running":
            return current
        if same_source and status == "queued":
            conn.execute(
                """
                UPDATE paper_l1_overviews
                SET priority = MAX(priority, ?)
                WHERE paper_id = ?
                """,
                (priority, paper_id),
            )
            return get_paper_l1_overview(conn, paper_id) or {}

    conn.execute(
        """
        INSERT INTO paper_l1_overviews(
            paper_id, source_hash, overview, status, attempt_count, max_attempts,
            error_code, error_message, completed_at, priority, lease_owner,
            lease_generation, lease_expires_at
        )
        VALUES (?, ?, NULL, 'queued', 0, ?, NULL, NULL, NULL, ?, NULL, 0, NULL)
        ON CONFLICT(paper_id) DO UPDATE SET
            source_hash = excluded.source_hash,
            overview = NULL,
            status = 'queued',
            attempt_count = 0,
            max_attempts = excluded.max_attempts,
            error_code = NULL,
            error_message = NULL,
            completed_at = NULL,
            priority = excluded.priority,
            lease_owner = NULL,
            lease_expires_at = NULL,
            updated_at = CURRENT_TIMESTAMP
        """,
        (paper_id, source_hash, max_attempts, priority),
    )
    return get_paper_l1_overview(conn, paper_id) or {}


def recover_expired_paper_l1_overviews(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        """
        UPDATE paper_l1_overviews
        SET status = 'queued',
            lease_owner = NULL,
            lease_expires_at = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE status = 'running'
          AND lease_expires_at IS NOT NULL
          AND lease_expires_at <= CURRENT_TIMESTAMP
        """
    )
    conn.commit()
    return cursor.rowcount


def release_paper_l1_overviews(
    conn: sqlite3.Connection,
    *,
    worker_id: str,
    jobs: list[dict[str, Any]],
) -> int:
    released = 0
    for job in jobs:
        cursor = conn.execute(
            """
            UPDATE paper_l1_overviews
            SET status = 'queued',
                lease_owner = NULL,
                lease_expires_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE paper_id = ?
              AND status = 'running'
              AND lease_owner = ?
              AND lease_generation = ?
            """,
            (
                int(job["paper_id"]),
                worker_id,
                int(job["lease_generation"]),
            ),
        )
        released += cursor.rowcount
    conn.commit()
    return released


def claim_next_paper_l1_overviews(
    conn: sqlite3.Connection,
    *,
    worker_id: str,
    lease_seconds: int,
    limit: int,
) -> list[dict[str, Any]]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            """
            SELECT paper_id
            FROM paper_l1_overviews
            WHERE status = 'queued' AND attempt_count < max_attempts
            ORDER BY priority DESC, updated_at, paper_id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        if not rows:
            conn.commit()
            return []
        lease_modifier = f"+{lease_seconds} seconds"
        claimed_ids: list[int] = []
        for row in rows:
            paper_id = int(row["paper_id"])
            cursor = conn.execute(
                """
                UPDATE paper_l1_overviews
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    lease_owner = ?,
                    lease_generation = lease_generation + 1,
                    lease_expires_at = DATETIME('now', ?),
                    updated_at = CURRENT_TIMESTAMP
                WHERE paper_id = ? AND status = 'queued'
                """,
                (worker_id, lease_modifier, paper_id),
            )
            if cursor.rowcount == 1:
                claimed_ids.append(paper_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return [
        get_paper_l1_overview(conn, paper_id) or {}
        for paper_id in claimed_ids
    ]


def complete_paper_l1_overview(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    source_hash: str,
    worker_id: str,
    lease_generation: int,
    overview: str,
) -> bool:
    cursor = conn.execute(
        """
        UPDATE paper_l1_overviews
        SET overview = ?,
            status = 'completed',
            error_code = NULL,
            error_message = NULL,
            lease_owner = NULL,
            lease_expires_at = NULL,
            completed_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE paper_id = ?
          AND status = 'running'
          AND source_hash = ?
          AND lease_owner = ?
          AND lease_generation = ?
        """,
        (overview, paper_id, source_hash, worker_id, lease_generation),
    )
    conn.commit()
    return cursor.rowcount == 1


def fail_paper_l1_overview(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    source_hash: str,
    worker_id: str,
    lease_generation: int,
    error_code: str,
    error_message: str,
    retryable: bool,
) -> bool:
    cursor = conn.execute(
        """
        UPDATE paper_l1_overviews
        SET status = CASE
                WHEN ? = 1 AND attempt_count < max_attempts THEN 'queued'
                ELSE 'failed'
            END,
            error_code = ?,
            error_message = ?,
            lease_owner = NULL,
            lease_expires_at = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE paper_id = ?
          AND status = 'running'
          AND source_hash = ?
          AND lease_owner = ?
          AND lease_generation = ?
        """,
        (
            1 if retryable else 0,
            error_code[:80],
            error_message[:1000],
            paper_id,
            source_hash,
            worker_id,
            lease_generation,
        ),
    )
    conn.commit()
    return cursor.rowcount == 1
