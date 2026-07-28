from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..db.connection import connect
from ..models import PaperCandidate
from ..repositories.papers import get_paper_record, upsert_paper
from ..repositories.uploads import existing_accessible_paper_ids, paper_is_accessible
from ..repositories.workspaces import workspace_context
from .documents import get_paper_document, parse_paper_document
from .paper_tools import PaperToolbox
from .remote_pdf import PaperPdfService
from .research_contracts import canonical_arxiv_id
from .sources.arxiv import fetch_arxiv_papers


class AgentToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspaceSearchInput(AgentToolInput):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)


class ArxivSearchInput(AgentToolInput):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)


class PaperReadInput(AgentToolInput):
    paper_ref: str = Field(min_length=3, max_length=160)


class CompletePaperReadInput(PaperReadInput):
    cursor: int = Field(default=0, ge=0)
    max_chars: int = Field(default=8_000, ge=500, le=12_000)


class SkillLoadInput(AgentToolInput):
    name: str = Field(min_length=1, max_length=80)


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    name: str
    description: str
    version: str
    filename: str


_SKILLS = {
    "paper_research": SkillDefinition(
        name="paper_research",
        description="Strategies for scoped paper discovery, screening, reading, and evidence-aware synthesis.",
        version="1",
        filename="paper_research.md",
    )
}


def skill_catalog() -> list[dict[str, str]]:
    return [
        {"name": item.name, "description": item.description, "version": item.version}
        for item in _SKILLS.values()
    ]


@dataclass(slots=True)
class AgentToolContext:
    session_id: str
    user_id: int
    workspace_id: str | None = None
    paper_id: int | None = None
    arxiv_candidates: dict[str, PaperCandidate] = field(default_factory=dict)
    loaded_skills: set[str] = field(default_factory=set)


InputT = TypeVar("InputT", bound=AgentToolInput)
ToolHandler = Callable[[AgentToolContext, InputT], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class AgentToolDefinition(Generic[InputT]):
    name: str
    description: str
    input_model: type[InputT]
    handler: ToolHandler[InputT]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_model.model_json_schema(),
            },
        }


class AgentToolRegistry:
    def __init__(self, context: AgentToolContext) -> None:
        self.context = context
        self._definitions: dict[str, AgentToolDefinition[Any]] = {}

    def register(self, definition: AgentToolDefinition[Any]) -> None:
        if definition.name in self._definitions:
            raise ValueError("tool is already registered")
        self._definitions[definition.name] = definition

    def schemas(self) -> list[dict[str, Any]]:
        return [definition.schema() for definition in self._definitions.values()]

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        definition = self._definitions.get(name)
        if definition is None:
            return {"error": "unknown_tool"}
        try:
            payload = definition.input_model.model_validate(arguments)
        except ValidationError:
            return {"error": "tool_input_invalid"}
        try:
            return definition.handler(self.context, payload)
        except ValueError as exc:
            code = str(exc)
            if not re.fullmatch(r"[a-z][a-z0-9_]{2,80}", code):
                code = "tool_execution_failed"
            return {"error": code}
        except Exception:
            return {"error": "tool_execution_failed"}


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
        scoped = workspace_context(conn, context.workspace_id, context.user_id)
        requested_ids = [
            int(item["paper_id"])
            for item in scoped.get("items", [])
            if item.get("paper_id") is not None
        ]
        allowed_ids = existing_accessible_paper_ids(conn, requested_ids, context.user_id)
        if not allowed_ids:
            return {"items": [], "count": 0, "workspace_id": context.workspace_id}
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
        with connect() as conn:
            paper_id = int(upsert_paper(conn, candidate))
            paper = get_paper_record(conn, paper_id)
        if paper is None:
            raise ValueError("paper_not_found")
        return paper
    raise ValueError("invalid_paper_ref")


def _read_abstract(context: AgentToolContext, payload: PaperReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=False)
    if isinstance(paper, PaperCandidate):
        return _candidate_result(paper)
    return _paper_result(paper)


def _read_complete_paper(context: AgentToolContext, payload: CompletePaperReadInput) -> dict[str, Any]:
    paper = _resolve_paper(context, payload.paper_ref, persist_arxiv=True)
    paper_id = int(paper.id)
    with connect() as conn:
        if not paper_is_accessible(conn, paper_id, context.user_id):
            raise ValueError("paper_not_found")
        document = get_paper_document(conn, paper_id)
        if document is None or document.get("status") != "completed" or not document.get("content_markdown"):
            PaperPdfService(conn).ensure(paper_id)
            document = parse_paper_document(conn, paper_id, context.user_id)
        content = str(document.get("content_markdown") or "")
    if not content:
        raise ValueError("paper_content_unavailable")
    cursor = min(payload.cursor, len(content))
    end = min(len(content), cursor + payload.max_chars)
    next_cursor = end if end < len(content) else None
    return {
        "paper_ref": f"paper:{paper_id}",
        "requested_ref": payload.paper_ref,
        "title": paper.title,
        "content": content[cursor:end],
        "cursor": cursor,
        "next_cursor": next_cursor,
        "total_chars": len(content),
        "truncated": next_cursor is not None,
        "source_hash": document.get("source_hash"),
    }


def _load_skill(context: AgentToolContext, payload: SkillLoadInput) -> dict[str, Any]:
    definition = _SKILLS.get(payload.name)
    if definition is None:
        return {"error": "skill_not_found", "available_skills": skill_catalog()}
    skill_path = Path(__file__).with_name("agent_skills") / definition.filename
    content = skill_path.read_text(encoding="utf-8")
    context.loaded_skills.add(definition.name)
    return {
        "name": definition.name,
        "version": definition.version,
        "description": definition.description,
        "content": content,
    }


def build_agent_tool_registry(
    context: AgentToolContext,
    *,
    profile: Literal["normal", "deep_research"],
) -> AgentToolRegistry:
    registry = AgentToolRegistry(context)
    definitions: list[AgentToolDefinition[Any]] = []
    if context.workspace_id is not None or profile == "deep_research":
        definitions.append(
            AgentToolDefinition(
                "search_paper_from_workspace",
                "Search only papers in the Workspace bound to this conversation. Never searches the global local catalog.",
                WorkspaceSearchInput,
                _workspace_search,
            )
        )
    if profile == "deep_research":
        definitions.append(
            AgentToolDefinition(
                "search_paper_from_arxiv",
                "Search arXiv for papers without changing current Workspace membership.",
                ArxivSearchInput,
                _arxiv_search,
            )
        )
    if context.paper_id is not None or context.workspace_id is not None or profile == "deep_research":
        definitions.extend(
            [
                AgentToolDefinition(
                    "read_abstract",
                    "Read metadata and abstract for a paper_ref returned by a paper search.",
                    PaperReadInput,
                    _read_abstract,
                ),
                AgentToolDefinition(
                    "read_complete_paper",
                    "Read a complete paper by paper_ref in bounded pages. Continue with next_cursor when truncated.",
                    CompletePaperReadInput,
                    _read_complete_paper,
                ),
            ]
        )
    if profile == "deep_research":
        definitions.append(
            AgentToolDefinition(
                "load_skill",
                "Load a named skill's complete instructions into the current conversation context.",
                SkillLoadInput,
                _load_skill,
            )
        )
    for definition in definitions:
        registry.register(definition)
    return registry
