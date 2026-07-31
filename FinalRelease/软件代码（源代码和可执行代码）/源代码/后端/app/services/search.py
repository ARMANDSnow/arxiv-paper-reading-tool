from __future__ import annotations

import re
import sqlite3
from typing import Any

from ..repositories.uploads import accessible_paper_condition
from .llm import LLMClient
from .text_utils import keyword_score


def extract_snippet(content: str, limit: int = 150) -> str:
    lines = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line.lstrip("- ").strip())
    return " ".join(lines)[:limit]


def _search_sections(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    paper_ids: list[int] | None,
    user_id: int,
) -> list[dict[str, Any]]:
    access_condition, access_params = accessible_paper_condition("p", user_id)
    clauses = [access_condition]
    params: list[Any] = list(access_params)
    if paper_ids:
        clauses.append("ps.paper_id IN ({})".format(",".join("?" for _ in paper_ids)))
        params.extend(paper_ids)
    rows = conn.execute(
        f"""
        SELECT ps.paper_id, ps.section_id, ps.content, p.title AS paper_title,
               p.source, p.source_id, p.source_url, p.primary_category
        FROM paper_sections ps JOIN papers p ON p.id = ps.paper_id
        WHERE {' AND '.join(clauses)}
        ORDER BY ps.paper_id, ps.rowid
        """,
        tuple(params),
    ).fetchall()
    results = []
    for row in rows:
        score = keyword_score(query, f"{row['paper_title']} {row['section_id']} {row['content']}")
        if query.strip() and score <= 0:
            continue
        results.append(
            {
                "paper_id": int(row["paper_id"]),
                "paper_title": str(row["paper_title"]),
                "source": "section",
                "paper_source": str(row["source"]),
                "source_id": str(row["source_id"]),
                "source_url": row["source_url"],
                "pdf_view_url": f"/api/papers/{int(row['paper_id'])}/pdf",
                "primary_category": str(row["primary_category"]),
                "section": str(row["section_id"]),
                "section_id": str(row["section_id"]),
                "section_title": str(row["section_id"]),
                "content": str(row["content"]),
                "score": round(float(score), 4),
            }
        )
    results.sort(key=lambda item: (item["score"], item["paper_id"], item["section_id"]), reverse=True)
    return results[:limit]


def _search_wiki_sections(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    paper_ids: list[int] | None,
    user_id: int,
) -> list[dict[str, Any]]:
    access_condition, access_params = accessible_paper_condition("p", user_id)
    rows = conn.execute(
        f"""
        SELECT ws.id, ws.paper_id, ws.section, ws.title AS section_title, ws.content,
               p.title AS paper_title, p.source, p.source_id, p.source_url, p.primary_category
        FROM wiki_sections ws JOIN papers p ON p.id = ws.paper_id
        WHERE {access_condition}
        ORDER BY ws.updated_at DESC
        """,
        access_params,
    ).fetchall()
    allowed = set(paper_ids or [])
    results = []
    for row in rows:
        if allowed and int(row["paper_id"]) not in allowed:
            continue
        score = keyword_score(query, str(row["content"]) + " " + str(row["paper_title"]))
        if query.strip() and score <= 0:
            continue
        results.append(
            {
                "id": int(row["id"]),
                "paper_id": int(row["paper_id"]),
                "paper_title": str(row["paper_title"]),
                "source": "wiki",
                "paper_source": str(row["source"]),
                "source_id": str(row["source_id"]),
                "source_url": row["source_url"],
                "primary_category": str(row["primary_category"]),
                "section": str(row["section"]),
                "section_title": str(row["section_title"]),
                "content": str(row["content"]),
                "score": round(float(score), 4),
            }
        )
    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:limit]


def search_wiki(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 8,
    paper_ids: list[int] | None = None,
    user_id: int = 1,
) -> list[dict[str, Any]]:
    combined = [
        *_search_sections(conn, query, limit, paper_ids, user_id),
        *_search_wiki_sections(conn, query, limit, paper_ids, user_id),
    ]
    combined.sort(key=lambda item: item["score"], reverse=True)
    return combined[:limit]


def answer_question(
    conn: sqlite3.Connection,
    question: str,
    paper_ids: list[int] | None = None,
    user_id: int = 1,
) -> dict[str, Any]:
    evidence = [
        item
        for item in _search_sections(conn, question, 5, paper_ids, user_id)
        if item["score"] >= 0.08
    ]
    if not evidence:
        return {
            "answer": "No parsed paper sections are available for a grounded answer.",
            "citations": [],
            "confidence": 0.1,
            "agent_trace": ["ClassicQA", "SectionReader", "EvidenceValidator"],
        }
    evidence_text = "\n\n".join(
        f"[{index + 1}] Paper: {item['paper_title']}\nSection: {item['section_id']}\n"
        f"Text: {extract_snippet(item['content'], 500)}"
        for index, item in enumerate(evidence)
    )
    answer = LLMClient().complete(
        "Answer only from the provided paper sections. Do not invent sources.",
        f"Question: {question}\n\nEvidence:\n{evidence_text}\n\nAnswer concisely and cite evidence numbers.",
    ).strip()
    return {
        "answer": answer,
        "citations": evidence,
        "confidence": round(min(0.92, 0.55 + sum(item["score"] for item in evidence[:3]) / 3), 2),
        "agent_trace": ["ClassicQA", "SectionReader", "LLMAnswerSynthesizer", "EvidenceValidator"],
    }


def build_graph(
    conn: sqlite3.Connection,
    topic: str = "",
    limit: int = 42,
    user_id: int = 1,
) -> dict[str, Any]:
    access_condition, access_params = accessible_paper_condition("p", user_id)
    concept_rows = conn.execute(
        f"""
        SELECT c.id, c.name, c.description, COUNT(pc.paper_id) AS paper_count
        FROM concepts c
        JOIN paper_concepts pc ON pc.concept_id = c.id
        JOIN papers p ON p.id = pc.paper_id
        WHERE {access_condition}
        GROUP BY c.id ORDER BY paper_count DESC, c.name LIMIT ?
        """,
        (*access_params, limit),
    ).fetchall()
    topic_norm = topic.strip().lower()
    nodes = [
        {
            "id": f"c-{row['id']}",
            "label": row["name"],
            "type": "concept",
            "description": row["description"],
            "weight": row["paper_count"],
        }
        for row in concept_rows
        if not topic_norm
        or topic_norm in str(row["name"]).lower()
        or topic_norm in str(row["description"]).lower()
    ]
    visible_concepts = {int(node["id"].split("-")[1]) for node in nodes}
    if not visible_concepts:
        return {"nodes": [], "links": []}
    placeholders = ",".join("?" for _ in visible_concepts)
    concept_ids = sorted(visible_concepts)
    paper_rows = conn.execute(
        f"""
        SELECT DISTINCT p.id, p.title, p.primary_category
        FROM papers p JOIN paper_concepts pc ON pc.paper_id = p.id
        WHERE pc.concept_id IN ({placeholders}) AND {access_condition}
        ORDER BY p.published_at DESC LIMIT 16
        """,
        (*concept_ids, *access_params),
    ).fetchall()
    nodes.extend(
        {
            "id": f"p-{row['id']}",
            "label": row["title"],
            "type": "paper",
            "category": row["primary_category"],
            "weight": 1,
        }
        for row in paper_rows
    )
    visible_papers = {int(node["id"].split("-")[1]) for node in nodes if node["type"] == "paper"}
    links = []
    for row in conn.execute(
        f"SELECT paper_id, concept_id, relation, weight FROM paper_concepts "
        f"WHERE concept_id IN ({placeholders})",
        tuple(concept_ids),
    ):
        if int(row["paper_id"]) in visible_papers:
            links.append(
                {
                    "source": f"p-{row['paper_id']}",
                    "target": f"c-{row['concept_id']}",
                    "relation": row["relation"],
                    "weight": row["weight"],
                }
            )
    return {"nodes": nodes, "links": links}
