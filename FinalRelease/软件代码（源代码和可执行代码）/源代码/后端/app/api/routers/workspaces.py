from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...auth.dependencies import CurrentUser
from ...db.connection import connect
from ...repositories.context_indexes import mark_workspace_indexes_for_folder_stale
from ...repositories.projects import ProjectConflictError, add_project_items
from ...repositories.uploads import paper_is_accessible
from ...repositories.workspaces import create_workspace, delete_workspace, get_workspace, list_workspaces, update_workspace
from ...repositories.workspace_builds import (
    enqueue_workspace_build_job,
    get_latest_workspace_build_job,
    get_workspace_build_job,
)
from ...services.context.indexes import (
    get_current_paper_context_index,
    get_current_workspace_context_index,
    get_workspace_context_spec_view,
    update_workspace_context_spec,
    workspace_spec_hints,
)

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


class WorkspaceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4_000)
    project_id: str | None = Field(default=None, max_length=100)
    folder_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def one_source(self) -> "WorkspaceCreateRequest":
        if (self.project_id is None) == (self.folder_id is None):
            raise ValueError("workspace must bind exactly one project or folder")
        return self


class WorkspaceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4_000)

    @model_validator(mode="after")
    def has_change(self) -> "WorkspaceUpdateRequest":
        if self.title is None and self.description is None:
            raise ValueError("workspace update requires a title or description")
        return self


class WorkspaceSpecUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: dict[str, Any]


class WorkspaceHeaderFieldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


class WorkspaceBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header_mode: str = Field(default="default", pattern="^(default|auto|custom)$")
    header_fields: list[WorkspaceHeaderFieldRequest] | None = Field(default=None, max_length=8)

    @model_validator(mode="after")
    def validate_header_fields(self) -> "WorkspaceBuildRequest":
        if self.header_mode == "custom" and self.header_fields is None:
            raise ValueError("workspace_header_spec_fields_required")
        if self.header_mode != "custom" and self.header_fields:
            raise ValueError("workspace_header_fields_only_supported_for_custom")
        return self


class WorkspaceAddPaperRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_id: int = Field(ge=1)


def _add_paper_to_workspace(
    conn: Any,
    *,
    workspace_id: str,
    paper_id: int,
    user_id: int,
) -> str:
    workspace = get_workspace(conn, workspace_id, user_id)
    project_id = workspace.get("project_id")
    if project_id is not None:
        result = add_project_items(conn, str(project_id), user_id, [paper_id])
        if result["failed"]:
            raise ValueError("paper not found")
        return "added" if result["added_paper_ids"] else "already_present"

    folder_id = workspace.get("folder_id")
    if folder_id is None:
        raise ValueError("workspace source unavailable")
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ValueError("paper not found")

    item = conn.execute(
        "SELECT id, folder_id FROM library_items WHERE user_id = ? AND paper_id = ?",
        (user_id, paper_id),
    ).fetchone()
    if item is None:
        conn.execute(
            "INSERT INTO library_items (user_id, paper_id, folder_id) VALUES (?, ?, ?)",
            (user_id, paper_id, folder_id),
        )
        mark_workspace_indexes_for_folder_stale(conn, int(folder_id))
        conn.commit()
        return "added"
    if int(item["folder_id"]) == int(folder_id):
        return "already_present"

    previous_folder_id = int(item["folder_id"])
    conn.execute(
        "UPDATE library_items SET folder_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
        (folder_id, int(item["id"]), user_id),
    )
    mark_workspace_indexes_for_folder_stale(conn, previous_folder_id)
    mark_workspace_indexes_for_folder_stale(conn, int(folder_id))
    conn.commit()
    return "moved"


@router.get("")
def workspaces(user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        return {"items": list_workspaces(conn, user.id)}


@router.post("", status_code=status.HTTP_201_CREATED)
def workspace_create(payload: WorkspaceCreateRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_workspace(conn, user_id=user.id, **payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{workspace_id}")
def workspace_detail(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_workspace(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.get("/{workspace_id}/context-index")
def workspace_context_index(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_current_workspace_context_index(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.get("/{workspace_id}/context-spec")
def workspace_context_spec(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_workspace_context_spec_view(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.put("/{workspace_id}/context-spec")
def workspace_context_spec_update(
    workspace_id: str,
    payload: WorkspaceSpecUpdateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return update_workspace_context_spec(conn, workspace_id, user.id, payload.spec)
        except ValueError as exc:
            status_code = 404 if str(exc) == "workspace not found" else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get("/{workspace_id}/context-spec/hints")
def workspace_context_spec_hints(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return workspace_spec_hints(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.get("/{workspace_id}/papers/{paper_id}/context-index")
def workspace_paper_context_index(workspace_id: str, paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_current_paper_context_index(conn, workspace_id, paper_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.post(
    "/{workspace_id}/papers/add",
)
def workspace_add_paper(
    workspace_id: str,
    payload: WorkspaceAddPaperRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            membership_status = _add_paper_to_workspace(
                conn,
                workspace_id=workspace_id,
                paper_id=payload.paper_id,
                user_id=user.id,
            )
        except ProjectConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            status_code = 404 if str(exc) in {"workspace not found", "paper not found"} else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {
        "workspace_id": workspace_id,
        "paper_id": payload.paper_id,
        "membership_status": membership_status,
    }


@router.post("/{workspace_id}/context-index/build", status_code=status.HTTP_202_ACCEPTED)
def build_workspace_index(
    workspace_id: str,
    request: Request,
    user: CurrentUser,
    payload: WorkspaceBuildRequest = WorkspaceBuildRequest(),
) -> dict[str, Any]:
    with connect() as conn:
        try:
            job = enqueue_workspace_build_job(
                conn,
                workspace_id,
                user.id,
                header_mode=payload.header_mode,
                header_fields=(
                    [field.model_dump(mode="json") for field in payload.header_fields]
                    if payload.header_fields is not None
                    else None
                ),
            )
        except ValueError as exc:
            status_code = 404 if str(exc) == "workspace not found" else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    executor = getattr(request.app.state, "workspace_build_executor", None)
    if executor is not None:
        executor.wake()
    return job


@router.get("/{workspace_id}/build-jobs/latest")
def latest_workspace_build_job(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            job = get_latest_workspace_build_job(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc
    return job or {"workspace_id": workspace_id, "status": "not_ready"}


@router.get("/{workspace_id}/build-jobs/{job_id}")
def workspace_build_job(workspace_id: str, job_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        job = get_workspace_build_job(conn, job_id, user.id)
    if job is None or str(job["workspace_id"]) != workspace_id:
        raise HTTPException(status_code=404, detail="workspace build job not found")
    return job


@router.patch("/{workspace_id}")
def workspace_update(workspace_id: str, payload: WorkspaceUpdateRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return update_workspace(conn, workspace_id, user.id, **payload.model_dump(exclude_unset=True))
        except ValueError as exc:
            raise HTTPException(status_code=404 if str(exc) == "workspace not found" else 422, detail=str(exc)) from exc


@router.delete("/{workspace_id}")
def workspace_delete(workspace_id: str, user: CurrentUser) -> dict[str, bool]:
    with connect() as conn:
        try:
            delete_workspace(conn, workspace_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc
    return {"deleted": True}
