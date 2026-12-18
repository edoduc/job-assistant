"""Non-régressions des fonctions web configurables et de la suppression d'annonces."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_offer_prompt_and_tokens import _environment, _stored_job
from test_semantic_analysis import candidate, offer, response

from job_assistant.persistence.llm_analysis import claim, enqueue, finish
from job_assistant.semantic.analysis import ConciseAnalysis, validated_result
from job_assistant.web.app import create_app


def config(tmp_path, monkeypatch, contents):
    path = tmp_path / "web.yaml"
    path.write_text(contents, encoding="utf-8")
    monkeypatch.setenv("WEB_FEATURES_PATH", str(path))


def add_job(engine):
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="one", fingerprint="a")


def test_delete_blocks_running_analysis_and_can_cancel_pending(tmp_path, monkeypatch):
    config(tmp_path, monkeypatch, "{}")
    engine = _environment(tmp_path, monkeypatch, "running.db")
    add_job(engine)
    task = enqueue(engine, 1, candidate(), "openai:gpt-6.1-terra")
    claim(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        data = {"csrf_token": app.state.csrf_token, "confirm_delete": "yes"}
        assert client.post("/jobs/1/delete", data=data).status_code == 409
        finish(engine, task.id, result={"score": 80})
        enqueue(engine, 1, candidate(), "openai:gpt-6.1-terra", force=True)
        assert client.post("/jobs/1/delete", data=data, follow_redirects=False).status_code == 303
        assert claim(engine) is None
    engine.dispose()


def test_concise_contract_accepts_new_shape_without_losing_fit_or_metadata():
    from job_assistant.semantic.analysis import Analysis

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
    result = validated_result(raw, offer())
    assert result["technical_fit"]["score"] == 80
    assert result["career_fit"]["score"] == 60
    assert result["conclusion"]["recommended_cv_title"] is None
    assert result["missions"]["context"] == []
