from __future__ import annotations

from typing import Any

from ....db.connection import connect
from ....repositories.uploads import accessible_paper_condition
from ....repositories.workspaces import workspace_context
from ..subagent.local_paper_search import rank_local_papers
from .registry import AgentToolContext, LocalPaperSearchInput


def _search_papers_from_local(
    context: AgentToolContext,
    payload: LocalPaperSearchInput,
) -> dict[str, Any]:
    if context.workspace_id is None:
        raise ValueError("workspace_required")
    with connect() as conn:
        workspace = workspace_context(conn, context.workspace_id, context.user_id)
        excluded_ids = {
            int(item["paper_id"])
            for item in workspace.get("items", [])
            if item.get("paper_id") is not None
        }
        access_condition, access_params = accessible_paper_condition("p", context.user_id)
        clauses = [access_condition, "l1.status = 'completed'", "l1.overview IS NOT NULL"]
        params: list[Any] = [*access_params]
        if excluded_ids:
            placeholders = ",".join("?" for _ in excluded_ids)
            clauses.append(f"p.id NOT IN ({placeholders})")
            params.extend(sorted(excluded_ids))
        rows = conn.execute(
            f"""
            SELECT p.id AS paper_id, p.title, l1.overview
            FROM papers p
            JOIN paper_l1_overviews l1 ON l1.paper_id = p.id
            WHERE {' AND '.join(clauses)}
            ORDER BY p.updated_at DESC, p.id DESC
            LIMIT 100
            """,
            tuple(params),
        ).fetchall()
    candidates = [
        {
            "paper_id": int(row["paper_id"]),
            "title": str(row["title"]),
            "overview": str(row["overview"]),
        }
        for row in rows
    ]
    ranked = rank_local_papers(
        query=payload.query,
        candidates=candidates,
        top_k=payload.top_k,
    )
    candidate_by_id = {int(item["paper_id"]): item for item in candidates}
    items = [
        {
            **candidate_by_id[int(item["paper_id"])],
            "reason": str(item["reason"]),
        }
        for item in ranked
        if int(item["paper_id"]) in candidate_by_id
    ]
    return {
        "items": items,
        "count": len(items),
        "excluded_workspace_paper_ids": sorted(excluded_ids),
    }
