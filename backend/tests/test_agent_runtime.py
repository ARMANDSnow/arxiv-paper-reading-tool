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
from backend.app.services.conversations import build_model_messages, create_thread, prepare_run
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


def _tool_call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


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


def test_runtime_allows_retry_after_prerequisite_tool_errors() -> None:
    class SectionTools:
        def __init__(self) -> None:
            self.workspace_loaded = False
            self.paper_loaded = False
            self.section_attempts = 0

        def schemas(self) -> list[dict[str, Any]]:
            return []

        def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            if name == "read_workspace_index":
                self.workspace_loaded = True
                return {"status": "completed"}
            if name == "read_paper_index":
                assert self.workspace_loaded
                self.paper_loaded = True
                return {"status": "completed"}
            assert name == "read_paper_section"
            assert arguments == {"paper_ref": "paper:94", "section_id": "9.3"}
            self.section_attempts += 1
            if not self.workspace_loaded:
                return {"error": "read_workspace_index_first"}
            if not self.paper_loaded:
                return {"error": "read_paper_index_first"}
            return {"section_id": "9.3", "content": "Full section text."}

    client = FakeClient(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call(
                        "section-before-l1",
                        "read_paper_section",
                        '{"paper_ref":"paper:94","section_id":"9.3"}',
                    )
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("l1", "read_workspace_index", "{}")],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call(
                        "section-before-l2",
                        "read_paper_section",
                        '{"paper_ref":"paper:94","section_id":"9.3"}',
                    )
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call("l2", "read_paper_index", '{"paper_ref":"paper:94"}')
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    _tool_call(
                        "section-ready",
                        "read_paper_section",
                        '{"paper_ref":"paper:94","section_id":"9.3"}',
                    )
                ],
            },
            {"role": "assistant", "content": "done"},
        ]
    )
    tools = SectionTools()
    events = list(
        run_agent(
            client=client,
            messages=[{"role": "user", "content": "Read section 9.3"}],
            tools=tools,
            limits=AgentRuntimeLimits(max_turns=6, max_seconds=10),
        )
    )

    completed = [event.data["result"] for event in events if event.kind == "tool_completed"]
    assert completed == [
        {"error": "read_workspace_index_first"},
        {"status": "completed"},
        {"error": "read_paper_index_first"},
        {"status": "completed"},
        {"section_id": "9.3", "content": "Full section text."},
    ]
    assert tools.section_attempts == 3


def test_runtime_still_blocks_a_third_successful_identical_call() -> None:
    class CountingEchoTools(EchoTools):
        def __init__(self) -> None:
            self.invocations = 0

        def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.invocations += 1
            return super().invoke(name, arguments)

    client = FakeClient(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("echo-1", "echo", '{"value":"same"}')],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("echo-2", "echo", '{"value":"same"}')],
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("echo-3", "echo", '{"value":"same"}')],
            },
            {"role": "assistant", "content": "done"},
        ]
    )
    tools = CountingEchoTools()
    events = list(
        run_agent(
            client=client,
            messages=[{"role": "user", "content": "Echo"}],
            tools=tools,
            limits=AgentRuntimeLimits(max_turns=4, max_seconds=10),
        )
    )

    completed = [event.data["result"] for event in events if event.kind == "tool_completed"]
    assert completed == [
        {"echo": "same"},
        {"echo": "same"},
        {"error": "repeated_tool_call"},
    ]
    assert tools.invocations == 2


def test_deep_research_registry_exposes_only_minimal_tools_and_loads_skill() -> None:
    context = AgentToolContext(session_id="session-1", user_id=1)
    registry = build_agent_tool_registry(context, profile="deep_research")
    names = [item["function"]["name"] for item in registry.schemas()]
    assert names == [
        "search_paper_from_arxiv",
        "read_paper_index",
        "read_abstract",
        "list_paper_sections",
        "read_paper_section",
        "load_skill",
    ]
    loaded = registry.invoke("load_skill", {"name": "paper_research"})
    assert loaded["name"] == "paper_research"
    assert loaded["version"] == "1"
    assert "fixed workflow" in loaded["content"]
    assert context.loaded_skills == {"paper_research"}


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


def _paper_context_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> int:
    database_path = tmp_path / "paper-context.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    get_settings.cache_clear()
    init_db(database_path)
    with connect(database_path) as conn:
        conn.execute(
            """
            INSERT INTO users(id, name, username, password_hash, is_active)
            VALUES (1, 'Paper User', 'paper_user', '!', 1)
            """
        )
        paper_id = add_test_paper(
            conn,
            source_id="paper-chat.00001",
            title="Paper Chat Context",
        )
        conn.commit()
    return paper_id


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
        assert "search_paper_from_workspace" not in [
            item["function"]["name"] for item in registry.schemas()
        ]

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


def test_paper_tool_chain_reads_only_the_bound_paper_without_indexes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_id = _paper_context_database(tmp_path, monkeypatch)
    try:
        context = AgentToolContext(session_id="paper-session", user_id=1, paper_id=paper_id)
        registry = build_agent_tool_registry(context, profile="normal")
        paper_ref = f"paper:{paper_id}"
        assert [item["function"]["name"] for item in registry.schemas()] == [
            "get_current_paper_overview",
            "read_current_paper_section",
        ]
        unavailable = registry.invoke("read_paper_index", {"paper_ref": paper_ref})
        assert unavailable["error"] == "unknown_tool"
        invalid = registry.invoke("get_current_paper_overview", {"paper_id": paper_id})
        assert invalid["error"] == "tool_input_invalid"

        overview = registry.invoke("get_current_paper_overview", {})
        assert overview["paper_ref"] == paper_ref
        assert overview["title"] == "Paper Chat Context"
        assert overview["abstract"]
        assert overview["sections"]
        assert overview["sections"][0]["title"] == "Paper Chat Context"

        section_id = overview["sections"][0]["section_id"]
        section = registry.invoke(
            "read_current_paper_section",
            {"section_id": section_id},
        )
        assert section["paper_ref"] == paper_ref
        assert section["content"].startswith("# Paper Chat Context")
        assert section["source_hash"] == overview["source_hash"]
        missing = registry.invoke(
            "read_current_paper_section",
            {"section_id": "missing-section"},
        )
        assert missing["error"] == "section_not_found"
    finally:
        get_settings.cache_clear()


def test_paper_chat_prompt_includes_trusted_identity_without_full_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_id = _paper_context_database(tmp_path, monkeypatch)
    try:
        with connect() as conn:
            thread = create_thread(conn, paper_id, user_id=1)
            run = prepare_run(
                conn,
                thread_id=str(thread["id"]),
                user_message={
                    "id": "paper-question",
                    "parent_id": None,
                    "content": "这篇论文讲什么？",
                },
                parent_message_id=None,
                assistant_message_id="paper-answer",
                source_message_id=None,
                user_id=1,
            )
            messages = build_model_messages(conn, run)

        system_prompt = str(messages[0]["content"])
        assert '"paper_ref":"paper:' + str(paper_id) + '"' in system_prompt
        assert '"title":"Paper Chat Context"' in system_prompt
        assert "get_current_paper_overview" in system_prompt
        assert "read_current_paper_section" in system_prompt
        assert "read_paper_index" not in system_prompt
        assert "The RAG method retrieves source passages" not in system_prompt
        assert messages[-1]["content"] == "这篇论文讲什么？"
    finally:
        get_settings.cache_clear()


def test_current_paper_tools_fail_closed_for_unready_or_inaccessible_paper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_id = _paper_context_database(tmp_path, monkeypatch)
    try:
        context = AgentToolContext(session_id="paper-session", user_id=1, paper_id=paper_id)
        registry = build_agent_tool_registry(context, profile="normal")
        with connect() as conn:
            conn.execute(
                "UPDATE paper_documents SET status = 'failed' WHERE paper_id = ?",
                (paper_id,),
            )
            conn.commit()
        unready = registry.invoke("get_current_paper_overview", {})
        assert unready["error"] == "paper_document_not_ready"

        with connect() as conn:
            conn.execute(
                "UPDATE paper_documents SET status = 'completed' WHERE paper_id = ?",
                (paper_id,),
            )
            conn.execute("UPDATE papers SET source = 'upload' WHERE id = ?", (paper_id,))
            conn.execute(
                """
                INSERT INTO paper_uploads(
                    paper_id, owner_user_id, visibility, provenance,
                    moderation_status, original_filename
                ) VALUES (?, 1, 'private', 'user_upload', 'unreviewed', 'private.pdf')
                """,
                (paper_id,),
            )
            conn.commit()
        inaccessible = build_agent_tool_registry(
            AgentToolContext(session_id="other-user", user_id=2, paper_id=paper_id),
            profile="normal",
        )
        denied = inaccessible.invoke("get_current_paper_overview", {})
        assert denied["error"] == "paper_not_found"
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
