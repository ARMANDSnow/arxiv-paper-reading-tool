from __future__ import annotations

import sqlite3
import json
from typing import Any
from uuid import uuid4

from .workspaces import workspace_context
from ..services.context.indexes import (
    ensure_workspace_context_spec,
    workspace_fingerprint,
    workspace_scope_snapshot,
)
from ..services.context.specs import content_hash
from ..services.context.specs import (
    context_spec_from_header_spec,
    default_context_spec,
    finalize_workspace_header_spec,
    header_spec_from_context_spec,
)


_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _job(conn: sqlite3.Connection, job_id: str) -> dict[str, Any] | None:
    return _row(conn.execute("SELECT * FROM workspace_build_jobs WHERE id = ?", (job_id,)).fetchone())


def _tasks(conn: sqlite3.Connection, job_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT t.id, t.job_id, t.workspace_id, t.paper_id, t.source_hash, t.status,
               t.attempt_count, t.max_attempts, t.error, t.created_at, t.updated_at,
               t.completed_at, p.title AS paper_title
        FROM workspace_paper_index_tasks t
        JOIN papers p ON p.id = t.paper_id
        WHERE t.job_id = ? ORDER BY t.paper_id
        """,
        (job_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def serialize_workspace_build_job(conn: sqlite3.Connection, job_id: str) -> dict[str, Any] | None:
    job = _job(conn, job_id)
    if job is None:
        return None
    try:
        header_spec = json.loads(str(job.get("header_spec_json") or "{}"))
    except json.JSONDecodeError:
        header_spec = {}
    job["header_spec"] = header_spec if isinstance(header_spec, dict) else {}
    job["tasks"] = _tasks(conn, job_id)
    return job


def get_latest_workspace_build_job(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any] | None:
    workspace_context(conn, workspace_id, user_id)
    row = conn.execute(
        """
        SELECT id FROM workspace_build_jobs
        WHERE workspace_id = ?
        ORDER BY created_at DESC, rowid DESC LIMIT 1
        """,
        (workspace_id,),
    ).fetchone()
    return serialize_workspace_build_job(conn, str(row["id"])) if row else None


def get_workspace_build_job(
    conn: sqlite3.Connection, job_id: str, user_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT j.id FROM workspace_build_jobs j
        JOIN workspaces w ON w.id = j.workspace_id
        WHERE j.id = ? AND w.owner_user_id = ?
        """,
        (job_id, user_id),
    ).fetchone()
    return serialize_workspace_build_job(conn, job_id) if row else None


def enqueue_workspace_build_job(
    conn: sqlite3.Connection,
    workspace_id: str,
    user_id: int,
    *,
    header_mode: str = "default",
    header_fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    if header_mode not in {"default", "auto", "custom"}:
        raise ValueError("invalid_workspace_header_mode")
    if header_mode == "custom":
        header_spec = finalize_workspace_header_spec({"fields": header_fields or []})
    elif header_mode == "default":
        header_spec = header_spec_from_context_spec(
            default_context_spec(
                workspace_title=str(workspace["title"]),
                workspace_description=str(workspace.get("description") or ""),
            )
        )
    else:
        header_spec = {"fields": []}
    scope = workspace_scope_snapshot(conn, workspace, user_id)
    fingerprint = workspace_fingerprint(
        workspace_id,
        scope,
        content_hash({"header_mode": header_mode, "header_spec": header_spec}),
    )
    existing = conn.execute(
        """
        SELECT id FROM workspace_build_jobs
        WHERE workspace_id = ? AND input_fingerprint = ?
          AND status IN ('queued', 'running', 'retry_wait')
        ORDER BY created_at DESC LIMIT 1
        """,
        (workspace_id, fingerprint),
    ).fetchone()
    if existing is not None:
        return serialize_workspace_build_job(conn, str(existing["id"])) or {}

    job_id = f"workspace_build_{uuid4().hex}"
    conn.execute(
        """
        INSERT INTO workspace_build_jobs(
            id, workspace_id, requested_by_user_id, input_fingerprint, status, phase,
            header_mode, header_spec_json, header_spec_version
        ) VALUES (?, ?, ?, ?, 'queued', 'spec', ?, ?, 1)
        """,
        (
            job_id,
            workspace_id,
            user_id,
            fingerprint,
            header_mode,
            json.dumps(header_spec, ensure_ascii=False, separators=(",", ":")),
        ),
    )
    for item in scope:
        conn.execute(
            """
            INSERT INTO workspace_paper_index_tasks(
                id, job_id, workspace_id, paper_id, source_hash, status
            ) VALUES (?, ?, ?, ?, ?, 'queued')
            """,
            (
                f"workspace_paper_task_{uuid4().hex}",
                job_id,
                workspace_id,
                int(item["paper_id"]),
                item.get("source_hash"),
            ),
        )
    conn.commit()
    return serialize_workspace_build_job(conn, job_id) or {}


def save_workspace_build_header_spec(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    header_spec: dict[str, Any],
) -> None:
    assert_workspace_build_lease(
        conn, job_id=job_id, worker_id=worker_id, lease_generation=lease_generation
    )
    conn.execute(
        """
        UPDATE workspace_build_jobs
        SET header_spec_json = ?, header_spec_version = 1, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (json.dumps(header_spec, ensure_ascii=False, separators=(",", ":")), job_id),
    )
    conn.commit()


def recover_expired_workspace_build_jobs(conn: sqlite3.Connection) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        recovered = conn.execute(
            f"""
            UPDATE workspace_build_jobs
            SET status = CASE WHEN attempt_count >= max_attempts THEN 'failed' ELSE 'retry_wait' END,
                lease_owner = NULL, lease_expires_at = NULL, heartbeat_at = NULL,
                error_code = CASE WHEN attempt_count >= max_attempts THEN 'lease_expired' ELSE error_code END,
                error_message = CASE WHEN attempt_count >= max_attempts THEN 'workspace build lease expired' ELSE error_message END,
                updated_at = {_NOW}
            WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= {_NOW}
            """
        ).rowcount
        conn.execute(
            """
            UPDATE workspace_paper_index_tasks
            SET status = 'queued', updated_at = CURRENT_TIMESTAMP
            WHERE status = 'running' AND job_id IN (
                SELECT id FROM workspace_build_jobs WHERE status IN ('queued', 'retry_wait')
            )
            """
        )
        conn.commit()
        return int(recovered)
    except Exception:
        conn.rollback()
        raise


def claim_next_workspace_build_job(
    conn: sqlite3.Connection, *, worker_id: str, lease_seconds: int
) -> dict[str, Any] | None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            f"""
            SELECT id FROM workspace_build_jobs
            WHERE status IN ('queued', 'retry_wait') AND next_attempt_at <= {_NOW}
            ORDER BY created_at, rowid LIMIT 1
            """
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        job_id = str(row["id"])
        cursor = conn.execute(
            f"""
            UPDATE workspace_build_jobs
            SET status = 'running', attempt_count = attempt_count + 1,
                lease_owner = ?, lease_generation = lease_generation + 1,
                lease_expires_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?),
                heartbeat_at = {_NOW}, started_at = COALESCE(started_at, {_NOW}),
                updated_at = {_NOW}, error_code = NULL, error_message = NULL
            WHERE id = ? AND status IN ('queued', 'retry_wait')
            """,
            (worker_id, f'+{max(5, lease_seconds)} seconds', job_id),
        )
        if cursor.rowcount != 1:
            conn.commit()
            return None
        conn.commit()
        return _job(conn, job_id)
    except Exception:
        conn.rollback()
        raise


def assert_workspace_build_lease(
    conn: sqlite3.Connection, *, job_id: str, worker_id: str, lease_generation: int
) -> dict[str, Any]:
    row = conn.execute(
        f"""
        SELECT * FROM workspace_build_jobs
        WHERE id = ? AND status = 'running' AND lease_owner = ? AND lease_generation = ?
          AND lease_expires_at > {_NOW}
        """,
        (job_id, worker_id, lease_generation),
    ).fetchone()
    if row is None:
        raise RuntimeError("workspace_build_lease_lost")
    return dict(row)


def heartbeat_workspace_build_job(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    lease_seconds: int,
) -> bool:
    cursor = conn.execute(
        """
        UPDATE workspace_build_jobs
        SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
            lease_expires_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?),
            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ? AND status = 'running' AND lease_owner = ? AND lease_generation = ?
        """,
        (f'+{max(5, lease_seconds)} seconds', job_id, worker_id, lease_generation),
    )
    conn.commit()
    return cursor.rowcount == 1


def update_workspace_build_phase(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    phase: str,
) -> None:
    if phase not in {'spec', 'paper_indexes', 'render'}:
        raise ValueError('invalid build phase')
    assert_workspace_build_lease(
        conn, job_id=job_id, worker_id=worker_id, lease_generation=lease_generation
    )
    conn.execute(
        "UPDATE workspace_build_jobs SET phase = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (phase, job_id),
    )
    conn.commit()


def start_workspace_paper_task(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    source_hash: str | None,
) -> dict[str, Any] | None:
    assert_workspace_build_lease(
        conn, job_id=job_id, worker_id=worker_id, lease_generation=lease_generation
    )
    cursor = conn.execute(
        """
        UPDATE workspace_paper_index_tasks
        SET status = 'running', source_hash = ?, attempt_count = attempt_count + 1,
            error = NULL, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND job_id = ? AND status = 'queued' AND attempt_count < max_attempts
        """,
        (source_hash, task_id, job_id),
    )
    conn.commit()
    if cursor.rowcount != 1:
        return None
    return _row(conn.execute("SELECT * FROM workspace_paper_index_tasks WHERE id = ?", (task_id,)).fetchone())


def complete_workspace_paper_task(
    conn: sqlite3.Connection, *, task_id: str, job_id: str
) -> None:
    conn.execute(
        """
        UPDATE workspace_paper_index_tasks
        SET status = 'completed', error = NULL, completed_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND job_id = ?
        """,
        (task_id, job_id),
    )
    conn.commit()


def fail_workspace_paper_task(
    conn: sqlite3.Connection, *, task_id: str, job_id: str, error: str
) -> str:
    row = conn.execute(
        "SELECT attempt_count, max_attempts FROM workspace_paper_index_tasks WHERE id = ? AND job_id = ?",
        (task_id, job_id),
    ).fetchone()
    if row is None:
        return 'failed'
    next_status = 'failed' if int(row['attempt_count']) >= int(row['max_attempts']) else 'queued'
    conn.execute(
        """
        UPDATE workspace_paper_index_tasks
        SET status = ?, error = ?, completed_at = CASE WHEN ? = 'failed' THEN CURRENT_TIMESTAMP ELSE NULL END,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND job_id = ?
        """,
        (next_status, error[:1000], next_status, task_id, job_id),
    )
    conn.commit()
    return next_status


def finish_workspace_build_job(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    error_message: str | None = None,
) -> None:
    assert_workspace_build_lease(
        conn, job_id=job_id, worker_id=worker_id, lease_generation=lease_generation
    )
    conn.execute(
        """
        UPDATE workspace_build_jobs
        SET status = 'completed', phase = 'completed', lease_owner = NULL,
            lease_expires_at = NULL, heartbeat_at = NULL, error_message = ?,
            updated_at = CURRENT_TIMESTAMP, completed_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (error_message[:1000] if error_message else None, job_id),
    )
    conn.commit()


def fail_workspace_build_job(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    worker_id: str,
    lease_generation: int,
    error_code: str,
    error_message: str,
    retryable: bool,
) -> None:
    row = assert_workspace_build_lease(
        conn, job_id=job_id, worker_id=worker_id, lease_generation=lease_generation
    )
    retry = retryable and int(row['attempt_count']) < int(row['max_attempts'])
    conn.execute(
        """
        UPDATE workspace_build_jobs
        SET status = ?, lease_owner = NULL, lease_expires_at = NULL, heartbeat_at = NULL,
            next_attempt_at = CASE WHEN ? THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '+2 seconds') ELSE next_attempt_at END,
            error_code = ?, error_message = ?, updated_at = CURRENT_TIMESTAMP,
            completed_at = CASE WHEN ? THEN NULL ELSE CURRENT_TIMESTAMP END
        WHERE id = ?
        """,
        ('retry_wait' if retry else 'failed', 1 if retry else 0, error_code, error_message[:1000], 1 if retry else 0, job_id),
    )
    conn.commit()
