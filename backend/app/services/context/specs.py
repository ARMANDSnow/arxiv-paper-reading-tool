from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


CONTEXT_SPEC_VERSION = 3
WORKSPACE_SPEC_SCHEMA_VERSION = 1
WORKSPACE_INDEX_RENDERER_VERSION = "workspace-context-index-v3"
FIXED_HEADER_FIELDS = ("Title", "Year", "Venue", "Abstract")
_FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


class WorkspaceIndexField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1, max_length=48)
    label: str = Field(min_length=1, max_length=80)
    value_kind: Literal["short_text", "long_text", "tags"]
    description: str = Field(min_length=1, max_length=500)
    evidence_required: bool = True

    @model_validator(mode="after")
    def validate_key(self) -> "WorkspaceIndexField":
        if not _FIELD_KEY_RE.fullmatch(self.key):
            raise ValueError("field key must be lower snake_case")
        return self


class WorkspaceIndexSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = WORKSPACE_SPEC_SCHEMA_VERSION
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4_000)
    header_fields: list[WorkspaceIndexField] = Field(default_factory=list, max_length=8)
    fields: list[WorkspaceIndexField] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_fields(self) -> "WorkspaceIndexSpec":
        all_fields = [*self.header_fields, *self.fields]
        if not 3 <= len(all_fields) <= 8:
            raise ValueError("workspace spec must define between 3 and 8 fields")
        keys = [item.key for item in all_fields]
        if len(set(keys)) != len(keys):
            raise ValueError("workspace spec field keys must be unique")
        return self


def default_context_spec(
    *,
    workspace_title: str = "Workspace",
    workspace_description: str = "",
) -> dict[str, Any]:
    return WorkspaceIndexSpec(
        title=_single_line(workspace_title) or "Workspace",
        description=_single_line(workspace_description),
        header_fields=[
            WorkspaceIndexField(
                key="layer",
                label="Layer",
                value_kind="short_text",
                description="The primary system, model, or deployment layer discussed by the paper.",
                evidence_required=True,
            )
        ],
        fields=[
            WorkspaceIndexField(
                key="problem",
                label="Problem",
                value_kind="short_text",
                description="The concrete problem or limitation addressed by the paper.",
                evidence_required=True,
            ),
            WorkspaceIndexField(
                key="method",
                label="Method",
                value_kind="short_text",
                description="The paper's central mechanism, model, or approach.",
                evidence_required=True,
            ),
            WorkspaceIndexField(
                key="metric",
                label="Metric",
                value_kind="tags",
                description="Metrics, objectives, or evaluation criteria used by the paper.",
                evidence_required=True,
            ),
            WorkspaceIndexField(
                key="benchmark",
                label="Benchmark",
                value_kind="tags",
                description="Datasets, workloads, benchmarks, or experiment settings.",
                evidence_required=True,
            ),
            WorkspaceIndexField(
                key="limitations",
                label="Limitations",
                value_kind="short_text",
                description="Explicit limitations, scope boundaries, or unresolved constraints.",
                evidence_required=True,
            ),
        ],
    ).model_dump(mode="json")


def validate_context_spec(value: Any) -> dict[str, Any]:
    try:
        return WorkspaceIndexSpec.model_validate(value).model_dump(mode="json")
    except Exception as exc:
        raise ValueError("invalid_context_spec") from exc


def context_spec_fields(value: dict[str, Any]) -> list[dict[str, Any]]:
    spec = validate_context_spec(value)
    return [
        *[dict(item) for item in spec["header_fields"]],
        *[dict(item) for item in spec["fields"]],
    ]


def collect_spec_hints(
    *,
    workspace_title: str,
    workspace_description: str,
    papers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Create bounded, non-RAG input suitable for a Workspace Spec proposal."""
    return {
        "workspace": {
            "title": _single_line(workspace_title),
            "description": _single_line(workspace_description),
        },
        "papers": [
            {
                "paper_id": int(paper["paper_id"]),
                "title": _single_line(str(paper.get("title") or ""))[:300],
                "abstract": _single_line(str(paper.get("abstract") or ""))[:1_200],
                "section_catalog": list(paper.get("section_catalog") or [])[:40],
                "previews": list(paper.get("previews") or [])[:6],
                "keyword_hits": list(paper.get("keyword_hits") or [])[:12],
            }
            for paper in papers[:40]
        ],
    }


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _single_line(value: str) -> str:
    return " ".join(value.split()).strip()
