from __future__ import annotations

import sqlite3

from .runner import Migration


CONTEXT_INDEX_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workspace_context_specs (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    spec_version INTEGER NOT NULL CHECK(spec_version >= 1),
    spec_json TEXT NOT NULL CHECK(json_valid(spec_json)),
    content_hash TEXT NOT NULL CHECK(
        length(content_hash) = 64 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale', 'failed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS paper_context_indexes (
    paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
    spec_version INTEGER NOT NULL CHECK(spec_version >= 1),
    source_hash TEXT NOT NULL CHECK(
        length(source_hash) = 64 AND lower(source_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    index_markdown TEXT NOT NULL,
    header_json TEXT NOT NULL CHECK(json_valid(header_json)),
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
    content_hash TEXT NOT NULL CHECK(
        length(content_hash) = 64 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale', 'failed')),
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workspace_paper_indexes (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    source_hash TEXT CHECK(
        source_hash IS NULL OR (
            length(source_hash) = 64 AND lower(source_hash) NOT GLOB '*[^0-9a-f]*'
        )
    ),
    paper_index_content_hash TEXT CHECK(
        paper_index_content_hash IS NULL OR (
            length(paper_index_content_hash) = 64
            AND lower(paper_index_content_hash) NOT GLOB '*[^0-9a-f]*'
        )
    ),
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale', 'failed')),
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (workspace_id, paper_id)
);

CREATE TABLE IF NOT EXISTS workspace_context_indexes (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    spec_version INTEGER NOT NULL CHECK(spec_version >= 1),
    workspace_fingerprint TEXT NOT NULL CHECK(
        length(workspace_fingerprint) = 64
        AND lower(workspace_fingerprint) NOT GLOB '*[^0-9a-f]*'
    ),
    index_markdown TEXT NOT NULL,
    content_hash TEXT NOT NULL CHECK(
        length(content_hash) = 64 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale', 'failed')),
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_workspace_paper_indexes_workspace_status
    ON workspace_paper_indexes(workspace_id, status, paper_id);
CREATE INDEX IF NOT EXISTS idx_workspace_paper_indexes_paper
    ON workspace_paper_indexes(paper_id, status);
"""


def _execute_statements(conn: sqlite3.Connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            conn.execute(statement)


def create_fresh_context_index_schema(conn: sqlite3.Connection) -> None:
    _execute_statements(conn, CONTEXT_INDEX_SCHEMA_SQL)


def migrate_v12_to_v13(conn: sqlite3.Connection) -> None:
    create_fresh_context_index_schema(conn)
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError("v13 migration produced invalid foreign keys")


MIGRATION = Migration(version=13, name="tiered-context-indexes", apply=migrate_v12_to_v13)
