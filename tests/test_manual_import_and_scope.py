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
from job_assistant.persistence.models import Base, SourceSnapshot, StoredJob
from job_assistant.persistence.repository import (
    sanitize_source_payload,
    save_collection,
    save_manual_job,
)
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
        source_payloads={
            ("demo", "one"): {
                "kind": "json",
                "content": {
                    "title": "AI Engineer",
                    "authorization": "Bearer sensitive-value",
                    "api_key": "sensitive-key",
                },
            }
        },
        counts={"demo": 2},
        skipped={"demo": 0},
    )
    summary = save_collection(engine, result, searches=search_config())
    assert summary.created == 1
    with Session(engine) as session:
        stored = session.scalars(select(StoredJob)).one()
        assert stored.title == "AI Engineer"
        assert stored.city is None
        assert stored.source_payload_kind == "json"
        assert stored.source_payload == {
            "title": "AI Engineer",
            "authorization": "[masqué]",
            "api_key": "[masqué]",
        }
        assert stored.field_metadata["title"]["provenance"] == "source"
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


def test_shared_rss_snapshot_is_stored_once_for_multiple_offers(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'shared-source.db'}")
    Base.metadata.create_all(engine)
    feed = "<rss><channel><item><title>Two postings</title></item></channel></rss>"
    first = offer("AI Engineer", "rss-1")
    second = offer("AI Engineer Data", "rss-2")
    result = CollectionResult(
        offers=[first, second],
        source_payloads={
            ("demo", item.external_id): {
                "kind": "rss-xml-feed",
                "content": feed,
                "shared": True,
            }
            for item in (first, second)
        },
        counts={"demo": 2},
        skipped={"demo": 0},
    )

    save_collection(engine, result)

    with Session(engine) as session:
        jobs = session.scalars(select(StoredJob).order_by(StoredJob.external_id)).all()
        snapshots = session.scalars(select(SourceSnapshot)).all()
        assert len(snapshots) == 1
        assert jobs[0].source_snapshot_id == jobs[1].source_snapshot_id == snapshots[0].id
        assert jobs[0].source_payload is None
        assert snapshots[0].payload == feed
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
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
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


def test_manual_metadata_overrides_survive_automatic_collection(tmp_path):
    from job_assistant.persistence.job_metadata import field_metadata_for_offer

    engine = create_engine(f"sqlite:///{tmp_path / 'metadata-overrides.db'}")
    Base.metadata.create_all(engine)
    original = offer("AI Engineer", "stable")
    save_collection(
        engine,
        CollectionResult(offers=[original], counts={"demo": 1}, skipped={"demo": 0}),
    )
    with Session(engine) as session, session.begin():
        stored = session.scalar(select(StoredJob).where(StoredJob.external_id == "stable"))
        stored.payload = {**stored.payload, "title": "Titre corrigé"}
        stored.title = "Titre corrigé"
        metadata = field_metadata_for_offer(original, stored.field_metadata)
        metadata["title"] = {
            "provenance": "manual",
            "status": "known",
            "evidence": None,
            "manual_override": True,
        }
        stored.field_metadata = metadata

    refreshed = original.model_copy(
        update={"title": "Nouveau titre ATS", "description": "Nouvelle description source"}
    )
    save_collection(
        engine,
        CollectionResult(offers=[refreshed], counts={"demo": 1}, skipped={"demo": 0}),
    )
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob).where(StoredJob.external_id == "stable"))
        assert stored.payload["title"] == "Titre corrigé"
        assert stored.payload["description"] == "Nouvelle description source"
        assert stored.field_metadata["title"]["provenance"] == "manual"
        assert stored.city == refreshed.location_text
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
