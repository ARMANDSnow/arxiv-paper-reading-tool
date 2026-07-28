import json
import sqlite3

from backend.app.database import init_schema
from backend.app.services.agent.tools.legacy import PaperToolbox, ToolInputError
from backend.app.services.agent.subagent.qa import run_qa_agent
from backend.tests.fixtures import populate_test_library


def seeded_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    populate_test_library(conn)
    return conn


class ScriptedToolCallingLLM:
    def __init__(self) -> None:
        self.turn = 0

    def chat(self, messages, tools=None, tool_choice=None):
        self.turn += 1
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "search-1",
                        "type": "function",
                        "function": {
                            "name": "search_metadata",
                            "arguments": json.dumps(
                                {"query": "RAG Evidence Grounding", "limit": 10}
                            ),
                        },
                    }
                ],
            }
        if self.turn == 2:
            search_payload = json.loads(messages[-1]["content"])
            selected = [
                item
                for item in search_payload["items"]
                if item["processing_status"] == "processed"
            ][:2]
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"sections-{index}",
                        "type": "function",
                        "function": {
                            "name": "list_sections",
                            "arguments": json.dumps(
                                {"paper_ids": [item["paper_id"]], "limit": 1}
                            ),
                        },
                    }
                    for index, item in enumerate(selected, start=1)
                ],
            }
        if self.turn == 3:
            catalogs = [
                json.loads(message["content"])
                for message in messages
                if message.get("role") == "tool"
                and message.get("tool_call_id", "").startswith("sections-")
            ]
            selected_sections = [
                catalog["items"][0] for catalog in catalogs if catalog["items"]
            ]
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"read-{index}",
                        "type": "function",
                        "function": {
                            "name": "read_section",
                            "arguments": json.dumps(
                                {
                                    "paper_id": section["paper_id"],
                                    "section_id": section["section_id"],
                                }
                            ),
                        },
                    }
                    for index, section in enumerate(selected_sections, start=1)
                ],
            }
        return {
            "role": "assistant",
            "content": json.dumps(
                {
                    "answer": "两篇论文都强调可追溯证据 [S1][S2]。",
                    "citation_ids": ["S1", "S2"],
                    "confidence": 0.82,
                },
                ensure_ascii=False,
            ),
        }


def test_real_agent_state_machine_reads_cross_paper_sections_and_filters_citations():
    conn = seeded_db()
    result = run_qa_agent(conn, "比较 RAG 的证据策略", client=ScriptedToolCallingLLM())

    assert result["execution"]["mode"] == "agentic_real"
    assert result["execution"]["status"] == "completed"
    assert result["execution"]["tool_call_count"] == 5
    assert len({item["paper_id"] for item in result["citations"]}) == 2
    assert [item["evidence_id"] for item in result["citations"]] == ["S1", "S2"]


def test_toolbox_rejects_out_of_scope_and_unknown_section():
    conn = seeded_db()
    paper_ids = [
        row["id"] for row in conn.execute("SELECT id FROM papers ORDER BY id LIMIT 2").fetchall()
    ]
    toolbox = PaperToolbox(conn, [paper_ids[0]])

    assert toolbox.list_sections(paper_ids=[]) == {"items": [], "count": 0}

    try:
        toolbox.list_sections(paper_ids=[paper_ids[1]])
    except ToolInputError as exc:
        assert str(exc) == "paper_out_of_scope"
    else:
        raise AssertionError("out-of-scope section catalog must fail")

    try:
        toolbox.read_section(paper_ids[0], "missing")
    except ToolInputError as exc:
        assert str(exc) == "section_not_found"
    else:
        raise AssertionError("unknown section must fail")

    assert toolbox.citations([]) == []


class PrematureAnswerLLM:
    def chat(self, messages, tools=None, tool_choice=None):
        return {"role": "assistant", "content": '{"answer":"猜测","citation_ids":[],"confidence":0.9}'}


def test_agent_refuses_answer_when_model_never_reads_a_section():
    conn = seeded_db()
    result = run_qa_agent(conn, "没有检索就回答", client=PrematureAnswerLLM())

    assert result["execution"]["status"] == "failed"
    assert result["execution"]["stop_reason"] == "no_opened_evidence"
    assert result["citations"] == []


class MetadataOnlyThenFinalLLM:
    def __init__(self):
        self.turn = 0

    def chat(self, messages, tools=None, tool_choice=None):
        self.turn += 1
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "metadata-1",
                        "type": "function",
                        "function": {
                            "name": "search_metadata",
                            "arguments": json.dumps({"query": "", "limit": 20}, ensure_ascii=False),
                        },
                    }
                ],
            }
        if self.turn == 2:
            return {
                "role": "assistant",
                "content": '{"answer":"仅凭元数据回答","citation_ids":[],"confidence":0.8}',
            }
        return {
            "role": "assistant",
            "content": json.dumps(
                {
                    "answer": "编排器补全了两篇论文的证据 [S1][S2]。",
                    "citation_ids": ["S1", "S2"],
                    "confidence": 0.76,
                },
                ensure_ascii=False,
            ),
        }


def test_agent_recovers_when_model_stops_after_metadata_search():
    conn = seeded_db()
    result = run_qa_agent(conn, "比较 RAG Evidence Grounding", client=MetadataOnlyThenFinalLLM())

    assert result["execution"]["status"] == "completed"
    assert result["execution"]["stop_reason"] == "evidence_recovery_final"
    assert result["execution"]["tool_call_count"] == 5
    assert len({item["paper_id"] for item in result["citations"]}) == 2
    assert [item["evidence_id"] for item in result["citations"]] == ["S1", "S2"]


class InvalidCitationLLM(ScriptedToolCallingLLM):
    def chat(self, messages, tools=None, tool_choice=None):
        if self.turn < 3:
            return super().chat(messages, tools, tool_choice)
        self.turn += 1
        return {
            "role": "assistant",
            "content": json.dumps(
                {"answer": "伪造引用 [S999]", "citation_ids": ["S999"], "confidence": 0.99},
                ensure_ascii=False,
            ),
        }


def test_invalid_answer_citation_triggers_grounded_fallback():
    conn = seeded_db()
    result = run_qa_agent(conn, "比较 RAG", client=InvalidCitationLLM())

    assert result["execution"]["status"] == "fallback"
    assert result["execution"]["stop_reason"] == "citation_validation_fallback"
    assert "S999" not in result["answer"]
    assert result["citations"]


class FourCallsLLM:
    def __init__(self):
        self.turn = 0
        self.section = None

    def chat(self, messages, tools=None, tool_choice=None):
        self.turn += 1
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "search",
                        "type": "function",
                        "function": {
                            "name": "search_metadata",
                            "arguments": '{"query":"RAG","limit":8}',
                        },
                    }
                ],
            }
        if self.turn == 2:
            payload = json.loads(messages[-1]["content"])
            paper_id = payload["items"][0]["paper_id"]
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "sections",
                        "type": "function",
                        "function": {
                            "name": "list_sections",
                            "arguments": json.dumps({"paper_ids": [paper_id], "limit": 1}),
                        },
                    }
                ],
            }
        if self.turn == 3:
            catalog = json.loads(messages[-1]["content"])
            self.section = catalog["items"][0]
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"read-{index}",
                        "type": "function",
                        "function": {
                            "name": "read_section",
                            "arguments": json.dumps(
                                {
                                    "paper_id": self.section["paper_id"],
                                    "section_id": self.section["section_id"],
                                    "max_chars": 8_000 + index,
                                }
                            ),
                        },
                    }
                    for index in range(1, 5)
                ],
            }
        tool_responses = [
            item
            for item in messages
            if item.get("role") == "tool"
            and item.get("tool_call_id", "").startswith("read-")
        ]
        assert [item["tool_call_id"] for item in tool_responses] == [
            "read-1",
            "read-2",
            "read-3",
            "read-4",
        ]
        assert json.loads(tool_responses[-1]["content"])["error"] == "tool_budget_exceeded"
        return {
            "role": "assistant",
            "content": json.dumps(
                {
                    "answer": "已完成引用 [S1][S2][S3]。",
                    "citation_ids": ["S1", "S2", "S3"],
                    "confidence": 0.7,
                },
                ensure_ascii=False,
            ),
        }


def test_per_turn_budget_pairs_every_declared_tool_call_before_finalizing():
    conn = seeded_db()
    result = run_qa_agent(conn, "RAG", client=FourCallsLLM())

    assert result["execution"]["status"] == "completed"
    assert result["execution"]["tool_call_count"] == 5
    assert len(result["citations"]) == 3
