"""Rapport console et export CSV, sans écriture en base."""

import csv
import json
from pathlib import Path

from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.filtering import Assessment, Compatibility, assess

FIELDS = [
    "title",
    "company",
    "location",
    "country",
    "remote",
    "contract",
    "seniority",
    "compatibility",
    "reason",
    "remote_evidence",
    "contract_evidence",
    "seniority_evidence",
    "experience_requirements",
    "extraction_method",
    "source",
    "url",
]


def filter_and_assess(offers: list[JobOffer], searches: SearchConfig) -> list[Assessment]:
    """Retenir les titres pertinents pour au moins un profil, sans prétendre scorer l'IA."""
    profiles = [profile for profile in searches.searches if profile.enabled]
    results: list[Assessment] = []
    for offer in offers:
        evaluations = [assess(offer, profile) for profile in profiles]
        if not evaluations:
            continue
        matching = [item for item in evaluations if item.title_match]
        if matching:
            rank = {
                Compatibility.COMPATIBLE: 0,
                Compatibility.REVIEW: 1,
                Compatibility.INCOMPATIBLE: 2,
            }
            results.append(min(matching, key=lambda item: rank[item.compatibility]))
    order = {Compatibility.COMPATIBLE: 0, Compatibility.REVIEW: 1, Compatibility.INCOMPATIBLE: 2}
    return sorted(results, key=lambda item: (order[item.compatibility], item.job.title.casefold()))


def as_row(item: Assessment) -> dict[str, str]:
    offer = item.job
    return {
        "title": offer.title,
        "company": offer.company,
        "location": offer.location_text or "",
        "country": offer.country_code or "UNKNOWN",
        "remote": offer.remote_policy.value,
        "contract": offer.contract_type.value,
        "seniority": offer.seniority.value,
        "compatibility": item.compatibility.value,
        "reason": "; ".join(item.reasons),
        "remote_evidence": offer.extraction_evidence.get("remote", ""),
        "contract_evidence": offer.extraction_evidence.get("contract", ""),
        "seniority_evidence": offer.extraction_evidence.get("seniority", ""),
        "experience_requirements": json.dumps(offer.experience_requirements, ensure_ascii=False),
        "extraction_method": offer.extraction_method,
        "source": offer.source_id,
        "url": offer.canonical_url or "",
    }


def export_csv(assessments: list[Assessment], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Excel FR lit le BOM UTF-8. Prévenir les injections de formule dans les cellules.
    with destination.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for item in assessments:
            row = as_row(item)
            safe = {
                key: (
                    "'" + value
                    if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r"))
                    else value
                )
                for key, value in row.items()
            }
            writer.writerow(safe)
