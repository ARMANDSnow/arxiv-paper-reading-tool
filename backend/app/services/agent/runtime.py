from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Iterator, Protocol

from ..llm import LLMProviderError


logger = logging.getLogger(__name__)


class AgentChatClient(Protocol):
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        *,
        timeout_seconds: float = 120,
        max_attempts: int = 3,
    ) -> dict[str, Any]: ...


class AgentToolExecutor(Protocol):
    def schemas(self) -> list[dict[str, Any]]: ...

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class AgentRuntimeError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AgentRuntimeLimits:
    max_turns: int = 8
    max_tool_calls: int = 12
    max_tool_calls_per_turn: int = 4
    max_seconds: float = 180


@dataclass(frozen=True, slots=True)
class AgentEvent:
    kind: str
    data: dict[str, Any]


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    chunks: list[str] = []
    for part in value:
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if isinstance(text, str):
            chunks.append(text)
        elif isinstance(text, dict) and isinstance(text.get("value"), str):
            chunks.append(str(text["value"]))
    return "".join(chunks)


def _forced_final(
    client: AgentChatClient,
    messages: list[dict[str, Any]],
    deadline: float,
    stop_reason: str,
) -> AgentEvent:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AgentRuntimeError("agent_deadline_exceeded")
    final_messages = [
        *messages,
        {
            "role": "system",
            "content": (
                "The runtime limit has been reached. Return the best final answer possible from "
                "the observations already present. Do not request another tool."
            ),
        },
    ]
    message = client.chat(
        final_messages,
        timeout_seconds=max(1.0, remaining),
        max_attempts=1,
    )
    content = _message_text(message.get("content")).strip()
    if not content:
        raise AgentRuntimeError("provider_empty_content")
    return AgentEvent("final", {"content": content, "stop_reason": stop_reason})


def run_agent(
    *,
    client: AgentChatClient,
    messages: list[dict[str, Any]],
    tools: AgentToolExecutor,
    limits: AgentRuntimeLimits | None = None,
) -> Iterator[AgentEvent]:
    """Run a business-agnostic model/tool/message loop.

    Domain policy lives in the supplied system prompt and tool implementations. The
    runtime only validates provider messages, enforces generic limits, executes tool
    calls, and appends observations for the next model turn.
    """

    active_limits = limits or AgentRuntimeLimits()
    deadline = time.monotonic() + active_limits.max_seconds
    tool_call_count = 0
    signature_counts: dict[str, int] = {}
    schemas = tools.schemas()

    for _turn in range(active_limits.max_turns):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AgentRuntimeError("agent_deadline_exceeded")
        message = client.chat(
            messages,
            tools=schemas or None,
            tool_choice="auto" if schemas else None,
            timeout_seconds=max(1.0, remaining),
            max_attempts=1,
        )
        messages.append(message)
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise LLMProviderError("provider_invalid_tool_calls")
        if not raw_calls:
            content = _message_text(message.get("content")).strip()
            if not content:
                raise LLMProviderError("provider_empty_content")
            yield AgentEvent("final", {"content": content, "stop_reason": "model_completed"})
            return

        for index, raw_call in enumerate(raw_calls):
            if not isinstance(raw_call, dict):
                raise LLMProviderError("provider_invalid_tool_call")
            function = raw_call.get("function")
            if not isinstance(function, dict):
                function = {}
            call_id = str(raw_call.get("id") or f"call-{tool_call_count + index + 1}")
            name = str(function.get("name") or "")
            raw_arguments = function.get("arguments")
            args_text = str(raw_arguments or "{}")
            try:
                parsed = json.loads(args_text)
                if not isinstance(parsed, dict):
                    raise ValueError("arguments must be an object")
                arguments: dict[str, Any] = parsed
                invalid_arguments = False
            except json.JSONDecodeError as exc:
                logger.warning(
                    "Invalid tool JSON: tool=%s line=%s column=%s position=%s message=%s preview=%r",
                    name,
                    exc.lineno,
                    exc.colno,
                    exc.pos,
                    exc.msg,
                    args_text[:1000],
                )
                logger.warning(
                    "Invalid tool arguments: tool=%s type=%s preview=%r",
                    name,
                    type(raw_arguments).__name__,
                    str(raw_arguments)[:1000],
                )
                arguments = {}
                invalid_arguments = True
            except (TypeError, ValueError):
                logger.warning(
                    "Invalid tool arguments: tool=%s type=%s preview=%r",
                    name,
                    type(raw_arguments).__name__,
                    str(raw_arguments)[:1000],
                )
                arguments = {}
                invalid_arguments = True

            yield AgentEvent(
                "tool_started",
                {
                    "tool_call_id": call_id,
                    "tool_name": name or "unknown",
                    "args": arguments,
                    "args_text": args_text,
                },
            )

            started = time.monotonic()
            is_error = False
            if index >= active_limits.max_tool_calls_per_turn or tool_call_count >= active_limits.max_tool_calls:
                result: dict[str, Any] = {"error": "tool_budget_exceeded"}
                is_error = True
            elif invalid_arguments:
                result = {"error": "invalid_tool_arguments"}
                is_error = True
                tool_call_count += 1
            else:
                tool_call_count += 1
                signature = json.dumps([name, arguments], ensure_ascii=False, sort_keys=True)
                if signature_counts.get(signature, 0) >= 2:
                    result = {"error": "repeated_tool_call"}
                    is_error = True
                else:
                    try:
                        result = tools.invoke(name, arguments)
                        is_error = "error" in result
                        if not is_error:
                            signature_counts[signature] = signature_counts.get(signature, 0) + 1
                    except Exception:
                        result = {"error": "tool_execution_failed"}
                        is_error = True

            duration_ms = max(0, int((time.monotonic() - started) * 1_000))
            yield AgentEvent(
                "tool_completed",
                {
                    "tool_call_id": call_id,
                    "tool_name": name or "unknown",
                    "args": arguments,
                    "args_text": args_text,
                    "result": result,
                    "is_error": is_error,
                    "duration_ms": duration_ms,
                },
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                }
            )

        if tool_call_count >= active_limits.max_tool_calls:
            yield _forced_final(client, messages, deadline, "max_tool_calls")
            return

    yield _forced_final(client, messages, deadline, "max_turns")
