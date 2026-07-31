from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from ....repositories.uploads import accessible_paper_condition
from ...search import extract_snippet


MAX_CATALOG_LIMIT = 40
MAX_OPEN_CHARS = 12_000
MAX_TOTAL_OPEN_CHARS = 24_000


class ToolInputError(ValueError):
    pass


class PaperToolbox:
    """Read-only paper tools based on metadata and explicit section references."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        allowed_paper_ids: list[int] | None = None,
        user_id: int = 1,
    ) -> None:
        self.conn = conn
        self.user_id = user_id
        self.allowed_paper_ids = set(allowed_paper_ids) if allowed_paper_ids else None
        self.opened_registry: dict[str, dict[str, Any]] = {}
        self.total_open_chars = 0

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "search_metadata":
            return self.search_metadata(**arguments)
        if name == "list_sections":
            return self.list_sections(**arguments)
        if name == "read_section":
            return self.read_section(**arguments)
        raise ToolInputError("unknown_tool")

    def search_metadata(
        self,
        query: str = "",
        category: str = "",
        paper_ids: list[int] | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        scope = self._resolve_scope(paper_ids)
        bounded_limit = _bounded_int(limit, 1, 20, "limit")
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            if not scope:
                return {"items": [], "count": 0}
            clauses.append("p.id IN ({})".format(",".join("?" for _ in scope)))
            params.extend(sorted(scope))
        cleaned_query = str(query).strip()
        cleaned_category = str(category).strip()
        if len(cleaned_query) > 500 or len(cleaned_category) > 80:
            raise ToolInputError("search_term_too_long")
        if cleaned_category:
            clauses.append("p.primary_category = ?")
            params.append(cleaned_category)
        access_condition, access_params = accessible_paper_condition("p", self.user_id)
        clauses.append(access_condition)
        params.extend(access_params)
        rows = self.conn.execute(
            f"""
            SELECT p.id, p.source, p.source_id, p.source_url, p.venue, p.title,
                   p.authors_json, p.abstract, p.primary_category, p.published_at,
                   p.processing_status
            FROM papers p
            WHERE {' AND '.join(clauses)}
            ORDER BY p.published_at DESC, p.id DESC
            """,
            tuple(params),
        ).fetchall()
        needle = cleaned_query.lower()
        tokens = {
            token
            for token in re.findall(r"[a-z0-9][a-z0-9._+-]{2,}", needle)
            if token not in {"and", "the", "for", "with", "arxiv", "paper", "papers"}
        }
        ranked: list[tuple[float, str, int, dict[str, Any]]] = []
        for row in rows:
            authors = json.loads(str(row["authors_json"]))
            haystack = " ".join(
                [
                    str(row["title"]),
                    str(row["abstract"]),
                    " ".join(authors),
                    str(row["primary_category"]),
                ]
            ).lower()
            matched = {token for token in tokens if token in haystack}
            phrase = bool(needle and needle in haystack)
            if needle and not phrase and not matched:
                continue
            title = str(row["title"]).lower()
            score = (100.0 if phrase else 0.0) + len(matched) / max(len(tokens), 1)
            score += 2.0 * sum(token in title for token in matched) / max(len(tokens), 1)
            ranked.append(
                (
                    score,
                    str(row["published_at"]),
                    int(row["id"]),
                    {
                        "paper_id": int(row["id"]),
                        "source": str(row["source"]),
                        "source_id": str(row["source_id"]),
                        "source_url": row["source_url"],
                        "venue": row["venue"],
                        "title": str(row["title"]),
                        "authors": authors,
                        "abstract_snippet": str(row["abstract"])[:500],
                        "category": str(row["primary_category"]),
                        "published_at": str(row["published_at"]),
                        "processing_status": str(row["processing_status"]),
                    },
                )
            )
        ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return {"items": [item[3] for item in ranked[:bounded_limit]], "count": min(len(ranked), bounded_limit)}

    def list_sections(
        self,
        paper_ids: list[int] | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        scope = self._resolve_scope(paper_ids)
        if scope is not None and not scope:
            return {"items": [], "count": 0}
        bounded_limit = _bounded_int(limit, 1, MAX_CATALOG_LIMIT, "limit")
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            clauses.append("ps.paper_id IN ({})".format(",".join("?" for _ in scope)))
            params.extend(sorted(scope))
        access_condition, access_params = accessible_paper_condition("p", self.user_id)
        clauses.append(access_condition)
        params.extend(access_params)
        rows = self.conn.execute(
            f"""
            SELECT ps.paper_id, ps.section_id, ps.content, p.title
            FROM paper_sections ps JOIN papers p ON p.id = ps.paper_id
            WHERE {' AND '.join(clauses)}
            ORDER BY ps.paper_id, ps.rowid
            """,
            tuple(params),
        ).fetchall()
        items = [
            {
                "paper_id": int(row["paper_id"]),
                "paper_title": str(row["title"]),
                "section_id": str(row["section_id"]),
                "preview": extract_snippet(str(row["content"]), 500),
            }
            for row in rows[:bounded_limit]
        ]
        return {"items": items, "count": len(items)}

    def read_section(self, paper_id: int, section_id: str, max_chars: int = 8_000) -> dict[str, Any]:
        if type(paper_id) is not int or paper_id < 1:
            raise ToolInputError("invalid_paper_id")
        if self.allowed_paper_ids is not None and paper_id not in self.allowed_paper_ids:
            raise ToolInputError("paper_out_of_scope")
        if not str(section_id).strip():
            raise ToolInputError("section_required")
        bounded_chars = _bounded_int(max_chars, 200, MAX_OPEN_CHARS, "max_chars")
        remaining = MAX_TOTAL_OPEN_CHARS - self.total_open_chars
        if remaining < 200:
            raise ToolInputError("section_budget_exceeded")
        row = self.conn.execute(
            """
            SELECT ps.content, p.title
            FROM paper_sections ps JOIN papers p ON p.id = ps.paper_id
            WHERE ps.paper_id = ? AND ps.section_id = ?
              AND """ + accessible_paper_condition("p", self.user_id)[0],
            (paper_id, str(section_id).strip(), *accessible_paper_condition("p", self.user_id)[1]),
        ).fetchone()
        if row is None:
            raise ToolInputError("section_not_found")
        content = str(row["content"])
        if len(content) > min(bounded_chars, remaining):
            raise ToolInputError("section_too_large")
        self.total_open_chars += len(content)
        evidence_id = f"S{len(self.opened_registry) + 1}"
        item = {
            "evidence_id": evidence_id,
            "paper_id": paper_id,
            "paper_title": str(row["title"]),
            "section_id": str(section_id).strip(),
            "content": content,
        }
        self.opened_registry[evidence_id] = item
        return item

    def citations(self, evidence_ids: list[str] | None = None) -> list[dict[str, Any]]:
        requested = list(self.opened_registry) if evidence_ids is None else evidence_ids
        return [self.opened_registry[evidence_id] for evidence_id in requested if evidence_id in self.opened_registry]

    def _resolve_scope(self, requested: list[int] | None) -> set[int] | None:
        if requested is None:
            return set(self.allowed_paper_ids) if self.allowed_paper_ids is not None else None
        if not isinstance(requested, list) or len(requested) > 20:
            raise ToolInputError("invalid_paper_ids")
        if any(type(item) is not int or item <= 0 for item in requested):
            raise ToolInputError("invalid_paper_ids")
        scope = set(requested)
        if self.allowed_paper_ids is not None and not scope.issubset(self.allowed_paper_ids):
            raise ToolInputError("paper_out_of_scope")
        return scope


PAPER_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_metadata",
            "description": "Search paper metadata only.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 500},
                    "category": {"type": "string", "maxLength": 80},
                    "paper_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}, "maxItems": 20},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_sections",
            "description": "List explicit section identifiers and previews for parsed papers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}, "maxItems": 20},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_CATALOG_LIMIT},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_section",
            "description": "Read a complete explicit section by paper_id and section_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_id": {"type": "integer", "minimum": 1},
                    "section_id": {"type": "string", "minLength": 1, "maxLength": 160},
                    "max_chars": {"type": "integer", "minimum": 200, "maximum": MAX_OPEN_CHARS},
                },
                "required": ["paper_id", "section_id"],
                "additionalProperties": False,
            },
        },
    },
]


def _bounded_int(value: Any, minimum: int, maximum: int, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolInputError(f"invalid_{name}") from exc
    if parsed < minimum or parsed > maximum:
        raise ToolInputError(f"invalid_{name}")
    return parsed
