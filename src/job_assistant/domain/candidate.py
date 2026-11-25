"""Profil professionnel : informations déclarées, utilisables par le matching et le CV."""

import re
import unicodedata
from datetime import date

from pydantic import Field, field_validator, model_validator

from job_assistant.domain.base import StrictModel
from job_assistant.domain.skills import Skill

_FRENCH_MONTHS = {
    "janvier": 1,
    "janv": 1,
    "fevrier": 2,
    "fevr": 2,
    "fev": 2,
    "mars": 3,
    "avril": 4,
    "avr": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "juil": 7,
    "aout": 8,
    "septembre": 9,
    "sept": 9,
    "octobre": 10,
    "oct": 10,
    "novembre": 11,
    "nov": 11,
    "decembre": 12,
    "dec": 12,
}


def _month(value: object) -> str | None:
    """Normalise les dates du CV en AAAA-MM, format utilisé par le YAML et l'UI."""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value.strftime("%Y-%m")
    raw = str(value).strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raw = raw[:7]
    if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", raw):
        return raw
    # Mois/année saisi à la française : 01/2026 ou 1/2026.
    match = re.fullmatch(r"(0?[1-9]|1[0-2])[/.-](\d{4})", raw)
    if match:
        return f"{match.group(2)}-{int(match.group(1)):02d}"
    # Réponse fréquente des LLM : « Janvier 2026 », « févr. 2026 ».
    normalized = "".join(
        char
        for char in unicodedata.normalize("NFKD", raw.casefold())
        if not unicodedata.combining(char)
    )
    match = re.fullmatch(r"([a-z]+)\.?\s+(\d{4})", normalized)
    if match and match.group(1) in _FRENCH_MONTHS:
        return f"{match.group(2)}-{_FRENCH_MONTHS[match.group(1)]:02d}"
    raise ValueError("La date doit contenir un mois et une année (ex. 01/2026)")


def _url(value: str | None) -> str | None:
    if not value:
        return None
    from urllib.parse import urlsplit

    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise ValueError("URL HTTP(S) valide requise")
    return value


class Experience(StrictModel):
    job_title: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str = ""
    # Ancien schéma : accepté à l'import, fusionné dans la description.
    responsibilities: list[str] = Field(default_factory=list, exclude=True)
    achievements: list[str] = Field(default_factory=list, exclude=True)
    technologies: list[str] = Field(default_factory=list, exclude=True)

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def parse_month(cls, value: object) -> str | None:
        return _month(value)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _url(value)

    @model_validator(mode="after")
    def dates_in_order(self) -> "Experience":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("La fin ne peut pas précéder le début")
        return self


class Education(StrictModel):
    institution: str = Field(min_length=1)
    qualification: str = Field(min_length=1)
    url: str | None = None
    field_of_study: str = ""
    start_date: str | None = None
    end_date: str | None = None
    description: str = ""

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def parse_month(cls, value: object) -> str | None:
        return _month(value)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _url(value)

    @model_validator(mode="after")
    def dates_in_order(self) -> "Education":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("La fin ne peut pas précéder le début")
        return self


class Project(StrictModel):
    name: str = Field(min_length=1)
    url: str | None = None
    description: str = ""
    technologies: list[str] = Field(default_factory=list, exclude=True)
    achievements: list[str] = Field(default_factory=list, exclude=True)
    role: str | None = Field(default=None, exclude=True)
    challenges: str | None = Field(default=None, exclude=True)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _url(value)


class Language(StrictModel):
    name: str = Field(min_length=1)
    level: str = Field(min_length=1)
    description: str = ""


class ProfessionalLink(StrictModel):
    title: str = Field(min_length=1)
    url: str

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        return _url(value) or ""


class Candidate(StrictModel):
    presentation: str = ""
    experiences: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    skills: list[Skill] = Field(default_factory=list)
    qualities: list[str] = Field(default_factory=list)
    urls: list[ProfessionalLink] = Field(default_factory=list)
    # Anciennes données acceptées à l'import, jamais utilisées par le nouvel éditeur.
    headline: str | None = Field(default=None, exclude=True)
    summary: str | None = Field(default=None, exclude=True)
    years_experience: float | None = Field(default=None, exclude=True)
    portfolio_url: str | None = Field(default=None, exclude=True)
    location: str | None = Field(default=None, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def from_legacy(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if not data.get("presentation"):
            data["presentation"] = "\n\n".join(
                filter(None, [data.get("headline"), data.get("summary")])
            )
        if data.get("portfolio_url") and not data.get("urls"):
            data["urls"] = [{"title": "Portfolio", "url": data["portfolio_url"]}]
        data["languages"] = [
            {"name": item, "level": "Non précisé"} if isinstance(item, str) else item
            for item in data.get("languages", [])
        ]
        data["skills"] = [
            {"name": item} if isinstance(item, str) else item for item in data.get("skills", [])
        ]
        for kind in ("experiences", "projects"):
            items = []
            for raw in data.get(kind, []):
                if not isinstance(raw, dict):
                    items.append(raw)
                    continue
                entry = dict(raw)
                legacy = []
                for key in ("responsibilities", "achievements", "technologies"):
                    legacy.extend(entry.get(key) or [])
                for key in ("role", "challenges"):
                    if entry.get(key):
                        legacy.append(entry[key])
                original = entry.get("description") or ""
                if legacy:
                    entry["description"] = "\n".join(filter(None, [original, *legacy]))
                items.append(entry)
            data[kind] = items
        return data

    @model_validator(mode="after")
    def unique_entries(self) -> "Candidate":
        for names in ([s.name for s in self.skills], self.qualities):
            keys = [name.strip().casefold() for name in names]
            if len(keys) != len(set(keys)):
                raise ValueError("Les compétences et qualités doivent être uniques")
        return self


class ProfileConfig(StrictModel):
    candidate: Candidate
