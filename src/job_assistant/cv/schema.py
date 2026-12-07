"""Contenu professionnel du CV renvoyé par le LLM, validé strictement (cv_content.schema.json)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


def _limited(limit: int):
    return Annotated[str, Field(max_length=limit)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CvExperience(_Strict):
    source_ref: str | None
    role: _limited(95)
    company: _limited(70)
    dates: _limited(65)
    bullets: list[_limited(175)] = Field(max_length=4)


class CvEducation(_Strict):
    source_ref: str | None
    degree: _limited(140)
    institution: _limited(100)
    dates: _limited(65)
    details: _limited(150)


class CvSkill(_Strict):
    category: _limited(45)
    items: list[_limited(70)] = Field(max_length=10)


class CvProject(_Strict):
    source_ref: str | None
    title: _limited(100)
    description: _limited(175)


class CvLanguage(_Strict):
    language: _limited(35)
    level: _limited(85)


class CvContent(_Strict):
    title: _limited(95)
    subtitle: _limited(110)
    profile: _limited(440)
    experiences: list[CvExperience] = Field(max_length=5)
    education: list[CvEducation] = Field(max_length=3)
    skills: list[CvSkill] = Field(max_length=8)
    projects: list[CvProject] = Field(max_length=3)
    qualities: list[_limited(55)] = Field(max_length=5)
    languages: list[CvLanguage] = Field(max_length=4)
