"""Tests for app.services.paper_l1_overviews module."""
from __future__ import annotations

import pytest
from app.services.paper_l1_overviews import (
    _normalize_overview,
    _source_material,
    MAX_OVERVIEW_CHARS,
)
from app.models import PaperRecord, PaperSource, PaperId


class TestNormalizeOverview:
    def test_valid_short_overview(self):
        result = _normalize_overview("This paper presents a novel approach.")
        assert result == "This paper presents a novel approach."

    def test_extra_whitespace(self):
        result = _normalize_overview("  This paper   presents  a novel approach.  ")
        assert result == "This paper presents a novel approach."

    def test_strips_quotes(self):
        result = _normalize_overview('"This paper presents a novel approach."')
        assert result == "This paper presents a novel approach."

    def test_strips_single_quotes(self):
        result = _normalize_overview("'This paper presents a novel approach.'")
        assert result == "This paper presents a novel approach."

    def test_empty_string(self):
        with pytest.raises(ValueError, match="paper_l1_empty"):
            _normalize_overview("")

    def test_only_whitespace(self):
        with pytest.raises(ValueError, match="paper_l1_empty"):
            _normalize_overview("   ")

    def test_only_quotes(self):
        with pytest.raises(ValueError, match="paper_l1_empty"):
            _normalize_overview('""')

    def test_too_long(self):
        with pytest.raises(ValueError, match="paper_l1_too_long"):
            _normalize_overview("x" * (MAX_OVERVIEW_CHARS + 1))

    def test_exactly_max_length(self):
        text = "x" * MAX_OVERVIEW_CHARS
        result = _normalize_overview(text)
        assert len(result) == MAX_OVERVIEW_CHARS

    def test_newlines_become_spaces(self):
        result = _normalize_overview("This paper\npresents a novel\napproach.")
        assert result == "This paper presents a novel approach."


class TestSourceMaterial:
    def test_basic_paper(self):
        paper = PaperRecord(
            id=PaperId(1),
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper Title",
            authors=("Author One",),
            abstract="This is the abstract.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
            source_url=None,
            pdf_url=None,
            venue=None,
            updated_at=None,
            asset_id=None,
            processing_status="pending",
            created_at="2021-01-16",
        )
        result = _source_material(paper)
        assert "Test Paper Title" in result
        assert "This is the abstract" in result

    def test_paper_without_abstract(self):
        paper = PaperRecord(
            id=PaperId(1),
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One",),
            abstract="",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
            source_url=None,
            pdf_url=None,
            venue=None,
            updated_at=None,
            asset_id=None,
            processing_status="pending",
            created_at="2021-01-16",
        )
        result = _source_material(paper)
        assert "Test Paper" in result


class TestMaxOverviewChars:
    def test_constant_value(self):
        assert MAX_OVERVIEW_CHARS == 360