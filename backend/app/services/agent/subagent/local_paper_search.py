from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ...llm import LLMClient


class LocalPaperSearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_id: int
    reason: str = Field(min_length=1, max_length=320)


class LocalPaperSearchSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    papers: list[LocalPaperSearchResult] = Field(default_factory=list)


_SYSTEM_PROMPT = """You rank locally stored candidate papers for a user's natural-language request.
Return JSON only: {"papers":[{"paper_id": 12, "reason": "brief reason"}]}.
Use only candidate paper IDs provided by the server. Do not invent papers.
Return at most the requested top_k papers."""


def rank_local_papers(
    *,
    query: str,
    candidates: list[dict[str, Any]],
    top_k: int,
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    prompt = json.dumps(
        {
            "query": query,
            "top_k": top_k,
            "candidates": candidates,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    raw = LLMClient().complete(
        _SYSTEM_PROMPT,
        prompt,
        json_mode=True,
        timeout_seconds=60,
        max_attempts=2,
    )
    try:
        submission = LocalPaperSearchSubmission.model_validate_json(raw)
    except ValidationError as exc:
        raise ValueError("local_paper_search_invalid_response") from exc
    allowed_ids = {int(item["paper_id"]) for item in candidates}
    accepted: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in submission.papers:
        paper_id = int(item.paper_id)
        if paper_id not in allowed_ids or paper_id in seen:
            continue
        seen.add(paper_id)
        accepted.append(
            {
                "paper_id": paper_id,
                "reason": item.reason.strip(),
            }
        )
        if len(accepted) >= top_k:
            break
    return accepted
