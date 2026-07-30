from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...auth.dependencies import CurrentUser
from ...db.connection import connect
from ...repositories.projects import (
    ProjectConflictError,
    ProjectNotFoundError,
    add_project_item,
    add_project_items,
    create_project,
    delete_project,
    get_project,
    list_paper_project_backlinks,
    list_project_items,
    list_projects,
    remove_project_item,
    reorder_project_items,
    set_project_status,
    update_project,
)


router = APIRouter(prefix="/api/research/projects", tags=["project-collections"])


class StrictApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCreateRequest(StrictApiModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4_000)


class ProjectUpdateRequest(StrictApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4_000)

    @model_validator(mode="after")
    def has_change(self) -> "ProjectUpdateRequest":
        if self.title is None and self.description is None:
            raise ValueError("project update requires a title or description")
        return self


class ProjectPaperRequest(StrictApiModel):
    paper_id: int = Field(ge=1)


class ProjectPapersBatchRequest(StrictApiModel):
    paper_ids: list[int] = Field(min_length=1, max_length=500)


class ProjectItemReorderRequest(StrictApiModel):
    item_ids: list[str] = Field(min_length=1, max_length=500)


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProjectNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ProjectConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


@router.get("")
def project_list(
    user: CurrentUser,
    status_filter: Literal["active", "archived"] | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    with connect() as conn:
        return {"items": list_projects(conn, user.id, status=status_filter)}


@router.post("", status_code=status.HTTP_201_CREATED)
def project_create(payload: ProjectCreateRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_project(conn, user.id, payload.title, payload.description)
        except Exception as exc:
            raise _error(exc) from exc


@router.get("/backlinks")
def project_backlinks(
    user: CurrentUser,
    item_type: Literal["paper"] = Query(),
    paper_id: int = Query(ge=1),
) -> dict[str, Any]:
    del item_type
    with connect() as conn:
        try:
            return {"items": list_paper_project_backlinks(conn, paper_id, user.id)}
        except Exception as exc:
            raise _error(exc) from exc


@router.get("/{project_id}")
def project_detail(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_project(conn, project_id, user.id)
        except Exception as exc:
            raise _error(exc) from exc


@router.patch("/{project_id}")
def project_update(project_id: str, payload: ProjectUpdateRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            current = get_project(conn, project_id, user.id, include_items=False)
            return update_project(
                conn,
                project_id,
                user.id,
                title=payload.title if payload.title is not None else str(current["title"]),
                description=payload.description if payload.description is not None else str(current["description"]),
            )
        except Exception as exc:
            raise _error(exc) from exc


@router.delete("/{project_id}")
def project_delete(project_id: str, user: CurrentUser) -> dict[str, bool]:
    with connect() as conn:
        try:
            delete_project(conn, project_id, user.id)
        except Exception as exc:
            raise _error(exc) from exc
    return {"deleted": True}


@router.post("/{project_id}/archive")
def project_archive(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return set_project_status(conn, project_id, user.id, status="archived")
        except Exception as exc:
            raise _error(exc) from exc


@router.post("/{project_id}/restore")
def project_restore(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return set_project_status(conn, project_id, user.id, status="active")
        except Exception as exc:
            raise _error(exc) from exc


@router.get("/{project_id}/items")
def project_items(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return {"items": list_project_items(conn, project_id, user.id)}
        except Exception as exc:
            raise _error(exc) from exc


@router.post("/{project_id}/items", status_code=status.HTTP_201_CREATED)
def project_add_item(project_id: str, payload: ProjectPaperRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return add_project_item(conn, project_id, user.id, paper_id=payload.paper_id)
        except Exception as exc:
            raise _error(exc) from exc


@router.post("/{project_id}/items/batch")
def project_add_items(
    project_id: str,
    payload: ProjectPapersBatchRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return add_project_items(conn, project_id, user.id, payload.paper_ids)
        except Exception as exc:
            raise _error(exc) from exc


@router.delete("/{project_id}/items/{item_id}")
def project_remove_item(project_id: str, item_id: str, user: CurrentUser) -> dict[str, bool]:
    with connect() as conn:
        try:
            remove_project_item(conn, project_id, item_id, user.id)
        except Exception as exc:
            raise _error(exc) from exc
    return {"deleted": True}


@router.post("/{project_id}/items/reorder")
def project_reorder_items(
    project_id: str,
    payload: ProjectItemReorderRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return {"items": reorder_project_items(conn, project_id, payload.item_ids, user.id)}
        except Exception as exc:
            raise _error(exc) from exc
