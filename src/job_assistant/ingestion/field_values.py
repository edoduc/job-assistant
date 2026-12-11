"""Valeurs synthétiques des annonces, indépendantes du rendu HTML."""

import re

from job_assistant.domain.enums import RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.extraction import fold

# Ne pas confondre une région/pays seul avec une ville.
_NON_CITY = {
    "france",
    "fr",
    "ile-de-france",
    "ile de france",
    "idf",
    "auvergne-rhone-alpes",
    "bretagne",
    "normandie",
    "occitanie",
    "nouvelle-aquitaine",
    "grand est",
    "hauts-de-france",
    "pays de la loire",
    "centre-val de loire",
    "bourgogne-franche-comte",
    "provence-alpes-cote d’azur",
    "provence-alpes-cote d'azur",
    "corse",
    "europe",
    "remote",
    "teletravail",
    "united kingdom",
    "uk",
    "united states",
    "usa",
    "germany",
    "allemagne",
    "spain",
    "espagne",
    "belgium",
    "belgique",
    "switzerland",
    "suisse",
    "non renseigne",
    "non renseignee",
    "unknown",
    "-",
    "—",
}


def city_name(location: str | None) -> str | None:
    """Retire les compléments ATS usuels ; aucun géocodage ni ville inventée."""
    if not location:
        return None
    location = re.sub(r"\s+-\s+(?:France|FR)$", "", location, flags=re.I)
    for part in re.split(r"[,;|]", location):
        part = part.strip()
        part = re.sub(r"^\d{5}\s+", "", part)
        part = re.sub(r"\s+\d{5}$|\s*\(\d{2,5}\)$", "", part).strip()
        part = re.sub(r"\s*\((?:France|FR)\)$", "", part, flags=re.I).strip()
        if not part or fold(part) in _NON_CITY or re.fullmatch(r"[A-Z]{2}|\d+", part):
            continue
        # Plusieurs villes ou une zone géographique non résolue ne sont pas une ville unique.
        if re.search(
            r"\s(?:ou|or|and|et)\s|/|\b(?:region|région|national|nationwide)\b", part, re.I
        ):
            return None
        return part
    return None


def experience_minimum(requirements: list[dict]) -> int | None:
    """Minimum de chaque intervalle ; ne jamais additionner des spécialités incluses."""
    minima = [
        r["min_years"]
        for r in requirements
        if type(r.get("min_years")) is int and 0 <= r["min_years"] <= 60
    ]
    return max(minima, default=None)


def remote_days_from_text(text: str) -> int | None:
    """Nombre explicite de jours hebdomadaires, pas de conversion d'une durée mensuelle."""
    normalized = fold(text)
    words = {
        "zero": "0",
        "un": "1",
        "one": "1",
        "deux": "2",
        "two": "2",
        "trois": "3",
        "three": "3",
        "quatre": "4",
        "four": "4",
        "cinq": "5",
        "five": "5",
    }
    normalized = re.sub(
        r"\b(" + "|".join(words) + r")\b(?=\s+(?:jours?|days?)\b)",
        lambda m: words[m.group()],
        normalized,
    )
    week = r"(?:par\s+semaine|per\s+week|a\s+week|/\s*(?:semaine|week)|hebdomadaires?|weekly)"
    days = r"(?:days?|jours?)"
    remote = r"(?:remote(?:\s+work(?:ing)?)?|telework|teletravail|work(?:ing)?\s+from\s+home)"
    patterns = (
        rf"(?<![\d.,-])\b([0-5])\s+{days}\s+(?:(?:of|de|en)\s+)?{remote}\s*{week}\b",
        rf"\b{remote}\s*[:=]?\s*(?:up to\s+|jusqu[\'’]?a\s+)?([0-5])\s+{days}\s*{week}\b",
        rf"(?<![\d.,-])\b([0-5])\s+{days}\s*{week}\s+(?:(?:of|de|en)\s+)?{remote}\b",
    )
    values = {
        int(m.group(1))
        for pattern in patterns
        for m in re.finditer(pattern, normalized)
        if not re.search(
            r"\d\s*(?:a|to|[-–]|ou|or)\s*$", normalized[max(0, m.start(1) - 24) : m.start(1)]
        )
    }
    return next(iter(values)) if len(values) == 1 else None


def known_remote_days(policy: RemotePolicy, days: int | None) -> int | None:
    if policy == RemotePolicy.ONSITE:
        return 0
    if policy == RemotePolicy.REMOTE:
        return 5
    return days if type(days) is int and 0 <= days <= 5 else None


def weekly_days_for_offer(offer: JobOffer, stored_days: int | None = None) -> int | None:
    """Use explicit source text first; retain previously stored weekly counts."""
    from job_assistant.ingestion.extraction import remote_from_text

    text = "\n".join((offer.location_text or "", offer.description))
    extracted = remote_from_text(text)
    if offer.remote_policy == RemotePolicy.UNKNOWN and "contradictoires" in extracted.evidence:
        return None
    days = remote_days_from_text(text)
    return known_remote_days(offer.remote_policy, days if days is not None else stored_days)
