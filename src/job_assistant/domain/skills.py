"""Compétences du candidat. Permet de documenter des preuves factuelles."""

from pydantic import Field

from job_assistant.domain.base import StrictModel
from job_assistant.domain.enums import SkillLevel


class Skill(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    category: str | None = None
    level: SkillLevel | None = None
    years_practice: float | None = Field(default=None, ge=0, le=80)
    evidence: str | None = None
