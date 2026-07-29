from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.config import get_settings
from backend.app.database import connect, init_db
from backend.app.repositories.projects import add_project_item, create_project
from backend.app.repositories.workspaces import create_workspace
from backend.app.services.agent.runtime import AgentRuntimeLimits, run_agent
from backend.app.services.agent.tools import AgentToolContext, build_agent_tool_registry
from backend.app.services.chat_parts import decode_parts, encode_parts, tool_call_part
from backend.app.services.context.indexes import build_workspace_context_index
from backend.tests.fixtures import add_test_paper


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
        "search_paper_from_arxiv",
        "load_skill",
    ]
    loaded = registry.invoke("load_skill", {"name": "paper_research"})
    assert loaded["name"] == "paper_research"
    assert loaded["version"] == "1"
    assert "fixed workflow" in loaded["content"]
    assert context.loaded_skills == {"paper_research"}


def test_single_paper_registry_exposes_no_tools() -> None:
    context = AgentToolContext(session_id="paper-session", user_id=1, paper_id=1)
    registry = build_agent_tool_registry(context, profile="normal")
    assert registry.schemas() == []

    legacy_hybrid_context = AgentToolContext(
        session_id="legacy-paper-session",
        user_id=1,
        paper_id=1,
        workspace_id="workspace-legacy",
    )
    assert build_agent_tool_registry(legacy_hybrid_context, profile="normal").schemas() == []


def test_single_paper_agent_call_omits_tool_parameters() -> None:
    client = FakeClient([{"role": "assistant", "content": "直接基于论文全文回答。"}])
    context = AgentToolContext(session_id="paper-session", user_id=1, paper_id=1)
    registry = build_agent_tool_registry(context, profile="normal")

    events = list(
        run_agent(
            client=client,
            messages=[
                {"role": "system", "content": "论文全文"},
                {"role": "user", "content": "解释方法。"},
            ],
            tools=registry,
        )
    )

    assert events[-1].kind == "final"
    assert client.calls[0]["tools"] is None
    assert client.calls[0]["tool_choice"] is None


def test_workspace_registry_keeps_tiered_context_tools() -> None:
    context = AgentToolContext(
        session_id="workspace-session",
        user_id=1,
        workspace_id="workspace-1",
    )
    registry = build_agent_tool_registry(context, profile="normal")
    names = [item["function"]["name"] for item in registry.schemas()]
    assert names == [
        "search_paper_from_workspace",
        "read_workspace_index",
        "read_paper_index",
        "read_abstract",
        "list_paper_sections",
        "read_paper_section",
    ]


def _tiered_context_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, int]:
    database_path = tmp_path / "tiered-context.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    get_settings.cache_clear()
    init_db(database_path)
    with connect(database_path) as conn:
        conn.execute(
            """
            INSERT INTO users(id, name, username, password_hash, is_active)
            VALUES (1, 'Tiered User', 'tiered_user', '!', 1)
            """
        )
        paper_id = add_test_paper(
            conn,
            source_id="tiered.00001",
            title="Tiered Context Paper",
        )
        conn.commit()
        project = create_project(conn, 1, "Tiered Project", "Build and read context tiers")
        add_project_item(conn, str(project["id"]), 1, "paper", paper_id=paper_id)
        workspace = create_workspace(
            conn,
            user_id=1,
            title="Tiered Workspace",
            description="A test workspace",
            project_id=str(project["id"]),
        )
        built = build_workspace_context_index(conn, str(workspace["id"]), 1)
        assert built["status"] == "completed"
    return str(workspace["id"]), paper_id


def test_workspace_tool_chain_reads_real_l1_l2_l3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, paper_id = _tiered_context_database(tmp_path, monkeypatch)
    try:
        context = AgentToolContext(
            session_id="workspace-session",
            user_id=1,
            workspace_id=workspace_id,
        )
        registry = build_agent_tool_registry(context, profile="normal")
        paper_ref = f"paper:{paper_id}"

        assert registry.invoke("read_paper_index", {"paper_ref": paper_ref}) == {
            "error": "read_workspace_index_first"
        }
        assert registry.invoke(
            "read_paper_section",
            {"paper_ref": paper_ref, "section_id": "u1"},
        ) == {"error": "read_workspace_index_first"}

        l1 = registry.invoke("read_workspace_index", {})
        assert l1["status"] == "completed"
        assert "Workspace Context Index" in l1["markdown"]
        assert f"Paper-Ref: paper:{paper_id}" in l1["markdown"]

        l2 = registry.invoke("read_paper_index", {"paper_ref": paper_ref})
        assert l2["status"] == "completed"
        assert "## Header" in l2["index_markdown"]
        assert l2["entries"]

        listed = registry.invoke("list_paper_sections", {"paper_ref": paper_ref})
        assert listed["source_hash"] == l2["source_hash"]
        assert listed["sections"] == [{"section_id": l2["entries"][0]["section_id"]}]

        section_id = l2["entries"][0]["section_id"]
        l3 = registry.invoke(
            "read_paper_section",
            {"paper_ref": paper_ref, "section_id": section_id},
        )
        assert l3["section_id"] == section_id
        assert l3["content"].startswith("# Tiered Context Paper")
        assert l3["source_hash"] == l2["source_hash"]
    finally:
        get_settings.cache_clear()


def test_paper_tool_chain_requires_l2_before_l3_on_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, paper_id = _tiered_context_database(tmp_path, monkeypatch)
    try:
        context = AgentToolContext(
            session_id="workspace-paper-session",
            user_id=1,
            workspace_id=workspace_id,
        )
        registry = build_agent_tool_registry(context, profile="normal")
        paper_ref = f"paper:{paper_id}"
        assert registry.invoke(
            "read_paper_section",
            {"paper_ref": paper_ref, "section_id": "u1"},
        ) == {"error": "read_workspace_index_first"}

        l1 = registry.invoke("read_workspace_index", {})
        assert l1["status"] == "completed"
        l2 = registry.invoke("read_paper_index", {"paper_ref": paper_ref})
        assert l2["status"] == "completed"
        section_id = l2["entries"][0]["section_id"]
        l3 = registry.invoke(
            "read_paper_section",
            {"paper_ref": paper_ref, "section_id": section_id},
        )
        assert l3["content"].startswith("# Tiered Context Paper")
    finally:
        get_settings.cache_clear()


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
