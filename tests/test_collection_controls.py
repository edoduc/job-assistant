"""LOT 6.1 : interruption durable, exécution web, sécurité et migration."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from job_assistant.automation.scheduler import process_manual_request
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.collection_control import (
    active_task,
    automation_state,
    enqueue_manual,
    enqueue_task,
    finish_task,
    heartbeat,
    recover_abandoned_tasks,
    set_automation,
)
from job_assistant.persistence.models import Base, CollectionRun, CollectionTask, StoredJob
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path):
    instance = create_engine(f"sqlite:///{tmp_path / 'lot61.db'}")
    Base.metadata.create_all(instance)
    yield instance
    instance.dispose()


def sources():
    return SourcesConfig(
        sources=[
            SourceDefinition(
                id="alpha",
                provider="greenhouse",
                organization="Demo",
                board_identifier="demo",
                enabled=True,
            ),
            SourceDefinition(
                id="beta",
                provider="greenhouse",
                organization="Demo",
                board_identifier="beta",
                enabled=True,
            ),
        ]
    )


def offer(source_id):
    return JobOffer(
        title="AI Engineer",
        company="Demo",
        description="Python et PyTorch",
        country_code="FR",
        remote_policy="HYBRID",
        contract_type="CDI",
        seniority="JUNIOR",
        source_id=source_id,
        external_id="123",
        canonical_url="https://example.org/123",
    )


def test_default_is_disabled_and_toggle_is_persistent(engine):
    assert not automation_state(engine).enabled
    assert not automation_state(engine).worker_online()
    set_automation(engine, True)
    assert automation_state(engine).enabled
    heartbeat(engine)
    assert automation_state(engine).worker_online()
    assert not automation_state(engine).worker_online(now=datetime.now(UTC) + timedelta(minutes=5))
    set_automation(engine, False)
    assert not automation_state(engine).enabled


def test_only_one_active_request(engine):
    first = enqueue_manual(engine)
    assert first is not None
    assert enqueue_manual(engine) is None
    assert enqueue_task(engine, kind="AUTO") is None
    finish_task(engine, first, status="SUCCESS")
    assert active_task(engine) is None
    assert enqueue_manual(engine) is not None


def test_worker_runs_request_and_tracks_progress(engine, monkeypatch):
    processed = []

    async def fake_collect(_config, *, selected):
        source_id = next(iter(selected))
        processed.append(source_id)
        with Session(engine) as session:
            task = session.get(CollectionTask, task_id)
            assert task is not None
            assert task.status == "RUNNING"
            assert task.current_source == source_id
        return CollectionResult(
            offers=[offer(source_id)], counts={source_id: 1}, skipped={source_id: 0}
        )

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fake_collect)
    task_id = enqueue_manual(engine)
    assert task_id is not None
    result = asyncio.run(
        process_manual_request(
            engine,
            sources(),
            search_path=ROOT / "tests/fixtures/searches.yaml",
            profile_path=ROOT / "config/profile.demo.yaml",
        )
    )
    assert result == task_id
    assert processed == ["alpha", "beta"]
    with Session(engine) as session:
        task = session.get(CollectionTask, task_id)
        assert task.status == "SUCCESS"
        assert task.source_done == 2
        assert task.source_total == 2
        assert task.run_id is not None
        assert session.scalar(select(CollectionRun.id)) == task.run_id
        assert len(session.scalars(select(StoredJob)).all()) == 2
    assert active_task(engine) is None


def test_failed_worker_releases_slot(engine, monkeypatch):
    async def fail(*_args, **_kwargs):
        raise ValueError("test failure")

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fail)
    task_id = enqueue_manual(engine)
    asyncio.run(
        process_manual_request(
            engine,
            sources(),
            search_path=ROOT / "tests/fixtures/searches.yaml",
            profile_path=ROOT / "config/profile.demo.yaml",
        )
    )
    with Session(engine) as session:
        task = session.get(CollectionTask, task_id)
        assert task.status == "FAILED"
        assert "test failure" in task.error
    assert enqueue_manual(engine) is not None


def test_recovery_after_interruption(engine):
    task_id = enqueue_manual(engine)
    with Session(engine) as session, session.begin():
        task = session.get(CollectionTask, task_id)
        task.status = "RUNNING"
    assert recover_abandoned_tasks(engine) == 1
    assert active_task(engine) is None
    assert enqueue_manual(engine) is not None


def test_web_controls_csrf_and_json(engine):
    app = create_app(engine=engine)
    with TestClient(app) as client:
        page = client.get("/runs")
        assert page.status_code == 200
        assert "Lancer une collecte" in page.text
        assert "runs.js" in page.text
        assert client.get("/runs/status").json()["automation_enabled"] is False
        assert (
            client.post(
                "/runs/automation", data={"csrf_token": "invalid", "enabled": "true"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/runs/automation",
                data={"csrf_token": app.state.csrf_token, "enabled": "unexpected"},
            ).status_code
            == 422
        )
        response = client.post(
            "/runs/automation",
            data={"csrf_token": app.state.csrf_token, "enabled": "true"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert client.get("/runs/status").json()["automation_enabled"] is True
        assert client.post("/runs/manual", data={"csrf_token": "invalid"}).status_code == 403
        assert (
            client.post(
                "/runs/manual", data={"csrf_token": app.state.csrf_token}, follow_redirects=False
            ).status_code
            == 303
        )
        status = client.get("/runs/status")
        assert status.headers["cache-control"] == "no-store"
        assert status.json()["task"]["status"] == "PENDING"
        assert client.get("/runs").status_code == 200
        assert (
            client.post(
                "/runs/manual", data={"csrf_token": app.state.csrf_token}, follow_redirects=False
            ).status_code
            == 303
        )
        with Session(engine) as session:
            assert len(session.scalars(select(CollectionTask)).all()) == 1


def test_automatic_due_sources_are_not_all_sources(engine, monkeypatch):
    """Une tâche AUTO ne doit pas forcer les sources hors échéance."""

    async def fake_collect(_sources, *, selected):
        assert selected == {"alpha"}
        return CollectionResult(offers=[], counts={"alpha": 0}, skipped={"alpha": 0})

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fake_collect)
    monkeypatch.setattr(
        "job_assistant.automation.scheduler.due_source_ids", lambda *_args: {"alpha"}
    )
    task_id = enqueue_task(engine, kind="AUTO")
    asyncio.run(
        process_manual_request(
            engine,
            sources(),
            search_path=ROOT / "tests/fixtures/searches.yaml",
            profile_path=ROOT / "config/profile.demo.yaml",
        )
    )
    with Session(engine) as session:
        task = session.get(CollectionTask, task_id)
        assert task.kind == "AUTO"
        assert task.source_done == 1
        assert task.status == "SUCCESS"


def test_migration_0004(tmp_path):
    database = tmp_path / "migration.db"
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database}")
    assert "collection_tasks" in inspect(engine).get_table_names()
    assert "automation_control" in inspect(engine).get_table_names()
    with Session(engine) as session:
        assert (
            session.execute(
                __import__("sqlalchemy").text("SELECT version_num FROM alembic_version")
            ).scalar()
            == ScriptDirectory.from_config(config).get_current_head()
        )
    engine.dispose()


def test_scheduler_stays_idle_when_disabled(engine, monkeypatch):
    from job_assistant.automation.scheduler import serve

    monkeypatch.setattr("job_assistant.automation.scheduler.load_sources", lambda *_: sources())

    async def fake_collect(*_args, **_kwargs):
        raise AssertionError("Automatisation désactivée : aucune collecte")

    async def stop_after_cycle(_seconds):
        raise asyncio.CancelledError()

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fake_collect)
    monkeypatch.setattr("job_assistant.automation.scheduler.asyncio.sleep", stop_after_cycle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(serve(engine, poll_seconds=10))
    assert automation_state(engine).worker_online()
    with Session(engine) as session:
        assert session.scalars(select(CollectionTask)).all() == []


def test_scheduler_creates_automatic_task_when_enabled(engine, monkeypatch):
    from job_assistant.automation.scheduler import serve

    set_automation(engine, True)
    monkeypatch.setattr("job_assistant.automation.scheduler.load_sources", lambda *_: sources())

    async def fake_collect(_sources, *, selected):
        source_id = next(iter(selected))
        return CollectionResult(offers=[], counts={source_id: 0}, skipped={source_id: 0})

    async def stop_after_cycle(_seconds):
        raise asyncio.CancelledError()

    monkeypatch.setattr("job_assistant.automation.scheduler.collect", fake_collect)
    monkeypatch.setattr("job_assistant.automation.scheduler.asyncio.sleep", stop_after_cycle)
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(serve(engine, poll_seconds=10))
    with Session(engine) as session:
        tasks = session.scalars(select(CollectionTask)).all()
        assert len(tasks) == 1
        assert tasks[0].kind == "AUTO"
        assert tasks[0].status == "SUCCESS"
        assert tasks[0].source_done == 2
        assert session.scalar(select(CollectionRun.id)) is not None
