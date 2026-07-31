"""Tests for app.repositories.papers module."""
from __future__ import annotations

import sqlite3
import json
import pytest
from app.repositories.papers import (
    row_to_paper_record,
    row_to_paper,
    paper_exists,
    existing_paper_ids,
    get_paper_title,
    find_existing_paper_id,
    _section_structure_projections,
)
from app.models import PaperSource, PaperRecord, PaperCandidate, PaperId, AssetId


def _make_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


class TestRowToPaperRecord:
    def test_valid_row(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE papers (
                id INTEGER, source TEXT, source_id TEXT, source_url TEXT, venue TEXT,
                pdf_url TEXT, asset_id TEXT, title TEXT, authors_json TEXT,
                abstract TEXT, categories_json TEXT, primary_category TEXT,
                published_at TEXT, updated_at TEXT, processing_status TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            INSERT INTO papers VALUES (
                1, 'arxiv', '2101.12345', 'https://arxiv.org/abs/2101.12345', 'NeurIPS',
                NULL, NULL, 'Test Paper', '["Author One","Author Two"]',
                'Abstract text.', '["cs.AI","cs.CL"]', 'cs.AI',
                '2021-01-15', '2021-06-01', 'pending', '2021-01-16'
            )
        """)
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = 1").fetchone()
        record = row_to_paper_record(row)
        assert record.id == PaperId(1)
        assert record.source == PaperSource.ARXIV
        assert record.title == "Test Paper"
        assert len(record.authors) == 2
        assert record.authors == ("Author One", "Author Two")
        assert record.categories == ("cs.AI", "cs.CL")
        conn.close()

    def test_null_optional_fields(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE papers (
                id INTEGER, source TEXT, source_id TEXT, source_url TEXT, venue TEXT,
                pdf_url TEXT, asset_id TEXT, title TEXT, authors_json TEXT,
                abstract TEXT, categories_json TEXT, primary_category TEXT,
                published_at TEXT, updated_at TEXT, processing_status TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            INSERT INTO papers VALUES (
                1, 'arxiv', '2101.12345', NULL, NULL,
                NULL, NULL, 'Test Paper', '["Author"]',
                'Abstract.', '["cs.AI"]', 'cs.AI',
                '2021-01-15', NULL, 'pending', '2021-01-16'
            )
        """)
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = 1").fetchone()
        record = row_to_paper_record(row)
        assert record.source_url is None
        assert record.venue is None
        assert record.updated_at is None
        conn.close()


class TestRowToPaper:
    def test_basic_conversion(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE papers (
                id INTEGER, source TEXT, source_id TEXT, source_url TEXT, venue TEXT,
                pdf_url TEXT, asset_id TEXT, title TEXT, authors_json TEXT,
                abstract TEXT, categories_json TEXT, primary_category TEXT,
                published_at TEXT, updated_at TEXT, processing_status TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            INSERT INTO papers VALUES (
                1, 'arxiv', '2101.12345', 'https://arxiv.org/abs/2101.12345', NULL,
                'https://arxiv.org/pdf/2101.12345', NULL, 'Test Paper',
                '["Author One"]', 'Abstract.', '["cs.AI"]', 'cs.AI',
                '2021-01-15', NULL, 'pending', '2021-01-16'
            )
        """)
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = 1").fetchone()
        paper = row_to_paper(row)
        assert paper["id"] == 1
        assert paper["title"] == "Test Paper"
        assert paper["source"] == "arxiv"
        assert paper["pdf"]["available"] is False
        assert paper["pdf"]["source_available"] is True
        assert paper["is_favorite"] is False
        assert paper["processing_status"] == "pending"
        conn.close()

    def test_with_favorite(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE papers (
                id INTEGER, source TEXT, source_id TEXT, source_url TEXT, venue TEXT,
                pdf_url TEXT, asset_id TEXT, title TEXT, authors_json TEXT,
                abstract TEXT, categories_json TEXT, primary_category TEXT,
                published_at TEXT, updated_at TEXT, processing_status TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            INSERT INTO papers VALUES (
                1, 'arxiv', '2101.12345', NULL, NULL,
                NULL, NULL, 'Test Paper', '["Author"]', 'Abstract.', '["cs.AI"]', 'cs.AI',
                '2021-01-15', NULL, 'pending', '2021-01-16'
            )
        """)
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = 1").fetchone()
        paper = row_to_paper(row, is_favorite=True)
        assert paper["is_favorite"] is True
        conn.close()

    def test_with_upload_metadata(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE papers (
                id INTEGER, source TEXT, source_id TEXT, source_url TEXT, venue TEXT,
                pdf_url TEXT, asset_id TEXT, title TEXT, authors_json TEXT,
                abstract TEXT, categories_json TEXT, primary_category TEXT,
                published_at TEXT, updated_at TEXT, processing_status TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            INSERT INTO papers VALUES (
                1, 'upload', 'upload_1', NULL, NULL,
                NULL, 'sha256:abc', 'Test Paper', '["Author"]', 'Abstract.', '[]', 'None',
                '2021-01-15', NULL, 'pending', '2021-01-16'
            )
        """)
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = 1").fetchone()
        upload = {"visibility": "public", "original_filename": "test.pdf"}
        paper = row_to_paper(row, upload=upload)
        assert paper["upload"] == upload
        assert paper["pdf"]["cached"] is True
        conn.close()


class TestPaperExists:
    def test_paper_exists(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO papers (id) VALUES (1)")
        conn.commit()
        assert paper_exists(conn, 1) is True
        assert paper_exists(conn, 999) is False
        conn.close()


class TestExistingPaperIds:
    def test_returns_existing_ids(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO papers (id) VALUES (1)")
        conn.execute("INSERT INTO papers (id) VALUES (2)")
        conn.execute("INSERT INTO papers (id) VALUES (3)")
        conn.commit()
        result = existing_paper_ids(conn, [1, 2, 5])
        assert result == {1, 2}
        conn.close()

    def test_empty_input(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY)")
        conn.commit()
        result = existing_paper_ids(conn, [])
        assert result == set()
        conn.close()


class TestGetPaperTitle:
    def test_returns_title(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY, title TEXT)")
        conn.execute("INSERT INTO papers (id, title) VALUES (1, 'Test Paper')")
        conn.commit()
        assert get_paper_title(conn, 1) == "Test Paper"
        conn.close()

    def test_nonexistent_paper(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY, title TEXT)")
        conn.commit()
        assert get_paper_title(conn, 999) is None
        conn.close()


class TestFindExistingPaperId:
    def test_finds_existing(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY, source TEXT, source_id TEXT)")
        conn.execute("INSERT INTO papers (id, source, source_id) VALUES (1, 'arxiv', '2101.12345')")
        conn.commit()
        candidate = PaperCandidate(
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test",
            authors=("Author",),
            abstract="Abstract.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
        )
        result = find_existing_paper_id(conn, candidate)
        assert result == PaperId(1)
        conn.close()

    def test_not_found(self):
        conn = _make_conn()
        conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY, source TEXT, source_id TEXT)")
        conn.commit()
        candidate = PaperCandidate(
            source=PaperSource.ARXIV,
            source_id="2101.12345",
            title="Test",
            authors=("Author",),
            abstract="Abstract.",
            categories=("cs.AI",),
            primary_category="cs.AI",
            published_at="2021-01-15",
        )
        result = find_existing_paper_id(conn, candidate)
        assert result is None
        conn.close()


class TestSectionStructureProjections:
    def test_empty_paper_ids(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE paper_sections (
                paper_id INTEGER, section_id TEXT, title TEXT, content TEXT
            )
        """)
        conn.commit()
        result = _section_structure_projections(conn, [])
        assert result == {}
        conn.close()

    def test_no_sections(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE paper_sections (
                paper_id INTEGER, section_id TEXT, title TEXT, content TEXT
            )
        """)
        conn.commit()
        result = _section_structure_projections(conn, [1])
        assert result[1]["status"] == "not_ready"
        assert result[1]["section_count"] == 0
        conn.close()

    def test_page_sections(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE paper_sections (
                paper_id INTEGER, section_id TEXT, title TEXT, content TEXT
            )
        """)
        for i in range(5):
            conn.execute(
                "INSERT INTO paper_sections VALUES (?, ?, ?, ?)",
                (1, f"u{i}", f"Page {i}", f"Content {i}"),
            )
        conn.commit()
        result = _section_structure_projections(conn, [1])
        assert result[1]["status"] == "page_fallback"
        conn.close()

    def test_structured_sections(self):
        conn = _make_conn()
        conn.execute("""
            CREATE TABLE paper_sections (
                paper_id INTEGER, section_id TEXT, title TEXT, content TEXT
            )
        """)
        conn.execute("INSERT INTO paper_sections VALUES (1, '1', 'Introduction', 'Content')")
        conn.execute("INSERT INTO paper_sections VALUES (1, '2', 'Methods', 'Content')")
        conn.execute("INSERT INTO paper_sections VALUES (1, '3', 'Results', 'Content')")
        conn.commit()
        result = _section_structure_projections(conn, [1])
        assert result[1]["status"] == "structured"
        assert result[1]["section_count"] == 3
        conn.close()