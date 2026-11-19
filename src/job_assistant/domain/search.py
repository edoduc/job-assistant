"""Critères de recherche (format YAML LOT 0 inchangé)."""

from pydantic import Field, field_validator, model_validator

from job_assistant.domain.base import StrictModel
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel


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
        if len(set(countries)) != len(countries):
            raise ValueError("Les codes pays doivent être uniques")
        return countries

    @model_validator(mode="after")
    def unique_roles(self) -> "SearchProfile":
        roles = [role.casefold() for role in self.target_roles]
        if len(roles) != len(set(roles)):
            raise ValueError("Les métiers recherchés doivent être uniques")
        return self


class SearchConfig(StrictModel):
    searches: list[SearchProfile] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self) -> "SearchConfig":
        ids = [search.id for search in self.searches]
        if len(ids) != len(set(ids)):
            raise ValueError("Les identifiants de recherche doivent être uniques")
        return self
