"""Contrat stable d'une source d'annonces, implémentée au LOT 2."""

from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from job_assistant.domain.base import StrictModel


class RawJob(StrictModel):
    source_id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    payload: dict[str, Any]
    source_payload: Any | None = None
    source_payload_kind: str | None = None
    source_payload_shared: bool = False
    source_payload: Any | None = None
    source_payload_kind: str | None = None


@runtime_checkable
class JobConnector(Protocol):
    async def fetch_jobs(self) -> list[RawJob]:
        """Récupérer des annonces publiées, sans accès à la base de données."""
        ...
