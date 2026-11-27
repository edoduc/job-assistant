"""Régression : catalogue ciblé et import volontaire indépendant des recherches."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchConfig, SearchProfile
from job_assistant.ingestion.manual_url import (
    ImportError as ManualImportError,
)
from job_assistant.ingestion.manual_url import (
    extract_html_offer,
    validate_public_url,
)
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.ingestion.summary import summarize_missions
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.persistence.repository import save_collection, save_manual_job
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def search_config():
    return SearchConfig(
        searches=[
            SearchProfile(
                id="test",
                name="AI",
                target_roles=["AI Engineer"],
                country_codes=["FR"],
                remote_policies=["REMOTE", "HYBRID"],
                contract_types=["CDI"],
                seniority_levels=["JUNIOR"],
            )
        ]
    )


def offer(title, ext):
    return JobOffer(
        title=title,
        company="Demo",
        description="Développer une application Python",
        source_id="demo",
        external_id=ext,
    )


def test_automatic_storage_excludes_unrelated_titles(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'scope.db'}")
    Base.metadata.create_all(engine)
    result = CollectionResult(
        offers=[offer("AI Engineer", "one"), offer("Assistant médical", "two")],
        counts={"demo": 2},
        skipped={"demo": 0},
    )
    summary = save_collection(engine, result, searches=search_config())
    assert summary.created == 1
    with Session(engine) as session:
        assert [j.title for j in session.scalars(select(StoredJob)).all()] == ["AI Engineer"]
    engine.dispose()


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


def test_short_mission_summary_uses_source_words():
    job = offer("AI Engineer", "1")
    job.description = (
        "Développer des pipelines de machine learning pour des usages industriels. "
        "Collaborer avec une équipe de recherche pour améliorer les modèles. "
        "Construire des évaluations reproductibles et documenter les résultats."
    )
    sentences = summarize_missions(job, limit=2)
    assert len(sentences) == 2
    assert "Développer" in sentences[0]


def test_web_import_form_and_result(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'webmanual.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    app = create_app(engine=engine)

    async def fake_read(_url):
        return JobOffer(
            title="Stage sans rapport",
            company="Demo",
            description="Tester une procédure interne",
            source_id="manual",
            external_id="stable",
            canonical_url="https://example.com/job/42",
        )

    monkeypatch.setattr("job_assistant.web.app.read_offer_url", fake_read)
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


def test_cleanup_is_preview_first_and_protects_manual(tmp_path):
    from job_assistant.persistence.repository import prune_out_of_scope

    engine = create_engine(f"sqlite:///{tmp_path / 'cleanup.db'}")
    Base.metadata.create_all(engine)
    result = CollectionResult(
        offers=[offer("Secrétaire", "one")], counts={"demo": 1}, skipped={"demo": 0}
    )
    save_collection(engine, result)
    manual = JobOffer(
        title="Assistant médical",
        company="Demo",
        description="texte",
        source_id="manual",
        external_id="manual-one",
        canonical_url="https://example.com/a",
    )
    save_manual_job(engine, manual)
    preview = prune_out_of_scope(engine, search_config())
    assert len(preview) == 1
    with Session(engine) as session:
        assert len(session.scalars(select(StoredJob)).all()) == 2
    assert prune_out_of_scope(engine, search_config(), apply=True) == preview
    with Session(engine) as session:
        assert [job.source_id for job in session.scalars(select(StoredJob)).all()] == ["manual"]
    engine.dispose()
