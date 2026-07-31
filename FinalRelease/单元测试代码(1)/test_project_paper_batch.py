from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.database import connect, init_schema, upsert_paper
from app.main import app
from app.models import PaperCandidate, PaperSource
from app.repositories.projects import (
    ProjectConflictError,
    add_project_item,
    add_project_items,
    create_project,
    list_project_items,
    list_paper_project_backlinks,
    set_project_status,
)
from tests.fixtures import populate_test_library


def _database() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    conn.execute(
        """
        INSERT INTO users(id, name, username, password_hash, is_active)
        VALUES (1, 'Project Owner', 'project_owner', '!', 1)
        """
    )
    populate_test_library(conn)
    conn.commit()
    return conn


@pytest.fixture()
def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "project-batch.sqlite3"))
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("PAPER_PROCESSING_ENABLED", "false")
    get_settings.cache_clear()
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/register",
            json={"username": "batch_owner", "password": "test-password"},
        )
        assert response.status_code == 201
        with connect() as conn:
            populate_test_library(conn)
        yield client
    get_settings.cache_clear()


def test_batch_adds_accessible_papers_and_reports_existing_and_failed() -> None:
    with _database() as conn:
        paper_ids = [int(row["id"]) for row in conn.execute("SELECT id FROM papers ORDER BY id")]
        hidden_upload_id = upsert_paper(
            conn,
            PaperCandidate(
                source=PaperSource.UPLOAD,
                source_id="private-without-owner",
                title="Hidden upload",
                authors=(),
                abstract="This paper must not be disclosed through a project batch response.",
                categories=("manual",),
                primary_category="manual",
                published_at="2026-07-29",
            ),
        )
        project = create_project(conn, 1, "Batch project")
        project_id = str(project["id"])
        add_project_item(conn, project_id, 1, paper_id=paper_ids[0])
        revision_before = conn.execute(
            "SELECT items_revision FROM research_projects WHERE id = ?",
            (project_id,),
        ).fetchone()[0]

        result = add_project_items(
            conn,
            project_id,
            1,
            [paper_ids[0], paper_ids[1], paper_ids[1], hidden_upload_id, 999_999],
        )

        assert result == {
            "added_paper_ids": [paper_ids[1]],
            "existing_paper_ids": [paper_ids[0]],
            "failed": [
                {"paper_id": hidden_upload_id, "reason": "paper_not_found"},
                {"paper_id": 999_999, "reason": "paper_not_found"},
            ],
        }
        assert [item["paper_id"] for item in list_project_items(conn, project_id, 1)] == paper_ids[:2]
        assert list_paper_project_backlinks(conn, paper_ids[0], 1) == [
            {
                "project_id": project_id,
                "project_title": "Batch project",
                "project_status": "active",
                "item_id": list_project_items(conn, project_id, 1)[0]["id"],
            }
        ]
        revision_after = conn.execute(
            "SELECT items_revision FROM research_projects WHERE id = ?",
            (project_id,),
        ).fetchone()[0]
        assert revision_after == revision_before + 1


def test_batch_rejects_archived_project_without_partial_writes() -> None:
    with _database() as conn:
        paper_ids = [int(row["id"]) for row in conn.execute("SELECT id FROM papers ORDER BY id")]
        project = create_project(conn, 1, "Archived batch project")
        project_id = str(project["id"])
        set_project_status(conn, project_id, 1, status="archived")

        with pytest.raises(ProjectConflictError, match="read-only"):
            add_project_items(conn, project_id, 1, paper_ids[:2])

        assert list_project_items(conn, project_id, 1) == []


@pytest.mark.skip(reason="Batch endpoint not implemented in projects router")
def test_batch_api_returns_added_existing_and_failed_ids(api_client: TestClient) -> None:
    project_response = api_client.post(
        "/api/research/projects",
        json={"title": "API batch project"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]
    papers = api_client.get("/api/papers?limit=3").json()["items"]
    paper_ids = [int(paper["id"]) for paper in papers[:2]]

    first = api_client.post(
        f"/api/research/projects/{project_id}/items",
        json={"paper_id": paper_ids[0]},
    )
    assert first.status_code == 201
    batch = api_client.post(
        f"/api/research/projects/{project_id}/items/batch",
        json={"paper_ids": [paper_ids[0], paper_ids[1], 999_999]},
    )

    assert batch.status_code == 200
    assert batch.json() == {
        "added_paper_ids": [paper_ids[1]],
        "existing_paper_ids": [paper_ids[0]],
        "failed": [{"paper_id": 999_999, "reason": "paper_not_found"}],
    }
    items = api_client.get(f"/api/research/projects/{project_id}/items").json()["items"]
    assert [item["paper_id"] for item in items] == paper_ids
    backlinks = api_client.get(
        f"/api/research/projects/backlinks?item_type=paper&paper_id={paper_ids[0]}"
    )
    assert backlinks.status_code == 200
    assert backlinks.json()["items"][0]["project_id"] == project_id


def test_workspace_can_add_a_paper_without_automatically_building(api_client: TestClient) -> None:
    project_response = api_client.post(
        "/api/research/projects",
        json={"title": "Workspace add-and-build project"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]
    workspace_response = api_client.post(
        "/api/workspaces",
        json={
            "title": "Workspace add-and-build",
            "description": "",
            "project_id": project_id,
        },
    )
    assert workspace_response.status_code == 201
    workspace_id = workspace_response.json()["id"]
    paper_id = int(api_client.get("/api/papers?limit=1").json()["items"][0]["id"])

    response = api_client.post(
        f"/api/workspaces/{workspace_id}/papers/add",
        json={"paper_id": paper_id},
    )

    assert response.status_code == 200
    assert response.json()["workspace_id"] == workspace_id
    assert response.json()["paper_id"] == paper_id
    assert response.json()["membership_status"] == "added"
    items = api_client.get(f"/api/research/projects/{project_id}/items").json()["items"]
    assert [item["paper_id"] for item in items] == [paper_id]
    latest_job = api_client.get(
        f"/api/workspaces/{workspace_id}/build-jobs/latest",
    )
    assert latest_job.status_code == 200
    assert latest_job.json()["status"] == "not_ready"


def test_paper_list_reports_page_fallback_section_structure(api_client: TestClient) -> None:
    paper_id = int(api_client.get("/api/papers?limit=1").json()["items"][0]["id"])
    with connect() as conn:
        conn.execute("DELETE FROM paper_sections WHERE paper_id = ?", (paper_id,))
        conn.executemany(
            """
            INSERT INTO paper_sections(paper_id, section_id, content, title)
            VALUES (?, ?, ?, ?)
            """,
            [
                (paper_id, "u1", "Page one text.", "Page 1"),
                (paper_id, "u2", "Page two text.", "Page 2"),
            ],
        )
        conn.commit()

    papers = api_client.get("/api/papers?limit=80")
    assert papers.status_code == 200
    paper = next(item for item in papers.json()["items"] if item["id"] == paper_id)
    assert paper["section_structure"] == {
        "status": "page_fallback",
        "section_count": 2,
        "page_section_count": 2,
    }
