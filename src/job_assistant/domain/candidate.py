"""Parcours candidat : expériences, formation, projets, compétences."""

from datetime import date

from pydantic import Field, field_validator, model_validator

from job_assistant.domain.base import StrictModel
from job_assistant.domain.skills import Skill


class Experience(StrictModel):
    job_title: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    start_date: date | None = None
    end_date: date | None = None
    description: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def dates_in_order(self) -> "Experience":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date ne peut pas précéder start_date")
        return self


class Education(StrictModel):
    institution: str = Field(min_length=1)
    qualification: str = Field(min_length=1)
    field_of_study: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    description: str | None = None

    @model_validator(mode="after")
    def dates_in_order(self) -> "Education":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date ne peut pas précéder start_date")
        return self


class Project(StrictModel):
    name: str = Field(min_length=1)
    description: str | None = None
    technologies: list[str] = Field(default_factory=list)
    url: str | None = None
    achievements: list[str] = Field(default_factory=list)
    role: str | None = None
    challenges: str | None = None


class Candidate(StrictModel):
    headline: str | None = None
    summary: str | None = None
    years_experience: float | None = Field(default=None, ge=0, le=80)
    languages: list[str] = Field(default_factory=list)
    qualities: list[str] = Field(default_factory=list)
    portfolio_url: str | None = None
    location: str | None = None
    experiences: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    skills: list[Skill] = Field(default_factory=list)

    @field_validator("skills", mode="before")
    @classmethod
    def legacy_skill_strings(cls, value: object) -> object:
        """Préserver les profils LOT 0 : skills: [Python, SQL]."""
        if isinstance(value, list):
            return [{"name": skill} if isinstance(skill, str) else skill for skill in value]
        return value

    @model_validator(mode="after")
    def unique_skills(self) -> "Candidate":
        keys = [skill.name.casefold() for skill in self.skills]
        if len(keys) != len(set(keys)):
            raise ValueError("Les noms de compétences doivent être uniques")
        return self


class ProfileConfig(StrictModel):
    candidate: Candidate
