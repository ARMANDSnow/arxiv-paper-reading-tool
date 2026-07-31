"""Tests for app.services.paper_sections module."""
from __future__ import annotations

import pytest
from app.services.paper_sections import (
    PaperSection,
    normalize_section_id,
    extract_paper_sections,
    find_quote,
)


class TestNormalizeSectionId:
    def test_simple_number(self):
        assert normalize_section_id("1") == "1"

    def test_nested_number(self):
        assert normalize_section_id("1.2") == "1.2"

    def test_with_section_prefix(self):
        assert normalize_section_id("Section 3.1") == "3.1"

    def test_with_section_prefix_short(self):
        assert normalize_section_id("Sec. 2.3") == "2.3"

    def test_with_section_symbol(self):
        assert normalize_section_id("\u00a72.1") == "2.1"

    def test_roman_numeral(self):
        assert normalize_section_id("IV") == "iv"

    def test_letter(self):
        assert normalize_section_id("A") == "a"

    def test_with_trailing_period(self):
        assert normalize_section_id("1.") == "1"

    def test_with_trailing_paren(self):
        assert normalize_section_id("1.2)") == "1.2"

    def test_hyphen_to_dot(self):
        assert normalize_section_id("1-2") == "1.2"

    def test_spaces_removed(self):
        assert normalize_section_id("1. 2") == "1.2"

    def test_empty_string(self):
        result = normalize_section_id("")
        assert result == ""


class TestPaperSection:
    def test_create_section(self):
        section = PaperSection(section_id="1", title="Introduction", content="Hello")
        assert section.section_id == "1"
        assert section.title == "Introduction"
        assert section.content == "Hello"

    def test_immutable(self):
        section = PaperSection(section_id="1", title="Intro", content="Text")
        with pytest.raises(Exception):
            section.section_id = "2"


class TestExtractPaperSections:
    def test_single_heading(self):
        markdown = "## Introduction\nThis is the intro."
        sections = extract_paper_sections(markdown)
        assert len(sections) == 1
        assert sections[0].title == "Introduction"

    def test_multiple_headings(self):
        markdown = "## Introduction\nIntro text.\n\n## Methods\nMethods text.\n\n## Results\nResults text."
        sections = extract_paper_sections(markdown)
        assert len(sections) >= 3

    def test_empty_markdown(self):
        assert extract_paper_sections("") == []

    def test_no_headings(self):
        markdown = "This is just plain text with no headings."
        sections = extract_paper_sections(markdown)
        assert len(sections) == 1
        assert sections[0].section_id == "body"

    def test_numbered_headings(self):
        markdown = "## 1. Introduction\nIntro text.\n\n## 2. Methods\nMethods text."
        sections = extract_paper_sections(markdown)
        assert len(sections) == 2

    def test_crlf_line_endings(self):
        markdown = "## Intro\r\n## Body\r\nContent"
        sections = extract_paper_sections(markdown)
        assert len(sections) == 2

    def test_unlabeled_content_before_first_heading(self):
        markdown = "Pre-content\n\n## Introduction\nIntro text."
        sections = extract_paper_sections(markdown)
        assert any(s.section_id.startswith("u") for s in sections)

    def test_deep_headings(self):
        markdown = "### Subsection\nContent here."
        sections = extract_paper_sections(markdown)
        assert len(sections) == 1

    def test_known_unnumbered_abstract(self):
        markdown = "## Abstract\nAbstract text.\n\n## Introduction\nIntro text."
        sections = extract_paper_sections(markdown)
        assert sections[0].title == "Abstract"

    def test_known_unnumbered_references(self):
        markdown = "## References\nRef text."
        sections = extract_paper_sections(markdown)
        assert sections[0].title == "References" or sections[0].section_id == "references"


class TestFindQuote:
    def test_exact_single_occurrence(self):
        content = "Hello world this is a test."
        result = find_quote(content, "world")
        assert result is not None
        assert result == (6, 11)

    def test_exact_multiple_occurrences(self):
        content = "Hello world. Hello world again."
        result = find_quote(content, "world")
        assert result is None

    def test_normalized_whitespace(self):
        content = "Hello   world\n\nthis is a  test."
        result = find_quote(content, "Hello world this is a test")
        assert result is not None

    def test_quote_not_found(self):
        content = "Hello world"
        result = find_quote(content, "xyz not found")
        assert result is None

    def test_empty_quote(self):
        content = "Hello world"
        result = find_quote(content, "")
        assert result is None

    def test_empty_content(self):
        content = ""
        result = find_quote(content, "hello")
        assert result is None