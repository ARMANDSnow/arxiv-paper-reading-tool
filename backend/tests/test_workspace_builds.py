from __future__ import annotations

import importlib
import logging
from pathlib import Path

import pytest

from backend.app.config import get_settings
from backend.app.database import connect, init_db
from backend.app.repositories.workspace_builds import (
    claim_next_workspace_build_job,
    enqueue_workspace_build_job,
    get_workspace_build_job,
)
from backend.app.repositories.workspaces import create_workspace
from backend.app.services.context.indexes import get_current_workspace_context_index
from backend.app.services.workspace.builds import WorkspaceBuildExecutor


@pytest.fixture()
def workspace_build_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    database_path = tmp_path / "workspace-builds.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    get_settings.cache_clear()
    init_db(database_path)

    with connect(database_path) as conn:
        conn.execute(
            "INSERT INTO users(id, name, username, password_hash, is_active) "
            "VALUES (1, 'Workspace Worker', 'workspace-worker', '!', 1)"
        )
        folder_id = int(
            conn.execute(
                """
                INSERT INTO library_folders(user_id, parent_id, name, description, is_system)
                VALUES (1, NULL, 'Workspace Tests', '', 0)
                """
            ).lastrowid
        )
        workspace = create_workspace(
            conn,
            user_id=1,
            title="Workspace Build Test",
            description="",
            folder_id=folder_id,
        )

    yield database_path
    get_settings.cache_clear()


def _enqueue_workspace_job(database_path: Path) -> dict[str, object]:
    with connect(database_path) as conn:
        workspace_id = str(
            conn.execute(
                "SELECT id FROM workspaces WHERE owner_user_id = 1"
            ).fetchone()["id"]
        )
        return enqueue_workspace_build_job(conn, workspace_id, 1)


def test_workspace_build_module_imports_without_services_repositories() -> None:
    module = importlib.import_module("backend.app.services.workspace.builds")

    assert module.WorkspaceBuildExecutor.__module__ == module.__name__


def test_workspace_build_worker_count_is_configurable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WORKSPACE_BUILD_MAX_WORKERS", "6")
    get_settings.cache_clear()
    try:
        assert WorkspaceBuildExecutor().max_workers == 6
        assert WorkspaceBuildExecutor(max_workers=20).max_workers == 8
    finally:
        get_settings.cache_clear()


def test_executor_persists_real_exception_and_traceback(
    workspace_build_database: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    executor = WorkspaceBuildExecutor()
    _enqueue_workspace_job(workspace_build_database)
    with connect(workspace_build_database) as conn:
        job = claim_next_workspace_build_job(
            conn,
            worker_id=executor.worker_id,
            lease_seconds=executor.lease_seconds,
        )
    assert job is not None

    def fail_run(_job: dict[str, object]) -> None:
        raise ValueError("injected workspace builder failure")

    monkeypatch.setattr(executor, "_run_job", fail_run)

    with caplog.at_level(logging.ERROR):
        executor._execute(job)

    with connect(workspace_build_database) as conn:
        persisted = get_workspace_build_job(conn, str(job["id"]), 1)

    assert persisted is not None
    assert persisted["error_code"] == "workspace_build_failed"
    assert persisted["error_message"] == "ValueError: injected workspace builder failure"
    assert "Workspace build failed" in caplog.text
    assert "Traceback" in caplog.text


def test_executor_completes_workspace_job_without_runtime_relative_imports(
    workspace_build_database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _enqueue_workspace_job(workspace_build_database)
    executor = WorkspaceBuildExecutor(max_workers=1)

    def build_paper_index(**_kwargs: object) -> None:
        return None

    monkeypatch.setattr(
        "backend.app.services.workspace.builds.build_paper_index_with_agent",
        build_paper_index,
    )

    assert executor.run_once() is True

    with connect(workspace_build_database) as conn:
        persisted = get_workspace_build_job(conn, str(job["id"]), 1)
        workspace_id = str(
            conn.execute(
                "SELECT id FROM workspaces WHERE owner_user_id = 1"
            ).fetchone()["id"]
        )
        workspace_index = get_current_workspace_context_index(conn, workspace_id, 1)

    assert persisted is not None
    assert persisted["status"] == "completed"
    assert persisted["phase"] == "completed"
    assert workspace_index["status"] == "completed"


def test_enqueued_custom_header_spec_is_normalized_and_isolated_from_default(
    workspace_build_database: Path,
) -> None:
    with connect(workspace_build_database) as conn:
        workspace_id = str(
            conn.execute(
                "SELECT id FROM workspaces WHERE owner_user_id = 1"
            ).fetchone()["id"]
        )
        default_job = enqueue_workspace_build_job(conn, workspace_id, 1)
        custom_job = enqueue_workspace_build_job(
            conn,
            workspace_id,
            1,
            header_mode="custom",
            header_fields=[
                {"label": "Challenge", "description": ""},
                {"label": "Solution", "description": "Extract the proposed solution."},
                {"label": "Mechanism", "description": ""},
                {"label": "Setup", "description": "Extract the evaluation setup."},
            ],
        )

    assert default_job["id"] != custom_job["id"]
    assert default_job["header_mode"] == "default"
    assert custom_job["header_mode"] == "custom"
    assert [field["key"] for field in default_job["header_spec"]["fields"]] == [
        "layer",
        "problem",
        "method",
        "metric",
        "benchmark",
        "limitations",
    ]
    assert [field["key"] for field in custom_job["header_spec"]["fields"]] == [
        "challenge",
        "solution",
        "mechanism",
        "setup",
    ]
    assert custom_job["header_spec"]["fields"][0]["description"] == (
        'Extract the information corresponding to "Challenge" from the paper.'
    )
