from __future__ import annotations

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
