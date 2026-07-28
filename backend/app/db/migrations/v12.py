from __future__ import annotations

import sqlite3

from ...services.paper_sections import extract_paper_sections
from .runner import Migration
from .v9 import INDEX_SQL, RESEARCH_PROJECT_SCHEMA_SQL


PAPER_SECTIONS_SCHEMA_SQL = """
CREATE TABLE paper_sections (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    section_id TEXT NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (paper_id, section_id)
)
"""

SECTION_EVIDENCE_SCHEMA_SQL = """
CREATE TABLE research_evidence (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    opened_by_step_id TEXT NOT NULL REFERENCES research_steps(id) ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE RESTRICT,
    section_id TEXT NOT NULL,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_hash TEXT NOT NULL CHECK(
        length(source_hash) = 64 AND source_hash NOT GLOB '*[^0-9a-f]*'
    ),
    quote TEXT NOT NULL,
    quote_start INTEGER NOT NULL CHECK(quote_start >= 0),
    quote_end INTEGER NOT NULL CHECK(quote_end >= quote_start),
    quote_hash TEXT NOT NULL CHECK(
        length(quote_hash) = 64 AND quote_hash NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('valid', 'stale', 'inaccessible', 'invalid')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(run_id, paper_id, section_id, source_hash, quote_start, quote_end)
);

CREATE TABLE research_citations (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    artifact_id TEXT NOT NULL REFERENCES research_artifacts(id) ON DELETE CASCADE,
    artifact_version INTEGER NOT NULL CHECK(artifact_version >= 1),
    citation_key TEXT NOT NULL CHECK(length(trim(citation_key)) > 0),
    claim_id TEXT NOT NULL CHECK(length(trim(claim_id)) > 0),
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE RESTRICT,
    section_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL REFERENCES research_evidence(id) ON DELETE RESTRICT,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_hash TEXT NOT NULL CHECK(
        length(source_hash) = 64 AND source_hash NOT GLOB '*[^0-9a-f]*'
    ),
    quote TEXT NOT NULL,
    quote_start INTEGER NOT NULL CHECK(quote_start >= 0),
    quote_end INTEGER NOT NULL CHECK(quote_end >= quote_start),
    quote_hash TEXT NOT NULL CHECK(
        length(quote_hash) = 64 AND quote_hash NOT GLOB '*[^0-9a-f]*'
    ),
    status TEXT NOT NULL CHECK(status IN ('valid', 'stale', 'inaccessible', 'invalid')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(artifact_id, artifact_version, citation_key)
);

CREATE INDEX idx_research_evidence_run_paper
    ON research_evidence(run_id, paper_id, source_hash, section_id);
CREATE INDEX idx_research_citations_run_status
    ON research_citations(run_id, status, citation_key);
CREATE INDEX idx_research_citations_evidence
    ON research_citations(evidence_id, artifact_id, artifact_version);
"""


def _execute_statements(conn: sqlite3.Connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            conn.execute(statement)


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(str(row[1]) == column for row in conn.execute(f"PRAGMA table_info({table})"))


def _retire_chunk_research_data(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM research_artifact_dependencies "
        "WHERE dependency_type IN ('citation', 'evidence')"
    )
    conn.execute(
        "DELETE FROM research_project_citation_refs "
        "WHERE reference_type IN ('citation', 'evidence')"
    )
    conn.execute(
        "UPDATE research_artifacts SET status = 'stale', updated_at = CURRENT_TIMESTAMP "
        "WHERE status = 'completed' AND artifact_type IN "
        "('paper_brief', 'extraction_result', 'synthesis_plan', 'comparison_matrix', "
        "'synthesis_claims', 'citation_registry', 'citation_validation_result', 'research_report')"
    )
    conn.execute("DROP TABLE IF EXISTS research_citations")
    conn.execute("DROP TABLE IF EXISTS research_evidence")
    _execute_statements(conn, SECTION_EVIDENCE_SCHEMA_SQL)


def _backfill_paper_sections(conn: sqlite3.Connection) -> None:
    tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }
    if "paper_documents" not in tables:
        return
    rows = conn.execute(
        """
        SELECT paper_id, content_markdown
        FROM paper_documents
        WHERE status = 'completed' AND length(trim(content_markdown)) > 0
        ORDER BY paper_id
        """
    ).fetchall()
    for row in rows:
        paper_id = int(row["paper_id"])
        sections = extract_paper_sections(str(row["content_markdown"]))
        conn.executemany(
            "INSERT INTO paper_sections(paper_id, section_id, content) VALUES (?, ?, ?)",
            ((paper_id, section.section_id, section.content) for section in sections),
        )


def migrate_v11_to_v12(conn: sqlite3.Connection) -> None:
    _retire_chunk_research_data(conn)
    retired_table = "paper_" + "chunks"
    retired_fts = retired_table + "_fts"
    conn.execute("DROP TRIGGER IF EXISTS trg_paper_chunks_delete_fts")
    conn.execute(f"DROP TABLE IF EXISTS {retired_fts}")
    conn.execute(f"DROP TABLE IF EXISTS {retired_table}")
    conn.execute("DROP TABLE IF EXISTS paper_sections")
    conn.execute(PAPER_SECTIONS_SCHEMA_SQL)
    _backfill_paper_sections(conn)
    if _column_exists(conn, "wiki_sections", "embedding_json"):
        conn.execute("ALTER TABLE wiki_sections DROP COLUMN embedding_json")
    if _column_exists(conn, "concepts", "embedding_json"):
        conn.execute("ALTER TABLE concepts DROP COLUMN embedding_json")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError("v12 migration produced invalid foreign keys")


def create_fresh_research_schema(conn: sqlite3.Connection) -> None:
    schema = RESEARCH_PROJECT_SCHEMA_SQL
    evidence_start = schema.index("CREATE TABLE research_evidence_v9")
    dependent_start = schema.index("CREATE TABLE research_project_items")
    schema = schema[:evidence_start] + SECTION_EVIDENCE_SCHEMA_SQL + schema[dependent_start:]
    for name in (
        "research_runs",
        "research_steps",
        "research_events",
        "research_decisions",
        "research_artifacts",
        "research_run_papers",
        "research_model_calls",
        "research_evidence",
        "research_citations",
    ):
        schema = schema.replace(f"{name}_v9", name)
    indexes = "".join(
        f"{statement};"
        for statement in INDEX_SQL.split(";")
        if statement.strip()
        and not statement.lstrip().startswith(
            (
                "CREATE INDEX idx_research_evidence_",
                "CREATE INDEX idx_research_citations_",
            )
        )
    )
    _execute_statements(conn, schema)
    _execute_statements(conn, indexes)


MIGRATION = Migration(version=12, name="section-context", apply=migrate_v11_to_v12)
