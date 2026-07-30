from __future__ import annotations

import importlib.metadata
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

from pypdf import PdfReader


MIN_PAGE_CHARACTERS = 100
MIN_TOTAL_CHARACTERS = 800
MIN_CHARACTERS_PER_PAGE = 200
MIN_TEXT_PAGE_RATIO = 0.8
MIN_PRINTABLE_RATIO = 0.97
MIN_ALPHANUMERIC_RATIO = 0.35
MAX_REPLACEMENT_RATIO = 0.002

_STRUCTURE_PATTERNS = {
    "abstract": re.compile(r"(?im)^\s*(?:abstract|摘要)\b"),
    "introduction": re.compile(
        r"(?im)^\s*(?:(?:[ivx]+|\d+(?:\.\d+)*)[.)]?\s+)?(?:introduction|引言|介绍)\b"
    ),
    "conclusion_or_discussion": re.compile(
        r"(?im)^\s*(?:(?:[ivx]+|\d+(?:\.\d+)*)[.)]?\s+)?"
        r"(?:conclusions?|discussion|总结|结论|讨论)\b"
    ),
    "references": re.compile(
        r"(?im)^\s*(?:(?:[ivx]+|\d+(?:\.\d+)*)[.)]?\s+)?"
        r"(?:references|bibliography|参考文献)\b"
    ),
}


@dataclass(frozen=True, slots=True)
class FastPdfQuality:
    page_count: int
    text_page_count: int
    total_characters: int
    printable_ratio: float
    alphanumeric_ratio: float
    replacement_ratio: float
    structure_signals: tuple[str, ...]
    accepted: bool
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FastPdfExtraction:
    parser_version: str
    content_markdown: str
    structure_json: str
    quality: FastPdfQuality


def _normalize_page_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.splitlines()]
    return "\n".join(lines).strip()


def assess_fast_pdf_quality(page_texts: list[str]) -> FastPdfQuality:
    page_count = len(page_texts)
    joined = "\n".join(page_texts)
    total_characters = len(joined)
    text_page_count = sum(len(text.strip()) >= MIN_PAGE_CHARACTERS for text in page_texts)
    printable_count = sum(
        char.isprintable() or char in "\n\t" for char in joined
    )
    alphanumeric_count = sum(char.isalnum() for char in joined)
    replacement_count = joined.count("\ufffd") + sum(
        unicodedata.category(char) == "Cc" and char not in "\n\t" for char in joined
    )

    denominator = max(total_characters, 1)
    printable_ratio = printable_count / denominator
    alphanumeric_ratio = alphanumeric_count / denominator
    replacement_ratio = replacement_count / denominator
    structure_signals = tuple(
        name for name, pattern in _STRUCTURE_PATTERNS.items() if pattern.search(joined)
    )

    reasons: list[str] = []
    if page_count == 0:
        reasons.append("pdf_has_no_pages")
    if total_characters < max(MIN_TOTAL_CHARACTERS, page_count * MIN_CHARACTERS_PER_PAGE):
        reasons.append("too_little_text")
    if page_count and text_page_count / page_count < MIN_TEXT_PAGE_RATIO:
        reasons.append("too_many_empty_pages")
    if printable_ratio < MIN_PRINTABLE_RATIO:
        reasons.append("too_many_non_printable_characters")
    if alphanumeric_ratio < MIN_ALPHANUMERIC_RATIO:
        reasons.append("too_little_readable_text")
    if replacement_ratio > MAX_REPLACEMENT_RATIO:
        reasons.append("too_many_replacement_characters")
    if len(structure_signals) < 2:
        reasons.append("academic_structure_not_detected")

    return FastPdfQuality(
        page_count=page_count,
        text_page_count=text_page_count,
        total_characters=total_characters,
        printable_ratio=round(printable_ratio, 6),
        alphanumeric_ratio=round(alphanumeric_ratio, 6),
        replacement_ratio=round(replacement_ratio, 6),
        structure_signals=structure_signals,
        accepted=not reasons,
        rejection_reasons=tuple(reasons),
    )


def extract_fast_pdf(path: Path | str) -> FastPdfExtraction | None:
    reader = PdfReader(path)
    page_texts = [
        _normalize_page_text(
            page.extract_text(
                extraction_mode="layout",
                layout_mode_space_vertically=False,
            )
            or ""
        )
        for page in reader.pages
    ]
    quality = assess_fast_pdf_quality(page_texts)
    if not quality.accepted:
        return None

    markdown = "\n\n".join(
        f"## Page {page_number}\n\n{text}"
        for page_number, text in enumerate(page_texts, start=1)
        if text
    ).strip()
    structure = {
        "schema": "paperwiki.pypdf.v1",
        "parser": "pypdf",
        "quality": asdict(quality),
        "pages": [
            {"page_number": page_number, "text": text}
            for page_number, text in enumerate(page_texts, start=1)
        ],
    }
    return FastPdfExtraction(
        parser_version=importlib.metadata.version("pypdf"),
        content_markdown=markdown,
        structure_json=json.dumps(structure, ensure_ascii=False),
        quality=quality,
    )
