from __future__ import annotations

from typing import Any

from ....db.connection import connect
from ....models import PaperCandidate
from ....repositories.papers import get_paper_record
from ....repositories.uploads import paper_is_accessible, existing_accessible_paper_ids
from ....repositories.paper_sections import get_paper_section, list_paper_sections
from ...context.indexes import (
    read_paper_context_index,
    workspace_contains_accessible_paper,
)
from ...sources.arxiv import canonical_arxiv_id, fetch_arxiv_papers
from .registry import (
    AgentToolContext,
    PaperReadInput,
    PaperSectionReadInput,
    WorkspacePaperReadInput,
    WorkspacePaperSectionReadInput,
)


def _paper_result(paper: Any) -> dict[str, Any]:
    return {
        "paper_ref": f"paper:{int(paper.id)}",
        "source": str(paper.source),
        "source_id": paper.source_id,
        "title": paper.title,
        "authors": list(paper.authors),
        "abstract": paper.abstract,
        "primary_category": paper.primary_category,
        "published_at": paper.published_at,
        "source_url": paper.source_url,
    }


def _candidate_result(candidate: PaperCandidate) -> dict[str, Any]:
    source_id = canonical_arxiv_id(candidate.source_id)
    return {
        "paper_ref": f"arxiv:{source_id}",
        "source": "arxiv",
        "source_id": source_id,
        "title": candidate.title,
        "authors": list(candidate.authors),
        "abstract": candidate.abstract,
        "primary_category": candidate.primary_category,
        "published_at": candidate.published_at,
        "source_url": candidate.source_url or f"https://arxiv.org/abs/{source_id}",
    }


def _arxiv_candidate(context: AgentToolContext, source_id: str) -> PaperCandidate:
    canonical = canonical_arxiv_id(source_id)
    candidate = context.arxiv_candidates.get(canonical)
    if candidate is not None:
        return candidate
    candidates = fetch_arxiv_papers([], [canonical], 5, True, False)
    for item in candidates:
        if canonical_arxiv_id(item.source_id) == canonical:
            context.arxiv_candidates[canonical] = item
            return item
    raise ValueError("paper_not_found")


def _resolve_paper(context: AgentToolContext, paper_ref: str, *, persist_arxiv: bool) -> Any:
    ref = paper_ref.strip()
    if ref.startswith("paper:"):
        raw_id = ref.removeprefix("paper:")
        if not raw_id.isdigit() or int(raw_id) < 1:
            raise ValueError("invalid_paper_ref")
        with connect() as conn:
            paper_id = int(raw_id)
            if not paper_is_accessible(conn, paper_id, context.user_id):
                raise ValueError("paper_not_found")
            paper = get_paper_record(conn, paper_id)
        if paper is None:
            raise ValueError("paper_not_found")
        return paper
    if ref.startswith("arxiv:"):
        candidate = _arxiv_candidate(context, ref.removeprefix("arxiv:"))
        if not persist_arxiv:
            return candidate
        from ....repositories.papers import upsert_paper

        with connect() as conn:
            paper_id = int(upsert_paper(conn, candidate))
            paper = get_paper_record(conn, paper_id)
        if paper is None:
            raise ValueError("paper_not_found")
        return paper
    raise ValueError("invalid_paper_ref")


def _paper_in_context_scope(context: AgentToolContext, paper_id: int) -> bool:
    if context.paper_id is not None:
        return paper_id == context.paper_id
    if context.workspace_id is None:
        return True
    with connect() as conn:
        return workspace_contains_accessible_paper(
            conn,
            context.workspace_id,
            context.user_id,
            paper_id,
        )


def _workspace_scope_error(paper_id: int) -> dict[str, Any]:
    return {
        "error": "paper_not_in_context_scope",
        "paper_id": paper_id,
        "details": [
            {
                "path": "paper_id",
                "message": (
                    "This paper is not in the current Workspace. Stop further paper "
                    "searches and section reads for it."
                ),
                "type": "business_rule",
            }
        ],
        "guidance": (
            "Tell the user: 该论文不在当前 Workspace；请先加入该 Workspace，"
            "并重新构建三级索引，然后再查询。"
        ),
    }


def _read_abstract(context: AgentToolContext, payload: PaperReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=False)
    if isinstance(paper, PaperCandidate):
        return _candidate_result(paper)
    return _paper_result(paper)


def _read_paper_index(context: AgentToolContext, payload: PaperReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=False)
    if isinstance(paper, PaperCandidate):
        raise ValueError("paper_index_not_ready")
    paper_id = int(paper.id)
    if not _paper_in_context_scope(context, paper_id):
        raise ValueError("paper_not_in_context_scope")
    if context.workspace_id is not None and not context.loaded_workspace_index:
        raise ValueError("read_workspace_index_first")
    with connect() as conn:
        if not paper_is_accessible(conn, paper_id, context.user_id):
            raise ValueError("paper_not_found")
        if context.workspace_id is None:
            raise ValueError("workspace_required_for_paper_index")
        result = read_paper_context_index(
            conn,
            context.workspace_id,
            paper_id,
            context.user_id,
        )
    if result.get("status") == "completed":
        context.loaded_paper_indexes.add(paper_id)
    return result


def _list_paper_sections(context: AgentToolContext, payload: PaperReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=False)
    if isinstance(paper, PaperCandidate):
        raise ValueError("paper_index_not_ready")
    paper_id = int(paper.id)
    if not _paper_in_context_scope(context, paper_id):
        raise ValueError("paper_not_in_context_scope")
    if context.workspace_id is not None and not context.loaded_workspace_index:
        raise ValueError("read_workspace_index_first")
    if paper_id not in context.loaded_paper_indexes:
        raise ValueError("read_paper_index_first")
    with connect() as conn:
        if not paper_is_accessible(conn, paper_id, context.user_id):
            raise ValueError("paper_not_found")
        if context.workspace_id is None:
            raise ValueError("workspace_required_for_paper_index")
        current_index = read_paper_context_index(
            conn,
            context.workspace_id,
            paper_id,
            context.user_id,
        )
        if current_index.get("status") != "completed":
            raise ValueError("paper_index_not_ready")
        sections = list_paper_sections(conn, paper_id)
    if not sections:
        raise ValueError("paper_content_unavailable")
    return {
        "paper_ref": f"paper:{paper_id}",
        "requested_ref": payload.paper_ref,
        "title": paper.title,
        "sections": [
            {
                "section_id": str(section["section_id"]),
                "title": str(section["title"]),
            }
            for section in sections
        ],
        "source_hash": current_index["source_hash"],
    }


def _read_paper_section(context: AgentToolContext, payload: PaperSectionReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=False)
    if isinstance(paper, PaperCandidate):
        raise ValueError("paper_index_not_ready")
    paper_id = int(paper.id)
    if not _paper_in_context_scope(context, paper_id):
        raise ValueError("paper_not_in_context_scope")
    if context.workspace_id is not None and not context.loaded_workspace_index:
        raise ValueError("read_workspace_index_first")
    if paper_id not in context.loaded_paper_indexes:
        raise ValueError("read_paper_index_first")
    with connect() as conn:
        if not paper_is_accessible(conn, paper_id, context.user_id):
            raise ValueError("paper_not_found")
        if context.workspace_id is None:
            raise ValueError("workspace_required_for_paper_index")
        current_index = read_paper_context_index(
            conn,
            context.workspace_id,
            paper_id,
            context.user_id,
        )
        if current_index.get("status") != "completed":
            raise ValueError("paper_index_not_ready")
        section = get_paper_section(conn, paper_id, payload.section_id)
    if section is None:
        raise ValueError("section_not_found")
    return {
        "paper_ref": f"paper:{paper_id}",
        "requested_ref": payload.paper_ref,
        "title": paper.title,
        "section_id": str(section["section_id"]),
        "section_title": str(section["title"]),
        "content": str(section["content"]),
        "source_hash": current_index["source_hash"],
    }


def _read_workspace_paper_section(
    context: AgentToolContext,
    payload: WorkspacePaperSectionReadInput,
) -> dict[str, Any]:
    if context.workspace_id is None:
        raise ValueError("workspace_required")
    paper_id = int(payload.paper_id)
    with connect() as conn:
        if not workspace_contains_accessible_paper(
            conn,
            context.workspace_id,
            context.user_id,
            paper_id,
        ):
            return _workspace_scope_error(paper_id)
        current_index = read_paper_context_index(
            conn,
            context.workspace_id,
            paper_id,
            context.user_id,
        )
        if current_index.get("status") != "completed":
            raise ValueError("paper_index_not_ready")
        section = get_paper_section(conn, paper_id, payload.section_id)
        paper = get_paper_record(conn, paper_id)
    if section is None:
        raise ValueError("section_not_found")
    if paper is None:
        raise ValueError("paper_not_found")
    return {
        "paper_id": paper_id,
        "paper_ref": f"paper:{paper_id}",
        "title": paper.title,
        "section_id": str(section["section_id"]),
        "section_title": str(section["title"]),
        "content": str(section["content"]),
        "source_hash": current_index["source_hash"],
    }


def _list_workspace_paper_sections(
    context: AgentToolContext,
    payload: WorkspacePaperReadInput,
) -> dict[str, Any]:
    if context.workspace_id is None:
        raise ValueError("workspace_required")
    paper_id = int(payload.paper_id)
    with connect() as conn:
        if not workspace_contains_accessible_paper(
            conn,
            context.workspace_id,
            context.user_id,
            paper_id,
        ):
            return _workspace_scope_error(paper_id)
        current_index = read_paper_context_index(
            conn,
            context.workspace_id,
            paper_id,
            context.user_id,
        )
        if current_index.get("status") != "completed":
            raise ValueError("paper_index_not_ready")
        sections = list_paper_sections(conn, paper_id)
        paper = get_paper_record(conn, paper_id)
    if not sections:
        raise ValueError("paper_content_unavailable")
    if paper is None:
        raise ValueError("paper_not_found")
    return {
        "paper_id": paper_id,
        "paper_ref": f"paper:{paper_id}",
        "title": paper.title,
        "sections": [
            {
                "section_id": str(section["section_id"]),
                "title": str(section["title"]),
            }
            for section in sections
        ],
        "source_hash": current_index["source_hash"],
    }
