from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ....db.connection import connect
from ....repositories.paper_sections import list_paper_sections
from ....repositories.papers import get_paper_record
from ...context.indexes import workspace_scope_snapshot
from ...context.specs import finalize_workspace_header_spec
from ...documents import get_paper_document
from ...llm import LLMClient
from ....repositories.workspaces import workspace_context
from ..runtime import AgentRuntimeLimits, run_agent


logger = logging.getLogger(__name__)


HEADER_SPEC_DESIGNER_PROMPT = """你需要为当前 Workspace 设计一套论文索引的 Header Spec。

Header Spec 是当前 Workspace 中所有论文共用的一组信息栏位。后续每篇论文都会按照这些栏位填写内容，方便用户横向比较不同论文。

例如，一个内存分层管理 Workspace 中包含 TPP、HeMem 等论文。最终索引可能展示为：

Title: TPP
Management Space: Kernel space
Hotness Detection: LRU and access bits
Migration Policy: Promote hot pages and demote cold pages
Evaluation Workloads: Redis, GAPBS, SPEC CPU 2017
Main Results: Improves application performance by ...
Limitations: ...

Title: HeMem
Management Space: User space
Hotness Detection: PEBS sampling
Migration Policy: ...
Evaluation Workloads: ...
Main Results: ...
Limitations: ...

那么这个 Workspace 可以使用以下 Header Spec：

{
  "fields": [
    {
      "label": "Management Space",
      "description": "Extract where the proposed mechanism is implemented, such as kernel space, user space, hardware, or a hybrid design."
    },
    {
      "label": "Hotness Detection",
      "description": "Extract how the system identifies frequently and infrequently accessed pages."
    },
    {
      "label": "Migration Policy",
      "description": "Extract how and when data is moved between memory tiers."
    },
    {
      "label": "Evaluation Workloads",
      "description": "Extract the applications, datasets, and benchmark suites used in evaluation."
    },
    {
      "label": "Main Results",
      "description": "Extract the principal quantitative results reported by the paper."
    },
    {
      "label": "Limitations",
      "description": "Extract the main constraints, costs, assumptions, or unsupported scenarios."
    }
  ]
}

这个例子只用于说明 Header Spec 的含义。你需要根据当前 Workspace 实际提供的论文材料，自行判断哪些字段最适合横向比较这些论文。

每个字段包含：

- label：展示给用户的简短栏目名称，例如 “Management Space”；
- description：给后续论文 Builder 的提取说明，说明每篇论文在该栏目中应填写什么。

请选择 4～8 个字段。字段应适用于当前 Workspace 中的大多数论文，并能体现这些论文之间的重要差异。

分析完成后，必须调用 submit_workspace_header_spec 提交结果。

工具参数格式为：

{
  "fields": [
    {
      "label": "栏目名称",
      "description": "后续 Builder 应从每篇论文中提取的信息"
    }
  ]
}

例如：

submit_workspace_header_spec({
  "fields": [
    {
      "label": "Management Space",
      "description": "Extract where the proposed mechanism is implemented."
    },
    {
      "label": "Hotness Detection",
      "description": "Extract how the system identifies frequently and infrequently accessed pages."
    }
  ]
})

每个字段只提交 label 和 description。内部 key 由服务器生成。
"""


_KEYWORD_FAMILIES = {
    "problem": (
        "problem",
        "challenge",
        "limitation",
        "bottleneck",
        "motivation",
        "shortcoming",
    ),
    "method": (
        "propose",
        "introduce",
        "design",
        "approach",
        "method",
        "architecture",
        "framework",
        "algorithm",
        "implementation",
    ),
    "evaluation": (
        "evaluate",
        "evaluation",
        "experiment",
        "benchmark",
        "workload",
        "dataset",
        "baseline",
        "setup",
    ),
    "result": (
        "result",
        "performance",
        "improve",
        "reduce",
        "achieve",
        "outperform",
        "speedup",
        "latency",
        "throughput",
        "accuracy",
        "overhead",
    ),
    "limitation": (
        "limitation",
        "trade-off",
        "drawback",
        "constraint",
        "future work",
    ),
}
_WORD_RE = re.compile(r"[a-z][a-z0-9-]{2,}", re.I)
_HEADING_RE = re.compile(r"(?m)^#{1,6}[ \t]+(.+?)[ \t]*$")
_NON_CONTENT_SECTION_RE = re.compile(
    r"\b(?:references?|bibliography|appendix|appendices|annex(?:es)?|acknowledg(?:e)?ments?)\b",
    re.I,
)
_MAX_REPRESENTATIVE_FRAGMENTS = 10
_MAX_FRAGMENTS_PER_SECTION = 2
_MAX_FRAGMENT_TERM_OVERLAP = 0.72
_FRAGMENT_STOPWORDS = {
    "about",
    "after",
    "also",
    "among",
    "and",
    "are",
    "been",
    "between",
    "can",
    "for",
    "from",
    "into",
    "not",
    "our",
    "paper",
    "that",
    "the",
    "their",
    "these",
    "this",
    "through",
    "using",
    "with",
}


class HeaderFieldDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)


class SubmitWorkspaceHeaderSpecArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[HeaderFieldDraft] = Field(min_length=4, max_length=8)


@dataclass(slots=True)
class HeaderSpecDesignerContext:
    workspace_id: str
    user_id: int
    materials: dict[str, Any]
    submitted: dict[str, Any] | None = None
    raw_submission: dict[str, Any] | None = None
    submission_attempt_count: int = 0
    last_submission_error: str | None = None


class HeaderSpecDesignerToolRegistry:
    def __init__(self, context: HeaderSpecDesignerContext) -> None:
        self.context = context

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "submit_workspace_header_spec",
                    "description": (
                        "Submit the completed Workspace Header Spec. The server derives "
                        "internal keys and validates the fields."
                    ),
                    "parameters": SubmitWorkspaceHeaderSpecArgs.model_json_schema(),
                },
            }
        ]

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name != "submit_workspace_header_spec":
            return {"error": "unknown_tool"}
        if self.context.submitted is not None:
            return {"status": "already_submitted", "workspace_id": self.context.workspace_id}

        self.context.submission_attempt_count += 1
        try:
            payload = SubmitWorkspaceHeaderSpecArgs.model_validate(arguments)
            submitted = _finalize_header_spec(payload)
        except ValidationError as exc:
            self.context.last_submission_error = "tool_input_invalid"
            return {"error": "tool_input_invalid", "details": _validation_error_details(exc)}
        except ValueError as exc:
            self.context.last_submission_error = str(exc)
            return {"error": str(exc)}

        self.context.raw_submission = payload.model_dump(mode="json")
        self.context.submitted = submitted
        logger.info(
            "workspace_header_spec_submitted workspace_id=%s field_count=%s",
            self.context.workspace_id,
            len(submitted["fields"]),
        )
        return {"status": "completed", "workspace_id": self.context.workspace_id, **submitted}


def prepare_workspace_header_spec_materials(
    conn: Any,
    *,
    workspace_id: str,
    user_id: int,
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    papers: list[dict[str, Any]] = []
    for scope_item in workspace_scope_snapshot(conn, workspace, user_id):
        if not scope_item["accessible"]:
            continue
        paper_id = int(scope_item["paper_id"])
        paper = get_paper_record(conn, paper_id)
        document = get_paper_document(conn, paper_id)
        if paper is None or document is None or str(document.get("status")) != "completed":
            continue
        sections = list_paper_sections(conn, paper_id)
        papers.append(
            {
                "paper_id": paper_id,
                "title": _compact(str(paper.title), 300),
                "abstract": _compact(str(paper.abstract), 1_500),
                "fragments": _representative_fragments(sections),
            }
        )

    return {
        "workspace": {
            "id": workspace_id,
            "title": _compact(str(workspace["title"]), 160),
            "description": _compact(str(workspace.get("description") or ""), 1_000),
        },
        "papers": papers,
    }


def design_workspace_header_spec_with_agent(
    *,
    database_path: Path,
    workspace_id: str,
    user_id: int,
) -> dict[str, Any]:
    with connect(database_path) as conn:
        materials = prepare_workspace_header_spec_materials(
            conn,
            workspace_id=workspace_id,
            user_id=user_id,
        )
    if len(materials["papers"]) < 2:
        raise ValueError("workspace_header_spec_requires_multiple_ready_papers")

    context = HeaderSpecDesignerContext(
        workspace_id=workspace_id,
        user_id=user_id,
        materials=materials,
    )
    tools = HeaderSpecDesignerToolRegistry(context)
    messages = [
        {"role": "system", "content": HEADER_SPEC_DESIGNER_PROMPT},
        {
            "role": "user",
            "content": (
                "以下是服务器预先抽取的当前 Workspace 材料。不要读取其他论文内容，"
                "请仅根据这些材料设计 Header Spec。\n\n"
                + json.dumps(materials, ensure_ascii=False, separators=(",", ":"))
            ),
        },
    ]
    for event in run_agent(
        client=LLMClient(),
        messages=messages,
        tools=tools,
        limits=AgentRuntimeLimits(max_turns=4, max_tool_calls=4, max_tool_calls_per_turn=1, max_seconds=120),
    ):
        if (
            event.kind == "tool_completed"
            and event.data.get("tool_name") == "submit_workspace_header_spec"
            and not event.data.get("is_error")
        ):
            break

    if context.submitted is None:
        raise ValueError(context.last_submission_error or "workspace_header_spec_designer_did_not_submit")

    return {
        "workspace": materials["workspace"],
        "papers": materials["papers"],
        "raw_submitted_spec": context.raw_submission,
        "final_spec": context.submitted,
        "field_coverage": _field_coverage(context.submitted["fields"], materials["papers"]),
        "submission_attempt_count": context.submission_attempt_count,
    }


def _representative_fragments(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for section in sections:
        section_id = str(section["section_id"])
        content = str(section["content"])
        section_title = _section_title(content, section_id)
        if _is_non_content_section(section, section_title):
            continue
        for paragraph in _paragraphs(content):
            category_scores = _category_scores(paragraph)
            categories = [category for category, score in category_scores.items() if score > 0]
            if not categories:
                continue
            candidates.append(
                {
                    "section_id": section_id,
                    "section_title": section_title,
                    "hit_categories": categories,
                    "text": _compact(paragraph, 1_500),
                    "category_scores": category_scores,
                    "score": sum(category_scores.values()),
                }
            )

    selected: list[dict[str, Any]] = []
    selected_sections: dict[str, int] = {}
    covered_categories: set[str] = set()
    introduction = [
        item
        for item in candidates
        if "introduction" in item["section_title"].lower() or item["section_id"] in {"1", "1.0"}
    ]
    if introduction:
        chosen = _best_fragment(
            introduction,
            selected=selected,
            selected_sections=selected_sections,
            covered_categories=covered_categories,
        )
        if chosen is not None:
            _select_fragment(
                chosen,
                selected=selected,
                selected_sections=selected_sections,
                covered_categories=covered_categories,
            )

    for category in _KEYWORD_FAMILIES:
        if category in covered_categories:
            continue
        chosen = _best_fragment(
            [item for item in candidates if category in item["hit_categories"]],
            selected=selected,
            selected_sections=selected_sections,
            covered_categories=covered_categories,
            preferred_category=category,
        )
        if chosen is not None:
            _select_fragment(
                chosen,
                selected=selected,
                selected_sections=selected_sections,
                covered_categories=covered_categories,
            )

    while len(selected) < _MAX_REPRESENTATIVE_FRAGMENTS:
        chosen = _best_fragment(
            candidates,
            selected=selected,
            selected_sections=selected_sections,
            covered_categories=covered_categories,
        )
        if chosen is None:
            break
        _select_fragment(
            chosen,
            selected=selected,
            selected_sections=selected_sections,
            covered_categories=covered_categories,
        )

    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in selected:
        identity = (item["section_id"], item["text"])
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(
            {
                key: value
                for key, value in item.items()
                if key not in {"score", "category_scores"}
            }
        )
        if len(unique) == _MAX_REPRESENTATIVE_FRAGMENTS:
            break
    return unique


def _paragraphs(content: str) -> list[str]:
    body = re.sub(r"(?m)^#{1,6}[ \t]+.*(?:\n|$)", "", content).strip()
    paragraphs = [_compact(item, 1_500) for item in re.split(r"\n\s*\n", body) if _compact(item, 40)]
    if len(paragraphs) > 1:
        return paragraphs

    sentences = [
        _compact(sentence, 1_500)
        for sentence in re.split(r"(?<=[.!?])\s+", _compact(body, 10_000))
        if _compact(sentence, 20)
    ]
    chunks: list[str] = []
    current: list[str] = []
    current_chars = 0
    for sentence in sentences:
        if current and current_chars + len(sentence) + 1 > 1_300:
            chunks.append(" ".join(current))
            current = []
            current_chars = 0
        current.append(sentence)
        current_chars += len(sentence) + 1
    if current:
        chunks.append(" ".join(current))
    return chunks or ([_compact(body, 1_500)] if body else [])


def _matched_categories(text: str) -> list[str]:
    return [category for category, score in _category_scores(text).items() if score > 0]


def _category_scores(text: str) -> dict[str, int]:
    lowered = text.lower()
    return {
        category: min(2, sum(lowered.count(keyword) for keyword in keywords))
        for category, keywords in _KEYWORD_FAMILIES.items()
    }


def _section_title(content: str, section_id: str) -> str:
    match = _HEADING_RE.search(content)
    return _compact(match.group(1), 240) if match else f"Section {section_id}"


def _is_non_content_section(section: dict[str, Any], section_title: str) -> bool:
    stored_title = str(section.get("title") or "")
    return bool(
        _NON_CONTENT_SECTION_RE.search(stored_title)
        or _NON_CONTENT_SECTION_RE.search(section_title)
    )


def _best_fragment(
    candidates: list[dict[str, Any]],
    *,
    selected: list[dict[str, Any]],
    selected_sections: dict[str, int],
    covered_categories: set[str],
    preferred_category: str | None = None,
) -> dict[str, Any] | None:
    eligible = [
        candidate
        for candidate in candidates
        if selected_sections.get(str(candidate["section_id"]), 0)
        < _MAX_FRAGMENTS_PER_SECTION
        and not _is_redundant_fragment(candidate, selected)
    ]
    if not eligible:
        return None

    def rank(candidate: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
        section_id = str(candidate["section_id"])
        category_score = (
            int(candidate["category_scores"].get(preferred_category, 0))
            if preferred_category
            else 0
        )
        return (
            category_score,
            len(set(candidate["hit_categories"]).difference(covered_categories)),
            int(section_id not in selected_sections),
            -selected_sections.get(section_id, 0),
            int(candidate["score"]),
            len(str(candidate["text"])),
        )

    return max(eligible, key=rank)


def _select_fragment(
    candidate: dict[str, Any],
    *,
    selected: list[dict[str, Any]],
    selected_sections: dict[str, int],
    covered_categories: set[str],
) -> None:
    selected.append(candidate)
    section_id = str(candidate["section_id"])
    selected_sections[section_id] = selected_sections.get(section_id, 0) + 1
    covered_categories.update(candidate["hit_categories"])


def _is_redundant_fragment(
    candidate: dict[str, Any],
    selected: list[dict[str, Any]],
) -> bool:
    candidate_terms = _fragment_terms(str(candidate["text"]))
    if not candidate_terms:
        return any(str(candidate["text"]) == str(item["text"]) for item in selected)
    for item in selected:
        selected_terms = _fragment_terms(str(item["text"]))
        if not selected_terms:
            continue
        overlap = len(candidate_terms.intersection(selected_terms)) / min(
            len(candidate_terms),
            len(selected_terms),
        )
        if overlap >= _MAX_FRAGMENT_TERM_OVERLAP:
            return True
    return False


def _fragment_terms(text: str) -> set[str]:
    return {
        term.lower()
        for term in _WORD_RE.findall(text)
        if term.lower() not in _FRAGMENT_STOPWORDS
    }


def _finalize_header_spec(payload: SubmitWorkspaceHeaderSpecArgs) -> dict[str, Any]:
    return finalize_workspace_header_spec(payload.model_dump(mode="json"))


def _field_coverage(fields: list[dict[str, str]], papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for field in fields:
        categories = _matched_categories(f"{field['label']} {field['description']}")
        terms = {
            term.lower()
            for term in _WORD_RE.findall(f"{field['label']} {field['description']}")
            if term.lower() not in {"extract", "paper", "information", "current", "reported", "used"}
        }
        paper_ids: list[int] = []
        for paper in papers:
            fragments = paper.get("fragments") or []
            if categories and any(
                set(fragment.get("hit_categories") or []).intersection(categories)
                for fragment in fragments
            ):
                paper_ids.append(int(paper["paper_id"]))
                continue
            text = " ".join(
                [
                    str(paper.get("abstract") or ""),
                    *(str(fragment.get("text") or "") for fragment in fragments),
                ]
            ).lower()
            if terms and any(term in text for term in terms):
                paper_ids.append(int(paper["paper_id"]))
        result.append(
            {
                "key": field["key"],
                "label": field["label"],
                "paper_count": len(paper_ids),
                "paper_ids": paper_ids,
            }
        )
    return result


def _validation_error_details(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {
            "path": ".".join(str(part) for part in error.get("loc", ())),
            "message": str(error.get("msg") or "Invalid value"),
            "type": str(error.get("type") or "validation_error"),
        }
        for error in exc.errors(include_url=False)[:8]
    ]


def _compact(value: str, limit: int) -> str:
    return " ".join(value.split()).strip()[:limit]
