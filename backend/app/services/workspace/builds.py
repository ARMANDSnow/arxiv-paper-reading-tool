from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ...config import get_settings
from ...db.connection import connect
from ...repositories.context_indexes import (
    remove_workspace_paper_indexes_not_in,
    save_workspace_paper_index_failure,
)
from ...repositories.workspace_builds import (
    assert_workspace_build_lease,
    claim_next_workspace_build_job,
    complete_workspace_paper_task,
    fail_workspace_build_job,
    fail_workspace_paper_task,
    finish_workspace_build_job,
    heartbeat_workspace_build_job,
    recover_expired_workspace_build_jobs,
    save_workspace_build_header_spec,
    start_workspace_paper_task,
    update_workspace_build_phase,
)
from ..agent.subagent.index_builder import build_paper_index_with_agent
from ..agent.subagent.header_spec_designer import design_workspace_header_spec_with_agent
from ..context.indexes import (
    ensure_workspace_context_spec,
    render_workspace_context_index_from_completed,
    workspace_scope_snapshot,
)
from ..context.specs import (
    CONTEXT_SPEC_VERSION,
    content_hash,
    context_spec_from_header_spec,
    finalize_workspace_header_spec,
)
from ...repositories.context_indexes import save_workspace_context_spec
from ..documents import get_paper_document
from ...repositories.workspaces import workspace_context


logger = logging.getLogger(__name__)


class WorkspaceBuildExecutor:
    """Durable, bounded-concurrency Workspace-specific L2 builder supervisor."""

    def __init__(
        self,
        *,
        lease_seconds: int = 120,
        heartbeat_seconds: int = 15,
        poll_seconds: float = 1.0,
        max_workers: int | None = None,
    ) -> None:
        settings = get_settings()
        self.database_path: Path = settings.database_path
        self.worker_id = f"workspace-build-{uuid.uuid4()}"
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.poll_seconds = poll_seconds
        worker_limit = (
            settings.workspace_build_max_workers
            if max_workers is None
            else max_workers
        )
        self.max_workers = max(1, min(worker_limit, 8))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with connect(self.database_path) as conn:
            recover_expired_workspace_build_jobs(conn)
        self._thread = threading.Thread(
            target=self._run,
            name="paperwiki-workspace-build-supervisor",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def run_once(self) -> bool:
        with connect(self.database_path) as conn:
            recover_expired_workspace_build_jobs(conn)
            job = claim_next_workspace_build_job(
                conn, worker_id=self.worker_id, lease_seconds=self.lease_seconds
            )
        if job is None:
            return False
        self._execute(job)
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self.run_once()
            except Exception as exc:
                logger.exception("Workspace build supervisor iteration failed (%s)", type(exc).__name__)
                processed = False
            if not processed:
                self._wake.wait(self.poll_seconds)
                self._wake.clear()

    def _heartbeat(self, job: dict[str, object]) -> None:
        with connect(self.database_path) as conn:
            if not heartbeat_workspace_build_job(
                conn,
                job_id=str(job["id"]),
                worker_id=self.worker_id,
                lease_generation=int(job["lease_generation"]),
                lease_seconds=self.lease_seconds,
            ):
                raise RuntimeError("workspace_build_lease_lost")

    def _execute(self, job: dict[str, object]) -> None:
        try:
            self._run_job(job)
        except Exception as exc:
            if str(exc) == "workspace_build_lease_lost":
                return

            logger.exception(
                "Workspace build failed: job_id=%s workspace_id=%s phase=%s",
                job.get("id"),
                job.get("workspace_id"),
                job.get("phase"),
            )

            error_message = f"{type(exc).__name__}: {exc}"[:1000]
            error_code = (
                "workspace_header_spec_failed"
                if str(job.get("phase") or "") == "spec"
                and (
                    "workspace_header_spec" in str(exc)
                    or "header_spec" in str(exc)
                )
                else "workspace_build_failed"
            )

            try:
                with connect(self.database_path) as conn:
                    fail_workspace_build_job(
                        conn,
                        job_id=str(job["id"]),
                        worker_id=self.worker_id,
                        lease_generation=int(job["lease_generation"]),
                        error_code=error_code,
                        error_message=error_message,
                        retryable=True,
                    )
            except Exception:
                logger.exception("Could not persist Workspace build failure")

    def _run_job(self, job: dict[str, object]) -> None:
        job_id = str(job["id"])
        workspace_id = str(job["workspace_id"])
        user_id = int(job["requested_by_user_id"])
        generation = int(job["lease_generation"])

        header_spec = self._resolve_header_spec(
            job_id=job_id,
            workspace_id=workspace_id,
            user_id=user_id,
            generation=generation,
            header_mode=str(job.get("header_mode") or "default"),
            raw_header_spec=str(job.get("header_spec_json") or "{}"),
        )
        with connect(self.database_path) as conn:
            assert_workspace_build_lease(
                conn, job_id=job_id, worker_id=self.worker_id, lease_generation=generation
            )
            update_workspace_build_phase(
                conn, job_id=job_id, worker_id=self.worker_id, lease_generation=generation, phase="spec"
            )
            workspace = workspace_context(conn, workspace_id, user_id)
            context_spec = context_spec_from_header_spec(
                header_spec,
                workspace_title=str(workspace["title"]),
                workspace_description=str(workspace.get("description") or ""),
            )
            save_workspace_context_spec(
                conn,
                workspace_id=workspace_id,
                spec_version=CONTEXT_SPEC_VERSION,
                spec_json=json.dumps(context_spec, ensure_ascii=False, separators=(",", ":")),
                content_hash=content_hash(context_spec),
            )
            scope = workspace_scope_snapshot(conn, workspace, user_id)

            remove_workspace_paper_indexes_not_in(
                conn,
                workspace_id,
                [int(item["paper_id"]) for item in scope],
            )
            conn.commit()
        self._heartbeat(job)

        with connect(self.database_path) as conn:
            update_workspace_build_phase(
                conn,
                job_id=job_id,
                worker_id=self.worker_id,
                lease_generation=generation,
                phase="paper_indexes",
            )
        self._run_paper_tasks(
            job_id=job_id,
            workspace_id=workspace_id,
            user_id=user_id,
            lease_generation=generation,
        )

        with connect(self.database_path) as conn:
            remaining = conn.execute(
                """
                SELECT COUNT(*) FROM workspace_paper_index_tasks
                WHERE job_id = ? AND status IN ('queued', 'running')
                """,
                (job_id,),
            ).fetchone()
            if remaining is not None and int(remaining[0]) > 0:
                raise RuntimeError("workspace_build_tasks_not_terminal")
            terminal_failures = conn.execute(
                "SELECT paper_id, error FROM workspace_paper_index_tasks WHERE job_id = ? AND status = 'failed'",
                (job_id,),
            ).fetchall()
            failures = [
                f"paper:{int(row['paper_id'])} {str(row['error'] or 'paper_index_failed')}"
                for row in terminal_failures
            ]
            update_workspace_build_phase(
                conn,
                job_id=job_id,
                worker_id=self.worker_id,
                lease_generation=generation,
                phase="render",
            )
            render_workspace_context_index_from_completed(
                conn,
                workspace_id=workspace_id,
                user_id=user_id,
                failures=failures,
            )
            finish_workspace_build_job(
                conn,
                job_id=job_id,
                worker_id=self.worker_id,
                lease_generation=generation,
                error_message="; ".join(sorted(set(failures))) if failures else None,
            )

    def _resolve_header_spec(
        self,
        *,
        job_id: str,
        workspace_id: str,
        user_id: int,
        generation: int,
        header_mode: str,
        raw_header_spec: str,
    ) -> dict[str, Any]:
        if header_mode == "auto":
            logger.info("workspace_header_spec_materials_preparing job_id=%s workspace_id=%s", job_id, workspace_id)
            designed = design_workspace_header_spec_with_agent(
                database_path=self.database_path,
                workspace_id=workspace_id,
                user_id=user_id,
            )
            header_spec = finalize_workspace_header_spec(designed["final_spec"])
            logger.info(
                "workspace_header_spec_generated job_id=%s workspace_id=%s fields=%s",
                job_id,
                workspace_id,
                [field["key"] for field in header_spec["fields"]],
            )
        else:
            try:
                header_spec = finalize_workspace_header_spec(json.loads(raw_header_spec))
            except json.JSONDecodeError as exc:
                raise ValueError("workspace_header_spec_snapshot_invalid") from exc
        with connect(self.database_path) as conn:
            save_workspace_build_header_spec(
                conn,
                job_id=job_id,
                worker_id=self.worker_id,
                lease_generation=generation,
                header_spec=header_spec,
            )
        return header_spec

    def _run_paper_tasks(
        self,
        *,
        job_id: str,
        workspace_id: str,
        user_id: int,
        lease_generation: int,
    ) -> None:
        """Run durable paper tasks until every task is terminal.

        Each worker uses its own SQLite connection. The supervisor owns the job
        lease and continues heartbeating while an L2 Builder call is in flight.
        A retry re-enters the normal queued-task path; rendering is deliberately
        impossible until this method observes no queued or running task.
        """

        active: dict[Future[None], str] = {}
        last_heartbeat = time.monotonic()
        with ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="paperwiki-workspace-index",
        ) as pool:
            while True:
                if self._stop.is_set():
                    raise RuntimeError("workspace_build_stopped")

                with connect(self.database_path) as conn:
                    assert_workspace_build_lease(
                        conn,
                        job_id=job_id,
                        worker_id=self.worker_id,
                        lease_generation=lease_generation,
                    )
                    queued_rows = conn.execute(
                        """
                        SELECT id FROM workspace_paper_index_tasks
                        WHERE job_id = ? AND status = 'queued' AND attempt_count < max_attempts
                        ORDER BY paper_id
                        """,
                        (job_id,),
                    ).fetchall()
                    exhausted = conn.execute(
                        """
                        SELECT id, error FROM workspace_paper_index_tasks
                        WHERE job_id = ? AND status = 'queued' AND attempt_count >= max_attempts
                        """,
                        (job_id,),
                    ).fetchall()
                    for row in exhausted:
                        conn.execute(
                            """
                            UPDATE workspace_paper_index_tasks
                            SET status = 'failed', completed_at = CURRENT_TIMESTAMP,
                                error = COALESCE(error, 'paper_index_retry_exhausted'),
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND job_id = ? AND status = 'queued'
                            """,
                            (str(row["id"]), job_id),
                        )
                    if exhausted:
                        conn.commit()

                scheduled = set(active.values())
                for row in queued_rows:
                    if len(active) >= self.max_workers:
                        break
                    task_id = str(row["id"])
                    if task_id in scheduled:
                        continue
                    future = pool.submit(
                        self._run_paper_task,
                        job_id,
                        workspace_id,
                        user_id,
                        lease_generation,
                        task_id,
                    )
                    active[future] = task_id
                    scheduled.add(task_id)

                if active:
                    done, _ = wait(
                        active,
                        timeout=min(1.0, float(max(1, self.heartbeat_seconds))),
                        return_when=FIRST_COMPLETED,
                    )
                    for future in done:
                        active.pop(future)
                        future.result()
                else:
                    with connect(self.database_path) as conn:
                        counts = {
                            str(row["status"]): int(row["count"])
                            for row in conn.execute(
                                """
                                SELECT status, COUNT(*) AS count
                                FROM workspace_paper_index_tasks
                                WHERE job_id = ?
                                GROUP BY status
                                """,
                                (job_id,),
                            ).fetchall()
                        }
                    if counts.get("queued", 0) == 0 and counts.get("running", 0) == 0:
                        return
                    time.sleep(0.05)

                if time.monotonic() - last_heartbeat >= self.heartbeat_seconds:
                    self._heartbeat(
                        {
                            "id": job_id,
                            "lease_generation": lease_generation,
                        }
                    )
                    last_heartbeat = time.monotonic()

    def _run_paper_task(
        self,
        job_id: str,
        workspace_id: str,
        user_id: int,
        lease_generation: int,
        task_id: str,
    ) -> None:
        """Build one L2 entry after revalidating live scope, ACL, and source."""

        paper_id: int | None = None
        source_hash: str | None = None
        try:
            with connect(self.database_path) as conn:
                row = conn.execute(
                    """
                    SELECT paper_id FROM workspace_paper_index_tasks
                    WHERE id = ? AND job_id = ?
                    """,
                    (task_id, job_id),
                ).fetchone()
                if row is None:
                    return
                paper_id = int(row["paper_id"])
                workspace = workspace_context(conn, workspace_id, user_id)
                job = conn.execute(
                    "SELECT header_spec_json FROM workspace_build_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
                if job is None:
                    raise ValueError("workspace_build_job_not_found")
                header_spec = finalize_workspace_header_spec(
                    json.loads(str(job["header_spec_json"]))
                )
                spec = context_spec_from_header_spec(
                    header_spec,
                    workspace_title=str(workspace["title"]),
                    workspace_description=str(workspace.get("description") or ""),
                )
                scope = {
                    int(item["paper_id"]): item
                    for item in workspace_scope_snapshot(conn, workspace, user_id)
                }
                item = scope.get(paper_id)
                source_hash = str(item["source_hash"]) if item and item.get("source_hash") else None
                task = start_workspace_paper_task(
                    conn,
                    task_id=task_id,
                    job_id=job_id,
                    worker_id=self.worker_id,
                    lease_generation=lease_generation,
                    source_hash=source_hash,
                )
                if task is None:
                    return
                if item is None or not item["accessible"] or not item["ready"]:
                    message = (
                        "paper_not_in_context_scope"
                        if item is None or not item["accessible"]
                        else self._unready_paper_error(conn, paper_id)
                    )
                    self._record_paper_task_failure(
                        conn,
                        task_id=task_id,
                        job_id=job_id,
                        workspace_id=workspace_id,
                        paper_id=paper_id,
                        spec=spec,
                        source_hash=source_hash,
                        error=message,
                    )
                    return

            build_paper_index_with_agent(
                database_path=self.database_path,
                workspace_id=workspace_id,
                paper_id=paper_id,
                user_id=user_id,
                header_spec=header_spec,
            )

            with connect(self.database_path) as conn:
                workspace = workspace_context(conn, workspace_id, user_id)
                scope = {
                    int(item["paper_id"]): item
                    for item in workspace_scope_snapshot(conn, workspace, user_id)
                }
                current = scope.get(paper_id)
                if (
                    current is None
                    or not current["accessible"]
                    or not current["ready"]
                    or current.get("source_hash") != source_hash
                ):
                    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
                    self._record_paper_task_failure(
                        conn,
                        task_id=task_id,
                        job_id=job_id,
                        workspace_id=workspace_id,
                        paper_id=paper_id,
                        spec=spec,
                        source_hash=(
                            str(current["source_hash"])
                            if current and current.get("source_hash")
                            else None
                        ),
                        error="paper_source_or_scope_changed",
                    )
                    return
                complete_workspace_paper_task(conn, task_id=task_id, job_id=job_id)
        except Exception as exc:
            if paper_id is None:
                return
            with connect(self.database_path) as conn:
                try:
                    spec = ensure_workspace_context_spec(conn, workspace_id, user_id)
                    workspace = workspace_context(conn, workspace_id, user_id)
                    current = {
                        int(item["paper_id"]): item
                        for item in workspace_scope_snapshot(conn, workspace, user_id)
                    }.get(paper_id)
                    self._record_paper_task_failure(
                        conn,
                        task_id=task_id,
                        job_id=job_id,
                        workspace_id=workspace_id,
                        paper_id=paper_id,
                        spec=spec,
                        source_hash=(
                            str(current["source_hash"])
                            if current and current.get("source_hash")
                            else source_hash
                        ),
                        error=str(exc) or "paper_index_builder_failed",
                    )
                except Exception:
                    logger.exception("Could not persist Workspace paper-index task failure")

    @staticmethod
    def _record_paper_task_failure(
        conn: Any,
        *,
        task_id: str,
        job_id: str,
        workspace_id: str,
        paper_id: int,
        spec: dict[str, Any],
        source_hash: str | None,
        error: str,
    ) -> None:
        save_workspace_paper_index_failure(
            conn,
            workspace_id=workspace_id,
            paper_id=paper_id,
            spec_version=CONTEXT_SPEC_VERSION,
            spec_hash=content_hash(spec),
            source_hash=source_hash,
            error=error,
        )
        fail_workspace_paper_task(conn, task_id=task_id, job_id=job_id, error=error)

    @staticmethod
    def _unready_paper_error(conn: Any, paper_id: int) -> str:
        document = get_paper_document(conn, paper_id)
        if document is not None and str(document.get("status")) == "failed":
            detail = str(document.get("error") or "").strip()
            return f"paper_document_failed: {detail}"[:1000] if detail else "paper_document_failed"
        return "paper_content_unavailable"
