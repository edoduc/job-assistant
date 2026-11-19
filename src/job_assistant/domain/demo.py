"""Démonstration LOT 1 : transformer la réponse fictive en offre canonique."""

from job_assistant.connectors.base import RawJob
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer


def normalize_demo_job(raw: RawJob) -> JobOffer:
    """Adaptateur fictif, non destiné aux véritables réponses Greenhouse/Lever."""
    return JobOffer(
        source_id=raw.source_id,
        external_id=raw.external_id,
        title=str(raw.payload["title"]),
        company=str(raw.payload["company"]),
        description=str(raw.payload["description"]),
        location_text=str(raw.payload["location"]),
        country_code="FR",
        remote_policy=RemotePolicy.HYBRID,
        contract_type=ContractType.CDI,
        seniority=SeniorityLevel.JUNIOR,
    )
