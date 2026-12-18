"""Tests de robustesse de l'import sans requête vers un site externe."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager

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
    _PublicOnlyTransport,
    build_pasted_offer,
    extract_html_offer,
    read_offer_url,
    read_offer_url_with_source,
    validate_public_url,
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
    @asynccontextmanager
    async def fake_stream(self, method, url, **kwargs):
        assert str(url).startswith("https://api.smartrecruiters.com/")
        data = {
            "name": "Ingénieur Machine Learning",
            "company": {"name": "ALTEN"},
            "location": {"fullLocation": "Paris, France"},
            "jobAd": {"sections": {"jobDescription": {"text": DESCRIPTION}}},
        }
        yield httpx.Response(200, json=data, request=httpx.Request("GET", url))

    async def run_test():
        monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
        offer = await read_offer_url("https://jobs.smartrecruiters.com/ALTEN/744000151638748-x")
        assert offer.extraction_method == "manual_api_smartrecruiters"
        assert offer.source_id == "manual"
        assert offer.company == "ALTEN"

    asyncio.run(run_test())


def test_smartrecruiters_import_keeps_original_api_json(monkeypatch):
    raw_json = {
        "name": "Ingénieur Machine Learning",
        "company": {"name": "ALTEN"},
        "location": {"fullLocation": "Paris, France"},
        "jobAd": {"sections": {"jobDescription": {"text": DESCRIPTION}}},
        "customField": {"value": "conservé"},
    }

    @asynccontextmanager
    async def fake_stream(self, method, url, **kwargs):
        yield httpx.Response(200, json=raw_json, request=httpx.Request("GET", url))

    async def run_test():
        monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
        imported = await read_offer_url_with_source(
            "https://jobs.smartrecruiters.com/ALTEN/744000151638748-x"
        )
        assert imported.offer.company == "ALTEN"
        assert imported.source_payload_kind == "json"
        assert imported.source_payload == raw_json

    asyncio.run(run_test())


def test_manual_html_import_keeps_exact_fetched_page(monkeypatch):
    html = (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "@type": "JobPosting",
                "title": "Ingénieur Machine Learning",
                "hiringOrganization": {"name": "Acme"},
                "description": DESCRIPTION,
            }
        )
        + "</script><main>Source visible originale</main>"
    )

    class FakeStream:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        is_redirect = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def aiter_bytes(self):
            yield html.encode("utf-8")

    def fake_stream(self, *args, **kwargs):
        return FakeStream()

    async def run_test():
        monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
        imported = await read_offer_url_with_source("https://example.org/job/1")
        assert imported.offer.company == "Acme"
        assert imported.source_payload_kind == "html"
        assert imported.source_payload == html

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
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(root / "config/profile.demo.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'manual.db'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        assert "saisir manuellement une annonce" in client.get("/jobs").text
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
        jobs = session.scalars(select(StoredJob)).all()
        assert len(jobs) == 1
        assert jobs[0].source_payload_kind == "manual-form"
        assert jobs[0].source_payload["description"] == DESCRIPTION
    engine.dispose()


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "224.0.0.1", "::ffff:127.0.0.1"])
def test_transport_rechecks_dns_and_blocks_non_public_targets(monkeypatch, address):
    url = validate_public_url("https://example.org/job/1")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 443))])

    async def unexpected(*args):
        pytest.fail("No network connection should be attempted")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected)
    with pytest.raises(ManualImportError):
        asyncio.run(_PublicOnlyTransport().handle_async_request(httpx.Request("GET", url)))


@pytest.mark.parametrize("ip", ["93.184.215.14", "2606:4700:4700::1111"])
def test_transport_pins_public_ip_and_preserves_tls_hostname(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443))])

    async def sent(self, request):
        assert request.url.host == ip
        assert request.url.path == "/job/1"
        assert request.url.query == b"q=42"
        assert request.headers["Host"] == "example.org"
        assert request.extensions["sni_hostname"] == "example.org"
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", sent)
    response = asyncio.run(_PublicOnlyTransport().handle_async_request(
        httpx.Request("GET", "https://example.org/job/1?q=42")
    ))
    assert response.status_code == 200


def test_ats_response_is_bounded_before_json_decoding(monkeypatch):
    from job_assistant.ingestion import manual_url

    monkeypatch.setattr(manual_url, "_MAX_HTML_BYTES", 16)
    chunks = []

    class LargeJSON:
        status_code = 200
        headers = {"content-type": "application/json"}

        async def aiter_bytes(self):
            for i in range(10):
                chunks.append(i)
                yield b"x" * 10

    @asynccontextmanager
    async def fake_stream(self, method, url, **kwargs):
        yield LargeJSON()

    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)

    async def run():
        async with httpx.AsyncClient(trust_env=False) as client:
            assert await manual_url._read_ats_offer(
                client, "https://boards.greenhouse.io/acme/jobs/123456"
            ) is None

    asyncio.run(run())
    assert chunks == [0, 1]
