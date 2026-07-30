from __future__ import annotations

import sqlite3

from .runner import Migration


def migrate_v15_to_v16(conn: sqlite3.Connection) -> None:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(workspace_build_jobs)")}
    if "header_mode" not in columns:
        conn.execute(
            "ALTER TABLE workspace_build_jobs "
            "ADD COLUMN header_mode TEXT NOT NULL DEFAULT 'default' "
            "CHECK(header_mode IN ('default', 'auto', 'custom'))"
        )
    if "header_spec_json" not in columns:
        conn.execute(
            "ALTER TABLE workspace_build_jobs "
            "ADD COLUMN header_spec_json TEXT NOT NULL DEFAULT '{}'"
        )
    if "header_spec_version" not in columns:
        conn.execute(
            "ALTER TABLE workspace_build_jobs "
            "ADD COLUMN header_spec_version INTEGER NOT NULL DEFAULT 1"
        )


MIGRATION = Migration(
    version=16,
    name="workspace-build-header-spec-snapshots",
    apply=migrate_v15_to_v16,
)
