"""Schémas de configuration pour la phase LOT 0."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RemotePolicy(StrEnum):
    REMOTE = "REMOTE"
    HYBRID = "HYBRID"
    ONSITE = "ONSITE"
    UNKNOWN = "UNKNOWN"


class ContractType(StrEnum):
    CDI = "CDI"
    CDD = "CDD"
    FREELANCE = "FREELANCE"
    INTERNSHIP = "INTERNSHIP"
    UNKNOWN = "UNKNOWN"


class SeniorityLevel(StrEnum):
    JUNIOR = "JUNIOR"
    MID = "MID"
    SENIOR = "SENIOR"
    UNKNOWN = "UNKNOWN"


class SearchProfile(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    enabled: bool = True
    target_roles: list[str] = Field(min_length=1)
    title_aliases: list[str] = Field(default_factory=list)
    country_codes: list[str] = Field(min_length=1)
    remote_policies: list[RemotePolicy] = Field(min_length=1)
    include_unknown_remote: bool = True
    contract_types: list[ContractType] = Field(min_length=1)
    seniority_levels: list[SeniorityLevel] = Field(min_length=1)
    include_unknown_seniority: bool = True
    minimum_score: int = Field(default=60, ge=0, le=100)

    @field_validator("country_codes")
    @classmethod
    def validate_countries(cls, countries: list[str]) -> list[str]:
        if any(len(code) != 2 or not code.isalpha() or code != code.upper() for code in countries):
            raise ValueError("Les codes pays doivent être ISO alpha-2 en majuscules (ex: FR)")
        return countries


class SearchConfig(StrictModel):
    searches: list[SearchProfile] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self) -> "SearchConfig":
        ids = [search.id for search in self.searches]
        if len(ids) != len(set(ids)):
            raise ValueError("Les identifiants de recherche doivent être uniques")
        return self


class Candidate(StrictModel):
    headline: str | None = None
    summary: str | None = None
    years_experience: float | None = Field(default=None, ge=0)
    languages: list[str] = Field(default_factory=list)
    experiences: list[dict[str, object]] = Field(default_factory=list)
    education: list[dict[str, object]] = Field(default_factory=list)
    projects: list[dict[str, object]] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)


class ProfileConfig(StrictModel):
    candidate: Candidate
