"""Groupements indicatifs intersources, sans jamais fusionner des offres."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable

from job_assistant.domain.job import JobOffer


def _key(value: str | None) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def possible_cross_source_duplicates(offers: Iterable[JobOffer]) -> list[list[JobOffer]]:
    """Candidats seulement si entreprise, intitulé et localisation concordent."""
    groups: dict[tuple[str, str, str], list[JobOffer]] = defaultdict(list)
    for offer in offers:
        company = _key(offer.company)
        title = _key(offer.title)
        location = _key(offer.location_text)
        if not all((company, title, location)):
            continue
        groups[(company, title, location)].append(offer)
    return [group for group in groups.values() if len({o.source_id for o in group}) > 1]
