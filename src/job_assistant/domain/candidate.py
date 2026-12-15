"""Profil professionnel : informations déclarées, utilisables par le matching et le CV."""

import re
import unicodedata
from datetime import date
from typing import Annotated, Literal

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

CvPriority = Literal["required", "high", "medium", "low"]
CvHighlight = Annotated[str, Field(min_length=1, max_length=175)]

# « Autre » is a virtual group, not a removable user-defined category.
OTHER_SKILL_CATEGORY = "Autre"


def skill_category_key(name: str | None) -> str:
    return (name or "").strip().casefold()


def skill_category_sort_key(name: str) -> tuple[str, str]:
    # French-friendly alphabetical order, independent of the host locale.
    folded = name.casefold()
    unaccented = "".join(
        char for char in unicodedata.normalize("NFKD", folded) if not unicodedata.combining(char)
    )
    return unaccented, folded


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
    id: str | None = Field(default=None, max_length=100)
    job_title: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str = ""
    mandatory: bool = False
    include_by_default: bool = True
    experience_type: Literal["employment", "transverse_assignment"] = "employment"
    parent_experience: str | None = Field(default=None, max_length=100)
    cv_priority: CvPriority = "medium"
    cv_highlights: list[CvHighlight] = Field(default_factory=list, max_length=5)
    cv_highlights_en: list[CvHighlight] = Field(default_factory=list, max_length=5)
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
        if self.cv_highlights_en and len(self.cv_highlights_en) != len(self.cv_highlights):
            raise ValueError(
                "Les réalisations anglaises doivent correspondre aux réalisations françaises"
            )
        return self


class Education(StrictModel):
    id: str | None = Field(default=None, max_length=100)
    institution: str = Field(min_length=1)
    institution_en: str | None = Field(default=None, max_length=150)
    qualification: str = Field(min_length=1)
    qualification_en: str | None = Field(default=None, max_length=180)
    url: str | None = None
    field_of_study: str = ""
    field_of_study_en: str = ""
    start_date: str | None = None
    end_date: str | None = None
    description: str = ""
    description_en: str = ""
    status: Literal["completed", "in_progress"] | None = None
    cv_priority: CvPriority = "medium"

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def parse_month(cls, value: object) -> str | None:
        if value is not None and re.fullmatch(r"\d{4}", str(value).strip()):
            return str(value).strip()
        return _month(value)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _url(value)

    @model_validator(mode="after")
    def dates_in_order(self) -> "Education":
        if self.start_date and self.end_date:
            # Compare at the common precision when one date has only a year.
            precision = min(len(self.start_date), len(self.end_date))
            if self.end_date[:precision] < self.start_date[:precision]:
                raise ValueError("La fin ne peut pas précéder le début")
        return self


class Project(StrictModel):
    id: str | None = Field(default=None, max_length=100)
    name: str = Field(min_length=1)
    name_en: str | None = Field(default=None, max_length=160)
    url: str | None = None
    description: str = ""
    cv_priority: CvPriority = "medium"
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
    name_en: str | None = Field(default=None, max_length=80)
    level: str = Field(min_length=1)
    level_en: str | None = Field(default=None, max_length=100)
    description: str = ""
    description_en: str = ""
    certification_name: str | None = Field(default=None, max_length=100)
    certification_score: int | None = Field(default=None, ge=0, le=1000)
    certification_max_score: int | None = Field(default=None, ge=1, le=1000)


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
    skill_categories: list[str] = Field(default_factory=list)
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
    def normalize_skill_categories(self) -> "Candidate":
        """Keep empty categories and infer missing categories from legacy profiles."""
        names: dict[str, str] = {}
        reserved = skill_category_key(OTHER_SKILL_CATEGORY)
        for name in [*self.skill_categories, *(skill.category or "" for skill in self.skills)]:
            key = skill_category_key(name)
            if key and key != reserved:
                names.setdefault(key, name.strip())
        object.__setattr__(
            self, "skill_categories", sorted(names.values(), key=skill_category_sort_key)
        )
        # None represents the virtual Autre group, including legacy explicit spellings.
        object.__setattr__(
            self,
            "skills",
            [
                skill.model_copy(update={"category": names.get(skill_category_key(skill.category))})
                for skill in self.skills
            ],
        )
        return self

    @model_validator(mode="after")
    def unique_entries(self) -> "Candidate":
        for names in ([s.name for s in self.skills], self.qualities):
            keys = [name.strip().casefold() for name in names]
            if len(keys) != len(set(keys)):
                raise ValueError("Les compétences et qualités doivent être uniques")
        ids = [item.id for item in [*self.experiences, *self.education, *self.projects] if item.id]
        if len(ids) != len(set(ids)):
            raise ValueError(
                "Les identifiants des expériences, formations et projets doivent être uniques"
            )
        experience_ids = {item.id for item in self.experiences if item.id}
        if any(
            item.parent_experience and item.parent_experience not in experience_ids
            for item in self.experiences
        ):
            raise ValueError("Une mission transverse doit référencer une expérience existante")
        return self


class ProfileConfig(StrictModel):
    candidate: Candidate
