from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TopicWorkflowStage:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class TopicWorkflowStep:
    key: str
    step_type: str
    title: str
    agent_name: str
    depends_on: tuple[str, ...]
    max_attempts: int
    stage_id: str


TOPIC_WORKFLOW_STAGES: tuple[TopicWorkflowStage, ...] = (
    TopicWorkflowStage("define", "定义研究"),
    TopicWorkflowStage("collect", "搜集论文"),
    TopicWorkflowStage("screen", "筛选资料"),
    TopicWorkflowStage("fulltext", "获取全文"),
    TopicWorkflowStage("read", "阅读与提取"),
    TopicWorkflowStage("synthesize", "比较与综合"),
    TopicWorkflowStage("verify", "核验与成稿"),
)


TOPIC_WORKFLOW_STEPS: tuple[TopicWorkflowStep, ...] = (
    TopicWorkflowStep("brief", "topic.brief", "理解研究目标", "主题研究代理", (), 1, "define"),
    TopicWorkflowStep("query_planning", "topic.query_planning", "制定检索计划", "主题研究代理", ("brief",), 1, "define"),
    TopicWorkflowStep("local_search", "topic.local_search", "检索本地论文库", "资料收集代理", ("query_planning",), 2, "collect"),
    TopicWorkflowStep("arxiv_search", "topic.arxiv_search", "搜索 arXiv 候选", "资料收集代理", ("query_planning",), 3, "collect"),
    TopicWorkflowStep("dedup_import", "topic.dedup_import", "去重并导入候选", "资料收集代理", ("local_search", "arxiv_search"), 2, "collect"),
    TopicWorkflowStep("screening", "topic.screening", "筛选候选论文", "资料收集代理", ("dedup_import",), 2, "screen"),
    TopicWorkflowStep("fulltext_acquisition", "topic.fulltext", "获取并解析全文", "资料收集代理", ("screening",), 3, "fulltext"),
    TopicWorkflowStep("reading", "topic.reading", "检索正文与定位证据", "资料收集代理", ("fulltext_acquisition",), 2, "read"),
    TopicWorkflowStep("extraction", "topic.extraction", "抽取结构化阅读卡", "资料收集代理", ("reading",), 2, "read"),
    TopicWorkflowStep("finalize_dataset", "topic.finalize", "完成调研数据集", "资料收集代理", ("extraction",), 1, "read"),
    TopicWorkflowStep("synthesis_planning", "topic.synthesis_planning", "制定综合计划", "综合成稿代理", ("finalize_dataset",), 1, "synthesize"),
    TopicWorkflowStep("comparison_matrix", "topic.comparison_matrix", "构建论文对比矩阵", "综合成稿代理", ("synthesis_planning",), 1, "synthesize"),
    TopicWorkflowStep("cross_paper_claims", "topic.cross_paper_claims", "分析跨论文主张与分歧", "综合成稿代理", ("comparison_matrix",), 1, "synthesize"),
    TopicWorkflowStep("citation_registry", "topic.citation_registry", "登记 Run 引用证据", "综合成稿代理", ("cross_paper_claims",), 1, "verify"),
    TopicWorkflowStep("citation_verification", "topic.citation_verification", "严格校验引用", "综合成稿代理", ("citation_registry",), 1, "verify"),
    TopicWorkflowStep("report_generation", "topic.report_generation", "生成可追溯研究报告", "综合成稿代理", ("citation_verification",), 1, "verify"),
    TopicWorkflowStep("finalize_cited_report", "topic.finalize_cited_report", "完成引用报告", "综合成稿代理", ("report_generation",), 1, "verify"),
)


_STAGE_BY_ID = {stage.id: stage for stage in TOPIC_WORKFLOW_STAGES}
_STEP_BY_KEY = {step.key: step for step in TOPIC_WORKFLOW_STEPS}


def topic_workflow_step(key: str) -> TopicWorkflowStep | None:
    return _STEP_BY_KEY.get(key)


def topic_downstream_step_keys(key: str, *, include_self: bool = False) -> list[str]:
    keys = [step.key for step in TOPIC_WORKFLOW_STEPS]
    try:
        index = keys.index(key)
    except ValueError:
        return []
    start = index if include_self else index + 1
    return keys[start:]


def topic_workflow_public() -> dict[str, object]:
    return {
        "kind": "topic",
        "stages": [
            {
                "id": stage.id,
                "label": stage.label,
                "step_keys": [step.key for step in TOPIC_WORKFLOW_STEPS if step.stage_id == stage.id],
            }
            for stage in TOPIC_WORKFLOW_STAGES
        ],
        "step_count": len(TOPIC_WORKFLOW_STEPS),
        "stage_count": len(TOPIC_WORKFLOW_STAGES),
    }


def topic_workflow_step_public(key: str) -> dict[str, str] | None:
    step = topic_workflow_step(key)
    if step is None:
        return None
    stage = _STAGE_BY_ID[step.stage_id]
    return {
        "stage_id": stage.id,
        "stage_label": stage.label,
    }
