"""Validation et sérialisation des nouveaux contrats métier."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from job_assistant.connectors.base import JobConnector, RawJob
from job_assistant.connectors.demo import DemoConnector
from job_assistant.core.config import load_profile
from job_assistant.domain.candidate import Candidate, Education, Experience
from job_assistant.domain.demo import normalize_demo_job
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.domain.skills import Skill

ROOT = Path(__file__).resolve().parents[1]


def test_old_skill_strings_still_supported() -> None:
    candidate = Candidate(skills=["Python", "SQL"])  # type: ignore[list-item]
    assert [skill.name for skill in candidate.skills] == ["Python", "SQL"]


def test_new_profile_from_yaml() -> None:
    candidate = load_profile(ROOT / "config/profile.demo.yaml").candidate
    assert candidate.skills[0].name == "Python"
    assert candidate.education[0].qualification == "Master IA fictif"
    assert candidate.experiences[0].start_date is not None
    assert (
        candidate.model_validate_json(candidate.model_dump_json()).model_dump()
        == candidate.model_dump()
    )


def test_duplicate_skills_rejected() -> None:
    with pytest.raises(ValidationError, match="uniques"):
        Candidate(skills=[Skill(name="Python"), Skill(name="PYTHON")])


def test_invalid_experience_dates_rejected() -> None:
    with pytest.raises(ValidationError, match="end_date"):
        Experience(
            job_title="Dev",
            organization="ACME",
            start_date="2025-07-01",
            end_date="2025-01-01",  # type: ignore[arg-type]
        )


def test_invalid_education_dates_rejected() -> None:
    with pytest.raises(ValidationError, match="end_date"):
        Education(
            institution="University",
            qualification="MSc",
            start_date="2025-07-01",
            end_date="2025-01-01",  # type: ignore[arg-type]
        )


def test_skill_rejects_negative_years() -> None:
    with pytest.raises(ValidationError):
        Skill(name="Python", years_practice=-2)


def test_job_defaults_and_json_roundtrip() -> None:
    offer = JobOffer(
        title="AI Engineer",
        company="Exemple",
        description="Python",
        source_id="test",
        external_id="1",
    )
    assert offer.remote_policy == RemotePolicy.UNKNOWN
    assert offer.contract_type == ContractType.UNKNOWN
    assert offer.country_code is None
    json_data = json.loads(offer.model_dump_json())
    assert json_data["remote_policy"] == "UNKNOWN"
    assert JobOffer.model_validate(json_data) == offer


def test_job_rejects_salary_inversion() -> None:
    with pytest.raises(ValidationError, match="salary_max"):
        JobOffer(
            title="Dev",
            company="A",
            description="X",
            source_id="a",
            external_id="1",
            salary_min=65000,
            salary_max=45000,
        )


def test_job_rejects_naive_datetime() -> None:
    with pytest.raises(ValidationError, match="fuseau horaire"):
        JobOffer(
            title="Dev",
            company="A",
            description="X",
            source_id="a",
            external_id="1",
            published_at=datetime(2026, 1, 1),
        )


def test_job_rejects_last_seen_before_first_seen() -> None:
    with pytest.raises(ValidationError, match="last_seen_at"):
        JobOffer(
            title="Dev",
            company="A",
            description="X",
            source_id="a",
            external_id="1",
            first_seen_at=datetime(2026, 4, 1, tzinfo=UTC),
            last_seen_at=datetime(2026, 3, 1, tzinfo=UTC),
        )


def test_country_code_validation() -> None:
    with pytest.raises(ValidationError):
        JobOffer(
            title="Dev",
            company="A",
            description="X",
            source_id="a",
            external_id="1",
            country_code="France",
        )


def test_raw_job_rejects_missing_external_id() -> None:
    with pytest.raises(ValidationError):
        RawJob(source_id="x", external_id="", payload={})


def test_demo_connector_implements_protocol() -> None:
    connector = DemoConnector()
    assert isinstance(connector, JobConnector)
    raw = asyncio.run(connector.fetch_jobs())
    assert len(raw) == 1
    offer = normalize_demo_job(raw[0])
    assert offer.remote_policy == RemotePolicy.HYBRID
    assert offer.contract_type == ContractType.CDI
    assert offer.source_id == "demo_local"


def test_demo_cli(capsys) -> None:  # type: ignore[no-untyped-def]
    from job_assistant.cli import main

    assert main(["domain", "demo"]) == 0
    out = capsys.readouterr().out
    assert "fictive" in out
    assert '"source_id": "demo_local"' in out
