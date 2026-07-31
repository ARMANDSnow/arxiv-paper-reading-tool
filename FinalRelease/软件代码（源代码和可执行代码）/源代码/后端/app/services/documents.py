from __future__ import annotations

import importlib.metadata
import json
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..repositories.paper_sections import replace_paper_sections
from ..repositories.context_indexes import mark_paper_context_indexes_stale
from ..repositories.papers import get_paper_record
from ..repositories.uploads import paper_is_accessible
from .asset_store import AssetStore
from .pdf_fast_parser import extract_fast_pdf
from .paper_sections import extract_paper_sections
from .remote_pdf import ensure_local_pdf


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ParsedPaperDocument:
    parser_name: str
    parser_version: str
    content_markdown: str
    structure_json: str
    token_count: int


class DocumentStructureError(RuntimeError):
    pass


def estimate_tokens(text: str) -> int:
    """Conservative tokenizer-independent estimate used for context admission."""
    if not text:
        return 0
    ascii_count = sum(1 for char in text if ord(char) < 128)
    non_ascii_count = len(text) - ascii_count
    return max(1, (ascii_count + 3) // 4 + non_ascii_count)


def extract_pdf_document(path: Path | str) -> ParsedPaperDocument:
    try:
        fast_result = extract_fast_pdf(path)
    except Exception as exc:
        logger.warning("Fast PDF extraction failed; falling back to Docling: %s", exc)
        fast_result = None
    if fast_result is not None:
        return ParsedPaperDocument(
            parser_name="pypdf",
            parser_version=fast_result.parser_version,
            content_markdown=fast_result.content_markdown,
            structure_json=fast_result.structure_json,
            token_count=estimate_tokens(fast_result.content_markdown),
        )

    return _extract_pdf_document_with_docling(path)


def _extract_pdf_document_with_docling(path: Path | str) -> ParsedPaperDocument:
    try:
        from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.split(".")[0] == "docling":
            raise RuntimeError(
                "Docling 未安装；请先运行 `pip install -r backend/requirements.txt`。"
            ) from exc
        raise

    pipeline_options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=False,
        force_backend_text=True,
    )
    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                backend=PyPdfiumDocumentBackend,
                pipeline_options=pipeline_options,
            )
        }
    )
    result = converter.convert(str(path))
    document = result.document
    markdown = document.export_to_markdown().strip()
    if not markdown:
        raise RuntimeError("Docling 未提取到正文")
    return ParsedPaperDocument(
        parser_name="docling",
        parser_version=importlib.metadata.version("docling"),
        content_markdown=markdown,
        structure_json=json.dumps(document.export_to_dict(), ensure_ascii=False),
        token_count=estimate_tokens(markdown),
    )


def mark_document_processing(
    conn: sqlite3.Connection,
    paper_id: int,
    source_hash: str,
    *,
    fence: Callable[[sqlite3.Connection], None] | None = None,
) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        if fence is not None:
            fence(conn)
        conn.execute(
            """
            INSERT INTO paper_documents (paper_id, source_hash, status, error)
            VALUES (?, ?, 'processing', NULL)
            ON CONFLICT(paper_id) DO UPDATE SET source_hash = excluded.source_hash,
                status = 'processing', error = NULL,
                updated_at = CURRENT_TIMESTAMP
            """,
            (paper_id, source_hash),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def commit_parsed_document(
    conn: sqlite3.Connection,
    paper_id: int,
    source_hash: str,
    parsed: ParsedPaperDocument,
    *,
    fence: Callable[[sqlite3.Connection], None] | None = None,
    before_write: Callable[[], None] | None = None,
) -> dict[str, Any]:
    if before_write is not None:
        before_write()
    try:
        sections = extract_paper_sections(parsed.content_markdown)
    except ValueError as exc:
        raise DocumentStructureError(str(exc)) from exc
    if not sections:
        raise DocumentStructureError("parsed document has no readable sections")
    if before_write is not None:
        before_write()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if fence is not None:
            fence(conn)
        cursor = conn.execute(
            """
            UPDATE paper_documents
            SET parser_name = ?, parser_version = ?, source_hash = ?,
                content_markdown = ?, structure_json = ?, token_count = ?,
                status = 'completed', error = NULL, parsed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE paper_id = ? AND source_hash = ?
              AND EXISTS (
                  SELECT 1 FROM papers p
                  WHERE p.id = paper_documents.paper_id AND p.asset_id = ?
              )
            """,
            (
                parsed.parser_name,
                parsed.parser_version,
                source_hash,
                parsed.content_markdown,
                parsed.structure_json,
                parsed.token_count,
                paper_id,
                source_hash,
                f"sha256:{source_hash}",
            ),
        )
        if cursor.rowcount == 0:
            raise RuntimeError("paper document row disappeared during parsing")
        replace_paper_sections(conn, paper_id, sections, commit=False)
        mark_paper_context_indexes_stale(conn, paper_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_paper_document(conn, paper_id) or {}


def mark_document_failed(
    conn: sqlite3.Connection,
    paper_id: int,
    source_hash: str,
    message: str,
    *,
    fence: Callable[[sqlite3.Connection], None] | None = None,
) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        if fence is not None:
            fence(conn)
        conn.execute(
            """
            UPDATE paper_documents SET status = 'failed', error = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE paper_id = ? AND source_hash = ?
              AND EXISTS (
                  SELECT 1 FROM papers p
                  WHERE p.id = paper_documents.paper_id AND p.asset_id = ?
              )
            """,
            (message[:500], paper_id, source_hash, f"sha256:{source_hash}"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def parse_paper_document(
    conn: sqlite3.Connection,
    paper_id: int,
    user_id: int = 1,
    fence: Callable[[sqlite3.Connection], None] | None = None,
    store: AssetStore | None = None,
) -> dict[str, Any]:
    if not paper_is_accessible(conn, paper_id, user_id):
        raise ValueError("paper not found")
    paper = get_paper_record(conn, paper_id)
    if paper is None:
        raise ValueError("paper not found")

    path = ensure_local_pdf(conn, paper_id, store=store)
    source = str(path)
    paper = get_paper_record(conn, paper_id)
    if paper is None or paper.asset_id is None:
        raise ValueError("paper has no stored PDF asset")
    source_hash = str(paper.asset_id).removeprefix("sha256:")

    mark_document_processing(conn, paper_id, source_hash, fence=fence)

    try:
        parsed = extract_pdf_document(source)
        return commit_parsed_document(conn, paper_id, source_hash, parsed, fence=fence)
    except Exception as exc:
        try:
            mark_document_failed(conn, paper_id, source_hash, str(exc), fence=fence)
        except Exception:
            pass
        raise RuntimeError(f"论文解析失败：{exc}") from exc


def get_paper_document(conn: sqlite3.Connection, paper_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT paper_id, parser_name, parser_version, source_hash, content_markdown,
               token_count, status, error, parsed_at, updated_at
        FROM paper_documents WHERE paper_id = ?
        """,
        (paper_id,),
    ).fetchone()
    return dict(row) if row else None
