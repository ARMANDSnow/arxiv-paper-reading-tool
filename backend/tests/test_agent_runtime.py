from __future__ import annotations

from typing import Any

from backend.app.services.agent_runtime import AgentRuntimeLimits, run_agent
from backend.app.services.agent_tools import AgentToolContext, build_agent_tool_registry
from backend.app.services.chat_parts import decode_parts, encode_parts, tool_call_part


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        *,
        timeout_seconds: float = 120,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        self.calls.append({"messages": list(messages), "tools": tools, "tool_choice": tool_choice})
        return self.responses.pop(0)


class EchoTools:
    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "Echo an input value.",
                    "parameters": {"type": "object", "properties": {"value": {"type": "string"}}},
                },
            }
        ]

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "echo"
        return {"echo": arguments["value"]}


def test_generic_agent_loop_appends_tool_observation_and_continues() -> None:
    client = FakeClient(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "echo", "arguments": '{"value":"hello"}'},
                    }
                ],
            },
            {"role": "assistant", "content": "done"},
        ]
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "generic"},
        {"role": "user", "content": "act"},
    ]
    events = list(
        run_agent(
            client=client,
            messages=messages,
            tools=EchoTools(),
            limits=AgentRuntimeLimits(max_turns=3, max_seconds=10),
        )
    )
    assert [event.kind for event in events] == ["tool_started", "tool_completed", "final"]
    assert events[1].data["result"] == {"echo": "hello"}
    assert events[2].data == {"content": "done", "stop_reason": "model_completed"}
    assert messages[-2] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "name": "echo",
        "content": '{"echo":"hello"}',
    }
    assert client.calls[1]["messages"][-1]["role"] == "tool"


def test_deep_research_registry_exposes_only_minimal_tools_and_loads_skill() -> None:
    context = AgentToolContext(session_id="session-1", user_id=1)
    registry = build_agent_tool_registry(context, profile="deep_research")
    names = [item["function"]["name"] for item in registry.schemas()]
    assert names == [
        "search_paper_from_workspace",
        "search_paper_from_arxiv",
        "read_abstract",
        "read_complete_paper",
        "load_skill",
    ]
    loaded = registry.invoke("load_skill", {"name": "paper_research"})
    assert loaded["name"] == "paper_research"
    assert loaded["version"] == "1"
    assert "fixed workflow" in loaded["content"]
    assert context.loaded_skills == {"paper_research"}


def test_chat_tool_part_round_trips_for_assistant_ui() -> None:
    part = tool_call_part(
        tool_call_id="call-1",
        tool_name="read_abstract",
        args={"paper_ref": "paper:1"},
        args_text='{"paper_ref":"paper:1"}',
        result={"title": "Paper"},
        duration_ms=12,
    )
    decoded = decode_parts(encode_parts([part]), "")
    assert decoded == [part]
