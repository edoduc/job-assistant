"""Non-régressions des fonctions web configurables et de la suppression d'annonces."""

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_offer_prompt_and_tokens import _environment, _stored_job
from test_semantic_ollama import candidate, offer, response, search

from job_assistant.persistence.llm_analysis import claim, enqueue, finish
from job_assistant.persistence.models import (
    CollectionRun,
    JobEvent,
    JobNotification,
    JobReview,
    LlmJobAnalysis,
    SourceSnapshot,
    StoredJob,
    now_utc,
)
from job_assistant.semantic.ollama import ConciseAnalysis, validated_result
from job_assistant.semantic.settings import load_settings
from job_assistant.web.app import create_app


def config(tmp_path, monkeypatch, contents):
    path = tmp_path / "web.yaml"
    path.write_text(contents, encoding="utf-8")
    monkeypatch.setenv("WEB_FEATURES_PATH", str(path))


def add_job(engine):
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="one", fingerprint="a")


def test_hidden_tabs_prompt_and_tokens_do_not_disable_analysis(tmp_path, monkeypatch):
    config(
        tmp_path,
        monkeypatch,
        "tabs:\n  dashboard: false\n  profile: false\n  runs: false\n"
        "  settings: false\nprompt_editor: false\ntoken_counter: false\n",
    )
    engine = _environment(tmp_path, monkeypatch, "features.db")
    add_job(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        home = client.get("/", follow_redirects=False)
        assert home.status_code == 302 and home.headers["location"] == "/jobs"
        page = client.get("/jobs/1").text
        assert 'href="/profile"' not in page and 'href="/settings"' not in page
        assert 'id="analysis-prompt-open"' not in page
        assert 'id="analysis-prompt-dialog"' not in page
        assert 'id="analysis-context"' not in page
        assert 'id="analysis-request-form"' in page
        for path in ("/profile", "/profile/tokens", "/runs", "/settings", "/jobs/1/tokens"):
            assert client.get(path).status_code == 404
        for path in (
            "/profile/presentation",
            "/runs/manual",
            "/settings/task",
            "/jobs/1/prompt",
            "/jobs/1/prompt/reset",
            "/jobs/1/tokens",
        ):
            assert client.post(path).status_code == 404
        queued = claim(engine)
        assert queued is not None and queued[2].presentation
        result = validated_result(response(), queued[1], queued[2], queued[3])
        finish(engine, queued[0], result=result)
        assert 'id="cv-open"' in client.get("/jobs/1").text
    engine.dispose()


def test_reject_restore_and_delete_with_foreign_keys_and_shared_snapshot(tmp_path, monkeypatch):
    config(tmp_path, monkeypatch, "{}")
    engine = _environment(tmp_path, monkeypatch, "delete.db")

    @event.listens_for(engine, "connect")
    def enable_fks(dbapi_connection, _):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    engine.dispose()
    add_job(engine)
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="two", fingerprint="b")
        run = CollectionRun(started_at=now_utc(), finished_at=now_utc())
        snapshot = SourceSnapshot(
            kind="api", sha256="s" * 64, payload={"offers": [1, 2]}, created_at=now_utc()
        )
        session.add_all([run, snapshot])
        session.flush()
        session.get(StoredJob, 1).source_snapshot_id = snapshot.id
        session.get(StoredJob, 2).source_snapshot_id = snapshot.id
        session.add_all(
            [
                JobEvent(job_id=1, run_id=run.id, kind="CREATED", occurred_at=now_utc()),
                JobReview(job_id=1, status="NEW", updated_at=now_utc()),
                JobNotification(
                    job_id=1, run_id=run.id, search_id="test", score=80, compatibility="REVIEW"
                ),
            ]
        )
    task = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b")
    finish(engine, task.id, result={"score": 80})
    app = create_app(engine=engine)
    with TestClient(app) as client:
        csrf = {"csrf_token": app.state.csrf_token}
        page = client.get("/jobs/1").text
        assert 'id="offer-delete-open"' in page and "Supprimer définitivement" in page
        assert 'class="icon-action icon-edit" id="offer-edit-open"' in page
        assert 'class="icon-action icon-delete" id="offer-delete-open"' in page
        assert 'class="danger-action action-confirm-delete"' in page
        assert 'aria-label="Modifier l\'annonce"' in page
        assert 'aria-label="Supprimer l\'annonce"' in page
        assert client.post("/jobs/1/reject", data=csrf, follow_redirects=False).status_code == 303
        assert 'href="/jobs/1"' not in client.get("/jobs").text
        assert 'href="/jobs/1"' in client.get("/jobs?rejected=true").text
        with Session(engine) as session:
            assert session.get(StoredJob, 1).status == "REJECTED"
            assert session.get(LlmJobAnalysis, task.id) is not None
        assert client.post("/jobs/1/restore", data=csrf, follow_redirects=False).status_code == 303
        assert client.post("/jobs/1/delete", data=csrf).status_code == 422
        assert (
            client.post(
                "/jobs/1/delete", data={"confirm_delete": "yes", "csrf_token": "wrong"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/jobs/1/delete", data={**csrf, "confirm_delete": "yes"}, follow_redirects=False
            ).status_code
            == 303
        )
        assert client.get("/jobs/1").status_code == 404
        with Session(engine) as session:
            assert session.get(StoredJob, 1) is None
            assert session.get(StoredJob, 2) is not None
            for table in (LlmJobAnalysis, JobEvent, JobReview, JobNotification):
                assert session.scalar(select(table).where(table.job_id == 1)) is None
            assert session.get(SourceSnapshot, 1) is not None
            assert session.get(CollectionRun, 1) is not None
        assert (
            client.post(
                "/jobs/2/delete", data={**csrf, "confirm_delete": "yes"}, follow_redirects=False
            ).status_code
            == 303
        )
        with Session(engine) as session:
            assert session.get(SourceSnapshot, 1) is None
    engine.dispose()


def test_delete_blocks_running_analysis_and_can_cancel_pending(tmp_path, monkeypatch):
    config(tmp_path, monkeypatch, "{}")
    engine = _environment(tmp_path, monkeypatch, "running.db")
    add_job(engine)
    task = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b")
    claim(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        data = {"csrf_token": app.state.csrf_token, "confirm_delete": "yes"}
        assert client.post("/jobs/1/delete", data=data).status_code == 409
        finish(engine, task.id, result={"score": 80})
        enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
        assert client.post("/jobs/1/delete", data=data, follow_redirects=False).status_code == 303
        assert claim(engine) is None
    engine.dispose()


def test_concise_contract_accepts_new_shape_without_losing_fit_or_metadata():
    from job_assistant.semantic.ollama import Analysis

    schema = ConciseAnalysis.model_json_schema()
    old_schema = Analysis.model_json_schema()
    for key in ("TechnicalFit", "CareerFit", "OfferFacts", "OfferMetadataProposals"):
        assert schema["$defs"][key] == old_schema["$defs"][key]
    raw = response()
    for section, model in (
        ("missions", "ConciseMissions"),
        ("additional_information", "ConciseAdditionalInformation"),
        ("conclusion", "ConciseConclusion"),
    ):
        properties = schema["$defs"][model]["properties"]
        raw[section] = {key: raw[section].get(key, []) for key in properties}
    ConciseAnalysis.model_validate(raw)
    result = validated_result(raw, offer(), candidate(), search())
    assert result["technical_fit"]["score"] == 80
    assert result["career_fit"]["score"] == 60
    assert result["conclusion"]["recommended_cv_title"] is None
    assert result["missions"]["context"] == []


def test_task_controls_persist_independently_and_ignore_irrelevant_fields(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("HF_TOKEN", "test-key")
    config(tmp_path, monkeypatch, "{}")
    engine = _environment(tmp_path, monkeypatch, "tuning.db")
    app = create_app(engine=engine)
    with TestClient(app) as client:
        csrf = {"csrf_token": app.state.csrf_token}
        local = {
            **csrf,
            "task": "analysis",
            "model": "qwen2.5:3b",
            "num_ctx": "8192",
            "num_predict": "2048",
            "temperature": "0.4",
            "keep_alive": "15m",
            "timeout_seconds": "300",
            "parallel": "2",
        }
        assert client.post("/settings/task", data=local, follow_redirects=False).status_code == 303
        cloud = {
            **csrf,
            "task": "cv",
            "model": "openai:gpt-6.2-sol",
            "num_predict": "32768",
            "reasoning_effort": "high",
            "timeout_seconds": "600",
            "keep_alive": "invalid",
            "temperature": "invalid",
            "num_ctx": "invalid",
        }
        assert client.post("/settings/task", data=cloud, follow_redirects=False).status_code == 303
        settings = load_settings()
        analysis, cv = settings.for_task("analysis"), settings.for_task("cv")
        assert (analysis.num_ctx, analysis.keep_alive, analysis.parallel, analysis.temperature) == (
            8192,
            "15m",
            2,
            0.4,
        )
        assert (cv.num_predict, cv.reasoning_effort, cv.timeout_seconds) == (32768, "high", 600)
        assert cv.num_ctx == settings.model_windows[cv.model][-1]
        assert client.post("/settings/task", data={**local, "num_ctx": "12345"}).status_code == 422
        assert (
            client.post(
                "/settings/task", data={**cloud, "task": "analysis"}, follow_redirects=False
            ).status_code
            == 303
        )
        add_job(engine)
        page = client.get("/jobs/1").text
        assert 'id="analysis-context"' not in page
        assert 'id="analysis-prompt-open"' in page
    engine.dispose()
