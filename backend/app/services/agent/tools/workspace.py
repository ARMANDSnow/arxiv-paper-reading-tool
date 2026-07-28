from __future__ import annotations

from typing import Any

from ....db.connection import connect
from ....models import PaperCandidate
from ....repositories.papers import get_paper_record, upsert_paper
from ....repositories.uploads import existing_accessible_paper_ids
from ...context.indexes import (
    read_paper_context_index,
    read_workspace_context_index,
    workspace_contains_accessible_paper,
)
from ...sources.arxiv import canonical_arxiv_id, fetch_arxiv_papers
from .registry import AgentToolContext, WorkspaceSearchInput, WorkspaceIndexReadInput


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


def _workspace_search(context: AgentToolContext, payload: WorkspaceSearchInput) -> dict[str, Any]:
    if context.workspace_id is None:
        return {"error": "workspace_required"}
    with connect() as conn:
        from ....repositories.workspaces import workspace_context

        scoped = workspace_context(conn, context.workspace_id, context.user_id)
        requested_ids = [
            int(item["paper_id"])
            for item in scoped.get("items", [])
            if item.get("paper_id") is not None
        ]
        allowed_ids = existing_accessible_paper_ids(conn, requested_ids, context.user_id)
        if not allowed_ids:
            return {"items": [], "count": 0, "workspace_id": context.workspace_id}
        from ..legacy import PaperToolbox

        result = PaperToolbox(
            conn,
            allowed_paper_ids=sorted(allowed_ids),
            user_id=context.user_id,
        ).search_metadata(query=payload.query, limit=payload.limit)
        items = []
        for item in result["items"]:
            paper = get_paper_record(conn, int(item["paper_id"]))
            if paper is not None:
                items.append(_paper_result(paper))
    return {"items": items, "count": len(items), "workspace_id": context.workspace_id}


def _read_workspace_index(
    context: AgentToolContext,
    payload: WorkspaceIndexReadInput,
) -> dict[str, Any]:
    if context.workspace_id is None:
        return {"error": "workspace_required"}
    with connect() as conn:
        result = read_workspace_context_index(
            conn,
            context.workspace_id,
            context.user_id,
            query=payload.query,
            offset=payload.offset,
            limit=payload.limit,
        )
    if result.get("status") == "completed":
        context.loaded_workspace_index = True
    return result
