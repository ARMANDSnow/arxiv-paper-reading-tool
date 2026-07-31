"""Tests for app.services.library module."""
from __future__ import annotations

import pytest
from app.services.library import _parse_json
from app.services.llm import LLMServiceError


class TestParseJson:
    def test_valid_json(self):
        result = _parse_json('{"key": "value"}')
        assert result == {"key": "value"}

    def test_json_with_markdown_fence(self):
        result = _parse_json('```json\n{"key": "value"}\n```')
        assert result == {"key": "value"}

    def test_json_with_extra_text(self):
        result = _parse_json('Some text {"key": "value"} more text')
        assert result == {"key": "value"}

    def test_json_with_extra_text_only_before(self):
        result = _parse_json('prefix {"key": "value"}')
        assert result == {"key": "value"}

    def test_json_with_extra_text_only_after(self):
        result = _parse_json('{"key": "value"} suffix')
        assert result == {"key": "value"}

    def test_nested_json(self):
        result = _parse_json('{"outer": {"inner": "value"}}')
        assert result == {"outer": {"inner": "value"}}

    def test_json_with_array(self):
        result = _parse_json('{"items": [1, 2, 3]}')
        assert result == {"items": [1, 2, 3]}

    def test_json_with_chinese(self):
        result = _parse_json('{"reason": "这是理由"}')
        assert result == {"reason": "这是理由"}

    def test_empty_string(self):
        with pytest.raises(LLMServiceError):
            _parse_json("")

    def test_no_braces(self):
        with pytest.raises(LLMServiceError):
            _parse_json("no json here")

    def test_malformed_json(self):
        with pytest.raises(LLMServiceError):
            _parse_json('{"key": invalid}')

    def test_array_not_object(self):
        with pytest.raises(LLMServiceError):
            _parse_json("[1, 2, 3]")

    def test_string_not_object(self):
        with pytest.raises(LLMServiceError):
            _parse_json('"just a string"')

    def test_nested_braces(self):
        result = _parse_json('{"a": {"b": {"c": 1}}}')
        assert result == {"a": {"b": {"c": 1}}}

    def test_number_values(self):
        result = _parse_json('{"int": 42, "float": 3.14}')
        assert result == {"int": 42, "float": 3.14}

    def test_boolean_values(self):
        result = _parse_json('{"active": true, "deleted": false}')
        assert result == {"active": True, "deleted": False}

    def test_null_value(self):
        result = _parse_json('{"key": null}')
        assert result == {"key": None}