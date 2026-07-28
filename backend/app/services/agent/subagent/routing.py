from __future__ import annotations

import json
import re
from typing import Literal, Protocol

from pydantic import BaseModel, ValidationError

from ...llm import LLMClient, LLMConfigurationError, LLMServiceError


ChatRoute = Literal["normal_chat", "research_run"]
ChatRouteReason = Literal["explicit", "deterministic", "model"]

_RESEARCH_PATTERNS = (
    re.compile(r"(调研|文献综述|论文综述|研究进展|研究脉络|系统综述)"),
    re.compile(r"(搜索|查找|收集|比较|对比).{0,12}(论文|文献|papers?)", re.IGNORECASE),
    re.compile(r"(literature review|research survey|survey papers?|compare papers?)", re.IGNORECASE),
)
_NORMAL_PATTERNS = (
    re.compile(r"^(你好|您好|嗨|谢谢|多谢|再见)[！!。,.\s]*$"),
    re.compile(r"^(解释|什么是|如何理解|翻译|润色)"),
    re.compile(r"^(what is|explain|translate)\b", re.IGNORECASE),
)


class ChatRoutingUnavailable(RuntimeError):
    pass


class _ModelDecision(BaseModel):
    route: Literal["normal_chat", "research_run"]


class ChatRouteClassifier(Protocol):
    def classify(self, content: str) -> ChatRoute: ...


class LLMChatRouteClassifier:
    def classify(self, content: str) -> ChatRoute:
        prompt = (
            "Classify whether the user is asking for a multi-step paper research workflow "
            "or an ordinary chat response. Return JSON only with route equal to "
            '"research_run" or "normal_chat". Do not include reasoning.'
        )
        try:
            raw = LLMClient().complete(
                prompt,
                content,
                json_mode=True,
                timeout_seconds=10,
                max_attempts=1,
            )
            return _ModelDecision.model_validate(json.loads(raw)).route
        except (LLMConfigurationError, LLMServiceError, ValidationError, json.JSONDecodeError) as exc:
            raise ChatRoutingUnavailable("routing_unavailable") from exc


def get_chat_route_classifier() -> ChatRouteClassifier:
    return LLMChatRouteClassifier()


def deterministic_chat_route(content: str) -> ChatRoute | None:
    normalized = " ".join(content.strip().split())
    if any(pattern.search(normalized) for pattern in _RESEARCH_PATTERNS):
        return "research_run"
    if any(pattern.search(normalized) for pattern in _NORMAL_PATTERNS):
        return "normal_chat"
    return None


def choose_chat_route(
    mode: Literal["auto", "normal", "deep_research"],
    content: str,
    classifier: ChatRouteClassifier,
) -> tuple[ChatRoute, ChatRouteReason]:
    if mode == "normal":
        return "normal_chat", "explicit"
    if mode == "deep_research":
        return "research_run", "explicit"
    normalized = " ".join(content.strip().split())
    deterministic = deterministic_chat_route(normalized)
    if deterministic is not None:
        return deterministic, "deterministic"
    return classifier.classify(normalized), "model"
