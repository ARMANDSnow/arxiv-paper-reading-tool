from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable

from rapidfuzz import fuzz, process

from ...repositories.context_indexes import (
    get_workspace_context_index,
    get_workspace_context_spec,
    get_workspace_paper_index,
    get_workspace_paper_indexes,
    mark_workspace_context_index_stale,
    mark_workspace_context_only_stale,
    remove_workspace_paper_indexes_not_in,
    save_section_evidence,
    save_workspace_context_index,
    save_workspace_context_spec,
    save_workspace_paper_index,
    save_workspace_paper_index_failure,
)
from ...repositories.paper_sections import get_paper_section, list_paper_sections
from ...repositories.paper_l1_overviews import get_paper_l1_overview
from ...repositories.papers import get_paper_record
from ...repositories.uploads import existing_accessible_paper_ids
from ...repositories.workspaces import workspace_context
from .specs import (
    CONTEXT_SPEC_VERSION,
    FIXED_HEADER_FIELDS,
    WORKSPACE_INDEX_RENDERER_VERSION,
    canonical_json,
    collect_spec_hints,
    content_hash,
    context_spec_from_header_spec,
    context_spec_fields,
    default_context_spec,
    finalize_workspace_header_spec,
    header_spec_from_context_spec,
    validate_context_spec,
)
from ..documents import get_paper_document
from ..paper_sections import find_quote


logger = logging.getLogger(__name__)


_ENTRY_RE = re.compile(r"^\((?P<entry_id>\d+\.\d+)\)\s+\[原文\]\s+(?P<quote>.+?)\s*$")
_BLOCK_ENTRY_RE = re.compile(r"^\((?P<entry_id>\d+\.\d+)\)\s+\[原文\]\s*$")
_HEADING_RE = re.compile(r"(?m)^#{1,6}[ \t]+(.+?)[ \t]*$")
_SENTENCE_RE = re.compile(r"(?s)^(.{24,900}?[.!?](?=\s|$))")
_V1_FUZZY_PARAGRAPH_RE = re.compile(r"(?s)(?:^|\n\s*\n)(.*?)(?=\n\s*\n|\Z)")
_V1_FUZZY_SENTENCE_RE = re.compile(r"(?s).{24,900}?[.!?](?=\s|$)")
_V1_FUZZY_SCORE_CUTOFF = 90
_KEYWORD_RE = re.compile(r"\b(?:benchmark|workload|dataset|evaluation|experiment|metric)\b", re.I)


@dataclass(frozen=True, slots=True)
class ParsedPaperIndex:
    header: dict[str, str]
    entries: list[dict[str, str]]


@dataclass(frozen=True, slots=True)
class V1QuoteMatch:
    quote: str
    section_id: str
    quote_start: int
    quote_end: int
    match_type: str
    match_score: float | None


def ensure_workspace_context_spec(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    row = get_workspace_context_spec(conn, workspace_id)
    if row is not None:
        try:
            spec = validate_context_spec(json.loads(str(row["spec_json"])))
        except (ValueError, json.JSONDecodeError):
            spec = None
        if (
            spec is not None
            and int(row["spec_version"]) == CONTEXT_SPEC_VERSION
            and str(row["content_hash"]) == content_hash(spec)
            and str(row["status"]) == "completed"
        ):
            return spec
    spec = default_context_spec(
        workspace_title=str(workspace["title"]),
        workspace_description=str(workspace.get("description") or ""),
    )
    save_workspace_context_spec(
        conn,
        workspace_id=workspace_id,
        spec_version=CONTEXT_SPEC_VERSION,
        spec_json=canonical_json(spec),
        content_hash=content_hash(spec),
    )
    conn.commit()
    return spec


def get_workspace_context_spec_view(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any]:
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    row = get_workspace_context_spec(conn, workspace_id)
    return {
        "workspace_id": workspace_id,
        "spec_version": int(row["spec_version"]) if row else CONTEXT_SPEC_VERSION,
        "content_hash": str(row["content_hash"]) if row else content_hash(spec),
        "status": str(row["status"]) if row else "completed",
        "spec": spec,
        "created_at": row.get("created_at") if row else None,
        "updated_at": row.get("updated_at") if row else None,
    }


def update_workspace_context_spec(
    conn: sqlite3.Connection, workspace_id: str, user_id: int, value: Any
) -> dict[str, Any]:
    workspace_context(conn, workspace_id, user_id)
    spec = validate_context_spec(value)
    digest = content_hash(spec)
    prior = get_workspace_context_spec(conn, workspace_id)
    save_workspace_context_spec(
        conn,
        workspace_id=workspace_id,
        spec_version=CONTEXT_SPEC_VERSION,
        spec_json=canonical_json(spec),
        content_hash=digest,
    )
    if prior is None or str(prior["content_hash"]) != digest:
        mark_workspace_context_index_stale(conn, workspace_id)
    conn.commit()
    return get_workspace_context_spec_view(conn, workspace_id, user_id)


def workspace_spec_hints(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    papers: list[dict[str, Any]] = []
    for item in workspace_scope_snapshot(conn, workspace, user_id):
        if not item["accessible"]:
            continue
        paper = get_paper_record(conn, int(item["paper_id"]))
        if paper is None:
            continue
        sections = list_paper_sections(conn, int(item["paper_id"])) if item["ready"] else []
        papers.append(
            {
                "paper_id": int(item["paper_id"]),
                "title": str(paper.title),
                "abstract": str(paper.abstract),
                "section_catalog": [
                    {"section_id": str(section["section_id"]), "title": str(section["title"])}
                    for section in sections[:40]
                ],
                "previews": _bounded_previews(sections),
                "keyword_hits": _keyword_hits(sections),
            }
        )
    return collect_spec_hints(
        workspace_title=str(workspace["title"]),
        workspace_description=str(workspace.get("description") or ""),
        papers=papers,
    )


def workspace_contains_accessible_paper(
    conn: sqlite3.Connection, workspace_id: str, user_id: int, paper_id: int
) -> bool:
    workspace = workspace_context(conn, workspace_id, user_id)
    return any(
        int(item["paper_id"]) == paper_id and bool(item["accessible"])
        for item in workspace_scope_snapshot(conn, workspace, user_id)
    )


def build_paper_context_index(
    conn: sqlite3.Connection,
    workspace_id: str,
    paper_id: int,
    user_id: int,
) -> dict[str, Any]:
    """Build one Workspace-scoped L2 through the dedicated Builder Agent.

    This synchronous entry point is retained for local administration and tests. The
    public build API enqueues the durable Workspace Build Job instead.
    """
    from ..agent.subagent.index_builder import build_paper_index_with_agent

    return build_paper_index_with_agent(
        database_path=_database_path(conn),
        workspace_id=workspace_id,
        paper_id=paper_id,
        user_id=user_id,
    )


def submit_paper_index(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    paper_id: int,
    user_id: int,
    source_hash: str,
    index_markdown: str,
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    """The L2 admission gate: Markdown is not trusted until sidecar evidence passes."""
    workspace_context(conn, workspace_id, user_id)
    if not workspace_contains_accessible_paper(conn, workspace_id, user_id, paper_id):
        raise ValueError("paper_not_in_context_scope")
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    document = get_paper_document(conn, paper_id)
    if (
        document is None
        or str(document.get("status")) != "completed"
        or str(document.get("source_hash") or "") != source_hash
        or not _is_hash(source_hash)
    ):
        raise ValueError("paper_index_source_hash_mismatch")
    parsed = parse_paper_index_markdown(index_markdown, spec)
    normalized_evidence = _validate_paper_index_evidence(
        conn,
        paper_id=paper_id,
        source_hash=source_hash,
        spec=spec,
        parsed=parsed,
        evidence=evidence,
    )
    for item in normalized_evidence:
        item["evidence_id"] = save_section_evidence(
            conn,
            paper_id=paper_id,
            source_hash=source_hash,
            section_id=str(item["section_id"]),
            quote=str(item["quote"]),
            quote_start=int(item["quote_start"]),
            quote_end=int(item["quote_end"]),
            quote_hash=str(item["quote_hash"]),
        )
    normalized_markdown = render_paper_index_markdown(parsed)
    spec_hash = content_hash(spec)
    digest = content_hash(
        {
            "workspace_id": workspace_id,
            "paper_id": paper_id,
            "spec_hash": spec_hash,
            "source_hash": source_hash,
            "index_markdown": normalized_markdown,
            "header": parsed.header,
            "evidence": normalized_evidence,
        }
    )
    save_workspace_paper_index(
        conn,
        workspace_id=workspace_id,
        paper_id=paper_id,
        spec_version=CONTEXT_SPEC_VERSION,
        spec_hash=spec_hash,
        source_hash=source_hash,
        raw_markdown=index_markdown.strip() + "\n",
        index_markdown=normalized_markdown,
        header_json=canonical_json(parsed.header),
        evidence_json=canonical_json(normalized_evidence),
        content_hash=digest,
        status="completed",
    )
    mark_workspace_context_index_stale(conn, workspace_id)
    conn.commit()
    return serialize_paper_context_index(get_workspace_paper_index(conn, workspace_id, paper_id) or {})


def submit_paper_index_draft_v1(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    paper_id: int,
    user_id: int,
    expected_source_hash: str,
    draft: dict[str, Any],
    header_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist the simple V1 Draft without invoking the legacy Markdown gate."""
    phase = "draft_validation"
    try:
        from ..agent.subagent.index_builder import PaperIndexDraft
        from pydantic import ValidationError

        try:
            normalized_draft = PaperIndexDraft.model_validate(draft).model_dump(mode="json")
        except ValidationError as exc:
            raise ValueError("invalid_paper_index_draft") from exc

        phase = "header_spec_validation"
        context_spec: dict[str, Any] | None = None
        if header_spec is None:
            context_spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
            header_spec = header_spec_from_context_spec(
                context_spec
            )
        final_header_spec = finalize_workspace_header_spec(header_spec)
        submitted_header = dict(normalized_draft["header"])
        known_header_keys = {str(field["key"]) for field in final_header_spec["fields"]}
        unknown_header_keys = sorted(set(submitted_header).difference(known_header_keys))
        if unknown_header_keys:
            logger.warning(
                "paper_index_unknown_header_keys paper_id=%s keys=%s",
                paper_id,
                unknown_header_keys,
            )
            raise ValueError("unknown_paper_header_key")
        normalized_draft["header"] = {
            str(field["key"]): submitted_header.get(str(field["key"]))
            for field in final_header_spec["fields"]
        }

        submitted_topics = list(normalized_draft["content"])
        submitted_topic_count = len(submitted_topics)
        submitted_quote_count = sum(len(topic["quotes"]) for topic in submitted_topics)
        filled_header_fields = [
            key
            for key, value in dict(normalized_draft["header"]).items()
            if isinstance(value, str) and value.strip()
        ]
        logger.info(
            "paper_index_draft_received paper_id=%s filled_header_fields=%s "
            "submitted_topic_count=%s submitted_quote_count=%s",
            paper_id,
            filled_header_fields,
            submitted_topic_count,
            submitted_quote_count,
        )

        phase = "scope_validation"
        workspace = workspace_context(conn, workspace_id, user_id)
        if not workspace_contains_accessible_paper(conn, workspace_id, user_id, paper_id):
            raise ValueError("paper_not_in_context_scope")

        phase = "source_validation"
        if not _is_hash(expected_source_hash):
            raise ValueError("paper_index_source_hash_mismatch")
        paper = get_paper_record(conn, paper_id)
        document = get_paper_document(conn, paper_id)
        if (
            paper is None
            or document is None
            or str(document.get("status")) != "completed"
            or str(document.get("source_hash") or "") != expected_source_hash
        ):
            raise ValueError("paper_index_source_hash_mismatch")

        phase = "quote_matching"
        sections = list_paper_sections(conn, paper_id)
        kept_topics: list[dict[str, Any]] = []
        unmatched_quote_count = 0
        exact_match_count = 0
        normalized_match_count = 0
        fuzzy_match_count = 0
        for topic_index, topic in enumerate(submitted_topics, start=1):
            kept_quotes: list[str] = []
            kept_matches: list[V1QuoteMatch] = []
            for quote_index, quote in enumerate(topic["quotes"], start=1):
                matched = _match_v1_quote(sections, quote)
                match_type = matched.match_type if matched is not None else "none"
                match_score = matched.match_score if matched is not None else None
                logger.info(
                    "paper_index_quote_match paper_id=%s topic_index=%s quote_index=%s "
                    "match_type=%s match_score=%s quote_chars=%s",
                    paper_id,
                    topic_index,
                    quote_index,
                    match_type,
                    match_score,
                    len(quote),
                )
                if matched is None:
                    unmatched_quote_count += 1
                    continue
                kept_quotes.append(matched.quote)
                kept_matches.append(matched)
                if match_type == "exact":
                    exact_match_count += 1
                elif match_type == "normalized":
                    normalized_match_count += 1
                else:
                    fuzzy_match_count += 1
            if kept_quotes:
                kept_topics.append(
                    {
                        "title": topic["title"],
                        "quotes": kept_quotes,
                        "matches": kept_matches,
                    }
                )

        kept_topic_count = len(kept_topics)
        kept_quote_count = sum(len(topic["quotes"]) for topic in kept_topics)
        logger.info(
            "paper_index_draft_normalized paper_id=%s submitted_topic_count=%s "
            "kept_topic_count=%s submitted_quote_count=%s kept_quote_count=%s "
            "unmatched_quote_count=%s",
            paper_id,
            submitted_topic_count,
            kept_topic_count,
            submitted_quote_count,
            kept_quote_count,
            unmatched_quote_count,
        )
        if kept_quote_count == 0:
            raise ValueError("no_valid_quotes")

        phase = "markdown_render"
        header = _render_v1_header(paper, normalized_draft["header"], final_header_spec)
        rendered_topics = [
            {"title": topic["title"], "quotes": topic["quotes"]}
            for topic in kept_topics
        ]
        resolved_draft = _resolved_v1_draft(
            normalized_draft["header"], kept_topics
        )
        index_markdown = _render_v1_markdown(header, rendered_topics)
        match_locations = _v1_match_locations(kept_topics)
        logger.info(
            "paper_index_markdown_rendered paper_id=%s kept_topic_count=%s kept_quote_count=%s",
            paper_id,
            kept_topic_count,
            kept_quote_count,
        )

        phase = "source_revalidation"
        latest_document = get_paper_document(conn, paper_id)
        if (
            latest_document is None
            or str(latest_document.get("status")) != "completed"
            or str(latest_document.get("source_hash") or "") != expected_source_hash
        ):
            raise ValueError("paper_index_source_hash_mismatch")

        phase = "persistence"
        spec_hash = content_hash(
            context_spec
            or context_spec_from_header_spec(
                final_header_spec,
                workspace_title=str(workspace["title"]),
                workspace_description=str(workspace.get("description") or ""),
            )
        )
        digest = content_hash(
            {
                "workspace_id": workspace_id,
                "paper_id": paper_id,
                "spec_hash": spec_hash,
                "source_hash": expected_source_hash,
                "draft": resolved_draft,
                "index_markdown": index_markdown,
                "kept_topics": rendered_topics,
                "match_locations": match_locations,
            }
        )
        save_workspace_paper_index(
            conn,
            workspace_id=workspace_id,
            paper_id=paper_id,
            spec_version=CONTEXT_SPEC_VERSION,
            spec_hash=spec_hash,
            source_hash=expected_source_hash,
            raw_markdown=canonical_json(resolved_draft),
            index_markdown=index_markdown,
            header_json=canonical_json(header),
            evidence_json=canonical_json(match_locations),
            content_hash=digest,
            status="completed",
        )
        logger.info("paper_index_persisted paper_id=%s", paper_id)
        mark_workspace_context_only_stale(conn, workspace_id)
        conn.commit()
        logger.info("paper_index_submission_completed paper_id=%s", paper_id)

        result = serialize_paper_context_index(
            get_workspace_paper_index(conn, workspace_id, paper_id) or {}
        )
        result.update(
            {
                "status": "completed",
                "submitted_topic_count": submitted_topic_count,
                "submitted_quote_count": submitted_quote_count,
                "kept_topic_count": kept_topic_count,
                "kept_quote_count": kept_quote_count,
                "exact_match_count": exact_match_count,
                "normalized_match_count": normalized_match_count,
                "fuzzy_match_count": fuzzy_match_count,
                "unmatched_quote_count": unmatched_quote_count,
                "warnings": ["some_quotes_not_found"] if unmatched_quote_count else [],
            }
        )
        return result
    except Exception as exc:
        logger.exception(
            "paper_index_draft_v1_failed paper_id=%s phase=%s error_type=%s",
            paper_id,
            phase,
            type(exc).__name__,
        )
        raise


def _match_v1_quote(
    sections: list[dict[str, Any]], quote: str
) -> V1QuoteMatch | None:
    for section in sections:
        content = str(section["content"])
        position = content.find(quote)
        if position >= 0:
            return V1QuoteMatch(
                quote=content[position : position + len(quote)],
                section_id=str(section["section_id"]),
                quote_start=position,
                quote_end=position + len(quote),
                match_type="exact",
                match_score=None,
            )

    parts = quote.split()
    if not parts:
        return None
    pattern = r"\s+".join(re.escape(part) for part in parts)
    for section in sections:
        content = str(section["content"])
        match = re.search(pattern, content)
        if match is not None:
            return V1QuoteMatch(
                quote=match.group(0),
                section_id=str(section["section_id"]),
                quote_start=match.start(),
                quote_end=match.end(),
                match_type="normalized",
                match_score=None,
            )

    candidates = _v1_fuzzy_sentence_candidates(sections)
    best = process.extractOne(
        quote,
        [candidate["quote"] for candidate in candidates],
        scorer=fuzz.ratio,
        score_cutoff=_V1_FUZZY_SCORE_CUTOFF,
    )
    if best is not None:
        _, score, candidate_index = best
        candidate = candidates[candidate_index]
        return V1QuoteMatch(
            quote=str(candidate["quote"]),
            section_id=str(candidate["section_id"]),
            quote_start=int(candidate["quote_start"]),
            quote_end=int(candidate["quote_end"]),
            match_type="fuzzy",
            match_score=float(score),
        )
    return None


def _v1_fuzzy_sentence_candidates(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for section in sections:
        content = str(section["content"])
        for paragraph_match in _V1_FUZZY_PARAGRAPH_RE.finditer(content):
            paragraph = paragraph_match.group(1)
            if paragraph.lstrip().startswith("#"):
                continue
            for match in _V1_FUZZY_SENTENCE_RE.finditer(paragraph):
                raw_quote = match.group(0)
                quote = raw_quote.strip()
                if len(quote) < 48:
                    continue
                quote_start = (
                    paragraph_match.start(1)
                    + match.start()
                    + len(raw_quote)
                    - len(raw_quote.lstrip())
                )
                candidates.append(
                    {
                        "quote": quote,
                        "section_id": str(section["section_id"]),
                        "quote_start": quote_start,
                        "quote_end": quote_start + len(quote),
                    }
                )
    return candidates


def _v1_match_locations(kept_topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    locations: list[dict[str, Any]] = []
    for topic_index, topic in enumerate(kept_topics, start=1):
        for quote_index, matched in enumerate(topic["matches"], start=1):
            locations.append(
                {
                    "entry_id": f"{topic_index}.{quote_index}",
                    "section_id": matched.section_id,
                    "quote_start": matched.quote_start,
                    "quote_end": matched.quote_end,
                    "match_type": matched.match_type,
                    "match_score": matched.match_score,
                }
            )
    return locations


def _resolved_v1_draft(
    header: dict[str, Any], kept_topics: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "header": header,
        "content": [
            {
                "title": str(topic["title"]),
                "quotes": [
                    {
                        "text": matched.quote,
                        "section_id": matched.section_id,
                        "match_type": matched.match_type,
                        "match_score": matched.match_score,
                    }
                    for matched in topic["matches"]
                ],
            }
            for topic in kept_topics
        ],
    }


def _render_v1_header(
    paper: Any,
    header_draft: dict[str, Any],
    header_spec: dict[str, Any],
) -> dict[str, str]:
    def display(value: Any) -> str:
        return str(value).strip() if isinstance(value, str) and value.strip() else "Not stated"

    header = {
        "Title": display(paper.title),
        "Year": display(str(paper.published_at)[:4]),
        "Venue": display(paper.venue or paper.source),
    }
    for field in header_spec["fields"]:
        header[str(field["label"])] = display(header_draft.get(str(field["key"])))
    return header


def _render_v1_markdown(header: dict[str, str], topics: list[dict[str, Any]]) -> str:
    lines = ["## Header", ""]
    lines.extend(f"{key}: {value}" for key, value in header.items())
    lines.extend(["", "## Content"])
    for topic_index, topic in enumerate(topics, start=1):
        lines.extend(["", f"### {topic_index}. {topic['title']}", ""])
        for quote_index, quote in enumerate(topic["quotes"], start=1):
            entry_id = f"{topic_index}.{quote_index}"
            if "\n" in quote or "\r" in quote:
                lines.append(f"({entry_id}) [原文]")
                lines.extend(
                    "> " + line if line else ">"
                    for line in quote.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                )
            else:
                lines.append(f"({entry_id}) [原文] {quote}")
    return "\n".join(lines).strip() + "\n"


def get_current_paper_context_index(
    conn: sqlite3.Connection,
    workspace_id: str,
    paper_id: int,
    user_id: int,
) -> dict[str, Any]:
    workspace_context(conn, workspace_id, user_id)
    if not workspace_contains_accessible_paper(conn, workspace_id, user_id, paper_id):
        return {"workspace_id": workspace_id, "paper_id": paper_id, "status": "not_ready"}
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    stored = get_workspace_paper_index(conn, workspace_id, paper_id)
    if stored is None:
        return {"workspace_id": workspace_id, "paper_id": paper_id, "status": "not_ready"}
    document = get_paper_document(conn, paper_id)
    if (
        document is None
        or str(document.get("status")) != "completed"
        or str(document.get("source_hash") or "") != str(stored["source_hash"])
        or str(stored["spec_hash"]) != content_hash(spec)
        or int(stored["spec_version"]) != CONTEXT_SPEC_VERSION
    ):
        conn.execute(
            "UPDATE workspace_paper_indexes SET status = 'stale', updated_at = CURRENT_TIMESTAMP "
            "WHERE workspace_id = ? AND paper_id = ? AND status = 'completed'",
            (workspace_id, paper_id),
        )
        mark_workspace_context_index_stale(conn, workspace_id)
        conn.commit()
        stored["status"] = "stale"
    return serialize_paper_context_index(stored)


def read_paper_context_index(
    conn: sqlite3.Connection,
    workspace_id: str,
    paper_id: int,
    user_id: int,
) -> dict[str, Any]:
    current = get_current_paper_context_index(conn, workspace_id, paper_id, user_id)
    if current["status"] != "completed":
        return {"error": "paper_index_not_ready", **current}
    return {
        "workspace_id": workspace_id,
        "paper_id": paper_id,
        "status": "completed",
        "source_hash": current["source_hash"],
        "title": str(current["header"]["Title"]),
        "header": current["header"],
        "index_markdown": current["index_markdown"],
        "entries": [
            {
                "entry_id": str(item["entry_id"]),
                "section_id": str(item["section_id"]),
                "topic": str(item.get("topic") or ""),
                "evidence_id": str(item.get("evidence_id") or f"v1:{item['entry_id']}"),
                "field_keys": list(item.get("field_keys") or []),
                "quote_start": item.get("quote_start"),
                "quote_end": item.get("quote_end"),
                "match_type": item.get("match_type"),
                "match_score": item.get("match_score"),
            }
            for item in current["evidence"]
            if "entry_id" in item and "section_id" in item
        ],
    }


def build_workspace_context_index(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any]:
    """Legacy synchronous orchestration for non-HTTP callers.

    It still uses the real Builder Agent per paper; it never synthesizes a hidden
    deterministic L2 replacement. The durable executor calls the more granular
    helpers below so a failed paper remains isolated.
    """
    workspace = workspace_context(conn, workspace_id, user_id)
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    spec_hash = content_hash(spec)
    scope = workspace_scope_snapshot(conn, workspace, user_id)
    remove_workspace_paper_indexes_not_in(conn, workspace_id, [int(item["paper_id"]) for item in scope])
    failures: list[str] = []
    for item in scope:
        paper_id = int(item["paper_id"])
        try:
            if not item["accessible"] or not item["ready"]:
                raise ValueError(
                    "paper_not_accessible" if not item["accessible"] else "paper_content_unavailable"
                )
            build_paper_context_index(conn, workspace_id, paper_id, user_id)
        except ValueError as exc:
            message = f"paper:{paper_id} {exc}"
            save_workspace_paper_index_failure(
                conn,
                workspace_id=workspace_id,
                paper_id=paper_id,
                spec_version=CONTEXT_SPEC_VERSION,
                spec_hash=spec_hash,
                source_hash=item["source_hash"],
                error=message,
            )
            failures.append(message)
    return render_workspace_context_index_from_completed(
        conn, workspace_id=workspace_id, user_id=user_id, failures=failures
    )


def render_workspace_context_index_from_completed(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    user_id: int,
    failures: list[str] | None = None,
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    spec_hash = content_hash(spec)
    scope = workspace_scope_snapshot(conn, workspace, user_id)
    completed: list[dict[str, Any]] = []
    for item in scope:
        stored = get_workspace_paper_index(conn, workspace_id, int(item["paper_id"]))
        if stored is None:
            continue
        serialized = serialize_paper_context_index(stored)
        if (
            serialized["status"] == "completed"
            and serialized["source_hash"] == item.get("source_hash")
            and serialized["spec_hash"] == spec_hash
        ):
            l1 = get_paper_l1_overview(conn, int(item["paper_id"]))
            if l1 is not None and str(l1.get("status")) == "completed":
                serialized["l1_overview"] = _single_line(str(l1.get("overview") or ""))
            completed.append(serialized)
    fingerprint = workspace_fingerprint(workspace_id, scope, spec_hash)
    markdown = render_workspace_context_index(
        workspace_title=str(workspace["title"]),
        workspace_fingerprint=fingerprint,
        spec=spec,
        paper_indexes=completed,
    )
    save_workspace_context_index(
        conn,
        workspace_id=workspace_id,
        spec_version=CONTEXT_SPEC_VERSION,
        spec_hash=spec_hash,
        workspace_fingerprint=fingerprint,
        index_markdown=markdown,
        content_hash=content_hash({"fingerprint": fingerprint, "markdown": markdown}),
        status="completed",
        error="; ".join(failures or [])[:1000] or None,
    )
    conn.commit()
    return get_current_workspace_context_index(conn, workspace_id, user_id)


def get_current_workspace_context_index(
    conn: sqlite3.Connection, workspace_id: str, user_id: int
) -> dict[str, Any]:
    workspace = workspace_context(conn, workspace_id, user_id)
    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
    spec_hash = content_hash(spec)
    scope = workspace_scope_snapshot(conn, workspace, user_id)
    fingerprint = workspace_fingerprint(workspace_id, scope, spec_hash)
    base = {
        "workspace_id": workspace_id,
        "workspace_title": str(workspace["title"]),
        "spec": spec,
        "paper_count": len(scope),
        "paper_indexes": get_workspace_paper_indexes(conn, workspace_id),
    }
    stored = get_workspace_context_index(conn, workspace_id)
    if stored is None:
        return {**base, "status": "not_ready", "workspace_fingerprint": fingerprint}
    if str(stored["workspace_fingerprint"]) != fingerprint or str(stored["spec_hash"]) != spec_hash:
        mark_workspace_context_index_stale(conn, workspace_id)
        conn.commit()
        stored["status"] = "stale"
    return {**serialize_workspace_context_index(stored), **base}


def read_workspace_context_index(
    conn: sqlite3.Connection,
    workspace_id: str,
    user_id: int,
    *,
    query: str = "",
    offset: int = 0,
    limit: int = 8,
) -> dict[str, Any]:
    current = get_current_workspace_context_index(conn, workspace_id, user_id)
    if current["status"] != "completed":
        return {
            "error": "workspace_index_not_ready",
            "workspace_id": workspace_id,
            "status": current["status"],
            "paper_count": current["paper_count"],
        }
    return {
        "workspace_id": workspace_id,
        "workspace_title": current["workspace_title"],
        "status": "completed",
        "workspace_fingerprint": current["workspace_fingerprint"],
        "paper_count": current["paper_count"],
        **_workspace_index_page(str(current["index_markdown"]), query, offset, limit),
    }


def parse_paper_index_markdown(index_markdown: str, spec: dict[str, Any]) -> ParsedPaperIndex:
    text = index_markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or "## Header" not in text or "## Content" not in text:
        raise ValueError("invalid_paper_index")
    header_block, content_block = _index_blocks(text)
    labels = [*FIXED_HEADER_FIELDS, *[str(item["label"]) for item in context_spec_fields(spec)]]
    header: dict[str, str] = {}
    for line in header_block.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError("invalid_paper_index")
        label, value = line.split(":", 1)
        label, value = label.strip(), _single_line(value)
        if label not in labels or label in header or not value:
            raise ValueError("invalid_paper_index")
        header[label] = value
    if set(header) != set(labels):
        raise ValueError("invalid_paper_index")
    entries = _parse_index_entries(content_block)
    _validate_entry_sequence(entries)
    if not entries:
        raise ValueError("invalid_paper_index")
    return ParsedPaperIndex(header=header, entries=entries)


def render_paper_index_markdown(parsed: ParsedPaperIndex) -> str:
    lines = [
        "---",
        f"# {parsed.header['Title']}",
        f"# {parsed.header['Venue']}",
        "# 索引条目",
        "---",
        "",
        "## Header",
        "",
        *(f"{label}: {value}" for label, value in parsed.header.items()),
        "",
        "## Content",
    ]
    major = ""
    for entry in parsed.entries:
        new_major, _ = entry["entry_id"].split(".", 1)
        if new_major != major:
            major = new_major
            lines.extend(["", f"### {major}. {entry['topic']}", ""])
        if "\n" in entry["quote"]:
            lines.append(f"({entry['entry_id']}) [原文]")
            lines.extend("> " + item if item else ">" for item in entry["quote"].splitlines())
        else:
            lines.append(f"({entry['entry_id']}) [原文] {entry['quote']}")
    return "\n".join(lines).strip() + "\n"


def render_workspace_context_index(
    *,
    workspace_title: str,
    workspace_fingerprint: str,
    spec: dict[str, Any],
    paper_indexes: list[dict[str, Any]],
) -> str:
    lines = [
        "# Workspace Context Index",
        "",
        f"Workspace: {_single_line(workspace_title)}",
        f"Spec-Version: {CONTEXT_SPEC_VERSION}",
        f"Renderer-Version: {WORKSPACE_INDEX_RENDERER_VERSION}",
        f"Workspace-Fingerprint: {workspace_fingerprint}",
    ]
    for index in paper_indexes:
        header = index["header"]
        overview = _paper_l1_overview(index)
        topic_titles = _paper_index_topic_titles(index)
        lines.extend(
            [
                "",
                f"## {_single_line(str(header['Title']))}",
                "",
                f"Paper-Ref: paper:{int(index['paper_id'])}",
                f"Source-Hash: {index['source_hash']}",
                f"Overview: {overview}",
                *([f"Topics: {'; '.join(topic_titles)}"] if topic_titles else []),
                f"L2: paper:{int(index['paper_id'])}.index.md",
                f"Verified-Entries: {len(index['evidence'])}",
            ]
        )
    if not paper_indexes:
        lines.extend(["", "No completed paper indexes are available."])
    return "\n".join(lines).strip() + "\n"


def _validate_paper_index_evidence(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    source_hash: str,
    spec: dict[str, Any],
    parsed: ParsedPaperIndex,
    evidence: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    supplied = list(evidence)
    if len(supplied) != len(parsed.entries):
        raise ValueError("invalid_paper_index")
    by_entry: dict[str, dict[str, Any]] = {}
    for item in supplied:
        entry_id = str(item.get("entry_id") or "")
        if not entry_id or entry_id in by_entry:
            raise ValueError("invalid_paper_index")
        by_entry[entry_id] = item
    known_fields = {str(field["key"]) for field in context_spec_fields(spec)}
    required_fields = {
        str(field["key"])
        for field in context_spec_fields(spec)
        if bool(field["evidence_required"])
    }
    covered: set[str] = set()
    locations: set[tuple[str, int, int]] = set()
    normalized: list[dict[str, Any]] = []
    for entry in parsed.entries:
        item = by_entry.get(entry["entry_id"])
        if item is None:
            raise ValueError("invalid_paper_index")
        section = get_paper_section(conn, paper_id, str(item.get("section_id") or ""))
        if section is None:
            raise ValueError("invalid_paper_index")
        locator = find_quote(str(section["content"]), entry["quote"])
        if locator is None or locator != (
            int(item.get("quote_start", -1)),
            int(item.get("quote_end", -1)),
        ):
            raise ValueError("invalid_paper_index")
        quote_hash = _text_hash(entry["quote"])
        if str(item.get("source_hash") or source_hash) != source_hash or item.get("quote_hash") not in {None, "", quote_hash}:
            raise ValueError("invalid_paper_index")
        location = (str(section["section_id"]), locator[0], locator[1])
        if location in locations:
            raise ValueError("invalid_paper_index")
        locations.add(location)
        keys = item.get("field_keys") or []
        if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
            raise ValueError("invalid_paper_index")
        field_keys = sorted(set(keys))
        if not set(field_keys).issubset(known_fields):
            raise ValueError("invalid_paper_index")
        covered.update(field_keys)
        normalized.append(
            {
                "entry_id": entry["entry_id"],
                "topic": entry["topic"],
                "paper_id": paper_id,
                "source_hash": source_hash,
                "section_id": str(section["section_id"]),
                "quote": entry["quote"],
                "quote_start": locator[0],
                "quote_end": locator[1],
                "quote_hash": quote_hash,
                "field_keys": field_keys,
            }
        )
    if not required_fields.issubset(covered):
        raise ValueError("invalid_paper_index")
    return normalized


def _deterministic_paper_index(
    paper: Any,
    source_hash: str,
    sections: list[dict[str, Any]],
    spec: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    candidates = [
        (section, _quote_from_section(str(section["content"])))
        for section in sections
        if str(section["section_id"]) != "references"
    ]
    candidates = [(section, quote) for section, quote in candidates if quote]
    if not candidates:
        raise ValueError("paper_content_unavailable")
    assignments: list[tuple[dict[str, Any], str, list[str]]] = []
    positions: dict[tuple[str, int, int], int] = {}
    for field in context_spec_fields(spec):
        section, quote = _best_field_candidate(str(field["key"]), candidates)
        locator = find_quote(str(section["content"]), quote)
        if locator is None:
            raise ValueError("invalid_paper_index")
        identity = (str(section["section_id"]), locator[0], locator[1])
        existing = positions.get(identity)
        if existing is None:
            positions[identity] = len(assignments)
            assignments.append((section, quote, [str(field["key"])]))
        else:
            assignments[existing][2].append(str(field["key"]))
    header: dict[str, str] = {
        "Title": _single_line(str(paper.title)) or "Untitled paper",
        "Year": _year(str(paper.published_at)),
        "Venue": _single_line(str(paper.venue or paper.source)) or "Unknown",
        "Abstract": _shorten(_single_line(str(paper.abstract)), 800) or "Not provided.",
    }
    for field in context_spec_fields(spec):
        key, label = str(field["key"]), str(field["label"])
        header[label] = _shorten(
            _single_line(next((quote for _, quote, keys in assignments if key in keys), candidates[0][1])),
            280,
        )
    entries: list[dict[str, str]] = []
    sidecar: list[dict[str, Any]] = []
    for ordinal, (section, quote, field_keys) in enumerate(assignments, start=1):
        entry_id = f"{ordinal}.1"
        entries.append({"entry_id": entry_id, "topic": _topic_for_keys(field_keys), "quote": quote})
        locator = find_quote(str(section["content"]), quote)
        if locator is None:
            raise ValueError("invalid_paper_index")
        sidecar.append(
            {
                "entry_id": entry_id,
                "paper_id": int(paper.id),
                "source_hash": source_hash,
                "section_id": str(section["section_id"]),
                "quote_start": locator[0],
                "quote_end": locator[1],
                "quote_hash": _text_hash(quote),
                "field_keys": sorted(set(field_keys)),
            }
        )
    return render_paper_index_markdown(ParsedPaperIndex(header, entries)), sidecar


def _best_field_candidate(
    field_key: str, candidates: list[tuple[dict[str, Any], str]]
) -> tuple[dict[str, Any], str]:
    terms = set(re.findall(r"[a-z]+", field_key.replace("_", " ").lower()))
    return sorted(
        candidates,
        key=lambda item: (
            -sum(
                term in _section_title(str(item[0]["content"]), str(item[0]["section_id"])).lower()
                for term in terms
            ),
            len(item[1]),
            str(item[0]["section_id"]),
        ),
    )[0]


def _topic_for_keys(field_keys: list[str]) -> str:
    return " / ".join(key.replace("_", " ").title() for key in sorted(set(field_keys)))


def workspace_scope_snapshot(
    conn: sqlite3.Connection, workspace: dict[str, Any], user_id: int
) -> list[dict[str, Any]]:
    requested = sorted(
        {int(item["paper_id"]) for item in workspace.get("items", []) if item.get("paper_id") is not None}
    )
    accessible = existing_accessible_paper_ids(conn, requested, user_id)
    result: list[dict[str, Any]] = []
    for paper_id in requested:
        if paper_id not in accessible:
            result.append({"paper_id": paper_id, "accessible": False, "ready": False, "source_hash": None, "document_status": "inaccessible"})
            continue
        document = get_paper_document(conn, paper_id)
        source_hash = str(document.get("source_hash") or "") if document else ""
        result.append(
            {
                "paper_id": paper_id,
                "accessible": True,
                "ready": bool(document and str(document.get("status")) == "completed" and _is_hash(source_hash)),
                "source_hash": source_hash or None,
                "document_status": str(document.get("status")) if document else "missing",
            }
        )
    return result


def workspace_fingerprint(workspace_id: str, scope: list[dict[str, Any]], spec_hash: str) -> str:
    return hashlib.sha256(
        canonical_json(
            {
                "workspace_id": workspace_id,
                "papers": [
                    {"paper_id": int(item["paper_id"]), "access": "accessible" if item["accessible"] else "inaccessible", "source_hash": item["source_hash"], "document_status": item["document_status"]}
                    for item in scope
                ],
                "spec_hash": spec_hash,
                "renderer_version": WORKSPACE_INDEX_RENDERER_VERSION,
            }
        ).encode("utf-8")
    ).hexdigest()


def serialize_paper_context_index(value: dict[str, Any]) -> dict[str, Any]:
    header = _decode_object(value.get("header_json"))
    evidence = _decode_list(value.get("evidence_json"))
    return {
        "workspace_id": str(value.get("workspace_id") or ""),
        "paper_id": int(value.get("paper_id") or 0),
        "spec_version": int(value.get("spec_version") or CONTEXT_SPEC_VERSION),
        "spec_hash": str(value.get("spec_hash") or ""),
        "source_hash": str(value.get("source_hash") or ""),
        "status": str(value.get("status") or "not_ready"),
        "error": value.get("error"),
        "raw_markdown": _public_l2_raw_markdown(value.get("raw_markdown")),
        "index_markdown": _public_l2_index_markdown(value.get("index_markdown")),
        "header": {
            str(key): str(item)
            for key, item in header.items()
            if str(key) != "Abstract"
        },
        "evidence": evidence,
        "evidence_count": len(evidence),
        "content_hash": str(value.get("content_hash") or ""),
        "created_at": value.get("created_at"),
        "updated_at": value.get("updated_at"),
    }


def _public_l2_raw_markdown(value: Any) -> str:
    text = str(value or "")
    draft = _decode_object(text)
    if not draft or "overview" not in draft:
        return text
    public_draft = dict(draft)
    public_draft.pop("overview", None)
    return canonical_json(public_draft)


def _public_l2_index_markdown(value: Any) -> str:
    lines = str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    public_lines: list[str] = []
    skipping_overview = False
    in_header = False

    for line in lines:
        stripped = line.strip()
        if stripped == "## Overview":
            skipping_overview = True
            continue
        if skipping_overview:
            if stripped.startswith("## "):
                skipping_overview = False
            else:
                continue
        if stripped == "## Header":
            in_header = True
        elif stripped.startswith("## "):
            in_header = False
        if in_header and stripped.startswith("Abstract:"):
            continue
        public_lines.append(line)

    return "\n".join(public_lines).strip() + "\n" if public_lines else ""


def serialize_workspace_context_index(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "workspace_id": str(value.get("workspace_id") or ""),
        "spec_version": int(value.get("spec_version") or CONTEXT_SPEC_VERSION),
        "spec_hash": str(value.get("spec_hash") or ""),
        "workspace_fingerprint": str(value.get("workspace_fingerprint") or ""),
        "status": str(value.get("status") or "not_ready"),
        "error": value.get("error"),
        "index_markdown": str(value.get("index_markdown") or ""),
        "content_hash": str(value.get("content_hash") or ""),
        "created_at": value.get("created_at"),
        "updated_at": value.get("updated_at"),
    }


def _index_blocks(text: str) -> tuple[str, str]:
    header_end = text.index("## Header") + len("## Header")
    content_start = text.index("## Content")
    if content_start <= header_end:
        raise ValueError("invalid_paper_index")
    return text[header_end:content_start].strip(), text[content_start + len("## Content"):].strip()


def _parse_index_entries(content: str) -> list[dict[str, str]]:
    topic = "Evidence"
    entries: list[dict[str, str]] = []
    lines = content.splitlines()
    index = 0
    while index < len(lines):
        heading = re.match(r"^###\s+(?:\d+\.\s*)?(.*\S)\s*$", lines[index])
        if heading:
            topic = _single_line(heading.group(1)) or "Evidence"
            index += 1
            continue
        inline = _ENTRY_RE.match(lines[index])
        if inline:
            entries.append({"entry_id": inline.group("entry_id"), "topic": topic, "quote": inline.group("quote")})
            index += 1
            continue
        block = _BLOCK_ENTRY_RE.match(lines[index])
        if block:
            index += 1
            quote_lines: list[str] = []
            while index < len(lines) and lines[index].startswith(">"):
                quote_lines.append(lines[index][2:] if lines[index].startswith("> ") else "")
                index += 1
            if not quote_lines:
                raise ValueError("invalid_paper_index")
            entries.append({"entry_id": block.group("entry_id"), "topic": topic, "quote": "\n".join(quote_lines)})
            continue
        index += 1
    return entries


def _validate_entry_sequence(entries: list[dict[str, str]]) -> None:
    seen: set[str] = set()
    current_major = 0
    last_major = 0
    expected_minor = 1
    for entry in entries:
        entry_id = entry["entry_id"]
        if entry_id in seen:
            raise ValueError("invalid_paper_index")
        seen.add(entry_id)
        major_text, minor_text = entry_id.split(".", 1)
        major, minor = int(major_text), int(minor_text)
        if major < 1 or minor < 1:
            raise ValueError("invalid_paper_index")
        if major != current_major:
            if major != last_major + 1 or minor != 1:
                raise ValueError("invalid_paper_index")
            current_major, last_major, expected_minor = major, major, 2
        elif minor != expected_minor:
            raise ValueError("invalid_paper_index")
        else:
            expected_minor += 1


def _workspace_index_page(markdown: str, query: str, offset: int, limit: int) -> dict[str, Any]:
    prefix, *papers = markdown.split("\n## ")
    terms = [term.lower() for term in re.findall(r"\w+", query)]
    matched = [paper for paper in papers if not terms or all(term in paper.lower() for term in terms)]
    safe_offset, safe_limit = max(0, offset), min(20, max(1, limit))
    page = matched[safe_offset : safe_offset + safe_limit]
    return {
        "query": query,
        "offset": safe_offset,
        "limit": safe_limit,
        "matched_count": len(matched),
        "has_more": safe_offset + len(page) < len(matched),
        "markdown": (prefix + "".join(f"\n## {paper}" for paper in page)).strip() + "\n",
    }


def _bounded_previews(sections: list[dict[str, Any]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for section in sections:
        title = _section_title(str(section["content"]), str(section["section_id"])).lower()
        if str(section["section_id"]) == "abstract" or "abstract" in title or "introduction" in title:
            result.append({"section_id": str(section["section_id"]), "text": _shorten(str(section["content"]), 1000)})
        if len(result) == 2:
            break
    return result


def _keyword_hits(sections: list[dict[str, Any]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for section in sections:
        for line in str(section["content"]).splitlines():
            if _KEYWORD_RE.search(line):
                result.append({"section_id": str(section["section_id"]), "text": _shorten(_single_line(line), 360)})
                if len(result) == 12:
                    return result
    return result


def _quote_from_section(content: str) -> str:
    body = re.sub(r"(?m)^#{1,6}[ \t]+.*(?:\n|$)", "", content).strip()
    for paragraph in (item.strip() for item in re.split(r"\n\s*\n", body) if item.strip()):
        if len(paragraph) < 24:
            continue
        match = _SENTENCE_RE.match(paragraph)
        quote = match.group(1).strip() if match else _shorten(paragraph, 900)
        if len(quote) >= 24 and find_quote(content, quote) is not None:
            return quote
    return ""


def _section_title(content: str, section_id: str) -> str:
    match = _HEADING_RE.search(content)
    return _single_line(match.group(1)) if match else f"Section {section_id}"


def _decode_object(value: Any) -> dict[str, Any]:
    try:
        decoded = json.loads(str(value or "{}"))
    except json.JSONDecodeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _decode_list(value: Any) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(str(value or "[]"))
    except json.JSONDecodeError:
        return []
    return [item for item in decoded if isinstance(item, dict)] if isinstance(decoded, list) else []


def _paper_l1_overview(index: dict[str, Any]) -> str:
    overview = _single_line(str(index.get("l1_overview") or ""))
    return _shorten(overview, 360) or "Not available"


def _paper_index_topic_titles(index: dict[str, Any], limit: int = 3) -> list[str]:
    draft = _decode_object(index.get("raw_markdown"))
    content = draft.get("content")
    if not isinstance(content, list):
        return []

    titles: list[str] = []
    for topic in content:
        if not isinstance(topic, dict):
            continue
        title = _single_line(str(topic.get("title") or ""))
        if title:
            titles.append(title)
        if len(titles) >= limit:
            break
    return titles


def _usable_header_value(value: Any) -> str:
    text = _single_line(str(value or ""))
    return "" if text.casefold() == "not stated" else text


def _single_line(value: str) -> str:
    return " ".join(value.split()).strip()


def _shorten(value: str, limit: int) -> str:
    compact = _single_line(value)
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"


def _year(value: str) -> str:
    match = re.search(r"\b(\d{4})\b", value)
    return match.group(1) if match else "Unknown"


def _text_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()



def _database_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        raise ValueError("workspace_builder_requires_file_database")
    return str(row[2])

def _is_hash(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{64}", value))
