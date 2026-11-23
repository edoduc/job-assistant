"""Sélection POC conservatrice : pas de faux positifs 'compatibles'."""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile


class Compatibility(StrEnum):
    COMPATIBLE = "COMPATIBLE"
    REVIEW = "REVIEW"
    INCOMPATIBLE = "INCOMPATIBLE"


@dataclass(frozen=True)
class Assessment:
    job: JobOffer
    title_match: bool
    compatibility: Compatibility
    reasons: tuple[str, ...]


def _normalized(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold())
    ascii_text = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def _role_match(title: str, search: SearchProfile) -> bool:
    normalized = f" {_normalized(title)} "
    aliases = [*search.target_roles, *search.title_aliases]
    return any(f" {_normalized(alias)} " in normalized for alias in aliases if alias.strip())


def assess(job: JobOffer, search: SearchProfile) -> Assessment:
    reasons: list[str] = []
    incompatible = False
    review = False
    title_match = _role_match(job.title, search)
    if not title_match:
        reasons.append("Intitulé hors familles recherchées")
        incompatible = True
    if job.country_code is not None and job.country_code not in search.country_codes:
        reasons.append("Pays incompatible")
        incompatible = True
    elif job.country_code is None:
        reasons.append("Pays à vérifier")
        review = True
    if job.remote_policy not in search.remote_policies:
        if job.remote_policy == RemotePolicy.UNKNOWN and search.include_unknown_remote:
            reasons.append("Télétravail à vérifier")
            review = True
        else:
            reasons.append("Modalité de travail incompatible")
            incompatible = True
    if job.contract_type not in search.contract_types:
        if job.contract_type == ContractType.UNKNOWN:
            reasons.append("Contrat à vérifier")
            review = True
        else:
            reasons.append("Type de contrat incompatible")
            incompatible = True
    if job.seniority not in search.seniority_levels:
        if job.seniority == SeniorityLevel.UNKNOWN and search.include_unknown_seniority:
            reasons.append("Séniorité à vérifier")
            review = True
        else:
            reasons.append("Séniorité incompatible")
            incompatible = True
    if job.remote_policy == RemotePolicy.REMOTE and job.country_code is None:
        reasons.append("Vérifier que le travail à distance est autorisé depuis la France")
    status = (
        Compatibility.INCOMPATIBLE
        if incompatible
        else (Compatibility.REVIEW if review else Compatibility.COMPATIBLE)
    )
    return Assessment(job, title_match, status, tuple(reasons))
