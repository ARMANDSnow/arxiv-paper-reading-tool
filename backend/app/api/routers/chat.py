from __future__ import annotations

import json
from typing import Annotated, Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from ...auth.dependencies import CurrentUser
from ...config import get_settings
from ...db.connection import connect
from ...services.conversations import (
    create_thread,
    get_message_repository,
    get_thread,
    list_threads,
    prepare_run,
    stream_run,
    update_thread_head,
    update_thread_title,
    update_thread_workspace,
)
from ...services.chat_routing import (
    ChatRouteClassifier,
    ChatRoutingUnavailable,
    choose_chat_route,
    get_chat_route_classifier,
)
from ..schemas import (
    ChatRouteRequest,
    ChatRunRequest,
    ThreadCreateRequest,
    ThreadHeadRequest,
    ThreadUpdateRequest,
)


router = APIRouter(tags=["chat"])
RouteClassifier = Annotated[ChatRouteClassifier, Depends(get_chat_route_classifier)]


@router.post("/api/chat/route")
def route_chat_message(
    payload: ChatRouteRequest,
    user: CurrentUser,
    classifier: RouteClassifier,
) -> dict[str, Any]:
    with connect() as conn:
        owned_thread = get_thread(conn, payload.thread_id, user.id)
        if owned_thread is None:
            raise HTTPException(status_code=404, detail="Research object not found")
        if owned_thread["paper_id"] is not None:
            raise HTTPException(status_code=422, detail="Paper Chat must use /api/chat/runs")
    try:
        route, reason = choose_chat_route(payload.mode, payload.user_message.content, classifier)
    except ChatRoutingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "routing_unavailable", "message": "自动路由暂时不可用，请显式选择普通对话或深度调研。"},
        ) from exc
    if route == "research_run":
        return {"route": "agent_chat", "reason": reason, "agent_mode": "deep_research"}
    return {"route": "normal_chat", "reason": reason}


@router.get("/api/papers/{paper_id}/chat/threads")
def paper_chat_threads(paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        return {"items": list_threads(conn, paper_id, user.id)}


@router.post("/api/papers/{paper_id}/chat/threads")
def add_paper_chat_thread(
    paper_id: int,
    payload: ThreadCreateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_thread(
                conn,
                paper_id,
                user.id,
                payload.title,
                payload.workspace_id,
            )
        except ValueError as exc:
            if str(exc) == "paper not found":
                raise HTTPException(status_code=404, detail="paper not found") from exc
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/chat/threads")
def general_chat_threads(user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        return {"items": list_threads(conn, None, user.id)}


@router.post("/api/chat/threads")
def add_general_chat_thread(
    payload: ThreadCreateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_thread(conn, None, user.id, payload.title, payload.workspace_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/chat/threads/{thread_id}")
def chat_thread(thread_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        result = get_thread(conn, thread_id, user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="对话不存在")
    return result


@router.patch("/api/chat/threads/{thread_id}")
def rename_chat_thread(
    thread_id: str,
    payload: ThreadUpdateRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            result = get_thread(conn, thread_id, user.id)
            if result is None:
                raise ValueError("thread not found")
            if "title" in payload.model_fields_set:
                result = update_thread_title(conn, thread_id, str(payload.title), user.id)
            if "workspace_id" in payload.model_fields_set:
                result = update_thread_workspace(conn, thread_id, payload.workspace_id, user.id)
            return result
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/chat/threads/{thread_id}/messages")
def chat_messages(thread_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return get_message_repository(conn, thread_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="对话不存在") from exc


@router.patch("/api/chat/threads/{thread_id}/head")
def set_chat_thread_head(
    thread_id: str,
    payload: ThreadHeadRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return update_thread_head(conn, thread_id, payload.head_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/chat/runs")
def start_chat_run(payload: ChatRunRequest, user: CurrentUser) -> StreamingResponse:
    if not get_settings().llm_available:
        raise HTTPException(
            status_code=503,
            detail="LLM is not configured. Set LLM_API_KEY and restart the backend.",
        )

    with connect() as conn:
        try:
            run = prepare_run(
                conn,
                thread_id=payload.thread_id,
                user_message=payload.user_message.model_dump() if payload.user_message else None,
                parent_message_id=payload.parent_message_id,
                assistant_message_id=payload.assistant_message_id,
                source_message_id=payload.source_message_id,
                message_token_limit=payload.message_token_limit,
                operation=payload.operation,
                agent_mode=payload.agent_mode,
                user_id=user.id,
            )
        except ValueError as exc:
            status_code = 409 if str(exc) == "message id already exists" else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    def event_stream() -> Iterator[str]:
        with connect() as stream_conn:
            for event, data in stream_run(stream_conn, run):
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
