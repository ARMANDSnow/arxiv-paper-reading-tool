from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.schema import init_schema
from backend.app.repositories.projects import add_project_item, create_project
from backend.app.repositories.workspaces import create_workspace
from backend.app.services.agent.subagent.header_spec_designer import (
    SubmitWorkspaceHeaderSpecArgs,
    _field_coverage,
    _finalize_header_spec,
    prepare_workspace_header_spec_materials,
)
from backend.app.services.context.specs import (
    context_spec_from_header_spec,
    default_context_spec,
    finalize_workspace_header_spec,
    header_spec_from_context_spec,
)
from backend.tests.fixtures import populate_test_library


def _workspace_with_two_ready_papers(conn: sqlite3.Connection) -> tuple[str, list[int]]:
    conn.execute(
        """
        INSERT INTO users(id, name, username, password_hash, is_active)
        VALUES (1, 'Test User', 'test_user', '!unit-test-only', 1)
        """
    )
    paper_ids = populate_test_library(conn)[:2]
    project = create_project(conn, 1, "Header spec project", "test")
    for paper_id in paper_ids:
        add_project_item(conn, str(project["id"]), 1, "paper", paper_id=paper_id)
    workspace = create_workspace(
        conn,
        user_id=1,
        title="Header spec workspace",
        description="Compare two paper systems.",
        project_id=str(project["id"]),
    )
    return str(workspace["id"]), paper_ids


def test_prepare_workspace_header_spec_materials_includes_ready_paper_fragments() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    workspace_id, paper_ids = _workspace_with_two_ready_papers(conn)

    materials = prepare_workspace_header_spec_materials(
        conn,
        workspace_id=workspace_id,
        user_id=1,
    )

    assert materials["workspace"]["title"] == "Header spec workspace"
    assert [paper["paper_id"] for paper in materials["papers"]] == paper_ids
    for paper in materials["papers"]:
        assert paper["title"]
        assert paper["abstract"]
        assert paper["fragments"]
        fragment = paper["fragments"][0]
        assert {"section_id", "section_title", "hit_categories", "text"} <= set(fragment)
        assert len(fragment["text"]) <= 1_500


def test_finalize_workspace_header_spec_generates_unique_keys_and_validates_labels() -> None:
    payload = SubmitWorkspaceHeaderSpecArgs.model_validate(
        {
            "fields": [
                {"label": "Management Space", "description": "Where the mechanism runs."},
                {"label": "Hotness Detection", "description": "How hot data is identified."},
                {"label": "Migration Policy", "description": "How data moves between tiers."},
                {"label": "Main Results", "description": "Principal quantitative outcomes."},
            ]
        }
    )

    spec = _finalize_header_spec(payload)

    assert [field["key"] for field in spec["fields"]] == [
        "management_space",
        "hotness_detection",
        "migration_policy",
        "main_results",
    ]
    with pytest.raises(ValueError, match="duplicate_label"):
        _finalize_header_spec(
            SubmitWorkspaceHeaderSpecArgs.model_validate(
                {
                    "fields": [
                        {"label": "Method", "description": "A"},
                        {"label": " method ", "description": "B"},
                        {"label": "Metric", "description": "C"},
                        {"label": "Results", "description": "D"},
                    ]
                }
            )
        )


def test_field_coverage_uses_material_categories() -> None:
    fields = [
        {"key": "method", "label": "Method", "description": "Extract the proposed method."},
        {"key": "results", "label": "Main Results", "description": "Extract performance results."},
    ]
    papers = [
        {
            "paper_id": 1,
            "abstract": "",
            "fragments": [{"hit_categories": ["method", "result"], "text": "The method improves latency."}],
        },
        {
            "paper_id": 2,
            "abstract": "",
            "fragments": [{"hit_categories": ["method"], "text": "We propose an approach."}],
        },
    ]

    coverage = _field_coverage(fields, papers)

    assert coverage[0]["paper_count"] == 2
    assert coverage[1]["paper_count"] == 1


def test_default_header_spec_reuses_the_existing_default_context_spec() -> None:
    context_spec = default_context_spec(
        workspace_title="Default header workspace",
        workspace_description="test",
    )
    header_spec = header_spec_from_context_spec(context_spec)

    assert [field["key"] for field in header_spec["fields"]] == [
        "layer",
        "problem",
        "method",
        "metric",
        "benchmark",
        "limitations",
    ]
    assert context_spec_from_header_spec(
        header_spec,
        workspace_title="Default header workspace",
        workspace_description="test",
    ) == context_spec


def test_custom_header_spec_generates_keys_and_fills_empty_descriptions() -> None:
    spec = finalize_workspace_header_spec(
        {
            "fields": [
                {"label": "Hardware Platform", "description": ""},
                {"label": "Optimization Target", "description": "Extract the bottleneck."},
                {"label": "Evaluation Setup", "description": "Extract the setup."},
                {"label": "Main Results", "description": "Extract the key result."},
            ]
        }
    )

    assert [field["key"] for field in spec["fields"]] == [
        "hardware_platform",
        "optimization_target",
        "evaluation_setup",
        "main_results",
    ]
    assert spec["fields"][0]["description"] == (
        'Extract the information corresponding to "Hardware Platform" from the paper.'
    )


def test_custom_header_spec_enforces_bounds_and_handles_non_ascii_labels() -> None:
    with pytest.raises(ValueError, match="at least 4"):
        finalize_workspace_header_spec(
            {
                "fields": [
                    {"label": "One"},
                    {"label": "Two"},
                    {"label": "Three"},
                ]
            }
        )

    with pytest.raises(ValueError, match="at most 8"):
        finalize_workspace_header_spec(
            {
                "fields": [
                    {"label": f"Field {index}"}
                    for index in range(9)
                ]
            }
        )

    spec = finalize_workspace_header_spec(
        {
            "fields": [
                {"label": "研究问题"},
                {"label": "核心方法"},
                {"label": "实验设置"},
                {"label": "主要结论"},
            ]
        }
    )

    assert [field["label"] for field in spec["fields"]] == [
        "研究问题",
        "核心方法",
        "实验设置",
        "主要结论",
    ]
    assert len({field["key"] for field in spec["fields"]}) == 4
    assert all(field["key"].startswith("field_") for field in spec["fields"])
    assert all(field["description"] for field in spec["fields"])
