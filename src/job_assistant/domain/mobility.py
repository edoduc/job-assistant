"""Repérage des déclarations explicites d'ouverture à la mobilité."""

import re
import unicodedata

from job_assistant.domain.enums import RemotePolicy
from job_assistant.domain.job import JobOffer

_COUNTRIES = {
    "fr": "FR",
    "france": "FR",
    "de": "DE",
    "germany": "DE",
    "deutschland": "DE",
    "es": "ES",
    "spain": "ES",
    "espana": "ES",
    "ch": "CH",
    "switzerland": "CH",
    "suisse": "CH",
    "gb": "GB",
    "uk": "GB",
    "united kingdom": "GB",
    "be": "BE",
    "belgium": "BE",
    "belgique": "BE",
    "nl": "NL",
    "netherlands": "NL",
    "us": "US",
    "usa": "US",
    "united states": "US",
    "ca": "CA",
    "canada": "CA",
}
_REGION_ALIASES = {
    "ile-de-france": ("ile de france", "idf", "paris region", "greater paris"),
    "auvergne-rhone-alpes": ("auvergne rhone alpes",),
    "bourgogne-franche-comte": ("bourgogne franche comte",),
    "bretagne": ("bretagne", "brittany"),
    "centre-val-de-loire": ("centre val de loire",),
    "corse": ("corse", "corsica"),
    "grand-est": ("grand est",),
    "hauts-de-france": ("hauts de france",),
    "normandie": ("normandie", "normandy"),
    "nouvelle-aquitaine": ("nouvelle aquitaine",),
    "occitanie": ("occitanie",),
    "pays-de-la-loire": ("pays de la loire",),
    "provence-alpes-cote-d-azur": ("provence alpes cote d azur", "paca"),
    "bavaria": ("bavaria", "bayern"),
    "berlin": ("berlin",),
    "catalonia": ("catalonia", "catalunya", "cataluna"),
    "community-of-madrid": ("community of madrid", "comunidad de madrid"),
    "geneva": ("geneva", "geneve", "canton of geneva", "canton de geneve"),
}
_FR_DEPARTMENTS = {
    "ile-de-france": {"75", "77", "78", "91", "92", "93", "94", "95"},
    "auvergne-rhone-alpes": {
        "01",
        "03",
        "07",
        "15",
        "26",
        "38",
        "42",
        "43",
        "63",
        "69",
        "73",
        "74",
    },
    "bourgogne-franche-comte": {"21", "25", "39", "58", "70", "71", "89", "90"},
    "bretagne": {"22", "29", "35", "56"},
    "centre-val-de-loire": {"18", "28", "36", "37", "41", "45"},
    "grand-est": {"08", "10", "51", "52", "54", "55", "57", "67", "68", "88"},
    "hauts-de-france": {"02", "59", "60", "62", "80"},
    "normandie": {"14", "27", "50", "61", "76"},
    "nouvelle-aquitaine": {"16", "17", "19", "23", "24", "33", "40", "47", "64", "79", "86", "87"},
    "occitanie": {"09", "11", "12", "30", "31", "32", "34", "46", "48", "65", "66", "81", "82"},
    "pays-de-la-loire": {"44", "49", "53", "72", "85"},
    "provence-alpes-cote-d-azur": {"04", "05", "06", "13", "83", "84"},
    "corse": {"2a", "2b"},
}
_FR_CITIES = {
    "paris": "ile-de-france",
    "palaiseau": "ile-de-france",
    "versailles": "ile-de-france",
    "nanterre": "ile-de-france",
    "antony": "ile-de-france",
    "lyon": "auvergne-rhone-alpes",
    "villeurbanne": "auvergne-rhone-alpes",
    "grenoble": "auvergne-rhone-alpes",
    "bordeaux": "nouvelle-aquitaine",
    "nantes": "pays-de-la-loire",
    "rennes": "bretagne",
    "lille": "hauts-de-france",
    "toulouse": "occitanie",
    "marseille": "provence-alpes-cote-d-azur",
}
_OTHER_CITIES = {
    "munich": "bavaria",
    "muenchen": "bavaria",
    "barcelona": "catalonia",
    "madrid": "community-of-madrid",
    "geneva": "geneva",
    "geneve": "geneva",
}


def _normalize(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _contains(text: str, places: tuple[str, ...]) -> bool:
    return any(f" {place} " in f" {text} " for place in places)


def _country_code(value: str | None) -> str | None:
    if not value:
        return None
    normalized = _normalize(value)
    return _COUNTRIES.get(
        normalized, value.strip().upper() if re.fullmatch(r"[A-Za-z]{2}", value.strip()) else None
    )


def _region_for_location(text: str, country: str | None) -> str | None:
    matches = {
        region
        for region, aliases in _REGION_ALIASES.items()
        if any(_contains(text, (alias,)) for alias in aliases)
    }
    if len(matches) == 1:
        return next(iter(matches))
    if len(matches) > 1:
        return None
    if country == "FR":
        departments = set(re.findall(r"\((\d{2})\)", text))
        departments.update(code[:2] for code in re.findall(r"\b(\d{5})\b", text))
        regions = {region for region, codes in _FR_DEPARTMENTS.items() if departments & codes}
        if len(regions) == 1:
            return next(iter(regions))
        city_regions = {region for city, region in _FR_CITIES.items() if _contains(text, (city,))}
        if len(city_regions) == 1:
            return next(iter(city_regions))
        return None
    city_regions = {region for city, region in _OTHER_CITIES.items() if _contains(text, (city,))}
    return next(iter(city_regions)) if len(city_regions) == 1 else None


def _has_locality(text: str, country: str | None) -> bool:
    if not text or text in {"unknown", "non renseigne", "non renseignee", "fr", "france", "europe"}:
        return False
    if _region_for_location(text, country):
        return True
    country_names = {alias for alias, _code in _COUNTRIES.items()}
    remainder = text
    for name in sorted(country_names, key=len, reverse=True):
        remainder = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", remainder)
    remainder = re.sub(
        r"\b(?:unknown|non renseigne|non renseignee|fr|de|es|ch|gb|be|nl|us|ca)\b", " ", remainder
    )
    return bool(re.search(r"[a-z0-9]", remainder))


def needs_relocation(
    offer: JobOffer,
    *,
    residence_region: str | None = None,
    residence_country: str | None = None,
    open_to_relocation: bool | None = None,
) -> bool:
    if open_to_relocation is not True:
        return False
    text = _normalize(offer.location_text or "")
    if (
        not text
        or offer.remote_policy == RemotePolicy.REMOTE
        or _contains(text, ("remote", "teletravail", "a distance", "multiple sites"))
    ):
        return False
    if re.search(r"\b(?:ou|or)\b|/|;", text):
        return False
    resident_country = _country_code(residence_country)
    job_country = _country_code(offer.country_code)
    if job_country is None:
        job_country = next(
            (_code for alias, _code in _COUNTRIES.items() if _contains(text, (alias,))),
            None,
        )
    if not _has_locality(text, job_country):
        return False
    if resident_country and job_country and resident_country != job_country:
        return True
    if not residence_region:
        return False
    normalized_residence = _normalize(residence_region)
    if _contains(text, (normalized_residence,)):
        return False
    job_region = _region_for_location(text, job_country)
    if job_region is None:
        return False
    normalized_region = _normalize(residence_region)
    residence_canonical = next(
        (key for key, aliases in _REGION_ALIASES.items() if normalized_region in (key, *aliases)),
        normalized_region,
    )
    return job_region != residence_canonical


def mentions_relocation(text: str, language: str) -> bool:
    normalized = _normalize(text)
    return _contains(
        normalized,
        ("ouvert a la mobilite", "ouverture a la mobilite")
        if language == "fr"
        else ("open to relocation", "willing to relocate", "open to relocating"),
    )


def without_relocation_sentences(text: str) -> str:
    if not mentions_relocation(text, "fr") and not mentions_relocation(text, "en"):
        return text
    sentences = re.split(r"(?<=[.!?])\s+|\r?\n+", text)
    return "\n".join(
        sentence.strip()
        for sentence in sentences
        if sentence.strip()
        and not mentions_relocation(sentence, "fr")
        and not mentions_relocation(sentence, "en")
    )


def relocation_sentence(language: str, *, full: bool = False) -> str:
    if language == "fr":
        return ("Je suis ouvert" if full else "Ouvert") + " à la mobilité géographique."
    return ("I am open" if full else "Open") + " to relocation."
