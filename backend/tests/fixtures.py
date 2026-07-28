from __future__ import annotations

import hashlib
import sqlite3

from backend.app.database import (
    attach_concepts,
    replace_paper_sections,
    replace_wiki_sections,
    upsert_paper,
)
from backend.app.models import PaperCandidate, PaperSource
from backend.app.services.paper_sections import extract_paper_sections


def add_test_paper(
    conn: sqlite3.Connection,
    *,
    source_id: str = "test.00001",
    title: str = "RAG Evidence Grounding",
    category: str = "cs.CL",
    processed: bool = True,
) -> int:
    paper_id = upsert_paper(
        conn,
        PaperCandidate(
            source=PaperSource.ARXIV,
            source_id=source_id,
            source_url="https://example.test/paper",
            title=title,
            authors=("Ada Lovelace", "Grace Hopper"),
            abstract=f"{title} evaluates grounded answers using retrieved paper evidence.",
            categories=(category,),
            primary_category=category,
            published_at="2025-01-01",
            updated_at="2025-01-02",
            pdf_url="https://example.test/paper.pdf",
            processing_status="processed" if processed else "pending",
        ),
    )
    if processed:
        source_hash = hashlib.sha256(source_id.encode("utf-8")).hexdigest()
        paragraph = (
            f"{title} evaluates RAG grounded answers using retrieved paper evidence. "
            "The RAG method retrieves source passages before generation and measures citation accuracy."
        )
        content = f"# {title}\n\n" + "\n\n".join(paragraph for _ in range(12))
        conn.execute(
            """
            INSERT INTO paper_documents(
                paper_id, parser_name, parser_version, source_hash, content_markdown,
                token_count, status, parsed_at
            ) VALUES (?, 'test-parser', '1', ?, ?, 40, 'completed', CURRENT_TIMESTAMP)
            """,
            (paper_id, source_hash, content),
        )
        replace_paper_sections(conn, paper_id, extract_paper_sections(content))
        replace_wiki_sections(
            conn,
            paper_id,
            {
                "summary": f"# Summary\n\n{title} grounds each answer in retrieved paper evidence.",
                "concepts": "# Concepts\n\n- Evidence Grounding keeps answers traceable to source text.",
                "methods": "# Methods\n\nThe method retrieves evidence before generating an answer.",
                "experiments": "# Experiments\n\nThe evaluation measures citation accuracy and retrieval recall.",
            },
        )
        attach_concepts(
            conn,
            paper_id,
            [
                {"name": "RAG", "description": "Retrieval-augmented generation", "relation": "topic", "weight": 1.0},
                {"name": "Evidence Grounding", "description": "Answers cite paper evidence", "relation": "method", "weight": 0.9},
            ],
        )
    return int(paper_id)


def populate_test_library(conn: sqlite3.Connection) -> list[int]:
    return [
        add_test_paper(conn),
        add_test_paper(conn, source_id="test.00002", title="Graph Methods for Paper Discovery", category="cs.AI"),
        add_test_paper(conn, source_id="test.00003", title="Pending Paper", processed=False),
    ]
