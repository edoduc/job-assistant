"""Extraction conservatrice d'indices métiers depuis les annonces ATS.

Ne pas transformer une simple mention de "remote", "senior" ou "CDI" dans une
présentation d'entreprise en caractéristique certaine du poste.
"""

import re
import unicodedata
from dataclasses import dataclass

from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel


def fold(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in value if not unicodedata.combining(c))


def _hits(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, fold(text)) for pattern in patterns)


@dataclass(frozen=True)
class Extracted:
    value: RemotePolicy | ContractType | SeniorityLevel
    evidence: str


_HYBRID = (
    r"\bhybrid(?:e)?\b",
    r"\b(?:teletravail|remote)\s+partiel\b",
    r"\b[1-4]\s+jours?\s+(?:de\s+)?teletravail\b",
)
_REMOTE = (
    r"\b(?:fully|full|100\s*%)\s*(?:remote|teletravail)\b",
    r"\b(?:remote[- ]only|work from anywhere)\b",
    r"\bteletravail\s+(?:integral|complet)\b",
)
_ONSITE = (
    r"\b(?:on[- ]site|onsite|sur site|presentiel)\s+(?:only|uniquement|obligatoire|exclusif)\b",
    r"\b(?:no|without)\s+remote\b",
    r"\b(?:pas de|sans)\s+teletravail\b",
)


def remote_from_text(text: str) -> Extracted:
    """Les mentions génériques 'remote work possible' ne valent pas 100% remote."""
    matches = [
        value
        for value, patterns in (
            (RemotePolicy.HYBRID, _HYBRID),
            (RemotePolicy.REMOTE, _REMOTE),
            (RemotePolicy.ONSITE, _ONSITE),
        )
        if _hits(text, patterns)
    ]
    from job_assistant.ingestion.field_values import remote_days_from_text

    days = remote_days_from_text(text)
    if days is not None:
        policy = (
            RemotePolicy.ONSITE
            if days == 0
            else RemotePolicy.REMOTE
            if days == 5
            else RemotePolicy.HYBRID
        )
        if policy not in matches:
            matches.append(policy)
    if len(matches) == 1:
        return Extracted(matches[0], "description : modalité explicite")
    if len(matches) > 1:
        return Extracted(RemotePolicy.UNKNOWN, "description : mentions contradictoires")
    return Extracted(RemotePolicy.UNKNOWN, "non précisé")


_CONTRACTS: tuple[tuple[ContractType, tuple[str, ...]], ...] = (
    (
        ContractType.INTERIM,
        (
            r"\binterim\b",
            r"\bcontrat de travail temporaire\b",
            r"\btemporary agency (?:work|contract)\b",
        ),
    ),
    (ContractType.FREELANCE, (r"\bfreelance\b", r"\bindependent contractor\b")),
    (ContractType.INTERNSHIP, (r"\binternship\b", r"\bstage\b", r"\balternance\b")),
    (
        ContractType.CDD,
        (
            r"\bcdd\b",
            r"\bfixed[- ]term (?:contract|employment)\b",
            r"\bcontrat a duree determinee\b",
        ),
    ),
    (
        ContractType.CDI,
        (
            r"\bcdi\b",
            r"\bpermanent (?:contract|employment)\b",
            r"\bcontrat a duree indeterminee\b",
        ),
    ),
)


def contract_from_text(text: str) -> Extracted:
    matches = [value for value, patterns in _CONTRACTS if _hits(text, patterns)]
    if len(matches) == 1:
        return Extracted(matches[0], "mention explicite")
    if len(matches) > 1:
        return Extracted(ContractType.UNKNOWN, "mentions contradictoires")
    return Extracted(ContractType.UNKNOWN, "non précisé")


def seniority_from_title(title: str) -> Extracted:
    if _hits(
        title, (r"\b(?:senior|sr\.?|staff|principal|lead|director|directeur)\b", r"\bhead\s+of\b")
    ):
        return Extracted(SeniorityLevel.SENIOR, "titre : séniorité élevée")
    if _hits(
        title, (r"\b(?:junior|graduate|entry[- ]level|debutant|intern|stagiaire|alternance)\b",)
    ):
        return Extracted(SeniorityLevel.JUNIOR, "titre : junior")
    return Extracted(SeniorityLevel.UNKNOWN, "titre : séniorité non précisée")


def seniority_from_requirements(text: str) -> Extracted:
    """Ne classer que les exigences explicites, pas les mentions de l'équipe."""
    t = fold(text)
    # Le texte doit imposer une durée d'expérience ; les périodes en dates sont ignorées.
    required = (
        r"(?:minimum|min\.?|at least|au moins|minimum de|"
        r"require[ds]?|exige[es]?|experience de|with)\s*"
    )
    years = (
        r"(\d{1,2})\s*\+?\s*(?:years?|ans?)\s+"
        r"(?:of\s+)?(?:professional\s+|work\s+|relevant\s+)?experience"
    )
    for match in re.finditer(required + years, t):
        n = int(match.group(1))
        if n >= 5:
            return Extracted(SeniorityLevel.SENIOR, f"exigence : {n} ans minimum")
    # La détection junior vient prioritairement du titre ; une absence de durée n'est pas junior.
    return Extracted(SeniorityLevel.UNKNOWN, "exigences insuffisantes")
