from __future__ import annotations

from typing import Any, Literal

from .registry import (
    AgentToolContext,
    AgentToolDefinition,
    AgentToolRegistry,
    CurrentPaperOverviewInput,
    CurrentPaperSectionInput,
    ArxivSearchInput,
    PaperReadInput,
    PaperSectionReadInput,
    WorkspacePaperReadInput,
    WorkspacePaperSectionReadInput,
    LocalPaperSearchInput,
    SkillLoadInput,
)
from .paper import (
    _read_abstract,
    _read_paper_index,
    _list_paper_sections,
    _list_workspace_paper_sections,
    _read_paper_section,
    _read_workspace_paper_section,
)
from .current_paper import _get_current_paper_overview, _read_current_paper_section
from .arxiv import _arxiv_search
from .local_search import _search_papers_from_local
from .skills import _load_skill


def build_agent_tool_registry(
    context: AgentToolContext,
    *,
    profile: Literal["normal", "deep_research"],
) -> AgentToolRegistry:
    registry = AgentToolRegistry(context)
    definitions: list[AgentToolDefinition[Any]] = []
    if context.paper_id is not None:
        definitions.extend(
            [
                AgentToolDefinition(
                    "get_current_paper_overview",
                    "Read metadata, abstract, and the section catalog for the one paper bound to this Paper Chat.",
                    CurrentPaperOverviewInput,
                    _get_current_paper_overview,
                ),
                AgentToolDefinition(
                    "read_current_paper_section",
                    "Read one complete parsed section from the paper bound to this Paper Chat. Use only section IDs returned by get_current_paper_overview.",
                    CurrentPaperSectionInput,
                    _read_current_paper_section,
                ),
            ]
        )
        for definition in definitions:
            registry.register(definition)
        return registry
    if context.workspace_id is not None:
        definitions.append(
            AgentToolDefinition(
                "search_papers_from_local",
                "Search local papers that are not already in this Workspace. "
                "The server ranks only candidates with completed global L1 overviews.",
                LocalPaperSearchInput,
                _search_papers_from_local,
            )
        )
        definitions.append(
            AgentToolDefinition(
                "list_paper_sections",
                "L3 navigation: List section IDs and titles for a Workspace paper. "
                "Use this only when the relevant section is not already identified "
                "by the injected L2 context or the user.",
                WorkspacePaperReadInput,
                _list_workspace_paper_sections,
            )
        )
        definitions.append(
            AgentToolDefinition(
                "read_paper_section",
                "L3: Read one complete original Markdown section for a Workspace paper. "
                "The verified Workspace L2 context is already present in the system context; "
                "use this only to verify, expand, or display original text.",
                WorkspacePaperSectionReadInput,
                _read_workspace_paper_section,
            )
        )
        for definition in definitions:
            registry.register(definition)
        return registry
    if profile == "deep_research":
        definitions.append(
            AgentToolDefinition(
                "search_paper_from_arxiv",
                "Search arXiv for papers without changing current Workspace membership.",
                ArxivSearchInput,
                _arxiv_search,
            )
        )
    if profile == "deep_research":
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
                    "After L2, list section IDs and titles for a parsed paper. This tool never returns section text.",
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
