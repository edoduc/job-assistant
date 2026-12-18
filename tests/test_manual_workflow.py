"""Regression tests for the reduced, OpenAI-only workflow."""

import asyncio
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from job_assistant.persistence.llm_analysis import latest_for_job
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.semantic import worker
from job_assistant.semantic.settings import TaskSettings, load_settings, save_settings
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_import_without_url_and_no_search_config(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        assert client.get("/", follow_redirects=False).headers["location"] == "/jobs"
        page = client.get("/jobs").text
        for path in ("/profile", "/jobs", "/settings"):
            assert f'href="{path}"' in page
        for path in (
            "/ranking",
            "/duplicates",
            "/notifications",
            "/runs",
            "/profile/tokens",
            "/profile/fragment-tokens",
        ):
            assert client.get(path).status_code == 404
        assert client.get("/jobs?sort=skills").status_code == 422
        payload = {
            "csrf_token": app.state.csrf_token,
            "title": "Ingénieur IA",
            "company": "Example",
            "description": "Conception et mise en production de solutions Python. " * 4,
        }
        first = client.post("/jobs/import/paste", data=payload, follow_redirects=False)
        second = client.post("/jobs/import/paste", data=payload, follow_redirects=False)
        assert first.status_code == second.status_code == 303
        assert first.headers["location"] == second.headers["location"]
        job_id = int(first.headers["location"].split("/")[-1])
        with Session(engine) as session:
            stored = session.get(StoredJob, job_id)
            assert stored.canonical_url is None
            assert len(session.scalars(select(StoredJob)).all()) == 1
        assert latest_for_job(engine, job_id)[1].status == "PENDING"
        assert client.get(f"/jobs/{job_id}/tokens").status_code == 404
        # The worker is durable, not a crawler. Run exactly one user request.
        calls = []

        async def fake_analyze(offer, candidate, *, model, settings, **kwargs):
            calls.append((offer.title, model, settings))
            return {"skills_score": 80, "aspirations_score": 75}

        monkeypatch.setattr(worker, "analyze", fake_analyze)
        asyncio.run(worker.serve(engine, once=True))
        assert len(calls) == 1 and calls[0][0] == "Ingénieur IA"
        assert latest_for_job(engine, job_id)[0].result["skills_score"] == 80
        client.post(
            f"/jobs/{job_id}/applied",
            data={
                "csrf_token": app.state.csrf_token,
                "applied": "true",
            },
        )
        with Session(engine) as session:
            assert session.get(StoredJob, job_id).applied_at is not None
    engine.dispose()


def test_v2_openai_settings_migrate_without_touching_input(tmp_path):
    path = tmp_path / "llm.yaml"
    legacy = {
        "llm": {"model": "qwen2.5:3b", "num_ctx": 4096, "num_predict": 2048},
        "analysis_model": "openai:gpt-6.2-sol",
        "analysis_reasoning_effort": "high",
        "analysis_num_predict": 16384,
        "analysis_parameters": {"timeout_seconds": 300, "parallel": 2},
        "cv_model": "openai:gpt-6.1-terra",
        "cv_num_predict": 32768,
        "letter_model": "hf:old",
    }
    path.write_text(yaml.safe_dump(legacy))
    settings = load_settings(path)
    assert yaml.safe_load(path.read_text()) == legacy
    assert settings.analysis.model == "openai:gpt-6.2-sol"
    assert settings.analysis.reasoning_effort == "high"
    assert settings.analysis.timeout_seconds == 300
    assert settings.cv.num_predict == 32768
    assert settings.letter.model.startswith("openai:")
    save_settings(settings, path)
    assert set(yaml.safe_load(path.read_text())) == {"analysis", "cv", "letter"}
    assert load_settings(path) == settings
    with pytest.raises(ValidationError):
        TaskSettings(model="qwen2.5:3b")


def test_settings_form_keeps_independent_tasks(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'settings.db'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        page = client.get("/settings").text
        for text in ("Ollama", "Hugging Face", "num_ctx", "keep_alive", "temperature"):
            assert text not in page
        before = load_settings()
        form = {
            "csrf_token": app.state.csrf_token,
            "task": "cv",
            "model": "openai:gpt-6.2-sol",
            "reasoning_effort": "high",
            "num_predict": "8192",
            "timeout_seconds": "300",
        }
        assert client.post("/settings/task", data=form).status_code == 200
        after = load_settings()
        assert after.analysis == before.analysis and after.letter == before.letter
        assert after.cv.num_predict == 8192
        form["model"] = "hf:old"
        assert client.post("/settings/task", data=form).status_code == 422
        assert load_settings() == after
    engine.dispose()


def test_schema_has_no_collection_tables():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    names = set(inspect(engine).get_table_names())
    assert not names.intersection(
        {
            "collection_runs",
            "source_runs",
            "job_events",
            "job_reviews",
            "job_notifications",
            "collection_tasks",
            "automation_control",
        }
    )
    engine.dispose()


def test_upgrade_v2_preserves_existing_analysis_and_application(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import MetaData, Table

    from job_assistant.persistence.models import LlmJobAnalysis, now_utc

    url = f"sqlite:///{tmp_path / 'old-v2.db'}"
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0011")
    engine = create_engine(url)
    jobs = Table("job_offers", MetaData(), autoload_with=engine)
    analyses = Table("llm_job_analyses", MetaData(), autoload_with=engine)
    stamp = now_utc()
    payload = {
        "title": "Engineer",
        "company": "Example",
        "description": "Python",
        "source_id": "manual",
        "external_id": "existing",
    }
    with engine.begin() as conn:
        conn.execute(
            jobs.insert().values(
                id=1,
                source_id="manual",
                external_id="existing",
                title="Engineer",
                company="Example",
                status="OPEN",
                fingerprint="x" * 64,
                payload=payload,
                first_seen_at=stamp,
                last_seen_at=stamp,
                missing_successful_runs=0,
                favorite=True,
                applied_at=stamp,
            )
        )
        for id_, model, status, result in [
            (1, "qwen2.5:3b", "SUCCESS", {"skills_score": 80}),
            (2, "qwen2.5:3b", "PENDING", None),
            (
                3,
                "openai:gpt-6.1-terra",
                "PENDING",
                {"_settings": {"model": "openai:gpt-6.1-terra"}},
            ),
        ]:
            conn.execute(
                analyses.insert().values(
                    id=id_,
                    job_id=1,
                    cache_key=str(id_),
                    model=model,
                    status=status,
                    offer_snapshot=payload,
                    profile_snapshot={},
                    search_snapshot={},
                    result=result,
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
    command.upgrade(config, "head")
    with Session(engine) as session:
        job = session.get(StoredJob, 1)
        assert job.favorite and job.applied_at and job.payload == payload
        assert session.get(LlmJobAnalysis, 1).result == {"skills_score": 80}
        assert session.get(LlmJobAnalysis, 2).status == "FAILED"
        assert session.get(LlmJobAnalysis, 3).status == "PENDING"
    engine.dispose()
