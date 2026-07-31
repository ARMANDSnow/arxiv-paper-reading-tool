"""Tests for app.services.context.specs module."""
from __future__ import annotations

import pytest
from app.services.context.specs import (
    WorkspaceIndexField,
    WorkspaceIndexSpec,
    HeaderFieldSpec,
    WorkspaceHeaderSpec,
    default_context_spec,
    validate_context_spec,
    context_spec_fields,
    canonical_json,
    content_hash,
    header_spec_from_context_spec,
    finalize_workspace_header_spec,
    _single_line,
    _header_field_key,
)


class TestWorkspaceIndexField:
    def test_valid_field(self):
        field = WorkspaceIndexField(
            key="problem",
            label="Problem",
            value_kind="short_text",
            description="The problem addressed",
        )
        assert field.key == "problem"

    def test_invalid_key_format(self):
        with pytest.raises(ValueError):
            WorkspaceIndexField(
                key="Invalid Key",
                label="Problem",
                value_kind="short_text",
                description="The problem",
            )

    def test_key_too_long(self):
        with pytest.raises(ValueError):
            WorkspaceIndexField(
                key="a" * 49,
                label="Problem",
                value_kind="short_text",
                description="The problem",
            )

    def test_empty_key(self):
        with pytest.raises(ValueError):
            WorkspaceIndexField(
                key="",
                label="Problem",
                value_kind="short_text",
                description="The problem",
            )

    def test_valid_value_kinds(self):
        for kind in ("short_text", "long_text", "tags"):
            field = WorkspaceIndexField(
                key="test",
                label="Test",
                value_kind=kind,
                description="Test field",
            )
            assert field.value_kind == kind

    def test_invalid_value_kind(self):
        with pytest.raises(ValueError):
            WorkspaceIndexField(
                key="test",
                label="Test",
                value_kind="invalid",
                description="Test field",
            )


class TestWorkspaceIndexSpec:
    def test_valid_default_spec(self):
        spec = default_context_spec()
        assert "title" in spec
        assert "fields" in spec
        assert "header_fields" in spec

    def test_minimum_fields_required(self):
        with pytest.raises(ValueError):
            WorkspaceIndexSpec(
                title="Test",
                description="Test",
                header_fields=[],
                fields=[
                    WorkspaceIndexField(
                        key="a", label="A", value_kind="short_text", description="A"
                    ),
                    WorkspaceIndexField(
                        key="b", label="B", value_kind="short_text", description="B"
                    ),
                ],
            )

    def test_duplicate_field_keys(self):
        with pytest.raises(ValueError):
            WorkspaceIndexSpec(
                title="Test",
                description="Test",
                header_fields=[
                    WorkspaceIndexField(
                        key="dup", label="Dup1", value_kind="short_text", description="D1"
                    ),
                ],
                fields=[
                    WorkspaceIndexField(
                        key="dup", label="Dup2", value_kind="short_text", description="D2"
                    ),
                    WorkspaceIndexField(
                        key="f2", label="F2", value_kind="short_text", description="F2"
                    ),
                ],
            )

    def test_too_many_fields(self):
        with pytest.raises(ValueError):
            WorkspaceIndexSpec(
                title="Test",
                description="Test",
                header_fields=[
                    WorkspaceIndexField(
                        key=f"k{i}", label=f"L{i}", value_kind="short_text", description=f"D{i}"
                    )
                    for i in range(5)
                ],
                fields=[
                    WorkspaceIndexField(
                        key=f"k{i+5}", label=f"L{i+5}", value_kind="short_text", description=f"D{i+5}"
                    )
                    for i in range(5)
                ],
            )


class TestHeaderFieldSpec:
    def test_valid_field(self):
        field = HeaderFieldSpec(
            key="year",
            label="Year",
            description="Publication year",
        )
        assert field.key == "year"

    def test_invalid_key(self):
        with pytest.raises(ValueError):
            HeaderFieldSpec(
                key="Not Valid",
                label="Year",
                description="Year",
            )


class TestWorkspaceHeaderSpec:
    def test_valid_spec(self):
        spec = WorkspaceHeaderSpec(
            fields=[
                HeaderFieldSpec(key="year", label="Year", description="Year"),
                HeaderFieldSpec(key="venue", label="Venue", description="Venue"),
                HeaderFieldSpec(key="method", label="Method", description="Method"),
                HeaderFieldSpec(key="metric", label="Metric", description="Metric"),
            ]
        )
        assert len(spec.fields) == 4

    def test_duplicate_labels(self):
        with pytest.raises(ValueError):
            WorkspaceHeaderSpec(
                fields=[
                    HeaderFieldSpec(key="a", label="Same", description="A"),
                    HeaderFieldSpec(key="b", label="Same", description="B"),
                    HeaderFieldSpec(key="c", label="C", description="C"),
                    HeaderFieldSpec(key="d", label="D", description="D"),
                ]
            )

    def test_duplicate_keys(self):
        with pytest.raises(ValueError):
            WorkspaceHeaderSpec(
                fields=[
                    HeaderFieldSpec(key="same", label="A", description="A"),
                    HeaderFieldSpec(key="same", label="B", description="B"),
                    HeaderFieldSpec(key="c", label="C", description="C"),
                    HeaderFieldSpec(key="d", label="D", description="D"),
                ]
            )

    def test_too_few_fields(self):
        with pytest.raises(ValueError):
            WorkspaceHeaderSpec(
                fields=[
                    HeaderFieldSpec(key="a", label="A", description="A"),
                    HeaderFieldSpec(key="b", label="B", description="B"),
                    HeaderFieldSpec(key="c", label="C", description="C"),
                ]
            )


class TestValidateContextSpec:
    def test_valid_default_spec(self):
        spec = default_context_spec()
        result = validate_context_spec(spec)
        assert result["title"] == "Workspace"

    def test_invalid_spec(self):
        with pytest.raises(ValueError):
            validate_context_spec({"title": "Bad"})

    def test_non_dict(self):
        with pytest.raises(ValueError):
            validate_context_spec("not a dict")


class TestContextSpecFields:
    def test_extracts_all_fields(self):
        spec = default_context_spec()
        fields = context_spec_fields(spec)
        assert len(fields) >= 6


class TestCanonicalJson:
    def test_simple_dict(self):
        result = canonical_json({"b": 2, "a": 1})
        assert '"a":1,"b":2' in result

    def test_chinese_characters(self):
        result = canonical_json({"name": "你好"})
        assert "你好" in result


class TestContentHash:
    def test_deterministic(self):
        h1 = content_hash({"a": 1, "b": 2})
        h2 = content_hash({"a": 1, "b": 2})
        assert h1 == h2

    def test_order_independent(self):
        h1 = content_hash({"a": 1, "b": 2})
        h2 = content_hash({"b": 2, "a": 1})
        assert h1 == h2

    def test_different_data(self):
        h1 = content_hash({"a": 1})
        h2 = content_hash({"a": 2})
        assert h1 != h2

    def test_hex_string(self):
        h = content_hash({"test": "value"})
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)


class TestSingleLine:
    def test_normalizes_whitespace(self):
        assert _single_line("hello   world") == "hello world"

    def test_strips(self):
        assert _single_line("  hello  ") == "hello"

    def test_newlines(self):
        assert _single_line("hello\nworld") == "hello world"


class TestHeaderFieldKey:
    def test_english_label(self):
        key = _header_field_key("Publication Year", 1)
        assert key == "publication_year" or key.startswith("field_")

    def test_chinese_label(self):
        key = _header_field_key("发表年份", 1)
        assert key.startswith("field_")

    def test_special_characters(self):
        key = _header_field_key("Method & Approach", 1)
        assert " " not in key


class TestFinalizeWorkspaceHeaderSpec:
    def test_valid_fields(self):
        result = finalize_workspace_header_spec({
            "fields": [
                {"label": "Year", "description": "Publication year"},
                {"label": "Venue", "description": "Publication venue"},
                {"label": "Method", "description": "Research method"},
                {"label": "Metric", "description": "Evaluation metric"},
            ]
        })
        assert len(result["fields"]) == 4

    def test_empty_label(self):
        with pytest.raises(ValueError):
            finalize_workspace_header_spec({
                "fields": [
                    {"label": "", "description": "Bad"},
                    {"label": "B", "description": "B"},
                    {"label": "C", "description": "C"},
                    {"label": "D", "description": "D"},
                ]
            })

    def test_duplicate_labels(self):
        with pytest.raises(ValueError):
            finalize_workspace_header_spec({
                "fields": [
                    {"label": "Same", "description": "A"},
                    {"label": "Same", "description": "B"},
                    {"label": "C", "description": "C"},
                    {"label": "D", "description": "D"},
                ]
            })

    def test_not_a_dict(self):
        with pytest.raises(ValueError):
            finalize_workspace_header_spec("not a dict")

    def test_missing_fields(self):
        with pytest.raises(ValueError):
            finalize_workspace_header_spec({})


class TestHeaderSpecFromContextSpec:
    def test_roundtrip(self):
        spec = default_context_spec()
        header = header_spec_from_context_spec(spec)
        assert "fields" in header
        assert len(header["fields"]) >= 6