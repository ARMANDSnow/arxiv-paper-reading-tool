from __future__ import annotations

import hashlib
import sqlite3
from typing import Any


_EVIDENCE_PREFIX = "sev_"


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def evidence_id(
    *,
    paper_id: int,
    source_hash: str,
    section_id: str,
    quote_start: int,
    quote_end: int,
    quote_hash: str,
) -> str:
    material = ":".join(
        (str(paper_id), source_hash, section_id, str(quote_start), str(quote_end), quote_hash)
    )
    return _EVIDENCE_PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()[:40]


def get_workspace_context_spec(conn: sqlite3.Connection, workspace_id: str) -> dict[str, Any] | None:
    return _row(
        conn.execute(
            """
            SELECT workspace_id, spec_version, spec_json, content_hash, status, created_at, updated_at
            FROM workspace_context_specs
            WHERE workspace_id = ?
            """,
            (workspace_id,),
        ).fetchone()
    )


def save_workspace_context_spec(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    spec_version: int,
    spec_json: str,
    content_hash: str,
) -> None:
    conn.execute(
        """
        INSERT INTO workspace_context_specs(
            workspace_id, spec_version, spec_json, content_hash, status
        ) VALUES (?, ?, ?, ?, 'completed')
        ON CONFLICT(workspace_id) DO UPDATE SET
            spec_version = excluded.spec_version,
            spec_json = excluded.spec_json,
            content_hash = excluded.content_hash,
            status = 'completed',
            updated_at = CURRENT_TIMESTAMP
        """,
        (workspace_id, spec_version, spec_json, content_hash),
    )


def get_workspace_paper_index(
    conn: sqlite3.Connection,
    workspace_id: str,
    paper_id: int,
) -> dict[str, Any] | None:
    return _row(
        conn.execute(
            """
            SELECT workspace_id, paper_id, spec_version, spec_hash, source_hash, raw_markdown,
                   index_markdown, header_json, evidence_json, content_hash, status, error,
                   created_at, updated_at
            FROM workspace_paper_indexes
            WHERE workspace_id = ? AND paper_id = ?
            """,
            (workspace_id, paper_id),
        ).fetchone()
    )


def save_workspace_paper_index(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    paper_id: int,
    spec_version: int,
    spec_hash: str,
    source_hash: str,
    raw_markdown: str,
    index_markdown: str,
    header_json: str,
    evidence_json: str,
    content_hash: str,
    status: str = "completed",
    error: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO workspace_paper_indexes(
            workspace_id, paper_id, spec_version, spec_hash, source_hash, raw_markdown,
            index_markdown, header_json, evidence_json, content_hash, status, error
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id, paper_id) DO UPDATE SET
            spec_version = excluded.spec_version,
            spec_hash = excluded.spec_hash,
            source_hash = excluded.source_hash,
            raw_markdown = excluded.raw_markdown,
            index_markdown = excluded.index_markdown,
            header_json = excluded.header_json,
            evidence_json = excluded.evidence_json,
            content_hash = excluded.content_hash,
            status = excluded.status,
            error = excluded.error,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            workspace_id,
            paper_id,
            spec_version,
            spec_hash,
            source_hash,
            raw_markdown,
            index_markdown,
            header_json,
            evidence_json,
            content_hash,
            status,
            error,
        ),
    )


def save_workspace_paper_index_failure(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    paper_id: int,
    spec_version: int,
    spec_hash: str,
    source_hash: str | None,
    error: str,
) -> None:
    safe_source_hash = source_hash if source_hash and len(source_hash) == 64 else "0" * 64
    save_workspace_paper_index(
        conn,
        workspace_id=workspace_id,
        paper_id=paper_id,
        spec_version=spec_version,
        spec_hash=spec_hash,
        source_hash=safe_source_hash,
        raw_markdown="",
        index_markdown="",
        header_json="{}",
        evidence_json="[]",
        content_hash="0" * 64,
        status="failed",
        error=error[:1_000],
    )


def remove_workspace_paper_indexes_not_in(
    conn: sqlite3.Connection,
    workspace_id: str,
    paper_ids: list[int],
) -> None:
    if not paper_ids:
        conn.execute("DELETE FROM workspace_paper_indexes WHERE workspace_id = ?", (workspace_id,))
        return
    placeholders = ",".join("?" for _ in paper_ids)
    conn.execute(
        f"""
        DELETE FROM workspace_paper_indexes
        WHERE workspace_id = ? AND paper_id NOT IN ({placeholders})
        """,
        (workspace_id, *paper_ids),
    )


def get_workspace_paper_indexes(
    conn: sqlite3.Connection,
    workspace_id: str,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT i.workspace_id, i.paper_id, i.spec_version, i.spec_hash, i.source_hash,
               i.content_hash, i.status, i.error, i.created_at, i.updated_at,
               p.title AS paper_title
        FROM workspace_paper_indexes i
        JOIN papers p ON p.id = i.paper_id
        WHERE i.workspace_id = ?
        ORDER BY i.paper_id
        """,
        (workspace_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_workspace_context_index(conn: sqlite3.Connection, workspace_id: str) -> dict[str, Any] | None:
    return _row(
        conn.execute(
            """
            SELECT workspace_id, spec_version, spec_hash, workspace_fingerprint, index_markdown,
                   content_hash, status, error, created_at, updated_at
            FROM workspace_context_indexes
            WHERE workspace_id = ?
            """,
            (workspace_id,),
        ).fetchone()
    )


def save_workspace_context_index(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    spec_version: int,
    spec_hash: str,
    workspace_fingerprint: str,
    index_markdown: str,
    content_hash: str,
    status: str,
    error: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO workspace_context_indexes(
            workspace_id, spec_version, spec_hash, workspace_fingerprint, index_markdown,
            content_hash, status, error
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id) DO UPDATE SET
            spec_version = excluded.spec_version,
            spec_hash = excluded.spec_hash,
            workspace_fingerprint = excluded.workspace_fingerprint,
            index_markdown = excluded.index_markdown,
            content_hash = excluded.content_hash,
            status = excluded.status,
            error = excluded.error,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            workspace_id,
            spec_version,
            spec_hash,
            workspace_fingerprint,
            index_markdown,
            content_hash,
            status,
            error,
        ),
    )


def save_section_evidence(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    source_hash: str,
    section_id: str,
    quote: str,
    quote_start: int,
    quote_end: int,
    quote_hash: str,
) -> str:
    value = evidence_id(
        paper_id=paper_id,
        source_hash=source_hash,
        section_id=section_id,
        quote_start=quote_start,
        quote_end=quote_end,
        quote_hash=quote_hash,
    )
    conn.execute(
        """
        INSERT INTO section_evidence(
            id, paper_id, source_hash, section_id, quote, quote_start, quote_end, quote_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            quote = excluded.quote,
            updated_at = CURRENT_TIMESTAMP
        """,
        (value, paper_id, source_hash, section_id, quote, quote_start, quote_end, quote_hash),
    )
    return value


def get_section_evidence(conn: sqlite3.Connection, evidence_ref: str) -> dict[str, Any] | None:
    return _row(
        conn.execute(
            """
            SELECT id, paper_id, source_hash, section_id, quote, quote_start, quote_end,
                   quote_hash, created_at, updated_at
            FROM section_evidence WHERE id = ?
            """,
            (evidence_ref,),
        ).fetchone()
    )


def get_section_evidences(
    conn: sqlite3.Connection,
    evidence_refs: list[str],
) -> list[dict[str, Any]]:
    if not evidence_refs:
        return []
    placeholders = ",".join("?" for _ in evidence_refs)
    rows = conn.execute(
        f"""
        SELECT id, paper_id, source_hash, section_id, quote, quote_start, quote_end,
               quote_hash, created_at, updated_at
        FROM section_evidence
        WHERE id IN ({placeholders})
        """,
        tuple(evidence_refs),
    ).fetchall()
    by_id = {str(row["id"]): dict(row) for row in rows}
    return [by_id[value] for value in evidence_refs if value in by_id]


def mark_paper_context_indexes_stale(conn: sqlite3.Connection, paper_id: int) -> None:
    conn.execute(
        """
        UPDATE workspace_paper_indexes
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE paper_id = ? AND status = 'completed'
        """,
        (paper_id,),
    )
    conn.execute(
        """
        UPDATE workspace_context_indexes
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE workspace_id IN (
            SELECT workspace_id FROM workspace_paper_indexes WHERE paper_id = ?
        ) AND status = 'completed'
        """,
        (paper_id,),
    )
    conn.execute(
        """
        UPDATE chat_context_snapshots
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE status = 'completed' AND EXISTS (
            SELECT 1 FROM chat_threads t
            WHERE t.id = chat_context_snapshots.thread_id
              AND (t.paper_id = ? OR t.workspace_id IN (
                    SELECT workspace_id FROM workspace_paper_indexes WHERE paper_id = ?
              ))
        )
        """,
        (paper_id, paper_id),
    )


def mark_workspace_context_index_stale(conn: sqlite3.Connection, workspace_id: str) -> None:
    conn.execute(
        """
        UPDATE workspace_context_indexes
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE workspace_id = ? AND status = 'completed'
        """,
        (workspace_id,),
    )
    conn.execute(
        """
        UPDATE workspace_paper_indexes
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE workspace_id = ? AND status = 'completed'
        """,
        (workspace_id,),
    )
    conn.execute(
        """
        UPDATE chat_context_snapshots
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE thread_id IN (SELECT id FROM chat_threads WHERE workspace_id = ?)
          AND status = 'completed'
        """,
        (workspace_id,),
    )


def mark_workspace_context_only_stale(conn: sqlite3.Connection, workspace_id: str) -> None:
    conn.execute(
        """
        UPDATE workspace_context_indexes
        SET status = 'stale', updated_at = CURRENT_TIMESTAMP
        WHERE workspace_id = ? AND status = 'completed'
        """,
        (workspace_id,),
    )


def mark_workspace_indexes_for_project_stale(conn: sqlite3.Connection, project_id: str) -> None:
    rows = conn.execute("SELECT id FROM workspaces WHERE project_id = ?", (project_id,)).fetchall()
    for row in rows:
        mark_workspace_context_index_stale(conn, str(row["id"]))


def mark_workspace_indexes_for_folder_stale(conn: sqlite3.Connection, folder_id: int) -> None:
    rows = conn.execute("SELECT id FROM workspaces WHERE folder_id = ?", (folder_id,)).fetchall()
    for row in rows:
        mark_workspace_context_index_stale(conn, str(row["id"]))
