"""Régression : catalogue ciblé et import volontaire indépendant des recherches."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.manual_url import (
    ImportError as ManualImportError,
)
from job_assistant.ingestion.manual_url import (
    extract_html_offer,
    validate_public_url,
)
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.persistence.repository import (
    sanitize_source_payload,
    save_manual_job,
)
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def offer(title, ext):
    return JobOffer(
        title=title,
        company="Demo",
        description="Développer une application Python",
        source_id="demo",
        external_id=ext,
    )


def test_manual_job_can_be_unrelated_and_is_idempotent(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'manual.db'}")
    Base.metadata.create_all(engine)
    job = JobOffer(
        title="Assistant médical",
        company="Demo",
        description="Descriptif complet",
        source_id="manual",
        external_id="stable",
        canonical_url="https://example.com/a",
    )
    first = save_manual_job(engine, job)
    second = save_manual_job(engine, job)
    assert first[1] is True and second == (first[0], False)
    engine.dispose()


def test_source_payload_secret_redaction_handles_text_and_nested_json():
    safe = sanitize_source_payload(
        {
            "nested": {"access_token": "secret-token", "description": "Public text"},
            "raw_html": '<meta name="api_key" content="unsafe"> Authorization: Bearer secret',
        }
    )
    assert safe["nested"]["access_token"] == "[masqué]"
    assert safe["nested"]["description"] == "Public text"
    assert "unsafe" not in safe["raw_html"]
    assert "secret" not in safe["raw_html"]


def test_manual_html_jobposting():
    structured = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Développeur IA",
        "hiringOrganization": {"name": "Acme"},
        "description": (
            "Développer et déployer des modèles d'intelligence artificielle. "
            "Collaborer avec les équipes et réaliser des expérimentations régulières."
        ),
        "jobLocation": {"address": {"addressLocality": "Paris", "addressCountry": "FR"}},
    }
    html = '<script type="application/ld+json">' + json.dumps(structured) + "</script>"
    job = extract_html_offer(html, "https://example.com/jobs/42")
    assert job.title == "Développeur IA"
    assert job.company == "Acme" and job.country_code == "FR"
    assert job.canonical_url == "https://example.com/jobs/42"
    assert job.source_id == "manual"


def test_manual_import_requires_real_description():
    with pytest.raises(ManualImportError):
        extract_html_offer("<h1>Bienvenue</h1>", "https://example.com")


def test_public_url_protects_private_targets(monkeypatch):
    import socket

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ],
    )
    for url in ("http://example.com/", "https://localhost/", "https://example.com/"):
        with pytest.raises(ManualImportError):
            validate_public_url(url)


def test_web_import_form_and_result(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'webmanual.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    app = create_app(engine=engine)

    async def fake_read(_url):
        from job_assistant.ingestion.manual_url import ImportedOffer

        return ImportedOffer(
            JobOffer(
                title="Stage sans rapport",
                company="Demo",
                description="Tester une procédure interne",
                source_id="manual",
                external_id="stable",
                canonical_url="https://example.com/job/42",
            ),
            "json",
            {"title": "Stage sans rapport", "description": "Texte original"},
        )

    monkeypatch.setattr("job_assistant.web.app.read_offer_url_with_source", fake_read)
    with TestClient(app) as client:
        assert "Ajouter et analyser" in client.get("/jobs").text
        assert (
            client.post(
                "/jobs/import",
                data={
                    "csrf_token": "invalid",
                    "url": "https://example.com/job/42",
                },
            ).status_code
            == 403
        )
        first = client.post(
            "/jobs/import",
            data={
                "csrf_token": app.state.csrf_token,
                "url": "https://example.com/job/42",
            },
            follow_redirects=False,
        )
        assert first.status_code == 303 and first.headers["location"] == "/jobs/1"
        assert "Analyse de l'annonce" in client.get("/jobs/1").text
        with Session(engine) as session:
            stored = session.get(StoredJob, 1)
            assert stored.source_payload_kind == "json"
            assert stored.source_payload["description"] == "Texte original"
        second = client.post(
            "/jobs/import",
            data={
                "csrf_token": app.state.csrf_token,
                "url": "https://example.com/job/42",
            },
            follow_redirects=False,
        )
        assert second.headers["location"] == "/jobs/1"
    engine.dispose()


def test_offer_preview_and_manual_metadata_edit_preserve_source_payload(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'metadata-edit.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    app = create_app(engine=engine)
    source_payload = {
        "title": "Original title from API",
        "location": "Paris",
        "description": "Source description before normalization",
    }
    job = JobOffer(
        title="Original title from API",
        company="Acme",
        description="Normalized description",
        location_text="Paris",
        contract_type="CDI",
        remote_policy="HYBRID",
        experience_requirements=[
            {"min_years": 3, "max_years": 5, "mandatory": True, "evidence": "3 to 5 years"}
        ],
        source_id="manual",
        external_id="source-snapshot",
        canonical_url="https://example.com/job/source-snapshot",
    )
    job_id, _ = save_manual_job(
        engine,
        job,
        source_payload=source_payload,
        source_payload_kind="json",
    )

    with TestClient(app) as client:
        preview = client.get(f"/jobs/{job_id}").text
        assert "Données exploitées par l'application" in preview
        assert "Données brutes de la source" in preview
        assert "Original title from API" in preview
        assert "source-snapshot" in preview
        assert "offer-source-copy" in preview
        assert "Modifier l'annonce" in preview

        updated = client.post(
            f"/jobs/{job_id}/metadata",
            data={
                "csrf_token": app.state.csrf_token,
                "title": "Data Scientist",
                "company": "Acme Research",
                "location": "",
                "experience_mode": "unknown",
                "experience_min": "",
                "experience_max": "",
                "experience_text": "",
                "contract": "UNKNOWN",
                "telework": "ONSITE",
            },
            follow_redirects=False,
        )
        assert updated.status_code == 303, updated.text
        assert updated.headers["location"].endswith("?metadata_updated=1")
        with Session(engine) as session:
            stored = session.get(StoredJob, job_id)
            edited = JobOffer.model_validate(stored.payload)
            assert edited.title == "Data Scientist"
            assert edited.company == "Acme Research"
            assert edited.location_text is None
            assert edited.experience_requirements == []
            assert edited.contract_type.value == "UNKNOWN"
            assert edited.remote_policy.value == "ONSITE"
            assert stored.source_payload == source_payload
            assert stored.field_metadata["location"]["status"] == "invalidated"
            assert stored.field_metadata["experience"]["manual_override"] is True
            assert stored.field_metadata["contract"]["status"] == "invalidated"
            assert stored.field_metadata["telework"]["provenance"] == "manual"
        page = client.get(updated.headers["location"]).text
        assert "L'analyse existante peut nécessiter une actualisation" in page
    engine.dispose()
