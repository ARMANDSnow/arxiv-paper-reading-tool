from __future__ import annotations

import sqlite3

from backend.app.db.migrations.v19 import migrate_v18_to_v19
from backend.app.repositories.paper_sections import list_paper_sections
from backend.app.services.paper_sections import extract_paper_sections


def test_extract_paper_sections_disambiguates_repeated_lettered_headings() -> None:
    markdown = """# A corrective agentic hybrid RAG

Title content.

## 1. Data

Data content.

### A. Sources

Source content.

## 2. Evaluation

Evaluation content.

### A. Results

Result content.

### A. Limitations

Limitation content.
"""

    sections = extract_paper_sections(markdown)

    assert [section.section_id for section in sections] == [
        "u1",
        "1",
        "a",
        "2",
        "a~2",
        "a~3",
    ]


def test_extract_paper_sections_keeps_unique_numbered_ids_unchanged() -> None:
    markdown = """# Abstract

Abstract content.

## 1 Introduction

Introduction content.

## 2.1 Method

Method content.
"""

    sections = extract_paper_sections(markdown)

    assert [section.section_id for section in sections] == ["abstract", "1", "2.1"]


def test_extract_paper_sections_preserves_heading_titles() -> None:
    sections = extract_paper_sections(
        """
Preamble text.

## 1. Introduction

Introduction content.

## 9.3 Salience Normalization

Normalization content.
"""
    )

    assert [(section.section_id, section.title) for section in sections] == [
        ("u1", "Unlabeled content"),
        ("1", "1. Introduction"),
        ("9.3", "9.3 Salience Normalization"),
    ]


def test_v19_backfills_section_titles_from_existing_documents() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE paper_documents (
            paper_id INTEGER PRIMARY KEY,
            content_markdown TEXT NOT NULL,
            status TEXT NOT NULL
        );
        CREATE TABLE paper_sections (
            paper_id INTEGER NOT NULL,
            section_id TEXT NOT NULL,
            content TEXT NOT NULL,
            PRIMARY KEY (paper_id, section_id)
        );
        """
    )
    markdown = """
## Abstract

This paper introduces a method.

## 2. Evaluation

The method improves accuracy.
"""
    conn.execute(
        """
        INSERT INTO paper_documents(paper_id, content_markdown, status)
        VALUES (1, ?, 'completed')
        """,
        (markdown,),
    )
    conn.execute(
        """
        INSERT INTO paper_sections(paper_id, section_id, content)
        VALUES (1, 'legacy', 'stale section')
        """
    )

    migrate_v18_to_v19(conn)

    assert list_paper_sections(conn, 1) == [
        {
            "paper_id": 1,
            "section_id": "abstract",
            "title": "Abstract",
            "content": "## Abstract\n\nThis paper introduces a method.",
        },
        {
            "paper_id": 1,
            "section_id": "2",
            "title": "2. Evaluation",
            "content": "## 2. Evaluation\n\nThe method improves accuracy.",
        },
    ]
