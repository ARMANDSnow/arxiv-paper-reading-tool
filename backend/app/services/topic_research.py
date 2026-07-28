from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from ..db.connection import connect
from ..research_workflow import topic_downstream_step_keys
from ..repositories.workspaces import workspace_context
from ..repositories.research_data import (
    assert_safe_research_payload,
    authorize_budget_item,
    begin_model_call,
    complete_model_call,
    create_artifact,
    find_artifact_checkpoint,
    list_artifacts,
    list_run_papers,
    settle_budget_call,
    upsert_run_paper,
    wait_for_evidence_coverage,
)
from ..repositories.research_citations import (
    create_citation_registry,
    list_citations,
    list_current_evidence,
)
from .research_components import (
    ResearchBriefGenerator,
    CitationValidationService,
    ComparisonMatrixGenerator,
    PaperBriefExtractor,
    LLMStructuredResearchModel,
    EvidenceQueryBuilder,
    ResearchReportGenerator,
    CandidatePaperScreener,
    SearchQueryPlanner,
    ResearchSynthesisGenerator,
    StructuredResearchModel,
)
from .research_contracts import (
    CandidatePaper,
    CandidatePapersArtifact,
    CitationRegistry,
    CitationRegistryEntry,
    CitationValidationResult,
    ComparisonMatrix,
    ExtractionResult,
    PaperBrief,
    ResearchBrief,
    ResearchReport,
    ResearchStepError,
    ScreeningResult,
    SearchQueries,
    SynthesisClaims,
    SynthesisPlan,
    StrictResearchModel,
    ToolCallSummary,
)
from .research_tools import (
    ArxivSearchOutput,
    FetchDocumentOutput,
    ImportPapersOutput,
    LocalSearchOutput,
    OpenSectionEvidenceOutput,
    ParseDocumentOutput,
    SectionCatalogOutput,
    ToolContext,
    ToolRegistry,
    build_research_tool_registry,
)


ModelT = TypeVar("ModelT", bound=StrictResearchModel)

StepHandler = Callable[[dict[str, Any], ToolContext], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class TopicAgentObservation:
    workspace_paper_count: int
    artifact_counts: dict[str, int]
    paper_stage_counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class TopicAgentPlan:
    requested_step_key: str
    selected_step_key: str
    selected_capability: str
    reasoning: str
    planned_sequence: tuple[str, ...]
    available_capabilities: tuple[str, ...] = ()
    planned_tool_calls: tuple[str, ...] = ()
    execution_mode: str = "execute"
    short_circuit_result: dict[str, Any] | None = None


def _valid_arxiv_categories(categories: list[str]) -> list[str]:
    return [
        category.strip()
        for category in categories
        if re.fullmatch(r"[a-z]+(?:-[a-z]+)?\.[A-Za-z][A-Za-z.-]*", category.strip())
    ]


class TopicResearchPipeline:
    def __init__(
        self,
        *,
        model: StructuredResearchModel | None = None,
        tools: ToolRegistry | None = None,
    ) -> None:
        structured_model = model or LLMStructuredResearchModel()
        self.brief_generator = ResearchBriefGenerator(structured_model)
        self.search_planner = SearchQueryPlanner(structured_model)
        self.paper_screener = CandidatePaperScreener(structured_model)
        self.evidence_query_builder = EvidenceQueryBuilder()
        self.brief_extractor = PaperBriefExtractor(structured_model)
        self.synthesis_generator = ResearchSynthesisGenerator(structured_model)
        self.comparison_generator = ComparisonMatrixGenerator(structured_model)
        self.citation_validator = CitationValidationService()
        self.report_generator = ResearchReportGenerator(structured_model)
        self.tools = tools or build_research_tool_registry()

    def _agent_handlers(self) -> dict[str, tuple[str, dict[str, StepHandler]]]:
        return {
            "research_manager": (
                "research_agent",
                {
                    "brief": self._brief,
                    "query_planning": self._query_planning,
                },
            ),
            "paper_collection_agent": (
                "collection_agent",
                {
                    "local_search": self._local_search,
                    "arxiv_search": self._arxiv_search,
                    "dedup_import": self._dedup_import,
                    "screening": self._screening,
                    "fulltext_acquisition": self._fulltext,
                    "reading": self._reading,
                    "extraction": self._extraction,
                    "finalize_dataset": self._finalize,
                },
            ),
            "synthesis_agent": (
                "synthesis_agent",
                {
                    "synthesis_planning": self._synthesis_planning,
                    "comparison_matrix": self._comparison_matrix,
                    "cross_paper_claims": self._cross_paper_claims,
                    "citation_registry": self._citation_registry,
                    "citation_verification": self._citation_verification,
                    "report_generation": self._report_generation,
                    "finalize_cited_report": self._finalize_cited_report,
                },
            ),
        }

    @staticmethod
    def _agent_capability_catalog(agent_tag: str) -> dict[str, tuple[str, tuple[str, ...]]]:
        if agent_tag == "research_agent":
            return {
                "brief": ("build_research_brief", ("llm.build_brief",)),
                "query_planning": ("plan_search_queries", ("llm.plan_queries",)),
            }
        if agent_tag == "collection_agent":
            return {
                "local_search": ("search_workspace_library", ("tool.local_paper_search",)),
                "arxiv_search": ("search_external_arxiv", ("tool.arxiv_search",)),
                "dedup_import": ("merge_and_import_candidates", ("tool.deduplicated_import",)),
                "screening": ("screen_candidate_papers", ("llm.screen_candidates",)),
                "fulltext_acquisition": ("acquire_fulltext", ("tool.fetch_document", "tool.parse_document")),
                "reading": ("read_supporting_evidence", ("tool.list_paper_sections", "tool.open_section_evidence")),
                "extraction": ("extract_paper_briefs", ("llm.extract_paper_brief",)),
                "finalize_dataset": ("finalize_research_dataset", ()),
            }
        return {
            "synthesis_planning": ("plan_synthesis", ("llm.plan_synthesis",)),
            "comparison_matrix": ("build_comparison_matrix", ("llm.build_comparison_matrix",)),
            "cross_paper_claims": ("generate_cross_paper_claims", ("llm.generate_claims",)),
            "citation_registry": ("register_citations", ("db.create_citation_registry",)),
            "citation_verification": ("verify_citations", ("service.verify_citations",)),
            "report_generation": ("generate_report", ("llm.generate_report",)),
            "finalize_cited_report": ("finalize_report", ()),
        }

    @staticmethod
    def _next_agent_step(step_key: str, handlers: dict[str, StepHandler]) -> str | None:
        ordered = list(handlers.keys())
        try:
            index = ordered.index(step_key)
        except ValueError:
            return None
        return ordered[index + 1] if index + 1 < len(ordered) else None

    @staticmethod
    def _agent_step_summary(
        *,
        agent_tag: str,
        step_key: str,
        handlers: dict[str, StepHandler],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        enriched = dict(result)
        enriched.setdefault("agent_route", agent_tag)
        enriched.setdefault("agent_step_key", step_key)
        enriched.setdefault("available_steps", list(handlers.keys()))
        next_step = TopicResearchPipeline._next_agent_step(step_key, handlers)
        if next_step is not None:
            enriched.setdefault("next_suggested_step", next_step)
        if enriched.get("skip_step_keys"):
            enriched.setdefault("agent_next_action", "skip_downstream")
        elif next_step is not None:
            enriched.setdefault("agent_next_action", f"continue_to:{next_step}")
        else:
            enriched.setdefault("agent_next_action", "agent_complete")
        return enriched

    @staticmethod
    def _observe_agent_state(context: ToolContext) -> TopicAgentObservation:
        with connect() as conn:
            artifacts = list_artifacts(conn, context.run_id, context.user_id)
            papers = list_run_papers(conn, context.run_id, context.user_id)
        artifact_counts: dict[str, int] = {}
        for artifact in artifacts:
            artifact_type = str(artifact.get("artifact_type") or "")
            artifact_counts[artifact_type] = artifact_counts.get(artifact_type, 0) + 1
        paper_stage_counts: dict[str, int] = {}
        for paper in papers:
            stage = str(paper.get("stage") or "")
            paper_stage_counts[stage] = paper_stage_counts.get(stage, 0) + 1
        return TopicAgentObservation(
            workspace_paper_count=len(context.workspace_paper_ids or ()),
            artifact_counts=artifact_counts,
            paper_stage_counts=paper_stage_counts,
        )

    @staticmethod
    def _plan_agent_step(
        *,
        agent_tag: str,
        requested_step_key: str,
        handlers: dict[str, StepHandler],
        observation: TopicAgentObservation,
    ) -> TopicAgentPlan:
        available = list(handlers.keys())
        capability_catalog = TopicResearchPipeline._agent_capability_catalog(agent_tag)
        reasoning = "Follow the requested workflow step."
        short_circuit_result: dict[str, Any] | None = None
        selected_step_key = requested_step_key
        selected_capability = capability_catalog.get(requested_step_key, (requested_step_key, ()))[0]
        planned_tool_calls = capability_catalog.get(requested_step_key, ("", ()))[1]
        if agent_tag == "research_agent":
            has_brief = observation.artifact_counts.get("research_brief", 0) > 0
            has_queries = observation.artifact_counts.get("search_queries", 0) > 0
            if requested_step_key == "query_planning" and not has_brief:
                selected_step_key = "brief"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "The requested query planning step is missing its brief prerequisite, so the agent reroutes to build the brief first."
            elif requested_step_key == "brief" and has_brief and not has_queries:
                selected_step_key = "query_planning"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "The brief already exists, so the agent advances to search planning instead of repeating the same capability."
            elif not has_brief:
                reasoning = "Research brief is missing, so the agent should establish the brief first."
            elif observation.artifact_counts.get("search_queries", 0) < 1:
                reasoning = "Search queries are missing, so the agent should plan retrieval next."
            else:
                reasoning = "Research framing artifacts already exist; continue with the requested manager step."
        elif agent_tag == "collection_agent":
            local_candidates = observation.artifact_counts.get("candidate_papers", 0)
            selected_papers = sum(
                observation.paper_stage_counts.get(stage, 0)
                for stage in ("selected", "fulltext_ready", "read", "extracted")
            )
            fulltext_ready = sum(
                observation.paper_stage_counts.get(stage, 0)
                for stage in ("fulltext_ready", "read", "extracted")
            )
            read_papers = sum(
                observation.paper_stage_counts.get(stage, 0)
                for stage in ("read", "extracted")
            )
            extracted = observation.artifact_counts.get("paper_brief", 0)
            if requested_step_key == "arxiv_search" and local_candidates < 1:
                selected_step_key = "local_search"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "The agent reroutes external search to workspace search first, because no local candidate artifact exists yet."
            elif requested_step_key == "arxiv_search" and local_candidates > 0:
                reasoning = "Local candidates already exist; external search becomes optional and the agent can short-circuit this step."
                selected_capability = "skip_optional_external_search"
                planned_tool_calls = ()
                short_circuit_result = {
                    "candidate_count": 0,
                    "degraded": True,
                    "continued_with_local_candidates": True,
                    "warnings": ["Local candidates already exist, so the agent skipped optional arXiv expansion for this run."],
                    "agent_decision": "skip_optional_arxiv_search",
                    "skip_step_keys": ["arxiv_search"],
                }
            elif requested_step_key == "dedup_import" and local_candidates < 1:
                selected_step_key = "local_search"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Import cannot proceed without candidates, so the agent reroutes to local search to gather candidates first."
            elif requested_step_key == "screening" and local_candidates < 1:
                selected_step_key = "local_search"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Screening has no candidates yet, so the agent reroutes to workspace search first."
            elif requested_step_key in {"fulltext_acquisition", "reading", "extraction", "finalize_dataset"} and selected_papers < 1:
                reasoning = "No screened papers are selected, so the collection agent should be ready to stop downstream work."
                selected_capability = "stop_without_selected_papers"
                planned_tool_calls = ()
                short_circuit_result = {
                    "skip_step_keys": topic_downstream_step_keys("screening"),
                    "warnings": ["No selected papers are available, so downstream full-text and reading work was skipped."],
                    "agent_decision": "stop_without_selected_papers",
                }
            elif requested_step_key in {"reading", "extraction", "finalize_dataset"} and fulltext_ready < 1 and selected_papers > 0:
                selected_step_key = "fulltext_acquisition"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Reading cannot proceed without full text, so the agent reroutes to acquire full text first."
            elif requested_step_key in {"extraction", "finalize_dataset"} and read_papers < 1 and fulltext_ready > 0:
                selected_step_key = "reading"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Extraction needs read-stage evidence, so the agent reroutes to reading first."
            elif requested_step_key == "finalize_dataset" and extracted < 1 and read_papers > 0:
                selected_step_key = "extraction"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Dataset finalization needs paper briefs, so the agent reroutes to extraction first."
            elif requested_step_key == "finalize_dataset" and extracted < 1:
                reasoning = "No paper briefs exist yet, so dataset finalization may become a no-op."
                selected_capability = "stop_without_extractions"
                planned_tool_calls = ()
                short_circuit_result = {
                    "skip_step_keys": topic_downstream_step_keys("extraction"),
                    "warnings": ["No paper briefs were extracted, so dataset finalization was skipped."],
                    "agent_decision": "stop_without_extractions",
                }
            else:
                reasoning = "Collection evidence is available; continue with the requested retrieval or reading step."
        elif agent_tag == "synthesis_agent":
            extracted = observation.artifact_counts.get("paper_brief", 0)
            has_plan = observation.artifact_counts.get("synthesis_plan", 0) > 0
            has_matrix = observation.artifact_counts.get("comparison_matrix", 0) > 0
            has_claims = observation.artifact_counts.get("synthesis_claims", 0) > 0
            has_registry = observation.artifact_counts.get("citation_registry", 0) > 0
            has_validation = observation.artifact_counts.get("citation_validation_result", 0) > 0
            reports = observation.artifact_counts.get("research_report", 0)
            if extracted < 1:
                reasoning = "No extracted paper briefs are available, so synthesis should expect an early stop."
                selected_capability = "stop_without_paper_briefs"
                planned_tool_calls = ()
                short_circuit_result = {
                    "skip_step_keys": topic_downstream_step_keys("synthesis_planning"),
                    "warnings": ["No extracted paper briefs are available, so synthesis and report generation were skipped."],
                    "agent_decision": "stop_without_paper_briefs",
                }
            elif requested_step_key in {"comparison_matrix", "cross_paper_claims", "citation_registry", "citation_verification", "report_generation", "finalize_cited_report"} and not has_plan:
                selected_step_key = "synthesis_planning"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Synthesis planning is missing, so the agent reroutes to build the synthesis plan first."
            elif requested_step_key in {"cross_paper_claims", "citation_registry", "citation_verification", "report_generation", "finalize_cited_report"} and not has_matrix:
                selected_step_key = "comparison_matrix"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "The comparison matrix is missing, so the agent reroutes to construct it before higher-level synthesis."
            elif requested_step_key in {"citation_registry", "citation_verification", "report_generation", "finalize_cited_report"} and not has_claims:
                selected_step_key = "cross_paper_claims"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Cross-paper claims are missing, so the agent reroutes to generate them before citation work."
            elif requested_step_key in {"citation_verification", "report_generation", "finalize_cited_report"} and not has_registry:
                selected_step_key = "citation_registry"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Citation registry is missing, so the agent reroutes to register citations first."
            elif requested_step_key in {"report_generation", "finalize_cited_report"} and not has_validation:
                selected_step_key = "citation_verification"
                selected_capability, planned_tool_calls = capability_catalog[selected_step_key]
                reasoning = "Citation validation is missing, so the agent reroutes to verify citations before report generation."
            elif requested_step_key == "report_generation" and reports > 0:
                reasoning = "A report artifact already exists; regenerate only if the latest citation state requires it."
            else:
                reasoning = "Synthesis artifacts are available; continue with the requested synthesis step."
        try:
            index = available.index(selected_step_key)
        except ValueError:
            index = 0
        planned_sequence = tuple(available[index:])
        return TopicAgentPlan(
            requested_step_key=requested_step_key,
            selected_step_key=selected_step_key,
            selected_capability=selected_capability,
            reasoning=reasoning,
            planned_sequence=planned_sequence,
            available_capabilities=tuple(item[0] for item in capability_catalog.values()),
            planned_tool_calls=tuple(planned_tool_calls),
            execution_mode="short_circuit" if short_circuit_result is not None else ("reroute_execute" if selected_step_key != requested_step_key else "execute"),
            short_circuit_result=short_circuit_result,
        )

    def handle(self, step: dict[str, Any]) -> dict[str, Any]:
        if not str(step.get("step_type", "")).startswith("topic."):
            raise ResearchStepError("unknown_topic_step", "未知的主题调研步骤。")
        workspace_id: str | None = None
        workspace_paper_ids: set[int] | None = None
        with connect() as conn:
            run = conn.execute(
                """
                SELECT r.*, t.workspace_id
                FROM research_runs r
                LEFT JOIN chat_threads t ON t.id = r.thread_id
                WHERE r.id = ? AND r.mode = 'topic'
                """,
                (str(step["run_id"]),),
            ).fetchone()
            if run is not None and run["workspace_id"] is not None:
                workspace_id = str(run["workspace_id"])
                scoped = workspace_context(conn, workspace_id, int(run["user_id"]))
                workspace_paper_ids = {
                    int(item["paper_id"])
                    for item in scoped.get("items", [])
                    if item.get("paper_id") is not None
                }
        if run is None:
            raise ResearchStepError("topic_run_not_found", "主题调研任务不存在或模式不匹配。")
        context = ToolContext(
            run_id=str(step["run_id"]),
            step_id=str(step["id"]),
            user_id=int(run["user_id"]),
            worker_id=str(step["lease_owner"]),
            lease_generation=int(step["lease_generation"]),
            workspace_id=workspace_id,
            workspace_paper_ids=workspace_paper_ids,
        )
        return self._dispatch_agent_step(step, context)

    def _dispatch_agent_step(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        agent_name = str(step.get("agent_name") or "")
        step_key = str(step["step_key"])
        agent_entry = self._agent_handlers().get(agent_name)
        if agent_entry is None:
            for fallback_entry in self._agent_handlers().values():
                if step_key in fallback_entry[1]:
                    agent_entry = fallback_entry
                    break
        if agent_entry is None or step_key not in agent_entry[1]:
            raise ResearchStepError("unknown_topic_step", "未知的主题调研步骤。")
        agent_tag, handlers = agent_entry
        before = self._observe_agent_state(context)
        plan = self._plan_agent_step(
            agent_tag=agent_tag,
            requested_step_key=step_key,
            handlers=handlers,
            observation=before,
        )
        if plan.execution_mode == "short_circuit":
            result = dict(plan.short_circuit_result or {})
        else:
            result = handlers[plan.selected_step_key](step, context)
        after = self._observe_agent_state(context)
        loop_trace = [
            {
                "phase": "observe",
                "workspace_paper_count": before.workspace_paper_count,
                "artifact_counts": before.artifact_counts,
                "paper_stage_counts": before.paper_stage_counts,
            },
            {
                "phase": "plan",
                "requested_step_key": plan.requested_step_key,
                "selected_step_key": plan.selected_step_key,
                "selected_capability": plan.selected_capability,
                "reasoning": plan.reasoning,
                "planned_sequence": list(plan.planned_sequence),
                "available_capabilities": list(plan.available_capabilities),
                "planned_tool_calls": list(plan.planned_tool_calls),
                "execution_mode": plan.execution_mode,
            },
            {
                "phase": "reflect",
                "workspace_paper_count": after.workspace_paper_count,
                "artifact_counts": after.artifact_counts,
                "paper_stage_counts": after.paper_stage_counts,
            },
        ]
        result.setdefault("requested_step_key", plan.requested_step_key)
        result.setdefault("selected_step_key", plan.selected_step_key)
        result.setdefault("selected_capability", plan.selected_capability)
        result.setdefault("agent_reasoning", plan.reasoning)
        result.setdefault("planned_sequence", list(plan.planned_sequence))
        result.setdefault("available_capabilities", list(plan.available_capabilities))
        result.setdefault("planned_tool_calls", list(plan.planned_tool_calls))
        result.setdefault("execution_mode", plan.execution_mode)
        if plan.execution_mode == "reroute_execute":
            result.setdefault("agent_decision", f"reroute_to:{plan.selected_step_key}")
        result.setdefault("agent_loop_trace", loop_trace)
        return self._agent_step_summary(
            agent_tag=agent_tag,
            step_key=plan.selected_step_key,
            handlers=handlers,
            result=result,
        )

    def _model_call(
        self,
        context: ToolContext,
        operation_key: str,
        model_type: type[ModelT],
        input_payload: dict[str, Any],
        callback: Callable[[], ModelT],
    ) -> ModelT:
        with connect() as conn:
            start_status, stored = begin_model_call(
                conn,
                run_id=context.run_id,
                step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                idempotency_key=operation_key,
                model_name=model_type.__name__,
                input_payload=input_payload,
            )
        if start_status == "completed":
            return model_type.model_validate(stored)
        if start_status == "waiting":
            from .research_contracts import ResearchWaitingInput

            raise ResearchWaitingInput("model budget requires input")
        succeeded = False
        result: ModelT | None = None
        try:
            result = callback()
            safe_result = result.model_dump(mode="json")
            assert_safe_research_payload(safe_result)
            succeeded = True
            with connect() as conn:
                complete_model_call(
                    conn, run_id=context.run_id, step_id=context.step_id,
                    worker_id=context.worker_id, lease_generation=context.lease_generation,
                    idempotency_key=operation_key, result=safe_result, succeeded=True,
                )
            return result
        except Exception:
            with connect() as conn:
                complete_model_call(
                    conn, run_id=context.run_id, step_id=context.step_id,
                    worker_id=context.worker_id, lease_generation=context.lease_generation,
                    idempotency_key=operation_key, result=None, succeeded=False,
                )
            raise
        finally:
            with connect() as conn:
                settle_budget_call(
                    conn,
                    run_id=context.run_id,
                    step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    succeeded=succeeded,
                )

    @staticmethod
    def _checkpoint(step: dict[str, Any], key: str) -> dict[str, Any] | None:
        with connect() as conn:
            return find_artifact_checkpoint(
                conn,
                run_id=str(step["run_id"]),
                source_step_id=str(step["id"]),
                idempotency_key=key,
            )

    @staticmethod
    def _latest_artifact(run_id: str, user_id: int, artifact_type: str) -> dict[str, Any]:
        with connect() as conn:
            artifacts = list_artifacts(conn, run_id, user_id, artifact_type=artifact_type)
        current = next((artifact for artifact in artifacts if artifact.get("is_current")), None)
        if current is None:
            current = next((artifact for artifact in artifacts if artifact.get("status") == "completed"), None)
        if current is None:
            raise ResearchStepError("artifact_dependency_missing", "上游结构化产物不存在。")
        return current

    @staticmethod
    def _tool_summaries(items: list[ToolCallSummary]) -> list[dict[str, Any]]:
        return [item.model_dump(mode="json") for item in items]

    @staticmethod
    def _candidate_count(artifacts: list[dict[str, Any]]) -> int:
        return sum(len(artifact.get("content", {}).get("items", [])) for artifact in artifacts)

    def _brief(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:research_brief:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        goal = str(step.get("input", {}).get("goal", "")).strip()
        brief = self._model_call(context, key, ResearchBrief, {"goal": goal}, lambda: self.brief_generator.build_brief(goal))
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="research_brief",
                content=brief.model_dump(mode="json"),
                idempotency_key=key,
            )
        return {"artifact_id": artifact["id"], "topic": brief.topic, "schema_version": 1}

    def _query_planning(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:search_queries:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        brief = ResearchBrief.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "research_brief")["content"]
        )
        queries = self._model_call(context, key, SearchQueries, brief.model_dump(mode="json"), lambda: self.search_planner.plan_queries(brief))
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="search_queries",
                content=queries.model_dump(mode="json"),
                idempotency_key=key,
            )
        return {"artifact_id": artifact["id"], "query_count": len(queries.queries), "schema_version": 1}

    def _local_search(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:local_candidates:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "candidate_count": len(checkpoint["content"]["items"]), "reused_checkpoint": True}
        plan = SearchQueries.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "search_queries")["content"]
        )
        output, summary = self.tools.invoke(
            "local_paper_search",
            {
                "query": plan.queries[0],
                "category": (_valid_arxiv_categories(plan.categories) or [""])[0],
                "limit": 20,
            },
            context,
        )
        local = LocalSearchOutput.model_validate(output)
        candidates = CandidatePapersArtifact(
            items=[
                CandidatePaper(
                    paper_id=item.paper_id,
                    source=item.source,
                    source_id=item.source_id,
                    title=item.title,
                    authors=item.authors,
                    abstract=item.abstract,
                    categories=[item.primary_category],
                    primary_category=item.primary_category,
                    published_at=item.published_at,
                )
                for item in local.items
            ]
        )
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="candidate_papers",
                content=candidates.model_dump(mode="json"),
                idempotency_key=key,
            )
        skip_step_keys: list[str] = []
        warnings: list[str] = []
        if local.count >= 12:
            skip_step_keys.append("arxiv_search")
            warnings.append("本地候选已覆盖当前研究预算，代理跳过 arXiv 扩展检索以减少非必要失败。")
        return {
            "artifact_id": artifact["id"],
            "candidate_count": local.count,
            "tool_calls": self._tool_summaries([summary]),
            "skip_step_keys": skip_step_keys,
            "warnings": warnings,
            "agent_decision": "prefer_local_candidates" if skip_step_keys else "continue_with_external_search",
        }

    def _arxiv_search(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:arxiv_candidates:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "candidate_count": len(checkpoint["content"]["items"]), "reused_checkpoint": True}
        plan = SearchQueries.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "search_queries")["content"]
        )
        try:
            output, summary = self.tools.invoke(
                "arxiv_search",
                {
                    "queries": plan.queries,
                    "categories": _valid_arxiv_categories(plan.categories),
                    "max_results": 30,
                },
                context,
            )
        except ResearchStepError as exc:
            with connect() as conn:
                local_artifacts = list_artifacts(conn, context.run_id, context.user_id, artifact_type="candidate_papers")
            local_count = self._candidate_count(local_artifacts)
            if local_count < 1:
                raise
            warning = "arXiv 检索失败，已降级为仅使用当前工作区的本地候选继续调研。"
            summary = ToolCallSummary(
                tool="arxiv_search",
                status="degraded",
                attempt=max(1, int(step.get("attempt_count", 1))),
                summary=warning,
                duration_ms=0,
                error_code=exc.code,
            )
            return {
                "candidate_count": 0,
                "degraded": True,
                "continued_with_local_candidates": True,
                "warnings": [warning],
                "tool_calls": self._tool_summaries([summary]),
            }
        arxiv = ArxivSearchOutput.model_validate(output)
        content = CandidatePapersArtifact(items=arxiv.items)
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="candidate_papers",
                content=content.model_dump(mode="json"),
                idempotency_key=key,
            )
        return {"artifact_id": artifact["id"], "candidate_count": arxiv.count, "tool_calls": self._tool_summaries([summary])}

    def _dedup_import(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:imported_candidates:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "candidate_count": len(checkpoint["content"]["items"]), "reused_checkpoint": True}
        with connect() as conn:
            artifacts = list_artifacts(conn, context.run_id, context.user_id, artifact_type="candidate_papers")
        candidates: dict[tuple[str, str], CandidatePaper] = {}
        for artifact in reversed(artifacts):
            for raw in artifact["content"].get("items", []):
                item = CandidatePaper.model_validate(raw)
                candidates[(item.source, item.source_id)] = item
        bounded = list(candidates.values())[:50]
        if not bounded:
            warning = "当前工作区没有可导入的候选论文，代理结束后续深度调研步骤。"
            return {
                "candidate_count": 0,
                "imported_count": 0,
                "reused_count": 0,
                "skip_step_keys": topic_downstream_step_keys("dedup_import"),
                "warnings": [warning],
                "agent_decision": "stop_after_empty_candidates",
            }
        output, summary = self.tools.invoke(
            "deduplicated_import",
            {"items": [item.model_dump(mode="json") for item in bounded]},
            context,
        )
        imported = ImportPapersOutput.model_validate(output)
        identities = {(item.source, item.source_id): item.paper_id for item in imported.items}
        resolved = [item.model_copy(update={"paper_id": identities[(item.source, item.source_id)]}) for item in bounded]
        content = CandidatePapersArtifact(items=resolved)
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="candidate_papers",
                content=content.model_dump(mode="json"),
                idempotency_key=key,
            )
        return {
            "artifact_id": artifact["id"],
            "candidate_count": len(resolved),
            "imported_count": imported.imported_count,
            "reused_count": imported.reused_count,
            "tool_calls": self._tool_summaries([summary]),
        }

    def _screening(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = "topic:screening_result:v1"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            result = ScreeningResult.model_validate(checkpoint["content"])
            return {"artifact_id": checkpoint["id"], "selected_count": sum(item.selected for item in result.items), "reused_checkpoint": True}
        brief = ResearchBrief.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "research_brief")["content"]
        )
        candidates = CandidatePapersArtifact.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "candidate_papers")["content"]
        ).items
        screening_input = {"brief": brief.model_dump(mode="json"), "candidates": [item.model_dump(mode="json") for item in candidates]}
        result = self._model_call(context, key, ScreeningResult, screening_input, lambda: self.paper_screener.screen(brief, candidates))
        assert_safe_research_payload(result.model_dump(mode="json"))
        selected = sorted((item for item in result.items if item.selected), key=lambda item: item.score, reverse=True)
        ranks = {item.paper_id: index + 1 for index, item in enumerate(selected)}
        for item in result.items:
            with connect() as conn:
                upsert_run_paper(
                    conn,
                    run_id=context.run_id,
                    source_step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    paper_id=item.paper_id,
                    stage="selected" if item.selected else "excluded",
                    rank=ranks.get(item.paper_id),
                    score=item.score,
                    inclusion_reason=item.inclusion_reason,
                    exclusion_reason=item.exclusion_reason,
                )
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="screening_result",
                content=result.model_dump(mode="json"),
                idempotency_key=key,
            )
        if not selected:
            warning = "当前工作区候选论文均未通过筛选，代理结束后续深度调研步骤。"
            return {
                "artifact_id": artifact["id"],
                "selected_count": 0,
                "excluded_count": len(result.items),
                "skip_step_keys": topic_downstream_step_keys("screening"),
                "warnings": [warning],
                "agent_decision": "stop_after_screening",
            }
        return {"artifact_id": artifact["id"], "selected_count": len(selected), "excluded_count": len(result.items) - len(selected)}

    def _fulltext(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        papers = list_run_papers_for_context(context)
        summaries: list[ToolCallSummary] = []
        completed = 0
        reused = 0
        for paper in papers:
            if paper["stage"] not in {"selected", "fulltext_ready"}:
                continue
            if paper["stage"] == "fulltext_ready":
                completed += 1
                reused += 1
                continue
            with connect() as conn:
                allowed = authorize_budget_item(
                    conn,
                    run_id=context.run_id,
                    step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    kind="fulltext_papers",
                )
            if not allowed:
                from .research_contracts import ResearchWaitingInput

                raise ResearchWaitingInput("fulltext budget requires input")
            fetched_raw, fetched_summary = self.tools.invoke("fetch_document", {"paper_id": paper["paper_id"]}, context)
            parsed_raw, parsed_summary = self.tools.invoke("parse_document", {"paper_id": paper["paper_id"]}, context)
            fetched = FetchDocumentOutput.model_validate(fetched_raw)
            parsed = ParseDocumentOutput.model_validate(parsed_raw)
            if fetched.source_hash != parsed.source_hash:
                raise ResearchStepError("document_hash_changed", "PDF 在解析期间发生变化，未推进论文阶段。")
            with connect() as conn:
                upsert_run_paper(
                    conn,
                    run_id=context.run_id,
                    source_step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    paper_id=int(paper["paper_id"]),
                    stage="fulltext_ready",
                    source_hash=parsed.source_hash,
                )
            summaries.extend([fetched_summary, parsed_summary])
            completed += 1
            reused += int(fetched.reused and parsed.reused)
        if completed < 1:
            warning = "没有获得可用全文，代理跳过后续阅读、抽取与综合步骤。"
            return {
                "fulltext_ready_count": 0,
                "reused_count": reused,
                "tool_calls": self._tool_summaries(summaries),
                "skip_step_keys": topic_downstream_step_keys("fulltext_acquisition"),
                "warnings": [warning],
                "agent_decision": "stop_after_fulltext",
            }
        return {"fulltext_ready_count": completed, "reused_count": reused, "tool_calls": self._tool_summaries(summaries)}

    def _reading(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        brief = ResearchBrief.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "research_brief")["content"]
        )
        summaries: list[ToolCallSummary] = []
        read_count = 0
        for paper in list_run_papers_for_context(context):
            if paper["stage"] not in {"fulltext_ready", "read"}:
                continue
            catalog_raw, catalog_summary = self.tools.invoke(
                "list_paper_sections",
                {"paper_ids": [paper["paper_id"]], "limit_per_paper": 4},
                context,
            )
            catalog = SectionCatalogOutput.model_validate(catalog_raw)
            if not catalog.items:
                raise ResearchStepError("paper_evidence_missing", "已解析论文没有可读取的章节。")
            for item in catalog.items[:2]:
                opened_raw, opened_summary = self.tools.invoke(
                    "open_section_evidence",
                    {
                        "paper_id": item.paper_id,
                        "section_id": item.section_id,
                        "quote": item.preview,
                    },
                    context,
                )
                opened = OpenSectionEvidenceOutput.model_validate(opened_raw)
                summaries.append(opened_summary)
            read_count += 1
            with connect() as conn:
                upsert_run_paper(
                    conn,
                    run_id=context.run_id,
                    source_step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    paper_id=int(paper["paper_id"]),
                    stage="read",
                    source_hash=str(paper["source_hash"]),
                )
            summaries.append(catalog_summary)
        if read_count < 1:
            warning = "没有读到可追溯正文证据，代理结束后续阅读卡与综合步骤。"
            return {
                "read_count": 0,
                "tool_calls": self._tool_summaries(summaries),
                "skip_step_keys": topic_downstream_step_keys("reading"),
                "warnings": [warning],
                "agent_decision": "stop_after_reading",
            }
        return {"read_count": read_count, "tool_calls": self._tool_summaries(summaries)}

    def _extraction(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        brief = ResearchBrief.model_validate(
            self._latest_artifact(context.run_id, context.user_id, "research_brief")["content"]
        )
        summaries: list[ToolCallSummary] = []
        artifact_ids: list[str] = []
        extracted_ids: list[int] = []
        for row in list_run_papers_for_context(context):
            if row["stage"] not in {"read", "extracted"}:
                continue
            paper_id = int(row["paper_id"])
            source_hash = str(row["source_hash"])
            paper_key = f"{step['idempotency_key']}:paper_brief:{paper_id}:{source_hash}"
            checkpoint = self._checkpoint(step, paper_key)
            if checkpoint is not None:
                with connect() as conn:
                    upsert_run_paper(
                        conn,
                        run_id=context.run_id,
                        source_step_id=context.step_id,
                        worker_id=context.worker_id,
                        lease_generation=context.lease_generation,
                        paper_id=paper_id,
                        stage="extracted",
                        source_hash=source_hash,
                    )
                artifact_ids.append(str(checkpoint["id"]))
                extracted_ids.append(paper_id)
                continue
            catalog_raw, catalog_summary = self.tools.invoke(
                "list_paper_sections",
                {"paper_ids": [paper_id], "limit_per_paper": 6},
                context,
            )
            catalog = SectionCatalogOutput.model_validate(catalog_raw)
            opened_items: list[dict[str, Any]] = []
            for item in catalog.items[:3]:
                opened_raw, opened_summary = self.tools.invoke(
                    "open_section_evidence",
                    {
                        "paper_id": item.paper_id,
                        "section_id": item.section_id,
                        "quote": item.preview,
                    },
                    context,
                )
                opened = OpenSectionEvidenceOutput.model_validate(opened_raw)
                opened_items.append(opened.model_dump(mode="json"))
                summaries.append(opened_summary)
            if not opened_items:
                raise ResearchStepError("paper_evidence_missing", "Paper Brief 缺少可追溯正文证据。")
            candidate = candidate_from_run_paper(row)
            extraction_input = {"research_brief": brief.model_dump(mode="json"), "paper": candidate.model_dump(mode="json"), "source_hash": source_hash, "opened_evidence": opened_items}
            paper_brief = self._model_call(
                context,
                paper_key,
                PaperBrief,
                extraction_input,
                lambda: self.brief_extractor.extract(
                    brief=brief,
                    paper=candidate,
                    source_hash=source_hash,
                    evidence=opened_items,
                ),
            )
            with connect() as conn:
                artifact = create_artifact(
                    conn,
                    run_id=context.run_id,
                    source_step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    artifact_type="paper_brief",
                    content=paper_brief.model_dump(mode="json"),
                    idempotency_key=paper_key,
                    paper_id=paper_id,
                    source_hash=source_hash,
                )
            with connect() as conn:
                upsert_run_paper(
                    conn,
                    run_id=context.run_id,
                    source_step_id=context.step_id,
                    worker_id=context.worker_id,
                    lease_generation=context.lease_generation,
                    paper_id=paper_id,
                    stage="extracted",
                    source_hash=source_hash,
                )
            artifact_ids.append(str(artifact["id"]))
            extracted_ids.append(paper_id)
            summaries.append(catalog_summary)
        result = ExtractionResult(paper_brief_artifact_ids=artifact_ids, extracted_paper_ids=extracted_ids)
        result_key = f"{step['idempotency_key']}:extraction_result"
        with connect() as conn:
            artifact = create_artifact(
                conn,
                run_id=context.run_id,
                source_step_id=context.step_id,
                worker_id=context.worker_id,
                lease_generation=context.lease_generation,
                artifact_type="extraction_result",
                content=result.model_dump(mode="json"),
                idempotency_key=result_key,
            )
        if not extracted_ids:
            warning = "没有生成有效 Paper Brief，代理结束后续综合与成稿步骤。"
            return {
                "artifact_id": artifact["id"],
                "extracted_count": 0,
                "tool_calls": self._tool_summaries(summaries),
                "skip_step_keys": topic_downstream_step_keys("extraction"),
                "warnings": [warning],
                "agent_decision": "stop_after_extraction",
            }
        return {"artifact_id": artifact["id"], "extracted_count": len(extracted_ids), "tool_calls": self._tool_summaries(summaries)}

    def _finalize(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        del step
        papers = list_run_papers_for_context(context)
        with connect() as conn:
            artifacts = list_artifacts(conn, context.run_id, context.user_id)
        extracted = sum(item["stage"] == "extracted" for item in papers)
        if extracted < 1:
            raise ResearchStepError("research_dataset_empty", "没有有效 Paper Brief，不能完成调研数据集。")
        return {
            "dataset_ready": True,
            "candidate_count": len(papers),
            "selected_count": sum(item["stage"] in {"selected", "fulltext_ready", "read", "extracted"} for item in papers),
            "excluded_count": sum(item["stage"] == "excluded" for item in papers),
            "fulltext_count": sum(item["stage"] in {"fulltext_ready", "read", "extracted"} for item in papers),
            "paper_brief_count": extracted,
            "artifact_count": len(artifacts),
        }

    def _current_paper_briefs(self, context: ToolContext) -> list[PaperBrief]:
        with connect() as conn:
            artifacts = list_artifacts(conn, context.run_id, context.user_id, artifact_type="paper_brief")
            evidence = list_current_evidence(conn, context.run_id, context.user_id)
        valid_evidence = {str(item["id"]) for item in evidence if item["status"] == "valid"}
        latest: dict[int, PaperBrief] = {}
        for artifact in artifacts:
            if not artifact.get("is_current"):
                continue
            parsed = PaperBrief.model_validate(artifact["content"])
            evidence_ids = {item.evidence_id for item in parsed.evidence_ids}
            if None in evidence_ids or not evidence_ids or not evidence_ids.issubset(valid_evidence):
                continue
            latest.setdefault(parsed.paper_id, parsed)
        if not latest:
            with connect() as conn:
                wait_for_evidence_coverage(
                    conn, run_id=context.run_id, step_id=context.step_id,
                    worker_id=context.worker_id, lease_generation=context.lease_generation,
                )
            from .research_contracts import ResearchWaitingInput

            raise ResearchWaitingInput("evidence coverage requires input")
        return list(latest.values())

    def _citation_candidates(self, context: ToolContext) -> list[dict[str, Any]]:
        briefs = self._current_paper_briefs(context)
        requested = {str(ref.evidence_id) for brief in briefs for ref in brief.evidence_ids if ref.evidence_id}
        with connect() as conn:
            evidence = list_current_evidence(conn, context.run_id, context.user_id)
        current = [item for item in evidence if item["status"] == "valid" and str(item["id"]) in requested]
        current.sort(
            key=lambda item: (
                int(item["paper_id"]),
                str(item["section_id"]),
                int(item["quote_start"]),
                str(item["id"]),
            )
        )
        return [
            {
                "citation_key": f"C{index}", "evidence_id": str(item["id"]),
                "paper_id": int(item["paper_id"]), "section_id": str(item["section_id"]),
                "source_hash": str(item["source_hash"]),
            }
            for index, item in enumerate(current, start=1)
        ]

    @staticmethod
    def _validate_matrix(matrix: ComparisonMatrix, candidates: list[dict[str, Any]], briefs: list[PaperBrief]) -> None:
        candidate_by_key = {str(item["citation_key"]): item for item in candidates}
        allowed_papers = {item.paper_id: item.title for item in briefs}
        matrix_papers = {item.paper_id: item.title for item in matrix.papers}
        if matrix_papers != allowed_papers:
            raise ResearchStepError("comparison_identity_invalid", "对比矩阵包含 Run 之外的论文。")
        for cell in matrix.cells:
            if cell.paper_id not in allowed_papers or any(key not in candidate_by_key for key in cell.citation_keys):
                raise ResearchStepError("comparison_citation_invalid", "对比矩阵包含未知论文或引用。")
            cited = [candidate_by_key[key] for key in cell.citation_keys]
            expected_evidence = {str(item["evidence_id"]) for item in cited}
            if any(int(item["paper_id"]) != cell.paper_id for item in cited) or set(cell.evidence_ids) != expected_evidence:
                raise ResearchStepError("comparison_evidence_invalid", "对比矩阵 Evidence 与 Citation 不一致。")
        for item in [*matrix.agreements, *matrix.disagreements]:
            if any(key not in candidate_by_key for key in item.citation_keys):
                raise ResearchStepError("comparison_citation_invalid", "对比结论包含未知引用。")

    def _synthesis_planning(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        brief = ResearchBrief.model_validate(self._latest_artifact(context.run_id, context.user_id, "research_brief")["content"])
        paper_briefs = self._current_paper_briefs(context)
        plan_input = {"research_brief": brief.model_dump(mode="json"), "paper_briefs": [item.model_dump(mode="json") for item in paper_briefs]}
        plan = self._model_call(context, key, SynthesisPlan, plan_input, lambda: self.synthesis_generator.plan(brief, paper_briefs))
        with connect() as conn:
            artifact = create_artifact(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                artifact_type="synthesis_plan", content=plan.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "dimension_count": len(plan.comparison_dimensions)}

    def _comparison_matrix(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        plan = SynthesisPlan.model_validate(self._latest_artifact(context.run_id, context.user_id, "synthesis_plan")["content"])
        briefs = self._current_paper_briefs(context)
        candidates = self._citation_candidates(context)
        matrix_input = {"plan": plan.model_dump(mode="json"), "paper_briefs": [item.model_dump(mode="json") for item in briefs], "citation_candidates": candidates}
        matrix = self._model_call(context, key, ComparisonMatrix, matrix_input, lambda: self.comparison_generator.compare(plan, briefs, candidates))
        self._validate_matrix(matrix, candidates, briefs)
        with connect() as conn:
            artifact = create_artifact(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                artifact_type="comparison_matrix", content=matrix.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "cell_count": len(matrix.cells)}

    def _cross_paper_claims(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        plan = SynthesisPlan.model_validate(self._latest_artifact(context.run_id, context.user_id, "synthesis_plan")["content"])
        matrix = ComparisonMatrix.model_validate(self._latest_artifact(context.run_id, context.user_id, "comparison_matrix")["content"])
        candidates = self._citation_candidates(context)
        allowed_keys = {str(item["citation_key"]) for item in candidates}
        paper_by_key = {str(item["citation_key"]): int(item["paper_id"]) for item in candidates}
        allowed_papers = set(paper_by_key.values())
        claims_input = {"plan": plan.model_dump(mode="json"), "comparison_matrix": matrix.model_dump(mode="json"), "citation_candidates": candidates}
        claims = self._model_call(context, key, SynthesisClaims, claims_input, lambda: self.synthesis_generator.claims(plan, matrix, candidates))
        for claim in claims.claims:
            cited_keys = [*claim.supporting_citations, *claim.contradicting_citations]
            if any(citation_key not in allowed_keys for citation_key in cited_keys):
                raise ResearchStepError("synthesis_citation_invalid", "跨论文主张包含未知引用。")
            covered = set(claim.covered_paper_ids)
            cited_papers = {paper_by_key[citation_key] for citation_key in cited_keys}
            if not covered.issubset(allowed_papers) or not cited_papers.issubset(covered):
                raise ResearchStepError("synthesis_identity_invalid", "跨论文主张的论文覆盖与引用身份不一致。")
        with connect() as conn:
            artifact = create_artifact(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                artifact_type="synthesis_claims", content=claims.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "claim_count": len(claims.claims)}

    def _citation_registry(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "citation_count": len(checkpoint["content"]["entries"]), "reused_checkpoint": True}
        matrix = ComparisonMatrix.model_validate(self._latest_artifact(context.run_id, context.user_id, "comparison_matrix")["content"])
        claims = SynthesisClaims.model_validate(self._latest_artifact(context.run_id, context.user_id, "synthesis_claims")["content"])
        candidates = {str(item["citation_key"]): item for item in self._citation_candidates(context)}
        claims_for_key: dict[str, list[str]] = {}
        def register_relation(citation_key: str, relation_id: str) -> None:
            relations = claims_for_key.setdefault(citation_key, [])
            if relation_id not in relations:
                relations.append(relation_id)
        for claim in claims.claims:
            for citation_key in [*claim.supporting_citations, *claim.contradicting_citations]:
                register_relation(citation_key, claim.claim_id)
        for statement in [*matrix.agreements, *matrix.disagreements]:
            for citation_key in statement.citation_keys:
                register_relation(citation_key, statement.statement_id)
        for cell in matrix.cells:
            for citation_key in cell.citation_keys:
                register_relation(citation_key, cell.cell_id)
        entries = [
            CitationRegistryEntry(citation_key=key_name, claim_id=claims_for_key[key_name][0], claim_ids=claims_for_key[key_name],
                paper_id=int(candidates[key_name]["paper_id"]), evidence_id=str(candidates[key_name]["evidence_id"]))
            for key_name in sorted(claims_for_key, key=lambda value: int(value[1:]))
            if key_name in candidates
        ]
        if len(entries) != len(claims_for_key) or not entries:
            raise ResearchStepError("citation_registry_incomplete", "引用登记缺少合法 Evidence。")
        registry = CitationRegistry(entries=entries)
        with connect() as conn:
            artifact = create_citation_registry(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                content=registry.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "citation_count": len(entries)}

    def _citation_verification(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "reused_checkpoint": True}
        registry_artifact = self._latest_artifact(context.run_id, context.user_id, "citation_registry")
        registry = CitationRegistry.model_validate(registry_artifact["content"])
        claims = SynthesisClaims.model_validate(self._latest_artifact(context.run_id, context.user_id, "synthesis_claims")["content"])
        with connect() as conn:
            citations = [item for item in list_citations(conn, context.run_id, context.user_id) if item.get("artifact_id") == registry_artifact["id"]]
        citation_by_key = {str(item["citation_key"]): item for item in citations}
        registry_by_key = {item.citation_key: item for item in registry.entries}
        if set(citation_by_key) != set(registry_by_key):
            raise ResearchStepError("citation_registry_incomplete", "Citation Registry 与持久化引用不一致。")
        for key_name, entry in registry_by_key.items():
            row = citation_by_key[key_name]
            if int(row.get("paper_id", 0)) != entry.paper_id or str(row.get("evidence_id", "")) != entry.evidence_id or str(row.get("claim_id", "")) != entry.claim_id:
                raise ResearchStepError("citation_registry_invalid", "Citation Registry 的主张、论文或 Evidence 关系不一致。")
        for claim in claims.claims:
            cited_keys = [*claim.supporting_citations, *claim.contradicting_citations]
            if any(key_name not in citation_by_key for key_name in cited_keys):
                raise ResearchStepError("citation_claim_invalid", "事实性主张引用了 Registry 之外的 Citation。")
            if any(claim.claim_id not in registry_by_key[key_name].claim_ids for key_name in cited_keys):
                raise ResearchStepError("citation_claim_invalid", "Citation Registry 缺少主张与引用的审计关系。")
            cited_papers = {int(citation_by_key[key_name].get("paper_id", 0)) for key_name in cited_keys}
            if not cited_papers.issubset(set(claim.covered_paper_ids)):
                raise ResearchStepError("citation_claim_invalid", "主张覆盖论文与 Citation 身份不一致。")
        statuses = {str(item["citation_key"]): str(item["status"]) for item in citations}
        result = self.citation_validator.result(statuses=statuses, claims=claims)
        required_claims = {claim.claim_id for claim in claims.claims if claim.claim_type in {"finding", "agreement", "disagreement"}}
        if set(result.verified_claim_ids) != required_claims or result.stale_citation_keys or result.inaccessible_citation_keys or result.invalid_citation_keys:
            raise ResearchStepError("citation_validation_failed", "事实性主张的引用未全部通过严格校验。")
        with connect() as conn:
            artifact = create_artifact(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                artifact_type="citation_validation_result", content=result.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "valid_citation_count": len(result.valid_citation_keys)}

    @staticmethod
    def _report_citation_keys(report: ResearchReport) -> set[str]:
        statements = [*report.executive_summary, *report.findings, *report.agreements, *report.disagreements, *report.conclusion]
        return {key for item in statements for key in item.citation_keys}

    @staticmethod
    def _validate_report_statement_pairs(
        report: ResearchReport,
        claims: SynthesisClaims,
        matrix: ComparisonMatrix,
    ) -> None:
        allowed_statement_pairs: set[tuple[str, tuple[str, ...]]] = set()
        for claim in claims.claims:
            if claim.claim_type in {"finding", "agreement", "disagreement"}:
                allowed_statement_pairs.add(
                    (claim.claim, tuple([*claim.supporting_citations, *claim.contradicting_citations]))
                )
        for cell in matrix.cells:
            allowed_statement_pairs.add((cell.value, tuple(cell.citation_keys)))
        for statement in [*matrix.agreements, *matrix.disagreements]:
            allowed_statement_pairs.add((statement.text, tuple(statement.citation_keys)))
        for statement in [*report.executive_summary, *report.findings, *report.agreements, *report.disagreements, *report.conclusion]:
            if (statement.text, tuple(statement.citation_keys)) not in allowed_statement_pairs:
                raise ResearchStepError("report_statement_unverified", "研究报告包含未验证的事实性陈述。")

    def _report_generation(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        key = f"{step['idempotency_key']}:artifact"
        checkpoint = self._checkpoint(step, key)
        if checkpoint:
            return {"artifact_id": checkpoint["id"], "version": checkpoint["version"], "reused_checkpoint": True}
        plan_artifact = self._latest_artifact(context.run_id, context.user_id, "synthesis_plan")
        matrix_artifact = self._latest_artifact(context.run_id, context.user_id, "comparison_matrix")
        claims_artifact = self._latest_artifact(context.run_id, context.user_id, "synthesis_claims")
        registry_artifact = self._latest_artifact(context.run_id, context.user_id, "citation_registry")
        validation_artifact = self._latest_artifact(context.run_id, context.user_id, "citation_validation_result")
        plan = SynthesisPlan.model_validate(plan_artifact["content"])
        matrix = ComparisonMatrix.model_validate(matrix_artifact["content"])
        claims = SynthesisClaims.model_validate(claims_artifact["content"])
        validation = CitationValidationResult.model_validate(validation_artifact["content"])
        versions = {"synthesis_plan": int(plan_artifact["version"]), "comparison_matrix": int(matrix_artifact["version"]), "synthesis_claims": int(claims_artifact["version"]), "citation_registry": int(registry_artifact["version"]), "citation_validation_result": int(validation_artifact["version"])}
        report_input = {"plan": plan.model_dump(mode="json"), "comparison_matrix": matrix.model_dump(mode="json"), "verified_claims": claims.model_dump(mode="json"), "valid_citation_keys": validation.valid_citation_keys, "generated_from_artifact_versions": versions}
        report = self._model_call(context, key, ResearchReport, report_input, lambda: self.report_generator.write(plan=plan, matrix=matrix, claims=claims,
            valid_citation_keys=validation.valid_citation_keys, generated_from_artifact_versions=versions))
        used = self._report_citation_keys(report)
        if not used or used != set(report.citation_keys) or not used.issubset(set(validation.valid_citation_keys)) or report.generated_from_artifact_versions != versions:
            raise ResearchStepError("report_citation_invalid", "研究报告包含未验证引用或伪造上游版本。")
        self._validate_report_statement_pairs(report, claims, matrix)
        if report.research_questions != plan.research_questions:
            raise ResearchStepError("report_question_invalid", "研究报告篡改了综合计划中的研究问题。")
        with connect() as conn:
            artifact = create_artifact(conn, run_id=context.run_id, source_step_id=context.step_id,
                worker_id=context.worker_id, lease_generation=context.lease_generation,
                artifact_type="research_report", content=report.model_dump(mode="json"), idempotency_key=key)
        return {"artifact_id": artifact["id"], "version": artifact["version"], "citation_count": len(used)}

    def _finalize_cited_report(self, step: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        del step
        report = self._latest_artifact(context.run_id, context.user_id, "research_report")
        if not report.get("is_current"):
            raise ResearchStepError("research_report_stale", "研究报告依赖已失效，不能标记为当前有效。")
        return {"cited_report_ready": True, "artifact_id": report["id"], "version": report["version"]}


def list_run_papers_for_context(context: ToolContext) -> list[dict[str, Any]]:
    with connect() as conn:
        return list_run_papers(conn, context.run_id, context.user_id)


def candidate_from_run_paper(row: dict[str, Any]) -> CandidatePaper:
    return CandidatePaper.model_validate(
        {
            "paper_id": int(row["paper_id"]),
            "source": str(row["source"]),
            "source_id": str(row["source_id"]),
            "title": str(row["title"]),
            "authors": list(row["authors"]),
            "abstract": str(row["abstract"]),
            "categories": [str(row["primary_category"])],
            "primary_category": str(row["primary_category"]),
            "published_at": str(row["published_at"]),
            "source_url": str(row["source_url"]) if row.get("source_url") else None,
        }
    )


