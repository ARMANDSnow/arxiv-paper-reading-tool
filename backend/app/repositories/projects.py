from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from .context_indexes import mark_workspace_indexes_for_project_stale
from .uploads import existing_accessible_paper_ids, paper_is_accessible


class ProjectNotFoundError(ValueError):
    pass


class ProjectConflictError(ValueError):
    pass


def _owned_project(conn: sqlite3.Connection, project_id: str, user_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM research_projects WHERE id = ? AND owner_user_id = ?",
        (project_id, user_id),
    ).fetchone()
    if row is None:
        raise ProjectNotFoundError("project not found")
    return row


def _project(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def list_projects(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    where = "WHERE p.owner_user_id = ?"
    params: list[Any] = [user_id]
    if status is not None:
        if status not in {"active", "archived"}:
            raise ValueError("invalid project status")
        where += " AND p.status = ?"
        params.append(status)
    rows = conn.execute(
        f"""
        SELECT p.*, COUNT(i.id) AS item_count
        FROM research_projects p
        LEFT JOIN research_project_items i ON i.project_id = p.id
        {where}
        GROUP BY p.id
        ORDER BY p.updated_at DESC, p.created_at DESC
        """,
        tuple(params),
    ).fetchall()
    return [_project(row) for row in rows]


def create_project(
    conn: sqlite3.Connection,
    user_id: int,
    title: str,
    description: str = "",
) -> dict[str, Any]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("project title is required")
    project_id = f"project_{uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO research_projects(id, owner_user_id, title, description)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, user_id, clean_title, description.strip()),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ProjectConflictError("project title already exists") from exc
    return get_project(conn, project_id, user_id)


def get_project(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    *,
    include_items: bool = True,
) -> dict[str, Any]:
    project = _project(_owned_project(conn, project_id, user_id))
    count = conn.execute(
        "SELECT COUNT(*) FROM research_project_items WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    project["item_count"] = int(count[0]) if count else 0
    if include_items:
        project["items"] = list_project_items(conn, project_id, user_id)
    return project


def update_project(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    *,
    title: str,
    description: str,
) -> dict[str, Any]:
    _owned_project(conn, project_id, user_id)
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("project title is required")
    try:
        conn.execute(
            """
            UPDATE research_projects
            SET title = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (clean_title, description.strip(), project_id),
        )
        mark_workspace_indexes_for_project_stale(conn, project_id)
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ProjectConflictError("project title already exists") from exc
    return get_project(conn, project_id, user_id)


def delete_project(conn: sqlite3.Connection, project_id: str, user_id: int) -> None:
    _owned_project(conn, project_id, user_id)
    conn.execute("DELETE FROM research_projects WHERE id = ?", (project_id,))
    conn.commit()


def set_project_status(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    *,
    status: str,
) -> dict[str, Any]:
    if status not in {"active", "archived"}:
        raise ValueError("invalid project status")
    _owned_project(conn, project_id, user_id)
    conn.execute(
        "UPDATE research_projects SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (status, project_id),
    )
    conn.commit()
    return get_project(conn, project_id, user_id)


def list_project_items(conn: sqlite3.Connection, project_id: str, user_id: int) -> list[dict[str, Any]]:
    _owned_project(conn, project_id, user_id)
    rows = conn.execute(
        """
        SELECT i.id, i.project_id, i.paper_id, i.position, i.added_at, i.updated_at,
               p.title, p.authors_json, p.abstract
        FROM research_project_items i
        JOIN papers p ON p.id = i.paper_id
        WHERE i.project_id = ?
        ORDER BY i.position, i.added_at
        """,
        (project_id,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["item_type"] = "paper"
        item["dependency_status"] = (
            "current" if paper_is_accessible(conn, int(row["paper_id"]), user_id) else "inaccessible"
        )
        result.append(item)
    return result


def list_paper_project_backlinks(
    conn: sqlite3.Connection,
    paper_id: int,
    user_id: int,
) -> list[dict[str, Any]]:
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ProjectNotFoundError("paper not found")
    rows = conn.execute(
        """
        SELECT p.id AS project_id, p.title AS project_title,
               p.status AS project_status, i.id AS item_id
        FROM research_project_items i
        JOIN research_projects p ON p.id = i.project_id
        WHERE i.paper_id = ? AND p.owner_user_id = ?
        ORDER BY p.updated_at DESC, p.created_at DESC
        """,
        (paper_id, user_id),
    ).fetchall()
    return [dict(row) for row in rows]


def add_project_item(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    item_type: str = "paper",
    *,
    paper_id: int | None = None,
    **_: Any,
) -> dict[str, Any]:
    if item_type != "paper" or paper_id is None:
        raise ValueError("project collections only accept paper items")
    project = _owned_project(conn, project_id, user_id)
    if str(project["status"]) != "active":
        raise ProjectConflictError("archived project is read-only")
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ProjectNotFoundError("paper not found")
    existing = conn.execute(
        "SELECT id FROM research_project_items WHERE project_id = ? AND paper_id = ?",
        (project_id, paper_id),
    ).fetchone()
    if existing is not None:
        return next(item for item in list_project_items(conn, project_id, user_id) if item["id"] == existing["id"])
    position_row = conn.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 FROM research_project_items WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    item_id = f"project_item_{uuid4().hex}"
    conn.execute(
        """
        INSERT INTO research_project_items(id, project_id, paper_id, position)
        VALUES (?, ?, ?, ?)
        """,
        (item_id, project_id, paper_id, int(position_row[0])),
    )
    conn.execute(
        """
        UPDATE research_projects
        SET items_revision = items_revision + 1, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (project_id,),
    )
    mark_workspace_indexes_for_project_stale(conn, project_id)
    conn.commit()
    return next(item for item in list_project_items(conn, project_id, user_id) if item["id"] == item_id)


def add_project_items(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    paper_ids: list[int],
) -> dict[str, Any]:
    unique_paper_ids = list(dict.fromkeys(paper_ids))
    if not unique_paper_ids or any(paper_id < 1 for paper_id in unique_paper_ids):
        raise ValueError("paper_ids must contain positive integers")

    conn.execute("BEGIN IMMEDIATE")
    try:
        project = _owned_project(conn, project_id, user_id)
        if str(project["status"]) != "active":
            raise ProjectConflictError("archived project is read-only")

        accessible_ids = existing_accessible_paper_ids(conn, unique_paper_ids, user_id)
        placeholders = ",".join("?" for _ in unique_paper_ids)
        existing_rows = conn.execute(
            f"""
            SELECT paper_id FROM research_project_items
            WHERE project_id = ? AND paper_id IN ({placeholders})
            """,
            (project_id, *unique_paper_ids),
        ).fetchall()
        existing_ids = {int(row["paper_id"]) for row in existing_rows} & accessible_ids
        added_ids = [
            paper_id
            for paper_id in unique_paper_ids
            if paper_id in accessible_ids and paper_id not in existing_ids
        ]
        failed_ids = [paper_id for paper_id in unique_paper_ids if paper_id not in accessible_ids]

        if added_ids:
            position_row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM research_project_items WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            first_position = int(position_row[0])
            conn.executemany(
                """
                INSERT INTO research_project_items(id, project_id, paper_id, position)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (f"project_item_{uuid4().hex}", project_id, paper_id, first_position + offset)
                    for offset, paper_id in enumerate(added_ids)
                ],
            )
            conn.execute(
                """
                UPDATE research_projects
                SET items_revision = items_revision + 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (project_id,),
            )
            mark_workspace_indexes_for_project_stale(conn, project_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "added_paper_ids": added_ids,
        "existing_paper_ids": [
            paper_id for paper_id in unique_paper_ids if paper_id in existing_ids
        ],
        "failed": [
            {"paper_id": paper_id, "reason": "paper_not_found"}
            for paper_id in failed_ids
        ],
    }


def remove_project_item(conn: sqlite3.Connection, project_id: str, item_id: str, user_id: int) -> None:
    project = _owned_project(conn, project_id, user_id)
    if str(project["status"]) != "active":
        raise ProjectConflictError("archived project is read-only")
    cursor = conn.execute(
        "DELETE FROM research_project_items WHERE id = ? AND project_id = ?",
        (item_id, project_id),
    )
    if cursor.rowcount != 1:
        raise ProjectNotFoundError("project item not found")
    conn.execute(
        """
        UPDATE research_projects
        SET items_revision = items_revision + 1, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (project_id,),
    )
    mark_workspace_indexes_for_project_stale(conn, project_id)
    conn.commit()


def reorder_project_items(
    conn: sqlite3.Connection,
    project_id: str,
    item_ids: list[str],
    user_id: int,
) -> list[dict[str, Any]]:
    project = _owned_project(conn, project_id, user_id)
    if str(project["status"]) != "active":
        raise ProjectConflictError("archived project is read-only")
    current = list_project_items(conn, project_id, user_id)
    if set(item_ids) != {str(item["id"]) for item in current} or len(item_ids) != len(current):
        raise ValueError("item_ids must exactly match project items")
    for position, item_id in enumerate(item_ids):
        conn.execute(
            "UPDATE research_project_items SET position = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (position, item_id),
        )
    conn.execute(
        """
        UPDATE research_projects
        SET items_revision = items_revision + 1, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (project_id,),
    )
    mark_workspace_indexes_for_project_stale(conn, project_id)
    conn.commit()
    return list_project_items(conn, project_id, user_id)
