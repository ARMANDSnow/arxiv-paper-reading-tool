from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models import AssetId, PaperCandidate
from ..repositories.learning import add_reading_history
from ..repositories.uploads import (
    create_upload_record,
    paper_is_accessible,
    update_upload_visibility,
)
from ..repositories.papers import (
    get_paper_detail,
    get_paper_title,
    list_papers,
    paper_exists,
    upsert_paper,
)
from ..repositories.context_indexes import mark_paper_context_indexes_stale
from ..repositories.paper_processing import enqueue_paper_processing, processing_projection
from .remote_pdf import PaperPdfService


@dataclass(frozen=True)
class PaperPdf:
    asset_id: AssetId
    path: Path
    title: str


def register_uploaded_paper(
    conn: sqlite3.Connection,
    paper: PaperCandidate,
    *,
    owner_user_id: int,
    visibility: str,
    original_filename: str | None,
) -> dict[str, Any]:
    paper_id = upsert_paper(conn, paper, commit=False)
    create_upload_record(
        conn,
        paper_id=paper_id,
        owner_user_id=owner_user_id,
        visibility=visibility,
        original_filename=original_filename,
    )
    detail = get_paper_detail(conn, paper_id, user_id=owner_user_id)
    if detail is None:
        conn.rollback()
        raise RuntimeError("paper could not be loaded after insert")
    enqueue_paper_processing(
        conn,
        paper_id=int(paper_id),
        requested_by_user_id=owner_user_id,
    )
    conn.commit()
    return get_paper_detail(conn, int(paper_id), user_id=owner_user_id) or detail


def list_catalog(
    conn: sqlite3.Connection,
    *,
    q: str,
    category: str,
    concept: str,
    author: str,
    favorite: bool | None,
    limit: int,
    offset: int,
    user_id: int,
) -> list[dict[str, Any]]:
    return list_papers(
        conn,
        q=q,
        category=category,
        concept=concept,
        author=author,
        favorite=favorite,
        limit=limit,
        offset=offset,
        user_id=user_id,
    )


def read_detail(
    conn: sqlite3.Connection,
    paper_id: int,
    user_id: int,
) -> dict[str, Any] | None:
    detail = get_paper_detail(conn, paper_id, user_id=user_id)
    if detail is None:
        return None
    add_reading_history(conn, paper_id, "阅读论文详情", user_id=user_id, commit=False)
    conn.commit()
    return detail


def resolve_pdf(conn: sqlite3.Connection, paper_id: int, user_id: int) -> PaperPdf | None:
    if not paper_is_accessible(conn, paper_id, user_id):
        return None
    title = get_paper_title(conn, paper_id)
    if title is None:
        return None
    pdf_service = PaperPdfService(conn)
    asset = pdf_service.get(paper_id)
    if asset is None:
        raise RuntimeError("paper PDF is not ready")
    return PaperPdf(
        asset_id=asset.id,
        path=pdf_service.store.path_for(asset.id),
        title=title,
    )


def can_access_paper(conn: sqlite3.Connection, paper_id: int, user_id: int) -> bool:
    return paper_is_accessible(conn, paper_id, user_id)


def queue_document_processing(
    conn: sqlite3.Connection,
    paper_id: int,
    user_id: int,
) -> dict[str, Any]:
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ValueError("paper not found")
    disposition = enqueue_paper_processing(
        conn,
        paper_id=paper_id,
        requested_by_user_id=user_id,
    )
    conn.commit()
    return {
        "disposition": disposition,
        "preparation": processing_projection(conn, paper_id),
    }


def change_upload_visibility(
    conn: sqlite3.Connection,
    paper_id: int,
    visibility: str,
    user_id: int,
) -> dict[str, Any]:
    update_upload_visibility(
        conn,
        paper_id,
        owner_user_id=user_id,
        visibility=visibility,
        commit=False,
    )
    mark_paper_context_indexes_stale(conn, paper_id)
    detail = get_paper_detail(conn, paper_id, user_id=user_id)
    if detail is None:
        conn.rollback()
        raise ValueError("owned upload not found")
    conn.commit()
    return detail
