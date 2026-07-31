from __future__ import annotations

import json
from typing import Any


ChatPart = dict[str, Any]


def text_parts(content: str) -> list[ChatPart]:
    return [{"type": "text", "text": content}]


def research_run_parts(label: str, run_id: str) -> list[ChatPart]:
    return [
        {"type": "text", "text": label},
        {"type": "data", "name": "research-run", "data": {"run_id": run_id}},
    ]


def tool_call_part(
    *,
    tool_call_id: str,
    tool_name: str,
    args: dict[str, Any],
    args_text: str,
    result: Any | None = None,
    is_error: bool = False,
    duration_ms: int | None = None,
) -> ChatPart:
    part: ChatPart = {
        "type": "tool-call",
        "toolCallId": tool_call_id,
        "toolName": tool_name,
        "args": args,
        "argsText": args_text,
    }
    if result is not None:
        part["result"] = result
        part["isError"] = is_error
    if duration_ms is not None:
        part["durationMs"] = max(0, duration_ms)
    return part


def encode_parts(parts: list[ChatPart]) -> str:
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def decode_parts(raw: str | None, fallback_text: str) -> list[ChatPart]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return text_parts(fallback_text)
    if not isinstance(value, list):
        return text_parts(fallback_text)

    decoded: list[ChatPart] = []
    for part in value:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            decoded.append({"type": "text", "text": part["text"]})
            continue
        if (
            part.get("type") == "tool-call"
            and isinstance(part.get("toolCallId"), str)
            and isinstance(part.get("toolName"), str)
            and isinstance(part.get("args"), dict)
            and isinstance(part.get("argsText"), str)
        ):
            tool_part: ChatPart = {
                "type": "tool-call",
                "toolCallId": part["toolCallId"],
                "toolName": part["toolName"],
                "args": part["args"],
                "argsText": part["argsText"],
            }
            if "result" in part:
                tool_part["result"] = part["result"]
                tool_part["isError"] = bool(part.get("isError", False))
            if type(part.get("durationMs")) is int:
                tool_part["durationMs"] = max(0, int(part["durationMs"]))
            decoded.append(tool_part)
            continue
        data = part.get("data")
        if (
            part.get("type") == "data"
            and part.get("name") == "research-run"
            and isinstance(data, dict)
            and isinstance(data.get("run_id"), str)
        ):
            decoded.append(
                {
                    "type": "data",
                    "name": "research-run",
                    "data": {"run_id": data["run_id"]},
                }
            )
    return decoded or text_parts(fallback_text)
