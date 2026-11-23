"""Offre canonique, sans couplage aux formats des ATS."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import Field, field_validator, model_validator

from job_assistant.domain.base import StrictModel
from job_assistant.domain.enums import ContractType, JobStatus, RemotePolicy, SeniorityLevel


def utc_now() -> datetime:
    return datetime.now(UTC)


class JobOffer(StrictModel):
    id: UUID = Field(default_factory=uuid4)
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    description: str = Field(min_length=1)
    location_text: str | None = None
    country_code: str | None = None
    remote_policy: RemotePolicy = RemotePolicy.UNKNOWN
    contract_type: ContractType = ContractType.UNKNOWN
    seniority: SeniorityLevel = SeniorityLevel.UNKNOWN
    extraction_evidence: dict[str, str] = Field(default_factory=dict)
    experience_requirements: list[dict[str, object]] = Field(default_factory=list)
    extraction_method: str = "rules"
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    salary_currency: str | None = None
    salary_period: str | None = None
    published_at: datetime | None = None
    first_seen_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime = Field(default_factory=utc_now)
    status: JobStatus = JobStatus.OPEN
    canonical_url: str | None = None
    source_id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)

    @field_validator("country_code")
    @classmethod
    def country_iso(cls, value: str | None) -> str | None:
        if value is not None and (len(value) != 2 or not value.isalpha() or value != value.upper()):
            raise ValueError("country_code doit être ISO alpha-2 en majuscules")
        return value

    @field_validator("published_at", "first_seen_at", "last_seen_at")
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Les dates et heures doivent porter un fuseau horaire")
        return value

    @model_validator(mode="after")
    def consistency(self) -> "JobOffer":
        if self.salary_min is not None and self.salary_max is not None:
            if self.salary_max < self.salary_min:
                raise ValueError("salary_max ne peut pas être inférieur à salary_min")
        if self.last_seen_at < self.first_seen_at:
            raise ValueError("last_seen_at ne peut pas précéder first_seen_at")
        return self
