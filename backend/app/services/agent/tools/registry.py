from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ....models import PaperCandidate


class AgentToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspaceSearchInput(AgentToolInput):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)


class ArxivSearchInput(AgentToolInput):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)


class LocalPaperSearchInput(AgentToolInput):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)


class PaperReadInput(AgentToolInput):
    paper_ref: str = Field(min_length=3, max_length=160)


class PaperSectionReadInput(PaperReadInput):
    section_id: str = Field(min_length=1, max_length=160)


class CurrentPaperOverviewInput(AgentToolInput):
    pass


class CurrentPaperSectionInput(AgentToolInput):
    section_id: str = Field(min_length=1, max_length=160)


class WorkspacePaperSectionReadInput(AgentToolInput):
    paper_id: int = Field(ge=1)
    section_id: str = Field(min_length=1, max_length=160)


class WorkspacePaperReadInput(AgentToolInput):
    paper_id: int = Field(ge=1)


class WorkspaceIndexReadInput(AgentToolInput):
    query: str = Field(default="", max_length=500)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=8, ge=1, le=20)


class SkillLoadInput(AgentToolInput):
    name: str = Field(min_length=1, max_length=80)


@dataclass(slots=True)
class AgentToolContext:
    session_id: str
    user_id: int
    workspace_id: str | None = None
    paper_id: int | None = None
    arxiv_candidates: dict[str, PaperCandidate] = field(default_factory=dict)
    loaded_skills: set[str] = field(default_factory=set)
    loaded_workspace_index: bool = False
    loaded_paper_indexes: set[int] = field(default_factory=set)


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
        import re

        definition = self._definitions.get(name)
        if definition is None:
            return {
                "error": "unknown_tool",
                "details": [{"path": "", "message": "The requested tool is unavailable.", "type": "unknown_tool"}],
            }
        try:
            payload = definition.input_model.model_validate(arguments)
        except ValidationError as exc:
            details: list[dict[str, Any]] = []
            for error in exc.errors(include_url=False)[:8]:
                detail: dict[str, Any] = {
                    "path": ".".join(str(part) for part in error.get("loc", ())),
                    "message": str(error.get("msg") or "Invalid value"),
                    "type": str(error.get("type") or "validation_error"),
                }
                context = error.get("ctx")
                if isinstance(context, dict):
                    safe_context = {
                        key: value
                        for key, value in context.items()
                        if key in {"min_length", "max_length", "ge", "le"}
                        and isinstance(value, int | float | str)
                    }
                    if safe_context:
                        detail["context"] = safe_context
                details.append(detail)
            return {"error": "tool_input_invalid", "details": details}
        try:
            return definition.handler(self.context, payload)
        except ValueError as exc:
            code = str(exc)
            if not re.fullmatch(r"[a-z][a-z0-9_]{2,80}", code):
                code = "tool_execution_failed"
            return {
                "error": code,
                "details": [{"path": "", "message": str(exc)[:500], "type": "business_rule"}],
            }
        except Exception as exc:
            return {
                "error": "tool_execution_failed",
                "details": [
                    {
                        "path": "",
                        "message": f"{type(exc).__name__}: tool execution failed",
                        "type": "unexpected_error",
                    }
                ],
            }
