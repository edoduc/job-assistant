"""Tests hors réseau des flux RSS officiels et protection de persistance."""

import asyncio

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig
from job_assistant.connectors.talentsoft_rss import TalentsoftRSSConnector
from job_assistant.ingestion.normalize import normalize_job
from job_assistant.ingestion.pipeline import CollectionResult, collect
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.persistence.repository import save_collection


def source(**overrides):
    values = dict(
        id="dassault_aviation",
        provider="talentsoft_rss",
        organization="Dassault Aviation",
        board_identifier="dassault_aviation",
        enabled=True,
        country="FR",
    )
    values.update(overrides)
    return SourceDefinition(**values)


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Dassault Aviation</title>
<item><guid>abc-123</guid><title>AI Engineer</title>
<link>https://dassault-aviation-cand.talent-soft.com/offre-de-emploi/offre-123.aspx</link>
<description><![CDATA[<p>2 ans d'experience. CDI.</p>]]></description>
<pubDate>Tue, 24 Nov 2026 10:00:00 GMT</pubDate></item></channel></rss>"""


def test_talentsoft_rss_parse_and_normalize():
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=RSS))
        ) as client:
            jobs = await TalentsoftRSSConnector(source(), client).fetch_jobs()
        assert len(jobs) == 1
        offer = normalize_job(jobs[0], source())
        assert offer.title == "AI Engineer"
        assert offer.country_code == "FR"
        assert "2 ans" in offer.description
        assert offer.canonical_url.startswith("https://dassault-aviation-cand.talent-soft.com/")

    asyncio.run(run())


def test_talentsoft_rss_rejects_cross_domain_and_invalid_xml():
    async def run(content):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=content))
        ) as client:
            with pytest.raises(SourceFetchError):
                await TalentsoftRSSConnector(source(), client).fetch_jobs()

    asyncio.run(run(RSS.replace(b"dassault-aviation-cand.talent-soft.com", b"malicious.example")))
    asyncio.run(run(b"<html><body>Access denied</body></html>"))


def test_rss_is_always_partial_and_does_not_close_absent_jobs(monkeypatch, tmp_path):
    original = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(lambda request: httpx.Response(200, content=RSS))
        return original(*args, **kwargs)

    monkeypatch.setattr("job_assistant.ingestion.pipeline.httpx.AsyncClient", factory)
    result = asyncio.run(collect(SourcesConfig(sources=[source()])))
    assert result.partial_sources == {"dassault_aviation"}
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    Base.metadata.create_all(engine)
    save_collection(engine, result)
    empty = CollectionResult(
        counts={"dassault_aviation": 0},
        skipped={"dassault_aviation": 0},
        partial_sources={"dassault_aviation"},
    )
    save_collection(engine, empty)
    save_collection(engine, empty)
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob))
        assert stored.status == "OPEN"
        assert stored.missing_successful_runs == 0
    engine.dispose()


def test_unknown_feed_id_is_rejected():
    with pytest.raises(ValueError):
        TalentsoftRSSConnector(source(board_identifier="other"), httpx.AsyncClient())


def test_safran_public_parsing_and_connector():
    from job_assistant.connectors.safran import SafranConnector

    html = (
        '<a href="/fr/offres/france/massy/data-scientist-fh-190030">'
        "Data Scientist Junior</a>"
        '<a href="https://evil.example/fr/offres/france/massy/hack-123">Not valid</a>'
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, text=html))
        ) as client:
            saf = SourceDefinition(
                id="safran",
                provider="safran_public",
                organization="Safran",
                board_identifier="safran",
                enabled=True,
                country="FR",
            )
            jobs = await SafranConnector(saf, client).fetch_jobs()
            assert len(jobs) == 1
            assert jobs[0].external_id == "190030"
            assert normalize_job(jobs[0], saf).title == "Data Scientist Junior"

    asyncio.run(run())


def test_safran_empty_html_fails_source_not_silent_success():
    from job_assistant.connectors.safran import SafranConnector

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text="<html>No offers</html>")
            )
        ) as client:
            saf = SourceDefinition(
                id="safran",
                provider="safran_public",
                organization="Safran",
                board_identifier="safran",
                enabled=True,
            )
            with pytest.raises(SourceFetchError):
                await SafranConnector(saf, client).fetch_jobs()

    asyncio.run(run())
