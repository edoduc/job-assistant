"""Compétences du candidat. Permet de documenter des preuves factuelles."""

import hashlib
import re

from pydantic import Field, model_validator

from job_assistant.domain.base import StrictModel
from job_assistant.domain.enums import SkillLevel


class Skill(StrictModel):
    id: str | None = Field(default=None, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    category: str | None = None
    level: SkillLevel | None = None
    years_practice: float | None = Field(default=None, ge=0, le=80)
    evidence: str | None = None

    @model_validator(mode="before")
    @classmethod
    def assign_stable_id(cls, value):
        if not isinstance(value, dict) or value.get("id") or not value.get("name"):
            return value
        data = dict(value)
        normalized = re.sub(r"\s+", " ", str(data["name"]).strip().casefold())
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
        data["id"] = f"skill-{digest}"
        return data
