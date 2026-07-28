from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ....db.connection import connect
from ....repositories.paper_sections import get_paper_section, list_paper_sections
from ....repositories.papers import get_paper_record
from ....repositories.uploads import paper_is_accessible
from ...context.indexes import submit_paper_index, workspace_contains_accessible_paper
from ...context.specs import context_spec_fields
from ...documents import get_paper_document
from ...llm import LLMClient
from ..runtime import AgentRuntimeLimits, run_agent


BUILDER_PROMPT = """You are the dedicated L2 Paper Index Builder.
Build one readable *.index.md for the bound Workspace and paper. You must not receive or request the whole paper at once.
Use list_paper_sections first, then read only the sections needed to ground the Workspace Spec. Every Content entry must be an exact source quote and must have one sidecar evidence locator.
The final successful action must be submit_paper_index. Its Markdown must contain every fixed Header field and every Workspace Spec field. Its evidence array must cover every evidence-required Spec field. Do not return a prose answer instead of submitting.
"""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _SectionListInput(_Input):
    pass


class _SectionReadInput(_Input):
    section_id: str = Field(min_length=1, max_length=160)


class _SubmitInput(_Input):
    source_hash: str = Field(min_length=64, max_length=64)
    index_markdown: str = Field(min_length=1, max_length=120_000)
    evidence: list[dict[str, Any]] = Field(min_length=1, max_length=80)


@dataclass(slots=True)
class BuilderContext:
    database_path: Path
    workspace_id: str
    paper_id: int
    user_id: int
    source_hash: str
    submitted: dict[str, Any] | None = None
    listed_sections: bool = False
    read_sections: set[str] = field(default_factory=set)


class BuilderToolRegistry:
    def __init__(self, context: BuilderContext) -> None:
        self.context = context

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "list_paper_sections",
                    "description": "List the paper's explicit L3 section IDs and titles. It never returns section body text.",
                    "parameters": _SectionListInput.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_paper_section",
                    "description": "Read exactly one original L3 section. Use it only after the catalog identifies a useful section.",
                    "parameters": _SectionReadInput.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "submit_paper_index",
                    "description": "Submit the completed L2 Markdown and its Section Evidence sidecar for strict server admission.",
                    "parameters": _SubmitInput.model_json_schema(),
                },
            },
        ]

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "list_paper_sections":
                _SectionListInput.model_validate(arguments)
                return self._list_sections()
            if name == "read_paper_section":
                return self._read_section(_SectionReadInput.model_validate(arguments))
            if name == "submit_paper_index":
                return self._submit(_SubmitInput.model_validate(arguments))
            return {"error": "unknown_tool"}
        except ValidationError:
            return {"error": "tool_input_invalid"}
        except ValueError as exc:
            return {"error": str(exc)}
        except Exception:
            return {"error": "tool_execution_failed"}

    def _list_sections(self) -> dict[str, Any]:
        with connect(self.context.database_path) as conn:
            if not workspace_contains_accessible_paper(
                conn, self.context.workspace_id, self.context.user_id, self.context.paper_id
            ):
                raise ValueError("paper_not_in_context_scope")
            sections = list_paper_sections(conn, self.context.paper_id)
        self.context.listed_sections = True
        return {
            "paper_ref": f"paper:{self.context.paper_id}",
            "source_hash": self.context.source_hash,
            "sections": [
                {
                    "section_id": str(section["section_id"]),
                    "title": str(section["content"]).splitlines()[0][:240],
                }
                for section in sections
            ],
        }

    def _read_section(self, payload: _SectionReadInput) -> dict[str, Any]:
        if not self.context.listed_sections:
            raise ValueError("list_paper_sections_first")
        with connect(self.context.database_path) as conn:
            if not workspace_contains_accessible_paper(
                conn, self.context.workspace_id, self.context.user_id, self.context.paper_id
            ):
                raise ValueError("paper_not_in_context_scope")
            section = get_paper_section(conn, self.context.paper_id, payload.section_id)
        if section is None:
            raise ValueError("section_not_found")
        self.context.read_sections.add(str(section["section_id"]))
        return {
            "paper_ref": f"paper:{self.context.paper_id}",
            "source_hash": self.context.source_hash,
            "section_id": str(section["section_id"]),
            "content": str(section["content"]),
        }

    def _submit(self, payload: _SubmitInput) -> dict[str, Any]:
        if not self.context.listed_sections:
            raise ValueError("list_paper_sections_first")
        if not self.context.read_sections:
            raise ValueError("read_paper_section_first")
        if payload.source_hash != self.context.source_hash:
            raise ValueError("paper_index_source_hash_mismatch")
        with connect(self.context.database_path) as conn:
            admitted = submit_paper_index(
                conn,
                workspace_id=self.context.workspace_id,
                paper_id=self.context.paper_id,
                user_id=self.context.user_id,
                source_hash=payload.source_hash,
                index_markdown=payload.index_markdown,
                evidence=payload.evidence,
            )
        self.context.submitted = admitted
        return {
            "status": admitted["status"],
            "paper_id": admitted["paper_id"],
            "workspace_id": admitted["workspace_id"],
            "evidence_count": admitted["evidence_count"],
        }


def build_paper_index_with_agent(
    *,
    database_path: Path,
    workspace_id: str,
    paper_id: int,
    user_id: int,
) -> dict[str, Any]:
    with connect(database_path) as conn:
        if not workspace_contains_accessible_paper(conn, workspace_id, user_id, paper_id):
            raise ValueError("paper_not_in_context_scope")
        if not paper_is_accessible(conn, paper_id, user_id):
            raise ValueError("paper_not_found")
        paper = get_paper_record(conn, paper_id)
        document = get_paper_document(conn, paper_id)
        if paper is None or document is None or str(document.get("status")) != "completed":
            raise ValueError("paper_content_unavailable")
        source_hash = str(document.get("source_hash") or "")
        if len(source_hash) != 64:
            raise ValueError("paper_content_unavailable")
        from ...context.indexes import ensure_workspace_context_spec

        spec = ensure_workspace_context_spec(conn, workspace_id, user_id)

    context = BuilderContext(
        database_path=database_path,
        workspace_id=workspace_id,
        paper_id=paper_id,
        user_id=user_id,
        source_hash=source_hash,
    )
    fields = [
        {
            "key": str(field["key"]),
            "label": str(field["label"]),
            "value_kind": str(field["value_kind"]),
            "description": str(field["description"]),
            "evidence_required": bool(field["evidence_required"]),
        }
        for field in context_spec_fields(spec)
    ]
    messages = [
        {"role": "system", "content": BUILDER_PROMPT},
        {
            "role": "user",
            "content": "\n".join(
                [
                    "Build the L2 index for this one paper.",
                    f"Workspace ID: {workspace_id}",
                    f"Paper ID: {paper_id}",
                    f"Title: {paper.title}",
                    f"Year: {str(paper.published_at)[:4]}",
                    f"Venue: {paper.venue or paper.source}",
                    f"Abstract: {str(paper.abstract)[:1200]}",
                    f"Source hash: {source_hash}",
                    f"Workspace Spec fields: {fields}",
                    "Call list_paper_sections first.",
                ]
            ),
        },
    ]
    tools = BuilderToolRegistry(context)
    for event in run_agent(
        client=LLMClient(),
        messages=messages,
        tools=tools,
        limits=AgentRuntimeLimits(max_turns=16, max_tool_calls=24, max_tool_calls_per_turn=3, max_seconds=240),
    ):
        if event.kind == "tool_completed" and event.data.get("tool_name") == "submit_paper_index":
            result = event.data.get("result")
            if isinstance(result, dict) and "error" in result:
                raise ValueError(str(result["error"]))
    if context.submitted is None:
        raise ValueError("paper_index_builder_did_not_submit")
    return context.submitted
