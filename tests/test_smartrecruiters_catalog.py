"""LOT 6.2 : catalogue prudent, API SmartRecruiters et rapprochement non destructif."""

import asyncio
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine

from job_assistant.connectors.catalog import CATALOG
from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.smartrecruiters import SmartRecruitersConnector
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig, load_sources
from job_assistant.connectors.source_inventory import inventory
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.duplicates import possible_cross_source_duplicates
from job_assistant.ingestion.normalize import normalize_job
from job_assistant.ingestion.pipeline import collect
from job_assistant.persistence.models import Base

ROOT = Path(__file__).resolve().parents[1]


def smart_source(**kwargs):
    data = dict(
        id="alten",
        provider="smartrecruiters",
        organization="ALTEN",
        board_identifier="ALTEN",
        enabled=True,
        country="FR",
    )
    data.update(kwargs)
    return SourceDefinition(**data)


def test_catalog_covers_all_requested_and_no_fabricated_identifiers():
    assert len(CATALOG) == 16
    assert len({entry.id for entry in CATALOG}) == 16
    assert all(entry.identifier is None or entry.provider for entry in CATALOG)
    assert next(item for item in CATALOG if item.id == "france_travail").provider is None


def test_config_example_not_enabled():
    sources = load_sources(ROOT / "config/sources.smartrecruiters.example.yaml")
    assert len(sources.sources) == 1
    assert sources.sources[0].provider == "smartrecruiters"
    assert not sources.sources[0].enabled
    assert sources.sources[0].country == "FR"


def test_smartrecruiters_fetch_pagination_and_targeted_details():
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path.endswith("/postings/ai-1"):
            return httpx.Response(
                200,
                json={
                    "id": "ai-1",
                    "name": "AI Engineer",
                    "postingUrl": "https://jobs.smartrecruiters.com/ALTEN/ai-1",
                    "jobAd": {
                        "sections": {"qualifications": {"text": "<p>2 years of experience</p>"}}
                    },
                },
            )
        assert request.url.params["country"] == "fr"
        assert request.url.params["destination"] == "PUBLIC"
        return httpx.Response(
            200,
            json={
                "totalFound": 2,
                "content": [
                    {
                        "id": "ai-1",
                        "name": "AI Engineer",
                        "location": {"city": "Paris", "country": "fr"},
                    },
                    {
                        "id": "java-2",
                        "name": "Java Engineer",
                        "location": {"city": "Lyon", "country": "fr"},
                    },
                ],
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            s = smart_source()
            jobs = await SmartRecruitersConnector(s, client).fetch_jobs()
            assert len(jobs) == 2
            assert len(requested) == 2  # détail uniquement pour la cible
            ai = normalize_job(jobs[0], s)
            assert ai.country_code == "FR"
            assert ai.description == "2 years of experience"
            assert ai.canonical_url.endswith("/ai-1")
            assert normalize_job(jobs[1], s).title == "Java Engineer"

    asyncio.run(run())


def test_invalid_list_cannot_be_treated_as_empty_success():
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"jobs": []}))
        ) as client:
            with pytest.raises(SourceFetchError):
                await SmartRecruitersConnector(smart_source(), client).fetch_jobs()

    asyncio.run(run())


def test_incomplete_pagination_fails_safe():
    class Limited(SmartRecruitersConnector):
        MAX_PAGES = 1

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    json={
                        "totalFound": 101,
                        "content": [{"id": "java-1", "name": "Software Engineer"}],
                    },
                )
            )
        ) as client:
            with pytest.raises(SourceFetchError):
                await Limited(smart_source(), client).fetch_jobs()

    asyncio.run(run())


def test_pipeline_integrates_new_connector(monkeypatch):
    original = httpx.AsyncClient

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/postings"):
            return httpx.Response(
                200,
                json={
                    "totalFound": 1,
                    "content": [
                        {"id": "ai", "name": "Data Scientist", "location": {"country": "FR"}}
                    ],
                },
            )
        return httpx.Response(
            200, json={"id": "ai", "name": "Data Scientist", "jobAd": {"sections": {}}}
        )

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return original(*args, **kwargs)

    monkeypatch.setattr("job_assistant.ingestion.pipeline.httpx.AsyncClient", client_factory)
    result = asyncio.run(collect(SourcesConfig(sources=[smart_source()])))
    assert not result.errors
    assert result.counts["alten"] == 1
    assert result.offers[0].title == "Data Scientist"


def test_inventory_shows_pending_ready_active_and_does_not_activate_sources(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        rows = inventory(engine, SourcesConfig(sources=[]))
        assert next(row for row in rows if row.source_id == "alten").status == "READY"
        assert next(row for row in rows if row.source_id == "apec").status == "PENDING"
        rows = inventory(engine, SourcesConfig(sources=[smart_source()]))
        assert next(row for row in rows if row.source_id == "alten").status == "ACTIVE"
    finally:
        engine.dispose()


def test_cross_source_duplicates_are_only_suggestions():
    def offer(source, external_id, title="AI Engineer", location="Paris, France"):
        return JobOffer(
            title=title,
            company="ALTEN",
            description="Python",
            location_text=location,
            source_id=source,
            external_id=external_id,
        )

    group = possible_cross_source_duplicates(
        [
            offer("smart", "x"),
            offer("apec", "y", "AI-Engineer"),
            offer("smart", "z", location="Lyon, France"),
        ]
    )
    assert len(group) == 1
    assert len(group[0]) == 2
