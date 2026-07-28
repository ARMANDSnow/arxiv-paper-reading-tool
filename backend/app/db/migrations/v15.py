from __future__ import annotations

import sqlite3

from .runner import Migration


PROJECT_COLLECTION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS research_projects (
    id TEXT PRIMARY KEY,
    owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 200),
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'archived')),
    items_revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(owner_user_id, title)
);

CREATE TABLE IF NOT EXISTS research_project_items (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES research_projects(id) ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK(position >= 0),
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(project_id, paper_id),
    UNIQUE(project_id, position)
);

CREATE INDEX IF NOT EXISTS idx_project_collections_owner
    ON research_projects(owner_user_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_project_collection_items_project
    ON research_project_items(project_id, position, added_at);
CREATE INDEX IF NOT EXISTS idx_project_collection_items_paper
    ON research_project_items(paper_id, project_id);
"""


OLD_RESEARCH_TABLES = (
    "research_project_citation_refs",
    "research_artifact_dependencies",
    "research_citations",
    "research_evidence",
    "research_model_calls",
    "research_artifacts",
    "research_run_papers",
    "research_decisions",
    "research_events",
    "research_steps",
    "research_runs",
)


def _execute_statements(conn: sqlite3.Connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            conn.execute(statement)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone() is not None


def create_fresh_project_collection_schema(conn: sqlite3.Connection) -> None:
    _execute_statements(conn, PROJECT_COLLECTION_SCHEMA_SQL)


def migrate_v14_to_v15(conn: sqlite3.Connection) -> None:
    # Preserve only papers that were explicitly members of a project. Runs,
    # reports, artifacts, and their run-bound evidence are intentionally retired.
    conn.execute(
        """
        CREATE TEMP TABLE retained_project_papers (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            paper_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    if _table_exists(conn, "research_project_items"):
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(research_project_items)")
        }
        if {"id", "project_id", "paper_id", "position", "added_at", "updated_at"}.issubset(columns):
            if "item_type" in columns:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO retained_project_papers(
                        id, project_id, paper_id, position, added_at, updated_at
                    )
                    SELECT id, project_id, paper_id, position, added_at, updated_at
                    FROM research_project_items
                    WHERE item_type = 'paper' AND paper_id IS NOT NULL
                    """
                )
            else:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO retained_project_papers(
                        id, project_id, paper_id, position, added_at, updated_at
                    )
                    SELECT id, project_id, paper_id, position, added_at, updated_at
                    FROM research_project_items
                    WHERE paper_id IS NOT NULL
                    """
                )

    conn.execute("DROP TABLE IF EXISTS research_project_items")
    for name in OLD_RESEARCH_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {name}")
    _execute_statements(conn, PROJECT_COLLECTION_SCHEMA_SQL)
    conn.execute(
        """
        INSERT OR IGNORE INTO research_project_items(
            id, project_id, paper_id, position, added_at, updated_at
        )
        SELECT id, project_id, paper_id, position, added_at, updated_at
        FROM retained_project_papers
        WHERE EXISTS (SELECT 1 FROM research_projects p WHERE p.id = project_id)
          AND EXISTS (SELECT 1 FROM papers p WHERE p.id = paper_id)
        """
    )
    conn.execute("DROP TABLE retained_project_papers")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError("v15 migration produced invalid foreign keys")


MIGRATION = Migration(
    version=15,
    name="retire-legacy-research-workflows",
    apply=migrate_v14_to_v15,
)
