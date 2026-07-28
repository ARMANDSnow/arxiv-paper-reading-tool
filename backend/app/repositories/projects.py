from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from typing import Any, cast

from .research import (
    ResearchConflictError,
    ResearchNotFoundError,
)
from .research_citations import _citation_status, _evidence_status
from .research_data import (
    _artifact_integrity_valid,
    _artifact_is_current,
)
from .uploads import paper_is_accessible


_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
_HASH = re.compile(r"^[0-9a-f]{64}$")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _decoded(value: str | None, fallback: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _owned_project(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    *,
    writable: bool = False,
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM research_projects WHERE id = ? AND owner_user_id = ?",
        (project_id, user_id),
    ).fetchone()
    if row is None:
        raise ResearchNotFoundError("research project not found")
    if writable and str(row["status"]) != "active":
        raise ResearchConflictError("archived research project is read-only")
    return cast(sqlite3.Row, row)


def _project_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "owner_user_id": int(row["owner_user_id"]),
        "title": str(row["title"]),
        "description": str(row["description"]),
        "status": str(row["status"]),
        "items_revision": int(row["items_revision"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _validate_project_text(title: str, description: str) -> tuple[str, str]:
    clean_title = title.strip()
    clean_description = description.strip()
    if not 1 <= len(clean_title) <= 200:
        raise ValueError("project title must contain 1 to 200 characters")
    if len(clean_description) > 4_000:
        raise ValueError("project description must not exceed 4000 characters")
    return clean_title, clean_description


def create_project(
    conn: sqlite3.Connection,
    user_id: int,
    title: str,
    description: str = "",
) -> dict[str, Any]:
    clean_title, clean_description = _validate_project_text(title, description)
    project_id = str(uuid.uuid4())
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """
            INSERT INTO research_projects(id, owner_user_id, title, description)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, user_id, clean_title, clean_description),
        )
        row = conn.execute(
            "SELECT * FROM research_projects WHERE id = ?", (project_id,)
        ).fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if row is None:
        raise RuntimeError("research project disappeared")
    return {**_project_payload(row), "items": []}


def list_projects(
    conn: sqlite3.Connection,
    user_id: int,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in {"active", "archived"}:
        raise ValueError("unsupported project status")
    where = "owner_user_id = ?"
    params: list[Any] = [user_id]
    if status is not None:
        where += " AND status = ?"
        params.append(status)
    rows = conn.execute(
        f"SELECT * FROM research_projects WHERE {where} ORDER BY updated_at DESC, created_at DESC",
        tuple(params),
    ).fetchall()
    return [_project_payload(row) for row in rows]


def get_project(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    include_items: bool = True,
) -> dict[str, Any]:
    row = _owned_project(conn, project_id, user_id)
    result = _project_payload(row)
    if include_items:
        result["items"] = list_project_items(conn, project_id, user_id)
    return result


def update_project(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    *,
    title: str,
    description: str,
) -> dict[str, Any]:
    clean_title, clean_description = _validate_project_text(title, description)
    conn.execute("BEGIN IMMEDIATE")
    try:
        _owned_project(conn, project_id, user_id, writable=True)
        conn.execute(
            f"UPDATE research_projects SET title = ?, description = ?, "
            f"items_revision = items_revision + 1, updated_at = {_NOW} WHERE id = ?",
            (clean_title, clean_description, project_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_project(conn, project_id, user_id)


def set_project_status(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    status: str,
) -> dict[str, Any]:
    if status not in {"active", "archived"}:
        raise ValueError("unsupported project status")
    conn.execute("BEGIN IMMEDIATE")
    try:
        project = _owned_project(conn, project_id, user_id)
        if str(project["status"]) != status:
            conn.execute(
                f"UPDATE research_projects SET status = ?, items_revision = items_revision + 1, updated_at = {_NOW} WHERE id = ?",
                (status, project_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_project(conn, project_id, user_id)


def delete_project(conn: sqlite3.Connection, project_id: str, user_id: int) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        project = _owned_project(conn, project_id, user_id)
        if str(project["status"]) != "archived":
            raise ResearchConflictError("research project must be archived before deletion")
        conn.execute("DELETE FROM research_project_items WHERE project_id = ?", (project_id,))
        cursor = conn.execute(
            "DELETE FROM research_projects WHERE id = ? AND owner_user_id = ?",
            (project_id, user_id),
        )
        if cursor.rowcount != 1:
            raise ResearchConflictError("research project changed during deletion")
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ResearchConflictError("research project is still referenced") from exc
    except Exception:
        conn.rollback()
        raise


def _paper_snapshot(
    conn: sqlite3.Connection, paper_id: int, user_id: int
) -> tuple[str, dict[str, Any]]:
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ResearchNotFoundError("research paper not found")
    row = conn.execute(
        """
        SELECT p.id, p.source, p.source_id, p.title, p.authors_json, p.abstract,
               p.published_at, p.updated_at, p.asset_id, p.processing_status,
               d.source_hash AS document_hash, d.status AS document_status
        FROM papers p LEFT JOIN paper_documents d ON d.paper_id = p.id
        WHERE p.id = ?
        """,
        (paper_id,),
    ).fetchone()
    if row is None:
        raise ResearchNotFoundError("research paper not found")
    metadata = {
        "paper_id": paper_id,
        "source": str(row["source"]),
        "source_id": str(row["source_id"]),
        "title": str(row["title"]),
        "authors": _decoded(str(row["authors_json"]), []),
        "abstract": str(row["abstract"]),
        "published_at": str(row["published_at"]),
        "updated_at": str(row["updated_at"] or ""),
    }
    metadata_hash = _digest(metadata)
    asset_hash = str(row["asset_id"] or "").removeprefix("sha256:")
    document_hash = str(row["document_hash"] or "")
    current_hash = (
        asset_hash
        if _HASH.fullmatch(asset_hash)
        and asset_hash == document_hash
        and str(row["document_status"] or "") == "completed"
        else metadata_hash
    )
    return current_hash, {
        **metadata,
        "metadata_hash": metadata_hash,
        "source_hash": current_hash,
        "processing_status": str(row["processing_status"]),
    }


def _run_snapshot(
    conn: sqlite3.Connection, run_id: str, user_id: int
) -> tuple[str, dict[str, Any]]:
    row = conn.execute(
        """
        SELECT id, title, goal, mode, status, state_version, plan_version, updated_at
        FROM research_runs WHERE id = ? AND user_id = ?
        """,
        (run_id, user_id),
    ).fetchone()
    if row is None:
        raise ResearchNotFoundError("research run not found")
    latest_artifacts = conn.execute(
        """
        SELECT a.artifact_type, a.id, a.version, a.status, a.content_hash,
               a.paper_id, a.source_hash
        FROM research_artifacts a
        JOIN (
            SELECT artifact_type, MAX(version) AS version
            FROM research_artifacts WHERE run_id = ? GROUP BY artifact_type
        ) latest ON latest.artifact_type = a.artifact_type
                AND latest.version = a.version
        WHERE a.run_id = ?
        ORDER BY a.artifact_type
        """,
        (run_id, run_id),
    ).fetchall()
    versions = {
        str(item["artifact_type"]): {
            "artifact_id": str(item["id"]),
            "version": int(item["version"]),
            "status": str(item["status"]),
            "content_hash": str(item["content_hash"]),
            "paper_id": int(item["paper_id"]) if item["paper_id"] is not None else None,
            "source_hash": str(item["source_hash"] or ""),
        }
        for item in latest_artifacts
    }
    run_papers: list[dict[str, Any]] = []
    for relation in conn.execute(
        "SELECT paper_id, stage, source_hash FROM research_run_papers WHERE run_id = ? ORDER BY paper_id",
        (run_id,),
    ).fetchall():
        paper_id = int(relation["paper_id"])
        try:
            paper_hash, _ = _paper_snapshot(conn, paper_id, user_id)
            paper_status = "valid"
        except ResearchNotFoundError:
            paper_hash = ""
            paper_status = "inaccessible"
        run_papers.append(
            {
                "paper_id": paper_id,
                "stage": str(relation["stage"]),
                "relation_source_hash": str(relation["source_hash"] or ""),
                "current_source_hash": paper_hash,
                "status": paper_status,
            }
        )
    snapshot = {
        "run_id": run_id,
        "title": str(row["title"]),
        "goal": str(row["goal"]),
        "mode": str(row["mode"]),
        "status": str(row["status"]),
        "state_version": int(row["state_version"]),
        "plan_version": int(row["plan_version"]),
        "artifact_versions": versions,
        "papers": run_papers,
    }
    return _digest(snapshot), snapshot


def _report_snapshot(
    conn: sqlite3.Connection,
    artifact_id: str,
    artifact_version: int,
    user_id: int,
) -> tuple[str, dict[str, Any]]:
    row = conn.execute(
        """
        SELECT a.*, r.user_id FROM research_artifacts a
        JOIN research_runs r ON r.id = a.run_id
        WHERE a.id = ? AND a.version = ? AND a.artifact_type = 'research_report'
          AND r.user_id = ?
        """,
        (artifact_id, artifact_version, user_id),
    ).fetchone()
    if row is None or not _artifact_integrity_valid(row):
        raise ResearchNotFoundError("research report not found")
    latest = conn.execute(
        """
        SELECT MAX(version) AS version FROM research_artifacts
        WHERE run_id = ? AND artifact_type = 'research_report' AND status = 'completed'
        """,
        (str(row["run_id"]),),
    ).fetchone()
    is_latest = latest is not None and int(latest["version"] or 0) == artifact_version
    content = cast(dict[str, Any], _decoded(str(row["content_json"]), {}))
    generated_versions = content.get("generated_from_artifact_versions", {})
    registry_version = (
        generated_versions.get("citation_registry")
        if isinstance(generated_versions, dict)
        else None
    )
    citation_statuses: list[str] = []
    if isinstance(registry_version, int):
        registry = conn.execute(
            """
            SELECT id FROM research_artifacts
            WHERE run_id = ? AND artifact_type = 'citation_registry' AND version = ?
            """,
            (str(row["run_id"]), registry_version),
        ).fetchone()
        if registry is None:
            citation_statuses.append("stale")
        else:
            citation_statuses = [
                _citation_status(conn, citation, user_id)
                for citation in conn.execute(
                    "SELECT * FROM research_citations WHERE artifact_id = ?",
                    (str(registry["id"]),),
                ).fetchall()
            ]
            if not citation_statuses:
                citation_statuses.append("stale")
    if "inaccessible" in citation_statuses:
        raise ResearchNotFoundError("research report not found")
    report_current = is_latest and _artifact_is_current(conn, row, user_id)
    snapshot = {
        "artifact_id": artifact_id,
        "artifact_version": artifact_version,
        "run_id": str(row["run_id"]),
        "content_hash": str(row["content_hash"]),
        "status": str(row["status"]),
        "is_latest": is_latest,
        "is_current": report_current,
        "citation_statuses": citation_statuses,
        "content": content,
    }
    return str(row["content_hash"]), snapshot


def _item_source_snapshot(
    conn: sqlite3.Connection,
    *,
    item_type: str,
    user_id: int,
    run_id: str | None,
    paper_id: int | None,
    artifact_id: str | None,
    artifact_version: int | None,
) -> tuple[str, dict[str, Any]]:
    if item_type == "run" and run_id and paper_id is None and artifact_id is None:
        return _run_snapshot(conn, run_id, user_id)
    if item_type == "paper" and paper_id and run_id is None and artifact_id is None:
        return _paper_snapshot(conn, paper_id, user_id)
    if (
        item_type == "research_report"
        and artifact_id
        and artifact_version is not None
        and run_id is None
        and paper_id is None
    ):
        return _report_snapshot(conn, artifact_id, artifact_version, user_id)
    raise ValueError("project item target does not match item_type")


def add_project_item(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    item_type: str,
    run_id: str | None = None,
    paper_id: int | None = None,
    artifact_id: str | None = None,
    artifact_version: int | None = None,
) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        _owned_project(conn, project_id, user_id, writable=True)
        source_hash, _ = _item_source_snapshot(
            conn,
            item_type=item_type,
            user_id=user_id,
            run_id=run_id,
            paper_id=paper_id,
            artifact_id=artifact_id,
            artifact_version=artifact_version,
        )
        position_row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 AS position FROM research_project_items WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        item_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO research_project_items(
                id, project_id, item_type, run_id, paper_id, artifact_id,
                artifact_version, source_hash_snapshot, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id,
                project_id,
                item_type,
                run_id,
                paper_id,
                artifact_id,
                artifact_version,
                source_hash,
                int(position_row["position"] if position_row else 0),
            ),
        )
        conn.execute(
            f"""
            UPDATE research_projects
            SET items_revision = items_revision + 1, updated_at = {_NOW}
            WHERE id = ?
            """,
            (project_id,),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ResearchConflictError("project item already exists or is invalid") from exc
    except Exception:
        conn.rollback()
        raise
    return next(
        item
        for item in list_project_items(conn, project_id, user_id)
        if item["id"] == item_id
    )


def _project_item_projection(
    conn: sqlite3.Connection, row: sqlite3.Row, user_id: int
) -> dict[str, Any]:
    item_id = str(row["id"])
    item_type = str(row["item_type"])
    try:
        current_hash, source = _item_source_snapshot(
            conn,
            item_type=item_type,
            user_id=user_id,
            run_id=str(row["run_id"]) if row["run_id"] is not None else None,
            paper_id=int(row["paper_id"]) if row["paper_id"] is not None else None,
            artifact_id=str(row["artifact_id"]) if row["artifact_id"] is not None else None,
            artifact_version=int(row["artifact_version"])
            if row["artifact_version"] is not None
            else None,
        )
    except ResearchNotFoundError:
        return {"id": item_id, "item_type": item_type, "status": "inaccessible"}
    status = (
        "valid"
        if current_hash == str(row["source_hash_snapshot"])
        and bool(source.get("is_latest", True))
        and bool(source.get("is_current", True))
        else "stale"
    )
    return {
        "id": item_id,
        "project_id": str(row["project_id"]),
        "item_type": item_type,
        "run_id": str(row["run_id"]) if row["run_id"] is not None else None,
        "paper_id": int(row["paper_id"]) if row["paper_id"] is not None else None,
        "artifact_id": str(row["artifact_id"]) if row["artifact_id"] is not None else None,
        "artifact_version": int(row["artifact_version"])
        if row["artifact_version"] is not None
        else None,
        "source_hash_snapshot": str(row["source_hash_snapshot"]),
        "position": int(row["position"]),
        "added_at": str(row["added_at"]),
        "updated_at": str(row["updated_at"]),
        "status": status,
        "source": source,
    }


def list_project_items(
    conn: sqlite3.Connection, project_id: str, user_id: int
) -> list[dict[str, Any]]:
    _owned_project(conn, project_id, user_id)
    rows = conn.execute(
        "SELECT * FROM research_project_items WHERE project_id = ? ORDER BY position, added_at, id",
        (project_id,),
    ).fetchall()
    return [_project_item_projection(conn, row, user_id) for row in rows]


def remove_project_item(
    conn: sqlite3.Connection, project_id: str, user_id: int, item_id: str
) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        _owned_project(conn, project_id, user_id, writable=True)
        cursor = conn.execute(
            "DELETE FROM research_project_items WHERE id = ? AND project_id = ?",
            (item_id, project_id),
        )
        if cursor.rowcount != 1:
            raise ResearchNotFoundError("research project item not found")
        rows = conn.execute(
            "SELECT id FROM research_project_items WHERE project_id = ? ORDER BY position, added_at, id",
            (project_id,),
        ).fetchall()
        for position, row in enumerate(rows):
            conn.execute(
                f"UPDATE research_project_items SET position = ?, updated_at = {_NOW} WHERE id = ?",
                (position, str(row["id"])),
            )
        conn.execute(
            f"UPDATE research_projects SET items_revision = items_revision + 1, updated_at = {_NOW} WHERE id = ?",
            (project_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_project(conn, project_id, user_id)


def reorder_project_items(
    conn: sqlite3.Connection,
    project_id: str,
    user_id: int,
    ordered_item_ids: list[str],
) -> list[dict[str, Any]]:
    if len(ordered_item_ids) != len(set(ordered_item_ids)):
        raise ValueError("project item order contains duplicates")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _owned_project(conn, project_id, user_id, writable=True)
        existing = {
            str(row["id"])
            for row in conn.execute(
                "SELECT id FROM research_project_items WHERE project_id = ?", (project_id,)
            ).fetchall()
        }
        if existing != set(ordered_item_ids):
            raise ResearchConflictError("project item order must include every current item")
        for position, item_id in enumerate(ordered_item_ids):
            conn.execute(
                f"UPDATE research_project_items SET position = ?, updated_at = {_NOW} WHERE id = ? AND project_id = ?",
                (position, item_id, project_id),
            )
        conn.execute(
            f"UPDATE research_projects SET items_revision = items_revision + 1, updated_at = {_NOW} WHERE id = ?",
            (project_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return list_project_items(conn, project_id, user_id)


def project_backlinks(
    conn: sqlite3.Connection,
    user_id: int,
    item_type: str,
    *,
    run_id: str | None = None,
    paper_id: int | None = None,
    artifact_id: str | None = None,
    artifact_version: int | None = None,
) -> list[dict[str, Any]]:
    _item_source_snapshot(
        conn,
        item_type=item_type,
        user_id=user_id,
        run_id=run_id,
        paper_id=paper_id,
        artifact_id=artifact_id,
        artifact_version=artifact_version,
    )
    params: tuple[Any, ...]
    if item_type == "run":
        where, params = "i.item_type = 'run' AND i.run_id = ?", (run_id,)
    elif item_type == "paper":
        where, params = "i.item_type = 'paper' AND i.paper_id = ?", (paper_id,)
    elif item_type == "research_report":
        where, params = (
            "i.item_type = 'research_report' AND i.artifact_id = ? AND i.artifact_version = ?",
            (artifact_id, artifact_version),
        )
    else:
        raise ValueError("unsupported backlink item type")
    rows = conn.execute(
        f"""
        SELECT p.id, p.title, p.description, p.status, p.updated_at, i.id AS item_id
        FROM research_project_items i JOIN research_projects p ON p.id = i.project_id
        WHERE p.owner_user_id = ? AND {where}
        ORDER BY p.updated_at DESC
        """,
        (user_id, *params),
    ).fetchall()
    return [dict(row) for row in rows]
