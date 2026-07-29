from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ....db.connection import connect
from ....repositories.paper_sections import get_paper_section, list_paper_sections
from ....repositories.papers import get_paper_record
from ....repositories.uploads import paper_is_accessible
from ...context.indexes import (
    submit_paper_index_draft_v1,
    workspace_contains_accessible_paper,
)
from ...context.specs import header_spec_from_context_spec
from ...context.indexes import ensure_workspace_context_spec
from ...documents import get_paper_document
from ...llm import LLMClient
from ..runtime import AgentRuntimeLimits, run_agent


BUILDER_PROMPT = """You are the dedicated L2 Paper Index Builder.
Build a concise L2 index for one paper.

First call list_paper_sections, then use read_paper_sections to read batches of
the sections needed to understand the paper. Request a compact set of relevant
section IDs in one call, but do not request the entire paper at once. If the tool
returns deferred_section_ids, request those IDs in a later batch.

The tool returns only complete sections and has an approximately 24,000-character
response budget. Prefer batches of about 6 to 12 relevant section IDs. Long
sections may cause part of a requested batch to be deferred. Do not request
sections already returned unless you need to recover from a tool error.

Fill the Header fields from the Header Spec supplied in the user message.
Use null when a Header field is not clearly stated or does not apply. Do not invent information merely to fill a field.

Write one short, independently readable Overview of at most 320 characters. State
only the research problem, main method, and most important conclusion.

Create between 1 and 10 Content topics representing the paper's most important ideas.
Each topic contains between 1 and 6 independent exact sentences copied from the paper.
The sentences do not need to be adjacent and do not need to come from the same section.
Do not summarize, paraphrase, translate or merge source sentences.

Do not submit Markdown, source hashes, section IDs, character offsets, entry IDs, evidence objects or field-key mappings.

The final action must call submit_paper_index with the PaperIndexDraft itself as
the top-level arguments. Use exactly this shape:

{
  "overview": "Short problem, method, and core conclusion.",
  "header": {"header_key": null},
  "content": [
    {
      "title": "Topic title",
      "quotes": [
        "An exact sentence copied from the paper."
      ]
    }
  ]
}

overview, header, and content are the top-level arguments of submit_paper_index.
"""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _SectionListInput(_Input):
    pass


class _SectionReadInput(_Input):
    section_ids: list[str] = Field(min_length=1, max_length=128)


MAX_SECTION_BATCH_CHARS = 24_000


class PaperContentTopicDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    quotes: list[str] = Field(
        min_length=1,
        max_length=6,
        description=(
            "Independent exact sentences copied from the paper. "
            "Quotes within one topic do not need to be adjacent or come "
            "from the same section. Do not summarize, paraphrase or translate."
        ),
    )


class PaperIndexDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overview: str = Field(min_length=1, max_length=320)
    header: dict[str, str | None]
    content: list[PaperContentTopicDraft] = Field(min_length=1, max_length=10)


def _validation_error_details(exc: ValidationError) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for error in exc.errors(include_url=False)[:8]:
        detail: dict[str, Any] = {
            "path": ".".join(str(part) for part in error.get("loc", ())),
            "message": str(error.get("msg") or "Invalid value"),
            "type": str(error.get("type") or "validation_error"),
        }
        context = error.get("ctx")
        if isinstance(context, dict):
            allowed_context = {
                key: value
                for key, value in context.items()
                if key in {"min_length", "max_length"}
                and isinstance(value, int | float | str)
            }
            if allowed_context:
                detail["context"] = allowed_context
        details.append(detail)
    return details


@dataclass(slots=True)
class BuilderContext:
    database_path: Path
    workspace_id: str
    paper_id: int
    user_id: int
    source_hash: str
    header_spec: dict[str, Any] = field(default_factory=lambda: {"fields": []})
    submitted: dict[str, Any] | None = None
    listed_sections: bool = False
    read_sections: set[str] = field(default_factory=set)
    submission_attempt_count: int = 0
    last_submission_error: str | None = None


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
                    "name": "read_paper_sections",
                    "description": (
                        "Read a batch of original L3 sections from the catalog. The server "
                        "returns as many requested sections as fit in its text budget and may return "
                        "deferred_section_ids when a batch is too large."
                    ),
                    "parameters": _SectionReadInput.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "submit_paper_index",
                    "description": "Submit the completed structured PaperIndexDraft. The server matches quotes and renders the final Markdown.",
                    "parameters": PaperIndexDraft.model_json_schema(),
                },
            },
        ]

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "list_paper_sections":
                _SectionListInput.model_validate(arguments)
                return self._list_sections()
            if name == "read_paper_sections":
                return self._read_sections(_SectionReadInput.model_validate(arguments))
            if name == "submit_paper_index":
                if self.context.submitted is not None:
                    return {
                        "status": "already_submitted",
                        "paper_id": self.context.paper_id,
                        "workspace_id": self.context.workspace_id,
                    }
                self.context.submission_attempt_count += 1
                try:
                    return self._submit(PaperIndexDraft.model_validate(arguments))
                except ValidationError as exc:
                    self.context.last_submission_error = "tool_input_invalid"
                    return {
                        "error": "tool_input_invalid",
                        "details": _validation_error_details(exc),
                    }
                except ValueError as exc:
                    self.context.last_submission_error = str(exc)
                    return {"error": str(exc)}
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

    def _read_sections(self, payload: _SectionReadInput) -> dict[str, Any]:
        if not self.context.listed_sections:
            raise ValueError("list_paper_sections_first")

        requested_ids = list(dict.fromkeys(payload.section_ids))
        with connect(self.context.database_path) as conn:
            if not workspace_contains_accessible_paper(
                conn, self.context.workspace_id, self.context.user_id, self.context.paper_id
            ):
                raise ValueError("paper_not_in_context_scope")

            sections_by_id: dict[str, dict[str, Any]] = {}
            missing_section_ids: list[str] = []
            for section_id in requested_ids:
                section = get_paper_section(conn, self.context.paper_id, section_id)
                if section is None:
                    missing_section_ids.append(section_id)
                else:
                    sections_by_id[str(section["section_id"])] = section

        if not sections_by_id:
            raise ValueError("section_not_found")

        sections: list[dict[str, str]] = []
        deferred_section_ids: list[str] = []
        total_chars = 0
        for section_id in requested_ids:
            section = sections_by_id.get(section_id)
            if section is None:
                continue
            content = str(section["content"])
            if sections and total_chars + len(content) > MAX_SECTION_BATCH_CHARS:
                deferred_section_ids.append(section_id)
                continue
            sections.append(
                {
                    "section_id": section_id,
                    "content": content,
                }
            )
            total_chars += len(content)
            self.context.read_sections.add(section_id)

        return {
            "paper_ref": f"paper:{self.context.paper_id}",
            "source_hash": self.context.source_hash,
            "sections": sections,
            "deferred_section_ids": deferred_section_ids,
            "missing_section_ids": missing_section_ids,
        }

    def _submit(self, payload: PaperIndexDraft) -> dict[str, Any]:
        with connect(self.context.database_path) as conn:
            admitted = submit_paper_index_draft_v1(
                conn,
                workspace_id=self.context.workspace_id,
                paper_id=self.context.paper_id,
                user_id=self.context.user_id,
                expected_source_hash=self.context.source_hash,
                draft=payload.model_dump(mode="json"),
                header_spec=self.context.header_spec,
            )
        self.context.submitted = admitted
        return {
            "status": admitted["status"],
            "paper_id": admitted["paper_id"],
            "workspace_id": admitted["workspace_id"],
            "submitted_topic_count": admitted["submitted_topic_count"],
            "submitted_quote_count": admitted["submitted_quote_count"],
            "kept_topic_count": admitted["kept_topic_count"],
            "kept_quote_count": admitted["kept_quote_count"],
            "exact_match_count": admitted["exact_match_count"],
            "normalized_match_count": admitted["normalized_match_count"],
            "unmatched_quote_count": admitted["unmatched_quote_count"],
            "warnings": admitted["warnings"],
            "submission_attempt_count": self.context.submission_attempt_count,
            "read_section_count": len(self.context.read_sections),
        }


def build_paper_index_with_agent(
    *,
    database_path: Path,
    workspace_id: str,
    paper_id: int,
    user_id: int,
    header_spec: dict[str, Any] | None = None,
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
        if header_spec is None:
            header_spec = header_spec_from_context_spec(
                ensure_workspace_context_spec(conn, workspace_id, user_id)
            )
    context = BuilderContext(
        database_path=database_path,
        workspace_id=workspace_id,
        paper_id=paper_id,
        user_id=user_id,
        source_hash=source_hash,
        header_spec=header_spec,
    )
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
                    "This paper index uses the following Header Spec:",
                    *[
                        "\n".join(
                            (
                                f"- key: {field['key']}",
                                f"  label: {field['label']}",
                                f"  description: {field['description']}",
                            )
                        )
                        for field in header_spec["fields"]
                    ],
                    "Submit exactly those keys in header. Do not submit unknown keys.",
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
                continue
    if context.submitted is None:
        raise ValueError(context.last_submission_error or "paper_index_builder_did_not_submit")
    return context.submitted
