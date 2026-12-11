"""Adaptateurs Greenhouse/Lever vers une offre canonique, avec indices traçables."""

import html
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.source_config import SourceDefinition
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.experience import extract_experience, seniority_from_experience
from job_assistant.ingestion.extraction import (
    contract_from_text,
    remote_from_text,
    seniority_from_title,
)
from job_assistant.ingestion.salary import salary_fields


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"p", "br", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")


def clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    parser = _TextExtractor()
    parser.feed(html.unescape(value))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def _published(value: Any) -> datetime | None:
    if isinstance(value, int) and value > 0:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return stamp if stamp.utcoffset() is not None else None
        except ValueError:
            return None
    return None


def _country_from_explicit(text: str) -> str | None:
    """Une ville isolée n'est pas une preuve certaine du pays."""
    if re.search(r"\b(france|français|french territory)\b", text, re.IGNORECASE):
        return "FR"
    return None


def _extract_attributes(
    title: str,
    location: str,
    description: str,
    *,
    contract_hint: str = "",
    remote_hint: str = "",
) -> tuple[ContractType, RemotePolicy, SeniorityLevel, dict[str, str]]:
    # Les champs ATS explicites sont prioritaires ; la description est un recours.
    contract_specific = contract_from_text(f"{title} {contract_hint}")
    contract = contract_specific
    if (
        contract_specific.value == ContractType.UNKNOWN
        and contract_specific.evidence == "non précisé"
    ):
        contract = contract_from_text(description)
        if contract.value != ContractType.UNKNOWN:
            contract = type(contract)(contract.value, "description : mention explicite")
    remote_specific = remote_from_text(f"{location} {remote_hint}")
    remote = remote_specific
    if remote_specific.value == RemotePolicy.UNKNOWN and remote_specific.evidence == "non précisé":
        remote = remote_from_text(description)
    seniority = seniority_from_title(title)
    requirements = extract_experience(description)
    if seniority.value == SeniorityLevel.UNKNOWN:
        inferred, why = seniority_from_experience(requirements)
        if inferred != SeniorityLevel.UNKNOWN:
            seniority = type(seniority)(inferred, why)
    evidence = {
        "contract": contract.evidence,
        "remote": remote.evidence,
        "seniority": seniority.evidence,
    }
    return contract.value, remote.value, seniority.value, evidence, requirements


def _greenhouse(raw: RawJob, source: SourceDefinition) -> JobOffer:
    payload = raw.payload
    title = clean_text(payload.get("title"))
    location_data = payload.get("location")
    location = clean_text(location_data.get("name", "")) if isinstance(location_data, dict) else ""
    description = clean_text(payload.get("content")) or title
    metadata = payload.get("metadata") or []
    contract_hints: list[str] = []
    remote_hints: list[str] = []
    if isinstance(metadata, list):
        for item in metadata:
            if not isinstance(item, dict):
                continue
            label = clean_text(item.get("name") or item.get("label")).casefold()
            val = item.get("value")
            value = (
                clean_text(val)
                if isinstance(val, str)
                else " ".join(clean_text(v) for v in val if isinstance(v, str))
                if isinstance(val, list)
                else ""
            )
            if any(key in label for key in ("contract", "contrat", "employment", "engagement")):
                contract_hints.append(value)
            if any(key in label for key in ("remote", "workplace", "teletravail", "travail")):
                remote_hints.append(value)
    contract, remote, seniority, evidence, requirements = _extract_attributes(
        title,
        location,
        description,
        contract_hint=" ".join(contract_hints),
        remote_hint=" ".join(remote_hints),
    )
    return JobOffer(
        title=title,
        company=source.organization,
        description=description,
        **salary_fields(description),
        location_text=location or None,
        country_code=_country_from_explicit(location),
        remote_policy=remote,
        contract_type=contract,
        seniority=seniority,
        extraction_evidence=evidence,
        experience_requirements=[
            {
                "min_years": item.min_years,
                "max_years": item.max_years,
                "mandatory": item.mandatory,
                "evidence": item.evidence,
            }
            for item in requirements
        ],
        published_at=None,  # updated_at n'est pas la date de publication.
        canonical_url=payload.get("absolute_url") or None,
        source_id=raw.source_id,
        external_id=raw.external_id,
    )


def _lever(raw: RawJob, source: SourceDefinition) -> JobOffer:
    payload = raw.payload
    categories = payload.get("categories") or {}
    if not isinstance(categories, dict):
        categories = {}
    title = clean_text(payload.get("text"))
    location = clean_text(categories.get("location"))
    workplace = clean_text(payload.get("workplaceType"))
    description = clean_text(payload.get("descriptionPlain") or payload.get("description"))
    description = (
        description
        or clean_text(payload.get("additionalPlain") or payload.get("additional"))
        or title
    )
    commitment = clean_text(categories.get("commitment"))
    contract, remote, seniority, evidence, requirements = _extract_attributes(
        title,
        location,
        description,
        contract_hint=commitment,
        remote_hint=workplace,
    )
    structured_remote = {
        "remote": RemotePolicy.REMOTE,
        "hybrid": RemotePolicy.HYBRID,
        "on-site": RemotePolicy.ONSITE,
        "onsite": RemotePolicy.ONSITE,
    }.get(workplace.casefold())
    if structured_remote is not None:
        remote = structured_remote
        evidence["remote"] = "Lever workplaceType"
    return JobOffer(
        title=title,
        company=source.organization,
        description=description,
        **salary_fields(description),
        location_text=location or None,
        country_code=_country_from_explicit(location),
        remote_policy=remote,
        contract_type=contract,
        seniority=seniority,
        extraction_evidence=evidence,
        experience_requirements=[
            {
                "min_years": item.min_years,
                "max_years": item.max_years,
                "mandatory": item.mandatory,
                "evidence": item.evidence,
            }
            for item in requirements
        ],
        published_at=_published(payload.get("createdAt")),
        canonical_url=payload.get("hostedUrl") or payload.get("applyUrl") or None,
        source_id=raw.source_id,
        external_id=raw.external_id,
    )


def _smartrecruiters(raw: RawJob, source: SourceDefinition) -> JobOffer:
    payload = raw.payload
    title = clean_text(payload.get("name"))
    location_data = payload.get("location")
    loc = location_data if isinstance(location_data, dict) else {}
    parts = [clean_text(loc.get(key)) for key in ("city", "region", "country")]
    location = clean_text(loc.get("fullLocation")) or ", ".join(p for p in parts if p)
    sections = payload.get("jobAd") or {}
    sections = sections.get("sections", {}) if isinstance(sections, dict) else {}
    description_parts: list[str] = []
    if isinstance(sections, dict):
        for value in sections.values():
            if isinstance(value, dict):
                text = clean_text(value.get("text"))
                if text:
                    description_parts.append(text)
    description = " ".join(description_parts) or title
    employment = payload.get("typeOfEmployment")
    contract_hint = clean_text(employment.get("label")) if isinstance(employment, dict) else ""
    location_type = str(loc.get("locationType") or "").upper()
    if loc.get("remote") is True or location_type == "REMOTE":
        remote_hint = "fully remote"
    elif loc.get("hybrid") is True or location_type == "HYBRID":
        remote_hint = "hybrid"
    else:
        remote_hint = ""
    contract, remote, seniority, evidence, requirements = _extract_attributes(
        title,
        location,
        description,
        contract_hint=contract_hint,
        remote_hint=remote_hint,
    )
    if remote_hint:
        evidence["remote"] = "SmartRecruiters location"
    country = str(loc.get("country") or "").upper()
    country_code = (
        country if len(country) == 2 and country.isalpha() else _country_from_explicit(location)
    )
    return JobOffer(
        title=title,
        company=source.organization,
        description=description,
        **salary_fields(description),
        location_text=location or None,
        country_code=country_code,
        remote_policy=remote,
        contract_type=contract,
        seniority=seniority,
        extraction_evidence=evidence,
        experience_requirements=[
            {
                "min_years": item.min_years,
                "max_years": item.max_years,
                "mandatory": item.mandatory,
                "evidence": item.evidence,
            }
            for item in requirements
        ],
        published_at=_published(payload.get("releasedDate")),
        canonical_url=payload.get("postingUrl") or payload.get("ref") or None,
        source_id=raw.source_id,
        external_id=raw.external_id,
    )


def _talentsoft_rss(raw: RawJob, source: SourceDefinition) -> JobOffer:
    payload = raw.payload
    title = clean_text(payload.get("title"))
    description = clean_text(payload.get("description")) or title
    contract, remote, seniority, evidence, requirements = _extract_attributes(
        title,
        "",
        description,
    )
    return JobOffer(
        title=title,
        company=source.organization,
        description=description,
        **salary_fields(description),
        country_code=None if source.provider == "public_portal" else source.country,
        remote_policy=remote,
        contract_type=contract,
        seniority=seniority,
        extraction_evidence=evidence,
        experience_requirements=[
            {
                "min_years": item.min_years,
                "max_years": item.max_years,
                "mandatory": item.mandatory,
                "evidence": item.evidence,
            }
            for item in requirements
        ],
        published_at=_published(payload.get("published")),
        canonical_url=payload.get("url") or None,
        source_id=raw.source_id,
        external_id=raw.external_id,
    )


def normalize_job(raw: RawJob, source: SourceDefinition) -> JobOffer:
    if raw.source_id != source.id:
        raise ValueError("Identifiant source incohérent")
    if source.provider == "greenhouse":
        return _greenhouse(raw, source)
    if source.provider in {"talentsoft_rss", "safran_public", "public_portal"}:
        return _talentsoft_rss(raw, source)
    if source.provider == "smartrecruiters":
        return _smartrecruiters(raw, source)
    return _lever(raw, source)
