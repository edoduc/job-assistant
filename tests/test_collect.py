"""Tests des connecteurs réels, sans requête réseau externe."""

import asyncio
from pathlib import Path

import httpx
import pytest

from job_assistant.connectors.greenhouse import GreenhouseConnector
from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.lever import LeverConnector
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig, load_sources
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.filtering import Compatibility, assess
from job_assistant.ingestion.normalize import clean_text, normalize_job
from job_assistant.ingestion.pipeline import collect
from job_assistant.ingestion.report import export_csv, filter_and_assess

ROOT = Path(__file__).resolve().parents[1]


def source(
    provider: str = "greenhouse", region: str = "global", name: str = "alpha"
) -> SourceDefinition:
    return SourceDefinition.model_validate(
        {
            "id": name,
            "provider": provider,
            "organization": "Entreprise Test",
            "board_identifier": "testboard",
            "enabled": True,
            "region": region,
        }
    )


def greenhouse_payload() -> dict:
    return {
        "jobs": [
            {
                "id": 123,
                "title": "Junior AI Engineer",
                "location": {"name": "Paris, France"},
                "content": "<p>Machine Learning &amp; Python</p>",
                "absolute_url": "https://job-boards.greenhouse.io/testboard/jobs/123",
            },
            {
                "id": 124,
                "title": "Senior Engineer",
                "location": {"name": "London"},
                "content": "<p>Senior position</p>",
            },
        ]
    }


def test_greenhouse_parse_and_normalize() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["content"] == "true"
        return httpx.Response(200, json=greenhouse_payload())

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            s = source()
            raws = await GreenhouseConnector(s, client).fetch_jobs()
            assert len(raws) == 2
            offer = normalize_job(raws[0], s)
            assert offer.country_code == "FR"
            assert offer.description == "Machine Learning & Python"
            assert offer.remote_policy == RemotePolicy.UNKNOWN
            assert offer.published_at is None
            assert offer.source_id == "alpha"

    asyncio.run(run())


def test_greenhouse_invalid_shape() -> None:
    async def run() -> None:
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(SourceFetchError):
                await GreenhouseConnector(source(), client).fetch_jobs()

    asyncio.run(run())


def test_lever_eu_and_workplace() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.eu.lever.co"
        assert request.url.params["skip"] == "0"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "lever-1",
                    "text": "Junior ML Engineer",
                    "workplaceType": "hybrid",
                    "categories": {"location": "Paris, France", "commitment": "CDI"},
                    "descriptionPlain": "Python models",
                    "hostedUrl": "https://jobs.eu.lever.co/testboard/lever-1",
                    "createdAt": 1730000000000,
                }
            ],
        )

    async def run() -> None:
        s = source("lever", "eu")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            raws = await LeverConnector(s, client).fetch_jobs()
            assert len(raws) == 1
            offer = normalize_job(raws[0], s)
            assert offer.remote_policy == RemotePolicy.HYBRID
            assert offer.contract_type == ContractType.CDI
            assert offer.published_at is not None

    asyncio.run(run())


def test_retry_on_500_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("job_assistant.connectors.http.asyncio.sleep", no_sleep)

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500) if calls == 1 else httpx.Response(200, json=greenhouse_payload())

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert len(await GreenhouseConnector(source(), client).fetch_jobs()) == 2

    asyncio.run(run())
    assert calls == 2


def test_not_retry_404() -> None:
    async def run() -> None:
        transport = httpx.MockTransport(lambda r: httpx.Response(404))
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(SourceFetchError):
                await GreenhouseConnector(source(), client).fetch_jobs()

    asyncio.run(run())


def test_partial_failure_does_not_stop_collection() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json=[
                {
                    "id": "lever-1",
                    "text": "AI Engineer junior",
                    "workplaceType": "remote",
                    "categories": {"location": "France", "commitment": "CDI"},
                    "descriptionPlain": "Python",
                }
            ],
        )

    async def run() -> None:
        # Le transport de collect() est créé en interne : on simule le client via patch.
        original = httpx.AsyncClient

        def create_client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return original(*args, **kwargs)

        from unittest.mock import patch

        with patch("job_assistant.ingestion.pipeline.httpx.AsyncClient", side_effect=create_client):
            result = await collect(SourcesConfig(sources=[source(), source("lever", name="beta")]))
        assert "alpha" in result.errors
        assert result.counts["beta"] == 1
        assert len(result.offers) == 1

    asyncio.run(run())


def test_no_enabled_sources() -> None:
    """Une collecte sans source active doit échouer explicitement."""

    async def run() -> None:
        sources = load_sources(ROOT / "config/sources.yaml")

        # On force toutes les sources à être désactivées
        # indépendamment de la configuration locale.
        for source in sources.sources:
            source.enabled = False

        with pytest.raises(ValueError, match="Aucune source"):
            await collect(sources)

    asyncio.run(run())


def test_bad_enabled_placeholder() -> None:
    with pytest.raises(ValueError):
        SourceDefinition.model_validate(
            {
                "id": "bad",
                "provider": "greenhouse",
                "organization": "X",
                "board_identifier": "TO_BE_CONFIGURED",
                "enabled": True,
            }
        )


def test_duplicate_sources_rejected() -> None:
    with pytest.raises(ValueError):
        SourcesConfig(sources=[source(), source()])


def test_clean_html_and_unknown() -> None:
    assert clean_text("<p>A &amp; B</p>") == "A & B"
    assert clean_text(None) == ""


def test_review_when_remote_and_contract_unknown() -> None:
    from job_assistant.connectors.base import RawJob

    job = normalize_job(
        RawJob(source_id="alpha", external_id="123", payload=greenhouse_payload()["jobs"][0]),
        source(),
    )
    search = SearchConfig.model_validate_json(
        (ROOT / "tests/fixtures/search_config.json").read_text()
    )
    assessment = assess(job, search.searches[0])
    assert assessment.title_match
    assert assessment.compatibility == Compatibility.REVIEW
    assert "Télétravail à vérifier" in assessment.reasons


def test_export_csv(tmp_path: Path) -> None:
    from job_assistant.connectors.base import RawJob

    raw = RawJob(source_id="alpha", external_id="123", payload=greenhouse_payload()["jobs"][0])
    job = normalize_job(raw, source())
    search = SearchConfig.model_validate_json(
        (ROOT / "tests/fixtures/search_config.json").read_text()
    )
    results = filter_and_assess([job], search)
    destination = tmp_path / "exports" / "jobs.csv"
    export_csv(results, destination)
    assert "Junior AI Engineer" in destination.read_text(encoding="utf-8-sig")
    assert "REVIEW" in destination.read_text(encoding="utf-8-sig")


def test_csv_formula_injection_protection(tmp_path: Path) -> None:
    from job_assistant.connectors.base import RawJob

    data = greenhouse_payload()["jobs"][0].copy()
    data["title"] = '=HYPERLINK("https://example.org")'
    raw = RawJob(source_id="alpha", external_id="123", payload=data)
    offer = normalize_job(raw, source())
    from job_assistant.ingestion.filtering import Assessment

    result = Assessment(offer, True, Compatibility.REVIEW, ())
    target = tmp_path / "jobs.csv"
    export_csv([result], target)
    assert "'=HYPERLINK" in target.read_text(encoding="utf-8-sig")
