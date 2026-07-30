from __future__ import annotations

import json
from typing import Any

from backend.app.services.agent.runtime import AgentRuntimeLimits, run_agent
from backend.app.services.agent.tools import AgentToolContext, build_agent_tool_registry


class _ScriptedClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = responses

    def chat(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return self._responses.pop(0)


class _RetryableTool:
    def __init__(self) -> None:
        self.calls = 0

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "read_workspace_index",
                    "description": "Test tool.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }
        ]

    def invoke(self, _name: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {"error": "read_workspace_index_first"}


def _tool_call(call_id: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": "read_workspace_index",
                    "arguments": json.dumps({}),
                },
            }
        ],
    }


def test_workspace_chat_does_not_expose_workspace_metadata_search() -> None:
    registry = build_agent_tool_registry(
        AgentToolContext(
            session_id="workspace-chat-test",
            user_id=1,
            workspace_id="workspace-test",
        ),
        profile="deep_research",
    )

    tool_names = {
        str(schema["function"]["name"])
        for schema in registry.schemas()
    }

    assert "search_paper_from_workspace" not in tool_names
    assert {
        "read_workspace_index",
        "read_paper_index",
        "list_paper_sections",
        "read_paper_section",
    } <= tool_names


def test_failed_tool_calls_do_not_consume_successful_repeat_signature() -> None:
    tools = _RetryableTool()
    events = list(
        run_agent(
            client=_ScriptedClient(
                [
                    _tool_call("call-1"),
                    _tool_call("call-2"),
                    {
                        "role": "assistant",
                        "content": "The prerequisite is still unavailable.",
                        "tool_calls": [],
                    },
                ]
            ),
            messages=[{"role": "user", "content": "Open the workspace index."}],
            tools=tools,
            limits=AgentRuntimeLimits(
                max_turns=4,
                max_tool_calls=4,
                max_tool_calls_per_turn=1,
                max_seconds=5,
            ),
        )
    )

    results = [
        event.data["result"]
        for event in events
        if event.kind == "tool_completed"
    ]

    assert tools.calls == 2
    assert results == [
        {"error": "read_workspace_index_first"},
        {"error": "read_workspace_index_first"},
    ]
    assert all(result.get("error") != "repeated_tool_call" for result in results)
