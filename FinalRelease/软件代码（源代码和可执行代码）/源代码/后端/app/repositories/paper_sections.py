from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from ..services.paper_sections import PaperSection, normalize_section_id


def replace_paper_sections(
    conn: sqlite3.Connection,
    paper_id: int,
    sections: Iterable[PaperSection],
    *,
    commit: bool = True,
) -> None:
    savepoint = "replace_paper_sections"
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        conn.execute("DELETE FROM paper_sections WHERE paper_id = ?", (paper_id,))
        conn.executemany(
            """
            INSERT INTO paper_sections(paper_id, section_id, title, content)
            VALUES (?, ?, ?, ?)
            """,
            (
                (paper_id, section.section_id, section.title, section.content)
                for section in sections
                if section.content.strip()
            ),
        )
    except sqlite3.Error:
        conn.execute(f"ROLLBACK TO {savepoint}")
        conn.execute(f"RELEASE {savepoint}")
        raise
    conn.execute(f"RELEASE {savepoint}")
    if commit:
        conn.commit()


def list_paper_sections(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT paper_id, section_id, title, content FROM paper_sections "
        "WHERE paper_id = ? ORDER BY rowid",
        (paper_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_paper_section(
    conn: sqlite3.Connection,
    paper_id: int,
    section_ref: str,
) -> dict[str, Any] | None:
    section_id = normalize_section_id(section_ref)
    if not section_id:
        return None
    row = conn.execute(
        "SELECT paper_id, section_id, title, content FROM paper_sections "
        "WHERE paper_id = ? AND section_id = ?",
        (paper_id, section_id),
    ).fetchone()
    return dict(row) if row is not None else None
