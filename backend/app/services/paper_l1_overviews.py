from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..db.connection import connect
from ..repositories.paper_l1_overviews import (
    BACKGROUND_PRIORITY,
    INTERACTIVE_PRIORITY,
    claim_next_paper_l1_overviews,
    complete_paper_l1_overview,
    enqueue_paper_l1_overview,
    fail_paper_l1_overview,
    release_paper_l1_overviews,
    recover_expired_paper_l1_overviews,
)
from ..repositories.papers import get_paper_record
from ..repositories.uploads import accessible_paper_condition
from .llm import LLMClient, LLMServiceError


logger = logging.getLogger(__name__)
MAX_OVERVIEW_CHARS = 360
L1_BATCH_SIZE = 8
L1_LEASE_SECONDS = 180

_SYSTEM_PROMPT = """Generate one independently readable sentence for paper search.
It must state the paper's research problem, main method, and primary goal or conclusion.
Return only that one sentence, with no heading, quotation marks, Markdown, or explanation."""

_BATCH_SYSTEM_PROMPT = """Generate one independently readable sentence for every paper.
Each overview must state the paper's research problem, main method, and primary goal or conclusion.
Every overview must contain at most 360 characters.

Return exactly one JSON object:
{"items":[{"paper_id":123,"overview":"..."}]}

Return every requested paper_id exactly once. Do not add unknown paper IDs, Markdown,
commentary, headings, or any other fields."""


def _normalize_overview(value: str) -> str:
    overview = re.sub(r"\s+", " ", value).strip().strip("\"'")
    if not overview:
        raise ValueError("paper_l1_empty")
    if len(overview) > MAX_OVERVIEW_CHARS:
        raise ValueError("paper_l1_too_long")
    return overview


def _source_material(paper: Any) -> str:
    return f"Title: {paper.title}\nAbstract: {paper.abstract or ''}"


def _source_is_current(paper: Any, source_hash: str) -> bool:
    return (
        paper is not None
        and str(paper.asset_id or "").removeprefix("sha256:") == source_hash
    )


def generate_paper_l1(
    *,
    database_path: Path,
    paper_id: int,
    source_hash: str,
) -> str:
    with connect(database_path) as conn:
        paper = get_paper_record(conn, paper_id)
    if not _source_is_current(paper, source_hash):
        raise ValueError("paper_l1_source_changed")
    return _normalize_overview(
        LLMClient().complete(
            _SYSTEM_PROMPT,
            _source_material(paper),
            timeout_seconds=60,
            max_attempts=2,
        )
    )


def generate_paper_l1_batch(
    *,
    database_path: Path,
    jobs: list[dict[str, Any]],
) -> tuple[
    dict[int, str],
    dict[int, tuple[str, str, bool]],
]:
    papers: dict[int, Any] = {}
    with connect(database_path) as conn:
        for job in jobs:
            paper_id = int(job["paper_id"])
            papers[paper_id] = get_paper_record(conn, paper_id)

    failures: dict[int, tuple[str, str, bool]] = {}
    eligible: list[tuple[dict[str, Any], Any]] = []
    for job in jobs:
        paper_id = int(job["paper_id"])
        if not _source_is_current(papers[paper_id], str(job["source_hash"])):
            failures[paper_id] = (
                "paper_l1_source_changed",
                "paper_l1_source_changed",
                False,
            )
            continue
        eligible.append((job, papers[paper_id]))

    if not eligible:
        return {}, failures

    raw = LLMClient().complete(
        _BATCH_SYSTEM_PROMPT,
        json.dumps(
            {
                "papers": [
                    {
                        "paper_id": int(job["paper_id"]),
                        "title": paper.title,
                        "abstract": paper.abstract or "",
                    }
                    for job, paper in eligible
                ]
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        json_mode=True,
        timeout_seconds=60,
        max_attempts=2,
    )
    try:
        payload = json.loads(raw)
        items = payload["items"]
        if not isinstance(items, list):
            raise ValueError("items must be a list")
    except (TypeError, KeyError, ValueError, json.JSONDecodeError):
        for job, _paper in eligible:
            failures[int(job["paper_id"])] = (
                "paper_l1_batch_response_invalid",
                "paper_l1_batch_response_invalid",
                True,
            )
        return {}, failures

    expected_ids = {int(job["paper_id"]) for job, _paper in eligible}
    submitted: dict[int, str] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("paper_id"), int):
            continue
        paper_id = int(item["paper_id"])
        if paper_id not in expected_ids or paper_id in submitted:
            continue
        try:
            submitted[paper_id] = _normalize_overview(str(item.get("overview") or ""))
        except ValueError as exc:
            failures[paper_id] = (str(exc), str(exc), True)

    for paper_id in expected_ids:
        if paper_id not in submitted and paper_id not in failures:
            failures[paper_id] = (
                "paper_l1_batch_item_missing",
                "paper_l1_batch_item_missing",
                True,
            )
    return submitted, failures


class PaperL1OverviewExecutor:
    """Durable global L1 generator with priority, leases, and bounded batches."""

    def __init__(
        self,
        *,
        poll_seconds: float = 1.0,
        batch_size: int = L1_BATCH_SIZE,
        lease_seconds: int = L1_LEASE_SECONDS,
    ) -> None:
        self.database_path = get_settings().database_path
        self.worker_id = f"paper-l1-{uuid.uuid4()}"
        self.poll_seconds = poll_seconds
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_jobs: list[dict[str, Any]] = []
        self._active_lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with connect(self.database_path) as conn:
            recover_expired_paper_l1_overviews(conn)
            queued_count = queue_missing_global_paper_l1_overviews(conn)["queued_count"]
        if queued_count:
            logger.info("Queued %s missing global paper L1 overviews at startup", queued_count)
        self._thread = threading.Thread(
            target=self._run,
            name="paperwiki-paper-l1-overview",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        with self._active_lock:
            active_jobs = self._active_jobs
        if active_jobs:
            with connect(self.database_path) as conn:
                release_paper_l1_overviews(
                    conn,
                    worker_id=self.worker_id,
                    jobs=active_jobs,
                )
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def run_once(self) -> bool:
        with connect(self.database_path) as conn:
            recover_expired_paper_l1_overviews(conn)
            jobs = claim_next_paper_l1_overviews(
                conn,
                worker_id=self.worker_id,
                lease_seconds=self.lease_seconds,
                limit=self.batch_size,
            )
        if not jobs:
            return False

        with self._active_lock:
            self._active_jobs = jobs
        try:
            successes, failures = generate_paper_l1_batch(
                database_path=self.database_path,
                jobs=jobs,
            )
        except LLMServiceError as exc:
            successes = {}
            failures = {
                int(job["paper_id"]): (
                    "paper_l1_provider_failed",
                    f"{type(exc).__name__}: {exc}",
                    True,
                )
                for job in jobs
            }
        except Exception as exc:
            logger.exception("Paper L1 batch generation failed")
            successes = {}
            failures = {
                int(job["paper_id"]): (
                    "paper_l1_failed",
                    f"{type(exc).__name__}: {exc}",
                    False,
                )
                for job in jobs
            }

        try:
            jobs_by_id = {int(job["paper_id"]): job for job in jobs}
            with connect(self.database_path) as conn:
                for paper_id, overview in successes.items():
                    job = jobs_by_id[paper_id]
                    complete_paper_l1_overview(
                        conn,
                        paper_id=paper_id,
                        source_hash=str(job["source_hash"]),
                        worker_id=self.worker_id,
                        lease_generation=int(job["lease_generation"]),
                        overview=overview,
                    )
                for paper_id, (code, message, retryable) in failures.items():
                    job = jobs_by_id[paper_id]
                    fail_paper_l1_overview(
                        conn,
                        paper_id=paper_id,
                        source_hash=str(job["source_hash"]),
                        worker_id=self.worker_id,
                        lease_generation=int(job["lease_generation"]),
                        error_code=code,
                        error_message=message,
                        retryable=retryable,
                    )
        finally:
            with self._active_lock:
                self._active_jobs = []
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self.run_once()
            except Exception:
                logger.exception("Paper L1 executor iteration failed")
                self._stop.wait(min(2.0, self.poll_seconds * 2))
                continue
            if processed:
                continue
            self._wake.wait(self.poll_seconds)
            self._wake.clear()


def queue_paper_l1_overview(
    conn: Any,
    *,
    paper_id: int,
    source_hash: str,
    priority: int = INTERACTIVE_PRIORITY,
) -> dict[str, Any]:
    result = enqueue_paper_l1_overview(
        conn,
        paper_id=paper_id,
        source_hash=source_hash,
        priority=priority,
    )
    conn.commit()
    return result


def queue_missing_paper_l1_overviews(
    conn: Any,
    *,
    user_id: int,
) -> dict[str, int]:
    """Queue accessible downloaded papers that lack a current global L1."""

    access_condition, access_params = accessible_paper_condition("p", user_id)
    rows = conn.execute(
        f"""
        SELECT p.id AS paper_id, p.asset_id
        FROM papers p
        LEFT JOIN paper_l1_overviews l1 ON l1.paper_id = p.id
        WHERE {access_condition}
          AND p.asset_id IS NOT NULL
          AND (
              l1.paper_id IS NULL
              OR l1.source_hash != SUBSTR(p.asset_id, 8)
              OR l1.status = 'failed'
          )
        ORDER BY p.updated_at, p.id
        """,
        tuple(access_params),
    ).fetchall()
    for row in rows:
        enqueue_paper_l1_overview(
            conn,
            paper_id=int(row["paper_id"]),
            source_hash=str(row["asset_id"]).removeprefix("sha256:"),
            priority=BACKGROUND_PRIORITY,
        )
    conn.commit()
    return {"queued_count": len(rows)}


def queue_missing_global_paper_l1_overviews(conn: Any) -> dict[str, int]:
    """Queue downloaded papers without a current L1 after service startup."""

    rows = conn.execute(
        """
        SELECT p.id AS paper_id, p.asset_id
        FROM papers p
        LEFT JOIN paper_l1_overviews l1 ON l1.paper_id = p.id
        WHERE p.asset_id IS NOT NULL
          AND (
              l1.paper_id IS NULL
              OR l1.source_hash != SUBSTR(p.asset_id, 8)
              OR l1.status = 'failed'
          )
        ORDER BY p.updated_at, p.id
        """
    ).fetchall()
    for row in rows:
        enqueue_paper_l1_overview(
            conn,
            paper_id=int(row["paper_id"]),
            source_hash=str(row["asset_id"]).removeprefix("sha256:"),
            priority=BACKGROUND_PRIORITY,
        )
    conn.commit()
    return {"queued_count": len(rows)}
