from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...auth.dependencies import CurrentUser
from ...db.connection import connect
from ...repositories.projects import (
    add_project_item,
    create_project,
    delete_project,
    get_project,
    list_projects,
    project_backlinks,
    remove_project_item,
    reorder_project_items,
    set_project_status,
    update_project,
)
from ...repositories.research import ResearchConflictError, ResearchNotFoundError


router = APIRouter(prefix="/api/research/projects", tags=["research-projects"])
PRIVATE_NO_STORE = "private, no-store"


class StrictApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCreateRequest(StrictApiModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4_000)


class ProjectUpdateRequest(StrictApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4_000)

    @model_validator(mode="after")
    def has_change(self) -> ProjectUpdateRequest:
        if self.title is None and self.description is None:
            raise ValueError("project update requires a title or description")
        return self


class ProjectItemCreateRequest(StrictApiModel):
    item_type: Literal["run", "paper", "research_report"]
    run_id: str | None = Field(default=None, max_length=100)
    paper_id: int | None = Field(default=None, ge=1)
    artifact_id: str | None = Field(default=None, max_length=100)
    artifact_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def strict_item_identity(self) -> ProjectItemCreateRequest:
        valid = (
            self.item_type == "run"
            and self.run_id is not None
            and self.paper_id is None
            and self.artifact_id is None
            and self.artifact_version is None
        ) or (
            self.item_type == "paper"
            and self.paper_id is not None
            and self.run_id is None
            and self.artifact_id is None
            and self.artifact_version is None
        ) or (
            self.item_type == "research_report"
            and self.artifact_id is not None
            and self.artifact_version is not None
            and self.run_id is None
            and self.paper_id is None
        )
        if not valid:
            raise ValueError("project item identity does not match item_type")
        return self


class ProjectItemPositionRequest(StrictApiModel):
    position: int = Field(ge=0, le=999)


class ProjectItemReorderRequest(StrictApiModel):
    item_ids: list[str] = Field(min_length=1, max_length=500)


def _item_dto(item: dict[str, Any], *, position: int | None = None) -> dict[str, Any]:
    dependency_status = "current" if item.get("status") == "valid" else str(item.get("status", "inaccessible"))
    result = {
        key: item.get(key)
        for key in (
            "id", "project_id", "item_type", "run_id", "paper_id", "artifact_id",
            "artifact_version", "source_hash_snapshot", "position", "added_at", "updated_at",
        )
    }
    result["position"] = int(item.get("position", position or 0))
    result["dependency_status"] = dependency_status
    if dependency_status == "inaccessible":
        # A tombstone intentionally excludes source identity, title, and content.
        return result
    source: dict[str, Any] = item["source"] if isinstance(item.get("source"), dict) else {}
    item_type = str(item.get("item_type", ""))
    if item_type == "run":
        result["title"] = source.get("title")
        result["subtitle"] = source.get("goal")
    elif item_type == "paper":
        result["title"] = source.get("title")
        authors = source.get("authors")
        result["subtitle"] = "、".join(str(author) for author in authors[:3]) if isinstance(authors, list) else None
    elif item_type == "research_report":
        content: dict[str, Any] = source["content"] if isinstance(source.get("content"), dict) else {}
        result["title"] = content.get("topic") or content.get("title") or f"研究报告 v{item.get('artifact_version')}"
        result["subtitle"] = "固定报告版本"
        result["source_run_id"] = source.get("run_id")
    return result


def _translate_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ResearchNotFoundError):
        return HTTPException(
            status_code=404,
            detail="Research object not found",
            headers={"Cache-Control": PRIVATE_NO_STORE},
        )
    if isinstance(exc, ResearchConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE_NO_STORE


@router.get("")
def project_list(
    response: Response,
    user: CurrentUser,
    status_filter: Literal["active", "archived"] | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    _no_store(response)
    with connect() as conn:
        return {"items": list_projects(conn, user.id, status=status_filter)}


@router.post("", status_code=status.HTTP_201_CREATED)
def project_create(payload: ProjectCreateRequest, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_project(
                conn,
                user_id=user.id,
                title=payload.title.strip(),
                description=payload.description.strip(),
            )
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc


@router.get("/backlinks")
def backlinks(
    response: Response,
    user: CurrentUser,
    item_type: Literal["run", "paper", "research_report"] = Query(),
    run_id: str | None = Query(default=None, max_length=100),
    paper_id: int | None = Query(default=None, ge=1),
    artifact_id: str | None = Query(default=None, max_length=100),
    artifact_version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    _no_store(response)
    identity = ProjectItemCreateRequest(
        item_type=item_type,
        run_id=run_id,
        paper_id=paper_id,
        artifact_id=artifact_id,
        artifact_version=artifact_version,
    )
    with connect() as conn:
        try:
            items = project_backlinks(
                conn,
                user_id=user.id,
                **identity.model_dump(),
            )
            return {
                "items": [
                    {
                        "project_id": str(item["id"]),
                        "project_title": str(item["title"]),
                        "project_status": str(item["status"]),
                        "item_id": str(item["item_id"]),
                    }
                    for item in items
                ]
            }
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc


@router.get("/{project_id}")
def project_detail(project_id: str, response: Response, user: CurrentUser) -> dict[str, Any]:
    _no_store(response)
    with connect() as conn:
        try:
            project = get_project(conn, project_id, user.id, include_items=True)
            project["items"] = [
                _item_dto(item, position=index)
                for index, item in enumerate(project.get("items", []))
            ]
            return project
        except ResearchNotFoundError as exc:
            raise _translate_error(exc) from exc


@router.patch("/{project_id}")
def project_update(
    project_id: str,
    payload: ProjectUpdateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            current = get_project(conn, project_id, user.id, include_items=False)
            return update_project(
                conn,
                project_id,
                user.id,
                title=payload.title.strip() if payload.title is not None else str(current["title"]),
                description=payload.description.strip() if payload.description is not None else str(current["description"]),
            )
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc


@router.delete("/{project_id}")
def project_delete(project_id: str, user: CurrentUser) -> dict[str, bool]:
    with connect() as conn:
        try:
            delete_project(conn, project_id, user.id)
        except (ResearchNotFoundError, ResearchConflictError) as exc:
            raise _translate_error(exc) from exc
    return {"deleted": True}


@router.post("/{project_id}/archive")
def project_archive(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return set_project_status(conn, project_id, user.id, status="archived")
        except (ResearchNotFoundError, ResearchConflictError) as exc:
            raise _translate_error(exc) from exc


@router.post("/{project_id}/restore")
def project_restore(project_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return set_project_status(conn, project_id, user.id, status="active")
        except (ResearchNotFoundError, ResearchConflictError) as exc:
            raise _translate_error(exc) from exc


@router.get("/{project_id}/items")
def project_items(project_id: str, response: Response, user: CurrentUser) -> dict[str, Any]:
    _no_store(response)
    with connect() as conn:
        try:
            project = get_project(conn, project_id, user.id, include_items=True)
        except ResearchNotFoundError as exc:
            raise _translate_error(exc) from exc
    return {
        "items": [_item_dto(item, position=index) for index, item in enumerate(project.get("items", []))],
        "project_revision": project.get("items_revision"),
    }


@router.post("/{project_id}/items", status_code=status.HTTP_201_CREATED)
def project_item_add(
    project_id: str,
    payload: ProjectItemCreateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            item = add_project_item(
                conn,
                project_id,
                user.id,
                **payload.model_dump(),
            )
            return _item_dto(item)
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc


@router.delete("/{project_id}/items/{item_id}")
def project_item_remove(project_id: str, item_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            remove_project_item(conn, project_id, user.id, item_id)
            return {"deleted": True}
        except (ResearchNotFoundError, ResearchConflictError) as exc:
            raise _translate_error(exc) from exc


@router.patch("/{project_id}/items/{item_id}")
def project_item_reposition(
    project_id: str,
    item_id: str,
    payload: ProjectItemPositionRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            project = get_project(conn, project_id, user.id, include_items=True)
            item_ids = [str(item["id"]) for item in project.get("items", [])]
            if item_id not in item_ids:
                raise ResearchNotFoundError("project item not found")
            item_ids.remove(item_id)
            item_ids.insert(min(payload.position, len(item_ids)), item_id)
            items = reorder_project_items(conn, project_id, user.id, ordered_item_ids=item_ids)
            return {"items": [_item_dto(item, position=index) for index, item in enumerate(items)]}
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc


@router.post("/{project_id}/items/reorder")
def project_items_reorder(
    project_id: str,
    payload: ProjectItemReorderRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            items = reorder_project_items(
                conn,
                project_id,
                user.id,
                ordered_item_ids=payload.item_ids,
            )
            return {
                "items": [_item_dto(item, position=index) for index, item in enumerate(items)]
            }
        except (ResearchNotFoundError, ResearchConflictError, ValueError) as exc:
            raise _translate_error(exc) from exc
