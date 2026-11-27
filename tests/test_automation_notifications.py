"""LOT 6 : échéancier durable, notifications, formulaires web et migrations."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from job_assistant.automation.scheduler import collect_due_once, collection_lock, due_source_ids
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig
from job_assistant.core.config import load_profile, load_searches
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.models import (
    Base,
    CollectionRun,
    SourceRun,
    StoredJob,
)
from job_assistant.persistence.notifications import (
    list_notifications,
    mark_notification_read,
    notify_new_jobs,
)
from job_assistant.persistence.repository import save_collection
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path):
    db = create_engine(f"sqlite:///{tmp_path / 'lot6.db'}")
    Base.metadata.create_all(db)
    yield db
    db.dispose()


def source(name="alpha", interval=60, enabled=True):
    return SourceDefinition(
        id=name,
        provider="greenhouse",
        organization="Test",
        board_identifier="test",
        poll_interval_minutes=interval,
        enabled=enabled,
    )


def offer(title="AI Engineer", external_id="new"):
    return JobOffer(
        title=title,
        company="Example",
        description="Python et PyTorch",
        country_code="FR",
        remote_policy="HYBRID",
        contract_type="CDI",
        seniority="JUNIOR",
        source_id="alpha",
        external_id=external_id,
        canonical_url="https://example.com/job",
    )


def recorded_run(engine, when, success=True):
    with Session(engine) as session, session.begin():
        run = CollectionRun(
            started_at=when,
            finished_at=when,
            created=0,
            updated=0,
            unchanged=0,
            reopened=0,
            possibly_closed=0,
        )
        session.add(run)
        session.flush()
        session.add(
            SourceRun(
                run_id=run.id,
                source_id="alpha",
                success=success,
                received=0,
                skipped=0,
                error=None if success else "HTTP 500",
            )
        )


def test_due_sources_respects_interval_and_disabled(engine):
    config = SourcesConfig(sources=[source(interval=60), source("beta", enabled=False)])
    now = datetime(2026, 11, 23, 12, tzinfo=UTC)
    assert due_source_ids(engine, config, at=now) == {"alpha"}
    recorded_run(engine, now - timedelta(minutes=30))
    assert due_source_ids(engine, config, at=now) == set()
    assert due_source_ids(engine, config, at=now + timedelta(minutes=31)) == {"alpha"}


def test_failed_run_obeys_backoff(engine):
    now = datetime(2026, 11, 23, 12, tzinfo=UTC)
    recorded_run(engine, now, success=False)
    assert due_source_ids(engine, SourcesConfig(sources=[source()]), at=now) == set()


def test_collection_lock_reentrant_is_denied(engine):
    with collection_lock(engine) as acquired:
        assert acquired
        with collection_lock(engine) as again:
            assert not again
    with collection_lock(engine) as acquired:
        assert acquired


def test_notifications_created_once_and_can_be_read(engine):
    result = CollectionResult(
        offers=[offer()],
        counts={"alpha": 1},
        skipped={"alpha": 0},
    )
    run = save_collection(engine, result)
    searches = load_searches(ROOT / "tests/fixtures/searches.yaml")
    # A zéro pour tester la notification sans dépendre des compétences de la démo.
    for search in searches.searches:
        search.minimum_score = 0
    profile = load_profile(ROOT / "config/profile.demo.yaml")
    first = notify_new_jobs(engine, run.id, profile, searches)
    assert first.created == 1
    assert first.considered == 1
    assert notify_new_jobs(engine, run.id, profile, searches).created == 0
    notification, job = list_notifications(engine)[0]
    assert job.external_id == "new"
    assert notification.read_at is None
    assert mark_notification_read(engine, notification.id)
    assert not list_notifications(engine, unread_only=True)
    assert not mark_notification_read(engine, 99999)


def test_notifications_skip_incompatible_and_low_score(engine):
    result = CollectionResult(
        offers=[offer("Senior Java Engineer", "not-a-match")],
        counts={"alpha": 1},
        skipped={"alpha": 0},
    )
    run = save_collection(engine, result)
    profile = load_profile(ROOT / "config/profile.demo.yaml")
    searches = load_searches(ROOT / "tests/fixtures/searches.yaml")
    for search in searches.searches:
        search.minimum_score = 0
    assert notify_new_jobs(engine, run.id, profile, searches).created == 0


def test_collect_due_skips_when_no_sources_due(engine, tmp_path, monkeypatch):
    now = datetime.now(UTC)
    recorded_run(engine, now)

    async def prohibited(*args, **kwargs):
        raise AssertionError("Une collecte ne doit pas avoir lieu")

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", prohibited)
    result = asyncio.run(
        collect_due_once(
            engine,
            SourcesConfig(sources=[source()]),
            search_path=ROOT / "tests/fixtures/searches.yaml",
            profile_path=ROOT / "config/profile.demo.yaml",
        )
    )
    assert result is None


def test_collect_due_persists_and_notifies(engine, monkeypatch):
    async def fake_collect(sources, *, selected):
        assert selected == {"alpha"}
        return CollectionResult(
            offers=[offer()],
            counts={"alpha": 1},
            skipped={"alpha": 0},
        )

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fake_collect)
    result = asyncio.run(
        collect_due_once(
            engine,
            SourcesConfig(sources=[source()]),
            search_path=ROOT / "tests/fixtures/searches.yaml",
            profile_path=ROOT / "config/profile.demo.yaml",
        )
    )
    assert result is not None
    with Session(engine) as session:
        assert session.scalar(select(StoredJob.id)) is not None
        assert session.scalar(select(CollectionRun.id)) == result[0]
    # Une seconde passe immédiatement après doit être ignorée.
    assert (
        asyncio.run(
            collect_due_once(
                engine,
                SourcesConfig(sources=[source()]),
                search_path=ROOT / "tests/fixtures/searches.yaml",
                profile_path=ROOT / "config/profile.demo.yaml",
            )
        )
        is None
    )


def test_web_notifications_and_csrf(engine):
    run = save_collection(
        engine,
        CollectionResult(
            offers=[offer()],
            counts={"alpha": 1},
            skipped={"alpha": 0},
        ),
    )
    profile = load_profile(ROOT / "config/profile.demo.yaml")
    searches = load_searches(ROOT / "tests/fixtures/searches.yaml")
    for search in searches.searches:
        search.minimum_score = 0
    notify_new_jobs(engine, run.id, profile, searches)
    app = create_app(engine=engine)
    with TestClient(app) as http:
        page = http.get("/notifications")
        assert page.status_code == 200
        assert "AI Engineer" in page.text
        assert http.post("/notifications/1/read", data={"csrf_token": "bad"}).status_code == 403
        assert (
            http.post(
                "/notifications/999/read",
                data={
                    "csrf_token": app.state.csrf_token,
                },
            ).status_code
            == 404
        )
        response = http.post(
            "/notifications/1/read",
            data={
                "csrf_token": app.state.csrf_token,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "AI Engineer" not in http.get("/notifications?unread_only=true").text


def test_migration_0003(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    db = tmp_path / "migration.db"
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
    command.upgrade(config, "0003")
    engine = create_engine(f"sqlite:///{db}")
    assert "job_notifications" in inspect(engine).get_table_names()
    with Session(engine) as session:
        assert (
            session.execute(
                __import__("sqlalchemy").text("SELECT version_num FROM alembic_version")
            ).scalar()
            == "0003"
        )
    engine.dispose()
