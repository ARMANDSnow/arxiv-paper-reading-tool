from __future__ import annotations

from unittest.mock import MagicMock

from backend.app.services import documents
from backend.app.services.documents import ParsedPaperDocument, commit_parsed_document
from backend.app.services.pdf_fast_parser import (
    FastPdfExtraction,
    FastPdfQuality,
    assess_fast_pdf_quality,
)


def _accepted_quality() -> FastPdfQuality:
    return FastPdfQuality(
        page_count=1,
        text_page_count=1,
        total_characters=1200,
        printable_ratio=1.0,
        alphanumeric_ratio=0.8,
        replacement_ratio=0.0,
        structure_signals=("abstract", "references"),
        accepted=True,
        rejection_reasons=(),
    )


def test_quality_gate_accepts_readable_academic_text() -> None:
    filler = "This paper presents a reproducible method and experimental results. " * 8
    pages = [
        f"Abstract\n{filler}",
        f"1 Introduction\n{filler}",
        f"2 Discussion\n{filler}",
        f"References\n{filler}",
    ]

    quality = assess_fast_pdf_quality(pages)

    assert quality.accepted is True
    assert quality.rejection_reasons == ()
    assert set(quality.structure_signals) >= {"abstract", "introduction", "references"}


def test_quality_gate_rejects_sparse_or_unstructured_text() -> None:
    quality = assess_fast_pdf_quality(["figure 1", "", "page 3"])

    assert quality.accepted is False
    assert "too_little_text" in quality.rejection_reasons
    assert "too_many_empty_pages" in quality.rejection_reasons
    assert "academic_structure_not_detected" in quality.rejection_reasons


def test_extract_pdf_document_uses_fast_result_when_quality_passes(monkeypatch) -> None:
    fast_result = FastPdfExtraction(
        parser_version="6.0.0",
        content_markdown="## Page 1\n\nReadable text",
        structure_json='{"schema":"paperwiki.pypdf.v1"}',
        quality=_accepted_quality(),
    )
    monkeypatch.setattr(documents, "extract_fast_pdf", lambda _path: fast_result)

    parsed = documents.extract_pdf_document("paper.pdf")

    assert parsed.parser_name == "pypdf"
    assert parsed.parser_version == "6.0.0"
    assert parsed.content_markdown == fast_result.content_markdown


def test_extract_pdf_document_falls_back_to_docling(monkeypatch) -> None:
    expected = ParsedPaperDocument(
        parser_name="docling",
        parser_version="2.0.0",
        content_markdown="# Parsed by Docling",
        structure_json="{}",
        token_count=5,
    )
    monkeypatch.setattr(documents, "extract_fast_pdf", lambda _path: None)
    monkeypatch.setattr(
        documents,
        "_extract_pdf_document_with_docling",
        lambda _path: expected,
    )

    assert documents.extract_pdf_document("paper.pdf") is expected


def test_extract_pdf_document_falls_back_when_fast_parser_errors(monkeypatch) -> None:
    expected = ParsedPaperDocument(
        parser_name="docling",
        parser_version="2.0.0",
        content_markdown="# Parsed by Docling",
        structure_json="{}",
        token_count=5,
    )

    def fail_fast(_path):
        raise ValueError("unsupported PDF encoding")

    monkeypatch.setattr(documents, "extract_fast_pdf", fail_fast)
    monkeypatch.setattr(
        documents,
        "_extract_pdf_document_with_docling",
        lambda _path: expected,
    )

    assert documents.extract_pdf_document("paper.pdf") is expected


def test_commit_persists_the_parser_that_produced_the_document(monkeypatch) -> None:
    parsed = ParsedPaperDocument(
        parser_name="pypdf",
        parser_version="6.14.2",
        content_markdown="## Page 1\n\nReadable paper text",
        structure_json="{}",
        token_count=8,
    )
    conn = MagicMock()
    cursor = MagicMock()
    cursor.rowcount = 1
    conn.execute.return_value = cursor
    monkeypatch.setattr(documents, "replace_paper_sections", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        documents,
        "mark_paper_context_indexes_stale",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(documents, "get_paper_document", lambda *_args: None)

    commit_parsed_document(conn, 42, "abc123", parsed)

    update_parameters = conn.execute.call_args_list[1].args[1]
    assert update_parameters[0] == "pypdf"
