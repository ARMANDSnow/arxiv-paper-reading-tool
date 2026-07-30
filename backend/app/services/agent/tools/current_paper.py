from __future__ import annotations

from typing import Any

from ....db.connection import connect
from ....models import PaperRecord
from ....repositories.paper_sections import list_paper_sections
from ....repositories.papers import get_paper_record
from ....repositories.uploads import paper_is_accessible
from ...paper_sections import normalize_section_id
from .registry import AgentToolContext, CurrentPaperOverviewInput, CurrentPaperSectionInput


def _section_title(section: dict[str, Any]) -> str:
    persisted_title = str(section.get("title") or "").strip()
    if persisted_title:
        return persisted_title[:240]
    for line in str(section["content"]).splitlines():
        candidate = line.strip().lstrip("#").strip()
        if candidate:
            return candidate[:240]
    return str(section["section_id"])


def _current_paper(
    context: AgentToolContext,
) -> tuple[PaperRecord, dict[str, Any], list[dict[str, Any]]]:
    if context.paper_id is None:
        raise ValueError("current_paper_unavailable")
    paper_id = int(context.paper_id)
    with connect() as conn:
        if not paper_is_accessible(conn, paper_id, context.user_id):
            raise ValueError("paper_not_found")
        paper = get_paper_record(conn, paper_id)
        document = conn.execute(
            "SELECT status, source_hash FROM paper_documents WHERE paper_id = ?",
            (paper_id,),
        ).fetchone()
        sections = list_paper_sections(conn, paper_id)
    if paper is None:
        raise ValueError("paper_not_found")
    if document is None or str(document["status"]) != "completed":
        raise ValueError("paper_document_not_ready")
    if not sections:
        raise ValueError("paper_content_unavailable")
    return paper, dict(document), sections


def _get_current_paper_overview(
    context: AgentToolContext,
    _payload: CurrentPaperOverviewInput,
) -> dict[str, Any]:
    paper, document, sections = _current_paper(context)
    return {
        "paper_ref": f"paper:{int(paper.id)}",
        "source": str(paper.source),
        "source_id": paper.source_id,
        "title": paper.title,
        "authors": list(paper.authors),
        "abstract": paper.abstract,
        "primary_category": paper.primary_category,
        "published_at": paper.published_at,
        "source_hash": str(document["source_hash"]),
        "sections": [
            {
                "section_id": str(section["section_id"]),
                "title": _section_title(section),
            }
            for section in sections
        ],
    }


def _read_current_paper_section(
    context: AgentToolContext,
    payload: CurrentPaperSectionInput,
) -> dict[str, Any]:
    paper, document, sections = _current_paper(context)
    paper_id = int(paper.id)
    section_id = normalize_section_id(payload.section_id)
    section = next(
        (item for item in sections if str(item["section_id"]) == section_id),
        None,
    )
    if section is None:
        raise ValueError("section_not_found")
    return {
        "paper_ref": f"paper:{paper_id}",
        "title": paper.title,
        "section_id": str(section["section_id"]),
        "content": str(section["content"]),
        "source_hash": str(document["source_hash"]),
    }
