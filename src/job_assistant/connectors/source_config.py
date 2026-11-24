"""Configuration explicite des boards ATS ; jamais de découverte intrusive."""

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from job_assistant.core.config import read_yaml
from job_assistant.domain.base import StrictModel


class SourceDefinition(StrictModel):
    id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    provider: Literal[
        "greenhouse", "lever", "smartrecruiters", "talentsoft_rss", "safran_public", "public_portal"
    ]
    organization: str = Field(min_length=1)
    board_identifier: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    enabled: bool = False
    poll_interval_minutes: int = Field(default=60, ge=15)
    region: Literal["global", "eu"] = "global"
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")

    @model_validator(mode="after")
    def validate_enabled(self) -> "SourceDefinition":
        if self.enabled and self.board_identifier == "TO_BE_CONFIGURED":
            raise ValueError("Source activée sans board_identifier réel")
        return self


class SourcesConfig(StrictModel):
    sources: list[SourceDefinition] = Field(default_factory=list)

    @field_validator("sources")
    @classmethod
    def unique_source_ids(cls, sources: list[SourceDefinition]) -> list[SourceDefinition]:
        ids = [source.id for source in sources]
        if len(ids) != len(set(ids)):
            raise ValueError("Les identifiants des sources doivent être uniques")
        return sources


def load_sources(path: Path) -> SourcesConfig:
    return read_yaml(path, SourcesConfig)
