"""Tests for app.services.documents module."""
from __future__ import annotations

import pytest
from app.services.documents import estimate_tokens, ParsedPaperDocument, DocumentStructureError


class TestEstimateTokens:
    def test_empty_string(self):
        assert estimate_tokens("") == 0

    def test_none_text(self):
        result = estimate_tokens("")
        assert result == 0

    def test_ascii_only(self):
        # 4 ASCII chars = 1 token approximate
        result = estimate_tokens("hello")
        assert result >= 1

    def test_non_ascii(self):
        # Each Chinese char = 1 token
        result = estimate_tokens("你好")
        assert result == 2

    def test_mixed_ascii_non_ascii(self):
        result = estimate_tokens("hello你好")
        # "hello": (5+3)//4 = 2, "你好": 2, total = 4
        assert result == 4

    def test_long_text(self):
        text = "a" * 400
        result = estimate_tokens(text)
        assert result == (400 + 3) // 4

    def test_always_at_least_one(self):
        result = estimate_tokens("a")
        assert result >= 1

    def test_only_chinese(self):
        result = estimate_tokens("你好世界")
        assert result == 4

    def test_spaces_and_punctuation(self):
        result = estimate_tokens("Hello, world!")
        assert result >= 1


class TestParsedPaperDocument:
    def test_create(self):
        doc = ParsedPaperDocument(
            parser_name="pypdf",
            parser_version="1.0",
            content_markdown="# Title\nContent",
            structure_json="{}",
            token_count=100,
        )
        assert doc.parser_name == "pypdf"
        assert doc.token_count == 100

    def test_immutable(self):
        doc = ParsedPaperDocument(
            parser_name="pypdf",
            parser_version="1.0",
            content_markdown="text",
            structure_json="{}",
            token_count=10,
        )
        with pytest.raises(Exception):
            doc.parser_name = "docling"


class TestDocumentStructureError:
    def test_is_runtime_error(self):
        err = DocumentStructureError("test error")
        assert isinstance(err, RuntimeError)

    def test_message(self):
        err = DocumentStructureError("specific error")
        assert str(err) == "specific error"