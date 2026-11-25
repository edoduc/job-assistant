"""Tests isolés du LOT 3 : migrations SQLite et historique transactionnel."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.migrations import upgrade_database
from job_assistant.persistence.models import JobEvent, SourceRun, StoredJob
from job_assistant.persistence.repository import (
    fingerprint,
    list_jobs,
    list_runs,
    new_engine,
    save_collection,
)


def prepared(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'jobs.sqlite'}"
    upgrade_database(url)
    return new_engine(url)


def offer(*, external_id: str = "a", title: str = "AI Engineer", source: str = "alpha"):
    return JobOffer(
        title=title,
        company="Demo",
        description="Build machine learning models",
        source_id=source,
        external_id=external_id,
        canonical_url=f"https://example.org/{external_id}",
    )


def result(*offers: JobOffer, source: str = "alpha", skipped: int = 0):
    return CollectionResult(
        offers=list(offers),
        counts={source: len(offers) + skipped},
        skipped={source: skipped},
    )


def test_upgrade_idempotent(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    upgrade_database(str(engine.url))
    assert list_jobs(engine) == []
    engine.dispose()


def test_new_unchanged_and_timestamp(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    base = datetime(2026, 11, 23, tzinfo=UTC)
    first = save_collection(engine, result(offer()), at=base)
    second = save_collection(engine, result(offer()), at=base + timedelta(days=1))
    assert (first.created, second.created, second.unchanged) == (1, 0, 1)
    stored = list_jobs(engine)[0]
    assert stored.source_id == "alpha" and stored.status == "OPEN"
    assert stored.last_seen_at > stored.first_seen_at
    assert len(list_runs(engine)) == 2
    engine.dispose()


def test_modified_records_event_and_preserves_first_seen(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    t = datetime(2026, 11, 23, tzinfo=UTC)
    save_collection(engine, result(offer()), at=t)
    changed = save_collection(engine, result(offer(title="ML Engineer")), at=t + timedelta(hours=1))
    assert changed.updated == 1 and changed.created == 0
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob))
        assert stored is not None
        assert stored.title == "ML Engineer"
        assert stored.first_seen_at.replace(tzinfo=UTC) == t
        assert session.scalar(select(func.count()).select_from(JobEvent)) == 2
    engine.dispose()


def test_absent_requires_two_successful_runs(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    save_collection(engine, result(offer()))
    one = save_collection(engine, result())
    assert one.possibly_closed == 0
    assert list_jobs(engine)[0].status == "OPEN"
    two = save_collection(engine, result())
    assert two.possibly_closed == 1
    assert list_jobs(engine, status="POSSIBLY_CLOSED")[0].external_id == "a"
    engine.dispose()


def test_failed_source_does_not_mark_missing(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    save_collection(engine, result(offer()))
    failure = CollectionResult(errors={"alpha": "HTTP 500"})
    summary = save_collection(engine, failure)
    assert summary.failed_sources == 1
    assert list_jobs(engine)[0].missing_successful_runs == 0
    with Session(engine) as session:
        source_run = session.scalar(select(SourceRun).where(SourceRun.run_id == summary.id))
        assert source_run is not None and not source_run.success
    engine.dispose()


def test_skipped_normalization_does_not_mark_missing(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    save_collection(engine, result(offer()))
    save_collection(engine, result(skipped=1))
    assert list_jobs(engine)[0].missing_successful_runs == 0
    engine.dispose()


def test_reappearance_and_no_duplicate(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    save_collection(engine, result(offer()))
    save_collection(engine, result())
    save_collection(engine, result())
    recovered = save_collection(engine, result(offer(), offer()))
    assert recovered.reopened == 1
    assert list_jobs(engine)[0].status == "OPEN"
    assert len(list_jobs(engine)) == 1
    engine.dispose()


def test_other_source_not_marked_missing(tmp_path: Path) -> None:
    engine = prepared(tmp_path)
    save_collection(engine, result(offer(source="alpha")))
    save_collection(engine, result(offer(source="beta"), source="beta"))
    save_collection(engine, result(source="beta"))
    assert list_jobs(engine, status="OPEN")
    assert {j.source_id for j in list_jobs(engine)} == {"alpha", "beta"}
    engine.dispose()


def test_hash_ignores_random_identifier_and_seen_dates() -> None:
    assert fingerprint(offer()) == fingerprint(offer())
    assert fingerprint(offer()) != fingerprint(offer(title="Data Scientist"))


def test_invalid_bounds(tmp_path: Path) -> None:
    import pytest

    engine = prepared(tmp_path)
    with pytest.raises(ValueError):
        list_jobs(engine, limit=0)
    with pytest.raises(ValueError):
        list_runs(engine, limit=101)
    with pytest.raises(ValueError):
        save_collection(engine, result(offer()), missing_threshold=0)
    engine.dispose()


def test_cli_upgrade_and_list(tmp_path: Path, monkeypatch, capsys) -> None:
    from job_assistant.cli import main

    url = f"sqlite:///{tmp_path / 'cli.sqlite'}"
    monkeypatch.setenv("DATABASE_URL", url)
    assert main(["db", "upgrade"]) == 0
    engine = new_engine(url)
    save_collection(engine, result(offer()))
    engine.dispose()
    assert main(["jobs", "list", "--limit", "3"]) == 0
    assert "AI Engineer" in capsys.readouterr().out
    assert main(["runs", "list"]) == 0
    assert "RUN 1" in capsys.readouterr().out


def test_cli_save_without_database_url(monkeypatch, capsys) -> None:
    from job_assistant.cli import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(["db", "upgrade"]) == 1
    assert "DATABASE_URL est absent" in capsys.readouterr().err
