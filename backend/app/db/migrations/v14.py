from __future__ import annotations

import sqlite3

from .runner import Migration
from .v13 import create_fresh_context_index_schema


TASK3_SCHEMA_SQL = """
DROP TABLE IF EXISTS paper_context_indexes;
DROP TABLE IF EXISTS workspace_paper_indexes;
DROP TABLE IF EXISTS workspace_context_indexes;

CREATE TABLE workspace_paper_indexes (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    spec_version INTEGER NOT NULL CHECK(spec_version >= 1),
    spec_hash TEXT NOT NULL CHECK(
        length(spec_hash) = 64 AND lower(spec_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    source_hash TEXT NOT NULL CHECK(
        length(source_hash) = 64 AND lower(source_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    raw_markdown TEXT NOT NULL,
    index_markdown TEXT NOT NULL,
    header_json TEXT NOT NULL CHECK(json_valid(header_json)),
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
    content_hash TEXT NOT NULL CHECK(
        length(content_hash) = 64 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale', 'failed')),
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (workspace_id, paper_id)
);

CREATE TABLE workspace_context_indexes (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    spec_version INTEGER NOT NULL CHECK(spec_version >= 1),
    spec_hash TEXT NOT NULL CHECK(
        length(spec_hash) = 64 AND lower(spec_hash) NOT GLOB '*[^0-9a-f]*'
    ),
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

CREATE TABLE section_evidence (
    id TEXT PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE RESTRICT,
    source_hash TEXT NOT NULL CHECK(
        length(source_hash) = 64 AND lower(source_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    section_id TEXT NOT NULL,
    quote TEXT NOT NULL,
    quote_start INTEGER NOT NULL CHECK(quote_start >= 0),
    quote_end INTEGER NOT NULL CHECK(quote_end >= quote_start),
    quote_hash TEXT NOT NULL CHECK(
        length(quote_hash) = 64 AND lower(quote_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(paper_id, source_hash, section_id, quote_start, quote_end, quote_hash)
);

CREATE TABLE chat_context_snapshots (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    schema_version INTEGER NOT NULL CHECK(schema_version >= 1),
    snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
    content_hash TEXT NOT NULL CHECK(
        length(content_hash) = 64 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
    ),
    covered_through_message_id TEXT NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('completed', 'stale')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(thread_id, covered_through_message_id)
);

CREATE TABLE chat_claim_verifications (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    message_id TEXT REFERENCES chat_messages(id) ON DELETE SET NULL,
    claim_text TEXT NOT NULL,
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
    locator_status TEXT NOT NULL CHECK(locator_status IN ('valid', 'stale', 'inaccessible', 'invalid')),
    semantic_status TEXT NOT NULL CHECK(semantic_status IN ('supported', 'partially_supported', 'unsupported')),
    status TEXT NOT NULL CHECK(status IN ('verified', 'partial', 'unsupported', 'invalid')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE workspace_build_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    requested_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    input_fingerprint TEXT NOT NULL CHECK(
        length(input_fingerprint) = 64 AND lower(input_fingerprint) NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'retry_wait', 'completed', 'failed')),
    phase TEXT NOT NULL CHECK(phase IN ('spec', 'paper_indexes', 'render', 'completed')),
    header_mode TEXT NOT NULL DEFAULT 'default' CHECK(header_mode IN ('default', 'auto', 'custom')),
    header_spec_json TEXT NOT NULL DEFAULT '{}',
    header_spec_version INTEGER NOT NULL DEFAULT 1,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_attempt_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    lease_owner TEXT,
    lease_generation INTEGER NOT NULL DEFAULT 0,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

CREATE TABLE workspace_paper_index_tasks (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES workspace_build_jobs(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    source_hash TEXT,
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed', 'stale')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    UNIQUE(job_id, paper_id)
);

CREATE INDEX idx_workspace_paper_indexes_workspace_status
    ON workspace_paper_indexes(workspace_id, status, paper_id);
CREATE INDEX idx_workspace_paper_indexes_paper
    ON workspace_paper_indexes(paper_id, status);
CREATE INDEX idx_section_evidence_paper_source
    ON section_evidence(paper_id, source_hash, section_id);
CREATE INDEX idx_context_snapshots_thread_status
    ON chat_context_snapshots(thread_id, status, created_at DESC);
CREATE INDEX idx_claim_verifications_thread_message
    ON chat_claim_verifications(thread_id, message_id, created_at DESC);
CREATE INDEX idx_workspace_build_jobs_ready
    ON workspace_build_jobs(status, next_attempt_at, created_at);
CREATE INDEX idx_workspace_build_jobs_workspace
    ON workspace_build_jobs(workspace_id, updated_at DESC);
CREATE INDEX idx_workspace_paper_index_tasks_job_status
    ON workspace_paper_index_tasks(job_id, status, paper_id);
"""


def _execute_statements(conn: sqlite3.Connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            conn.execute(statement)


def create_fresh_task3_schema(conn: sqlite3.Connection) -> None:
    create_fresh_context_index_schema(conn)
    _execute_statements(conn, TASK3_SCHEMA_SQL)


def migrate_v13_to_v14(conn: sqlite3.Connection) -> None:
    _execute_statements(conn, TASK3_SCHEMA_SQL)
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError("v14 migration produced invalid foreign keys")


MIGRATION = Migration(version=14, name="task3-context-engineering", apply=migrate_v13_to_v14)
