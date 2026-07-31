"""Tests for app.services.text_utils module."""
from __future__ import annotations

import pytest
from app.services.text_utils import normalize_text, tokenize, keyword_score


class TestNormalizeText:
    def test_lowercase(self):
        assert normalize_text("Hello World") == "hello world"

    def test_extra_whitespace(self):
        assert normalize_text("  hello   world  ") == "hello world"

    def test_tabs_and_newlines(self):
        assert normalize_text("hello\tworld\nfoo") == "hello world foo"

    def test_empty_string(self):
        assert normalize_text("") == ""

    def test_only_whitespace(self):
        assert normalize_text("   ") == ""


class TestTokenize:
    def test_english_words(self):
        assert tokenize("hello world") == ["hello", "world"]

    def test_chinese_characters(self):
        result = tokenize("你好世界")
        assert "你" in result
        assert "好" in result
        assert "世" in result
        assert "界" in result

    def test_mixed_english_chinese(self):
        result = tokenize("hello 世界")
        assert "hello" in result
        assert "世" in result
        assert "界" in result

    def test_numbers_and_symbols(self):
        assert tokenize("test-123_v2") == ["test-123_v2"]

    def test_hyphenated_words(self):
        result = tokenize("state-of-the-art")
        assert "state-of-the-art" in result

    def test_empty_string(self):
        assert tokenize("") == []

    def test_only_whitespace(self):
        assert tokenize("   ") == []

    def test_special_characters(self):
        result = tokenize("@#$%^")
        assert result == []

    def test_punctuation_stripped(self):
        result = tokenize("hello, world!")
        assert "hello" in result
        assert "world" in result


class TestKeywordScore:
    def test_exact_match(self):
        assert keyword_score("hello", "hello world") == 1.0

    def test_partial_match(self):
        assert keyword_score("hello world", "hello foo") == 0.5

    def test_no_match(self):
        assert keyword_score("xyz", "hello world") == 0.0

    def test_empty_query(self):
        assert keyword_score("", "hello world") == 0.0

    def test_empty_text(self):
        assert keyword_score("hello", "") == 0.0

    def test_case_insensitive(self):
        assert keyword_score("HELLO", "hello world") == 1.0

    def test_chinese_query(self):
        result = keyword_score("你好", "你好世界")
        assert result == 1.0

    def test_multiple_tokens_match(self):
        assert keyword_score("hello world foo", "hello world bar") == 2.0 / 3.0

    def test_single_token_full_match(self):
        assert keyword_score("test", "test") == 1.0

    def test_substring_match(self):
        # "hel" is a token -> check if "hel" is in "hello world" (True)
        assert keyword_score("hel", "hello world") == 1.0