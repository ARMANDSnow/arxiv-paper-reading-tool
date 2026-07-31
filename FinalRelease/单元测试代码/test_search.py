"""Tests for app.services.search module."""
from __future__ import annotations

import pytest
from app.services.search import extract_snippet


class TestExtractSnippet:
    def test_basic_extraction(self):
        content = "This is a simple line of text."
        result = extract_snippet(content)
        assert "This is a simple line of text" in result

    def test_limit_enforced(self):
        content = "x" * 300
        result = extract_snippet(content)
        assert len(result) <= 150

    def test_skips_heading_lines(self):
        content = "# Title\nThis is the content."
        result = extract_snippet(content)
        assert "Title" not in result
        assert "This is the content" in result

    def test_skips_empty_lines(self):
        content = "\n\nActual content here.\n\n"
        result = extract_snippet(content)
        assert "Actual content here" in result

    def test_strips_list_prefix(self):
        content = "- Bullet point one\n- Bullet point two"
        result = extract_snippet(content)
        assert "Bullet point one Bullet point two" in result

    def test_empty_content(self):
        result = extract_snippet("")
        assert result == ""

    def test_only_headings(self):
        content = "# Title\n## Subtitle"
        result = extract_snippet(content)
        assert result == ""

    def test_multiple_lines(self):
        content = "Line one.\nLine two.\nLine three."
        result = extract_snippet(content)
        assert "Line one" in result
        assert "Line two" in result

    def test_custom_limit(self):
        content = "x" * 200
        result = extract_snippet(content, limit=50)
        assert len(result) <= 50