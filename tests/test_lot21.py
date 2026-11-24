"""Régressions du LOT 2.1 : pas de faux positifs sur le télétravail."""

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.source_config import SourceDefinition
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.extraction import (
    contract_from_text,
    remote_from_text,
    seniority_from_requirements,
)
from job_assistant.ingestion.filtering import Compatibility, assess
from job_assistant.ingestion.normalize import normalize_job
from job_assistant.ingestion.report import as_row


def source(provider: str = "greenhouse") -> SourceDefinition:
    return SourceDefinition(
        id="test",
        provider=provider,
        organization="Exemple",
        board_identifier="example",
        enabled=True,
    )


def gh(title: str, description: str, metadata: list | None = None) -> RawJob:
    return RawJob(
        source_id="test",
        external_id="1",
        payload={
            "id": 1,
            "title": title,
            "location": {"name": "Paris, France"},
            "content": f"<p>{description}</p>",
            "metadata": metadata or [],
        },
    )


def test_greenhouse_description_extracts_cdi_hybrid() -> None:
    offer = normalize_job(gh("Junior AI Engineer", "Poste en CDI, travail hybride."), source())
    assert offer.contract_type == ContractType.CDI
    assert offer.remote_policy == RemotePolicy.HYBRID
    assert offer.seniority == SeniorityLevel.JUNIOR
    assert "description" in offer.extraction_evidence["remote"]


def test_greenhouse_metadata_prioritized_over_description() -> None:
    offer = normalize_job(
        gh(
            "AI Engineer",
            "Nous proposons aussi des stages.",
            [{"name": "Contract type", "value": "CDI"}, {"name": "Workplace", "value": "Hybrid"}],
        ),
        source(),
    )
    assert offer.contract_type == ContractType.CDI
    assert offer.remote_policy == RemotePolicy.HYBRID


def test_no_remote_must_not_be_remote() -> None:
    assert remote_from_text("No remote work allowed").value == RemotePolicy.ONSITE
    assert remote_from_text("Sans télétravail, présentiel obligatoire").value == RemotePolicy.ONSITE
    assert remote_from_text("remote available").value == RemotePolicy.UNKNOWN


def test_conflicting_remote_stays_unknown() -> None:
    assert remote_from_text("fully remote or onsite only").value == RemotePolicy.UNKNOWN


def test_conflicting_contract_stays_unknown() -> None:
    assert contract_from_text("CDI ou CDD").value == ContractType.UNKNOWN


def test_title_seniority_beats_description() -> None:
    offer = normalize_job(gh("Lead AI Engineer", "Junior colleagues. CDI, hybride."), source())
    assert offer.seniority == SeniorityLevel.SENIOR


def test_requirements_senior_without_senior_title() -> None:
    offer = normalize_job(gh("AI Engineer", "We require 6 years of experience."), source())
    assert offer.seniority == SeniorityLevel.SENIOR


def test_unknown_seniority_is_not_junior() -> None:
    assert seniority_from_requirements("Come join our senior team").value == SeniorityLevel.UNKNOWN


def test_lever_structured_remote_priority() -> None:
    job = RawJob(
        source_id="test",
        external_id="1",
        payload={
            "text": "Junior ML Engineer",
            "descriptionPlain": "On-site team events; CDI",
            "workplaceType": "remote",
            "categories": {"location": "Paris, France", "commitment": "CDI"},
        },
    )
    offer = normalize_job(job, source("lever"))
    assert offer.remote_policy == RemotePolicy.REMOTE
    assert offer.extraction_evidence["remote"] == "Lever workplaceType"


def test_new_adjacent_title_is_configured() -> None:
    search = SearchProfile(
        id="junior",
        name="Junior",
        target_roles=["Applied AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )
    offer = normalize_job(gh("Junior Applied AI Engineer", "CDI, hybride"), source())
    result = assess(offer, search)
    assert result.title_match
    assert result.compatibility == Compatibility.COMPATIBLE
    assert as_row(result)["remote_evidence"]


def test_senior_is_reviewed_when_search_prefers_junior() -> None:
    search = SearchProfile(
        id="junior",
        name="Junior",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )
    offer = normalize_job(gh("Senior AI Engineer", "CDI, hybride"), source())
    result = assess(offer, search)
    assert result.compatibility == Compatibility.REVIEW
    assert any("Séniorité" in reason for reason in result.reasons)
