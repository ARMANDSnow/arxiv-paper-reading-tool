from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response

from ...auth.dependencies import CurrentUser, require_user
from ...config import get_settings
from ...db.connection import connect
from ...models import PaperCandidate, PaperSource
from ...services.paper_analysis import process_paper
from ...services.asset_store import AssetStoreError
from ...services.conversations import create_summary
from ...services.llm import LLMConfigurationError, LLMServiceError
from ...services.pdf_import import save_uploaded_pdf
from ...services.papers import (
    change_upload_visibility,
    can_access_paper,
    list_catalog,
    queue_document_processing,
    read_detail,
    register_uploaded_paper,
    resolve_pdf,
)
from ...services.paper_l1_overviews import (
    queue_missing_paper_l1_overviews,
    queue_paper_l1_overview,
)
from ...repositories.paper_l1_overviews import (
    get_paper_l1_overview,
    serialize_paper_l1_overview,
)
from ...services.remote_pdf import RemotePdfError, default_asset_store
from ...repositories.paper_sections import get_paper_section, list_paper_sections
from ..schemas import UploadVisibilityRequest


router = APIRouter(
    prefix="/api/papers",
    tags=["papers"],
    dependencies=[Depends(require_user)],
)


@router.post("/upload")
def upload_paper(
    request: Request,
    user: CurrentUser,
    file: UploadFile = File(...),
    title: str = Form(default=""),
    authors: str = Form(default=""),
    year: int = Form(default_factory=lambda: date.today().year),
    visibility: Literal["private", "public"] = Form(default="private"),
) -> dict[str, Any]:
    try:
        saved = save_uploaded_pdf(file, default_asset_store())
    except (ValueError, AssetStoreError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="PDF 上传失败") from exc
    paper_title = title.strip() or Path(file.filename or "paper.pdf").stem
    paper = PaperCandidate(
        source=PaperSource.UPLOAD,
        source_id=uuid4().hex,
        source_url=None,
        venue="手动上传",
        asset_id=saved.asset.id,
        title=paper_title,
        authors=tuple(item.strip() for item in authors.split(",") if item.strip()),
        abstract="用户上传的 PDF，后台全文加工完成后可进行阅读与检索。",
        categories=("manual",),
        primary_category="manual",
        published_at=f"{year}-01-01",
    )
    with connect() as conn:
        try:
            result = register_uploaded_paper(
                conn,
                paper,
                owner_user_id=user.id,
                visibility=visibility,
                original_filename=Path(file.filename).name if file.filename else None,
            )
            executor = getattr(request.app.state, "paper_processing_executor", None)
            if executor is not None:
                executor.wake()
            return result
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail="论文入库后无法读取") from exc


@router.get("")
def papers(
    user: CurrentUser,
    q: str = "",
    category: str = "",
    concept: str = "",
    author: str = "",
    favorite: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    with connect() as conn:
        items = list_catalog(
            conn,
            q=q,
            category=category,
            concept=concept,
            author=author,
            favorite=favorite,
            limit=limit,
            offset=offset,
            user_id=user.id,
        )
    return {"items": items, "count": len(items)}


@router.post("/l1-overviews/backfill", status_code=status.HTTP_202_ACCEPTED)
def backfill_paper_l1_overviews(
    request: Request,
    user: CurrentUser,
) -> dict[str, int]:
    with connect() as conn:
        result = queue_missing_paper_l1_overviews(conn, user_id=user.id)
    executor = getattr(request.app.state, "paper_l1_overview_executor", None)
    if executor is not None and result["queued_count"]:
        executor.wake()
    return result


@router.get("/{paper_id}")
def paper_detail(paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        detail = read_detail(conn, paper_id, user.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    return detail


@router.get("/{paper_id}/sections")
def paper_sections(paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        if not can_access_paper(conn, paper_id, user.id):
            raise HTTPException(status_code=404, detail="paper not found")
        return {
            "items": [
                {
                    "paper_id": int(section["paper_id"]),
                    "section_id": str(section["section_id"]),
                    "title": str(section["title"]),
                    "content": str(section["content"]),
                }
                for section in list_paper_sections(conn, paper_id)
            ]
        }


@router.get("/{paper_id}/sections/{section_id}")
def paper_section(paper_id: int, section_id: str, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        if not can_access_paper(conn, paper_id, user.id):
            raise HTTPException(status_code=404, detail="paper not found")
        section = get_paper_section(conn, paper_id, section_id)
    if section is None:
        raise HTTPException(status_code=404, detail="section not found")
    return section


PDF_CACHE_CONTROL = "private, max-age=3600, must-revalidate"


def _etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    return any(candidate.strip() in {"*", etag} for candidate in header_value.split(","))


def _paper_pdf_response(
    paper_id: int,
    *,
    user_id: int,
    disposition: str,
    if_none_match: str | None = None,
) -> Response:
    try:
        with connect() as conn:
            pdf = resolve_pdf(conn, paper_id, user_id)
            if pdf is None:
                raise HTTPException(status_code=404, detail="论文不存在")
    except RemotePdfError as exc:
        if str(exc) == "paper not found":
            raise HTTPException(status_code=404, detail="论文不存在") from exc
        if str(exc) == "paper has no PDF source":
            raise HTTPException(status_code=404, detail="论文没有可用的 PDF") from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except RuntimeError as exc:
        if str(exc) == "paper PDF is not ready":
            raise HTTPException(status_code=409, detail="论文 PDF 正在后台准备") from exc
        raise
    except AssetStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    etag = f'"{pdf.asset_id}"'
    cache_headers = {
        "Cache-Control": PDF_CACHE_CONTROL,
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
    }
    if disposition == "inline" and _etag_matches(if_none_match, etag):
        return Response(status_code=304, headers=cache_headers)
    return FileResponse(
        pdf.path,
        media_type="application/pdf",
        filename=f"{pdf.title}.pdf",
        content_disposition_type=disposition,
        headers=cache_headers,
    )


@router.get("/{paper_id}/pdf")
def paper_pdf(
    paper_id: int,
    user: CurrentUser,
    if_none_match: str | None = Header(default=None),
) -> Response:
    """Serve a same-origin PDF, downloading trusted remote sources on demand."""
    return _paper_pdf_response(
        paper_id,
        user_id=user.id,
        disposition="inline",
        if_none_match=if_none_match,
    )


@router.get("/{paper_id}/pdf/download")
def download_paper_pdf(paper_id: int, user: CurrentUser) -> Response:
    return _paper_pdf_response(paper_id, user_id=user.id, disposition="attachment")


@router.post("/{paper_id}/process")
def process(paper_id: int, user: CurrentUser) -> Any:
    with connect() as conn:
        if not can_access_paper(conn, paper_id, user.id):
            raise HTTPException(status_code=404, detail="论文不存在")
        if not get_settings().llm_available:
            raise HTTPException(status_code=503, detail="LLM 未配置")
        try:
            result = process_paper(conn, paper_id, user_id=user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="论文不存在") from exc
        except LLMConfigurationError as exc:
            raise HTTPException(status_code=503, detail=f"LLM 未配置：{exc}") from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result.get("status") == "failed":
        return JSONResponse(status_code=422, content=result)
    return result


@router.post("/{paper_id}/document/parse", status_code=status.HTTP_202_ACCEPTED)
def parse_document(
    paper_id: int,
    request: Request,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            result = queue_document_processing(conn, paper_id, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="论文不存在") from exc
    executor = getattr(request.app.state, "paper_processing_executor", None)
    if executor is not None:
        executor.wake()
    return result


@router.get("/{paper_id}/l1-overview")
def paper_l1_overview(paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        if not can_access_paper(conn, paper_id, user.id):
            raise HTTPException(status_code=404, detail="paper not found")
        return serialize_paper_l1_overview(get_paper_l1_overview(conn, paper_id))


@router.post("/{paper_id}/l1-overview/build", status_code=status.HTTP_202_ACCEPTED)
def build_paper_l1_overview(
    paper_id: int,
    request: Request,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        if not can_access_paper(conn, paper_id, user.id):
            raise HTTPException(status_code=404, detail="paper not found")
        paper = conn.execute(
            "SELECT asset_id FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
        if paper is None or not paper["asset_id"]:
            raise HTTPException(status_code=409, detail="paper PDF is not available")
        result = queue_paper_l1_overview(
            conn,
            paper_id=paper_id,
            source_hash=str(paper["asset_id"]).removeprefix("sha256:"),
        )
    executor = getattr(request.app.state, "paper_l1_overview_executor", None)
    if executor is not None:
        executor.wake()
    return serialize_paper_l1_overview(result)


@router.post("/{paper_id}/summaries")
def generate_summary(paper_id: int, user: CurrentUser) -> dict[str, Any]:
    with connect() as conn:
        try:
            return create_summary(conn, paper_id, user_id=user.id)
        except ValueError as exc:
            status_code = 404 if str(exc) == "paper not found" else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        except LLMConfigurationError as exc:
            raise HTTPException(status_code=503, detail=f"LLM 未配置：{exc}") from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.patch("/{paper_id}/visibility")
def set_upload_visibility(
    paper_id: int,
    payload: UploadVisibilityRequest,
    user: CurrentUser,
) -> dict[str, Any]:
    with connect() as conn:
        try:
            return change_upload_visibility(conn, paper_id, payload.visibility, user.id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="上传论文不存在") from exc
