from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.app.db.schema import init_schema
from backend.app.repositories.projects import add_project_item, create_project
from backend.app.repositories.workspaces import create_workspace
from backend.app.services.agent.subagent.index_builder import (
    BuilderContext,
    BuilderToolRegistry,
    PaperIndexDraft,
)
from backend.app.services.context.indexes import (
    _match_v1_quote,
    _render_v1_markdown,
    get_current_paper_context_index,
    read_paper_context_index,
    render_workspace_context_index,
    serialize_paper_context_index,
    submit_paper_index_draft_v1,
)
from backend.app.services.context.specs import default_context_spec
from backend.app.services.conversations import _workspace_l2_system_context
from backend.tests.fixtures import populate_test_library


def _draft() -> dict[str, object]:
    return {
        "header": {"layer": None},
        "content": [{"title": "Topic", "quotes": ["A source sentence."]}],
    }


def test_submit_tool_error_can_be_retried() -> None:
    context = BuilderContext(
        database_path=Path(":memory:"),
        workspace_id="workspace-test",
        paper_id=1,
        user_id=1,
        source_hash="a" * 64,
    )

    class RetryRegistry(BuilderToolRegistry):
        def _submit(self, payload: PaperIndexDraft) -> dict[str, object]:
            if self.context.submission_attempt_count == 1:
                raise ValueError("no_valid_quotes")
            self.context.submitted = {"status": "completed"}
            return {"status": "completed"}

    tools = RetryRegistry(context)
    first = tools.invoke("submit_paper_index", _draft())
    second = tools.invoke("submit_paper_index", _draft())

    assert first == {"error": "no_valid_quotes"}
    assert second == {"status": "completed"}
    assert context.submission_attempt_count == 2
    assert context.last_submission_error == "no_valid_quotes"
    assert context.submitted == {"status": "completed"}


def test_submit_tool_returns_safe_validation_details() -> None:
    context = BuilderContext(
        database_path=Path(":memory:"),
        workspace_id="workspace-test",
        paper_id=1,
        user_id=1,
        source_hash="a" * 64,
    )
    result = BuilderToolRegistry(context).invoke(
        "submit_paper_index",
        {"index": _draft()},
    )

    assert result["error"] == "tool_input_invalid"
    assert result["details"] == [
        {
            "path": "header",
            "message": "Field required",
            "type": "missing",
        },
        {
            "path": "content",
            "message": "Field required",
            "type": "missing",
        },
        {
            "path": "index",
            "message": "Extra inputs are not permitted",
            "type": "extra_forbidden",
        },
    ]
    assert "A source sentence." not in repr(result)
    assert context.submission_attempt_count == 1


def test_v1_quote_matching_allows_whitespace_only_normalization() -> None:
    sections = [
        {"section_id": "a", "content": "First source sentence."},
        {"section_id": "b", "content": "Second   source\nsentence."},
        {
            "section_id": "c",
            "content": (
                "The original sentence includes a citation [7] in the middle "
                "and continues with its conclusion."
            ),
        },
    ]

    exact = _match_v1_quote(sections, "First source sentence.")
    assert exact is not None
    assert exact.quote == "First source sentence."
    assert exact.section_id == "a"
    assert exact.match_type == "exact"
    assert exact.match_score is None

    normalized = _match_v1_quote(sections, "Second source sentence.")
    assert normalized is not None
    assert normalized.quote == "Second   source\nsentence."
    assert normalized.section_id == "b"
    assert normalized.match_type == "normalized"
    assert normalized.match_score is None

    fuzzy = _match_v1_quote(
        sections,
        "The original sentence includes a citation in the middle and continues with its conclusion.",
    )
    assert fuzzy is not None
    assert fuzzy.quote == sections[2]["content"]
    assert fuzzy.section_id == "c"
    assert fuzzy.match_type == "fuzzy"
    assert fuzzy.match_score is not None
    assert fuzzy.match_score >= 95.0

    assert _match_v1_quote(sections, "Not in the paper.") is None


def test_v1_markdown_numbers_topics_and_quotes() -> None:
    markdown = _render_v1_markdown(
        {
            "Title": "Paper",
            "Year": "2026",
            "Venue": "arxiv",
            "Layer": "Not stated",
            "Problem": "Not stated",
            "Method": "Not stated",
            "Metric": "Not stated",
            "Benchmark": "Not stated",
            "Limitations": "Not stated",
        },
        [
            {"title": "First topic", "quotes": ["First quote.", "Second quote."]},
            {"title": "Second topic", "quotes": ["Third quote."]},
        ],
    )

    assert "(1.1) [原文] First quote." in markdown
    assert "(1.2) [原文] Second quote." in markdown
    assert "(2.1) [原文] Third quote." in markdown
    assert "## Overview" not in markdown
    assert "Abstract:" not in markdown


def test_serialized_l2_hides_legacy_abstract_header() -> None:
    serialized = serialize_paper_context_index(
        {
            "workspace_id": "workspace",
            "paper_id": 1,
            "header_json": json.dumps(
                {
                    "Title": "Paper",
                    "Year": "2026",
                    "Venue": "arXiv",
                    "Abstract": "Legacy abstract must not be exposed.",
                }
            ),
            "raw_markdown": json.dumps(
                {
                    "overview": "Legacy overview must not be exposed.",
                    "header": {},
                    "content": [],
                }
            ),
            "index_markdown": (
                "## Overview\n\nLegacy overview must not be exposed.\n\n"
                "## Header\n\nTitle: Paper\nAbstract: Legacy abstract must not be exposed.\n"
                "\n## Content\n"
            ),
        }
    )

    assert "Abstract" not in serialized["header"]
    assert "Abstract:" not in serialized["index_markdown"]
    assert '"overview"' not in serialized["raw_markdown"]
    assert "Legacy overview must not be exposed." not in serialized["index_markdown"]


def test_v1_submission_persists_server_resolved_quote_sources() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    conn.execute(
        """
        INSERT INTO users(id, name, username, password_hash, is_active)
        VALUES (1, 'Test User', 'test_user', '!unit-test-only', 1)
        """
    )
    paper_id, missing_paper_id, _ = populate_test_library(conn)
    source_hash = "a" * 64
    exact_source = "Exact source sentence from the first section is long enough."
    fuzzy_source = (
        "Second source sentence contains citation [7] and enough wording for fuzzy matching."
    )
    conn.execute(
        """
        UPDATE paper_documents
        SET source_hash = ?, content_markdown = ?, token_count = ?, status = 'completed'
        WHERE paper_id = ?
        """,
        (source_hash, f"{exact_source}\n\n{fuzzy_source}", 20, paper_id),
    )
    conn.execute("DELETE FROM paper_sections WHERE paper_id = ?", (paper_id,))
    conn.executemany(
        """
        INSERT INTO paper_sections(paper_id, section_id, title, content)
        VALUES (?, ?, ?, ?)
        """,
        [
            (paper_id, "first", "First", exact_source),
            (paper_id, "second", "Second", fuzzy_source),
        ],
    )
    project = create_project(conn, 1, "V1 quote source project", "test")
    add_project_item(conn, str(project["id"]), 1, "paper", paper_id=paper_id)
    add_project_item(conn, str(project["id"]), 1, "paper", paper_id=missing_paper_id)
    workspace = create_workspace(
        conn,
        user_id=1,
        title="V1 quote source workspace",
        description="test",
        project_id=str(project["id"]),
    )

    result = submit_paper_index_draft_v1(
        conn,
        workspace_id=str(workspace["id"]),
        paper_id=paper_id,
        user_id=1,
        expected_source_hash=source_hash,
        draft={
            "header": {"method": "Test"},
            "content": [
                {
                    "title": "Mixed sources",
                    "quotes": [
                        exact_source,
                        "Second source sentence contains citation and enough wording for fuzzy matching.",
                        "This quote does not exist in the paper.",
                    ],
                }
            ],
        },
    )

    assert result["status"] == "completed"
    raw = json.loads(str(result["raw_markdown"]))
    assert "overview" not in raw
    quotes = raw["content"][0]["quotes"]
    assert quotes[0] == {
        "text": exact_source,
        "section_id": "first",
        "match_type": "exact",
        "match_score": None,
    }
    assert quotes[1]["text"] == fuzzy_source
    assert quotes[1]["section_id"] == "second"
    assert quotes[1]["match_type"] == "fuzzy"
    assert isinstance(quotes[1]["match_score"], float)
    assert quotes[1]["match_score"] >= 95.0
    assert len(quotes) == 2
    assert "This quote does not exist" not in str(raw)
    assert "(1.1) [原文] Exact source sentence" in str(result["index_markdown"])
    assert "(1.2) [原文] Second source sentence" in str(result["index_markdown"])

    current = get_current_paper_context_index(
        conn, str(workspace["id"]), paper_id, 1
    )
    assert current["status"] == "completed"
    assert json.loads(str(current["raw_markdown"])) == raw
    readable = read_paper_context_index(conn, str(workspace["id"]), paper_id, 1)
    assert [entry["section_id"] for entry in readable["entries"]] == ["first", "second"]

    chat_context = _workspace_l2_system_context(
        conn,
        workspace_id=str(workspace["id"]),
        user_id=1,
    )
    assert f"Paper ID: {paper_id}" in chat_context
    assert "Mixed sources" in chat_context
    assert f'Section: first' in chat_context
    assert "Abstract:" not in chat_context
    assert "match_score" not in chat_context
    assert f"Paper {missing_paper_id}:" in chat_context
    assert "Papers without an available L2 index:" in chat_context


def test_l1_uses_global_overview_without_l2_or_abstract_fallbacks() -> None:
    spec = default_context_spec(workspace_title="Overview workspace")
    common = {
        "source_hash": "a" * 64,
        "evidence": [],
        "header": {
            "Title": "Paper",
            "Layer": "Not stated",
            "Problem": "Identify the paper's central problem.",
            "Method": "Apply the paper's method.",
            "Metric": "Not stated",
            "Benchmark": "Not stated",
            "Limitations": "Not stated",
        },
    }
    markdown = render_workspace_context_index(
        workspace_title="Overview workspace",
        workspace_fingerprint="fingerprint",
        spec=spec,
        paper_indexes=[
            {
                **common,
                "paper_id": 1,
                "l1_overview": "The global L1 overview is the only paper overview.",
                "raw_markdown": json.dumps(
                    {
                        "content": [
                            {"title": "Main method", "quotes": []},
                            {"title": "Evaluation", "quotes": []},
                        ],
                    }
                ),
            },
            {
                **common,
                "paper_id": 2,
                "l1_overview": "",
                "raw_markdown": json.dumps({"header": {}, "content": []}),
            },
        ],
    )

    assert "Overview: The global L1 overview is the only paper overview." in markdown
    assert "Topics: Main method; Evaluation" in markdown
    assert "Overview: Not available" in markdown
    assert "\nProblem:" not in markdown
    assert "\nMethod:" not in markdown
