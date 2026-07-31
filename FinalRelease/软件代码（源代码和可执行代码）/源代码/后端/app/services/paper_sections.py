from __future__ import annotations

import re
from dataclasses import dataclass


_HEADING_RE = re.compile(r"(?m)^(#{1,6})[ \t]+(.+?)\s*$")
_NUMBERED_HEADING_RE = re.compile(
    r"^(?:section|sec\.?)?\s*[\u00a7$]?\s*"
    r"(?P<label>(?:\d+|[ivxlcdm]+|[a-z])(?:[.\-](?:\d+|[ivxlcdm]+|[a-z]))*)"
    r"(?P<terminator>[.)])?(?:\s+|$)",
    re.IGNORECASE,
)
_WRAPPER_RE = re.compile(r"^(?:section|sec\.?)\s+", re.IGNORECASE)
_KNOWN_UNNUMBERED = {
    "abstract": "abstract",
    "acknowledgment": "acknowledgments",
    "acknowledgments": "acknowledgments",
    "acknowledgement": "acknowledgments",
    "acknowledgements": "acknowledgments",
    "bibliography": "references",
    "reference": "references",
    "references": "references",
}


@dataclass(frozen=True, slots=True)
class PaperSection:
    section_id: str
    title: str
    content: str


def normalize_section_id(value: str) -> str:
    cleaned = _WRAPPER_RE.sub("", value.strip())
    cleaned = cleaned.lstrip("\u00a7$").strip().rstrip(".)").strip()
    cleaned = re.sub(r"\s+", "", cleaned).replace("-", ".")
    return cleaned.lower()


def extract_paper_sections(markdown: str) -> list[PaperSection]:
    text = markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    headings = list(_HEADING_RE.finditer(text))
    if not headings:
        return [PaperSection(section_id="body", title="Body", content=text)]

    sections: list[PaperSection] = []
    unnumbered = 0
    if text[: headings[0].start()].strip():
        unnumbered += 1
        sections.append(
            PaperSection(
                section_id=f"u{unnumbered}",
                title="Unlabeled content",
                content=text[: headings[0].start()].strip(),
            )
        )
    used_ids = {section.section_id for section in sections}
    for index, heading in enumerate(headings):
        title = heading.group(2).strip()
        section_id = _section_id_from_title(title)
        if section_id is None:
            known = _KNOWN_UNNUMBERED.get(_plain_title(title))
            if known is not None and known not in used_ids:
                section_id = known
            else:
                unnumbered += 1
                section_id = f"u{unnumbered}"
        if section_id in used_ids:
            section_id = _unique_section_id(section_id, used_ids)
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        content = text[heading.start() : end].strip()
        if content:
            sections.append(
                PaperSection(
                    section_id=section_id,
                    title=title,
                    content=content,
                )
            )
            used_ids.add(section_id)
    return sections


def find_quote(content: str, quote: str) -> tuple[int, int] | None:
    exact = [match.start() for match in re.finditer(re.escape(quote), content)]
    if len(exact) == 1:
        start = exact[0]
        return start, start + len(quote)
    normalized_content, positions = _normalize_with_positions(content)
    normalized_quote, _ = _normalize_with_positions(quote)
    if not normalized_quote:
        return None
    starts = [
        match.start()
        for match in re.finditer(re.escape(normalized_quote), normalized_content)
    ]
    if len(starts) != 1:
        return None
    normalized_start = starts[0]
    normalized_end = normalized_start + len(normalized_quote)
    return positions[normalized_start], positions[normalized_end - 1] + 1


def _section_id_from_title(title: str) -> str | None:
    match = _NUMBERED_HEADING_RE.match(title)
    if match is None:
        return None
    label = match.group("label")
    if len(label) == 1 and label.isalpha() and match.group("terminator") is None:
        return None
    return normalize_section_id(label)


def _unique_section_id(section_id: str, used_ids: set[str]) -> str:
    occurrence = 2
    while f"{section_id}~{occurrence}" in used_ids:
        occurrence += 1
    return f"{section_id}~{occurrence}"


def _plain_title(title: str) -> str:
    return re.sub(r"[^a-z]+", " ", title.lower()).strip()


def _normalize_with_positions(value: str) -> tuple[str, list[int]]:
    output: list[str] = []
    positions: list[int] = []
    pending_space: int | None = None
    for index, char in enumerate(value):
        if char.isspace():
            if output:
                pending_space = index if pending_space is None else pending_space
            continue
        if pending_space is not None:
            output.append(" ")
            positions.append(pending_space)
            pending_space = None
        output.append(char)
        positions.append(index)
    return "".join(output), positions
