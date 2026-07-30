from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.config import get_settings
from backend.app.database import connect, init_db, upsert_paper
from backend.app.db.schema import SCHEMA_VERSION, init_schema
from backend.app.db.migrations.v17 import MIGRATION as V17_MIGRATION
from backend.app.models import PaperCandidate, PaperSource
from backend.app.repositories.paper_l1_overviews import (
    BACKGROUND_PRIORITY,
    INTERACTIVE_PRIORITY,
    claim_next_paper_l1_overviews,
    complete_paper_l1_overview,
    enqueue_paper_l1_overview,
    get_paper_l1_overview,
    release_paper_l1_overviews,
    recover_expired_paper_l1_overviews,
    serialize_paper_l1_overview,
)
from backend.app.services.paper_l1_overviews import (
    PaperL1OverviewExecutor,
    generate_paper_l1,
    queue_missing_global_paper_l1_overviews,
    queue_missing_paper_l1_overviews,
)


@pytest.fixture()
def l1_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    database_path = tmp_path / "paper-l1.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    get_settings.cache_clear()
    init_db(database_path)
    with connect(database_path) as conn:
        conn.execute(
            "INSERT INTO users(id, name, username, password_hash, is_active) "
            "VALUES (1, 'L1 User', 'l1-user', '!', 1)"
        )
        conn.commit()
    yield database_path
    get_settings.cache_clear()


def _paper(conn, source_id: str = "2607.12345") -> int:
    return int(
        upsert_paper(
            conn,
            PaperCandidate(
                source=PaperSource.ARXIV,
                source_id=source_id,
                source_url=f"https://arxiv.org/abs/{source_id}",
                pdf_url=f"https://arxiv.org/pdf/{source_id}",
                title=f"Global L1 Test Paper {source_id}",
                authors=("Ada",),
                abstract=f"A paper about a global search overview for {source_id}.",
                categories=("cs.AI",),
                primary_category="cs.AI",
                published_at="2026-07-30",
            ),
        )
    )


def _attach_asset(conn, paper_id: int, source_hash: str) -> None:
    conn.execute(
        "UPDATE papers SET asset_id = ? WHERE id = ?",
        (f"sha256:{source_hash}", paper_id),
    )


def test_paper_l1_is_global_and_can_be_requeued_after_a_source_change(
    l1_database: Path,
) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        queued = enqueue_paper_l1_overview(
            conn,
            paper_id=paper_id,
            source_hash="a" * 64,
        )
        conn.commit()
        claimed = claim_next_paper_l1_overviews(
            conn,
            worker_id="test-worker",
            lease_seconds=60,
            limit=1,
        )
        assert len(claimed) == 1
        assert complete_paper_l1_overview(
            conn,
            paper_id=paper_id,
            source_hash="a" * 64,
            worker_id="test-worker",
            lease_generation=int(claimed[0]["lease_generation"]),
            overview="This paper tests global L1 persistence independently of a Workspace.",
        )

        completed = serialize_paper_l1_overview(get_paper_l1_overview(conn, paper_id))
        assert queued["status"] == "queued"
        assert completed["status"] == "completed"
        assert completed["overview"]

        refreshed = enqueue_paper_l1_overview(
            conn,
            paper_id=paper_id,
            source_hash="b" * 64,
        )
        assert refreshed["status"] == "queued"
        assert refreshed["overview"] is None


def test_interactive_jobs_claim_before_background_jobs(l1_database: Path) -> None:
    with connect(l1_database) as conn:
        background_paper = _paper(conn, "2607.10001")
        interactive_paper = _paper(conn, "2607.10002")
        enqueue_paper_l1_overview(
            conn,
            paper_id=background_paper,
            source_hash="a" * 64,
            priority=BACKGROUND_PRIORITY,
        )
        enqueue_paper_l1_overview(
            conn,
            paper_id=interactive_paper,
            source_hash="b" * 64,
            priority=INTERACTIVE_PRIORITY,
        )
        conn.commit()

        claimed = claim_next_paper_l1_overviews(
            conn,
            worker_id="priority-worker",
            lease_seconds=60,
            limit=2,
        )

    assert [int(job["paper_id"]) for job in claimed] == [
        interactive_paper,
        background_paper,
    ]


def test_expired_running_l1_job_returns_to_the_queue(l1_database: Path) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        enqueue_paper_l1_overview(conn, paper_id=paper_id, source_hash="c" * 64)
        conn.commit()
        claimed = claim_next_paper_l1_overviews(
            conn,
            worker_id="first-worker",
            lease_seconds=60,
            limit=1,
        )
        assert claimed
        conn.execute(
            """
            UPDATE paper_l1_overviews
            SET lease_expires_at = '2000-01-01 00:00:00'
            WHERE paper_id = ?
            """,
            (paper_id,),
        )
        conn.commit()

        assert recover_expired_paper_l1_overviews(conn) == 1
        recovered = get_paper_l1_overview(conn, paper_id)
        assert recovered is not None
        assert recovered["status"] == "queued"


def test_graceful_worker_shutdown_releases_claimed_l1_jobs(l1_database: Path) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        enqueue_paper_l1_overview(conn, paper_id=paper_id, source_hash="z" * 64)
        conn.commit()
        claimed = claim_next_paper_l1_overviews(
            conn,
            worker_id="stopping-worker",
            lease_seconds=60,
            limit=1,
        )
        assert claimed

        assert release_paper_l1_overviews(
            conn,
            worker_id="stopping-worker",
            jobs=claimed,
        ) == 1
        released = get_paper_l1_overview(conn, paper_id)

    assert released is not None
    assert released["status"] == "queued"


def test_l1_generation_uses_title_and_abstract_without_a_parsed_document(
    l1_database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        source_hash = "d" * 64
        _attach_asset(conn, paper_id, source_hash)
        conn.commit()

    captured: dict[str, object] = {}

    def complete(
        _client: object,
        system_prompt: str,
        user_prompt: str,
        **_kwargs: object,
    ) -> str:
        captured["system_prompt"] = system_prompt
        captured["user_prompt"] = user_prompt
        return "This paper evaluates a global search overview from its title and abstract."

    monkeypatch.setattr(
        "backend.app.services.paper_l1_overviews.LLMClient.complete",
        complete,
    )

    overview = generate_paper_l1(
        database_path=l1_database,
        paper_id=paper_id,
        source_hash=source_hash,
    )

    assert overview
    assert "Title: Global L1 Test Paper" in str(captured["user_prompt"])
    assert "Abstract: A paper about a global search overview for 2607.12345." in str(
        captured["user_prompt"]
    )
    assert "Parsed excerpt:" not in str(captured["user_prompt"])


def test_batch_partially_accepts_valid_overviews(
    l1_database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with connect(l1_database) as conn:
        first_paper = _paper(conn, "2607.10003")
        second_paper = _paper(conn, "2607.10004")
        _attach_asset(conn, first_paper, "e" * 64)
        _attach_asset(conn, second_paper, "f" * 64)
        enqueue_paper_l1_overview(conn, paper_id=first_paper, source_hash="e" * 64)
        enqueue_paper_l1_overview(conn, paper_id=second_paper, source_hash="f" * 64)
        conn.commit()

    def generate_batch(**_kwargs: object) -> tuple[dict[int, str], dict[int, tuple[str, str, bool]]]:
        return (
            {first_paper: "The first paper is valid."},
            {
                second_paper: (
                    "paper_l1_batch_item_missing",
                    "paper_l1_batch_item_missing",
                    True,
                )
            },
        )

    monkeypatch.setattr(
        "backend.app.services.paper_l1_overviews.generate_paper_l1_batch",
        generate_batch,
    )
    executor = PaperL1OverviewExecutor(batch_size=8)
    assert executor.run_once() is True

    with connect(l1_database) as conn:
        first = get_paper_l1_overview(conn, first_paper)
        second = get_paper_l1_overview(conn, second_paper)

    assert first is not None
    assert first["status"] == "completed"
    assert second is not None
    assert second["status"] == "queued"
    assert second["attempt_count"] == 1


def test_l1_executor_failure_does_not_change_the_parsed_document(
    l1_database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        _attach_asset(conn, paper_id, "g" * 64)
        conn.execute(
            """
            INSERT INTO paper_documents(
                paper_id, source_hash, content_markdown, status, parsed_at
            ) VALUES (?, ?, ?, 'completed', CURRENT_TIMESTAMP)
            """,
            (paper_id, "g" * 64, "# Parsed\n\nBody."),
        )
        enqueue_paper_l1_overview(conn, paper_id=paper_id, source_hash="g" * 64)
        conn.commit()

    def fail_generation(**_kwargs: object) -> tuple[dict[int, str], dict[int, tuple[str, str, bool]]]:
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "backend.app.services.paper_l1_overviews.generate_paper_l1_batch",
        fail_generation,
    )
    executor = PaperL1OverviewExecutor()
    assert executor.run_once() is True

    with connect(l1_database) as conn:
        overview = serialize_paper_l1_overview(get_paper_l1_overview(conn, paper_id))
        document = conn.execute(
            "SELECT status FROM paper_documents WHERE paper_id = ?",
            (paper_id,),
        ).fetchone()

    assert overview["status"] == "failed"
    assert document is not None
    assert document["status"] == "completed"


def test_l1_backfill_queues_downloaded_papers_without_current_overview(
    l1_database: Path,
) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        _attach_asset(conn, paper_id, "h" * 64)
        result = queue_missing_paper_l1_overviews(conn, user_id=1)
        queued = serialize_paper_l1_overview(get_paper_l1_overview(conn, paper_id))

        repeated = queue_missing_paper_l1_overviews(conn, user_id=1)

    assert result == {"queued_count": 1}
    assert queued["status"] == "queued"
    assert repeated == {"queued_count": 0}


def test_startup_backfill_queues_all_downloaded_papers(l1_database: Path) -> None:
    with connect(l1_database) as conn:
        paper_id = _paper(conn)
        _attach_asset(conn, paper_id, "i" * 64)
        result = queue_missing_global_paper_l1_overviews(conn)
        queued = get_paper_l1_overview(conn, paper_id)

    assert result == {"queued_count": 1}
    assert queued is not None
    assert queued["status"] == "queued"
    assert queued["priority"] == BACKGROUND_PRIORITY


def test_v17_l1_queue_migrates_to_leases_and_priority(l1_database: Path) -> None:
    with connect(l1_database) as conn:
        conn.execute("DROP TABLE paper_l1_overviews")
        V17_MIGRATION.apply(conn)
        conn.execute("PRAGMA user_version = 17")
        conn.commit()

        init_schema(conn)

        columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(paper_l1_overviews)")
        }
        version = conn.execute("PRAGMA user_version").fetchone()[0]

    assert {"priority", "lease_owner", "lease_generation", "lease_expires_at"} <= columns
    assert version == SCHEMA_VERSION
