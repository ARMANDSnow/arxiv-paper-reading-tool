from __future__ import annotations

import json
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

from backend.app.services import conversations
from backend.app.services.agent.runtime import AgentRuntimeLimits, run_agent
from backend.app.services.agent.tools import AgentToolContext, build_agent_tool_registry
from backend.app.services.agent.tools import paper as paper_tools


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


def test_workspace_chat_injects_l2_and_exposes_l3_navigation_and_local_search() -> None:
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

    assert tool_names == {
        "list_paper_sections",
        "read_paper_section",
        "search_papers_from_local",
    }


def test_workspace_l3_validation_returns_actionable_field_errors() -> None:
    registry = build_agent_tool_registry(
        AgentToolContext(
            session_id="workspace-chat-validation-test",
            user_id=1,
            workspace_id="workspace-test",
        ),
        profile="normal",
    )

    result = registry.invoke(
        "read_paper_section",
        {"paper_id": 0, "section_id": ""},
    )

    assert result["error"] == "tool_input_invalid"
    assert result["details"] == [
        {
            "path": "paper_id",
            "message": "Input should be greater than or equal to 1",
            "type": "greater_than_equal",
            "context": {"ge": 1},
        },
        {
            "path": "section_id",
            "message": "String should have at least 1 character",
            "type": "string_too_short",
            "context": {"min_length": 1},
        },
    ]


def test_workspace_scope_error_tells_model_to_stop_and_gives_user_action(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(paper_tools, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(
        paper_tools,
        "workspace_contains_accessible_paper",
        lambda *_args: False,
    )
    registry = build_agent_tool_registry(
        AgentToolContext(
            session_id="workspace-chat-scope-test",
            user_id=1,
            workspace_id="workspace-test",
        ),
        profile="normal",
    )

    result = registry.invoke("list_paper_sections", {"paper_id": 50})

    assert result == {
        "error": "paper_not_in_context_scope",
        "paper_id": 50,
        "details": [
            {
                "path": "paper_id",
                "message": (
                    "This paper is not in the current Workspace. Stop further paper "
                    "searches and section reads for it."
                ),
                "type": "business_rule",
            }
        ],
        "guidance": (
            "Tell the user: 该论文不在当前 Workspace；请先加入该 Workspace，"
            "并重新构建三级索引，然后再查询。"
        ),
    }
    assert "paper_not_in_context_scope" in conversations.TIERED_WORKSPACE_PROMPT
    assert "请先加入该 Workspace，并重新构建三级索引，然后再查询。" in (
        conversations.TIERED_WORKSPACE_PROMPT
    )


def test_workspace_scope_paper_section_listing_still_works(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(paper_tools, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(
        paper_tools,
        "workspace_contains_accessible_paper",
        lambda *_args: True,
    )
    monkeypatch.setattr(
        paper_tools,
        "read_paper_context_index",
        lambda *_args: {"status": "completed", "source_hash": "source-hash"},
    )
    monkeypatch.setattr(
        paper_tools,
        "list_paper_sections",
        lambda *_args: [{"section_id": "2", "title": "Method"}],
    )
    monkeypatch.setattr(
        paper_tools,
        "get_paper_record",
        lambda *_args: SimpleNamespace(title="In-scope paper"),
    )
    registry = build_agent_tool_registry(
        AgentToolContext(
            session_id="workspace-chat-in-scope-test",
            user_id=1,
            workspace_id="workspace-test",
        ),
        profile="normal",
    )

    assert registry.invoke("list_paper_sections", {"paper_id": 94}) == {
        "paper_id": 94,
        "paper_ref": "paper:94",
        "title": "In-scope paper",
        "sections": [{"section_id": "2", "title": "Method"}],
        "source_hash": "source-hash",
    }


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
