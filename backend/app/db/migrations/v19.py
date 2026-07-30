from __future__ import annotations

import sqlite3

from ...services.paper_sections import extract_paper_sections
from .runner import Migration


def migrate_v18_to_v19(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        ALTER TABLE paper_sections
        ADD COLUMN title TEXT NOT NULL DEFAULT ''
        """
    )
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
        conn.execute("DELETE FROM paper_sections WHERE paper_id = ?", (paper_id,))
        conn.executemany(
            """
            INSERT INTO paper_sections(paper_id, section_id, title, content)
            VALUES (?, ?, ?, ?)
            """,
            (
                (paper_id, section.section_id, section.title, section.content)
                for section in sections
            ),
        )


MIGRATION = Migration(
    version=19,
    name="paper-section-titles",
    apply=migrate_v18_to_v19,
)
