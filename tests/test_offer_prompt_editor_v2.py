"""Régression de l'éditeur de prompt et des métadonnées manuelles."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_semantic_ollama import offer, search

from job_assistant.domain.candidate import Candidate
from job_assistant.persistence.models import Base, LlmJobAnalysis, StoredJob, now_utc
from job_assistant.semantic.ollama import (
    SYSTEM,
    _make_prompt,
    validated_result,
)
from job_assistant.semantic.settings import LlmSettings, TaskSettings
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "absent_llm.yaml"))
    db = create_engine(f"sqlite:///{tmp_path / 'new.db'}")
    Base.metadata.create_all(db)
    listing = offer()
    with Session(db) as session, session.begin():
        session.add(
            StoredJob(
                source_id="manual",
                external_id="prompt-v2",
                title=listing.title,
                company=listing.company,
                status="OPEN",
                fingerprint="e" * 64,
                canonical_url=None,
                payload=listing.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    return db, create_app(engine=db)


def test_save_prompt_no_analysis_then_analyze_with_saved_and_reset(tmp_path, monkeypatch):
    db, app = _app(tmp_path, monkeypatch)
    token = app.state.csrf_token
    with TestClient(app) as client:
        saved = client.post(
            "/jobs/1/prompt",
            data={
                "csrf_token": token,
                "system_prompt": "Règles françaises JSON",
                "user_prompt": "PROFIL réel ET OFFRE complète",
            },
            follow_redirects=False,
        )
        assert saved.status_code == 303
        with Session(db) as session:
            record = session.get(StoredJob, 1)
            assert record.analysis_prompts == {
                "system": "Règles françaises JSON",
                "user": "PROFIL réel ET OFFRE complète",
            }
            assert session.query(LlmJobAnalysis).count() == 0
        page = client.get("/jobs/1").text
        assert "Règles françaises JSON" in page
        assert "Rétablir le prompt d'origine" in page
        assert "Fenêtre de contexte" in page
        # Opening the page without a prior analysis triggers the initial job.
        with Session(db) as session:
            first = session.query(LlmJobAnalysis).first()
            assert first.result["_prompts"]["user"] == "PROFIL réel ET OFFRE complète"
        assert (
            client.post(
                "/jobs/1/prompt/reset", data={"csrf_token": token}, follow_redirects=False
            ).status_code
            == 303
        )
        with Session(db) as session:
            assert session.get(StoredJob, 1).analysis_prompts is None
    db.dispose()


def test_prompt_contains_structured_nested_collected_evidence():
    listing = offer().model_copy(
        update={
            "location_text": "Lyon",
            "extraction_evidence": {"contract": "Contrat: CDI", "location": "Lyon"},
            "experience_requirements": [{"min_years": 5, "evidence": "5 ans d'expérience"}],
        }
    )
    user = _make_prompt(listing, Candidate(presentation="Je veux faire de l'IA."), retry=False)
    assert '"extraction_evidence"' in user
    assert '"experience_requirements"' in user
    assert "Contrat: CDI" in user
    result = validated_result(
        {
            "city": "Lyon",
            "city_evidence": "Lyon",
            "experience_evidence": "5 ans d'expérience",
            "contract_label": "CDI",
            "contract_evidence": "Contrat: CDI",
        },
        listing,
        Candidate(presentation="Je veux faire de l'IA."),
        search(),
    )
    assert result["city"] == "Lyon"
    assert result["experience_years"] == 5
    assert result["contract_label"] == "CDI"


def test_new_models_and_legacy_settings_are_compatible():
    config = LlmSettings(model_windows={"llama3.2:1b": [4096]})
    assert "gemma3:4b" in config.model_windows
    assert "llama3.2:3b" in config.model_windows
    assert TaskSettings(model="gemma3:4b", num_ctx=8192)
    assert TaskSettings(model="llama3.2:3b", num_ctx=8192)
    assert TaskSettings(model="phi3:3.8b", num_ctx=4096)
    from job_assistant.semantic.ollama import ollama_model_name

    assert ollama_model_name("llama3.2:3b") == "llama3.2"


def test_manual_form_contains_optional_city_and_contract():
    template = (ROOT / "src/job_assistant/web/templates/jobs.html").read_text()
    assert template.count('name="city"') >= 3  # imports + filter
    assert template.count('name="contract"') >= 3
    # Le contrat est facultatif : les deux formulaires d'import doivent
    # permettre une sélection vide, quel que soit le libellé affiché.
    import re

    optional_contracts = re.findall(
        r'<select\b[^>]*name="contract"[^>]*>\s*<option\b[^>]*value=""',
        template,
    )
    assert len(optional_contracts) >= 2


def test_profile_from_any_section_can_support_aspiration():
    from job_assistant.domain.candidate import Experience

    candidate = Candidate(
        presentation="Objectif : robotique",
        experiences=[
            Experience(
                job_title="Ingénieur automatisation",
                organization="Acme",
                description="Conception de systèmes embarqués et de robots industriels",
            )
        ],
    )
    listing = offer().model_copy(
        update={
            "description": "Développement de systèmes embarqués innovants pour la robotique.",
        }
    )
    data = validated_result(
        {
            "aspirations": [
                {
                    "offer_evidence": "systèmes embarqués innovants",
                    "profile_evidence": "systèmes embarqués et de robots industriels",
                    "assessment": "MATCH",
                }
            ],
        },
        listing,
        candidate,
        search(),
    )
    assert data["aspirations_score"] == 100
    assert SYSTEM.find("français") >= 0


def test_pasted_manual_city_and_contract_persist_before_llm(tmp_path, monkeypatch):
    import job_assistant.ingestion.manual_url as importer

    monkeypatch.setattr(importer, "validate_public_url", lambda u: u)
    db, app = _app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        response = client.post(
            "/jobs/import/paste",
            data={
                "csrf_token": app.state.csrf_token,
                "url": "https://example.com/new-job",
                "title": "Ingénieur en intelligence artificielle",
                "company": "Exemple",
                "description": "Développement de logiciels industriels et de robots. " * 4,
                "city": "Bordeaux",
                "contract": "CDI",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        with Session(db) as session:
            record = session.query(StoredJob).filter(StoredJob.external_id != "prompt-v2").one()
            assert record.city == "Bordeaux"
            assert record.contract_label == "CDI"
            assert record.payload["location_text"] == "Bordeaux"
            assert record.payload["contract_type"] == "CDI"
    db.dispose()


def test_manual_form_rejects_unknown_contract(tmp_path, monkeypatch):
    import job_assistant.ingestion.manual_url as importer

    monkeypatch.setattr(importer, "validate_public_url", lambda u: u)
    db, app = _app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        response = client.post(
            "/jobs/import/paste",
            data={
                "csrf_token": app.state.csrf_token,
                "url": "https://example.com/new-job",
                "title": "Ingénieur en intelligence artificielle",
                "company": "Exemple",
                "description": "Développement de logiciels industriels et de robots. " * 4,
                "city": "Lyon",
                "contract": "UNKNOWN-MALICIOUS",
            },
            follow_redirects=False,
        )
        assert response.status_code == 422
    db.dispose()
