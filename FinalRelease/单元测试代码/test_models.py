"""Tests for app.models module."""
from __future__ import annotations

import pytest
from app.models import (
    PaperSource,
    PaperCandidate,
    PaperRecord,
    AssetInfo,
    PaperId,
    AssetId,
)


class TestPaperSource:
    def test_arxiv_value(self):
        assert PaperSource.ARXIV == "arxiv"

    def test_usenix_value(self):
        assert PaperSource.USENIX == "usenix"

    def test_sigops_value(self):
        assert PaperSource.SIGOPS == "sigops"

    def test_upload_value(self):
        assert PaperSource.UPLOAD == "upload"

    def test_is_string_enum(self):
        assert isinstance(PaperSource.ARXIV, str)


class TestPaperCandidate:
    def test_create_minimal(self):
        candidate = PaperCandidate(
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One", "Author Two"),
            abstract="This is a test abstract.",
            categories=("cs.AI", "cs.CL"),
            primary_category="cs.AI",
            published_at="2021-01-15",
        )
        assert candidate.source == PaperSource.ARXIV
        assert candidate.source_id == "2101.12345"
        assert candidate.title == "Test Paper"
        assert len(candidate.authors) == 2
        assert candidate.source_url is None
        assert candidate.pdf_url is None
        assert candidate.venue is None
        assert candidate.updated_at is None
        assert candidate.asset_id is None
        assert candidate.processing_status == "pending"

    def test_create_with_optional_fields(self):
        candidate = PaperCandidate(
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One",),
            abstract="Abstract.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
            source_url="https://arxiv.org/abs/2101.12345",
            pdf_url="https://arxiv.org/pdf/2101.12345",
            venue="NeurIPS 2021",
            updated_at="2021-06-01",
            asset_id=AssetId("sha256:abc123"),
            processing_status="processed",
        )
        assert candidate.source_url == "https://arxiv.org/abs/2101.12345"
        assert candidate.pdf_url == "https://arxiv.org/pdf/2101.12345"
        assert candidate.venue == "NeurIPS 2021"
        assert candidate.updated_at == "2021-06-01"
        assert candidate.asset_id == AssetId("sha256:abc123")
        assert candidate.processing_status == "processed"

    def test_immutable(self):
        candidate = PaperCandidate(
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One",),
            abstract="Abstract.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
        )
        with pytest.raises(Exception):
            candidate.title = "New Title"


class TestPaperRecord:
    def test_create(self):
        record = PaperRecord(
            id=PaperId(1),
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One", "Author Two"),
            abstract="Abstract text.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
            source_url="https://arxiv.org/abs/2101.12345",
            pdf_url=None,
            venue=None,
            updated_at=None,
            asset_id=None,
            processing_status="pending",
            created_at="2021-01-16",
        )
        assert record.id == PaperId(1)
        assert record.source == PaperSource.ARXIV
        assert record.processing_status == "pending"
        assert record.created_at == "2021-01-16"

    def test_immutable(self):
        record = PaperRecord(
            id=PaperId(1),
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test Paper",
            authors=("Author One",),
            abstract="Abstract.",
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
        with pytest.raises(Exception):
            record.title = "New Title"


class TestAssetInfo:
    def test_create(self):
        asset = AssetInfo(
            id=AssetId("sha256:abc123"),
            size_bytes=1024,
            mime_type="application/pdf",
        )
        assert asset.id == AssetId("sha256:abc123")
        assert asset.size_bytes == 1024
        assert asset.mime_type == "application/pdf"

    def test_default_mime_type(self):
        asset = AssetInfo(
            id=AssetId("sha256:abc123"),
            size_bytes=1024,
        )
        assert asset.mime_type == "application/pdf"

    def test_immutable(self):
        asset = AssetInfo(
            id=AssetId("sha256:abc123"),
            size_bytes=1024,
        )
        with pytest.raises(Exception):
            asset.size_bytes = 2048


class TestPaperId:
    def test_is_int_subtype(self):
        pid = PaperId(1)
        assert isinstance(pid, int)

    def test_equality(self):
        assert PaperId(1) == PaperId(1)

    def test_inequality(self):
        assert PaperId(1) != PaperId(2)


class TestAssetId:
    def test_is_str_subtype(self):
        aid = AssetId("sha256:abc123")
        assert isinstance(aid, str)

    def test_equality(self):
        assert AssetId("abc") == AssetId("abc")