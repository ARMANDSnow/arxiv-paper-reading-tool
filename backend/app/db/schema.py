from __future__ import annotations

import sqlite3
from pathlib import Path

from ..config import DEFAULT_CHAT_HISTORY_TOKEN_BUDGET
from .connection import connect
from .migrations import (
    V3_MIGRATION,
    V4_MIGRATION,
    V5_MIGRATION,
    V6_MIGRATION,
    V7_MIGRATION,
    V8_MIGRATION,
    V9_MIGRATION,
    V10_MIGRATION,
    V11_MIGRATION,
    V12_MIGRATION,
    V13_MIGRATION,
    V14_MIGRATION,
    V15_MIGRATION,
    V16_MIGRATION,
    V17_MIGRATION,
    V18_MIGRATION,
    V19_MIGRATION,
    apply_migrations,
)
from .migrations.v10 import PAPER_PROCESSING_SCHEMA_SQL
from .migrations.v14 import create_fresh_task3_schema
from .migrations.v15 import create_fresh_project_collection_schema


SCHEMA_VERSION = 19


class IncompatibleSchemaError(RuntimeError):
    pass


def _schema_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }


def _schema_reset_command(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    path = str(row[2]) if row is not None and row[2] else "<database-path>"
    return f'python scripts/reset_database.py --database "{path}" --apply'


def _table_sql(conn: sqlite3.Connection, table: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return " ".join(str(row[0] or "").lower().split()) if row is not None else ""


def _index_signature(conn: sqlite3.Connection, table: str) -> dict[str, tuple[int, tuple[str, ...]]]:
    result: dict[str, tuple[int, tuple[str, ...]]] = {}
    for row in conn.execute(f"PRAGMA index_list({table})").fetchall():
        name = str(row[1])
        columns = tuple(
            str(item[2]) for item in conn.execute(f'PRAGMA index_info("{name}")').fetchall()
        )
        result[name] = (int(row[2]), columns)
    return result


def _column_signature(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int, int]]:
    return {
        str(row[1]): (str(row[2]).upper(), int(row[3]), int(row[5]))
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _foreign_key_signature(conn: sqlite3.Connection, table: str) -> set[tuple[str, str, str, str]]:
    return {
        (str(row[3]), str(row[2]), str(row[4]), str(row[6]).upper())
        for row in conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
    }


def _assert_project_collection_schema(conn: sqlite3.Connection) -> None:
    projects = _column_signature(conn, "research_projects")
    items = _column_signature(conn, "research_project_items")
    project_fks = _foreign_key_signature(conn, "research_projects")
    item_fks = _foreign_key_signature(conn, "research_project_items")
    expected_projects = {
        "id": ("TEXT", 0, 1),
        "owner_user_id": ("INTEGER", 1, 0),
        "title": ("TEXT", 1, 0),
        "description": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "items_revision": ("INTEGER", 1, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_items = {
        "id": ("TEXT", 0, 1),
        "project_id": ("TEXT", 1, 0),
        "paper_id": ("INTEGER", 1, 0),
        "position": ("INTEGER", 1, 0),
        "added_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    if (
        projects != expected_projects
        or items != expected_items
        or ("owner_user_id", "users", "id", "CASCADE") not in project_fks
        or not {
            ("project_id", "research_projects", "id", "CASCADE"),
            ("paper_id", "papers", "id", "CASCADE"),
        }.issubset(item_fks)
    ):
        raise IncompatibleSchemaError(
            f"Database project collection schema does not match version {SCHEMA_VERSION}; "
            f"rebuild it with: {_schema_reset_command(conn)}"
        )


def _assert_context_index_schema(conn: sqlite3.Connection) -> None:
    specs = _column_signature(conn, "workspace_context_specs")
    workspace_papers = _column_signature(conn, "workspace_paper_indexes")
    workspace_indexes = _column_signature(conn, "workspace_context_indexes")
    evidence = _column_signature(conn, "section_evidence")
    snapshots = _column_signature(conn, "chat_context_snapshots")
    verifications = _column_signature(conn, "chat_claim_verifications")
    build_jobs = _column_signature(conn, "workspace_build_jobs")
    paper_tasks = _column_signature(conn, "workspace_paper_index_tasks")
    paper_l1 = _column_signature(conn, "paper_l1_overviews")
    specs_fks = _foreign_key_signature(conn, "workspace_context_specs")
    workspace_paper_fks = _foreign_key_signature(conn, "workspace_paper_indexes")
    index_fks = _foreign_key_signature(conn, "workspace_context_indexes")
    evidence_fks = _foreign_key_signature(conn, "section_evidence")
    snapshot_fks = _foreign_key_signature(conn, "chat_context_snapshots")
    verification_fks = _foreign_key_signature(conn, "chat_claim_verifications")
    build_job_fks = _foreign_key_signature(conn, "workspace_build_jobs")
    paper_task_fks = _foreign_key_signature(conn, "workspace_paper_index_tasks")
    paper_l1_fks = _foreign_key_signature(conn, "paper_l1_overviews")
    expected_specs = {
        "workspace_id": ("TEXT", 0, 1),
        "spec_version": ("INTEGER", 1, 0),
        "spec_json": ("TEXT", 1, 0),
        "content_hash": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_workspace_papers = {
        "workspace_id": ("TEXT", 1, 1),
        "paper_id": ("INTEGER", 1, 2),
        "spec_version": ("INTEGER", 1, 0),
        "spec_hash": ("TEXT", 1, 0),
        "source_hash": ("TEXT", 1, 0),
        "raw_markdown": ("TEXT", 1, 0),
        "index_markdown": ("TEXT", 1, 0),
        "header_json": ("TEXT", 1, 0),
        "evidence_json": ("TEXT", 1, 0),
        "content_hash": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "error": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_workspace_indexes = {
        "workspace_id": ("TEXT", 0, 1),
        "spec_version": ("INTEGER", 1, 0),
        "spec_hash": ("TEXT", 1, 0),
        "workspace_fingerprint": ("TEXT", 1, 0),
        "index_markdown": ("TEXT", 1, 0),
        "content_hash": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "error": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_evidence = {
        "id": ("TEXT", 0, 1),
        "paper_id": ("INTEGER", 1, 0),
        "source_hash": ("TEXT", 1, 0),
        "section_id": ("TEXT", 1, 0),
        "quote": ("TEXT", 1, 0),
        "quote_start": ("INTEGER", 1, 0),
        "quote_end": ("INTEGER", 1, 0),
        "quote_hash": ("TEXT", 1, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_snapshots = {
        "id": ("TEXT", 0, 1),
        "thread_id": ("TEXT", 1, 0),
        "schema_version": ("INTEGER", 1, 0),
        "snapshot_json": ("TEXT", 1, 0),
        "content_hash": ("TEXT", 1, 0),
        "covered_through_message_id": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_verifications = {
        "id": ("TEXT", 0, 1),
        "thread_id": ("TEXT", 1, 0),
        "message_id": ("TEXT", 0, 0),
        "claim_text": ("TEXT", 1, 0),
        "evidence_json": ("TEXT", 1, 0),
        "locator_status": ("TEXT", 1, 0),
        "semantic_status": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
    }
    expected_build_jobs = {
        "id": ("TEXT", 0, 1),
        "workspace_id": ("TEXT", 1, 0),
        "requested_by_user_id": ("INTEGER", 1, 0),
        "input_fingerprint": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "phase": ("TEXT", 1, 0),
        "header_mode": ("TEXT", 1, 0),
        "header_spec_json": ("TEXT", 1, 0),
        "header_spec_version": ("INTEGER", 1, 0),
        "attempt_count": ("INTEGER", 1, 0),
        "max_attempts": ("INTEGER", 1, 0),
        "next_attempt_at": ("TEXT", 1, 0),
        "lease_owner": ("TEXT", 0, 0),
        "lease_generation": ("INTEGER", 1, 0),
        "lease_expires_at": ("TEXT", 0, 0),
        "heartbeat_at": ("TEXT", 0, 0),
        "error_code": ("TEXT", 0, 0),
        "error_message": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "started_at": ("TEXT", 0, 0),
        "updated_at": ("TEXT", 1, 0),
        "completed_at": ("TEXT", 0, 0),
    }
    expected_paper_tasks = {
        "id": ("TEXT", 0, 1),
        "job_id": ("TEXT", 1, 0),
        "workspace_id": ("TEXT", 1, 0),
        "paper_id": ("INTEGER", 1, 0),
        "source_hash": ("TEXT", 0, 0),
        "status": ("TEXT", 1, 0),
        "attempt_count": ("INTEGER", 1, 0),
        "max_attempts": ("INTEGER", 1, 0),
        "error": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
        "completed_at": ("TEXT", 0, 0),
    }
    expected_paper_l1 = {
        "paper_id": ("INTEGER", 0, 1),
        "source_hash": ("TEXT", 1, 0),
        "overview": ("TEXT", 0, 0),
        "status": ("TEXT", 1, 0),
        "attempt_count": ("INTEGER", 1, 0),
        "max_attempts": ("INTEGER", 1, 0),
        "error_code": ("TEXT", 0, 0),
        "error_message": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "updated_at": ("TEXT", 1, 0),
        "completed_at": ("TEXT", 0, 0),
        "priority": ("INTEGER", 1, 0),
        "lease_owner": ("TEXT", 0, 0),
        "lease_generation": ("INTEGER", 1, 0),
        "lease_expires_at": ("TEXT", 0, 0),
    }
    if (
        specs != expected_specs
        or workspace_papers != expected_workspace_papers
        or workspace_indexes != expected_workspace_indexes
        or evidence != expected_evidence
        or snapshots != expected_snapshots
        or verifications != expected_verifications
        or build_jobs != expected_build_jobs
        or paper_tasks != expected_paper_tasks
        or paper_l1 != expected_paper_l1
        or ("workspace_id", "workspaces", "id", "CASCADE") not in specs_fks
        or not {
            ("workspace_id", "workspaces", "id", "CASCADE"),
            ("paper_id", "papers", "id", "CASCADE"),
        }.issubset(workspace_paper_fks)
        or ("workspace_id", "workspaces", "id", "CASCADE") not in index_fks
        or ("paper_id", "papers", "id", "RESTRICT") not in evidence_fks
        or not {
            ("thread_id", "chat_threads", "id", "CASCADE"),
            ("covered_through_message_id", "chat_messages", "id", "CASCADE"),
        }.issubset(snapshot_fks)
        or not {
            ("thread_id", "chat_threads", "id", "CASCADE"),
            ("message_id", "chat_messages", "id", "SET NULL"),
        }.issubset(verification_fks)
        or not {
            ("workspace_id", "workspaces", "id", "CASCADE"),
            ("requested_by_user_id", "users", "id", "CASCADE"),
        }.issubset(build_job_fks)
        or not {
            ("job_id", "workspace_build_jobs", "id", "CASCADE"),
            ("workspace_id", "workspaces", "id", "CASCADE"),
            ("paper_id", "papers", "id", "CASCADE"),
        }.issubset(paper_task_fks)
        or ("paper_id", "papers", "id", "CASCADE") not in paper_l1_fks
    ):
        raise IncompatibleSchemaError(
            f"Database tiered context schema does not match version {SCHEMA_VERSION}; "
            f"rebuild it with: {_schema_reset_command(conn)}"
        )


def _assert_schema_compatible(conn: sqlite3.Connection) -> None:
    tables = _schema_tables(conn)
    if not tables:
        return
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version != SCHEMA_VERSION:
        raise IncompatibleSchemaError(
            f"Database schema version {version} is incompatible with required version "
            f"{SCHEMA_VERSION}. No data migration is provided; rebuild the database with: "
            f"{_schema_reset_command(conn)}"
        )

    paper_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
    thread_columns = {
        str(row[1]): int(row[3]) for row in conn.execute("PRAGMA table_info(chat_threads)").fetchall()
    }
    user_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(users)").fetchall()}
    note_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
    history_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(reading_history)").fetchall()
    }
    subscription_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(subscriptions)").fetchall()
    }
    upload_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(paper_uploads)").fetchall()
    }
    processing_job_rows = conn.execute(
        "PRAGMA table_info(paper_processing_jobs)"
    ).fetchall()
    processing_job_specs = {
        str(row[1]): (str(row[2]).upper(), int(row[3]), int(row[5]))
        for row in processing_job_rows
    }
    chat_message_column_rows = conn.execute("PRAGMA table_info(chat_messages)").fetchall()
    chat_message_columns = {str(row[1]) for row in chat_message_column_rows}
    chat_message_specs = {str(row[1]): (str(row[2]).upper(), int(row[3]), row[4]) for row in chat_message_column_rows}
    index_names = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name IS NOT NULL"
        ).fetchall()
    }
    expected_job_specs = {
        "id": ("TEXT", 0, 1),
        "paper_id": ("INTEGER", 1, 0),
        "requested_by_user_id": ("INTEGER", 1, 0),
        "input_fingerprint": ("TEXT", 1, 0),
        "status": ("TEXT", 1, 0),
        "phase": ("TEXT", 1, 0),
        "attempt_count": ("INTEGER", 1, 0),
        "max_attempts": ("INTEGER", 1, 0),
        "next_attempt_at": ("TEXT", 1, 0),
        "lease_owner": ("TEXT", 0, 0),
        "lease_generation": ("INTEGER", 1, 0),
        "lease_expires_at": ("TEXT", 0, 0),
        "heartbeat_at": ("TEXT", 0, 0),
        "last_progress_at": ("TEXT", 0, 0),
        "error_code": ("TEXT", 0, 0),
        "error_message": ("TEXT", 0, 0),
        "created_at": ("TEXT", 1, 0),
        "started_at": ("TEXT", 0, 0),
        "updated_at": ("TEXT", 1, 0),
        "completed_at": ("TEXT", 0, 0),
    }
    section_specs = _column_signature(conn, "paper_sections")
    section_fks = _foreign_key_signature(conn, "paper_sections")
    if (
        section_specs
        != {
            "paper_id": ("INTEGER", 1, 1),
            "section_id": ("TEXT", 1, 2),
            "title": ("TEXT", 1, 0),
            "content": ("TEXT", 1, 0),
        }
        or ("paper_id", "papers", "id", "CASCADE") not in section_fks
        or any(name.startswith("paper_" + "chunks") for name in tables)
    ):
        raise IncompatibleSchemaError(
            f"Database section schema does not match version {SCHEMA_VERSION}; "
            f"rebuild it with: {_schema_reset_command(conn)}"
        )
    required_paper_columns = {"source", "source_id", "asset_id", "processing_status"}
    if not required_paper_columns.issubset(paper_columns) or "title_hash" in paper_columns:
        raise IncompatibleSchemaError(
            f"Database schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    if thread_columns.get("paper_id") != 0:
        raise IncompatibleSchemaError(
            f"Database chat schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    if not {"username", "password_hash", "is_active", "updated_at"}.issubset(user_columns):
        raise IncompatibleSchemaError(
            f"Database user schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    if any(
        "user_id" not in columns
        for columns in (note_columns, history_columns, subscription_columns)
    ):
        raise IncompatibleSchemaError(
            f"Database private-data schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    if not {
        "paper_id",
        "owner_user_id",
        "visibility",
        "provenance",
        "moderation_status",
        "original_filename",
    }.issubset(upload_columns):
        raise IncompatibleSchemaError(
            f"Database upload schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    job_fks = {
        (str(row[3]), str(row[2]), str(row[4]), str(row[6]).upper())
        for row in conn.execute("PRAGMA foreign_key_list(paper_processing_jobs)").fetchall()
    }
    job_indexes = _index_signature(conn, "paper_processing_jobs")
    job_sql = _table_sql(conn, "paper_processing_jobs")
    if (
        processing_job_specs != expected_job_specs
        or not {
            ("paper_id", "papers", "id", "CASCADE"),
            ("requested_by_user_id", "users", "id", "RESTRICT"),
        }.issubset(job_fks)
        or job_indexes.get("idx_paper_processing_jobs_runnable") != (
            0,
            ("status", "next_attempt_at", "lease_expires_at", "created_at"),
        )
        or job_indexes.get("idx_paper_processing_jobs_requester") != (
            0,
            ("requested_by_user_id", "status", "updated_at"),
        )
        or "paper_id integer not null unique references papers(id) on delete cascade" not in job_sql
        or "check(length(input_fingerprint) = 64)" not in job_sql
        or "'queued', 'running', 'retry_wait', 'completed', 'failed'" not in job_sql
        or "'queued', 'download', 'parse', 'index', 'completed'" not in job_sql
        or "check(max_attempts between 1 and 10)" not in job_sql
        or "status = 'running' and lease_owner is not null and lease_expires_at is not null" not in job_sql
        or "status != 'completed' or phase = 'completed'" not in job_sql
    ):
        raise IncompatibleSchemaError(
            f"Database paper processing schema does not match version {SCHEMA_VERSION}; "
            f"rebuild it with: {_schema_reset_command(conn)}"
        )
    if "content_parts_json" not in chat_message_columns or chat_message_specs.get(
        "content_parts_json"
    ) != ("TEXT", 1, "'[]'"):
        raise IncompatibleSchemaError(
            f"Database chat message schema does not match version {SCHEMA_VERSION}; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    retired_tables = {
        "research_runs",
        "research_steps",
        "research_events",
        "research_decisions",
        "research_artifacts",
        "research_run_papers",
        "research_model_calls",
        "research_evidence",
        "research_citations",
        "research_artifact_dependencies",
        "research_project_citation_refs",
    }
    if tables.intersection(retired_tables):
        raise IncompatibleSchemaError(
            "Database retains retired research workflow tables; rebuild it with: "
            f"{_schema_reset_command(conn)}"
        )
    _assert_project_collection_schema(conn)
    _assert_context_index_schema(conn)


def init_schema(conn: sqlite3.Connection) -> None:
    tables = _schema_tables(conn)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if tables and version in {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18}:
        apply_migrations(
            conn,
            [
                V3_MIGRATION,
                V4_MIGRATION,
                V5_MIGRATION,
                V6_MIGRATION,
                V7_MIGRATION,
                V8_MIGRATION,
                V9_MIGRATION,
                V10_MIGRATION,
                V11_MIGRATION,
                V12_MIGRATION,
                V13_MIGRATION,
                V14_MIGRATION,
                V15_MIGRATION,
                V16_MIGRATION,
                V17_MIGRATION,
                V18_MIGRATION,
                V19_MIGRATION,
            ],
            target_version=SCHEMA_VERSION,
        )
    _assert_schema_compatible(conn)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS papers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            source_id TEXT NOT NULL,
            source_url TEXT,
            venue TEXT,
            pdf_url TEXT,
            asset_id TEXT,
            title TEXT NOT NULL,
            authors_json TEXT NOT NULL,
            abstract TEXT NOT NULL,
            categories_json TEXT NOT NULL,
            primary_category TEXT NOT NULL,
            published_at TEXT NOT NULL,
            updated_at TEXT,
            processing_status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source, source_id)
        );

        CREATE TABLE IF NOT EXISTS wiki_sections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            section TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(paper_id, section)
        );

        CREATE TABLE IF NOT EXISTS concepts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS paper_concepts (
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
            relation TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            PRIMARY KEY (paper_id, concept_id)
        );

        CREATE TABLE IF NOT EXISTS concept_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
            target_concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
            relation TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            UNIQUE(source_concept_id, target_concept_id, relation)
        );

        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            note TEXT NOT NULL,
            comment TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS reading_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            topic TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, topic)
        );

        CREATE TABLE IF NOT EXISTS paper_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL UNIQUE REFERENCES papers(id) ON DELETE CASCADE,
            parser_name TEXT NOT NULL DEFAULT 'docling',
            parser_version TEXT,
            source_hash TEXT,
            content_markdown TEXT NOT NULL DEFAULT '',
            structure_json TEXT NOT NULL DEFAULT '{}',
            token_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            error TEXT,
            parsed_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS paper_sections (
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            section_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            PRIMARY KEY (paper_id, section_id)
        );

        CREATE TABLE IF NOT EXISTS summary_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            content TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_version TEXT NOT NULL DEFAULT 'paper-summary-v1',
            source_hash TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS workspaces (
            id TEXT PRIMARY KEY,
            owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 160),
            description TEXT NOT NULL DEFAULT '',
            project_id TEXT REFERENCES research_projects(id) ON DELETE CASCADE,
            folder_id INTEGER REFERENCES library_folders(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK((project_id IS NOT NULL) != (folder_id IS NOT NULL)),
            UNIQUE(owner_user_id, title)
        );
        CREATE TABLE IF NOT EXISTS chat_threads (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            paper_id INTEGER REFERENCES papers(id) ON DELETE CASCADE,
            workspace_id TEXT REFERENCES workspaces(id) ON DELETE SET NULL,
            title TEXT NOT NULL DEFAULT '新对话',
            active_leaf_id TEXT,
            message_token_limit INTEGER NOT NULL DEFAULT __CHAT_HISTORY_TOKEN_BUDGET__,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
            parent_id TEXT REFERENCES chat_messages(id),
            source_message_id TEXT REFERENCES chat_messages(id),
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
            content TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'complete',
            token_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT,
            content_parts_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS chat_runs (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
            input_message_id TEXT NOT NULL REFERENCES chat_messages(id),
            output_message_id TEXT NOT NULL UNIQUE REFERENCES chat_messages(id),
            status TEXT NOT NULL DEFAULT 'running',
            model TEXT,
            usage_json TEXT NOT NULL DEFAULT '{}',
            error TEXT,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS library_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            parent_id INTEGER REFERENCES library_folders(id) ON DELETE RESTRICT,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            is_system INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, parent_id, name)
        );

        CREATE TABLE IF NOT EXISTS library_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            folder_id INTEGER NOT NULL REFERENCES library_folders(id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, paper_id)
        );

        CREATE TABLE IF NOT EXISTS paper_uploads (
            paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
            owner_user_id INTEGER REFERENCES users(id) ON DELETE RESTRICT,
            visibility TEXT NOT NULL CHECK(visibility IN ('private', 'public')),
            provenance TEXT NOT NULL CHECK(provenance IN ('user_upload', 'legacy_upload')),
            moderation_status TEXT NOT NULL
                CHECK(moderation_status IN ('unreviewed', 'approved', 'rejected')),
            original_filename TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(provenance = 'legacy_upload' OR owner_user_id IS NOT NULL)
        );

        CREATE INDEX IF NOT EXISTS idx_papers_category ON papers(primary_category);
        CREATE INDEX IF NOT EXISTS idx_papers_published ON papers(published_at);
        CREATE INDEX IF NOT EXISTS idx_papers_source ON papers(source);
        CREATE INDEX IF NOT EXISTS idx_papers_asset ON papers(asset_id);
        CREATE INDEX IF NOT EXISTS idx_wiki_sections_section ON wiki_sections(section);
        CREATE INDEX IF NOT EXISTS idx_notes_user_paper ON notes(user_id, paper_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_reading_history_user ON reading_history(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_subscriptions_user ON subscriptions(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_summary_versions_paper ON summary_versions(paper_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_chat_threads_paper ON chat_threads(user_id, paper_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_chat_threads_workspace ON chat_threads(user_id, workspace_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_chat_messages_parent ON chat_messages(parent_id);
        CREATE INDEX IF NOT EXISTS idx_library_folders_user ON library_folders(user_id, parent_id);
        CREATE INDEX IF NOT EXISTS idx_library_items_folder ON library_items(user_id, folder_id);
        CREATE INDEX IF NOT EXISTS idx_paper_uploads_owner ON paper_uploads(owner_user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_paper_uploads_visibility ON paper_uploads(visibility, moderation_status);
        """.replace(
            "__CHAT_HISTORY_TOKEN_BUDGET__",
            str(DEFAULT_CHAT_HISTORY_TOKEN_BUDGET),
        )
    )
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'research_projects'"
    ).fetchone():
        create_fresh_project_collection_schema(conn)
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'paper_processing_jobs'"
    ).fetchone():
        for statement in PAPER_PROCESSING_SCHEMA_SQL.split(";"):
            if statement.strip():
                conn.execute(statement)
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workspace_build_jobs'"
    ).fetchone():
        create_fresh_task3_schema(conn)
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'paper_l1_overviews'"
    ).fetchone():
        V17_MIGRATION.apply(conn)
        V18_MIGRATION.apply(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    _assert_schema_compatible(conn)
    conn.commit()


def init_db(path: Path | str | None = None) -> None:
    with connect(path) as conn:
        init_schema(conn)
