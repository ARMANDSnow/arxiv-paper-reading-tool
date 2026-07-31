from __future__ import annotations

from typing import Any

from ...sources.arxiv import canonical_arxiv_id, fetch_arxiv_papers
from .registry import AgentToolContext, ArxivSearchInput


def _candidate_result(candidate: Any) -> dict[str, Any]:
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


def _arxiv_search(context: AgentToolContext, payload: ArxivSearchInput) -> dict[str, Any]:
    candidates = fetch_arxiv_papers([], [payload.query], payload.limit, True, False)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates:
        source_id = canonical_arxiv_id(candidate.source_id)
        if source_id in seen:
            continue
        seen.add(source_id)
        context.arxiv_candidates[source_id] = candidate
        items.append(_candidate_result(candidate))
    return {"items": items, "count": len(items)}
