"""Paramètres Ollama, fenêtres par modèle et réanalyses volontaires."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_semantic_ollama import candidate, offer, search

from job_assistant.persistence.llm_analysis import (
    claim,
    enqueue,
    finish,
    latest_for_job,
)
from job_assistant.persistence.models import Base, StoredJob, now_utc
from job_assistant.semantic.settings import (
    LlmSettings,
    TaskSettings,
    load_settings,
    openai_model_id,
    provider_of,
    save_settings,
)
from job_assistant.web.app import create_app


def test_model_windows_and_validation():
    settings = LlmSettings()
    assert settings.model_windows["llama3.2:1b"][-1] == 16384
    assert settings.model_windows["mistral:7b"][-1] == 32768
    assert settings.model_windows["qwen2.5:3b"][-1] == 32768
    assert TaskSettings(model="llama3.2:1b", num_ctx=16384)
    with pytest.raises(ValidationError):
        TaskSettings(model="llama3.2:1b", num_ctx=32768)
    with pytest.raises(ValidationError):
        TaskSettings(model="mistral:7b", num_ctx=8192, num_predict=8193)
    # Les anciens llm.yaml ont seulement les modèles historiques.
    legacy = LlmSettings(model_windows={"qwen2.5:3b": [16384]})
    assert legacy.model_windows["gemma3:4b"][-1] == 32768
    assert legacy.model_windows["llama3.2:3b"][-1] == 32768
    assert TaskSettings(model="phi3:3.8b", num_ctx=4096)
    assert provider_of("openai:gpt-6.2-sol") == "openai"
    assert provider_of("openai:gpt-6.2-astra") == "openai"
    assert openai_model_id("openai:gpt-6.2-sol") == "gpt-6.2-sol"
    assert provider_of("openai:gpt-6-luna") == "openai"
    assert provider_of("openai:gpt-6.1-terra") == "openai"
    assert openai_model_id("openai:gpt-6-luna") == "gpt-6-luna"
    assert openai_model_id("openai:gpt-6.1-terra") == "gpt-6.1-terra"
    assert TaskSettings(
        model="openai:gpt-6.2-sol",
        num_ctx=1050000,
        num_predict=32768,
        reasoning_effort="medium",
    )
    assert TaskSettings(model="openai:gpt-6-luna", num_ctx=1050000, num_predict=32768)
    assert TaskSettings(model="openai:gpt-6.1-terra", num_ctx=1050000, num_predict=32768)


def test_settings_persist_in_yaml_atomically(tmp_path):
    path = tmp_path / "llm.yaml"
    original = LlmSettings()
    change = original.model_copy(
        update={
            "llm": TaskSettings(model="mistral:7b", num_ctx=8192, temperature=0.1),
        }
    )
    save_settings(change, path)
    assert load_settings(path).llm.model == "mistral:7b"
    assert load_settings(path).llm.num_ctx == 8192
    assert "model_windows:" in path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.tmp"))


def test_task_model_overrides_are_independent_and_legacy_settings_fall_back():
    shared = TaskSettings(model="qwen2.5:3b", num_ctx=16384, num_predict=4096)
    settings = LlmSettings(
        llm=shared,
        analysis_model="openai:gpt-6.2-sol",
        cv_model="openai:gpt-6.2-astra",
        analysis_reasoning_effort="medium",
        cv_reasoning_effort="high",
        analysis_num_predict=4096,
    )
    analysis = settings.for_task("analysis")
    cv = settings.for_task("cv")
    assert analysis.model == "openai:gpt-6.2-sol" and analysis.num_predict == 4096
    assert cv.model == "openai:gpt-6.2-astra" and cv.reasoning_effort == "high"
    legacy = LlmSettings(llm=shared)
    assert legacy.for_task("analysis").model == shared.model
    assert legacy.for_task("cv").model == shared.model
    openai_default = LlmSettings(
        llm=shared,
        analysis_model="openai:gpt-6.2-sol",
    ).for_task("analysis")
    assert openai_default.num_predict == 32768
    assert (
        LlmSettings(
            llm=shared,
            cv_model="openai:gpt-6.2-sol",
            cv_num_predict=65536,
        )
        .for_task("cv")
        .num_predict
        == 65536
    )


def test_settings_page_and_post(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b", "llama3.2:1b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv(
        "PROFILE_CONFIG_PATH",
        str(__import__("pathlib").Path(__file__).parents[1] / "config/profile.demo.yaml"),
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    form = {
        "model": "llama3.2:1b",
        "num_ctx": "8192",
        "temperature": "0.1",
        "num_predict": "2048",
        "keep_alive": "15m",
        "timeout_seconds": "300",
        "parallel": "2",
    }
    with TestClient(app) as client:
        html = client.get("/settings").text
        assert "Modèle LLM" in html
        assert "Méthode d'analyse des annonces" not in html
        assert 'name="analysis_mode"' not in html
        assert "un modèle" in html.lower()
        assert "non installé" in html
        assert "settings.js" in html
        assert (
            client.post(
                "/settings",
                data={
                    **form,
                    "csrf_token": "wrong",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/settings",
                data={
                    **form,
                    "csrf_token": app.state.csrf_token,
                },
                follow_redirects=False,
            ).status_code
            == 303
        )
        assert load_settings().llm.model == "llama3.2:1b"
        assert load_settings().llm.parallel == 2
        # L'ancien champ du formulaire est ignoré sans erreur.
        assert (
            client.post(
                "/settings",
                data={**form, "analysis_mode": "staged", "csrf_token": app.state.csrf_token},
                follow_redirects=False,
            ).status_code
            == 303
        )
        assert "analysis_mode:" not in (tmp_path / "llm.yaml").read_text(encoding="utf-8")
        assert (
            client.post(
                "/settings",
                data={
                    **form,
                    "model": "mistral:7b",
                    "csrf_token": app.state.csrf_token,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/settings",
                data={
                    **form,
                    "num_ctx": "32768",
                    "csrf_token": app.state.csrf_token,
                },
            ).status_code
            == 422
        )
    engine.dispose()


def test_task_settings_route_saves_independent_models_and_checks_keys(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    engine = create_engine(f"sqlite:///{tmp_path / 'task-settings.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        for task, model, effort, limit in (
            ("analysis", "openai:gpt-6.2-sol", "medium", "32768"),
            ("cv", "openai:gpt-6.2-astra", "high", "65536"),
        ):
            response = client.post(
                "/settings/task",
                data={
                    "csrf_token": app.state.csrf_token,
                    "task": task,
                    "model": model,
                    "reasoning_effort": effort,
                    "num_predict": limit,
                },
                follow_redirects=False,
            )
            assert response.status_code == 303, response.text
        settings = load_settings()
        assert settings.for_task("analysis").model == "openai:gpt-6.2-sol"
        assert settings.for_task("analysis").num_predict == 32768
        assert settings.for_task("cv").model == "openai:gpt-6.2-astra"
        assert settings.for_task("cv").reasoning_effort == "high"
        assert settings.for_task("cv").num_predict == 65536

        monkeypatch.delenv("OPENAI_API_KEY")
        missing_key = client.post(
            "/settings/task",
            data={
                "csrf_token": app.state.csrf_token,
                "task": "analysis",
                "model": "openai:gpt-6.2-sol",
                "reasoning_effort": "medium",
                "num_predict": "32768",
            },
        )
        assert missing_key.status_code == 422
        assert "OPENAI_API_KEY" in missing_key.text
    engine.dispose()


def test_reanalysis_keeps_last_success_until_new_success(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.sqlite'}")
    Base.metadata.create_all(engine)
    item = offer()
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id=item.source_id,
                external_id=item.external_id,
                title=item.title,
                company=item.company,
                status="OPEN",
                fingerprint="x" * 64,
                canonical_url=None,
                payload=item.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    first = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
    finish(engine, first.id, result={"score": 78})
    second = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
    assert second.id != first.id
    success, activity = latest_for_job(engine, 1)
    assert success.result == {"score": 78}
    assert activity.status == "PENDING"
    finish(engine, second.id, error="Ollama indisponible")
    success, activity = latest_for_job(engine, 1)
    assert success.result == {"score": 78}
    assert activity.status == "FAILED"
    third = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
    assert claim(engine)[0] == third.id
    finish(engine, third.id, result={"score": 84})
    success, activity = latest_for_job(engine, 1)
    assert success.result == {"score": 84}
    assert activity is None
    engine.dispose()


def test_saved_analysis_parameters_reach_worker(tmp_path, monkeypatch):
    import job_assistant.semantic.worker as worker

    engine = create_engine(f"sqlite:///{tmp_path / 'worker.sqlite'}")
    Base.metadata.create_all(engine)
    item = offer()
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id=item.source_id,
                external_id=item.external_id,
                title=item.title,
                company=item.company,
                status="OPEN",
                fingerprint="x" * 64,
                canonical_url=None,
                payload=item.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    settings = TaskSettings(model="mistral:7b", num_ctx=8192, temperature=0.1)
    task = enqueue(
        engine, 1, candidate(), search(), settings.model, force=True, settings=settings.model_dump()
    )
    received = []

    async def fake_analyze(*args, **kwargs):
        received.append(kwargs["settings"])
        return {"score": 42}

    monkeypatch.setattr(worker, "analyze", fake_analyze)
    asyncio.run(worker.serve(engine, once=True))
    success, _ = latest_for_job(engine, 1)
    assert success.id == task.id
    assert success.result == {"score": 42}
    assert received[0].model == "mistral:7b"
    assert received[0].num_ctx == 8192
    engine.dispose()


def test_settings_markup_slider_has_model_specific_catalog(tmp_path, monkeypatch):
    import json
    from html.parser import HTMLParser

    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    class Contexts(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = []

        def handle_starttag(self, tag, attrs):
            if tag == "form":
                value = dict(attrs).get("data-contexts")
                if value:
                    self.values.append(json.loads(value))

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'settings.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        parser = Contexts()
        parser.feed(client.get("/settings").text)
        assert len(parser.values) == 3
        assert parser.values[0] == parser.values[1] == parser.values[2]
        assert parser.values[0]["llama3.2:1b"] == [2048, 4096, 8192, 16384]
        assert parser.values[0]["mistral:7b"][-1] == 32768
    engine.dispose()


def test_legacy_multiple_configurations_converge_to_one(tmp_path):
    import yaml

    path = tmp_path / "legacy.yaml"
    older = LlmSettings().model_dump()
    original = older.pop("llm")
    older["analysis"] = {**original, "model": "mistral:7b", "num_ctx": 8192}
    older["cv_analysis"] = {**original, "temperature": 0.35}
    older["generation"] = {**original, "temperature": 0.4}
    path.write_text(yaml.safe_dump(older), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.llm.model == "mistral:7b"
    assert loaded.llm.num_ctx == 8192
    assert loaded.llm.temperature == 0.2
    save_settings(loaded, path)
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "llm" in saved
    assert "analysis" not in saved
    assert "cv_analysis" not in saved
    assert "generation" not in saved
    assert load_settings(path).llm.model == "mistral:7b"


def test_settings_tabs_navigation_and_profile_footer(tmp_path, monkeypatch):
    from pathlib import Path

    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv(
        "PROFILE_CONFIG_PATH", str(Path(__file__).parents[1] / "config/profile.example.yaml")
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'web.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        settings = client.get("/settings").text
        assert "data-settings-tab=" not in settings
        assert settings.count('class="panel padded settings-section"') == 1
        assert settings.count('action="/settings/task"') == 3
        assert 'id="task-models"' in settings
        assert "Analyse des offres" in settings
        assert "Génération et import CV" in settings
        assert "Lettres de motivation et messages" in settings
        assert "settings-form" in settings
        profile = client.get("/profile").text
        assert "Volume transmis au modèle" not in profile
        assert 'id="profile-llm-tokens"' in profile
        assert 'id="profile-generation-tokens"' not in profile
        assert 'id="profile-cv_analysis-tokens"' not in profile
        assert "Modèle : <strong>qwen2.5:3b</strong>" in profile
        assert profile.index('href="/runs"') < profile.index('href="/settings"')
    engine.dispose()


def test_single_settings_save_route(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'routes.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        form = {
            "model": "qwen2.5:3b",
            "num_ctx": "4096",
            "temperature": "0.1",
            "num_predict": "2048",
            "keep_alive": "5m",
            "timeout_seconds": "180",
            "parallel": "1",
            "csrf_token": app.state.csrf_token,
        }
        response = client.post("/settings", data=form, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/settings"
        assert load_settings().llm.temperature == 0.1
    engine.dispose()
