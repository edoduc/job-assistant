"""LOT 2.2 : exigences, preuves, Ollama facultatif et benchmark hors réseau."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.source_config import SourceDefinition
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.benchmark import benchmark_cases
from job_assistant.ingestion.experience import extract_experience, seniority_from_experience
from job_assistant.ingestion.filtering import assess
from job_assistant.ingestion.llm import (
    LLMExtraction,
    enrich_with_ollama,
    merge_llm,
    validate_ollama_url,
)
from job_assistant.ingestion.normalize import normalize_job
from job_assistant.ingestion.report import as_row

ROOT = Path(__file__).resolve().parents[1]


def offer(title: str = "AI Engineer", description: str = "No details provided"):
    source = SourceDefinition(
        id="demo",
        provider="greenhouse",
        organization="Exemple",
        board_identifier="example",
        enabled=True,
    )
    return normalize_job(
        RawJob(
            source_id="demo",
            external_id="12",
            payload={
                "title": title,
                "content": f"<p>{description}</p>",
                "location": {"name": "Paris, France"},
            },
        ),
        source,
    )


def test_minimum_five_is_senior() -> None:
    item = offer(description="Minimum 5 years of experience in Python.")
    assert item.seniority == SeniorityLevel.SENIOR
    assert item.experience_requirements[0]["mandatory"] is True
    assert "5 years" in str(item.experience_requirements[0]["evidence"])


def test_three_plus_is_mid() -> None:
    item = offer(description="You have 3+ years of experience building systems.")
    assert item.seniority == SeniorityLevel.MID


def test_preferred_years_not_mandatory() -> None:
    item = offer(description="Ideally, 6 years of experience in AI.")
    assert item.seniority == SeniorityLevel.UNKNOWN
    assert item.experience_requirements[0]["mandatory"] is False


def test_no_years_in_team_bio() -> None:
    item = offer(description="Our team has 10 years of experience.")
    assert item.seniority == SeniorityLevel.UNKNOWN
    assert item.experience_requirements == []
    assert extract_experience("We are a team with 10 years of experience.") == []


def test_company_history_is_not_a_candidate_experience_requirement() -> None:
    assert extract_experience("Fort de plus de 130 ans d’expérience, GE Vernova développe...") == []
    assert extract_experience("Notre entreprise compte 30 ans d’expérience sur le marché.") == []


@pytest.mark.parametrize(
    ("text", "minimum", "maximum"),
    [
        ("Between 3 and 5 years of experience in Data Science.", 3, 5),
        ("From 3 to 5 years of experience in Data Science.", 3, 5),
        ("Entre 3 et 5 ans d’expérience en Data Science.", 3, 5),
        ("De 3 à 5 ans d’expérience en Data Science.", 3, 5),
        ("At least 2 years of experience in Python.", 2, None),
        ("Minimum de 2 années d'expérience en Python.", 2, None),
        ("5 years or more of experience in Python.", 5, None),
        ("5 ans ou plus d'expérience en Python.", 5, None),
    ],
)
def test_experience_ranges_keep_both_bounds(text, minimum, maximum) -> None:
    requirements = extract_experience(text)
    assert len(requirements) == 1
    assert (requirements[0].min_years, requirements[0].max_years) == (minimum, maximum)


def test_title_senior_beats_experience() -> None:
    item = offer(title="Lead AI Engineer", description="At least 2 years of experience.")
    assert item.seniority == SeniorityLevel.SENIOR


def test_required_two_years_are_junior() -> None:
    requirements = extract_experience("At least 2 years of experience.")
    assert seniority_from_experience(requirements)[0] == SeniorityLevel.JUNIOR


def test_llm_exact_evidence_required() -> None:
    item = offer(description="Hybrid work in France. CDI contract.")
    extracted = LLMExtraction.model_validate(
        {
            "remote": {"value": "REMOTE", "evidence": "Fully remote", "confidence": "EXPLICIT"},
            "contract": {"value": "CDI", "evidence": "CDI contract", "confidence": "EXPLICIT"},
        }
    )
    enriched = merge_llm(item, extracted)
    assert enriched.remote_policy == RemotePolicy.HYBRID  # Rule is not overwritten.
    assert enriched.contract_type == ContractType.CDI


def test_llm_cannot_overwrite_senior_title() -> None:
    item = offer("Senior AI Engineer", "Junior candidates welcome")
    extracted = LLMExtraction.model_validate(
        {
            "seniority": {
                "value": "JUNIOR",
                "evidence": "Junior candidates welcome",
                "confidence": "EXPLICIT",
            }
        }
    )
    assert merge_llm(item, extracted).seniority == SeniorityLevel.SENIOR


def test_llm_rejects_fabricated_and_invalid_values() -> None:
    item = offer(description="Remote arrangements are discussed case by case")
    fake = LLMExtraction.model_validate(
        {"remote": {"value": "REMOTE", "evidence": "Fully remote", "confidence": "EXPLICIT"}}
    )
    assert merge_llm(item, fake).remote_policy == RemotePolicy.UNKNOWN
    invalid = LLMExtraction.model_validate(
        {
            "remote": {
                "value": "MAGICAL",
                "evidence": "Remote arrangements",
                "confidence": "EXPLICIT",
            }
        }
    )
    assert merge_llm(item, invalid).remote_policy == RemotePolicy.UNKNOWN


def test_ollama_mock_and_evidence() -> None:
    item = offer(description="This position is hybrid work. Indefinite-term employment.")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        prompt = json.loads(request.content)
        assert prompt["options"]["temperature"] == 0
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "contract": {
                                "value": "CDI",
                                "evidence": "Indefinite-term employment",
                                "confidence": "EXPLICIT",
                            }
                        }
                    )
                }
            },
        )

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            enriched = await enrich_with_ollama(
                item, client, model="test", base_url="http://localhost:11434"
            )
        assert enriched.contract_type == ContractType.CDI
        assert enriched.extraction_method == "rules+ollama"

    asyncio.run(run())


def test_ollama_url_restricted() -> None:
    for url in ("https://example.com", "http://example.com", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            validate_ollama_url(url)
    assert validate_ollama_url("http://host.docker.internal:11434").endswith("11434")


def test_csv_contains_experience_evidence() -> None:
    item = offer(description="We require 6 years of experience.")
    search = SearchConfig.model_validate_json(
        (ROOT / "tests/fixtures/search_config.json").read_text(encoding="utf-8")
    )
    row = as_row(assess(item, search.searches[0]))
    assert "6 years" in row["experience_requirements"]
    assert row["extraction_method"] == "rules"


def test_benchmark_cases() -> None:
    result = benchmark_cases(ROOT / "tests/fixtures/experience_cases.json")
    assert result["cases"] == 8
    assert result["contextual_correct"] >= result["baseline_correct"]
