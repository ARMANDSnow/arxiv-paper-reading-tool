from __future__ import annotations

from typing import Any, Literal

from .registry import (
    AgentToolContext,
    AgentToolDefinition,
    AgentToolRegistry,
    WorkspaceSearchInput,
    ArxivSearchInput,
    PaperReadInput,
    PaperSectionReadInput,
    WorkspaceIndexReadInput,
    SkillLoadInput,
)
from .workspace import _workspace_search, _read_workspace_index
from .paper import _read_abstract, _read_paper_index, _list_paper_sections, _read_paper_section
from .arxiv import _arxiv_search
from .skills import _load_skill


def build_agent_tool_registry(
    context: AgentToolContext,
    *,
    profile: Literal["normal", "deep_research"],
) -> AgentToolRegistry:
    registry = AgentToolRegistry(context)
    definitions: list[AgentToolDefinition[Any]] = []
    if context.workspace_id is not None and context.paper_id is not None:
        definitions.append(
            AgentToolDefinition(
                "search_paper_from_workspace",
                "Search only papers in the Workspace bound to this conversation. Never searches the global local catalog.",
                WorkspaceSearchInput,
                _workspace_search,
            )
        )
    if context.workspace_id is not None:
        definitions.append(
            AgentToolDefinition(
                "read_workspace_index",
                "L1: Read the verified Workspace Context Index. Use this before selecting a Workspace paper for detailed questions.",
                WorkspaceIndexReadInput,
                _read_workspace_index,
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
                    "read_paper_index",
                    "L2: Read one paper's verified *.index.md entry before opening original sections.",
                    PaperReadInput,
                    _read_paper_index,
                ),
                AgentToolDefinition(
                    "read_abstract",
                    "Read metadata and abstract for a paper_ref returned by a paper search.",
                    PaperReadInput,
                    _read_abstract,
                ),
                AgentToolDefinition(
                    "list_paper_sections",
                    "After L2, list only explicit section IDs for a parsed paper. This tool never returns section text.",
                    PaperReadInput,
                    _list_paper_sections,
                ),
                AgentToolDefinition(
                    "read_paper_section",
                    "L3: Read one complete original Markdown section by paper_ref and section_id. Use after L2 identifies a relevant section.",
                    PaperSectionReadInput,
                    _read_paper_section,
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
