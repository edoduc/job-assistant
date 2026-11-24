"""Tests de robustesse de l'import sans requête vers un site externe."""

import asyncio
import json
import socket

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from job_assistant.ingestion.manual_url import (
    ImportError as ManualImportError,
)
from job_assistant.ingestion.manual_url import (
    _public_ats_api,
    build_pasted_offer,
    extract_html_offer,
    read_offer_url,
)
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.web.app import create_app

DESCRIPTION = (
    "Concevoir des pipelines de machine learning, développer des modèles Python "
    "et déployer des services robustes en collaboration avec l'équipe data. "
    "Participer aux validations techniques et à la documentation."
)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 443)),
        ],
    )


def test_jsonld_attribute_order_and_script_type():
    job = {
        "@type": "JobPosting",
        "title": "Ingénieur Machine Learning",
        "hiringOrganization": {"name": "Organisation Exemple"},
        "description": DESCRIPTION,
    }
    html = (
        '<script id="job" data-test="x" type="application/ld+json">' + json.dumps(job) + "</script>"
    )
    offer = extract_html_offer(html, "https://example.org/job/1")
    assert offer.title == "Ingénieur Machine Learning"
    assert offer.company == "Organisation Exemple"
    assert "pipelines" in offer.description


def test_nested_graph_jobposting():
    html = (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "@graph": [
                    {"@type": "WebPage"},
                    {
                        "@type": "JobPosting",
                        "title": "Ingénieur logiciel IA",
                        "description": DESCRIPTION,
                        "hiringOrganization": {"name": "Acme"},
                    },
                ]
            }
        )
        + "</script>"
    )
    assert extract_html_offer(html, "https://example.org/x").company == "Acme"


def test_known_ats_urls_restrict_company_and_id():
    assert _public_ats_api("https://jobs.smartrecruiters.com/ALTEN/744000151638748-stage") == (
        "https://api.smartrecruiters.com/v1/companies/ALTEN/postings/744000151638748",
        "smartrecruiters",
    )
    assert _public_ats_api("https://boards.greenhouse.io/acme/jobs/123456") is not None
    assert _public_ats_api("https://jobs.lever.co/acme/12345678-1234-1234-1234-123456789012")
    assert _public_ats_api("https://example.org/acme/12345678") is None
    assert _public_ats_api("https://jobs.smartrecruiters.com/../secret/744000151638748") is None


def test_smartrecruiters_api_preferred_over_html(monkeypatch):
    async def fake_get(self, url, **kwargs):
        assert str(url).startswith("https://api.smartrecruiters.com/")
        data = {
            "name": "Ingénieur Machine Learning",
            "company": {"name": "ALTEN"},
            "location": {"fullLocation": "Paris, France"},
            "jobAd": {"sections": {"jobDescription": {"text": DESCRIPTION}}},
        }
        return httpx.Response(
            200,
            json=data,
            request=httpx.Request("GET", url),
        )

    async def run_test():
        monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

        offer = await read_offer_url("https://jobs.smartrecruiters.com/ALTEN/744000151638748-x")

        assert offer.extraction_method == "manual_api_smartrecruiters"
        assert offer.source_id == "manual"
        assert offer.company == "ALTEN"

    asyncio.run(run_test())


def test_pasted_offer_validation_and_no_url_fetch():
    offer = build_pasted_offer(
        "https://example.org/job/1",
        title="Data Scientist junior",
        company="Société Démo",
        description=DESCRIPTION,
    )
    assert offer.extraction_method == "manual_paste"
    assert offer.canonical_url == "https://example.org/job/1"
    with pytest.raises(ManualImportError):
        build_pasted_offer(
            "https://example.org/job/2",
            title="Data Scientist junior",
            company="Société Démo",
            description="Trop court",
        )


def test_manual_paste_web_persists_and_deduplicates(tmp_path, monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(root / "config/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(root / "config/profile.demo.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'manual.db'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        assert "Saisir une offre à partir de son texte" in client.get("/jobs").text
        payload = {
            "url": "https://example.org/job/22",
            "title": "Ingénieur Data Science",
            "company": "Acme",
            "description": DESCRIPTION,
        }
        denied = client.post(
            "/jobs/import/paste",
            data={
                "csrf_token": "bad",
                **payload,
            },
        )
        assert denied.status_code == 403
        response = client.post(
            "/jobs/import/paste",
            data={
                "csrf_token": app.state.csrf_token,
                **payload,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/jobs/1"
        repeat = client.post(
            "/jobs/import/paste",
            data={
                "csrf_token": app.state.csrf_token,
                **payload,
            },
            follow_redirects=False,
        )
        assert repeat.headers["location"] == "/jobs/1"
    with Session(engine) as session:
        assert len(session.scalars(select(StoredJob)).all()) == 1
    engine.dispose()
